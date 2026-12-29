"""
依局面選卡：照你在模擬選卡（picker.py／sim.py）的回答，選你會選的那張

一張卡的分數 = Σ 特徵 × 權重（線性，看得懂為什麼選）：
  pref        這張卡本身。技能樹的每張卡一格（「獲得X」也是一張），角色大招一格
  new_family  這張是「獲得X」（開新系列）
  crowd       開新系列時，技能欄已經快滿（已有系列數 / 上限）
  depth       這個系列這場已經點了幾張（聚焦）
  big         這張是合成／進化卡（例如「陽電磁砲」= 太陽光線進化），這場還沒選過
  synergy     跨系列加成（需要另一個系列才會出的卡）
  boss_immune 這關的 Boss 免疫／吸收這張的屬性或技能，或 Boss 會飛、這張是土遁（打不到）。
              取最糟的那隻 Boss：吸收 = 1.5（打了反而幫 Boss 回血，這技能完全沒用）；
              免疫 = 0.25（使用者 2026-12-04：飾品的效果 75% 機率無視免疫，還打得到）；會飛打不到土遁 = 1
  boss_weak   Boss 弱點 − 耐性（%/100），看這張的屬性、技能名、投射體
  boss_status 這張附帶的效果（冰凍、麻痺、燃燒…）Boss 免疫，或這張是穿透升級但 Boss 會投射體遮斷
  Boss 特性是關卡「?」裡點 Boss 頭像讀的（stageinfo.parse_traits），存在 state.stage.monsters[].traits
除了 pref，其他都是看局面的，權重固定用 DEFAULT_W（照規則手寫的）、不從回答學：真實回答猜得一樣準，
而且模擬選卡可以只問「想要哪張卡」，不用先看 Boss。

學習：學到的選法 = logs/sim.jsonl 每一題照順序學過一遍的結果，不另外存檔。每答一題當場學會（不到 1 毫秒），
主迴圈和模擬選卡各自讀同一個紀錄檔，所以執行中的主迴圈下一次選卡就用新的。
  - 每個角色分開學，一人一份看法（Belief）。沒回答過的角色先借「全部回答一起學」的當起點，答幾題後就是自己的。
  - 每一格權重都記「平均」和「有多不確定」：不確定的格子一題就動很多，答過很多次的才穩。
    同系列的升級卡起點就設成會一起動（FAM_VAR），所以沒出過的卡也猜得到。
  - 換選法：每答一題，對每一格的把握都鬆掉一點點（FORGET），所以永遠學得動，不用判斷你換了沒。
做過哪些比較、為什麼是這些特徵，見 docs/dev/brain.md。
"""
import json
import time
from pathlib import Path

import numpy as np

import localdata
import tree as treemod

ROOT = Path(__file__).resolve().parent
ANSWERS = ROOT / "logs" / "sim.jsonl"  # 模擬選卡的回答（sim.py 寫的），一行一題

# 局面特徵：(名稱, 日誌上的說法, 權重)
STATE = [
    ("new_family", "開新系列", -0.2), ("crowd", "技能欄快滿", -0.8), ("depth", "聚焦同系列", 0.3),
    ("big", "合成/進化", 1.5), ("synergy", "跨系列加成", 0.3),
    ("boss_immune", "Boss吸收/免疫", -2.5), ("boss_weak", "Boss弱點", 0.4), ("boss_status", "Boss不受這效果影響", -0.4),
]
NAMES = [k for k, _, _ in STATE]
DEFAULT_W = {k: w for k, _, w in STATE}
LABEL = {k: t for k, t, _ in STATE} | {"pref": "你的偏好", "ult": "角色大招", "skip": "不選這種卡"}
ULT, ULT_W = "ULT", 1.5  # 角色大招那一格、還沒回答過時的權重（選了大招卡才能施放）
# 起點有多不確定（變異數）：角色大招；同系列的卡一起動的部分（「獲得X」和 X 的升級卡只連動一半）；每張卡自己的部分。
# 局面特徵是 0：完全確定，所以怎麼學都不會動
ULT_VAR, FAM_VAR, FAM_HALF, CARD_VAR = 2.25, 2.0, 1.0, 1.0
REGRET = 0.85   # 差這麼多分 = 明顯不想要：同一題他有七成以上會選別張
FORGET = 0.005  # 每答一題，學到的把握鬆掉多少（200 題都沒再問到的，只剩約三分之一）


