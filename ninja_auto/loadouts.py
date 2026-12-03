"""
依這關 Boss 的免疫／吸收換配裝（大廳的配裝下拉選單，10 套）

配裝本身看不出帶了哪些技能（石頭也能給開場技能，最多 5 個；名稱最多 8 個字寫不下），所以每套的技能這樣決定：
  1. 使用者在面板「配裝」頁填的：config.json 的 loadout_skills = {"第幾組": [技能, ...]}（最優先）
  2. 用這套配裝打過的場次，開場技能欄認出來的系列（logs/runs.jsonl 的 stage.loadout → start）
  3. 配裝名稱裡寫的技能名（例如「閃電雲回血」→ 閃電雲）
第幾組 = 下拉選單由上往下的順序；讀到的名稱存 logs/loadouts.json 的 names，面板改過的存 edited（優先）。
OCR 讀名稱可能讀錯，所以換配裝是點「第幾組」的固定位置，點完再讀大廳的配裝名稱確認。
沒取名的配裝在選單裡顯示編號（5、6…），面板填了技能一樣會被選到；選單沒讀到名稱的組，面板填了技能也會被選。
挑哪一套、排除目前這套都用「第幾組」，不用名稱：兩組可能取一樣的名稱。大廳只看得到名稱，
同名的組技能都一樣就沒差；技能不一樣就不知道現在是哪一組，這關不換（請使用者改成不同名稱）。

每套的分數 = Σ 技能 × (−2.5 × Boss 免疫/吸收 + 0.4 × Boss 弱點)，跟 brain 的 boss_immune / boss_weak 同一套算法。
**只有吸收才換**（使用者 2026-12-04：吸收 = 這技能完全沒用，一定要換；免疫還打得到，石頭 75% 機率無視免疫）：
目前這套有技能被這關的 Boss 吸收，才在「沒有技能被吸收」的配裝裡挑分數最高的；免疫只影響挑哪一套。

下拉選單（2026-12-04 Google Play 版實機量，寬 1440 座標）：標題列 (700, 1670)，點開後往下列出名稱，
一次看得到 5 列（列高約 145），要往上拖才看得到後面的；點名稱就換好、選單自己關掉。
選單會記得上次捲到哪裡，所以每次都先捲回最上面。清單底色是半透明紫（BGR≈91,52,52，關著時同一處≈30,15,14），
後面大廳的字（「第155關門」「自動重複」）會透出來被讀到，所以只收置中（x≈700）的文字。
"""
import json
import re
import time
from collections import Counter
from pathlib import Path

import brain
import tree as treemod

ROOT = Path(__file__).resolve().parent
HEADER = (700, 1670)              # 配裝名稱（下拉選單標題列）
LIST = (1720, 2480, 440, 1010)    # 點開後清單的範圍 (y0, y1, x0, x1)
PAGE_SWIPE = ((700, 2300), (700, 1880))  # 往上拖約 3 列
TOP_ROWS = (1795, 1940, 2085, 2230, 2375)     # 捲到最上面時第 1~5 組的 y
BOTTOM_ROWS = (1805, 1952, 2100, 2245, 2392)  # 捲到最下面時第 6~10 組的 y
W_IMM, W_WEAK = 2.5, 0.4
CACHE = ROOT / "logs" / "loadouts.json"
SLOTS = 10
MAX_SKILLS = 5


def norm(t):
    return re.sub(r"\s", "", t or "").replace("祕", "秘")


def _cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_names():
    """第 1~10 組的名稱：使用者在面板改過的（edited）優先，其他是上次從遊戲選單讀到的"""
    c = _cache()
    names = list(c.get("names") or [])
    for k, v in (c.get("edited") or {}).items():
        i = int(k) - 1
        if 0 <= i < SLOTS:
            names += [""] * (i + 1 - len(names))
            names[i] = norm(v)
    return names


def save_names(names):
    """存從遊戲讀到的名稱（面板改過的 edited 保留）"""
    c = _cache()
    c.update({"names": names, "t": time.strftime("%Y-%m-%d %H:%M:%S")})
    _write(c)


def set_edited(slot, name):
    """面板改第幾組的名稱；空字串 = 不改，用遊戲讀到的"""
    c = _cache()
    ed = dict(c.get("edited") or {})
    if norm(name):
        ed[str(slot)] = norm(name)
    else:
        ed.pop(str(slot), None)
    c["edited"] = ed
    _write(c)


def _write(c):
    import os
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, CACHE)


