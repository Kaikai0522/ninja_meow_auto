"""看廣告時擋掉廣告自己開的網頁（2026-12-20 擁有者回報：廣告會自動開瀏覽器到 Google Play 下載頁，搶走前景、影響用電腦）。

Google Play 遊戲電腦版（Service.exe）收到模擬器裡的 GuestNavigateRequest 就交給 Windows 預設瀏覽器開，還給瀏覽器
搶前景的權限（Service.log：「received guest navigation request with URL …」「Opening browser with URL …」）。
2026-12-20 對照 run.log：7 次有 6 次是廣告播放中、此工具沒按任何東西時廣告自己開的，所以改點法擋不掉；
模擬器的 adb 是離線的（localhost:6520 offline），也沒辦法在模擬器裡擋。只能開出來的瞬間關掉：

- 看廣告期間（`arm` 到 `disarm` 後 GRACE 秒）背景執行緒每 POLL 秒看一次 Service.log 新寫的內容和前景視窗。
- Service.log 寫了「Opening browser with URL」（確定是遊戲開的，不是使用者自己開的）前後 WAIT 秒內，前景是
  標題剛變過的瀏覽器視窗（新分頁會變成作用中的分頁，標題跟著換；還沒載入時標題是網址）就馬上按 Ctrl+W 關掉
  **那一個分頁**，再把前景還給原本的視窗。不送 WM_CLOSE：瀏覽器原本開著的其他分頁會一起關掉。
- 讀不到 Service.log 時退而求其次：標題含「Google Play」「play.google.com」、而且 arm 時沒開著的才關。
- 瀏覽器沒搶到前景（在背景開分頁）就不動它：叫到前景來關反而打擾使用者。
只用標準函式庫（ctypes）。
"""
import ctypes
import os
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe",
            "whale.exe", "iexplore.exe"}
MARKS = ("google play", "play.google.com")   # 標題（作用中分頁）含這些字才算廣告開的 Play 商店頁
# 新分頁還沒載入時的標題（Chrome、Edge 中英文）。Service.log 剛寫開網頁時只關 Play 頁或這種空白分頁：
# 使用者自己在瀏覽器裡換分頁、YouTube 換下一支影片（標題也會變）不能被當成廣告關掉（2026-12-20 審查）
BLANK = ("未命名", "untitled", "新分頁", "新索引標籤", "new tab")
OPEN_LINE = b"Opening browser with URL"
SERVICE_LOG = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Play Games" / "Logs" / "Service.log"
POLL = 0.05    # 幾秒看一次
WAIT = 3       # Service.log 寫了開網頁的前後幾秒內，瀏覽器標題變了才算遊戲開的
GRACE = 8      # 廣告結束後再看幾秒

u = ctypes.windll.user32
k32 = ctypes.windll.kernel32
u.GetForegroundWindow.restype = W.HWND
u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
u.GetWindowTextLengthW.argtypes = [W.HWND]
u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
u.IsWindowVisible.argtypes = [W.HWND]
u.IsWindow.argtypes = [W.HWND]
u.IsIconic.argtypes = [W.HWND]
u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
u.SetForegroundWindow.argtypes = [W.HWND]
u.BringWindowToTop.argtypes = [W.HWND]
_ENUM = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)


def _title(h):
    n = u.GetWindowTextLengthW(h)
    if not n:
        return ""
    b = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, b, n + 1)
    return b.value


def _exe(h):
    pid = W.DWORD()
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    hp = k32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not hp:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = W.DWORD(260)
        if not k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        k32.CloseHandle(hp)


def browser_windows():
    """{hwnd: 標題}：看得到、有標題的瀏覽器頂層視窗"""
    out = {}

    def cb(h, _):
        if u.IsWindowVisible(h):
            t = _title(h)
            if t and _exe(h) in BROWSERS:
                out[h] = t
        return True
    u.EnumWindows(_ENUM(cb), 0)
    return out


def _to_front(h):
    """把 h 叫到前景（AttachThreadInput 借前景視窗的輸入權限；直接 SetForegroundWindow 常被 Windows 擋），回傳有沒有成功"""
    fg = u.GetForegroundWindow()
    if fg == h:
        return True
    me = k32.GetCurrentThreadId()
    other = u.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(other and other != me and u.AttachThreadInput(me, other, True))
    try:
        if u.IsIconic(h):
            u.ShowWindow(h, 9)   # SW_RESTORE
        u.BringWindowToTop(h)
        u.SetForegroundWindow(h)
    finally:
        if attached:
            u.AttachThreadInput(me, other, False)
    time.sleep(0.05)
    return u.GetForegroundWindow() == h