class _UltFamilies:
    """角色大招卡的系列 = skills/_ult/（和本機的 local/skills/_ult/）裡的圖示檔名（天照.png、封閉花園_2.png → 天照、封閉花園），資料夾就是清單。
    主迴圈遇到沒見過的大招卡（cards.is_ult_card：卡面亮粉紫）會用標題當名稱把圖示存進去，不用手動加。
    資料夾改了（別的程序存了新的）就重讀，所以模擬選卡、主迴圈都看得到。
    另外的「角色大招」是模擬選卡不知道是哪個角色時的泛稱"""
    SUB = "_ult"
    GENERIC = "角色大招"

    CHECK_EVERY = 1.0  # 秒；資料夾 mtime 最多這麼久看一次（每次都 stat 的話一次畫面上萬次，模擬選卡會卡）

    def __init__(self):
        self._mtime, self._names, self._checked = None, {self.GENERIC}, 0.0

    def _load(self):
        now = time.monotonic()
        if now - self._checked < self.CHECK_EVERY:
            return self._names
        self._checked = now
        m = localdata.icons_mtime(self.SUB)
        if m != self._mtime:
            try:
                self._names = {self.GENERIC} | {f.stem.split("_")[0] for f in localdata.icon_files(self.SUB)}
                self._mtime = m
            except OSError:
                pass
        return self._names

    def reset(self):
        """這個程序剛存了新的大招圖示：下次查就重看資料夾，不等 CHECK_EVERY"""
        self._checked = 0.0

    def __contains__(self, name):
        return name in self._load()

    def __iter__(self):
        return iter(sorted(self._load()))


ULT_FAMILIES = _UltFamilies()
# 不選的卡（技能樹外、主迴圈用標題當名稱的）。三張裡還有別張就不選它，三張都是才照分數選。
# 使用者 2026-12-08：「緊急屏障修復」是屏障被打壞後才出現的卡，只有快沒血、之後可能來不及回血的複雜情況才該選，先一律不選
SKIP_CARDS = {"緊急屏障修復"}
SKIP_PENALTY = -10.0
ABSORB, IMMUNE = 1.5, 0.25  # boss_block 的值
# 投射體忍術（攻略 wiki「妖魔図鑑」：クナイ、火球、氷槍、木輪、螺旋、霊魂矢）；投射體遮斷會讓它們的穿透失效
PROJECTILE = {"苦無", "火球", "冰矛", "木頭", "龍捲風", "靈魂矢"}
# 卡片說明文字裡的效果 → 統一名稱（跟 stageinfo.STATUS_WORDS 同一套）
STATUS_WORDS = {"燃燒": "燃燒", "點燃": "燃燒", "點火": "燃燒", "冰凍": "冰凍", "凍結": "冰凍", "冰結": "冰凍",
                "凍傷": "凍傷", "麻痺": "麻痺", "暈眩": "暈眩", "昏迷": "暈眩", "擊退": "擊退",
                "烙印": "烙印", "束縛": "束縛", "中毒": "中毒"}


def bosses(stage):
    """這關讀過特性的 Boss（沒讀過的不算）"""
    return [m["traits"] for m in (stage or {}).get("monsters") or [] if m.get("boss") and m.get("traits")]