def slots_named(name, names=None):
    """名稱 → 叫這個名稱的所有組（1 起算，由小到大）。面板改過的名稱、遊戲讀到的名稱都比；
    沒取名的組在遊戲裡顯示編號，選單沒讀到的話「5」就當第 5 組"""
    name = norm(name)
    if not name:
        return []
    out = set()
    for lst in (names if names is not None else load_names(), _cache().get("names") or []):
        out |= {i + 1 for i, n in enumerate(lst) if n == name}
    if not out and is_numbered(name) and 1 <= int(name) <= SLOTS:
        out = {int(name)}
    return sorted(out)


def slot_of(name, names=None):
    """名稱 → 第幾組；只有一組叫這個名稱才回傳，沒有或同名的不只一組回傳 None"""
    s = slots_named(name, names)
    return s[0] if len(s) == 1 else None


def label(slot, name=""):
    """日誌用：「第 3 組（閃電雲）」；沒取名（只顯示編號）的不重複寫名稱"""
    name = norm(name)
    return f"第 {slot} 組" + (f"（{name}）" if name and not is_numbered(name) else "")


def families_from_name(name, categories):
    """名稱裡寫的技能系列（長的先比，「閃電雲」不會被當成「閃電網」）"""
    name = norm(name)
    found = []
    for c in sorted(set(categories) | set(treemod.ALIAS), key=len, reverse=True):
        i = name.find(c)
        if i >= 0:
            name = name.replace(c, "|" * len(c))
            found.append((i, treemod.ALIAS.get(c, c)))
    out = []
    for _, c in sorted(found):
        if c not in out:
            out.append(c)
    return out


