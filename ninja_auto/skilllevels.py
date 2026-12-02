"""
讀忍術等級（貓莊園 → 忍術 頁面）：技能樹有些卡要「那個技能的等級」夠才會出現（LV5/LV13/LV21 解鎖），
不是玩家等級。

畫面是 4 欄的卷軸格子，每格上面是技能圖示、下面是黑底白字「Lv.19」。會捲動，所以每一欄由上往下找
黑底標籤，標籤上方固定距離就是圖示（auto_skill.identify 認系列）。
這個字型的「9」「7」Windows OCR 讀不出來（Lv.19 → Lv.1），所以數字用 templates/digits/ 的樣板比對。
沒見過的數字（樣板裡沒有）會存到 logs/digits_unknown/，並回報讀不到。

座標以寬 1440 為基準（2026-12-03 Google Play 版 shots/shot_041752.png 量的）。
"""
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
DIGIT_DIR = ROOT / "templates" / "digits"
UNKNOWN_DIR = ROOT / "logs" / "digits_unknown"
COLS = [220, 552, 884, 1216]   # 4 欄的中心
TOP, BOTTOM = 560, 2150        # 格子可見範圍（上面是標題，下面是「忍術/作坊/屏障」按鈕）
ICON_DY, ICON_R = 154, 100     # 圖示中心在標籤中心上方多少、圖示半徑
GLYPH = (20, 28)               # 數字比對尺寸 (寬, 高)
DIGIT_TH = 0.75


def scaled(screen):
    k = 1440 / screen.shape[1]
    return screen if screen.shape[1] == 1440 else cv2.resize(screen, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


def _imread(p):
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def _white(c):
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 2] >= 215) & (hsv[..., 1] <= 40)).astype(np.uint8)  # 上方的米色卷軸紙 S≈55，不能算進來


def label_bands(s, x):
    """這一欄裡「黑底白字」標籤的 (上緣 y, 下緣 y)。圖示外圈的黑色墨跡也很黑，但只有十幾列高，標籤約 40 列"""
    strip = s[TOP:BOTTOM, x - 70:x + 70]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    rows = (hsv[..., 2] < 50).mean(1) > 0.45
    out, start = [], None
    for i, v in enumerate(list(rows) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if 25 <= i - start <= 70:
                out.append((TOP + start, TOP + i))
            start = None
    return out


def glyphs(label):
    """標籤裡「Lv.」後面的數字，回傳每個數字的二值圖（GLYPH 大小）"""
    m = _white(label)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    comps = sorted([st[i] for i in range(1, n) if st[i][4] >= 15], key=lambda r: r[0])
    if not comps:
        return []
    hmax = max(r[3] for r in comps)
    dot = next((j for j, r in enumerate(comps) if r[3] < 0.4 * hmax and r[2] < 0.4 * hmax), None)
    if dot is None:
        return []
    out = []
    for x, y, w, h, a in comps[dot + 1:]:
        if h < 0.6 * hmax:
            continue
        g = (m[y:y + h, x:x + w] * 255).astype(np.uint8)
        out.append(cv2.resize(g, GLYPH, interpolation=cv2.INTER_AREA))
    return out


def load_digits():
    tpl = {}
    for p in sorted(DIGIT_DIR.glob("*.png")):
        img = _imread(p)
        if img is not None:
            tpl.setdefault(p.stem.split("_")[0], []).append(img.astype(np.float32))
    return tpl


def read_digit(g, tpl):
    best, bs = "?", -1.0
    a = g.astype(np.float32)
    a = (a - a.mean()) / (a.std() + 1e-6)
    for d, imgs in tpl.items():
        for t in imgs:
            b = (t - t.mean()) / (t.std() + 1e-6)
            v = float((a * b).mean())
            if v > bs:
                best, bs = d, v
    return (best if bs >= DIGIT_TH else "?"), bs


def read_levels(screen, lib, identify, tpl=None):
    """回傳 ([(系列名, 等級或 None, 圖示相似度), ...], 讀不到的說明)"""
    s = scaled(screen)
    tpl = load_digits() if tpl is None else tpl
    out, bad = [], []
    for x in COLS:
        for y0, y1 in label_bands(s, x):
            y = y0 + 21
            if y1 >= BOTTOM - 2 or y - ICON_DY - ICON_R < TOP - 60:  # 被下面的按鈕切到、或圖示在畫面外
                continue
            icon = s[y - ICON_DY - ICON_R:y - ICON_DY + ICON_R, x - ICON_R:x + ICON_R]
            name, sim = identify(icon, lib)
            label = s[y0 - 4:y0 + 46, x - 100:x + 110]  # 標籤是毛筆刷的形狀，偵測到的下緣不穩，用上緣固定高度裁
            ds = [read_digit(g, tpl) for g in glyphs(label)]
            txt = "".join(d for d, _ in ds)
            if not ds or "?" in txt:
                UNKNOWN_DIR.mkdir(parents=True, exist_ok=True)
                cv2.imencode(".png", label)[1].tofile(str(UNKNOWN_DIR / f"{name}_{x}_{y}.png"))
                bad.append(f"{name} 的等級讀不出來（{txt or '沒有數字'}）")
                out.append((name, None, sim))
            else:
                out.append((name, int(txt), sim))
    return out, bad
