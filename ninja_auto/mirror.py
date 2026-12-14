"""
陰陽之鏡（大廳 → 試煉 → 陰陽之鏡）：屬性選擇、挑隊伍、4 選 2 選卡、任務成功／失敗之後怎麼走

規則（2026-12-11 使用者定的，見 docs/dev/screens.md「陰陽之鏡」）：
- 屬性照面板「要打的屬性」（config mirror_elements）的順序打；今天沒開放（灰色）的跳過，勾的全部沒開放就停
- 同一層連輸 mirror_retry 次 → 這個屬性結束，換下一個；打到最後一層（沒有入場按鈕）也換下一個
- 隊伍沒有選項，一律自動：畫面上沒有禁止符號的隊伍裡，主技能是這個遁的優先，再來副技能是的；
  同一級照配裝頁的優先順序（loadout_order），沒排的照編號。配裝頁沒填角色技能的隊伍不選
"""
import re
import time

import cv2
import numpy as np

import tree as treemod

ELEMENTS = ("秘遁", "火遁", "風遁", "雷遁", "水遁", "土遁")  # 面板的選項；畫面上中間秘遁，外圈 12 點起順時針 火風雷水土
SLOTS = 10
BASE_W = 1440

# ---------- 座標（寬 1440，Google Play 版 751×1335 視窗實機量的，2026-12-11）----------
MAIN_TRIAL = (1237, 1860)          # 主畫面「大廳」分頁右邊的「試煉」按鈕
TRIAL_TITLE = (20, 140, 500, 940)  # (y0, y1, x0, x1) 試煉頁最上面「試煉」
TRIAL_MIRROR = (353, 2068)         # 試煉頁第三格「陰陽之鏡」的「入場訓練」（第二格聯合強化訓練也叫入場訓練，別點錯）
SELECT_TITLE = (150, 420, 300, 1140)  # 屬性選擇頁「陰陽之鏡」
# 屬性選擇頁每個屬性的圓心；開放的有顏色（水 0.68、雷 0.41），沒開放的是灰的（0.00）
ELEMENT_POS = {"秘遁": (725, 1342), "火遁": (725, 824), "風遁": (1208, 1150), "雷遁": (1026, 1764),
               "水遁": (412, 1754), "土遁": (230, 1150)}
ELEMENT_R, OPEN_TH = 110, 0.1
PAGE_TITLE = (180, 300, 30, 340)   # 屬性頁左上「水遁鏡」
PAGE_BTN = (2170, 2340, 450, 1000)  # 屬性頁下方橘色按鈕的字：「入場」或「我的位置」（不在最新一層時）
PAGE_BTN_TAP = (723, 2253)
LEVEL_TEXT = (150, 420, 300, 1140)  # 任務成功畫面的「第46層」
# 屬性頁右邊 10 組隊伍頭像：不能用的有紅色禁止符號（0.23~0.25，能用的 0.00）；選中的那組編號是金色（V 236，其他 90）
TEAM_X, TEAM_Y0, TEAM_DY, TEAM_R = 1304, 1064, 153.5, 62
BAN_TH = 0.12
BADGE_DX, BADGE_DY, BADGE_V = -54, -50, 180
# 4 選 2 選卡畫面：4 張卡（寬 334、間距 355，y 1240~2058，比任務的卡小約 17%），下面一顆「確認」
CARD_W, CARD_Y = 334, (1240, 2058)
# 卡片中心：技能剩不多時不到 4 張（2026-12-11 實機：2 張在 372、1079 = 4 張版面兩兩中間）。
# 3 張、1 張還沒看過，先猜兩種排法（照 4 張的間距置中、平均分），對不上的版面不會被選到
LAYOUTS = [(195, 550, 905, 1260), (372, 725, 1079), (252, 725, 1198), (372, 1079), (725,)]
HEAD_Y, HEAD_TH = (1250, 1320), 0.6  # 卡片標題底色（有卡 ≥ 0.65、卡片中間的空隙 0.0）
CARD_ICON_Y = 1467                 # 卡片圖示圓心
CARD_SCALE = (CARD_Y[1] - CARD_Y[0]) / 985  # 跟任務的卡（auto_skill 裁 985 高）比的大小
ICON_SCALE = 0.9                   # 圖示裁切半徑 = 任務的 ICON_R × 這個（2026-12-11 量的：0.83 時冰霜監獄只有 0.61，0.9 時 0.66~0.70、認對的卡 0.66~0.99）
CONFIRM = (723, 2379)
PROGRESS = (840, 920, 560, 890)    # 選卡畫面「1/3」「2/2」進度字（同一組卡 0、換一組 ≥ 4.3（最小 4.29），選卡時背景是停住的）
DISC_TH = 0.5                      # 圖示淺灰圓底（卡片 0.75~0.91、大招卡的頭像 0.15、其他畫面 ≤ 0.2）
GREEN_TH = 0.2                     # 選中的卡左邊綠框（選中 0.47~0.56、沒選 0.00）


