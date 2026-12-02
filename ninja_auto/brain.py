"""
依局面選卡：分數 = Σ 權重 × 特徵（線性、看得懂為什麼選）

特徵都從技能樹（tree.py）和這場狀態（runstate.py）算：
  pref        你在選擇器排出來的卡片分數（(分數-1500)/400；沒有就用同系列平均）
  new_family  這張是「獲得X」（開新系列）
  crowd       開新系列時，技能樹已經快滿（已有系列數 / 上限）
  depth       這個系列這場已經點了幾張（聚焦）
  start       角色自帶的系列
  big         這張本身就是合成／進化卡（例如「陽電磁砲」= 太陽光線進化），這場還沒選過
  unlock      選了之後會解鎖的後續卡片價值（往下看 2 層）
  big_unlock  會解鎖合成／進化類的大卡
  merge       是某張合成／進化卡的前置，而且其他前置差不多齊了（差這張就成 = 1）
  conflict    會封鎖掉的卡片價值（衝突）
  synergy     跨系列加成（需要另一個系列才會出的卡）
  repeat      這張這場已經選過（技能卡會重複出現；再選一次不會開通新的路徑）
  unknown     技能樹上找不到這張（角色招式、屏障修復等）
  boss_immune 這關的 Boss 免疫／吸收這張的屬性或技能，或 Boss 會飛、這張是土遁（打不到）：Boss 平均
  boss_weak   Boss 弱點 − 耐性（%/100），看這張的屬性、技能名、投射體
  boss_status 這張附帶的效果（冰凍、麻痺、燃燒…）Boss 免疫，或這張是穿透升級但 Boss 會投射體遮斷
  Boss 特性是關卡「?」裡點 Boss 頭像讀的（stageinfo.parse_traits），存在 state.stage.monsters[].traits

預設權重是照規則手寫的（聚焦、技能樹快滿別亂開新的、補完合成）；
面板「學我的選法」（= `python auto_skill.py --train`）會用你自己玩（「自動選技能卡」關掉時）的選擇微調權重，存到 config.json 的 brain_weights。
"""
import json
from pathlib import Path

import numpy as np

import tree as treemod

ROOT = Path(__file__).resolve().parent

FEATURES = [
    ("pref", "排序分數"), ("new_family", "開新系列"), ("crowd", "技能樹快滿"), ("depth", "聚焦同系列"),
    ("start", "角色自帶系列"), ("big", "合成/進化"), ("unlock", "解鎖後續"), ("big_unlock", "解鎖合成/進化"), ("merge", "接近合成"),
    ("conflict", "封鎖其他卡"), ("synergy", "跨系列加成"), ("repeat", "再升級"), ("unknown", "技能樹沒有"),
    ("boss_immune", "Boss免疫"), ("boss_weak", "Boss弱點"), ("boss_status", "Boss不吃這效果"),
]
NAMES = [k for k, _ in FEATURES]
LABEL = dict(FEATURES)
DEFAULT_W = {"pref": 1.0, "new_family": -0.2, "crowd": -0.8, "depth": 0.3, "start": 0.2, "big": 1.5, "unlock": 0.25,
             "big_unlock": 0.5, "merge": 0.8, "conflict": -0.4, "synergy": 0.3, "repeat": 0.0, "unknown": 0.0,
             "boss_immune": -1.2, "boss_weak": 0.4, "boss_status": -0.4}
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
    """回傳 (boss_immune, boss_weak, boss_status)，Boss 平均"""
    bs = bosses(stage)
    if not bs or not cat:
        return 0.0, 0.0, 0.0
    el = treemod.ELEMENT.get(cat)
    sts = {v for k, v in STATUS_WORDS.items() if node is not None and not node.root and k in node.desc}
    pierce = node is not None and not node.root and cat in PROJECTILE and ("穿透" in node.desc or "貫穿" in node.desc)
    imm = weak = bad = 0.0
    for t in bs:
        imm += float(el in t.get("immune_el", []) or el in t.get("absorb_el", []) or cat in t.get("absorb_skill", [])
                     or (t.get("flying") and el == "土"))
        keys = [el, cat, "全部"] + (["投射體"] if cat in PROJECTILE else [])
        weak += (sum(t.get("weak", {}).get(k, 0) for k in keys) - sum(t.get("resist", {}).get(k, 0) for k in keys)) / 100
        bad += float(bool(sts and (t.get("all_status") or sts & set(t.get("immune_status", []))))
                     or (pierce and t.get("projectile_block")))
    n = len(bs)
    return imm / n, max(-1.0, min(2.0, weak / n)), bad / n


