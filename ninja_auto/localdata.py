"""
本機資料和共用資料分開放（docs/dev/update_redesign.md）

共用（版本庫，作者發佈，程式只讀）：cards/、monsters/、characters/、skills/
本機（local/，不進版本庫）：      local/cards/、local/monsters/、local/characters/、local/skills/

- 卡片／Boss／角色頭像（Store）：共用的 index.json 疊上本機的 index.json。本機那份：
  - 本機新增的：整筆（圖片也在 local/）
  - 共用的那筆：只放跟共用不一樣的欄位（出現次數 seen/first/last/boss_seen 一定在這裡；refresh_families 改的系列、
    面板手動改的 Boss 特性也在這裡）
  - 本機合併／刪除掉的共用項目：{"_removed": true}
  讀 = 共用 → 本機覆寫；寫只寫本機那份。
- 新編號 = 前綴 + 8 位十六進位亂數（c-3f9a01bc），兩台電腦不會撞號。舊的流水號（c0001）照用。
- 作者合併掉的共用項目：共用資料夾的 aliases.json {舊編號: 新編號 或 null}，update.py --resume 套用一次
  （紀錄檔裡的舊編號改掉），套用過的記在 local/aliases_applied.json。
- 技能圖示：共用 skills/（含 _ult、_bar、_cards）和 local/skills/ 兩邊都讀，新存的寫 local/skills/。
"""
import csv
import hashlib
import io
import json
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent          # ninja_auto/
LOCAL = ROOT / "local"
REMOVED = "_removed"
STAT_FIELDS = ("seen", "first", "last", "boss_seen")
STORES = (("cards", "c"), ("monsters", "m"), ("characters", "p"))
APPLIED = LOCAL / "aliases_applied.json"
NODE_OVERRIDES = LOCAL / "node_overrides.json"   # 卡片 → 技能樹節點的手動修正（以前在 data/）
LOG_GLOBS = ["logs/*.json", "logs/*.jsonl", "logs/*.csv", "config.json"]
_ID = re.compile(r"[a-z](\d{4}|-[0-9a-f]{8})")
_LEGACY = re.compile(r"[a-z]\d{4}")
_MISSING = object()


def is_id(s, prefix=None):
    return isinstance(s, str) and bool(_ID.fullmatch(s)) and (prefix is None or s[0] == prefix)


def is_legacy(s):
    return isinstance(s, str) and bool(_LEGACY.fullmatch(s))


def new_id(prefix, taken=()):
    while True:
        k = f"{prefix}-{secrets.token_hex(4)}"
        if k not in taken:
            return k


def read_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_atomic(p, data):
    """先寫 .tmp 再一次換掉，執行到一半停掉也不會留下寫一半的檔案。data 是 bytes 或 str（UTF-8）"""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    tmp.replace(p)


def write_json(p, data, indent=1):
    write_atomic(p, json.dumps(data, ensure_ascii=False, indent=indent))


def blob_sha(data):
    """跟 git 一樣的檔案 hash（git ls-tree 給的就是這個）"""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_sha(p):
    try:
        return blob_sha(Path(p).read_bytes())
    except OSError:
        return None


def same_file(p, h):
    """p 的內容是 git blob h。換行被轉成 CRLF 的（git autocrlf、解壓工具）也算一樣"""
    try:
        b = Path(p).read_bytes()
    except OSError:
        return False
    return h in (blob_sha(b), blob_sha(b.replace(b"\r\n", b"\n")))


def _is_full(entry):
    """本機那筆是完整的一筆（本機新增的），不是只有出現次數／被拿掉的標記"""
    return any(v is not None for f, v in entry.items() if f not in STAT_FIELDS and f != REMOVED)


def _mtime(p):
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return None


