"""
依局面選卡：分數 = Σ 權重 × 特徵（線性、看得懂為什麼選）

特徵都從技能樹（tree.py）和這場狀態（runstate.py）算：
  pref        你對這張卡的偏好（模擬選卡學出來的：系列偏好 + 這張卡自己的偏好；沒學過 = 0）
  new_family  這張是「獲得X」（開新系列）
  crowd       開新系列時，技能樹已經快滿（已有系列數 / 上限）
  depth       這個系列這場已經點了幾張（聚焦）
  start       角色自帶的技能（面板「配裝」頁標的；角色技能通常有專屬強化）。使用者 2026-12-04：角色自帶跟
              飾品給的、上場才學的要差很多，所以預設 1.5、學出來也至少比 stone 多 START_GAP
  start_sub   角色自帶的「副技能」（面板「配裝」頁標成副的：使用者 2026-12-05：角色自帶兩個技能時，常常只有一個有
              專屬強化，另一個比較弱）。學出來也要 stone ≤ start_sub ≤ start − SUB_GAP；沒標副技能的組全部算 start
  stone       飾品給的開場技能（這組配裝帶的、但不是角色自帶的）
              不知道哪些是角色自帶的（配裝頁沒標）時，開場技能全部算 start（以前的做法）
  big         這張本身就是合成／進化卡（例如「陽電磁砲」= 太陽光線進化），這場還沒選過
  unlock      選了之後會解鎖的後續卡片價值（往下看 2 層）
  big_unlock  會解鎖合成／進化類的大卡
  merge       是某張合成／進化卡的前置，而且其他前置差不多齊了（差這張就成 = 1）
  conflict    會封鎖掉的卡片價值（衝突）
  synergy     跨系列加成（需要另一個系列才會出的卡）
  repeat      這張這場已經選過（技能卡會重複出現；再選一次不會開通新的路徑）
  ult         角色大招卡（卡面是角色頭像，例如 天照、封閉花園；選了強化設定頁「自動施放角色大招」施放的那招）
  unknown     技能樹上找不到這張（屏障修復、網站沒收的卡等）
  boss_immune 這關的 Boss 免疫／吸收這張的屬性或技能，或 Boss 會飛、這張是土遁（打不到）。
              取最糟的那隻 Boss：吸收 = 1.5（打了反而幫 Boss 回血，這技能完全沒用）；
              免疫 = 0.25（使用者 2026-12-04：飾品的效果 75% 機率無視免疫，還打得到）；會飛打不到土遁 = 1。2026-12-04 第 156 關兩隻 Boss 一隻吸收太陽光線，
              以前取平均只扣 0.6，被聚焦/解鎖加分蓋過，整場一直升級太陽光線輸掉
  boss_weak   Boss 弱點 − 耐性（%/100），看這張的屬性、技能名、投射體
  boss_status 這張附帶的效果（冰凍、麻痺、燃燒…）Boss 免疫，或這張是穿透升級但 Boss 會投射體遮斷
  Boss 特性是關卡「?」裡點 Boss 頭像讀的（stageinfo.parse_traits），存在 state.stage.monsters[].traits

角色（大廳主角頭像編號 pXXXX）在 stage["char"]：實戰是大廳讀的；模擬選卡用這組配裝打過的場次的主角（loadouts.char_of）。
偏好有三層，加起來：所有角色共用的（fam/node）、這個技能是不是角色自帶的那套（fam_own/node_own）、
這個角色自己的（char[角色] 的 fam/node/ult）。使用者 2026-12-05：角色自帶兩個技能時，可能只有一個有專屬強化，
以前 start 權重把兩個一起拉高，只能靠共用的 fam_own 拉開（同樣自帶這個技能的角色都會受影響）。

預設權重是照規則手寫的（聚焦、技能樹快滿別亂開新的、補完合成）；
模擬選卡（picker.py / sim.py）收集你在模擬戰鬥裡的選擇，train() 用條件 logit 同時學
「特徵權重」（brain_weights）和「每個系列、每張卡的偏好」（brain_taste = pref），存到 config.json。
"""
import json
import random
import time
from pathlib import Path

import numpy as np

import localdata
import tree as treemod

ROOT = Path(__file__).resolve().parent

