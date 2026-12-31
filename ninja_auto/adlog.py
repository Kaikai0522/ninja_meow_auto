"""從 Google Play 遊戲電腦版的紀錄檔知道廣告現在的狀況：哪一家的廣告、關掉了沒、剛才那一下有沒有按到按鈕。只讀檔，不碰遊戲。

Google Play 遊戲把模擬器裡 Android 的 logcat 即時寫到這台電腦（AndroidSerial.log，2026-12-25 實測慢 0.41～0.46 秒），裡面有：
- 遊戲的廣告套件（AppLovin MAX）每個事件：廣告出現（附廣告商名稱）、領到獎勵、關閉。
- 廣告頁面（Activity）開啟、視窗消失，廣告自己開的 Play 商店。
- 「Effect_Tick.ogg 找不到」：Android 原生按鈕真的被按到時要放點擊音效，這個系統沒有音效檔，每按到一次就留一行。
  51 支廣告裡 Meta 8／8、Pangle 4／4 關掉的那一下都有；點在廣告內容上的 60 幾下都沒有。
  AdMob 的 ✕ 多半是網頁畫的，沒有這行，但關掉的事件馬上就到。
- 模擬器螢幕的大小和密度：廣告的按鈕是用 dp 畫的，換算得出按鈕在畫面上有多大。

讀不到這個檔（還沒產生、換了位置、改了格式）時 ok = False，呼叫的地方只看畫面判斷。
"""
import os
import re
import time
from collections import deque, namedtuple
from pathlib import Path

PATH = Path(os.environ.get("NINJA_ANDROID_LOG") or
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Play Games" / "Logs" / "AndroidSerial.log")
GAME = b"com.cookapps.catshinobi"
FRESH = 90             # 最後一行比現在早這麼多秒 = 沒有在寫了（平常每 10 秒至少一行）
LAG = 0.42             # 寫進紀錄檔後多久讀得到（實測 0.41～0.46 秒）
FIRST_READ = 1 << 20   # 開始看的時候往回讀多少，確認有在寫
MAX_READ = 8 << 20     # 一次最多讀多少（久沒讀時只讀最後這些）
ON_MAX = 600           # ad_on：廣告出現超過這麼多秒就不算還在播
ON_AFTER = 3           # ad_on：廣告關掉後這麼多秒內還算
SCALE_READ = 256 << 20 # 找螢幕密度最多往回找多少（開機時才寫，可能在很前面）

# kind：shown（info = 廣告商）、hidden、reward、clicked、failed（播不出來）、load_failed（下一支沒載到）、open（info = 頁面名稱）、
# gone（同，那個頁面關掉了）、store（開 Play 商店或網頁）、tick（按到原生按鈕）
Event = namedtuple("Event", "t kind info")

_LINE = re.compile(rb"^(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.(\d{3}) ")
_MAX = re.compile(rb"Invoking event: On\w*?Ad(Displayed|Hidden|ReceivedReward|Clicked|DisplayFailed|FailedToDisplay|LoadFailed)Event")
_NET = re.compile(rb"networkName: ([^,\]]+)")
_CMP = re.compile(rb"cmp=" + GAME + rb"/([\w.$]+)")
_GONE = re.compile(rb"'\w+ " + GAME + rb"/([\w.$]+)")
_SIZE = re.compile(rb"Display (\d+) size is (\d+)x(\d+)")
_DPI = re.compile(rb"Display (\d+) density is (\d+) dpi")
_MAX_KIND = {b"Displayed": "shown", b"Hidden": "hidden", b"ReceivedReward": "reward", b"Clicked": "clicked",
             b"DisplayFailed": "failed", b"FailedToDisplay": "failed", b"LoadFailed": "load_failed"}
MAIN_ACTIVITY = "Unity"   # 遊戲自己的頁面（MessagingUnityPlayerActivity），其他的都是廣告


def _open_shared(path):
    """用「允許別人改名、刪除」的方式開檔：一般的 open() 開著時，模擬器重開要把紀錄檔改名備份會失敗"""
    import ctypes
    import msvcrt
    from ctypes import wintypes as W
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
    h = k.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)   # GENERIC_READ、讀／寫／刪都共用、OPEN_EXISTING
    if h == W.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), f"打不開 {path}")
    return os.fdopen(msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY), "rb")


