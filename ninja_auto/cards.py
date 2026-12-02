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
TITLE_TH = 0.84          # 標題 IoU 門檻；低於這個再用 OCR 標題確認（同卡 0.84~0.88 也有：解析度/雷電↔電腦版不同時；不同卡且效果像的最高 0.72）
DESC_OCR_TH = 0.75       # 效果 IoU 差一點（0.75~0.80）時，OCR 的標題和效果文字都完全一樣也算同一張（1440 寬舊截圖 vs 1080 放大後的筆畫粗細不同，同卡曾只有 0.796）
TITLE_OCR_TH = 0.80      # OCR 標題相似度門檻
TITLE_NOOCR_TH = 0.80    # OCR 讀不出標題（例如「增幅沙暴範圍」）時，標題 IoU 至少要這樣（同卡 0.82~0.88，衝擊強化/爆炸強化 0.72）
OCC_TH = 0.08            # 卡片上最大一塊亮白色區塊佔的比例 ≥ 這個 = 被別的東西蓋住（模擬器音量面板 0.11，正常卡 ≤ 0.042）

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


def _same_text(a, b):
    """兩份 OCR 結果（標題、效果）是不是完全一樣（空的不算）"""
    norm = lambda x: "".join((x or "").split())
    return all(norm(a.get(k)) and norm(a.get(k)) == norm(b.get(k)) for k in ("title", "desc"))


def judge(t, d, read, stored, loose=True):
    """標題 IoU t、效果 IoU d 算不算同一張卡。read() 回傳這張卡的 OCR {title, desc}（需要時才讀）
    loose = 效果 IoU 差一點時看 OCR 文字（要多讀 OCR，點擊前不用，存新卡前才用）"""
    if d >= DESC_TH:
        return t >= TITLE_TH or _title_ok(read()["title"], stored.get("title"), t)
    return loose and d >= DESC_OCR_TH and _same_text(read(), stored)


def occluded(card):
    """卡片有沒有被一大塊亮白色的東西蓋住（模擬器音量面板、通知等），蓋住的不要存成新卡"""
    c = cv2.resize(card, (W, H), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] >= 200) & (hsv[..., 1] <= 60)).astype(np.uint8)
    m[130:430, 60:370] = 0  # 中間的淺灰圖示圓底
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))  # 去掉文字筆畫
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    return n > 1 and st[1:, cv2.CC_STAT_AREA].max() / m.size >= OCC_TH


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


LOG_DIR = ROOT / "logs"
CONFIG = ROOT / "config.json"


def _write_atomic(path, text, encoding="utf-8", newline=None):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding, newline=newline)
    tmp.replace(path)


def rewrite_refs(mapping):
    """卡片合併/刪除後，同步改寫 prefs.jsonl、picks.csv、config.json 的 card_scores 裡的舊 id
    mapping = {舊id: 新id 或 None(刪除)}"""
    if not mapping:
        return
    m = lambda i: mapping.get(i, i)
    p = LOG_DIR / "prefs.jsonl"
    if p.exists():
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if "adjust" in r:
                if not m(r["adjust"]):
                    continue
                r["adjust"] = m(r["adjust"])
            elif "options" in r:
                if r.get("chosen") and not m(r["chosen"]):
                    continue  # 選的就是被刪掉的卡，這題沒意義了
                opts = list(dict.fromkeys(x for x in map(m, r["options"]) if x))
                if len(opts) < 2:
                    continue  # 合併後只剩一張（自己跟自己比）
                r["options"] = opts
                if r.get("chosen"):
                    r["chosen"] = m(r["chosen"])
            out.append(json.dumps(r, ensure_ascii=False))
        _write_atomic(p, "".join(x + "\n" for x in out))
    p = LOG_DIR / "picks.csv"
    if p.exists():
        import csv
        import io
        rows = list(csv.reader(io.StringIO(p.read_text(encoding="utf-8-sig"))))
        if rows:
            cols = [i for i, h in enumerate(rows[0]) if h in ("id1", "id2", "id3", "chosen_id")]
            for r in rows[1:]:
                for i in cols:
                    if i < len(r) and r[i] in mapping:
                        r[i] = mapping[r[i]] or ""
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(rows)
            _write_atomic(p, buf.getvalue(), "utf-8-sig", newline="")  # 跟 log_pick 一樣用 \n

    if CONFIG.exists():
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        sc = cfg.get("card_scores") or {}
        if any(k in mapping for k in sc):
            for k in list(sc):
                if k in mapping:
                    v = sc.pop(k)
                    if mapping[k] and mapping[k] not in sc:
                        sc[mapping[k]] = v  # 重新套用前先沿用舊分數
            _write_atomic(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2))


def _cached(fn):
    box = []
    return lambda: box[0] if box else (box.append(fn()) or box[0])