FEATURES = [
    ("pref", "你的偏好"), ("new_family", "開新系列"), ("crowd", "技能欄快滿"), ("depth", "聚焦同系列"),
    ("start", "角色自帶技能"), ("start_sub", "角色副技能"), ("stone", "飾品技能"), ("big", "合成/進化"), ("unlock", "解鎖後續"), ("big_unlock", "解鎖合成/進化"), ("merge", "接近合成"),
    ("conflict", "封鎖其他卡"), ("synergy", "跨系列加成"), ("repeat", "再升級"), ("ult", "角色大招"), ("unknown", "技能樹沒有"),
    ("boss_immune", "Boss吸收/免疫"), ("boss_weak", "Boss弱點"), ("boss_status", "Boss不受這效果影響"),
]
NAMES = [k for k, _ in FEATURES]
LABEL = dict(FEATURES)
DEFAULT_W = {"pref": 1.0, "new_family": -0.2, "crowd": -0.8, "depth": 0.3, "start": 1.5, "start_sub": 0.7, "stone": 0.2, "big": 1.5, "unlock": 0.25,
             "big_unlock": 0.5, "merge": 0.8, "conflict": -0.4, "synergy": 0.3, "repeat": 0.0, "ult": 1.5, "unknown": 0.0,
             "boss_immune": -2.5, "boss_weak": 0.4, "boss_status": -0.4}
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
LABEL["skip"] = "不選這種卡"  # 只加在選卡的分數上，不是特徵（不學權重）
ABSORB, IMMUNE = 1.5, 0.25  # boss_block 的值
START_GAP = 1.0  # 角色自帶技能的權重至少比飾品給的多這麼多（學出來的也一樣）
SUB_GAP = 0.5    # 角色副技能至少比主技能少這麼多、但不低於飾品給的


def clamp_start(w):
    """角色主技能 ≥ 飾品 + START_GAP；飾品 ≤ 副技能 ≤ 主技能 − SUB_GAP（w 是 dict 或照 FIT 排的陣列都行）"""
    k = (lambda n: n) if isinstance(w, dict) else FIT.index
    st, sub, stone = k("start"), k("start_sub"), k("stone")
    w[st] = max(w[st], w[stone] + START_GAP)
    w[sub] = min(max(w[sub], w[stone]), w[st] - SUB_GAP)
    return w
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


def own_skills(cfg, slot=None, start=None):
    """角色自帶的技能；不知道回傳 None（見 own_sub）"""
    return own_sub(cfg, slot, start)[0]


def owned_set(start, own):
    """角色自帶的系列：own 是 None（不知道哪些是角色的）就開場技能全算角色自帶"""
    return set(start or []) if own is None else set(own)


def opening(cat, start, own, sub=()):
    """(角色主技能, 角色副技能, 飾品給的)：own 是 None（不知道哪些是角色的）就開場技能全算角色主技能；
    沒標副技能的角色自帶技能都算主技能"""
    if own is None:
        return float(bool(start and cat in start)), 0.0, 0.0
    if cat in own:
        return (0.0, 1.0, 0.0) if cat in (sub or ()) else (1.0, 0.0, 0.0)
    return 0.0, 0.0, float(bool(start and cat in start))


def state_from_snapshot(tree, snap, levels=None):
    s = treemod.TreeState(tree, levels)
    for c in snap.get("families", []):
        s.add_family(c)
    for nid, lv in (snap.get("taken") or {}).items():
        n = tree.nodes.get(nid)
        if n is None:
            continue
        s.taken[nid] = lv
        if not n.root:
            s.blocked |= set(n.conflicts)
    return s