class Store:
    """一個資料夾（cards / monsters / characters）的共用 + 本機兩層"""

    def __init__(self, folder):
        self.folder = folder
        self.shared_dir = ROOT / folder
        self.local_dir = LOCAL / folder
        self.shared_index = self.shared_dir / "index.json"
        self.local_index = self.local_dir / "index.json"
        self.shared = {}

    def stamp(self):
        """兩個 index.json 的 mtime：別的程式改過就不一樣"""
        return _mtime(self.shared_index), _mtime(self.local_index)

    def image(self, key, suffix=".png"):
        """圖片路徑：本機有就用本機的，再來共用的；都沒有回本機的路徑（不建資料夾）"""
        lp = self.local_dir / f"{key}{suffix}"
        if lp.exists():
            return lp
        sp = self.shared_dir / f"{key}{suffix}"
        return sp if sp.exists() else lp

    def local_path(self, key, suffix=".png"):
        self.local_dir.mkdir(parents=True, exist_ok=True)
        return self.local_dir / f"{key}{suffix}"

    def remove_local_files(self, key):
        for suffix in (".png", "_icon.png"):
            (self.local_dir / f"{key}{suffix}").unlink(missing_ok=True)

    def load(self):
        """合起來的 {編號: 欄位}。本機只有出現次數、又不在共用裡的（作者刪掉了）不算：
        沒有 family 之類的欄位，CardDB.find 讀 e["family"] 會出錯"""
        self.shared = read_json(self.shared_index, {})
        over = read_json(self.local_index, {})
        data = {}
        for k, e in self.shared.items():
            o = over.get(k) or {}
            if not o.get(REMOVED):
                data[k] = {**e, **o}
        for k, o in over.items():
            if k not in self.shared and not o.get(REMOVED) and _is_full(o) and self.image(k).exists():
                data[k] = dict(o)
        return data

    def overlay(self, data):
        """合起來的 data → 本機那份要存的內容"""
        over = {}
        for k, e in data.items():
            s = self.shared.get(k)
            if s is None:
                over[k] = e
                continue
            d = {f: v for f, v in e.items() if s.get(f, _MISSING) != v}
            d.update({f: None for f in s if f not in e})  # 欄位被拿掉（面板「重新讀取」pop traits_v）
            if d:
                over[k] = d
        for k in self.shared:
            if k not in data:
                over[k] = {REMOVED: True}
        return over

    def save(self, data):
        write_json(self.local_index, self.overlay(data))


# ---------- 技能圖示 ----------
SHARED_SKILLS = ROOT / "skills"
LOCAL_SKILLS = LOCAL / "skills"
UNKNOWN_DIR = LOCAL_SKILLS / "_unknown"   # 標題讀不出來、系列不能確定的圖示（以前在 skills/_unknown）


def icon_dirs(sub=""):
    return [SHARED_SKILLS / sub, LOCAL_SKILLS / sub]


def icon_files(sub="", pattern="*.png"):
    """共用的在前、本機的在後"""
    out = []
    for d in icon_dirs(sub):
        if d.is_dir():
            out += sorted(d.glob(pattern))
    return out


def icon_path(name, sub=""):
    """skills/[sub/]name.png：本機有就用本機的"""
    for d in reversed(icon_dirs(sub)):
        p = d / f"{name}.png"
        if p.exists():
            return p
    return None


def new_icon_path(name, sub=""):
    """存新圖示的位置（local/skills/[sub/]）：兩邊都沒用過的檔名 name.png、name_2.png…"""
    d = LOCAL_SKILLS / sub
    d.mkdir(parents=True, exist_ok=True)
    k = 1
    while True:
        fn = f"{name}.png" if k == 1 else f"{name}_{k}.png"
        if not any((x / fn).exists() for x in icon_dirs(sub)):
            return d / fn
        k += 1


def icons_mtime(sub=""):
    """兩個資料夾的 mtime（有新增／刪除檔案就會變）"""
    return tuple(_mtime(d) for d in icon_dirs(sub))


# ---------- 紀錄檔裡的編號 ----------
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


def _remap(v, mapping):
    if isinstance(v, str):
        return mapping.get(v, v)
    if isinstance(v, list):  # 對到 None（作者刪掉的）就拿掉，不留 null
        return [_remap(x, mapping) for x in v if not (isinstance(x, str) and x in mapping and mapping[x] is None)]
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            k2 = mapping.get(k, k)
            if k2 is None:
                continue
            x = _remap(x, mapping)
            out[k2] = _combine(out[k2], x) if k2 in out else x
        return out
    return v


