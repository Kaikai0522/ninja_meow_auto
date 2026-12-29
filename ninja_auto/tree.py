"""
技能樹資料：前置、衝突、跨系列需求、技能等級解鎖（資料來源：非官方粉絲網站 catshino.org/skill-tree）

用法:
    python tree.py --update     # 重新從 catshino.org 抓技能樹，存成 data/skill_tree.json
    python tree.py --check      # 列出 cards/index.json 每張卡對到的技能樹節點、對不到的
    python tree.py --selftest   # 用幾個假狀態檢查前置/衝突規則

規則（照網站「實戰模擬」的判定）：
  - requires 全部都要選過（AND）；crossSkillReq 列的系列都要已經有
  - 選了一個節點會封鎖它的 conflicts
  - 技能卡會重複出現（使用者說明，選卡紀錄也一樣：網站寫上限 1 的「閃電雲擴張」一場會出好幾次），
    所以網站的 maxLevel 不當上限；前置只要「點到過一次」，後面的選項就會開始出現
  - unlockCondition 的「LVn解鎖」看「那個技能（系列）的等級」（貓莊園→忍術 頁面的 Lv，不是玩家等級），
    config.json 的 skill_levels；沒讀過的系列當作全部解鎖
  - 系列本身（「獲得X」）是根節點 id = "X:X"
"""
import argparse
import difflib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import localdata

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
TREE_FILE = DATA / "skill_tree.json"
OVERRIDES = localdata.NODE_OVERRIDES  # 本機的手動修正（以前在 data/）
SITE = "https://catshino.org"

# 我們的系列名（skills/*.png 檔名）→ 網站的系列名
ALIAS = {"冰霜監獄": "冰雪監獄"}
ICON_NAME = {v: k for k, v in ALIAS.items()}  # 網站的系列名 → 圖示檔名
# 系列的遁術屬性（網站技能列表）
ELEMENT = {"苦無": "秘", "火球": "火", "冰矛": "水", "雷電": "雷", "木頭": "土", "太陽光線": "秘", "月光線": "秘",
           "冰雪監獄": "水", "連鎖閃電": "雷", "隕石": "土", "颶風": "風", "閃電網": "雷", "沙暴": "土", "龍捲風": "風",
           "閃電雲": "雷", "鬼火": "火", "靈魂矢": "光", "暗影之爪": "暗", "風手裏劍": "風"}
MATCH_TH = 0.6       # 標題相似度門檻
DESC_MATCH_TH = 0.5  # 標題對不到時，效果文字相似度門檻（只在同系列裡比）
GLOBAL_MATCH_TH = 0.75  # 不在圖示認出的系列裡、改找全部節點時的標題門檻
OWN_ICON_TH = 0.95   # 標題要這麼像才用來認卡片自己的圖示（漏讀「-丙」的「秘遁術增幅」0.91、火遁術磨練對水遁術磨練 0.8）


# ---------- 從網站匯入 ----------
def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


_S = r'"((?:[^"\\]|\\.)*)"'
_ROW = re.compile(r"\{category:" + _S + r",name:" + _S + r",maxLevel:(\d+),description:" + _S +
                  r",requires:" + _S + r",conflicts:" + _S + r",unlockCondition:" + _S +
                  r",crossSkillReq:" + _S + r",notes:" + _S + r"\}")


def _unesc(s):
    return json.loads('"' + s + '"')


def _split(s):
    return [x.strip() for x in re.split(r"[,，、]", s) if x.strip()]


def parse_bundle(js):
    rows = []
    for m in _ROW.finditer(js):
        cat, name, lv, desc, req, conf, unl, cross, notes = m.groups()
        cat, name, desc, req, conf, unl, cross, notes = map(_unesc, (cat, name, desc, req, conf, unl, cross, notes))
        u = re.search(r"L[Vv]\.?\s*(\d+)\s*解鎖", unl)
        rows.append({"category": cat, "name": name, "max_level": int(lv), "desc": desc,
                     "requires": _split(req), "conflicts": _split(conf), "cross": _split(cross),
                     "unlock_level": int(u.group(1)) if u else 0, "unlock_raw": unl, "notes": notes})
    return rows


