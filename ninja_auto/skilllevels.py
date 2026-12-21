"""
讀忍術等級（貓莊園 → 忍術 頁面）：技能樹有些卡要「那個技能的等級」夠才會出現（LV5/LV13/LV21 解鎖），
不是玩家等級。

畫面是 4 欄的卷軸格子，每格上面是技能圖示、下面是黑底白字「Lv.19」。會捲動，所以每一欄由上往下找
黑底標籤，標籤上方固定距離就是圖示。
每格是哪個系列：每個玩家這頁的排列順序都一樣（使用者說明，ORDER），所以只要算出捲到第幾列，
全部格子照順序就知道是誰；圖示相似度只用來算捲到哪。雷系圖示很像（閃電網那格對閃電網 0.41、對閃電雲 0.37，
2026-12-09 回報 Google Play 版把閃電網認成閃電雲、雷電低於門檻沒讀到），不能一格一格各自認。
排列對不上（遊戲改版加了新技能）時退回：同一個畫面每個系列只配一格（相似度高的先配），
第一名跟第二名差不到 MARGIN 的當作讀不到。
等級用 RapidOCR（ocr.read_accurate）讀：這個字型的「9」「7」Windows OCR 讀不出來（Lv.19 → Lv.1），
以前用 templates/digits/ 的數字樣板，缺 3、6 就讀不到；2026-12-04 改成 PaddleOCR 全部讀對，2026-12-05 換成 RapidOCR（同一個 PP-OCRv5 模型）。
讀不出來的標籤存到 logs/digits_unknown/，並回報讀不到。

座標以寬 1440 為基準（2026-12-03 Google Play 版 shots/shot_041752.png 量的）。
"""
import re
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
UNKNOWN_DIR = ROOT / "logs" / "digits_unknown"
COLS = [220, 552, 884, 1216]   # 4 欄的中心
TOP, BOTTOM = 560, 2150        # 格子可見範圍（上面是標題，下面是「忍術/作坊/屏障」按鈕）
ICON_DY, ICON_R = 154, 100     # 圖示中心在標籤中心上方多少、圖示半徑
ROW_DY = 454                   # 列距（shot_041752 標籤 891、1347、1799）
EDGE = [(-112, -102), (108, 118)]  # 標籤左右、格子裡還是羊皮紙的兩條（相對欄中心；標籤約 ±80，格子約 ±130）
# 忍術頁的排列（由左到右、由上到下；每個玩家都一樣）。2026-12-09 從 shot_041752（第 1~3 列）
# 和使用者回報的捲動後讀到的順序（第 3~5 列）排出來
ORDER = ["苦無", "火球", "冰矛", "雷電",
         "木頭", "太陽光線", "月光線", "冰雪監獄",
         "連鎖閃電", "隕石", "颶風", "閃電網",
         "沙暴", "龍捲風", "閃電雲", "鬼火",
         "靈魂矢", "暗影之爪", "風手裏劍"]
MIN_SIM = 0.3        # 退回一格一格認時，相似度低於這個不算
MARGIN = 0.08        # 退回一格一格認時，第一名要贏第二名多少才算
ORDER_MARGIN = 0.04  # 照排列：最好的捲動位置平均相似度要贏第二好的多少
ORDER_BAD = 0.25     # 照排列：某格排到的系列比它最像的系列低這麼多（而且最像的 ≥ 0.5）= 排列對不上


