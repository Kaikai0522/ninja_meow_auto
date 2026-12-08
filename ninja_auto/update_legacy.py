"""
舊版更新的合併（2026-12-09 以前的 update.py）：只用來接著做「舊版更新到一半」留下的備份
（logs/update_backup/時間/pending.json 裡有 base 的）。新的更新不再需要合併，見 update.py、localdata.py。
合併完之後 update.py --resume 會接著做遷移（update.migrate），把本機新增的搬進 local/。

這份程式是舊的，會把圖片、技能圖示複製進共用資料夾（cards/、monsters/、characters/、skills/），
違反「共用資料夾程式只讀」；遷移會把跟版本庫不一樣的檔案搬到 local/，所以只在過渡期留著，之後可以刪掉。
"""
import hashlib
import io
import json
import shutil
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent          # ninja_auto/
DATA_DIRS = ["cards", "monsters", "characters", "skills"]
NOT_MERGED = ("skills/_unknown",)
PENDING = "pending.json"        # 備份資料夾裡有這個 = 還沒合併回去


def say(msg):
    """面板在更新中被關掉時管線會斷，寫不出去也要繼續做完"""
    try:
        print(msg, flush=True)
    except (OSError, ValueError):
        pass


def blob_sha(data):
    """跟 git 一樣的檔案 hash（git ls-tree 給的就是這個）"""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_sha(p):
    try:
        return blob_sha(Path(p).read_bytes())
    except OSError:
        return None


def data_files(base):
    """base（ninja_auto 或備份資料夾）底下 DATA_DIRS 的所有檔案，回傳 {相對路徑: Path}"""
    out = {}
    for d in DATA_DIRS:
        for p in (base / d).rglob("*"):
            rel = p.relative_to(base).as_posix()
            if p.is_file() and not rel.startswith(NOT_MERGED):
                out[rel] = p
    return out


def _write_atomic(p, data):
    """先寫 .tmp 再一次換掉，執行到一半停掉也不會留下寫一半的檔案"""
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    tmp.replace(p)


LOG_GLOBS = ["logs/*.json", "logs/*.jsonl", "logs/*.csv", "config.json"]


