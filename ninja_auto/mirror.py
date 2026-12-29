"""
陰陽之鏡（大廳 → 試煉 → 陰陽之鏡）：屬性選擇、挑隊伍、4 選 2 選卡、任務成功／失敗之後怎麼走

規則（2026-12-11 使用者定的，見 docs/dev/screens.md「陰陽之鏡」）：
- 屬性照面板「要打的屬性」（config mirror_elements）的順序打；今天沒開放（灰色）的跳過，勾的全部沒開放就停
- 同一層連輸 mirror_retry 次 → 這個屬性結束，換下一個；打到最後一層（沒有入場按鈕）也換下一個
- 任務與陰陽之鏡循環時，選的那組不能用只結束那個屬性，換下一個（2026-12-29 協作者要求，skip_blocked）
- 隊伍照面板「各屬性的出戰組合」（config mirror_teams = {"水遁": 4}）選的打，不自動挑（2026-12-22 協作者要求）；
  選的那組不能用（禁止符號、點了選不到）或沒選 → 通知並停止，不換別組、也不換下一個屬性
"""
import re
import time
from pathlib import Path

import cv2
import numpy as np

from scaling import BASE_W, scaled

ELEMENTS = ("秘遁", "火遁", "風遁", "雷遁", "水遁", "土遁")  # 面板的選項；畫面上中間秘遁，外圈 12 點起順時針 火風雷水土
SLOTS = 10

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
# 屬性頁右邊 10 組隊伍頭像：不能用的有紅色禁止符號（紅圈＋右上到左下的斜線）；選中的那組編號是金色（V 236，其他 90）
TEAM_X, TEAM_Y0, TEAM_DY = 1304, 1064, 153.5
# 認形狀，不能只數頭像裡有多少紅色：粉紅色頭髮的角色會被當成禁止符號（2026-12-22 回報，秘遁鏡第 7 組）。
# 紅圈、斜線上的紅色比例取小的：禁止 ≥ 0.4（縮小壓縮過的回報截圖；原圖 ≥ 0.7），能用的 ≤ 0.05
BAN_RING, BAN_SLASH, BAN_TH = (58, 66), (-1, 8), 0.2
BADGE_DX, BADGE_DY, BADGE_V = -54, -50, 180
# 4 選 2 選卡畫面：4 張卡（寬 334、間距 355，y 1240~2058，比任務的卡小約 17%），下面一顆「確認」
CARD_W, CARD_Y = 334, (1240, 2058)
# 卡片中心：技能剩不多時不到 4 張（2026-12-11 實機：2 張在 372、1079 = 4 張版面兩兩中間）。
# 3 張在 252、725、1198（2026-12-29 實機）；372、725、1079 是之前猜的排法，留著，對不上的版面不會被選到
LAYOUTS = [(195, 550, 905, 1260), (372, 725, 1079), (252, 725, 1198), (372, 1079), (725,)]
HEAD_Y, HEAD_TH = (1250, 1320), 0.6  # 卡片標題底色（有卡 ≥ 0.65、卡片中間的空隙 0.0）
# 認出的卡片以外還亮著的比例上限：超過 = 還有別張卡（卡片還沒發完，或張數不對）。
# 只用在不到四張的版面。模擬只發出一部分卡，漏了別張卡時 ≥ 0.25
REST_TH = 0.2
CARD_ICON_Y = 1467                 # 卡片圖示圓心
CARD_SCALE = (CARD_Y[1] - CARD_Y[0]) / 985  # 跟任務的卡（auto_skill 裁 985 高）比的大小
ICON_SCALE = 0.9                   # 圖示裁切半徑 = 任務的 ICON_R × 這個（2026-12-11 量的：0.83 時冰霜監獄只有 0.61，0.9 時 0.66~0.70、認對的卡 0.66~0.99）
CONFIRM = (723, 2379)
PROGRESS = (840, 920, 560, 890)    # 選卡畫面「1/3」「2/2」進度字（同一組卡 0、換一組 ≥ 4.3（最小 4.29），選卡時背景是停住的）
# 選卡畫面固定的那行字「請選擇想學習的2個忍術。」，範本只取「請選擇想學習的」（後面的數字可能會變）
PICK_TEXT, PICK_TH = (890, 1026, 298, 833), 0.6
DISC_TH = 0.5                      # 那行字對不上時的備援：圖示淺灰圓底（一般卡 0.75~0.91、雙颱風 0.44、大招卡的頭像 0.15）
GREEN_TH = 0.2                     # 選中的卡左邊綠框（選中 0.47~0.56、沒選 0.00）