def update():
    html = _get(SITE + "/skill-tree/")
    m = re.search(r"/assets/index-[\w-]+\.js", html)
    if not m:
        sys.exit("找不到網站的 JS 檔，網站可能改版了")
    js = _get(SITE + m.group(0))
    rows = parse_bundle(js)
    if len(rows) < 100:
        sys.exit(f"只解析到 {len(rows)} 個節點，網站可能改版了，沒有覆寫舊資料")
    DATA.mkdir(exist_ok=True)
    out = {"source": SITE + "/skill-tree/（非官方粉絲網站）", "bundle": m.group(0),
           "fetched": time.strftime("%Y-%m-%d %H:%M"), "nodes": rows}
    tmp = TREE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(TREE_FILE)
    cats = sorted({r["category"] for r in rows})
    print(f"已更新 {TREE_FILE.relative_to(ROOT)}：{len(rows)} 個節點、{len(cats)} 個系列")
    print("系列：" + "、".join(cats))


# ---------- 技能樹 ----------
def _base(name):
    """去掉結尾括號說明（網站同一個技能在兩棵樹時會寫成「名稱(xx)」）"""
    return re.sub(r"[（(][^)）]*[)）]$", "", name).strip()


def is_big(n):
    """合成／進化類的大卡"""
    return ("合併前置" in n.notes or "變更為" in n.desc or "獨立忍法" in n.desc) and not n.root


class Node:
    __slots__ = ("id", "category", "name", "max_level", "desc", "requires", "conflicts", "cross",
                 "unlock_level", "notes", "root", "alt_requires", "replaced_at")

    def __repr__(self):
        return f"<{self.id}>"


# 網站單邊寫法中，經無轉盤陰陽之鏡實戰證實為「單向」的衝突（不應反向封鎖基礎／前置卡）
ONE_WAY_CONFLICTS = {
    ("苦無:擴散苦無", "苦無:火焰苦無"),
    ("苦無:爆炸苦無", "苦無:苦無訓練"),
    ("苦無:爆炸苦無", "苦無:苦無風暴"),
    ("冰矛:冰矛穿透", "冰矛:冰矛齊射"),
    ("冰矛:冰矛齊射", "冰矛:冰矛連發+"),
}

# 非官方網站與遊戲實戰不符的前置修正（皆經無轉盤陰陽之鏡實戰紀錄證實）
DROP_REQUIRES = {
    "太陽光線:太陽光擴散": {"太陽光線:太陽光增幅"},
    "太陽光線:光線發射": {"太陽光線:太陽光增幅"},
    "太陽光線:陽電磁砲": {"太陽光線:太陽光增幅"},
}


