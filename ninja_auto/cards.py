"""
技能卡資料庫：每一張「實際的卡」（名稱 + 等級 + 效果）一筆紀錄

判斷是不是同一張卡：
  1. 圖示要屬於同一個技能系列（auto_skill.identify）
  2. 同系列裡，比對卡片上的文字筆畫（標題+效果）和等級區域，允許幾個像素的位移
文字用 Windows OCR 讀出來當作顯示用的標籤（OCR 可能漏字，但卡片本身的圖會完整保存）
"""
import threading
import time
from pathlib import Path

import cv2
import numpy as np

import localdata

ROOT = Path(__file__).resolve().parent
CARD_DIR = ROOT / "cards"           # 共用的卡片（版本庫，只讀）；本機新增的在 local/cards/（localdata.Store）
INDEX = CARD_DIR / "index.json"

W, H = 430, 986          # 比對用的卡片尺寸
TITLE_Y = (0, 120)       # 標題區
DESC_Y = (520, 986)      # 效果說明區（等級不比對：名稱和效果一樣就算同一張卡）
SHIFT = 4                # 文字裁到外框、縮成一樣大後還允許位移的像素（以前沒裁外框時是 16）
EDGE = 30                # 碰到左右這麼多像素內的筆畫是卡框，不算文字
ASPECT_TOL = 0.12        # 兩邊文字外框的長寬比差在這個（log 比）內才拉成一樣大比；超過改成等比縮放、整塊找最佳對齊再比
SPECK_R = 7              # 離其他筆畫超過這麼多像素的一小團（大招卡的閃光）…
SPECK_PX = 60            # …筆畫少於這個像素就不算文字，免得把文字外框撐大
SCALE_RANGE = (0.8, 1.25)  # 等比縮放比對只試這個倍率內的（_norm_iou）
BOUND_MIN = 0.6          # 兩邊筆畫數量比（IoU 的上限）低於這個就不滑動比了：比所有門檻（最低 0.75）都低
DESC_TH = 0.80           # 效果文字 IoU 門檻（同卡 ≥0.88，鏡↔任務的同卡 0.81~0.85；不同卡 ≤0.69，效果像的衝擊強化/爆炸強化 0.82 靠標題分開）
TITLE_TH = 0.84          # 標題 IoU 門檻；低於這個再用 OCR 標題確認（同卡 0.84~0.88 也有：解析度/雷電↔電腦版不同時；不同卡且效果像的最高 0.72）
DESC_OCR_TH = 0.75       # 效果 IoU 差一點（0.75~0.80）時，OCR 的標題和效果文字都完全一樣也算同一張（1440 寬舊截圖 vs 1080 放大後的筆畫粗細不同，同卡曾只有 0.796）
TITLE_OCR_TH = 0.80      # OCR 標題相似度門檻
TITLE_NOOCR_TH = 0.80    # OCR 讀不出標題（例如「增幅沙暴範圍」）時，標題 IoU 至少要這樣（同卡 0.82~0.88，衝擊強化/爆炸強化 0.72）
TITLE_DIFF_TH = 0.70       # 糊的卡比對時，OCR 標題相似度低於這個就是不同的卡（_title_alike）
LEVEL_Y = (430, 520)     # 等級區（New 是黃字，1»2 是白字＋綠字）
NEW_TH = 0.01            # 等級區黃色比例 ≥ 這個 = New（New 卡 ≥0.044，其他卡 0）
OCC_TH = 0.08           # 卡片上最大一塊亮白色區塊佔的比例 ≥ 這個 = 被別的東西蓋住（模擬器音量面板 0.11，正常卡 ≤ 0.042）

_lock = threading.Lock()
SOFT_RATIO = 3             # 兩張卡的清晰度差這麼多倍以上 = 一張清晰一張糊，把清晰的糊化再比一次（compare）
SOFT_SIGMA = 1.5           # 糊化的程度（高斯 sigma）。2026-12-28 資料庫 10 組一清晰一糊的同卡：標題 0.82~0.88 → 0.86~0.92、
                           # 效果 0.77~0.82 → 0.82~0.89；不同卡也可能變高（黑暗崩壞增幅／擴散
                           # 0.83/0.81 → 0.84/0.86），所以還要看標題文字和數字（連鎖火球 +1／+2 效果 0.79，離門檻很近）
_NO_TEXT = np.zeros((1, 1), np.uint8)


def _imread(p):
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)


def _imwrite(p, img):
    cv2.imencode(".png", img)[1].tofile(str(p))


class Masks(tuple):
    """一張卡比對用的東西：(標題遮罩, 效果遮罩, 是不是 New 卡)，另外 ult = 是不是角色大招卡、sharp = 清晰度。
    糊化後的遮罩（soft）和效果裡的數字（numbers）要用到才算；load() 回傳卡圖，資料庫的卡到時再讀檔，不把圖都留在記憶體"""

    def __new__(cls, parts, load=None, ult=False, sharp=0.0):
        self = super().__new__(cls, parts)
        self.load, self.ult, self.sharp = load, ult, sharp
        self._soft = self._numbers = None
        return self

    def soft(self):
        if self._soft is None:
            self._soft = _text_masks(cv2.GaussianBlur(cv2.resize(self.load(), (W, H), interpolation=cv2.INTER_AREA),
                                                      (0, 0), SOFT_SIGMA))
        return self._soft

    def numbers(self):
        """效果文字裡的數字（RapidOCR）；讀不到字回傳 None"""
        if self._numbers is None:
            self._numbers = (_read_numbers(self.load()),)
        return self._numbers[0]


