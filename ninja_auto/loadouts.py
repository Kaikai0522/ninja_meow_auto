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
目前這套有技能被這關的 Boss 吸收，才在「沒有技能被吸收」的配裝裡挑；免疫只影響挑哪一套。
挑法：面板「配裝」頁排了優先順序（config.json 的 loadout_order = [第幾組, ...]）就照順序挑第一個沒被吸收的，
沒排進順序的組排在後面、彼此比分數；完全沒排 = 挑分數最高的。

下拉選單（2026-12-04 Google Play 版實機量，寬 1440 座標）：標題列 (700, 1670)，點開後往下列出名稱，
一次看得到 5 列（列高約 145），要往上拖才看得到後面的；點名稱就換好、選單自己關掉。
選單會記得上次捲到哪裡，所以先讀看得到的列、跟上次讀到的名稱比，不在最上面才拖（每拖一下都讀一次，到了就停）。清單底色是半透明紫（BGR≈91,52,52，關著時同一處≈30,15,14），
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
TAP_TRIES = 3  # 點了畫面沒變（電腦版背景點擊偶爾沒吃到）最多點幾下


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
    """存從遊戲讀到的名稱（面板改過的 edited 保留）；這次沒讀到的組（空字串）沿用上次的"""
    c = _cache()
    old = list(c.get("names") or [])
    names = [n or (old[i] if i < len(old) else "") for i, n in enumerate(names)]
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