def is_big(n):
    """合成／進化類的大卡"""
    return ("合併前置" in n.notes or "變更為" in n.desc or "獨立忍法" in n.desc) and not n.root


def build_key(start=None, stage=None):
    """專屬權重的分組：大廳主角頭像（角色）優先，沒讀到才用開場技能組合。
    不用配裝名稱（隨時會改），也不只看開場技能（不同角色可能技能一樣）"""
    char = (stage or {}).get("char")
    if char:
        return "角色:" + char
    return "技能:" + "+".join(start) if start else ""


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

    # ---------- 卡片偏好 ----------
    def refresh(self, cfg, force=False):
        """card_scores 或卡片資料庫變了才重算節點價值"""
        self.cfg = cfg
        scores = cfg.get("card_scores") or {}
        mt = (getattr(self.db, "_mtime", None), len(self.db.data)) if self.db is not None else None
        key = (json.dumps(scores, sort_keys=True), mt, json.dumps(treemod.overrides(), sort_keys=True))
        if key == self._key and not force:
            return
        self._key = key
        data = self.db.data if self.db is not None else {}
        self.card_pref = {cid: (sc - 1500) / 400 for cid, sc in scores.items()}
        fam = {}
        for cid, v in self.card_pref.items():
            f = data.get(cid, {}).get("family")
            if f:
                fam.setdefault(f, []).append(v)
        self.fam_pref = {f: sum(v) / len(v) for f, v in fam.items()}
        self.cat_pref = {}
        ov = treemod.overrides()
        node_vals = {}
        self.card_node = {}
        for cid, e in data.items():
            nid = treemod.card_node(self.tree, cid, e, ov)
            self.card_node[cid] = nid
            if nid and cid in self.card_pref:
                node_vals.setdefault(nid, []).append(self.card_pref[cid])
        for nid, vs in node_vals.items():
            c = self.tree.nodes[nid].category
            self.cat_pref.setdefault(c, []).extend(vs)
        self.cat_pref = {c: sum(v) / len(v) for c, v in self.cat_pref.items()}
        self.node_val = {nid: sum(v) / len(v) for nid, v in node_vals.items()}

    def value(self, nid):
        if nid in self.node_val:
            return self.node_val[nid]
        return self.cat_pref.get(self.tree.nodes[nid].category, 0.0)

    def pref(self, card):
        cid = card.get("id")
        if cid in self.card_pref:
            return self.card_pref[cid]
        if card.get("name") in self.fam_pref:
            return self.fam_pref[card["name"]]
        nid = card.get("node")
        return self.value(nid) if nid else 0.0

    # ---------- 特徵 ----------
    def features(self, card, s, start=None, stage=None):
        f = dict.fromkeys(NAMES, 0.0)
        f["pref"] = self.pref(card)
        nid = card.get("node")
        if not nid:
            f["unknown"] = 1.0
            cat = self.tree.category_of(card.get("name", ""))
            if cat:
                f["start"] = float(bool(start and cat in start))
                f["boss_immune"], f["boss_weak"], f["boss_status"] = boss_features(cat, None, stage)
            return f
        n = self.tree.nodes[nid]
        f["boss_immune"], f["boss_weak"], f["boss_status"] = boss_features(n.category, n, stage)
        cap = max(1, int(self.cfg.get("max_trees", 5)))
        f["start"] = float(bool(start and n.category in start))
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
            unlock += max(0.0, self.value(m)) + 0.1
            big += is_big(self.tree.nodes[m])
            s3 = s2.copy()
            s3.take(m)
            for m2 in s3.available():
                if m2 not in before and m2 not in new and m2 != nid:
                    unlock += 0.5 * (max(0.0, self.value(m2)) + 0.1)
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
            cost += max(0.0, self.value(b)) + (1.0 if is_big(self.tree.nodes[b]) else 0.1)
        f["conflict"] = cost
        return f

    # ---------- 選卡 ----------
    def weights(self, start=None, stage=None):
        w = dict(DEFAULT_W)
        w.update(self.cfg.get("brain_weights") or {})
        key = build_key(start, stage)
        if key:
            w.update((self.cfg.get("brain_weights_by_char") or {}).get(key, {}))
        return w

    def choose(self, cards, s, start=None, stage=None):
        """回傳 (第幾張, [(總分, [(特徵, 貢獻), ...]), ...])"""
        w = self.weights(start, stage)
        out = []
        for c in cards:
            f = self.features(c, s, start, stage)
            contrib = sorted(((k, w[k] * v) for k, v in f.items() if abs(w[k] * v) > 1e-6),
                             key=lambda kv: -abs(kv[1]))
            out.append((sum(v for _, v in contrib), contrib))
        i = max(range(len(cards)), key=lambda j: out[j][0])
        return i, out