def element_char(name):
    """「水遁」→「水」（tree.ELEMENT 的寫法）"""
    return (name or "").replace("遁", "")[:1]


def wanted(cfg):
    """面板勾的屬性（照順序），不認得的拿掉"""
    out = []
    for e in (cfg or {}).get("mirror_elements") or []:
        if e in ELEMENTS and e not in out:
            out.append(e)
    return out


def slot_elements(cfg, slot):
    """第 slot 組配裝角色的 (主技能的遁, 副技能的遁)，都是 set；面板沒標角色技能回傳 None"""
    own = ((cfg or {}).get("loadout_own") or {}).get(str(slot))
    if not own:
        return None
    fix = lambda xs: [treemod.ALIAS.get(c, c) for c in xs or []]
    own = fix(own)
    sub = [c for c in fix(((cfg or {}).get("loadout_sub") or {}).get(str(slot))) if c in own]
    el = lambda xs: {treemod.ELEMENT[c] for c in xs if c in treemod.ELEMENT}
    return el([c for c in own if c not in sub]), el(sub)


def rank_teams(cfg, element, usable=None):
    """打 element（「水遁」）可以用的隊伍，照要選的順序：[(第幾組, "主"/"副"), ...]。
    usable = 畫面上沒有禁止符號的組（None = 不知道，全部當可以用）。
    「出戰組合」頁關掉「可換成這組」的組不選（跟任務換配裝同一份 loadout_auto）。
    回傳 (排好的清單, 沒填角色技能、所以沒列進來的組)"""
    import loadouts
    e = element_char(element)
    pri = {s: i for i, s in enumerate(_order(cfg))}
    ok = loadouts.allowed(cfg)
    out, unknown = [], []
    for slot in range(1, SLOTS + 1):
        if (usable is not None and slot not in usable) or slot not in ok:
            continue
        els = slot_elements(cfg, slot)
        if els is None:
            unknown.append(slot)
            continue
        main, sub = els
        tier = 0 if e in main else 1 if e in sub else None
        if tier is not None:
            out.append((tier, pri.get(slot, len(pri)), slot, "主" if tier == 0 else "副"))
    out.sort()
    return [(slot, how) for _, _, slot, how in out], unknown


def _order(cfg):
    """配裝頁的優先順序（loadouts.order 的同一份 config）"""
    out = []
    for x in (cfg or {}).get("loadout_order") or []:
        if str(x).isdigit() and 1 <= int(x) <= SLOTS and int(x) not in out:
            out.append(int(x))
    return out


