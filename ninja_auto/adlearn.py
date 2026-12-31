"""廣告中使用者自己按的位置（ClickWatcher），和從那裡學到的關閉鈕（Learned）。

關閉鈕大多是 ✕、▶|、▶▶|、»，adbtn.py 認形狀就按得到，不用學。這裡只補認不出形狀的（例：寫字的「跳過」）：
使用者按了一次、紀錄檔或畫面證明那一下有用（adwatch.py 判斷），就存那塊 80×80 的灰階圖到 local/ad_close/，檔名裡有按的位置；
之後同一個位置又出現像的圖案就照按。

以前是拿原始灰階在畫面上方整片比（≥ 0.9）：有一張是很淡的 ✕、背景上下漸層，廣告影片裡到處都比得到，
一支廣告亂按十幾下（2026-12-25 使用者回報）。現在：
- 認得出形狀的不用樣板，由 adwatch.py 的規則決定按不按（例：Google 廣告角落的小 × 不能按，以前學過會照按）。
- 只在原本的位置比（差 NEAR 像素以內）：控制鈕是 SDK 固定畫在那裡的。
- 比之前先扣掉附近的平均亮度（同 adbtn.py），只有背景、沒有圖案的樣板永遠比不到。

別人也能用（2027-01-01 擁有者要求）：擁有者用 collect.py 把 local/ad_close/ 收進 templates/ad_close/（SHARED，進版本庫），更新後大家都有。
按鈕是用 dp 畫的，每台電腦的螢幕密度不同，大小和離角落的距離都會等比例變，所以檔名記著存的那台 1 dp 是幾像素
（_s1693 = 1.693），比的時候換算成這台的（_ratio）。
"""
import re
import threading
import time
from pathlib import Path

import cv2
import numpy as np

import adbtn
from adbtn import BASE_W

DIR = Path(__file__).resolve().parent / "local" / "ad_close"
SHARED = Path(__file__).resolve().parent / "templates" / "ad_close"   # 大家共用的，程式只讀
NAME = re.compile(r"\d+_\d+_(\d+)_(\d+)(?:_s(\d+))?")   # 日期_時間_x_y_s密度（以前存的沒有密度）
R = 40            # 樣板半邊長（80×80）
NEAR = 12         # 只比原本位置上下左右這麼多像素
HIGH = 24         # 扣平均亮度的範圍（adbtn._high 的圖形高）
TH = 0.6          # 位置固定，分數不用太高：按鈕是半透明的，底下的影片會動
# 共用的要更像才按。空心「▷|」在同一個位置，廣告播到一半會先出現「Skip video ▷|」（沒有白圓底，0.61~0.62），
# 按了會提早略過；真的那顆 0.91，換算成 0.6～2 倍密度最低 0.78
TH_SHARED = 0.75
MIN_STD = 6       # 扣掉平均亮度後標準差低於這個 = 沒有圖案，不存也不用
KEEP = 40         # 最多留幾個（舊的刪掉）
_known = {}       # 檔名 → 形狀認得出來（同一個檔只查一次）


def _box(x, y, shape):
    """按的位置那塊 80×80 的左上角（靠邊時往畫面裡移）"""
    h, w = shape[:2]
    return min(max(0, x - R), w - 2 * R), min(max(0, y - R), h - 2 * R)


def _paste(x, y, crop):
    """把樣板貼回當初的位置，其他地方是素色"""
    s = np.full((max(adbtn.TOP, y) + 2 * R, BASE_W), int(np.median(crop)), np.uint8)
    x0, y0 = _box(x, y, s.shape)
    s[y0:y0 + 2 * R, x0:x0 + 2 * R] = crop
    return cv2.cvtColor(s, cv2.COLOR_GRAY2BGR)


def _known_shape(x, y, crop, one=True):
    """adbtn 認得出這張的形狀嗎（太下面的 adbtn 不看，還是要靠樣板）。one = 只有 Mintegral 才找的「›」也算"""
    return any(abs(m.x - x) <= R and abs(m.y - y) <= R for m in adbtn.find(_paste(x, y, crop), one=one))


def _recognized(name, x, y, crop):
    """同 _known_shape（不算「›」），同一個檔只查一次"""
    if name not in _known:
        _known[name] = _known_shape(x, y, crop, one=False)
    return _known[name]


