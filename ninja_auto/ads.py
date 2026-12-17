"""看廣告領獎勵：主畫面 → 雜貨店 → 交易所，把「每日幸運商店」「每日商店」裡有 AD 圖示的按鈕都看一遍。

面板「設定 → 模式」選「看廣告」再按開始（auto_skill.run 看到 run_mode == "ads" 就只跑這裡，跑完結束）。
量自 Google Play 版實機（2026-12-17，751×1335 → 寬 1440），樣本流程：
  點紫色「▶AD 1/1」→ 廣告（AdMob）。WGC 和 PrintWindow 都截不到影片（上半黑、下半停在點之前的商店畫面，
  所以廣告中商店的 AD 按鈕還「看得到」，不能拿來判斷）。5 秒左右右上角出現圓形 ✕（提早關會沒有獎勵，不按），
  看完（實測 55～67 秒）右上變成「Reward in 0 seconds」→「Reward granted ✕」膠囊，按膠囊右邊的 ✕
  → 遊戲跳「今天的運勢」獎勵視窗，下面「點擊螢幕繼續」→ 點了回交易所，那格變灰色「領取完成」。
安全規則（2026-12-17 使用者要求只看交易所的廣告）：
- 廣告播放中只按控制鈕：「Reward granted」旁邊的 ✕、Meta 的「▶|」、多段廣告的喇叭，其他地方都不點（點到廣告內容會開商店／瀏覽器）。
- 交易所其他按鈕是用藍貓石／金幣買東西，只點比得到 AD 圖示的按鈕；每日商店最下面的「重置」（看廣告重置品項）不點。
詳細見 docs/dev/ads.md。
"""
import re
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
BASE_W = 1440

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
# 廣告：上方這段讀「Reward granted」。膠囊右邊的 ✕ 在文字框右緣 +62、垂直置中（實測文字框 986~1310、✕ 在 1372,72）
AD_TOP = 300
GRANTED = ("reward granted", "已獲得獎勵", "獎勵已發放", "已获得奖励")
CLOSE_DX = 62
# Meta 的廣告（全畫面截得到，下方「Ad 1 of 2」、進度條）：每一支播完右上出現「▶|」、進度條滿，要按「▶|」才換下一支，
# 最後一支按了就回遊戲跳獎勵視窗（不按會一直停著／影片一直重播，2026-12-17 實測卡了 3 分鐘）。
# 灰階樣板只取圓圈內部（背後是影片）：有按鈕 0.98~1.0，其他 170 多張截圖 ≤ 0.8（獎勵視窗的亮點）
NEXT_AREA = (0, 400, 1100, 1440)
NEXT_TH = 0.9
BAR_AREA = (2200, 2520, 40, 1400)  # 進度條：滿的時候某一列 ≥ 0.9 是亮灰（播放中 ≤ 0.11）
BAR_FULL = 0.85
# Google「Ad 1 of 2」（上方進度條、右上綠色「安裝」）：聲音開著時影片在背景會停住、不會出現 ✕。
# 使用者 2026-12-18 實測 3 支：把影片右下的喇叭關掉就會跑完出現 ✕，兩段廣告各要關一次。
# 這種廣告左上角寫「Ad 1 of 2」（Meta 的寫在最下面），每一段（Ad 1、Ad 2）各按一次喇叭（按兩次會切回有聲音）。
# 喇叭在影片框右下角往內 SOUND_DX/DY（4 張截圖影片框都是 x 110~1333、下緣 2289，喇叭中心 1312,2237），
# 一半在影片上、一半在黑邊：影片是白底時什麼樣板都比不到，所以用影片框算位置；
# 深色影片時白色遮罩樣板 ad_sound.png 比得到（這種喇叭 1.0，其他廣告有圓底的喇叭 ≤ 0.61）就用比到的位置
SEG_AREA = (0, 130, 0, 600)     # 「Ad 1 of 2」
SOUND_TH = 0.8
SOUND_DX, SOUND_DY = 21, 52
SOUND_WAIT = 2                  # 新的一段出現幾秒後才按（換段動畫中）
AD_START = 15                 # 點了 AD 按鈕幾秒內沒進廣告就當作沒反應（廣告沒載入）
AD_MAX = 150                    # 進廣告（或上次按「▶|」）後最多等幾秒沒結束就放棄（不硬按 ✕，請使用者看）
CONTINUE = ("點擊螢幕繼續", "點擊畫面繼續")
MAX_ADS = 12                    # 一次最多看幾支（防無限循環）
# 卡住就重開遊戲（2026-12-18 使用者要求：協作者遇到沒有喇叭、完全卡死的廣告，只能重開）。
# 啟動網址從開始功能表「Google Play Games」資料夾裡的遊戲捷徑（.lnk 裡存的是網址）讀，讀不到用這個（量自 yiyunrin 的電腦）
GAME_URI = "googleplaygames://launch/?id=com.cookapps.catshinobi&lid=1&pid=1"
RESTART_MAX = 2                 # 一次看廣告最多重開幾次（同一格一直卡住就停止並通知）
CLOSE_WAIT = 5                  # 送關閉視窗後等幾秒，還在就結束程序（實測 WM_CLOSE 關不掉遊戲，都是靠結束程序）
BOOT_WAIT = 240                 # 重新啟動後最多等幾秒回到主畫面


