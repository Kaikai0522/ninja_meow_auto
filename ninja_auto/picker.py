"""
模擬選卡：照技能樹規則模擬一場場戰鬥（開場技能、技能欄、這關的 Boss），每次升級跳出 3 張卡，
你點你在遊戲裡會選的那張。也可以拿實戰出過的卡出題（sim.Session.new_real，輸的贏的都有）。每答 TRAIN_EVERY 題自動學一次（brain.train），結果寫進 config.json
（brain_weights、brain_taste），自動選技能就照你的選法挑卡（執行中的也會馬上換）。
另外有「卡片」頁可以合併/刪除截圖存錯的技能卡。

用法: python picker.py   （會自動開瀏覽器，網頁都關掉後幾秒自己結束）
"""
import json
import os
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import brain as brainmod
import cards
import localdata
import sim
import tree as treemod

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
PORT = 8765
TRAIN_EVERY = 10   # 每答幾題自動學一次


def load_cfg():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def save_keys(values):
    """只改指定的欄位、重讀再寫（面板、自動選技能可能剛寫過）"""
    cfg = load_cfg()
    cfg.update(values)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG)


class Tabs:
    """
    記錄開著的分頁，全部關掉就結束程式。面板用無視窗方式開選擇器，沒有「關掉視窗就結束」可用，
    以前關了網頁程式還一直在背景跑（佔著 8765 埠），要等關面板才停。
    - 每個分頁定時 /api/ping；關分頁（pagehide）送 /api/bye。最後一個分頁說 bye 後幾秒內沒有新分頁 → 結束
      （重新整理會先 bye 再 ping，所以要等一下）。
    - 瀏覽器整個被關掉或當掉、bye 沒送出去：背景分頁的計時器最慢約 1 分鐘一次，所以超過 STALE 秒沒 ping 才算關了。
    """
    GRACE, STALE = 5, 150

    def __init__(self):
        self.lock = threading.Lock()
        self.seen = {}  # 分頁 id → 最後一次 ping 的時間
        self.start = self.empty_since = time.time()

    def ping(self, tab):
        with self.lock:
            self.seen[tab] = time.time()

    def bye(self, tab):
        with self.lock:
            self.seen.pop(tab, None)
            if not self.seen:
                self.empty_since = time.time()

    def should_exit(self):
        now = time.time()
        with self.lock:
            for t in [t for t, v in self.seen.items() if now - v > self.STALE]:
                del self.seen[t]
                self.empty_since = now - self.GRACE  # 很久沒消息 = 早就關了，不用再等
            if self.seen:
                return False
            # 還沒有任何分頁連上（剛啟動、瀏覽器還在開）時多等一下
            wait = self.STALE if self.empty_since == self.start else self.GRACE
            return now - self.empty_since > wait


TABS = Tabs()


