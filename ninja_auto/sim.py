"""
模擬戰鬥選卡：照技能樹規則產生一場場「假的戰鬥」，每次跳出 4 張卡讓你選 2 張（跟陰陽之鏡一樣），
你選的會改變這場的狀態（技能欄、已學的升級），下一次出的卡也跟著變，跟真的打一場一樣。
你的選擇存在 logs/sim.jsonl，brain.Brain 拿來學你的選法（答一題學一題）。

一場怎麼來：
  開場技能  你在面板「配裝」頁設定好的其中一組（loadout_skills；哪幾個是角色自帶的 = loadout_own），
            每場開始前由你選；一組都沒設定才用隨機 2~3 個
  Boss      這關的 Boss 從讀過特性的妖魔（monsters/index.json）隨機挑 1~2 隻，每場都有（妖魔一隻都沒讀過特性才沒有）
  出卡      從「現在拿得到的卡」抽 4 張（tree.TreeState.can_take：前置都有、沒被封鎖、忍術等級夠；
            技能欄滿了（max_trees）就不出新技能；還沒選滿（max_level）的升級卡也會再出，選滿的不出）
            任務的新技能多、陰陽之鏡的少（實戰數字見 selftest），兩種模式共用一套介於中間的權重：
            比例往哪邊調，學得都一樣快
  挑題      一次抽 TRY 組、問答了之後最能讓實戰選擇變確定的那組（brain.best_question）：每一組都是照規則
            出得來的卡，只是不浪費在早就知道答案的題目上。4 選 2 和挑題各能少答多少題見 docs/dev/brain.md
  一場選 RUN_PICKS 張卡

實戰題目（「用實戰出過的卡出題」，2026-12-10 使用者要求，輸的贏的都出）：
  從 logs/decisions.jsonl 照場次一題題出，局面（技能欄、已學的升級、Boss、角色）和卡都是實戰當下的，
  卡面用那張卡真的截圖；任務是 3 選 1、陰陽之鏡是 4 選 2。你的回答跟模擬的一樣寫進 sim.jsonl
  （by = "real"、qid 以 real- 開頭），一起學；答完顯示實戰時選了哪張。下一題的局面是實戰真的走下去的（不是照你選的）。
"""
import json
import random
import time
from collections import Counter
from pathlib import Path

import brain as brainmod
import localdata
import loadouts
import tree as treemod

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
SIM_LOG = brainmod.ANSWERS             # 每一題一筆
SESSION = LOGS / "sim_session.json"   # 目前這場（關掉網頁再開可以接著選）

RUN_PICKS = 18      # 一場選幾張（實戰一場約 15~20 張）
DEAL, NEED = 4, 2   # 一題出幾張、選幾張
TRY, GOALS = 12, 100  # 挑題：一次抽幾組來挑；拿這個角色最近的幾題實戰當目標
ROOT_W = 0.85       # 新技能卡的抽中權重
UPGRADE_W = 1.0     # 還沒選過的升級卡
REPEAT_W = 1.0      # 選過、還沒選滿的升級卡再出現（實戰約 8% 的卡；遊戲跟沒選過的一樣看待）
ULT_P = 0.14        # 還沒選大招時，一題出現角色大招卡的機率（實戰還沒選大招的題目：任務 10%、陰陽之鏡 36%）
                    # 沒選的話後面還會再出；選了就開了，這場不會再出（使用者 2026-12-04）
ULT = "ult:"        # 出卡清單裡角色大招卡的寫法：ult:天照（不知道是哪個角色就是 ult:角色大招）
DECISIONS = LOGS / "decisions.jsonl"
RUNS = LOGS / "runs.jsonl"
REAL = "real-"      # 實戰題目的場次、題目編號前綴
ICON_NAME = {v: k for k, v in treemod.ALIAS.items()}  # 網站系列名 → skills/*.png 檔名


def _monsters():
    """Boss（共用 + 本機兩層，localdata.Store）"""
    return localdata.Store("monsters").load()


def _characters():
    return localdata.Store("characters").load()


def _cards():
    return localdata.Store("cards").load()


def _read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def boss_pool():
    """讀過特性的妖魔"""
    return [{"id": k, "name": v.get("name") or k, "traits": v["traits"]}
            for k, v in _monsters().items() if v.get("traits")]


def card_images(tree):
    """技能樹節點 → 最常出現的那張實際卡片截圖 id（沒有就用文字卡）"""
    best = {}
    ov = treemod.overrides()
    for cid, e in _cards().items():
        nid = treemod.card_node(tree, cid, e, ov)
        if nid and e.get("seen", 0) >= best.get(nid, ("", -1))[1]:
            best[nid] = (cid, e.get("seen", 0))
    out = {k: v[0] for k, v in best.items()}
    for a, b in tree.next_lv.items():  # 「X之2」跟「X之1」是同一張遊戲卡，用同一張截圖
        if a in out and b not in out:
            out[b] = out[a]
    return out


def is_ult(n):
    return isinstance(n, str) and n.startswith(ULT)


def ult_images():
    """角色大招系列（天照、封閉花園…）→ 最常出現的那張實際卡片截圖 id"""
    best = {}
    for cid, e in _cards().items():
        f = e.get("family")
        if f in brainmod.ULT_FAMILIES and e.get("seen", 0) >= best.get(f, ("", -1))[1]:
            best[f] = (cid, e.get("seen", 0))
    return {k: v[0] for k, v in best.items()}


