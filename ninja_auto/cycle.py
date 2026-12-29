"""
任務與陰陽之鏡循環（面板「設定 → 自動操作」，config cycle）：看飯糰數量決定現在進入任務還是陰陽之鏡

規則（2026-12-25 使用者定的，見 docs/dev/screens.md「任務與陰陽之鏡循環」）：
- 開始時先到「任務」頁面記下目前的出戰組合（在陰陽之鏡選隊伍，任務也會跟著變，回來才換得回去），再看飯糰決定去哪邊
- 飯糰達到 cycle_start → 進入任務；少於 cycle_low、或按「進入關門」跳「恢復飯糰」→ 進入陰陽之鏡
- 任務停止（失敗、沒 3 星又選「停止」、滿場數、卡住…）→ 這次執行只剩陰陽之鏡
- 陰陽之鏡的屬性都結束（出戰組合無法入場的也算）、飯糰還不夠 → 停在主畫面等飯糰恢復；
  兩邊都結束才停止，列出所有原因（report）

這裡只管判斷和讀數字，不點畫面。陰陽之鏡的頁面上沒有飯糰數量，用上次讀到的加恢復速度、加打鏡拿到的（won）
估計什麼時候夠，到了才回主畫面確認。
"""
import re
import time

REGEN = 600          # 每 10 分鐘恢復 1 個，到上限為止
MIRROR_RICE = 10     # 陰陽之鏡尾數 5 的層，任務成功給的飯糰（2026-12-28 比對 1420 張任務成功截圖，第 136～1200 層沒有例外）
WON_SAME = 30        # 同一層的獎勵幾秒內只算一次（打一層至少要一分鐘）
RECHECK = 600        # 飯糰數量讀不到時，隔這麼多秒再回主畫面試
WAIT_LOOK = 60       # 停在主畫面等飯糰時，每隔幾秒重讀一次（可能從信箱、廣告拿到）
READ_TRIES = 8       # 同一個畫面讀這麼多次都讀不到，就當作讀不到
# 飯糰數字的位置 (y0, y1, x0, x1)，寬 1440。左邊的飯糰圖示和「＋」要裁掉：
# 連著一起讀時「7/30」會變成「/30」、「14/30」會變成「+14/30」（751×1335 視窗的截圖）
BOX = {"main": (20, 125, 545, 722), "lobby": (130, 225, 545, 765)}


def _int(v, default):
    try:
        return max(1, int(v))
    except (TypeError, ValueError):
        return default


def parse(text):
    """「7/30」→ (7, 30)；讀不出來回 None"""
    m = re.search(r"(\d+)/(\d+)", text.replace(" ", "").replace(",", ""))
    return (int(m.group(1)), int(m.group(2))) if m and int(m.group(2)) > 0 else None


def read_rice(s, where):
    """s = 寬 1440 的畫面；where = "main" 主畫面「大廳」分頁、"lobby"「任務」頁面。回傳 (目前, 上限) 或 None"""
    import ocr
    y0, y1, x0, x1 = BOX[where]
    return parse("".join(ocr.read_accurate(s[y0:y1, x0:x1])))