def explain(out):
    parts = []
    for tot, contrib in out:
        top = "、".join(f"{LABEL[k]}{v:+.2f}" for k, v in contrib[:2])
        parts.append(f"{tot:+.2f}({top})" if top else f"{tot:+.2f}")
    return ", ".join(parts)


# ---------- 學使用者的玩法 ----------
def _load_decisions(path):
    out = []
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("chosen") is not None and str(d.get("by", "")).startswith("manual") and len(d["options"]) >= 2:
                out.append(d)
    except OSError:
        pass
    return out


def _matrix(brain, decisions, levels):
    X, y, groups, chars = [], [], [], []
    for d in decisions:
        s = state_from_snapshot(brain.tree, d["state"], levels)
        start = d["state"].get("start")
        rows = []
        for o in d["options"]:
            card = {"id": o.get("id"), "name": o.get("family"), "node": o.get("node")}
            if card["id"] and card["id"] in brain.card_node:  # 用目前的對應（可能修正過）
                card["node"] = brain.card_node[card["id"]]
            f = brain.features(card, s, start, d["state"].get("stage"))
            rows.append([f[k] for k in NAMES])
        X.append(np.array(rows, float))
        y.append(int(d["chosen"]))
        groups.append(d.get("run", ""))
        chars.append(build_key(start, d["state"].get("stage")))
    return X, y, groups, chars


def _fit(X, y, w0, lam, iters=400, lr=0.1):
    w = w0.copy()
    for _ in range(iters):
        g = -2 * lam * (w - w0)
        for x, c in zip(X, y):
            z = x @ w
            p = np.exp(z - z.max())
            p /= p.sum()
            g += x[c] - p @ x
        w += lr * g / max(1, len(X))
    return w


def _acc(X, y, w):
    return sum(int(np.argmax(x @ w) == c) for x, c in zip(X, y)) / max(1, len(X))


def train(brain, decisions_path, cfg, lam=0.3):
    """回傳 (新權重 dict, 角色專屬權重 dict, 報告文字)"""
    dec = _load_decisions(decisions_path)
    if not dec:
        return None, None, "還沒有你自己選卡的紀錄，先照上面的步驟自己玩幾場。"
    X, y, groups, chars = _matrix(brain, dec, cfg.get("skill_levels") or {})
    w0 = np.array([DEFAULT_W[k] for k in NAMES], float)
    pref_only = np.array([1.0 if k == "pref" else 0.0 for k in NAMES])
    # 以「場」為單位留一法：拿掉一場訓練、預測那一場
    runs = sorted(set(groups))
    hit_ctx = hit_pref = hit_def = n = 0
    if len(runs) >= 2:
        for r in runs:
            tr = [j for j, g in enumerate(groups) if g != r]
            te = [j for j, g in enumerate(groups) if g == r]
            w = _fit([X[j] for j in tr], [y[j] for j in tr], w0, lam)
            for j in te:
                hit_ctx += int(np.argmax(X[j] @ w) == y[j])
                hit_pref += int(np.argmax(X[j] @ pref_only) == y[j])
                hit_def += int(np.argmax(X[j] @ w0) == y[j])
                n += 1
    w = _fit(X, y, w0, lam)
    by_char = {}
    for sig in sorted(set(chars)):
        idx = [j for j, c in enumerate(chars) if c == sig]
        if sig and len(idx) >= 30:  # 這個角色紀錄夠多才給它專屬權重，且拉回整體權重的力道更強
            wc = _fit([X[j] for j in idx], [y[j] for j in idx], w, lam * 4)
            by_char[sig] = {k: round(float(v), 3) for k, v in zip(NAMES, wc)}
    lines = [f"手動選卡紀錄 {len(dec)} 筆、{len(runs)} 場"]
    if n:
        lines.append(f"留一場驗證命中率：依局面（微調後）{hit_ctx / n:.0%}、預設權重 {hit_def / n:.0%}、"
                     f"只看排序分數 {hit_pref / n:.0%}（{n} 次選卡）")
    else:
        lines.append("只有 1 場，先不做驗證（至少要 2 場）")
    lines.append(f"全部資料上的命中率：{_acc(X, y, w):.0%}")
    lines.append("權重：" + "、".join(f"{LABEL[k]} {DEFAULT_W[k]:+.2f}→{v:+.2f}" for k, v in zip(NAMES, w)))
    if by_char:
        lines.append("角色專屬權重：" + "、".join(by_char))
    return {k: round(float(v), 3) for k, v in zip(NAMES, w)}, by_char, "\n".join(lines)