class Tree:
    def __init__(self, path=TREE_FILE):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.meta = {k: v for k, v in d.items() if k != "nodes"}
        self.nodes = {}
        self.categories = []
        self.conflict_unlock = {}  # (nid_a, nid_b) → 等級達此值後解除衝突
        for r in d["nodes"]:
            if r["category"] not in self.categories:
                self.categories.append(r["category"])
        for c in self.categories:  # 系列本身 = 根節點（「獲得X」）
            self._add(c, c, 1, f"獲得{c}", [], [], [], 0, "", root=True)
        raw_meta = {}
        for r in d["nodes"]:
            nid = self._add(r["category"], r["name"], r["max_level"], r["desc"], r["requires"], r["conflicts"],
                            r["cross"], r["unlock_level"], r["notes"])
            raw_meta[nid] = (r.get("unlock_raw", ""), r.get("notes", ""), list(r.get("conflicts", [])))
        for nid, n in self.nodes.items():  # 名稱 → id
            n.requires = [self.resolve(x, n.category) for x in n.requires]
            n.requires = [x for x in n.requires if x]
            if nid in DROP_REQUIRES:
                n.requires = [x for x in n.requires if x not in DROP_REQUIRES[nid]]
                if not n.requires:
                    n.requires = [f"{n.category}:{n.category}"]
            raw_unlock, raw_notes, raw_confs = raw_meta.get(nid, ("", "", []))
            # 解析「LV25前置改為火球」等等級改寫前置規則
            m_alt = re.search(r"L[Vv]\.?\s*(\d+)\s*前置改為\s*([^\s,，、]+)", raw_unlock)
            if m_alt:
                alt_id = self.resolve(m_alt.group(2), n.category)
                if alt_id:
                    n.alt_requires = (int(m_alt.group(1)), [alt_id])
            # 解析「LV21後更換為...」等取代規則（達此等級後舊卡不再出）
            m_rep = re.search(r"L[Vv]\.?\s*(\d+)\s*(?:後更換為|選項更換強化)", raw_notes + " " + raw_unlock)
            if m_rep and "取代" not in raw_notes:
                n.replaced_at = int(m_rep.group(1))
            resolved_confs = []
            for raw_c in raw_confs:
                cid = self.resolve(raw_c, n.category)
                if not cid:
                    continue
                resolved_confs.append(cid)
                m_cu = re.search(r"L[Vv]\.?\s*(\d+)\s*解除", raw_c)
                if m_cu:
                    lv = int(m_cu.group(1))
                    self.conflict_unlock[(nid, cid)] = lv
                    self.conflict_unlock[(cid, nid)] = lv
            n.conflicts = resolved_confs
        # 補齊雙向衝突（排除經實戰證實為單向的衝突）
        for n in list(self.nodes.values()):
            for c in n.conflicts:
                if (n.id, c) in ONE_WAY_CONFLICTS:
                    continue
                o = self.nodes[c]
                if n.id not in o.conflicts:
                    o.conflicts.append(n.id)
        self.children = {}
        for n in self.nodes.values():
            for r in n.requires:
                self.children.setdefault(r, []).append(n.id)
        self.same_name = {}
        for n in self.nodes.values():
            if not n.root:
                self.same_name.setdefault(_base(n.name), []).append(n.id)
        # 網站把同一張遊戲卡的第 1、2 級拆成「X之1」「X之2」（月光折射）：遊戲卡名都是 X，卡片資料庫只會對到之1
        self.next_lv = {}
        for n in self.nodes.values():
            m = re.match(r"^(.+)之(\d+)$", n.name)
            if m and not n.root:
                nxt = f"{n.category}:{m.group(1)}之{int(m.group(2)) + 1}"
                if nxt in self.nodes:
                    self.next_lv[n.id] = nxt

    def _add(self, cat, name, lv, desc, req, conf, cross, unlock, notes, root=False):
        n = Node()
        nid = f"{cat}:{name}"
        k = 2
        while nid in self.nodes:  # 同系列同名（極少）
            nid = f"{cat}:{name}#{k}"; k += 1
        n.id, n.category, n.name, n.max_level, n.desc = nid, cat, name, lv, desc
        n.requires, n.conflicts, n.cross = req, conf, cross
        n.unlock_level, n.notes, n.root = unlock, notes, root
        n.alt_requires, n.replaced_at = None, 0
        self.nodes[nid] = n
        return nid

    def resolve(self, name, cat):
        """前置/衝突寫的是名稱：先認完整節點 id（如「冰矛:極限的冰矛」），再找同系列、其他系列同名、最後是系列本身"""
        name = _base(name)  # 「焰爆術(LV25解除)」
        if name in self.nodes:
            return name
        if f"{cat}:{name}" in self.nodes:
            return f"{cat}:{name}"
        for n in self.nodes.values():
            if not n.root and (n.name == name or _base(n.name) == name):
                return n.id
        if name in self.categories:
            return f"{name}:{name}"
        return None

    def root(self, family):
        c = ALIAS.get(family, family)
        return f"{c}:{c}" if c in self.categories else None

    def category_of(self, family):
        c = ALIAS.get(family, family)
        return c if c in self.categories else None

    def family_by_title(self, title):
        """圖示認不出來時，用卡片標題找系列（= skills/ 圖示檔名）；找不到回傳 None。
        卡面圖示不是所屬系列圖示的不算，免得把別的圖存成這個系列的參考圖：
        合成／進化卡（雙颶風、風暴奇點、陽電磁砲）、跨系列卡（遁術的另外看 own_icon），
        以及好幾個系列都有的同名卡（衝擊強化：火球和沙暴都有）"""
        t = _norm(title)
        m = re.match(r"^獲?得(.+)", t)
        if m:  # 「獲得X」：X 本身就是系列
            cats = {_norm(c): c for c in self.categories}
            cats.update({_norm(a): c for a, c in ALIAS.items()})
            cat = cats.get(m.group(1))
        else:
            nid, _ = self.match_card("", title) if t else (None, 0.0)
            n = self.nodes.get(nid)
            same = {self.nodes[x].category for x in self.same_name.get(_base(n.name), [])} if n else set()
            cat = n.category if n is not None and not is_big(n) and not n.cross and len(same) <= 1 else None
        return ICON_NAME.get(cat, cat) if cat else None

    def own_icon(self, title):
        """標題是「遁術」的跨系列卡（水遁術磨練、秘遁術增幅-丙、雷遁術增幅）就回傳節點：這種卡的圖示是卡片自己的。
        其他跨系列卡（穿透強化、冰晶破裂）用原系列的圖示，回傳 None"""
        nid, sc = self.match_card("", title)
        n = self.nodes.get(nid)
        return n if n is not None and n.cross and "遁術" in n.name and sc >= OWN_ICON_TH else None

    # ---------- 卡片 → 節點 ----------
    def match_card(self, family, title, desc="", level=""):
        """回傳 (節點 id 或 None, 相似度)。family 是圖示認出的系列（可能是合成卡自己的名字）"""
        title_n, desc_n = _norm(title), _norm(desc)
        cat = self.category_of(family)
        if cat and (level.startswith("New") or re.match(r"^獲?得", title_n) or "獲得" + cat in desc_n):
            return self.root(family), 1.0
        pools = []
        if cat:
            pools.append([n for n in self.nodes.values() if n.category == cat and not n.root])
        pools.append([n for n in self.nodes.values() if not n.root])
        if not cat and family:  # 合成卡的圖示系列名本身就是節點名稱
            title_n = title_n or _norm(family)
        for k, pool in enumerate(pools):
            best, bs = None, 0.0
            for n in pool:
                s = _sim(title_n, n.name) if title_n else 0.0
                if s > bs:
                    best, bs = n, s
            if best and bs >= (MATCH_TH if k == 0 and cat else GLOBAL_MATCH_TH):
                return best.id, round(bs, 2)
            if desc_n and k == 0 and cat:  # 標題 OCR 壞掉：只在同系列裡比效果文字（跨系列比效果很容易對錯）
                best, bs = None, 0.0
                for n in pool:
                    s = difflib.SequenceMatcher(None, desc_n, _norm(n.desc)).ratio()
                    if s > bs:
                        best, bs = n, s
                if best and bs >= DESC_MATCH_TH:
                    return best.id, round(bs, 2)
        return None, 0.0