_EMPTY_MASKS = Masks((_NO_TEXT, _NO_TEXT, False))


def _masks(card, load=None):
    """整張卡比對用的 Masks。load = 之後要卡圖時怎麼拿（不給就直接留著這張圖）"""
    g = cv2.cvtColor(cv2.resize(card, (W, H), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return Masks(_text_masks(card), load or (lambda: card), is_ult_card(card),
                 float(cv2.Laplacian(g[:900], cv2.CV_64F).var()))


def _text_masks(card):
    """白色文字筆畫的二值遮罩，各自裁到文字外框：(標題, 效果, 是不是「獲得X」的 New 卡)。
    裁到外框再比（card_similarity 縮成一樣大）就不受卡片裁切的大小、位置影響：
    陰陽之鏡的卡比任務的小約 17%，照比例裁還差 1.5%，同卡的標題/效果 IoU 就只剩 0.73/0.70"""
    c = cv2.resize(card, (W, H), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] >= 170) & (hsv[..., 1] <= 70)).astype(np.uint8)
    lv = hsv[LEVEL_Y[0]:LEVEL_Y[1]]
    new = ((lv[..., 0] >= 20) & (lv[..., 0] <= 35) & (lv[..., 1] >= 150) & (lv[..., 2] >= 180)).mean() >= NEW_TH
    return (_crop_text(_drop_specks(_title_line(m[TITLE_Y[0]:TITLE_Y[1]]))),
            _crop_text(_drop_specks(_desc_text(m[LEVEL_Y[0]:DESC_Y[1]]))), bool(new))


def _text_only(m, top=6, center_from=None):
    """去掉卡框：碰到區域上緣（y ≤ top）、左右 EDGE 像素內，或很高的元件（卡框的直線、圓角）；太小的雜點也去掉。
    center_from = 只留中心在這一列以下的元件（整個留，不會被區域邊界切一半）"""
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    keep = np.zeros(n, bool)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        keep[i] = (a >= 12 and y > top and x >= EDGE and x + w <= m.shape[1] - EDGE and h <= 80
                   and (center_from is None or y + h / 2 >= center_from))
    return keep[lab].astype(np.uint8)


def _desc_text(m):
    """效果文字。m 從等級區上緣（LEVEL_Y[0]）切到卡片底，元件中心在 DESC_Y[0] 以下的才算效果：
    裁切上下偏了幾十像素，第一行字也不會被切一半或整行丟掉，等級區的字（1»2、大招名）也不會被算進來
    （實測等級字中心約 y 470、效果第一行中心 ≥ 578，兩邊離 520 都有 50 像素）"""
    return _text_only(m, top=-1, center_from=DESC_Y[0] - LEVEL_Y[0])


def _drop_specks(m):
    """去掉離其他筆畫很遠的一小團（大招卡會閃的光點、特效殘影）：只要多一個點，文字外框就被撐大、整塊縮放跑掉"""
    k = 2 * SPECK_R + 1
    n, lab = cv2.connectedComponents(cv2.dilate(m, np.ones((k, k), np.uint8)))
    if n <= 2:
        return m
    px = np.bincount(lab[m > 0], minlength=n)
    keep = px >= SPECK_PX
    keep[0] = False
    if not keep.any():
        return m
    return (keep[lab] & (m > 0)).astype(np.uint8)


def _title_line(m):
    """標題只有一行：用夠高的元件（字）的上下緣中位數找出文字列，只留整個落在這一列的元件，
    卡框的橫線（合成卡標題下緣）、跨進來的直線才去得乾淨"""
    m = _text_only(m)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    tall = [i for i in range(1, n) if st[i][3] >= 15]
    if not tall:
        return m
    top = np.median([st[i][1] for i in tall])
    bot = np.median([st[i][1] + st[i][3] for i in tall])
    pad = 0.25 * (bot - top)
    keep = np.zeros(n, bool)
    for i in range(1, n):
        keep[i] = st[i][1] >= top - pad and st[i][1] + st[i][3] <= bot + pad
    return keep[lab].astype(np.uint8)


