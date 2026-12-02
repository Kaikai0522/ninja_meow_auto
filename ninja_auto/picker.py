"""
技能卡偏好選擇器：用實際出現過的技能卡（完整名稱/等級/效果）出「2 選 1」或「3 選 1」，
你選完後自動算出每張卡的分數，按「套用」寫進 config.json 給 auto_skill.py 使用。

用法: python picker.py   （會自動開瀏覽器，關掉這個視窗就結束）
"""
import csv
import json
import sys
import threading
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
    print(f"選擇器已開啟: {url}  （關掉這個視窗就結束）")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
