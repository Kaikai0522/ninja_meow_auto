"""
技能卡資料庫：每一張「實際的卡」（名稱 + 等級 + 效果）一筆紀錄

判斷是不是同一張卡：
  1. 圖示要屬於同一個技能系列（auto_skill.identify）
  2. 同系列裡，比對卡片上的文字筆畫（標題+效果）和等級區域，允許幾個像素的位移
文字用 Windows OCR 讀出來當作顯示用的標籤（OCR 可能漏字，但卡片本身的圖會完整保存）
"""
import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
CARD_DIR = ROOT / "cards"
INDEX = CARD_DIR / "index.json"

W, H = 430, 986          # 比對用的卡片尺寸
TITLE_Y = (0, 120)       # 標題區
DESC_Y = (520, 986)      # 效果說明區（等級不比對：名稱和效果一樣就算同一張卡）
SHIFT = 16               # 允許位移的像素
DESC_TH = 0.80           # 效果文字 IoU 門檻（同卡 ≥0.88，不同卡 ≤0.68）
TITLE_TH = 0.88          # 標題 IoU 門檻；低於這個再用 OCR 標題確認
TITLE_OCR_TH = 0.80      # OCR 標題相似度門檻
TITLE_NOOCR_TH = 0.80    # OCR 讀不出標題（例如「增幅沙暴範圍」）時，標題 IoU 至少要這樣（同卡 0.82~0.88，衝擊強化/爆炸強化 0.72）

_lock = threading.Lock()


def _imread(p):
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)


def _imwrite(p, img):
    cv2.imencode(".png", img)[1].tofile(str(p))


def _masks(card):
    """白色文字筆畫的二值遮罩：(標題, 效果)"""
    c = cv2.resize(card, (W, H), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] >= 170) & (hsv[..., 1] <= 70)).astype(np.uint8)
    return m[TITLE_Y[0]:TITLE_Y[1]], m[DESC_Y[0]:DESC_Y[1]]


def _iou(a, b, d=SHIFT):
    """先在 ±d 像素內找最佳對齊，再算筆畫的 交集/聯集"""
    sa, sb = int(a.sum()), int(b.sum())
    if sa < 30 and sb < 30:
        return 1.0
    if sa < 30 or sb < 30:
        return 0.0
    pa = cv2.copyMakeBorder(a, d, d, d, d, cv2.BORDER_CONSTANT, 0)
    r = cv2.matchTemplate(pa.astype(np.float32), b.astype(np.float32), cv2.TM_CCORR_NORMED)
    _, _, _, (x, y) = cv2.minMaxLoc(r)
    aa = pa[y:y + b.shape[0], x:x + b.shape[1]]
    return float((aa & b).sum() / max(1, (aa | b).sum()))


def card_similarity(ma, mb):
    """回傳 (標題 IoU, 效果 IoU)"""
    return _iou(ma[0], mb[0]), _iou(ma[1], mb[1])


def _title_ok(title, stored, t):
    """標題 IoU 不夠時的確認：OCR 標題相似；任一邊 OCR 讀不出字時退回看標題 IoU"""
    if not title or not stored:
        return t >= TITLE_NOOCR_TH
    return _text_ratio(title, stored) >= TITLE_OCR_TH


def _text_ratio(a, b):
    import difflib
    return difflib.SequenceMatcher(None, a or "", b or "").ratio() if (a and b) else 0.0


def ocr_label(card):
    """讀出 標題 / 等級 / 效果 文字（失敗就回傳空字串）"""
    try:
        import ocr
    except Exception:
        return {"title": "", "level": "", "desc": ""}
    c = cv2.resize(card, (430, 985))
    try:
        title = "".join(ocr.read_lines(c[0:110], 2))
        level = "".join(ocr.read_lines(c[430:520], 2)).replace("》", "»")
        desc = "".join(ocr.read_lines(c[520:985], 2))
    except Exception:
        return {"title": "", "level": "", "desc": ""}
    return {"title": title, "level": level, "desc": desc}


