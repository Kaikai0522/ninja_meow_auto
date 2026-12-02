"""
技能卡偏好選擇器：用實際出現過的技能卡（完整名稱/等級/效果）出「2 選 1」或「3 選 1」，
你選完後自動算出每張卡的分數，按「套用」寫進 config.json 給 auto_skill.py 使用。

用法: python picker.py   （會自動開瀏覽器，網頁都關掉後幾秒自己結束）
"""
import csv
import json
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import cards
import prefs

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
LOG = ROOT / "logs" / "picks.csv"
PORT = 8765


def history_sets():
    """實際遊戲裡一起出現過的卡片組合（picks.csv 的 id1~id3）"""
    out = []
    if LOG.exists():
        for r in csv.DictReader(open(LOG, encoding="utf-8-sig")):
            ids = [r.get(k) for k in ("id1", "id2", "id3") if r.get(k)]
            if len(ids) >= 2:
                out.append(ids)
    return out


def state():
    db = cards.CardDB()
    answers = prefs.load()
    ratings = prefs.fit(list(db.data), answers)
    cnt = prefs.compare_counts(answers)
    off = prefs.offsets(answers)
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    applied = cfg.get("card_scores", {})
    items = [{"id": cid, "family": e["family"], "title": e.get("title", ""), "level": e.get("level", ""),
              "desc": e.get("desc", ""), "seen": e.get("seen", 0), "rating": ratings.get(cid, 1500), "n": cnt[cid],
              "adj": round(off.get(cid, 0))}
             for cid, e in db.data.items()]
    items.sort(key=lambda x: (-x["rating"], -x["n"]))
    return db, answers, ratings, {"cards": items, "answered": sum(1 for a in answers if a.get("chosen")),
                                  "applied": bool(applied) and applied == {i["id"]: round(i["rating"], 1) for i in items if i["n"] > 0}}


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


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        if path == "/":
            return self._send(200, (ROOT / "picker.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/ping":
            TABS.ping(parse_qs(u.query).get("tab", [""])[0])
            return self._send(200, {"ok": True})
        if path == "/api/state":
            return self._send(200, state()[3])
        if path == "/api/question":
            k = int(parse_qs(u.query).get("k", ["3"])[0])
            db, answers, ratings, _ = state()
            seen = {cid: e.get("seen", 0) for cid, e in db.data.items()}
            return self._send(200, {"options": prefs.next_question(list(db.data), answers, ratings, k,
                                                                   history_sets(), seen)})
        if path == "/api/similar":
            cid = parse_qs(u.query).get("id", [""])[0]
            db = cards.CardDB()
            if cid not in db.data:
                return self._send(404, {"error": "找不到這張卡"})
            return self._send(200, {"similar": [{"id": o, "sim": v, "same": same, "title": db.data[o].get("title", ""),
                                                 "level": db.data[o].get("level", ""), "seen": db.data[o].get("seen", 0)}
                                                for o, v, same in db.similar(cid)]})
        if path.startswith("/card/"):
            cid = path[len("/card/"):].removesuffix(".png")
            p = cards.CARD_DIR / f"{cid}.png"
            if cid.startswith("c") and cid[1:].isdigit() and p.exists():
                return self._send(200, p.read_bytes(), "image/png")
        return self._send(404, b"", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/bye":  # navigator.sendBeacon，關分頁時送
            TABS.bye(parse_qs(u.query).get("tab", [""])[0])
            return self._send(200, {"ok": True})
        b = self._body()
        if self.path == "/api/answer":
            prefs.add(b["options"], b.get("chosen"))
        elif self.path == "/api/move":
            _, _, ratings, st = state()
            order = [c["id"] for c in st["cards"]]
            row = prefs.move_row(order, ratings, b["id"], int(b["index"])) if b.get("id") in order else None
            if row:
                prefs.add_many([row])
        elif self.path == "/api/undo":
            prefs.undo()
        elif self.path in ("/api/merge", "/api/delete"):
            # 自動選技能執行中也可以：它下次查卡前會重讀資料庫
            db = cards.CardDB()
            try:
                if self.path == "/api/merge":
                    db.merge(b["id"], b["into"])
                    print(f"[card] 已把 {b['id']} 合併到 {b['into']}")
                else:
                    db.delete(b["id"])
                    print(f"[card] 已刪除 {b['id']}")
            except KeyError:
                return self._send(404, {"error": "找不到這張卡"})
        elif self.path == "/api/apply":
            _, _, _, st = state()
            scores = {i["id"]: round(i["rating"], 1) for i in st["cards"] if i["n"] > 0}
            cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
            cfg["card_scores"] = scores
            CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[save] 已套用 {len(scores)} 張卡的分數到 config.json")
        else:
            return self._send(404, b"", "text/plain")
        self._send(200, state()[3])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else PORT
    ThreadingHTTPServer.allow_reuse_address = False  # Windows 上 True 會讓兩個選擇器搶同一個埠
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        url = f"http://127.0.0.1:{port}/"
        print(f"選擇器好像已經開著了（{url}），直接幫你開瀏覽器。要重開請先關掉舊的選擇器視窗。")
        webbrowser.open(url)
        return
    url = f"http://127.0.0.1:{port}/"
    print(f"選擇器已開啟: {url}  （關掉網頁就結束）")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    def watch():
        while not TABS.should_exit():
            time.sleep(1)
        print("[exit] 網頁都關了，選擇器結束")
        srv.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    srv.server_close()


if __name__ == "__main__":
    main()
