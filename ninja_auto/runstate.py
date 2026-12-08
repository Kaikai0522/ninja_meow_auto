"""
這一場的狀態：開場技能（= 角色）、技能欄上有哪些系列、這場選過哪些卡（在技能樹上的位置）

一場 = 從大廳/結算/失敗之後第一次看到戰鬥畫面，到下一次結算/失敗/大廳。
程式啟動時就已經在戰鬥中的那場標 partial（開場技能不確定）。

技能欄由上往下依取得順序排：第 1 格（有的角色第 2 格也是）是角色自帶的技能。
已有系列的三個來源：
  1. 技能欄圖示（identify；欄上的圖示小、常在冷卻，只採用亮著且相似度夠的）
  2. 選卡：選了「獲得X」就有 X；選了 X 的升級卡也表示有 X
  3. 出卡：出現 X 的升級卡 = 已經有 X
選了「獲得X」之後，原本空著、之後亮起來的那一格一定是 X → 存成技能欄樣板 skills/_bar/X_*.png，
之後技能欄辨識會更準（欄上的圖示跟選卡畫面的大圖示長得不完全一樣，進化後也會換圖示）。
開場技能的那幾格也一樣（知道開場技能後，前幾格第一名是開場技能之一就存）。

紀錄：
  logs/decisions.jsonl  每次選卡一筆（選之前的狀態、三個選項、選了哪個、誰選的），只是紀錄（學選法改用模擬選卡 sim.py）
  logs/runs.jsonl       每場一筆（開場技能、選卡順序、結果）
  logs/characters.json  角色（大廳主角頭像編號 pXXXX）→ 出現次數、開場技能、用過的配裝名稱

角色用大廳的主角頭像認（stageinfo），不用開場技能判斷：不同角色可能技能一樣，
特殊角色的技能在技能欄上是特殊造型（認不出來）。技能欄認不出開場技能時，用這個角色以前的開場技能補。
"""
import json
import time
from collections import Counter
from pathlib import Path

import tree as treemod

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
DECISIONS = LOGS / "decisions.jsonl"
RUNS = LOGS / "runs.jsonl"
CHARS = LOGS / "characters.json"
BAR_DIR = ROOT / "skills" / "_bar"

BAR_SIM = 0.6       # 技能欄圖示相似度至少這樣才採用
BAR_GRAY = 0.3      # 變灰比例低於這個 = 亮著（有技能、不在冷卻）
BAR_VOTES = 3       # 同一格同一系列看到幾次才算數
# 存技能欄樣板前要連續 3 張「穩定亮著」。2026-12-08 以前是 亮 > 0.85：沙暴圖示帶灰沙色，完全亮著也只有
# 變灰 0.14~0.15、亮 0.83~0.85，永遠存不成樣板。冷卻中（shots/ 實測）變灰 0.29~0.61、亮 0.38~0.52
LIT_GRAY, LIT_BRIGHT = 0.2, 0.75
LEARN_WAIT = 30     # 選了「獲得X」後幾秒內要看到新的一格亮起來
BAR_MAX_TPL = 4     # 每個系列最多存幾張技能欄樣板
START_LEARN_MIN = 0.4  # 開場技能那格第一名至少這樣才存成樣板（太低可能是畫面被蓋住）
START_FRAMES = 20   # 定開場技能前至少看幾張技能欄（第一次選卡前；選卡時還沒認出就選完再看這麼多張）