class CardDB:
    def __init__(self):
        CARD_DIR.mkdir(exist_ok=True)
        self.data = json.loads(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else {}
        self._mask_cache = {}

    def save(self):
        with _lock:
            tmp = INDEX.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(INDEX)

    def image_path(self, cid):
        return CARD_DIR / f"{cid}.png"

    def _mask(self, cid):
        if cid not in self._mask_cache:
            self._mask_cache[cid] = _masks(_imread(self.image_path(cid)))
        return self._mask_cache[cid]

    def same_card(self, card_or_title, masks, cid):
        """masks 和 cid 是不是同一張卡；標題 IoU 不夠時用 OCR 標題確認（card_or_title 可給圖或已讀好的標題）"""
        t, d = card_similarity(masks, self._mask(cid))
        if d < DESC_TH:
            return False, t + d
        if t >= TITLE_TH:
            return True, t + d
        title = card_or_title if isinstance(card_or_title, str) else ocr_label(card_or_title)["title"]
        return _title_ok(title, self.data[cid].get("title"), t), t + d

    def find(self, card, family, masks=None):
        masks = masks or _masks(card)
        best, best_v, title = None, 0.0, None
        for cid, e in self.data.items():
            if e["family"] != family:
                continue
            t, d = card_similarity(masks, self._mask(cid))
            if d < DESC_TH:
                continue
            if t < TITLE_TH:  # 標題不夠像，用 OCR 確認（只在需要時才讀）
                if title is None:
                    title = ocr_label(card)["title"]
                if not _title_ok(title, e.get("title"), t):
                    continue
            if t + d > best_v:
                best, best_v = cid, t + d
        return best

    def merge_duplicates(self):
        """把資料庫裡其實是同一張卡的紀錄合併，回傳 {舊id: 保留的id}"""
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
                same, _ = self.same_card(self.data[b].get("title", ""), self._mask(b), a)
                if same:
                    parent[root(b)] = root(a)
        mapping = {i: root(i) for i in ids if root(i) != i}
        for old, keep in mapping.items():
            e, k = self.data.pop(old), self.data[keep]
            k["seen"] += e.get("seen", 0)
            k["first"], k["last"] = min(k["first"], e["first"]), max(k["last"], e["last"])
            for suffix in (".png", "_icon.png"):
                f = CARD_DIR / f"{old}{suffix}"
                if f.exists():
                    f.unlink()
            self._mask_cache.pop(old, None)
        if mapping:
            self.save()
        return mapping

    def lookup(self, card, family):
        """只查 id、不寫任何東西（點擊前用）。回傳 (id 或 None, masks)"""
        masks = _masks(card)
        return self.find(card, family, masks), masks

    def observe(self, card, family, icon=None, found=None):
        """看到一張卡：認得就回傳舊 id，沒看過就新增。回傳 (id, 是否新卡)
        found = lookup() 的結果，給了就不再重查（點擊後才存檔用）"""
        cid, masks = found if found is not None else self.lookup(card, family)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if cid:
            self.data[cid]["seen"] += 1
            self.data[cid]["last"] = now
            self.save()
            return cid, False
        cid = f"c{len(self.data) + 1:04d}"
        while cid in self.data:
            cid = f"c{int(cid[1:]) + 1:04d}"
        _imwrite(self.image_path(cid), card)
        if icon is not None:
            _imwrite(CARD_DIR / f"{cid}_icon.png", icon)
        self._mask_cache[cid] = masks
        self.data[cid] = {"family": family, **ocr_label(card), "seen": 1, "first": now, "last": now}
        self.save()
        return cid, True

    def refresh_families(self, identify, lib, threshold):
        """之前圖示未知（family 以 ? 開頭）的卡，圖示庫更新後重新判斷系列"""
        changed = False
        for cid, e in self.data.items():
            ip = CARD_DIR / f"{cid}_icon.png"
            if e["family"].startswith("?") and ip.exists():
                name, score = identify(_imread(ip), lib)
                if score >= threshold:
                    e["family"] = name
                    changed = True
        if changed:
            self.save()

    def label(self, cid):
        e = self.data.get(cid, {})
        t = e.get("title") or e.get("family", "?")
        return t
