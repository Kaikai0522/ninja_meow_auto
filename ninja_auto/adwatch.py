"""看完一支廣告：從按下遊戲裡的 AD 按鈕，到廣告關掉、領完獎勵回到原本的畫面。ads.py 每個地點都用這個。

2026-12-25 使用者要求用第一性原理重寫關廣告。以前是「畫面上像關閉鈕的就按」，不知道廣告的狀況、也不看按了有沒有用，
記住的樣板比錯地方就一直亂按。現在的做法：
- 廣告的狀況看 Android 的紀錄檔（adlog.py）：哪一家、關掉了沒、剛才那一下有沒有按到按鈕。讀不到紀錄檔才只看畫面。
- 能按的只有廣告 SDK 畫在左上、右上角的控制鈕（adbtn.py 認形狀）和使用者按過有用的（adlearn.py），
  而且要在同一個位置停 STEADY 秒以上：影片一直在動，控制鈕不會動。
- 每按一下都看有沒有用（廣告關了／按鈕音效／那顆按鈕不見了），沒用就換下一顆，同一顆最多 CLOSE_TRY 次。
  廣告一關掉就不再按任何地方。
- 不順的廣告（按了沒用、使用者自己按、太久、卡住）把經過存成一張圖，見 Record。
每種廣告的樣子和數據見 docs/dev/ads.md。
"""
import json
import re
import time
from collections import deque, namedtuple
from pathlib import Path

import cv2
import numpy as np

import adbtn
from adbtn import BASE_W
from adlearn import ClickWatcher, Learned, visible
from adlog import AdLog

ROOT = Path(__file__).resolve().parent

# ---------- 時間（秒） ----------
AD_START = 15           # 按了 AD 按鈕後這麼久還沒進廣告 = 沒反應（廣告沒載入）
AD_MAX = 150            # 進廣告（或上次有進展）後這麼久還沒關掉，就請使用者按關閉鈕
HELP_WAIT = 60          # 請使用者按之後等多久，還沒關掉就算卡住（重開遊戲）。2026-12-18 擁有者選的
GENERIC_AFTER = 30      # 進廣告多久後才按沒有其他證據的控制鈕（太早按可能拿不到獎勵）
SEG_AFTER = 20          # 按「▶|」換到下一段之後，再等這麼久（一段約 17 秒）
NEXT_AFTER = 45         # ▶| 平常等進度條滿才按；讀不到進度條時，一段播這麼久也按
STEADY = 0.8            # 控制鈕要在同一個位置停這麼久
VERIFY = 2.5            # 按了之後看多久有沒有用（紀錄檔約慢 0.4 秒，關掉的事件約在按下後 1.2 秒讀到）
VANISH = 8              # 按了之後這麼久以內那顆按鈕不見了，算那下有用；更久才不見的是廣告自己換畫面
JUDGE = 2.0             # 使用者自己按了之後，等多久看有沒有用（這段時間此工具不按，不然不知道是誰關的）
JUDGE_BLIND = 6         # 沒有紀錄檔時只能看「按完這麼久以內廣告有沒有結束」
PACE = 1.0              # 一圈多久
PACE_NEW = 0.3          # 有控制鈕剛出現、還在等它停滿 STEADY 秒時，一圈多久
LOOK = 0.2              # 等廣告開始、關掉後等獎勵視窗時，隔多久看一次畫面
RETAP = 1.5             # 遊戲的「觀看廣告」「點擊螢幕繼續」按了之後，過這麼久還在才再按（太快會按到後面的畫面、廣告）
LOOK_EVERY = 15         # 有紀錄檔時，還是每隔這麼久看一次畫面有沒有回到遊戲（紀錄檔漏掉關閉事件的保險）
LOOK_AGAIN = 5          # 看到回到遊戲、紀錄檔卻說廣告還開著：過這麼久再看一次還是才信（廣告中偶爾夾一張舊的遊戲畫面）
GONE_WAIT = 3           # 廣告的頁面關掉這麼久還沒看到關閉事件，也當作關了
GONE_BACK = 10          # 這樣判斷的，過這麼久沒回到遊戲就當作廣告還在（重開了自己的頁面）
POPUP_WAIT = 6          # 廣告關掉後，獎勵視窗可能過這麼久才出現（2026-12-25 實測最久 5 秒）；之前看到原本的畫面還不算結束
READ_AFTER = 3          # 廣告關掉這麼久還沒看到獎勵視窗，才在原本的畫面上也讀字找「點擊螢幕繼續」（讀字一次約 0.6 秒）
REWARD_WAIT = 15        # 按掉獎勵視窗後最多等多久回到原本的畫面
BACK_WAIT = 60          # 廣告關掉後最多等多久回到遊戲畫面
SETTLE_TRY = 4          # 「觀看廣告」確認鈕最多等幾次停住，還是不行就照按（按鈕有動畫、裁小了讀不到字）
BLIND_AWAY = 4          # 沒有紀錄檔時，連續幾張離開原本的畫面才當作進廣告了
RESUME_DELAY = 20       # 跳「關閉影片會失去獎勵」、按了繼續觀看：這段時間不再按
RESUME_LOOK = 10        # 按了控制鈕之後多久內找這個視窗
SHORT_AD = 10           # 離開原本的畫面不到這麼久就回來、紀錄檔也沒有廣告：不是廣告
# ---------- 次數 ----------
GRANTED_TRY = 3         # 寫著「Reward granted」的那顆 ✕ 最多按幾次
CLOSE_TRY = 2           # 其他的每顆最多按幾次
MAX_PRESS = 15          # 一支廣告最多按幾下，避免一直按到同一種沒用的東西
SAME_BTN = 40           # 兩個位置差這麼近當作同一顆（像素，寬 1440）
# ---------- 認畫面 ----------
BTN_PAD = 80            # 留按之前的畫面時，比 adbtn.TOP 多留這麼多（adlearn 的樣板 80×80）
SCALE = 1.693           # 1 dp 是幾像素（寬 1440）：讀不到螢幕密度時用的，量自擁有者的電腦（808×1440、152 dpi）
# 比這小的 ✕ 算小的（dp）：Google 角落那顆 11～12.4、Pangle 的關閉鈕 9；Google 左上白底黑色的關閉鈕約 15，其他 Google、Unity、Meta 的 ≥ 17。
# 取 12.4 和 15 中間：以前是 16，黑色那顆被當成小的、要等到 80 秒才按（2026-12-29，一天 3 支都是使用者自己按掉）
SMALL_DP = 13.5
SMALL_DP_BLIND = 16     # 讀不到螢幕密度、dp 是用 SCALE 估的：放寬一點，免得密度較高的電腦按到 Google 那顆小 ×（寧可等到 80 秒）
CORNER_DP = 32          # Google 角落那顆小 × 的中心離兩邊都在這以內（實測 24）
SMALL_WAIT = 80         # Google 廣告裡其他小的 ✕ 過這麼久才按：Google 的廣告 22～76 秒就會出現大的關閉鈕
AD_TOP = 300            # 上方這段讀字：「Reward granted」、倒數、「Ad 1 of 2」
GRANTED = ("reward granted", "已獲得獎勵", "獎勵已發放", "已获得奖励")
GRANTED_NEAR = 130      # 「Reward granted」同一列、左右這麼近的 ✕ 就是它的關閉鈕
CLOSE_DX = 62           # 圖形認不到時照文字框算：✕ 離文字框這麼遠
# 「還在倒數」：上方讀到這些就先不按（Reward in 5 seconds、5 秒後可略過、角落的倒數數字）。
# 要真的在變才算：廣告內容也會寫「獎勵 100 抽」，一直不變的不是倒數
COUNTDOWN = re.compile(r"\d+(s|秒|sec)|rewardin|skipin|獎勵.*\d|\d.*秒")
COUNT_HOLD = 4          # 同樣的字停這麼久沒變就不算倒數
RESUME = ("resumevideo", "resume", "繼續觀看", "繼續播放", "恢復播放", "继续观看", "继续播放")
CONTINUE = ("點擊螢幕繼續", "點擊畫面繼續")
# 「點擊螢幕繼續」的圖形（templates/continue.png，四周多留 CONT_PAD 像素算背景）：視窗 270～1300 寬都 ≥ 0.93，其他 414 張畫面 ≤ 0.79
CONT_AREA, CONT_PAD, CONT_TH = (1500, 2500, 400, 1050), 40, 0.87
# Meta 廣告下方的進度條：滿的時候某一列 ≥ 0.85 是亮灰。▶| 可能在滿之前就出現，太早按可能拿不到獎勵；
# 播完不按會從頭重播（進度條又歸零），所以滿過一次就算（2026-12-25 實測）
BAR_AREA, BAR_FULL = (2200, 2520, 40, 1400), 0.85
# Google 多段廣告（左上「Ad 1 of 2」）：聲音開著時影片在背景會停住、不會出現 ✕，每一段各按一次影片右下的喇叭
# （2026-12-18 實測；按兩次會切回有聲音）。喇叭在影片框右下角往內 SOUND_DX，白底影片比不到樣板，用影片框算位置
SEG_AREA = (0, 130, 0, 600)
SOUND_TH = 0.8          # 白色遮罩樣板 ad_sound.png：這種喇叭 1.0，其他廣告有圓底的喇叭 ≤ 0.61
SOUND_DX = 21
SOUND_WAIT = 2          # 新的一段出現幾秒後才按（換段動畫中）