class Brain:
    def __init__(self, tree, cfg, db):
        self.tree, self.db = tree, db
        self._key = None
        self.refresh(cfg)

    # ---------- 偏好（模擬選卡學出來的） ----------
    def refresh(self, cfg, force=False):
        self.cfg = cfg
        taste = cfg.get("brain_taste") or {}
        # 偏好分兩套：這個技能「是角色自帶」時（fam_own/node_own）和「不是」時（飾品給的、上場才學的：fam/node）。
        # 2026-12-04 以前只有一套：模擬選卡用閃電雲角色（閃電雲自帶）練的「很愛升閃電雲」，
        # 換成太陽光線角色時閃電雲照樣加分（閃電雲擴張 +1.24）
        self.cat_pref = dict(taste.get("fam") or {})
        self.node_bias = dict(taste.get("node") or {})
        self.cat_own = dict(taste.get("fam_own") or {})
        self.node_own = dict(taste.get("node_own") or {})
        self.char_taste = dict(taste.get("char") or {})  # 角色 → {"fam", "node", "ult"}：這個角色自己的偏好

    def _char(self, char):
        return self.char_taste.get(char) or {} if char else {}

    def value(self, nid, owned=(), char=None):
        """這個節點的偏好 = 系列偏好 + 這張卡自己的偏好（owned = 角色自帶的系列，用另一套）+ 這個角色自己的"""
        cat = self.tree.nodes[nid].category
        if cat in owned:
            v = self.cat_own.get(cat, 0.0) + self.node_own.get(nid, 0.0)
        else:
            v = self.cat_pref.get(cat, 0.0) + self.node_bias.get(nid, 0.0)
        ct = self._char(char)
        return v + (ct.get("fam") or {}).get(cat, 0.0) + (ct.get("node") or {}).get(nid, 0.0)

    def pref(self, card, owned=(), char=None):
        nid = card.get("node")
        if card.get("ult") or (not nid and card.get("name") in ULT_FAMILIES):
            return self._char(char).get("ult", 0.0)  # 角色大招只有「這個角色」的偏好（天照、封閉花園各是一個角色的）
        if nid and nid in self.tree.nodes:
            return self.value(nid, owned, char)
        cat = self.tree.category_of(card.get("name", "") or "")
        if not cat:
            return 0.0
        return (self.cat_own if cat in owned else self.cat_pref).get(cat, 0.0) + \
            (self._char(char).get("fam") or {}).get(cat, 0.0)

    # ---------- 特徵 ----------
    def features(self, card, s, start=None, stage=None, own=None, sub=None):
        f = dict.fromkeys(NAMES, 0.0)
        owned = owned_set(start, own)
        char = (stage or {}).get("char")  # 大廳主角頭像編號
        f["pref"] = self.pref(card, owned, char)
        nid = card.get("node")
        if card.get("ult") or (not nid and card.get("name") in ULT_FAMILIES):
            f["ult"] = 1.0
            return f
        if not nid:
            f["unknown"] = 1.0
            cat = self.tree.category_of(card.get("name", ""))
            if cat:
                f["start"], f["start_sub"], f["stone"] = opening(cat, start, own, sub)
                f["boss_immune"], f["boss_weak"], f["boss_status"] = boss_features(cat, None, stage)
            return f
        n = self.tree.nodes[nid]
        f["boss_immune"], f["boss_weak"], f["boss_status"] = boss_features(n.category, n, stage)
        cap = max(1, int(self.cfg.get("max_trees", 5)))
        f["start"], f["start_sub"], f["stone"] = opening(n.category, start, own, sub)
        if n.root:
            f["new_family"] = 1.0
            f["crowd"] = 1.5 if len(s.families) >= cap else len(s.families) / cap
            return f
        f["depth"] = min(1.0, sum(1 for k, v in s.taken.items()
                                  if v and k.split(":")[0] == n.category and not self.tree.nodes[k].root) / 6)
        f["repeat"] = float(s.level(nid) > 0)
        # 進化卡自己：以前只有「前置」拿得到合成加分，進化卡本身反而因為封鎖另一條進化被扣分
        f["big"] = float(is_big(n) and not s.done(nid))
        f["synergy"] = float(bool(n.cross))
        before = set(s.available())
        s2 = s.copy()
        s2.take(nid)
        new = [m for m in s2.available() if m not in before and m != nid]
        unlock, big = 0.0, 0.0
        for m in new:
            unlock += max(0.0, self.value(m, owned, char)) + 0.1
            big += is_big(self.tree.nodes[m])
            s3 = s2.copy()
            s3.take(m)
            for m2 in s3.available():
                if m2 not in before and m2 not in new and m2 != nid:
                    unlock += 0.5 * (max(0.0, self.value(m2, owned, char)) + 0.1)
                    big += 0.5 * is_big(self.tree.nodes[m2])
        f["unlock"], f["big_unlock"] = unlock, big
        best = 0.0
        for bid in self.tree.children.get(nid, []):
            b = self.tree.nodes[bid]
            if not is_big(b) or s2.done(bid) or bid in s2.blocked:
                continue
            if not s.unlocked(b) or any(c not in s2.families for c in b.cross):
                continue
            have = sum(1 for r in b.requires if s2.done(r)) / max(1, len(b.requires))
            best = max(best, 1.0 if have >= 1 else 0.5 * have)
        f["merge"] = best
        cost = 0.0
        for b in s.would_block(nid):
            cost += max(0.0, self.value(b, owned, char)) + (1.0 if is_big(self.tree.nodes[b]) else 0.1)
        f["conflict"] = cost
        return f

    # ---------- 選卡 ----------
    def weights(self, start=None, stage=None):
        w = dict(DEFAULT_W)
        w.update(self.cfg.get("brain_weights") or {})
        # 這個角色自己的權重修正量（brain_taste.char[角色].w）：同一個特徵在不同角色身上可以不一樣重
        for k, v in (self._char((stage or {}).get("char")).get("w") or {}).items():
            if k in w:
                w[k] += v
        w["pref"] = 1.0  # 偏好的大小已經學在 brain_taste 裡
        return clamp_start(w)

    def choose(self, cards, s, start=None, stage=None, own=None, sub=None):
        """回傳 (第幾張, [(總分, [(特徵, 貢獻), ...]), ...])"""
        w = self.weights(start, stage)
        out = []
        for c in cards:
            f = self.features(c, s, start, stage, own, sub)
            contrib = sorted(((k, w[k] * v) for k, v in f.items() if abs(w[k] * v) > 1e-6),
                             key=lambda kv: -abs(kv[1]))
            if c.get("name") in SKIP_CARDS:
                contrib.insert(0, ("skip", SKIP_PENALTY))
            out.append((sum(v for _, v in contrib), contrib))
        i = max(range(len(cards)), key=lambda j: out[j][0])
        return i, out

    def choose_many(self, cards, s, n, start=None, stage=None, own=None, sub=None):
        """一次要選 n 張（陰陽之鏡 4 選 2）：選分數最高的一張，當作已經拿到再替剩下的重新打分選下一張。
        回傳 ([第幾張, ...], [每一輪的 (剩下的第幾張, out)])"""
        s = s.copy()
        left, picked, rounds = list(range(len(cards))), [], []
        while left and len(picked) < n:
            i, out = self.choose([cards[j] for j in left], s, start, stage, own, sub)
            rounds.append((list(left), out))
            j = left.pop(i)
            picked.append(j)
            nid = cards[j].get("node")
            if nid in self.tree.nodes:
                s.take(nid)
        return picked, rounds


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