def _crop_text(m):
    ys, xs = np.nonzero(m)
    if len(xs) < 30:
        return _NO_TEXT
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _norm_iou(a, b):
    """兩塊裁到外框的文字比 IoU，取下面幾種比法最高的：
    - 長寬比差在 ASPECT_TOL 內：縮成一樣大（兩邊的平均），±SHIFT 像素內對齊
    - 照寬、照高等比縮放，整塊滑動找最佳對齊：外框只有一邊被撐大（字旁邊的閃光點、多一行字、一邊有字被切掉）時，
      拉成一樣大會讓整塊字變形、分數掉很多；等比縮放只扣多出來的那些筆畫。
      長寬比差很多也不直接當 0，手動合併的候選排序（similar）才排得出來
    不可能是同一段字的不比（省時間，查卡在點擊前）：等比縮放倍率超出 SCALE_RANGE（卡片都先縮成 430 寬了，
    同卡的字大小差不到這麼多），或兩邊筆畫數量差太多、IoU 上限（少的/多的）< BOUND_MIN"""
    sa, sb = int(a.sum()), int(b.sum())
    if sa < 30 and sb < 30:
        return 1.0
    if sa < 30 or sb < 30:
        return 0.0
    (ha, wa), (hb, wb) = a.shape, b.shape
    best = 0.0
    if abs(np.log((wa / ha) / (wb / hb))) <= ASPECT_TOL:
        size = ((wa + wb) // 2, (ha + hb) // 2)
        best = _iou(_fit(a, size), _fit(b, size))
    for s in sorted({wa / wb, ha / hb}, key=lambda s: abs(np.log(s))):
        if not SCALE_RANGE[0] <= s <= SCALE_RANGE[1]:
            continue
        bs = _fit(b, (max(1, round(wb * s)), max(1, round(hb * s))))
        n = int(bs.sum())
        bound = min(sa, n) / max(sa, n, 1)
        if bound >= BOUND_MIN and bound > best:
            best = max(best, _iou(a, bs, d=None))
    return best


def _fit(m, size):
    """二值遮罩縮放成 size (寬, 高)"""
    return (cv2.resize(m * 255, size, interpolation=cv2.INTER_AREA) >= 128).astype(np.uint8)


def _iou(a, b, d=SHIFT):
    """先找最佳對齊（交集最大），再算筆畫的 交集/聯集。d = 允許位移的像素；None = 大小不同時整塊滑動"""
    sa, sb = int(a.sum()), int(b.sum())
    if sa < 30 and sb < 30:
        return 1.0
    if sa < 30 or sb < 30:
        return 0.0
    if d is None:
        d = max(SHIFT, abs(a.shape[0] - b.shape[0]), abs(a.shape[1] - b.shape[1]))
    pa = _pad(a, b.shape, d).astype(np.float32)
    bf = b.astype(np.float32)
    if d > 2 * SHIFT:  # 滑動範圍大：先在 1/4 解析度找大概的位置，再到原解析度在附近細找
        f = 4
        small = lambda m: cv2.resize(m.astype(np.float32), (max(1, m.shape[1] // f), max(1, m.shape[0] // f)),
                                     interpolation=cv2.INTER_AREA)
        b4 = small(b)
        d4 = d // f + 1
        _, _, _, (x4, y4) = cv2.minMaxLoc(cv2.matchTemplate(_pad(small(a), b4.shape, d4), b4, cv2.TM_CCORR))
        r = f + SHIFT
        x, y = (x4 - d4) * f + d, (y4 - d4) * f + d
        x0, x1 = np.clip((x - r, x + r), 0, pa.shape[1] - b.shape[1])
        y0, y1 = np.clip((y - r, y + r), 0, pa.shape[0] - b.shape[0])
        pa = pa[y0:y1 + b.shape[0], x0:x1 + b.shape[1]]
    inter = int(round(cv2.minMaxLoc(cv2.matchTemplate(pa, bf, cv2.TM_CCORR))[1]))
    return inter / max(1, sa + sb - inter)


def _pad(a, shape, d):
    """a 放在一塊夠 shape 大小的東西在 ±d（大小不同時再加上差距）內滑動的空白畫布上"""
    pa = np.zeros((max(a.shape[0], shape[0]) + 2 * d, max(a.shape[1], shape[1]) + 2 * d), a.dtype)
    pa[d:d + a.shape[0], d:d + a.shape[1]] = a
    return pa


def card_similarity(ma, mb):
    """回傳 (標題 IoU, 效果 IoU)。兩邊都沒有效果文字時效果算 0：空白對空白不是「一樣」，是沒東西可比
    （2026-12-26 誤併：重型冰矛、穿透強化都是彈出動畫中壓扁的卡，標題區截到圖示圓底的上緣也有 0.88）"""
    if ma[1].sum() < 30 and mb[1].sum() < 30:
        return _norm_iou(ma[0], mb[0]), 0.0
    return _norm_iou(ma[0], mb[0]), _norm_iou(ma[1], mb[1])


def half_open(card, masks=None):
    """卡片還在彈出動畫、被壓扁的半成品：效果區是空的（每張正常的卡都有效果文字）。
    這種的不存成新卡，圖示也壓扁了，不能當參考圖"""
    return int((masks or _masks(card))[1].sum()) < 30


def _title_ok(title, stored, t):
    """標題 IoU 不夠時的確認：OCR 標題相似；任一邊 OCR 讀不出字時退回看標題 IoU"""
    if not title or not stored:
        return t >= TITLE_NOOCR_TH
    return _text_ratio(title, stored) >= TITLE_OCR_TH


def _title_alike(a, b):
    """兩個 OCR 標題像不像同一個；有一邊讀不到就不算（寧可多存一筆，也不要併錯）。糊化後筆畫黏在一起，標題 IoU 會變高（黑暗崩壞增幅／擴散 0.83 → 0.86），
    要再看字：這兩個 0.67；同一個標題錯一個字（鬼火爆發／鬼火爆髮）0.75"""
    return _text_ratio(a, b) >= TITLE_DIFF_TH


def _text_ratio(a, b):
    import difflib
    return difflib.SequenceMatcher(None, a or "", b or "").ratio() if (a and b) else 0.0


def _same_text(a, b):
    """兩份 OCR 結果（標題、效果）是不是完全一樣（空的不算）"""
    norm = lambda x: "".join((x or "").split())
    return all(norm(a.get(k)) and norm(a.get(k)) == norm(b.get(k)) for k in ("title", "desc"))


def judge(t, d, read, stored, loose=True, new=False):
    """標題 IoU t、效果 IoU d 算不算同一張卡。read() 回傳這張卡的 OCR {title, desc}（需要時才讀）
    loose = 效果 IoU 差一點時看 OCR 文字（要多讀 OCR，點擊前不用，存新卡前才用）
    new = 兩張都是 New 卡：一個系列只有一張「獲得X」，標題 IoU 只有 0.84 上下、OCR 又常漏字
    （「丨得影爪」「獲得禾」），只比筆畫會被拆成兩張"""
    if new and d >= DESC_OCR_TH:
        return True
    if d >= DESC_TH:
        return t >= TITLE_TH or _title_ok(read()["title"], stored.get("title"), t)
    return loose and d >= DESC_OCR_TH and _same_text(read(), stored)


def compare(a, b, read, stored, loose=True):
    """兩張卡（Masks）是不是同一張：(是不是, 分數)。a 是要查的卡（read() 讀它的字），b 是資料庫的（stored 是它的紀錄）。
    系列一樣才會拿來比（或對到同一個技能樹節點，見 find 的 ids）。
    - 角色大招卡：一個角色只有一張，只確認標題，不比效果。遊戲改過說明文字、卡面的光點會閃，
      封閉花園因此被存成 4 筆（2026-12-28 擁有者同意當「名稱與效果文字相同才是同一張」的例外）
    - 其他照 judge。不算同一張、但兩張清晰度差很多時，把清晰的那張糊化再比一次：陰陽之鏡的卡要放大、
      遊戲視窗太小時截圖會糊，筆畫變粗，同卡的效果 IoU 只剩 0.77~0.80。糊化後細節變少，所以效果裡的數字也要一樣
      （「連鎖火球」有 +1／20% 和 +2／30% 兩種）"""
    t, d = card_similarity(a, b)
    if a.ult and b.ult:
        return t >= TITLE_NOOCR_TH or _text_ratio(read()["title"], stored.get("title")) >= TITLE_OCR_TH, t + d
    if judge(t, d, read, stored, loose, new=a[2] and b[2]):
        return True, t + d
    clear, blurry = (a, b) if a.sharp >= b.sharp else (b, a)
    if d >= BOUND_MIN and clear.sharp >= SOFT_RATIO * blurry.sharp > 0:
        ts, ds = card_similarity(clear.soft(), blurry)
        if judge(ts, ds, read, stored, loose=False) and _title_alike(read()["title"], stored.get("title")) \
                and clear.numbers() is not None and clear.numbers() == blurry.numbers():
            return True, ts + ds
    return False, t + d


def _read_numbers(card):
    import re
    try:
        import ocr
        text = "".join(ocr.read_accurate(cv2.resize(card, (430, 985))[DESC_Y[0]:]))
    except Exception:
        return None
    return re.findall(r"\d+(?:\.\d+)?", text) if text else None


def occluded(card):
    """卡片有沒有被一大塊亮白色的東西蓋住（模擬器音量面板、通知等），蓋住的不要存成新卡"""
    c = cv2.resize(card, (W, H), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] >= 200) & (hsv[..., 1] <= 60)).astype(np.uint8)
    m[130:430, 60:370] = 0  # 中間的淺灰圖示圓底
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))  # 去掉文字筆畫
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    return n > 1 and st[1:, cv2.CC_STAT_AREA].max() / m.size >= OCC_TH


