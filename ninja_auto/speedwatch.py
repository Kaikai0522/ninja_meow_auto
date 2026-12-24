"""
戰鬥速度監看：遊戲時鐘（battleinfo 讀的「04:52」）走幾秒 ÷ 實際過幾秒，比平常慢很多就告訴主迴圈

正常的速度只有幾檔（2026-12-12～24 的 2,200 多場幾乎都是 1.5、1.8 或 1.9 倍），遊戲卡頓時整場一起變慢。
2026-12-24 01:09～03:04 掉到 0.6～1.3 倍，19 場多花約 60 分鐘，點擊也常常沒反應，當時沒有任何提示。
「平常」用最近幾場自己比，不寫死倍率：每個人的加速（鞋子、月票…）不一樣。
"""
from collections import deque
from statistics import median

WIN = 30             # 累積這麼多秒沒被選卡打斷的戰鬥算一次速度（誤差約 3%）
GAP = 20             # 前後兩次讀到的時鐘最多隔幾秒：再久中間可能暫停過
MAX = 4              # 時鐘走得比這個倍率還快 = 數字讀錯
LOW, OK = 0.72, 0.76  # 低於平常的 LOW 算變慢、回到 OK 以上算恢復。加速到期 1.9 → 1.5（0.79）不算變慢
N = 3                # 連續幾次才算（約 1 分半的戰鬥），避免一次讀錯或短暫卡頓就通知
RUNS, MIN_RUNS = 20, 3  # 「平常」= 最近 RUNS 場速度的第 75 百分位，不到 MIN_RUNS 場先不判斷


class SpeedWatch:
    def __init__(self, hist=()):
        self.hist = deque(hist, maxlen=RUNS)  # 最近幾場的速度
        self.event = None    # 剛變慢 ("slow", 現在, 平常)／剛恢復 ("ok", 現在, 平常)，主迴圈看過就清掉
        self.base = None     # 變慢當時的平常速度；None = 現在沒有變慢
        self.streak = 0
        self.new_run()

    def new_run(self):
        self.got = []        # 這場量到的速度
        self.dt = self.dc = 0.0
        self.prev = None     # 上一次讀到的 (時間, 時鐘)

    def pause(self):
        """選卡、轉盤這些遊戲時鐘會停住的畫面：前後兩次讀數不能相減"""
        self.prev = None

    def feed(self, clock, now):
        """戰鬥中每次讀到時鐘就叫一次"""
        if clock is None:
            return
        prev, self.prev = self.prev, (now, clock)
        if prev is None:
            return
        dt, dc = now - prev[0], clock - prev[1]
        if not (0 < dt <= GAP and 0 < dc <= MAX * dt):  # 暫停中（沒走）、換了一場、讀錯數字
            return
        self.dt, self.dc = self.dt + dt, self.dc + dc
        if self.dt >= WIN:
            v = self.dc / self.dt
            self.dt = self.dc = 0.0
            self.got.append(v)
            self._judge(v)

    def usual(self):
        if len(self.hist) < MIN_RUNS:
            return None
        return sorted(self.hist)[min(len(self.hist) - 1, int(len(self.hist) * .75))]

    def _judge(self, v):
        slow = self.base is not None
        base = self.base if slow else self.usual()
        if base is None:
            return
        self.streak = self.streak + 1 if (v >= OK * base if slow else v < LOW * base) else 0
        if self.streak >= N:
            self.streak, self.base = 0, None if slow else base
            self.event = ("ok" if slow else "slow", v, base)

    def end_run(self):
        """一場結束：回傳這場的速度（沒量到是 None），記進「平常」"""
        v = round(median(self.got), 2) if self.got else None
        if v is not None:
            self.hist.append(v)
        self.new_run()
        return v


def _selftest():
    def play(w, speed, secs, t=0.0, c=0):
        for i in range(0, secs + 1, 5):
            w.feed(int(c + i * speed), t + i)
        e, w.event = w.event, None
        return e and e[0]
    w = SpeedWatch()
    for _ in range(3):
        assert play(w, 1.9, 120) is None
        assert abs(w.end_run() - 1.9) < .06
    assert play(w, 1.5, 200) is None and abs(w.end_run() - 1.5) < .06  # 加速到期：不算變慢
    w.feed(100, 0); w.feed(100, 5); w.feed(100, 10)                   # 暫停中：時鐘沒走，不算
    w.feed(900, 15); w.feed(118, 20)                                   # 讀錯數字：不算
    assert not w.got and w.dt == 0
    w.new_run()
    assert play(w, 1.0, 80) is None                                    # 才 1 分多鐘：還不通知
    w.pause()
    assert play(w, 1.0, 60, 500, 300) == "slow" and play(w, 0.6, 300, 600, 400) is None  # 只通知一次
    w.end_run()
    assert play(w, 1.9, 60) is None and play(w, 1.9, 120, 200, 300) == "ok"
    print("speedwatch selftest ok")


if __name__ == "__main__":
    _selftest()
