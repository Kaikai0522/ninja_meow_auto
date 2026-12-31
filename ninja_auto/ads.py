"""看廣告領獎勵：走到每個有廣告的地方、按 AD 按鈕、記今天的進度。看一支廣告、把它關掉在 adwatch.py。

交易所：主畫面 → 雜貨店 → 交易所，把「每日幸運商店」「每日商店」裡有 AD 圖示的按鈕都看一遍。

面板「看廣告」頁按「開始看廣告」（auto_skill.py --ads），勾選的地方看完就結束：交易所、飯糰（大廳上方，每天 6 次、
冷卻 5 分鐘）、抽獎每個卡池的廣告單抽、貓莊園 → 忍術 → 忍術研究（2026-12-18 擁有者加的三個地方）、
貓莊園 → 作坊、大廳右邊的每日運勢（2026-12-19 使用者加的）。
量自 Google Play 版實機（2026-12-17，751×1335 → 寬 1440），樣本流程：
  點紫色「▶AD 1/1」→ 廣告（AdMob）。WGC 和 PrintWindow 都截不到影片（上半黑、下半停在點之前的商店畫面，
  所以廣告中商店的 AD 按鈕還「看得到」，不能拿來判斷）→ 看完、關掉（adwatch.py）
  → 遊戲跳「今天的運勢」獎勵視窗，下面「點擊螢幕繼續」→ 點了回交易所，那格變灰色「領取完成」。
安全規則（2026-12-17 使用者要求只看交易所的廣告；2026-12-18 擁有者加上飯糰、抽獎單抽、忍術研究）：
- 廣告播放中只按控制鈕（見 adwatch.py），其他地方都不點（點到廣告內容會開商店／瀏覽器）。
- 交易所其他按鈕是用藍貓石／金幣買東西，只點比得到 AD 圖示的按鈕，和每日商店寫「免費」的（藍貓石，領了才會有廣告）；每日商店最下面的「重置」（看廣告重置品項）不點。
- 抽獎左下那顆沒廣告時是「1 次／紅貓石 70」：比得到 AD 圖示才按，按之前再截一張確認；旁邊用抽獎券的兩顆不點。
  飯糰只按左邊那張的「免費」（右邊是 60 藍貓石），忍術研究只按「觀看廣告」（旁邊橘色「忍術研究」會用掉貓賀秘傳書）。
  作坊只按 AD 圖示和看完後亮起來的「領取」（「升級」會用掉藍貓石）；每日運勢只按「查看運勢」（重抽不按）。
詳細見 docs/dev/ads.md。
"""
import re
import time
from pathlib import Path

import cv2
import numpy as np

import adstate
from adbtn import BASE_W, scaled
from adwatch import AD_MAX, AdWatch, _boxes, _center, _find, continue_btn, same_btn
from navigate import TASK_TH

ROOT = Path(__file__).resolve().parent

SHOP_TAB = (150, -110)          # 主畫面最下面「雜貨店」分頁（y 從畫面底部算）
SIDE_AREA = (200, 2000, 0, 250)  # 雜貨店左側分類欄（忍者、限量、禮包、交易所…），找「交易所」字樣
TITLE_AREA = (330, 540, 300, 1300)  # 交易所頁上方的標題「交易所」（y≈440）
TAB_AREA = (790, 940, 250, 1440)    # 交易所的分頁列（每日商店、每日幸運商店…）
# 找 AD 圖示的範圍：分頁列下面到畫面最下面（剛切分頁捲在最上面時，幸運商店最下排的 AD 圖示在 y≈2392）。
# x 從 250 起，避開左下返回鍵；每日商店的「重置」AD 圖示是白底，分數只有 0.54，另外還用 SKIP_WORDS 排除
GRID_AREA = (940, 2560, 250, 1440)
TABS = ("每日幸運商店", "每日商店")
AD_TH = 0.8                     # AD 圖示：按鈕 0.95~1.0，其他 ≤ 0.54（交易所、主畫面、雜貨店、獎勵視窗）
SKIP_WORDS = ("重置",)          # AD 按鈕上面這段範圍讀到這些字就不點
SKIP_ABOVE = 260
SHOP_NAME = (1010, 1140, 250, 1000)   # 分頁列下面的大字：現在是哪個分頁（「每日商店」y≈1075；往下捲就看不到）
# 每日商店的藍貓石每天先送一次「免費」（沒有 AD 圖示），領了同一格才變成「AD 免費」（2027-01-01 擁有者回報沒領就看不到廣告）。
# 「免費」左邊這段的 AD 圖示分數要低於 FREE_TH 才當作不用看廣告的：AD 按鈕 ≥ 0.94，藍貓石／金幣價格 ≤ 0.54
FREE_TAB, FREE_TH = "每日商店", 0.6
FREE_LIT = 180                  # 「免費」的白字要這麼亮（可以領的 255）：賣完整格變暗、蓋上 SOLD OUT，底下的「免費」還讀得到（約 60）
MAX_ADS = 12                    # 一次最多看幾支（防無限循環）
# 卡住就重開遊戲（2026-12-18 使用者要求：協作者遇到沒有喇叭、完全卡死的廣告，只能重開）。
# 啟動網址從開始功能表「Google Play Games」資料夾裡的遊戲捷徑（.lnk 裡存的是網址）讀，讀不到用這個（量自 yiyunrin 的電腦）
GAME_URI = "googleplaygames://launch/?id=com.cookapps.catshinobi&lid=1&pid=1"
RESTART_MAX = 2                 # 一次看廣告最多重開幾次（同一格一直卡住就停止並通知）
CLOSE_WAIT = 5                  # 送關閉視窗後等幾秒，還在就結束程序（實測 WM_CLOSE 關不掉遊戲，都是靠結束程序）
BOOT_WAIT = 240                 # 重新啟動後最多等幾秒回到主畫面
# 其他看廣告的地方（2026-12-18 擁有者要求，面板「看廣告」頁勾選）。量自擁有者電腦 1344×2389 視窗（寬 1440 座標）
ORDER = ("rice", "fortune", "exchange", "gacha", "research", "workshop")   # 飯糰先看：冷卻 5 分鐘，等的時候看別的
PLACE_NAMES = {"exchange": "交易所", "rice": "飯糰", "gacha": "抽獎單抽", "research": "忍術研究",
               "workshop": "作坊", "fortune": "每日運勢"}