def shareable(p):
    """這張能不能給別人用（collect.py）：回傳 (能不能, 原因)"""
    v = read(p)
    if v is None:
        return False, "不是關閉鈕的樣板"
    x, y, _, t = v
    if float(adbtn._high(t.astype(np.float32), HIGH).std()) < MIN_STD:
        return False, "看不出圖案"
    if _known_shape(x, y, t):
        return False, "程式已經認得這個形狀"
    if y > adbtn.TOP or adbtn.EDGE < x < BASE_W - adbtn.EDGE:
        return False, "不在角落，換一台電腦位置就不一樣"
    return True, ""


def _gray(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)


def _match(img, x, y, t, k=1.0, th=TH):
    """樣板 t（扣過平均亮度）在 img 上 (x, y) 附近比得到嗎。回傳 (分數, x, y)，比不到回 None。
    k = 這台的按鈕是存的那台的幾倍大（t 已經縮放過，x、y 還是存的那台的）：離左右哪一邊近就從那一邊等比例算"""
    x0, y0 = _box(x, y, img.shape)
    n, near = t.shape[0], round(NEAR * max(k, 1))
    bx = round(x0 * k) if x < BASE_W / 2 else BASE_W - round((BASE_W - x0) * k)
    by = round(y0 * k)
    ax, ay = max(0, bx - near), max(0, by - near)
    a = img[ay:by + n + near, ax:bx + n + near]
    if a.shape[0] < n or a.shape[1] < n:
        return None
    _, v, _, (dx, dy) = cv2.minMaxLoc(adbtn._ncc(adbtn._high(_gray(a), HIGH * k), t))
    return (float(v), round(ax + dx + (x - x0) * k), round(ay + dy + (y - y0) * k)) if v >= th else None


def _ratio(scale, src):
    """存的那台 1 dp 是 src 像素、這台是 scale：按鈕差幾倍大。有一邊不知道、或差不到 3% 就當作一樣大"""
    k = scale / src if scale and src else 1.0
    return 1.0 if abs(k - 1) < 0.03 or not 0.3 <= k <= 3 else k


def read(p):
    """樣板檔 → (x, y, 1 dp 幾像素（不知道是 None）, 80×80 灰階)，不是樣板回 None"""
    m = NAME.match(p.name)
    t = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
    if m is None or t is None or t.shape != (2 * R, 2 * R):
        return None
    return int(m[1]), int(m[2]), int(m[3]) / 1000 if m[3] else None, t


def visible(frame, x, y, img):
    """frame 上 (x, y) 那塊的圖案，在 img 的同一個位置還看得到嗎（那塊沒有圖案也回 False）"""
    x0, y0 = _box(x, y, frame.shape)
    t = adbtn._high(_gray(frame[y0:y0 + 2 * R, x0:x0 + 2 * R]), HIGH)
    return float(t.std()) >= MIN_STD and _match(img, x, y, t) is not None


