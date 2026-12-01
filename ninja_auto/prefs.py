"""
從你的「N 選 1」紀錄算出每張卡的偏好分數（Plackett-Luce / Bradley-Terry 模型）

每一題: options = [卡A, 卡B, 卡C], chosen = 卡B
模型: 每張卡有強度 s，選到 i 的機率 = s_i / (選項裡所有 s 的總和)
用 MM 演算法找出最符合你所有選擇的 s，再換成類似 Elo 的分數（1500 為平均）
"""
import json
import math
import random
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PREFS = ROOT / "logs" / "prefs.jsonl"


def load():
    if not PREFS.exists():
        return []
    return [json.loads(l) for l in PREFS.read_text(encoding="utf-8").splitlines() if l.strip()]


def _dump(rows):
    PREFS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def add(options, chosen, **extra):
    PREFS.parent.mkdir(exist_ok=True)
    with open(PREFS, "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "options": options, "chosen": chosen, **extra}, ensure_ascii=False) + "\n")


def add_many(rows):
    """一次寫入多筆（手動拖曳排序用，同一個 batch 會一起被「上一步」取消）"""
    PREFS.parent.mkdir(exist_ok=True)
    with open(PREFS, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def undo():
    """取消最後一個動作（一題回答，或一次拖曳產生的整批紀錄）"""
    rows = load()
    if rows:
        b = rows[-1].get("batch")
        rows.pop()
        while b and rows and rows[-1].get("batch") == b:
            rows.pop()
        _dump(rows)
    return len(rows)


def _events(answers):
    return [(a["options"], a["chosen"], float(a.get("w", 1))) for a in answers
            if a.get("chosen") in a.get("options", []) and len(a["options"]) >= 2]


def offsets(answers):
    """手動拖曳造成的加減分 {id: 分數}"""
    off = Counter()
    for a in answers:
        if a.get("adjust"):
            off[a["adjust"]] += a.get("delta", 0)
    return off


def strengths(ids, answers, iters=300):
    """Plackett-Luce 強度（MM 演算法，可加權），再套上手動加減分"""
    events = _events(answers)
    s = {i: 1.0 for i in ids}
    by_item = {}
    wins = Counter()
    for opts, ch, w in events:
        wins[ch] += w
        for i in opts:
            s.setdefault(i, 1.0)
            by_item.setdefault(i, []).append((opts, w))
    # 先驗：每張卡和一張強度 1 的虛擬卡各贏一次、輸一次，避免只選過一次就變無限大
    for _ in range(iters):
        s = {i: (wins[i] + 1.0) / (2.0 / (v + 1.0) + sum(w / sum(s[j] for j in o) for o, w in by_item.get(i, ())))
             for i, v in s.items()}
    for i, d in offsets(answers).items():
        if i in s:
            s[i] *= 10 ** (d / 400)
    return s


def fit(ids, answers, iters=300):
    """回傳 {id: rating}（含手動加減分）；沒被比較過的卡是 1500"""
    return {i: round(1500 + 400 * math.log10(v), 1) for i, v in strengths(ids, answers, iters).items()}


def move_row(order, ratings, cid, new_index):
    """
    手動把 cid 拖到排名第 new_index 位（拿掉自己之後的位置）：
    把它的分數設成新位置上下兩張卡的中間，記成一筆「手動加減分」。
    之後的回答照常累積，加減分保留，所以它會跟著新的回答微調。
    """
    rest = [i for i in order if i != cid]
    new_index = max(0, min(new_index, len(rest)))
    if new_index == order.index(cid):
        return None
    hi = ratings[rest[new_index - 1]] if new_index > 0 else None
    lo = ratings[rest[new_index]] if new_index < len(rest) else None
    if hi is None:
        target = lo + 20
    elif lo is None:
        target = hi - 20
    else:
        target = (hi + lo) / 2
    return {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "adjust": cid,
            "delta": round(target - ratings[cid], 2)}


def compare_counts(answers):
    """每張卡被比較過幾次（手動拖曳也算一次，這樣才會被套用）"""
    c = Counter()
    for a in answers:
        if a.get("adjust"):
            c[a["adjust"]] += 1
        elif a.get("chosen"):
            for i in a["options"]:
                c[i] += 1
    return c


def next_question(ids, answers, ratings=None, k=3, history_sets=(), seen=None):
    """
    出題（主動學習）：挑「選完之後排名最會變清楚」的組合。
      - 兩張卡的強度越接近（勝率越靠近 50%），比一次的資訊越多
      - 被比較得越少／結果越矛盾的卡，排名越不確定，越優先
      - 遊戲裡越常出現的卡越重要；實際一起出現過的組合加分
      - 問過（或跳過）的同一組會降低優先度，避免一直重複
    """
    ids = list(ids)
    if len(ids) < 2:
        return []
    k = max(2, min(k, len(ids)))
    s = strengths(ids, answers, iters=200)
    seen = seen or {}

    def p(i, j):
        return s[i] / (s[i] + s[j])

    info = {i: 0.5 for i in ids}
    for opts, _, w in _events(answers):
        for i in opts:
            if i in info:
                info[i] += w * sum(p(i, j) * (1 - p(i, j)) for j in opts if j != i and j in s)
    unc = {i: 1.0 / info[i] for i in ids}
    imp = {i: 1.0 + math.log1p(seen.get(i, 0)) / 3 for i in ids}

    asked = Counter(tuple(sorted(a["options"])) for a in answers if a.get("options"))
    hist = {tuple(sorted(dict.fromkeys(h))) for h in history_sets}

    def pv(i, j):
        q = p(i, j)
        return q * (1 - q) * (unc[i] + unc[j]) * math.sqrt(imp[i] * imp[j])

    def value(q):
        v = sum(pv(a, b) for n, a in enumerate(q) for b in q[n + 1:])
        key = tuple(sorted(q))
        v *= 0.3 ** asked[key]
        if key in hist:
            v *= 1.3
        return v

    # 候選：價值最高的前 40 對，k=3 時再補最好的第三張
    pairs = sorted(((pv(a, b), a, b) for n, a in enumerate(ids) for b in ids[n + 1:]), reverse=True)[:40]
    cands = []
    for _, a, b in pairs:
        q = [a, b]
        while len(q) < k:
            q.append(max((c for c in ids if c not in q), key=lambda c: value(q + [c])))
        cands.append(q)
    cands += [list(h)[:k] for h in hist if len(h) >= k and all(i in s for i in h)]
    scored = sorted(((value(q), q) for q in cands), key=lambda x: -x[0])
    # 從前幾名裡依價值加權抽一個，避免跳過後又出一模一樣的題
    top = scored[:5]
    q = list(random.choices([q for _, q in top], weights=[v for v, _ in top])[0])
    random.shuffle(q)
    return q
