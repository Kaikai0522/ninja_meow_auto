"""
這一場的狀態：開場技能（= 角色）、技能欄上有哪些系列、這場選過哪些卡（在技能樹上的位置）

一場 = 從大廳/結算/失敗之後第一次看到戰鬥畫面，到下一次結算/失敗/大廳。
程式啟動時就已經在戰鬥中的那場標 partial（開場技能不確定）。

技能欄由上往下依取得順序排：第 1 格（有的角色第 2 格也是）是角色自帶的技能。
已有系列的三個來源：
  1. 技能欄圖示（identify；欄上的圖示小、常在冷卻，只採用亮著且相似度夠的）
  2. 選卡：選了「獲得X」就有 X；選了 X 的升級卡也表示有 X
  3. 出卡：出現 X 的升級卡 = 已經有 X
技能欄樣板（skills/_bar/X_*.png）只用升級次數存：選了 X 的升級卡後只有某一格右下的升級次數變了，
那格一定是 X（_check_num → _learn_known）。2026-12-14 使用者要求：以前也用相似度、只剩一格沒對到、
選了「獲得X」後第一個亮起來的格子存，開場還沒認對就離開戰鬥會存到錯的樣板。
欄上的圖示跟選卡畫面的大圖示長得不完全一樣，進化後也會換圖示，有樣板技能欄辨識會更準。
開場技能裡角色自帶的存成那個角色專屬的 skills/_bar/<頭像編號>/：開了遊戲的「套用造型專屬特效」，
角色自帶的技能在欄上是那個角色的造型圖示（飾品給的、戰鬥中選到的不會變）。

紀錄（之後訓練選卡模型用，欄位說明見 docs/dev/brain.md 的「每場紀錄」）：
  logs/decisions.jsonl  每次選卡一筆（選之前的狀態、戰鬥進度、選項和打分、選了哪個、誰選的）
  logs/runs.jsonl       每場一筆（開場技能、選卡順序、結果、忍術傷害量、波數/時間/防壁的變化、忍術等級）
  logs/runshots/        每場的證據截圖（結束畫面、陰陽之鏡第一次選卡），之後改了讀法可以回頭重讀
  logs/characters.json  角色（大廳主角頭像編號 pXXXX）→ 出現次數、開場技能、用過的配裝名稱

角色用大廳的主角頭像認（stageinfo），不用開場技能判斷：不同角色可能技能一樣，
開了造型專屬特效時角色自帶的技能在技能欄上是造型圖示（學到角色專屬樣板前認不出來）。
技能欄認不出開場技能時，用這個角色以前的開場技能補。
"""
import json
import time
from collections import Counter, deque
from pathlib import Path

import localdata
import speedwatch
import tree as treemod

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
DECISIONS = LOGS / "decisions.jsonl"
STAGE_KEYS = ("stage", "buff_element", "char", "loadout", "monsters")  # 選卡紀錄 state.stage 記的關卡資訊
MIRROR_KEYS = ("mode", "element")  # 陰陽之鏡的場次才有：mode = "mirror"、element = 哪個遁（sim.py 用 mode 跳過）
RUNS = LOGS / "runs.jsonl"
CHARS = LOGS / "characters.json"
RUNSHOTS = LOGS / "runshots"
RUNSHOT_W = 720      # 證據截圖縮成這個寬（jpg 約 60 KB）
RUNSHOT_MAX = 4000   # 最多留幾張（約 250 MB），舊的先刪
REC_V = 5            # 紀錄格式版本：2 = 2026-12-12 加了 end/timeline/events/skill_levels/scores 等（見 brain.md）
#                      3 = 2026-12-17 傷害量照技能欄格子對系列（end.damage 的 slot），不再記 icon/sim
#                      4 = 2026-12-25 傷害量認得遊戲改版後的 K、M 單位（改版後的 v3 紀錄傷害量不能用，見 brain.md）
#                      5 = 2026-12-25 選法改成從 logs/sim.jsonl 學，不再記 brain_weights；陰陽之鏡兩張的 score 一樣（見 brain.md）
TIMELINE_GAP = 60    # 波數沒變時，戰鬥進度至少隔幾秒記一筆

BAR_SIM = 0.6       # 技能欄圖示相似度至少這樣才採用
BAR_GRAY = 0.3      # 變灰比例低於這個 = 亮著（有技能、不在冷卻）
BAR_VOTES = 3       # 同一格同一系列看到幾次才算數
# 存技能欄樣板前要連續 3 張「穩定亮著」。2026-12-08 以前是 亮 > 0.85：沙暴圖示帶灰沙色，完全亮著也只有
# 變灰 0.14~0.15、亮 0.83~0.85，永遠存不成樣板。冷卻中（shots/ 實測）變灰 0.29~0.61、亮 0.38~0.52
LIT_GRAY, LIT_BRIGHT = 0.2, 0.75
BAR_MAX_TPL = 4     # 每個系列最多存幾張技能欄樣板
START_FRAMES = 20   # 定開場技能前至少看幾張技能欄（第一次選卡前；選卡時還沒認出就選完再看這麼多張）
# 升級次數（技能欄每格右下的白字，auto_skill.bar_nums）：選卡前最近 NUM_FRAMES 張多數決，回到戰鬥後最近的
# NUM_FRAMES 張每一張都跟它不一樣、彼此一樣、而且有字（≥ NUM_MIN_PX 點）才算變了（特效、彈出畫面偶爾蓋住一張）。
# 不一樣 = 白點不同的至少 NUM_DIFF 點、而且佔兩邊白點聯集 NUM_RATIO 以上。
# 數字要等選到的卡飛到技能欄才跳（2026-12-14 實機：沙暴 2→3，回到戰鬥的頭幾張還是 2），所以回到戰鬥後
# 一張張滑著看，最多等 NUM_WAIT 秒。2026-12-14 recent_shots（每秒一張）重播 14 次選卡：升級卡都有對到那一格
NUM_FRAMES = 5
NUM_DIFF = 25
NUM_RATIO = 0.3
NUM_MIN_PX = 30
NUM_WAIT = 8