def wanted(cfg):
    """面板勾的屬性（照順序），不認得的拿掉"""
    out = []
    for e in (cfg or {}).get("mirror_elements") or []:
        if e in ELEMENTS and e not in out:
            out.append(e)
    return out


def team_of(cfg, element):
    """面板替這個屬性選的隊伍（第幾組，1~10）；沒選回傳 None"""
    v = str(((cfg or {}).get("mirror_teams") or {}).get(element, ""))
    return int(v) if v.isdigit() and 1 <= int(v) <= SLOTS else None


def no_team(cfg):
    """要打的屬性裡還沒選隊伍的"""
    return [e for e in wanted(cfg) if team_of(cfg, e) is None]


# ---------- 認畫面 ----------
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
    R = BAN_RING[1] + 2
    dy, dx = np.mgrid[-R:R + 1, -R:R + 1]
    r, off = np.hypot(dx, dy), (dx + dy) / 2 ** 0.5  # off = 離右上到左下那條斜線多遠
    ring = (r >= BAN_RING[0]) & (r < BAN_RING[1]) & (dx > 0)  # 只看右半圈：左上被編號蓋住
    slash = (off >= BAN_SLASH[0]) & (off <= BAN_SLASH[1]) & (np.abs(dx - dy) / 2 ** 0.5 < 45)
    for i in range(SLOTS):
        y = int(TEAM_Y0 + TEAM_DY * i)
        p = hsv[y - R:y + R + 1, TEAM_X - R:TEAM_X + R + 1]
        h, sat, v = p[..., 0], p[..., 1], p[..., 2]
        red = ((h <= 8) | (h >= 172)) & (sat >= 140) & (v >= 120)
        if min(red[ring].mean(), red[slash].mean()) < BAN_TH:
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