_NORM_DROP = re.compile(r"[\s|!！·・,，。.:：+＋十△▲vV（）()《》【】\[\]A-Za-z0-9%\-—~»]")


def _sim(title_n, name):
    """遊戲卡名和網站寫法不一定一樣：「增幅太陽光傷害」↔「太陽光增幅」，所以也比去掉 增幅/傷害 後的"""
    a = difflib.SequenceMatcher(None, title_n, _norm(name)).ratio()
    ct, cn = _canon(title_n), _canon(_norm(name))
    b = difflib.SequenceMatcher(None, ct, cn).ratio() if ct and cn else 0.0
    return max(a, b * 0.99)


def _canon(s):
    return s.replace("增幅", "").replace("傷害", "")


def _norm(s):
    s = (s or "").replace("颱", "颶").replace("攻撃", "攻擊").replace("次数", "次數").replace("檩", "標").replace("爲", "為").replace("煉", "練")
    return _NORM_DROP.sub("", s)


class TreeState:
    """這一場目前學到的技能（在技能樹上的位置）"""

    def __init__(self, tree, levels=None):
        self.tree = tree
        self.levels = levels or {}  # 系列 → 忍術等級（skill_levels）
        self.taken = {}         # 節點 id → 已選次數
        self.families = []      # 已有的系列（網站的系列名，照取得順序）
        self.blocked = set()

    def copy(self):
        s = TreeState(self.tree, self.levels)
        s.taken, s.families, s.blocked = dict(self.taken), list(self.families), set(self.blocked)
        return s

    def has_family(self, cat):
        return cat in self.families

    def add_family(self, cat):
        cat = ALIAS.get(cat, cat)
        if cat in self.tree.categories and cat not in self.families:
            self.families.append(cat)
            self.taken[f"{cat}:{cat}"] = 1

    def level(self, nid):
        return self.taken.get(nid, 0)

    def done(self, nid):
        return self.taken.get(nid, 0) > 0

    def reqs_of(self, n):
        """目前忍術等級下的前置節點（處理「LV25前置改為火球」等規則）"""
        if n.alt_requires and self.levels.get(n.category, 0) >= n.alt_requires[0]:
            return n.alt_requires[1]
        return n.requires

    def active_conflicts(self, nid):
        """目前忍術等級下，選了 nid 實際會封鎖的節點（處理「LV25解除」等規則）"""
        n = self.tree.nodes[nid]
        lv = self.levels.get(n.category, 0)
        out = []
        for c in n.conflicts:
            ulv = self.tree.conflict_unlock.get((nid, c), 0)
            if ulv and lv >= ulv:
                continue
            out.append(c)
        return out

    def can_take(self, nid):
        n = self.tree.nodes.get(nid)
        if n is None:
            return False
        if n.root:
            return n.category not in self.families
        if n.category not in self.families or nid in self.blocked:
            return False
        if not self.unlocked(n):
            return False
        if n.replaced_at and self.levels.get(n.category, 99) >= n.replaced_at:
            return False
        if any(c not in self.families for c in n.cross):
            return False
        return all(self.done(r) for r in self.reqs_of(n))

    def unlocked(self, n):
        """忍術等級夠不夠（沒讀過等級的系列當作夠）"""
        return not n.unlock_level or n.unlock_level <= self.levels.get(n.category, 99)

    def available(self):
        return [nid for nid in self.tree.nodes if self.can_take(nid)]

    def step(self, nid):
        """卡片對到的節點 → 這場實際是哪一級：「X之1」選滿了，再出的 X 就是「X之2」（Tree.next_lv）"""
        while nid in self.tree.next_lv and self.level(nid) >= self.tree.nodes[nid].max_level:
            nid = self.tree.next_lv[nid]
        return nid

    def own_same(self, nid):
        """圖示不明的卡只靠標題對節點：好幾個系列都有的同名卡（衝擊強化：火球和沙暴）match_card 一律給第一個。
        升級卡只會出已有的系列，所以這場剛好只有其中一個系列就用那個的節點；分不出來回傳 None"""
        same = self.tree.same_name.get(_base(self.tree.nodes[nid].name), [])
        if len({self.tree.nodes[x].category for x in same}) <= 1:
            return nid
        own = [x for x in same if self.tree.nodes[x].category in self.families]
        return own[0] if len({self.tree.nodes[x].category for x in own}) == 1 else None

    def would_block(self, nid):
        """選了這個節點會封鎖哪些（還沒選過、還沒被封鎖、等級已解鎖的）節點；選過的再選一次不會多封鎖"""
        if self.done(nid):
            return []
        return [c for c in self.active_conflicts(nid) if c not in self.blocked and not self.done(c)
                and self.unlocked(self.tree.nodes[c])]

    def take(self, nid):
        n = self.tree.nodes.get(nid)
        if n is None:
            return
        if n.root:
            self.add_family(n.category)
            return
        if n.category not in self.families:  # 狀態不完整（中途開始）：有這系列的升級卡就表示有這系列
            self.add_family(n.category)
        first = not self.done(nid)
        self.taken[nid] = self.taken.get(nid, 0) + 1
        if first:
            self.blocked |= set(self.active_conflicts(nid))
            for other in self.tree.same_name.get(_base(n.name), []):  # 同一技能出現在「不同」兩棵樹（不誤傷同系列的連鎖火球(二)）
                on = self.tree.nodes[other]
                if other != nid and on.category != n.category and all(c in self.families for c in on.cross):
                    self.taken.setdefault(other, 1)

    def to_json(self):
        # 一定要給複本：模擬選卡「上一題重選」存的是這個，給本體的話選下一張時備份會跟著被改，
        # 重選後選過的卡還留在狀態裡（2026-12-05 秘遁術增幅-乙 沒選卻顯示「這場第 2 次」）
        return {"families": list(self.families), "taken": dict(self.taken)}