class Learned:
    def __init__(self, folder=DIR, shared=SHARED):
        self.folder, self.shared = Path(folder), Path(shared)
        self.load()

    def load(self):
        """[(檔名, 按的 x, y, 存的那台 1 dp 幾像素, 樣板)]：共用的 + 這台電腦自己記的"""
        self.items, self._fit = [], {}
        names, self._shared = [], set()   # 用共用那張的檔名
        for p in sorted(self.shared.glob("*.png")) + sorted(self.folder.glob("*.png"))[-KEEP:]:
            v = read(p)
            key = p.stem.split("_")[:4]   # 日期、時間、x、y
            if v is None or key in names:   # 自己記的已經收進共用：只用共用那張
                continue
            x, y, src, t = v
            if float(adbtn._high(t.astype(np.float32), HIGH).std()) >= MIN_STD and not _recognized(p.name, x, y, t):
                self.items.append((p.name, x, y, src, t))
                if p.parent == self.shared:
                    names.append(key)
                    self._shared.add(p.name)

    def _tpl(self, name, t, k):
        """樣板縮放成這台的大小，再扣掉平均亮度"""
        if (name, k) not in self._fit:
            n = round(2 * R * k)
            if n != 2 * R:
                t = cv2.resize(t, (n, n), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
            self._fit[name, k] = adbtn._high(t.astype(np.float32), HIGH * k)
        return self._fit[name, k]

    def find(self, img, scale=None):
        """畫面上（寬 1440）比得到的 [(分數, x, y, 檔名)]，分數高的在前。scale = 這台 1 dp 幾像素（AdLog.scale）"""
        out = []
        for name, x, y, src, t in self.items:
            k = _ratio(scale, src)
            m = _match(img, x, y, self._tpl(name, t, k), k, TH_SHARED if name in self._shared else TH)
            if m:
                out.append((round(m[0], 2), m[1], m[2], name))
        return sorted(out, reverse=True)

    def add(self, frame, x, y, scale=None):
        """存使用者按的那塊（frame = 按下那一刻的畫面、scale 同 find）。已經記過、那塊看不出按鈕（沒有圖案）的不存。回傳有沒有存"""
        if any(abs(hx - x) <= R and abs(hy - y) <= R for _, hx, hy, _ in self.find(frame, scale)):
            return False
        x0, y0 = _box(x, y, frame.shape)
        crop = cv2.cvtColor(frame[y0:y0 + 2 * R, x0:x0 + 2 * R], cv2.COLOR_BGR2GRAY)
        if float(adbtn._high(crop.astype(np.float32), HIGH).std()) < MIN_STD:
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp, n = time.strftime("%Y%m%d_%H%M%S"), 1
        dp = f"_s{round(scale * 1000)}" if scale else ""
        name = f"{stamp}_{x}_{y}{dp}.png"
        while (self.folder / name).exists():   # 同一秒記了好幾下（要按兩下才關的廣告）
            n += 1
            name = f"{stamp}_{x}_{y}{dp}_{n}.png"
        cv2.imencode(".png", crop)[1].tofile(str(self.folder / name))
        for p in sorted(self.folder.glob("*.png"))[:-KEEP]:
            try:
                p.unlink()
            except OSError:
                pass
        self.load()
        return True


class ClickWatcher:
    """廣告播放中記下使用者自己在遊戲視窗按的位置：events = [(時間, x, y, 按下那一刻的畫面)]，座標寬 1440。
    此工具的點擊是 PostMessage，不會動到滑鼠鍵的狀態，所以這裡只會看到真人的點擊"""

    def __init__(self, dev):
        self.dev, self.events = dev, []
        self.stopped = threading.Event()
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        import ctypes
        from ctypes import wintypes as W
        u = ctypes.windll.user32
        u.WindowFromPoint.restype = W.HWND
        u.WindowFromPoint.argtypes = [W.POINT]
        u.GetAncestor.restype = W.HWND
        was = False
        while not self.stopped.wait(0.02):
            down = bool(u.GetAsyncKeyState(0x01) & 0x8000)   # VK_LBUTTON
            if down and not was:
                try:
                    p = W.POINT()
                    u.GetCursorPos(ctypes.byref(p))
                    top, game = self.dev.top, self.dev.game
                    if game and u.GetAncestor(u.WindowFromPoint(p), 2) == top:   # GA_ROOT：點在遊戲視窗上
                        u.ScreenToClient(game, ctypes.byref(p))
                        r = W.RECT()
                        u.GetClientRect(game, ctypes.byref(r))
                        if 0 <= p.x < r.right and 0 <= p.y < r.bottom and r.right > 0:
                            k = adbtn.BASE_W / r.right
                            self.events.append((time.time(), int(p.x * k), int(p.y * k), self._frame()))
                except Exception:
                    pass
            was = down

    def _frame(self):
        """按下那一刻的畫面（寬 1440），拿 WGC 最新送來的那張；沒用 WGC 回 None（不學）。
        主迴圈的截圖一圈約 1 秒，拿上一張的話 ✕ 可能還沒出現，存到的只是廣告內容。
        不能呼叫 _wgc_scale（只能主迴圈的執行緒用），所以這裡只讀、自己縮放"""
        d = self.dev
        if getattr(d, "wgc_failed", True) or getattr(d, "wgc", None) is None:
            return None
        with d.wgc_lock:
            raw = d.wgc_raw
        if raw is not None:
            crop, m, size = raw
            img = cv2.warpAffine(crop, m, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                 borderMode=cv2.BORDER_REPLICATE)
        else:
            img = d.wgc_frame
        return None if img is None else adbtn.scaled(img)

    def stop(self):
        self.stopped.set()