MAIN_TABS = {"雜貨店": 180, "忍者": 440, "大廳": 725, "貓莊園": 1000, "抽獎": 1285}   # 主畫面分頁的 x
MAIN_TAB_Y = -110               # 分頁的 y（從畫面底部算，同 SHOP_TAB）
RICE_BTN = (560, 68)            # 大廳分頁上方的飯糰數量 → 「恢復飯糰」視窗
RICE_TITLE = (740, 900, 400, 1040)   # 視窗標題「恢復飯糰」（y≈820）
RICE_CARD = (1540, 1780, 150, 720)   # 左邊那張的按鈕（「免費」或冷卻「04m 54s」）和「今天剩餘庫存 5/6」
RICE_FREE = (415, 1605)         # 左邊那張的 AD「免費」按鈕
RICE_CLOSE = (1357, 752)        # 視窗右上 ✕
RICE_GAP = 300                  # 冷卻（讀不到按鈕上的倒數時用）
RICE_SOON = 30                  # 冷卻剩這麼少就等一下直接看，不留給打任務
LOBBY_RICE_BTN = (625, 180)     # 「任務」頁面上方的飯糰數量（樣本 shots/shot_035432.png 的「1570/30 ＋」）
FARM_NINJUTSU = (265, -340)     # 貓莊園下方子分頁「忍術」（y 從畫面底部算，實測 y≈2220）
RESEARCH_BTN = (280, 440, 1000, 1440)   # 貓莊園 → 忍術 右上「忍術研究」
RESEARCH_SUB = (640, 800, 300, 1140)    # 忍術研究視窗的副標題「升級以下其中一種忍術」（y≈720）
RESEARCH_AD_AREA = (1800, 2060, 60, 1380)   # 視窗下面的按鈕列（「觀看廣告」「忍術研究」，y≈1915）
RESEARCH_CLOSE = (1303, 548)    # 視窗右上 ✕
RESEARCH_ICON_SCALES = (1.4, 1.5, 1.6)   # 「觀看廣告」左邊的 AD 圖示約 115 像素（樣板 75）
GACHA_TITLE = (300, 470, 40, 1000)      # 卡池標題（「Pickup特裝抽獎」y≈390）
GACHA_AD_AREA = (2060, 2210, 120, 620)  # 左下「1 次」按鈕下半（AD 圖示＋次數；沒廣告時是紅貓石 70）
GACHA_BTN = (310, 2090)         # 左下「1 次」按鈕
GACHA_NEXT = (1350, 1420)       # 右邊 »：換下一個卡池（2026-12-18 共 6 個，按到第 7 次繞回第一個）
GACHA_MAX = 10
# 作坊（貓莊園 → 下方子分頁「作坊」，2026-12-19 量自 751×1335）：鑄幣廠、飾品作坊、精煉石作坊上下排，頁面可以往下捲。
# 有廣告的作坊在「領取」左邊多一顆紫色 AD 按鈕（圖示約 115 像素，樣板 1.55 倍 0.96），看完正在做的那格立刻完成、AD 按鈕消失
FARM_WORKSHOP = (720, -340)     # 貓莊園下方子分頁「作坊」（y 從畫面底部算）
WORKSHOP_TITLE = (100, 260, 450, 1000)   # 上方標題「作坊」（y≈180；子分頁也叫「作坊」但在下面）
WORKSHOP_AREA = (280, 2010)     # 找 AD 圖示的範圍（y）：再下面的按鈕被子分頁列蓋住一半，按了沒反應（實測），要先捲上來
WORKSHOP_SCALES = (1.5, 1.55, 1.6)
WORKSHOP_MAX = 6
WORKSHOP_SCROLLS = 3            # 最多往下捲幾次
WORKSHOP_FIRST = (280, 390, 450, 1000)   # 捲在最上面時第一個作坊「鑄幣廠」的名牌（y≈335）
CLAIM_WAIT = 4                  # 看完廣告後，旁邊的「領取」最多等幾秒變亮
# 「領取」文字框的平均飽和度：亮的 107~127（白字黑邊會拉低，隨 OCR 框大小變）、灰的 0~1。原本用 120，剛好卡在中間，
# 鑄幣廠看完廣告常常沒領（2026-12-23 擁有者回報）
WORKSHOP_LIT = 60
# 每日運勢（大廳右邊一排圖示裡的「每日運勢」，2026-12-19 量自 751×1335）：神社視窗，紫色「查看運勢」（AD 圖示約 155 像素，
# 樣板 2.1 倍 0.95）→ 確認視窗 → 廣告 → 結果卡（例：願望運 小吉、致命率▲3%），下面「觀看廣告重抽」不按（2026-12-22 擁有者要求只抽一次）。
# 今天看過了再開是只有結果卡、沒有按鈕
FORTUNE_ROOF = (500, 950, 300, 1140)   # 神社屋頂（樣板 fortune_roof.png：這個視窗 ≥ 0.997，其他畫面 ≤ 0.64）
FORTUNE_TH = 0.85
FORTUNE_BTN_AREA = (1900, 2110, 380, 1080)   # 「查看運勢」按鈕（y≈2005）
FORTUNE_SCALES = (2.0, 2.1, 2.2)
FORTUNE_CLOSE = (1307, 760)     # 還沒看：神社視窗右上 ✕
FORTUNE_RESULT_CLOSE = (1280, 908)   # 結果卡右上 ✕（一下就回大廳）
FORTUNE_TITLE = (930, 1150, 300, 1140)   # 結果卡的大字「願望運 小吉」（y≈1040）
# 七種運勢（遊戲「登場運勢一覽」）：(名稱, OCR 認的字)，只用來印日誌
FORTUNES = (("健康運", "健康"), ("金錢運", "金錢"), ("學業運", "學業"), ("人際運", "人際"),
            ("願望運", "願望"), ("事業運", "事業"), ("移動運", "移動"))
FORTUNE_BTN_WAIT = 8            # 打開神社視窗後「查看運勢」要過幾秒才浮出來（實測約 4 秒）
GACHA_RESULT_WAIT = 30          # 廣告單抽領完獎勵後最多再等幾秒回到卡池（抽卡動畫、結果畫面還沒實機看過）
# 任務結算畫面左下的「AD 獲得2倍! (5/5)」（2026-12-19 協作者要求，打任務時自動看；751×1335 實機量）
RESULT_TITLE = (150, 350, 300, 1140)    # 上方「任務成功!」（y≈240）
DOUBLE_AREA = (2250, 2470, 40, 1400)    # 最下面一排按鈕（「獲得2倍!(5/5)」y≈2360，右邊「確認」）
DOUBLE_RE = re.compile(r"2倍.*?(\d+)/(\d+)")
# 等畫面（wait_for、wait_home）：看到要的東西、而且停住了就往下走，不固定等。量自擁有者電腦：換頁、開關視窗 0.5～1.3 秒停住
POLL = 0.15                     # 隔幾秒看一次
CALM = 1.5                      # 前後兩張整張平均亮度差不到這個 = 淡入淡出、變暗動畫結束了
RETAP = 1.5                     # 「點擊螢幕繼續」按了之後，過這麼久還在才再按（太快會按到後面的遊戲畫面）
WAIT_TAPS = 5                   # wait_home 按「點擊螢幕繼續」最多重新計時幾次
GACHA_PAID = re.compile(r"\d{2,}|[xX×]\d")   # 抽獎左下按鈕要付的（「70」「x1」）；廣告的是「1」