def rewrite_ids(mapping, base=ROOT):
    """logs/ 的 .json、.jsonl、.csv 和 config.json 裡完全等於舊編號的字串（含 dict 的 key）換成新編號（None = 拿掉）。
    回傳改了幾個檔案"""
    if not mapping:
        return 0
    n = 0
    for g in LOG_GLOBS:
        for p in base.glob(g):
            enc = "utf-8-sig" if p.suffix == ".csv" else "utf-8"
            try:
                text = p.read_text(encoding=enc)
            except OSError:
                continue
            if not any(k in text for k in mapping):
                continue
            if p.suffix == ".csv":
                rows = list(csv.reader(io.StringIO(text)))
                rows = [[c if c not in mapping else (mapping[c] or "") for c in r] for r in rows]
                buf = io.StringIO()
                csv.writer(buf, lineterminator="\n").writerows(rows)
                out = buf.getvalue().encode("utf-8-sig")
            elif p.suffix == ".jsonl":
                lines = []
                for ln in text.splitlines():
                    try:
                        lines.append(json.dumps(_remap(json.loads(ln), mapping), ensure_ascii=False))
                    except ValueError:
                        lines.append(ln)
                out = "\n".join(lines) + "\n"
            elif p.name == "config.json":
                # 設定檔只換有舊編號的欄位、寫之前重讀（ui.md：寫 config.json 要重讀、只改那個欄位；面板可能同時在改）
                try:
                    changed = {k: _remap(v, mapping) for k, v in json.loads(text).items()}
                    cur = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError, AttributeError):
                    continue
                cur.update({k: v for k, v in changed.items() if v != cur.get(k) and k in cur})
                out = json.dumps(cur, ensure_ascii=False, indent=2)
            else:
                try:
                    out = json.dumps(_remap(json.loads(text), mapping), ensure_ascii=False, indent=1)
                except ValueError:
                    continue
            write_atomic(p, out)
            n += 1
    return n


def add_stats(dst, src):
    """出現次數加總、第一次看到留早的、最後一次留晚的"""
    for f in STAT_FIELDS:
        v = src.get(f)
        if v is None:
            continue
        if f == "first":
            dst[f] = min(dst.get(f) or v, v)
        elif f == "last":
            dst[f] = max(dst.get(f) or v, v)
        elif isinstance(v, int):
            dst[f] = (dst.get(f) or 0) + v


# ---------- 作者的合併表、收進共用的本機項目 ----------
def _resolve(aliases, k):
    seen = set()
    while k in aliases and k not in seen:
        seen.add(k)
        k = aliases[k]
    return k


def pending_aliases():
    """還沒套用的 {舊編號: 新編號 或 None}（三個資料夾合起來）"""
    done = read_json(APPLIED, {})
    out = {}
    for folder, _ in STORES:
        al = read_json(ROOT / folder / "aliases.json", {})
        for old in al:
            if old not in done.get(folder, []):
                out[old] = _resolve(al, old)
    return out


def _move_bar_dirs(mapping):
    """角色編號合併了：本機的角色專屬技能欄樣板 local/skills/_bar/<舊編號>/ 搬到新編號（刪掉的角色不動）"""
    import shutil
    for old, new in mapping.items():
        src = LOCAL_SKILLS / "_bar" / old
        if not new or new == old or not src.is_dir():
            continue
        dst = LOCAL_SKILLS / "_bar" / new
        dst.mkdir(parents=True, exist_ok=True)
        for p in src.glob("*.png"):
            if not (dst / p.name).exists():
                shutil.move(str(p), str(dst / p.name))
        if not any(src.iterdir()):
            src.rmdir()