def boss_features(cat, node, stage):
    """回傳 (boss_immune, boss_weak, boss_status)：免疫取最糟的那隻 Boss，其他取平均"""
    bs = bosses(stage)
    if not bs or not cat:
        return 0.0, 0.0, 0.0
    el = treemod.ELEMENT.get(cat)
    sts = {v for k, v in STATUS_WORDS.items() if node is not None and not node.root and k in node.desc}
    pierce = node is not None and not node.root and cat in PROJECTILE and ("穿透" in node.desc or "貫穿" in node.desc)
    imm = weak = bad = 0.0
    for t in bs:
        imm = max(imm, boss_block(t, el, cat))
        keys = [el, cat, "全部"] + (["投射體"] if cat in PROJECTILE else [])
        weak += (sum(t.get("weak", {}).get(k, 0) for k in keys) - sum(t.get("resist", {}).get(k, 0) for k in keys)) / 100
        bad += float(bool(sts and (t.get("all_status") or sts & set(t.get("immune_status", []))))
                     or (pierce and t.get("projectile_block")))
    n = len(bs)
    return imm, max(-1.0, min(2.0, weak / n)), bad / n


def boss_block(t, el, cat):
    """這隻 Boss 對這個屬性/技能：吸收 1.5（完全沒用）、會飛打不到土遁 1、免疫 0.25（飾品 75% 無視免疫）、正常 0"""
    if el in t.get("absorb_el", []) or cat in t.get("absorb_skill", []):
        return ABSORB
    if t.get("flying") and el == "土":
        return 1.0
    return IMMUNE if el in t.get("immune_el", []) or cat in t.get("immune_skill", []) else 0.0


is_big = treemod.is_big  # 合成／進化類的大卡


def own_sub(cfg, slot=None, start=None):
    """(角色自帶的技能, 其中的副技能)：面板「配裝」頁標的 loadout_own / loadout_sub = {"第幾組": [技能]}；
    不知道回傳 (None, [])。知道第幾組就看那組；不知道就找技能跟這場開場技能一樣的組（每組標的都一樣才算）"""
    cfg = cfg or {}
    own, sub = cfg.get("loadout_own") or {}, cfg.get("loadout_sub") or {}
    fix = lambda xs: [treemod.ALIAS.get(c, c) for c in xs or []]

    def at(k):
        o = fix(own[k])
        return o, [c for c in fix(sub.get(k)) if c in o]
    if slot is not None:
        return at(str(slot)) if str(slot) in own else (None, [])
    if not start:
        return None, []
    want = set(fix(start))
    got = {tuple(tuple(sorted(x)) for x in at(k)) for k, sk in (cfg.get("loadout_skills") or {}).items()
           if k in own and set(fix(sk)) == want}
    if len(got) != 1:
        return None, []
    o, s = got.pop()
    return list(o), list(s)


def state_from_snapshot(tree, snap, levels=None):
    """紀錄檔裡的局面 → TreeState"""
    s = treemod.TreeState(tree, levels)
    for c in snap.get("families", []):
        s.add_family(c)
    for nid, lv in (snap.get("taken") or {}).items():
        n = tree.nodes.get(nid)
        if n is None:
            continue
        s.taken[nid] = lv
        if not n.root:
            s.blocked |= set(s.active_conflicts(nid))
    return s


# ---------- 回答紀錄 ----------
def chosen_of(row, key="chosen"):
    """選了第幾張（list）：3 選 1 記一個數字、4 選 2 記兩個；沒記到是空的"""
    v = row.get(key)
    return [v] if isinstance(v, int) else list(v or [])


def brief(row):
    """這題的摘要（統計和「哪些題答過了」用）：哪一場、哪一題、預測對了幾成、隨機猜會對幾成。沒選卡的不算回答，是空的"""
    c, n = chosen_of(row), len(row.get("options") or [])
    if not (c and n >= 2):
        return {}
    st = row.get("state") or {}
    return {"run": row.get("run"), "qid": row.get("qid"), "hit": hit_rate(row), "random": len(c) / n,
            "char": (st.get("stage") or {}).get("char"), "start": st.get("start"), "own": st.get("own")}


def hit_rate(row):
    """回答前的預測對了幾成（4 選 2 只對一張 = 0.5）；沒有預測回傳 None"""
    p, c = chosen_of(row, "pred"), chosen_of(row)
    return len(set(p) & set(c)) / len(c) if p and c else None