# ---------- 從模擬選卡學你的選法 ----------
FIT = [k for k in NAMES if k != "pref"]  # pref 不學權重：直接學每個系列 / 每張卡的偏好（brain_taste）
LAM_W, LAM_FAM, LAM_NODE = 2.0, 1.0, 2.0  # L2：權重拉回預設、偏好拉回 0（卡比系列拉得更緊，要更多資料才會動）
# 角色自己的偏好拉得比共用的鬆：同一個角色的選法大部分記在角色自己身上，換角色時帶過去的少
LAM_CFAM, LAM_CNODE = 0.5, 1.0
# 角色自己的特徵權重修正量 w[角色] = w + Δw[角色]，Δw 拉回 0：資料少的角色就用共用的權重
LAM_CW = 2.0


def load_answers(path):
    """模擬選卡的回答（logs/sim.jsonl）：有選、至少 2 個選項的"""
    out = []
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d.get("chosen"), int) and len(d.get("options") or []) >= 2:
                out.append(d)
    except OSError:
        pass
    return out


def row_char(r, cfg):
    """這題的角色：模擬選卡有記就用記的；以前的紀錄沒記，用開場技能找面板填了一樣技能的組、那組打過的場次的主角"""
    st = r.get("state") or {}
    c = (st.get("stage") or {}).get("char")
    if c:
        return c
    import loadouts  # loadouts 會 import brain，放這裡免得循環
    return loadouts.char_of(start=st.get("start"), cfg=cfg)