def is_ult_card(card):
    """角色大招卡：卡面下半部是亮的粉紫漸層（一般卡、獲得X 卡是暗藍灰，合成/進化卡偏紫但暗）。
    2026-12-08 資料庫 168 張量下半部（縮成 430×985 後 y 750~950）的中位數 HSV：
    大招卡（天照、封閉花園）H 132~133 V 222；一般卡 H 109~114 V 49~57；合成卡 H 143 V 66。
    2026-12-30 發白光大招卡（Shower of holy light）實測低到 (122.0, 87.0, 247.0)，236 張資料庫中非大招卡 V 全 < 100"""
    h, s, v = _bottom_hsv(card)
    return 110 <= h <= 160 and s >= 50 and v >= 150


def is_evolve_card(card):
    """合成/進化卡：卡面下半部暗紫（H 143、S 141~147、V 66）。這種卡的圖示是它自己的，不是所屬系列的圖示
    （2026-12-08 量：三角冰矛、陽電磁砲、月光苦無、雙颶風、火焰苦無）。反過來不一定成立：
    風暴奇點、光線亂射是合成卡但卡面是一般的藍灰色，要靠技能樹判斷（tree.is_big）"""
    h, s, v = _bottom_hsv(card)
    return 135 <= h <= 160 and s >= 90 and v < 150


