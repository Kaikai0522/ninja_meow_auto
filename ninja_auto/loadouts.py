"""
依這關 Boss 的免疫／吸收換配裝（大廳的配裝下拉選單，10 套）

配裝本身看不出帶了哪些技能（飾品也能給開場技能，最多 5 個；名稱最多 8 個字寫不下），所以每套的技能這樣決定：
  1. 使用者在面板「配裝」頁填的：config.json 的 loadout_skills = {"第幾組": [技能, ...]}（最優先）
  2. 用這套配裝打過的場次，開場技能欄認出來的系列（logs/runs.jsonl 的 stage.loadout → start）
  3. 配裝名稱裡寫的技能名（例如「閃電雲回血」→ 閃電雲）
第幾組 = 下拉選單由上往下的順序；讀到的名稱存 logs/loadouts.json 的 names，面板改過的存 edited（優先）。
換配裝先照文字點（那組名稱只有一組在用、讀到的字完全一樣、跟畫面上其他列的上下距離對得上）；
對不上就拖到頂／底點「第幾組」的固定位置（OCR 可能讀錯）。點完再讀大廳的配裝名稱確認。
沒取名的配裝在選單裡顯示編號（5、6…），面板填了技能一樣會被選到；選單沒讀到名稱的組，面板填了技能也會被選。
挑哪一套、排除目前這套都用「第幾組」，不用名稱：兩組可能取一樣的名稱。大廳只看得到名稱，
同名的組技能都一樣就沒差；技能不一樣就不知道現在是哪一組，這關不換（請使用者改成不同名稱）。

每套的分數 = Σ 技能 × (−2.5 × Boss 免疫/吸收 + 0.4 × Boss 弱點)，跟 brain 的 boss_immune / boss_weak 同一套算法。
**只有吸收才換**（使用者 2026-12-04：吸收 = 這技能完全沒用，一定要換；免疫還打得到，飾品 75% 機率無視免疫）：
目前這套有技能被這關的 Boss 吸收，才在「沒有技能被吸收」的配裝裡挑；免疫只影響挑哪一套。
挑法：面板「配裝」頁排了優先順序（config.json 的 loadout_order = [第幾組, ...]）就照順序挑第一個沒被吸收的，
沒排進順序的組排在後面、彼此比分數；完全沒排 = 挑分數最高的。

下拉選單（2026-12-04 Google Play 版實機量，寬 1440 座標）：標題列 (700, 1670)，點開後往下列出名稱，
一次看得到 5 列（列高約 145），要往上拖才看得到後面的；點名稱就換好、選單自己關掉。
選單打開時會捲到目前選的那組（起點不一定在頭尾），所以一律拖到「拖了不動、第一列停在固定位置」才算到頂，讀名稱時一路用同名的列算移動距離（Chooser.scan）。清單底色是半透明紫（BGR≈91,52,52，關著時同一處≈30,15,14），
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
TOP_ROWS = (1793, 1939, 2086, 2232, 2377)     # 捲到最上面時第 1~5 組的 y（2026-12-08 電腦版實測）
BOTTOM_ROWS = (1806, 1952, 2097, 2244, 2387)  # 捲到最下面時第 6~10 組的 y
ROW_H = 146                                   # 列高
FULL_SCROLL = TOP_ROWS[0] + 5 * ROW_H - BOTTOM_ROWS[0]  # 從最上面捲到最下面共移動多少（約 717 px）
ALIGN_TOL = 40                                # 列的位置誤差
MAX_SWIPES = 10                               # 拖到頂（底）最多拖幾下：一下約捲 2.7 組，模擬器可能更少
DIGIT_FIX = str.maketrans({"q": "9", "g": "9", "o": "0", "O": "0", "l": "1", "I": "1", "|": "1", "i": "1",
                           "s": "5", "S": "5", "z": "2", "Z": "2", "b": "6", "B": "8"})
W_IMM, W_WEAK = 2.5, 0.4
CACHE = ROOT / "logs" / "loadouts.json"
TASK = ROOT / "logs" / "task_loadout.json"  # 任務用第幾組、陰陽之鏡換成第幾組（見 mirror_team）
SLOTS = 10
MAX_SKILLS = 5
TAP_TRIES = 3  # 點了畫面沒變（電腦版背景點擊偶爾沒吃到）最多點幾下
# 點了之後等選單開（關）最多幾秒才當作沒點到、再點一下。這台電腦 0.2 秒就開好，但慢的電腦遊戲會延遲；
# 以前只等 1 秒（關只等 0.8 秒）就再點，選單其實正要打開（關掉），多點的那一下又把它關掉（打開），
# 看起來一直開開關關（2026-12-09 使用者回報，那台讀一次要 22 秒、這台 5 秒）
TAP_WAIT = 3.0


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


def _write(c, path=None):
    import os
    path = path or CACHE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ---------- 任務與陰陽之鏡循環：換回任務的出戰組合 ----------
# 遊戲裡任務和陰陽之鏡共用「目前的出戰組合」，在鏡選隊伍，任務那邊也跟著變（2026-12-26 使用者回報）。
# 記在檔案裡：停在陰陽之鏡、下次按開始才進入任務也換得回去
def _task():
    try:
        d = json.loads(TASK.read_text(encoding="utf-8"))
        return d.get("task"), list(d.get("mirror") or [])
    except (OSError, ValueError, AttributeError, TypeError):
        return None, []


def _save_task(task, mirror):
    if (task, mirror) != _task():
        _write({"task": task, "mirror": mirror}, TASK)


def mirror_team(chosen, slot):
    """陰陽之鏡的屬性頁要用第 slot 組（點隊伍前、按入場前都呼叫）。chosen = 頁面上現在選的組（None = 看不出來）：
    不是程式在鏡裡換的，就是任務用的那組，記下來"""
    task, ours = _task()
    if chosen is not None and chosen not in ours:
        task, ours = chosen, []
    # 剛點的不一定點到，原本那組也留著；確定選到了才只剩這組
    _save_task(task, [slot] if chosen == slot else [s for s in ours if s != slot] + [slot])


def mirror_clear():
    """現在的出戰組合就是任務要用的（換回來了、或使用者自己改過）"""
    _save_task(_task()[0], [])


def note_task(name, names=None):
    """循環開始時在「任務」頁面看到的出戰組合 = 任務用的那組，記下來。回傳第幾組；看不出來回傳 None。
    上次停在陰陽之鏡、頁面上還是鏡用的那組時不算：照上次記的，進入任務時會換回來"""
    back = task_back(name, names)
    if back is not None:
        return back
    cur, task = slots_named(name, names), _task()[0]
    if not cur:
        return None  # 讀不出是哪一組：留著上次記的
    slot = cur[0] if len(cur) == 1 else task if task in cur else None  # 同名的不只一組：沿用上次記的
    _save_task(slot, [])
    return slot


def task_label():
    """任務用的那組，例：「第 5 組（大河）」"""
    slot, names = _task()[0], load_names()
    return label(slot, names[slot - 1] if slot and slot <= len(names) else "")


def task_back(name, names=None):
    """「任務」頁面顯示的出戰組合名稱 → 要換回第幾組；不用換回傳 None"""
    task, ours = _task()
    if not ours or task is None:
        return None
    cur = slots_named(name, names)
    if cur and not set(cur) & set(ours):  # 使用者自己換成別組了
        mirror_clear()
        return None
    if task in cur and (task in ours or len(cur) == 1):
        mirror_clear()
        return None
    return task  # 讀不出是哪一組、或跟鏡用的那組同名時也點一次：本來就是那組的話點了沒差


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
    沒打過就看面板填了一模一樣技能的另一組（多半是同一個角色換飾品）。不知道或對到不只一個角色回傳 None"""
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
        self._log({"rows": out}, s)
        return out

    def _swipe(self, up=True):
        (xa, ya), (xb, yb) = PAGE_SWIPE
        if not up:
            ya, yb = yb, ya
        raw = self.dev.screencap()
        self.dev.swipe(*self.S.tap_point(raw, (xa, ya)), *self.S.tap_point(raw, (xb, yb)), 0.5)
        time.sleep(0.6)
        self._log({"swipe": "up" if up else "down"})

    def _after_swipe(self):
        """拖完讀清單：等清單停下來（慢的電腦拖完還在滑）再回傳看得到的列"""
        return self._settled()

    def _wait(self, want_open):
        """等選單變成開著（want_open）或關著，最多 TAP_WAIT 秒。回傳有沒有等到"""
        t0 = time.time()
        while True:
            time.sleep(0.2)
            if self.is_open(self._shot()) == want_open:
                return True
            if time.time() - t0 > TAP_WAIT:
                return False

    @staticmethod
    def _shift(a, b):
        """兩次讀到的列 → 清單移動了多少 px（b 的 y − a 的 y）。用同名的列對：兩組可能同名，所以取
        最多對組都同意的位移。沒有同名的列（拖太遠、讀不到）回傳 None"""
        ds = [yb - ya for ta, ya in a for tb, yb in b if ta == tb]
        if not ds:
            return None
        return max(ds, key=lambda d: (sum(abs(d - e) <= 12 for e in ds), -abs(d)))

    @staticmethod
    def _aligned(rows, top):
        """捲到最上面（最下面）時，第一列（最後一列）一定停在固定位置"""
        if not rows:
            return False
        y = rows[0][1] if top else rows[-1][1]
        return abs(y - (TOP_ROWS[0] if top else BOTTOM_ROWS[-1])) <= ALIGN_TOL

    def _goto(self, top, confirm=1, rows=None):
        """選單開著：一直拖到最上面（top）或最下面。拖了清單沒動、而且第一（最後）列停在固定位置才算到了；
        拖了 MAX_SWIPES 下還沒到、選單被關掉 → 回傳 None。到了回傳那時看到的列。rows = 剛讀好（已停下來）的列，省得再讀一次。
        選單打開時會捲到目前選的那組，所以起點可能在任何位置；以前最多拖 4 下、沒檢查就當作到了，
        拖一下捲得比較少的模擬器（以前的雷電 ADB，2026-12-09 已刪掉）停在中間，第 1~5 組全部對不上（2026-12-08 使用者回報）"""
        if self.pos == ("top" if top else "bottom"):
            return self._rows(self._shot())
        rows = rows if rows is not None else self._settled()
        if confirm == 1 and self._known_end(rows, top):  # 已經在頂（底）就不拖：拖了不動，看起來像在亂點
            self.pos = "top" if top else "bottom"
            return rows
        still = 0
        for _ in range(MAX_SWIPES + confirm):
            if not rows:
                return None
            self._swipe(not top)
            new = self._after_swipe()
            d = self._shift(rows, new)
            still = still + 1 if d is not None and abs(d) <= 10 and self._aligned(new, top) else 0
            if still >= confirm:  # confirm=2：拖曳偶爾沒被遊戲收到，連續兩下都沒動才算
                self.pos = "top" if top else "bottom"
                return new
            rows = new
        return None

    def _settled(self, tries=3):
        """等清單停下來再讀：選單剛打開時還在往上滑的動畫中（2026-12-08 實測第一張比停好的位置高 42 px），
        連續兩張位置一樣才回傳。等不到也回傳最後讀到的列，有沒有真的停下來記在 self.still"""
        self.still = False
        rows = self._rows(self._shot())
        for _ in range(tries):
            time.sleep(0.4)
            new = self._rows(self._shot())
            d = self._shift(rows, new)
            if d is not None and abs(d) <= 10:
                self.still = True
                return new
            rows = new
        return rows

    def _known_end(self, rows, top):
        """不用拖就知道已經在頂（底）：第一（最後）列是上次讀到的第 1（10）組、這個名稱只有一組在用、位置也對"""
        names = list(_cache().get("names") or [])
        if len(names) < SLOTS or not self._aligned(rows, top):
            return False
        want = names[0] if top else names[SLOTS - 1]
        return bool(want) and names.count(want) == 1 and (rows[0] if top else rows[-1])[0] == want

    @staticmethod
    def _slot_text(t, slot):
        """沒取名的組顯示編號，OCR 偶爾把「9」讀成「q」之類：換掉常見的錯字後剛好是這組的編號，就當作編號"""
        if t == str(slot):
            return t
        fixed = t.translate(DIGIT_FIX)
        return fixed if fixed == str(slot) else t

    def scan(self, tries=3):
        """打開選單、讀全部名稱（不關選單）；讀不完整就從頭再讀，最多 tries 次。說明見 _scan_once"""
        self._log_reset()
        self._scanned = True  # 接著 pick_slot 時不清掉這次讀選單的紀錄
        for i in range(tries):
            names = self._scan_once(confirm=1 if i == 0 else 2)  # 重讀時頭尾都連續確認兩下
            if names or self.why == "出戰組合選單沒有打開":
                return names
            self._log({"retry": i + 1, "why": self.why})
            self.pos = None
        return None

    def _scan_once(self, confirm=1):
        """打開選單、讀全部名稱（不關選單）。回傳 10 組的名稱清單；選單沒打開、或讀不完整回傳 None（原因在 self.why）。
        先拖到最上面，第 1 列 = 第 1 組；再一下一下往下拖到最下面，每拖一下用同名的列算清單移動了多少，
        把每列換算回「捲到最上面時的位置」→ 第幾組。拖到底時總共移動的距離一定是 5 組（約 717 px），
        不是就表示中間有一步沒對上（例如以為到頂其實沒有），不採用"""
        self.why = ""
        if not self.is_open(self._shot()) and self._open() is None:
            self.why = "出戰組合選單沒有打開"
            return None
        rows = self._goto(True, confirm)
        if rows is None:
            self.why = "拖不到選單最上面"
            return None
        seen = {}  # 第幾組 → [讀到的名稱, ...]
        offset = 0  # 清單從最上面往上捲了多少 px

        def collect(rows):
            for t, y in rows:
                k = (y + offset - TOP_ROWS[0]) / ROW_H
                slot = round(k) + 1
                if abs(k - round(k)) * ROW_H <= ALIGN_TOL and 1 <= slot <= SLOTS:
                    seen.setdefault(slot, []).append(self._slot_text(t, slot))

        collect(rows)
        still = 0
        for _ in range(MAX_SWIPES + confirm):
            self._swipe(True)
            new = self._after_swipe()
            if not new:
                self.why = "選單在讀的途中被關掉了"
                return None
            d = self._shift(rows, new)
            if d is None:
                self.why = "拖一下之後對不上前一張的名稱"
                return None
            offset -= d
            collect(new)
            rows = new
            still = still + 1 if abs(d) <= 10 and self._aligned(new, False) else 0
            # 從頂端算起已經捲了整整 5 組、最後一列也對齊 = 一定到底了（不能再往下捲），不用再拖一下確認
            if still >= confirm or (confirm == 1 and abs(offset - FULL_SCROLL) <= 15 and self._aligned(new, False)):
                break
        else:
            self.why = "拖不到選單最下面"
            return None
        self.pos = "bottom"
        if abs(offset - FULL_SCROLL) > ALIGN_TOL:
            self.why = f"從最上面拖到最下面移動了 {offset} px，應該是約 {FULL_SCROLL} px"
            return None
        names = [Counter(seen[i]).most_common(1)[0][0] if i in seen else "" for i in range(1, SLOTS + 1)]
        missing = [i for i in range(1, SLOTS + 1) if not names[i - 1]]
        if missing:
            self.why = "第 " + "、".join(map(str, missing)) + " 組沒讀到"
            return None
        self._log({"names": names, "offset": offset})
        return names

    # ---- 除錯紀錄：最近一次讀選單的每張截圖（選單那塊）和讀到的列，放 shots/loadmenu/，使用者回報讀錯時看這個 ----
    def _log_reset(self):
        d = ROOT / "shots" / "loadmenu"
        try:
            for p in d.glob("*"):
                p.unlink()
        except OSError:
            pass
        self._n = 0

    def _log(self, rec, img=None):
        try:
            import cv2
            d = ROOT / "shots" / "loadmenu"
            d.mkdir(parents=True, exist_ok=True)
            if img is not None:
                self._n = getattr(self, "_n", 0) + 1
                rec = {"n": self._n, **rec}
                cv2.imencode(".png", img[1600:2560, 300:1140])[1].tofile(str(d / f"{self._n:02d}.png"))
            with open(d / "rows.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%H:%M:%S"), **rec}, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _open(self):
        """點配裝名稱打開選單；沒打開（點擊沒吃到）就再點，最多 3 下。回傳 True 或 None"""
        self.pos = None  # 選單會記得上次捲到哪裡
        for _ in range(TAP_TRIES):
            if self.is_open(self._shot()):  # 上一下其實有點到、只是很慢才打開
                return True
            self._tap(HEADER)
            if self._wait(True):
                return True
        return None

    @staticmethod
    def _row_slot(t, names):
        """讀到的一列 → 第幾組：名稱不是編號、10 組裡只有一組叫這個名稱才回傳，否則 None"""
        if not t or is_numbered(t):
            return None
        s = slots_named(t, names)
        return s[0] if len(s) == 1 else None

    def _find_row(self, slot, rows, names=None):
        """第 slot 組在畫面上那列的 y，照文字找：那列讀到的字完全等於這組的名稱、名稱只有一組在用、不是編號，
        而且畫面上至少還有一列認得出是第幾組、跟它的上下距離對得上（防名稱快取過期：遊戲裡改過名稱或對調）。
        找不到回傳 None（改用拖到頂／底點固定位置）"""
        names = names if names is not None else load_names()
        known = [(s, y) for t, y in rows if (s := self._row_slot(t, names))]
        hit = [y for s, y in known if s == slot]
        if len(hit) != 1:
            return None
        y = hit[0]
        if not TOP_ROWS[0] - ALIGN_TOL <= y <= BOTTOM_ROWS[-1] + ALIGN_TOL:  # 只露出一半的列，點了可能點到標題或外面
            return None
        others = [(s, yo) for s, yo in known if s != slot]
        if not others or any(abs((yo - y) - (s - slot) * ROW_H) > ALIGN_TOL for s, yo in others):
            return None
        return y

    def pick_slot(self, slot):
        """點第 slot 組。先照文字點（_find_row：選單打開時那組就在畫面上，不用拖）；找不到才拖到最上面（1~5 組）
        或最下面（6~10 組）點固定位置。選單沒開會先打開。回傳有沒有點（拖不到頂／底就不點，回傳 False）"""
        if not 1 <= slot <= SLOTS:
            return False
        if not getattr(self, "_scanned", False):  # shots/loadmenu 只留最近一次
            self._log_reset()
        self._scanned = False
        if not self.is_open(self._shot()) and self._open() is None:
            return False
        if self.pos:  # 剛拖到頂（底）過、清單沒動：讀一張就好
            rows, still = self._rows(self._shot()), True
        else:
            rows = self._settled()
            still = self.still
        # 清單還在滑就不照文字點：讀到的位置點下去時已經移走了
        y = self._find_row(slot, rows) if still else None
        if y is not None:
            self._log({"pick": slot, "by": "name", "y": y})
        else:
            if self._goto(slot <= 5, confirm=2, rows=rows) is None:  # 沒確定捲到頂（底），點固定位置會點到別組
                self.close()
                return False
            y = (TOP_ROWS if slot <= 5 else BOTTOM_ROWS)[(slot - 1) % 5]
            self._log({"pick": slot, "by": "position", "y": y})
        for _ in range(TAP_TRIES):  # 點了名稱選單會自己關掉；等了還開著 = 沒點到，同一個位置再點
            # 選單關掉後同一個位置是大廳的「關門掃蕩」，所以一定要確定還開著才補點
            if not self.is_open(self._shot()):
                break
            self._tap((HEADER[0], y))
            if self._wait(False):
                break
        self.pos = None
        return True

    def close(self):
        """關掉選單；點了還開著就再點（最多 3 下）。選單沒關，大廳的「進入關門」會被蓋住"""
        for _ in range(TAP_TRIES):
            if not self.is_open(self._shot()):
                break
            self._tap(HEADER)
            if self._wait(False):
                break
        self.pos = None