def _design(brain, rows, levels, chars=None):
    """特徵張量：X (題數, 選項數, 特徵)、遮罩、每個選項的系列/節點編號、選了第幾個、哪一場。
    系列/節點編號：前半 = 不是角色自帶時、後半 = 角色自帶時（兩套偏好分開學）、最後一格 = 角色大招。
    角色的系列/節點編號 cc/cn：每個角色一段（系列那段多一格 = 這個角色的大招），最後一格 = 不知道角色"""
    k = max(len(r["options"]) for r in rows)
    cats = {c: i for i, c in enumerate(brain.tree.categories)}
    nodes = {n: i for i, n in enumerate(brain.tree.nodes)}
    nc, nn = len(cats), len(nodes)
    chars = chars or [None] * len(rows)
    cl = sorted({c for c in chars if c})
    cidx = {c: i for i, c in enumerate(cl)}
    X = np.zeros((len(rows), k, len(FIT)))
    M = np.zeros((len(rows), k), bool)
    ci = np.zeros((len(rows), k), int)
    ni = np.zeros((len(rows), k), int)
    cc = np.full((len(rows), k), len(cl) * (nc + 1))
    cn = np.full((len(rows), k), len(cl) * nn)
    wc = np.array([cidx[c] if c else len(cl) for c in chars], int)  # 這題用哪個角色的權重修正量（最後一格 = 不知道角色）
    y = np.zeros(len(rows), int)
    for a, r in enumerate(rows):
        st = r["state"]
        stage = dict(st.get("stage") or {})
        if chars[a]:
            stage["char"] = chars[a]
        s = state_from_snapshot(brain.tree, st, r.get("levels") or levels)
        # 以前的紀錄沒有記角色自帶哪幾個：用現在配裝頁標的、技能一樣的那組補
        own, sub = st.get("own"), st.get("sub")
        if own is None:
            own, sub = own_sub(brain.cfg, start=st.get("start"))
        elif sub is None:  # 以前的紀錄沒記副技能：用現在配裝頁標的、技能一樣的那組補
            sub = [c for c in own_sub(brain.cfg, start=st.get("start"))[1] if c in own]
        owned = owned_set(st.get("start"), own)
        for b, o in enumerate(r["options"]):
            nid = o.get("node")
            ult = bool(o.get("ult") or (not nid and o.get("family") in ULT_FAMILIES))
            if nid not in nodes and not ult:
                continue
            f = brain.features({"node": None if ult else nid, "name": o.get("family"), "ult": ult},
                               s, st.get("start"), stage, own, sub)
            X[a, b] = [f[n] for n in FIT]
            M[a, b] = True
            # 角色大招沒有系列/卡片偏好：放在最後一格（永遠是 0，不學）
            if ult:
                ci[a, b], ni[a, b] = 2 * nc, 2 * nn
            else:
                cat = brain.tree.nodes[nid].category
                o2 = cat in owned
                ci[a, b] = cats.get(cat, 0) + nc * o2
                ni[a, b] = nodes[nid] + nn * o2
            if chars[a]:
                j = cidx[chars[a]]
                if ult:
                    cc[a, b] = j * (nc + 1) + nc
                else:
                    cc[a, b] = j * (nc + 1) + cats.get(brain.tree.nodes[nid].category, 0)
                    cn[a, b] = j * nn + nodes[nid]
        y[a] = r["chosen"]
    ok = M[np.arange(len(rows)), y]
    return {"X": X[ok], "M": M[ok], "ci": ci[ok], "ni": ni[ok], "cc": cc[ok], "cn": cn[ok], "wc": wc[ok], "y": y[ok],
            "g": [r.get("run", "") for r, o in zip(rows, ok) if o], "C": 2 * nc + 1, "N": 2 * nn + 1,
            "CC": len(cl) * (nc + 1) + 1, "CN": len(cl) * nn + 1, "CW": len(cl) + 1, "chars": cl}


IDX = ("ci", "ni", "cc", "cn")  # 四種偏好的編號（對應 params[1:5]）
SIZE = ("C", "N", "CC", "CN")
# params = [共用權重 w, 四種偏好..., 每個角色的權重修正量 Δw (角色數 + 1, 特徵)]


