"""
檢查選卡學得像不像你、你換選法後多快跟上。改 brain.py 或 sim.py 的出題前後各跑一次來比。

用法: python learncheck.py [每個角色幾個模擬使用者，預設 4]
只讀 logs/ 和 config.json，不會改到紀錄和設定；主迴圈執行中也能跑。不到 1 分鐘。

1. 真實回答：把 logs/sim.jsonl 從第一題重來一遍，每題先猜再學，看猜中幾成、學一題多久。
   對照 = 紀錄裡的 pred（回答當時的程式猜的）。
2. 換選法：從學到的選法抽出「模擬使用者」，照他的喜好回答真正的出題（sim.Session），從某一場起換選法。
   每隔幾題拿實戰出過的卡考一次（這些場次不拿來挑題），跟他換選法之前的準確率比。
   模擬使用者的喜好形狀跟 brain.py 假設的一樣，所以只能比「哪種做法學得快」，準確率本身以第 1 項為準。
"""
import os

for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(_k, "1")  # 要在載入 numpy 之前：平行跑時一個程序用一個核心
import copy
import ctypes
import json
import random
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from ctypes import wintypes
from pathlib import Path

import numpy as np

import brain as brainmod
import loadouts
import sim
import tree as treemod

WORKERS = 6                    # 平行跑幾個（優先權最低，不跟遊戲搶）
ASK_AT = (0, 5, 10, 20, 40, 80)  # 換選法後答了幾題時考一次
EXAM = 150                     # 考題：每個角色的任務、陰陽之鏡各最多幾題
CHANGES = {"沒有換": 0, "換一個主力": 1, "換三個主力": 3, "全部重洗": None}  # 最喜歡的幾個系列跟最不喜歡的對調


def card_of(o):
    return {"node": o.get("node"), "name": o.get("family"), "ult": o.get("ult")}


def answers():
    """紀錄檔裡的每一題回答，讀不懂的跳過"""
    if not brainmod.ANSWERS.exists():
        return
    for line in brainmod.ANSWERS.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            if brainmod.brief(r):
                yield r
        except (ValueError, AttributeError):
            continue


def replay(tree, cfg):
    """真實回答先猜再學：學完的 Brain、[(猜對幾成, 當時的程式猜對幾成)]、[學一題幾秒]"""
    b = empty_brain(tree, cfg)
    out, secs = [], []
    for r in answers():
        st, picked = r["state"], brainmod.chosen_of(r)
        own = st.get("own") if st.get("own") is not None else brainmod.own_sub(cfg, start=st.get("start"))[0]
        pred = b.choose_many([card_of(o) for o in r["options"]], brainmod.state_from_snapshot(tree, st), len(picked),
                             st.get("start"), st.get("stage"), own)[0]
        t = time.perf_counter()
        b._learn(r)
        secs.append(time.perf_counter() - t)
        out.append((len(set(pred) & set(picked)) / len(picked), brainmod.hit_rate(r)))
    return b, out, secs


def empty_brain(tree, cfg):
    keep, brainmod.ANSWERS = brainmod.ANSWERS, Path(tempfile.gettempdir()) / "沒有這個檔.jsonl"
    try:
        return brainmod.Brain(tree, cfg)
    finally:
        brainmod.ANSWERS = keep