NAMES = {"x": "關閉鈕 ✕", "next": "▶|", "skip": "略過鈕 ▶▶|", "ff": "略過鈕 »", "one": "下一頁 ›", "learned": "記住的關閉鈕", "granted": "獎勵旁的 ✕"}
KIND_ORDER = ("x", "skip", "ff", "one", "next")
KINDS = {"x": "x", "next": "next", "skip": "skip", "ff": "ff", "one": "one", "page": "x"}   # Cand.kind → 畫面上是哪種圖形（adbtn）
HISTORY = ROOT / "logs" / "ad_history"
HISTORY_KEEP = 20       # 最多留幾張圖

# kind = adbtn 的種類／"page"（廣告開的網頁的 ✕）／"granted"（獎勵旁的 ✕）／"learned"；most = 最多按幾次；done = 已經寫「Reward granted」
Cand = namedtuple("Cand", "kind x y most score done", defaults=(1.0, False))


# ---------- 讀字 ----------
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


def same_btn(a, b):
    """兩個位置是不是同一顆按鈕"""
    return abs(a[0] - b[0]) <= SAME_BTN and abs(a[1] - b[1]) <= SAME_BTN


_CONT = []   # 「點擊螢幕繼續」樣板（_cont_feat 算好的）


def _cont_feat(bgr_or_gray):
    """只留亮的細筆畫：先糊掉視窗大小造成的銳利度差別，再扣掉背景（字後面疊著半透明的遊戲畫面，每次不一樣）"""
    g = bgr_or_gray if bgr_or_gray.ndim == 2 else cv2.cvtColor(bgr_or_gray, cv2.COLOR_BGR2GRAY)
    return cv2.morphologyEx(cv2.GaussianBlur(g, (0, 0), 3), cv2.MORPH_TOPHAT, np.ones((35, 35), np.uint8))


def continue_btn(s, read=True):
    """獎勵視窗的「點擊螢幕繼續」位置，沒有回 None。read=False：只比圖形、不讀字（讀字慢，認得出是遊戲原本的畫面時用）。先比圖形：視窗小的時候 OCR 會讀錯字
    （2026-12-26：604 寬讀成「點擊萤幕繼」，領獎勵卡住、重開 2 次後停止），比不到才讀字"""
    if not _CONT:
        t = cv2.imdecode(np.fromfile(str(ROOT / "templates" / "continue.png"), np.uint8), cv2.IMREAD_GRAYSCALE)
        _CONT.append(_cont_feat(t)[CONT_PAD:-CONT_PAD, CONT_PAD:-CONT_PAD])
    tpl, (y0, y1, x0, x1) = _CONT[0], CONT_AREA
    img = s[y0:y1, x0:x1]
    if img.shape[0] >= tpl.shape[0] and img.shape[1] >= tpl.shape[1]:
        _, v, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(_cont_feat(img), tpl, cv2.TM_CCOEFF_NORMED))
        if v >= CONT_TH:
            return x0 + x + tpl.shape[1] // 2, y0 + y + tpl.shape[0] // 2
    h = _find(_boxes(s[1500:2500], 1500), CONTINUE) if read else None
    return _center(h[1]) if h else None