def history():
    """配裝名稱 → 用它打過的場次最常見的開場技能"""
    seen = {}
    try:
        for line in (ROOT / "logs" / "runs.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            lo = norm((r.get("stage") or {}).get("loadout"))
            if lo and r.get("start"):
                seen.setdefault(lo, Counter())[tuple(r["start"])] += 1
    except OSError:
        pass
    return {k: list(v.most_common(1)[0][0]) for k, v in seen.items()}


def families(slot, name, categories, hist=None, cfg=None, names=None):
    """第 slot 組（None = 不知道第幾組）帶的技能：面板填的 > 打過的場次 + 名稱裡寫的。
    打過的場次只記名稱，所以同名的組不只一個時不看（分不出是哪一組打的）"""
    manual = ((cfg or {}).get("loadout_skills") or {}).get(str(slot)) if slot else None
    if manual:
        return [treemod.ALIAS.get(c, c) for c in manual][:MAX_SKILLS]
    hist = history() if hist is None else hist
    fam = list(hist.get(norm(name), [])) if len(slots_named(name, names)) <= 1 else []
    for c in families_from_name(name, categories):
        if c not in fam:
            fam.append(c)
    return fam


def resolve_current(name, categories, cfg=None, names=None):
    """大廳顯示的配裝名稱 → (第幾組或 None, 帶的技能, 叫這個名稱的組)。
    同名的組不只一個：技能都一樣就回傳那些技能（第幾組 None），不一樣就回傳空的技能（不知道現在是哪一組）"""
    names = load_names() if names is None else names
    cand = slots_named(name, names)
    hist = history()
    fams = [families(s, name, categories, hist, cfg, names) for s in cand] or [families(None, name, categories, hist, cfg, names)]
    if len(cand) == 1:
        return cand[0], fams[0], cand
    same = all(sorted(f) == sorted(fams[0]) for f in fams)
    return None, (fams[0] if same else []), cand


def score(fams, bosses):
    """回傳 (分數, 說明)"""
    tot, why = 0.0, []
    for f in fams:
        el = treemod.ELEMENT.get(f)
        imm = max((brain.boss_block(t, el, f) for t in bosses), default=0.0)
        keys = [el, f, "全部"] + (["投射體"] if f in brain.PROJECTILE else [])
        weak = sum((sum(t.get("weak", {}).get(k, 0) for k in keys) - sum(t.get("resist", {}).get(k, 0) for k in keys)) / 100
                   for t in bosses) / max(1, len(bosses))
        tot += -W_IMM * imm + W_WEAK * max(-1.0, min(2.0, weak))
        if imm:
            why.append(f"{f}{'被吸收' if imm >= brain.ABSORB else '被免疫'}")
        elif weak > 0:
            why.append(f"{f}打弱點")
    return tot, why


def absorbed(fams, bosses):
    """被這關任何一隻 Boss 吸收的技能"""
    return [f for f in fams
            if max((brain.boss_block(t, treemod.ELEMENT.get(f), f) for t in bosses), default=0) >= brain.ABSORB]


def is_numbered(name):
    """沒取名的配裝在選單裡只顯示編號"""
    return bool(re.fullmatch(r"\d{1,2}", norm(name)))


class Chooser:
    def __init__(self, dev, det, categories):
        import stageinfo
        self.S = stageinfo
        self.dev, self.det, self.cats = dev, det, categories

    def _shot(self):
        return self.S.scaled(self.dev.screencap())

    def _tap(self, p):
        raw = self.dev.screencap()
        self.dev.tap(*self.S.tap_point(raw, p))

    @staticmethod
    def is_open(s):
        """清單左邊那條是不是選單的紫色底"""
        # 2100 以下關著時是紫色的「關門掃蕩」按鈕，別算進來
        m = s[LIST[0] + 30:2100, LIST[2] + 8:LIST[2] + 28].reshape(-1, 3).mean(0)
        return m[0] > 65 and m[0] - m[1] > 20

    def _rows(self, s):
        """清單裡看得到的列：[(名稱, 中心 y)]；選單沒開回傳 []"""
        import ocr
        if not self.is_open(s):
            return []
        y0, y1, x0, x1 = LIST
        out = []
        for t, (bx0, by0, bx1, by1) in ocr.read_boxes(s[y0:y1, x0:x1]):
            t = norm(t)
            if t and by1 - by0 >= 30 and abs(x0 + (bx0 + bx1) / 2 - HEADER[0]) <= 60:
                out.append((t, y0 + (by0 + by1) // 2))
        return out

    def _swipe(self, up=True):
        (xa, ya), (xb, yb) = PAGE_SWIPE
        if not up:
            ya, yb = yb, ya
        raw = self.dev.screencap()
        self.dev.swipe(*self.S.tap_point(raw, (xa, ya)), *self.S.tap_point(raw, (xb, yb)), 0.5)
        time.sleep(1.0)

    def _open(self):
        self._tap(HEADER)
        time.sleep(1.0)
        if not self.is_open(self._shot()):
            return None
        for _ in range(3):  # 選單記得上次捲到哪裡：先捲回最上面
            self._swipe(False)
        rows = self._rows(self._shot())
        return rows or None

    def scan(self):
        """打開選單、由上往下讀全部名稱（不關選單）。回傳名稱清單或 None（選單沒打開）"""
        rows = self._open()
        if rows is None:
            return None
        names = [t for t, _ in rows]
        for _ in range(3):
            self._swipe(True)
            new = [t for t, _ in self._rows(self._shot()) if t not in names]
            if not new:
                break
            names += new
        return names

    def pick_slot(self, slot):
        """選單開著：點第 slot 組。用固定位置（捲到最上面 1~5 組、捲到最下面 6~10 組），不靠 OCR 讀名稱。
        回傳有沒有點"""
        if not 1 <= slot <= SLOTS:
            return False
        for _ in range(3):
            self._swipe(slot > 5)
        rows = TOP_ROWS if slot <= 5 else BOTTOM_ROWS
        self._tap((HEADER[0], rows[(slot - 1) % 5]))
        time.sleep(1.2)
        return True

    def close(self):
        if self.is_open(self._shot()):
            self._tap(HEADER)
            time.sleep(0.8)


def decide(exclude, bosses, names, categories, cfg=None):
    """目前的配裝有技能被吸收時挑要換的組。exclude = 目前可能是的組（不換回去）。
    回傳 (要換的第幾組或 None, 每組的分數表 [(第幾組, 名稱, 分數, 技能, 說明, 有沒有被吸收)], 提示訊息)。
    選單沒讀到名稱的組（names 比較短、或名稱是空的），面板有填技能也算"""
    hist = history()
    table, unknown = [], []
    for slot in range(1, SLOTS + 1):
        n = names[slot - 1] if slot <= len(names) else ""
        fam = families(slot, n, categories, hist, cfg, names)
        if not fam:
            if n:
                unknown.append(label(slot, n))
            continue
        sc, why = score(fam, bosses)
        table.append((slot, n, sc, fam, why, bool(absorbed(fam, bosses))))
    notes = []
    if unknown:
        notes.append(f"{'、'.join(unknown)} 不知道帶了哪些技能、不會被選到：請到面板「配裝」頁填上它的技能")
    ok = [r for r in table if not r[5] and r[0] not in exclude]
    if not ok:
        notes.append("每一套知道技能的配裝都有技能被這關的 Boss 吸收")
        return None, table, notes
    return max(ok, key=lambda r: r[2])[0], table, notes