def bar_sub(char=None):
    """技能欄樣板的資料夾（同 auto_skill.bar_sub）：一般的 _bar、角色專屬的 _bar/<頭像編號>"""
    return f"_bar/{char}" if char else "_bar"


def num_stable(frames, n=NUM_FRAMES):
    """最近 n 張的升級次數白字遮罩，每格多數決；張數不夠回傳 None"""
    import numpy as np
    frames = list(frames)[-n:]
    if len(frames) < n:
        return None
    k = max((len(f) for f in frames), default=0)
    out = []
    for i in range(k):
        ms = [f[i] for f in frames if i < len(f) and f[i] is not None]
        out.append(np.sum(ms, axis=0) * 2 > len(ms) if len(ms) == n else None)
    return out


def _num_diff(b, a):
    diff, union = int((b ^ a).sum()), int((b | a).sum())
    return diff >= NUM_DIFF and diff >= NUM_RATIO * union


def num_changed(before, frames):
    """升級次數變了的格子（第幾格，0 起算）：before = 選卡前的多數決，frames = 回到戰鬥後的每一張都跟它不一樣、
    彼此一樣（跟這幾張的多數決沒差）、而且有字（升級後至少是 1）"""
    frames = list(frames)
    after = num_stable(frames, len(frames)) if frames else None
    if after is None:
        return []
    out = []
    for i, b in enumerate(before):
        if i >= len(after):
            break
        a0 = after[i]
        if b is None or a0 is None or int(a0.sum()) < NUM_MIN_PX:
            continue
        aa = [f[i] if i < len(f) else None for f in frames]
        if all(a is not None and _num_diff(b, a) and not _num_diff(a0, a) for a in aa):
            out.append(i)
    return out


def _append(path, obj):
    path.parent.mkdir(exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _app_version():
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _save_runshot(name, img):
    """證據截圖：縮成寬 RUNSHOT_W 存 jpg（路徑有中文，不能用 cv2.imwrite），超過 RUNSHOT_MAX 張刪最舊的。回傳相對 logs/ 的路徑"""
    import cv2
    RUNSHOTS.mkdir(parents=True, exist_ok=True)
    k = RUNSHOT_W / img.shape[1]
    small = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        return None
    p = RUNSHOTS / name
    buf.tofile(str(p))
    olds = sorted(RUNSHOTS.glob("*.jpg"), key=lambda f: f.stat().st_mtime)  # 檔名的場次編號沒有年份，照修改時間刪
    for o in olds[:max(0, len(olds) - RUNSHOT_MAX)]:
        o.unlink(missing_ok=True)
    return p.relative_to(LOGS).as_posix()


def _last_speeds(n):
    """runs.jsonl 最近 n 場的戰鬥速度（舊到新），程式重開後接著比"""
    try:
        with open(RUNS, "rb") as f:
            f.seek(max(0, RUNS.stat().st_size - 400_000))  # 一場約 4 KB，不用整個檔讀進來
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line).get("speed"))
        except (ValueError, AttributeError):  # 第一行可能只有後半段
            pass
    return [v for v in out if v][-n:]