def _bottom_hsv(card):
    """卡片縮成 430×985 後下半部（y 750~950）的中位數 HSV"""
    c = cv2.resize(card, (W, H), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(c[750:950, 40:390], cv2.COLOR_BGR2HSV)
    return tuple(float(np.median(hsv[..., i])) for i in range(3))


def ocr_title(card):
    """只讀標題（RapidOCR）；card 是整張卡片截圖"""
    import ocr
    c = cv2.resize(card, (430, 985))
    title = "".join(ocr.read_accurate(c[0:110]))
    if title.endswith("十"):  # 標題結尾的「＋」（苦無齊射＋）RapidOCR 讀成「十」
        title = title[:-1] + "+"
    return title


def ocr_label(card):
    """讀出 標題 / 等級 / 效果 文字（失敗就回傳空字串）。
    標題用 RapidOCR（準，約 0.08 秒；Windows OCR 34 張代表性標題只全對 16 張，常漏字：「獲得暗影之爪」→「丨得影爪」）；
    等級、效果仍用 Windows OCR：資料庫存的效果文字是它讀的，_same_text 要逐字一樣"""
    try:
        import ocr
    except Exception:
        return {"title": "", "level": "", "desc": ""}
    c = cv2.resize(card, (430, 985))
    try:
        title = ocr_title(c)
        level = "".join(ocr.read_lines(c[430:520], 2)).replace("》", "»")
        desc = "".join(ocr.read_lines(c[520:985], 2))
    except Exception:
        return {"title": "", "level": "", "desc": ""}
    return {"title": title, "level": level, "desc": desc}


LOG_DIR = ROOT / "logs"


def _write_atomic(path, text, encoding="utf-8", newline=None):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding, newline=newline)
    tmp.replace(path)


def rewrite_refs(mapping, picks="picks.csv"):
    """卡片合併/刪除後，同步改寫選卡紀錄（picks.csv、mirror_picks.csv）裡的舊 id。mapping = {舊id: 新id 或 None(刪除)}"""
    if not mapping:
        return
    p = LOG_DIR / picks
    if p.exists():
        import csv
        import io
        rows = list(csv.reader(io.StringIO(p.read_text(encoding="utf-8-sig"))))
        if rows:
            cols = [i for i, h in enumerate(rows[0]) if h in ("id1", "id2", "id3", "id4", "chosen_id")]
            for r in rows[1:]:
                for i in cols:
                    if i < len(r) and r[i] in mapping:
                        r[i] = mapping[r[i]] or ""
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(rows)
            _write_atomic(p, buf.getvalue(), "utf-8-sig", newline="")  # 跟 log_pick 一樣用 \n


def _cached(fn):
    box = []
    return lambda: box[0] if box else (box.append(fn()) or box[0])


MIRROR = "mirror_cards"   # 以前陰陽之鏡的卡分開存在 local/mirror_cards/，啟動時 merge_mirror() 併進任務的資料庫