def _pending_info(snap):
    try:
        return json.loads((snap / PENDING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


STATS = ("seen", "first", "last")


def _add_stats(acc, key, e):
    """本機的出現次數/時間（同一個新編號可能對到好幾筆本機的，加起來）"""
    a = acc.setdefault(key, {})
    for k, v in e.items():
        if k == "first" and v:
            a[k] = min(a.get(k) or v, v)
        elif k == "last" and v:
            a[k] = max(a.get(k) or v, v)
        elif k in ("seen", "boss_seen", "count") and isinstance(v, int):
            a[k] = a.get(k, 0) + v


def _combine(a, b):
    """兩個舊編號換成同一個新編號、在紀錄裡撞在一起時合起來：次數加總、dict 逐項合併、其他留前面那個"""
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = _combine(out[k], v) if k in out else v
        return out
    if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool):
        return a + b
    if isinstance(a, str) and isinstance(b, str) and len(a) == len(b) == 19 and a[4] == "-":  # 時間：留晚的
        return max(a, b)
    return a


def _next_id(prefix, *taken):
    n = max([int(k[1:]) for t in taken for k in t if k[:1] == prefix and k[1:].isdigit()] + [0]) + 1
    return f"{prefix}{n:04d}"


class Merger:
    def __init__(self, snap):
        """snap = 備份資料夾（更新前本機的樣子）；它的 pending.json 有上一版的 hash {相對 ninja_auto 的路徑: hash}"""
        self.snap = snap
        self.base = json.loads((snap / PENDING).read_text(encoding="utf-8")).get("base") or {}
        self.mapping = {}   # 舊編號 → 新編號（None = 新版刪掉了）
        self.report = []

    def local_new(self, rel):
        """備份裡這個檔案是本機新增/改過的（跟上一版、新版都不一樣）"""
        h = file_sha(self.snap / rel)
        return h is not None and h != self.base.get(rel) and h != file_sha(ROOT / rel)

    def local_removed(self, rel):
        """上一版就有、本機刪掉了（模擬選卡網頁手動刪除／合併、主迴圈自動合併重複卡、自己刪檔），新版也沒改過：
        換成新版時它會被放回來，要再拿掉。新版改過的（作者重新截過圖）就用新版的"""
        return rel in self.base and (self.snap / rel.split("/")[0]).is_dir() and not (self.snap / rel).exists() \
            and file_sha(ROOT / rel) == self.base[rel]

    def cards(self):
        import cards as cm
        idx = self.snap / "cards" / "index.json"
        if not idx.exists():
            return
        local = json.loads(idx.read_text(encoding="utf-8"))
        db = cm.CardDB()
        stats, added, mapped = {}, 0, 0
        for cid, e in sorted(local.items()):
            png = self.snap / "cards" / f"{cid}.png"
            if not png.exists():
                continue
            new_here = self.local_new(f"cards/{cid}.png")
            if not new_here and cid in db.data:
                _add_stats(stats, cid, {k: e.get(k) for k in STATS})
                continue
            img = cm._imread(png)
            target = db.find(img, e.get("family", ""), masks=cm._masks(img), loose=True, read=lambda e=e: e)
            if target is None and not new_here:
                self.mapping[cid] = None  # 新版刪掉的垃圾卡
                continue
            if target is None:
                target = cid if cid not in db.data and f"cards/{cid}.png" not in self.base \
                    else _next_id("c", db.data, local)
                shutil.copy2(png, db.image_path(target))
                icon = self.snap / "cards" / f"{cid}_icon.png"
                if icon.exists():
                    shutil.copy2(icon, cm.CARD_DIR / f"{target}_icon.png")
                db.data[target] = dict(e)
                db._mask_cache.pop(target, None)
                added += 1
            else:
                mapped += 1
            if target != cid:
                self.mapping[cid] = target
            _add_stats(stats, target, {k: e.get(k) for k in STATS})
        for k, s in stats.items():
            if k in db.data:
                db.data[k].update(s)
        # 本機刪掉／合併掉的卡別加回來。紀錄檔不動，跟更新前本機的樣子一樣
        # （CardDB.merge/delete 當時只改了 picks.csv；合併到哪張這裡也不知道）。
        # 本機有卡對到它的就留著：例如本機的 c0210 合併了上一版的 c0050，這次 c0210 對回 c0050
        keep = set(stats) | {v for v in self.mapping.values() if v}
        removed = 0
        for cid in [c for c in db.data if c not in keep and self.local_removed(f"cards/{c}.png")]:
            db.data.pop(cid)
            db._mask_cache.pop(cid, None)
            for suffix in (".png", "_icon.png"):
                (cm.CARD_DIR / f"{cid}{suffix}").unlink(missing_ok=True)
            removed += 1
        db.save()
        self.report.append(f"卡片：保留本機新增 {added} 張，對到新版已有的 {mapped} 張，本機刪掉的 {removed} 張不加回來")

    def gallery(self, folder, prefix, label):
        import cv2
        import stageinfo as si
        idx = self.snap / folder / "index.json"
        if not idx.exists():
            return
        local = json.loads(idx.read_text(encoding="utf-8"))
        g = si.Gallery(folder, prefix)
        stats, added = {}, 0
        for k, e in sorted(local.items()):
            png = self.snap / folder / f"{k}.png"
            if not png.exists():
                continue
            new_here = self.local_new(f"{folder}/{k}.png")
            target = k if not new_here and k in g.data else None
            if target is None:
                # 兩邊的頭像可能是不同截圖方式存的，位置差幾個像素：用 match 找位置再比（見 stageinfo.Gallery.match）
                img = si._imread(png)
                P = 12
                best, s, _ = g.match(cv2.copyMakeBorder(img, P, P, P, P, cv2.BORDER_REPLICATE), P)
                th = si.CHAR_NEW_TH if folder == "characters" else si.MATCH_TH
                target = best if s >= th else None
            if target is None and not new_here:  # 上一版就有、新版刪掉了（跟卡片一樣不加回去）
                self.mapping[k] = None
                continue
            if target is None:
                target = k if k not in g.data and f"{folder}/{k}.png" not in self.base \
                    else _next_id(prefix, g.data, local)
                shutil.copy2(png, g.dir / f"{target}.png")
                g.data[target] = dict(e)
                g.vecs[target], g.imgs[target] = si._vec(img), img
                added += 1
            else:
                u = g.data[target]
                if e.get("name") and not u.get("name"):
                    u["name"] = e["name"]
                # 使用者手動改過的 Boss 特性、或新版還沒讀到特性的，用本機的
                if e.get("traits_manual") or (e.get("traits") and not u.get("traits")):
                    for f in ("traits", "traits_raw", "traits_t", "traits_v", "traits_manual"):
                        if f in e:
                            u[f] = e[f]
            if target != k:
                self.mapping[k] = target
            _add_stats(stats, target, {f: v for f, v in e.items() if f in STATS + ("boss_seen",)})
        for k, s in stats.items():
            if k in g.data:
                g.data[k].update(s)
        keep = set(stats) | {v for v in self.mapping.values() if v}
        removed = 0
        for k in [k for k in g.data if k not in keep and self.local_removed(f"{folder}/{k}.png")]:
            g.data.pop(k)
            g.vecs.pop(k, None)
            g.imgs.pop(k, None)
            (g.dir / f"{k}.png").unlink(missing_ok=True)
            removed += 1
        g._save()
        self.report.append(f"{label}：保留本機新增 {added} 個" + (f"，本機刪掉的 {removed} 個不加回來" if removed else ""))

    def icons(self):
        added = 0
        for rel, p in sorted(data_files(self.snap).items()):
            if not rel.startswith("skills/") or not self.local_new(rel):
                continue
            dst = ROOT / rel
            same_dir = {file_sha(q) for q in dst.parent.glob("*.png")} if dst.parent.exists() else set()
            if file_sha(p) in same_dir:  # 新版已經有一樣的圖（可能換了檔名）
                continue
            if dst.exists():
                name, k = p.stem.split("_")[0], 2
                while (dst.parent / f"{name}_{k}{p.suffix}").exists():
                    k += 1
                dst = dst.parent / f"{name}_{k}{p.suffix}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            added += 1
        removed = 0
        for rel in [r for r in self.base if r.startswith("skills/") and self.local_removed(r)]:
            (ROOT / rel).unlink(missing_ok=True)
            removed += 1
        self.report.append(f"技能圖示：保留本機新增 {added} 個" + (f"，本機刪掉的 {removed} 個不加回來" if removed else ""))

    # 紀錄檔裡的編號
    def _remap(self, v):
        if isinstance(v, str):
            return self.mapping.get(v, v)
        if isinstance(v, list):
            return [self._remap(x) for x in v]
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                k2 = self.mapping.get(k, k)
                if k2 is None:
                    continue
                x = self._remap(x)
                out[k2] = _combine(out[k2], x) if k2 in out else x  # 兩個舊編號對到同一個新編號：合起來
            return out
        return v

    def rewrite_logs(self):
        """改寫紀錄檔裡的編號。一律拿備份裡的那份來改：中途停掉重跑時不會改兩次
        （改兩次會連鎖：c0202→c0201 改完，再改一次 c0201→c0204 又會把它換掉）。
        合併完之前面板不讓主迴圈、模擬選卡開始，紀錄檔在備份之後不會多出新的內容"""
        if not self.mapping:
            return
        n = 0
        for g in LOG_GLOBS:
            for src in self.snap.glob(g):
                p = ROOT / src.relative_to(self.snap)
                text = src.read_text(encoding="utf-8-sig" if p.suffix == ".csv" else "utf-8")
                if not any(k in text for k in self.mapping):
                    continue
                if p.suffix == ".csv":
                    import csv
                    rows = list(csv.reader(io.StringIO(text)))
                    rows = [[c if c not in self.mapping else (self.mapping[c] or "") for c in r] for r in rows]
                    buf = io.StringIO()
                    csv.writer(buf, lineterminator="\n").writerows(rows)
                    out, enc = buf.getvalue(), "utf-8-sig"
                elif p.suffix == ".jsonl":
                    lines = []
                    for ln in text.splitlines():
                        try:
                            lines.append(json.dumps(self._remap(json.loads(ln)), ensure_ascii=False))
                        except ValueError:
                            lines.append(ln)
                    out, enc = "\n".join(lines) + "\n", "utf-8"
                elif p.name == "config.json":
                    # 設定檔只換「備份裡有舊編號的欄位」，其他欄位用現在的：下載新版那幾分鐘使用者可能在面板改了設定，
                    # 整份拿備份蓋回去會把那些改動弄丟（ui.md：寫 config.json 要重讀、只改那個欄位）
                    try:
                        old = json.loads(text)
                        cur = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
                    except ValueError:
                        continue
                    if not isinstance(old, dict) or not isinstance(cur, dict):
                        continue
                    for k, v in old.items():
                        v2 = self._remap(v)
                        if v2 != v:
                            cur[k] = v2
                    out, enc = json.dumps(cur, ensure_ascii=False, indent=2), "utf-8"
                else:
                    try:
                        out = json.dumps(self._remap(json.loads(text)), ensure_ascii=False, indent=1)
                    except ValueError:
                        continue
                    enc = "utf-8"
                _write_atomic(p, out.encode(enc))
                n += 1
        changed = sum(1 for k, v in self.mapping.items() if v)
        self.report.append(f"換了編號的 {changed} 個、新版刪掉的 {len(self.mapping) - changed} 個，改寫紀錄檔 {n} 個")


def merge_data(snap):
    """把備份 snap 合併回目前的資料夾；做完拿掉 pending.json。可以重跑"""
    m = Merger(snap)
    try:
        m.cards()
        m.gallery("monsters", "m", "Boss 頭像")
        m.gallery("characters", "p", "角色頭像")
        m.icons()
        m.rewrite_logs()
    except Exception as e:
        # 記進 pending.json：面板的更新視窗會顯示，讓使用者重試或略過（不然看不到原因、一直卡著）
        info = _pending_info(snap)
        info.update(error=f"{type(e).__name__}: {e}", trace=traceback.format_exc(),
                    error_time=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            _write_atomic(snap / PENDING, json.dumps(info, ensure_ascii=False))
        except OSError:
            pass
        raise
    (snap / PENDING).unlink()
    return m