def exam(real, tree, char, rnd):
    """(考題, 考題的場次)：這個角色實戰出過的卡，任務、陰陽之鏡各最多 EXAM 題，照場次抽"""
    runs = {}
    for run, qs in real.runs.items():
        if qs and qs[0]["char"] == char:
            runs.setdefault(qs[0]["need"], []).append((run, qs))
    out, used = [], set()
    for v in runs.values():
        v = rnd.sample(v, max(1, len(v) // 5))  # 拿兩成的場次來考
        used |= {run for run, _ in v}
        qs = [q for _, q in v for q in q]
        out += real.load(rnd.sample(qs, min(EXAM, len(qs))))
    return out, used


def a_user(brain, char, rng):
    """模擬使用者的喜好：從這個角色學到的選法抽一個"""
    b = brain.people[char]
    return rng.multivariate_normal(b.m, b.S, method="cholesky")


def new_taste(brain, w, k, rng):
    """換選法：最喜歡的 k 個系列跟最不喜歡的對調（None = 全部系列洗牌），「獲得X」和升級卡一起換"""
    fams = list(brain.ups)
    parts = {c: ([brain.slot[f"{c}:{c}"]], brain.ups[c]) for c in fams if f"{c}:{c}" in brain.slot}
    fams = sorted(parts, key=lambda c: -w[parts[c][1]].mean())
    if k is None:
        to = dict(zip(fams, rng.permutation(fams)))
    else:
        low = rng.permutation(fams[-8:])[:k]
        to = {**dict(zip(fams[:k], low)), **dict(zip(low, fams[:k]))}
    out = w.copy()
    for a, b in to.items():
        for ia, ib in zip(parts[a], parts[b]):
            out[ia] += w[ib].mean() - w[ia].mean()
    return out


def answer(rng, u, n):
    """照喜好 u 選 n 張（越喜歡越常選，跟真人一樣不是每次都一致）"""
    left, out = list(range(len(u))), []
    for _ in range(n):
        out.append(left.pop(rng.choice(len(left), p=brainmod.softmax(u[left]))))
    return out


_W = {}


def _init():
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = wintypes.HANDLE  # 不設型別的話 64 位元會傳錯，優先權沒改到
    k.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.SetPriorityClass(k.GetCurrentProcess(), 0x40)  # IDLE_PRIORITY_CLASS：電腦有空才跑
    tree, cfg = treemod.load(), json.loads((brainmod.ROOT / "config.json").read_text(encoding="utf-8"))
    real = sim.Decisions(tree).sync()
    real.sync = lambda: real  # 主迴圈還在往後寫，測試期間固定用這份
    _W.update(tree=tree, cfg=cfg, brain=brainmod.Brain(tree, cfg), real=real, log=brainmod.ANSWERS.read_bytes(), exam={})


def one_user(char, change, seed):
    """一個模擬使用者從頭到尾：{答了幾題: 考試準確率}（-1 = 換選法之前）、出的題猜對幾成、答一題最慢幾秒"""
    tree, cfg = _W["tree"], _W["cfg"]
    with tempfile.TemporaryDirectory() as tmp:
        brainmod.ANSWERS = sim.SIM_LOG = Path(tmp) / "sim.jsonl"
        sim.SESSION = Path(tmp) / "session.json"
        sim.SIM_LOG.write_bytes(_W["log"])
        b = copy.copy(_W["brain"])
        b.rows = list(b.rows)  # refresh 會直接改這個清單，別跟下一個模擬使用者共用
        s = sim.Session(tree, cfg, b)
        s.rnd = random.Random(seed)
        if char not in _W["exam"]:
            qs, used = exam(_W["real"], tree, char, random.Random(1))
            _W["exam"][char] = used, [(q["need"], b.matrix([s.card_input(n) for n in q["offer"]],
                                                          brainmod.state_from_snapshot(tree, q["state"]),
                                                          q["state"].get("stage"), q["state"].get("start"))) for q in qs]
        used, qs = _W["exam"][char]
        s.real = copy.copy(_W["real"])
        s.real.runs = {k: v for k, v in s.real.runs.items() if k not in used}
        s.real.sync = lambda: s.real
        slots = [o["slot"] for o in s.loadout_options() if (o["char"] or {}).get("id") == char]
        rng = np.random.default_rng(seed)
        w0 = a_user(b, char, rng)
        w1 = w0 if CHANGES[change] == 0 else new_taste(b, w0, CHANGES[change], rng)

        def score(w):
            m = b.people[char].m
            return float(np.mean([len(set(np.argsort(-(X @ w))[:n]) & set(np.argsort(-(X @ m))[:n])) / n for n, X in qs]))
        got, asked, slow = {-1: score(w0)}, [], 0.0
        for i in range(ASK_AT[-1] + 1):
            if i in ASK_AT:
                got[i] = score(w1)
            if s.run.get("choosing") or s.run.get("done"):
                s.wait()
                s.new_run(slots[rng.integers(len(slots))])
            X = b.matrix([s.card_input(n) for n in s.offer], s.state, s.stage_info(), s.run["start"])
            t = time.perf_counter()
            last = s.pick(answer(rng, X @ w1, s.need))
            slow = max(slow, time.perf_counter() - t)
            asked.append(len(set(last["pred"]) & set(last["chosen"])) / len(last["chosen"]))
    return got, float(np.mean(asked)), slow


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    users = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    tree, cfg = treemod.load(), json.loads((brainmod.ROOT / "config.json").read_text(encoding="utf-8"))
    b, got, secs = replay(tree, cfg)
    if not got:
        print("模擬選卡尚無回答，無法檢查")
        return
    print(f"真實回答 {len(got)} 題，每題先猜再學（學一題中位數 {np.median(secs) * 1000:.1f} 毫秒、最慢 {max(secs) * 1000:.0f} 毫秒）")
    for name, part in (("全部", got), ("最近 400 題", got[-400:])):
        old = [o for _, o in part if o is not None]
        print(f"  {name}：猜中 {np.mean([g for g, _ in part]):.1%}" + (f"（回答當時的程式 {np.mean(old):.1%}）" if old else ""))
    # 模擬使用者要用這個角色的出戰組合開場、拿他的實戰紀錄來考：現在沒有出戰組合、或沒打過的角色測不了
    ready = {loadouts.char_of(slot=int(k), cfg=cfg) for k, sk in (cfg.get("loadout_skills") or {}).items()
             if any(tree.category_of(c) for c in sk or [])}
    ready &= {q["char"] for qs in sim.Decisions(tree).sync().runs.values() for q in qs}
    chars = [who for who, p in b.people.items() if p.n >= 50 and who in ready - {None}]
    if not chars:
        print("沒有「答滿 50 題、有出戰組合、有實戰紀錄」的角色，跳過換選法的測試")
        return
    print(f"換選法：{len(chars)} 個角色 × {users} 個模擬使用者（% = 跟換選法之前比）")
    with ProcessPoolExecutor(WORKERS, initializer=_init) as pool:
        jobs = {ch: [pool.submit(one_user, c, ch, seed) for c in chars for seed in range(users)] for ch in CHANGES}
        for ch, fs in jobs.items():
            res = [f.result() for f in fs]
            base = np.mean([r[0][-1] for r in res])
            at = "  ".join(f"{i} 題 {np.mean([r[0][i] for r in res]) / base:.0%}" for i in ASK_AT)
            back = np.mean([r[0][40] >= 0.9 * r[0][-1] for r in res])
            print(f"  {ch}：之前 {base:.1%} → {at}　（40 題時個人回到 90% 的有 {back:.0%}，出的題猜中 {np.mean([r[1] for r in res]):.0%}，"
                  f"答一題最慢 {max(r[2] for r in res) * 1000:.0f} 毫秒）", flush=True)


if __name__ == "__main__":
    main()