def _zeros(D, w0):
    return [w0.copy()] + [np.zeros(D[k]) for k in SIZE] + [np.zeros((D["CW"], len(w0)))]


def _util(D, params, idx=None):
    sl = slice(None) if idx is None else idx
    X = D["X"][sl]
    w = params[0] + params[-1][D["wc"][sl]]  # (題數, 特徵)：每題用這題角色的權重
    u = np.einsum("nkf,nf->nk", X, w) + sum(b[D[k][sl]] for b, k in zip(params[1:5], IDX))
    return np.where(D["M"][sl], u, -1e9)


def _clamp_char(w, dW):
    """每個角色實際用的權重 w + Δw 也要守 clamp_start（角色自帶 > 副技能 > 飾品）"""
    for j in range(len(dW)):
        dW[j] = clamp_start(w + dW[j]) - w


def _fit(D, idx, w0, iters=400, lr=0.05):
    """條件 logit（每題是「在這幾張裡選一張」的 softmax），Adam 最大化 平均對數概似 − L2"""
    X, M, y, wc = (D[k][idx] for k in ("X", "M", "y", "wc"))
    ids = [D[k][idx] for k in IDX]
    lam = (LAM_FAM, LAM_NODE, LAM_CFAM, LAM_CNODE)
    n = max(1, len(y))
    Y = np.zeros(M.shape)
    Y[np.arange(len(y)), y] = 1
    params = _zeros(D, w0)
    m1 = [np.zeros_like(p) for p in params]
    m2 = [np.zeros_like(p) for p in params]
    for t in range(1, iters + 1):
        w, dW = params[0], params[-1]
        u = np.einsum("nkf,nf->nk", X, w + dW[wc]) + sum(b[i] for b, i in zip(params[1:5], ids))
        u = np.where(M, u, -1e9)
        p = np.exp(u - u.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        R = (Y - p) * M
        gr = np.einsum("nk,nkf->nf", R, X)  # 每題對權重的梯度
        g = [gr.sum(0) - 2 * LAM_W * (w - w0)]
        for b, i, k, la in zip(params[1:5], ids, SIZE, lam):
            gb = np.bincount(i[M], R[M], D[k]) - 2 * la * b
            gb[-1] = 0.0  # 最後一格固定 0：共用的 = 角色大招（不在技能樹裡）、角色的 = 不知道角色
            g.append(gb)
        gw = np.zeros_like(dW)
        np.add.at(gw, wc, gr)
        gw -= 2 * LAM_CW * dW
        gw[-1] = 0.0  # 不知道角色：只用共用的權重
        g.append(gw)
        for j in range(len(params)):
            gj = g[j] / n
            m1[j] = 0.9 * m1[j] + 0.1 * gj
            m2[j] = 0.999 * m2[j] + 0.001 * gj * gj
            params[j] = params[j] + lr * (m1[j] / (1 - 0.9 ** t)) / (np.sqrt(m2[j] / (1 - 0.999 ** t)) + 1e-8)
        clamp_start(params[0])  # 角色自帶一定要比飾品給的重很多、副技能比主技能弱（使用者要求）
        _clamp_char(params[0], params[-1])
    return params


def _hits(D, idx, params):
    u = _util(D, params, idx=idx)
    return (u.argmax(1) == D["y"][idx]).astype(int)


def train(brain, path, cfg):
    """回傳 (權重 dict, 偏好 dict, 報告 dict)；沒有資料時前兩個是 None"""
    rows = load_answers(path)
    if not rows:
        return None, None, {"n": 0, "text": "還沒有回答，先在模擬選卡裡選幾題。"}
    levels = cfg.get("skill_levels") or {}
    w0 = np.array([DEFAULT_W[k] for k in FIT], float)
    zero = Brain(brain.tree, {**cfg, "brain_taste": {}}, None)  # 驗證時不用已經學過的偏好算特徵，免得偷看答案
    chars = [row_char(r, cfg) for r in rows]
    D0 = _design(zero, rows, levels, chars)
    allidx = np.arange(len(D0["y"]))
    runs = sorted(set(D0["g"]))
    rep = {"time": time.strftime("%Y-%m-%d %H:%M"), "n": len(D0["y"]), "runs": len(runs)}
    rep["random"] = round(float(np.mean(1 / D0["M"].sum(1))), 3) if len(allidx) else 0
    if len(runs) >= 2:
        # 以「場」為單位交叉驗證（最多 10 份）：拿沒看過的場次來考，才知道是不是真的學到你的選法
        rnd = random.Random(0)
        order = runs[:]
        rnd.shuffle(order)
        fold = {r: i % min(10, len(runs)) for i, r in enumerate(order)}
        learned, default = [], []
        zeros = _zeros(D0, w0)
        for f in sorted(set(fold.values())):
            te = np.array([j for j, g in enumerate(D0["g"]) if fold[g] == f])
            tr = np.array([j for j, g in enumerate(D0["g"]) if fold[g] != f])
            if not len(te) or not len(tr):
                continue
            learned += list(_hits(D0, te, _fit(D0, tr, w0)))
            default += list(_hits(D0, te, zeros))
        rep["cv"] = {"learned": round(float(np.mean(learned)), 3), "default": round(float(np.mean(default)), 3),
                     "n": len(learned)}
    D = _design(brain, rows, levels, chars)
    params = _fit(D, np.arange(len(D["y"])), w0)
    w, bc, bn, bcc, bcn, dW = params
    rep["train_acc"] = round(float(np.mean(_hits(D, np.arange(len(D["y"])), params))), 3)
    weights = {k: round(float(v), 3) for k, v in zip(FIT, w)}
    nodes, cats = list(brain.tree.nodes), list(brain.tree.categories)
    nc, nn = len(cats), len(nodes)
    pick = lambda names, vals: {k: round(float(v), 3) for k, v in zip(names, vals) if abs(v) > 1e-3}
    taste = {"fam": pick(cats, bc[:nc]), "node": pick(nodes, bn[:nn]),
             "fam_own": pick(cats, bc[nc:2 * nc]), "node_own": pick(nodes, bn[nn:2 * nn])}
    by_char = {}
    for j, c in enumerate(D["chars"]):
        fam = bcc[j * (nc + 1): (j + 1) * (nc + 1)]
        e = {"fam": pick(cats, fam[:nc]), "node": pick(nodes, bcn[j * nn: (j + 1) * nn]), "ult": round(float(fam[nc]), 3),
             "w": pick(FIT, dW[j])}  # 這個角色的特徵權重修正量（加在共用的 brain_weights 上）
        by_char[c] = e
    taste["char"] = by_char
    rep["chars"] = {c: sum(1 for x in chars if x == c) for c in D["chars"]}
    rep["weights"] = weights
    rep["text"] = report_text(rep, taste)
    return weights, taste, rep


def report_text(rep, taste):
    lines = [f"模擬選卡 {rep['n']} 題、{rep['runs']} 場"]
    cv = rep.get("cv")
    if cv:
        lines.append(f"拿沒學過的場次考：學到的 {cv['learned']:.0%}、預設 {cv['default']:.0%}、"
                     f"亂猜 {rep['random']:.0%}（{cv['n']} 題）")
    else:
        lines.append("至少要 2 場才能拿沒學過的場次考")
    fam = sorted((taste.get("fam") or {}).items(), key=lambda kv: -kv[1])
    if fam:
        lines.append("最想要：" + "、".join(c for c, v in fam[:4] if v > 0))
    for c, e in (taste.get("char") or {}).items():
        f = sorted((e.get("fam") or {}).items(), key=lambda kv: -kv[1])
        up = "、".join(f"{k}{v:+.2f}" for k, v in f[:3] if v > 0.05)
        down = "、".join(f"{k}{v:+.2f}" for k, v in f[::-1][:3] if v < -0.05)
        lines.append(f"角色 {c}（{(rep.get('chars') or {}).get(c, 0)} 題）：" + (f"特別想要 {up}" if up else "")
                     + ("；" if up and down else "") + (f"特別不想要 {down}" if down else "") + ("" if up or down else "跟共用的差不多"))
        dw = sorted((e.get("w") or {}).items(), key=lambda kv: -abs(kv[1]))
        dw = "、".join(f"{LABEL[k]}{v:+.2f}" for k, v in dw[:4] if abs(v) > 0.05)
        if dw:
            lines.append(f"  權重跟共用的不同：{dw}")
    return "\n".join(lines)
