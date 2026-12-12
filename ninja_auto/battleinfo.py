"""
戰鬥中和戰鬥結束畫面上的數字，給每場紀錄用（之後訓練選卡模型的資料）。全部用 RapidOCR（ocr.read_boxes）。

戰鬥中（read_live，約 0.1 秒，主迴圈每 LIVE_EVERY 秒讀一次）：
  上方「Wave 18/20」、下面的經過時間「04:52」（往上數）、右上「第 240 關門」／陰陽之鏡「第 46 層」
結束畫面（read_end：結算、任務失敗、陰陽之鏡任務成功）：
  「忍術傷害量」每一列 = 技能圖示、這場的 Lv、總傷害；任務失敗畫面上方的「Wave 8/20」（打到第幾波）
  失敗時常疊一個「成長的TIP」把傷害量蓋住，按掉之後才讀得到，所以結束畫面要多讀幾次、留最完整的一次。

座標以寬 1440 為準，量自 logs/result/result_1212_001119_3star.jpg（結算）、logs/recent_shots/*_fail_*.jpg、
logs/recent_shots/*_battle_*.jpg（Google Play 1344x2389，2026-12-12）。
「忍術傷害量」標題用 OCR 在大範圍找，不寫死 y：陰陽之鏡的任務成功畫面沒有星星，版面可能上移。
"""
import re

import ocr

WAVE_AREA = (20, 150, 450, 1000)     # (y0, y1, x0, x1) 上方「Wave 18/20」（結束畫面也讀這塊，失敗時是暗的）
CLOCK_AREA = (150, 245, 520, 920)    # 「Wave」下面的經過時間「04:52」
WHERE_AREA = (75, 180, 1050, 1440)   # 右上「第 240 關門」／「第 46 層」
DMG_HEAD_AREA = (300, 1700, 380, 1060)  # 找「忍術傷害量」標題的範圍（結算 y≈1083；鏡的任務成功沒有星星，還沒量過，範圍放大）
DMG_ROWS_H = 620                     # 標題下面幾列：5 列約 105 一列（1131~1592）
DMG_X = (380, 1060)
DMG_ICON_DX = 56                     # 圖示中心在「Lv.4」左緣左邊這麼遠
DMG_ICON_R = 42


def _crop(s, r):
    y0, y1, x0, x1 = r
    return s[y0:y1, x0:x1]


def _wave(text):
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", text)
    if not m:
        return None
    n, total = int(m.group(1)), int(m.group(2))
    return [n, total] if 0 < n <= total <= 50 else None


def _clock(text):
    m = re.search(r"(\d{1,2})[:：](\d{2})", text)
    return int(m.group(1)) * 60 + int(m.group(2)) if m and int(m.group(2)) < 60 else None


def read_live(s):
    """s = 寬 1440 的戰鬥畫面。回傳 {"wave": [n, 共幾波], "clock": 經過秒數, "stage": 第幾關, "floor": 第幾層}，讀不到的是 None"""
    top = " ".join(t for t, _ in ocr.read_boxes(_crop(s, WAVE_AREA)))
    clk = " ".join(t for t, _ in ocr.read_boxes(_crop(s, CLOCK_AREA)))
    where = "".join(t for t, _ in ocr.read_boxes(_crop(s, WHERE_AREA))).replace(" ", "")
    st = re.search(r"第(\d+)關", where)
    fl = re.search(r"第(\d+)層", where)
    return {"wave": _wave(top), "clock": _clock(clk),
            "stage": int(st.group(1)) if st else None, "floor": int(fl.group(1)) if fl else None}


def _num(t):
    """「11,152,941,546」「69,430.972」（逗號常讀成句點）→ 整數"""
    d = re.sub(r"[^\d]", "", t)
    return int(d) if d else None


_GROUPED = re.compile(r"\d{1,3}(?:[,.]\d{3})+|\d{1,3}")  # 遊戲的傷害數字每三位一個逗號（OCR 常把逗號讀成句點）


def _lv_dmg(t):
    """一段 OCR 文字 →（Lv, 同一段裡的傷害 或 None）；不是「Lv.N」開頭回傳 (None, None)。
    飾品給的、沒升過的是「Lv.0」，0 常讀成 O。Lv 和數字中間沒有空白時，只在拆法唯一（每三位一個逗號）時才拆"""
    m = re.match(r"\s*[Ll][Vv]\s*[.,:]?\s*(.*)$", t)
    if not m:
        return None, None
    rest = m.group(1).strip().replace("O", "0").replace("o", "0")
    m2 = re.fullmatch(r"(\d{1,2})(?:\s+([\d,.]+))?", rest)
    if m2:
        return int(m2.group(1)), (_num(m2.group(2)) if m2.group(2) else None)
    rest = rest.replace(" ", "")
    ok = [k for k in (1, 2) if rest[:k].isdigit() and _GROUPED.fullmatch(rest[k:] or "x")]
    if len(ok) == 1:
        return int(rest[:ok[0]]), _num(rest[ok[0]:])
    return None, None