class Cycle:
    TASK_KEYS = ("play_mode", "latest_tab", "repeat_tab", "repeat_stage")  # 改了這些，進關要的飯糰可能不同

    def __init__(self, cfg, disabled=False):
        self.disabled = disabled   # --advance：一律進入任務
        self.cfg = cfg
        self.reset()

    def reset(self):
        # 還沒讀到飯糰前先照「模式」選的那個（開始時可能已經在戰鬥中）
        self.side = "mirror" if self.cfg.get("play_target") == "mirror" else "task"  # task / mirror / wait
        self.known = False         # side 是確定的（讀過飯糰、或看到那邊才有的畫面）
        self.team_noted = False    # 記過任務用哪一組出戰組合了（這次執行一次）
        self._team, self._team_n = None, 0
        self.task_off = None       # 任務這次執行不再進入的原因
        self.mirror_off = None     # 陰陽之鏡的屬性都結束的原因：每個屬性一項的清單
        # 上一場留下的結算／失敗畫面還沒關掉：按確認離開，不算輸贏。任務停止時留下的；開始時就停在這種畫面也算
        # （本次執行沒打過那一場，算進去的話不是卡在失敗畫面，就是一開始就不再進入任務）
        self.leftover = True
        self.rice = None           # 最近一次讀到的 (目前, 上限, 時間)
        self.floor = 0             # 飯糰不足時學到的：至少要這麼多才進得了關
        self.hold = 0.0            # 這個時間前不回主畫面看飯糰
        self.parked = False        # 等飯糰時已經停在主畫面
        self._won = (None, 0.0)    # 上次算進獎勵的 (層數, 時間)
        self._seen, self._miss = None, 0

    @property
    def on(self):
        return bool(self.cfg.get("cycle")) and not self.disabled

    @property
    def low(self):
        return _int(self.cfg.get("cycle_low"), 1)

    @property
    def start(self):
        """達到這個數量才（重新）進入任務：兩個設定寫反、或實際進關要更多時取大的，不然會兩邊來回跑"""
        return max(_int(self.cfg.get("cycle_start"), 30), self.low, self.floor)

    def refresh(self, cfg):
        old, was = self.cfg, self.on
        self.cfg = cfg
        if self.on and not was:
            self.reset()
        elif any(old.get(k) != cfg.get(k) for k in self.TASK_KEYS):
            self.floor = 0
        if old.get("mirror_elements") != cfg.get("mirror_elements"):
            self.new_day()  # 執行中多選了屬性：再去陰陽之鏡看（已經結束的不會重來）

    # ---------- 開始時：記下任務的出戰組合 ----------
    @property
    def need_team(self):
        """還沒到「任務」頁面記下出戰組合：先去看，看完才決定去哪邊"""
        return self.on and not self.team_noted and not self.task_off

    def go_note(self):
        """在主畫面：先往「任務」頁面走。原本在陰陽之鏡的話，到了照開始時的規則決定（達到 cycle_start 才進入任務）"""
        if self.side != "task":
            self.side, self.known = "task", False

    def team_read(self, name):
        """「任務」頁面讀到的出戰組合名稱：連續兩次一樣才算。回傳 True = 可以記了、False = 還要再讀；
        一直讀不到就不記（回傳 None），不要卡在這裡"""
        same, self._team = bool(name) and name == self._team, name
        self._team_n += 1
        if same or self._team_n >= READ_TRIES:
            self.team_noted = True
            return True if same else None
        return False

    # ---------- 讀飯糰 ----------
    def new_screen(self):
        """換了畫面：之前讀到一半的不算"""
        self._seen, self._miss = None, 0

    def read(self, s, where, now=None):
        """連續兩次讀到一樣的才算（換頁、數字動畫中會讀錯）。回傳 True = 讀完了（可能讀不到）、False = 還要再一張"""
        try:
            r = read_rice(s, where)
        except Exception as e:
            r = None
            print(f"[warn] 讀飯糰數量失敗：{e}")
        if r is not None and r == self._seen:
            self.note(r, now)
            self.new_screen()
            return True
        self._seen = r
        self._miss += 1
        if self._miss < READ_TRIES:
            return False
        self.new_screen()
        self.rice = None
        self.hold = (now or time.time()) + RECHECK
        print("[warn] 讀不到飯糰數量，10 分鐘後再讀取")
        return True

    def note(self, r, now=None):
        self.rice = (r[0], r[1], now or time.time())
        self.hold = 0.0

    def won(self, level, now=None):
        """陰陽之鏡打贏第 level 層：獎勵有飯糰的話加進估計。回傳日誌文字 或 None"""
        if not level or level % 10 != 5 or self.rice is None:
            return None
        now = now or time.time()
        if self._won[0] == level and now - self._won[1] < WON_SAME:
            return None  # 同一個任務成功畫面中間閃過一張認不出的
        self._won = (level, now)
        n, cap, t = self.rice
        if n < cap:  # 先把到現在為止恢復的算進去：加了獎勵超過上限後就不再恢復。沒滿 10 分鐘的零頭留著
            k = min(cap - n, int((now - t) // REGEN))
            n, t = n + k, t + k * REGEN
        if n >= cap:
            t = now
        self.rice = (n + MIRROR_RICE, cap, t)
        return f"第 {level} 層獲得飯糰 {MIRROR_RICE} 個，估計目前有 {n + MIRROR_RICE} 個"

    def ready_at(self):
        """估計飯糰什麼時候達到 start（epoch 秒）；沒讀過 = 0（現在就去看），靠恢復到不了 = None"""
        if self.rice is None:
            return self.hold
        n, cap, t = self.rice
        if n >= self.start:
            return t
        return t + (self.start - n) * REGEN if self.start <= cap else None

    def due(self, now=None):
        """在陰陽之鏡、或停在主畫面等的時候：該回主畫面看飯糰了嗎"""
        now = now or time.time()
        if self.need_team:
            return True
        if self.task_off or now < self.hold:
            return False
        t = self.ready_at()
        return t is not None and now >= t

    # ---------- 決定去哪邊 ----------
    def _rest(self):
        return "mirror" if not self.mirror_off else "wait"

    def decide(self, ad=False):
        """讀完飯糰後決定 side。ad = 回到「任務」頁面就有飯糰廣告可以看（已經在進入任務時先去看，不急著換）"""
        old = (self.side, self.known)
        n = self.rice[0] if self.rice else None
        if self.task_off:
            self.side = self._rest()
        elif n is None:
            if not self.known:
                self.side = "task"  # 讀不到就先進入任務，飯糰不足會跳視窗
            elif self.side == "wait":
                pass
        elif self.side == "task" and self.known:
            if n < max(self.low, self.floor) and not ad:
                self.side = self._rest()
        else:
            self.side = "task" if n >= self.start else self._rest()
        self.known = True
        # 從陰陽之鏡回來看、還不夠又要回去：也印，不然看起來像白繞一趟（等飯糰時每分鐘讀，不印）
        if (self.side, True) != old or self.side == "mirror":
            self._say()
        return self.side

    def _say(self):
        n = f"飯糰 {self.rice[0]}/{self.rice[1]}" if self.rice else "讀不到飯糰數量"
        if self.side == "task":
            print(f"[auto] {n} → 進入任務")
            return
        what = "進入陰陽之鏡" if self.side == "mirror" else "停在主畫面等待飯糰恢復"
        if self.task_off:
            print(f"[auto] 本次執行不再進入任務 → {what}")
            return
        t = self.ready_at()
        when = "" if not self.rice else \
            f"（飯糰上限低於 {self.start}，無法只靠恢復達到）" if t is None else \
            f"（約 {time.strftime('%H:%M', time.localtime(t))} 達到 {self.start}）"
        print(f"[auto] {n} → {what}{when}")

    def seen(self, kind, live=None):
        """開始時已經在戰鬥中：看到只有其中一邊才有的畫面就知道是哪邊。任務失敗畫面兩邊一樣，
        所以戰鬥中右上角的「第 N 層」／「第 N 關門」也看（live = battleinfo.read_live 的結果）"""
        if self.known:
            return
        if live is not None:
            if live.get("floor") is not None:
                self.side, self.known = "mirror", True
            elif live.get("stage") is not None:
                self.side, self.known = "task", True
        elif kind in ("mcards", "clear"):
            self.side, self.known = "mirror", True
        elif kind in ("cards", "wheel"):
            self.side, self.known = "task", True
        elif kind == "result":
            self.side = "task"  # 結算完回主畫面照飯糰數量重新決定

    def short(self, n=None):
        """按「進入關門」跳「恢復飯糰」：n = 視窗後面讀到的飯糰數量（只讀一次，進關前連續讀到兩次的那個優先）"""
        n = (self.rice[0], self.rice[1]) if self.rice else n
        if n:
            self.note(n)
            self.floor = max(self.floor, min(n[0] + 1, n[1]))  # 不超過上限，不然靠恢復永遠回不了任務
        else:
            self.hold = time.time() + RECHECK
        self.side, self.known = self._rest(), True
        self._say()

    def stop_task(self, why):
        """任務這次執行不再進入（可能還停在任務的結算／失敗畫面，主迴圈按確認離開）"""
        self.task_off, self.leftover = why, True
        self.side, self.known = self._rest(), True

    def stop_mirror(self, why):
        """陰陽之鏡的屬性都結束了（why = 每個屬性的原因）。回傳 True = 任務還可以進入（等飯糰）"""
        self.mirror_off = list(why) or ["尚未選擇屬性"]
        self.side, self.known, self.parked = "wait", True, False
        return not self.task_off

    def report(self):
        """兩邊都結束而停止：列出所有原因，一行一項（2026-12-29 協作者選的寫法）"""
        return "\n".join(["任務與陰陽之鏡皆已結束。", f"任務：{self.task_off}。", "陰陽之鏡：", *self.mirror_off])

    def new_day(self):
        """凌晨換日（開放的屬性換了）、改了要進入的屬性、或無法入場的屬性改選了出戰組合：陰陽之鏡重新算"""
        self.mirror_off = None
        if self.side == "wait":
            self.side = "mirror"


def _selftest():
    def make(n=None, noted=True, **kw):
        c = Cycle({"cycle": True, "cycle_start": 30, "cycle_low": 1, "play_mode": "latest", **kw})
        c.team_noted = noted
        if n is not None:
            c.note((n, 30))
        return c
    assert parse("7/30") == (7, 30) and parse("1,570/30") == (1570, 30) and parse("/30") is None
    assert make(30).decide() == "task" and make(29).decide() == "mirror" and make().decide() == "task"
    # 進入任務後用到不足為止，之後要達到 30 才回去
    c = make(56)
    c.decide()
    c.note((3, 30))
    assert c.decide() == "task"
    c.short((3, 30))
    c.note((29, 30))
    assert c.decide() == "mirror" and not c.due() and c.due(time.time() + REGEN + 1)
    # 門檻比進關要的還低：學到至少要幾個，不來回跑
    c = make(5, cycle_start=5)
    c.decide()
    c.short((5, 30))
    assert c.decide() == "mirror"
    c.note((6, 30))
    assert c.decide() == "task"
    # 少於 cycle_low：有飯糰廣告可以看就先去看
    c = make(30, cycle_low=10)
    c.decide()
    c.note((9, 30))
    assert c.decide(ad=True) == "task" and c.decide() == "mirror"
    # 上限到不了設定的數量：不會回主畫面看
    c = make(29, cycle_start=40)
    assert c.decide() == "mirror" and not c.due(time.time() + 1e7)
    # 打鏡拿到的飯糰：尾數 5 的層才有，加上到現在恢復的（零頭留著），夠了就回主畫面看；實際讀到的為準
    c = make(0, cycle_start=16)
    c.decide()
    t = c.rice[2]
    assert c.won(684, t) is None and c.won(None, t) is None and c.rice[0] == 0
    assert c.won(685, t + REGEN * 2.5) and c.rice == (12, 30, t + REGEN * 2)
    assert c.won(685, t + REGEN * 2.5 + 5) is None and c.rice[0] == 12  # 同一個畫面又認到一次
    assert not c.due(t + REGEN * 5.9) and c.due(t + REGEN * 6 + 1)
    assert c.won(695, t + REGEN * 5) and c.due(t + REGEN * 5)
    c.note((3, 30))
    assert c.decide() == "mirror" and not c.due()
    # 已經到上限就不再恢復；設定的數量超過上限時，靠獎勵也到得了
    c = make(29, cycle_start=40)
    c.decide()
    t = c.rice[2]
    assert c.won(5, t + REGEN * 9) and c.rice[0] == 40 and c.due(t + REGEN * 9)
    c = make()  # 沒讀到過飯糰：照原本 10 分鐘後再看
    assert c.won(5) is None and c.rice is None
    # 任務停止：這次執行只剩陰陽之鏡；兩邊都結束才停
    c = make(30)
    c.decide()
    c.stop_task("本場僅 2 星")
    assert c.decide() == "mirror" and not c.due(time.time() + 1e7) and not c.stop_mirror(["水遁（完成）", "火遁（今天沒開放）"])
    assert c.report() == "任務與陰陽之鏡皆已結束。\n任務：本場僅 2 星。\n陰陽之鏡：\n水遁（完成）\n火遁（今天沒開放）"
    # 陰陽之鏡先結束：等飯糰，換日後再去
    c = make(10)
    c.decide()
    assert c.stop_mirror(["水遁（完成）"]) and c.side == "wait"
    c.new_day()
    assert c.side == "mirror"
    # 恢復飯糰視窗後面的數字讀錯：以進關前讀到的為準；沒讀過時學到的也不超過上限
    c = make(6)
    c.short((60, 30))
    assert c.floor == 7
    c = make()
    c.short((60, 30))
    assert c.start == 30
    # 開始時已在戰鬥中：右上角的層數／關卡號碼就分得出來，之後的任務失敗才不會算錯邊
    c = make()
    c.seen(None, {"floor": 1080, "stage": None})
    assert c.side == "mirror" and c.known
    c = make(play_target="mirror")
    c.seen(None, {"floor": None, "stage": None})
    assert not c.known
    c.seen(None, {"floor": None, "stage": 790})
    assert c.side == "task" and c.known
    # 開始時已經在陰陽之鏡：先回去記任務的出戰組合，再照開始時的規則決定
    c = make(29, noted=False)
    c.seen("mcards")
    assert c.side == "mirror" and c.need_team and c.due()
    c.go_note()
    assert c.side == "task" and c.team_read("大河") is False and c.team_read("大河") and not c.need_team
    assert c.decide() == "mirror" and not c.due()
    # 開始時在任務戰鬥中：飯糰還夠就繼續進入任務
    c = make(5, noted=False)
    c.seen("cards")
    c.go_note()
    assert c.decide() == "task"
    # 名稱讀不到：不會卡住；任務停止後不用再看
    c = make(5, noted=False)
    assert [c.team_read("") for _ in range(READ_TRIES)][-1] is None and not c.need_team
    c = make(5, noted=False)
    c.stop_task("失敗")
    assert not c.need_team
    print("cycle selftest ok")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    _selftest()
