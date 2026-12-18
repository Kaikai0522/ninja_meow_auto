"""看廣告的今日進度（logs/ads_today.json）：ads.py 寫、面板「看廣告」頁讀。只用標準函式庫（面板不載入 OpenCV）。

遊戲每天 04:00 換日（docs/game_guide.md），換日前的進度不算今天的。每個地點存：
  done = 這次看了幾支（同一天累加）、left = 最後一次在遊戲裡看到的剩餘次數（None = 今天還沒看過那個地點）、
  next = 飯糰下次可以看的時間（epoch 秒，冷卻 5 分鐘）
"""
import json
import time
from pathlib import Path

PATH = Path(__file__).resolve().parent / "logs" / "ads_today.json"
RESET_HOUR = 4
PLACES = ("exchange", "rice", "gacha", "research", "workshop", "fortune",
          "double")   # double = 任務結算畫面的「獲得2倍!」（主迴圈打任務時看，「開始看廣告」不看）


def game_day(t=None):
    """遊戲的「今天」：04:00 前算前一天"""
    return time.strftime("%Y-%m-%d", time.localtime((time.time() if t is None else t) - RESET_HOUR * 3600))


def load():
    """今天的進度 {地點: {"done": n, "left": k 或 None, "next": 秒或 None}}；檔案是昨天的或讀不到就全部從頭"""
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict) or d.get("day") != game_day():
        d = {"day": game_day()}
    for p in PLACES:
        v = d.get(p)
        d[p] = {"done": 0, "left": None, "next": None, **(v if isinstance(v, dict) else {})}
    return d


def update(place, **kw):
    """改一個地點的進度（done 傳增加的支數，用 add=n）並存檔"""
    d = load()
    add = kw.pop("add", 0)
    d[place]["done"] += add
    d[place].update(kw)
    d["updated"] = time.time()
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(PATH)
    except OSError:
        pass
    return d
