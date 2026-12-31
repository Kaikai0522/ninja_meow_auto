"""認出廣告疊在畫面角落的控制鈕：✕（關閉）、▶|（下一段）、▶▶|、»（略過）。只看畫面，不點擊。

為什麼用圖形比、不用截圖樣板比：
- 關閉鈕是廣告 SDK 用 Android 的 dp 畫的，大小跟著模擬器的螢幕密度變（152 dpi 時 Meta 的「▶|」高 27 像素，
  密度高的電腦 42 像素），底下又是一直在動的影片。拿某一次截到的 80×80 像素去比，換個背景或密度就比不到，
  背景剛好像的地方（例：上下漸層）反而比得到。
- 按鈕的形狀固定，所以用畫出來的標準圖形，各種大小都比一次；比之前先扣掉附近的平均亮度（高通），漸層、底色都沒影響。
- 控制鈕一定在左上角、右上角，畫面中間像 ✕ 的東西是廣告內容。
- ✕ 是單色的（白、黑、灰）。廣告裡遊戲畫面的「⚔」形狀很像 ✕（0.85），但刀柄是黃色的。

單一個「›」（Mintegral 的下一頁）形狀太簡單，廣告內容、「»」裡都比得到，所以要 find(one=True) 才找。

find() 回傳 Mark 的清單，座標都是寬 1440。
"""
from collections import namedtuple

import cv2
import numpy as np

from scaling import BASE_W, scaled  # noqa: F401（adlearn、ads 從這裡拿）

# kind = "x"／"next"（▶|）／"skip"（▶▶|）／"ff"（»）／"one"（›）；size = 圖形的高；score = 跟標準圖形的相似度；light = 亮的圖形（白 ✕）或暗的（黑 ✕）；
# contrast = 圖形和旁邊的平均亮度差
Mark = namedtuple("Mark", "kind x y size score light contrast")

SIZES = (13, 15, 17.3, 20, 23, 26.5, 30.5, 35, 40, 46, 53, 61, 70)   # 圖形的高（寬 1440 座標），相鄰差 15%
COARSE, FINE = 16, 32     # 先縮成高 16 像素粗找，再用高 32 像素細比
COARSE_TH = 0.62
MAX_FINE = 12
TH = 0.80                 # 細比的門檻
MIN_CONTRAST = 14         # 跟旁邊的亮度差低於這個當作雜訊
FLAT = 3                  # 一塊的灰階標準差低於這個 = 平的
CHROMA, COLORED = 30, 0.1 # ✕ 裡超過這麼多比例的像素有顏色（RGB 最大最小差 > 30）= 廣告內容。真的 ✕ 都是 0，⚔ 是 0.19～0.21
EDGE, TOP = 320, 420      # 只看離左右邊、上邊這麼近的（密度高的電腦，按鈕離邊也比較遠）
REACH = 15                # 按鈕離邊最多是圖形高度的幾倍（小圖形只會貼著角落）