class CardDB:
    """共用的 cards/ 疊上本機的 local/cards/（見 localdata.py）。data 是合起來的樣子，存檔只寫本機那份。
    任務和陰陽之鏡的卡都在這裡；合併/刪除時兩邊的選卡紀錄（picks.csv、mirror_picks.csv）一起改。
    folder = MIRROR 只有 merge_mirror() 讀舊的 local/mirror_cards/ 用"""

    def __init__(self, folder="cards"):
        self.folder = folder
        self.picks = ("picks.csv", "mirror_picks.csv") if folder == "cards" else ("mirror_picks.csv",)
        self.store = localdata.Store(folder)
        self.data = self.store.load()
        self._mask_cache = {}
        self._node_cache = {}  # 卡片 → 技能樹節點（_find_by_node）
        self._node_stamp = None  # 算 _node_cache 時 node_overrides.json 的 mtime（模擬選卡網頁改了就重算）
        self._mtime = self.store.stamp()
        self.backup_dir = None  # 上次 merge_duplicates 合併前的備份資料夾

    def save(self):
        with _lock:
            self.store.save(self.data)
            self._mtime = self.store.stamp()

    def image_path(self, cid):
        p = self.store.image(cid)
        # 圖片還不存在（要存新的）時先建好資料夾：舊版 update.py 的合併程式拿這個路徑直接複製圖片進來
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def _mask(self, cid):
        if cid not in self._mask_cache:
            p = self.store.image(cid)
            img = _imread(p) if p.exists() else None
            self._mask_cache[cid] = _masks(img, load=lambda: _imread(p)) if img is not None else _EMPTY_MASKS
        return self._mask_cache[cid]

    def only_shared(self):
        """只留共用的卡（collect.py 跟共用資料比對用；不存檔）"""
        self.data = {k: dict(v) for k, v in self.store.shared.items()}
        return self

    def find_file(self, png, entry):
        """圖檔 png（別台電腦存的卡）在這個資料庫裡是哪一張：(id 或 None, masks)。entry 是那張卡的 {family, title, desc}"""
        img = _imread(png)
        masks = _masks(img)
        return self.find(img, entry.get("family", ""), masks=masks, loose=True, read=lambda: entry), masks

    def remember(self, cid, entry, masks):
        """先記在記憶體裡（collect.py：同一批後面的卡也要能對到它）"""
        self.data[cid] = entry
        self._mask_cache[cid] = masks

    def same_card(self, card_or_text, masks, cid):
        """masks 和 cid 是不是同一張卡（card_or_text 可給圖或已讀好的 {title, desc}）"""
        read = (lambda: card_or_text) if isinstance(card_or_text, dict) else _cached(lambda: ocr_label(card_or_text))
        return compare(masks, self._mask(cid), read, self.data[cid])

    def find(self, card, family, masks=None, loose=False, read=None, ids=None):
        """同系列裡最像的同一張卡（ids = 改成只比這些卡，不看系列）"""
        masks = masks or _masks(card)
        read = read or _cached(lambda: ocr_label(card))  # OCR 只在需要時讀一次
        best, best_v = None, 0.0
        for cid in (self.data if ids is None else ids):
            e = self.data.get(cid)
            if e is None or (ids is None and e["family"] != family):
                continue
            same, v = compare(masks, self._mask(cid), read, e, loose)
            if same and v > best_v:
                best, best_v = cid, v
        return best

    def merge_duplicates(self):
        """把資料庫裡其實是同一張卡的紀錄合併（保留哪張見 _keep），
        同步改寫偏好回答/選卡紀錄/分數。回傳 {舊id: 保留的id}"""
        self.reload_if_changed()
        ids = sorted(self.data)
        parent = {i: i for i in ids}

        def root(i):
            while parent[i] != i:
                i = parent[i]
            return i
        for n, a in enumerate(ids):
            for b in ids[n + 1:]:
                if self.data[a]["family"] != self.data[b]["family"] or root(a) == root(b):
                    continue
                if self.same_card(self.data[b], self._mask(b), a)[0]:
                    parent[root(b)] = root(a)
        groups = {}
        for i in ids:
            groups.setdefault(root(i), []).append(i)
        mapping = {}
        for g in groups.values():
            keep = self._keep(g)
            mapping.update({i: keep for i in g if i != keep})
        if mapping:
            self.backup_dir = self._backup(mapping, "merge")
            self._apply(mapping)
        return mapping

    def _keep(self, ids):
        """同一張卡的幾筆紀錄要留哪一筆：糊的不留（之後都拿留下的這張比），剩下的留出現最多次的；
        一樣多就留共用的，再一樣留編號小的（舊流水號 c0005 比 c0012 早）。
        大招卡留最近看到的：說明文字可能改過，舊的那張再清晰也是舊文字"""
        if all(self._mask(i).ult for i in ids):
            last = max(self.data[i].get("last") or "" for i in ids)
            ids = [i for i in ids if (self.data[i].get("last") or "") == last]
        else:
            top = max(self._mask(i).sharp for i in ids)
            ids = [i for i in ids if self._mask(i).sharp * SOFT_RATIO > top] or ids
        return min(ids, key=lambda i: (-self.data[i].get("seen", 0), i not in self.store.shared, i))

    def _backup(self, mapping, why):
        """自動合併前先備份（會刪圖、改寫紀錄檔，比法改了誤併也救得回來）：本機 index.json、要拿掉的卡圖、選卡紀錄，
        放 logs/<why>_backup_時間/。回傳備份資料夾"""
        import shutil
        dst = LOG_DIR / f"{why}_backup_{time.strftime('%Y%m%d_%H%M%S')}"
        dst.mkdir(parents=True, exist_ok=True)
        files = [self.store.local_index, *(LOG_DIR / p for p in self.picks)]
        files += [self.store.local_dir / f"{old}{suffix}" for old in mapping for suffix in (".png", "_icon.png")]
        for p in files:
            if p.exists():
                shutil.copy2(p, dst / p.name)
        localdata.write_json(dst / "mapping.json", mapping)
        return dst

    def merge(self, old, keep):
        """手動合併：old 其實就是 keep"""
        self.reload_if_changed()
        if old == keep or old not in self.data or keep not in self.data:
            raise KeyError(f"{old} → {keep}")
        self._apply({old: keep})

    def delete(self, cid):
        """手動刪除（垃圾卡）：紀錄裡的這張卡一併拿掉"""
        self.reload_if_changed()
        if cid not in self.data:
            raise KeyError(cid)
        self._apply({cid: None})

    def _apply(self, mapping):
        """mapping = {舊id: 保留的id 或 None(刪除)}：改資料庫、刪圖、改寫紀錄檔"""
        for old, keep in mapping.items():
            e = self.data.pop(old)
            if keep:
                localdata.add_stats(self.data[keep], e)
            self.store.remove_local_files(old)  # 共用的圖不動：本機記成「拿掉了」（localdata.REMOVED）
            self._mask_cache.pop(old, None)
        self.save()
        for p in self.picks:
            rewrite_refs(mapping, p)

    def reload_if_changed(self):
        """別的程式（選擇器手動合併/刪除）改了資料庫就重讀，免得下次存檔把它蓋回去"""
        m = self.store.stamp()
        if m == self._mtime:
            return False
        self.data = self.store.load()
        self._mask_cache = {k: v for k, v in self._mask_cache.items() if k in self.data}
        self._node_cache = {}  # 系列、標題可能被改過
        self._mtime = m
        return True

    def lookup(self, card, family):
        """只查 id、不寫任何東西（點擊前用）。回傳 (id 或 None, masks)"""
        masks = _masks(card)
        return self.find(card, family, masks), masks

    def observe(self, card, family, icon=None, found=None, tree=None):
        """看到一張卡：認得就回傳舊 id，沒看過就新增。回傳 (id, 是否新卡)；
        被東西蓋住（occluded）、還在彈出動畫（half_open）又認不出來的卡不存，回傳 (None, False)
        found = lookup() 的結果，給了就不再重查（點擊後才存檔用）
        tree = 技能樹：同系列找不到時，再跟對到同一個節點、系列不一樣的卡比（合成卡：2026-12-08 以前存的三角冰矛
        c0158 系列是「冰矛」，之後圖示改用節點名存，認出來是「三角冰矛」）"""
        cid, masks = found if found is not None else self.lookup(card, family)
        if cid and cid not in self.data:  # 查完到現在被手動合併/刪除了
            cid = None
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        label = _cached(lambda: ocr_label(card))
        if not cid:  # 存新卡前再用 OCR 文字寬鬆比一次（點擊前為了快沒做）
            cid = self.find(card, family, masks, loose=True, read=label)
        if not cid and tree is not None:
            cid = self._find_by_node(card, family, masks, label, tree)
        if cid:
            self.data[cid]["seen"] = self.data[cid].get("seen", 0) + 1
            self.data[cid]["last"] = now
            self.save()
            return cid, False
        if occluded(card) or half_open(card, masks):
            return None, False
        cid = localdata.new_id("c", self.data)  # 亂數編號：別台電腦新增的卡不會撞號
        _imwrite(self.store.local_path(cid), card)
        if icon is not None:
            _imwrite(self.store.local_path(cid, "_icon.png"), icon)
        self._mask_cache.pop(cid, None)  # 不留 masks：它抓著卡圖（整張截圖的切片），下次從檔案重算
        self.data[cid] = {"family": family, **label(), "seen": 1, "first": now, "last": now}
        self.save()
        return cid, True

    def own_family(self, node, tree):
        """圖示是卡片自己的卡（Tree.own_icon）在資料庫裡叫什麼系列（秘遁術增幅-甲／乙／丙都叫「秘遁術增幅」）；沒存過回傳 None"""
        for cid in self._ids_of_node(node, tree):
            fam = self.data[cid]["family"]
            if not fam.startswith("?") and tree.category_of(fam) is None:
                return fam
        return None

    def _ids_of_node(self, node, tree):
        """資料庫裡對到這個技能樹節點的卡"""
        import tree as treemod
        stamp = localdata._mtime(treemod.OVERRIDES)
        if stamp != self._node_stamp:
            self._node_cache, self._node_stamp = {}, stamp
        ov = treemod.overrides()
        for cid, e in self.data.items():
            if cid not in self._node_cache:
                self._node_cache[cid] = treemod.card_node(tree, cid, e, ov)
        return [c for c, n in self._node_cache.items() if n == node and c in self.data]

    def _find_by_node(self, card, family, masks, label, tree):
        """系列不一樣、但對到同一個技能樹節點的卡裡找同一張。找到就把那張卡的系列改成這次圖示認出來的
        （只寫本機那層），下次點擊前的 lookup 只比同系列也找得到，不用每次都等一張、讀 OCR"""
        import tree as treemod
        node = treemod.card_node(tree, None, {"family": family, **label()})
        if not node:
            return None
        ids = [c for c in self._ids_of_node(node, tree) if self.data[c]["family"] != family]
        cid = self.find(card, family, masks, loose=True, read=label, ids=ids) if ids else None
        if cid and not family.startswith("?"):
            self.data[cid]["family"] = family  # observe 接著存檔
        return cid

    def similar(self, cid, n=6):
        """手動合併用：同系列裡最像 cid 的幾張 [(id, 分數 0~1, 會不會自動合併)]"""
        out = []
        for o, e in self.data.items():
            if o == cid or e["family"] != self.data[cid]["family"]:
                continue
            same, v = compare(self._mask(cid), self._mask(o), lambda: self.data[cid], e)
            out.append((o, round(v / 2, 3), same))
        return sorted(out, key=lambda x: -x[1])[:n]

    def refresh_families(self, identify, lib, threshold):
        """之前圖示未知（family 以 ? 開頭）的卡，圖示庫更新後重新判斷系列"""
        changed = False
        for cid, e in self.data.items():
            ip = self.store.image(cid, "_icon.png")
            if e["family"].startswith("?") and ip.exists():
                name, score = identify(_imread(ip), lib)
                if score >= threshold:
                    e["family"] = name
                    changed = True
        if changed:
            self._node_cache = {}
            self.save()

    def label(self, cid):
        e = self.data.get(cid, {})
        t = e.get("title") or e.get("family", "?")
        return t