def _by_mtime(cache, path, build, extra=()):
    """紀錄檔沒變（mtime、大小一樣）就用上次的結果；cache = [key, 結果]，檔案不在時 build 自己處理"""
    try:
        st = path.stat()
        key = (st.st_mtime_ns, st.st_size, *extra)
    except OSError:
        key = None
    if key is None or cache[0] != key:
        cache[:] = [key, build()]
    return cache[1]


class Decisions:
    """實戰紀錄 decisions.jsonl 的目錄：只記每一題在檔案的哪裡，要用時才讀那幾行。
    檔案幾萬行、主迴圈一直往後寫：每次只讀新增的部分，不用整個重讀、也不用整份放在記憶體。
    跳過：技能樹對不到又不是角色大招的卡（緊急屏障修復、網站沒收的火球卡，模擬選卡畫不出來也學不到東西）、
    同一組卡重點留下的重複紀錄。陰陽之鏡一組卡選兩張、記成連續兩筆，合成一題"""

    def __init__(self, tree):
        self.tree = tree
        self._clear()

    def _clear(self):
        self.ult_names = frozenset(brainmod.ULT_FAMILIES)
        self.pos, self.tail, self.prev = 0, b"", None
        self.runs = {}   # 場次 → [題目 {"qid", "time", "at": 檔案位置, "need": 選幾張, "chosen": [實戰選的], "char"}]，照時間
        self.ults = {}   # 配裝名稱 → 用它打的場次出現過的角色大招次數（大招跟角色綁定，角色跟配裝一起換）

    def sync(self):
        """讀進新增的部分；檔案被改寫過（合併卡片會改編號）就整個重讀"""
        try:
            f = open(DECISIONS, "rb")
        except OSError:
            self._clear()
            return self
        with f:
            f.seek(max(0, self.pos - len(self.tail)))
            if f.read(len(self.tail)) != self.tail or self.ult_names != frozenset(brainmod.ULT_FAMILIES):
                self._clear()
                f.seek(0)
            for line in f:
                if not line.endswith(b"\n"):  # 最後一行還沒寫完，下次再讀
                    break
                at, self.pos, self.tail = self.pos, self.pos + len(line), line[-200:]
                try:
                    self._add(at, json.loads(line))
                except (ValueError, AttributeError, TypeError):
                    continue
        return self

    def _add(self, at, d):
        run, opts, state, c = d.get("run"), d.get("options") or [], d.get("state") or {}, d.get("chosen")
        stage = state.get("stage") or {}
        lo = loadouts.norm(stage.get("loadout"))
        for o in opts:
            if lo and o.get("family") in self.ult_names:
                self.ults.setdefault(lo, Counter())[o["family"]] += 1
        need = 2 if stage.get("mode") == "mirror" else 1
        if not run or not isinstance(c, int) or not 0 <= c < len(opts):
            return
        k = (run, tuple(o.get("id") for o in opts))
        if k == self.prev:
            last = (self.runs.get(run) or [None])[-1]
            if last and len(last["chosen"]) < need and c not in last["chosen"]:
                last["chosen"].append(c)
            return
        self.prev = k
        if len(opts) > need and all(self._name(o) for o in opts):
            self.runs.setdefault(run, []).append({
                "qid": f"{REAL}{run}-{state.get('picks', 0)}-{d.get('time', '')}", "time": d.get("time", ""), "at": at,
                "need": need, "chosen": [c], "char": stage.get("char")})
        else:
            self.runs.setdefault(run, [])

    def _name(self, o):
        """出卡清單裡的寫法：節點，或 ult:大招名稱；兩個都不是回傳 None"""
        if o.get("node") in self.tree.nodes:
            return o["node"]
        return ULT + o["family"] if o.get("family") in self.ult_names else None

    def load(self, qs):
        """目錄裡的題目 → 完整的題目：實戰當下的局面 state、出的卡 offer、每張卡的截圖 ids、誰選的 by"""
        out = []
        if not qs:  # 還沒打過任何一場：檔案不存在
            return out
        with open(DECISIONS, "rb") as f:
            for q in qs:
                f.seek(q["at"])
                d = json.loads(f.readline())
                out.append({**q, "state": d["state"], "offer": [self._name(o) for o in d["options"]],
                            "ids": [o.get("id") for o in d["options"]], "by": d.get("by")})
        return out

    def load_run(self, run):
        """一場的題目。前幾題技能欄還沒認出來（陰陽之鏡每場都這樣）：用這場後來認出來的開場技能補上，不然畫面是空的"""
        out = self.load(self.runs.get(run) or [])
        known = next((q["state"] for q in out if q["state"].get("start")), None)
        for st in (q["state"] for q in out if known):
            if not st.get("start"):
                st.update({k: known.get(k) for k in ("start", "own", "sub")})
                st["families"] = list(dict.fromkeys(st["start"] + (st.get("families") or [])))
        return out

    def left(self, done, oc):
        """還有沒答完題目的實戰場次 [(場次, 題目)]：打完的在前（還在打的那場最後才出），各自照時間新到舊。
        排序用紀錄的時間（有年份），不用場次編號（月日時分秒，跨年會排錯）"""
        left = [(r, qs) for r, qs in self.runs.items() if any(q["qid"] not in done for q in qs)]
        return sorted(left, key=lambda kv: (kv[0] in oc, kv[1][0]["time"]), reverse=True)

    def recent(self, char, n, rnd):
        """這個角色最近的實戰題目裡隨機 n 題（挑題的目標）"""
        qs = [q for r in self.runs.values() for q in r if q["char"] == char][-10 * n:] if char else []
        return self.load(rnd.sample(qs, min(n, len(qs))))