def _shape(kind, h, thick=0.14, ss=8):
    """標準圖形的遮罩（0～1，抗鋸齒），高 h。回傳 (遮罩, 四周留白)"""
    H = h * ss
    if kind == "x":
        W = H
        m = np.zeros((H, W), np.uint8)
        t = max(1, round(thick * H))
        r = t // 2
        cv2.line(m, (r, r), (W - 1 - r, H - 1 - r), 255, t)
        cv2.line(m, (W - 1 - r, r), (r, H - 1 - r), 255, t)
    elif kind in ("ff", "one"):
        # 量自實機：寬/高 1.27，線粗 0.2，兩個「>」相隔 0.68；單一個「›」的形狀一樣
        n = 2 if kind == "ff" else 1
        t = round(0.19 * H)
        r, step, tip = t // 2, round(0.67 * H), round(0.52 * H)
        W = (n - 1) * step + tip + t // 2
        m = np.zeros((H, W), np.uint8)
        for i in range(n):
            x = i * step
            cv2.polylines(m, [np.int32([[x + r, r], [x + tip - r // 2, H // 2], [x + r, H - 1 - r]])], False, 255, t)
    else:
        # 量自實機：▶| 寬/高 0.88（三角形佔 0.76、直線 0.19），▶▶| 寬/高 1.87
        tri, bar = round(0.76 * H), round(0.17 * H)
        n = 1 if kind == "next" else 2
        step = round(0.86 * H)
        W = tri + (n - 1) * step + round(bar * 0.6)
        m = np.zeros((H, W), np.uint8)
        for i in range(n):
            x = i * step
            cv2.fillPoly(m, [np.int32([[x, 0], [x, H - 1], [x + tri, H // 2]])], 255)
        m[:, W - bar:] = 255
    pad = round(0.3 * H)
    m = np.pad(m, pad)
    k = 1 / ss
    return cv2.resize(m, (round(m.shape[1] * k), round(m.shape[0] * k)), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def _high(g, h):
    """扣掉附近的平均亮度（範圍約圖形高的 1.8 倍）：漸層、底色不同都變成一樣"""
    k = int(h * 1.8) | 1
    return g - cv2.blur(g, (k, k), borderType=cv2.BORDER_REPLICATE)


def _tpl(kind, h, thick):
    m = _shape(kind, h, thick)
    big = np.pad(m, h * 2)          # 高通要看到圖形外面的底色，四周先補再切回來
    return _high(big, h)[h * 2:-h * 2, h * 2:-h * 2], m


VARIANTS = {COARSE: (("x", 0.14), ("next", 0), ("skip", 0), ("ff", 0), ("one", 0)),   # 粗找只要一種粗細
            FINE: (("x", 0.10), ("x", 0.20), ("next", 0), ("skip", 0), ("ff", 0), ("one", 0))}
_T = {}


def _templates(h):
    if h not in _T:
        _T[h] = [(kind, *_tpl(kind, h, t)) for kind, t in VARIANTS[h]]
    return _T[h]


def _corner(g, side, size):
    """角落那塊（灰階）和它左上角的座標；小圖形只看貼著角落的一小塊"""
    w = int(min(EDGE, REACH * size))
    h = int(min(TOP, REACH * size))
    x0 = 0 if side == "left" else g.shape[1] - w
    return g[:h, x0:x0 + w], x0


def _peaks(r, th, dist, most=6):
    """r 裡 ≥ th 的峰值 [(分數, x, y)]，彼此至少隔 dist"""
    out, r = [], r.copy()
    while len(out) < most:
        _, v, _, (x, y) = cv2.minMaxLoc(r)
        if v < th:
            break
        out.append((v, x, y))
        cv2.rectangle(r, (x - dist, y - dist), (x + dist, y + dist), -1, -1)
    return out


def _ncc(img, t):
    """相似度圖。整塊幾乎同一個亮度的地方（純黑、純白底）算出來的分數是捨入誤差，一律當 0"""
    r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
    k = (t.shape[1], t.shape[0])
    mean = cv2.blur(img, k, anchor=(0, 0), borderType=cv2.BORDER_REPLICATE)
    var = cv2.blur(img * img, k, anchor=(0, 0), borderType=cv2.BORDER_REPLICATE) - mean * mean
    r[var[:r.shape[0], :r.shape[1]] < FLAT ** 2] = 0
    return r


def _fine(g, kind, cx, cy, size):
    """在 (cx, cy) 附近用高 FINE 的標準圖形細比，大小上下各試 12%。回傳 Mark（分數可能不夠），比不了回 None"""
    best = None
    for s in (size * 0.88, size * 0.94, size, size * 1.06, size * 1.13):
        k = FINE / s
        r = int(size * 2.2)
        x0, y0 = max(0, int(cx) - r), max(0, int(cy) - r)
        a = g[y0:int(cy) + r, x0:int(cx) + r]
        if min(a.shape) < 8:
            continue
        # 靠邊的按鈕：邊界外補上邊緣的顏色，不然樣板放不下
        pad = int(size * 0.8)
        a = cv2.copyMakeBorder(a, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        a = cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
        hi = _high(a, FINE)
        for knd, t, m in _templates(FINE):
            if knd != kind or hi.shape[0] < t.shape[0] or hi.shape[1] < t.shape[1]:
                continue
            r_ = _ncc(hi, t)
            mn, mx, pn, px = cv2.minMaxLoc(r_)
            for v, (x, y), light in ((mx, px, True), (-mn, pn, False)):
                if best is None or v > best.score:
                    win = a[y:y + t.shape[0], x:x + t.shape[1]]
                    c = float(win[m > 0.9].mean() - win[m < 0.05].mean())
                    best = Mark(kind, round(x0 - pad + (x + t.shape[1] / 2) / k), round(y0 - pad + (y + t.shape[0] / 2) / k),
                                round(s), round(float(v), 3), light, round(abs(c)))
    return best


def _colored(img, m):
    """✕ 本身有顏色的比例（▶▶| 是半透明的，底下的影片會透上來，不看）"""
    if m.kind != "x":
        return 0.0
    t = _shape(m.kind, m.size, 0.2)
    x0, y0 = round(m.x - t.shape[1] / 2), round(m.y - t.shape[0] / 2)
    a = img[max(0, y0):y0 + t.shape[0], max(0, x0):x0 + t.shape[1]].astype(np.int16)
    t = t[max(0, -y0):, max(0, -x0):][:a.shape[0], :a.shape[1]]
    on = t > 0.5
    return float(((a.max(2) - a.min(2))[on] > CHROMA).mean()) if on.any() else 0.0


def find(img, sizes=SIZES, th=TH, one=False):
    """img = 寬 1440 的畫面（BGR）。回傳角落的控制鈕 [Mark]，分數高的在前。one = 也找單一個「›」"""
    g = cv2.cvtColor(img[:TOP], cv2.COLOR_BGR2GRAY).astype(np.float32)
    rough = []
    for size in sizes:
        k = COARSE / size
        for side in ("left", "right"):
            a, x0 = _corner(g, side, size)
            pad = int(size * 0.7)
            b = cv2.copyMakeBorder(a, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
            b = cv2.resize(b, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR if k > 1 else cv2.INTER_AREA)
            hi = _high(b, COARSE)
            for kind, t, _ in _templates(COARSE):
                if kind == "one" and not one:
                    continue
                if hi.shape[0] < t.shape[0] or hi.shape[1] < t.shape[1]:
                    continue
                r = np.abs(_ncc(hi, t))
                for v, x, y in _peaks(r, COARSE_TH, COARSE // 2, 4):
                    rough.append((v, kind, x0 - pad + (x + t.shape[1] / 2) / k, (y + t.shape[0] / 2) / k - pad, size))
    out = []
    for v, kind, cx, cy, size in sorted(rough, reverse=True):
        # 同一個地方、大小差不多的已經細比過就不用再比；粗找分數高的先比，比 MAX_FINE 個就夠
        if any(o[0] == kind and abs(o[1] - cx) < size * 0.6 and abs(o[2] - cy) < size * 0.6 and 0.7 < o[3] / size < 1.4 for o in out):
            continue
        out.append((kind, cx, cy, size, _fine(g, kind, cx, cy, size)))
        if len(out) >= MAX_FINE:
            break
    marks = [m for *_, m in out if m and m.score >= th and m.contrast >= MIN_CONTRAST and _colored(img, m) <= COLORED]
    keep = []
    for m in sorted(marks, key=lambda m: -m.score):   # 同一顆只留分數最高的
        if all(abs(m.x - o.x) > max(m.size, o.size) * 0.7 or abs(m.y - o.y) > max(m.size, o.size) * 0.7 for o in keep):
            keep.append(m)
    return keep