_tree = None


def load(path=TREE_FILE):
    global _tree
    if _tree is None and Path(path).exists():
        _tree = Tree(path)
    return _tree


def overrides():
    try:
        return json.loads(OVERRIDES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def card_node(tree, cid, entry, ov=None):
    """卡片資料庫的一筆 → 節點 id（node_overrides.json 優先）"""
    ov = overrides() if ov is None else ov
    if cid in ov:
        return ov[cid] or None
    nid, _ = tree.match_card(entry.get("family", ""), entry.get("title", ""), entry.get("desc", ""),
                             entry.get("level", ""))
    return nid


# ---------- 指令 ----------
def check():
    tree = load()
    idx = localdata.Store("cards").load()
    ov = overrides()
    miss = 0
    for cid, e in sorted(idx.items()):
        if cid in ov:
            nid, s = ov[cid], "手動"
        else:
            nid, s = tree.match_card(e["family"], e["title"], e["desc"], e.get("level", ""))
        if not nid:
            miss += 1
        mark = "  " if nid else "✗ "
        print(f"{mark}{cid} {e['family']:<8} {e['title']:<12} → {nid or '（對不到）'} {s}")
    n = len(idx)
    print(f"\n對應率 {n - miss}/{n} = {(n - miss) / max(1, n):.0%}；對不到的可以在 "
          f"{OVERRIDES.relative_to(ROOT)} 手動寫 {{\"卡片id\": \"系列:節點名\"}}")


def selftest():
    tree = load()
    ok = True

    def expect(cond, msg):
        nonlocal ok
        print(("  OK " if cond else "  NG ") + msg)
        ok &= bool(cond)

    print(f"節點 {len(tree.nodes)}（含 {len(tree.categories)} 個系列根節點）")
    n = tree.nodes.get("閃電雲:奇點")
    expect(n and set(n.requires) == {"閃電雲:閃電雲擴張", "閃電雲:閃電雲持續"} and n.unlock_level == 21,
           "奇點 需要 閃電雲擴張＋閃電雲持續、LV21 解鎖")
    s = TreeState(tree)
    expect(not s.can_take("閃電雲:閃電雲擴張"), "沒有閃電雲時不會出閃電雲的升級卡")
    expect(s.can_take("閃電雲:閃電雲"), "沒有閃電雲時可以出「獲得閃電雲」")
    s.take("閃電雲:閃電雲")
    expect(s.can_take("閃電雲:閃電雲擴張") and not s.can_take("閃電雲:奇點"), "有閃電雲後可出擴張、還不能出奇點")
    s.take("閃電雲:閃電雲擴張"); s.take("閃電雲:閃電雲持續")
    expect(s.can_take("閃電雲:奇點"), "擴張＋持續都有後可以出奇點")
    s20 = s.copy(); s20.levels = {"閃電雲": 20}
    expect(not s20.can_take("閃電雲:奇點"), "閃電雲 Lv.20 不會出 LV21 解鎖的奇點")
    s20.levels = {"閃電雲": 20, "雷電": 5}
    expect(not s20.can_take("閃電雲:奇點"), "看的是閃電雲自己的等級，不是別的系列")
    s20.levels = {"閃電雲": 21}
    expect(s20.can_take("閃電雲:奇點"), "閃電雲 Lv.21 就會出奇點")
    expect(not s.can_take("閃電雲:雷電引導") or "雷電" in s.families, "雷電引導 要先有雷電系列")
    s.take("閃電雲:增幅閃電雲傷害")
    expect(not s.can_take("閃電雲:雷電引導"), "沒有雷電系列時不出雷電引導")
    s.add_family("雷電")
    expect(s.can_take("閃電雲:雷電引導"), "有雷電系列後可以出雷電引導")
    s.take("閃電雲:閃電雲裂變")
    expect("閃電雲:奇點" in s.blocked and not s.can_take("閃電雲:奇點"), "選了閃電雲裂變就封鎖奇點")
    t = TreeState(tree)
    t.take("太陽光線:太陽光線"); t.add_family("冰矛")
    t.take("太陽光線:冰凍光線")
    expect(not t.can_take("太陽光線:衰弱光線"), "選了冰凍光線後衰弱光線被封鎖")
    t2 = TreeState(tree)
    t2.take("閃電雲:閃電雲")
    for _ in range(3):
        t2.take("閃電雲:增幅閃電雲傷害")
    expect(t2.can_take("閃電雲:增幅閃電雲傷害"), "技能卡會重複出現：增幅閃電雲傷害 選 3 次後還會出")
    before = set(t2.available()); t2.take("閃電雲:增幅閃電雲傷害")
    expect(set(t2.available()) == before, "再選一次已經點過的卡，不會開通新的選項")
    a, b = "月光線:月光折射之1", "月光線:月光折射之2"
    if a in tree.nodes and b in tree.nodes:
        t3 = TreeState(tree)
        t3.take("月光線:月光線")
        expect(t3.step(a) == a, "還沒選過月光折射：卡片對到之1")
        t3.take(a)
        expect(t3.step(a) == b, "選過之1 後再出月光折射 = 之2")
        t3.take(t3.step(a))
        expect(t3.step(a) == b and t3.level(a) == 1, "之2 也選了：之1 不會被算成選 2 次")
    t4 = TreeState(tree)
    fire, sand = "火球:衝擊強化", "沙暴:衝擊強化(沙暴)"
    expect(t4.own_same(fire) is None, "圖示不明的「衝擊強化」：火球、沙暴都沒有就不猜")
    t4.add_family("沙暴")
    expect(t4.own_same(fire) == sand, "這場只有沙暴：「衝擊強化」是沙暴的")
    t4.add_family("火球")
    expect(t4.own_same(fire) is None, "火球、沙暴都有：分不出來就不猜")
    expect(t4.own_same("冰雪監獄:水遁術磨練") == "冰雪監獄:水遁術磨練", "只有一個系列有的卡不受影響")
    own = {x: getattr(tree.own_icon(x), "name", None) for x in ("水遁術磨煉", "秘遁術增幅-丙", "增幅雷遁術傷害", "秘遁術增幅",
                                                              "火遁術磨煉", "穿透強化", "冰晶破裂")}
    expect(list(own.values()) == ["水遁術磨練", "秘遁術增幅-丙", "雷遁術增幅", None, None, None, None],
           "圖示是卡片自己的：只有遁術的跨系列卡，標題讀不完整的不算")
    # 跨系列前置、同系列帶括號、等級解除衝突、等級改前置、等級取代、單向衝突
    expect("冰矛:極限的冰矛" in tree.nodes["冰雪監獄:兇霜"].requires, "兇霜正確解析跨系列前置 冰矛:極限的冰矛")
    tf = TreeState(tree, {"火球": 22})
    tf.add_family("火球"); tf.take("火球:連鎖火球")
    expect(not tf.done("火球:連鎖火球(二)") and tf.can_take("火球:連鎖火球(二)"), "選了連鎖火球不會誤把連鎖火球(二)設成已選")
    expect("火球:焰爆術" in tf.blocked, "火球 Lv.22 選連鎖火球會封鎖焰爆術")
    tf25 = TreeState(tree, {"火球": 25})
    tf25.add_family("火球"); tf25.take("火球:連鎖火球")
    expect("火球:焰爆術" not in tf25.blocked and tf25.can_take("火球:焰爆術"), "火球 Lv.25 解除衝突且不需爆炸火球即可出焰爆術")
    tn21 = TreeState(tree, {"閃電網": 21})
    tn21.add_family("閃電網"); tn21.take("閃電網:高頻電網")
    expect(not tn21.can_take("閃電網:電網加載") and tn21.can_take("閃電網:電網過積載(超負荷)"), "閃電網 Lv.21 電網加載被過積載取代")
    tk = TreeState(tree)
    tk.add_family("苦無"); tk.add_family("火球")
    tk.take("苦無:苦無強化"); tk.take("苦無:爆炸苦無"); tk.take("苦無:火焰苦無")
    expect(tk.can_take("苦無:擴散苦無"), "單向衝突：選了火焰苦無後仍可出擴散苦無")
    print("全部通過" if ok else "有失敗")
    return ok


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.update:
        update()
    if a.check:
        check()
    if a.selftest:
        sys.exit(0 if selftest() else 1)