_OUTCOMES = [None, {}]
_ANSWERED = [None, set()]
_CHARS = [None, {}]


def run_outcomes():
    """實戰場次 → 結果文字（「3 星通關」「輸了」）；runs.jsonl 是打完才寫的，還在打的場次沒有"""
    def build():
        out = {}
        try:
            for line in RUNS.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("outcome") == "fail":
                    out[r.get("run")] = "輸了"
                elif r.get("outcome") == "result":
                    out[r.get("run")] = f"{r['stars']} 星通關" if r.get("stars") else "通關"
        except OSError:
            pass
        return out

    return _by_mtime(_OUTCOMES, RUNS, build)


def answered_real():
    """已經回答過的實戰題目 qid"""
    return _by_mtime(_ANSWERED, SIM_LOG, lambda: {r.get("qid") for r in brainmod.load_answers(SIM_LOG)
                                                   if str(r.get("qid", "")).startswith(REAL)})


def icon_of(cat):
    return ICON_NAME.get(cat, cat)


class Session:
    def __init__(self, tree, cfg, brain):
        self.tree, self.cfg, self.brain = tree, cfg, brain
        self.real = Decisions(tree)
        self.rnd = random.Random()
        self.images = card_images(tree)
        self.ult_imgs = ult_images()
        self.last = None   # 上一題的結果（給畫面顯示「程式猜你會選…」）
        self.goals = (None, None)  # 挑題的目標 (場次編號, brain.goal_rows)
        saved = _read_json(SESSION, None)
        if not (saved and self._restore(saved)):
            self.wait()

    # ---------- 存檔 ----------
    def _restore(self, d):
        """接著上次關掉時的那一場。接不回來（舊版的存檔沒有 need）就回傳 False、開新的一場：答過的題目都已經記下，不會少"""
        try:
            self.run, self.need = d["run"], d["need"]
            if not self.run.get("real"):
                # 每場都要有 Boss：Boss 後來可能被合併改了 id、特性被清掉
                mons = _monsters()
                self.run["bosses"] = [b for b in self.run["bosses"] if (mons.get(b["id"]) or {}).get("traits")]
                if not self.run["bosses"]:
                    self.run["bosses"] = self._draw_bosses()
            self.state = brainmod.state_from_snapshot(self.tree, d["state"], self.levels())
            self.offer = [n for n in d["offer"] if n in self.tree.nodes or is_ult(n)]
            self.history = d["history"]
            if self.run.get("real"):
                return self._refresh_real()
            return bool(self.offer) or self.run.get("done") or self.run.get("choosing")
        except (KeyError, TypeError):
            return False

    def save(self):
        LOGS.mkdir(exist_ok=True)
        d = {"run": self.run, "state": self.state.to_json(), "offer": self.offer, "need": self.need, "history": self.history}
        tmp = SESSION.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(SESSION)

    def levels(self):
        return self.cfg.get("skill_levels") or {}

    def cap(self):
        return max(1, int(self.cfg.get("max_trees", 5)))

    # ---------- 開一場 ----------
    def loadout_options(self):
        """面板「配裝」頁設定好技能的組：[{slot, name, skills}]（第幾組 = 遊戲下拉選單由上往下）"""
        names, hist = loadouts.load_names(), _by_mtime(_CHARS, RUNS, loadouts.char_history)  # 對戰紀錄幾千行，沒變就不重讀
        out = []
        for k, sk in sorted((self.cfg.get("loadout_skills") or {}).items(), key=lambda kv: int(kv[0])):
            fams = [treemod.ALIAS.get(c, c) for c in sk or [] if self.tree.category_of(c)]
            if not fams:
                continue
            i = int(k)
            name = names[i - 1] if 0 < i <= len(names) and names[i - 1] else ""
            own, sub = brainmod.own_sub(self.cfg, slot=i)
            out.append({"slot": i, "name": name if name and name != str(i) else "", "own": own, "sub": sub,
                        "char": self.char_view(loadouts.char_of(slot=i, cfg=self.cfg, names=names, hist=hist),
                                               self._ult_for({"slot": i, "name": name})),
                        "skills": [{"name": c, "icon": icon_of(c), "boss": self._boss_note(c),
                                    "own": None if own is None else c in own, "sub": c in sub}
                                   for c in fams[:self.cap()]]})
        return out

    def char_view(self, cid, ult=None):
        """角色（大廳主角頭像編號）給網頁顯示：頭像 + 名字（面板沒取名就用大招當稱呼）"""
        if not cid:
            return None
        name = ((_characters().get(cid) or {}).get("name") or "").strip()
        return {"id": cid, "name": name, "ult": ult or ""}

    def _boss_note(self, cat):
        """這個技能對這場的 Boss：吸收 / 打不到 / 免疫（給選配裝時看）"""
        st = self.stage_info()
        worst = max((brainmod.boss_block(m["traits"], treemod.ELEMENT.get(cat), cat) for m in (st or {}).get("monsters") or [] if m.get("traits") and m.get("boss") is not False),
                    default=0)
        return "吸收" if worst >= brainmod.ABSORB else "打不到" if worst >= 1 else "免疫" if worst > 0 else ""

    def wait(self):
        """等你選這場用哪一組配裝（還沒開始）"""
        # Boss 先抽好：跟遊戲一樣，進關前先看「?」裡的 Boss，再決定帶哪一組配裝
        self.run = {"id": "", "no": self._run_no(), "start": [], "picks": [], "bosses": self._draw_bosses(),
                    "done": False, "choosing": True}
        self.state = treemod.TreeState(self.tree, self.levels())
        self.offer, self.need, self.history, self.last = [], NEED, [], None
        self.save()

    def _draw_bosses(self):
        pool = boss_pool()
        if not pool:  # 每場都有 Boss（使用者 2026-12-11）；只有一隻都沒讀過特性才沒有
            return []
        return [{"id": b["id"], "name": b["name"]} for b in self.rnd.sample(pool, min(len(pool), self.rnd.choice((1, 1, 2))))]

    @staticmethod
    def _run_no():
        """第幾場模擬：sim.jsonl 每場第一題算一場（實戰題目不算）"""
        return 1 + sum(1 for line in (SIM_LOG.read_text(encoding="utf-8").splitlines() if SIM_LOG.exists() else [])
                       if '"pick": 0,' in line and '"by": "real"' not in line)

    def new_run(self, slot=None):
        """用第 slot 組配裝的技能開場；slot 是 None（一組都沒設定）就隨機 2~3 個技能"""
        t = self.tree
        lo = next((o for o in self.loadout_options() if o["slot"] == slot), None) if slot is not None else None
        if slot is not None and lo is None:
            return False
        start = [s["name"] for s in lo["skills"]] if lo else self.rnd.sample(t.categories, self.rnd.choice((2, 2, 3)))
        start = start[:self.cap()]
        bosses = self.run.get("bosses", []) if self.run.get("choosing") else self._draw_bosses()
        self.run = {"id": f"sim-{time.strftime('%m%d-%H%M%S')}-{self.rnd.randrange(1000):03d}", "no": self._run_no(),
                    "start": start, "own": lo["own"] if lo else None, "sub": lo["sub"] if lo else [], "picks": [], "bosses": bosses,
                    "done": False, "loadout": {"slot": lo["slot"], "name": lo["name"]} if lo else None,
                    "ult": self._ult_for(lo),
                    # 角色（大廳主角頭像編號）：這組配裝打過的場次的主角；brain 依角色分開學偏好
                    "char": (lo["char"] or {}).get("id") if lo else None}
        self.stage = None
        self.state = treemod.TreeState(t, self.levels())
        for c in start:
            self.state.add_family(c)
        self.history = []
        self.last = None
        self.deal()
        self.save()
        return True

    def _ult_for(self, lo):
        """這組配裝的角色大招：用它打過的場次出過的；沒有就看技能一模一樣的另一組（多半是同一個角色）"""
        if not lo:
            return None
        known = {k: v.most_common(1)[0][0] for k, v in self.real.sync().ults.items()}
        if known.get(loadouts.norm(lo["name"])):
            return known[loadouts.norm(lo["name"])]
        names = loadouts.load_names()
        sk = self.cfg.get("loadout_skills") or {}
        mine = set(sk.get(str(lo["slot"])) or [])
        for k, v in sk.items():
            i = int(k)
            name = loadouts.norm(names[i - 1]) if 0 < i <= len(names) else ""
            if k != str(lo["slot"]) and set(v) == mine and known.get(name):
                return known[name]
        return None

    # ---------- 實戰題目 ----------
    def real_q(self):
        """實戰題目的目前這一題（答完了就是最後一題）；不是實戰題目回傳 None"""
        qs = self.run.get("qs") if self.run.get("real") else None
        return qs[min(self.run.get("idx", 0), len(qs) - 1)] if qs else None

    def real_summary(self):
        """選配裝畫面顯示：還有幾場實戰沒答、其中輸的幾場、共幾題"""
        done, oc = answered_real(), run_outcomes()
        left = self.real.sync().left(done, oc)
        return {"runs": len(left), "lost": sum(1 for r, _ in left if oc.get(r) == "輸了"),
                "qs": sum(1 for _, qs in left for q in qs if q["qid"] not in done)}

    def new_real(self):
        """開一場實戰題目：還有沒答的題目、最近打完的那場，從第一題沒答的開始"""
        done, oc = answered_real(), run_outcomes()
        left = self.real.sync().left(done, oc)
        if not left:
            return False
        run = left[0][0]
        qs = self.real.load_run(run)
        stage = qs[0]["state"].get("stage") or {}
        mons = _monsters()
        lo = stage.get("loadout")
        slot = loadouts.slot_of(lo) if lo else None
        self.run = {"id": REAL + run, "real": run, "no": self._run_no(), "start": [], "picks": [], "done": False,
                    "bosses": [{"id": m["id"], "name": (mons.get(m["id"]) or {}).get("name") or "Boss"}
                               for m in stage.get("monsters") or [] if m.get("boss") and m.get("id")],
                    "loadout": {"slot": slot, "name": lo} if slot else None,
                    "ult": next((n[len(ULT):] for q in qs for n in q["offer"] if is_ult(n)), None),
                    "char": stage.get("char"), "stage_no": stage.get("stage"), "mirror": stage.get("mode") == "mirror", "outcome": oc.get(run, ""),
                    "qs": qs, "idx": next(i for i, q in enumerate(qs) if q["qid"] not in done)}
        self.history, self.last = [], None
        self._load_real()
        self.save()
        return True

    def _refresh_real(self):
        """接回存檔裡的實戰題目：題目照現在的技能樹重抓（技能樹更新後，對不到節點的題目就不在了），
        用 qid 找回答到哪一題；這場一題都不剩就回傳 False（改開新的一場）"""
        qs = self.real.sync().load_run(self.run["real"])
        if not qs:
            return False
        old = self.run.get("qs") or []
        if [q["qid"] for q in qs] != [q.get("qid") for q in old]:  # 題目變了：上一題重選的紀錄對不上，清掉
            self.history = []
            cur = old[min(self.run.get("idx", 0), len(old) - 1)].get("qid") if old else None
            done = answered_real()
            self.run["idx"] = next((i for i, q in enumerate(qs) if q["qid"] == cur and not self.run.get("done")),
                                   next((i for i, q in enumerate(qs) if q["qid"] not in done), len(qs)))
            self.run["done"] = self.run["idx"] >= len(qs)
            self.last = None
        self.run["qs"] = qs
        if self.run["done"]:
            self.offer = []
        else:
            self._load_real()
        return True

    def _load_real(self):
        """局面換成第 idx 題當時的（開場技能可能這場中途才認出來，每題用當時的）"""
        qs, i = self.run["qs"], self.run["idx"]
        q = qs[i]
        st = q["state"]
        self.state = brainmod.state_from_snapshot(self.tree, st, self.levels())
        self.run["start"] = list(st.get("start") or [])
        self.run["own"], self.run["sub"] = st.get("own"), list(st.get("sub") or [])
        self.run["picks"] = [p["offer"][c] for p in qs[:i] for c in p["chosen"]]
        self.need = q["need"]
        # 以前的紀錄把第二張月光折射也記成之1：照當時局面換成之2
        self.offer = [n if is_ult(n) else self.state.step(n) for n in q["offer"]]

    def stage_info(self):
        """brain 用的關卡資訊（跟實戰 decisions.jsonl 的 state.stage 同格式：Boss 特性 + 角色 char）"""
        q = self.real_q()
        if q is not None:  # 實戰題目：用當時記的（自動選技能那時拿到的就是這個）
            return q["state"].get("stage") or None
        mons = {k: v for k, v in _monsters().items()}
        out = []
        for b in self.run.get("bosses", []):
            tr = (mons.get(b["id"]) or {}).get("traits")
            if tr:
                out.append({"id": b["id"], "boss": True, "traits": tr})
        st = {"monsters": out} if out else {}
        if self.run.get("char"):
            st["char"] = self.run["char"]
        return st or None

    # ---------- 出卡 ----------
    def candidates(self, s=None):
        s = s or self.state
        full = len(s.families) >= self.cap()
        out = []
        for nid, n in self.tree.nodes.items():
            if n.root:
                if not full and n.category not in s.families:
                    out.append((nid, ROOT_W))
            elif s.can_take(nid) and s.level(nid) < n.max_level:  # 選滿的不再出（實戰幾乎不會；不擋的話月光折射之1、之2 會同一題出現）
                out.append((nid, REPEAT_W if s.done(nid) else UPGRADE_W))
        return out

    def deal(self):
        """出下一題：抽 TRY 組，問最有用的那組。這個角色沒有實戰紀錄（不知道要學會什麼）就直接用抽到的"""
        self.need = NEED
        offers = [o for o in (self.draw() for _ in range(TRY)) if len(o) > NEED]
        self.offer = offers[0] if offers else []
        if not offers or self.brain is None:
            return
        if self.goals[0] != self.run["id"]:
            rows = [([self.card_input(n) for n in q["offer"]], brainmod.state_from_snapshot(self.tree, q["state"]),
                     q["state"].get("stage"), q["state"].get("start")) for q in self.real.sync().recent(self.run.get("char"), GOALS, self.rnd)]
            self.goals = (self.run["id"], self.brain.goal_rows(rows))
        if self.goals[1] is not None:
            stage = self.stage_info()
            i = self.brain.best_question([self.brain.matrix([self.card_input(n) for n in o], self.state, stage, self.run["start"]) for o in offers],
                                         self.goals[1], self.brain.person(stage, self.run.get("own"), self.run["start"]))
            self.offer = offers[i]

    def draw(self, k=DEAL):
        """抽 k 張（不重複）。新技能的張數不超過技能欄的空格：陰陽之鏡就是這樣（剩一格的 3213 題都最多 1 張）"""
        cand = self.candidates()
        free = self.cap() - len(self.state.families)
        pick = []
        while cand and len(pick) < k:
            tot = sum(w for _, w in cand)
            r = self.rnd.random() * tot
            for j, (nid, w) in enumerate(cand):
                r -= w
                if r <= 0:
                    break
            pick.append(cand.pop(j)[0])
            if self.tree.nodes[pick[-1]].root:
                free -= 1
                if free <= 0:
                    cand = [c for c in cand if not self.tree.nodes[c[0]].root]
        took_ult = any(is_ult(n) for n in self.run.get("picks", []))
        if pick and not took_ult and self.rnd.random() < ULT_P:  # 角色大招卡：不在技能樹裡，跟技能欄滿不滿無關
            pick[self.rnd.randrange(len(pick))] = ULT + (self.run.get("ult") or "角色大招")
        return pick

    def card_input(self, n):
        """給 brain 的卡片（跟實戰一樣：node + 系列名；角色大招沒有 node）"""
        if is_ult(n):
            return {"node": None, "name": n[len(ULT):], "ult": True}
        return {"node": n, "name": self.tree.nodes[n].category}

    def label(self, n):
        return n[len(ULT):] if is_ult(n) else card_name(self.tree.nodes[n])

    def predict(self):
        """自動選技能現在會選哪幾張（第幾張的 list）"""
        cards = [self.card_input(n) for n in self.offer]
        return self.brain.choose_many(cards, self.state, self.need, self.run["start"], self.stage_info(), self.run.get("own"))[0]

    # ---------- 選卡 ----------
    def snapshot(self):
        return {"start": self.run["start"], "own": self.run.get("own"), "sub": self.run.get("sub") or [], "families": list(self.state.families),
                "taken": dict(self.state.taken), "picks": len(self.run["picks"]), "stage": self.stage_info()}

    def pick(self, chosen):
        """回答一題：chosen = 選了第幾張的 list（要剛好 need 張）。先記下選之前的預測，再學"""
        if self.run.get("done") or self.run.get("choosing") or len(set(chosen)) != self.need \
                or not all(0 <= i < len(self.offer) for i in chosen):
            return None
        pred = self.predict()
        one = lambda v: v[0] if self.need == 1 else v  # 選一張的記一個數字（跟以前的紀錄一樣）
        q = self.real_q()
        qid = q["qid"] if q else f"{self.run['id']}-{len(self.run['picks'])}"
        row = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "qid": qid, "run": self.run["id"],
               "pick": len(self.run["picks"]), "state": self.snapshot(), "levels": self.levels(),
               "options": [{"node": None, "family": n[len(ULT):], "ult": True} if is_ult(n)
                           else {"node": n, "family": self.tree.nodes[n].category} for n in self.offer],
               "chosen": one(chosen), "pred": one(pred), "by": "real" if q else "sim"}
        if q:
            row["real"] = {"run": self.run["real"], "chosen": one(q["chosen"]), "by": q.get("by"),
                           "outcome": self.run.get("outcome", "")}
        LOGS.mkdir(exist_ok=True)
        with open(SIM_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.brain.refresh(self.cfg)  # 當場學會這題，下一題就用學過的來猜、來挑
        self.history.append({"qid": qid, "state": self.state.to_json(), "offer": self.offer, "need": self.need,
                             "picks": list(self.run["picks"]), "idx": self.run.get("idx")})
        self.last = {"chosen": chosen, "pred": pred, "options": self.offer, "real": q["chosen"] if q else None}
        if q:  # 實戰題目：下一題是實戰真的走下去的局面
            self.run["idx"] += 1
            if self.run["idx"] >= len(self.run["qs"]):
                self.run["done"], self.offer = True, []
            else:
                self._load_real()
            self.save()
            return self.last
        for nid in [self.offer[i] for i in chosen]:
            if not is_ult(nid):
                self.state.take(nid)
            self.run["picks"].append(nid)
        if len(self.run["picks"]) >= RUN_PICKS:
            self.run["done"] = True
            self.offer = []
        else:
            self.deal()
            if not self.offer:  # 沒卡可以出了（很少見）
                self.run["done"] = True
        self.save()
        return self.last

    def undo(self):
        """取消上一題：狀態退回去、紀錄檔拿掉那一筆，同一組卡再選一次"""
        if not self.history:
            return False
        h = self.history[-1]
        rows = SIM_LOG.read_text(encoding="utf-8").splitlines() if SIM_LOG.exists() else []
        text = "".join(r + "\n" for r in rows if f'"qid": "{h["qid"]}"' not in r)
        for wait in (0.05, 0.1, 0.2, 0.4, None):
            try:
                localdata.write_atomic(SIM_LOG, text)
                break
            except PermissionError:  # 主迴圈正好在讀（幾毫秒），Windows 不讓換掉：等一下再換
                if wait is None:
                    raise
                time.sleep(wait)
        self.history.pop()  # 檔案改好才算數：還是換不掉的話，再按一次就好
        self.brain.refresh(self.cfg)  # 收回那題學到的
        self.run["done"] = False
        if self.run.get("real"):
            self.run["idx"] = h["idx"]
            self._load_real()
        else:
            self.state = brainmod.state_from_snapshot(self.tree, h["state"], self.levels())
            self.offer, self.need, self.run["picks"] = h["offer"], h["need"], h["picks"]
        self.last = None
        self.save()
        return True

    # ---------- 給畫面的資料 ----------
    def view(self):
        t, s = self.tree, self.state
        mons = _monsters()
        bosses = []
        for b in self.run.get("bosses", []):
            tr = (mons.get(b["id"]) or {}).get("traits") or {}
            bosses.append({"id": b["id"], "name": b["name"], **describe_traits(tr)})
        taken = Counter(self.run["picks"])
        bar = []
        for c in s.families:
            ups = [(t.nodes[k].name, v) for k, v in s.taken.items()
                   if v and not t.nodes[k].root and t.nodes[k].category == c]
            bar.append({"name": c, "icon": icon_of(c), "el": treemod.ELEMENT.get(c, ""),
                        "lv": self.levels().get(c), "start": c in self.run["start"], "own": self._own(c),
                        "sub": c in (self.run.get("sub") or []),
                        "ups": [{"name": n, "times": v} for n, v in ups]})
        stage = self.stage_info()
        q = self.real_q()
        offer = [self.card_view(n, stage, q["ids"][i] if q and not self.run.get("done") else None)
                 for i, n in enumerate(self.offer)]
        real = {"stage": self.run.get("stage_no"), "mirror": self.run.get("mirror", False), "outcome": self.run.get("outcome", "")} if q else None
        return {"run": {"id": self.run["id"], "no": self.run.get("no", 1),
                        "pick": self.run.get("idx", 0) + 1 if q else len(self.history) + 1,
                        "total": len(self.run["qs"]) if q else RUN_PICKS // NEED, "real": real,
                        "done": self.run.get("done", False),
                        "choosing": self.run.get("choosing", False), "loadout": self.run.get("loadout"),
                        "char": self.char_view(self.run.get("char"), self.run.get("ult"))},
                "loadouts": self.loadout_options() if self.run.get("choosing") else [],
                "real_left": self.real_summary() if self.run.get("choosing") or self.run.get("done") else None,
                "start": [{"name": c, "icon": icon_of(c), "own": self._own(c), "sub": c in (self.run.get("sub") or [])}
                          for c in self.run["start"]],
                "bar": bar, "cap": self.cap(), "bosses": bosses,
                "picks": [{"name": self.label(n), "family": "角色大招" if is_ult(n) else t.nodes[n].category,
                           "icon": icon_of(n[len(ULT):] if is_ult(n) else t.nodes[n].category),
                           "root": not is_ult(n) and t.nodes[n].root, "ult": is_ult(n)} for n in self.run["picks"]],
                "offer": offer, "need": self.need, "last": self._last_view(), "can_undo": bool(self.history)}

    def _own(self, cat):
        """開場技能是角色自帶的 True、飾品給的 False、不知道（配裝頁沒標）None"""
        own = self.run.get("own")
        if cat not in self.run.get("start", []):
            return None
        return None if own is None else cat in own

    def _last_view(self):
        if not self.last:
            return None
        o, c, p, r = (self.last[k] for k in ("options", "chosen", "pred", "real"))
        names = lambda ix: [self.label(o[i]) for i in ix]
        return {"chosen": names(c), "pred": names(p), "hit": set(p) == set(c),
                "real": names(r) if r is not None else None, "real_same": r is not None and set(r) == set(c)}

    def ult_view(self, nid):
        """角色大招卡：不在技能樹裡，沒有開放/封鎖；有實際截圖就用截圖"""
        fam = nid[len(ULT):]
        tags = [("info", "角色大招・選擇後解鎖，這場不會再出現")]
        if fam == "角色大招":
            tags.append(("info", "無法判斷這組出戰組合的角色（實戰中尚未出現該角色的大招卡）"))
        return {"node": nid, "name": fam, "family": "角色大招", "icon": icon_of(fam), "el": "",
                "desc": "角色大招（設定頁「自動施放角色大招」施放的大招）", "root": False, "ult": True,
                "img": self.ult_imgs.get(fam), "times": 0,
                "tags": [{"k": k, "t": x} for k, x in tags], "unlock": [], "block": []}

    def card_view(self, nid, stage, img=None):
        """img = 這張卡的實際截圖 id（實戰題目用那張卡真的截圖；沒給就用這個節點最常出現的那張）"""
        if is_ult(nid):
            v = self.ult_view(nid)
            if img:
                v["img"] = img
            return v
        t, s = self.tree, self.state
        n = t.nodes[nid]
        tags = []
        if n.root:
            tags.append(("info", f"新技能・技能欄第 {len(s.families) + 1}／{self.cap()} 格"))
        elif self._own(n.category):
            tags.append(("info", "角色自帶技能"))
        else:
            if brainmod.is_big(n):
                tags.append(("good", "進化／合成"))
            if s.level(nid):
                tags.append(("info", f"這場已選過 {s.level(nid)} 次"))
            if n.cross:
                tags.append(("info", "跨系列：需要 " + "、".join(n.cross)))
        tags += boss_tags(n, stage)
        s2 = s.copy()
        s2.take(nid)
        before = set(s.available())
        unlock = [card_name(t.nodes[m]) for m in s2.available() if m not in before and m != nid and not t.nodes[m].root]
        block = [card_name(t.nodes[m]) for m in s.would_block(nid)] if not n.root else []
        return {"node": nid, "name": card_name(n), "family": n.category, "icon": icon_of(n.category),
                "el": treemod.ELEMENT.get(n.category, ""), "desc": n.desc, "root": n.root,
                "img": img or self.images.get(nid), "times": s.level(nid) if not n.root else 0,
                "tags": [{"k": k, "t": x} for k, x in tags], "unlock": unlock[:6], "block": block[:6]}


def card_name(n):
    return f"獲得{n.category}" if n.root else n.name


EL = {"火": "火遁", "水": "水遁", "雷": "雷遁", "土": "土遁", "風": "風遁", "秘": "秘遁", "光": "光遁", "暗": "暗遁"}


def _el(k):
    return EL.get(k, k)


def describe_traits(tr):
    """Boss 特性 → 畫面上的短句"""
    absorb = [_el(x) for x in tr.get("absorb_el", [])] + list(tr.get("absorb_skill", []))
    immune = [_el(x) for x in tr.get("immune_el", [])] + list(tr.get("immune_skill", []))
    weak = [f"{_el(k)} +{v}%" for k, v in (tr.get("weak") or {}).items()]
    resist = [f"{_el(k)} −{v}%" for k, v in (tr.get("resist") or {}).items()]
    other = []
    if tr.get("flying"):
        other.append("飛行（土遁無法命中）")
    if tr.get("projectile_block"):
        other.append("投射體遮斷")
    if tr.get("all_status"):
        other.append("免疫所有狀態異常")
    elif tr.get("immune_status"):
        other.append("不受" + "、".join(tr["immune_status"]) + "影響")
    return {"absorb": absorb, "immune": immune, "weak": weak, "resist": resist, "other": other}


def boss_tags(n, stage):
    """這張卡對這關 Boss 的事實（吸收／免疫／弱點），跟 brain 的 Boss 特徵同一套判斷"""
    out = []
    if not stage:
        return out
    cat = n.category
    el = treemod.ELEMENT.get(cat)
    mons = _monsters()
    sts = {v for k, v in brainmod.STATUS_WORDS.items() if not n.root and k in n.desc}
    for m in stage.get("monsters") or []:
        tr = m.get("traits")
        if not tr or m.get("boss") is False:  # 實戰記的關卡資訊也有小怪、沒讀過特性的（traits 是 null）
            continue
        name = (mons.get(m["id"]) or {}).get("name") or "Boss"
        b = brainmod.boss_block(tr, el, cat)
        if b >= brainmod.ABSORB:
            out.append(("bad", f"{name}會吸收（攻擊會使其回復生命值）"))
        elif b >= 1:
            out.append(("bad", f"{name}會飛行，土遁無法命中"))
        elif b > 0:
            out.append(("warn", f"{name}免疫{_el(el)}（飾品技能有 75% 機率無視）"))
        keys = [el, cat, "全部"] + (["投射體"] if cat in brainmod.PROJECTILE else [])
        v = sum((tr.get("weak") or {}).get(k, 0) for k in keys) - sum((tr.get("resist") or {}).get(k, 0) for k in keys)
        if v > 0:
            out.append(("good", f"{name}弱點 +{v}%"))
        elif v < 0:
            out.append(("warn", f"{name}耐性 −{-v}%"))
        if sts and (tr.get("all_status") or sts & set(tr.get("immune_status", []))):
            out.append(("warn", f"{name}不受{'、'.join(sorted(sts))}影響"))
        if (not n.root and cat in brainmod.PROJECTILE and ("穿透" in n.desc or "貫穿" in n.desc)
                and tr.get("projectile_block")):
            out.append(("warn", f"{name}會遮斷投射體，穿透無效"))
    return out


# ---------- 統計 ----------
def stats():
    """回答幾題、幾場、最近的預測對了幾成（預測的時候還沒學過那一題，是真的考試）"""
    rows = brainmod.load_answers(SIM_LOG)
    recent = [r for r in rows if r.get("pred") is not None][-50:]
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    return {"n": len(rows), "runs": len({r.get("run") for r in rows}), "recent_n": len(recent),
            "hit_recent": mean([brainmod.hit_rate(r) for r in recent]),
            "random": mean([len(brainmod.chosen_of(r)) / len(r["options"]) for r in recent])}


def selftest():
    """出卡的分布介於任務和陰陽之鏡之間嗎（新技能卡、重複卡、大招卡的比例）"""
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    tree = treemod.load()
    cfg = _read_json(ROOT / "config.json", {})
    s = Session.__new__(Session)
    s.tree, s.cfg, s.rnd = tree, cfg, random.Random(1)
    roots, tot, rep, ult, qs = Counter(), Counter(), 0, 0, 0
    for _ in range(300):
        s.run = {"start": [], "picks": [], "bosses": []}
        s.state = treemod.TreeState(tree, s.levels())
        for c in random.sample(tree.categories, 3):
            s.state.add_family(c)
        for _ in range(RUN_PICKS // NEED):
            off = s.draw()
            if not off:
                break
            nf = len(s.state.families)
            qs += 1
            ult += any(is_ult(n) for n in off)
            for nid in off:
                if is_ult(nid):
                    continue
                tot[nf] += 1
                roots[nf] += tree.nodes[nid].root
                rep += s.state.done(nid) and not tree.nodes[nid].root
            for nid in random.sample(off, min(NEED, len(off))):
                s.run["picks"].append(nid)
                if not is_ult(nid):
                    s.state.take(nid)
    print("技能欄格數：新技能卡比例（實戰 任務／陰陽之鏡：3 格 56%／18%、4 格 47%／3%、5 格 0%）")
    for k in sorted(tot):
        print(f"  {k} 格：{roots[k] / tot[k]:.0%}（{tot[k]} 張）")
    print(f"重複出現的升級卡：{rep / sum(tot.values()):.0%}（實戰 9%／14%，都是還沒選滿的）")
    print(f"出現角色大招卡的題目：{ult / qs:.1%}（實戰還沒選大招的題目 10%／36%；選了就不再出）")


if __name__ == "__main__":
    selftest()