def _alike(a, b):
    """兩次看到的是不是一樣：座標（和其他數字）差 8 以內、其他完全相同"""
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(_alike(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 8
    return a == b


def _light(s):
    """整張的平均亮度"""
    return float(s[::16, ::16].mean())


def _same(a, b):
    """兩次讀到的卡池名稱是不是同一個：字數一樣、最多差一個字（OCR 偶爾讀錯一個字，例如「特裝／特装」）。
    不用相似度：「忍者抽卡」和「特裝忍者抽卡」是不同的池"""
    return bool(a and b) and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


def game_uri(title):
    """遊戲的 googleplaygames:// 啟動網址：開始功能表捷徑名稱含 title 的那個，讀不到回 GAME_URI"""
    import os
    for base in (os.environ.get("APPDATA"), os.environ.get("ProgramData")):
        d = Path(base or "") / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Google Play Games"
        try:
            links = [p for p in d.glob("*.lnk") if title in p.stem]
        except OSError:
            continue
        for p in links:
            try:
                b = p.read_bytes()
            except OSError:
                continue
            for text in (b.decode("utf-16-le", "ignore"), b.decode("latin-1")):
                m = re.search(r"googleplaygames://launch/\?[^\x00\s\"]+", text)
                if m:
                    return m.group(0)
    return GAME_URI


class AdRunner:
    def __init__(self, dev, log=print, notify=None):
        import navigate
        self.dev, self.log, self.notify = dev, log, notify
        self.nav = navigate.Navigator()
        p = ROOT / "templates" / "ad_icon.png"
        self.icon = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "ad_icon_dark.png"   # 深藍底按鈕上的 AD 圖示（每日商店藍貓石「AD 免費」，同大小）
        self.icon_dark = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "fortune_roof.png"   # 每日運勢視窗的神社屋頂
        self.fortune_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        self.restarts = 0   # 這次看廣告重開過幾次遊戲
        self.done = 0
        self.k = None       # 截圖縮成寬 1440 的比例（cap 算）
        self.home = self.is_exchange   # 廣告結束會回到的畫面（看哪裡的廣告就換成那裡的判斷）
        self.got = None     # 看得出已經拿到獎勵的判斷（watch 的 got）

    # ---------- 截圖、點擊 ----------
    def cap(self):
        """廣告換段時常有全黑畫面，screencap 會丟 RuntimeError（最小化是它的子類別）：等一下重截，10 秒都不行才丟出去"""
        t0 = time.time()
        while True:
            try:
                raw = self.dev.screencap()
                break
            except RuntimeError:
                if time.time() - t0 > 10:
                    raise
                time.sleep(0.5)
        self.k = raw.shape[1] / BASE_W
        return scaled(raw)

    def at_home(self):
        """確定回到 self.home 的畫面（交易所、恢復飯糰視窗…）：隔 0.8 秒連續兩張都是
        （廣告中偶爾會夾一張舊的遊戲畫面，見 device.md 殘影）。判斷都用畫面上半部：AdMob 廣告中下半截停著舊畫面"""
        if not self.home(self.cap()):
            return False
        time.sleep(0.8)
        s = self.cap()
        return self.home(s) and not continue_btn(s)

    def tap(self, x, y, wait=1.2):
        if self.k is None:   # 還沒截過圖（「任務」頁面看飯糰廣告一開始就點）：先截一張算比例
            self.cap()
        self.dev.tap(x * self.k, y * self.k)
        time.sleep(wait)

    def wait_for(self, cond, secs):
        """等到 cond(畫面) 成立、而且連續兩張一樣（位置沒動、亮度沒變：動畫結束了），最多 secs 秒。
        回傳 (畫面, cond 的結果)；時間到就照最後一張回傳，跟固定等 secs 秒再看一次一樣。
        所以 cond 只能是「看到了」：「沒有廣告」這種結論要等滿時間才算數，慢的電腦才不會看漏"""
        t0, last = time.time(), None
        while True:
            s = self.cap()
            v, light = cond(s), _light(s)
            if v and last and _alike(v, last[0]) and abs(light - last[1]) < CALM:
                return s, v
            last = (v, light) if v else None
            if time.time() - t0 >= secs:
                return s, v
            time.sleep(POLL)

    def wait_still(self, area, secs):
        """捲動後等畫面停住（area = y 範圍），最多 secs 秒。回傳最後一張截圖"""
        t0, last = time.time(), None
        while True:
            s = self.cap()
            g = cv2.resize(s[area[0]:area[1]], (180, 216), interpolation=cv2.INTER_AREA).astype(int)
            if last is not None and np.abs(g - last).mean() < 2 or time.time() - t0 >= secs:   # 停住 ≤ 1，還在滑 ≥ 2.5
                return s
            last = g
            time.sleep(POLL)

    # ---------- 認畫面 ----------
    def is_exchange(self, s):
        y0, y1, x0, x1 = TITLE_AREA
        return _find(_boxes(s[y0:y1, x0:x1]), ("交易所",)) is not None

    # ---------- 找 AD 按鈕 ----------
    def ad_icons(self, s):
        """畫面上的 AD 圖示中心 [(x, y, 分數)]（只比圖，還沒排除「重置」）"""
        y0, y1, x0, x1 = GRID_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        out = []
        # 灰底樣板（紫色按鈕）＋深藍底樣板（每日商店藍貓石的「AD 免費」：灰底樣板只有 0.70，2026-12-19 使用者回報沒看）
        for tpl in (self.icon, self.icon_dark):
            r = np.nan_to_num(cv2.matchTemplate(g, tpl, cv2.TM_CCOEFF_NORMED), nan=-1)
            th, tw = tpl.shape
            while True:
                _, v, _, (x, y) = cv2.minMaxLoc(r)
                if v < AD_TH:
                    break
                cx, cy = x0 + x + tw // 2, y0 + y + th // 2
                if all(abs(cx - a) > tw or abs(cy - b) > th for a, b, _ in out):   # 兩種樣板比到同一顆只留一個
                    out.append((cx, cy, float(v)))
                cv2.rectangle(r, (x - tw, y - th), (x + tw, y + th), -1, -1)
        return sorted(out, key=lambda p: (p[1] // 50, p[0]))

    def ad_buttons(self, s):
        """可以按的 AD 按鈕中心 [(x, y, 分數)]，由上往下、由左往右。每顆都要讀字，比 ad_icons 慢"""
        keep = []
        for x, y, v in self.ad_icons(s):
            top = max(0, y - SKIP_ABOVE)
            w = _find(_boxes(s[top:y + 40, max(0, x - 200):min(BASE_W, x + 400)]), SKIP_WORDS)
            if w:
                continue
            keep.append((x, y, v))
        return keep

    @staticmethod
    def btn_text(s, x, y):
        """AD 圖示 (x, y) 那顆按鈕上的字（「免費」「1/1」…），比對看完前後有沒有變"""
        return "".join(t.replace(" ", "") for t, _ in _boxes(s[max(0, y - 50):y + 50, max(0, x - 60):x + 300]))

    # ---------- 走到交易所 ----------
    def to_exchange(self):
        miss = 0
        for _ in range(10):
            s = self.cap()
            if self.is_exchange(s):
                return True
            c = continue_btn(s)
            if c:  # 上次的獎勵視窗還開著
                self.tap(*c)
                continue
            side = self.exchange_side(s)
            if side:  # 在雜貨店：點左側「交易所」
                self.log("[ad  ] 點擊「交易所」")
                self.tap(*side, 0)
                self.wait_for(self.is_exchange, 2.0)
                continue
            if self.nav.is_main(s):
                self.log("[ad  ] 點擊下方「雜貨店」分頁")
                self.tap(SHOP_TAB[0], s.shape[0] + SHOP_TAB[1], 0)
                self.wait_for(self.exchange_side, 2.5)
                continue
            # 其他頁面：按返回鍵回主畫面（只按返回鍵，不按叉叉、不點空白處）
            hit = self._back(s)
            if not hit:
                # 重開遊戲後點「雜貨店」，頁面還在載入、左側分類欄還沒出來（2026-12-19 實測）：等一下再看，連續 3 次才放棄
                miss += 1
                if miss >= 3:
                    return False
                time.sleep(2)
                continue
            miss = 0
            self.log("[ad  ] 按返回鍵回主畫面")
            self.tap(*hit, 0)
            self.wait_for(self.nav.is_main, 2.0)
        return False

    @staticmethod
    def exchange_side(s):
        """雜貨店左側分類欄「交易所」的位置，不在雜貨店回 None"""
        y0, y1, x0, x1 = SIDE_AREA
        hit = _find(_boxes(s[y0:y1, x0:x1], y0, x0), ("交易所",))
        return _center(hit[1]) if hit else None

    @staticmethod
    def _tab_name(t):
        return t.replace(" ", "").replace("毎", "每")   # OCR 有時讀成日文的「毎日商店」（2027-01-01 實測，白拖一次分頁列）

    def at_tab(self, s, name):
        """現在開著的是 name 分頁（看分頁列下面的大字；捲下去、讀不到都回 False）"""
        y0, y1, x0, x1 = SHOP_NAME
        return any(self._tab_name(t) == name for t, _ in _boxes(s[y0:y1, x0:x1]))

    def open_tab(self, name):
        """分頁列可以左右捲：上次停在右邊的分頁（例：忍者積分商店）時，每日商店、每日幸運商店捲到左邊看不到
        （2026-12-20 擁有者回報）。找不到就往右拖、露出左邊的分頁，拖不動（到底）就換方向；換方向前下一輪會先在原位置
        重讀一次（OCR 偶發沒讀到時不會白白捲走），碰到底 3 次（右 → 左 → 右，整列都看過）才放棄"""
        right, ends = True, 0
        for _ in range(12):
            s = self.cap()
            y0, y1, x0, x1 = TAB_AREA
            # 「每日商店」是「每日幸運商店」的一部分字串之外的完整名稱：比完整字，免得點錯
            hits = [(t, b) for t, b in _boxes(s[y0:y1, x0:x1], y0, x0) if self._tab_name(t) == name]
            if hits:
                self.tap(*_center(hits[0][1]), 0)
                self.wait_for(lambda im: self.at_tab(im, name), 1.5)
                return True
            if self.scroll_tabs(s, right) is None:   # 這一邊到底了
                ends += 1
                if ends >= 3:
                    return False   # 來回都找過了
                right = not right
        return False

    def scroll_tabs(self, before, right=True):
        """拖一下分頁列（right = 手指往右，看左邊的分頁），回傳拖完的截圖；分頁列沒動（到底了）回 None"""
        k, y0, y1 = self.k, TAB_AREA[0], TAB_AREA[1]
        y = (y0 + y1) // 2
        a, b = (450, 1300) if right else (1300, 450)
        self.dev.swipe(a * k, y * k, b * k, y * k, 0.6)
        time.sleep(1.2)
        s = self.cap()
        g0 = cv2.cvtColor(before[y0:y1], cv2.COLOR_BGR2GRAY).astype(int)
        g1 = cv2.cvtColor(s[y0:y1], cv2.COLOR_BGR2GRAY).astype(int)
        return s if float(np.abs(g1 - g0).mean()) >= 8 else None

    # ---------- 看一支廣告 ----------
    def watch(self, x, y, tap=True, got=None):
        """點 (x, y) 的 AD 按鈕看完一支廣告、領完獎勵回到 self.home 的畫面。
        回傳 "ok"／"no_ad"（點了沒進廣告）／"popup"（領完獎勵沒回到 self.home）／"stuck"（關不掉）。
        tap=False：廣告已經在播（測試接手用），不點。
        got(畫面) = 看得出已經拿到獎勵（例：作坊的 AD 按鈕不見了）。沒有獎勵視窗的地方才給，不用再等視窗會不會跳出來"""
        self.got = got
        return AdWatch(self).run(x, y, tap)

    # ---------- 卡住時重開遊戲 ----------
    def close_game(self):
        """關掉遊戲視窗：先送 WM_CLOSE，CLOSE_WAIT 秒還在就結束那個程序（crosvm）。回傳有沒有關掉"""
        import ctypes
        import subprocess
        from ctypes import wintypes
        u = ctypes.windll.user32
        top = self.dev.top
        try:
            self.dev._hwnd()
            top = self.dev.top
        except Exception:
            if not top or not u.IsWindow(top):
                return True   # 已經沒有遊戲視窗
            # 視窗只是被藏起來（關掉遊戲就是這樣）：遊戲程序還在，要往下結束它，不然重新啟動會回到卡住的廣告
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(top, ctypes.byref(pid))
        u.PostMessageW(top, 0x0010, 0, 0)   # WM_CLOSE
        t0 = time.time()
        while time.time() - t0 < CLOSE_WAIT:
            time.sleep(1)
            if not u.IsWindow(top):
                return True
        if not pid.value:
            return False
        self.log("[ad  ] 遊戲視窗沒有關閉，結束遊戲程序")
        subprocess.run(["taskkill", "/PID", str(pid.value), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(3)
        return not u.IsWindow(top)

    def wait_main(self):
        """重新啟動後等到主畫面：標題畫面按 TAP TO START、換日通知按確認、推銷／活動視窗用 Navigator.leave（有購買字樣不點）"""
        t0, last_leave = time.time(), 0.0
        while time.time() - t0 < BOOT_WAIT:
            time.sleep(2)
            try:
                raw = self.dev.screencap()   # 遊戲還沒開好時找不到視窗／全黑：RuntimeError
            except RuntimeError:
                continue
            s = scaled(raw)
            if self.nav.is_main(s):
                time.sleep(2)   # 主畫面剛出現常再跳活動視窗，等一下再看一次
                try:
                    raw = self.dev.screencap()
                except RuntimeError:
                    continue
                s2 = scaled(raw)
                if self.nav.is_main(s2) and not self.nav.exit_button(s2):
                    return True
                s = s2
            hit = self.nav.reset_screen(s)
            if hit:
                self.log(f"[ad  ] {self.nav.pass_reset(self.dev, raw, hit)}")
                continue
            # 載入中（Loading、黑畫面）別亂點：開遊戲 30 秒後才開始關視窗，每次隔 3 秒
            if time.time() - t0 > 30 and time.time() - last_leave > 3:
                r = self.nav.leave(self.dev, raw, blank=time.time() - t0 > 90)
                if r:
                    last_leave = time.time()
                    self.log(f"[ad  ] 關閉彈出視窗：{r[1]}")
        return False

    def restart_game(self):
        """關掉遊戲、用 googleplaygames:// 重新啟動、等到主畫面。回傳成功與否"""
        import os
        uri = game_uri(getattr(self.dev, "title", "") or "忍者喵喵")
        self.log("[ad  ] 廣告卡住，重新啟動遊戲")
        if not self.close_game():
            self.log("[warn] 關不掉遊戲視窗")
            return False
        time.sleep(3)
        try:
            os.startfile(uri)
        except OSError as e:
            self.log(f"[warn] 無法啟動遊戲（{uri}）：{e}")
            return False
        if not self.wait_main():
            self.log(f"[warn] 重新啟動遊戲後 {BOOT_WAIT} 秒內沒有回到主畫面")
            return False
        self.log("[ad  ] 遊戲已重新啟動")
        return True

    # ---------- 主畫面 ----------
    def _back(self, s):
        """左下角返回鍵的位置，沒有回 None"""
        gray = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        n = self.nav
        hit = n._match(gray, (("返回鍵", n.back_tpl, (-360, None, 0, 420), 0.85),
                              ("返回鍵", n.back2_tpl, (-360, None, 0, 420), 0.85)))
        return hit[1] if hit else None

    def to_main(self):
        """回到主畫面（最下面有 雜貨店…抽獎 分頁列）：獎勵視窗按「點擊螢幕繼續」、其他頁面按返回鍵（不按叉叉、不點空白處）"""
        for _ in range(8):
            s = self.cap()
            if self.nav.is_main(s):
                return True
            c = continue_btn(s)
            if c:
                self.tap(*c)
                continue
            if self.is_fortune(s):   # 每日運勢視窗沒有返回鍵：按 ✕（結果卡的「觀看廣告重抽」不按）
                self.tap(*(FORTUNE_CLOSE if self.fortune_ad(s) else FORTUNE_RESULT_CLOSE), 0)
                self.wait_for(self.nav.is_main, 2.0)
                continue
            hit = self._back(s)
            if not hit:
                return False
            self.log("[ad  ] 按返回鍵回主畫面")
            self.tap(*hit, 0)
            self.wait_for(self.nav.is_main, 2.0)
        return False

    def main_tab(self, name, ready, wait=2.5):
        """點主畫面最下面的分頁，等到 ready(畫面) 成立（最多 wait 秒）。回傳 wait_for 的 (畫面, 結果)"""
        self.log(f"[ad  ] 點擊下方「{name}」分頁")
        self.tap(MAIN_TABS[name], self.cap().shape[0] + MAIN_TAB_Y, 0)
        return self.wait_for(ready, wait)

    def is_hall(self, s):
        """主畫面的「大廳」分頁"""
        return self.nav.task_score(s) >= TASK_TH

    @staticmethod
    def farm_tabs(s):
        """「貓莊園」分頁：下方有「忍術」「作坊」子分頁"""
        h = s.shape[0]
        bs = _boxes(s[h - 420:h - 260])
        return bool(_find(bs, ("忍術",)) and _find(bs, ("作坊",)))

    def icon_score(self, s, area, scales=(1.0, 0.9, 0.8)):
        """area 裡 AD 圖示（場記板）的最高分；各畫面的圖示大小不一樣（交易所 70 像素、抽獎約 60、忍術研究約 115），
        縮放幾種比（scales）"""
        y0, y1, x0, x1 = area
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        best = -1.0
        for k in scales:
            t = self.icon if k == 1 else cv2.resize(self.icon, None, fx=k, fy=k,
                                                    interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
            if t.shape[0] <= g.shape[0] and t.shape[1] <= g.shape[1]:
                r = np.nan_to_num(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED), nan=-1)
                best = max(best, float(r.max()))
        return best

    def wait_home(self, secs, ok=None):
        """secs 秒內回到 self.home 的畫面（而且 ok(畫面) 成立）就回 True；中間有「點擊螢幕繼續」就按。
        ok = 剛才按的有反應了（例：那顆「領取」不亮了）：不給的話，按下去、獎勵視窗還沒跳出來時就會以為已經結束"""
        t0, t_tap, light, taps = time.time(), 0.0, None, 0
        while time.time() - t0 < secs:
            s = self.cap()
            home = self.home(s)
            c = continue_btn(s, read=not home)
            if not c and home and light is not None and abs(_light(s) - light) < CALM and (ok is None or ok(s)):
                c = continue_btn(s)   # 要當作結束了，再讀字確認一次：小視窗比不到圖形、標題又沒被蓋住時才看得到
                if not c:
                    return True
            if c:
                light = None
                if time.time() - t_tap >= RETAP:
                    self.tap(*c, 0)
                    t_tap, taps = time.time(), taps + 1
                    if taps <= WAIT_TAPS:   # 有獎勵視窗 = 剛才那下有用，重新計時；一直按不掉（遊戲卡住）就不再延長
                        t0 = t_tap
            elif home and (ok is None or ok(s)):
                light = _light(s)
            else:
                light = None
            time.sleep(POLL)
        return False

    def close_popup(self, pos, still):
        """按視窗右上的 ✕（pos），直到 still(畫面) 不成立。回傳有沒有關掉"""
        for _ in range(3):
            self.tap(*pos, 0)
            if self.wait_for(lambda s: not still(s), 1.5)[1]:
                return True
        return False

    def _ad_failed(self, r, where):
        """watch 沒有回 "ok"：沒開始播 → False（略過這一個）；卡住 → 重開遊戲成功回 True（呼叫的地方重新走過去）；
        其他情況、重開太多次 → 丟 Stop（整個停止）"""
        if r == "no_ad":
            self.log(f"[warn] 點了{where}的廣告按鈕但沒有開始播放（廣告可能還沒準備好），跳過")
            return False
        if r == "popup":
            raise Stop(f"領完獎勵後沒有回到{where}，已停止。請到遊戲畫面確認", f"領完獎勵後未回到{where}")
        # 卡住（沒有 ✕、沒有喇叭、使用者也沒關）：2026-12-18 使用者要求重開遊戲再接著看；
        # 重開 RESTART_MAX 次還卡住（或重開失敗）才照 2026-12-17 的做法停止並通知
        if self.restarts < RESTART_MAX:
            self.restarts += 1
            if self.restart_game():
                return True
        self._notify_stop(f"廣告超過 {AD_MAX} 秒未結束")
        raise Stop(f"廣告超過 {AD_MAX} 秒沒有結束或關不掉，已停止。請到遊戲畫面確認")

    def _notify_stop(self, why):
        """中途停止的 Windows 通知（文字是 2026-12-22 擁有者選的：原因＋已觀看支數）"""
        if self.notify:
            seen = f"已觀看 {self.done} 支，" if self.done else ""
            self.notify("看廣告已停止", f"{seen}{why}，請到遊戲中確認。")

    # ---------- 交易所 ----------
    def free_btn(self, s, at=None):
        """不用看廣告、不用花東西就能領的「免費」按鈕中心，沒有回 None。只認文字剛好是「免費」、左邊沒有 AD 圖示、沒賣完的。
        at = 只看這個位置附近（快很多）"""
        y0, y1, x0, x1 = GRID_AREA if at is None else (at[1] - 80, at[1] + 80, max(0, at[0] - 150), at[0] + 150)
        for t, b in _boxes(s[y0:y1, x0:x1], y0, x0):
            if t.replace(" ", "") != "免費":
                continue
            if np.percentile(cv2.cvtColor(s[b[1]:b[3], b[0]:b[2]], cv2.COLOR_BGR2GRAY), 95) < FREE_LIT:
                continue
            x, y = _center(b)
            left = cv2.cvtColor(s[max(0, y - 80):y + 80, max(0, x - 220):x + 40], cv2.COLOR_BGR2GRAY)
            if left.shape[0] < self.icon.shape[0] or left.shape[1] < self.icon.shape[1]:
                continue
            ad = max(float(np.nan_to_num(cv2.matchTemplate(left, tpl, cv2.TM_CCOEFF_NORMED), nan=-1).max())
                     for tpl in (self.icon, self.icon_dark))
            if ad < FREE_TH and not _find(_boxes(s[max(0, y - SKIP_ABOVE):y + 40, max(0, x - 200):x + 200]), SKIP_WORDS):
                return x, y
        return None

    def take_free(self, x, y):
        """領 (x, y) 的「免費」，回傳有沒有領到（按鈕變了、回到交易所）"""
        self.log("[ad  ] 領取免費商品")

        def taken(s):
            return self.free_btn(s, (x, y)) is None
        for _ in range(2):   # 沒按到就再按一次
            self.tap(x, y, 0)
            if self.wait_home(6, taken):
                return True
            s = self.cap()
            if not self.is_exchange(s):
                break
            if taken(s):   # 剛好這時才領到：同一格已經變成看廣告的，不能再按
                return True
        self.log("[warn] 免費商品沒有領到，略過")
        return False

    def shop_todo(self, s, tab, failed):
        """這個分頁接下來要按的：("free", x, y) 先領免費的（領了同一格才會有廣告），("ad", [AD 按鈕…])，都沒有回 None"""
        if not self.is_exchange(s):
            return None
        p = self.free_btn(s) if tab == FREE_TAB and (tab, "free") not in failed else None
        if p:
            return ("free", *p)
        btns = [b[:2] for b in self.ad_icons(s) if (tab, b[0] // 60, b[1] // 60) not in failed]
        return ("ad", btns) if btns else None

    def do_exchange(self):
        if not self.to_exchange():
            self.log("[warn] 找不到交易所，略過交易所")
            return
        self.home = self.is_exchange
        failed = set()
        again = {}   # 看完回來同一格還是 AD 按鈕（沒拿到獎勵）的次數
        n0, unchecked = self.done, False
        for tab in TABS:
            if not self.open_tab(tab):
                self.log(f"[warn] 找不到「{tab}」分頁")
                unchecked = True
                continue
            self.log(f"[ad  ] 「{tab}」")
            frees, resets = 0, set()
            while self.done < MAX_ADS:
                # 剛領完免費的，那格過一下才變成「AD 免費」：等久一點
                s, todo = self.wait_for(lambda im: self.shop_todo(im, tab, failed | resets), 3 if frees else 1.5)
                if not todo:
                    if not self.is_exchange(s) and not self.wait_home(5):
                        raise Stop("沒有回到交易所，已停止。請到遊戲畫面確認", "未回到交易所")
                    if self.is_exchange(s):
                        break
                    continue   # 剛才被獎勵視窗蓋住，按掉了再找一次
                if todo[0] == "free":
                    frees += 1
                    if not self.take_free(*todo[1:]) or frees >= 3:   # 每天只有一個；一直看得到就是判斷錯了，別一直按
                        failed.add((tab, "free"))
                        if not self.is_exchange(self.cap()) and not (self.to_exchange() and self.open_tab(tab)):
                            raise Stop("沒有回到交易所，已停止。請到遊戲畫面確認", "未回到交易所")
                    continue
                btns = [b for b in self.ad_buttons(s) if (tab, b[0] // 60, b[1] // 60) not in failed]
                if not btns:   # 目前只看到「重置」：別的可能還沒載入，不看它、再等滿時間才能說沒有
                    resets |= {(tab, b[0] // 60, b[1] // 60) for b in todo[1]}
                    continue
                x, y, _ = btns[0]
                key = (tab, x // 60, y // 60)
                label = self.btn_text(s, x, y)
                self.log(f"[ad  ] 觀看廣告（剩 {len(btns)} 個）")
                r = self.watch(x, y)
                if r == "ok":
                    s2 = self.cap()
                    if not (self.is_exchange(s2) and self.at_tab(s2, tab)):   # 通常還停在同一個分頁，不用再點
                        self.to_exchange()
                        self.open_tab(tab)

                    def changed(im):   # 按鈕不見了，或字變了（例：「AD 1/3」→「AD 2/3」）就是有看到
                        if not self.is_exchange(im):
                            return None
                        if not any(abs(bx - x) < 60 and abs(by - y) < 60 for bx, by, _ in self.ad_icons(im)):
                            return "gone"
                        now = self.btn_text(im, x, y)
                        return now if now != label else None
                    if not self.wait_for(changed, 3)[1]:
                        # 同一格還是 AD 按鈕：廣告提早關了，沒拿到獎勵（2026-12-19 實測：兩段影片的廣告，
                        # 中間黑畫面的圓形 ✕ 按了就回交易所、藍貓石還是「免費」）。不算一支，再看一次，同一格最多 2 次
                        again[key] = again.get(key, 0) + 1
                        self.log("[warn] 廣告關掉了但沒拿到獎勵" + ("，再看一次" if again[key] < 2 else "，略過這一格"))
                        if again[key] >= 2:
                            failed.add(key)
                        continue
                    self.done += 1
                    adstate.update("exchange", add=1)
                elif not self._ad_failed(r, "交易所"):
                    failed.add(key)
                elif not (self.to_exchange() and self.open_tab(tab)):
                    raise Stop("重新啟動遊戲後找不到交易所，已停止", "重新啟動遊戲後找不到交易所")
            else:
                unchecked = True   # 到了一次最多看幾支（MAX_ADS），後面還沒看
        # left = 點了沒播的（同一天之後可能看得到）；有分頁沒看完、免費的沒領到記 None（今天尚未確認），下次「開始看廣告」才會再來
        if (FREE_TAB, "free") in failed:
            unchecked = True
        adstate.update("exchange", left=None if unchecked else len(failed))
        self.log(f"[ad  ] 交易所：看了 {self.done - n0} 支" if self.done > n0 else "[ad  ] 交易所：沒有可以看的廣告")

    # ---------- 飯糰（大廳上方，每天 6 次、冷卻 5 分鐘） ----------
    def is_rice(self, s):
        y0, y1, x0, x1 = RICE_TITLE
        return _find(_boxes(s[y0:y1, x0:x1]), ("恢復飯糰",)) is not None

    @staticmethod
    def rice_card(s):
        """「恢復飯糰」視窗左邊那張（飯糰×5、看廣告）：(今天還剩幾次, 還要等幾秒)，「免費」= 0 秒；讀不到的是 None"""
        y0, y1, x0, x1 = RICE_CARD
        left = wait = None
        for t, _ in _boxes(s[y0:y1, x0:x1]):
            tt = t.replace(" ", "").lower()
            m = re.search(r"(\d+)/\d+", tt)
            if "庫存" in tt and m:
                left = int(m.group(1))
            elif "免費" in tt:
                wait = 0
            else:
                m = re.fullmatch(r"(?:(\d+)m)?(\d+)s", tt)   # 冷卻中按鈕變成「04m 54s」
                if m:
                    wait = int(m.group(1) or 0) * 60 + int(m.group(2))
        return left, wait

    def open_rice(self, lobby=False):
        """主畫面「大廳」分頁上方點飯糰 → 「恢復飯糰」視窗。lobby = 已經在「任務」頁面（主迴圈打任務時），點那裡上方的飯糰。
        回傳那張截圖，打不開回 None"""
        if lobby:
            btn = LOBBY_RICE_BTN
        else:
            if not self.to_main():
                return None
            if not self.is_hall(self.cap()):   # 不在「大廳」分頁（別的分頁上方沒有飯糰）
                self.main_tab("大廳", self.is_hall)
            btn = RICE_BTN
        for _ in range(2):
            self.tap(*btn, 0)
            s, _ = self.wait_for(self.rice_ready, 1.5)
            if self.is_rice(s):
                return s
        return None

    def rice_ready(self, s):
        """「恢復飯糰」視窗開好了、讀得到按鈕（免費或倒數）或庫存 0"""
        if not self.is_rice(s):
            return None
        left, wait = self.rice_card(s)
        return (left, wait) if wait is not None or left == 0 else None

    def do_rice(self, lobby=False):
        """看一支飯糰廣告。回傳下次可以看的時間（epoch 秒）；今天看完、打不開回 None。
        lobby = 從「任務」頁面開（主迴圈打任務時順便看；卡住重開遊戲後就不再看，交給主迴圈回任務頁面）"""
        for attempt in range(2):   # 卡住重開遊戲後再走一次
            if attempt and lobby:
                return None
            s = self.open_rice(lobby)
            if s is None:
                self.log("[warn] 打不開「恢復飯糰」視窗，略過飯糰")
                return None
            left, wait = self.rice_card(s)
            if left == 0 or wait is None or wait > 0:
                self.close_popup(RICE_CLOSE, self.is_rice)
                if left == 0:
                    self.log("[ad  ] 飯糰：今天的廣告次數已用完")
                    adstate.update("rice", left=0, next=None)
                    return None
                if wait is None:
                    self.log("[warn] 讀不到飯糰的廣告按鈕，略過飯糰")
                    return None
                nxt = time.time() + wait
                adstate.update("rice", left=left, next=nxt)
                return nxt
            self.log(f"[ad  ] 飯糰：觀看廣告（今天剩 {left if left is not None else '?'} 次）")
            self.home = self.is_rice
            r = self.watch(*RICE_FREE)
            if r == "ok":
                self.done += 1
                # 剛領完按鈕還是「免費」，等它變成倒數
                s, _ = self.wait_for(lambda im: self.rice_ready(im) if self.rice_card(im)[1] != 0 else None, 1.5)
                left, wait = self.rice_card(s)
                nxt = time.time() + (wait if wait else RICE_GAP) if left != 0 else None
                adstate.update("rice", add=1, left=left, next=nxt)
                self.close_popup(RICE_CLOSE, self.is_rice)
                return nxt
            if not self._ad_failed(r, "恢復飯糰視窗"):
                self.close_popup(RICE_CLOSE, self.is_rice)
                return None
        return None

    # ---------- 忍術研究（貓莊園 → 忍術，每天 1 次，給貓賀秘傳書） ----------
    def is_research(self, s):
        y0, y1, x0, x1 = RESEARCH_SUB   # 標題「忍術研究」跟貓莊園右上的按鈕同字，用副標題認
        return _find(_boxes(s[y0:y1, x0:x1]), ("其中一種忍術",)) is not None   # OCR 偶爾把「升級」讀成「升极」

    def research_ad(self, s):
        """忍術研究視窗左下紫色「觀看廣告」（左邊有 AD 圖示）的中心，沒有（今天看過了）回 None"""
        y0, y1, x0, x1 = RESEARCH_AD_AREA
        for t, b in _boxes(s[y0:y1, x0:x1], y0, x0):
            if t.replace(" ", "") == "觀看廣告":
                icon = (b[1] - 40, b[3] + 40, max(0, b[0] - 260), b[0] + 20)
                # 這裡的 AD 圖示比交易所大（樣板放大 1.55 倍最像，0.97；原本的 0.8～1.0 倍只有 0.42，2026-12-18 誤判成看過了）
                if self.icon_score(s, icon, RESEARCH_ICON_SCALES) >= AD_TH:
                    return _center(b)
        return None

    def open_research(self):
        if not self.to_main():
            return None
        s, _ = self.main_tab("貓莊園", self.farm_tabs)
        self.tap(FARM_NINJUTSU[0], s.shape[0] + FARM_NINJUTSU[1], 0)   # 下方子分頁「忍術」

        def btn(im):
            y0, y1, x0, x1 = RESEARCH_BTN
            hit = _find(_boxes(im[y0:y1, x0:x1], y0, x0), ("忍術研究",))
            return _center(hit[1]) if hit else None
        _, p = self.wait_for(btn, 1.5)
        if not p:
            return None
        for _ in range(2):
            self.tap(*p, 0)
            s, _ = self.wait_for(lambda im: self.is_research(im) and self.research_ad(im), 1.5)
            if self.is_research(s):
                return s
        return None

    def do_research(self):
        for _ in range(2):
            s = self.open_research()
            if s is None:
                self.log("[warn] 打不開「忍術研究」視窗，略過忍術研究")
                return
            p = self.research_ad(s)
            if not p:
                self.log("[ad  ] 忍術研究：今天的廣告已看過")
                adstate.update("research", left=0)
                self.close_popup(RESEARCH_CLOSE, self.is_research)
                return
            self.log("[ad  ] 忍術研究：觀看廣告")
            self.home = self.is_research
            r = self.watch(*p)
            if r == "ok":
                self.done += 1
                gone = self.wait_for(lambda im: self.is_research(im) and not self.research_ad(im), 1.5)[1]
                adstate.update("research", add=1, left=0 if gone else None)
                self.close_popup(RESEARCH_CLOSE, self.is_research)
                return
            if not self._ad_failed(r, "忍術研究視窗"):
                self.close_popup(RESEARCH_CLOSE, self.is_research)
                return

    # ---------- 抽獎（每個卡池左下「1 次」有 AD 圖示的那顆，每天各 1 次） ----------
    def gacha_title(self, s):
        """卡池標題（左上的大字），讀不到回 None。標題左邊的粉紅直條偶爾讀成「|」，去掉：
        2026-12-22 按廣告前讀成「|一般飾品手工藝」，看完回到同一個卡池卻比不到（字數不同），誤判沒回到抽獎頁而停止"""
        y0, y1, x0, x1 = GACHA_TITLE
        bs = _boxes(s[y0:y1, x0:x1])
        if not bs:
            return None
        return max(bs, key=lambda tb: tb[1][2] - tb[1][0])[0].replace(" ", "").lstrip("|｜丨Il1!") or None

    def gacha_ad(self, s):
        """左下「1 次」按鈕上有 AD 圖示 → 按鈕中心。只看這一顆：沒有廣告時它是「1 次／紅貓石 70」，旁邊兩顆用抽獎券"""
        return GACHA_BTN if self.icon_score(s, GACHA_AD_AREA) >= AD_TH else None

    def gacha_pool(self, s, before):
        """換到新的卡池了（名稱跟 before 不同），而且看得出左下那顆要不要廣告：(名稱, 有沒有廣告)；還看不出來回 None"""
        title = self.gacha_title(s)
        if title is None or (before and _same(title, before)):
            return None
        if self.gacha_ad(s):
            return title, "ad"
        y0, y1, x0, x1 = GACHA_AD_AREA
        return (title, "paid") if any(GACHA_PAID.search(t.replace(" ", "")) for t, _ in _boxes(s[y0:y1, x0:x1])) else None

    def do_gacha(self):
        """按 » 把每個卡池走一圈（繞回看過的就停），左下有 AD 圖示的就看廣告單抽。
        抽完是「點擊螢幕繼續」（擁有者 2026-12-18 說的，還沒實機看過），watch 裡會按掉，回到同一個卡池才算完成"""
        n0, left = self.done, 0
        for _ in range(2):   # 卡住重開遊戲後再走一次（看過的池左下已經不是 AD，不會重看）
            if not self.to_main():
                self.log("[warn] 回不到主畫面，略過抽獎")
                return
            before = self.gacha_title(self.cap())   # 換頁前同一個位置的字，免得把上一頁當成卡池
            s, _ = self.main_tab("抽獎", lambda im: self.gacha_pool(im, before))
            seen, restarted, unchecked = [], False, False
            for _ in range(GACHA_MAX):
                title = self.gacha_title(s)
                if title is None:
                    self.log("[warn] 讀不到卡池名稱，略過抽獎")
                    return
                if any(_same(title, t) for t in seen):   # 繞一圈了
                    break
                seen.append(title)
                if self.gacha_ad(s):
                    time.sleep(0.5)
                    p = self.gacha_ad(self.cap())   # 按之前再確認一次：同一個位置沒廣告時是紅貓石單抽，不能按錯
                    if p:
                        self.log(f"[ad  ] 抽獎「{title}」：觀看廣告單抽")
                        self.home = lambda im, t=title: _same(self.gacha_title(im), t)
                        r = self.watch(*p)
                        if r == "popup" and self.wait_home(GACHA_RESULT_WAIT):
                            r = "ok"   # 抽卡動畫、結果要多點幾下：watch 只等 5 次，這裡再等一下
                        if r == "ok":
                            self.done += 1
                            adstate.update("gacha", add=1)
                        elif self._ad_failed(r, "抽獎頁"):
                            restarted = True
                            break
                        else:
                            left += 1
                for _ in range(2):   # 名稱沒變 = 沒按到，再按一次（不然會當成繞了一圈，後面的卡池都不看）
                    self.tap(*GACHA_NEXT, 0)
                    s, pool = self.wait_for(lambda im, t=title: self.gacha_pool(im, t), 2.0)
                    if pool or not _same(self.gacha_title(s), title):
                        break
            else:
                unchecked = True   # 沒繞回看過的卡池：可能還有沒看到的
            if not restarted:
                break
        else:
            unchecked = True   # 兩次都卡住重開：卡住那個卡池之後的都還沒看
        adstate.update("gacha", left=None if unchecked else left)
        n = self.done - n0
        self.log(f"[ad  ] 抽獎：看了 {n} 支" if n else "[ad  ] 抽獎：沒有可以看的廣告單抽")

    # ---------- 作坊（貓莊園 → 作坊：每個作坊「領取」左邊的 AD，看完正在做的那格立刻完成） ----------
    def is_workshop(self, s):
        y0, y1, x0, x1 = WORKSHOP_TITLE
        return _find(_boxes(s[y0:y1, x0:x1]), ("作坊",)) is not None

    def workshop_ads(self, s):
        """作坊頁上整顆露出來的 AD 按鈕中心 [(x, y)]，由上往下"""
        y0, y1 = WORKSHOP_AREA
        g = cv2.cvtColor(s[y0:y1], cv2.COLOR_BGR2GRAY)
        out = []
        for k in WORKSHOP_SCALES:
            t = cv2.resize(self.icon, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR)
            r = np.nan_to_num(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED), nan=-1)
            th, tw = t.shape
            while True:
                _, v, _, (x, y) = cv2.minMaxLoc(r)
                if v < AD_TH:
                    break
                cx, cy = x + tw // 2, y0 + y + th // 2
                if all(abs(cx - a) > tw or abs(cy - b) > th for a, b in out):
                    out.append((cx, cy))
                cv2.rectangle(r, (x - tw, y - th), (x + tw, y + th), -1, -1)
        return sorted(out, key=lambda p: p[1])

    def workshop_ready(self, s, y=None):
        """作坊頁上整顆露出來、亮著的「領取」中心 [(x, y)]，由上往下。灰色的（還沒做好）不算。y = 只看這個高度那一排（快很多）"""
        y0, y1 = WORKSHOP_AREA if y is None else (max(0, y - 80), y + 80)
        out = []
        for t, b in _boxes(s[y0:y1 + 60, 700:1400], y0, 700):
            if t.replace(" ", "") not in ("領取", "须取", "須取") or _center(b)[1] > y1:
                continue
            sat = cv2.cvtColor(s[b[1]:b[3], b[0]:b[2]], cv2.COLOR_BGR2HSV)[..., 1].mean()
            if sat >= WORKSHOP_LIT:   # 亮的是橘色底；還沒做好是灰色（飽和度低）
                out.append(_center(b))
        return sorted(out, key=lambda p: p[1])

    def claim(self, p):
        """按作坊的「領取」p、按掉獎勵視窗。回傳有沒有領到（那顆不亮了）"""
        def gone(s):
            return not any(same_btn(p, q) for q in self.workshop_ready(s, p[1]))
        self.log("[ad  ] 作坊：領取")
        for _ in range(2):   # 還亮著 = 沒按到，再按一次
            self.tap(*p, 0)
            if self.wait_home(5, gone):
                return True
            if not self.is_workshop(self.cap()):
                break
        self.log("[warn] 作坊：沒有領取成功")
        return False

    def open_workshop(self):
        if not self.to_main():
            return None
        s, _ = self.main_tab("貓莊園", self.farm_tabs)
        for _ in range(2):
            self.tap(FARM_WORKSHOP[0], s.shape[0] + FARM_WORKSHOP[1], 0)
            s, ok = self.wait_for(self.is_workshop, 1.5)
            if ok:
                return s
        return None

    def scroll_workshop(self, up=False):
        """作坊頁往下（up=True 往上）捲一段，回傳捲完的截圖；捲不動（到底／到頂了）回 None"""
        before = cv2.cvtColor(self.cap(), cv2.COLOR_BGR2GRAY)
        k = self.k
        a, b = (900, 1800) if up else (1800, 900)
        # 放開前停 0.5 秒：不然放開後還會再滑 2 秒左右，找到的按鈕位置會跑掉（2027-01-01 實測）
        self.dev.swipe(720 * k, a * k, 720 * k, b * k, 0.6, hold=0.5)
        s = self.wait_still(WORKSHOP_AREA, 2.0)
        after = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        y0, y1 = WORKSHOP_AREA
        diff = float(np.abs(after[y0:y1].astype(int) - before[y0:y1].astype(int)).mean())
        return s if diff >= 8 else None

    def workshop_top(self):
        """作坊頁捲回最上面。讀得到第一個作坊「鑄幣廠」的名牌在最上面就不用捲"""
        for _ in range(WORKSHOP_SCROLLS + 1):
            y0, y1, x0, x1 = WORKSHOP_FIRST
            hit = _find(_boxes(self.cap()[y0:y1, x0:x1], y0, x0), ("鑄幣", "幣廠"))
            if hit and abs(_center(hit[1])[1] - 335) <= 15 or self.scroll_workshop(up=True) is None:
                break

    def workshop_page(self, i, failed):
        """看完目前畫面上每個作坊的廣告，看完一支就按旁邊的「領取」；再把其他亮著的也領掉。
        i = 往下捲了幾次、failed = 沒看成的 [(i, x, y)]。回傳 "restarted"（卡住重開了遊戲）／"more"（還沒找完）／None"""
        again = []
        for _ in range(WORKSHOP_MAX):
            s = self.cap()
            if not self.is_workshop(s):   # 獎勵視窗晚一點才跳出來：按掉再找，不然會當成沒有廣告
                if not self.wait_home(5):
                    raise Stop("沒有回到作坊，已停止。請到遊戲畫面確認", "未回到作坊")
                s = self.cap()
            btns = [p for p in self.workshop_ads(s) if not any(j == i and same_btn(p, (x, y)) for j, x, y in failed)]
            if not btns:
                break
            p = btns[0]

            def got(s):   # 這裡沒有獎勵視窗：AD 按鈕不見了就是拿到了
                return self.is_workshop(s) and not any(same_btn(p, q) for q in self.workshop_ads(s))
            self.log("[ad  ] 作坊：觀看廣告")
            r = self.watch(*p, got=got)
            if r != "ok":
                if self._ad_failed(r, "作坊"):
                    return "restarted"
                failed.append((i, *p))
                continue
            # 看完 AD 按鈕不見，「領取」變亮並往左移到兩顆中間
            s, lit = self.wait_for(lambda im: got(im) and self.workshop_ready(im, p[1]), CLAIM_WAIT)
            if not lit and not got(s):   # AD 按鈕還在：廣告提早關了，再看一次，同一個最多 2 次
                again.append(p)
                if sum(same_btn(p, q) for q in again) >= 2:
                    failed.append((i, *p))
                self.log("[warn] 廣告關掉了但沒拿到獎勵")
                continue
            self.done += 1
            adstate.update("workshop", add=1)
            if lit:
                self.claim(lit[0])
            else:
                self.log("[warn] 作坊：看完廣告但「領取」沒有變亮，沒有領取")
        else:
            return "more"
        for p in self.workshop_ready(self.cap()):   # 沒看廣告也做好了的、上次看完沒領到的
            if not self.claim(p):
                break
        return None

    def do_workshop(self):
        """由上往下一趟：看完一支就領旁邊的「領取」，不用再捲回去領（2027-01-01 擁有者要求；
        2026-12-23～31 是全部看完再捲回最上面一起領，因為那之前「領取」亮不亮的門檻太高、常常沒領到就捲走了）"""
        n0, failed = self.done, []
        for _ in range(2):   # 卡住重開遊戲後再走一次
            if self.open_workshop() is None:
                self.log("[warn] 打不開「作坊」頁面，略過作坊")
                return
            self.home = self.is_workshop
            # 遊戲記得上次捲到哪裡，打開時不一定在最上面；下面只會往下找，不先捲回去就看不到上面的作坊
            # （2026-12-24 打開就停在最底下，漏看鑄幣廠的廣告）
            self.workshop_top()
            r, unchecked = None, False
            for i in range(WORKSHOP_SCROLLS + 1):
                r = self.workshop_page(i, failed)
                unchecked |= r == "more"
                if r == "restarted" or i == WORKSHOP_SCROLLS or self.scroll_workshop() is None:
                    break
            if r != "restarted":
                break
        else:
            unchecked = True   # 兩次都卡住重開：後面的作坊還沒找
        n = self.done - n0
        # 領完才寫：領到一半被停止時 left 還不是 0，下次會再進來
        adstate.update("workshop", left=None if unchecked else len(failed))
        self.log(f"[ad  ] 作坊：看了 {n} 支" if n else "[ad  ] 作坊：沒有可以看的廣告")

    # ---------- 每日運勢（大廳右邊「每日運勢」，每天 1 次，隨機能力加成；重抽不看） ----------
    def is_fortune(self, s):
        y0, y1, x0, x1 = FORTUNE_ROOF
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        return float(cv2.matchTemplate(g, self.fortune_tpl, cv2.TM_CCOEFF_NORMED).max()) >= FORTUNE_TH

    def fortune_ad(self, s):
        """神社視窗的「查看運勢」（左邊有 AD 圖示）中心；看過了（只剩結果卡）回 None。
        結果卡的「觀看廣告重抽」位置和 AD 圖示都一樣，只能靠字分辨"""
        y0, y1, x0, x1 = FORTUNE_BTN_AREA
        for t, b in _boxes(s[y0:y1, x0:x1], y0, x0):
            if t.replace(" ", "") == "查看運勢":
                icon = (b[1] - 60, b[3] + 60, max(0, b[0] - 320), b[0] + 20)
                if self.icon_score(s, icon, FORTUNE_SCALES) >= AD_TH:
                    return _center(b)
        return None

    def open_fortune(self):
        if not self.to_main():
            return None
        if not self.is_hall(self.cap()):   # 不在「大廳」分頁
            self.main_tab("大廳", self.is_hall)

        def icon(im):   # OCR 常把「運」讀錯（實測「每日通勢」）
            hit = _find(_boxes(im[700:1700, 1100:1440], 700, 1100), ("每日運", "日運勢", "日通勢", "日運势"))
            return _center(hit[1]) if hit else None
        _, p = self.wait_for(icon, 2.0)
        if not p:
            return None
        for _ in range(2):
            self.tap(p[0], p[1] - 60, 0)   # 字上面的圖示
            s, ok = self.wait_for(self.is_fortune, 2.0)
            if ok:
                return s
        return None

    def close_fortune(self):
        """結果卡（看過了）按它的 ✕ 一下就回大廳；還沒看的神社視窗按右上 ✕"""
        pos = FORTUNE_CLOSE if self.fortune_ad(self.cap()) else FORTUNE_RESULT_CLOSE
        if not self.close_popup(pos, self.is_fortune):   # 按鈕還沒浮出來時會猜錯哪一種，換另一個 ✕
            self.close_popup(FORTUNE_RESULT_CLOSE if pos == FORTUNE_CLOSE else FORTUNE_CLOSE, self.is_fortune)

    def fortune_kind(self, s):
        """結果卡上的運勢名稱（FORTUNES 的名稱），讀不到回 None"""
        y0, y1, x0, x1 = FORTUNE_TITLE
        text = "".join(t.replace(" ", "") for t, _ in _boxes(s[y0:y1, x0:x1]))
        return next((name for name, key in FORTUNES if key in text), None)

    def wait_fortune_ad(self):
        """等「查看運勢」浮出來（FORTUNE_BTN_WAIT 秒），回傳位置；一直沒有（今天看過了）回 None"""
        t0 = time.time()
        while True:
            p = self.wait_for(self.fortune_ad, 1)[1]   # 浮出來、停住了才按
            if p or time.time() - t0 >= FORTUNE_BTN_WAIT:
                return p

    def fortune_result(self, s):
        """抽到了：結果卡上的運勢名稱，而且「查看運勢」不見了；還沒抽到回 None"""
        return self.fortune_kind(s) if self.is_fortune(s) and not self.fortune_ad(s) else None

    def do_fortune(self):
        """每天只看一次「查看運勢」，結果卡的「觀看廣告重抽」不按（2026-12-22 擁有者要求只抽一次；
        2026-12-19～21 是兩次都抽）"""
        for _ in range(3):   # 看廣告、確認抽到了，加上沒抽到或卡住重開遊戲再走一次
            s = self.open_fortune()
            if s is None:
                self.log("[warn] 打不開「每日運勢」，略過每日運勢")
                return
            p = self.wait_fortune_ad()
            if p is None:
                self.log(f"[ad  ] 每日運勢：{self.fortune_kind(self.cap()) or '今天已經看過'}")
                adstate.update("fortune", left=0)
                self.close_fortune()
                return
            self.log("[ad  ] 每日運勢：觀看廣告")
            self.home = self.is_fortune
            r = self.watch(*p, got=self.fortune_result)
            if r == "ok":
                self.done += 1
                adstate.update("fortune", add=1, left=None)
                kind = self.wait_for(self.fortune_result, 1.5)[1]
                if kind:   # 看得到抽到什麼，不用關掉再開一次確認
                    self.log(f"[ad  ] 每日運勢：{kind}")
                    adstate.update("fortune", left=0)
                    self.close_fortune()
                    return
                self.close_fortune()   # 關掉再開確認真的抽到了：廣告太早關掉時「查看運勢」還在，再看一次
                continue
            elif self._ad_failed(r, "每日運勢"):   # 卡住重開遊戲：重新走過去
                continue
            self.close_fortune()
            return

    # ---------- 任務獎勵 2 倍（結算畫面，每天 5 次；主迴圈打任務時看，不在「開始看廣告」裡） ----------
    def is_result(self, s):
        """任務結算畫面（上方「任務成功!」）。只看上半部：AdMob 廣告中下半截停著舊畫面"""
        y0, y1, x0, x1 = RESULT_TITLE
        return _find(_boxes(s[y0:y1, x0:x1]), ("任務成功",)) is not None

    @staticmethod
    def double_btn(s):
        """結算畫面的「獲得2倍!(5/5)」：(x, y, 今天還剩幾次)；剩餘次數讀不到是 None，沒有這顆按鈕回 None"""
        y0, y1, x0, x1 = DOUBLE_AREA
        for t, b in _boxes(s[y0:y1, x0:x1], y0, x0):
            tt = t.replace(" ", "")
            if "2倍" in tt:
                m = DOUBLE_RE.search(tt)
                return (*_center(b), int(m.group(1)) if m else None)
        return None

    def do_double(self):
        """在任務結算畫面按「獲得2倍!」看一支廣告（2026-12-19 實機：先跳確認視窗，看完直接回結算畫面、
        獎勵數量變 2 倍、按鈕消失，沒有「點擊螢幕繼續」）。回傳有沒有看完；廣告卡住重開了遊戲回 "restarted"
        （結算畫面沒了，主迴圈要當作按過確認）"""
        s = self.cap()
        if not self.is_result(s):
            return False
        b = self.double_btn(s)
        if b is None:
            self.log("[ad  ] 結算畫面沒有「獲得2倍!」按鈕")
            return False
        x, y, left = b
        if left == 0:
            self.log("[ad  ] 任務獎勵 2 倍：今天的廣告次數已用完")
            adstate.update("double", left=0)
            return False
        self.log(f"[ad  ] 任務獎勵 2 倍：觀看廣告（今天剩 {left if left is not None else '?'} 次）")
        self.home = self.is_result
        # 看完直接回結算畫面、按鈕不見，沒有獎勵視窗
        r = self.watch(x, y, got=lambda im: self.is_result(im) and self.double_btn(im) is None)
        if r != "ok":
            # 卡住重開遊戲後不再回結算畫面（任務獎勵已經領了），交給主迴圈
            return "restarted" if self._ad_failed(r, "結算畫面") else False
        if self.double_btn(self.cap()) is not None:   # 按鈕還在：廣告提早關了，沒拿到加倍
            self.log("[warn] 廣告關掉了，但「獲得2倍!」按鈕還在（可能沒拿到加倍）")
            return False
        self.done += 1
        adstate.update("double", add=1, left=None if left is None else left - 1)
        return True

    # ---------- 全部 ----------
    def run(self, places=adstate.PLACES):
        import ocr
        if not ocr.has_accurate():  # 認畫面、找分頁、讀「Reward granted」都靠 RapidOCR
            self.log("[warn] 文字辨識（RapidOCR）無法使用，不能看廣告")
            return False
        # 飯糰先看讓冷卻開始，等冷卻的時候看別的
        order = [p for p in ORDER if p in places]
        if not order:
            self.log("[warn] 沒有勾選要看廣告的地方")
            return False
        # 今天已完成的（ads_today.json 的 left = 0，面板卡片顯示「今日已完成」）不再走過去；04:00 換日歸零
        day, now = adstate.load(), time.time()
        done = [p for p in order if adstate.finished(day[p])]
        if done:
            self.log(f"[ad  ] 今日已完成，略過：{'、'.join(PLACE_NAMES[p] for p in done)}")
        order = [p for p in order if p not in done]
        nxt = day["rice"]["next"] if "rice" in order else None
        if nxt and nxt > now + RICE_SOON:   # 飯糰還在冷卻：先不去，最後照冷卻時間決定要不要等
            order.remove("rice")
        else:
            nxt = None
        try:
            for p in order:
                if p == "rice":
                    nxt = self.do_rice()
                else:
                    getattr(self, f"do_{p}")()
            # 2026-12-18 擁有者：不乾等冷卻（等的時候不能打任務），剩下的交給「回到任務頁面時觀看飯糰廣告」
            while nxt and nxt - time.time() <= RICE_SOON:
                time.sleep(max(0.0, nxt - time.time()) + 3)
                order.append("rice")   # 有動到遊戲畫面，最後要回主畫面
                nxt = self.do_rice()
            if nxt:
                left = adstate.load()["rice"]["left"]
                self.log(f"[ad  ] 飯糰冷卻中，{time.strftime('%H:%M', time.localtime(nxt))} 後可再看"
                         + (f"（今天還剩 {left} 次）" if left else ""))
        except Stop as e:
            self.log(f"[warn] {e}")
            if e.why:
                self._notify_stop(e.why)
            return False
        if order:   # 全部略過時沒動過遊戲畫面，不用回主畫面
            self.to_main()
        self.log(f"[ad  ] 完成：看了 {self.done} 支廣告" if self.done else "[ad  ] 沒有可以看的廣告")
        if self.notify:
            self.notify("看廣告已完成", f"共觀看 {self.done} 支廣告" if self.done else "沒有可以看的廣告")
        return True


class Stop(Exception):
    """看廣告要整個停止（訊息會印成 [warn]）。why = 「開始看廣告」停止時 Windows 通知寫的原因；
    None = 丟出來之前已經通知過（_ad_failed 廣告卡住，打任務時看廣告也要通知）"""

    def __init__(self, msg, why=None):
        super().__init__(msg)
        self.why = why


def run(dev, places=adstate.PLACES, log=print, notify=None):
    """places = 要看的地方（adstate.PLACES 的子集）；notify(標題, 內容) = Windows 通知（auto_skill.notify）"""
    return AdRunner(dev, log, notify).run(places)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    import auto_skill
    import mainlock
    if not mainlock.acquire():  # 跟主迴圈同一把鎖：兩個同時點遊戲會打架
        print("[warn] 自動選技能執行中，請先停止")
        sys.exit(1)
    dev = auto_skill.make_device({})
    if "--restart" in sys.argv:   # 只測重開遊戲：關掉 → 重新啟動 → 等到主畫面
        print("結果：", AdRunner(dev).restart_game())
    else:   # python ads.py [rice exchange gacha research]：只看列出的地方
        run(dev, [p for p in sys.argv[1:] if p in adstate.PLACES] or adstate.PLACES)