def parse(line):
    """一行 → Event（t 是這行寫的時間），不是廣告的事回傳 None"""
    m = _LINE.match(line)
    if not m:
        return None
    kind = info = None
    if b"Invoking event" in line:
        e = _MAX.search(line)
        if e:
            kind = _MAX_KIND[e[1]]
            n = _NET.search(line)
            info = n[1].decode("utf-8", "replace").strip() if n else None
    elif b"Effect_Tick" in line:
        kind = "tick"
    elif b"ActivityTaskManager: START" in line:
        c = _CMP.search(line)
        if c:
            info = c[1].decode()
            kind = None if MAIN_ACTIVITY in info else "open"
        elif b"com.android.vending" in line or b"play.google.com" in line:
            kind = "store"
    elif b"Input channel object" in line and GAME in line:
        c = _GONE.search(line)
        if c and MAIN_ACTIVITY not in c[1].decode():
            kind, info = "gone", c[1].decode()
    return Event(_epoch(m), kind, info) if kind else None


def _epoch(m):
    """紀錄檔的「月-日 時:分:秒」沒有年份：用今年；算出來在未來（跨年）就用去年"""
    mo, d, h, mi, s, ms = (int(x) for x in m.groups())
    now = time.localtime()
    try:
        t = time.mktime((now.tm_year, mo, d, h, mi, s, 0, 0, -1)) + ms / 1000
        return t if t < time.time() + 86400 else time.mktime((now.tm_year - 1, mo, d, h, mi, s, 0, 0, -1)) + ms / 1000
    except (ValueError, OverflowError):
        return time.time()


def ad_on(path=None, now=None):
    """現在是不是正在播廣告（含剛關掉 ON_AFTER 秒內：有的廣告關掉時才開網頁）。linkguard.py 開網址時用。讀不到檔丟 OSError。
    看廣告套件的 shown／hidden，不看 open／gone：廣告自己開的商品頁關掉時也有 gone，那時廣告還在播"""
    now = time.time() if now is None else now
    with _open_shared(path or PATH) as f:
        f.seek(max(0, f.seek(0, 2) - FIRST_READ))
        lines = f.read().splitlines()
    # 模擬器的時鐘可能跟這台電腦不一樣（同 AdLog.poll）：最新一行當作剛剛寫的，換算成這台電腦的時間。
    # 比現在早 FRESH 秒以上是沒有在寫，不是時鐘差，不換算
    newest = max((_epoch(m) for m in map(_LINE.match, lines[-50:]) if m), default=now)
    fix = now - newest if now - newest < FRESH else 0.0
    for line in reversed(lines):
        e = parse(line)
        if not e:
            continue
        e = e._replace(t=min(now, e.t + fix))
        if e.kind == "shown":   # 太久以前的不算：播到一半遊戲被關掉就不會有 hidden
            return now - e.t <= ON_MAX
        if e.kind in ("hidden", "failed"):
            return e.kind == "hidden" and now - e.t <= ON_AFTER
        if now - e.t > ON_MAX:
            return False
    return False