def char_history():
    """配裝名稱 → 用它打過的場次最常見的主角（大廳頭像編號 pXXXX）。配裝跟角色綁在一起換"""
    seen = {}
    try:
        for line in (ROOT / "logs" / "runs.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                st = json.loads(line).get("stage") or {}
            except ValueError:
                continue
            lo, ch = norm(st.get("loadout")), st.get("char")
            if lo and ch:
                seen.setdefault(lo, Counter())[ch] += 1
    except OSError:
        pass
    return {k: v.most_common(1)[0][0] for k, v in seen.items()}


def char_of(slot=None, start=None, cfg=None, names=None, hist=None):
    """第 slot 組（不知道第幾組就給開場技能 start）的主角：那組名稱打過的場次的大廳頭像；
    沒打過就看面板填了一模一樣技能的另一組（多半是同一個角色換石頭）。不知道或對到不只一個角色回傳 None"""
    names = load_names() if names is None else names
    hist = char_history() if hist is None else hist
    sk = {k: {treemod.ALIAS.get(c, c) for c in v or []} for k, v in ((cfg or {}).get("loadout_skills") or {}).items()}

    def by_name(i):
        name = names[i - 1] if 0 < i <= len(names) else ""
        return hist.get(norm(name)) if name and len(slots_named(name, names)) <= 1 else None

    if slot is not None:
        if by_name(int(slot)):
            return by_name(int(slot))
        want = sk.get(str(slot))
    else:
        want = {treemod.ALIAS.get(c, c) for c in start or []}
    if not want:
        return None
    got = {by_name(int(k)) for k, v in sk.items() if v == want} - {None}
    return got.pop() if len(got) == 1 else None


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
        self.pos = None  # 清單捲到哪：top / bottom / None（不知道）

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

    def _raw_names(self):
        """上次從選單讀到的名稱（遊戲裡顯示的，不含面板改的），用來判斷清單現在捲到哪"""
        return list(_cache().get("names") or [])

    def _at_end(self, rows, top, raw):
        """看得到的列是不是已經在清單最上面（top）／最下面：第一列（最後一列）是第 1（最後一）組、而且在固定位置"""
        if not rows or len(raw) < SLOTS:
            return None  # 不知道名稱：只能拖了看有沒有動
        t, y = rows[0] if top else rows[-1]
        want = raw[0] if top else raw[SLOTS - 1]
        ref = TOP_ROWS[0] if top else BOTTOM_ROWS[-1]
        return t == want and abs(y - ref) <= 45

    def _goto(self, top):
        """選單開著：捲到最上面（top）或最下面。先看現在的位置，已經到了就不拖
        （以前固定拖 3 下：選單本來就在最上面時，拖了清單不會動，看起來像在亂點畫面）。回傳最後看到的列"""
        if self.pos == ("top" if top else "bottom"):
            return None
        raw = self._raw_names()
        rows = self._rows(self._shot())
        for _ in range(4):
            end = self._at_end(rows, top, raw)
            if end:
                break
            self._swipe(not top)
            new = self._rows(self._shot())
            if [t for t, _ in new] == [t for t, _ in rows]:  # 拖了沒動 = 到底了（名稱跟上次讀的不一樣時靠這個）
                rows = new
                break
            rows = new
        self.pos = "top" if top else "bottom"
        return rows

    def _open(self):
        """點配裝名稱打開選單；沒打開（點擊沒吃到）就再點，最多 3 下。回傳 True 或 None"""
        self.pos = None  # 選單會記得上次捲到哪裡
        for _ in range(TAP_TRIES):
            self._tap(HEADER)
            time.sleep(1.0)
            if self.is_open(self._shot()):
                return True
        return None

    @staticmethod
    def _by_slot(rows, top):
        """捲到最上面（最下面）時看得到的列 → {第幾組: 名稱}：照固定位置對，滑到一半、半截的列不算"""
        ys = TOP_ROWS if top else BOTTOM_ROWS
        out = {}
        for t, y in rows:
            k = min(range(5), key=lambda i: abs(ys[i] - y))
            if abs(ys[k] - y) <= 45:
                out[k + 1 + (0 if top else 5)] = t
        return out

    def scan(self):
        """打開選單、讀全部名稱（不關選單）。回傳 10 組的名稱清單（讀不到的那組是空字串）或 None（選單沒打開）。
        只讀「最上面」和「最下面」兩頁，照固定位置對第幾組：以前每拖一下就把新看到的名稱接在後面，
        滑到一半的列被讀成「闪電雲」多出一組，後面的組號全部錯位"""
        if self._open() is None:
            return None
        rows = self._goto(True)
        got = self._by_slot(rows if rows is not None else self._rows(self._shot()), True)
        rows = self._goto(False)
        got.update(self._by_slot(rows if rows is not None else self._rows(self._shot()), False))
        if not got:
            return None
        return [got.get(i, "") for i in range(1, SLOTS + 1)]

    def pick_slot(self, slot):
        """點第 slot 組。用固定位置（捲到最上面 1~5 組、捲到最下面 6~10 組），不靠 OCR 讀名稱；
        選單沒開會先打開。回傳有沒有點"""
        if not 1 <= slot <= SLOTS:
            return False
        if not self.is_open(self._shot()) and self._open() is None:
            return False
        self._goto(slot <= 5)
        rows = TOP_ROWS if slot <= 5 else BOTTOM_ROWS
        for _ in range(TAP_TRIES):  # 點了名稱選單會自己關掉；還開著 = 沒點到，同一個位置再點
            self._tap((HEADER[0], rows[(slot - 1) % 5]))
            time.sleep(1.2)
            if not self.is_open(self._shot()):
                break
        self.pos = None
        return True

    def close(self):
        """關掉選單；點了還開著就再點（最多 3 下）。選單沒關，大廳的「進入關門」會被蓋住"""
        for _ in range(TAP_TRIES):
            if not self.is_open(self._shot()):
                break
            self._tap(HEADER)
            time.sleep(0.8)
        self.pos = None


def allowed(cfg=None):
    """使用者允許自動換過去的組（面板「配裝」頁每組的「自動可換」）：config.json 的 loadout_auto；沒設定 = 全部"""
    v = (cfg or {}).get("loadout_auto")
    if v is None:
        return set(range(1, SLOTS + 1))
    return {int(x) for x in v if str(x).isdigit() and 1 <= int(x) <= SLOTS}


def order(cfg=None):
    """使用者排的優先順序（面板「配裝」頁的「優先」）：config.json 的 loadout_order = [第幾組, ...]，前面的先選"""
    out = []
    for x in (cfg or {}).get("loadout_order") or []:
        if str(x).isdigit() and 1 <= int(x) <= SLOTS and int(x) not in out:
            out.append(int(x))
    return out


def rank_key(cfg=None):
    """排序用：排了優先順序的照順序在前，其他的照分數高到低。table 的列 (第幾組, 名稱, 分數, ...)"""
    pri = {s: i for i, s in enumerate(order(cfg))}
    return lambda r: (pri.get(r[0], len(pri)), -r[2])


def decide(exclude, bosses, names, categories, cfg=None):
    """目前的配裝有技能被吸收時挑要換的組。exclude = 目前可能是的組（不換回去）。
    只在使用者允許自動換的組（allowed）裡挑；沒被吸收的組照使用者排的優先順序（order），沒排的比分數。
    回傳 (要換的第幾組或 None, 每組的分數表 [(第幾組, 名稱, 分數, 技能, 說明, 有沒有被吸收)], 提示訊息)。
    選單沒讀到名稱的組（names 比較短、或名稱是空的），面板有填技能也算"""
    hist = history()
    table, unknown = [], []
    ok_slots = allowed(cfg)
    for slot in range(1, SLOTS + 1):
        if slot not in ok_slots:
            continue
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
    if not ok_slots:
        notes.append("面板「配裝」頁沒有勾任何一組「自動可換」")
    elif not ok:
        notes.append(("每一套" if len(ok_slots) == SLOTS else "勾了「自動可換」的") + "知道技能的配裝都有技能被這關的 Boss 吸收")
        return None, table, notes
    return min(ok, key=rank_key(cfg))[0], table, notes