def merge_mirror(tree=None, say=print):
    """把以前分開存的陰陽之鏡卡（local/mirror_cards/）併進任務的資料庫，做一次就好（主迴圈 run() 啟動時呼叫）。
    - 候選：系列一樣，或對到同一個技能樹節點的任務卡（合成卡兩邊的系列可能不一樣：任務的三角冰矛 c0158 是「冰矛」、
      鏡存成「三角冰矛」）。同一張（same_card）就併過去（出現次數加總），都不是就整張搬進 local/cards/（編號不變，撞號才換）
    - 沒有技能樹資料就先不併（只比系列會把三角冰矛這類卡搬成新卡），等有技能樹的那次再做
    - 紀錄檔裡的舊編號（mirror_picks.csv、decisions.jsonl、runs.jsonl…）照 localdata.rewrite_ids 一起改
    - 動手前先備份到 logs/mirror_merge_backup_時間/；local/mirror_cards/ 整個搬進備份資料夾（= 做過的標記），
      搬不動（檔案被鎖）就什麼都不改，下次再試；存檔前出錯會搬回去，不會重併兩次
    回傳 {鏡的編號: 任務資料庫的編號}（編號沒變、直接搬過去的不列）；沒有鏡的卡或先不併回傳 None"""
    import shutil
    src_store = localdata.Store(MIRROR)
    if not src_store.local_dir.exists():
        return None
    import tree as treemod
    if tree is None:
        tree = treemod.load()
    if tree is None:
        say("[card] 沒有技能樹資料，陰陽之鏡的卡等下次有技能樹再併進任務的資料庫")
        return None
    src = CardDB(MIRROR)
    dst = CardDB()
    ov = treemod.overrides()
    node_of = lambda cid, e: treemod.card_node(tree, cid, e, ov)
    dst_node = {cid: node_of(cid, e) for cid, e in dst.data.items()}

    backup = LOG_DIR / f"mirror_merge_backup_{time.strftime('%Y%m%d_%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    if dst.store.local_index.exists():
        shutil.copy2(dst.store.local_index, backup / "cards_index.json")
    for g in localdata.LOG_GLOBS:  # rewrite_ids 會改的檔
        for p in localdata.ROOT.glob(g):
            (backup / p.parent.relative_to(localdata.ROOT)).mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, backup / p.relative_to(localdata.ROOT))
    moved_dir = backup / MIRROR
    try:
        shutil.move(str(src_store.local_dir), str(moved_dir))
    except OSError:
        shutil.rmtree(backup, ignore_errors=True)
        raise
    src.store.local_dir, src.store.local_index = moved_dir, moved_dir / "index.json"  # 圖片從搬過去的地方讀

    mapping, moved = {}, 0
    try:
        for sid in sorted(src.data):
            e = src.data[sid]
            masks = src._mask(sid)
            node = node_of(sid, e)
            best, best_v = None, 0.0
            for cid, d in dst.data.items():
                if d["family"] != e["family"] and not (node and dst_node.get(cid) == node):
                    continue
                same, v = dst.same_card(e, masks, cid)
                if same and v > best_v:
                    best, best_v = cid, v
            if best:
                localdata.add_stats(dst.data[best], e)
                mapping[sid] = best
                say(f"[card] 陰陽之鏡的卡 {sid}（{e.get('title') or e['family']}）= 任務的 {best}（{dst.label(best)}）")
                continue
            nid = sid if sid not in dst.data else localdata.new_id("c", dst.data)
            for suffix in (".png", "_icon.png"):
                p = moved_dir / f"{sid}{suffix}"
                if p.exists():
                    shutil.copy2(p, dst.store.local_path(nid, suffix))
            dst.remember(nid, dict(e), masks)  # 後面的鏡卡也要能對到它
            dst_node[nid] = node
            if nid != sid:
                mapping[sid] = nid
            moved += 1
        dst.save()
    except Exception:
        shutil.move(str(moved_dir), str(src_store.local_dir))  # 還沒存檔：搬回去，下次重來
        raise
    n = localdata.rewrite_ids(mapping)
    localdata.remap_node_overrides(mapping)
    say(f"[card] 陰陽之鏡的卡併進任務的資料庫：{len(src.data)} 張，{len(src.data) - moved} 張是任務已經有的、"
        f"{moved} 張是新的；改了 {n} 個紀錄檔（併之前的備份：{backup}）")
    return mapping