def scaled(screen):
    k = 1440 / screen.shape[1]
    return screen if screen.shape[1] == 1440 else cv2.resize(screen, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


def label_bands(s, x):
    """這一欄裡「黑底白字」標籤的 (上緣 y, 下緣 y)。圖示外圈的黑色墨跡也很黑，但只有十幾列高，標籤約 40 列。
    列與列之間的木架也是暗的、高度也像標籤（Google Play 1344x2389 畫面木架約 70 列，被當成標籤），
    但木架整排都暗，標籤兩旁還是格子的羊皮紙：左右 EDGE 那兩條是暗的列不算"""
    v = cv2.cvtColor(s[TOP:BOTTOM], cv2.COLOR_BGR2HSV)[..., 2]
    rows = (v[:, x - 70:x + 70] < 50).mean(1) > 0.45
    for a, b in EDGE:
        rows &= (v[:, x + a:x + b] < 50).mean(1) < 0.5
    out, start = [], None
    for i, v in enumerate(list(rows) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if 25 <= i - start <= 70:
                out.append((TOP + start, TOP + i))
            start = None
    return out


LV_RE = re.compile(r"(?:[Ll][Vv]\.?|^\D{0,2})(\d+)$")   # 後面要整段都是數字：「Lv.1b」不能當成 1
MAX_LV = 30          # 忍術最高等級（遊戲提高上限時要跟著改）


def only_glyphs(label):
    """標籤 → 只留白字、其他全黑的灰階圖。標籤右邊是鋸齒狀的筆刷，縫隙露出的羊皮紙緊貼最後一個數字，
    OCR 會把它當成多一個數字（2026-12-22 回報：Lv.21 → Lv.213）。白字飽和度約 0、四周都是黑的；
    羊皮紙飽和度約 57~70，而且連到圖的邊緣"""
    hsv = cv2.cvtColor(label, cv2.COLOR_BGR2HSV)
    h, w = label.shape[:2]
    n, lab, st, _ = cv2.connectedComponentsWithStats(((hsv[..., 1] < 40) & (hsv[..., 2] > 90)).astype(np.uint8))
    keep = np.zeros((h, w), np.uint8)
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        if area >= 20 and x > 0 and y > 0 and x + bw < w and y + bh < h:
            keep[lab == i] = 1
    keep = cv2.dilate(keep, np.ones((3, 3), np.uint8))   # 筆畫邊緣的灰色也留著，字才不會變細
    return np.where((keep > 0) & (hsv[..., 1] < 40), hsv[..., 2], 0).astype(np.uint8)


def parse_level(text):
    """OCR 讀到的字 → 等級；沒有數字、或不在 1～MAX_LV（一定是讀錯）回 None，不猜"""
    m = LV_RE.search(text.replace(" ", ""))
    lv = int(m.group(1)) if m else 0
    return lv if 1 <= lv <= MAX_LV else None


def read_label(label):
    """標籤 → (等級, 讀到的字)，讀不到 (None, 最後讀到的字)。原尺寸讀不到再放大 2 倍讀一次"""
    import ocr
    clean, seen = cv2.cvtColor(only_glyphs(label), cv2.COLOR_GRAY2BGR), ""
    for k in (1, 2):
        img = clean if k == 1 else cv2.resize(clean, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        for t in ocr.read_accurate(img):
            lv = parse_level(t)
            if lv is not None:
                return lv, t
            seen = t or seen
    return None, seen


def tiles(s):
    """畫面上完整的格子：[(欄 0~3, 標籤中心 y, 圖示, 標籤)]"""
    out = []
    for c, x in enumerate(COLS):
        for y0, y1 in label_bands(s, x):
            y = y0 + 21
            if y1 >= BOTTOM - 2 or y - ICON_DY - ICON_R < TOP - 60:  # 被下面的按鈕切到、或圖示在畫面外
                continue
            icon = s[y - ICON_DY - ICON_R:y - ICON_DY + ICON_R, x - ICON_R:x + ICON_R]
            label = s[y0 - 4:y0 + 46, x - 100:x + 110]  # 標籤是毛筆刷的形狀，偵測到的下緣不穩，用上緣固定高度裁
            out.append((c, y, icon, label))
    return out


def by_order(pos, scores):
    """pos = [(欄, 畫面上第幾列)]、scores = 每格 {系列: 相似度}。
    回傳 (每格的系列, 說明)；排列對不上回傳 (None, 原因)"""
    if not any(scores):  # 技能圖示庫是空的（skills/ 沒有圖）：沒得比，別往下算（max 空的會出錯）
        return None, "沒有技能圖示可以比（skills 資料夾是空的？）"
    fits = []
    for k in range((len(ORDER) + 3) // 4):
        idx = [(k + r) * 4 + c for c, r in pos]
        if all(i < len(ORDER) for i in idx):
            fits.append((sum(sc.get(ORDER[i], 0.0) for i, sc in zip(idx, scores)) / len(idx), k, idx))
    if not fits:
        return None, "格子比排列還多"
    fits.sort(reverse=True)
    best, k, idx = fits[0]
    if len(fits) > 1 and best - fits[1][0] < ORDER_MARGIN:
        return None, f"分不出捲到第 {k + 1} 列還是第 {fits[1][1] + 1} 列（{best:.2f} / {fits[1][0]:.2f}）"
    for i, sc in zip(idx, scores):
        top, v = max(sc.items(), key=lambda kv: kv[1], default=(None, 0.0))
        if v >= 0.5 and v - sc.get(ORDER[i], 0.0) > ORDER_BAD:
            return None, f"排第 {i + 1} 格的應該是{ORDER[i]}，圖示卻很像{top}（{v:.2f}）"
    return [ORDER[i] for i in idx], f"照排列，捲到第 {k + 1} 列"


def one_each(scores):
    """退回的做法：每個系列只配一格（相似度高的先配），第一名跟第二名差不到 MARGIN、或低於 MIN_SIM 的當作讀不到。
    回傳每格的 (系列或 None, 說明)"""
    pairs = sorted(((v, i, f) for i, sc in enumerate(scores) for f, v in sc.items()), reverse=True)
    got, used = {}, set()
    for v, i, f in pairs:
        if i not in got and f not in used:
            got[i] = f
            used.add(f)
    out = []
    for i, sc in enumerate(scores):
        f = got.get(i)
        if f is None or sc[f] < MIN_SIM:
            out.append((None, "圖示認不出來"))
            continue
        rival = max(((g, v) for g, v in sc.items() if g not in used),  # 別格配走的不算對手
                    key=lambda kv: kv[1], default=(None, 0.0))
        if sc[f] - rival[1] < MARGIN:
            out.append((None, f"圖示分不出是{f}還是{rival[0]}（{sc[f]:.2f} / {rival[1]:.2f}）"))
        else:
            out.append((f, ""))
    return out


def read_levels(screen, score):
    """score(圖示) → {系列: 相似度}。
    回傳 ([(系列或 None, 等級或 None)], 讀不到的說明, 怎麼認的)"""
    s = scaled(screen)
    ts = tiles(s)
    if not ts:
        return [], [], ""
    y0 = min(y for _, y, _, _ in ts)
    ts.sort(key=lambda t: (round((t[1] - y0) / ROW_DY), t[0]))  # 跟遊戲畫面一樣由左到右、由上到下（log 照這個順序）
    scores = [score(icon) for _, _, icon, _ in ts]
    names, how = by_order([(c, round((y - y0) / ROW_DY)) for c, y, _, _ in ts], scores)
    if names:
        named = [(n, "") for n in names]
    else:
        how = f"排列對不上（{how}），改成一格一格認"
        named = one_each(scores)
    out, bad = [], []
    for (c, y, _, label), (name, why) in zip(ts, named):
        if name is None:
            bad.append(f"第 {c + 1} 欄 y={y} {why}")
            out.append((None, None))
            continue
        lv, txt = read_label(label)
        if lv is None:
            UNKNOWN_DIR.mkdir(parents=True, exist_ok=True)
            cv2.imencode(".png", label)[1].tofile(str(UNKNOWN_DIR / f"{name}_{COLS[c]}_{y}.png"))
            bad.append(f"{name} 的等級讀不出來（{txt or '沒有數字'}）")
        out.append((name, lv))
    return out, bad, how