class CardDB:
    def __init__(self):
        CARD_DIR.mkdir(exist_ok=True)
        self.data = json.loads(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else {}
        self._mask_cache = {}
        self._mtime = INDEX.stat().st_mtime_ns if INDEX.exists() else None

    def save(self):
        with _lock:
            tmp = INDEX.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(INDEX)
            self._mtime = INDEX.stat().st_mtime_ns

    def image_path(self, cid):
        return CARD_DIR / f"{cid}.png"

    def _mask(self, cid):
        if cid not in self._mask_cache:
            self._mask_cache[cid] = _masks(_imread(self.image_path(cid)))
        return self._mask_cache[cid]

    def same_card(self, card_or_text, masks, cid):
        """masks 和 cid 是不是同一張卡（card_or_text 可給圖或已讀好的 {title, desc}）"""
        t, d = card_similarity(masks, self._mask(cid))
        read = (lambda: card_or_text) if isinstance(card_or_text, dict) else _cached(lambda: ocr_label(card_or_text))
        return judge(t, d, read, self.data[cid]), t + d

    def find(self, card, family, masks=None, loose=False, read=None):
        masks = masks or _masks(card)
        read = read or _cached(lambda: ocr_label(card))  # OCR 只在需要時讀一次
        best, best_v = None, 0.0
        for cid, e in self.data.items():
            if e["family"] != family:
                continue
            t, d = card_similarity(masks, self._mask(cid))
            if d >= DESC_OCR_TH and t + d > best_v and judge(t, d, read, e, loose):
                best, best_v = cid, t + d
        return best

    def merge_duplicates(self):
        """把資料庫裡其實是同一張卡的紀錄合併（保留出現最多次的那張），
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
            keep = max(g, key=lambda i: (self.data[i].get("seen", 0), -int(i[1:])))
            mapping.update({i: keep for i in g if i != keep})
        if mapping:
            self._apply(mapping)
        return mapping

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
                k = self.data[keep]
                k["seen"] = k.get("seen", 0) + e.get("seen", 0)
                k["first"], k["last"] = min(k["first"], e["first"]), max(k["last"], e["last"])
            for suffix in (".png", "_icon.png"):
                f = CARD_DIR / f"{old}{suffix}"
                if f.exists():
                    f.unlink()
            self._mask_cache.pop(old, None)
        self.save()
        rewrite_refs(mapping)

    def reload_if_changed(self):
        """別的程式（選擇器手動合併/刪除）改了資料庫就重讀，免得下次存檔把它蓋回去"""
        try:
            m = INDEX.stat().st_mtime_ns
        except FileNotFoundError:
            return False
        if m == self._mtime:
            return False
        self.data = json.loads(INDEX.read_text(encoding="utf-8"))
        self._mask_cache = {k: v for k, v in self._mask_cache.items() if k in self.data}
        self._mtime = m
        return True

    def lookup(self, card, family):
        """只查 id、不寫任何東西（點擊前用）。回傳 (id 或 None, masks)"""
        masks = _masks(card)
        return self.find(card, family, masks), masks

    def observe(self, card, family, icon=None, found=None):
        """看到一張卡：認得就回傳舊 id，沒看過就新增。回傳 (id, 是否新卡)；
        被東西蓋住又認不出來的卡不存，回傳 (None, False)
        found = lookup() 的結果，給了就不再重查（點擊後才存檔用）"""
        cid, masks = found if found is not None else self.lookup(card, family)
        if cid and cid not in self.data:  # 查完到現在被手動合併/刪除了
            cid = None
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        label = _cached(lambda: ocr_label(card))
        if not cid:  # 存新卡前再用 OCR 文字寬鬆比一次（點擊前為了快沒做）
            cid = self.find(card, family, masks, loose=True, read=label)
        if cid:
            self.data[cid]["seen"] += 1
            self.data[cid]["last"] = now
            self.save()
            return cid, False
        if occluded(card):
            return None, False
        cid = f"c{max((int(i[1:]) for i in self.data), default=0) + 1:04d}"  # 不重用刪掉的 id
        _imwrite(self.image_path(cid), card)
        if icon is not None:
            _imwrite(CARD_DIR / f"{cid}_icon.png", icon)
        self._mask_cache[cid] = masks
        self.data[cid] = {"family": family, **label(), "seen": 1, "first": now, "last": now}
        self.save()
        return cid, True

    def similar(self, cid, n=6):
        """手動合併用：同系列裡最像 cid 的幾張 [(id, 分數 0~1, 會不會自動合併)]"""
        out = []
        for o, e in self.data.items():
            if o == cid or e["family"] != self.data[cid]["family"]:
                continue
            t, d = card_similarity(self._mask(cid), self._mask(o))
            out.append((o, round((t + d) / 2, 3), judge(t, d, lambda: self.data[cid], e)))
        return sorted(out, key=lambda x: -x[1])[:n]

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
