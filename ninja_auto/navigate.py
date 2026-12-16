"""走到要打的關卡：主畫面分頁 → 大廳 →「任務」→ 選關（下層/上層/極意、第幾關、最新一關）

座標都是寬 1440（BASE_W）的畫面，量自 Google Play 版實機（2026-12-09）：
  主畫面最下面五個分頁（雜貨店、忍者、大廳、貓莊園、抽獎），「大廳」分頁有大顆的「任務」按鈕；
  任務大廳上方是 下層/上層/極意任務 三個分頁，關門標題「第 N 關門 ▼」點 ▼ 開選關視窗：
  Episode ◀ ▶（一次 100 關，例如 101 - 200）、MIN − 第 N 關門 + MAX、拉桿（點哪就跳到那附近）、📍（最新一關）、確認。
"""
import re
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
TPL = ROOT / "templates"
BASE_W = 1440

TABS = ("lower", "upper", "extreme")
TAB_NAMES = {"lower": "下層任務", "upper": "上層任務", "extreme": "極意任務"}
NAV_LABEL_H = 200              # 主畫面分頁列：畫面最下面這麼高的範圍裡找「雜貨店」字樣
NAV_LOBBY = (720, -150)        # 「大廳」分頁（y 從畫面底部算）
NAV_TH = 0.6                   # 主畫面 ≥ 0.91，其他畫面 ≤ 0.2
TASK_AREA = (1850, 2250, 600, 1440)  # (y0, y1, x0, x1) 找「任務」按鈕的範圍
TASK_TH = 0.7                  # 「大廳」分頁 ≥ 0.92，其他畫面 ≤ 0.42
TAB_BOX = {"lower": (320, 440, 90, 460), "upper": (320, 440, 530, 910), "extreme": (320, 440, 975, 1350)}
TAB_TAP = {"lower": (275, 380), "upper": (718, 380), "extreme": (1162, 380)}
LOBBY_TITLE = (745, 840, 480, 900)   # 大廳「第 N 關門」（下層、上層一樣）
DROP = (894, 793)              # 關門標題旁的 ▼
SEL_PREV, SEL_NEXT = (254, 698), (1190, 698)   # Episode ◀ ▶
SEL_RANGE = (715, 790, 560, 880)     # 「101 - 200」
SEL_NUM = (1380, 1460, 570, 870)     # 「第 151 關門」
SEL_MINUS, SEL_PLUS = (506, 1416), (934, 1416)
SEL_SLIDER = (194, 1256, 1580)       # 拉桿左端 x、右端 x、y（點下去就跳到那附近）
SEL_PIN, SEL_OK, SEL_CLOSE = (248, 1812), (720, 1812), (1304, 592)
# 認不出來的畫面（通行證、禮包推銷、郵箱…）怎麼離開：有叉叉先按叉叉（視窗疊在頁面上，後面的返回鍵按不到），
# 再來是左下角的返回鍵。樣板是灰階，量自 Google Play 版實機（2026-12-09）：
# 叉叉在禮包視窗 1.00、「?」視窗 0.94，其他 159 張截圖 ≤ 0.77（ⓘ 圖示）；
# 返回鍵在通行證頁 0.99、大廳／「?」0.97（認得的畫面，不會用到），被「獲得獎勵」蓋住變暗 0.79、其他 ≤ 0.6
CLOSE_AREA = (0, 1400, 700, 1440)    # (y0, y1, x0, x1) 找叉叉的範圍：右上半邊（視窗大小不一，叉叉不一定在最角落）
BACK_AREA = (-360, None, 0, 420)     # 找返回鍵的範圍：左下角（y 從畫面底部算）
CLOSE_TH = BACK_TH = 0.85
# 紅色返回鍵（換日後跳的「簽到退還禮包」頁）對灰色樣板只有 0.57，另存 back_btn2.png：該頁 1.00、沒有返回鍵的 132 張截圖 ≤ 0.72（被「獲得獎勵」蓋暗的返回鍵），灰色返回鍵 0.87（一樣是返回鍵）。
# 都沒有再找左下角的「家」（🏠，回主畫面）：換日後遊戲自己開的活動簽到頁（Xmas Login）只有這顆（2026-12-11 使用者要求加進來，
# 簽到格子不點）。簽到頁 1.00、其他 183 張截圖 ≤ 0.60；找的範圍跟返回鍵一樣
HOME_TH = 0.85
# 叉叉、返回鍵、家都沒有時點空白處：一天跳一次的「刪除廣告禮包（30天）」推銷視窗只能點空白處關掉
# （2026-12-12 使用者要求，樣本 shots/noads_popup.png）。點上方正中間、資源列下面：主畫面上這裡是空的
# （左邊 Follow Now、右邊 SHINOBI PASS 橫幅之間），推銷視窗的內容和購買鈕都在畫面中間以下
BLANK_TAP = (720, 190)
# 「通知」視窗（凌晨 4 點換日跳「已改變日期。」，按確認後遊戲重新載入）：深藍框、標題「通知」、正中間一顆淡紫色「確認」。
# 沒有叉叉/返回鍵，以前卡在這裡發「找不到關卡」。灰階樣板量自 Google Play 版實機（2026-12-11）：
# 通知視窗 標題 ≥ 0.99、按鈕 ≥ 0.98；其他 250 張截圖 標題 ≤ 0.64、按鈕 ≤ 0.78。
# 按鈕要在正中間（x ≈ 720）才按：兩顆按鈕的確認視窗（購買…）確認鈕不在中間，不能亂按
NOTICE_TITLE_AREA = (500, 1500, 300, 1140)   # (y0, y1, x0, x1)
NOTICE_OK_AREA = (900, 2300, 0, 1440)
NOTICE_TH = 0.85
NOTICE_CENTER_TOL = 60
# 按確認後遊戲重新載入（黑畫面 → Nyan Nyan Shinobi 載入約 30 秒）→ 標題畫面下方「TAP TO START」（字會淡入淡出）。
# 灰階樣板：標題畫面 0.83~1.00（淡到最暗那張 0.44，等下一張），其他 76 張截圖 ≤ 0.34
TITLE_AREA = (1700, 2500, 100, 1340)
TITLE_TH = 0.7
# 飯糰（體力）不夠時按「進入關門」跳的「恢復飯糰」視窗（看廣告 ×5／藍貓石 ×15，右上叉叉）。灰階標題樣板量自
# Google Play 版實機（2026-12-16，751×1335）：這個視窗 ≥ 0.97，其他 245 張截圖 ≤ 0.41
STAMINA_AREA = (500, 1500, 300, 1140)
STAMINA_TH = 0.85