class App:
    """模擬的這一場 + 學習；所有請求共用一把鎖"""

    def __init__(self):
        self.lock = threading.Lock()
        self.tree = treemod.load()
        if self.tree is None:
            print("[init] 沒有技能樹資料，從 catshino.org 下載…")
            treemod.update()
            self.tree = treemod.load()
        self.session = sim.Session(self.tree, load_cfg())
        self.brain = brainmod.Brain(self.tree, load_cfg(), None)
        self.training = False
        self.train_error = None

    def fresh(self):
        cfg = load_cfg()
        self.session.cfg = cfg
        self.brain.refresh(cfg)
        return cfg

    # ---------- 學習 ----------
    def maybe_train(self, force=False):
        st = sim.stats()
        rep = sim._read_json(sim.REPORT, {})
        if self.training or not st["n"] or (not force and st["n"] - rep.get("n", 0) < TRAIN_EVERY):
            return False
        self.training = True
        threading.Thread(target=self._train, daemon=True).start()
        return True

    def _train(self):
        try:
            cfg = load_cfg()
            br = brainmod.Brain(self.tree, cfg, None)
            w, taste, rep = brainmod.train(br, sim.SIM_LOG, cfg)
            if w is not None:
                # 拿沒學過的場次考，學到的比預設準才套用；不到 2 場考不了、或沒比預設準（資料還太少或選得很隨機）
                # 就先不套用，自動選技能用預設選法
                cv = rep.get("cv")
                rep["applied"] = bool(cv) and cv["learned"] > cv["default"]
                save_keys({"brain_weights": w, "brain_taste": taste} if rep["applied"]
                          else {"brain_weights": None, "brain_taste": None})
                tmp = sim.REPORT.with_suffix(".tmp")
                tmp.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(sim.REPORT)
                for line in rep["text"].splitlines():
                    print("[train] " + line)
            self.train_error = None
        except Exception as e:  # 學失敗不影響繼續選
            self.train_error = str(e)
            print(f"[warn] 學習失敗：{e}")
        finally:
            self.training = False

    def learn_view(self, cfg):
        st = sim.stats()
        rep = sim._read_json(sim.REPORT, {})
        # 這場的角色看得到的偏好 = 共用的 + 角色自帶那套 + 這個角色自己的（還沒選配裝時只看共用的）
        run = self.session.run or {}
        owned = brainmod.owned_set(run.get("start"), run.get("own")) if run.get("start") else set()  # 副技能也是角色自帶的那套偏好
        taste = {c: self.brain.pref({"name": c}, owned, run.get("char")) for c in self.tree.categories}
        fam = sorted(((c, v) for c, v in taste.items() if abs(v) > 1e-3), key=lambda kv: -kv[1])
        w = cfg.get("brain_weights") or {}
        # 「在不在意」看權重的大小：預設是扣分的特徵（例如 Boss 吸收），學到扣得更多 = 更在意
        diffs = sorted(((k, abs(w[k]) - abs(brainmod.DEFAULT_W[k])) for k in w if k in brainmod.DEFAULT_W),
                       key=lambda kv: -abs(kv[1]))
        return {**st, "training": self.training, "error": self.train_error, "every": TRAIN_EVERY,
                "next": max(0, TRAIN_EVERY - (st["n"] - rep.get("n", 0))) if st["n"] else TRAIN_EVERY,
                "applied": bool(cfg.get("brain_taste") or cfg.get("brain_weights")),
                "report": {k: rep.get(k) for k in ("time", "n", "runs", "cv", "random", "train_acc", "applied")} if rep else None,
                "like": [{"name": c, "icon": sim.icon_of(c), "v": round(v, 2)} for c, v in fam[:5] if v > 0.02],
                "dislike": [{"name": c, "icon": sim.icon_of(c), "v": round(v, 2)} for c, v in fam[::-1][:3] if v < -0.02],
                "weights": [{"name": brainmod.LABEL[k], "d": round(v, 2), "w": round(w[k], 2)}
                            for k, v in diffs[:5] if abs(v) >= 0.05]}

    def view(self):
        cfg = self.fresh()
        return {"sim": self.session.view(self.brain), "learn": self.learn_view(cfg)}


APP = None


def card_list():
    db = cards.CardDB()
    return [{"id": cid, "family": e["family"], "title": e.get("title", ""), "level": e.get("level", ""),
             "desc": e.get("desc", ""), "seen": e.get("seen", 0)} for cid, e in db.data.items()]