def _append(path, obj):
    path.parent.mkdir(exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


class RunState:
    def __init__(self, tree, cfg, db=None):
        self.tree, self.cfg, self.db = tree, cfg, db
        self.active = False
        self.ever_ended = False    # 看過大廳/結算 = 之後開始的每一場都是完整的
        self.outcome = None        # (kind, stars)：看到結算/失敗，等離開時才寫檔
        self.outcome_t = 0.0
        self.on_learn = None       # callback(category, icon)：存了新的技能欄樣板
        self.next_stage = {}       # 大廳/「?」畫面讀到的關卡資訊，下一場開始時帶進去
        self.stage = None

    # ---------- 一場的開始 / 結束 ----------
    def begin(self):
        self.finish()
        self.active = True
        self.run_id = time.strftime("%m%d-%H%M%S")
        self.t0 = time.time()
        self.partial = not self.ever_ended
        self.state = treemod.TreeState(self.tree, self.cfg.get("skill_levels") or {})
        self.start = None            # 開場技能（系列名，網站寫法）
        self.start_from = None       # "bar"（技能欄認出來的）/ "history"（這個角色以前的）
        self.slot_votes = [Counter() for _ in range(5)]
        self.slot_lit = [False] * 5  # 這格看過亮著
        self.picks = []
        self.pending_learn = None    # (系列, 第幾格, 期限)
        self.learn_start = None      # 還沒存技能欄樣板的開場技能（知道開場技能後才建）
        self.lit_streak = [0] * 5
        self.bar_frames = 0
        self.pick_frame = 0          # 第一次選卡時已經看了幾張技能欄
        ns = self.next_stage
        self.stage = {k: v for k, v in ns.items() if k != "t"} if ns and time.time() - ns.get("t", 0) < 900 else None
        self.next_stage = {}
        self.char = (self.stage or {}).get("char")  # 主角頭像編號
        self.known_start = self._char_start(self.char)
        who = f"，角色 {self.char}" + (f"（以前開場：{'+'.join(self.known_start)}）" if self.known_start else "")             if self.char else ""
        print(f"[run ] 新的一場{who}{'（程式啟動時已在戰鬥中，開場技能可能不準）' if self.partial else ''}")

    @staticmethod
    def _chars():
        try:
            return json.loads(CHARS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _char_start(self, char):
        """這個角色以前（完整的場次）最常見的開場技能"""
        if not char:
            return None
        starts = self._chars().get(char, {}).get("starts") or {}
        if not starts:
            return None
        return max(starts.items(), key=lambda kv: kv[1])[0].split("+")

    def end(self, kind, stars=None):
        """看到結算/失敗/大廳：先記著，等真的離開（下一場或大廳）再寫檔，結算星星要等動畫"""
        if kind == "lobby":
            self.finish()
            self.ever_ended = True
            return
        if self.active:
            if self.outcome is None:
                self.outcome_t = time.time()
            self.outcome = (kind, stars)
        self.ever_ended = True

    def finish(self):
        if not self.active:
            return
        self.active = False
        kind, stars = self.outcome or ("unknown", None)
        self.outcome = None
        rec = {"run": self.run_id, "t0": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.t0)),
               "t1": time.strftime("%Y-%m-%d %H:%M:%S"), "partial": self.partial, "start": self.start,
               "families": self.state.families, "picks": self.picks, "outcome": kind, "stars": stars,
               "stage": self.stage}
        try:
            _append(RUNS, rec)
            start = self.start
            if not start and not self.partial:  # 技能欄沒認出開場技能：這場有的系列扣掉選卡拿到的新系列
                got = {self.tree.nodes[p["node"]].category for p in self.picks if p.get("root") and p.get("node")}
                start = [f for f in self.state.families if f not in got] or None
            key = self.char or ("技能:" + "+".join(start) if start else None)
            if key:
                chars = self._chars()
                c = chars.setdefault(key, {"name": "", "count": 0})
                c["count"] += 1
                c["last"] = rec["t1"]
                if start and not self.partial and self.start_from != "history":
                    sig = "+".join(start)
                    c.setdefault("starts", {})
                    c["starts"][sig] = c["starts"].get(sig, 0) + 1
                lo = (self.stage or {}).get("loadout")
                if lo:
                    c.setdefault("loadouts", {})
                    c["loadouts"][lo] = c["loadouts"].get(lo, 0) + 1
                tmp = CHARS.with_suffix(".tmp")
                tmp.write_text(json.dumps(chars, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(CHARS)
        except Exception as e:
            print(f"[warn] 寫對局紀錄失敗：{e}")
        res = {"result": f"結算 {stars} 星", "fail": "任務失敗"}.get(kind, "沒看到結果")
        print(f"[run ] 這場結束：{res}，選了 {len(self.picks)} 張；系列 {'、'.join(self.state.families) or '?'}")

    # ---------- 技能欄 ----------
    def category(self, name):
        """identify 認出的名稱 → 網站系列名（進化後的圖示，例如 陽電磁砲 → 太陽光線）"""
        if not name or name.startswith("?"):
            return None
        c = self.tree.category_of(name)
        if c:
            return c
        nid = self.tree.resolve(name, "")
        return self.tree.nodes[nid].category if nid else None

    def on_bar(self, slots, icons=None, lit=True):
        """一般戰鬥畫面：slots = [(名稱, 相似度, 變灰, 亮), ...]，icons = 5 格圖示（存樣板用）"""
        if not self.active or not slots or not lit:
            return
        self.bar_frames += 1
        for i, (name, sim, gray, bright) in enumerate(slots[:5]):
            on = gray < BAR_GRAY
            stable = gray < LIT_GRAY and bright > LIT_BRIGHT  # 穩定亮著（存樣板用），不是冷卻中
            self.lit_streak[i] = self.lit_streak[i] + 1 if stable else 0
            if not on:
                continue
            self.slot_lit[i] = True
            cat = self.category(name)
            if cat and sim >= BAR_SIM:
                self.slot_votes[i][cat] += 1
                if self.slot_votes[i][cat] == BAR_VOTES and cat not in self.state.families:
                    self.state.add_family(cat)
                    print(f"[state] 技能欄第 {i + 1} 格：{cat}")
        if self.start is None:
            self._resolve_start()
        self._learn(slots, icons)
        self._learn_start(slots, icons)

    def bar_families(self):
        out = []
        for v in self.slot_votes:
            if v and v.most_common(1)[0][1] >= BAR_VOTES:
                out.append(v.most_common(1)[0][0])
            else:
                break
        return out

    def _resolve_start(self):
        """開場技能：第一次選卡前技能欄上的系列；選卡前沒看清楚的話，用「欄上的格數 − 這場選的新系列數」"""
        if not self.picks and self.bar_frames < START_FRAMES:  # 還沒選過卡：多看幾張，第 2 格可能比較晚認出來
            return
        fams = self.bar_families()
        n = len(fams) - sum(1 for p in self.picks if p.get("root"))
        if self.picks and self.bar_frames - self.pick_frame < START_FRAMES \
                and not (self.known_start and n >= len(self.known_start)):
            # 第一次選卡時還沒認出（或只認出一部分）：選卡後再看 START_FRAMES 張技能欄才放棄。
            # 只有一般戰鬥畫面才會呼叫 on_bar，選卡/轉盤畫面不算張數，等選完卡回到戰鬥才繼續數。
            # 已經認出跟這個角色以前一樣多格就不用等（2026-12-08 使用者要求；以前第一次選卡就直接用以前的，
            # 第 201 關進戰鬥 1 秒就選卡，技能欄還沒看到 3 次）
            return
        if n <= 0:
            if self.picks and self.known_start:  # 技能欄認不出來（特殊角色的技能是特殊造型）：用這個角色以前的
                self.start, self.start_from = self.known_start, "history"
                for c in self.start:
                    self.state.add_family(c)
                print(f"[run ] 技能欄認不出開場技能，用角色 {self.char} 以前的：{'+'.join(self.start)}")
            return
        self.start, self.start_from = fams[:n], "bar"
        for c in self.start:
            self.state.add_family(c)
        print(f"[run ] 開場技能（角色）：{'+'.join(self.start)}")

    def _learn(self, slots, icons):
        if not self.pending_learn or icons is None:
            return
        cat, idx, until = self.pending_learn
        if time.time() > until or idx >= len(slots):
            self.pending_learn = None
            return
        if self.lit_streak[idx] < 3:
            return
        self.pending_learn = None
        name, sim = slots[idx][0], slots[idx][1]
        if self.category(name) == cat and sim >= 0.75:
            return  # 已經認得很好
        BAR_DIR.mkdir(parents=True, exist_ok=True)
        if len(list(BAR_DIR.glob(f"{cat}_*.png"))) >= BAR_MAX_TPL:
            return
        if self.on_learn:
            self.on_learn(cat, icons[idx])
        print(f"[state] 技能欄第 {idx + 1} 格是剛選的 {cat}（原本認成 {name} {sim:.2f}），存成技能欄樣板")

    def _learn_start(self, slots, icons):
        """開場技能的那幾格（技能欄最前面 len(start) 格）也存成技能欄樣板：選卡畫面的大圖示跟欄上的
        不像（閃電雲在欄上只有 0.45~0.58），沒有欄樣板的話開場技能永遠過不了 BAR_SIM，每場都只能用以前的補。
        某格第一名剛好是開場技能之一、而且分數不夠好，就存那格；每個系列一場存一張"""
        if not self.start or icons is None:
            return
        if self.learn_start is None:
            self.learn_start = set(self.start)
        if not self.learn_start:
            return
        for i, (name, sim, _gray, _bright) in enumerate(slots[:len(self.start)]):
            cat = self.category(name)
            if cat not in self.learn_start or self.lit_streak[i] < 3 or sim < START_LEARN_MIN or i >= len(icons):
                continue
            self.learn_start.discard(cat)
            if sim >= 0.75 or len(list(BAR_DIR.glob(f"{cat}_*.png"))) >= BAR_MAX_TPL:
                continue  # 已經認得很好 / 樣板夠多了
            BAR_DIR.mkdir(parents=True, exist_ok=True)
            if self.on_learn:
                self.on_learn(cat, icons[i])
            print(f"[state] 技能欄第 {i + 1} 格是開場技能 {cat}（相似度 {sim:.2f}），存成技能欄樣板")

    # ---------- 選卡 ----------
    def node_of(self, card):
        cid = card.get("id")
        if cid and self.db is not None and cid in self.db.data:
            return treemod.card_node(self.tree, cid, self.db.data[cid])
        return None

    def on_offer(self, cards):
        """出卡：升級卡 → 那個系列已經有了"""
        if not self.active:
            return
        for c in cards:
            nid = c.get("node")
            if nid and not self.tree.nodes[nid].root:
                cat = self.tree.nodes[nid].category
                if cat not in self.state.families:
                    self.state.add_family(cat)
                    print(f"[state] 出了 {cat} 的升級卡 → 已有 {cat}")

    def own_sub(self):
        """(角色自帶的技能, 其中的副技能)（面板「配裝」頁標的）：看這場帶第幾組配裝；
        不知道第幾組就找技能跟開場一樣的組；都不知道 (None, [])"""
        import brain
        import loadouts
        lo = (self.stage or {}).get("loadout")
        slot = loadouts.slot_of(lo) if lo else None
        r = brain.own_sub(self.cfg, slot=slot) if slot else (None, [])
        return r if r[0] is not None else brain.own_sub(self.cfg, start=self.start_guess())

    def start_guess(self):
        """選卡打分用的開場技能：還在等技能欄認出來時，先用這個角色以前的"""
        return self.start or self.known_start

    def own(self):
        return self.own_sub()[0]

    def snapshot(self):
        st = self.stage or {}
        own, sub = self.own_sub()
        return {"start": self.start, "own": own, "sub": sub, "families": list(self.state.families), "taken": dict(self.state.taken),
                "picks": len(self.picks), "partial": self.partial,
                "stage": {k: st.get(k) for k in ("stage", "buff_element", "char", "loadout", "monsters")} if st else None}

    # ---------- 關卡資訊（大廳、「?」畫面）----------
    def set_lobby(self, info):
        ns = self.next_stage
        if ns.get("stage") not in (None, info.get("stage")):  # 換了關卡：之前「?」讀的妖魔不算
            ns = {}
        ns.update({k: v for k, v in info.items() if k != "char_new"})
        ns["t"] = time.time()
        self.next_stage = ns

    def set_info(self, info):
        ns = self.next_stage
        if ns.get("stage") not in (None, info.get("stage")):
            ns = {}
        ns.update(info)
        ns["t"] = time.time()
        self.next_stage = ns

    def on_pick(self, cards, i, by, how, before=None):
        """i = 選了第幾張（None = 不知道選哪張）；before = 選之前的狀態（手動選時在出卡當下記的）"""
        if not self.active:
            return
        snap = before or self.snapshot()
        opts = [{"id": c.get("id", ""), "family": c.get("name", ""), "node": c.get("node")} for c in cards]
        _append(DECISIONS, {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "run": self.run_id, "state": snap,
                            "options": opts, "chosen": i, "by": by, "how": how})
        if i is None:
            return
        c = cards[i]
        nid = c.get("node")
        root = bool(nid and self.tree.nodes[nid].root)
        if self.start is None and not self.picks:
            self.pick_frame = self.bar_frames  # 開場技能還沒定：選完卡回到戰鬥後再看幾張技能欄（_resolve_start）
            if self.bar_frames < START_FRAMES:
                print(f"[run ] 第一次選卡時技能欄才看了 {self.bar_frames} 張，選完再看 {START_FRAMES} 張才定開場技能")
        self.pending_learn = None
        if root and self.bar_frames >= 10:  # 新系列會出現在技能欄第一個空格（之前一直沒亮過的那格）
            idx = next((j for j, v in enumerate(self.slot_lit) if not v), None)
            if idx is not None and not any(self.slot_lit[idx:]):
                self.pending_learn = (self.tree.nodes[nid].category, idx, time.time() + LEARN_WAIT)
        if nid:
            self.state.take(nid)
        self.picks.append({"id": c.get("id", ""), "node": nid, "root": root, "by": by})