def scaled(raw):
    k = BASE_W / raw.shape[1]
    return raw if raw.shape[1] == BASE_W else cv2.resize(raw, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


def _boxes(img, y0=0, x0=0):
    import ocr
    return [(t, (a + x0, b + y0, c + x0, d + y0)) for t, (a, b, c, d) in ocr.read_boxes(img)]


def _find(boxes, words):
    for t, b in boxes:
        tt = t.replace(" ", "").lower()
        if any(w.replace(" ", "").lower() in tt for w in words):
            return t, b
    return None


def _center(b):
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2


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
        p = ROOT / "templates" / "ad_next.png"
        self.next_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "ad_sound.png"
        self.sound_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        self.done = 0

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

    def at_exchange(self):
        """確定回到交易所：隔 0.8 秒連續兩張都是（廣告中偶爾會夾一張舊的交易所畫面，見 device.md 殘影）"""
        if not self.is_exchange(self.cap()):
            return False
        time.sleep(0.8)
        s = self.cap()
        return self.is_exchange(s) and not self.continue_btn(s)

    def tap(self, x, y, wait=1.2):
        self.dev.tap(x * self.k, y * self.k)
        time.sleep(wait)

    # ---------- 認畫面 ----------
    def is_exchange(self, s):
        y0, y1, x0, x1 = TITLE_AREA
        return _find(_boxes(s[y0:y1, x0:x1]), ("交易所",)) is not None

    def continue_btn(self, s):
        """獎勵視窗的「點擊螢幕繼續」位置，沒有回 None"""
        h = _find(_boxes(s[1500:2500], 1500), CONTINUE)
        return _center(h[1]) if h else None

    def granted(self, s):
        """廣告看完的「Reward granted ✕」：回傳 ✕ 的位置，沒有回 None"""
        h = _find(_boxes(s[:AD_TOP]), GRANTED)
        if not h:
            return None
        b = h[1]
        return min(b[2] + CLOSE_DX, BASE_W - 20), (b[1] + b[3]) // 2

    def next_btn(self, s):
        """Meta 廣告右上的「▶|」中心，沒有回 None"""
        y0, y1, x0, x1 = NEXT_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        r = np.nan_to_num(cv2.matchTemplate(g, self.next_tpl, cv2.TM_CCOEFF_NORMED), nan=-1)
        _, v, _, (x, y) = cv2.minMaxLoc(r)
        if v < NEXT_TH:
            return None
        return x0 + x + self.next_tpl.shape[1] // 2, y0 + y + self.next_tpl.shape[0] // 2

    @staticmethod
    def confirm_btn(s):
        """有些 AD 按鈕（每日商店的「重置」）先跳「觀看廣告」確認視窗：標題和按鈕都叫「觀看廣告」，只回橘色按鈕那個的中心。
        下面常疊「刪除廣告」推銷（300 紅貓石，也是橘色按鈕），所以一定要文字完全等於「觀看廣告」"""
        for t, b in _boxes(s):
            if t.replace(" ", "") != "觀看廣告":
                continue
            x0, y0, x1, y1 = b
            hsv = cv2.cvtColor(s[y0:y1, max(0, x0 - 40):x0 + 1], cv2.COLOR_BGR2HSV).reshape(-1, 3).mean(0)
            if 8 <= hsv[0] <= 30 and hsv[1] >= 150 and hsv[2] >= 200:   # 實測 19/210/255；標題是深藍底 115/163/88
                return _center(b)
        return None

    def sound_on(self, s):
        """Google「Ad 1 of 2」影片右下「聲音開著」的喇叭中心，沒有回 None（白色遮罩比對，見 SOUND_TH）"""
        m = ((cv2.cvtColor(s, cv2.COLOR_BGR2GRAY) > 200) * 255).astype(np.uint8)
        r = np.nan_to_num(cv2.matchTemplate(m, self.sound_tpl, cv2.TM_CCOEFF_NORMED), nan=-1)
        _, v, _, (x, y) = cv2.minMaxLoc(r)
        if v < SOUND_TH:
            return None
        return x + self.sound_tpl.shape[1] // 2, y + self.sound_tpl.shape[0] // 2

    @staticmethod
    def segment(s):
        """Google 多段廣告左上角的「Ad 1 of 2」→ "1/2"，沒有回 None"""
        y0, y1, x0, x1 = SEG_AREA
        for t, _ in _boxes(s[y0:y1, x0:x1]):
            m = re.fullmatch(r"ad(\d)of(\d)", t.replace(" ", "").lower())
            if m:
                return f"{m.group(1)}/{m.group(2)}"
        return None

    def sound_btn(self, s):
        """多段廣告的喇叭位置：比得到樣板就用樣板，不然用影片框右下角推算；影片框找不到回 None"""
        p = self.sound_on(s)
        if p:
            return p
        g = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        m = g[130:2500, :1420] > 25   # 最右一欄常有亮邊，不看
        cols, rows = np.nonzero(m.mean(0) > 0.5)[0], np.nonzero(m.mean(1) > 0.5)[0]
        if not len(cols) or not len(rows) or cols.max() - cols.min() < 600:
            return None
        right = int(cols.max())
        # 框外要真的有黑邊（影片佔滿寬度時沒有，那時「凸出的亮點」其實是影片內容，點了會開廣告連結）
        margin = g[130:2500, right + 10:right + 40]
        if right > 1380 or margin.shape[1] < 20 or float(margin.mean()) > 5:
            return None
        # 喇叭壓在影片框右邊線上（使用者說每次位置不一樣）：聲波弧線凸出框外約 5 像素，框外黑邊原本是 0，
        # 所以找框右邊外側 1~6 像素內亮起來的那段，最下面那段就是（實測凸出段高約 25 像素）
        strip = g[130:2500, right + 1:min(g.shape[1] - 2, right + 7)]
        if strip.shape[1] < 3:
            return None
        hit = np.nonzero(strip.max(1) > 40)[0]
        if not len(hit):
            return None
        groups = np.split(hit, np.nonzero(np.diff(hit) > 4)[0] + 1)
        groups = [grp for grp in groups if 8 <= grp[-1] - grp[0] <= 80]
        if not groups:
            return None
        grp = groups[-1]
        return right - SOUND_DX, 130 + int(grp[0] + grp[-1]) // 2

    @staticmethod
    def bar_full(s):
        y0, y1, x0, x1 = BAR_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        return float((g > 150).mean(1).max()) >= BAR_FULL

    def ad_buttons(self, s):
        """畫面上的 AD 按鈕中心 [(x, y, 分數)]，由上往下、由左往右"""
        y0, y1, x0, x1 = GRID_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        r = cv2.matchTemplate(g, self.icon, cv2.TM_CCOEFF_NORMED)
        r = np.nan_to_num(r, nan=-1)
        th, tw = self.icon.shape
        out = []
        while True:
            _, v, _, (x, y) = cv2.minMaxLoc(r)
            if v < AD_TH:
                break
            out.append((x0 + x + tw // 2, y0 + y + th // 2, float(v)))
            cv2.rectangle(r, (x - tw, y - th), (x + tw, y + th), -1, -1)
        keep = []
        for x, y, v in out:
            top = max(0, y - SKIP_ABOVE)
            w = _find(_boxes(s[top:y + 40, max(0, x - 200):min(BASE_W, x + 400)]), SKIP_WORDS)
            if w:
                continue
            keep.append((x, y, v))
        return sorted(keep, key=lambda p: (p[1] // 50, p[0]))

    # ---------- 走到交易所 ----------
    def to_exchange(self):
        for _ in range(8):
            s = self.cap()
            if self.is_exchange(s):
                return True
            c = self.continue_btn(s)
            if c:  # 上次的獎勵視窗還開著
                self.tap(*c)
                continue
            y0, y1, x0, x1 = SIDE_AREA
            side = _find(_boxes(s[y0:y1, x0:x1], y0, x0), ("交易所",))
            if side:  # 在雜貨店：點左側「交易所」
                self.log("[ad  ] 點擊「交易所」")
                self.tap(*_center(side[1]), 2.0)
                continue
            if self.nav.is_main(s):
                self.log("[ad  ] 點擊下方「雜貨店」分頁")
                self.tap(SHOP_TAB[0], s.shape[0] + SHOP_TAB[1], 2.5)
                continue
            # 其他頁面：按返回鍵回主畫面（只按返回鍵，不按叉叉、不點空白處）
            gray = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
            n = self.nav
            hit = n._match(gray, (("返回鍵", n.back_tpl, (-360, None, 0, 420), 0.85),
                                  ("返回鍵", n.back2_tpl, (-360, None, 0, 420), 0.85)))
            if not hit:
                return False
            self.log("[ad  ] 按返回鍵回主畫面")
            self.tap(*hit[1], 2.0)
        return False

    def open_tab(self, name):
        for _ in range(3):
            s = self.cap()
            y0, y1, x0, x1 = TAB_AREA
            # 「每日商店」是「每日幸運商店」的一部分字串之外的完整名稱：比完整字，免得點錯
            hits = [(t, b) for t, b in _boxes(s[y0:y1, x0:x1], y0, x0) if t.replace(" ", "") == name]
            if hits:
                self.tap(*_center(hits[0][1]), 1.5)
                return True
            time.sleep(1)
        return False

    # ---------- 看一支廣告 ----------
    def watch(self, x, y, tap=True):
        """點 (x, y) 的 AD 按鈕看完一支廣告、領完獎勵回到交易所。回傳 "ok" / "no_ad"（點了沒進廣告）/ "popup" / "stuck"。
        tap=False：廣告已經在播（測試接手用），不點"""
        if tap:
            self.tap(x, y, 1.0)
        t0 = time.time()
        in_ad = False
        while time.time() - t0 < AD_START:
            s = self.cap()
            if not self.is_exchange(s):
                in_ad = True
                break
            time.sleep(1)
        if not in_ad:
            return "no_ad"
        self.log("[ad  ] 廣告播放中，等待播完…")
        close_n = confirm_n = 0
        muted, seg_t = {}, {}   # 多段廣告：按過喇叭的段 → (上次按的時間, 按了幾次)、每段第一次看到的時間
        while time.time() - t0 < AD_MAX:
            s = self.cap()
            c = self.confirm_btn(s) if confirm_n < 3 else None
            if c:
                self.log("[ad  ] 確認觀看廣告")
                confirm_n += 1
                self.tap(*c, 2.0)
                t0 = time.time()
                continue
            c = self.continue_btn(s)
            if c:
                self.log("[ad  ] 領取獎勵")
                self.tap(*c, 1.5)
                for _ in range(5):
                    if self.at_exchange():
                        return "ok"
                    c = self.continue_btn(self.cap())
                    if c:
                        self.tap(*c, 1.5)
                    else:
                        time.sleep(1)
                return "popup"
            p = self.granted(s)
            if p:
                if close_n >= 3:
                    return "stuck"
                self.log(f"[ad  ] 廣告播完（{time.time() - t0:.0f} 秒），關閉廣告")
                close_n += 1
                self.tap(*p, 2.5)
                continue
            p = self.next_btn(s)
            if p:
                # 只在進度條滿了才按：影片播到一半「▶|」就會出現（實測約 28 秒，進度條還沒滿），太早按可能拿不到獎勵
                if self.bar_full(s):
                    self.log("[ad  ] 這段廣告播完，按「▶|」")
                    self.tap(*p, 2.5)
                    t0 = time.time()   # 可能還有下一支（Ad 2 of 2），重新計時
                    continue
            seg = self.segment(s)
            if seg:
                seg_t.setdefault(seg, time.time())
                p = None
                if seg not in muted:
                    p = self.sound_btn(s) if time.time() - seg_t[seg] >= SOUND_WAIT else None
                elif muted[seg][1] < 3 and time.time() - muted[seg][0] >= 4:
                    # 背景點擊偶爾沒吃到：按過 4 秒後「有聲音」的喇叭樣板還比得到就重按（靜音圖示比不到，不會切回有聲音）
                    p = self.sound_on(s)
                if p:
                    n = muted[seg][1] + 1 if seg in muted else 1
                    self.log(f"[ad  ] 關閉廣告聲音（第 {seg} 段；開著聲音這種廣告會停住）")
                    muted[seg] = (time.time(), n)
                    self.tap(*p, 1.0)
                    continue
            if self.is_exchange(s) and self.at_exchange():  # 回到交易所卻沒看到獎勵視窗（可能已經點掉了）
                return "ok"
            time.sleep(1)
        return "stuck"

    # ---------- 卡住時重開遊戲 ----------
    def close_game(self):
        """關掉遊戲視窗：先送 WM_CLOSE，CLOSE_WAIT 秒還在就結束那個程序（crosvm）。回傳有沒有關掉"""
        import ctypes
        import subprocess
        from ctypes import wintypes
        u = ctypes.windll.user32
        try:
            self.dev._hwnd()
        except Exception:
            return True   # 已經沒有遊戲視窗
        top = self.dev.top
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

    # ---------- 全部 ----------
    def run(self):
        import ocr
        if not ocr.has_accurate():  # 認畫面、找分頁、讀「Reward granted」都靠 RapidOCR
            self.log("[warn] 文字辨識（RapidOCR）無法使用，不能看廣告")
            return False
        if not self.to_exchange():
            self.log("[warn] 找不到交易所：請停在遊戲主畫面再按開始")
            return False
        failed = set()
        restarts = 0
        for tab in TABS:
            if not self.open_tab(tab):
                self.log(f"[warn] 找不到「{tab}」分頁")
                continue
            self.log(f"[ad  ] 「{tab}」")
            while self.done < MAX_ADS:
                if not self.at_exchange():  # 找按鈕前確定在交易所：廣告中下半截停著舊的商店畫面，按鈕也比得到
                    self.log("[warn] 沒有回到交易所，已停止。請到遊戲畫面確認")
                    return False
                s = self.cap()
                btns = [b for b in self.ad_buttons(s) if (tab, b[0] // 60, b[1] // 60) not in failed]
                if not btns:
                    break
                x, y, _ = btns[0]
                self.log(f"[ad  ] 觀看廣告（剩 {len(btns)} 個）")
                r = self.watch(x, y)
                if r == "ok":
                    self.done += 1
                    if not self.is_exchange(self.cap()):
                        self.to_exchange()
                    self.open_tab(tab)
                elif r == "no_ad":
                    self.log("[warn] 點了廣告按鈕但沒有開始播放（廣告可能還沒準備好），跳過這個")
                    failed.add((tab, x // 60, y // 60))
                elif r == "popup":
                    self.log("[warn] 領完獎勵後沒有回到交易所，已停止。請到遊戲畫面確認")
                    return False
                else:
                    # 卡住（沒有 ✕、沒有喇叭、送 Esc 也沒用）：2026-12-18 使用者要求重開遊戲再接著看；
                    # 重開 RESTART_MAX 次還卡住（或重開失敗）才照 2026-12-17 的做法停止並通知
                    if restarts < RESTART_MAX:
                        restarts += 1
                        if self.restart_game() and self.to_exchange() and self.open_tab(tab):
                            continue
                    self.log(f"[warn] 廣告超過 {AD_MAX} 秒沒有結束或關不掉，已停止。請到遊戲畫面確認")
                    if self.notify:
                        self.notify("看廣告已停止", f"廣告超過 {AD_MAX} 秒未結束，請到遊戲中確認。")
                    return False
        self.log(f"[ad  ] 完成：看了 {self.done} 支廣告" if self.done else "[ad  ] 沒有可以看的廣告")
        return True


def run(dev, log=print, notify=None):
    """notify(標題, 內容) = Windows 通知（auto_skill.notify）"""
    return AdRunner(dev, log, notify).run()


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
    else:
        run(dev)