def allowed(cfg=None):
    """使用者允許自動換過去的組（面板「出戰組合」頁每組的「可換成這組」）：config.json 的 loadout_auto；沒設定 = 全部"""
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
        notes.append(f"{'、'.join(unknown)} 尚未填寫技能、不會被選到：請到面板「出戰組合」頁填上它的技能")
    ok = [r for r in table if not r[5] and r[0] not in exclude]
    if not ok_slots:
        notes.append("面板「出戰組合」頁每組的「可換成這組」都已關閉")
    elif not ok:
        notes.append(("每一套" if len(ok_slots) == SLOTS else "開啟「可換成這組」的") + "已知技能的出戰組合都有技能會被這關的 Boss 吸收")
        return None, table, notes
    return min(ok, key=rank_key(cfg))[0], table, notes


def _selftest():
    import tempfile
    global TASK, CACHE
    old = TASK, CACHE
    with tempfile.TemporaryDirectory() as d:
        TASK, CACHE = Path(d) / "task.json", Path(d) / "loadouts.json"
        try:
            names = ["甲", "乙", "丙", "丁", "大河", "同名", "同名"]
            assert task_back("大河", names) is None            # 沒進過陰陽之鏡
            mirror_team(5, 4)                                  # 任務用第 5 組，鏡點第 4 組（沒點到再點一次）
            mirror_team(5, 4)
            mirror_team(4, 4)
            mirror_team(4, 2)                                  # 換屬性：第 4 組是鏡換的，不能當成任務的
            assert task_back("丁", names) == 5 and task_back("乙", names) == 5  # 點了第 2 組還沒確認就離開
            mirror_team(2, 2)
            assert task_back("乙", names) == 5 and task_back("", names) == 5
            assert task_back("大河", names) is None and task_back("乙", names) is None  # 換回來後，使用者再選第 2 組就照他的
            mirror_team(2, 4)
            mirror_team(4, 4)
            assert task_back("丁", names) == 2
            assert task_back("甲", names) is None and task_back("丁", names) is None    # 使用者自己換成別組
            mirror_team(4, 4)                                  # 任務和鏡用同一組
            assert task_back("丁", names) is None
            mirror_team(6, 7)
            mirror_team(7, 7)
            assert task_back("同名", names) == 6               # 同名看不出是哪組：照記的點
            TASK.unlink()                                      # 循環開始時先在「任務」頁面記
            assert note_task("大河", names) == 5
            mirror_team(None, 4)                               # 屬性頁看不出選著哪組：還是知道任務用第 5 組
            assert task_back("丁", names) == 5
            assert note_task("丁", names) == 5                 # 上次停在鏡用的第 4 組：照上次記的
            assert note_task("乙", names) == 2 and task_back("乙", names) is None  # 使用者自己換過就照他的
            assert note_task("沒看過", names) is None and _task()[0] == 2  # 讀不出來：留著上次記的
            assert note_task("同名", names) is None
        finally:
            TASK, CACHE = old
    print("loadouts selftest ok")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    _selftest()