def _ctrl_w():
    for vk, up in ((0x11, 0), (0x57, 0), (0x57, 2), (0x11, 2)):   # Ctrl 下、W 下、W 上、Ctrl 上（KEYEVENTF_KEYUP = 2）
        u.keybd_event(vk, 0, up, 0)
        time.sleep(0.01)


class _LogTail:
    """Service.log 新寫的內容裡有沒有「Opening browser with URL」"""

    def __init__(self, path=None):
        self.path = path or SERVICE_LOG
        try:
            self.pos = self.path.stat().st_size
            self.ok = True
        except OSError:
            self.pos, self.ok = 0, False

    def opened(self):
        try:
            size = self.path.stat().st_size
        except OSError:
            return False
        if size < self.pos:   # 換新檔（舊的改名成 Service-bkup-…）
            self.pos = 0
        if size == self.pos:
            return False
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        self.pos = size
        return OPEN_LINE in data


class Guard:
    def __init__(self, log=print):
        self.log = log
        self.until = 0.0      # 這個時間之前都在看（arm 中是無限大）
        self.th = None
        self.lock = threading.Lock()

    def arm(self):
        with self.lock:
            self.until = float("inf")
            if self.th and self.th.is_alive():
                return
            self.th = threading.Thread(target=self._run, daemon=True)
            self.th.start()

    def disarm(self):
        with self.lock:
            if self.until == float("inf"):
                self.until = time.time() + GRACE

    def _run(self):
        try:
            while True:
                self._loop()
                # 迴圈離開後持鎖再看一次：這段時間 arm() 看到執行緒還活著就沒開新的，until 又變回無限大就繼續看
                with self.lock:
                    if time.time() >= self.until:
                        self.th = None
                        return
        except Exception as e:   # 擋網頁只是附加的，出錯不能讓看廣告停掉
            self.log(f"[warn] 檢查廣告開的網頁失敗：{e}")

    def _loop(self):
        tail = _LogTail()
        seen = browser_windows()           # 每個瀏覽器視窗上次看到的標題
        known = set(seen.values())         # arm 時就開著的標題（沒有 Service.log 時用）
        prev = u.GetForegroundWindow()     # 最近一次不是廣告網頁的前景視窗（關完分頁還給它）
        opened = 0.0                       # Service.log 上次寫開網頁的時間
        fresh = {}                         # 瀏覽器視窗 → (標題, 變成這個標題的時間)：log 比瀏覽器晚寫進來也認得到
        polls = 0
        while time.time() < self.until:
            time.sleep(POLL)
            polls += 1
            if tail.ok and tail.opened():
                opened = time.time()
            fg = u.GetForegroundWindow()
            recent = time.time() - opened < WAIT
            # 平常 0.5 秒才列一次視窗（省 CPU）；Service.log 剛開了網頁、或前景是瀏覽器時每次都看
            if not recent and polls % 10 and fg not in seen:
                if fg:
                    prev = fg
                continue
            now = browser_windows()
            for h, t in now.items():
                if seen.get(h) != t:
                    fresh[h] = (t, time.time())
            t = now.get(fg)
            bad = False
            if t is not None and fg in fresh and fresh[fg][0] == t and time.time() - fresh[fg][1] < WAIT:
                low = t.lower()
                play = any(m in low for m in MARKS)
                bad = (recent and (play or low.startswith(BLANK))) if tail.ok else (play and t not in known)
            if bad and u.GetForegroundWindow() != fg:   # 列視窗這段時間前景換掉了：Ctrl+W 會送到使用者的視窗
                bad = False
            if bad:
                _ctrl_w()
                self.log(f"[ad  ] 關掉廣告開的網頁「{t}」")
                opened = 0.0
                fresh.clear()
                time.sleep(0.1)
                if prev and prev != fg and u.IsWindow(prev):
                    _to_front(prev)
                now = browser_windows()
            elif fg and not (fg in fresh and time.time() - fresh[fg][1] < WAIT):
                prev = fg
            seen = now