def read_damage(s, ident=None):
    """s = 寬 1440 的結束畫面。回傳 [{"family": 系列, "sim": 圖示相似度, "lv": 這場等級, "dmg": 總傷害}, ...]
    （照畫面由上往下）；沒看到「忍術傷害量」（被「成長的TIP」蓋住、還在動畫）回傳 None。
    ident(圖示) → (名稱, 相似度)：認技能圖示（auto_skill.identify + 圖示庫），沒給就不認"""
    y0, y1, x0, x1 = DMG_HEAD_AREA
    head = None
    for t, (bx0, by0, bx1, by1) in ocr.read_boxes(s[y0:y1, x0:x1]):
        if "傷害量" in t.replace(" ", ""):
            head = y0 + by1
            break
    if head is None:
        return None
    ry0 = head + 5
    boxes = ocr.read_boxes(s[ry0:ry0 + DMG_ROWS_H, DMG_X[0]:DMG_X[1]])
    lvs, nums = [], []
    for t, (bx0, by0, bx1, by1) in boxes:
        t2 = t.replace(" ", "")
        if "獎" in t2 or "奬" in t2:  # 到了「任務獎勵」
            break
        cy = ry0 + (by0 + by1) // 2
        lv, dmg = _lv_dmg(t)
        if lv is not None:
            lvs.append((cy, lv, DMG_X[0] + bx0))
            if dmg is not None:  # 陰陽之鏡的字比較擠：「Lv.15 4,745,184,204」常讀成同一段
                nums.append((cy, dmg))
        elif re.fullmatch(r"[\d,.]{1,20}", t2) and _num(t2) is not None:
            nums.append((cy, _num(t2)))
    rows = []
    for cy, lv, lx in lvs:
        near = [n for n in nums if abs(n[0] - cy) < 35]
        if not near:
            continue
        dmg = min(near, key=lambda n: abs(n[0] - cy))[1]
        row = {"family": None, "sim": None, "lv": lv, "dmg": dmg}
        if ident is not None:
            ix, r = lx - DMG_ICON_DX, DMG_ICON_R
            icon = s[cy - r:cy + r, ix - r:ix + r]
            if icon.shape[:2] == (2 * r, 2 * r):
                name, sim = ident(icon)
                row["family"], row["sim"] = name, round(float(sim), 3)
        rows.append(row)
    return rows or None


def read_end(s, ident=None):
    """結束畫面：{"wave": [n, 共幾波] 或 None, "damage": read_damage 的結果 或 None}"""
    top = " ".join(t for t, _ in ocr.read_boxes(_crop(s, WAVE_AREA)))
    return {"wave": _wave(top), "damage": read_damage(s, ident)}


def _selftest():
    assert _wave("Wave-20/20") == [20, 20] and _wave("Wave 8/20") == [8, 20] and _wave("Vave") is None
    assert _wave("Wave 25/20") is None
    assert _clock("04:52") == 292 and _clock("3安は1") is None
    assert _num("69,430.972") == 69430972
    assert _lv_dmg("Lv.4") == (4, None) and _lv_dmg("Lv.O") == (0, None)
    assert _lv_dmg("Lv.15 4.745.184.204") == (15, 4745184204) and _lv_dmg("Lv.O 57,222,855") == (0, 57222855)
    assert _lv_dmg("Lv.31,234") == (3, 1234)           # 只有一種拆法（「31」+「,234」不成數字）
    assert _lv_dmg("Lv.154,745,184,204") == (None, None)  # 1 或 15 都說得通：不猜
    assert _lv_dmg("任務獎勵") == (None, None)
    print("battleinfo selftest ok")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    _selftest()
    if len(sys.argv) > 1:
        import cv2
        import auto_skill as A
        lib = A.load_bar_library() + A.load_library()
        for p in sys.argv[1:]:
            raw = A.imread(p)
            s = cv2.resize(raw, None, fx=1440 / raw.shape[1], fy=1440 / raw.shape[1])
            print(p, read_live(s), read_end(s, lambda ic: A.identify(ic, lib)))