def _imread(p):
    return cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)


def scaled(screen):
    k = BASE_W / screen.shape[1]
    return screen if screen.shape[1] == BASE_W else cv2.resize(screen, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)


def _cream(img):
    """分頁名稱的米黃色字"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 0] >= 12) & (hsv[..., 0] <= 35) & (hsv[..., 1] >= 30) & (hsv[..., 1] <= 170) & (hsv[..., 2] >= 200)
    return (m * 255).astype(np.uint8)


def _white(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return (((hsv[..., 1] <= 40) & (hsv[..., 2] >= 230)) * 255).astype(np.uint8)


def _best(img, tpl):
    if tpl is None or img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
        return 0.0
    r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    return float(np.nan_to_num(r, nan=-1).max())


def _ocr_num(img):
    try:
        import ocr
        t = "".join(ocr.read_accurate(img)).replace(" ", "")
    except Exception:
        return None
    m = re.search(r"(\d+)", t)
    return int(m.group(1)) if m else None


class Navigator:
    def __init__(self):
        self.nav_tpl = _imread(TPL / "nav_label.png")
        self.task_tpl = _imread(TPL / "home_task.png")
        self.close_tpl = _imread(TPL / "close_btn.png")
        self.back_tpl = _imread(TPL / "back_btn.png")
        self.back2_tpl = _imread(TPL / "back_btn2.png")  # 紅色的返回鍵（簽到退還禮包頁），形狀一樣、灰階亮度不同
        self.home_tpl = _imread(TPL / "home_btn.png")
        self.notice_title_tpl = _imread(TPL / "notice_title.png")
        self.notice_ok_tpl = _imread(TPL / "notice_ok.png")
        self.title_tpl = _imread(TPL / "tap_to_start.png")
        self.stamina_tpl = _imread(TPL / "stamina_title.png")

    # ---------- 認畫面 ----------
    def nav_score(self, s):
        return _best(_cream(s[s.shape[0] - NAV_LABEL_H:]), self.nav_tpl)

    def is_main(self, s):
        """主畫面（最下面有 雜貨店…抽獎 分頁列）"""
        return self.nav_score(s) >= NAV_TH

    def task_score(self, s):
        y0, y1, x0, x1 = TASK_AREA
        return _best(_white(s[y0:y1, x0:x1]), self.task_tpl)

    def lobby_tab(self, s):
        """任務大廳現在選的是哪個分頁（金色外框最多的那個），認不出來回 None"""
        gold = {}
        for t, (y0, y1, x0, x1) in TAB_BOX.items():
            hsv = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
            gold[t] = float(((hsv[..., 0] >= 15) & (hsv[..., 0] <= 30) & (hsv[..., 1] >= 90) & (hsv[..., 2] >= 150)).mean())
        best = max(gold, key=gold.get)
        rest = max(v for k, v in gold.items() if k != best)
        return best if gold[best] >= 0.05 and gold[best] >= 3 * rest else None

    def lobby_stage(self, s):
        y0, y1, x0, x1 = LOBBY_TITLE
        return _ocr_num(s[y0:y1, x0:x1])

    def sel_stage(self, s):
        y0, y1, x0, x1 = SEL_NUM
        return _ocr_num(s[y0:y1, x0:x1])

    def sel_range(self, s):
        y0, y1, x0, x1 = SEL_RANGE
        try:
            import ocr
            t = "".join(ocr.read_accurate(s[y0:y1, x0:x1])).replace(" ", "")
        except Exception:
            return None
        m = re.search(r"(\d+)\D+(\d+)", t)
        return (int(m.group(1)), int(m.group(2))) if m else None

    def reset_screen(self, s):
        """換日（凌晨 4 點）的畫面和要點的位置：("通知", (x, y)) 「通知」視窗的確認／("標題", (x, y)) TAP TO START；
        都不是回 None。s = scaled 後的畫面"""
        gray = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        p = self._notice_ok(gray)
        if p:
            return "通知", p
        if self.title_tpl is not None:
            y0, y1, x0, x1 = TITLE_AREA
            img = gray[y0:y1, x0:x1]
            if img.shape[0] >= self.title_tpl.shape[0] and img.shape[1] >= self.title_tpl.shape[1]:
                r = cv2.matchTemplate(img, self.title_tpl, cv2.TM_CCOEFF_NORMED)
                _, v, _, (lx, ly) = cv2.minMaxLoc(np.nan_to_num(r, nan=-1))
                if v >= TITLE_TH:
                    return "標題", (x0 + lx + self.title_tpl.shape[1] // 2, y0 + ly + self.title_tpl.shape[0] // 2)
        return None

    def stamina_popup(self, s):
        """飯糰不夠的「恢復飯糰」視窗。s = scaled 後的畫面"""
        if self.stamina_tpl is None:
            return False
        y0, y1, x0, x1 = STAMINA_AREA
        gray = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        return _best(gray, self.stamina_tpl) >= STAMINA_TH

    def _notice_ok(self, gray):
        """「通知」視窗（只有正中間一顆確認）的確認鈕中心 (x, y)，不是就回 None"""
        if self.notice_title_tpl is None or self.notice_ok_tpl is None:
            return None
        y0, y1, x0, x1 = NOTICE_TITLE_AREA
        if _best(gray[y0:y1, x0:x1], self.notice_title_tpl) < NOTICE_TH:
            return None
        y0, y1, x0, x1 = NOTICE_OK_AREA
        img, tpl = gray[y0:y1, x0:x1], self.notice_ok_tpl
        if img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
            return None
        r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
        _, v, _, (lx, ly) = cv2.minMaxLoc(np.nan_to_num(r, nan=-1))
        x, y = x0 + lx + tpl.shape[1] // 2, y0 + ly + tpl.shape[0] // 2
        if v < NOTICE_TH or abs(x - BASE_W // 2) > NOTICE_CENTER_TOL:
            return None
        return x, y

    # ---------- 動作 ----------
    def pass_reset(self, dev, raw, hit=None):
        """raw = 原始截圖。換日的「通知」視窗按確認、標題畫面按 TAP TO START，回傳做了什麼（都不是回 None）。
        hit = 已經算好的 reset_screen 結果"""
        hit = hit or self.reset_screen(scaled(raw))
        if not hit:
            return None
        name, (x, y) = hit
        k = raw.shape[1] / BASE_W
        dev.tap(x * k, y * k)
        return "換日「通知」視窗 → 按確認（遊戲會重新載入）" if name == "通知" else "標題畫面 → TAP TO START"

    def to_lobby(self, dev, raw):
        """raw = 原始截圖。在主畫面：在「大廳」分頁就點「任務」，不然先點「大廳」分頁。回傳做了什麼（不在主畫面回 None）"""
        s = scaled(raw)
        if not self.is_main(s):
            return None
        k = raw.shape[1] / BASE_W
        if self.task_score(s) >= TASK_TH:
            dev.tap(910 * k, 2060 * k)
            return "點「任務」進入「任務」頁面"
        dev.tap(NAV_LOBBY[0] * k, (s.shape[0] + NAV_LOBBY[1]) * k)
        return "點下方「大廳」分頁"

    def exit_button(self, s):
        """認不出來的畫面上離開用的按鈕：("叉叉" / "返回鍵" / "家", 中心 (x, y), 分數)，都沒有回 None。s = scaled 後的畫面"""
        gray = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        for name, tpl, (y0, y1, x0, x1), th in (("叉叉", self.close_tpl, CLOSE_AREA, CLOSE_TH),
                                                ("返回鍵", self.back_tpl, BACK_AREA, BACK_TH),
                                                ("返回鍵", self.back2_tpl, BACK_AREA, BACK_TH),
                                                ("家", self.home_tpl, BACK_AREA, HOME_TH)):
            if tpl is None:
                continue
            y0 = y0 if y0 >= 0 else gray.shape[0] + y0
            img = gray[y0:y1, x0:x1]
            if img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
                continue
            r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
            _, v, _, (lx, ly) = cv2.minMaxLoc(np.nan_to_num(r, nan=-1))
            if v >= th:
                return name, (x0 + lx + tpl.shape[1] // 2, y0 + ly + tpl.shape[0] // 2), float(v)
        return None

    def leave(self, dev, raw, blank=False):
        """raw = 原始截圖。有叉叉按叉叉、有返回鍵按返回鍵、有家按家，都沒有且 blank 就點空白處 BLANK_TAP。
        回傳 (是不是點空白處, 做了什麼)；什麼都沒點回 None"""
        s = scaled(raw)
        k = raw.shape[1] / BASE_W
        hit = self.exit_button(s)
        if not hit:
            if not blank:
                return None
            dev.tap(BLANK_TAP[0] * k, BLANK_TAP[1] * k)
            return True, "點空白處關閉"
        name, (x, y), v = hit
        dev.tap(x * k, y * k)
        return False, f"按{name}（{v:.2f}）"

    def goto(self, dev, tab=None, stage=None, log=print):
        """在任務大廳切到 tab 分頁的第 stage 關；stage = "latest" 是最新一關（📍）。
        回傳切好後大廳的關卡號碼，失敗回 None（會先關掉選關視窗）"""
        def cap():
            raw = dev.screencap()
            return scaled(raw), raw.shape[1] / BASE_W

        def tap(p, wait=0.6):
            dev.tap(p[0] * k, p[1] * k)
            time.sleep(wait)

        s, k = cap()
        if tab and self.lobby_tab(s) != tab:
            log(f"[nav ] 切到「{TAB_NAMES[tab]}」")
            for _ in range(2):
                tap(TAB_TAP[tab], 1.5)
                s, k = cap()
                if self.lobby_tab(s) == tab:
                    break
            else:
                log(f"[nav ] 切不到「{TAB_NAMES[tab]}」")
                return None
        cur = self.lobby_stage(s)
        if isinstance(stage, int) and cur == stage:
            return cur
        tap(DROP, 1.2)
        s, k = cap()
        n = self.sel_stage(s)
        if n is None:  # 選關視窗還沒開好：再等一下
            time.sleep(0.8)
            s, k = cap()
            n = self.sel_stage(s)
        if n is None:
            log("[nav ] 打不開選關視窗（讀不到「第 N 關門」）")
            return None

        def fail(msg):
            log(f"[nav ] {msg}")
            tap(SEL_CLOSE, 1.0)
            return None

        if stage == "latest":
            tap(SEL_PIN, 0.8)
        else:
            # 1. 換 Episode（一次 100 關）
            for _ in range(30):
                s, k = cap()
                n = self.sel_stage(s)
                if n is None:
                    return fail("讀不到選關視窗的關卡號碼")
                d = (stage - 1) // 100 - (n - 1) // 100
                if d == 0:
                    break
                tap(SEL_NEXT if d > 0 else SEL_PREV, 0.7)
                s2, k = cap()
                if self.sel_stage(s2) == n:  # 按了沒變：已經到頭（還沒打到那關）
                    return fail(f"第 {stage} 關還沒開放（選關最多到第 {n} 關）")
            # 2. 拉桿點到大概的位置
            rg = self.sel_range(s) or ((stage - 1) // 100 * 100 + 1, (stage - 1) // 100 * 100 + 100)
            lo, hi = rg
            if not lo <= stage <= hi:
                return fail(f"第 {stage} 關還沒開放（這一段只到第 {hi} 關）")
            if hi > lo:
                x0, x1, y = SEL_SLIDER
                tap((x0 + (x1 - x0) * (stage - lo) / (hi - lo), y), 0.6)
            # 3. ＋－微調
            for _ in range(12):
                s, k = cap()
                n = self.sel_stage(s)
                if n == stage:
                    break
                if n is None:
                    time.sleep(0.4)
                    continue
                tap(SEL_PLUS if n < stage else SEL_MINUS, 0.4)
            else:
                return fail(f"選關停在第 {n} 關，調不到第 {stage} 關")
        tap(SEL_OK, 1.5)
        for _ in range(3):
            s, k = cap()
            got = self.lobby_stage(s)
            if got is not None:
                break
            time.sleep(0.8)
        if isinstance(stage, int) and got != stage:
            log(f"[nav ] 選完大廳是第 {got} 關，不是第 {stage} 關")
            return None
        return got