class AdLog:
    """看一支廣告時用：poll() 讀新寫的部分，events 是從 start() 之後的所有事件"""

    def __init__(self, path=None, clock=time.time):
        self.path, self.clock = Path(path or PATH), clock
        self.events = []
        self.ok = False      # 讀得到而且有在寫
        self.scale = None    # 1 dp 在寬 1440 的畫面上是幾像素；不知道是 None
        self.size = None     # 遊戲的「螢幕解析度」(寬, 高)，read_scale 一起讀
        self._pos, self._id, self._rest, self._last = None, None, b"", 0.0
        self._off = deque(maxlen=30)   # 每次讀到時，這台電腦的時間 - 最新一行的時間

    def start(self, back=0):
        """從現在開始記（之前的不看）。back = 廣告已經在播時接手用：往回找幾秒內還沒關掉的那支。回傳 ok"""
        self.events, self._rest = [], b""
        try:
            with _open_shared(self.path) as f:
                self._id = os.fstat(f.fileno()).st_ino
                size = f.seek(0, 2)
                f.seek(max(0, size - FIRST_READ))
                tail = f.read()
                self._pos = f.tell()
        except OSError:
            self.ok = False
            return False
        # 最後一行可能還沒寫完：留著跟之後讀到的接起來
        cut = tail.rfind(b"\n") + 1
        self._rest = tail[cut:]
        lines = tail[:cut].splitlines()
        self._last = max((_epoch(m) for m in (_LINE.match(x) for x in lines[-50:]) if m), default=0.0)
        if back:
            self.events = [e for e in map(parse, lines) if e and e.t >= self.clock() - back]
            for i in range(len(self.events) - 1, -1, -1):
                if self.events[i].kind == "hidden":
                    del self.events[:i + 1]
                    break
        self.ok = abs(self.clock() - self._last) < FRESH
        return self.ok

    def poll(self):
        """讀新寫的部分，回傳這次讀到的 Event（也加進 events）"""
        if self._pos is None:
            return []
        try:
            with _open_shared(self.path) as f:
                st = os.fstat(f.fileno())
                size = f.seek(0, 2)
                if st.st_ino != self._id or size < self._pos:   # 模擬器重開，換了新的檔
                    self._id, self._pos, self._rest = st.st_ino, 0, b""
                f.seek(max(self._pos, size - MAX_READ))
                data = f.read()
                self._pos = f.tell()
        except OSError:
            self.ok = False
            return []
        now = self.clock()
        lines = (self._rest + data).split(b"\n")
        self._rest = lines.pop()[-65536:]
        newest = max((_epoch(m) for m in map(_LINE.match, lines[-50:]) if m), default=None)
        if newest is not None:
            self._last = now
            self._off.append(now - newest)
        # 模擬器的時鐘可能跟這台電腦差幾秒（電腦睡眠後會差更多）：相差的最小值扣掉 LAG 就是差多少，換算成這台電腦的時間
        fix = min(self._off) - LAG if self._off else 0.0
        new = [e._replace(t=min(now, e.t + fix)) for e in map(parse, lines) if e]
        self.ok = now - self._last < FRESH
        self.events += new
        return new

    # ---------- 問狀況 ----------
    def since(self, t, *kinds):
        """t 之後（含）的事件，kinds = 只要這幾種"""
        return [e for e in self.events if e.t >= t and (not kinds or e.kind in kinds)]

    def last(self, *kinds):
        return next((e for e in reversed(self.events) if e.kind in kinds), None)

    # ---------- 螢幕密度 ----------
    def read_scale(self):
        """最後一次寫的螢幕大小和密度 → self.scale。開機、改視窗大小時才寫，所以從檔尾往前找"""
        try:
            with _open_shared(self.path) as f:
                end, tail = f.seek(0, 2), b""
                stop = max(0, end - SCALE_READ)
                while end > stop:
                    a = max(stop, end - (16 << 20))
                    f.seek(a)
                    b = f.read(end - a) + tail
                    sizes, dpis = list(_SIZE.finditer(b)), {m[1]: int(m[2]) for m in _DPI.finditer(b)}
                    # 直立的那個顯示器是遊戲；同一個編號的大小和密度要成對
                    for m in reversed(sizes):
                        w, h = int(m[2]), int(m[3])
                        if m[1] in dpis and h > w > 0 and dpis[m[1]] > 0:
                            self.scale, self.size = 1440 / w * dpis[m[1]] / 160, (w, h)
                            return self.scale
                    end, tail = a, b[:4096]
        except OSError:
            pass
        return self.scale


if __name__ == "__main__":   # python adlog.py：印出現在的狀況和紀錄檔裡最近的廣告事件
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    log = AdLog()
    print("紀錄檔：", log.path, "｜可以用" if log.start() else "｜不能用")
    print("1 dp =", log.read_scale(), "像素（寬 1440）")
    if log.ok:
        with _open_shared(log.path) as fh:
            fh.seek(max(0, fh.seek(0, 2) - (32 << 20)))
            ev = [e for e in map(parse, fh.read().split(b"\n")) if e]
        for ev_ in ev[-40:]:
            print(time.strftime("%m-%d %H:%M:%S", time.localtime(ev_.t)), ev_.kind, ev_.info or "")