class RunState:
    def __init__(self, tree, cfg, db=None):
        self.tree, self.cfg, self.db = tree, cfg, db
        self.active = False
        self.ever_ended = False    # 看過大廳/結算 = 之後開始的每一場都是完整的
        self.outcome = None        # (kind, stars)：看到結算/失敗，等離開時才寫檔
        self.outcome_t = 0.0
        self.end_t = 0.0           # 最後一次看到結算/失敗/大廳的時間
        self.ult_pick_t = 0.0      # 最後一次選到角色大招卡的時間（陰陽之鏡入場的選卡在這場 begin 之前）
        self.on_learn = None       # callback(category, icon, char=None)：存了新的技能欄樣板（給 char = 角色專屬的）
        self.on_char = None        # callback(char)：新的一場知道角色了（auto_skill 換成這個角色的技能欄樣板）
        self.next_stage = {}       # 大廳/「?」畫面讀到的關卡資訊，下一場開始時帶進去
        self.stage = None
        self.info_cache = {}       # 第幾關 → 「?」讀到的妖魔：重複進入同一關時不會再點「?」，靠這個補上這場的妖魔
        self.speed = speedwatch.SpeedWatch(_last_speeds(speedwatch.RUNS))  # 戰鬥速度有沒有比平常慢很多
        self._reset()

    # ---------- 一場的開始 / 結束 ----------
    def _reset(self):
        """一場的狀態全部回到預設值。__init__ 也要呼叫：程式開啟後，選卡、戰鬥、過關畫面都可能比第一次 begin 早出現，
        那時就會讀這些欄位（2026-12-23 的 live、2026-12-30 的 has_ult 都因此當掉）。這場的新欄位一律加在這裡，不要加在 begin"""
        self.run_id = ""
        self.t0 = 0.0
        self.partial = True          # 不是從頭看到的一場
        self.char = None             # 主角頭像編號
        self.known_start = None      # 這個角色以前的開場技能
        self.loadout_start = None    # 這場帶的配裝填的技能
        self.state = treemod.TreeState(self.tree, self.cfg.get("skill_levels") or {})
        self.start = None            # 開場技能（系列名，網站寫法）
        self.start_from = None       # "bar"（技能欄認出來的）/ "history"（這個角色以前的）
        self.slot_votes = []                # 每格亮著時認到的技能（依實際偵測到的格數動態擴充）
        self.slot_lit = []                  # 這格看過亮著
        self.slot_streak = []               # 這格連續幾張戰鬥畫面被偵測到
        self.slot_confirmed = []            # 這格是否已確認存在（連續 BAR_VOTES 張偵測到，或升級次數確認過）
        self.picks = []
        self.tpl_learned = set()     # 這場已經處理過技能欄樣板的系列（每個系列一場一次）
        self.offer_proof = []        # 出過升級卡（資料庫認得的卡）的系列，照看到的順序：這場一定有
        self.start_extra = []        # 出卡證明是開場、但原本的開場還有沒證實的（不知道哪個錯）：先另外放，不寫紀錄、不對配裝
        self.unknown_pick = False    # 這場有不知道選了什麼的卡（你自己選）：出卡分不出是開場的還是選到的
        self.has_ult = False         # 這場選到角色大招卡了（自動放大招只在選到後才按）
        self.lit_streak = []
        self.slot_known = {}         # 第幾格 → 系列：選了升級卡後只有那格的升級次數變了（確定，不再投票）
        self.num_hist = deque(maxlen=NUM_FRAMES)  # 最近幾張技能欄的升級次數白字遮罩
        self.num_pending = None      # 選了升級卡、等回到戰鬥比升級次數：{fams, before, t}
        self.bar_frames = 0
        self.pick_frame = 0          # 第一次選卡時已經看了幾張技能欄
        # 訓練資料：戰鬥進度、結束畫面、事件、證據截圖
        self.live = {}               # 最近一次戰鬥畫面讀到的 {t, wave, clock, wall}
        self.timeline = []           # 戰鬥進度的變化（波數變了、或隔 TIMELINE_GAP 秒記一筆）
        self.where = {}              # 戰鬥畫面右上讀到的 {stage: 第幾關} / {floor: 第幾層}
        self.where_off = 0           # 右上的關卡號碼連續幾次跟大廳讀到的不一樣（boss_ids 用）
        self.end_info = None         # 結束畫面讀到的 {wave, damage}（多讀幾次留最完整的）
        self.end_sig = None          # 上一次讀到的傷害量（每列的 Lv、傷害）
        self.end_stable = False      # 連續兩次讀到一樣的傷害量（數字跳完了）
        self.events = []             # [(秒, 事件)]：wheel = Boss 轉盤、ult = 放角色大招
        self.shots = {}              # 證據截圖 {種類: 路徑}

    def enter(self):
        """看到這場的畫面（戰鬥或選卡）：還沒開始就開始新的一場；看過結算後 60 秒內不算（離開結算的過場）"""
        if not self.active or self.outcome and time.time() - self.outcome_t > 60:
            self.begin()

    def begin(self):
        self.finish()
        self._reset()
        self.active = True
        self.speed.new_run()
        self.run_id = time.strftime("%m%d-%H%M%S")
        self.t0 = time.time()
        self.partial = not self.ever_ended
        # 上一場結束後、這場開始前選到的大招卡也算（陰陽之鏡入場馬上選卡）
        self.has_ult = self.ult_pick_t > self.end_t
        if self.has_ult:
            print("[ult ] 這場開始前已選到角色大招卡，之後可以自動施放")
        ns = self.next_stage
        self.stage = {k: v for k, v in ns.items() if k != "t"} if ns and time.time() - ns.get("t", 0) < 900 else None
        self.next_stage = {}
        cached = self.info_cache.get((self.stage or {}).get("stage"))
        if cached and not self.stage.get("monsters"):  # 重複進入同一關：這次沒點「?」，用上次讀的妖魔
            self.stage.update(cached, monsters_from="cache")
        self.char = (self.stage or {}).get("char")  # 主角頭像編號
        if self.on_char:
            self.on_char(self.char)
        self.known_start = self._char_start(self.char)
        self.loadout_start = self._loadout_start()
        who = f"，角色 {self.char}" + (f"（以前開場：{'+'.join(self.known_start)}）" if self.known_start else "")             if self.char else ""
        print(f"[run ] 新的一場{who}{'（開始時已在戰鬥中，開場技能可能不準確）' if self.partial else ''}")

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

    def _loadout_start(self):
        """這場帶的配裝在面板「配裝」頁填的技能（config.json 的 loadout_skills）；不知道是第幾組或沒填回傳 None"""
        lo = (self.stage or {}).get("loadout")
        if not lo:
            return None
        try:
            import loadouts
            slot = loadouts.slot_of(lo)
        except Exception:
            return None
        sk = (self.cfg.get("loadout_skills") or {}).get(str(slot)) if slot else None
        return [treemod.ALIAS.get(c, c) for c in sk] if sk else None

    def end(self, kind, stars=None):
        """看到結算/失敗/大廳：先記著，等真的離開（下一場或大廳）再寫檔，結算星星要等動畫"""
        self.end_t = time.time()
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
               "start_from": self.start_from,  # bar/offer = 這場看到的；history = 用這個角色以前的補（面板比對配裝時不算）
               "families": self.state.families, "picks": self.picks, "outcome": kind, "stars": stars,
               "stage": self.stage}
        try:
            rec.update(self._train_fields())
        except Exception as e:
            print(f"[warn] 整理這場的訓練資料失敗：{e}")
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
        res = {"result": f"結算 {stars} 星", "fail": "任務失敗", "clear": "任務成功"}.get(kind, "沒看到結果")
        print(f"[run ] 這場結束：{res}，選了 {len(self.picks)} 張；系列 {'、'.join(self.state.families) or '?'}")
        dmg = (rec.get("end") or {}).get("damage")
        if dmg:
            print("[run ] 忍術傷害量：" + "、".join(f"{d['family'] or '?'} Lv.{d['lv']} {d['dmg']:,}" for d in dmg))

    def _train_fields(self):
        """runs.jsonl 給之後訓練選卡模型的欄位（REC_V 2 起）。欄位說明見 docs/dev/brain.md 的「每場紀錄」"""
        import loadouts
        st = self.stage or {}
        slot = st.get("slot")
        if slot is None and st.get("loadout"):
            slot = loadouts.slot_of(st["loadout"])
        own, sub = self.own_sub()
        char = self.char
        if char is None and slot is not None:  # 陰陽之鏡：開場時這組還沒在任務打過，結束時再查一次
            char = loadouts.char_of(slot, cfg=self.cfg)
        end = None
        if self.end_info:
            end = {"wave": self.end_info.get("wave"), "damage": None}
            if self.end_info.get("damage"):
                end["damage"] = self.damage_rows(self.end_info["damage"])
                end["total"] = sum(d["dmg"] for d in self.end_info["damage"])
        last = self.live or (self.timeline[-1] if self.timeline else {})
        return {
            "v": REC_V, "app": _app_version(), "mode": self.mode(),
            "secs": round(time.time() - self.t0),
            "char": char, "slot": slot, "own": own, "sub": sub,
            "start_extra": self.start_extra or None, "unknown_pick": self.unknown_pick,
            # 忍術等級（貓莊園 → 忍術）：傷害跟著它走，不同時期的紀錄要靠它比
            "skill_levels": dict(self.cfg.get("skill_levels") or {}) or None,
            "taken": dict(self.state.taken),
            "where": self.where or None,
            "end": end,
            "last": last or None,
            "speed": self.speed.end_run(),
            "timeline": self.timeline,
            "events": self.events,
            "shots": self.shots or None,
        }

    def mode(self):
        """這場是 "task"（任務）還是 "mirror"（陰陽之鏡）：兩種的波數、選卡方式（3 選 1／4 選 2）不同，訓練時要分開"""
        return (self.stage or {}).get("mode") or "task"

    def boss_ids(self):
        """這場的 Boss 編號，照「?」由左到右 = 出場順序（擁有者 2026-12-23；第 302、353 關的第 2 隻用截圖對過）。
        不知道 = None：陰陽之鏡、沒讀到「?」、戰鬥畫面的關卡號碼連 3 次跟大廳讀到的不一樣（讀完又自己換了關）"""
        if not self.active or self.mode() == "mirror" or self.where_off >= 3:
            return None
        return [m["id"] for m in (self.stage or {}).get("monsters") or [] if m.get("boss") and m.get("id")] or None

    # ---------- 訓練資料：戰鬥進度、結束畫面、事件 ----------
    def on_live(self, info, wall=None):
        """戰鬥畫面讀到的進度：info = battleinfo.read_live 的結果，wall = 防壁血條比例（0~1）"""
        if not self.active:
            return
        cur = {"t": round(time.time() - self.t0, 1), "wave": info.get("wave"), "clock": info.get("clock"),
               "wall": round(wall, 3) if wall is not None else None}
        for k in ("stage", "floor"):
            if info.get(k) is not None:
                self.where[k] = info[k]
        self.speed.feed(info.get("clock"), time.time())
        if info.get("stage") is not None:
            self.where_off = self.where_off + 1 if info["stage"] != (self.stage or {}).get("stage") else 0
        if cur["wave"] is None and cur["clock"] is None:
            return  # 被東西蓋住（WARNING、彈窗）：這張不算
        prev = self.timeline[-1] if self.timeline else None
        if prev is None or cur["wave"] != prev.get("wave") or cur["t"] - prev["t"] >= TIMELINE_GAP:
            self.timeline.append(cur)
        self.live = cur

    def on_end_read(self, info, img=None):
        """結束畫面讀到的 {wave, damage}：留傷害量列數最多（同樣多就總傷害最大，數字可能還在跳）的那次。
        img = 這張結束畫面，比之前的完整就存成證據截圖"""
        if not self.active:
            return
        sig = tuple((d["lv"], d["dmg"]) for d in info.get("damage") or [])
        stable = bool(sig) and sig == self.end_sig  # 跟上一次一模一樣：數字跳完了、也不是 OCR 偶爾讀錯
        self.end_sig = sig
        old = self.end_info or {}
        n_old, n_new = len(old.get("damage") or []), len(sig)
        total = lambda e: sum(d["dmg"] for d in e.get("damage") or [])
        if stable:  # 穩定的讀法優先；列數比之前留的少就不換（被東西蓋住一部分）
            better = n_new >= n_old
            self.end_stable = True
        elif self.end_stable:  # 已經有穩定的讀法：只有一次的讀法（可能多讀一位數）不能蓋掉它
            better = False
        else:  # 還沒穩定：列數多的優先，一樣多就總傷害大的（數字往上跳）
            better = (n_new, total(info)) > (n_old, total(old))
        new = dict(old)
        if better:
            new["damage"] = info.get("damage")
        if info.get("wave") and not old.get("wave"):
            new["wave"] = info["wave"]
        self.end_info = new
        if img is not None and (better or "end" not in self.shots):
            try:
                p = _save_runshot(f"{self.run_id}_end.jpg", img)
                if p:
                    self.shots["end"] = p
            except Exception as e:
                print(f"[warn] 存結束畫面截圖失敗：{e}")

    def event(self, what):
        if self.active:
            self.events.append([round(time.time() - self.t0, 1), what])
            if what == "wheel":  # 轉盤隨機升級好幾個技能：升級次數變了分不出是哪張卡
                self.num_pending = None
                self.num_hist.clear()

    def save_shot(self, tag, img):
        """這場的證據截圖（例如陰陽之鏡第一次選卡：上方有這場的妖魔），每種一場只存一次"""
        if not self.active or tag in self.shots:
            return
        try:
            p = _save_runshot(f"{self.run_id}_{tag}.jpg", img)
            if p:
                self.shots[tag] = p
        except Exception as e:
            print(f"[warn] 存{tag}截圖失敗：{e}")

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

    def _ensure_slots(self, n):
        while len(self.slot_votes) < n:
            self.slot_votes.append(Counter())
            self.slot_lit.append(False)
            self.lit_streak.append(0)
            self.slot_streak.append(0)
            self.slot_confirmed.append(False)

    def _confirmed_n(self):
        """已確認存在的技能欄格數（連續 BAR_VOTES 張偵測到，或升級次數確認過），避免單幀誤測撐大"""
        return max((i + 1 for i, ok in enumerate(self.slot_confirmed) if ok), default=0)

    def on_bar(self, slots, icons=None, lit=True, nums=None):
        """一般戰鬥畫面：slots = [(名稱, 相似度, 變灰, 亮), ...]，icons = 各格圖示（存樣板用），
        nums = 各格升級次數的白字遮罩（畫面完全亮著才給，選卡淡入淡出時不給）"""
        if not self.active or not slots or not lit:
            return
        self.bar_frames += 1
        if nums is not None:
            self.num_hist.append(nums)
            self._check_num()
        self._ensure_slots(len(slots))
        for i in range(len(slots), len(self.lit_streak)):
            self.lit_streak[i] = 0
            self.slot_streak[i] = 0
        for i, (name, sim, gray, bright) in enumerate(slots):
            self.slot_streak[i] += 1
            newly_ok = not self.slot_confirmed[i] and self.slot_streak[i] >= BAR_VOTES
            if newly_ok:
                self.slot_confirmed[i] = True
            on = gray < BAR_GRAY
            stable = gray < LIT_GRAY and bright > LIT_BRIGHT  # 穩定亮著（存樣板用），不是冷卻中
            self.lit_streak[i] = self.lit_streak[i] + 1 if stable else 0
            if on:
                self.slot_lit[i] = True
                cat = self.category(name)
                if cat and sim >= BAR_SIM and i not in self.slot_known:
                    self.slot_votes[i][cat] += 1
                    if self.slot_confirmed[i] and self.slot_votes[i][cat] == BAR_VOTES and cat not in self.state.families:
                        self.state.add_family(cat)
                        print(f"[state] 技能欄第 {i + 1} 格：{cat}")
            if newly_ok and i not in self.slot_known:
                v = self.slot_votes[i]
                if v and v.most_common(1)[0][1] >= BAR_VOTES:
                    cat = v.most_common(1)[0][0]
                    if cat not in self.state.families:
                        self.state.add_family(cat)
                        print(f"[state] 技能欄第 {i + 1} 格：{cat}")
        if self.start is None:
            self._resolve_start()
        elif self.start_from not in ("bar", "offer"):
            self._fix_start()  # 還有沒證實的開場技能：技能欄看清楚了就可能確定舊的是錯的
        self._learn_known(slots, icons)

    def bar_families(self):
        out = []
        for v, ok in zip(self.slot_votes, self.slot_confirmed):
            if ok and v and v.most_common(1)[0][1] >= BAR_VOTES:
                out.append(v.most_common(1)[0][0])
            else:
                break
        return out

    def slot_family(self, i):
        """技能欄第 i 格（0 起算）的系列：升級次數對出來的優先，再來是投票確定的；不知道回傳 None"""
        if i in self.slot_known:
            return self.slot_known[i]
        v = self.slot_votes[i] if i < len(self.slot_votes) and self.slot_confirmed[i] else None
        return v.most_common(1)[0][0] if v and v.most_common(1)[0][1] >= BAR_VOTES else None

    def damage_rows(self, rows):
        """結束畫面的忍術傷害量（battleinfo.read_damage）→ [{slot 第幾格(1 起), family, lv, dmg}, ...]。
        列表順序跟技能欄格子一樣、而且置中排，所以「離中間幾列」加上總列數就是第幾格。總列數先用技能欄
        有東西的格數和讀到的列數，每列都要剛好落在一格上；兩種都對得上但結果不同（例：技能欄亮過的格數
        多算 2 格、或 5 列漏了頭尾）分不出哪個對，跟都對不上一樣 slot 記 None，寧可不記也不記錯。
        只剩一格不知道系列、這場也剛好只剩一個有證據的系列沒對到格子 → 就是它"""
        n_conf = self._confirmed_n()
        n_bar = max((i + 1 for i in range(n_conf)
                     if self.slot_lit[i] or self.slot_family(i)), default=0)
        fits = []
        for n in dict.fromkeys(x for x in (n_bar, len(rows)) if x >= len(rows)):
            got = [r["pos"] + (n - 1) / 2 for r in rows]
            ks = [round(g) for g in got]
            if all(abs(g - k) <= 0.25 and 0 <= k < n for g, k in zip(got, ks)) and len(set(ks)) == len(ks):
                fits.append(ks)
        idx = fits[0] if len(fits) == 1 else [None] * len(rows)
        fams = [self.slot_family(k) if k is not None else None for k in idx]
        # 只用有證據的系列補（這場選到的新系列、出卡證明的開場技能）：角色以前的開場技能、投票認錯的不算
        sure = self._got() | set(self.proved_start())
        rest = [f for f in self.state.families if f in sure
                and f not in {self.slot_family(i) for i in range(n_conf)}]
        miss = [j for j, k in enumerate(idx) if k is not None and fams[j] is None]
        if len(miss) == 1 and len(rest) == 1:
            fams[miss[0]] = rest[0]
        return [{"slot": k + 1 if k is not None else None, "family": f, "lv": r["lv"], "dmg": r["dmg"]}
                for r, k, f in zip(rows, idx, fams)]

    def _resolve_start(self):
        """開場技能：第一次選卡前技能欄上的系列；選卡前沒看清楚的話，扣掉這場選的新系列（新系列都排在開場後面）"""
        if not self.picks and self.bar_frames < START_FRAMES:  # 還沒選過卡：多看幾張，第 2 格可能比較晚認出來
            return
        fams = self.bar_families()
        got = self._got()
        opened = self._confirmed_n() - len(got)  # 開場有幾格：技能欄實際格數 − 這場選的新系列
        # 認得出新系列在第幾格，它前面的都是開場；認不出來（還在冷卻、沒樣板）就最多取開場的格數，
        # 不能直接用認出的格數去扣：新系列那格沒認出來時會把開場的也扣掉
        n = next((i for i, f in enumerate(fams) if f in got), min(len(fams), opened))
        if self.picks and self.bar_frames - self.pick_frame < START_FRAMES \
                and not (self.known_start and n >= max(len(self.known_start), opened)):
            # 第一次選卡時還沒認出（或只認出一部分）：選卡後再看 START_FRAMES 張技能欄才放棄。
            # 只有一般戰鬥畫面才會呼叫 on_bar，選卡/轉盤畫面不算張數，等選完卡回到戰鬥才繼續數。
            # 開場的格子都認出來、而且跟這個角色以前一樣多格就不用等（2026-12-08 使用者要求；以前第一次選卡就直接用以前的，
            # 第 201 關進戰鬥 1 秒就選卡，技能欄還沒看到 3 次）
            return
        # 選過卡、開場還有格子沒認出來，認得的又都在這個角色以前的開場技能裡：以前的比較完整
        short = self.picks and n < opened and self.known_start and len(self.known_start) > n \
            and set(fams[:max(n, 0)]) <= set(self.known_start)
        if n <= 0 or short:
            if self.picks and self.known_start:  # 技能欄認不出來（特殊角色的技能是特殊造型）：用這個角色以前的
                self.start, self.start_from = self.known_start, "history"
                for c in self.start:
                    self.state.add_family(c)
                print(f"[run ] 技能欄認不出{'全部' if n > 0 else ''}開場技能，用角色 {self.char} 以前的：{'+'.join(self.start)}")
            return
        self.start, self.start_from = fams[:n], "bar"
        for c in self.start:
            self.state.add_family(c)
        print(f"[run ] 開場技能（角色）：{'+'.join(self.start)}")
        self._fix_start()

    def _got(self):
        """這場選卡拿到的新系列"""
        return {self.tree.nodes[p["node"]].category for p in self.picks if p.get("root") and p.get("node")}

    def proved_start(self):
        """出卡證明一定是開場技能的系列：出過它的升級卡（或要它的跨系列卡），而且不是這場選到的"""
        if self.partial:  # 程式啟動時已在戰鬥中：之前選了什麼不知道，出卡分不出是開場的還是選到的
            return []
        # 你自己選了卡（unknown_pick）之後 on_offer 就不再收新的證據；之前收到的是那之前看到的，照樣算
        got = self._got()
        return [c for c in self.offer_proof if c not in got]

    def mark_unknown_pick(self):
        """出卡後沒經過 on_pick（自動選技能卡關著、你自己選）：這場選到哪些新系列不知道了"""
        if self.active:  # 不知道升級了什麼：升級次數變了也分不出是哪張卡
            self.num_pending = None
            self.num_hist.clear()
        if self.active and not self.unknown_pick:
            self.unknown_pick = True
            print("[run ] 這場有你自己選的卡，之後出的卡不再拿來修正開場技能")

    def _open_slots(self):
        """開場技能確定有幾格，不確定回傳 None。兩種情況才確定：
          1. 已偵測到的技能欄格子全亮過（依實際格數，不寫死 5 格）：格數 − 這場選到的新系列
          2. 這場選到的新系列每個都已經在技能欄認出來（投票確定），而且亮過的格子連續：
             新系列排在開場後面，它們都亮了，前面開場的格子就一定都亮過 → 亮過的格數 − 選到的新系列
        沒選過新系列時開場某格可能一直在冷卻沒亮過，分不出來，不算確定"""
        if self.bar_frames < START_FRAMES or self.unknown_pick or self.partial:
            return None
        got = self._got()
        n_conf = self._confirmed_n()
        if not n_conf:
            return None
        lit_arr = self.slot_lit[:n_conf]
        if all(lit_arr):
            n = n_conf - len(got)
            return n if n > 0 else None
        lit = next((j for j, v in enumerate(lit_arr) if not v), n_conf)
        if not got or any(lit_arr[lit:]):
            return None
        voted = {v.most_common(1)[0][0] for v in self.slot_votes[:lit] if v and v.most_common(1)[0][1] >= BAR_VOTES}
        if not got <= voted:
            return None
        n = lit - len(got)
        return n if n > 0 else None

    def _fix_start(self):
        """出卡證明有某個開場技能、但目前的開場技能沒有它 → 修正（2026-12-10 使用者要求）。
        原本沒證實的（角色以前的）先不拿掉：分不出是哪個錯了，證明的先放 start_extra（選卡打分算它是開場，
        但不寫進紀錄、不拿去對配裝）。確定開場有幾格（_open_slots）、技能欄確定的 + 出卡證明的已經佔滿，
        剩下沒證實的就一定不是這場的 → 換掉。全部都證實了才記成 start_from="offer"（寫進角色以前的開場）"""
        if self.start is None:
            return
        proved = self.proved_start()
        bar = set(self.bar_families()) - self._got()
        confirmed = self.start_from in ("bar", "offer")
        cur = self.start + [c for c in self.start_extra if c not in self.start]
        sure = [c for c in cur if (confirmed and c in self.start) or c in bar or c in proved]
        sure += [c for c in proved if c not in sure]
        unsure = [c for c in self.start if c not in sure]
        n = self._open_slots() if unsure else None
        old = list(self.start)
        if not unsure or (n and len(sure) >= n):  # 全部證實 / 確定沒證實的不是
            new = [c for c in cur if c in sure] + [c for c in sure if c not in cur]
            if new == self.start and not self.start_extra:
                self.start_from = "offer"
                return
            for c in unsure:
                if c in self.state.families and c not in proved:
                    self.state.families.remove(c)
            for c in new:
                self.state.add_family(c)
            self.start, self.start_extra, self.start_from = new, [], "offer"
            what = f"；{'、'.join(unsure)} 確定不是（開場只有 {n} 格）" if unsure else ""
            print(f"[run ] 出卡/技能欄證實，修正開場技能：{'+'.join(old)} → {'+'.join(new)}{what}")
            return
        extra = [c for c in proved if c not in self.start]
        if not extra or extra == self.start_extra:
            return
        for c in extra:
            self.state.add_family(c)
        self.start_extra = extra
        print(f"[run ] 出了升級卡，{'、'.join(extra)} 也是開場技能；{'、'.join(unsure)} 還沒證實，先不拿掉")

    def _num_pick(self, nid, root):
        """選了一張卡：升級卡就記下選之前的升級次數，回到戰鬥後比哪一格變了（_check_num）。
        連續選好幾張（中間沒回到戰鬥）就一起記，只有一張是升級卡才分得出來"""
        if self.num_pending:  # 上一張還沒對出來：用到目前為止的畫面最後判斷一次
            self._check_num(final=True)
        if root:
            return  # 新技能多一格，沒有升級次數
        n = self.tree.nodes[nid] if nid else None
        # 跨系列的卡（秘遁術增幅）、角色大招卡、對不到節點的卡：不知道升級欄上哪一格
        fam = n.category if n and not n.cross and n.category in self.tree.categories else None
        if self.num_pending:  # 上一張選完還沒回到戰鬥（連續選卡）：一起記，只有一張是升級卡才分得出來
            self.num_pending["fams"].append(fam)
        else:
            before = num_stable(self.num_hist)
            self.num_pending = {"fams": [fam], "before": before, "t": time.time()} if before else None
        self.num_hist.clear()

    def _check_num(self, final=False):
        """選了 X 的升級卡、回到戰鬥後只有一格的升級次數變了 → 那格是 X（2026-12-14 使用者要求：
        開了造型專屬特效，角色自帶的技能是造型圖示，好幾格認不出來時靠這個對格子）。
        數字跳得比回到戰鬥晚：每張新畫面都看最近 NUM_FRAMES 張，剛好一格變了就採用；
        超過 NUM_WAIT 秒、或 final（又選了下一張卡）還對不出來就放棄"""
        p = self.num_pending
        if not p:
            return
        fams = p["fams"]
        ok = len(fams) == 1 and fams[0] is not None
        changed = num_changed(p["before"], self.num_hist) if ok and len(self.num_hist) >= NUM_FRAMES else []
        if len(changed) != 1:
            if changed:
                p["last"] = changed
            give_up = time.time() - p["t"] > NUM_WAIT or (final and len(self.num_hist) >= NUM_FRAMES) \
                or (not ok and len(self.num_hist) >= NUM_FRAMES)
            if give_up:
                self.num_pending = None
                if ok and p.get("last"):
                    print(f"[state] 選了 {fams[0]} 的升級卡，升級次數變了第 "
                          f"{'、'.join(str(i + 1) for i in p['last'])} 格，對不出來")
            return
        self.num_pending = None
        i, fam = changed[0], fams[0]
        old = self.slot_known.get(i)
        other = next((j for j, f in self.slot_known.items() if f == fam and j != i), None)
        if old == fam:
            return
        if old or other is not None:
            print(f"[state] 升級次數說第 {i + 1} 格是 {fam}，跟之前的（{old or f'第 {other + 1} 格'}）不合，不採用")
            return
        self._ensure_slots(i + 1)
        self.slot_confirmed[i] = True
        self._drop_wrong_vote(i, fam)
        self.slot_known[i] = fam
        self.slot_votes[i] = Counter({fam: BAR_VOTES})
        if fam not in self.state.families:
            self.state.add_family(fam)
        print(f"[state] 選了 {fam} 的升級卡，技能欄第 {i + 1} 格的升級次數變了 → 第 {i + 1} 格是 {fam}")

    def _drop_wrong_vote(self, i, fam):
        """第 i 格之前被投票認成別的系列（造型圖示被認錯，例：沙暴的紫玫瑰被認成隕石 0.60），升級次數證明是 fam：
        那個系列沒有別的證據（不是這場選到的、沒出過它的升級卡、別格沒投它）就從這場的系列和開場技能拿掉"""
        v = self.slot_votes[i]
        prev = v.most_common(1)[0][0] if v and v.most_common(1)[0][1] >= BAR_VOTES else None
        if not prev or prev == fam or prev in self._got() or prev in self.offer_proof:
            return
        if any(j != i and self.slot_confirmed[j] and w and w.most_common(1)[0][0] == prev and w.most_common(1)[0][1] >= BAR_VOTES
               for j, w in enumerate(self.slot_votes)):
            return
        if prev in self.state.families:
            self.state.families.remove(prev)
        if self.start and prev in self.start:
            self.start = list(dict.fromkeys(fam if c == prev else c for c in self.start))
            print(f"[run ] 開場技能修正：第 {i + 1} 格是 {fam}，不是 {prev} → {'+'.join(self.start)}")
        print(f"[state] 技能欄第 {i + 1} 格之前認成 {prev}，升級次數證明是 {fam}，這場拿掉 {prev}")

    def _tpl_char(self, cat):
        """開場技能的技能欄樣板存哪個角色的資料夾：角色自帶的存角色專屬的（造型圖示只有角色自帶的技能有），
        飾品給的存一般的。面板沒標哪些是角色自帶的就全算角色的；不知道角色回傳 None（一般的）"""
        if not self.char:
            return None
        try:
            own = self.own()
        except Exception:
            own = None
        return self.char if own is None or cat in own else None

    def _learn_known(self, slots, icons):
        """升級次數對出來的格子（slot_known）存成技能欄樣板：選了它的升級卡、只有那格數字變，一定是它。
        那格穩定亮著（不在冷卻）、認得不夠好（< 0.75）才存，每個系列一場一張。
        這場選到的系列存一般的；開場技能裡角色自帶的存角色專屬的（_tpl_char）"""
        if icons is None or not self.slot_known:
            return
        got = self._got()
        for i, fam in self.slot_known.items():
            if fam in self.tpl_learned or i >= len(slots) or i >= len(icons) or self.lit_streak[i] < 3:
                continue
            self.tpl_learned.add(fam)
            name, sim = slots[i][0], slots[i][1]
            if self.category(name) == fam and sim >= 0.75:
                continue  # 已經認得很好
            ch = None if fam in got else self._tpl_char(fam)
            if len(localdata.icon_files(bar_sub(ch), f"{fam}_*.png")) >= BAR_MAX_TPL:
                continue  # 樣板夠多了
            if self.on_learn:
                self.on_learn(fam, icons[i], ch)
            what = "剛選的" if fam in got else "開場技能"
            where = f"角色 {ch} 的" if ch else ""
            print(f"[state] 技能欄第 {i + 1} 格是{what} {fam}（升級次數對出來的，原本認成 {name or '?'} {sim:.2f}），"
                  f"存成{where}技能欄樣板")

    # ---------- 選卡 ----------
    def node_of(self, card):
        cid = card.get("id")
        if cid and self.db is not None and cid in self.db.data:
            e = self.db.data[cid]
            # 手動指定的節點（node_overrides.json）照用，不當成分不出系列的同名卡
            return self.settle(treemod.card_node(self.tree, cid, e), "" if cid in treemod.overrides() else e.get("family", ""))
        return None

    def settle(self, nid, family):
        """標題對到的節點 → 這場實際是哪一個：圖示不明（family 以 ? 開頭）的同名卡看這場有哪個系列（TreeState.own_same），
        月光折射之1 選過了就是之2（TreeState.step）"""
        if nid and family.startswith("?"):
            nid = (self.state if self.active else treemod.TreeState(self.tree)).own_same(nid)
        return self.state.step(nid) if nid and self.active else nid

    def on_offer(self, cards):
        """出卡：升級卡 → 那個系列已經有了（跨系列的卡 → 要求的系列也有了）。
        資料庫認得的卡（有 id）才當證據，拿來修正開場技能（_fix_start）；第一次出現的卡是讀字對節點的，可能對錯
        （陰陽之鏡先存卡再出卡，新卡有 id，用 c["new"] 排除）"""
        if not self.active:
            return
        for c in cards:
            nid = c.get("node")
            if nid and not self.tree.nodes[nid].root:
                n = self.tree.nodes[nid]
                for cat in [n.category] + [x for x in n.cross if x in self.tree.categories]:
                    if cat not in self.state.families:
                        self.state.add_family(cat)
                        print(f"[state] 出了 {n.name}（{n.category}）→ 已有 {cat}")
                    if c.get("id") and not c.get("new") and not self.unknown_pick and cat not in self.offer_proof:
                        self.offer_proof.append(cat)
        self._fix_start()

    def own_sub(self):
        """(角色自帶的技能, 其中的副技能)（面板「配裝」頁標的）：看這場帶第幾組配裝；
        不知道第幾組就找技能跟開場一樣的組；都不知道 (None, [])"""
        import brain
        import loadouts
        lo = (self.stage or {}).get("loadout")
        slot = loadouts.slot_of(lo) if lo else None
        r = brain.own_sub(self.cfg, slot=slot) if slot else (None, [])
        return r if r[0] is not None else brain.own_sub(self.cfg, start=self.start or self.known_start)

    def start_guess(self):
        """選卡打分用的開場技能：還在等技能欄認出來時，優先用面板配裝填的開場技能，否則退回這個角色以前的；含出卡證明、還沒確定換掉誰的 start_extra"""
        if self.start:
            return self.start + [c for c in self.start_extra if c not in self.start]
        return self.loadout_start or self.known_start

    def own(self):
        return self.own_sub()[0]

    def snapshot(self):
        st = self.stage or {}
        own, sub = self.own_sub()
        return {"start": self.start, "own": own, "sub": sub, "families": list(self.state.families), "taken": dict(self.state.taken),
                "picks": len(self.picks), "partial": self.partial,
                "stage": {k: st.get(k) for k in STAGE_KEYS + tuple(k for k in MIRROR_KEYS if k in st)} if st else None,
                # 戰鬥進度（訓練資料）：開場後幾秒、最近一次戰鬥畫面的波數/經過時間/防壁
                "t": round(time.time() - self.t0, 1) if self.active else None,
                "live": dict(self.live) if self.live else None}

    # ---------- 關卡資訊（大廳、「?」畫面）----------
    def set_lobby(self, info):
        ns = self.next_stage
        if ns.get("stage") not in (None, info.get("stage")) or ns.get("mode"):
            # 換了關卡：之前「?」讀的妖魔不算；按了陰陽之鏡入場卻沒開始（循環時兩種輪流進入）：別把任務標成鏡
            ns = {}
        ns.update({k: v for k, v in info.items() if k != "char_new"})
        ns["t"] = time.time()
        self.next_stage = ns

    def set_info(self, info):
        ns = self.next_stage
        if ns.get("stage") not in (None, info.get("stage")):
            ns = {}
        ns.update(info)
        if info.get("stage") is not None and info.get("monsters"):
            self.info_cache[info["stage"]] = {k: info[k] for k in ("monsters", "mult_raw") if k in info}
        ns["t"] = time.time()
        self.next_stage = ns

    def on_pick(self, cards, i, by, how, before=None, scores=None):
        """i = 選了第幾張（None = 不知道選哪張）；before = 選之前的狀態（手動選時在出卡當下記的）；
        scores = 選卡打分（brain）每張的總分，照 cards 的順序：之後訓練時知道當時的選法有多確定"""
        if i is not None and self._is_ult(cards[i]):
            self.ult_pick_t = time.time()
            if self.active and self.outcome is None and not self.has_ult:
                self.has_ult = True
                print(f"[ult ] 這場選到角色大招卡「{cards[i].get('_title') or cards[i].get('name')}」，之後可以自動施放")
        if not self.active:
            return
        snap = before or self.snapshot()
        opts = [{"id": c.get("id", ""), "family": c.get("name", ""), "node": c.get("node"),
                 **({"ult": True} if c.get("ult") else {})} for c in cards]
        if scores and len(scores) == len(opts):
            for o, sc in zip(opts, scores):
                o["score"] = round(float(sc), 3)
        _append(DECISIONS, {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "run": self.run_id, "mode": self.mode(), "state": snap,
                            "options": opts, "chosen": i, "by": by, "how": how})
        if i is None:  # 不知道選了哪張：升級次數變了也分不出是哪張卡
            self.num_pending = None
            self.num_hist.clear()
            return
        c = cards[i]
        nid = c.get("node")
        root = bool(nid and self.tree.nodes[nid].root)
        if self.start is None and not self.picks:
            self.pick_frame = self.bar_frames  # 開場技能還沒定：選完卡回到戰鬥後再看幾張技能欄（_resolve_start）
            if self.bar_frames < START_FRAMES:
                print(f"[run ] 第一次選卡時技能欄才看了 {self.bar_frames} 張，選完再看 {START_FRAMES} 張才定開場技能")
        self._num_pick(nid, root)
        if nid:
            self.state.take(nid)
        self.picks.append({"id": c.get("id", ""), "node": nid, "root": root, "by": by})

    @staticmethod
    def _is_ult(card):
        """角色大招卡：技能樹對不到且名稱在大招清單，或卡面已判定為大招卡（card["ult"]）"""
        import brain
        return bool(card.get("ult") or (not card.get("node") and card.get("name") in brain.ULT_FAMILIES))