def _file(path, ctype):
    return (path.read_bytes(), ctype) if path.exists() else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store" if ctype.startswith(("application", "text")) else "max-age=3600")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        q = parse_qs(u.query)
        if path == "/":
            return self._send(200, (ROOT / "picker.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/favicon.png":
            got = _file(ROOT / "icon.png", "image/png")
            return self._send(*((200, *got) if got else (404, b"", "text/plain")))
        if path == "/api/ping":
            TABS.ping(q.get("tab", [""])[0])
            return self._send(200, {"ok": True})
        if path == "/api/sim":
            with APP.lock:
                return self._send(200, APP.view())
        if path == "/api/cards":
            return self._send(200, {"cards": card_list()})
        if path == "/api/similar":
            cid = q.get("id", [""])[0]
            db = cards.CardDB()
            if cid not in db.data:
                return self._send(404, {"error": "找不到這張卡"})
            return self._send(200, {"similar": [{"id": o, "sim": v, "same": same, "title": db.data[o].get("title", ""),
                                                 "level": db.data[o].get("level", ""), "seen": db.data[o].get("seen", 0)}
                                                for o, v, same in db.similar(cid)]})
        got = None
        if path.startswith("/card/"):
            cid = path[len("/card/"):].removesuffix(".png")
            if localdata.is_id(cid, "c"):
                got = _file(localdata.Store("cards").image(cid), "image/png")
        elif path.startswith("/skill/"):
            name = path[len("/skill/"):].removesuffix(".png")
            if "/" not in name and "\\" not in name and ".." not in name:
                p = localdata.icon_path(name)
                got = _file(p, "image/png") if p else None
        elif path.startswith("/monster/"):
            mid = path[len("/monster/"):].removesuffix(".png")
            if localdata.is_id(mid, "m"):
                got = _file(localdata.Store("monsters").image(mid), "image/png")
        elif path.startswith("/char/"):
            pid = path[len("/char/"):].removesuffix(".png")
            if localdata.is_id(pid, "p"):
                got = _file(localdata.Store("characters").image(pid), "image/png")
        if got:
            return self._send(200, *got)
        return self._send(404, b"", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/bye":  # navigator.sendBeacon，關分頁時送
            TABS.bye(parse_qs(u.query).get("tab", [""])[0])
            return self._send(200, {"ok": True})
        b = self._body()
        if u.path in ("/api/merge", "/api/delete"):
            # 自動選技能執行中也可以：它下次查卡前會重讀資料庫
            db = cards.CardDB()
            try:
                if u.path == "/api/merge":
                    db.merge(b["id"], b["into"])
                    print(f"[card] 已把 {b['id']} 合併到 {b['into']}")
                else:
                    db.delete(b["id"])
                    print(f"[card] 已刪除 {b['id']}")
            except KeyError:
                return self._send(404, {"error": "找不到這張卡"})
            with APP.lock:
                APP.session.images = sim.card_images(APP.tree)
            return self._send(200, {"cards": card_list()})
        with APP.lock:
            APP.fresh()
            s = APP.session
            if u.path == "/api/pick":
                if s.pick(int(b.get("i", -1)), APP.brain) is None:
                    return self._send(400, {"error": "這場已選完"})
                APP.maybe_train()
            elif u.path == "/api/undo":
                if not s.undo():
                    return self._send(400, {"error": "這場尚未選卡，沒有上一題"})
            elif u.path == "/api/newrun":  # 沒帶 slot = 換一場（先抽 Boss、等你選配裝）；帶 slot = 用那組開場；real = 實戰題目
                if b.get("real"):
                    if not s.new_real():
                        return self._send(400, {"error": "實戰出現過的卡皆已答完，進入更多實戰關卡後會有新題目"})
                elif "slot" not in b:
                    s.wait()
                elif b["slot"] is None and s.loadout_options():
                    return self._send(400, {"error": "請選擇一組出戰組合"})
                elif not s.new_run(None if b["slot"] is None else int(b["slot"])):
                    return self._send(400, {"error": "這組出戰組合尚未填技能，請到控制面板「出戰組合」頁填寫"})
            elif u.path == "/api/train":
                if not APP.maybe_train(force=True) and not APP.training:
                    return self._send(400, {"error": "尚未回答，請先回答幾題"})
            else:
                return self._send(404, b"", "text/plain")
            return self._send(200, APP.view())


def main():
    global APP
    sys.stdout.reconfigure(encoding="utf-8")
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else PORT
    ThreadingHTTPServer.allow_reuse_address = False  # Windows 上 True 會讓兩個選擇器搶同一個埠
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        url = f"http://127.0.0.1:{port}/"
        print(f"模擬選卡已在執行（{url}），直接開啟瀏覽器。")
        webbrowser.open(url)
        return
    APP = App()
    url = f"http://127.0.0.1:{port}/"
    print(f"模擬選卡已開啟：{url}  （關閉網頁即結束）")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    with APP.lock:
        APP.maybe_train()  # 上次關掉前還有沒學到的回答

    def watch():
        while not TABS.should_exit():
            time.sleep(1)
        while APP.training:  # 學到一半別關
            time.sleep(0.5)
        print("[exit] 網頁都關了，模擬選卡結束")
        srv.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    srv.server_close()


if __name__ == "__main__":
    main()