def card_boxes(s):
    """選卡畫面上的卡片 [(左, 右)]：第一個「每個位置都有卡片標題底色、其他地方是暗的」的版面；都不是 → []。
    不看圖示：每張卡的圖案都不同。其他地方也要看：四張只發出中間兩張時，正中間也是亮的，會被當成只有一張。
    四張都在就不會漏，不用看其他地方（只剩左右邊緣，選中的綠光一寬就會超過）"""
    lit = (s[HEAD_Y[0]:HEAD_Y[1]].max(axis=2) >= 90).mean(axis=0)  # 每一直行亮的比例
    for xs in LAYOUTS:
        boxes = [(x - CARD_W // 2, x + CARD_W - CARD_W // 2) for x in xs]
        rest = np.ones(len(lit), bool)
        for x0, x1 in boxes:
            rest[max(0, x0 - 40):x1 + 40] = False  # 多留 40：選中的卡外框有綠光
        if all(lit[x - 140:x + 140].mean() >= HEAD_TH for x in xs) and \
                (len(xs) == 4 or lit[rest].mean() <= REST_TH):
            return boxes
    return []


def _discs(s, boxes):
    """圖示有淺灰圓底的卡有幾張"""
    m = np.zeros((200, 200), np.uint8)
    cv2.circle(m, (100, 100), 95, 1, -1)
    cv2.circle(m, (100, 100), 60, 0, -1)
    n = 0
    for x0, x1 in boxes:
        cx = (x0 + x1) // 2
        hsv = cv2.cvtColor(s[CARD_ICON_Y - 100:CARD_ICON_Y + 100, cx - 100:cx + 100], cv2.COLOR_BGR2HSV)
        n += float(((hsv[..., 1] <= 45) & (hsv[..., 2] >= 175))[m > 0].mean()) >= DISC_TH
    return n


def _load_text(name):
    """白字範本 → (縮成一半的灰階, 只比字的遮罩)。路徑可能有中文，不能用 cv2.imread"""
    p = Path(__file__).resolve().parent / "templates" / name
    g = _half(cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR))
    _, m = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return g, cv2.dilate(m, np.ones((5, 5), np.uint8))


def _half(img):
    return cv2.cvtColor(cv2.resize(img, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


_pick_text = _load_text("mirror_pick.png")


def pick_text(s):
    """「請選擇想學習的」的相似度（s 為寬 1440 的畫面）"""
    r = cv2.matchTemplate(_half(_crop(s, PICK_TEXT)), _pick_text[0], cv2.TM_CCOEFF_NORMED, mask=_pick_text[1])
    return float(np.nan_to_num(r, nan=-1, posinf=-1, neginf=-1).max())


def is_pick(s, btn):
    """4 選 2 選卡畫面：下面中間有「確認」、有卡片（card_boxes；技能剩不多時不到 4 張）、上面寫「請選擇想學習的…」。
    都是這個畫面固定的東西，跟抽到什麼卡無關（以前看圖示的淺灰圓底，只剩雙颱風或大招卡時認不出來，2026-12-27 回報）。
    那行字在三張、四張卡時對過截圖：對不上時照舊看圓底（張數 - 1 個以上），一、兩張的提示就算不同，一般卡也認得出來。
    btn = auto_skill.orange_button 找到的橘色按鈕中心"""
    if btn is None or abs(btn[0] - CONFIRM[0]) > 60 or abs(btn[1] - CONFIRM[1]) > 60:
        return False
    boxes = card_boxes(s)
    return bool(boxes) and (pick_text(s) >= PICK_TH or _discs(s, boxes) >= max(1, len(boxes) - 1))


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

    def reasons(self):
        """每個結束的屬性和原因：["水遁（同一層連續失敗 3 次）", …]"""
        return [f"{e}（{self.done[e]}）" for e in self.order if e in self.done]

    def summary(self):
        return "、".join(self.reasons()) or "沒有"


class Controller:
    """主迴圈在陰陽之鏡模式時，戰鬥以外的畫面交給這裡：主畫面 → 試煉 → 屬性選擇 → 屬性頁（挑隊伍、入場）。
    回傳的字串印在日誌；finished = 勾的屬性都結束了、stopped = 選的隊伍不能打，主迴圈都會停止
    （任務與陰陽之鏡循環時 stopped 只結束那個屬性，finished 還會等任務）"""
    ACT_GAP = 1.5     # 兩次點擊至少隔幾秒（畫面換頁動畫）
    ENTER_WAIT = 6.0  # 按了入場後幾秒內同一頁不再動（Loading）
    NO_BTN = 6.0      # 屬性頁連續幾秒讀不到「入場」＝這個屬性打完最後一層了
    SEL_SETTLE = 0.5  # 屬性選擇頁：隔這麼久的兩張看到的開放屬性一樣才算數（換頁動畫中會看成灰的）
    BAN_WAIT = 1.0    # 選的隊伍連續這麼多秒都看到禁止符號才算不能用（換頁動畫中可能看錯，看錯就整個停掉了）
    BAN_SEEN = 3      # 而且至少看到這麼多次
    BAN_GAP = 10      # 隔這麼多秒才又看到屬性頁 = 離開過，重新算（電腦慢時一輪可能超過 2 秒，不能設太短）
    NO_BADGE = 5.0    # 連續這麼多秒都看不出選著哪組，就直接點要用的隊伍（不然會一直停在屬性頁）
    TEAM_TAPS = 4     # 點選的隊伍這麼多次還沒選到就算不能用
    BACK_MISS = 4     # 要返回卻找不到返回鍵幾次（每次隔 ACT_GAP）就通知

    def __init__(self, cfg, nav=None):
        self.cfg, self.nav = cfg, nav
        self.plan = Plan(cfg)
        self.act_t = 0.0
        self.enter_t = 0.0
        self.no_btn_t = 0.0
        self.finished = None   # 結束的原因（主迴圈看到就停）
        self.stopped = None    # 選的隊伍不能打：原因（主迴圈通知並停止；循環時改呼叫 skip_blocked 換下一個屬性）
        self.blocked = None    # 同上，(屬性, 原因)
        self.team_off = {}     # 因為出戰組合而結束的屬性 → 當時選第幾組（None = 沒選）：面板改選別組就重新列入
        self.ban_t = 0.0       # 從什麼時候開始看到選的隊伍有禁止符號（0 = 沒有）
        self.ban_n = 0         # 連續看到幾次
        self.team_taps = 0     # 連續點了選的隊伍幾次還沒選到
        self.team_seen = None  # 屬性頁上次看到的 ((屬性, 選著第幾組), 從什麼時候開始)
        self.team_try = None   # 上面三個是算哪個 (屬性, 第幾組) 的：執行中換了就重算
        self.level = None      # 剛打的是第幾層（任務成功畫面讀的）
        self.sel_seen = None   # 屬性選擇頁上次看到的 (開放的屬性, 時間)
        self.btn_seen_t = 0.0  # 上次在屬性頁讀按鈕字的時間（隔太久 = 離開過，讀不到入場的計時重來）
        self.back_miss = 0     # 連續找不到返回鍵幾次
        self.alert = None      # 要通知使用者的事（主迴圈通知完清掉）

    def refresh(self, cfg):
        """面板改了設定。回傳 True = 有屬性改選了出戰組合、重新列入（循環：陰陽之鏡已經結束的話要再去）"""
        self.cfg = cfg
        self.plan.refresh(cfg)
        back = [e for e, slot in self.team_off.items() if team_of(cfg, e) not in (None, slot)]
        for e in back:
            del self.team_off[e]
            self.plan.done.pop(e, None)
            print(f"[鏡  ] {e}已改選第 {team_of(cfg, e)} 組出戰組合，重新列入")
        return any(e in self.plan.order for e in back)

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

    def leave_mirror(self, dev, raw, s):
        """任務與陰陽之鏡循環：從陰陽之鏡的頁面一層層按返回鍵回主畫面。回傳 (認得嗎, 日誌文字 或 None)"""
        pg = page(s)
        if pg is None:
            return False, None
        if self.busy() or self.entering():
            return True, None
        where = f"{pg[1]}鏡" if pg[0] == "element" else "屬性選擇" if pg[0] == "select" else "試煉"
        return True, f"{where}：返回主畫面查看飯糰" if self._back(dev, raw, s, where) else None

    def entering(self):
        """剛按了入場、還在載入（畫面還是屬性頁）"""
        return time.time() - self.enter_t < self.ENTER_WAIT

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

    def _stop(self, el, why):
        self.blocked, self.stopped = (el, why), f"{el}鏡：{why}"

    def skip_blocked(self):
        """任務與陰陽之鏡循環：選的隊伍不能打時不停止，只結束這個屬性，下一輪回屬性選擇換下一個。回傳通知文字"""
        (el, why), text = self.blocked, self.stopped
        self.blocked = self.stopped = None
        self.team_off[el] = team_of(self.cfg, el)
        self.plan.finish(el, why)
        return f"{text}，本次執行不再進入{el}鏡"

    def _element_page(self, dev, raw, s, el, rs):
        plan = self.plan
        limit = max(1, int(self.cfg.get("mirror_retry", 3) or 1))
        if plan.current is None and el in plan.order and el not in plan.done:
            plan.current = el  # 開始時已經在這個屬性頁（或程式從戰鬥中開始、輸了回到這裡）
            if plan.losses >= limit:
                plan.finish(el, f"同一層連續失敗 {plan.losses} 次")
        if el != plan.current:
            if self._back(dev, raw, s, f"{el}鏡"):
                return f"{el}鏡不是要進入的（{'結束了' if el in plan.done else '未選擇'}）→ 返回屬性選擇"
            return None
        if self.entering():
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
        slot = team_of(self.cfg, el)
        if slot is None:  # 開始時會擋，這裡是執行中才新加的屬性
            self._stop(el, "尚未選擇出戰組合")
            return None
        if self.team_try != (el, slot):
            self.team_try, self.ban_t, self.team_taps = (el, slot), 0.0, 0
        usable, chosen = teams(s)
        if slot not in usable:
            if not self.ban_t or gap > self.BAN_GAP:
                self.ban_t, self.ban_n = now, 0
            self.ban_n += 1
            if self.ban_n >= self.BAN_SEEN and now - self.ban_t >= self.BAN_WAIT:
                self._stop(el, f"第 {slot} 組出戰組合無法入場")
            return None
        self.ban_t = 0.0
        # 換頁動畫中金色編號可能看錯，記下去任務之後會一直換成錯的組：隔 SEL_SETTLE 秒看到的都一樣才算
        if self.team_seen is None or self.team_seen[0] != (el, chosen) or gap > self.BAN_GAP:
            self.team_seen = ((el, chosen), now)
            return None
        if now - self.team_seen[1] < (self.SEL_SETTLE if chosen is not None else self.NO_BADGE):
            return None
        try:  # 任務也會跟著換成這組：記下任務原本用哪組，循環回到任務時換回去
            import loadouts
            loadouts.mirror_team(chosen, slot)
        except Exception as e:
            print(f"[warn] 記錄任務的出戰組合失敗：{e}")
        if chosen != slot:
            if self.team_taps >= self.TEAM_TAPS:
                self._stop(el, f"第 {slot} 組出戰組合無法入場")
                return None
            self.team_taps += 1
            self._tap(dev, raw, team_point(slot))
            return f"{el}鏡：選第 {slot} 組隊伍"
        self.team_taps = 0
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

    def on_fail(self, dev, tap, again=False):
        """任務失敗畫面：tap = 原始截圖座標的確認鈕（第一下常是關掉上面疊的「成長的TIP」）"""
        if self.busy():
            return None
        dev.tap(*tap)
        self.act_t = time.time()
        if again:
            return "任務失敗畫面還在，再按一次確認"
        el = self.plan.current
        shown = el or self.plan.last or ""
        limit = self.cfg.get("mirror_retry", 3)
        over = self.plan.lost(limit)  # 不知道是哪個屬性（程式從戰鬥中開始）也記：回到屬性頁認出屬性時再判斷
        n = self.plan.losses
        msg = f"{shown}鏡任務失敗（連續失敗 {n} 次）"
        if el and over:
            self.plan.finish(el, f"同一層連續失敗 {n} 次")
            msg += " → 換下一個屬性"
        elif over:
            msg += " → 回到屬性頁再換下一個屬性"
        else:
            msg += " → 確認、再打一次"
        return msg


def _selftest():
    cfg = {"mirror_elements": ["水遁", "火遁", "雷遁"], "mirror_teams": {"水遁": 4, "火遁": "10", "雷遁": 11}}
    assert [team_of(cfg, e) for e in ("水遁", "火遁", "雷遁", "土遁")] == [4, 10, None, None]
    assert no_team(cfg) == ["雷遁"] and no_team({"mirror_elements": ["水遁"]}) == ["水遁"]
    p = Plan({"mirror_elements": ["火遁", "水遁", "雷遁"]})
    assert p.next({"水遁", "雷遁"}) == "水遁" and "火遁" in p.done
    assert not p.lost(3) and not p.lost(3) and p.lost(3)
    p.finish("水遁", "連輸 3 次")
    assert p.next({"水遁", "雷遁"}) == "雷遁"
    assert p.reasons() == ["火遁（今天沒開放）", "水遁（連輸 3 次）"]
    c = Controller(cfg)
    c._stop("水遁", "第 4 組出戰組合無法入場")
    assert c.stopped and c.skip_blocked().startswith("水遁鏡：第 4 組出戰組合無法入場，")
    assert c.stopped is None and c.plan.next() == "火遁"
    assert not c.refresh({**cfg, "mirror_retry": 2}) and c.plan.next() == "火遁"  # 沒改那組：不重來
    assert c.refresh({**cfg, "mirror_teams": {"水遁": 5}}) and c.plan.next() == "水遁"
    print("mirror selftest ok")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    _selftest()