def apply_aliases(say=print):
    """作者在共用 aliases.json 合併／刪掉的編號：本機的出現次數併過去、本機的那份拿掉、紀錄檔改寫。
    可以重跑（套用完才記進 local/aliases_applied.json；改寫紀錄檔重跑也一樣，舊編號已經不在了）"""
    done = read_json(APPLIED, {})
    mapping = {}
    for folder, _ in STORES:
        al = read_json(ROOT / folder / "aliases.json", {})
        todo = {o: _resolve(al, o) for o in al if o not in done.get(folder, [])}
        if not todo:
            continue
        st = Store(folder)
        st.shared = read_json(st.shared_index, {})
        over = read_json(st.local_index, {})
        for old, new in todo.items():
            o = over.pop(old, None)
            st.remove_local_files(old)
            if o and new and not o.get(REMOVED):
                dst = over.setdefault(new, {})
                dst.pop(REMOVED, None)  # 本機以前把 new 併進 old、記成拿掉了：現在 old 換成它，要放回來，不然兩張都不見
                add_stats(dst, o)
        write_json(st.local_index, over)
        if folder == "characters":
            _move_bar_dirs(todo)
        mapping.update(todo)
        done.setdefault(folder, []).extend(todo)
    if mapping:
        mp = {k: v for k, v in mapping.items() if k != v}
        n = rewrite_ids(mp)
        remap_node_overrides(mp)
        write_json(APPLIED, done)
        say(f"套用作者合併的編號 {len(mapping)} 個，改寫紀錄檔 {n} 個")
    return mapping


def mark_aliases_applied():
    """略過合併表：現在的都記成套用過（update.py --skip）"""
    done = read_json(APPLIED, {})
    for folder, _ in STORES:
        lst = done.setdefault(folder, [])
        lst.extend(o for o in read_json(ROOT / folder / "aliases.json", {}) if o not in lst)
    write_json(APPLIED, done)


def remap_node_overrides(mapping):
    """local/node_overrides.json 的卡片編號（key）跟著換"""
    ov = read_json(NODE_OVERRIDES, None)
    if ov and any(k in ov for k in mapping):
        write_json(NODE_OVERRIDES, _remap(ov, mapping))


def tidy(say=print):
    """作者把本機新增的收進共用資料（同一個編號）後：本機那份只留出現次數（作者可能修正了標題、系列，
    留著本機的舊值會一直蓋掉共用的），圖片拿掉。本機只有出現次數、共用又沒有的（作者刪掉了也沒寫合併表）拿掉。
    先存 index 再刪圖：中途停掉重跑時，還認得出哪些是收進去的"""
    n = 0
    for folder, _ in STORES:
        st = Store(folder)
        shared = read_json(st.shared_index, {})
        over = read_json(st.local_index, {})
        promoted = []
        before = dict(over)
        for k in list(over):
            o = over[k]
            if k in shared:
                # 共用的編號、本機也有圖 = 本機新增的被收進去了。本機新增的都是亂數編號（遷移時換過）；
                # 流水號的是共用卡、圖跟版本庫不同被遷移搬過來的，本機改的欄位要留著
                if (st.local_dir / f"{k}.png").exists() and not is_legacy(k):
                    promoted.append(k)
                    o = {f: v for f, v in o.items() if f in STAT_FIELDS}
                else:
                    o = {f: v for f, v in o.items() if shared[k].get(f, _MISSING) != v}
                if o:
                    over[k] = o
                else:
                    over.pop(k)
            elif not o.get(REMOVED) and (not _is_full(o) or not st.image(k).exists()):
                over.pop(k)
        if over != before:
            write_json(st.local_index, over)
        for k in promoted:
            if (st.local_dir / f"{k}.png").exists():
                st.remove_local_files(k)
                n += 1
    # 技能圖示：共用資料夾有一模一樣內容的就拿掉本機的
    if LOCAL_SKILLS.is_dir():
        for p in list(LOCAL_SKILLS.rglob("*.png")):
            rel = p.relative_to(LOCAL_SKILLS)
            if rel.parts[0] == "_unknown":
                continue
            sd = SHARED_SKILLS / rel.parent
            if sd.is_dir():
                b = p.read_bytes()
                if any(q.read_bytes() == b for q in sd.glob("*.png")):
                    p.unlink()
                    n += 1
    if n:
        say(f"已經收進共用資料的本機項目 {n} 個，用共用的")
    return n