def confirm_btn(s):
    """有些 AD 按鈕（每日商店的「重置」）先跳「觀看廣告」確認視窗：標題和按鈕都叫「觀看廣告」，只回橘色按鈕那個的中心。
    下面常疊「刪除廣告」推銷（300 紅貓石，也是橘色按鈕），所以一定要文字完全等於「觀看廣告」。
    上方的標題也要看得到（按鈕上面約 900 像素）：有種廣告只蓋住畫面上面一段，下面停著確認視窗的舊畫面，
    只看按鈕會在廣告播放中一直按「確認」（2026-12-19 實測按了 3 次，點在廣告上）"""
    hits = [b for t, b in _boxes(s) if t.replace(" ", "") == "觀看廣告"]
    for b in hits:
        x0, y0, x1, y1 = b
        hsv = cv2.cvtColor(s[y0:y1, max(0, x0 - 40):x0 + 1], cv2.COLOR_BGR2HSV).reshape(-1, 3).mean(0)
        if not (8 <= hsv[0] <= 30 and hsv[1] >= 150 and hsv[2] >= 200):   # 實測 19/210/255；標題是深藍底 115/163/88
            continue
        cx = (x0 + x1) // 2
        if any(600 <= y0 - t[1] <= 1200 and abs((t[0] + t[2]) // 2 - cx) <= 200 for t in hits if t is not b):
            return _center(b)
    return None


def resume_btn(s):
    """按了關閉鈕卻跳「關閉影片會失去獎勵」：回傳「繼續觀看」的位置，沒有回 None"""
    for t, b in _boxes(s):
        tt = t.replace(" ", "").lower()
        if any(tt.startswith(w) for w in RESUME):   # 「RESUME VIDEO ▶」「繼續播放影片」
            return _center(b)
    return None


def segment(top):
    """Google 多段廣告左上角的「Ad 1 of 2」→ "1/2"，沒有回 None"""
    _, y1, _, x1 = SEG_AREA
    for t, b in top:
        m = re.fullmatch(r"ad(\d)of(\d)", t.replace(" ", "").lower())
        if m and b[3] <= y1 and b[2] <= x1:
            return f"{m[1]}/{m[2]}"
    return None


def bar_full(s):
    y0, y1, x0, x1 = BAR_AREA
    g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return float((g > 150).mean(1).max()) >= BAR_FULL


class Sound:
    """Google 多段廣告影片右下的喇叭"""

    def __init__(self):
        p = ROOT / "templates" / "ad_sound.png"
        self.tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)

    def on(self, s):
        """「聲音開著」的喇叭中心，沒有回 None（白色遮罩比對，見 SOUND_TH）"""
        m = ((cv2.cvtColor(s, cv2.COLOR_BGR2GRAY) > 200) * 255).astype(np.uint8)
        r = np.nan_to_num(cv2.matchTemplate(m, self.tpl, cv2.TM_CCOEFF_NORMED), nan=-1)
        _, v, _, (x, y) = cv2.minMaxLoc(r)
        return (x + self.tpl.shape[1] // 2, y + self.tpl.shape[0] // 2) if v >= SOUND_TH else None

    def find(self, s):
        """喇叭位置：比得到樣板就用樣板，不然用影片框右下角推算；影片框找不到回 None"""
        p = self.on(s)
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


class Record:
    """一支廣告的經過。每支在 logs/ad_history.jsonl 留一行（廣告商、幾秒、按了哪裡、有沒有用、紀錄檔的事件）；
    不順的再把畫面排成一張圖存到 logs/ad_history/，紅圈 = 此工具按的、黃圈 = 使用者按的"""
    EVERY, MOST, W = 8, 40, 240

    def __init__(self, t0):
        self.t0, self.last, self.shots, self.rows = t0, -1e9, [], []

    def shot(self, s, t, spot=None, user=False):
        """spot = 在這張上按的位置（一定留）；沒有的話每 EVERY 秒留一張"""
        if s is None or (spot is None and t - self.last < self.EVERY) or len(self.shots) >= self.MOST:
            return
        if spot is None:
            self.last = t
        k = self.W / s.shape[1]
        a = cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        if spot:
            cv2.circle(a, (round(spot[0] * k), round(spot[1] * k)), 10, (0, 220, 255) if user else (0, 0, 255), 2)
        a = cv2.copyMakeBorder(a, 14, 2, 0, 3, cv2.BORDER_CONSTANT, value=(50, 50, 50))
        cv2.putText(a, f"{t - self.t0:.0f}s" + (" user" if user else " tap" if spot else ""), (3, 11), 0, 0.38,
                    (255, 255, 255), 1, cv2.LINE_AA)
        self.shots.append(a)

    def row(self, t, *what):
        self.rows.append([round(t - self.t0, 1), *what])

    def save(self, net, result, secs, events, odd):
        try:
            HISTORY.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(self.t0))
            d = {"t": stamp, "net": net, "result": result, "secs": round(secs), "rows": self.rows,
                 "log": [[round(e.t - self.t0, 1), e.kind, *([e.info] if e.info else [])] for e in events][-60:]}
            p = HISTORY.with_suffix(".jsonl")
            old = p.read_text(encoding="utf-8").splitlines()[-499:] if p.exists() else []
            p.write_text("\n".join([*old, json.dumps(d, ensure_ascii=False)]) + "\n", encoding="utf-8")
            if not odd or not self.shots:
                return
            h = max(a.shape[0] for a in self.shots)
            cells = [np.pad(a, ((0, h - a.shape[0]), (0, 0), (0, 0))) for a in self.shots]
            cols = min(8, len(cells))
            while len(cells) % cols:
                cells.append(np.zeros_like(cells[0]))
            img = np.vstack([np.hstack(cells[i:i + cols]) for i in range(0, len(cells), cols)])
            name = re.sub(r"[^\w-]+", "", (net or "unknown").replace(" ", "-"))
            cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tofile(str(HISTORY / f"{stamp}_{name}_{result}.jpg"))
            for q in sorted(HISTORY.glob("*.jpg"))[:-HISTORY_KEEP]:
                q.unlink(missing_ok=True)
        except Exception as e:   # 只是留證據，存不了不影響看廣告
            print(f"[warn] 存廣告紀錄失敗：{e}")


class Spot:
    """按過的一個位置：kind = 那時是哪種按鈕、n = 按了幾次、unseen = 連續幾圈沒看到那顆按鈕、hit = 確定按到了"""

    def __init__(self, c):
        self.kind, self.x, self.y, self.n, self.unseen, self.hit = c.kind, c.x, c.y, 0, 0, False
        self.t_unseen = 0.0
        self.frame = None       # 按下去時的畫面（「learned」沒有固定形狀，靠它看按鈕還在不在）


class Click:
    """使用者按的一下：frame = 按下那一刻的畫面（可能是 None）、got = 結果（見 AdWatch._got，還不知道是 None）、
    steady = 按之前那個圖案就一直停在那裡、unseen = 按了之後連續幾張畫面看不到它"""

    def __init__(self, t, x, y, frame):
        self.t, self.x, self.y, self.frame, self.got = t, x, y, frame, None
        self.steady, self.unseen = False, 0


class AdWatch:
    """看一支廣告（每支建一個）。runner = ads.AdRunner：截圖 cap、點擊 tap、判斷回到原本的畫面 home／at_home"""

    def __init__(self, runner, log=None, learned=None, clicks=None, clock=time.time, sleep=time.sleep):
        self.r, self.now, self.sleep = runner, clock, sleep
        self.al = log or AdLog(clock=clock)
        self.learned = learned if learned is not None else Learned()
        self.watcher = clicks           # 使用者點擊的來源；None = 開始播時建 ClickWatcher
        self.sound = None
        self.pages, self.t_gone = [], None   # 現在開著的廣告頁面（紀錄檔）、最後一個關掉的時間
        self.left = False               # 離開過原本的畫面
        self.tracks = []                # 看到的控制鈕 [種類, x, y, 第一次看到, 最後看到]
        self.tries = []                 # 按過的位置（Spot）
        self.presses, self.wasted = [], 0    # 此工具按的時間、沒用的次數
        self.users = []                 # 使用者按的（Click）
        self.past = deque(maxlen=4)     # 最近幾張畫面的上方 [(截完的時間, 圖)]，看使用者按的東西之前是不是一直在
        self.t_end = None               # 廣告關掉的時間
        self.counts = {}                # 上方像倒數的字 → 第一次看到這個字的時間
        self.hold = self.t_press = 0.0
        self.no_grant = 0               # 連續幾圈沒看到「Reward granted」
        self.t_grant = 0.0              # 從什麼時候開始沒看到
        self.hits = set()               # 上一圈比得到的樣板（adlearn）
        self.last = None                # 最後按的那一個 Spot
        self.bar = False                # 這一段的進度條滿過
        self.help_t = None              # 請使用者按的時間
        self.asked = False              # 通知過了（一支只通知一次）
        self.muted, self.seg_t = {}, {}      # 多段廣告：按過喇叭的段 → (上次按的時間, 次數)、每段第一次看到的時間
        self.looked, self.homes = 0.0, 0     # 上次看畫面有沒有回到遊戲的時間、連續幾次看到回到了

    # ---------- 狀況 ----------
    @property
    def sure(self):
        """紀錄檔可以用、而且看得到這支廣告 → 廣告關了沒由它決定"""
        return self.al.ok and self.al.last("shown", "open") is not None

    @property
    def net(self):
        e = self.al.last("shown")
        return e.info if e else None

    def _poll(self):
        for e in self.al.poll():
            if e.kind == "open":
                self.pages.append(e.info)
            elif e.kind == "gone" and e.info in self.pages:
                self.pages.remove(e.info)
                self.t_gone = self.now()

    def _closed(self):
        if not self.sure:
            return False
        if self.al.last("hidden", "failed"):
            return True
        return not self.pages and self.t_gone is not None and self.now() - self.t_gone >= GONE_WAIT

    def _cap(self):
        """截圖。整張全黑超過 10 秒（影片截不到、角落也還沒有按鈕）會丟錯：紀錄檔看得到廣告還開著就回 None 繼續等，不要停掉"""
        try:
            return self.r.cap()
        except RuntimeError as e:
            self._poll()
            if "全黑" in str(e) and self.sure:    # 訊息在 auto_skill.Window.screencap；視窗被關掉、最小化照樣丟出去
                return None
            raise

    def _dp(self, size):
        return size / (self.al.scale or SCALE)

    # ---------- 整支 ----------
    def run(self, x, y, tap=True):
        """按 (x, y) 的 AD 按鈕看完一支廣告。回傳 "ok"／"no_ad"（按了沒進廣告）／"popup"（領完獎勵沒回到原本的畫面）／"stuck"。
        tap=False：廣告已經在播（測試接手用），不按"""
        self.al.start(0 if tap else 600)
        if tap:
            self.r.tap(x, y, 0.3)
        else:
            self.pages = [e.info for e in self.al.events if e.kind == "open"]
        if not self._start():
            return "no_ad"
        shown = self.al.last("shown", "open") if self.sure else None
        self.t0 = self.t_seg = self.t_prog = min(shown.t, self.now()) if shown else self.now()
        self.free = self.t0 + GENERIC_AFTER   # 這時候以後才按沒有其他證據的控制鈕
        self.looked = self.now()              # 廣告剛出現時畫面可能還是遊戲的
        self.rec = Record(self.t0)
        self.al.read_scale()
        self.r.log("[ad  ] 廣告播放中，等待播完…")
        own = self.watcher is None
        if own:
            self.watcher = ClickWatcher(self.r.dev)
        result = "error"
        try:
            result = self._loop()
        finally:
            if own:
                self.watcher.stop()
            self._end(result)
        return result

    def _end(self, result):
        """記下這支的經過"""
        secs = (self.t_end or self.now()) - self.t0
        try:
            self._users(end=True)
        except OSError as e:     # 樣板存不進去
            self.r.log(f"[warn] 記住關閉鈕失敗：{e}")
        # 沒有紀錄檔時，關掉廣告的那一下也看不出有用
        wasted = self.wasted - (not self.sure and result == "ok" and self.last is not None and not self.last.hit)
        odd = result != "ok" or wasted > 0 or bool(self.users) or secs >= AD_MAX
        self.rec.save(self.net, result, secs, self.al.events, odd)

    def _start(self):
        """等廣告開始播，中間有「觀看廣告」確認視窗就按。回傳有沒有開始"""
        t0, confirms, away, t_tap, moving = self.now(), 0, 0, 0.0, 0
        while self.now() - t0 < AD_START:
            self._poll()
            if self.al.last("failed"):
                return False
            if self.sure:
                self.left = True
                return True
            s = self._cap()
            if s is None:
                continue
            c = confirm_btn(s) if confirms < 3 and self.now() - t_tap >= RETAP else None
            if c and moving < SETTLE_TRY and not self._settled(c):   # 視窗還在動：停住再按
                moving += 1
                self.sleep(LOOK)
                continue
            if c:
                # 有確認視窗的（抽獎「特裝忍者抽卡」2026-12-18）：視窗沒蓋到標題，home 還成立
                self.r.log("[ad  ] 確認觀看廣告")
                confirms, moving = confirms + 1, 0
                self.r.tap(*c, 0.3)
                t0 = t_tap = self.now()
                away = 0
                continue
            if self.r.home(s):
                away = 0
            else:
                self.left = True
                away += self.now() - t_tap >= RETAP   # 剛按確認：視窗還在、還沒再看一次之前不算
                # 只能看畫面：連續幾張（約 1 秒）都離開原本的畫面才當作進廣告了。只看一張的話，確認視窗正在淡入、還讀不到按鈕時
                # 就會當成廣告，之後沒有人按確認
                if not self.al.ok and away >= BLIND_AWAY:
                    return True
            self.sleep(LOOK)
        return self.left

    def _settled(self, c):
        """再截一張，「觀看廣告」按鈕還在同一個位置（只讀那一小塊，很快）"""
        s = self._cap()
        if s is None:
            return False
        x0, y0 = max(0, c[0] - 300), max(0, c[1] - 80)
        hit = _find(_boxes(s[y0:c[1] + 80, x0:c[0] + 300], y0, x0), ("觀看廣告",))
        return hit is not None and all(abs(a - b) <= 8 for a, b in zip(_center(hit[1]), c))

    def _marks(self, s):
        """畫面角落的控制鈕。單一個「›」只有 Mintegral 的廣告才找（形狀太簡單，別家的廣告內容會比到）"""
        return adbtn.find(s, one="mintegral" in (self.net or "").lower())

    def _loop(self):
        while True:
            t = self.now()
            self._poll()
            if self._closed():
                hidden = self.al.last("hidden")
                self.t_end = hidden.t if hidden else self.t_gone
                r = self._back()
                if r:
                    return r
                self.t_gone = self.t_end = None
            s = self._cap()
            self.rec.shot(s, t)
            self._watch(s, t)
            self._users()
            pending = any(t - u.t < JUDGE for u in self.users)   # 使用者剛按過，還不知道有沒有用
            if s is not None and (not self.sure or t - self.looked >= LOOK_EVERY):
                self.looked = t
                r = self._look(s)
                if r:
                    return r
            if self.help_t is not None and t - self.help_t >= HELP_WAIT and not pending and all(u.got for u in self.users):
                return "stuck"
            if self.help_t is None and (t - self.t_prog >= AD_MAX or t - self.t0 >= 3 * AD_MAX):
                self._help(f"[warn] 廣告超過 {AD_MAX} 秒沒有結束：請在 {HELP_WAIT} 秒內按下廣告的關閉鈕")
            if s is None:
                continue
            marks = self._marks(s)
            self._track(s, marks, t)
            top = _boxes(s[:AD_TOP])
            if self.tracks and any(m.kind == "next" for m in marks) and bar_full(s):
                self.bar = True
            if pending:
                self.sleep(0.3)
                continue
            if self._resume(s) or self._mute(s, top):
                continue
            c = self._choose(s, marks, top)
            if c and (len(self.presses) < MAX_PRESS or c.kind == "granted"):   # 獎勵旁的 ✕ 另外有次數上限，一定要按
                self._press(c, s)
                continue
            pace = PACE_NEW if any(k[4] - k[3] < STEADY and k[4] == t for k in self.tracks) else PACE
            self.sleep(max(0.1, pace - (self.now() - t)))

    def _look(self, s):
        """只看畫面：是不是已經回到遊戲。回傳結果，還在廣告回 None"""
        t, c = self.now(), continue_btn(s)
        if not c and not self.r.home(s):
            self.left, self.homes = True, 0
            return None
        self.homes += 1
        if self.sure and self.homes < 2:
            self.looked += LOOK_AGAIN - LOOK_EVERY
            return None
        self.t_end = t
        if c:
            return self._reward(c)
        if self.r.at_home():     # 回到原本的畫面卻沒看到獎勵視窗（可能已經點掉了）
            # 沒離開過、或一下就回來而紀錄檔也沒有廣告：廣告沒載入，不算看完
            return "no_ad" if not self.left or (self.al.ok and not self.sure and self.now() - self.t0 < SHORT_AD) else "ok"
        self.t_end = None
        return None

    def _back(self):
        """紀錄檔說廣告關了：等獎勵視窗按掉、回到原本的畫面。這時候不按任何控制鈕。回傳結果，廣告其實還在回 None"""
        hidden = self.al.last("hidden") is not None
        if self.al.last("failed") and not hidden:
            return "no_ad"
        t, got, seen = self.now(), getattr(self.r, "got", None), 0
        while self.now() - t < (BACK_WAIT if hidden else GONE_BACK):
            s = self._cap()
            # 回到原本的畫面＝視窗還沒出來，先不讀字；過了 READ_AFTER 還沒結果，可能是小視窗比不到圖形，每次都讀
            c = continue_btn(s, read=self.now() - t >= READ_AFTER or not self.r.home(s)) if s is not None else None
            if c:
                return self._reward(c)
            # 沒有獎勵視窗的地方（作坊、每日運勢、2 倍）：看得出已經拿到了就不用等 POPUP_WAIT
            seen = seen + 1 if hidden and got and s is not None and got(s) else 0
            if seen >= 2:
                return "ok"
            if self.now() - t >= POPUP_WAIT and self.r.at_home():
                return "ok"
            self.sleep(LOOK)
        return "stuck" if hidden else None

    def _reward(self, c):
        self.r.log("[ad  ] 領取獎勵")
        self.r.tap(*c, 0)
        t0 = t_tap = self.now()
        seen = 0
        while self.now() - t0 < REWARD_WAIT:
            self.sleep(LOOK)
            s = self.r.cap()
            home = self.r.home(s)
            c = continue_btn(s, read=not home)
            if c:
                seen = 0
                if self.now() - t_tap >= RETAP:
                    self.r.tap(*c, 0)
                    t_tap = self.now()
                continue
            seen = seen + 1 if home else 0   # 獎勵視窗會蓋住認畫面用的字，連續兩張都認得出來就是關掉了
            if seen >= 2:
                c = continue_btn(s)   # 再讀字確認一次：小視窗比不到圖形、標題又沒被蓋住時才看得到
                if not c:
                    return "ok"
                seen = 0
                if self.now() - t_tap >= RETAP:
                    self.r.tap(*c, 0)
                    t_tap = self.now()
        return "popup"

    def _help(self, msg):
        """按不掉：先請使用者手動關（按了有用會學起來），HELP_WAIT 秒後才算卡住（2026-12-19 擁有者要求）"""
        self.help_t = self.now()
        self.r.log(msg)
        if self.r.notify and not self.asked:
            self.r.notify("廣告無法自動關閉", f"請在 {HELP_WAIT} 秒內按下廣告的關閉鈕，下次將自動按同一個按鈕。")
        self.asked = True

    def _progress(self, kind=None):
        """有進展：重新計時。kind = 按到哪種按鈕：「▶|」（和使用者按的、膠囊換段，不知道是哪種）後面還有一段要播；
        略過、✕ 之後就是結尾了，下一顆 ✕ 出現就按；廣告開的網頁關掉後回到同一段，不改"""
        t = self.now()
        self.t_prog, self.help_t = t, None
        if kind == "page":
            return
        self.t_seg, self.bar = t, False
        self.free = t + SEG_AFTER if kind in (None, "next") else t

    # ---------- 找可以按的 ----------
    def _track(self, s, marks, t):
        """記每顆控制鈕在同一個位置停多久；按過的那顆不見了 = 有用"""
        keep = []
        for m in marks:
            old = next((k for k in self.tracks if k[0] == m.kind and abs(k[1] - m.x) <= 8 and abs(k[2] - m.y) <= 8), None)
            keep.append([m.kind, m.x, m.y, old[3] if old else t, t])
        # 底下的影片偶爾讓一張認不出來：最後看到不到 2.5 秒的先留著
        keep += [k for k in self.tracks if t - k[4] < 2.5 and not any(k[0] == n[0] and abs(k[1] - n[1]) <= 8
                                                                     and abs(k[2] - n[2]) <= 8 for n in keep)]
        self.tracks = keep
        for q in list(self.tries):
            if q.kind == "learned":
                seen = visible(q.frame, q.x, q.y, s)
            elif q.kind in KINDS:
                seen = any(m.kind == KINDS[q.kind] and same_btn((m.x, m.y), (q.x, q.y)) for m in marks)
            else:
                continue
            q.unseen = 0 if seen else q.unseen + 1
            if q.unseen == 1:
                q.t_unseen = t
            if q.unseen >= 2 and t - q.t_unseen >= PACE * 0.9:   # 一圈有時只有 PACE_NEW：也要看隔了多久，閃一下不算
                if q is self.last and not q.hit and t - self.t_press <= VANISH:   # 沒有按鈕音效（網頁畫的按鈕），但有用
                    self.wasted -= 1
                    self._progress(q.kind)
                self.tries.remove(q)

    def _steady(self, m, t):
        return any(k[0] == m.kind and abs(k[1] - m.x) <= 8 and abs(k[2] - m.y) <= 8 and t - k[3] >= STEADY for k in self.tracks)

    def _google(self):
        """是 Google 的廣告，或不知道是哪一家"""
        return self.net is None or "google" in self.net.lower() or "admob" in self.net.lower()

    def _small(self, m):
        return self._dp(m.size) < (SMALL_DP if self.al.scale else SMALL_DP_BLIND)

    def _banned(self, m):
        """Google 廣告右上角一直都在的灰圓小 ×（淺灰圓底、深色 ×）：擁有者說不要按，提早關沒有獎勵"""
        return (m.kind == "x" and not m.light and self._google() and self._small(m)
                and self._dp(min(m.x, BASE_W - m.x)) <= CORNER_DP and self._dp(m.y) <= CORNER_DP)

    def _early(self, m, seg):
        """還太早、先不按的 ✕"""
        return m.kind == "x" and self._google() and self._small(m) and seg < SMALL_WAIT

    def _granted(self, hit, marks):
        """「Reward granted」膠囊的 ✕ 可能在哪，先試的在前：文字旁的 ✕ 圖形、照文字框算的位置（圖形可能認錯，兩個都試）。
        膠囊在右上角時 ✕ 在文字右邊；在左上角時在左邊，而且 OCR 會連 ✕ 一起讀成「X Reward granted」"""
        text, b = hit[0].strip().lower(), hit[1]
        cy, half = (b[1] + b[3]) // 2, (b[3] - b[1]) // 2
        spots = [(m.x, m.y) for m in marks if m.kind == "x" and not self._banned(m) and abs(m.y - cy) <= 40
                 and b[0] - GRANTED_NEAR <= m.x <= b[2] + GRANTED_NEAR][:1]
        if text[0] in "x×✕":         # OCR 把 ✕ 讀進文字裡：在文字框的那一端裡面
            spots.append((b[0] + half, cy))
        elif text[-1] in "x×✕":
            spots.append((b[2] - half, cy))
        elif b[0] + b[2] < BASE_W:   # 膠囊在左半邊
            spots.append((max(b[0] - CLOSE_DX, 20), cy))
        else:
            spots.append((min(b[2] + CLOSE_DX, BASE_W - 20), cy))
        return [Cand("granted", x, y, GRANTED_TRY if i == 0 else CLOSE_TRY, done=True) for i, (x, y) in enumerate(spots)]

    def _counting(self, top, t):
        """上方有沒有在倒數（還不能關）"""
        now = {}
        for text, b in top:
            tt = text.replace(" ", "").lower()
            cx = (b[0] + b[2]) // 2
            digit = re.fullmatch(r"\d{1,2}", tt) and not adbtn.EDGE <= cx <= BASE_W - adbtn.EDGE   # 角落單獨的數字
            if digit or COUNTDOWN.search(tt):
                now[tt] = self.counts.get(tt, t)
        self.counts = now
        return any(t - t1 < COUNT_HOLD for t1 in now.values())

    def _choose(self, s, marks, top):
        """現在該按哪一顆，沒有回 None"""
        t = self.now()
        good = [m for m in marks if not self._banned(m) and self._steady(m, t)]
        counting = self._counting(top, t)
        cands = []
        hit = _find(top, GRANTED)
        if hit:
            self.no_grant = 0
            cands += self._granted(hit, marks)
        else:
            self.no_grant += 1
            if self.no_grant == 1:
                self.t_grant = t
            if self.no_grant >= 3 and t - self.t_grant >= PACE * 1.8 and any(q.kind == "granted" for q in self.tries):   # 膠囊不見了（換下一段、跳到別的畫面）
                self.tries = [q for q in self.tries if q.kind != "granted"]
                self._progress()
        if len(self.pages) > 1 and self.pages[-1] != self.pages[0]:   # 廣告自己開了一頁（商品網頁）蓋在上面：按它的 ✕ 回到廣告
            cands += [Cand("page", m.x, m.y, CLOSE_TRY, m.score) for m in good if m.kind == "x"]
        if self.bar or t - self.t_seg >= NEXT_AFTER:
            cands += [Cand("next", m.x, m.y, CLOSE_TRY, m.score) for m in good if m.kind == "next"]
        if hit or (t >= max(self.free, self.hold) and not counting):
            order = sorted((m for m in good if m.kind != "next" and not self._early(m, t - self.t_seg)),
                           key=lambda m: (KIND_ORDER.index(m.kind), -m.score))
            cands += [Cand(m.kind, m.x, m.y, CLOSE_TRY, m.score, bool(hit)) for m in order]
            # 使用者按過的：形狀認得的由上面的規則決定（例：Google 的小 × 不能按），這裡只用認不出形狀的
            hits = self.learned.find(s, self.al.scale)
            cands += [Cand("learned", x, y, CLOSE_TRY, v, bool(hit)) for v, x, y, name in hits if name in self.hits]   # 上一圈也在
            self.hits = {h[3] for h in hits}
        # 按最少次的先按：按了還在 = 那下沒用，換下一個，不要一直按同一點（2026-12-23 擁有者回報）
        best = None
        for i, c in enumerate(cands):
            if any(same_btn((c.x, c.y), (o.x, o.y)) for o in cands[:i]):   # 同一個位置照先列出來的那個算
                continue
            n = next((q.n for q in self.tries if same_btn((q.x, q.y), (c.x, c.y))), 0)
            if n < c.most and (best is None or n < best[0]):
                best = n, c
        if best:
            return best[1]
        if hit and self.help_t is None:   # 已經播完、每顆都試過了：不用等到 AD_MAX
            self._help(f"[warn] 廣告已播完但無法關閉，{HELP_WAIT} 秒內未手動關閉將重新啟動遊戲")
        return None

    # ---------- 按 ----------
    def _press(self, c, s):
        """按一顆，看 VERIFY 秒內有沒有用"""
        self._poll()
        if self._closed():     # 截圖、辨識的這段時間剛好關掉了：再按會按到遊戲畫面
            return
        t = self.now()
        self.rec.shot(s, t, (c.x, c.y))
        q = next((q for q in self.tries if same_btn((q.x, q.y), (c.x, c.y))), None)
        name = NAMES["x" if c.kind == "page" else c.kind]
        if c.kind == "next":
            self.r.log("[ad  ] 這段廣告播完，按「▶|」")
        elif c.done:
            act = "還沒關掉，再按一次" if q else "還沒關掉，改按" if self.tries else "按下"
            self.r.log(f"[ad  ] 廣告播完（{t - self.t0:.0f} 秒），{act}{name}（{c.x},{c.y}）")
        else:
            self.r.log(f"[ad  ] 按下廣告的{name}（{c.x},{c.y}，分數 {c.score:.2f}，進廣告 {t - self.t0:.0f} 秒）")
        if q is None:
            q = Spot(c)
            self.tries.append(q)
        q.kind, q.n, q.unseen, q.hit, q.frame = c.kind, q.n + 1, 0, False, s
        self.last, self.t_press = q, t
        self.presses.append(t)
        self.r.tap(c.x, c.y, 0)
        res = None
        while self.now() - t < VERIFY:
            self.sleep(0.25)
            self._poll()
            if self._closed() or self.al.since(t - 0.2, "reward", "hidden"):
                res = "closed"
                break
            if self.al.since(t - 0.2, "tick"):
                res = "tick"
            elif self.al.since(t, "clicked"):   # 只有 store 的是廣告自己開商店，不代表按錯
                res = res or "ad"
        self.rec.row(t, "tap", c.kind, c.x, c.y, res)
        if res == "tick":
            q.hit = True
            self._progress(c.kind)
        elif res == "closed":
            q.hit = True
        else:
            self.wasted += 1
            if res == "ad":          # 按到廣告內容：這裡不是控制鈕，不再按
                q.n = c.most

    def _resume(self, s):
        """按了之後跳「關閉影片會失去獎勵」：按「繼續觀看」，過一陣子再試"""
        if self.now() - self.t_press >= RESUME_LOOK:
            return False
        c = resume_btn(s)
        if not c:
            return False
        self.r.log(f"[ad  ] 廣告還沒播完，繼續觀看（{RESUME_DELAY} 秒內不再按關閉鈕）")
        self.hold = self.now() + RESUME_DELAY
        if self.last:      # 跳出這個代表那顆 ✕ 有效，只是還沒播完：不算次數，之後還要再按
            self.last.n = max(0, self.last.n - 1)
            self.last = None
        self.r.tap(*c, 2.0)
        return True

    def _mute(self, s, top):
        """Google 多段廣告：每一段把聲音關掉"""
        seg = segment(top)
        if not seg:
            return False
        t = self.now()
        self.seg_t.setdefault(seg, t)
        self.sound = self.sound or Sound()
        p = None
        if seg not in self.muted:
            p = self.sound.find(s) if t - self.seg_t[seg] >= SOUND_WAIT else None
        elif self.muted[seg][1] < 3 and t - self.muted[seg][0] >= 4:
            # 背景點擊偶爾沒吃到：4 秒後「有聲音」的喇叭還比得到就重按（靜音圖示比不到，不會切回有聲音）
            p = self.sound.on(s)
        if not p:
            return False
        n = self.muted.get(seg, (0, 0))[1] + 1
        self.r.log(f"[ad  ] 關閉廣告聲音（第 {seg} 段；開著聲音這種廣告會停住）")
        self.muted[seg] = (t, n)
        self.rec.row(t, "mute", *p)
        self.r.tap(*p, 1.0)
        return True

    # ---------- 使用者自己按的 ----------
    def _watch(self, s, t):
        """使用者按過的東西還在不在。s = 這一圈的畫面、t = 開始截的時間"""
        if s is None:
            return
        for u in self.users:
            if u.got is None and u.steady and t > u.t:
                u.unseen = 0 if visible(u.frame, u.x, u.y, s) else u.unseen + 1
        self.past.append((self.now(), s[:adbtn.TOP + BTN_PAD].copy()))

    def _steady_before(self, u):
        """使用者按的是角落的東西，而且按之前的兩張畫面都看得到它：影片內容會動，控制鈕不會"""
        if u.frame is None or u.y > adbtn.TOP or adbtn.EDGE < u.x < BASE_W - adbtn.EDGE:
            return False
        before = [a for t, a in self.past if t <= u.t][-2:]
        return len(before) == 2 and all(visible(u.frame, u.x, u.y, a) for a in before)

    def _users(self, end=False):
        """收下使用者剛按的，JUDGE 秒後判斷有沒有用，有用的學起來。end = 廣告結束了，現在就判斷"""
        while self.watcher and self.watcher.events:
            u = Click(*self.watcher.events.pop(0))
            u.steady = self._steady_before(u)
            self.users.append(u)
            self.rec.shot(u.frame, u.t, (u.x, u.y), user=True)
        self._poll()     # 截圖可能卡了好幾秒（全黑），先讀到最新的再判斷
        for u in self.users:
            if u.got is None and (end or self.now() - u.t >= JUDGE):
                got = self._got(u.t)
                if got == "none" and u.steady:   # 網頁畫的按鈕（Mintegral 的「›」）紀錄檔看不到，看它按了之後有沒有不見
                    if u.unseen >= 2:
                        got = "changed"
                    elif not end and self.now() - u.t < VANISH:
                        continue
                u.got = got
                self.rec.row(u.t, "user", u.x, u.y, u.got)
                if u.got == "used":
                    self._learn(u)
                elif u.got == "changed":
                    self._progress("page")       # 只重新計時：下一顆 ✕ 出現就按，不用再等
        # 畫面變了不一定是按到控制鈕，廣告真的關掉了才學
        if end and self.t_end:
            for u in self.users:
                if u.got == "changed":
                    self._learn(u)
        # 沒有紀錄檔、或按了之後過一下才關：最後一下之後此工具沒有再按、廣告很快就結束，也算那下關掉的
        if end and self.t_end and self.users and self.users[-1].got == "none":
            u = self.users[-1]
            if u.t <= self.t_end and not any(p > u.t for p in self.presses):
                self._learn(u, "" if self.t_end - u.t <= JUDGE_BLIND else "按完隔太久廣告才結束")

    def _got(self, t):
        """使用者 t 那一下的結果：used = 按到按鈕、廣告關了，ad = 按到廣告內容，tool = 此工具也剛好按了、分不出是誰，none = 紀錄檔看不出有用
        （_users 再看畫面：按了就不見的改成 changed）"""
        if any(abs(p - t) < JUDGE for p in self.presses):
            return "tool"
        got = {e.kind for e in self.al.since(t - 0.2) if e.t <= t + JUDGE} if self.sure else set()
        if got & {"hidden", "reward", "gone"}:       # 關掉時廣告常常同時開商店，所以先看這個
            return "used"
        return "ad" if got & {"clicked", "open"} else "used" if "tick" in got else "none"

    def _learn(self, u, why=""):
        """使用者那一下有用：重新計時；此工具認不出形狀的按鈕就記住。why = 不記的原因"""
        if u.frame is not None and (continue_btn(u.frame) or self.r.home(u.frame)):
            return                       # 按的是遊戲的畫面（「點擊螢幕繼續」）
        known = u.frame is not None and next((m for m in self._marks(u.frame) if same_btn((u.x, u.y), (m.x, m.y))), None)
        if not why:
            self._progress(known.kind if known else None)
            if known:
                return
            why = ("廣告關掉了但沒有獎勵" if self.al.last("hidden") and not self.al.last("reward")   # 太早關的：學了會每支都白看，還會分享給別人
                   else "沒有按下那一刻的畫面" if u.frame is None
                   else "" if self.learned.add(u.frame, u.x, u.y, self.al.scale) else "已經記過，或那塊看不出按鈕")
        self.r.log(f"[ad  ] 手動點擊（{u.x},{u.y}）沒有記住：{why}" if why
                   else f"[ad  ] 已記住廣告的關閉鈕（{u.x},{u.y}），之後的廣告比得到就自動按")