# ---------- 學習 ----------
def softmax(u):
    e = np.exp(u - u.max())
    return e / e.sum()


class Belief:
    """對一組權重的看法：平均 m、有多不確定 S（高斯）、學過幾題 n。學一題會回傳新的，自己不變（收回上一題時直接用回舊的）。
    S 每份約 270 KB，用 float32 存、算：準確率跟 float64 一樣，快一倍、主迴圈少佔一半記憶體"""
    __slots__ = ("m", "S", "n")

    def __init__(self, m, S, n=0):
        self.m, self.S, self.n = m, S, n

    def learn(self, X, picked, S0, f_s0=None):
        """學一題（S0 = 完全沒把握時的 S）。選的每一張各跟沒選的那些比一次（條件 logit，拉普拉斯近似），
        4 選 2 = 兩題 3 選 1。只解「選項數 × 選項數」的小方程式，跟技能樹有幾張卡無關"""
        S = self.S * np.float32(1.0 - FORGET)
        S += np.float32(FORGET) * S0 if f_s0 is None else f_s0
        Xf = np.asarray(X, dtype=np.float32)
        G = S @ Xf.T
        C, u0, k = np.float64(Xf @ G), X @ self.m, len(X)
        sets = np.ones((len(picked), k))  # 每一次比較有哪幾張：這張選的 + 沒選的
        sets[:, picked] = np.eye(len(picked))
        hit = np.zeros(k)
        hit[picked] = 1
        a, eye = np.zeros(k), np.eye(k)
        for _ in range(25):  # 牛頓法，多半 4 次就收斂
            u = u0 + C @ a
            P = np.exp(u - u.max()) * sets
            P /= P.sum(1, keepdims=True)
            H = np.diag(P.sum(0)) - P.T @ P
            step = np.linalg.solve(eye + H @ C, hit - P.sum(0) - a)
            a = a + step
            if np.abs(step).max() < 1e-6:
                break
        M = np.float32(np.linalg.solve(eye + H @ C, H))
        S -= (G @ M) @ G.T
        return Belief(self.m + G @ a, S, self.n + 1)