# ---------- 認畫面 ----------
def scaled(raw):
    k = BASE_W / raw.shape[1]
    return raw if raw.shape[1] == BASE_W else cv2.resize(raw, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


def _crop(s, box):
    y0, y1, x0, x1 = box
    return s[y0:y1, x0:x1]


def _read(s, box):
    import ocr
    return "".join(ocr.read_accurate(_crop(s, box))).replace(" ", "")


def page(s):
    """陰陽之鏡的頁面（s = 寬 1440）：("element", "水遁") 屬性頁 /("select", None) 屬性選擇頁 /
    ("trial", None) 試煉頁 / None。用 RapidOCR 讀標題，每個 0.1 秒，只在不是戰鬥、認不出來的畫面才讀"""
    # 標題不一定是「X遁鏡」：火遁是「火焰鏡」（2026-12-14 實機），只看第一個字
    m = re.search(r"([秘火風雷水土]).?鏡", _read(s, PAGE_TITLE))
    if m:
        return "element", m.group(1) + "遁"
    if "陰陽之鏡" in _read(s, SELECT_TITLE):
        return "select", None
    if "試煉" in _read(s, TRIAL_TITLE):
        return "trial", None
    return None


def opened(s):
    """屬性選擇頁上開放（有顏色）的屬性"""
    hsv = cv2.cvtColor(s, cv2.COLOR_BGR2HSV)
    out = set()
    for e, (x, y) in ELEMENT_POS.items():
        m = np.zeros(s.shape[:2], np.uint8)
        cv2.circle(m, (x, y - 20), ELEMENT_R, 1, -1)
        sat, v = hsv[..., 1][m > 0], hsv[..., 2][m > 0]
        if ((sat > 80) & (v > 80)).mean() >= OPEN_TH:
            out.add(e)
    return out


def teams(s):
    """屬性頁右邊的隊伍：(能用的組 set, 目前選的組 或 None)"""
    hsv = cv2.cvtColor(s, cv2.COLOR_BGR2HSV)
    usable, chosen = set(), None
    for i in range(SLOTS):
        y = int(TEAM_Y0 + TEAM_DY * i)
        m = np.zeros(s.shape[:2], np.uint8)
        cv2.circle(m, (TEAM_X, y), TEAM_R, 1, -1)
        h, sat, v = hsv[..., 0][m > 0], hsv[..., 1][m > 0], hsv[..., 2][m > 0]
        if (((h <= 8) | (h >= 172)) & (sat >= 140) & (v >= 120)).mean() < BAN_TH:
            usable.add(i + 1)
        bx, by = TEAM_X + BADGE_DX, y + BADGE_DY
        if np.median(hsv[by - 14:by + 14, bx - 14:bx + 14, 2]) >= BADGE_V:
            chosen = i + 1
    return usable, chosen


def team_point(slot):
    return TEAM_X, TEAM_Y0 + TEAM_DY * (slot - 1)


def button_text(s):
    return _read(s, PAGE_BTN)


def level_of(s):
    """任務成功畫面的「第N層」"""
    m = re.search(r"第(\d+)層", _read(s, LEVEL_TEXT))
    return int(m.group(1)) if m else None


def _head(s, cx):
    hsv = cv2.cvtColor(s[HEAD_Y[0]:HEAD_Y[1], cx - 140:cx + 140], cv2.COLOR_BGR2HSV)
    return float((hsv[..., 2] >= 90).mean())


def card_boxes(s):
    """畫面上的卡片 [(左, 右)]：第一個「每個位置都有卡、淺灰圓底至少 張數-1 個（大招卡是頭像）」的版面；都不是 → []"""
    for xs in LAYOUTS:
        if all(_head(s, x) >= HEAD_TH for x in xs) and \
                sum(_disc(s, x, CARD_ICON_Y) >= DISC_TH for x in xs) >= max(1, len(xs) - 1):
            return [(x - CARD_W // 2, x + CARD_W - CARD_W // 2) for x in xs]
    return []


def _disc(s, cx, cy):
    hsv = cv2.cvtColor(s[cy - 100:cy + 100, cx - 100:cx + 100], cv2.COLOR_BGR2HSV)
    m = np.zeros((200, 200), np.uint8)
    cv2.circle(m, (100, 100), 95, 1, -1)
    cv2.circle(m, (100, 100), 60, 0, -1)
    return float(((hsv[..., 1] <= 45) & (hsv[..., 2] >= 175))[m > 0].mean())


def is_pick(s, btn):
    """4 選 2 選卡畫面：下面中間有「確認」，認得出卡片版面（見 card_boxes；技能剩不多時只有 2 張）。
    btn = auto_skill.orange_button 找到的橘色按鈕中心"""
    if btn is None or abs(btn[0] - CONFIRM[0]) > 60 or abs(btn[1] - CONFIRM[1]) > 60:
        return False
    return bool(card_boxes(s))


def picked(s):
    """每張卡各自選了沒（左邊綠框）"""
    out = []
    for x0, _ in card_boxes(s):
        hsv = cv2.cvtColor(s[1300:2000, x0 - 6:x0 + 10], cv2.COLOR_BGR2HSV)
        g = ((hsv[..., 0] >= 45) & (hsv[..., 0] <= 85) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 150)).mean()
        out.append(bool(g >= GREEN_TH))
    return out


def progress_sig(s):
    """進度字「1/3」的白字遮罩（縮小）：連續兩組卡長得一樣時（技能快拿完，只差等級數字）靠它分辨換了一組"""
    g = cv2.cvtColor(_crop(s, PROGRESS), cv2.COLOR_BGR2GRAY)
    m = (g >= 200).astype(np.float32) * 255
    return cv2.resize(m, (66, 16), interpolation=cv2.INTER_AREA)


def crop_cards(s, icon_r):
    """每張卡：(圖示, 卡片) 都縮放成任務卡的大小（auto_skill 的 ICON_R、cards.W×H），系列圖示庫和文字比對才能共用。
    卡片照任務的裁法（圖示圓心上 285、下 700、左右 215，乘上大小比例）"""
    out = []
    f = CARD_SCALE
    for x0, x1 in card_boxes(s):
        cx, cy = (x0 + x1) // 2, CARD_ICON_Y
        r = int(round(icon_r * ICON_SCALE))
        icon = cv2.resize(s[cy - r:cy + r, cx - r:cx + r], (2 * icon_r, 2 * icon_r), interpolation=cv2.INTER_AREA)
        card = s[int(cy - 285 * f):int(cy + 700 * f), int(cx - 215 * f):int(cx + 215 * f)]
        card = cv2.resize(card, (430, 985), interpolation=cv2.INTER_AREA)
        out.append({"icon": icon, "card": card, "center": (cx, (CARD_Y[0] + CARD_Y[1]) // 2)})
    return out


class Plan:
    """這次執行要打的屬性和進度：哪些結束了、這層連輸幾次"""

    def __init__(self, cfg):
        self.order = wanted(cfg)
        self.done = {}       # 屬性 → 結束的原因
        self.losses = 0      # 目前這層連輸幾次
        self.current = None  # 正在打的屬性
        self.last = None     # 最後入場的屬性（面板拿掉了也還記得剛打的是哪個，日誌用）

    def refresh(self, cfg):
        """面板改了屬性清單：新加的接著排，拿掉的不再打"""
        self.order = wanted(cfg)
        if self.current not in self.order:
            self.current = None
            self.losses = 0  # 連輸次數是那個屬性的，拿掉了就歸零

    def next(self, opened=None):
        """下一個要打的屬性（opened = 畫面上開放的屬性；None = 不知道）。沒開放的記成結束"""
        for e in self.order:
            if e in self.done:
                continue
            if opened is not None and e not in opened:
                self.done[e] = "今天沒開放"
                print(f"[鏡  ] {e}今天沒開放，跳過")
                continue
            return e
        return None

    def finish(self, element, why):
        self.done[element] = why
        self.losses = 0
        if self.current == element:
            self.current = None
        print(f"[鏡  ] {element}結束：{why}")

    def lost(self, limit):
        """輸了一場：回傳 True = 連輸到上限，這個屬性結束"""
        self.losses += 1
        return self.losses >= max(1, int(limit or 1))

    def won(self):
        self.losses = 0

    def summary(self):
        return "、".join(f"{e}（{self.done[e]}）" for e in self.order if e in self.done) or "沒有"


class Controller:
    """主迴圈在陰陽之鏡模式時，戰鬥以外的畫面交給這裡：主畫面 → 試煉 → 屬性選擇 → 屬性頁（挑隊伍、入場）。
    回傳的字串印在日誌；finished = 勾的屬性都結束了，主迴圈停止"""
    ACT_GAP = 1.5     # 兩次點擊至少隔幾秒（畫面換頁動畫）
    ENTER_WAIT = 6.0  # 按了入場後幾秒內同一頁不再動（Loading）
    NO_BTN = 6.0      # 屬性頁連續幾秒讀不到「入場」＝這個屬性打完最後一層了
    SEL_SETTLE = 0.5  # 屬性選擇頁：隔這麼久的兩張看到的開放屬性一樣才算數（換頁動畫中會看成灰的）
    BACK_MISS = 4     # 要返回卻找不到返回鍵幾次（每次隔 ACT_GAP）就通知

    def __init__(self, cfg, nav=None):
        self.cfg, self.nav = cfg, nav
        self.plan = Plan(cfg)
        self.act_t = 0.0
        self.enter_t = 0.0
        self.no_btn_t = 0.0
        self.finished = None   # 結束的原因（主迴圈看到就停）
        self.warned = set()
        self.level = None      # 剛打的是第幾層（任務成功畫面讀的）
        self.sel_seen = None   # 屬性選擇頁上次看到的 (開放的屬性, 時間)
        self.btn_seen_t = 0.0  # 上次在屬性頁讀按鈕字的時間（隔太久 = 離開過，讀不到入場的計時重來）
        self.back_miss = 0     # 連續找不到返回鍵幾次
        self.alert = None      # 要通知使用者的事（主迴圈通知完清掉）

    def refresh(self, cfg):
        self.cfg = cfg
        self.plan.refresh(cfg)

    def _tap(self, dev, raw, p):
        k = raw.shape[1] / BASE_W
        dev.tap(p[0] * k, p[1] * k)
        self.act_t = time.time()

    def _back(self, dev, raw, s, where="這個畫面"):
        """按返回鍵／叉叉。找不到就記一次（隔 ACT_GAP 再試），連續 BACK_MISS 次就通知使用者手動離開"""
        hit = self.nav.exit_button(s) if self.nav is not None else None
        if hit:
            self._tap(dev, raw, hit[1])
            self.back_miss = 0
            return True
        self.act_t = time.time()
        self.back_miss += 1
        if self.back_miss == self.BACK_MISS:
            self.alert = f"{where}找不到返回鍵，請手動回到陰陽之鏡的屬性選擇頁"
        return False

    def leave_task(self, dev, raw, s, where):
        """陰陽之鏡模式卻停在任務的畫面（任務大廳、關卡「?」）：按返回鍵回主畫面，主畫面再點「試煉」"""
        if self.busy():
            return None
        if self._back(dev, raw, s, where):
            return f"{where}：目前模式為陰陽之鏡 → 返回，前往「試煉」"
        return None

    def busy(self):
        return time.time() - self.act_t < self.ACT_GAP

    def on_main(self, dev, raw, s):
        """主畫面：在「大廳」分頁就點「試煉」，不然先點「大廳」分頁"""
        if self.nav is None or self.busy():
            return None
        if self.nav.task_score(s) >= 0.7:  # navigate.TASK_TH：「大廳」分頁有大顆「任務」
            self._tap(dev, raw, MAIN_TRIAL)
            return "主畫面：點「試煉」"
        import navigate
        self._tap(dev, raw, (navigate.NAV_LOBBY[0], s.shape[0] + navigate.NAV_LOBBY[1]))
        return "主畫面：點下方「大廳」分頁"

    def step(self, dev, raw, s, rs=None):
        """戰鬥以外、主迴圈認不出來的畫面：是陰陽之鏡的頁面就處理。回傳 (認得嗎, 日誌文字 或 None)"""
        pg = page(s)
        if pg is None:
            return False, None
        if self.busy():
            return True, None
        kind, el = pg
        if kind != "select":
            self.sel_seen = None
        if kind == "trial":
            self._tap(dev, raw, TRIAL_MIRROR)
            return True, "試煉：點陰陽之鏡「入場訓練」"
        if kind == "select":
            op, now = frozenset(opened(s)), time.time()
            prev = self.sel_seen
            if prev is None or prev[0] != op or now - prev[1] > 3:
                self.sel_seen = (op, now)  # 換頁動畫中可能看成灰的：等下一張看到一樣的才算
                return True, None
            if now - prev[1] < self.SEL_SETTLE:
                return True, None
            self.sel_seen = None
            e = self.plan.next(op)
            if e is None:
                self.finished = "選擇的屬性皆已完成或未開放：" + self.plan.summary()
                return True, None
            self.plan.current = e
            self._tap(dev, raw, ELEMENT_POS[e])
            return True, f"屬性選擇：點{e}"
        return True, self._element_page(dev, raw, s, el, rs)

    def _element_page(self, dev, raw, s, el, rs):
        plan = self.plan
        limit = max(1, int(self.cfg.get("mirror_retry", 3) or 1))
        if plan.current is None and el in plan.order and el not in plan.done:
            plan.current = el  # 開始時已經在這個屬性頁（或程式從戰鬥中開始、輸了回到這裡）
            if plan.losses >= limit:
                plan.finish(el, f"同一層連續失敗 {plan.losses} 次，換下個屬性")
        if el != plan.current:
            if self._back(dev, raw, s, f"{el}鏡"):
                return f"{el}鏡不是要進入的（{'結束了' if el in plan.done else '未選擇'}）→ 返回屬性選擇"
            return None
        if time.time() - self.enter_t < self.ENTER_WAIT:
            return None
        txt = button_text(s)
        now = time.time()
        gap, self.btn_seen_t = now - self.btn_seen_t, now
        if "我的位置" in txt:
            self.no_btn_t = 0.0
            self._tap(dev, raw, PAGE_BTN_TAP)
            return f"{el}鏡：按「我的位置」回到最新一層"
        if "入場" not in txt:
            if not self.no_btn_t or gap > 2:  # 隔很久才又看到屬性頁（離開過）：重新計時
                self.no_btn_t = now
            if now - self.no_btn_t >= self.NO_BTN:
                self.no_btn_t = 0.0
                plan.finish(el, "沒有入場按鈕（可能已到最後一層）")
                self._back(dev, raw, s, f"{el}鏡")
            return None
        self.no_btn_t = 0.0
        usable, chosen = teams(s)
        ranked, unknown = rank_teams(self.cfg, el, usable)
        unknown = [u for u in unknown if u in usable]
        if unknown and el not in self.warned:
            self.warned.add(el)
            print(f"[鏡  ] {el}鏡可用、但「出戰組合」頁尚未標示角色技能的組：{unknown}（不會選；要使用請到「出戰組合」頁按「選技能」標示角色自帶技能）")
        if not ranked:
            import loadouts
            # 只算開啟後會被選上的組（有這個遁的技能，或還沒標技能）
            fits, unlabeled = rank_teams(dict(self.cfg or {}, loadout_auto=None), el, usable)
            ok = loadouts.allowed(self.cfg)
            off = [s for s, _ in fits if s not in ok] + [s for s in unlabeled if s not in ok]
            why = []
            if unknown:
                why.append(f"第 {unknown} 組可用但「出戰組合」頁尚未標示角色技能")
            if off:  # 有組只是被關掉「可換成這組」
                why.append("請到「出戰組合」頁面開啟")
            plan.finish(el, "沒有能用的隊伍" + (f"（{'；'.join(why)}）" if why else ""))
            self._back(dev, raw, s, f"{el}鏡")
            return None
        slot, how = ranked[0]
        if chosen != slot:
            self._tap(dev, raw, team_point(slot))
            return f"{el}鏡：選第 {slot} 組隊伍（{how}技能是{el}）"
        if rs is not None:  # 這場的關卡資訊：選卡打分看角色、紀錄標成陰陽之鏡
            try:
                import loadouts
                names = loadouts.load_names()
                char = loadouts.char_of(slot, cfg=self.cfg, names=names)
                # slot：角色不知道（這組沒在任務打過）時，之後還能用第幾組補回角色
                rs.set_info({"stage": None, "mode": "mirror", "element": el, "char": char, "slot": slot,
                             "loadout": names[slot - 1] if slot <= len(names) else None})
                rs.ever_ended = True  # 從屬性頁按入場 = 這場從頭看起（任務靠大廳，鏡沒有大廳），不是程式啟動時已在戰鬥中
            except Exception as e:
                print(f"[warn] 記這場的隊伍失敗：{e}")
        self._tap(dev, raw, PAGE_BTN_TAP)
        self.enter_t = time.time()
        plan.last = el
        return f"{el}鏡：第 {slot} 組隊伍入場" + (f"（已連續失敗 {plan.losses} 次，重新進入）" if plan.losses else "")

    def on_clear(self, dev, raw, s, tap, again=False):
        """任務成功畫面：tap = 原始截圖座標的確認鈕。again = 這個畫面已經按過了（沒吃到再按，不重算）"""
        if self.busy():
            return None
        dev.tap(*tap)
        self.act_t = time.time()
        if again:
            return "任務成功畫面還在，再按一次確認"
        self.level = level_of(s)
        self.plan.won()
        return f"{self.plan.last or ''}鏡第 {self.level or '?'} 層：任務成功 → 確認"

    def on_fail(self, dev, raw, tap, again=False):
        """任務失敗畫面：tap = 寬 1440 座標的確認鈕（第一下常是關掉上面疊的「成長的TIP」）"""
        if self.busy():
            return None
        if again:
            self._tap(dev, raw, tap)
            return "任務失敗畫面還在，再按一次確認"
        el = self.plan.current
        shown = el or self.plan.last or ""
        limit = self.cfg.get("mirror_retry", 3)
        over = self.plan.lost(limit)  # 不知道是哪個屬性（程式從戰鬥中開始）也記：回到屬性頁認出屬性時再判斷
        n = self.plan.losses
        msg = f"{shown}鏡任務失敗（連續失敗 {n} 次）"
        if el and over:
            self.plan.finish(el, f"同一層連續失敗 {n} 次，換下個屬性")
            msg += " → 換下一個屬性"
        elif over:
            msg += " → 回到屬性頁再換下一個屬性"
        else:
            msg += " → 確認、再打一次"
        self._tap(dev, raw, tap)
        return msg


def _selftest():
    cfg = {"loadout_own": {"4": ["冰雪監獄", "閃電網"], "2": ["冰矛", "龍捲風"]},
           "loadout_sub": {"4": ["閃電網"], "2": ["冰矛"]}, "loadout_order": [4]}
    assert rank_teams(cfg, "水遁")[0] == [(4, "主"), (2, "副")], rank_teams(cfg, "水遁")
    assert rank_teams(cfg, "雷遁")[0] == [(4, "副")]
    assert rank_teams(cfg, "風遁")[0] == [(2, "主")]
    assert rank_teams(cfg, "水遁", usable={2, 7})[0] == [(2, "副")]
    assert rank_teams(cfg, "火遁") == ([], [1, 3, 5, 6, 7, 8, 9, 10])
    off4 = dict(cfg, loadout_auto=[1, 2, 3, 5])  # 第 4 組關掉「可換成這組」
    assert rank_teams(off4, "水遁")[0] == [(2, "副")]
    assert rank_teams(off4, "雷遁")[0] == []
    assert rank_teams(off4, "火遁") == ([], [1, 3, 5])
    p = Plan({"mirror_elements": ["火遁", "水遁", "雷遁"]})
    assert p.next({"水遁", "雷遁"}) == "水遁" and "火遁" in p.done
    assert not p.lost(3) and not p.lost(3) and p.lost(3)
    p.finish("水遁", "連輸 3 次")
    assert p.next({"水遁", "雷遁"}) == "雷遁"
    print("mirror selftest ok")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    _selftest()