class Brain:
    def __init__(self, tree, cfg):
        self.tree = tree
        ids = list(tree.nodes)
        nf = len(STATE)
        self.slot = {n: nf + i for i, n in enumerate(ids + [ULT])}  # 每張卡在權重裡的第幾格
        self.ups = {}  # 系列 → 升級卡的格子（技能樹對不到的卡用平均）
        for n in ids:
            if not tree.nodes[n].root:
                self.ups.setdefault(tree.nodes[n].category, []).append(self.slot[n])
        d = nf + len(ids) + 1
        self.m0 = np.zeros(d)
        self.m0[:nf], self.m0[-1] = [w for _, _, w in STATE], ULT_W
        cat = np.array([tree.nodes[n].category for n in ids])
        root = np.array([tree.nodes[n].root for n in ids])
        self.S0 = np.diag([0.0] * nf + [CARD_VAR] * len(ids) + [ULT_VAR])
        self.S0[nf:-1, nf:-1] += (cat[:, None] == cat) * np.where(root[:, None] == root, FAM_VAR, FAM_HALF)
        self.S0 = np.float32(self.S0)
        self._f_s0 = np.float32(FORGET) * self.S0
        self._forget()
        self._stat = self._marks = 0
        self.refresh(cfg)

    # ---------- 跟上回答紀錄 ----------
    def _forget(self):
        self.people = {}  # 誰（大廳頭像編號；不知道編號就用角色自帶的技能）→ 他的看法
        self.kits = {}    # 角色自帶的技能 → 誰
        self.everyone = Belief(self.m0, self.S0)  # 全部角色的回答一起學，只拿來當新角色的起點
        self.rows, self.run = [], None  # 讀過的每一行 (hash, brief 摘要)、最後學的是哪一場
        self.back = 0, self.people, self.kits, self.everyone  # 那場從第幾行開始、開始之前的樣子

    def refresh(self, cfg):
        """設定、回答有變就跟上：新的回答接著學；有回答被收回（重選上一題）就退回這場開始之前，把這場再學一次"""
        self.cfg = cfg
        marks = repr([cfg.get(k) for k in ("loadout_skills", "loadout_own", "loadout_sub")])
        try:
            st = ANSWERS.stat()
            stat = (st.st_mtime_ns, st.st_size)
            if (stat, marks) == (self._stat, self._marks):
                return
            lines = ANSWERS.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            stat, lines = None, []
        except OSError:  # 模擬選卡正好在換這個檔：先用學過的，下次再看
            return
        if marks != self._marks:  # 面板改了角色自帶的標記：沒記角色編號的回答要重新認是誰的
            self._forget()
        self._stat, self._marks = stat, marks
        n = next((i for i, (x, (h, _)) in enumerate(zip(lines, self.rows)) if hash(x) != h), min(len(lines), len(self.rows)))
        if n < len(self.rows):
            if n < self.back[0]:  # 改到更早的（合併卡片會改以前的紀錄）：全部重學
                self._forget()
            n, self.people, self.kits, self.everyone = self.back
            del self.rows[n:]
        for i in range(n, len(lines)):
            note = {}
            try:
                r = json.loads(lines[i])
                note = brief(r)
                if r.get("run") != self.run:
                    self.run, self.back = r.get("run"), (i, self.people, self.kits, self.everyone)
                who = self._learn(r)
                if note and who is not None:
                    note["who"] = who
            except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
                print(f"[warn] 模擬選卡第 {i + 1} 筆回答讀不懂，跳過：{e!r}")
            self.rows.append((hash(lines[i]), note))

    def _learn(self, r):
        picked, opts = chosen_of(r), r.get("options") or []
        # 技能樹上找不到的卡（網站改版）：沒選的就不比，選的那張不見了整題不學
        ok = [j for j, o in enumerate(opts) if o.get("node") in self.tree.nodes or self.is_ult(o)]
        if not picked or not set(picked) <= set(ok) or len(ok) <= len(picked):
            return
        st = r["state"]
        stage, start = st.get("stage") or {}, st.get("start")
        own = own_sub(self.cfg, start=start)[0]  # 用現在標的（技能一樣的那組）：回答之後才標、或改過標記，都還認得出是誰的
        if own is None:
            own = st.get("own")
        X = self.matrix([opts[j] for j in ok], state_from_snapshot(self.tree, st, r.get("levels") or self.cfg.get("skill_levels")), stage, start)
        picked = [ok.index(j) for j in picked]
        old, kit = self._who(stage.get("char"), own, start)
        key = stage.get("char") or old or kit
        new, everyone = (b.learn(X, picked, self.S0, self._f_s0) for b in (self.person(stage, own, start), self.everyone))
        self.people = {**{k: b for k, b in self.people.items() if k != old}, key: new}  # 知道編號了就改用編號記
        self.kits, self.everyone = {**self.kits, kit: key}, everyone
        return key

    def _who(self, char, own, start):
        """(誰, 角色自帶的技能)：先看大廳頭像編號；不知道編號、或這個編號還沒回答過，就找角色自帶技能一樣的
        （以前的回答沒記編號；已經知道是另一個編號的就不是同一個角色）。沒回答過是 None"""
        kit = frozenset(start or () if own is None else own)
        if char in self.people:
            return char, kit
        key = self.kits.get(kit) if kit else None
        return (None if char and isinstance(key, str) else key), kit

    def person(self, stage=None, own=None, start=None):
        """現在這個角色的選法；還沒回答過就是全部回答一起學的"""
        key = self._who((stage or {}).get("char"), own, start)[0]
        return self.people.get(key) or Belief(self.everyone.m, self.S0)

    # ---------- 特徵 ----------
    @staticmethod
    def is_ult(card):
        return bool(card.get("ult") or (not card.get("node") and (card.get("name") or card.get("family")) in ULT_FAMILIES))

    def matrix(self, cards, s, stage=None, start=None):
        """每張卡一列特徵。cards：{"node": 節點, "name" 或 "family": 系列, "ult"}；s：這場的 TreeState；
        start：開場技能（陰陽之鏡前幾題技能欄還沒認出來，s 裡沒有，用這個角色平常帶的補才知道剩幾格）"""
        X = np.zeros((len(cards), len(self.m0)))
        cap = max(1, int(self.cfg.get("max_trees", 5)))
        used = len({*s.families, *(start or ())})
        for x, c in zip(X, cards):
            if self.is_ult(c):
                x[self.slot[ULT]] = 1.0
                continue
            n = self.tree.nodes.get(c.get("node") or "")
            cat = n.category if n else self.tree.category_of(c.get("name") or c.get("family") or "")
            f = dict(zip(("boss_immune", "boss_weak", "boss_status"), boss_features(cat, n, stage)))
            if n is None:  # 技能樹上沒有：用這個系列（不知道系列就全部）升級卡的平均
                ups = self.ups.get(cat) or sum(self.ups.values(), [])
                x[ups] = 1 / len(ups)
            else:
                x[self.slot[n.id]] = 1.0
                if n.root:
                    f["new_family"] = 1.0
                    f["crowd"] = 1.5 if used >= cap else used / cap
                else:
                    f["depth"] = min(1.0, sum(1 for k, v in s.taken.items() if v and not self.tree.nodes[k].root
                                              and self.tree.nodes[k].category == cat) / 6)
                    f["big"] = float(is_big(n) and not s.done(n.id))
                    f["synergy"] = float(bool(n.cross))
            for k, v in f.items():
                x[NAMES.index(k)] = v
        return X

    # ---------- 選卡 ----------
    def choose(self, cards, s, start=None, stage=None, own=None):
        """回傳 (第幾張, [(總分, [(特徵, 貢獻), ...]), ...])"""
        w = self.person(stage, own, start).m
        nf, out = len(STATE), []
        for c, x in zip(cards, self.matrix(cards, s, stage, start)):
            parts = [("ult" if self.is_ult(c) else "pref", float(x[nf:] @ w[nf:]))]
            parts += [(k, float(v)) for k, v in zip(NAMES, x[:nf] * w[:nf])]
            if c.get("name") in SKIP_CARDS:
                parts.append(("skip", SKIP_PENALTY))
            parts = sorted((p for p in parts if abs(p[1]) > 1e-6), key=lambda kv: (kv[0] != "skip", -abs(kv[1])))
            out.append((sum(v for _, v in parts), parts))
        return max(range(len(cards)), key=lambda j: out[j][0]), out

    def choose_many(self, cards, s, n, start=None, stage=None, own=None):
        """一次要選 n 張（4 選 2）：分數最高的 n 張，分數高的在前。回傳 ([第幾張, ...], 同 choose 的 out)"""
        out = self.choose(cards, s, start, stage, own)[1]
        return sorted(range(len(cards)), key=lambda j: -out[j][0])[:n], out

    def likes(self, person):
        """[(系列, 分數)]，最想要的在前：這個角色對每個系列升級卡的平均分數，跟全部系列的平均比"""
        w = person.m
        v = {c: float(w[ix].mean()) for c, ix in self.ups.items()}
        mid = sum(v.values()) / len(v)
        return sorted(((c, x - mid) for c, x in v.items()), key=lambda kv: -kv[1])

    def weights(self, person):
        """局面特徵的權重 {名稱: 權重}（跟 DEFAULT_W 比就知道更在意什麼）"""
        return dict(zip(NAMES, map(float, person.m)))

    def learn_one(self, belief, X, picked):
        """讓單一 Belief 學一題（封裝 _f_s0，不暴露私有屬性給外部）"""
        return belief.learn(X, picked, self.S0, self._f_s0)

    def char_stats(self, stage=None, own=None, start=None, recent=50):
        """這個角色（或全部）的回答題數與最近預測準確率"""
        filtering = stage is not None or own is not None or start is not None
        who = self._who((stage or {}).get("char"), own, start)[0] if filtering else None
        if filtering and who is None:
            return {"n": 0, "recent_n": 0, "hit_recent": None, "random": None}
        def match(r):
            w = r.get("who")
            return who is None or w == who or self.kits.get(w) == who
        rows = [r for _, r in self.rows if r and match(r)]
        graded = [r for r in rows if r.get("hit") is not None][-recent:]
        mean = lambda k: round(sum(r[k] for r in graded) / len(graded), 3) if graded else None
        return {"n": len(rows), "recent_n": len(graded), "hit_recent": mean("hit"), "random": mean("random")}

    # ---------- 出題 ----------
    def best_question(self, offers, goals, person):
        """這幾組卡問哪一組最有用：答了之後，實戰的選擇（goals：實戰出過的一批卡，見 goal_rows）會變得最確定的那組"""
        S = person.S
        GS, best = np.asarray(goals, dtype=np.float32) @ S, (-1.0, 0)
        for i, X in enumerate(offers):
            Xf = np.asarray(X, dtype=np.float32)
            p = softmax(X @ person.m)
            H = np.diag(p) - np.outer(p, p)
            D = GS @ Xf.T
            SX = Xf @ (S @ Xf.T)
            v = float(np.sum((D @ np.float32(np.linalg.solve(np.eye(len(X)) + H @ SX, H))) * D))
            best = max(best, (v, -i))
        return -best[1]

    def unwanted(self, person, exam, draws):
        """自動選技能有幾成會選到「他明顯不想要的」。真正的喜好不知道，就照這份看法抽很多個「可能的他」來估：
        選的那幾張跟他最想要的那幾張，平均差超過 REGRET 分才算。exam：[(選幾張, 每張卡一列特徵)]；
        draws：抽籤用的常態亂數（每次用同一份，數字才不會自己跳動）"""
        if not exam:
            return 0.0
        nf = len(STATE)
        L = np.float32(np.linalg.cholesky(np.float64(person.S[nf:, nf:]) + 1e-6 * np.eye(len(person.m) - nf)) @ draws)
        # 一次計算全部考題的抽樣分數，避免 300 次小矩陣呼叫
        X_all = np.vstack([X for _, X in exam])
        u_all = X_all @ person.m
        U_all = u_all[:, None] + np.asarray(X_all[:, nf:], dtype=np.float32) @ L
        bad, off = 0.0, 0
        for need, X in exam:
            k = len(X)
            u, U = u_all[off:off + k], U_all[off:off + k]
            off += k
            mine, best = U[np.argsort(-u)[:need]].sum(0), np.sort(U, 0)[-need:].sum(0)
            bad += float(((best - mine) / need > REGRET).mean())
        return bad / len(exam)

    def goal_rows(self, rows):
        """[(cards, TreeState, stage, start)] → 每張卡跟同一組平均的差，疊成一個矩陣"""
        out = [self.matrix(*r) for r in rows]
        return np.vstack([X - X.mean(0) for X in out]) if out else None


def card_label(tree, card):
    """日誌上的卡名：技能樹的卡名（同系列不同卡分數不一樣），對不到就用系列名"""
    n = tree.nodes.get(card.get("node") or "")
    if n is None:
        return card.get("name") or "?"
    return f"獲得{n.category}" if n.root else n.name


def explain(out, labels=None):
    """每張卡「卡名 總分(前兩個理由)」；面板日誌照這個格式顯示三張的分數"""
    parts = []
    for j, (tot, contrib) in enumerate(out):
        top = "、".join(f"{LABEL[k]}{v:+.2f}" for k, v in contrib[:2])
        name = (labels[j].replace(" ", "") + " ") if labels else ""
        parts.append(f"{name}{tot:+.2f}({top})" if top else f"{name}{tot:+.2f}")
    return ", ".join(parts)
