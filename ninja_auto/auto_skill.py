"""
忍者喵喵 自動選技能 / 自動按轉盤確認（Google Play 遊戲電腦版視窗）

用法:
    python auto_skill.py                 # 開始自動執行（Ctrl+C 停止）
    python auto_skill.py --shot          # 存一張目前遊戲畫面到 shots/
    python auto_skill.py --test 圖.png    # 用一張截圖測試辨識結果（不會點擊）
    python auto_skill.py --stats         # 統計蒐集到的技能出現/被選次數

config.json 的 "auto_pick": false → 不幫你點技能卡（你自己選）；轉盤確認照樣自動按

技能辨識靠 skills/ 資料夾裡的圖示：
    skills/閃電雲.png  → 技能名稱就是檔名（可放多張: 閃電雲_2.png，底線後面會被忽略）
    圖示認不出來時先用卡片標題對技能樹找系列，找到就自動存成那個系列的參考圖；
    技能樹完全沒有這個標題的（緊急屏障修復）用標題當名稱存進 skills/，角色大招卡存進 skills/_ult/；
    標題讀不出來、或是合成/跨系列/同名卡這種不能確定系列的，才存到 local/skills/_unknown/。
    skills/ 是作者發佈的共用圖示（只讀）；主迴圈自己存的都寫在 local/skills/（見 localdata.py）。
優先順序寫在 config.json 的 "priority"。
"""
import argparse
import json
import random
import re
import subprocess
import sys
import time
import zlib
from collections import Counter, deque
from pathlib import Path

import cv2
import numpy as np

import localdata
import cycle
import mirror
from scaling import BASE_W, scaled

ROOT = Path(__file__).resolve().parent
# 技能圖示：共用的 skills/ 和本機的 local/skills/ 兩邊都讀，新存的寫本機（localdata.icon_files / new_icon_path）
UNKNOWN_DIR = localdata.UNKNOWN_DIR
ULT = "_ult"  # 角色大招的圖示放 skills/_ult/；這個資料夾就是大招清單（brain.ULT_FAMILIES）
TPL_DIR = ROOT / "templates"
SHOT_DIR = ROOT / "shots"

# 所有座標都以「寬 1440 px」的畫面為基準（BASE_W，在 scaling.py；最早從 1440x2560 的實機截圖量出來的）
ICON_OFFSETS = [(-441, -1012), (4, -1013), (446, -1012)]  # 技能圖示中心相對「重新抽出」按鈕中心
ICON_R = 135  # 圖示裁切半徑
NORM = 64     # 圖示比對尺寸
FAST = 0.5    # 找按鈕時先把畫面縮成一半再比對，速度快約 4 倍
CV_THREADS = 2  # OpenCV 的執行緒數：預設用全部核心，多半在空轉、跟遊戲搶 CPU（見 docs/dev/screens.md「畫面分類」）
WHEEL_SKIP_TAP = (720, 2288)  # 轉盤畫面下方「確認/跳過」的位置
WHEEL_HUB = (720, 1550)       # 轉盤中央金環的中心（templates/wheel_hub.png）
ULT_BTN = (1291, 1424)        # 預設角色技能按鈕中心（5 格技能欄下方；實際位置依右側技能格數與選卡前後差異動態決定）
ULT_SLOT_OFFSET = 204         # 大招按鈕中心在最後一格技能中心下方幾像素（5 格 1220→1424、4 格 issue #12 1075→1280）
ULT_SLOT_MAX = 9              # 最多往下檢查幾格技能欄（1~9 格，不寫死 5 格）
ULT_SLOT_EXIST_TH = 0.60      # 判定該位置存在技能欄圓框的門檻（867 張實機圖：空格/實心格 ≥ 0.60、無格 ≤ 0.24；issue #12 第 5 格被大招蓋到 0.52）
ULT_DIFF_SCALE = 0.125        # 選大招卡前後背景差異比的縮放比例（1/8 寬，每次約 0.17 ms）
ULT_DIFF_X = (1140, 1440)     # 右側條帶 x 範圍（1440 寬基準）
ULT_DIFF_Y = (700, 2160)      # 右側條帶 y 範圍（扣 r=108 圓盤半徑後可搜至 y≈2048，完整涵蓋 1~9 格大招中心 844~2004）
ULT_DIFF_CX = (1250, 1335)    # 大招按鈕中心 x 允許範圍（含滑入偏右）
ULT_DIFF_TH = 32.0            # 靜態新出現圓盤的分數門檻（同背景無大招動態特效經跨幀靜止加權後低於門檻，新出現不透明圓盤約 50~80）
ULT_DIFF_SAMPLE_GAP = 0.5     # 選大招卡前每隔幾秒採樣一張右側條帶算中位數背景（最多留 5 張）
ULT_POS_MOVE = 12             # 按鈕中心移動超過這像素就當作還在滑動／換位（重算停穩時間）
ULT_CONFIRM_HITS = 2          # 新大招卡：右側差異圓盤連續命中幾次才確認收錄進 _ult/
ULT_CONFIRM_FRAMES = 10       # 新大招卡：有選前背景時，至少看幾張亮戰鬥畫面仍無新圓盤才否定
ULT_CONFIRM_SECS = 4.0        # 新大招卡：有選前背景時，回到亮戰鬥畫面滿幾秒仍無新圓盤才否定
# 放大招看哪個技能變灰：技能欄那格亮著、相似度 ≥ ULT_SLOT_SIM 的認到 ULT_SLOT_VOTES 次，才算知道那格是什麼技能
# （2026-12-08 有技能欄樣板後，shots/ 裡月光線在欄上 0.71~1.00；沙暴沒樣板也有 0.61~0.72）
ULT_SLOT_SIM, ULT_SLOT_VOTES = 0.6, 3
ICON_ALIAS = {"冰霜監獄": "冰雪監獄"}  # 沒有技能樹（關掉追蹤狀態）時的圖示名 → 系列名，同 tree.ALIAS
# 按了之後頭像不見 = 放出去了：頭像不透明，跟按的那一刻比相似度，不受場景顏色影響（按鈕外圈的光環是半透明的，
# 淺色地板會讓它變淡，2026-12-28 第 701~708 關認不出來、整場沒放）。
# 2026-12-28 擁有者電腦 1344×2389：頭像還在 1.00、不見了 ≤ 0.32
ULT_FACE_R, ULT_FACE_SIM = 64, 0.7
# 選完大招卡，按鈕從畫面右邊滑進來：ULT_STILL_T 秒都一樣（相似度 ≥ ULT_STILL）才算停穩（停穩 1.00；偏 18 像素 0.48、
# 39 像素 0.06）。只比前後兩張不夠：截圖比遊戲畫面更新快時，兩張會是滑動途中的同一格。
# 等 ULT_STILL_MAX 秒還沒停穩（頭像會動的角色）照樣按，免得整場沒放
ULT_STILL, ULT_STILL_T, ULT_STILL_MAX = 0.9, 0.3, 2.0
ULT_MAX_TAPS = 3              # 頭像還在（沒放出去）最多按幾次
ULT_RETAP = 5                 # 重按至少隔幾秒（大招動畫期間頭像可能還在）
ULT_WALL = 0.5                # 防壁掉到這次執行看過最滿的幾成以下，不等 Boss 馬上放
# Boss 出現時畫面中間的 WARNING 字幕：上下兩條橫跨畫面的紅線，兩條都要有（2026-12-14 三張 WARNING 較弱那條 0.46~0.69，
# 前後的戰鬥畫面 ≤ 0.12、其他畫面一條最高 0.23）。上下兩半的分界 WARN_MID
WARN_BAND, WARN_MID, WARN_LINE = (1050, 1500), 1275, 0.35
WARN_GAP = 8                  # WARNING 字幕會連續好幾張：上次看到隔這麼多秒以上才算新的一隻 Boss
FINAL_WAIT = 25               # 5 的倍數關最後一波開打這麼多秒還沒看到 WARNING = 沒認到，大招不再留（實測 WARNING 在開打後 3~12 秒）
BOSS_SHOT = 4                 # WARNING 幾秒後存 Boss 的證據截圖（字幕散了、Boss 走進畫面）
WHEEL_GAP = 5                 # 轉盤前後的過場可能被判成戰鬥畫面：上次看到轉盤後這麼多秒內再出現的轉盤算同一個
BOSS_MAX = {"task": 2, "mirror": 1}  # 場上最多幾隻 Boss（一般關一關 2 隻、陰陽之鏡每波 1 隻），WARNING 誤判不會一直往上加
BAR_X, BAR_Y0, BAR_STEP = 1352, 640, 145  # 右側技能欄第 1 格中心與垂直間距（1440 寬基準）
BAR_SLOTS = [(BAR_X, BAR_Y0 + BAR_STEP * i) for i in range(5)]  # 右側技能欄前 5 格圖示中心


def slot_center(idx):
    """右側技能欄第 idx 格（0 起算）中心（1440 寬基準）"""
    return (BAR_X, BAR_Y0 + BAR_STEP * idx)
BAR_R = 55                    # 技能欄圖示半徑
# 每格右下的這場升級次數（白字，0 次沒有字）：相對格子中心的框 (x0, y0, x1, y1)，只看圖示圓外（距中心 ≥ NUM_R），
# 圓裡淺灰底會隨冷卻變（半徑 50 時沒冷卻的淺灰邊還會漏 25 點進來）。2026-12-14 recent_shots 1344×2389：
# 有字的格子圓外白點 67~203，沒字 0。畫面亮度 screen_lit ≥ NUM_LIT 才讀（正常戰鬥 0.31~0.46，變暗 0）
NUM_BOX = (24, 30, 62, 76)
NUM_R = 53
NUM_LIT = 0.28
LOBBY_SLIDE = 1.2             # 進大廳後等畫面停住才讀（頭像位置才對）
LOBBY_RETRY = 1.5             # 大廳讀不到關卡號碼（換關動畫中）時隔幾秒重讀
# 訓練資料（battleinfo）：戰鬥中每 LIVE_EVERY 秒讀一次波數／經過時間；結束畫面讀忍術傷害量，
# 還沒讀到時每 END_RETRY 秒、讀到後每 END_EVERY 秒，一個畫面最多 END_MAX 次；陰陽之鏡最多等 END_WAIT 秒讀完才按確認
LIVE_EVERY, END_RETRY, END_EVERY, END_MAX, END_WAIT = 5, 0.3, 1.0, 12, 5
LOST_WARN = 3                 # 一直認不出畫面（不在關卡/戰鬥）幾秒就通知使用者開到要打的關卡
LOST_AFTER_TAP = 15           # 程式點擊後這幾秒內不通知（進關、回大廳的載入畫面）
LOST_RECENT = 30              # 這幾秒內認出過畫面也不通知：戰鬥特效多時戰鬥判定會漏好幾秒（2026-12-09 實機 8 秒）
MIN_WIN_W = 500               # 遊戲畫面比這窄就自動放大（小字會讀錯；橫的 1080p 螢幕最大化是 560，做得到）
GOOD_WIN_W = 808              # 自動放大到這麼寬，螢幕放不下就放到最大
FIT_BOOT = 60                 # 遊戲視窗剛出現的這幾秒內可以再放大（遊戲載入時可能自己改回預設大小），之後變小當作使用者縮的
FIT_TRIES = 3
LOW_RES_W = 400               # 遊戲的「螢幕解析度」寬度到這個以下就通知（選項有 304、400、608、808、1208）
HALF_WAIT = 3                 # 選卡時有認不出圖示、還壓扁的卡，最多等它展開幾秒
CLOSED_WAIT = 5               # 遊戲視窗關閉幾秒就通知並停止（等幾秒是怕遊戲自己重開、視窗短暫消失）
MIN_WARN = 3                  # 遊戲視窗最小化幾秒就通知（最小化時抓不到畫面，程式什麼都做不了）
ENTER_HOLD = 5                # 循環：按了進入關門後幾秒內不看飯糰（還沒換頁，數字可能已經扣掉）
POPUP_TRIES = 5               # 循環：「恢復飯糰」視窗關這麼多次還在，就交給「找不到關卡」的通知
STRAY_RESULT = 3              # 循環：在陰陽之鏡看到任務結算畫面，持續幾秒才當真（按確認離開）
BACK_TRIES = 2                # 循環：進入任務前換回任務的出戰組合最多試幾次，還是不行就不進入任務
MAIN_SETTLE = 1.5             # 主畫面出現後停穩幾秒才點
# 任務打完回主畫面，遊戲約 2 秒後會自己進「任務」頁，有時改成自己跳通行證頁：這段時間不點，過了還在主畫面才點。
# 以前只等 MAIN_SETTLE，點擊剛好落在跳出來的通行證頁上（2026-12-09 開成「元氣少女之路」；
# 2027-01-02 點到「精煉之路 II」上鎖的付費格，跳出 1280 的購買視窗）
MAIN_SELF_GO = 4
LEAVE_AFTER = 2               # 認不出來的畫面停幾秒就按叉叉／返回鍵
LEAVE_GAP = 2.5               # 按叉叉／返回鍵之間至少隔幾秒（等換頁動畫）
LEAVE_MAX = 5                 # 同一個畫面連續按幾次還認不出來就不按了（交給「找不到關卡」通知）
# 按完畫面換了（關掉一個視窗又跳下一個）就重新計次：換日重新載入後會連跳 5、6 個推銷／簽到視窗，
# 只算總次數的話第 6 個就不按了（2026-12-21 停在「PICK UP」直播視窗）。畫面換沒換看縮圖（寬 36）灰階平均差：
# 同一個直播視窗動畫 ≤ 8.0，不同畫面（換日那串、推銷視窗、主畫面…）≥ 33
LEAVE_CHANGED = 15
LEAVE_TOTAL = 15              # 一次迷路總共最多按幾次（兩個頁面互相跳來跳去時別一直按）
BLANK_MAX = 2                 # 沒有叉叉／返回鍵／家時，一次迷路最多點幾次空白處
BLANK_AFTER_TAP = 8           # 程式點擊後幾秒內不點空白處（進關、回主畫面的載入／轉場畫面也認不出來）
BLANK_PAUSE = 0.65            # 左上角暫停鈕分數到這個就不點空白處：可能是暫停中的戰鬥（戰鬥 ≥ 0.8，認不出來的其他畫面 ≤ 0.52）
RESET_LOAD = 90               # 換日「通知」按確認後遊戲重新載入（實機 32 秒到標題畫面），這段時間認不出畫面不通知、不按返回
LOBBY_SETTLE = 15            # 回到大廳最多等幾秒讓關卡號碼讀得到，超過就不看「?」直接進關
FF_BTN, FF_R = (1337, 253), 62  # 右上快轉按鈕（白色），用來判斷畫面有沒有整個變暗
# analyze 的戰鬥捷徑：screen_lit ≥ 這個值才算畫面亮著（正常戰鬥 0.31~0.51，見 NUM_LIT 的紀錄）。
# 2026-12-15 911 張截圖（含 540 寬的 recent_shots）：通過戰鬥判定又沒有橘色按鈕的任務失敗（成長的TIP 暗幕）、
# 3 選 1、轉盤都是 0；加了捷徑後 911 張分類結果跟改前相同。
# 刻意不用面板的 ult_lit_min：這個門檻影響畫面分類對不對，不讓使用者調
FIGHT_LIT = 0.2

_ff_disc = np.zeros((2 * FF_R, 2 * FF_R), np.uint8)
cv2.circle(_ff_disc, (FF_R, FF_R), FF_R, 255, -1)
_bar_disc = np.zeros((2 * BAR_R, 2 * BAR_R), np.uint8)
cv2.circle(_bar_disc, (BAR_R, BAR_R), int(BAR_R * .85), 255, -1)
_ny, _nx = np.mgrid[NUM_BOX[1]:NUM_BOX[3], NUM_BOX[0]:NUM_BOX[2]]
_num_out = np.hypot(_nx, _ny) >= NUM_R


# 技能格存在判定用（count_skill_slots）：72 個角度，排除右下升級次數白字扇區（0.15~1.35 rad），r ≤ 44 內圓遮罩
_SLOT_PAD = 68
_SLOT_ANG = np.linspace(0, 2 * np.pi, 72, endpoint=False)
_SLOT_UX, _SLOT_UY = np.cos(_SLOT_ANG), np.sin(_SLOT_ANG)
_SLOT_KEEP = ~((_SLOT_ANG >= 0.15) & (_SLOT_ANG <= 1.35))
_sy, _sx = np.mgrid[-_SLOT_PAD:_SLOT_PAD + 1, -_SLOT_PAD:_SLOT_PAD + 1]
_SLOT_INNER = np.hypot(_sx, _sy) <= 44

# 選大招卡前後靜態圓盤差異用（find_ult_by_diff）：1/8 尺度下 r=108 px 的不透明圓盤核
_ULT_DISC_R = int(round(108 * ULT_DIFF_SCALE))
_dy, _dx = np.mgrid[-_ULT_DISC_R:_ULT_DISC_R + 1, -_ULT_DISC_R:_ULT_DISC_R + 1]
_ULT_DISC = (np.hypot(_dx, _dy) <= _ULT_DISC_R).astype(np.float32)
_ULT_DISC /= _ULT_DISC.sum()


# ---------- 工具 ----------
def imread(p):
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)


def thumb(raw):
    """比較畫面換沒換用的灰階縮圖（36×64，不管截圖解析度）"""
    g = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY) if raw.ndim == 3 else raw
    return cv2.resize(g, (36, 64), interpolation=cv2.INTER_AREA).astype(np.int16)


def thumb_diff(a, b):
    return float(np.abs(a - b).mean())


def imwrite(p, img):
    cv2.imencode(Path(p).suffix or ".png", img)[1].tofile(str(p))


def load_config():
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


PLAY_MODES = ("once", "latest", "repeat")
MODE_NAMES = {"once": "只進入一次", "latest": "一直進入最新一關", "repeat": "重複進入同一關",
              "mirror": "陰陽之鏡"}
# 任務失敗畫面找不到橘色「確認」時點的位置（底部正中間）：上面疊著「成長的TIP」時「確認」暗到認不出來，
# 點這裡先關掉它。左邊有「獲得2倍!」時「確認」在右半邊，這裡是兩顆按鈕中間的空隙，所以要先找按鈕
FAIL_OK = (720, 2358)


def track_taps(dev):
    """包住裝置的 tap，記下程式最後一次點擊的時間（dev.tapped_at）：點完常有載入、換場動畫，
    那段時間認不出畫面不是使用者停錯地方，不要通知"""
    orig = dev.tap
    dev.tapped_at = 0.0

    def tap(*a, **k):
        dev.tapped_at = time.time()
        return orig(*a, **k)
    dev.tap = tap
    return dev


def play_mode(cfg):
    """面板「打法」：once 只打一場／latest 一直打最新一關／repeat 重複打同一關。
    舊設定沒有 play_mode：照以前的勾選算（3星自動進下一關 → latest，其他 → once）；
    「不自動進關」（manual）2026-12-25 擁有者要求拿掉，選過的當作 once"""
    m = cfg.get("play_mode")
    if m in PLAY_MODES:
        return m
    return "latest" if m is None and cfg.get("auto_advance") else "once"


def ult_on(cfg):
    """自動施放角色大招：面板「施放時機」選「不施放」（ult_timing = off）就不放。
    2027-01-01 前是另一個開關 auto_ult（擁有者要求併進施放時機），舊設定關著也當作不放"""
    return cfg.get("ult_timing", "wait") != "off" and cfg.get("auto_ult", True)


def run_mode(cfg, adv_flag=False):
    """這次主迴圈要做什麼：面板「打法」選陰陽之鏡（play_target = mirror）→ "mirror"，其他照 play_mode。
    --advance 一定是打任務的最新一關。看廣告不在這裡（面板「看廣告」頁的按鈕用 --ads 啟動；
    舊版「模式」的 play_target = ads 照任務）"""
    if adv_flag:
        return "latest"
    return "mirror" if cfg.get("play_target") == "mirror" else play_mode(cfg)


RICE_RETRY = 600   # 「任務」頁面看飯糰廣告沒看成（打不開視窗、沒開始播、卡住）後幾秒內不再試


def rice_due(cfg, mode, skip_until):
    """打任務時回到「任務」頁面要不要先看一支飯糰廣告：面板「回到任務頁面時觀看飯糰廣告」有開、會自動進關、
    今天還有剩（logs/ads_today.json 沒記過也算有）、冷卻好了（2026-12-18 擁有者要求，取代看廣告時乾等冷卻）"""
    if not cfg.get("ads_rice_in_task") or mode not in ("once", "latest", "repeat") or time.time() < skip_until:
        return False
    import adstate
    r = adstate.load()["rice"]
    return r["left"] != 0 and (r["next"] is None or r["next"] <= time.time())


def lobby_rice(dev):
    """在「任務」頁面看一支飯糰廣告（點上方飯糰 → 恢復飯糰視窗 → AD 免費 → 關視窗）。回傳之後幾點前不要再試"""
    import ads
    r = ads.AdRunner(dev, print, notify)
    try:
        nxt = r.do_rice(lobby=True)
    except ads.Stop as e:
        print(f"[warn] {e}")
        return time.time() + RICE_RETRY
    # 看了、或讀到冷卻時間（ads_today.json 記了下次時間）就照那個；打不開、沒播的過一陣子再試
    return 0.0 if (r.done or nxt) else time.time() + RICE_RETRY


def double_due(cfg, mode):
    """結算畫面要不要按「獲得2倍!」看廣告：面板「看廣告」頁「任務獎勵 2 倍」有開（預設關）、會自動進關、
    今天還有剩（logs/ads_today.json 沒記過也算有）。任務失敗不看（2026-12-19 協作者：失敗獎勵少）"""
    if not cfg.get("ads_double") or mode not in ("once", "latest", "repeat"):
        return False
    import adstate
    return adstate.load()["double"]["left"] != 0


def result_double(dev):
    """在結算畫面看一支「獲得2倍!」廣告，看完回到結算畫面（按鈕消失、「確認」移到正中間）。
    回傳 AdRunner.do_double 的結果（"restarted" = 廣告卡住重開了遊戲，結算畫面沒了）"""
    import ads
    try:
        return ads.AdRunner(dev, print, notify).do_double()
    except ads.Stop as e:
        print(f"[warn] {e}")
        return False


def latest_partial(cfg):
    """一直打最新一關、沒 3 星但通關時：next 打下一關／stop 停下來。
    「重試關卡一次」（retry）2026-12-25 擁有者要求拿掉，選過的當作 next（以前重試完也是打下一關）"""
    v = cfg.get("latest_partial")
    return "next" if v == "retry" else v if v in ("next", "stop") else ("next" if cfg.get("advance_any_clear") else "stop")


def latest_fail(cfg):
    """一直打最新一關、任務失敗時：retry 重試這關一次，再失敗就停／stop 停下來（2026-12-25 擁有者要求）。
    沒設定過的照舊停止；選過舊的「重試關卡一次」（latest_partial = retry）的當作 retry"""
    v = cfg.get("latest_fail")
    return v if v in ("retry", "stop") else ("retry" if cfg.get("latest_partial") == "retry" else "stop")


def shutting_down():
    """Windows 正在關機/登出。這時再開新程式（通知用的 powershell）會跳「應用程式無法正確啟動 (0xc0000142)」的錯誤視窗"""
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))  # SM_SHUTTINGDOWN
    except Exception:
        return False


class Minimized(RuntimeError):
    """遊戲視窗被最小化：抓不到畫面"""


class GameClosed(RuntimeError):
    """找到過的遊戲視窗不見了：遊戲被關掉（一開始就還沒開遊戲不算，照舊等使用者打開）"""


CARD_RETRY_GAPS = (1.5, 3.0, 5.0)  # 同一組卡第 2、3、4 下之後各等幾秒再看有沒有選到


class GhostFilter:
    """
    擋掉 WGC 夾在新畫面中間反覆送來的「凍結舊畫面」。
    2026-12-09 有人回報（Google Play 遊戲）：截圖每 0.1 秒在「任務成功」和幾分鐘前的 Loading 畫面之間跳，
    Loading 那張每次都逐像素相同（轉圈圖示也沒動），結算那張每次略有不同。結果戰鬥判定一直切換、
    結算等不到連續 2 秒 3 星，90 秒逾時停掉。不開工具只用 Discord 直播（也是 WGC）一樣閃，
    使用者自己看的畫面正常。原因是 Windows 的 MPO（多平面疊加），根治要使用者改登錄檔關掉 MPO，
    見 docs/dev/device.md；沒關之前這裡把那張舊畫面濾掉。
    判斷：同一張一模一樣的畫面在 WINDOW 秒內「中間隔著別張又回來」RETURNS 次以上就是殘影，之後丟掉。
    遊戲正常畫面幾乎都有動畫，不會一模一樣地反覆回來；兩張都在反覆回來（例如靜止畫面 + 殘影）分不出誰是殘影，就都不擋。
    """
    WINDOW, RETURNS = 3.0, 3
    # 一次認定裡濾掉這麼多張才通知：真的殘影每 0.1 秒夾一次，1～2 秒就到；
    # 2026-12-10 關了 MPO 的電腦在選卡畫面誤判一次（同一張剛好回來 3 次，只濾掉 1 張），不該跳通知
    NOTIFY_DROPS = 10
    # 濾掉這麼多張才寫日誌：靜止畫面（例如選卡等你手動選）偶爾會被誤判、只濾掉 1 張，不用讓人以為出問題了
    LOG_DROPS = 3
    hinted = False  # 這個程序已經提示過怎麼根治

    def __init__(self):
        self.prev = None     # 上一張的 key
        self.seen = {}       # key → 最後出現時間（只留 WINDOW 秒內的）
        self.returns = {}    # key → 隔著別張又回來的時間列表
        self.ghost = None    # 目前認定的殘影 key
        self.dropped = 0

    def keep(self, key, t):
        if key != self.prev and key in self.seen:
            self.returns.setdefault(key, []).append(t)
        self.prev = key
        self.seen[key] = t
        if len(self.seen) > 64:  # 動畫畫面每張都不同，只留最近的
            self.seen = {k: v for k, v in self.seen.items() if t - v <= self.WINDOW}
        self.returns = {k: [x for x in v if t - x <= self.WINDOW] for k, v in self.returns.items()}
        self.returns = {k: v for k, v in self.returns.items() if v}
        # 殘影：只有它一張在反覆回來（別張也回來 2 次以上 = 畫面本身在兩張間切換，不擋）；
        # 認定後只要 WINDOW 秒內還出現就繼續擋，不用每次重新數
        back = {k: len(v) for k, v in self.returns.items()}
        others = lambda k: max([n for o, n in back.items() if o != k], default=0)
        ghost = self.ghost
        if ghost is not None and (t - self.seen.get(ghost, -1e9) > self.WINDOW or others(ghost) >= 2):
            ghost = None
        if ghost is None:
            hot = [k for k, n in back.items() if n >= self.RETURNS and others(k) < 2]
            ghost = hot[0] if hot else None
        if ghost != self.ghost:
            if self.dropped:  # 殘影沒了，或直接換成另一張（每張各自算張數、各自寫日誌）
                if self.dropped >= self.LOG_DROPS:
                    print(f"[win ] 舊畫面沒再出現（濾掉了 {self.dropped} 張）")
                self.dropped = 0
            self.ghost = ghost
        if key == self.ghost:
            self.dropped += 1
            if self.dropped == self.LOG_DROPS:
                print("[win ] 擷取到的畫面一直夾著同一張舊畫面，先把它濾掉")
            if self.dropped == self.NOTIFY_DROPS:
                self._hint()
            return False
        return True

    @staticmethod
    def _hint():
        if GhostFilter.hinted:
            return
        GhostFilter.hinted = True
        from bugreport import mpo_disabled
        if not mpo_disabled():
            print("[win ] 這是 Windows 的 MPO（多平面疊加）造成的，Discord 直播也會閃。根治方法：雙擊此工具資料夾裡"
                  "「修正截圖閃爍\\修正閃爍（關閉MPO）.reg」→ 按「是」→ 重新開機")
            notify("忍者喵喵：截圖閃爍",
                   "已過濾舊畫面並繼續執行。根治方法：開啟此工具資料夾中的「修正截圖閃爍」，雙擊"
                   "「修正閃爍（關閉MPO）.reg」→ 按「是」→ 重新開機")
        else:
            notify("忍者喵喵：截圖閃爍",
                   "截圖持續混入舊畫面，已過濾並繼續執行；若選卡或結算判斷錯誤，請按「回報問題」")


class Window:
    """
    Google Play 遊戲電腦版（沒有 ADB）：
    - 截圖：Windows Graphics Capture（windows-capture 套件，OBS 用的同一套）擷取 Google Play 頂層視窗，
      再切出遊戲子視窗 CROSVM_* 那塊（不含標題列/側欄）。被蓋住也抓得到，最小化就抓不到。
      以前用 PrintWindow(PW_RENDERFULLCONTENT)：每抓一張遊戲就掉一格，一直截圖時角色一直抽動
      （2026-12-08 實測 8 秒 49 張截圖 → 遊戲重複畫格 21 格，WGC 0 格）。WGC 開不起來才退回 PrintWindow（_probe/_grab）。
    - 點擊：PostMessage 把滑鼠訊息直接送給 CROSVM_* 子視窗，不搶前景、不動游標，被蓋住也點得到。
    """

    def __init__(self, title):
        import ctypes
        from ctypes import wintypes as W
        try:  # 要拿實體像素座標，不然有開顯示縮放時座標會偏掉
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        self.c, self.W = ctypes, W
        self.u, self.g = ctypes.windll.user32, ctypes.windll.gdi32
        self.title = title
        self.top = self.game = None
        self.found = False    # 找到過遊戲視窗：之後找不到就是遊戲關了（GameClosed）
        self.surf, self.surf_client, self.surf_t = None, None, 0.0  # 遊戲繪圖面大小（見 _probe）
        self.last_tap = None  # 上一下點的視窗座標（見 tap）
        self.wgc = None        # Windows Graphics Capture 的 (擷取的頂層視窗, CaptureControl)
        self.wgc_failed = False  # 開不起來（沒裝套件、系統不支援）就一直用 PrintWindow
        self.wgc_frame = None  # 最新一張遊戲畫面（已切成遊戲子視窗那塊，BGR）；只有主迴圈的執行緒寫
        self.wgc_raw = None    # WGC 剛送來、還沒縮放的那張（見 _wgc_start）
        self.wgc_t = 0.0
        import threading
        self.wgc_lock = threading.Lock()
        self.fit = None       # 視窗太小時自動放大（watch_size 打開）；None = 不管視窗大小
        self.fit_game, self.fit_t, self.fit_n, self.fit_done = None, 0.0, 0, False

    # ---------- 視窗大小 ----------
    def watch_size(self, notify):
        """打開「視窗太小就自動放大」：每次截圖前檢查，重開遊戲後的新視窗也會。放大不了才 notify(標題, 內容)。
        只有主迴圈和看廣告用；--shot、讀出戰組合這些不動使用者的視窗"""
        self.fit = notify

    def _fit(self):
        """遊戲畫面比 MIN_WIN_W 窄就放大，不搶前景、不改視窗上下順序。
        視窗出現 FIT_BOOT 秒之後才變小的是使用者自己縮的，不放大、只通知一次"""
        cw, ch = self._client()
        if self.fit_game != self.game:   # 第一次看到，或遊戲重開換了視窗
            self.fit_game, self.fit_t, self.fit_n, self.fit_done = self.game, time.time(), 0, False
            check_resolution(self.fit)
        if self.fit_done or cw < 100 or ch < 100 or cw >= MIN_WIN_W:
            return
        if self.fit_n < FIT_TRIES and time.time() - self.fit_t < FIT_BOOT:
            self.fit_n += 1
            room = self._enlarge(cw, ch)
            now = self._client()[0]
            if now >= MIN_WIN_W:
                print(f"[win ] 遊戲視窗過小（寬 {cw}），已放大為寬 {now}")
                return
            if not room:   # 螢幕放不下更大的：通知了使用者也做不到
                self.fit_done = True
                print(f"[win ] 遊戲視窗寬 {now}，已是螢幕能顯示的最大寬度，小字可能辨識錯誤")
                return
            if self.fit_n < FIT_TRIES and time.time() - self.fit_t < FIT_BOOT:
                return   # 遊戲還在載入，下次截圖再試
        self.fit_done = True
        now = self._client()[0]
        self.fit("忍者喵喵：遊戲視窗過小", f"遊戲畫面目前寬度 {now}，建議 {MIN_WIN_W} 以上。請放大 Google Play 遊戲視窗，以免辨識錯誤")

    def _enlarge(self, cw, ch):
        """把遊戲視窗放大到遊戲畫面寬 GOOD_WIN_W，放不下就到螢幕（扣掉工作列）能放的最大，維持長寬比、留在原本的螢幕。
        回傳螢幕還有沒有空間放到 MIN_WIN_W"""
        c, W, u = self.c, self.W, self.u

        class MonitorInfo(c.Structure):
            _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]
        u.MonitorFromWindow.restype = W.HMONITOR
        u.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
        u.GetMonitorInfoW.argtypes = [W.HMONITOR, c.c_void_p]
        r, mi = W.RECT(), MonitorInfo()
        mi.cbSize = c.sizeof(mi)
        u.GetWindowRect(self.top, c.byref(r))
        if not u.GetMonitorInfoW(u.MonitorFromWindow(self.top, 2), c.byref(mi)):   # 2 = 最近的螢幕
            return True
        a, bw, bh = mi.rcWork, r.right - r.left - cw, r.bottom - r.top - ch   # bw、bh = 標題列和邊框
        k = min(GOOD_WIN_W / cw, (a.right - a.left - bw) / cw, (a.bottom - a.top - bh) / ch)
        room = cw * k >= MIN_WIN_W
        if u.IsZoomed(self.top) or (k <= 1.02 and not room):   # 已經最大化，或沒有空間
            return False
        w, h = int(cw * k) + bw, int(ch * k) + bh
        x = min(max((r.left + r.right - w) // 2, a.left), a.right - w)
        y = min(max(r.top, a.top), a.bottom - h)
        u.SetWindowPos(self.top, None, x, y, w, h, 0x0014)   # SWP_NOZORDER | SWP_NOACTIVATE
        t0 = time.time()   # 等視窗改好、WGC 送來新大小的畫面，不然下一張會是「大小在變」
        while time.time() - t0 < 2:
            time.sleep(0.1)
            size = self._client()
            if size[0] <= cw:
                continue
            f = self._wgc_scale() if self.wgc is not None else None
            if self.wgc is None or (f is not None and f.shape[1::-1] == size):
                break
        return room

    def _find(self):
        c, W, u = self.c, self.W, self.u
        tops = []

        @c.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        def each_top(h, _):
            n = u.GetWindowTextLengthW(h)
            if n and u.IsWindowVisible(h):
                b = c.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, b, n + 1)
                if self.title in b.value:
                    tops.append(h)
            return True

        u.EnumWindows(each_top, 0)
        for top in tops:
            kids = []

            @c.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
            def each_kid(h, _):
                b = c.create_unicode_buffer(64)
                u.GetClassNameW(h, b, 64)
                if b.value.startswith("CROSVM"):
                    r = W.RECT()
                    u.GetClientRect(h, c.byref(r))
                    kids.append((r.right * r.bottom, h))
                return True

            u.EnumChildWindows(top, each_kid, 0)
            if kids:
                self.top, self.game, self.found = top, max(kids)[1], True
                print(f"[win ] 找到遊戲視窗（標題含「{self.title}」）")
                return
        if self.found:
            raise GameClosed("遊戲視窗已關閉")
        raise RuntimeError(f"找不到 Google Play 遊戲的視窗（標題含「{self.title}」）。遊戲開了嗎？")

    def _hwnd(self):
        # 關掉遊戲時 Google Play 只把視窗藏起來、不銷毀，IsWindow 還是 True，要連看不看得見一起查
        # （2026-12-25 只查 IsWindow：關遊戲後一直印「視窗大小在變」空轉 1.5 小時）。最小化時 IsWindowVisible 仍是 True
        if self.game is None or not self.u.IsWindow(self.game) or not self.u.IsWindowVisible(self.top):
            lost_t = time.time() if self.game is not None else 0.0  # 剛不見才等；已經等過的直接丟
            self._wgc_stop()  # 舊視窗的擷取別留在背景，最後一張舊畫面也不能再拿來判斷
            self.top = self.game = self.surf = None
            self.fit_game = None   # 重開遊戲可能沿用同一個視窗（只是藏起來過），大小要重新檢查
            while True:  # 等在這裡，截圖和點擊碰到視窗短暫消失都適用
                try:
                    self._find()
                    break
                except GameClosed:
                    if time.time() - lost_t >= CLOSED_WAIT:
                        raise
                    time.sleep(0.5)
        return self.game

    def _client(self):
        r = self.W.RECT()
        self.u.GetClientRect(self.game, self.c.byref(r))
        return r.right, r.bottom

    def _grab(self, w, hh):
        c, u, g, h = self.c, self.u, self.g, self.game
        hdc = u.GetDC(h)
        mdc = g.CreateCompatibleDC(hdc)
        bmp = g.CreateCompatibleBitmap(hdc, w, hh)
        try:
            g.SelectObject(mdc, bmp)
            if not u.PrintWindow(h, mdc, 2):  # 2 = PW_RENDERFULLCONTENT，硬體加速的畫面要這個才抓得到
                raise RuntimeError("PrintWindow 擷取失敗")
            buf = c.create_string_buffer(w * hh * 4)
            g.GetBitmapBits(bmp, len(buf), buf)
        finally:
            g.DeleteObject(bmp)
            g.DeleteDC(mdc)
            u.ReleaseDC(h, hdc)
        return np.frombuffer(buf, np.uint8).reshape(hh, w, 4)[..., :3]

    def _probe(self, cw, ch):
        """
        PrintWindow 給的是遊戲內部的繪圖面，不會縮放成視窗大小（2026-12-02 實測：視窗 1344×2389，
        繪圖面 2011×3579）。畫布只開視窗大小的話只會抓到左上角。所以先用 2.5 倍大的畫布抓一張，
        看有內容的範圍有多大，之後就用那個大小抓。
        """
        img = self._grab(int(cw * 2.5), int(ch * 2.5))
        ys, xs = np.nonzero(img.max(2) > 0)
        if len(xs) == 0:
            return None
        sw, sh = int(xs.max()) + 1, int(ys.max()) + 1
        if abs(sw / sh - cw / ch) > 0.03 * cw / ch:  # 邊緣剛好是黑的（淡入淡出）就量不準，下次再量
            return None
        return sw, sh

    def _game_box(self, fw, fh):
        """遊戲子視窗在 WGC 畫面（fw×fh）裡的位置 (x, y, w, h)，可能有小數。
        WGC 的畫面是整個頂層視窗（GetWindowRect）縮到 DWM 外框（EXTENDED_FRAME_BOUNDS）的大小：
        2026-12-08 實測視窗 1440×2443、畫面 1437×2440，跟 PrintWindow 比左上角對齊、往右下越偏，
        右下角差 3 像素。以前只照外框位置切、沒算縮放，技能欄（在右側）偏 3~4 像素，跟舊樣板只剩 0.57~0.67，
        每場都另存新的欄樣板"""
        c, W, u = self.c, self.W, self.u
        r = W.RECT()
        u.GetWindowRect(self.top, c.byref(r))
        p = W.POINT(0, 0)
        u.ClientToScreen(self.game, c.byref(p))
        cw, ch = self._client()
        sx, sy = fw / max(1, r.right - r.left), fh / max(1, r.bottom - r.top)
        return (p.x - r.left) * sx, (p.y - r.top) * sy, cw * sx, ch * sy

    def _wgc_start(self):
        from windows_capture import WindowsCapture
        top = self.top
        cap = None
        ghosts = GhostFilter()
        for border in (False, None):  # 不畫黃框要 Windows 11；不支援就用預設
            try:
                cap = WindowsCapture(cursor_capture=False, draw_border=border, window_hwnd=int(top))
                break
            except Exception:
                if border is None:
                    raise

        @cap.event
        def on_frame_arrived(frame, ctl):
            if self.wgc is None or self.wgc[0] != top:
                ctl.stop()
                return
            buf = frame.frame_buffer
            fh, fw = buf.shape[:2]
            # 每 4 像素取一點算 CRC（整張 1437×2440 算一次要十幾毫秒，取樣後約 1 毫秒）
            if not ghosts.keep((fw, fh, zlib.crc32(np.ascontiguousarray(buf[::4, ::4, :3]))), time.time()):
                return
            try:
                x, y, w, h = self._game_box(fw, fh)
                cw, ch = self._client()
            except Exception:
                return
            if w < 100 or h < 100 or x < -1 or y < -1 or x + w > fw + 1 or y + h > fh + 1:
                return  # 視窗正在改大小：畫面跟視窗位置對不上，等下一張
            # 這裡只把遊戲那塊（外加 1 像素，線性內插要用到）複製下來，縮放留到主迴圈要拿時才做（_wgc_scale）：
            # 戰鬥中 WGC 每秒送約 23 張，主迴圈只拿 6～8 張，每張都縮放會白吃約 0.8 個核心（2026-12-16 實測）。
            # 用 cvtColor 去掉第 4 個通道（1.7 ms）；numpy 的 buf[..., :3].copy() 要 19 ms，直接拿它縮放要 27～33 ms
            x0, y0 = max(0, int(np.floor(x)) - 1), max(0, int(np.floor(y)) - 1)
            x1, y1 = min(fw, int(np.ceil(x + w)) + 2), min(fh, int(np.ceil(y + h)) + 2)
            crop = cv2.cvtColor(buf[y0:y1, x0:x1], cv2.COLOR_BGRA2BGR)
            # 放大回視窗內容區大小（點擊座標就是截圖座標，不用換算）
            m = np.float32([[w / cw, 0, x - x0], [0, h / ch, y - y0]])
            with self.wgc_lock:
                self.wgc_raw, self.wgc_t = (crop, m, (cw, ch)), time.time()

        @cap.event
        def on_closed():
            if self.wgc is not None and self.wgc[0] == top:
                self.wgc = None

        with self.wgc_lock:
            self.wgc_frame = self.wgc_raw = None
        self.wgc = (top, None)
        self.wgc = (top, cap.start_free_threaded())

    def _wgc_stop(self):
        if self.wgc is not None and self.wgc[1] is not None:
            try:
                self.wgc[1].stop()
            except Exception:
                pass
        self.wgc = None

    def _wgc_scale(self):
        """WGC 有送新畫面來就現在縮放；沒有新的就回傳上一張縮好的（畫面沒變時 WGC 不送）。
        只能從單一執行緒呼叫（現在 screencap 都在主迴圈的執行緒）：wgc_frame 在鎖外寫，
        兩個執行緒同時進來時，沒搶到 wgc_raw 的那個會拿到上一張舊畫面"""
        with self.wgc_lock:
            raw, self.wgc_raw = self.wgc_raw, None
        if raw is not None:
            crop, m, size = raw
            self.wgc_frame = cv2.warpAffine(crop, m, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                            borderMode=cv2.BORDER_REPLICATE)
        return self.wgc_frame

    def _wgc_grab(self):
        """WGC 最新一張畫面；開不起來就回傳 None（改用 PrintWindow）。
        畫面沒變時 WGC 不會送新的，所以留著最後一張用"""
        if self.wgc_failed:
            return None
        if self.wgc is None or self.wgc[0] != self.top:
            self._wgc_stop()
            try:
                self._wgc_start()
            except Exception as e:
                self.wgc_failed = True
                print(f"[win ] Windows Graphics Capture 開不起來，改用 PrintWindow（遊戲畫面可能會抽動）：{e}")
                return None
            print("[win ] 用 Windows Graphics Capture 截圖")
        t0 = time.time()
        while True:
            img = self._wgc_scale()
            if img is not None:
                return img
            if time.time() - t0 > 3:
                self._wgc_stop()
                self.wgc_failed = True
                print("[win ] Windows Graphics Capture 3 秒都沒送畫面來，改用 PrintWindow（遊戲畫面可能會抽動）")
                return None
            time.sleep(0.02)

    def screencap(self):
        self._hwnd()
        if self.u.IsIconic(self.top):
            raise Minimized("遊戲視窗被最小化了：最小化時抓不到畫面（被其他視窗蓋住沒關係）")
        if self.fit is not None:
            self._fit()
        cw, ch = self._client()
        if cw < 100 or ch < 100:
            raise RuntimeError("遊戲視窗太小")
        img = self._wgc_grab()
        if img is not None:
            if img.shape[:2] != (ch, cw):  # 視窗剛改大小：等下一張
                raise RuntimeError("遊戲視窗大小在變，稍後再試")
            self.surf = None  # WGC 截圖就是視窗內容區座標，點擊不用換算
            if img.max() < 8:
                raise RuntimeError("擷取到全黑畫面（遊戲還在載入，或視窗被最小化）")
            return img.copy()
        now = time.time()
        if self.surf is None or self.surf_client != (cw, ch) or now - self.surf_t > 30:
            surf = self._probe(cw, ch)
            if surf is None and (self.surf is None or self.surf_client != (cw, ch)):
                raise RuntimeError("量不到遊戲畫面大小（畫面全黑或正在轉場），稍後再試")
            if surf is not None:
                if surf != self.surf:
                    print(f"[win ] 遊戲視窗 {cw}×{ch}，畫面實際大小 {surf[0]}×{surf[1]}")
                self.surf = surf
            self.surf_client, self.surf_t = (cw, ch), now
        img = self._grab(*self.surf).copy()
        if img.max() < 8:
            raise RuntimeError("擷取到全黑畫面（遊戲還在載入，或視窗被最小化）")
        return img

    def diag(self):
        """點擊沒作用時印出來，找原因用：游標在哪、遊戲是不是前景、視窗位置"""
        c, W, u = self.c, self.W, self.u
        p, r = W.POINT(), W.RECT()
        u.GetCursorPos(c.byref(p))
        u.GetWindowRect(self.game, c.byref(r))
        return (f"（游標 {p.x},{p.y}；遊戲視窗 {r.left},{r.top}~{r.right},{r.bottom}；"
                f"遊戲在前景: {u.GetForegroundWindow() == self.top}）")

    def tap(self, x, y):
        u, h = self.u, self._hwnd()
        cw, ch = self._client()
        if self.surf:  # (x, y) 是截圖（繪圖面）座標，換回視窗座標
            x, y = x * cw / self.surf[0], y * ch / self.surf[1]
        # 2026-12-03 實測：從工作列把遊戲叫到前景再切走後，按在「跟上一下完全相同的位置」會沒反應
        # （看起來點到左上角、整場選不到卡），按在旁邊幾像素就點得到、之後也恢復正常；只先移到旁邊再按回原位沒用。
        # 選卡位置每次都一樣，所以每下加 ±3 像素的隨機偏移，且一定跟上一下不同（上一下可能是上一個程序點的，所以用隨機）
        while True:
            jx, jy = random.randint(-3, 3), random.randint(-3, 3)
            nx, ny = min(max(int(x) + jx, 0), cw - 1), min(max(int(y) + jy, 0), ch - 1)
            if (nx, ny) != self.last_tap:
                break
        x, y = self.last_tap = nx, ny
        # 要送給 CROSVM_1（送給裡面的 subWin 沒反應）。遊戲被別的視窗蓋住後，點擊會跑到左上角
        # （使用者點一下遊戲視窗就恢復），所以先送一組「視窗被點擊啟用」的訊息，不會真的拉到最前面。
        u.PostMessageW(self.top, 0x001C, 1, 0)   # WM_ACTIVATEAPP
        u.PostMessageW(self.top, 0x0086, 1, 0)   # WM_NCACTIVATE
        u.PostMessageW(self.top, 0x0006, 2, 0)   # WM_ACTIVATE（WA_CLICKACTIVE）
        u.PostMessageW(h, 0x0007, 0, 0)          # WM_SETFOCUS
        time.sleep(0.08)
        lp = (y << 16) | x
        u.PostMessageW(h, 0x0200, 0, lp)  # WM_MOUSEMOVE
        time.sleep(0.03)
        u.PostMessageW(h, 0x0201, 1, lp)  # WM_LBUTTONDOWN（MK_LBUTTON）
        time.sleep(0.06)
        u.PostMessageW(h, 0x0202, 0, lp)  # WM_LBUTTONUP

    def swipe(self, x0, y0, x1, y1, dur=0.5, hold=0.15):
        """按住拖曳（捲動文字框用）；座標同 tap 是截圖座標。hold = 放開前停幾秒（作坊頁要 0.5 才完全不會再滑）"""
        u, h = self.u, self._hwnd()
        cw, ch = self._client()
        if self.surf:
            k = (cw / self.surf[0], ch / self.surf[1])
            x0, y0, x1, y1 = x0 * k[0], y0 * k[1], x1 * k[0], y1 * k[1]
        u.PostMessageW(self.top, 0x001C, 1, 0)
        u.PostMessageW(self.top, 0x0086, 1, 0)
        u.PostMessageW(self.top, 0x0006, 2, 0)
        u.PostMessageW(h, 0x0007, 0, 0)
        time.sleep(0.08)
        n = 12
        pts = [(int(x0 + (x1 - x0) * i / n), int(y0 + (y1 - y0) * i / n)) for i in range(n + 1)]
        u.PostMessageW(h, 0x0200, 0, (pts[0][1] << 16) | pts[0][0])
        u.PostMessageW(h, 0x0201, 1, (pts[0][1] << 16) | pts[0][0])
        for x, y in pts[1:]:
            time.sleep(dur / n)
            u.PostMessageW(h, 0x0200, 1, (y << 16) | x)  # WM_MOUSEMOVE（按著左鍵）
        time.sleep(hold)  # 停一下再放開，不然會變成甩動慣性捲很遠
        u.PostMessageW(h, 0x0202, 0, (pts[-1][1] << 16) | pts[-1][0])


def check_resolution(notify):
    """遊戲的「螢幕解析度」太低就通知：視窗放再大也沒有更多細節，技能卡會認不出來。
    從 Google Play 遊戲的紀錄檔讀（adlog），在背景跑；遊戲剛開時可能還沒寫，等一下再讀，讀不到就算了"""
    def work():
        import adlog
        try:
            for _ in range(6):
                log = adlog.AdLog()
                log.read_scale()
                if log.size:
                    w, h = log.size
                    if w <= LOW_RES_W:
                        notify("忍者喵喵：螢幕解析度過低",
                               f"目前為 {w}×{h}，技能卡可能無法辨識。請在 Google Play 遊戲選單改為 608×1080 以上")
                    return
                time.sleep(10)
        except Exception as e:
            print(f"[warn] 讀取遊戲的螢幕解析度失敗：{e}")
    import threading
    threading.Thread(target=work, daemon=True).start()


def make_device(cfg):
    """Google Play 遊戲電腦版視窗（雷電模擬器 + ADB 的版本 2026-12-09 刪掉了）"""
    print("[init] 截圖/點擊方式：Google Play 遊戲視窗（背景截圖 + 背景點擊）")
    return Window(cfg.get("win_title") or "忍者喵喵")


DEVICE_KEYS = ("win_title",)


# ---------- 辨識 ----------
def match(screen, tpl, region=None, scales=(0.9, 0.95, 1.0, 1.05, 1.1)):
    """多尺度樣板比對，回傳 (分數, 中心x, 中心y)，座標為 screen 座標"""
    x0, y0 = 0, 0
    if region:
        x0, y0, x1, y1 = region
        screen = screen[y0:y1, x0:x1]
    best = (-1, 0, 0)
    for s in scales:
        t = cv2.resize(tpl, None, fx=s, fy=s)
        if t.shape[0] > screen.shape[0] or t.shape[1] > screen.shape[1]:
            continue
        r = cv2.matchTemplate(screen, t, cv2.TM_CCOEFF_NORMED)
        _, v, _, loc = cv2.minMaxLoc(r)
        if v > best[0]:
            best = (v, x0 + loc[0] + t.shape[1] / 2, y0 + loc[1] + t.shape[0] / 2)
    return best


_mask = np.zeros((NORM, NORM), np.uint8)
cv2.circle(_mask, (NORM // 2, NORM // 2), int(NORM * 0.40), 255, -1)


_disc = np.zeros((2 * ICON_R, 2 * ICON_R), np.uint8)  # 卡片圖示的淺灰圓底範圍
cv2.circle(_disc, (ICON_R, ICON_R), int(ICON_R * .70), 255, -1)


def norm_icon(img):
    """把圖示縮成固定大小，只取中間圓形區域的像素，去平均值後正規化成單位向量"""
    i = cv2.resize(img, (NORM, NORM), interpolation=cv2.INTER_AREA)
    v = i[_mask > 0].astype(np.float32).ravel()
    v -= v.mean()
    return v / (np.linalg.norm(v) + 1e-6)


def similarity(a, b):
    return float(np.dot(a, b))


def load_library():
    lib = []
    for p in localdata.icon_files() + localdata.icon_files(ULT):
        name = p.stem.split("_")[0]
        img = imread(p)
        if img is not None:
            lib.append((name, norm_icon(img)))
    return lib


def identify(icon, lib):
    n = norm_icon(icon)
    best = ("?", -1.0)
    for name, ref in lib:
        v = similarity(n, ref)
        if v > best[1]:
            best = (name, v)
    return best


def save_unknown(icon, card=None):
    """存沒見過的圖示到 local/skills/_unknown/，整張卡片(含名稱說明)另存到 _unknown/cards/ 方便你看是什麼技能"""
    (UNKNOWN_DIR / "cards").mkdir(parents=True, exist_ok=True)
    n = norm_icon(icon)
    for p in UNKNOWN_DIR.glob("*.png"):  # 已經存過就不重複存
        old = imread(p)
        if old is not None and similarity(n, norm_icon(old)) > 0.85:
            return p
    p = UNKNOWN_DIR / f"unknown_{int(time.time() * 1000)}.png"
    imwrite(p, icon)
    if card is not None:
        imwrite(UNKNOWN_DIR / "cards" / p.name, card)
    return p


_TITLE_TREE = []


def title_family(title, ult=False):
    """技能樹找不到的卡，用標題當系列名（= skills/ 的圖示檔名）。去掉括號（大招卡「天照」）和空白；
    太短、有不能當檔名的字、或不是中文/英文字母開頭（OCR 讀到雜訊）就回傳 None。
    英文開頭的要至少 4 個英文字母，轉成小寫；ult = 卡面是角色大招卡，才跟 _ult 裡已有的名稱比（_known_ult_name）
    （2026-12-17 新角色的大招卡標題是英文「Shower of holy light」，以前只收中文開頭，沒記成大招）"""
    t = re.sub(r"[\s「」『』【】]", "", title or "")
    if len(t) < 2 or re.search(r'[\\/:*?"<>|_]', t):
        return None
    if re.match(r"[一-鿿]", t):
        return t
    if not re.match(r"[A-Za-z]", t) or len(re.findall(r"[A-Za-z]", t)) < 4:
        return None
    # 英文標題一律小寫：OCR 每次大小寫、空白位置不一樣（「Shower ofholy」「Showerof holy」「Shower of Holy」），
    # 先跟 _ult 裡已有的英文名稱比，夠像就用那個名稱，免得同一張大招卡分成好幾個系列
    t = t.lower()
    spaced = bool(re.search(r"[A-Za-z]\s+[A-Za-z]", title))
    known = _known_ult_name(t, fuzzy=not spaced) if ult else None
    if known:
        return known
    # 新的名稱：原標題要有空白分開的英文單字，OCR 把中文讀成的英文雜訊（「IIIl」）不收，進 _unknown 之後還能修正
    return t if spaced else None


ULT_NAME_SIM = 0.85  # 標題沒讀到空白時，跟 _ult 裡已有名稱（都轉小寫）的相似度到這個就算同一個大招
ULT_PREFIX_MIN = 8   # 標題第二行被頭像擋住只讀到一半（「Showerofholy」對「showerofholyli」）：前綴相同至少這麼多字才算同一個


def _known_ult_name(t, fuzzy=False):
    """_ult 裡跟英文標題 t（小寫）同一個的已有英文名稱（照檔名原本的大小寫），沒有回 None。
    一樣（不分大小寫）或其中一個是另一個的前綴（至少 ULT_PREFIX_MIN 字）才算；fuzzy（標題沒讀到空白，OCR 讀得亂）
    再用相似度 ULT_NAME_SIM 比。讀得完整的標題不用相似度：holynight 對 holylight 也有 0.89，會把不同角色的大招合在一起"""
    import difflib
    try:
        names = {f.stem.split("_")[0] for f in localdata.icon_files(ULT)}
    except OSError:
        return None
    names = [n for n in names if re.match(r"[A-Za-z]", n)]
    for n in names:
        lo = n.lower()
        if lo == t or (min(len(lo), len(t)) >= ULT_PREFIX_MIN and (lo.startswith(t) or t.startswith(lo))):
            return n
    if not fuzzy:
        return None
    best, sc = None, 0.0
    for n in names:
        v = difflib.SequenceMatcher(None, t, n.lower()).ratio()
        if v > sc:
            best, sc = n, v
    return best if sc >= ULT_NAME_SIM else None


def _existing_ult_name(title):
    """_ult 裡跟標題對得上的已有大招名稱，沒有回 None（用來判斷這張大招卡是不是已收錄的大招，
    例如發白光時補一張參考圖；還沒收錄的新大招要等選完確認右側真的出現大招按鈕才收錄）"""
    t = re.sub(r'[\s「」『』【】\\/:*?"<>|_]', "", title or "")
    if len(t) < 2:
        return None
    if re.match(r"[一-鿿]", t):
        try:
            names = {f.stem.split("_")[0] for f in localdata.icon_files(ULT)}
        except OSError:
            return None
        return t if t in names else None
    if re.match(r"[A-Za-z]", t) and len(re.findall(r"[A-Za-z]", t)) >= 4:
        spaced = bool(re.search(r"[A-Za-z]\s+[A-Za-z]", title or ""))
        return _known_ult_name(t.lower(), fuzzy=not spaced)
    return None


def _ult_confirm_name(title, cid=""):
    """選卡後已確認右側出現大招按鈕，決定要存進 local/skills/_ult/ 的大招名稱（不含底線）"""
    t = re.sub(r'[\s「」『』【】\\/:*?"<>|_]', "", title or "")
    if len(t) >= 2 and re.match(r"[一-鿿]", t):
        return t
    if re.match(r"[A-Za-z]", t) and len(re.findall(r"[A-Za-z]", t)) >= 4:
        lo = t.lower()
        spaced = bool(re.search(r"[A-Za-z]\s+[A-Za-z]", title or ""))
        return _known_ult_name(lo, fuzzy=not spaced) or lo
    return f"ult-{cid}" if cid else f"ult-{int(time.time() * 1000)}"


def confirm_ult_icon(pending, det):
    """右側已確認出現角色大招按鈕：把圖示存進 local/skills/_ult/、加入圖示庫、更新卡片資料庫裡的 ?unknown 系列"""
    fam = _ult_confirm_name(pending.get("title", ""), pending.get("cid", ""))
    p = localdata.new_icon_path(fam, ULT)
    imwrite(p, pending["icon"])
    try:
        import brain
        brain.ULT_FAMILIES.reset()
    except Exception:
        pass
    if det is not None:
        ref = (fam, norm_icon(pending["icon"]))
        det.lib.append(ref)
        det.bar_lib.append(ref)
        if det.db is not None:
            det.db.reload_if_changed()
            cid = pending.get("cid") or ""
            if cid in det.db.data and det.db.data[cid]["family"].startswith("?"):
                det.db.data[cid]["family"] = fam
                det.db._node_cache = {}
                det.db.save()
            det.db.refresh_families(identify, det.lib, det.cfg["icon_threshold"])
    print(f"[new ] 選卡後確認右側出現角色大招，已將「{fam}」收錄為角色大招（{p.relative_to(ROOT)}）")
    return fam, p


def is_ult_card(card):
    """卡面是不是角色大招卡（亮粉紫，cards.is_ult_card）"""
    try:
        import cards as cardsmod
        return cardsmod.is_ult_card(card)
    except Exception as e:
        print(f"[warn] 判斷角色大招卡失敗：{e}")
        return False


def half_open(card):
    """卡片還在彈出動畫、被壓扁（cards.half_open）"""
    try:
        import cards as cardsmod
        return cardsmod.half_open(card)
    except Exception as e:
        print(f"[warn] 判斷卡片有沒有展開失敗：{e}")
        return False


def family_by_title(c, det, tree=None, save=True):
    """圖示認不出來時用卡片標題對技能樹找系列（tree.family_by_title）。找到就把這張圖示存成
    skills/系列_N.png、加進圖示庫，下次直接認得（例：電腦版截的月光線圖示大小不同，相似度 0.598 差一點沒到門檻）。
    卡面暗紫的合成/進化卡（cards.is_evolve_card）圖示是卡片自己的，存成節點名稱（skills/火焰苦無.png，
    跟 陽電磁砲、雙颱風 一樣），不能當系列的參考圖。藍灰的合成卡不一定：風暴奇點用自己的圖示、光線亂射用太陽光線的，
    分不出來就照 tree.family_by_title 不認、存 _unknown。遁術的跨系列卡（tree.own_icon）圖示也是卡片自己的。
    技能樹完全對不到的標題，用標題當名稱（title_family）；卡面是角色大招卡的存到 skills/_ult/，就記成大招了。
    save = False：圖示不能當參考圖（壓扁的半成品，cards.half_open），只認系列不存，路徑回 None。
    回傳 (系列名 或 None, 圖示檔路徑, kind)；kind = "tree" 技能樹的系列、"own" 合成卡自己的圖示、"title" 標題當名稱"""
    try:
        import tree as treemod
        if tree is None:  # 關掉「追蹤這場狀態」時沒有現成的技能樹
            if not _TITLE_TREE:
                _TITLE_TREE.append(treemod.load())
            tree = _TITLE_TREE[0]
        if tree is None:
            return None, None, None
        import cards as cardsmod
        title = cardsmod.ocr_title(c["card"])
        ult = False
        nid = tree.match_card("", title)[0] if title and not re.match(r"^獲?得", title) else None
        node = tree.nodes.get(nid)
        if node is not None and cardsmod.is_evolve_card(c["card"]):
            # 例：「火焰苦無」技能樹只寫 +[點燃]效果，看不出是合成卡，但卡面是暗紫、圖示是火焰苦無，
            # 同一畫面別張苦無卡還是原本的苦無圖示（2026-12-08 曾被存成 苦無_2.png）
            fam, kind = title_family(node.name), "own"
        elif tree.own_icon(title):
            # 遁術的跨系列卡（水遁術磨煉、秘遁術增幅）：圖示是卡片自己的，資料庫裡有名稱就沿用。
            # 圖示會動，同一張卡只有 0.54～0.85 像，所以會存好幾張（_2、_3）
            fam, kind = (det.db.own_family(nid, tree) if det.db is not None else None) or title_family(node.name), "own"
        else:
            fam = tree.family_by_title(title)
            kind = "tree" if fam else None
            # 技能樹完全對不到這個標題（例：屏障被打壞才出現的「緊急屏障修復」）：標題本身當系列名，
            # 下次圖示就認得、資料庫也不會掛著 ?unknown。對得到節點但 family_by_title 故意不認的
            # （藍灰的合成卡、跨系列卡、好幾個系列同名的卡）照舊存到 _unknown，免得存成錯的系列。
            # 卡面判為角色大招卡的先標記 c["ult"] = True 作打分與施放保底；已收錄在 _ult/ 的補存參考圖，
            # 未收錄的新大招則留到選中後確認右側真的出現大招按鈕才收錄
            if not fam and not re.match(r"^獲?得", title or "") and nid is None:
                ult = is_ult_card(c["card"])
                if ult:
                    c["ult"] = True
                    c["_title"] = title
                    existing = _existing_ult_name(title)
                    fam, kind = (existing, "title") if existing else (None, None)
                else:
                    fam, kind = title_family(title, False), "title"
    except Exception as e:
        print(f"[warn] 用卡片標題找系列失敗：{e}")
        return None, None, None
    if not fam:
        return None, None, None
    if not save:
        return fam, None, kind
    p = localdata.new_icon_path(fam, ULT if kind == "title" and ult else "")
    imwrite(p, c["icon"])
    if p.parent.name == ULT:  # 大招清單最多每秒看一次資料夾，剛存的要馬上算進去
        try:
            import brain
            brain.ULT_FAMILIES.reset()
        except Exception:
            pass
    ref = (fam, norm_icon(c["icon"]))
    det.lib.append(ref)
    det.bar_lib.append(ref)
    return fam, p, kind


TITLE_FIX_MIN = 0.9  # 標題對節點要這麼像才拿來推翻圖示（「跳躍沙異」0.75，寧可不改）


def fix_family_by_title(c, det, tree, title=None):
    """圖示認出的系列跟標題對到的系列不一樣 → 以標題為準，圖示存成那個系列的參考圖（skills/系列_N.png），下次直接認得。
    遊戲「套用造型專屬特效」開著時，角色自帶技能的**部分**卡片換成造型圖示（2026-12-14 p0002：跳躍沙暴變紫玫瑰，
    同系列的增幅沙暴傷害、重量炸彈還是炸彈）。沒到門檻的會走 family_by_title，但造型圖示可能剛好像別的系列
    （同一朵玫瑰在技能欄被認成 隕石 0.60），過了門檻就認錯系列。
    只在資料庫還沒有這張卡（要讀字對節點）時才看，不多花時間。title = 已經讀好的標題（沒給就讀）。
    不改的：tree.family_by_title 故意不認的（合成卡、跨系列卡、同名卡）、暗紫的合成/進化卡（圖示是自己的）、
    圖示名稱就是節點名稱的、標題對節點不夠像的（「獲得X」直接看 X 是不是系列名）。
    改了回傳 (原本的系列, 新系列, 圖示檔路徑)，沒改回傳 None"""
    name = c.get("name") or ""
    if tree is None or name.startswith("?") or half_open(c["card"]):
        return None
    try:
        import cards as cardsmod
        if title is None:
            title = cardsmod.ocr_title(c["card"])
        if not title:
            return None
        fam = tree.family_by_title(title)
        if not fam or fam == name or tree.category_of(fam) == tree.category_of(name):
            return None
        if not re.match(r"^獲?得", title):
            nid, sc = tree.match_card("", title)
            node = tree.nodes.get(nid)
            if node is None or sc < TITLE_FIX_MIN or title_family(node.name) == name:
                return None
        if cardsmod.is_evolve_card(c["card"]):
            return None
    except Exception as e:
        print(f"[warn] 用卡片標題檢查系列失敗：{e}")
        return None
    p = localdata.new_icon_path(fam)
    imwrite(p, c["icon"])
    ref = (fam, norm_icon(c["icon"]))
    det.lib.append(ref)
    det.bar_lib.append(ref)
    c["name"] = fam
    return name, fam, p


LOG = ROOT / "logs" / "picks.csv"


LOG_HEADER = "time,run,card1,card2,card3,chosen,picked_by,id1,id2,id3,chosen_id"


def log_pick(run_id, cards, i, picked_by):
    """i = 選了第幾張（None = 沒選）"""
    LOG.parent.mkdir(exist_ok=True)
    new = not LOG.exists()
    with open(LOG, "a", encoding="utf-8-sig", newline="") as f:
        if new:
            f.write(LOG_HEADER + chr(10))
        names = [c["name"] for c in cards] + [""] * (3 - len(cards))
        ids = [c.get("id", "") for c in cards] + [""] * (3 - len(cards))
        chosen = cards[i] if i is not None else {}
        f.write(",".join([time.strftime("%Y-%m-%d %H:%M:%S"), run_id, *names, chosen.get("name", ""), picked_by,
                          *ids, chosen.get("id", "")]) + chr(10))


MIRROR_LOG = ROOT / "logs" / "mirror_picks.csv"
MIRROR_HEADER = "time,run,element,card1,card2,card3,card4,chosen1,chosen2,id1,id2,id3,id4,score1,score2,score3,score4"


def log_mirror_pick(run_id, element, cards, chosen, scores=None):
    """陰陽之鏡的選卡紀錄（跟任務的 picks.csv 分開：一次 4 選 2，欄位不一樣；卡片 id 是同一個資料庫的）。
    scores = 每張卡的分數（第一輪、還沒選任何一張時打的；沒有技能樹資料時空白）"""
    MIRROR_LOG.parent.mkdir(exist_ok=True)
    new = not MIRROR_LOG.exists()
    with open(MIRROR_LOG, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
        if new:
            f.write(MIRROR_HEADER + chr(10))
        names = [c["name"] for c in cards] + [""] * (4 - len(cards))
        ids = [c.get("id") or "" for c in cards] + [""] * (4 - len(cards))
        ch = [cards[i]["name"] for i in chosen] + [""] * (2 - len(chosen))
        sc = [f"{v:.2f}" for v in scores or []] + [""] * (4 - len(scores or []))
        f.write(",".join([time.strftime("%Y-%m-%d %H:%M:%S"), run_id, element or "", *names, *ch, *ids, *sc]) + chr(10))


class MirrorPicker:
    """陰陽之鏡 4 選 2：卡片停住 → 認卡（跟任務同一個卡片資料庫）→ 打分挑兩張 → 一次點一張（點了有綠框）→ 兩張都選好按確認。
    一組卡只決定一次；點擊沒作用（綠框一直不對）點太多次就停手通知。
    再點一下是取消，所以點完要等那張的綠框變了才做下一步，等太久沒變才補點：2026-12-23 有一次綠框太晚出現
    （推測，見 screens.md），以前固定隔 0.5 秒就補點，把剛選好的卡又取消，來回點滿 12 下"""
    SETTLE = 0.25   # 比較至少隔這麼久的兩張截圖，卡片幾乎一樣才算停住
    TAP_GAP = 0.5   # 兩次點擊至少隔這麼久（Google Play 版 0.15 秒內連點兩下會吃不到）
    MAX_TAPS = 12
    # 點了沒反應時，第 1、2、3… 次各等幾秒才補點：越等越久，遊戲慢到幾秒才反應也不會一直選了又取消
    RETAP_WAITS = (2.0, 3.0, 5.0, 5.0)
    MAX_MISS = 4    # 連續這麼多次等到逾時都沒反應（約 15 秒）就停手
    SLOW_LOG = 1.0  # 點完超過這麼多秒才看到反應就寫日誌（實機平常不到 1 秒）
    PROGRESS_TH = 2.0  # 進度字「1/3」差這麼多就是換了一組卡（同一組 0、換一組 ≥ 4.3）

    def __init__(self):
        self.sig, self.sig_t = None, 0.0
        self.half_t = self.half_seen = 0.0  # 從什麼時候開始等壓扁的卡展開、最後一次看到壓扁的（見 step）
        self.offer = None      # 這組卡的 {sig, prog, cards, want, taps, aim, late, miss}
        self.tap_t = 0.0
        self.warned = False

    @staticmethod
    def _sig(s):
        # 只看卡片裡面（選了會在外框加綠色，不能算成換了一組卡）
        boxes = mirror.card_boxes(s)
        if not boxes:
            return np.zeros((60, 1), np.float32)
        parts = [cv2.resize(cv2.cvtColor(s[1300:2000, x0 + 30:x1 - 30], cv2.COLOR_BGR2GRAY), (24, 60),
                            interpolation=cv2.INTER_AREA) for x0, x1 in boxes]
        return np.hstack(parts).astype(np.float32)

    def step(self, dev, det, res, raw, cfg, rs, br, brainmod, run_id, element, ult=None):
        """res = Detector.analyze 的結果（res["s"] 是縮成寬 1440 的畫面），raw = 原始截圖（點擊要用它的比例）"""
        s = res["s"]
        self.k = raw.shape[1] / BASE_W
        now = time.time()
        sig, prog = self._sig(s), mirror.progress_sig(s)
        # 同一組卡：卡片一樣、進度字也一樣（技能快拿完時連兩組卡可能只差等級數字，要靠「1/3」→「2/3」分辨）
        if self.offer is not None and sig.shape == self.offer["sig"].shape and \
                float(np.abs(sig - self.offer["sig"]).mean()) < cfg.get("settle_diff", 3) and \
                float(np.abs(prog - self.offer["prog"]).mean()) < self.PROGRESS_TH:
            return self._tap_next(dev, s, cfg)
        # 新的一組卡：等停住（跟 0.25 秒前那張比）
        if self.sig is None or now - self.sig_t >= self.SETTLE:
            stable = self.sig is not None and sig.shape == self.sig.shape and \
                float(np.abs(sig - self.sig).mean()) < cfg.get("settle_diff", 3)
            self.sig, self.sig_t = sig, now
            if not stable:
                return
        else:
            return
        # 彈出動畫中壓扁的卡也可能連續兩張一樣（同任務的選卡）：認不出圖示又壓扁的再等，最多 HALF_WAIT 秒
        if any(half_open(c["card"]) and identify(c["icon"], det.lib)[1] < det.cfg["icon_threshold"]
               for c in mirror.crop_cards(s, ICON_R)):
            if now - self.half_seen > 1.5:   # 隔這麼久沒看到 = 換了一組卡，重新計時
                self.half_t = now
            self.half_seen = now
            if now - self.half_t < HALF_WAIT:
                return
        cards = self._read(s, det, rs)
        want, msg, scores = self._choose(cards, cfg, rs, br, brainmod)
        self.offer = {"sig": sig, "prog": prog, "cards": cards, "want": want, "taps": 0,
                      "aim": None, "late": 0, "miss": 0}  # aim = 上一下點的（第幾張, 點之前有沒有選中），late／miss = 總共／連續等到逾時幾次
        self.warned = False  # 新的一組卡：點不動的話要再通知
        print(f"[pick] 陰陽之鏡 {msg} → 選 {'、'.join(cards[i]['label'] for i in want)}")
        log_mirror_pick(run_id, element, cards, want, scores)
        had_ult = bool(rs is not None and rs.has_ult)
        if rs is not None:
            before = rs.snapshot() if rs.active else None
            rs.on_offer(cards)
            for i in want:
                rs.on_pick(cards, i, "auto", "mirror", before, scores)
                before = None
        if ult is not None and rs is not None and rs.active and not had_ult and ult.taps == 0 and not ult.done:
            for i in want:
                if cards[i].get("ult") and cards[i]["name"] not in brainmod.ULT_FAMILIES \
                        and not half_open(cards[i]["card"]):
                    ult.expect_confirm(cards[i])
        self._tap_next(dev, s, cfg)

    def _read(self, s, det, rs):
        db = det.db
        if db is not None:
            db.reload_if_changed()
        tree = rs.tree if rs is not None else None
        out = []
        for c in mirror.crop_cards(s, ICON_R):
            name, score = identify(c["icon"], det.lib)
            c.update(name=name if score >= det.cfg["icon_threshold"] else "?", score=score)
            if c["name"] == "?":
                half = half_open(c["card"])
                fam, p, _ = family_by_title(c, det, tree, save=not half)
                if half:
                    c["name"] = fam or "?"
                    print(f"[new ] 陰陽之鏡：卡片還沒完全展開，{f'用標題認成 {fam}，' if fam else ''}圖示不存")
                elif fam:
                    c["name"] = fam
                    print(f"[new ] 陰陽之鏡：圖示沒認出來（{score:.2f}），用標題認成 {fam}，圖示存成 {p.relative_to(ROOT)}")
                else:
                    p = save_unknown(c["icon"], c["card"])
                    c["name"] = "?" + p.stem
                    if c.get("ult"):
                        print(f"[new ] 陰陽之鏡：偵測到未收錄的角色大招卡「{c.get('_title') or p.stem}」，"
                              f"先以大招打分；選中後將確認右側出現大招按鈕再收錄")
            found = None
            if db is not None and tree is not None and not c["name"].startswith("?"):
                try:  # 資料庫沒有（同系列找不到）的卡才讀標題看圖示有沒有認錯系列（造型圖示，見 fix_family_by_title）
                    found = db.lookup(c["card"], c["name"])
                    fix = None if found[0] else fix_family_by_title(c, det, tree)
                    if fix:
                        found = None
                        print(f"[new ] 陰陽之鏡：圖示認成 {fix[0]}（{score:.2f}），標題是 {fix[1]} 系列 → 改成 {fix[1]}，"
                              f"圖示存成 {fix[2].relative_to(ROOT)}")
                except Exception as e:
                    found = None
                    print(f"[warn] 陰陽之鏡卡片查詢失敗：{e}")
            try:
                cid, new = db.observe(c["card"], c["name"], c["icon"], found=found, tree=tree) if db is not None else (None, False)
            except Exception as e:
                cid, new = None, False
                print(f"[warn] 陰陽之鏡卡片存檔失敗：{e}")
            c["id"] = cid or ""
            c["new"] = new  # 第一次出現：節點是讀字對的，on_offer 不拿來修正開場技能（任務那邊點完才存，出卡時本來就沒 id）
            c["node"] = None
            if cid and tree is not None:
                c["node"] = rs.node_of(c)  # 月光折射：之1 選過了就是之2
            c["label"] = brainmod_label(tree, c, db)
            if new:
                print(f"[card] 陰陽之鏡新卡片 {cid}：{c['label']}")
            out.append(c)
        return out

    @staticmethod
    def _choose(cards, cfg, rs, br, brainmod):
        n = min(2, len(cards))  # 技能剩不多時只出 2 張（就兩張都選）
        if br is not None and rs is not None:
            br.refresh(cfg)
            if rs.active:
                want, out = br.choose_many(cards, rs.state, n, rs.start_guess(), rs.stage, rs.own())
            else:
                import tree as treemod
                want, out = br.choose_many(cards, treemod.TreeState(rs.tree, cfg.get("skill_levels") or {}), n)
            return want, "依局面 " + brainmod.explain(out, [c["label"] for c in cards]), [o[0] for o in out]
        # 沒有技能樹：照面板的優先順序（排越前越先），沒排的照畫面順序，「不要」的最後
        pri, avoid = list(cfg.get("priority", [])), set(cfg.get("avoid", []))
        rank = lambda i: (cards[i]["name"] in avoid,
                          pri.index(cards[i]["name"]) if cards[i]["name"] in pri else len(pri), i)
        order = sorted(range(len(cards)), key=rank)
        return order[:n], "沒有技能樹資料，照優先順序：" + " / ".join(c["label"] for c in cards), []

    def _tap_next(self, dev, s, cfg):
        """照綠框補點：該選沒選、不該選卻選了的點一下；都對了就按確認。上一下還沒看到反應就先等"""
        o = self.offer
        waited = time.time() - self.tap_t
        if waited < self.TAP_GAP:
            return
        sel = mirror.picked(s)
        if len(sel) != len(o["cards"]):  # 畫面正在換（卡片數不同），等下一張
            return
        wrong = [i for i in range(len(sel)) if sel[i] != (i in o["want"])]
        if o["aim"] is not None:
            i, was = o["aim"]
            what = "確認" if i is None else f"第 {i + 1} 張卡"
            if (not wrong) if i is None else sel[i] == was:  # 還沒反應（按確認後同一組卡還在、綠框也都對）
                if waited < self.RETAP_WAITS[min(o["late"], len(self.RETAP_WAITS) - 1)]:
                    return
                o["late"] += 1
                o["miss"] += 1
                print(f"[鏡  ] 點了{what}，{waited:.1f} 秒沒反應")
            else:
                o["miss"] = 0
                if i is not None and waited >= self.SLOW_LOG:
                    print(f"[鏡  ] 點了{what}，{waited:.1f} 秒後才有反應（遊戲反應較慢）")
            o["aim"] = None
        if o["miss"] >= self.MAX_MISS or o["taps"] >= self.MAX_TAPS:
            if not self.warned:
                self.warned = True
                print("[warn] 陰陽之鏡選卡點了好幾次都沒選好，先停手")
                notify("忍者喵喵：點擊無效", "陰陽之鏡的技能卡點擊多次仍未選取，請手動選擇兩張並按確認，之後會自動繼續")
            return
        x, y = o["cards"][wrong[0]]["center"] if wrong else mirror.CONFIRM
        dev.tap(x * self.k, y * self.k)  # 座標是寬 1440 的，換成原始截圖的
        o["taps"] += 1
        o["aim"] = (wrong[0], sel[wrong[0]]) if wrong else (None, None)
        self.tap_t = time.time()


def brainmod_label(tree, c, db):
    """日誌上的卡名：技能樹節點名稱，對不到用資料庫的標題、再不行用系列名"""
    n = tree.nodes.get(c.get("node") or "") if tree is not None else None
    if n is not None:
        return f"獲得{n.category}" if n.root else n.name
    if c.get("id") and db is not None and c["id"] in db.data:
        return db.label(c["id"])
    return c["name"]


def stats():
    import csv
    from collections import Counter
    if not LOG.exists():
        print("還沒有紀錄")
        return
    seen, picked = Counter(), Counter()
    rows = list(csv.DictReader(open(LOG, encoding="utf-8-sig")))
    for r in rows:
        for k in ("card1", "card2", "card3"):
            seen[r[k]] += 1
        if r["chosen"]:
            picked[r["chosen"]] += 1
    runs = len({r["run"] for r in rows})
    print(f"共 {runs} 次執行、{len(rows)} 次選技能")
    print(f"{'技能':<10}{'出現':>6}{'被選':>6}")
    for name, n in seen.most_common():
        print(f"{name:<10}{n:>6}{picked[name]:>6}")


def hp_bar_ratio(small):
    """畫面最下方紅色血條：取紅色像素最多那一列的比例（技能卡畫面變暗也看得到）"""
    h, w = small.shape[:2]
    hsv = cv2.cvtColor(small[int(h * .96):int(h * .995), int(w * .04):int(w * .95)], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] <= 14) | (hsv[..., 0] >= 170)) & (hsv[..., 1] >= 150) & (hsv[..., 2] >= 50)
    return float(m.mean(1).max())


STAR_POS = [(506, 80), (720, 80), (933, 80)]  # 結算畫面上方三顆星星的中心
STAR_R = 40
RESULT_SETTLE_MAX = 15  # 結算星數一直不穩定時，等滿 result_wait 後最多再等幾秒就定案
RESULT_TAIL_MIN = 3     # 等到上限時，最後連續幾張一樣的星數才算數（不夠就照最近的最少星數）


def settle_stars(star_hist, now, since, wait, check):
    """結算畫面的星數定案。star_hist = 這個結算畫面每張截圖的 [(時間, 星數)]，since = 第一次看到結算的時間。
    回傳 (ready, settled, stars, recent)：ready = 等滿 wait 秒；settled = 星數可以定案；
    stars = 定案的星數（還沒定案時是最近 check 秒內最少的）；recent = 最近 check 秒的星數。
    等到 wait + RESULT_SETTLE_MAX 秒還在變時看「最後一段連續一樣的星數」：星星動畫播完前會讀成 0，
    以前取最近幾張的最少值，[0,0,0,0,0,0,3,3,…,3] 後面 11 張都 3 星還被當成 0 星而停手（2026-12-08 有人反映）。"""
    recent = [n for t_, n in star_hist if now - t_ <= check]
    ready = now - since >= wait
    if len(set(recent)) == 1:
        return ready, ready, recent[0], recent
    if not ready or now - since < wait + RESULT_SETTLE_MAX:
        return ready, False, min(recent), recent
    tail = 1
    while tail < len(star_hist) and star_hist[-1 - tail][1] == star_hist[-1][1]:
        tail += 1
    return True, True, star_hist[-1][1] if tail >= RESULT_TAIL_MIN else min(recent), recent


def gold_stars(s):
    """結算畫面上方三顆星星：回傳 (有星星的格數, 亮金色的格數)（s 為寬 1440 的畫面）。
    只看三個固定位置：以前在整片上方數金色色塊，會把「任務成功!」的字和星星動畫算成星星，
    2 星被當 3 星而繼續下一關。拿到的星星亮金色（比例 0.99），沒拿到的是暗金褐色（亮金 0.00、
    但「金色系」0.99）；大廳和戰鬥畫面這三個位置兩者都 ≈ 0。"""
    hsv = cv2.cvtColor(s[:STAR_POS[0][1] + STAR_R + 1], cv2.COLOR_BGR2HSV)
    hue_ok = (hsv[..., 0] >= 10) & (hsv[..., 0] <= 35)
    any_gold = hue_ok & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 60)
    bright = hue_ok & (hsv[..., 1] >= 150) & (hsv[..., 2] >= 200)
    present = lit = 0
    for x, y in STAR_POS:
        d = np.zeros(hsv.shape[:2], np.uint8)
        cv2.circle(d, (x, y), STAR_R, 1, -1)
        present += float(any_gold[d > 0].mean()) >= 0.6
        lit += float(bright[d > 0].mean()) >= 0.6
    return present, lit


def orange_button(s):
    """畫面下方 20% 的大顆橘色按鈕（結算「確認」、大廳「進入關門」），回傳中心座標或 None"""
    h = s.shape[0]
    y0 = int(h * .8)
    hsv = cv2.cvtColor(s[y0:], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= 10) & (hsv[..., 0] <= 28) & (hsv[..., 1] >= 150) & (hsv[..., 2] >= 200)).astype(np.uint8)
    n, _, st, cen = cv2.connectedComponentsWithStats(m)
    # 按鈕是實心圓角矩形，填滿外框 ≥ 0.78（大廳 0.78–0.80、結算 0.87–0.91）；
    # 橘紅色地圖的地面也會連成一大塊但形狀不規則（0.42–0.47，2026-12-09 第 207 關被當成按鈕，
    # 整場判成不在戰鬥），主畫面「任務」按鈕被 80% 線切到只剩 0.57–0.60
    big = [i for i in range(1, n) if st[i, 4] >= 30000 and st[i, 2] >= 300 and st[i, 3] >= 90
           and st[i, 4] >= 0.68 * st[i, 2] * st[i, 3]]
    if not big:
        return None
    i = max(big, key=lambda j: st[j, 4])
    return float(cen[i][0]), float(cen[i][1] + y0)


def notify(title, msg):
    """Windows 通知 + 嗶聲（不會卡住主迴圈）"""
    print(f"[通知] {title}：{msg}")
    # 放進 PowerShell 的單引號字串：文字裡的單引號要寫兩次（彎的也算引號），出戰組合名稱可能有
    title, msg = (re.sub("(['\u2018-\u201b])", r"\1\1", x) for x in (title, msg))
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$x=$t.GetElementsByTagName('text');"
        f"$x.Item(0).AppendChild($t.CreateTextNode('{title}')) > $null;"
        f"$x.Item(1).AppendChild($t.CreateTextNode('{msg}')) > $null;"
        "$id='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show("
        "[Windows.UI.Notifications.ToastNotification]::new($t))"
    )
    if shutting_down():
        return
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-Command", ps],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
    except Exception as e:
        print(f"[warn] 通知失敗：{e}")

    def beep():
        import winsound
        for _ in range(3):
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            time.sleep(0.6)
    import threading
    threading.Thread(target=beep, daemon=True).start()


def skill_slots(small):
    """右側技能欄的圓形格子數量"""
    h, w = small.shape[:2]
    g = cv2.cvtColor(small[int(h * .2):int(h * .55), int(w * .86):w], cv2.COLOR_BGR2GRAY)
    c = cv2.HoughCircles(cv2.medianBlur(g, 3), cv2.HOUGH_GRADIENT, 1.2, 40,
                         param1=80, param2=25, minRadius=18, maxRadius=34)
    return 0 if c is None else len(c[0])


def ult_skills(cfg):
    """放大招要看的技能（技能樹系列名），照順序找這場技能欄上有的第一個。舊設定只有 ult_slot（看第幾格）就用月光線"""
    v = cfg.get("ult_skills")
    return [s for s in v if s] if isinstance(v, list) else ["月光線"]


class UltTrigger:
    """角色大招一場只能放一次，留到值得的時候（使用者 2026-12-14 定）：
    - 能不能放：這場選到角色大招卡就能放（擁有者 2026-12-28 定，不看按鈕的光環）。程式沒記到選過大招卡就不放
      （你自己選的、程式在戰鬥中途才啟動）
    - 什麼時候放：防壁掉到一半以下（ULT_WALL）→ 馬上放；Boss 在場（看到 WARNING 到 Boss 轉盤／陰陽之鏡這波清光，或最後一波）
      而且指定的技能（射程短的，例如月光線）變灰 = 出手了、怪到近處了 → 放。
      直接偵測怪太不準（電球、紫色地板），改看射程短的技能有沒有出手。技能欄每格亮著時認是哪個技能
      （同一格認到 ULT_SLOT_VOTES 次才算），變灰時就知道是哪個技能在出手；ult_skills 照順序找這場欄上有的第一個。
      整顆灰（正在發射）也算。
      面板「施放時機」選「可施放時立即施放」（ult_timing = now）時不等這些，選到就按。
    - 面板「優先施放的 Boss」（ult_bosses）：這關勾選的 Boss 都出現過才放（hold），兩種施放時機都一樣；
      防壁掉到一半以下照樣馬上放
    - 頭像停穩了才按（ULT_STILL）：滑進來的途中按，停穩後的頭像對不上，會被當成放出去了
    - 按了之後頭像不見 = 放出去了，這場不再按；頭像還在就隔 ULT_RETAP 秒重按，最多 ULT_MAX_TAPS 次。
      判斷放出去了之後又看到同一個頭像 = 判斷錯了，取消、繼續重按"""

    def __init__(self):
        self.streak, self.last = 0, 0.0  # 連續幾張變灰、上次按的時間
        self.ready_streak = 0            # 選到大招卡後連續幾張亮的戰鬥畫面（一張過渡畫面不算）
        self.wall_streak = 0             # 連續幾張防壁低於一半
        self.wall_full = 0.0             # 這次執行看過最滿的防壁血條比例（滿血時依解析度約 0.91 或 1.0）
        self.walls = deque(maxlen=3)     # 最近幾張的防壁讀值：取中位數更新 wall_full，一張特效讀高不算
        self.name_of = lambda mid: mid   # 妖魔編號 → 名稱（日誌用，run() 換成查 Gallery 的）
        self._new_run()

    def _new_run(self):
        self.slot_skill = []  # 每格亮著時認到的技能（投票，依實際偵測到的格數動態擴充）
        self.watch = None  # (技能, 第幾格) / "none" = 欄上沒有 / None = 還不知道
        # 場上幾隻 Boss：看到一次 WARNING +1、出現一次轉盤 −1（陰陽之鏡這波清光的 4 選 2 歸零）。
        # 上一隻還沒打死下一隻就會出現（使用者 2026-12-17），只記有沒有的話，第一個轉盤就把第二隻也當成打倒了
        self.bosses = 0
        # 這場出現過幾隻、倒了幾隻 Boss：第 n 隻 = 「?」由左到右第 n 隻有 BOSS 標籤的（擁有者 2026-12-23）
        self.came = self.down = 0
        self.final_s, self.upd_t = 0.0, None  # 最後一波打了幾秒（選卡、暫停不算）、上次 update 的時間
        self.warn_t = float("-inf")  # 上次看到 WARNING 的時間
        self.wheel_t = float("-inf")  # 上次看到轉盤的時間：同一個轉盤會連續好幾張，只扣一次
        self.taps, self.off, self.done = 0, 0, False  # 這場按了幾次、按了之後連續幾張頭像不見、這場放完了
        self.face = None  # 按的那一刻按鈕位置的畫面（ult_face）；那時按鈕還沒出現或沒停穩就是 None
        self.loc = UltLocator()  # 右側技能欄格數與兩層動態大招位置追蹤
        self.rest_pos = None  # 上次判定停穩時的中心
        self.tap_pos = None   # 這次決定施放時要點的中心（1440 寬座標）
        self.rest, self.rest_t = None, 0.0  # 按鈕位置最近一次變了之後的畫面、從什麼時候開始沒再變（看停穩了沒）
        self.ready_t = 0.0  # ready_streak 從什麼時候開始算
        self.gone, self.back = False, 0  # done 是因為頭像不見、之後連續幾張又看到同一個頭像
        self.pending = None  # 待確認右側出現大招按鈕的新大招卡（expect_confirm）
        self.said = set()  # 這場說過的日誌（每種一次）

    def expect_confirm(self, card):
        """選中一張卡面判為角色大招、但還未收錄進 _ult/ 的卡：等回到戰鬥畫面確認右側是否出現靜態圓盤"""
        if self.pending is not None:
            return
        self.pending = {
            "icon": card["icon"].copy(),
            "cid": card.get("id", ""),
            "title": card.get("_title") or "",
            "hits": 0,
            "hit_pos": None,
            "bright_frames": 0,
            "bright_t0": None,
        }

    def _confirm_safely(self, det):
        """呼叫 confirm_ult_icon 並保護主迴圈不受檔案鎖或 I/O 例外影響"""
        p = self.pending
        if p is None:
            return
        try:
            confirm_ult_icon(p, det)
        except Exception as e:
            print(f"[warn] 收錄角色大招圖示失敗：{e}")
        finally:
            self.pending = None

    def _check_confirm(self, bright, rs, det, now):
        """用 UltLocator 層 2 的靜態圓盤差異確認新大招卡是否真的在右側出現大招按鈕"""
        p = self.pending
        if p is None:
            return
        if not self.has_ult(rs):
            self.pending = None
            return
        if not bright or self.loc.pre_bg is None:
            return
        p["bright_frames"] += 1
        if p["bright_t0"] is None:
            p["bright_t0"] = now
        dpos = self.loc.frame_diff_pos
        if dpos is not None:
            hpos = p["hit_pos"]
            if hpos is None or max(abs(dpos[0] - hpos[0]), abs(dpos[1] - hpos[1])) <= ULT_POS_MOVE:
                p["hits"] += 1
                p["hit_pos"] = dpos
            else:
                p["hits"] = 1
                p["hit_pos"] = dpos
            if p["hits"] >= ULT_CONFIRM_HITS:
                self._confirm_safely(det)
        else:
            p["hits"] = 0
            p["hit_pos"] = None
            if p["bright_frames"] >= ULT_CONFIRM_FRAMES and now - p["bright_t0"] >= ULT_CONFIRM_SECS:
                print("[ult ] 選卡後右側未出現角色大招按鈕，取消這張卡的大招認定")
                self.pending = None
                self.ready_streak = 0
                if rs is not None and rs.has_ult and self.taps == 0:
                    rs.has_ult = False

    def observe_bar(self, res, cfg, rs=None, now=None, det=None):
        """auto_ult 關閉時仍持續採樣右側背景，並對待確認的新大招卡完成收錄/取消（不會施放大招）"""
        s = res.get("s")
        if s is None:
            return
        now = time.time() if now is None else now
        bright = res.get("lit", 1.0) >= cfg.get("ult_lit_min", 0.2)
        self.loc.update(s, self.has_ult(rs), bright, self.taps, self.face,
                        self.rest, self.done, self.gone, self.last, now,
                        n_hint=res.get("n_slots"), confirming=self.pending is not None)
        self._check_confirm(bright, rs, det, now)
        if not self.has_ult(rs):
            self.ready_streak = 0

    def pause(self, kind=None, now=None):
        """不是一般戰鬥畫面：kind = 畫面類型（選卡、轉盤、大廳…）。換一場要重新認每格；
        轉盤、陰陽之鏡的 4 選 2 = Boss 被打倒了"""
        self.streak = self.wall_streak = self.ready_streak = 0
        if kind in ("lobby", "result", "fail", "clear"):
            self._new_run()
            return
        if kind == "wheel":
            now = time.time() if now is None else now
            fresh = now - self.wheel_t > WHEEL_GAP
            if fresh:
                self.down += 1
                self.came = max(self.came, self.down)  # 漏看 WARNING 也知道這隻出現過，下一隻才不會數錯
            if self.bosses and fresh:
                self.bosses -= 1
                print("[ult ] Boss 已被擊倒，" + (f"場上還有 {self.bosses} 隻 Boss" if self.bosses
                                                 else "角色大招留到下一隻 Boss"))
            self.wheel_t = now
            return
        if kind == "mcards" and self.bosses:
            # 陰陽之鏡沒有 Boss 轉盤：4 選 2 只在開場和每波清光後出現，清光 = 這波的 Boss 也死了
            self.bosses = 0
            print("[ult ] Boss 已被擊倒，角色大招留到下一隻 Boss")

    @property
    def boss(self):
        """Boss 在場"""
        return self.bosses > 0

    def _say(self, key, msg):
        if key not in self.said:
            self.said.add(key)
            print(f"[ult ] {msg}")

    @staticmethod
    def has_ult(rs):
        """這場選到角色大招卡了。這場結束後（outcome）不算：離開結算的過場可能被判成戰鬥畫面"""
        return rs is not None and rs.active and rs.outcome is None and rs.has_ult

    @staticmethod
    def boss_last_wave(rs):
        """最後一波而且有 Boss（陰陽之鏡、5 的倍數關），給沒看到 WARNING 的時候用：其他任務關的第 20 波只有一般妖魔"""
        if rs is None or not rs.active:
            return False
        wave = (rs.live or {}).get("wave")
        if not wave or wave[0] < wave[1]:
            return False
        stage = rs.where.get("stage") or (rs.stage or {}).get("stage")
        return rs.mode() == "mirror" or (isinstance(stage, int) and stage > 0 and stage % 5 == 0)

    def hold(self, rs, cfg):
        """這關勾選的 Boss（ult_bosses）還有沒出現的 → 回傳還沒出現的編號（大招先留著）；不用留回傳 None。
        兩隻都勾就等兩隻都出現（擁有者 2026-12-28 改，以前先出現的先放）：先出現的多半還在場，一次打兩隻；
        先出現的已經倒了就留給後面那隻。不知道這關有哪些 Boss、勾選的都出現過了都不留"""
        keep = cfg.get("ult_bosses") or []
        ids = rs.boss_ids() if keep and rs is not None else None
        wait = [b for i, b in enumerate(ids or []) if b in keep and i >= self.came]
        if not wait:
            return None
        wave = (rs.live or {}).get("wave")
        if wave and wave[0] >= wave[1] and (not self.boss_last_wave(rs) or self.final_s >= FINAL_WAIT):
            return None  # 勾選的早該出現了（最後一波只有一般妖魔，或開打很久了），是 WARNING 沒認到，別留到最後沒放
        return wait

    def update(self, res, cfg, rs=None, now=None, det=None):
        """一張一般戰鬥畫面（Detector.analyze 的結果）。要放大招時回傳日誌文字（呼叫的人負責點），不放回傳 None"""
        now = time.time() if now is None else now
        slots, lit = res["slots"], res.get("lit", 1.0)
        # 畫面變暗時（WARNING、選卡淡入淡出）不按、也不看頭像還在不在：WARNING 那一刻按的遊戲沒反應，
        # 選卡淡出的暗畫面會被當成「按鈕不見 = 放出去了」，大招整場沒放（2026-12-23 第 362 關）
        bright = lit >= cfg.get("ult_lit_min", 0.2)
        ready = bright and self.has_ult(rs)
        wave = (rs.live or {}).get("wave") if rs is not None else None
        if wave and wave[0] >= wave[1] and self.upd_t is not None:
            self.final_s += min(max(now - self.upd_t, 0.0), 1.0)
        self.upd_t = now
        streak_n = cfg.get("ult_streak", 2)
        asap = cfg.get("ult_timing", "wait") == "now"  # 面板「施放時機」選立即施放：選到大招卡就按
        self.ready_streak = self.ready_streak + 1 if ready else 0
        if self.ready_streak == 1:
            self.ready_t = now
        s = res.get("s")
        has_u = self.has_ult(rs)
        pos, face, shown = (self.loc.update(s, has_u, bright, self.taps, self.face,
                                            self.rest, self.done, self.gone, self.last, now,
                                            n_hint=res.get("n_slots"), confirming=self.pending is not None)
                            if s is not None else (ULT_BTN, None, False))
        self._check_confirm(bright, rs, det, now)
        if not self.has_ult(rs):
            self.ready_streak = 0
        still = False
        if bright and has_u:
            moved = (pos is None or self.rest_pos is None
                     or abs(pos[0] - self.rest_pos[0]) > ULT_POS_MOVE
                     or abs(pos[1] - self.rest_pos[1]) > ULT_POS_MOVE)
            if face is None or moved or self.ready_streak == 1 or self.rest is None \
                    or face_sim(self.rest, face) < ULT_STILL:
                self.rest, self.rest_pos, self.rest_t = face, pos, now
            still = face is not None and pos is not None and now - self.rest_t >= ULT_STILL_T
        if res.get("warning", 0.0) >= WARN_LINE:
            if now - self.warn_t > WARN_GAP and self.bosses < BOSS_MAX.get(rs.mode() if rs is not None else "task", 2):
                self.bosses += 1
                self.came += 1
                ids = (rs.boss_ids() if rs is not None else None) or []
                who = f"：第 {self.came} 隻 {self.name_of(ids[self.came - 1])}" if self.came <= len(ids) else ""
                print(f"[ult ] Boss 出現（WARNING）{who}" + (f"，場上 {self.bosses} 隻 Boss" if self.bosses > 1 else ""))
            self.warn_t = now
        wall = res.get("wall")
        if wall is not None and lit >= cfg.get("ult_lit_min", 0.2):
            self.walls.append(wall)
            if len(self.walls) == self.walls.maxlen:
                self.wall_full = max(self.wall_full, sorted(self.walls)[1])
        low = wall is not None and self.wall_full >= 0.5 and wall < ULT_WALL * self.wall_full
        self.wall_streak = self.wall_streak + 1 if low else 0
        th = cfg.get("ult_cd_th", 0.3)
        while len(self.slot_skill) < len(slots):
            self.slot_skill.append(Counter())
        for i, (name, sc, g, _b) in enumerate(slots):
            if g < th and sc >= ULT_SLOT_SIM and not name.startswith("?"):
                # 圖示名 → 技能樹系列名（進化後的圖示 陽電磁砲 → 太陽光線、冰霜監獄 → 冰雪監獄）
                cat = rs.category(name) if rs is not None else ICON_ALIAS.get(name, name)
                if cat:
                    self.slot_skill[i][cat] += 1
        known = {v.most_common(1)[0][0]: i for i, v in enumerate(self.slot_skill)
                 if v and v.most_common(1)[0][1] >= ULT_SLOT_VOTES}
        want = ult_skills(cfg)
        pick = next(((s, known[s] + 1) for s in want if s in known), None)  # (技能, 第幾格)
        if pick and pick != self.watch:
            if not asap:
                print(f"[ult ] 這場 Boss 在場時看 {pick[0]}（技能欄第 {pick[1]} 格）變灰就放角色大招")
            self.watch = pick
        elif not pick and self.watch is None and len(known) >= 3:  # 欄上認出 3 格了還是沒有
            if not asap:
                print(f"[ult ] 這場技能欄沒有 {'、'.join(want) or '（沒設定）'}，只在防壁剩一半以下時施放角色大招")
            self.watch = "none"
        gray = slots[pick[1] - 1][2] if pick and pick[1] <= len(slots) else 0.0
        # 整個畫面變暗（Boss WARNING、技能卡淡出）時技能欄也會全灰：看右上快轉按鈕的白色確認畫面沒變暗
        self.streak = self.streak + 1 if (pick and lit >= cfg.get("ult_lit_min", 0.2) and gray >= th) else 0

        if self.done:
            # 放出去的話按鈕不會再出現：又連續 2 張看到按的那個頭像 = 沒放出去
            same_back = (self.gone and ready and self.face is not None and face is not None
                         and face_sim(self.face, face) >= ULT_STILL)
            self.back = self.back + 1 if same_back else 0
            if self.back < 2:
                return None
            self.done = self.gone = False
            self.off = self.back = 0
            print("[ult ] 角色大招的頭像還在，沒有放出去")
        if self.taps and bright:  # 按過了：頭像連續 2 張不見 = 放出去了
            if self.face is not None:
                gone_now = face is None or face_sim(self.face, face) < ULT_FACE_SIM
                self.off = self.off + 1 if gone_now else 0
            else:
                self.off = 0
            if self.off >= 2:
                self.done = self.gone = True
                if self.pending is not None and self.loc.pre_bg is None:
                    self._confirm_safely(det)
                print("[ult ] 角色大招放出去了，這場不再按")
                return None
            if self.taps >= ULT_MAX_TAPS and now - self.last >= ULT_RETAP:
                self.done = True
                self.pending = None
                print(f"[ult ] 按了 {self.taps} 次頭像還在，這場不再按角色大招")
                return None
        # 選卡畫面淡入前的過渡畫面可能剛好亮一張，連 2 張才按
        if self.pending is not None and self.loc.pre_bg is not None:
            return None  # 等右側差異確認這張真的是大招卡後再放，避免對假大招誤按
        if self.ready_streak < 2 or now - self.last < (ULT_RETAP if self.taps else cfg.get("ult_cooldown", 5)):
            return None
        last_wave = self.boss_last_wave(rs)
        hold = self.hold(rs, cfg)
        if hold:
            names = "、".join(self.name_of(b) for b in hold)
            self._say(f"hold_{names}", f"角色大招等 {names} 出現後才施放，在那之前只在防壁剩一半以下時施放")
        if asap and not hold:
            why = "可施放時立即施放"
        elif self.wall_streak >= streak_n:
            why = f"防壁剩 {wall / self.wall_full:.0%}"
        elif not hold and (self.boss or last_wave) and pick and self.streak >= streak_n:
            why = (f"{'Boss 在場' if self.boss else '最後一波'}，{pick[0]}（技能欄第 {pick[1]} 格）"
                   f"變灰（{gray:.2f}）怪到近處了")
        else:
            return None
        if not still and now - self.ready_t < ULT_STILL_MAX:
            return None  # 按鈕還在滑進來
        self.taps += 1
        self.last, self.off = now, 0
        self.tap_pos = pos or ULT_BTN
        # 只在按鈕確實已出現且停穩時才記頭像；還沒出現或沒停穩都不記，避免誤判「已放出」
        self.face = face if (shown and still) else None
        return why + (f"（第 {self.taps} 次按，上次頭像還在）" if self.taps > 1 else "")


class UltLocator:
    """角色大招按鈕的兩層通用定位器（不依賴角色頭像、光環顏色或地板背景）：
    1. 層 1（右側技能欄圓框計數）：投票鎖定格數，並推出 (1291, 699 + N * 145)。
    2. 層 2（選大招卡前後靜態圓盤差異）：在 base_slots 下方找出新出現且跨幀靜止的不透明圓盤。"""

    def __init__(self):
        self.bar_votes = Counter()          # 右側技能欄格數投票
        self.n_slots = None                 # 目前確認的右側技能欄格數
        self.base_slots = None              # 選大招卡前驗證的格數（作為層 2 y_min 下界，避免誤增格數排除真大招）
        self.slot_grow = (0, 0)             # 持續看到更大格數 (n, 連續張數)，連 3 張才更新
        self.pre_strips = deque(maxlen=5)   # 選大招卡前採樣的 1/8 尺度右側條帶
        self.pre_strip_t = 0.0
        self.pre_bg = None                  # pre_strips 的中位數背景
        self.prev_strip = None              # 上一張亮畫面的右側條帶（濾除移動特效）
        self.diff_pos = None                # 層 2 偵測到的新靜態圓盤中心；None 時用層 1 的 ult_pos_by_slots
        self.frame_diff_pos = None          # 本幀 find_ult_by_diff 剛偵測到的位置（每幀重置，供連 2 幀確認使用）
        self.pos = None                     # 目前追蹤到的大招按鈕中心（1440 寬座標）

    def _vote(self, s, n_hint=None):
        n = n_hint if (n_hint is not None and n_hint > 0) else count_skill_slots(s)
        if n > 0:
            self.bar_votes[n] += 1
            self.n_slots = self.bar_votes.most_common(1)[0][0]

    def _check_grow(self, s, face_ref=None, update_base=False, n_hint=None):
        if self.n_slots is None or self.n_slots >= ULT_SLOT_MAX:
            self.slot_grow = (0, 0)
            return
        if n_hint is not None and n_hint > 0 and n_hint <= self.n_slots:
            self.slot_grow = (0, 0)
            return
        # 層 2 已在目前格數正下方鎖定按鈕、且該處頭像仍在（未移走）時，下一格分數高多半是大招頭像蓋到的，不誤增
        if self.diff_pos is not None and self.diff_pos[1] < BAR_Y0 + self.n_slots * BAR_STEP + 120:
            if face_ref is None:
                self.slot_grow = (0, 0)
                return
            old_face = ult_face(s, self.diff_pos)
            if old_face is not None and face_sim(face_ref, old_face) >= ULT_FACE_SIM:
                self.slot_grow = (0, 0)
                return
        if n_hint is not None and n_hint > 0:
            n = n_hint
        else:
            if slot_border_score(s, self.n_slots) < ULT_SLOT_EXIST_TH:
                self.slot_grow = (0, 0)
                return
            n = count_skill_slots(s)
        if n <= self.n_slots:
            self.slot_grow = (0, 0)
            return
        prev_n, cnt = self.slot_grow
        cnt = cnt + 1 if n == prev_n else 1
        self.slot_grow = (n, cnt)
        if cnt < 3:
            return
        self.n_slots = n
        self.slot_grow = (0, 0)
        if update_base:
            self.base_slots = n
        elif self.diff_pos is not None:
            old_face = ult_face(s, self.diff_pos)
            if face_ref is None or old_face is None or face_sim(face_ref, old_face) < ULT_FACE_SIM:
                self.diff_pos = None

    def update(self, s, has_u, bright, taps, face_ref, rest_ref, done, gone, last_tap, now, n_hint=None, confirming=False):
        self.frame_diff_pos = None
        if not bright:
            return self.pos or ult_pos_by_slots(self.n_slots), None, True
        cur_strip = None
        if not has_u:
            if sum(self.bar_votes.values()) < 15:
                self._vote(s, n_hint)
                self.base_slots = self.n_slots
            if now - self.pre_strip_t >= ULT_DIFF_SAMPLE_GAP:
                st = ult_strip(s)
                if st is not None:
                    self.pre_strips.append(st)
                    self.pre_strip_t = now
                    self.pre_bg = np.median(self.pre_strips, axis=0).astype(np.float32)
                # 滿 15 幀後仍每 0.5 秒檢查下一格，避免選卡前新增格數與 now 模式競態
                if sum(self.bar_votes.values()) >= 15:
                    self._check_grow(s, update_base=True, n_hint=n_hint)
        else:
            if self.base_slots is None and sum(self.bar_votes.values()) < 5:
                # 沒有選卡前畫面（陰陽之鏡第 1 波）：前 5 張亮畫面多數決，避免單幀雜訊鎖死
                self._vote(s, n_hint)
            elif not done:
                self._check_grow(s, face_ref=face_ref, n_hint=n_hint)

        slot_pos = ult_pos_by_slots(self.n_slots)
        anchor = self.base_slots or self.n_slots or 1
        y_min = BAR_Y0 + (anchor - 1) * BAR_STEP + 120
        if has_u and self.pre_bg is not None and (not done or (gone and now - last_tap <= 15)):
            cur_strip = ult_strip(s)
            ref = (face_ref if face_ref is not None else rest_ref) if taps else rest_ref
            cur_face = ult_face(s, self.pos) if self.pos is not None else None
            steady = (self.diff_pos is not None and self.pos is not None
                      and ref is not None and cur_face is not None
                      and face_sim(ref, cur_face) >= ULT_STILL)
            if not steady or confirming:
                _, dpos = find_ult_by_diff(cur_strip, self.pre_bg, y_min, self.prev_strip)
                if dpos is not None:
                    if taps == 0 or face_ref is None:
                        self.frame_diff_pos = self.diff_pos = dpos
                    else:
                        face_d = ult_face(s, dpos)
                        near = (self.pos is not None
                                and max(abs(dpos[0] - self.pos[0]), abs(dpos[1] - self.pos[1])) <= ULT_POS_MOVE)
                        if near or (face_d is not None and face_sim(face_ref, face_d) >= ULT_FACE_SIM):
                            self.frame_diff_pos = self.diff_pos = dpos
            self.prev_strip = cur_strip

        self.pos = self.diff_pos or slot_pos
        face = ult_face(s, self.pos)
        shown = True
        if has_u and self.diff_pos is None and self.pre_bg is not None:
            if cur_strip is None:
                cur_strip = ult_strip(s)
            if cur_strip is not None and cur_strip.shape == self.pre_bg.shape:
                px = int(round((self.pos[0] - ULT_DIFF_X[0]) * ULT_DIFF_SCALE))
                py = int(round((self.pos[1] - ULT_DIFF_Y[0]) * ULT_DIFF_SCALE))
                pr = max(1, int(round(ULT_FACE_R * ULT_DIFF_SCALE)))
                y0, y1 = max(0, py - pr), min(cur_strip.shape[0], py + pr)
                x0, x1 = max(0, px - pr), min(cur_strip.shape[1], px + pr)
                if y1 > y0 and x1 > x0:
                    patch_diff = float(np.abs(cur_strip[y0:y1, x0:x1] - self.pre_bg[y0:y1, x0:x1]).max(axis=2).mean())
                    shown = patch_diff >= 18.0
        return self.pos, face, shown


def ult_pos_by_slots(n):
    """依右側偵測到的技能欄格數 n（≥ 1）推算大招按鈕中心（1440 寬座標）"""
    if not n or n < 1:
        return ULT_BTN
    return (ULT_BTN[0], BAR_Y0 + (n - 1) * BAR_STEP + ULT_SLOT_OFFSET)


def slot_border_score(s, idx):
    """右側技能欄第 idx 格（0 起算）是否存在圓框：完全不看技能圖案與大招頭像。
    支援實心技能格、冷卻中、發動中綠環，以及尚未學滿技能的空灰圓格"""
    cx, cy = slot_center(idx)
    pad = _SLOT_PAD
    if cy - pad < 0 or cy + pad >= s.shape[0] or cx + pad >= s.shape[1]:
        return 0.0
    roi = s[cy - pad:cy + pad + 1, cx - pad:cx + pad + 1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2].astype(np.float32)

    def _ring(arr, r):
        xs = np.round(pad + r * _SLOT_UX).astype(int)
        ys = np.round(pad + r * _SLOT_UY).astype(int)
        return arr[ys, xs]

    s_in = S[_SLOT_INNER]
    v_in_disc = V[_SLOT_INNER]
    is_empty = (np.percentile(s_in, 90) <= 28) and (v_in_disc.std() <= 16) and (55 <= np.median(v_in_disc) <= 170)

    v_b = np.min([_ring(V, r) for r in (55, 56, 57, 58, 59)], axis=0)
    v_in = np.max([_ring(V, r) for r in (46, 48, 50, 52)], axis=0)
    v_out = np.max([_ring(V, r) for r in (62, 64, 66)], axis=0)

    green = np.max([((_ring(H, r) >= 42) & (_ring(H, r) <= 82) & (_ring(S, r) >= 120) & (_ring(V, r) >= 120))
                    for r in (54, 55, 56, 57, 58, 59)], axis=0)
    if is_empty:
        dark_any = (v_b <= 135) & (((v_in - v_b) >= 10) | ((v_out - v_b) >= 20))
        return float((dark_any | green)[_SLOT_KEEP].mean())
    dark_in = (v_b <= 125) & ((v_in - v_b) >= 22)
    return float((dark_in | green)[_SLOT_KEEP].mean())


def count_skill_slots(s):
    """偵測右側技能欄實際存在的格數（1~ULT_SLOT_MAX）。
    找到第一格後若連續 3 格未達門檻就停止，容忍中間最多 2 格被特效遮住，同時避免誤抓下方戰場雜訊"""
    last = miss = 0
    for i in range(ULT_SLOT_MAX):
        if slot_border_score(s, i) >= ULT_SLOT_EXIST_TH:
            last, miss = i + 1, 0
        elif last:
            miss += 1
            if miss >= 3:
                break
    return last


def ult_strip(s):
    """擷取右側條帶縮成 1/8 尺度 float32，供選大招卡前後的背景差異定位使用"""
    y0, y1 = ULT_DIFF_Y[0], min(s.shape[0], ULT_DIFF_Y[1])
    x0, x1 = ULT_DIFF_X[0], min(s.shape[1], ULT_DIFF_X[1])
    if y1 - y0 < 240 or x1 - x0 < 240:
        return None
    st = cv2.resize(s[y0:y1, x0:x1], None, fx=ULT_DIFF_SCALE, fy=ULT_DIFF_SCALE, interpolation=cv2.INTER_AREA)
    kh, kw = _ULT_DISC.shape
    if st.shape[0] < kh or st.shape[1] < kw:
        return None
    return st.astype(np.float32)


def find_ult_by_diff(cur_strip, bg_strip, y_min, prev_strip=None):
    """在所有技能欄下方（y >= y_min）找出相對選大招卡前背景新出現、且跨幀靜止的不透明圓盤中心。
    完全不依賴角色頭像、光環顏色或地板顏色。回傳 (分數, (cx, cy) 或 None)。"""
    if cur_strip is None or bg_strip is None or cur_strip.shape != bg_strip.shape:
        return 0.0, None
    d = np.minimum(80.0, np.abs(cur_strip - bg_strip).max(axis=2))
    if prev_strip is not None and prev_strip.shape == cur_strip.shape:
        m = np.abs(cur_strip - prev_strip).max(axis=2)
        d = d * np.clip(1.0 - m / 35.0, 0.0, 1.0)
    # 若整片靜態差異超過 55%，代表背景已換色/失效，放棄層 2 並由層 1 定位
    if float((d >= 25.0).mean()) > 0.55:
        return 0.0, None
    resp = cv2.matchTemplate(d.astype(np.float32), _ULT_DISC, cv2.TM_CCORR)
    cy_lo = max(0, int((y_min - ULT_DIFF_Y[0]) * ULT_DIFF_SCALE) - _ULT_DISC_R)
    cx_lo = max(0, int((ULT_DIFF_CX[0] - ULT_DIFF_X[0]) * ULT_DIFF_SCALE) - _ULT_DISC_R)
    cx_hi = min(resp.shape[1], int((ULT_DIFF_CX[1] - ULT_DIFF_X[0]) * ULT_DIFF_SCALE) - _ULT_DISC_R + 1)
    if cy_lo >= resp.shape[0] or cx_hi <= cx_lo:
        return 0.0, None
    sub = resp[cy_lo:, cx_lo:cx_hi]
    _, vmax, _, _ = cv2.minMaxLoc(sub)
    vmax = float(vmax)
    if vmax < ULT_DIFF_TH:
        return vmax, None
    ys, xs = np.nonzero(sub >= vmax * 0.96)
    cx = int(round((float(xs.mean()) + cx_lo + _ULT_DISC_R) / ULT_DIFF_SCALE)) + ULT_DIFF_X[0]
    cy = int(round((float(ys.mean()) + cy_lo + _ULT_DISC_R) / ULT_DIFF_SCALE)) + ULT_DIFF_Y[0]
    return vmax, (cx, cy)


def ult_face(s, pos=ULT_BTN):
    """角色大招按鈕中間的頭像（s 為寬 1440 的畫面）：縮成 32×32 灰階，給 face_sim 比"""
    x, y, r = int(pos[0]), int(pos[1]), ULT_FACE_R
    if y - r < 0 or x - r < 0 or y + r > s.shape[0] or x + r > s.shape[1]:
        return None
    roi = s[y - r:y + r, x - r:x + r]
    if roi.shape[:2] != (2 * r, 2 * r):
        return None
    return cv2.resize(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), (32, 32), interpolation=cv2.INTER_AREA)


def face_sim(a, b):
    """兩張 ult_face 的相似度（-1~1）；有一張沒讀到就當作沒變（1.0）"""
    if a is None or b is None:
        return 1.0
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0])


def warning_banner(s):
    """Boss 出現的 WARNING 字幕（s 為寬 1440 的畫面）：畫面中段上下兩半各自紅色最多那一列的比例，取小的
    （上下兩條紅線都要有，單一條紅色特效不算），≥ WARN_LINE 算有"""
    band = s[WARN_BAND[0]:WARN_BAND[1]:2, ::2]
    if band.shape[0] < (WARN_BAND[1] - WARN_BAND[0]) // 2:
        return 0.0
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    rows = (((hsv[..., 0] <= 8) | (hsv[..., 0] >= 172)) & (hsv[..., 1] >= 150) & (hsv[..., 2] >= 150)).mean(1)
    mid = (WARN_MID - WARN_BAND[0]) // 2
    return float(min(rows[:mid].max(), rows[mid:].max()))


def screen_lit(s):
    """右上快轉按鈕的白色比例：正常戰鬥 0.44~0.51，整個畫面變暗（Boss WARNING、技能卡淡出）≤ 0.03"""
    x, y, r = FF_BTN[0], FF_BTN[1], FF_R
    roi = s[y - r:y + r, x - r:x + r]
    if roi.shape[:2] != _ff_disc.shape:
        return 0.0
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)[_ff_disc > 0]
    return float(((hsv[:, 2] >= 215) & (hsv[:, 1] <= 40)).mean())


def bar_cooldown(icon):
    """技能欄圖示淺灰底（低飽和）裡 (變灰的比例 V<175, 還是亮的比例 V>=190)。
    可用 ≈ (0.02, 0.96)；真的冷卻 = 灰色扇形在轉，(0.4~0.6, 0.4~0.6)；
    整顆變灰（外圈綠色環的狀態）或整個畫面變暗（WARNING、技能卡淡出）≈ (1.0, 0.0)，這兩種都不是冷卻"""
    hsv = cv2.cvtColor(icon, cv2.COLOR_BGR2HSV)
    v, sat = hsv[..., 2][_bar_disc > 0], hsv[..., 1][_bar_disc > 0]
    lo = sat < 50
    n = max(1, lo.sum())
    return float(((v < 175) & lo).sum() / n), float(((v >= 190) & lo).sum() / n)


def bar_slots(s, lib, icons=None, n=None):
    """右側技能欄（給 n 就只讀前 n 格，沒給沿用 5 格 BAR_SLOTS）：[(系列名, 相似度, 變灰比例, 亮的比例), ...]。
    欄上的圖示比較小，相似度約 0.4~0.8，只拿來排名。
    lib 可以混進 skills/_bar/ 的技能欄樣板（runstate 自己學的，名稱是網站的系列名）。icons 給 list 就順便收圖示"""
    pts = [slot_center(i) for i in range(n)] if n is not None else BAR_SLOTS
    out = []
    for x, y in pts:
        icon = s[y - BAR_R:y + BAR_R, x - BAR_R:x + BAR_R]
        if icons is not None:
            icons.append(icon.copy())
        if icon.shape[:2] != _bar_disc.shape:
            out.append(("?", 0.0, 0.0, 1.0))
            continue
        name, sc = identify(icon, lib)
        out.append((name, sc, *bar_cooldown(icon)))
    return out


def bar_nums(s, n=None):
    """技能欄（給 n 就只讀前 n 格，沒給沿用 5 格 BAR_SLOTS）右下升級次數的白字遮罩（bool 陣列，只有圖示圓外）。
    不讀數字（太小、背景亂），runstate 拿選卡前後比哪一格變了：選了 X 的升級卡、只有那格數字變 → 那格是 X"""
    pts = [slot_center(i) for i in range(n)] if n is not None else BAR_SLOTS
    x0, y0, x1, y1 = NUM_BOX
    out = []
    for x, y in pts:
        roi = s[y + y0:y + y1, x + x0:x + x1]
        if roi.shape[:2] != _num_out.shape:
            out.append(None)
            continue
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        w = ((hsv[..., 2] >= 225) & (hsv[..., 1] <= 40) & _num_out).astype(np.uint8)
        # 數字在框中間：碰到框邊的白色區塊是背景（光束、雲霧），太小的是雜點
        cnt, lab, st, _ = cv2.connectedComponentsWithStats(w, connectivity=8)
        h, wd = w.shape
        keep = [c for c in range(1, cnt) if st[c, 4] >= 8 and st[c, 0] > 0 and st[c, 1] > 0
                and st[c, 0] + st[c, 2] < wd and st[c, 1] + st[c, 3] < h]
        out.append(np.isin(lab, keep))
    return out


BAR = "_bar"


def bar_sub(char=None):
    """技能欄樣板的資料夾：一般的 skills/_bar/；角色專屬的 skills/_bar/<頭像編號>/
    （開了遊戲的「套用造型專屬特效」，角色自帶的技能在欄上是那個角色的造型圖示）"""
    return f"{BAR}/{char}" if char else BAR


def load_bar_library(char=None):
    """skills/_bar/系列_時間.png：技能欄上的圖示樣板（runstate 自己學的，存在 local/skills/_bar/）。
    給 char 就只讀那個角色的 skills/_bar/<char>/"""
    return [(p.stem.split("_")[0], norm_icon(img)) for p in localdata.icon_files(bar_sub(char))
            if (img := imread(p)) is not None]


class Detector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.reroll = cv2.resize(imread(TPL_DIR / "reroll.png"), None, fx=FAST, fy=FAST)
        self.pause = cv2.resize(imread(TPL_DIR / "pause.png"), None, fx=FAST, fy=FAST)
        self.wave = cv2.resize(imread(TPL_DIR / "wave.png"), None, fx=FAST, fy=FAST)
        self.heart = cv2.resize(imread(TPL_DIR / "heart.png"), None, fx=FAST, fy=FAST)
        self.enter = cv2.resize(imread(TPL_DIR / "enter_stage.png"), None, fx=FAST, fy=FAST)
        self.hub = cv2.resize(imread(TPL_DIR / "wheel_hub.png"), None, fx=FAST, fy=FAST)
        r = self.hub.shape[0] // 2  # 只留外圈金環：中間藍球和箭頭會轉
        self.hub_mask = np.zeros(self.hub.shape[:2], np.uint8)
        cv2.circle(self.hub_mask, (r, r), r - 2, 255, -1)
        cv2.circle(self.hub_mask, (r, r), r - 37, 0, -1)
        # 「任務失敗」標題：比灰階 + 筆畫遮罩。失敗時常疊一個「成長的TIP」視窗把整個畫面壓暗，
        # 確認鈕變暗認不出、暫停鈕又還在，以前會被當成戰鬥一直卡著。正規化相關不受明暗影響。
        f = cv2.resize(imread(TPL_DIR / "fail_title.png"), None, fx=FAST, fy=FAST, interpolation=cv2.INTER_AREA)
        self.fail = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        _, m = cv2.threshold(self.fail, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        self.fail_mask = cv2.dilate(m, np.ones((5, 5), np.uint8))
        # 陰陽之鏡「任務成功!」標題（沒有星星；2026-12-11 樣本 0.98、任務結算和其他 136 張截圖 ≤ 0.3）
        f = cv2.resize(imread(TPL_DIR / "mirror_clear.png"), None, fx=FAST, fy=FAST, interpolation=cv2.INTER_AREA)
        self.clear = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        _, m = cv2.threshold(self.clear, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        self.clear_mask = cv2.dilate(m, np.ones((5, 5), np.uint8))
        try:
            import stageinfo
            self.stage = stageinfo.StageReader()
        except Exception as e:
            print(f"[warn] 關卡資訊辨識載入失敗：{e}")
            self.stage = None
        self.lib = load_library()
        self.bar_lib = load_bar_library() + self.lib  # 技能欄：先放自己學的欄樣板
        self.char, self.char_bar = None, []  # 這場角色（頭像編號）專屬的技能欄樣板，set_char 換
        try:
            import cards as cardmod
            self.db = cardmod.CardDB()
            self.db.refresh_families(identify, self.lib, cfg["icon_threshold"])
            merged = self.db.merge_duplicates()  # 同一張卡被存成好幾筆的，開始前先合併
            if merged:
                print(f"[card] 合併重複卡片：{', '.join(f'{o}→{k}' for o, k in merged.items())}"
                      f"（合併前的備份：{self.db.backup_dir}）")
        except Exception as e:
            print(f"[warn] 卡片資料庫載入失敗，只用系列優先順序：{e}")
            self.db = None

    def set_char(self, char):
        """新的一場：換成這個角色（大廳主角頭像編號）的技能欄樣板，不知道角色就只用一般的"""
        if char != self.char:
            self.char, self.char_bar = char, load_bar_library(char) if char else []
            if self.char_bar:
                print(f"[bar ] 角色 {char} 的技能欄樣板 {len(self.char_bar)} 張")

    def battle(self, small):
        """確認目前在戰鬥畫面：一定要有左上角暫停鈕，另外 Wave / 愛心 / 血條 / 右側技能欄 至少要有 2 項"""
        h, w = small.shape[:2]
        sc = (0.95, 1.0, 1.05)
        pause = match(small, self.pause, (0, 0, int(w * .2), int(h * .1)), sc)[0]
        others = {
            "wave": match(small, self.wave, (int(w * .2), 0, int(w * .8), int(h * .07)), sc)[0] >= 0.7,
            "heart": match(small, self.heart, (int(w * .5), int(h * .88), w, h), sc)[0] >= 0.8,
            "hp": hp_bar_ratio(small) >= 0.2,
            "skills": skill_slots(small) >= 2,
        }
        ok = pause >= 0.8 and sum(others.values()) >= 2
        info = f"pause={pause:.2f} " + " ".join(f"{k}={'O' if v else 'X'}" for k, v in others.items())
        return ok, info, pause

    def analyze(self, screen):
        """回傳 dict: kind = 'cards' / 'wheel' / 'confirm' / None"""
        h, w = screen.shape[:2]
        k = BASE_W / w
        s = scaled(screen)
        sh = s.shape[0]
        small = cv2.resize(s, None, fx=FAST, fy=FAST, interpolation=cv2.INTER_AREA)
        ssh = small.shape[0]

        # 每種畫面都用它自己固定的元素認，不靠「有沒有暫停鈕」去排除：
        # 轉盤上方會跳出升級卡蓋住暫停鈕，結算畫面背景又會通過戰鬥判定。
        # 1. 轉盤：中央金色圓環（箭頭和藍球會轉，所以只比對外圈）
        if self.cfg.get("auto_confirm", True):
            hx, hy, rr, pad = int(WHEEL_HUB[0] * FAST), int(WHEEL_HUB[1] * FAST), self.hub.shape[0] // 2, 40
            r = cv2.matchTemplate(small[max(0, hy - rr - pad):hy + rr + pad, max(0, hx - rr - pad):hx + rr + pad],
                                  self.hub, cv2.TM_CCOEFF_NORMED, mask=self.hub_mask)
            if float(np.nan_to_num(r, nan=-1, posinf=-1, neginf=-1).max()) >= 0.5:
                # 轉盤只會出現在戰鬥中：認出轉盤本身就代表在戰鬥，不必再過暫停鈕那道門檻
                return {"kind": "wheel", "battle": True, "tap": (WHEEL_SKIP_TAP[0] / k, WHEEL_SKIP_TAP[1] / k)}

        # 1.5 陰陽之鏡 4 選 2（上面也有「出現妖魔」，要在「?」畫面之前認，不然會被當成「?」按確認）
        btn = orange_button(s)
        if mirror.is_pick(s, btn):
            return {"kind": "mcards", "battle": True, "s": s, "battle_info": "陰陽之鏡選卡（4 選 2）",
                    "confirm": (mirror.CONFIRM[0] / k, mirror.CONFIRM[1] / k)}

        # 戰鬥捷徑：畫面亮著、下方沒有大顆橘色按鈕、又通過戰鬥判定，就不再認「?」（大廳／結算本來就要有橘色按鈕）。
        # 一定要看畫面亮不亮：任務失敗的「成長的TIP」蓋著暗幕，背後的戰鬥畫面照樣通過戰鬥判定，「確認」也暗到
        # 認不出橘色（shots/gpg/233523_fail.png、shots/shot_054358.png）。3 選 1、Boss WARNING 畫面也是暗的。
        # 任務失敗照樣每張都認：標題剛跳出來、暗幕還沒蓋上的那一兩張可能是亮的，跳過會被當成戰鬥、可能按大招
        fight = self.battle(small) if btn is None and screen_lit(s) >= FIGHT_LIT else None
        fast = fight is not None and fight[0]

        # 2. 任務失敗（標題「任務失敗...」，2026-12-02 樣本 1.0、其他畫面 ≤ 0.2）
        g = cv2.cvtColor(small[int(ssh * .03):int(ssh * .2)], cv2.COLOR_BGR2GRAY)
        r = cv2.matchTemplate(g, self.fail, cv2.TM_CCOEFF_NORMED, mask=self.fail_mask)
        if float(np.nan_to_num(r, nan=-1, posinf=-1, neginf=-1).max()) >= 0.6:
            ok = btn or FAIL_OK
            return {"kind": "fail", "battle": False, "battle_info": "任務失敗", "s": s,
                    "tap": (ok[0] / k, ok[1] / k)}

        # 3. 關卡「?」畫面（「出現妖魔」標題；底部也有橘色確認，要在大廳/結算之前認）
        lay = self.stage.info_layout(s) if self.stage is not None and not fast else None
        if lay is not None:
            return {"kind": "stage_info", "battle": False, "s": s, "battle_info": "關卡資訊（?）",
                    "tap": (lay["confirm"][0] / k, lay["confirm"][1] / k)}

        # 4. 關卡大廳（「進入關門」樣板）/ 結算畫面（底部大顆橘色「確認」，且不是轉盤、不是大廳）
        if btn is not None:
            tap = (btn[0] / k, btn[1] / k)
            v = match(small, self.enter, (int(small.shape[1] * .4), int(ssh * .8), small.shape[1], ssh), (1.0,))[0]
            if v >= 0.8:
                return {"kind": "lobby", "battle": False, "tap": tap, "battle_info": "「任務」頁面", "s": s}
            present, lit = gold_stars(s)
            if present < 3:
                g = cv2.cvtColor(small[int(ssh * .03):int(ssh * .2)], cv2.COLOR_BGR2GRAY)
                r = cv2.matchTemplate(g, self.clear, cv2.TM_CCOEFF_NORMED, mask=self.clear_mask)
                if float(np.nan_to_num(r, nan=-1, posinf=-1, neginf=-1).max()) >= 0.6:
                    return {"kind": "clear", "battle": False, "tap": tap, "s": s, "battle_info": "任務成功（陰陽之鏡）"}
            if present < 3:  # 底部有橘色按鈕但上方沒有三顆星星（主畫面「任務」按鈕之類）→ 不是結算
                return {"kind": None, "battle": False, "battle_info": "有橘色按鈕但不是結算畫面"}
            return {"kind": "result", "battle": False, "tap": tap, "stars": lit, "s": s,
                    "battle_info": "結算畫面"}

        in_battle, info, pause = fight or self.battle(small)
        if not in_battle:  # 不在戰鬥畫面就什麼都不點
            return {"kind": None, "battle": False, "battle_info": info, "pause": pause}

        v, bx, by = match(small, self.reroll, region=(0, int(ssh * 0.6), small.shape[1], int(ssh * 0.95)),
                          scales=(1.0,))
        if v >= self.cfg["button_threshold"]:
            bx, by = bx / FAST, by / FAST
            cards = []
            for dx, dy in ICON_OFFSETS:
                cx, cy = bx + dx, by + dy
                y0, y1 = int(cy - ICON_R), int(cy + ICON_R)
                x0, x1 = int(cx - ICON_R), int(cx + ICON_R)
                if y0 < 0 or x0 < 0 or x1 > s.shape[1]:
                    return {"kind": None}
                icon = s[y0:y1, x0:x1]
                # 重抽按鈕會比卡片先出現：圖示位置要看得到卡片的淺灰圓底，才算卡片真的在
                # （卡片 ≥ 0.25，還沒進來只有變暗的戰場 = 0.00）
                hsv = cv2.cvtColor(icon, cv2.COLOR_BGR2HSV)
                if float(((hsv[..., 1] <= 45) & (hsv[..., 2] >= 175))[_disc > 0].mean()) < 0.12:
                    return {"kind": None, "battle": True, "battle_info": "重抽按鈕出現了，卡片還沒進來"}
                card = s[max(0, int(cy - 285)):int(cy + 700), max(0, int(cx - 215)):int(cx + 215)]
                name, score = identify(icon, self.lib)
                if score < self.cfg["icon_threshold"]:
                    name = "?"
                cards.append({"name": name, "score": score, "icon": icon, "card": card,
                              "tap": (cx / k, (cy + 200) / k),  # 點卡片中間偏下
                              "rect": ((cx - 215) / k, (cy - 285) / k, (cx + 215) / k, (cy + 700) / k)})
            return {"kind": "cards", "cards": cards}
        res = {"kind": None, "battle": True, "battle_info": info, "s": s, "wall": hp_bar_ratio(small)}
        if ult_on(self.cfg) or self.cfg.get("track_state", True):
            # 一般戰鬥畫面：順便看右側技能欄的冷卻和上面是哪些技能（依實際偵測到的格數讀，暗畫面略過以省 CPU）
            lit = screen_lit(s)
            icons = []
            if lit >= self.cfg.get("ult_lit_min", 0.2):
                n_slots = count_skill_slots(s)
                slots = bar_slots(s, self.char_bar + self.bar_lib, icons, n=n_slots)
                nums = bar_nums(s, n=n_slots)
            else:
                n_slots, slots, nums = 0, [], []
            res.update(lit=lit, warning=warning_banner(s), n_slots=n_slots,
                       slots=slots, bar_icons=icons, bar_nums=nums)
        return res


def choose(cards, priority):
    for want in priority:
        for i, c in enumerate(cards):
            if c["name"] == want:
                return i
    return None


# ---------- 這一場的狀態 / 依局面選卡 ----------
def setup_state(cfg, det):
    """回傳 (RunState, Brain, brain 模組)；沒有技能樹資料或關掉 track_state 時都是 None"""
    if not cfg.get("track_state", True):
        return None, None, None
    try:
        import brain as brainmod
        import runstate
        import tree as treemod
        t = treemod.load()
        if t is None:  # 第一次執行：從 catshino.org 抓技能樹
            print("[init] 沒有技能樹資料，從 catshino.org 下載…")
            try:
                treemod.update()
                t = treemod.load()
            except (Exception, SystemExit) as e:
                print(f"[warn] 下載技能樹失敗（{e}），這次照優先順序選；之後可執行 python tree.py --update")
                return None, None, None
        rs = runstate.RunState(t, cfg, det.db)

        def learn(cat, icon, char=None):
            imwrite(localdata.new_icon_path(f"{cat}_{int(time.time() * 1000)}", bar_sub(char)), icon)
            lib = det.bar_lib if not char else det.char_bar if char == det.char else None
            if lib is not None:  # 角色的造型圖示只放進那個角色的樣板庫，別混進一般的
                lib.insert(0, (cat, norm_icon(icon)))

        rs.on_learn = learn
        rs.on_char = det.set_char
        br = brainmod.Brain(t, cfg)
        learned = "照你在模擬選卡學到的選法" if br.people else "預設選法（還沒在模擬選卡學過）"
        print(f"[init] 技能樹 {len(t.nodes)} 個節點（{t.meta.get('fetched', '')}），依局面選卡：{learned}")
        return rs, br, brainmod
    except Exception as e:
        print(f"[warn] 技能樹/狀態追蹤載入失敗，照優先順序選：{e}")
        return None, None, None


# ---------- 主程式 ----------
def run(cfg, adv_flag=False, ads_flag=False):
    dev = track_taps(make_device(cfg))
    dev.watch_size(notify)
    phase, phase_t, last_tap_t, last_battle_t, result_since = "idle", 0.0, 0.0, 0.0, None
    star_hist = []  # 這個結算畫面每張截圖的 (時間, 星星數)
    result_waiting = False  # 已經印過「結算星數還在變」
    live_t, end_t, end_n, end_first_t = 0.0, 0.0, 0, 0.0  # 訓練資料：上次讀戰鬥進度／結束畫面的時間、這個結束畫面讀了幾次
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(3)  # 三張卡平行查 id（OpenCV 運算會釋放 GIL）
    if ads_flag:  # 看廣告：面板「看廣告」頁勾選的地方看完就結束（見 ads.py）
        import ads
        import adstate
        from bugreport import RecordingDevice
        # 任務獎勵 2 倍（double）是打任務時在結算畫面看的，不在這裡
        places = [p for p in adstate.PLACES if p in ads.ORDER and cfg.get(f"ads_{p}", True)]
        print(f"[init] 模式：看廣告（{'、'.join(ads.PLACE_NAMES[p] for p in places) or '未勾選任何地方'}）")
        ads.run(RecordingDevice(dev, "看廣告", gap=2.0), places, notify=notify)
        return
    mode0 = run_mode(cfg, adv_flag)
    cyc = cycle.Cycle(cfg, disabled=adv_flag)  # 任務與陰陽之鏡循環：照飯糰數量決定現在是哪一種（面板的開關，預設關）
    if cyc.on:
        mode0 = play_mode(cfg)  # 任務那邊的進關方式；陰陽之鏡的設定下面另外檢查
    tab_names = {"lower": "下層", "upper": "上層", "extreme": "極意"}
    extra = {"latest": f"：{tab_names.get(cfg.get('latest_tab'), '下層')}" +
                       {"next": "，未達 3 星但通關時進入下一關", "stop": "，未達 3 星時停止"}[latest_partial(cfg)] +
                       {"retry": "，任務失敗時重試關卡一次", "stop": "，任務失敗時停止"}[latest_fail(cfg)],
             "repeat": f"：{tab_names.get(cfg.get('repeat_tab'), '下層')}"
                       f"第 {cfg.get('repeat_stage', 1)} 關 × {cfg.get('repeat_times', 10)} 次",
             "mirror": f"：{' → '.join(mirror.wanted(cfg)) or '（尚未選擇屬性）'}，同一關重複嘗試 {cfg.get('mirror_retry', 3)} 次後換下一個屬性"
             }.get(mode0, "")
    print(f"[init] 模式：{MODE_NAMES[mode0]}{extra}")
    if cyc.on:
        print(f"[init] 任務與陰陽之鏡循環：飯糰達到 {cyc.start} 時進入任務，少於 {cyc.low} 或不足時進入陰陽之鏡"
              f"（{' → '.join(mirror.wanted(cfg)) or '尚未選擇屬性'}）")
    try:  # 以前分開存的陰陽之鏡卡併進來（只有第一次有東西做；只在主迴圈做，--test 之類的不動資料）
        import cards as cardmod
        cardmod.merge_mirror()
    except Exception as e:
        print(f"[warn] 陰陽之鏡的卡併進任務的資料庫失敗，下次啟動再試：{e}")
    det = Detector(cfg)
    auto_pick = cfg.get("auto_pick", True)
    run_id = time.strftime("%m%d-%H%M%S")
    print(f"[init] 已載入 {len(det.lib)} 個技能圖示，優先順序：{cfg['priority']}")
    print(f"[init] 模式：{'自動選技能' if auto_pick else '不點技能卡（你自己選）'}")
    last_kind, seen, handled = None, 0, False
    rice_skip = 0.0  # 「任務」頁面看飯糰廣告沒看成：這個時間前不再試
    double_tried = False  # 這個結算畫面已經試過「獲得2倍!」（看完、沒按鈕、沒播都不再試，回到戰鬥或「任務」頁面才清掉）
    info_close_t, info_close_n = 0.0, 0  # 讀完「?」按確認的時間／次數（沒關掉要重按）
    shown_battle, flip = None, 0
    prev_sig, prev_sig_t, cards_since = None, 0.0, 0.0
    tap_key, tap_n, last_cards_t = None, 0, 0.0  # 同一組卡點了幾次（點擊沒作用時別一直點）
    tap_ids, tap_sig, retry_at = (), None, 0.0  # 上一下點的卡片 id、卡面、這組卡最早幾點可以再點
    ult = UltTrigger()  # 角色大招：選到大招卡、Boss 在場且怪到近處（或防壁剩一半以下）才放，一場一次
    if det.stage is not None:
        ult.name_of = lambda mid: (det.stage.monsters.data.get(mid) or {}).get("name") or mid
    rs, br, brainmod = setup_state(cfg, det)  # 這一場的狀態（技能樹上學了什麼）＋依局面評分
    run.rs = rs  # 遊戲被關掉時 main() 要寫這場紀錄（看廣告等流程會直接丟出 GameClosed，不經過下面的迴圈）
    lobby = {}                     # 最近一次讀到的大廳資訊
    lobby_t, info_tap_t, info_tries = 0.0, 0.0, {}  # 進關前點「?」：每個關卡最多試 2 次
    # 這次回到大廳的時間。剛從結算回大廳時關卡卡片還在換下一關的動畫，關卡號碼和「?」都讀不到
    # （2026-12-05 第 165 關：在動畫中那張讀，號碼 None、找不到「?」就直接進關了），
    # 所以號碼沒讀到就每 LOBBY_RETRY 秒重讀，最多等 LOBBY_SETTLE 秒
    lobby_wait_t = 0.0
    stage_bosses, loadout_done = {}, set()  # 關卡號碼 → 讀過特性的 Boss；這關換過（或看過不用換）配裝了
    back_n = 0  # 循環：進入任務前換回任務的出戰組合試了幾次（BACK_TRIES = 不用再試）
    info_for = None  # 程式點「?」時大廳的關卡號碼：讀完用這個記「看過了」（「?」視窗裡讀到的號碼可能讀錯）
    # 只打一場（有勾看關卡資訊、沒勾 3 星自動下一關）：按了進入關門的時間、試了幾次、這次開始後打過一場了沒、
    # 上一次是不是這個模式（勾選改了又改回來 = 再打一場）
    enter_t, enter_tries, entered_once, once_prev = 0.0, 0, False, None
    once_fought, once_stage = False, None  # 只打一場：打過戰鬥了沒、進的是第幾關（通知用）
    # 自動通關：按進入關門時大廳的關卡號碼、通關回大廳後按了幾次「>」。打的是以前輸過或 2 星的舊關時，
    # 通關後遊戲不會自己換到下一關（只有打最新一關才會），回大廳還是同一關就自己按「>」（2026-12-05 使用者要求）
    played_stage, next_tries = None, 0
    lost_t, lost_warned = 0.0, False  # 從什麼時候開始一直認不出畫面、通知過了沒
    min_t, min_warned = 0.0, False    # 遊戲視窗從什麼時候開始最小化、通知過了沒
    known_t = 0.0  # 上次認出畫面（戰鬥、選卡、大廳…）的時間：按開始後還沒認出過 = 0
    main_t, battle_t = 0.0, 0.0  # 這次停在主畫面從什麼時候開始、上次看到戰鬥畫面的時間
    battle_over = False  # 上次戰鬥之後看過結算／任務失敗／任務成功：真的打完了，不是戰鬥判定漏掉
    self_go = False  # 任務剛打完、還沒回到主畫面過：遊戲會自己從主畫面走開，先等 MAIN_SELF_GO 秒
    leave_t, leave_n, blank_n = 0.0, 0, 0    # 認不出來的畫面：上次按返回／叉叉的時間、同一個畫面連續按了幾次、其中點了幾次空白處
    leave_total, leave_shot = 0, None        # 這次迷路總共按了幾次、上次按的時候的畫面縮圖（看按完畫面換了沒）
    reset_t, reset_tap_t = 0.0, 0.0  # 換日：按了「通知」確認的時間（重新載入中）、上次按換日畫面的時間
    # 打法：正在重試的關卡（一直打最新一關、任務失敗選「重試關卡一次」；None = 沒有在重試）、重複打同一關打了幾場、切關失敗幾次、上次在主畫面點的時間、
    # 一直打最新一關已經按過 📍 的關卡（按了還在同一關就別再按）
    retry_stage, repeat_done, nav_fail, home_t, latest_at = None, 0, 0, 0.0, None
    play_tab = None  # 現在在打哪個分頁（下層／上層／極意；切過去或進關時記）：關卡號碼在三個分頁會重複
    goal_wait_t = 0.0  # 要打指定的關、但大廳一直讀不到關卡號碼：從什麼時候開始等
    try:
        import navigate
        nav = navigate.Navigator()
    except Exception as e:
        nav = None
        print(f"[warn] 載入選關功能失敗（不會自己找關卡）：{e}")
    if (mode0 == "mirror" or cyc.on) and not mirror.wanted(cfg):
        print("[warn] 陰陽之鏡尚未選擇屬性：在面板「設定 → 模式」按「選屬性」")
        return
    if (mode0 == "mirror" or cyc.on) and mirror.no_team(cfg):
        print(f"[warn] 陰陽之鏡尚未選擇出戰組合：{'、'.join(mirror.no_team(cfg))}。")
        return
    mctl = mirror.Controller(cfg, nav) if mode0 == "mirror" else None  # 陰陽之鏡：戰鬥以外的頁面怎麼走
    stray_t = 0.0  # 循環：在陰陽之鏡卻看到任務結算，從什麼時候開始
    cyc_side, cyc_look, lobby_ok, popup_t = None, 0.0, False, 0.0  # 循環：上一輪在哪邊、上次讀飯糰、「任務」頁面讀過飯糰了沒、上次關「恢復飯糰」
    cyc_known, popup_n = False, 0  # 循環：上一輪確定在哪邊了沒、「恢復飯糰」連續關了幾次
    mpick = MirrorPicker()  # 陰陽之鏡 4 選 2（不管打法：自己進鏡打也幫忙選卡）
    cfg_mtime = (ROOT / "config.json").stat().st_mtime
    from bugreport import ShotSaver
    shots = ShotSaver()
    while True:
        try:  # 設定檔有變（例如用選擇器存了新順序）就自動重新載入
            m = (ROOT / "config.json").stat().st_mtime
            if m != cfg_mtime:
                cfg_mtime = m
                time.sleep(0.2)
                old, cfg = cfg, load_config()
                det.cfg = cfg
                if any(old.get(k) != cfg.get(k) for k in DEVICE_KEYS):  # 改了遊戲視窗標題
                    dev._wgc_stop()  # 舊的擷取別留在背景跑
                    dev = track_taps(make_device(cfg))
                    dev.watch_size(notify)
                auto_pick = cfg.get("auto_pick", True)
                if rs is not None:
                    rs.cfg = cfg
                retry = mctl is not None and mctl.refresh(cfg)
                cyc.refresh(cfg)
                if retry:  # 無法入場的屬性改選了出戰組合：陰陽之鏡已經結束也再去
                    cyc.new_day()
                print(f"[cfg ] 已套用新設定，優先順序：{cfg['priority']}，不要：{cfg.get('avoid', [])}")
        except Exception as e:
            print(f"[warn] 讀取設定失敗：{e}")
        try:
            screen = dev.screencap()
        except Minimized as e:
            now = time.time()
            if not min_t:
                min_t = now
                print(f"[warn] {e}")
            elif not min_warned and now - min_t >= MIN_WARN:
                min_warned = True
                notify("忍者喵喵：遊戲視窗已最小化",
                       "視窗最小化時無法讀取遊戲畫面。請還原 Google Play 遊戲視窗（被其他視窗遮住不影響），之後會自動繼續")
            time.sleep(1)
            continue
        except GameClosed:
            raise  # main() 寫這場紀錄、通知並停止（看廣告時關掉遊戲也走那裡）
        except Exception as e:
            print(f"[warn] {e}")
            time.sleep(1)
            continue
        if min_t:  # 最小化時印過 [warn]：還原了就印一行 [stat]，面板狀態列才不會一直停在最小化
            print("[stat] 遊戲視窗還原了，繼續自動操作")
            min_t, min_warned = 0.0, False
        try:
            res = det.analyze(screen)
        except Exception as e:
            print(f"[warn] {e}")
            time.sleep(1)
            continue

        battle = res.get("battle", True)
        if battle != shown_battle:  # 連續 5 張都一樣才印，避免動畫閃爍時洗版
            flip += 1
            if flip >= 5:
                shown_battle, flip = battle, 0
                print("[stat] 進入戰鬥畫面，開始自動操作" if battle
                      else f"[stat] 不在戰鬥畫面，暫停點擊（{res.get('battle_info', '')}）")
        else:
            flip = 0

        kind = res["kind"]
        if kind is not None:  # 角色大招：換一場要重來、轉盤 = Boss 被打倒了（後面處理選卡、轉盤會 continue，先告訴它）
            ult.pause(kind)
            if rs is not None:
                rs.speed.pause()
        def mode_now():
            """循環時照現在在哪邊：任務的進關方式／mirror／wait（陰陽之鏡都結束了，等飯糰）"""
            if not cyc.on:
                return run_mode(cfg, adv_flag)
            return play_mode(cfg) if cyc.side == "task" else cyc.side

        if cyc.on:
            cyc.seen(kind)
            if cyc.task_off and cyc.mirror_off:  # 兩邊都結束
                if rs is not None:
                    rs.finish()
                notify("忍者喵喵：已停止", cyc.report())
                print("[auto] 任務與陰陽之鏡皆已結束，已停止（按「開始」再執行一次）")
                return
            if cyc.side != cyc_side:  # 換邊：進關流程從頭來，別拿上次的時間算逾時
                cyc_side, phase = cyc.side, "idle"
                lobby, lobby_t, lobby_wait_t, goal_wait_t = {}, 0.0, 0.0, 0.0
                enter_t, enter_tries = 0.0, 0  # 飯糰不足擋下的不算進關失敗
                back_n = 0
                cyc.parked = False  # 換成等飯糰時可能在「任務」頁面：要先回主畫面才算停好
                if not cyc_known:  # 開始時猜錯邊：剛才那場不是任務。其他時候留著，「只進入一次」才知道打過了
                    once_fought = False
            cyc_known = cyc.known
        elif cyc_side is not None:  # 執行中關掉循環
            cyc_side, phase = None, "idle"
        mode = mode_now()
        if (mode == "mirror" or cyc.on) and mctl is None:  # 執行中把打法改成陰陽之鏡、循環隨時可能換過去
            mctl = mirror.Controller(cfg, nav)
        # 停在主畫面（雜貨店…抽獎 分頁）：自己點「大廳」分頁 →「任務」進任務大廳（2026-12-09 使用者要求：
        # 按了開始就要自己動）。主畫面也算認得的畫面：循環停在主畫面等飯糰時不能發「找不到關卡」通知
        on_main = not kind and not battle and nav is not None and nav.is_main(navigate.scaled(screen))
        # 主畫面剛出現先等 MAIN_SETTLE 秒；任務剛打完等 MAIN_SELF_GO 秒，讓遊戲自己進「任務」頁
        if self_go and (kind == "lobby" or (main_t and not on_main)):
            self_go = False  # 遊戲自己走開了（進「任務」頁、跳通行證頁），之後回主畫面照平常
        main_t = (main_t or time.time()) if on_main else 0.0
        if battle:
            battle_t, battle_over, self_go = time.time(), False, False
        elif kind in ("result", "fail", "clear"):
            # 模式不是陰陽之鏡、使用者自己進鏡打時不算：屬性頁只有陰陽之鏡模式才認得，頁面上又有返回鍵，
            # 不等 LOST_RECENT 秒的話，還沒按入場就被按返回鍵離開
            battle_over = mode == "mirror" or kind == "result" or \
                (kind == "fail" and rs is not None and rs.mode() != "mirror")
            self_go = mode != "mirror"
        settle = MAIN_SELF_GO if self_go else MAIN_SETTLE
        main_go = on_main and time.time() - main_t >= settle and time.time() - home_t > 2.5
        # 循環：每次經過主畫面都讀飯糰、決定去哪邊（數字只在「大廳」分頁上方；在別的分頁就先讓下面點「大廳」）
        if on_main and cyc.on:
            cyc.leftover = False
            cyc.parked = mode == "wait"
            if main_go and cyc.need_team:  # 開始時先到「任務」頁面記下出戰組合，到那裡再讀飯糰決定
                cyc.go_note()
                mode = mode_now()
            elif main_go and not cyc.task_off:
                s_main = navigate.scaled(screen)
                home = nav.task_score(s_main) >= navigate.TASK_TH
                if mode == "wait" and not cyc.due() and not (home and time.time() - cyc_look >= cycle.WAIT_LOOK):
                    main_go = False  # 停在主畫面等：不點，也不用一直讀
                elif home:
                    if cyc.read(s_main, "main"):
                        cyc_look = time.time()
                        cyc.decide(rice_due(cfg, play_mode(cfg), rice_skip))
                        mode = mode_now()
                        cyc.parked = mode == "wait"  # 剛決定要等：已經在主畫面了，別再點進「任務」頁面
                    else:
                        main_go = False  # 要連續兩張讀到一樣的
        # 等飯糰時停在主畫面：使用者可能在看別的頁面，不按返回、不通知找不到關卡
        idle = mode == "wait" and cyc.parked and not cyc.due()
        if main_go and not (mode == "wait" and idle):
            home_t = time.time()
            try:
                act = mctl.on_main(dev, screen, navigate.scaled(screen)) if mode == "mirror" \
                    else nav.to_lobby(dev, screen)
                if act:
                    print(f"[nav ] 主畫面：{act}")
            except Exception as e:
                print(f"[warn] 主畫面點擊失敗：{e}")
        # 凌晨 4 點換日：遊戲跳「通知：已改變日期。」（只有確認，沒有叉叉/返回鍵）→ 按確認後重新載入 → 標題畫面
        # 「TAP TO START」→ 主畫面（2026-12-11 使用者回報卡在這裡）。打法是什麼都按（不按就什麼都不能做），算認得的畫面
        reset = None
        if not kind and not battle and not on_main and nav is not None:
            reset = nav.reset_screen(navigate.scaled(screen))
        if reset:
            # 只有到了標題畫面才算載入完：按了通知的確認後，下一張常常還看得到通知（關閉動畫、點擊沒吃到），
            # 在這裡歸零的話載入期間的保護就沒了（2026-12-11 審查抓到）
            if reset[0] == "標題":
                if cyc.on and reset_t:  # 換日後陰陽之鏡開放的屬性不同：結束的屬性重新算（遊戲自己重開的標題畫面不算）
                    cyc.new_day()
                    mctl = mirror.Controller(cfg, nav)
                reset_t = 0.0
            # 換日這一串（載入約 30 秒、之後的彈窗）不算自動通關卡住：逾時從最後一張換日畫面重算，
            # 不然 3 星確認後的「回大廳」、戰鬥中換日的「不在戰鬥畫面」都可能超過 advance_timeout 被停掉
            phase_t = last_battle_t = time.time()
            if time.time() - reset_tap_t > 2.5:  # 等一下再補按（標題字淡入淡出、點擊偶爾會掉）
                reset_tap_t = time.time()
                try:
                    act = nav.pass_reset(dev, screen, reset)
                except Exception as e:
                    act = None
                    print(f"[warn] 換日畫面點擊失敗：{e}")
                if act:
                    print(f"[nav ] {act}")
                    if reset[0] == "通知":
                        reset_t = time.time()
        loading = bool(reset_t) and time.time() - reset_t < RESET_LOAD
        # 飯糰（體力）不夠：按「進入關門」跳「恢復飯糰」視窗。以前認不出來，按叉叉 → 再按進入關門 → 又跳出來，
        # 繞到 advance_timeout 才停（2026-12-16 使用者回報）。現在按叉叉關掉、通知、結束（使用者選的）。
        popup = not kind and not battle and not on_main and not reset and nav is not None \
            and not idle and nav.stamina_popup(navigate.scaled(screen))
        if not popup:
            popup_n = 0
        elif not cyc.on or popup_n < POPUP_TRIES:
            if cyc.on and time.time() - popup_t < 2:  # 剛按過叉叉，等它關掉
                time.sleep(cfg.get("interval", 0.05))
                continue
            try:
                act = nav.leave(dev, screen)
                if act:
                    print(f"[nav ] 「恢復飯糰」視窗：{act[1]}")
            except Exception as e:
                print(f"[warn] 關閉「恢復飯糰」視窗失敗：{e}")
            if rs is not None:
                rs.finish()
            if cyc.on:  # 循環：飯糰用完了，換陰陽之鏡（視窗後面的飯糰數量還看得到）
                popup_t, popup_n = time.time(), popup_n + 1
                # 只有剛按過進入關門跳的才是不夠；看飯糰廣告沒關掉、使用者自己按「＋」打開的，關掉就好
                if cyc.side == "task" and (phase == "entering" or time.time() - enter_t < 15):
                    try:
                        cyc.short(None if cyc.rice else cycle.read_rice(navigate.scaled(screen), "lobby"))
                    except Exception as e:
                        print(f"[warn] 讀飯糰數量失敗：{e}")
                        cyc.short()
                time.sleep(cfg.get("after_tap_delay", 0.8))
                continue
            notify("忍者喵喵：飯糰不足", "飯糰不足，無法進入關卡，已停止")
            print("[auto] 飯糰不足，無法進入關卡，已停止")
            return
        # 陰陽之鏡的頁面（試煉、屬性選擇、屬性頁）主迴圈的分類認不出來，交給 mirror.Controller：
        # 認得就算「認得的畫面」，不會被當成迷路去按返回鍵
        mirror_page = False
        if mode in ("mirror", "wait") and not idle and mctl is not None \
                and not kind and not battle and not on_main and not reset:
            try:
                if cyc.on and (mode == "wait" or cyc.due()):  # 飯糰應該夠了（或屬性都結束了）：回主畫面看
                    mirror_page, act = mctl.leave_mirror(dev, screen, mirror.scaled(screen))
                else:
                    mirror_page, act = mctl.step(dev, screen, mirror.scaled(screen), rs)
            except Exception as e:
                mirror_page, act = False, None
                print(f"[warn] 陰陽之鏡頁面處理失敗：{e}")
            if act:
                print(f"[鏡  ] {act}")
            # 打完回到鏡的頁面（屬性頁）就寫這場紀錄：鏡沒有大廳，以前要等下一場開始才寫，停止前打的最後一層會不見
            if mirror_page and rs is not None and rs.active and rs.outcome:
                rs.finish()
            if mirror_page:
                cyc.leftover = False
            if mctl.alert:
                notify("忍者喵喵：陰陽之鏡卡住", mctl.alert)
                print(f"[warn] 陰陽之鏡：{mctl.alert}")
                mctl.alert = None
            if mctl.stopped and cyc.on:  # 循環：只結束這個屬性，換下一個；都沒有了就看任務（2026-12-29 協作者要求）
                notify("忍者喵喵：陰陽之鏡無法入場", mctl.skip_blocked())
            if mctl.stopped:  # 選的隊伍不能打：不換別組，停下來讓使用者改
                if rs is not None:
                    rs.finish()
                notify("忍者喵喵：陰陽之鏡已停止", mctl.stopped + "，已停止")
                print(f"[warn] {mctl.stopped}，已停止")
                return
            if mctl.finished and cyc.on:
                if cyc.stop_mirror(mctl.plan.reasons()):
                    print(f"[鏡  ] {mctl.finished}，等待飯糰恢復後進入任務")
                mctl.finished = None
                continue  # 任務也結束了的話，下一輪開頭通知所有原因並停止
            if mctl.finished:
                if rs is not None:
                    rs.finish()
                notify("忍者喵喵：陰陽之鏡已完成", mctl.finished + "，已停止")
                print(f"[鏡  ] {mctl.finished}，已停止")
                return
        # 認不出來的畫面（設定、活動視窗…）停了 LOST_WARN 秒：通知使用者開到要打的關卡；
        # 回到認得的畫面再說一聲，面板狀態列的紅字才會換掉
        if kind or battle or on_main or mirror_page or reset or idle:
            if lost_warned:
                print(f"[stat] 找到了（{res.get('battle_info') or ('換日的' + reset[0] + '畫面' if reset else '戰鬥畫面')}），繼續自動操作")
            lost_t, lost_warned, known_t, leave_n, blank_n = 0.0, False, time.time(), 0, 0
            leave_total, leave_shot = 0, None
        elif not lost_t:
            lost_t = time.time()
        elif not lost_warned and not loading and time.time() - lost_t > LOST_WARN \
                and time.time() - dev.tapped_at > LOST_AFTER_TAP and (not known_t or time.time() - known_t > LOST_RECENT):
            lost_warned = True
            notify("忍者喵喵：找不到關卡", "請在遊戲裡打開要進入的關卡（「任務」頁面的關卡大門），之後會自動繼續")
        # 停在認不出來的畫面（通行證、禮包推銷、郵箱、換日後的簽到頁…）：有叉叉按叉叉、有返回鍵按返回鍵、有家🏠按家，回主畫面再走去大廳
        # 都沒有就點空白處（「刪除廣告禮包」推銷視窗只能這樣關，2026-12-12），一次迷路最多 BLANK_MAX 次、程式點擊後 BLANK_AFTER_TAP 秒內不點
        # （2026-12-09 使用者要求）。戰鬥判定可能漏好幾秒，剛打過仗就不按（看過結算／失敗／任務成功就不用等：
        # 2026-12-24 每場打完都跳 Xmas Login 簽到頁，56 場各多等約 19 秒）；同一個畫面按了 LEAVE_MAX 次還出不去
        # （按完畫面換了就重新計次，總共最多 LEAVE_TOTAL 次）就交給上面的通知。
        # 跟通知分開判斷：畫面上沒有叉叉/返回鍵時通知照樣會發（按過的話 tapped_at 會讓通知晚 LOST_AFTER_TAP 秒）
        leave_ok = (lost_t and nav is not None and not loading and time.time() - lost_t >= LEAVE_AFTER
                    and (battle_over or time.time() - battle_t > LOST_RECENT) and time.time() - leave_t > LEAVE_GAP
                    and leave_total < LEAVE_TOTAL)
        if leave_ok and leave_shot is not None and leave_n and thumb_diff(thumb(screen), leave_shot) > LEAVE_CHANGED:
            leave_n = 0   # 上一下按完換了畫面（關掉一個又跳下一個）：這個畫面重新計次
        if leave_ok and leave_n < LEAVE_MAX:
            try:
                tapped_at = dev.tapped_at
                # 打完後的載入畫面也認不出來，空白處照舊等 LOST_RECENT 秒才點
                act = nav.leave(dev, screen, blank=blank_n < BLANK_MAX and time.time() - tapped_at > BLANK_AFTER_TAP
                                                             and time.time() - battle_t > LOST_RECENT
                                                             and res.get("pause", 0) < BLANK_PAUSE)
            except Exception as e:
                act = None
                print(f"[warn] 按返回／叉叉失敗：{e}")
            if act:
                blank, act = act
                leave_t, leave_n, leave_total, leave_shot = time.time(), leave_n + 1, leave_total + 1, thumb(screen)
                if blank:
                    # 點空白處只是試試看，不算載入：別讓「找不到關卡」通知因為這下再晚 LOST_AFTER_TAP 秒
                    blank_n, dev.tapped_at = blank_n + 1, tapped_at
                print(f"[nav ] 認不出來的畫面：{act}")
        shots.add(screen, kind or ("battle" if battle else None))  # 問題回報用的最近截圖（背景存檔）
        if kind != last_kind:
            seen, handled = 0, False
        if battle or kind in ("cards", "wheel", "result", "fail"):
            # 離開大廳了：忘掉上次讀到的關卡號碼，回大廳時馬上重讀。3 星後大廳已經換成下一關，
            # 以前沿用舊號碼（那關看過「?」了）就直接按進入關門，下一關的「?」要到第二輪才讀
            lobby, lobby_t, lobby_wait_t = {}, 0.0, 0.0
        if kind == "lobby" and not lobby_wait_t:
            lobby_wait_t = time.time()

        # ---------- 這一場的狀態：開始/結束、技能欄 ----------
        if rs is not None:
            if kind in ("result", "fail", "lobby", "clear"):
                rs.end(kind, res.get("stars"))
            elif shown_battle and battle:
                rs.enter()
            if kind is None and battle and res.get("slots"):
                rs.on_bar(res["slots"], res.get("bar_icons"), res.get("lit", 1.0) >= cfg.get("ult_lit_min", 0.2),
                          res.get("bar_nums") if res.get("lit", 0) >= NUM_LIT else None)
            # 訓練資料：戰鬥中每 LIVE_EVERY 秒讀波數／經過時間（約 0.1 秒），結束畫面讀忍術傷害量和打到第幾波
            try:
                import battleinfo
                if kind is None and battle and rs.active and res.get("s") is not None \
                        and time.time() - live_t >= LIVE_EVERY:
                    live_t = time.time()
                    live = battleinfo.read_live(res["s"])
                    rs.on_live(live, res.get("wall"))
                    if cyc.on:
                        cyc.seen(None, live)
                if kind in ("result", "fail", "clear") and rs.active and res.get("s") is not None:
                    if kind != last_kind:
                        end_n, end_first_t = 0, time.time()
                    # 傷害量還沒讀到時常讀（失敗畫面的「成長的TIP」按掉後很快就會按確認），讀到後每秒一次等數字跳完
                    gap = END_EVERY if (rs.end_info or {}).get("damage") else END_RETRY
                    if end_n < END_MAX and time.time() - end_t >= gap:
                        end_t, end_n = time.time(), end_n + 1
                        rs.on_end_read(battleinfo.read_end(res["s"]), screen)
                if kind == "wheel" and last_kind != "wheel":
                    rs.event("wheel")
            except Exception as e:
                print(f"[warn] 讀戰鬥紀錄失敗：{e}")
            ev, rs.speed.event = rs.speed.event, None
            if ev and ev[0] == "slow":
                notify("忍者喵喵：遊戲卡頓", f"戰鬥速度只有平常的 {ev[1] / ev[2]:.0%}，點擊也可能沒有反應，請查看遊戲")
            elif ev:
                print(f"[stat] 戰鬥速度已恢復：{ev[1]:.1f} 倍")
        # ---------- 關卡資訊：大廳（關卡、屬性加成、主角）、「?」畫面（出現的妖魔）----------
        quick = (lobby_t and lobby.get("stage") is None and time.time() - lobby_t > LOBBY_RETRY
                 and time.time() - lobby_wait_t < LOBBY_SETTLE)  # 號碼還沒讀到：卡片可能還在動，很快再讀
        # 剛進大廳（從主畫面點「任務」、換關）畫面還在滑：等 LOBBY_SLIDE 秒再讀，不然主角頭像偏掉會被存成新角色
        # （2026-12-09 實機：同一個角色多存了 p0004、p0005）
        if det.stage is not None and kind == "lobby" and mode not in ("mirror", "wait") and time.time() - lobby_wait_t >= LOBBY_SLIDE \
                and (time.time() - lobby_t > 10 or quick):
            lobby_t = time.time()
            try:
                import ocr
                if not ocr.is_loaded():  # 第一次要載入 RapidOCR，先講一聲免得以為卡住
                    print("[stage] 在「任務」頁面：載入文字辨識中…")
                lobby = det.stage.read_lobby(res["s"])
                if lobby["stage"] is None and quick:
                    pass  # 還是沒讀到：上一次已經講過了，別每秒印一行
                elif lobby["stage"] is None:
                    print("[stage] 「任務」頁面：讀不到關卡號碼（卡片可能還在移動），稍後再讀")
                else:
                    print(f"[stage] 「任務」頁面：第 {lobby['stage']} 關，{lobby['buff_element'] or '?'}遁加成，"
                          f"出戰組合「{lobby['loadout']}」，主角 {lobby['char']}{'（新）' if lobby['char_new'] else ''}")
                if rs is not None:
                    rs.set_lobby(lobby)
            except Exception as e:
                print(f"[warn] 讀大廳資訊失敗：{e}")
        # 「?」視窗彈出動畫中標題還沒顯示完整，第一張就讀會把關卡號碼讀錯：連續兩張都是「?」畫面才讀
        if det.stage is not None and kind == "stage_info" and mode not in ("mirror", "wait") and not handled and seen >= 1:
            handled = True
            # 先判斷是不是程式點開的：讀 Boss 一隻要 7 秒以上，讀完再算會超過 15 秒，以前就這樣沒關掉、卡在「?」畫面
            ours = time.time() - info_tap_t < 15
            try:
                info = det.stage.read_info(res["s"])
                info_tries[info["stage"]] = 99  # 這關讀過了
                if ours and info_for is not None:
                    # 2026-12-03 第 153 關：「?」裡的號碼讀錯，大廳那關沒記到看過，8 秒後又點了一次「?」
                    info_tries[info_for] = 99
                    if info["stage"] != info_for:
                        print(f"[stage] 「?」裡讀到第 {info['stage']} 關，大廳是第 {info_for} 關，以大廳為準")
                        info["stage"] = info_for
                mons = "、".join(m["id"] + ("(BOSS)" if m["boss"] else "") for m in info["monsters"])
                print(f"[stage] 第 {info['stage']} 關妖魔：{mons}；{info['mult_raw']}")
                read_boss_traits(dev, det, info)
                for m in info["monsters"]:
                    m["traits"] = det.stage.traits(m["id"])
                if info.get("stage") is not None:
                    stage_bosses[info["stage"]] = [m["traits"] for m in info["monsters"] if m["boss"] and m.get("traits")]
                if rs is not None:
                    rs.set_info(info)
            except Exception as e:
                print(f"[warn] 讀關卡資訊失敗：{e}")
            if ours:  # 是程式點開的：讀完就關掉，回大廳後再進關
                time.sleep(0.3)
                now_res = det.analyze(dev.screencap())  # 讀 Boss 時畫面換過，按現在這張的確認
                if now_res.get("kind") == "stage_info":
                    dev.tap(*now_res["tap"])
                    info_close_t, info_close_n = time.time(), 1
                else:
                    print(f"[warn] 讀完關卡資訊後畫面不是「?」（{now_res.get('battle_info')}），沒按確認")
                last_kind = kind  # 沒走到迴圈下面的 last_kind，不設的話下一張同一畫面會再讀一次
                time.sleep(cfg.get("after_tap_delay", 0.8))
                continue

        # 讀完「?」按了確認，遊戲沒吃到（電腦版背景點擊偶爾會掉）：上面的 handled 要換畫面才重設，
        # 不重按就一直停在「?」畫面（2026-12-08 第 193 關）。2 秒後再按，最多再按 2 次
        if kind != "stage_info":
            info_close_t = 0.0
        elif handled and info_close_t and time.time() - info_close_t > 2:
            if info_close_n < 3:
                info_close_n += 1
                print(f"[auto] 關卡資訊（?）按了確認還沒關掉，再按一次（第 {info_close_n} 次）")
                dev.tap(*res["tap"])
                info_close_t = time.time()
                time.sleep(cfg.get("after_tap_delay", 0.8))
                continue
            print("[warn] 關卡資訊（?）按了 3 次確認都沒關掉，請手動關掉")
            info_close_t = 0.0

        if kind != "cards":
            prev_sig = None  # 判斷卡片「停住了沒」只比同一個選卡畫面裡的前後兩張
            if time.time() - last_cards_t > 2:  # 點完卡片中間會有幾張認不出選卡畫面，別因此歸零
                tap_key, tap_n = None, 0
        else:
            last_cards_t = time.time()
            if last_kind != "cards":
                cards_since = time.time()
        seen += 1
        last_kind = kind

        # ---------- 任務與陰陽之鏡循環 ----------
        if cyc.on:
            # 任務停止時留下的結算／失敗畫面：按確認離開（不然陰陽之鏡會把它當成鏡輸了一場，或停在結算不動）
            # 不是剛停止卻在陰陽之鏡看到任務結算：要一直都是才按。鏡的任務成功畫面剛跳出時先閃三顆星、還沒有標題，
            # 會被當成任務結算（2026-12-25 實機第 1079 層：一閃就按掉，成功被記成結算 0 星）
            stray = kind == "result" and mode in ("mirror", "wait") and not idle
            stray_t = (stray_t or time.time()) if stray else 0.0
            if (cyc.leftover and kind in ("result", "fail", "clear")) or (stray and time.time() - stray_t >= STRAY_RESULT):
                if time.time() - last_tap_t >= 2:
                    print("[auto] 按確認離開上一場的畫面")
                    dev.tap(*res["tap"])
                    last_tap_t = time.time()
                time.sleep(cfg.get("interval", 0.05))
                continue
            # 開始時在戰鬥中：之後的結算是這一場的，要算。任務停止後不看戰鬥（失敗畫面中間會閃過一張像戰鬥的）
            if kind in ("lobby", "mcards") or (battle and shown_battle and not cyc.task_off):
                cyc.leftover = False
            # 「任務」頁面：進關前（每次回到這裡、看完廣告、切關後）讀一次飯糰，不夠就換邊
            if kind != "lobby" or seen <= 1:
                lobby_ok = False
                if kind == "lobby":
                    cyc.new_screen()
            entering = phase == "entering" and time.time() - last_tap_t < ENTER_HOLD or time.time() - enter_t < ENTER_HOLD
            if kind == "lobby" and not lobby_ok and not cyc.task_off and not idle and not entering:
                if seen >= cfg.get("stable_frames", 2) and cyc.need_team:
                    try:
                        note_task_loadout(dev, det, cyc, res["s"])
                    except GameClosed:
                        raise
                    except Minimized:  # 主迴圈會等視窗還原，之後再記
                        cyc.team_noted, seen = False, 0
                    except Exception as e:
                        cyc.team_noted = True
                        print(f"[warn] 記錄任務的出戰組合失敗：{e}")
                elif seen >= cfg.get("stable_frames", 2):
                    lobby_ok = cyc.read(res["s"], "lobby")
                    if lobby_ok:
                        cyc.decide(rice_due(cfg, play_mode(cfg), rice_skip))
                if not lobby_ok or cyc.side != cyc_side:
                    time.sleep(cfg.get("interval", 0.05))
                    continue

        # ---------- 陰陽之鏡：4 選 2、任務成功、任務失敗 ----------
        # 打陰陽之鏡卻停在任務大廳／關卡「?」：按返回鍵回主畫面（主畫面會點「試煉」），任務那邊的讀關卡、點「?」、進關都不做
        if mode in ("mirror", "wait") and mctl is not None and kind in ("lobby", "stage_info"):
            if seen >= cfg.get("stable_frames", 2) and not idle:
                try:
                    act = mctl.leave_task(dev, screen, mirror.scaled(screen),
                                          "「任務」頁面" if kind == "lobby" else "關卡資訊「?」")
                except Exception as e:
                    act = None
                    print(f"[warn] 離開任務畫面失敗：{e}")
                if act:
                    print(f"[鏡  ] {act}")
                if mctl.alert:
                    notify("忍者喵喵：陰陽之鏡卡住", mctl.alert)
                    print(f"[warn] 陰陽之鏡：{mctl.alert}")
                    mctl.alert = None
            time.sleep(cfg.get("interval", 0.05))
            continue
        if kind == "mcards" and auto_pick:
            # 新的一場：選卡畫面是入場後第一個畫面，主迴圈的「進入戰鬥」要連續 5 張才算，可能比選卡晚；
            # 上一場任務成功／失敗後不到 60 秒就開下一場（任務模式靠回大廳結束一場，鏡沒有大廳）
            if rs is not None and (not rs.active or rs.outcome):
                rs.begin()
            if rs is not None:  # 上方「出現妖魔」是這場的妖魔：先存證據截圖，之後做好讀法再回頭讀
                rs.save_shot("mpick", screen)
                if rs.active and not (rs.stage or {}).get("mode"):
                    # 程式啟動時已在鏡的戰鬥中（沒經過屬性頁的 set_info）：4 選 2 畫面一定是鏡，紀錄別標成任務
                    rs.stage = {**(rs.stage or {}), "mode": "mirror"}
            try:
                mpick.step(dev, det, res, screen, cfg, rs, br, brainmod, run_id,
                           (rs.stage or {}).get("element") if rs is not None else None, ult=ult)
            except Exception as e:
                print(f"[warn] 陰陽之鏡選卡失敗：{e}")
            time.sleep(cfg.get("interval", 0.05))
            continue
        if mode == "mirror" and kind in ("clear", "fail") and seen >= cfg.get("stable_frames", 2):
            # 先讀完忍術傷害量再按確認（最多等 END_WAIT 秒）：任務成功要連續兩次讀到一樣的（數字跳完了）；
            # 任務失敗第一下是關掉「成長的TIP」，關掉後（handled）讀到傷害量才按確認
            if rs is not None and rs.active and time.time() - end_first_t < END_WAIT and (
                    (kind == "clear" and not rs.end_stable)
                    or (kind == "fail" and handled and not (rs.end_info or {}).get("damage"))):
                time.sleep(cfg.get("interval", 0.05))
                continue
            # handled = 這個畫面已經按過確認了：還在就再按一次，不重算輸贏
            if kind == "clear":
                act = mctl.on_clear(dev, screen, res["s"], res["tap"], handled)
            else:
                act = mctl.on_fail(dev, res["tap"], handled)
            if act:
                print(f"[鏡  ] {act}")
                if kind == "clear" and not handled and cyc.on:  # 打贏的層可能給飯糰：加進估計（同一個畫面只算一次）
                    got = cyc.won(mctl.level or (rs.where.get("floor") if rs is not None else None))
                    if got:
                        print(f"[auto] {got}")
                handled = True
            time.sleep(cfg.get("after_tap_delay", 0.8))
            continue

        # ---------- 自動通關：3 星就按確認、進下一關；沒 3 星（含失敗）就通知並停手 ----------
        advance = mode in ("latest", "repeat")
        now = time.time()
        timeout = cfg.get("advance_timeout", 90)
        stable = seen >= cfg.get("stable_frames", 2)
        tapped = False

        def stop_run(title, msg):
            """任務結束：通知。平常主迴圈接著停止；循環時只是這次執行不再進入任務，接著陰陽之鏡（使用者 2026-12-25）"""
            nonlocal phase, retry_stage
            phase, retry_stage = "halted", None  # 循環還會繼續跑：之後再進入任務時重新算重試
            if cyc.on:
                cyc.stop_task(msg)
            if cyc.on and not cyc.mirror_off:
                notify("忍者喵喵：任務已停止", msg + "，本次執行不再進入任務")
            elif not cyc.on:  # 循環時兩邊都結束：下一輪開頭一次通知所有原因
                notify(title, msg + "，已停止")

        # ---------- 陰陽之鏡換過出戰組合：進入任務前換回任務用的那組（要在依 Boss 換之前） ----------
        if kind == "lobby" and det.stage is not None and stable and lobby and now - info_tap_t > 2:
            import loadouts
            if not cyc.on:
                try:
                    loadouts.mirror_clear()  # 沒開循環：照「任務」頁面目前顯示的
                except OSError as e:
                    print(f"[warn] 清除出戰組合紀錄失敗：{e}")
            elif back_n < BACK_TRIES:
                try:
                    done = restore_task_loadout(dev, det, lobby.get("loadout"))
                except GameClosed:
                    raise
                except Minimized:  # 不算一次：主迴圈會等視窗還原，之後再換
                    seen = 0
                    continue
                except Exception as e:
                    print(f"[warn] 換回任務的出戰組合失敗：{e}")
                    done = False
                back_n = back_n + 1 if done is False else BACK_TRIES
                if done is False and back_n >= BACK_TRIES:  # 不用錯的組合進入任務（2026-12-26 使用者選的）
                    stop_run("忍者喵喵：自動通關未達成", f"無法換回出戰組合{loadouts.task_label()}")
                    print(f"[auto] 無法換回出戰組合{loadouts.task_label()}")
                    continue
                if done is not None:
                    lobby_t = 0.0  # 重讀大廳（配裝名稱、主角）
                    seen = 0
                    continue

        # ---------- 依這關 Boss 的免疫換配裝：讀完「?」回到大廳、進關前，每關一次 ----------
        # read_stage_info = 面板「自動換出戰組合」：2026-12-23 擁有者要求「?」一定會讀，這個開關只管換不換（欄位名沒改）
        st_now = lobby.get("stage")
        if kind == "lobby" and det.stage is not None and cfg.get("read_stage_info", True) and stable                 and st_now in stage_bosses and st_now not in loadout_done and lobby.get("loadout")                 and now - info_tap_t > 2:
            loadout_done.add(st_now)
            if stage_bosses[st_now] and choose_loadout(dev, det, lobby["loadout"], stage_bosses[st_now], cfg):
                lobby_t = 0.0  # 換了配裝：重讀大廳（配裝名稱、主角）
                seen = 0
                continue

        # 結算畫面：星星是一顆顆彈出來的，動畫中的金色光芒可能被多算成一顆星。
        # 所以不管幾星都先等 result_wait 秒，最後 result_check 秒內「每一張」都是 3 星才算 3 星。
        # 不是 3 星時不馬上定案：星星只會越亮越多，電腦慢、動畫還沒播完時第三顆可能還沒亮，
        # 以前等滿 result_wait 那一刻只看一次就停手，3 星被當成 2 星（2026-12-08 有人反映）。
        # 要 result_check 秒內每張星數都一樣才算數；一直不穩定就最多再等 RESULT_SETTLE_MAX 秒。
        if kind == "result":
            result_since = result_since or now
            star_hist.append((now, res["stars"]))
        else:
            result_since, star_hist, result_waiting = None, [], False
        if kind == "result":
            result_ready, result_settled, stars, recent = settle_stars(
                star_hist, now, result_since, cfg.get("result_wait", 6), cfg.get("result_check", 2))
        else:
            result_ready, result_settled, stars, recent = False, False, 0, []
        three_star = result_settled and stars >= 3
        # 「3星自動進下一關」底下的子選項「沒3星但通關也繼續」（2026-12-05 使用者要求）：
        # 有通關就至少 1 星（失敗是另一個畫面 kind == "fail"），所以 1~2 星也按確認、進下一關
        # 打法：重複打同一關 = 有結算就繼續（場數到了另外停）；一直打最新一關 = 3 星，或沒 3 星但選了打下一關
        partial = result_settled and stars < 3
        go_on = three_star or (mode == "repeat" and result_settled) or \
            (mode == "latest" and partial and stars >= 1 and latest_partial(cfg) == "next")
        # 任務失敗只重試一次（2026-12-25 擁有者要求）：retry_stage 有值 = 這場就是重試的那場
        # 換了進關方式或選項就不重試了，不然會被當成重試過（循環暫時換到陰陽之鏡時留著，回來再重試）
        if mode in ("once", "repeat") or latest_fail(cfg) != "retry":
            retry_stage = None
        repeat_n = max(1, int(cfg.get("repeat_times", 10) or 1))

        def finish_repeat(done):
            """重複打同一關打滿場數：寫這場紀錄、通知、程式停止（結算畫面不按確認，留給使用者看）"""
            if rs is not None:
                rs.end(kind, stars if kind == "result" else None)
                rs.finish()
            stop_run("忍者喵喵：已完成", f"第 {played_stage or '?'} 關已進入 {repeat_done} 次（最後一次{done}）")
            if not cyc.on:
                print(f"[auto] 重複進入同一關已滿 {repeat_done} 次，已停止（按「開始」再執行一輪）")

        def save_result(n):
            try:  # 留結算畫面，判斷錯時可以回頭看
                d = ROOT / "logs" / "result"
                d.mkdir(parents=True, exist_ok=True)
                olds = sorted(d.glob("*.jpg"))
                for o in olds[:max(0, len(olds) - 29)]:
                    o.unlink()
                imwrite(d / f"result_{time.strftime('%m%d_%H%M%S')}_{n}star.jpg", screen)
            except Exception as e:
                print(f"[warn] 存結算畫面失敗：{e}")

        def halt(msg):
            stop_run("忍者喵喵：自動通關未達成", msg)
            print(f"[auto] {msg}")

        # 任務獎勵 2 倍：星數定案（任務成功）後、按確認之前看一支廣告。看完回到同一個結算畫面，星數重新等一次
        if battle or kind == "lobby":
            double_tried = False
        if kind == "result" and result_settled and not double_tried and double_due(cfg, mode):
            double_tried = True
            if result_double(dev) == "restarted" and advance and phase == "battle":
                # 廣告卡住、重開了遊戲：結算畫面沒了（任務獎勵已經領了），照這場星數當作按過確認，
                # 不然一直等不到結算畫面，advance_timeout 後被當成卡住停掉
                save_result(stars)
                print(f"[auto] 本場 {stars} 星；觀看加倍廣告時重新啟動遊戲，視為已按確認")
                if mode == "repeat":
                    repeat_done += 1
                    if repeat_done >= repeat_n:
                        finish_repeat(f" {stars} 星")
                        if cyc.on:
                            continue
                        return
                elif not go_on:
                    halt(f"本場僅 {stars} 星")
                else:
                    retry_stage = None
                if phase != "halted":
                    phase = "to_lobby"
            phase_t = last_tap_t = last_battle_t = time.time()   # 看廣告的 1～3 分鐘不算卡住
            result_since, star_hist, seen = None, [], 0
            continue

        if advance and battle:
            if phase != "battle":
                print("[auto] 戰鬥中")
            phase, last_battle_t, result_since = "battle", now, None
        elif advance and phase == "battle":
            if result_ready and not result_settled:
                if not result_waiting:
                    result_waiting = True
                    print(f"[auto] 結算星數還在變（最近 {recent}），再看一下")
            elif result_ready:  # 等星星動畫播完、星數穩定才判斷
                result_waiting = False
                save_result(stars)
                how = (f"最近 {len(recent)} 張都是 {stars} 星" if len(set(recent)) == 1
                       else f"等了 {RESULT_SETTLE_MAX} 秒星數還在變，照最後連續的 {stars} 星：{recent}")
                if mode == "repeat":
                    repeat_done += 1
                    print(f"[auto] 第 {repeat_done}/{repeat_n} 場：{stars} 星（{how}）")
                    if repeat_done >= repeat_n:
                        finish_repeat(f" {stars} 星")
                        if cyc.on:
                            continue
                        return
                    dev.tap(*res["tap"]); tapped = True
                    phase, phase_t, last_tap_t = "to_lobby", now, now
                elif three_star:
                    print(f"[auto] 3 星通關（{how}）→ 確認")
                    if retry_stage is not None:
                        print(f"[auto] 第 {retry_stage} 關重試後達到 3 星，接著進入最新一關")
                        retry_stage = None
                    dev.tap(*res["tap"]); tapped = True
                    phase, phase_t, last_tap_t = "to_lobby", now, now
                elif go_on:
                    print(f"[auto] 通關 {stars} 星（{how}；已選「進入下一關」）→ 確認、進入下一關")
                    retry_stage = None
                    dev.tap(*res["tap"]); tapped = True
                    phase, phase_t, last_tap_t = "to_lobby", now, now
                else:
                    halt(f"本場僅 {stars} 星（{how}）")
            elif kind == "fail" and stable and mode == "repeat":
                save_result(0)
                repeat_done += 1
                print(f"[auto] 第 {repeat_done}/{repeat_n} 場：任務失敗")
                if repeat_done >= repeat_n:
                    finish_repeat("任務失敗")
                    if cyc.on:
                        continue
                    return
                print("[auto] 任務失敗 → 確認、再打一場")
                dev.tap(*res["tap"]); tapped = True
                phase, phase_t, last_tap_t = "to_lobby", now, now
            elif kind == "fail" and stable:
                save_result(0)
                if latest_fail(cfg) != "retry":
                    halt("任務失敗")
                elif retry_stage is not None and played_stage is not None:  # 真的重新進關後又失敗
                    halt(f"第 {retry_stage} 關重試後仍任務失敗")
                elif retry_stage is not None:  # 還沒重新進關：同一個失敗畫面中間閃過一張像戰鬥的，再按確認就好
                    dev.tap(*res["tap"]); tapped = True
                    phase, phase_t, last_tap_t = "to_lobby", now, now
                else:
                    if played_stage is None:  # 開始時已經在戰鬥中、沒經過大廳：從失敗畫面讀這關是第幾關
                        import stageinfo
                        played_stage = stageinfo.result_stage(screen)
                    if played_stage is None:  # 不知道哪關就別按確認：回大廳後不確定會停在哪關
                        halt("任務失敗，無法讀取關卡號碼，未重試")
                    else:
                        # latest_at 要清掉：重試完大廳會停在這關，它剛好是按過 📍 的那關的話就不會再跳到最新一關，又打同一關
                        # played_stage 清掉、進關時才會再有值：用來分辨是不是真的重試過
                        retry_stage, played_stage, latest_at = played_stage, None, None
                        print(f"[auto] 任務失敗（已選「重試關卡一次」）→ 確認、重試第 {retry_stage} 關")
                        dev.tap(*res["tap"]); tapped = True
                        phase, phase_t, last_tap_t = "to_lobby", now, now
            elif kind == "lobby" and stable:
                halt("戰鬥結束後直接回到「任務」頁面，未出現結算畫面")
            elif now - last_battle_t > timeout:
                halt(f"超過 {timeout} 秒不在戰鬥畫面，也未出現結算畫面（可能失敗或卡住）")
        elif advance and phase in ("idle", "to_lobby", "entering"):
            look = det.stage is not None and phase != "entering"
            want_info = (look and lobby.get("stage") is not None
                         and info_tries.get(lobby.get("stage"), 0) < 2 and now - info_tap_t > 5)
            # 還沒讀到這次大廳的關卡號碼：卡片在換關的動畫中，先別找「?」、別切關也別進關
            settling = det.stage is not None and lobby.get("stage") is None and now - lobby_wait_t < LOBBY_SETTLE
            # 點了「?」還沒看到關卡資訊畫面（動畫中）：先別按進入關門
            info_wait = now - info_tap_t < 5 and info_tries.get(lobby.get("stage"), 0) < 99
            # 打法要的關卡：重複打同一關 = 指定的分頁和關卡；一直打最新一關 = 不在選的分頁（latest_tab）、
            # 或有「>」（後面還有關）就切過去按 📍 跳到最新一關，任務失敗要重試就先回到失敗的那關（取代以前通關後按「>」換一關）
            goal = None
            if mode == "repeat":
                goal = (cfg.get("repeat_tab") or "lower", max(1, int(cfg.get("repeat_stage", 1) or 1)))
            elif mode == "latest":
                tab = cfg.get("latest_tab") or "lower"
                if retry_stage is not None and play_tab not in (None, tab):
                    print(f"[auto] 任務種類已變更，不再重試第 {retry_stage} 關")
                    retry_stage = None
                if retry_stage is not None:
                    goal = (play_tab, retry_stage)  # 開始時已經在戰鬥中不知道是哪個分頁（None）：不切分頁
                elif kind == "lobby" and nav is not None and nav.lobby_tab(res["s"]) != tab:
                    goal = (tab, "latest")  # 分頁不對：關卡號碼讀不到也要先切，不然會進錯任務
                elif kind == "lobby" and lobby.get("stage") is not None and lobby["stage"] != latest_at \
                        and det.stage is not None and det.stage.find_next(res["s"]) is not None:
                    goal = (tab, "latest")
            if not (kind == "lobby" and goal and goal[1] != "latest" and lobby.get("stage") != goal[1]):
                goal_wait_t = 0.0
            need = False
            if goal and nav is not None and kind == "lobby" and stable and not info_wait and not settling \
                    and (lobby.get("stage") is not None or goal[1] == "latest"):
                tab, want_st = goal
                need = (tab is not None and nav.lobby_tab(res["s"]) != tab) or \
                    (want_st != "latest" and lobby["stage"] != want_st) or want_st == "latest"
            if need and nav_fail >= 2:
                halt("無法切換到要進入的關卡（" + (f"第 {goal[1]} 關" if goal[1] != "latest" else "最新一關")
                     + "；可能尚未開放，或有通關寶箱未領取而無法切換）")
            elif need:
                where = (f"{navigate.TAB_NAMES[goal[0]]} " if goal[0] else "") + \
                    (f"第 {goal[1]} 關" if goal[1] != "latest" else "最新一關")
                print(f"[auto] 「任務」頁面是第 {lobby.get('stage') or '?'} 關 → 切到{where}")
                from_tab = play_tab or nav.lobby_tab(res["s"])
                got = nav.goto(dev, goal[0], goal[1])
                if got is None:
                    nav_fail += 1
                else:
                    nav_fail = 0
                    print(f"[auto] 已切到第 {got} 關")
                    if goal[0]:
                        if from_tab != goal[0]:  # 換了任務種類：同號碼是不同的關，怪物資訊、出戰組合要重看
                            info_tries, stage_bosses, loadout_done = {}, {}, set()
                        play_tab = goal[0]
                    if goal[1] == "latest":
                        latest_at = got
                tapped = True
                lobby, lobby_t, lobby_wait_t = {}, 0.0, time.time()  # 換了關：重讀大廳
                played_stage = None
            elif kind == "fail" and (mode == "repeat" or phase == "to_lobby") and now - last_tap_t >= 2:
                # 失敗畫面按了確認還在（第一下只關掉「成長的TIP」）：再按
                dev.tap(*res["tap"]); tapped = True
                last_tap_t = now
            elif need or tapped or (kind == "lobby" and (info_wait or settling)):
                pass
            elif kind == "lobby" and goal and goal[1] != "latest" and lobby.get("stage") != goal[1]:
                # 要打指定的關，還沒讀到號碼（或讀錯）：等大廳重讀，不進錯的關。一直讀不到就停下來通知，
                # 不然會永遠停在這裡（後面「按了之後卡住」的逾時在同一串 elif 裡輪不到）
                goal_wait_t = goal_wait_t or now
                if now - goal_wait_t > timeout:
                    halt(f"在「任務」頁面 {timeout} 秒仍無法讀取關卡號碼，無法確認是否為第 {goal[1]} 關，暫不進關")
            elif kind == "lobby" and stable and phase != "entering" and rice_due(cfg, mode, rice_skip):
                print("[auto] 「任務」頁面 → 飯糰廣告可以看了，先觀看飯糰廣告")
                rice_skip = lobby_rice(dev)
                tapped = True
                phase_t = last_tap_t = last_battle_t = time.time()   # 看廣告的 1～3 分鐘不算卡住
            elif kind == "lobby" and stable and want_info:
                st = lobby["stage"]
                info_tries[st] = info_tries.get(st, 0) + 1
                q = det.stage.find_q(res["s"])
                if q is None and info_tries[st] < 2:
                    print(f"[auto] 「任務」頁面：找不到第 {st} 關的怪物資訊按鈕，5 秒後再找一次")
                    info_tap_t = now  # info_wait 會先等 5 秒
                elif q is None:
                    print(f"[auto] 「任務」頁面：第 2 次仍找不到第 {st} 關的怪物資訊按鈕，這關不看怪物資訊")
                    info_tries[st] = 99
                else:
                    print("[auto] 「任務」頁面 → 先看怪物資訊")
                    import stageinfo
                    dev.tap(*stageinfo.tap_point(screen, q))
                    tapped = True
                    info_tap_t = last_tap_t = now
                    info_for = lobby.get("stage")
            elif kind == "lobby" and stable and (phase != "entering" or now - last_tap_t >= 3):
                if look and lobby.get("stage") is None:
                    print(f"[auto] 「任務」頁面：{LOBBY_SETTLE} 秒都讀不到關卡號碼，這關不看怪物資訊")
                print("[auto] 「任務」頁面 → 進入關門")
                dev.tap(*res["tap"]); tapped = True
                played_stage, next_tries = lobby.get("stage"), 0
                play_tab = (nav.lobby_tab(res["s"]) if nav is not None else None) or play_tab
                if phase != "entering":
                    phase_t = now
                phase, last_tap_t = "entering", now
            elif go_on and \
                    (phase == "idle" or now - last_tap_t >= 3):  # 只重按還看得到 3 星（或有開沒 3 星也繼續）的結算畫面
                print(f"[auto] {min(recent)} 星結算 → 確認")
                dev.tap(*res["tap"]); tapped = True
                if phase != "to_lobby":
                    phase_t = now
                phase, last_tap_t = "to_lobby", now
            elif phase != "idle" and now - phase_t > timeout:
                where = "按確認後未回到「任務」頁面" if phase == "to_lobby" else "按「進入關門」後未開始戰鬥"
                stop_run("忍者喵喵：自動通關卡住", f"{where}（超過 {timeout} 秒）")

        # 自動通關沒達成（沒 3 星、失敗、卡住）：程式自己停止（2026-12-05 使用者要求；以前是暫停、
        # 讀完下一關的「?」就停在大廳等使用者自己按進入關門，看起來像卡住）。這場的紀錄平常回到大廳才寫，先寫掉
        if advance and phase == "halted":
            if rs is not None:
                rs.finish()
            if cyc.on:
                continue
            print("[auto] 自動通關未達成條件，已停止（按「開始」再執行一次）")
            return

        # 只打一場（有勾看關卡資訊、沒勾 3 星自動進下一關）打完：寫這場的紀錄、通知、程式自己停止
        # （2026-12-08 使用者要求；以前停在結算畫面但主迴圈還在跑，使用者按停止時這場還沒回大廳、紀錄沒寫）。
        # 程式開始時已經在戰鬥中也算這一場。結算畫面不按確認，留給使用者看
        if mode == "once":
            if battle and kind in (None, "cards", "wheel"):
                once_fought = True
            done = None
            if once_fought and result_settled:
                save_result(stars)
                done = f"{stars} 星通關"
            elif once_fought and kind == "fail" and stable:
                save_result(0)
                done = "任務失敗"
            elif once_fought and kind == "lobby" and stable:
                done = "已回到「任務」頁面"
            if done:
                if rs is not None:
                    rs.end(kind, stars if kind == "result" else None)
                    rs.finish()
                where = f"第 {once_stage} 關" if once_stage is not None else "本場"
                stop_run("忍者喵喵：已完成", f"{where}：{done}")
                if cyc.on:
                    continue
                print(f"[auto] 只進入一次已完成（{where}：{done}），已停止（按「開始」再進入一次）")
                return

        # 沒開自動通關：在大廳停住時也自己點「?」看這關的妖魔、讀還沒見過的 Boss，
        # 讀完關掉回大廳，不按進入關門（使用者 2026-12-04：在大廳按開始、沒開自動通關，以前都不會讀 Boss）。
        # 每關最多試 2 次；要先讀到這次大廳的關卡號碼，且大廳停住約 1 秒（別跟使用者的操作搶）
        if not tapped and not advance and kind == "lobby" and det.stage is not None \
                and seen >= max(3, cfg.get("stable_frames", 2)) \
                and lobby.get("stage") is not None and now - lobby_t < 12 \
                and info_tries.get(lobby["stage"], 0) < 2 and now - info_tap_t > 8:
            info_tries[lobby["stage"]] = info_tries.get(lobby["stage"], 0) + 1
            q = det.stage.find_q(res["s"])
            if q is None:
                print(f"[stage] 在大廳：找不到第 {lobby['stage']} 關的「?」")
                info_tap_t = now  # 8 秒後再找一次（最多 2 次）
            else:
                n = info_tries[lobby["stage"]]
                print(f"[stage] 在大廳：先點「?」看第 {lobby['stage']} 關的妖魔和 Boss（每關只看一次，讀完會關掉）"
                      + (f"（第 {n} 次；已讀過的關：{sorted(k for k, v in info_tries.items() if v >= 99 and k)}）" if n > 1 else ""))
                import stageinfo
                dev.tap(*stageinfo.tap_point(screen, q))
                tapped = True
                info_tap_t = now
                info_for = lobby["stage"]
        # 打法「只打一場」（play_mode = once，見 screens.md「進關方式（打法）」）：看完這關的資訊自己進關，只打這一場，
        #   打完停在結算/失敗畫面（不按確認、不進下一場；按停止再開始 = 再打一場）。
        #   一直打最新一關／重複打同一關走上面 advance 那段
        once = mode == "once"
        if once != once_prev:
            if once and once_prev is not None:
                entered_once, enter_tries = False, 0
            once_prev = once
        if once and not entered_once and enter_t and battle:
            entered_once = True
            print("[auto] 已進關；這場完成後停止，不會再自動進入下一場")
        if not tapped and once and not entered_once and kind == "lobby" \
                and seen >= max(3, cfg.get("stable_frames", 2)) and now - info_tap_t > 2 and now - enter_t > 5:
            st = lobby.get("stage")
            tries = info_tries.get(st, 0)
            info_done = (det.stage is None
                         or (st is None and lobby_wait_t and now - lobby_wait_t >= LOBBY_SETTLE)  # 一直認不出關卡號碼：別一直等
                         or tries >= 99 or (tries >= 2 and now - info_tap_t > 8))
            if info_done and enter_tries >= 3:
                print("[warn] 按了 3 次進入關門都沒開始戰鬥，不再自動進關")
                entered_once = True
                if cyc.on:
                    stop_run("忍者喵喵：自動通關卡住", "按「進入關門」後未開始戰鬥")
                    continue
            elif info_done:
                print("[auto] 讀完關卡資訊 → 進入關門（只進入一次）")
                dev.tap(*res["tap"]); tapped = True
                once_stage = lobby.get("stage")
                enter_t, enter_tries = now, enter_tries + 1
        if tapped:
            seen = 0
            time.sleep(cfg.get("after_tap_delay", 0.8))
            continue

        if kind == "cards" and seen >= cfg.get("stable_frames", 2) and not handled:  # 連續兩張都看到才動作，避免卡片動畫還沒播完
            cards = res["cards"]
            # 卡片是一張張滑進來的，滑到一半時圖示和文字位置會偏掉。
            # 快速路徑：三張圖示都認得、三張卡也都在資料庫 → 第一張截圖就點（偏掉的卡分數會不夠，走不到這裡）。
            # 慢速路徑：有沒見過的圖示/新卡 → 要等前後兩張截圖的卡片幾乎一樣（停住了）才存，免得存到動畫中的半成品。
            sig = np.hstack([cv2.resize(cv2.cvtColor(c["card"], cv2.COLOR_BGR2GRAY), (32, 72),
                                        interpolation=cv2.INTER_AREA) for c in cards]).astype(np.float32)
            # 比的是至少 0.25 秒前的那張：視窗模式一張只要 0.04 秒，相鄰兩張太接近，滑動中的卡也會像停住
            now_t = time.time()
            diff = 999
            if prev_sig is not None and prev_sig.shape == sig.shape and now_t - prev_sig_t >= 0.25:
                diff = float(np.abs(sig - prev_sig).mean())
            if prev_sig is None or prev_sig.shape != sig.shape or now_t - prev_sig_t >= 0.25:
                prev_sig, prev_sig_t = sig, now_t
            # 停住的兩張 diff 約 0.25；卡片差 4 像素就約 3.4
            settled = diff < cfg.get("settle_diff", 3) or now_t - cards_since >= 3  # 一直沒停住也別卡死
            # 彈出動畫中壓扁的卡也可能連續兩張一樣（2026-12-26 三張都壓扁、圖示都認不出來就存了）：再等
            if settled and now_t - cards_since < HALF_WAIT and any(c["name"] == "?" and half_open(c["card"]) for c in cards):
                settled = False
            confirm_more = not settled
            if confirm_more:
                # 一張截圖只要 0.04 秒，第一張認得就點時卡片常常還在滑進來，遊戲不吃
                # （2026-12-03 一場 35 次選卡有 15 次要 1 秒後重點）。等卡片停住再點，只多約 0.3 秒
                time.sleep(cfg.get("interval", 0.05))
                continue
            # 同一組卡重點要隔一陣子（CARD_RETRY_GAPS），等的時候不睡、繼續看畫面：你自己選了卡就馬上接著處理戰鬥
            # （只比卡面：這時沒認出的圖示還是「?」，系列名跟點的時候不一定一樣）
            if now_t < retry_at and tap_sig is not None and tap_sig.shape == sig.shape \
                    and float(np.abs(sig - tap_sig).mean()) < cfg.get("settle_diff", 3):
                time.sleep(cfg.get("interval", 0.05))
                continue
            if confirm_more and any(c["name"] == "?" for c in cards):
                time.sleep(cfg.get("interval", 0.05))
                continue
            for c in cards:
                if c["name"] == "?":
                    half = half_open(c["card"])
                    fam, p, kind = family_by_title(c, det, rs.tree if rs is not None else None, save=not half)
                    if fam:
                        c["name"] = fam
                        if p is None:
                            print(f"[new ] 卡片還沒完全展開，用標題認成 {fam}，圖示不存")
                            continue
                        kind = {"tree": f"卡片標題是 {fam} 系列",
                                "own": f"「{fam}」的圖示是卡片自己的，不是系列的圖示"}.get(
                            kind, f"技能樹沒有「{fam}」這張卡，用標題當名稱")
                        if p.parent.name == ULT:
                            kind += "；卡面是角色大招卡，記成大招"
                        print(f"[new ] 圖示沒認出來（{c['score']:.2f}），{kind}，圖示存成參考圖 {p.relative_to(ROOT)}")
                        continue
                    if half:
                        print("[new ] 卡片還沒完全展開，圖示和標題都認不出來，不存")
                        continue
                    p = save_unknown(c["icon"], c["card"])
                    c["name"] = "?" + p.stem
                    if c.get("ult"):
                        if cfg.get("auto_pick", True):
                            print(f"[new ] 偵測到未收錄的角色大招卡「{c.get('_title') or p.stem}」，"
                                  f"先以大招打分；選中後將確認右側出現大招按鈕再收錄")
                        else:
                            print(f"[new ] 偵測到未收錄的角色大招卡「{c.get('_title') or p.stem}」"
                                  f"（手動選卡模式，不會自動選取與收錄）")
                    else:
                        print(f"[new ] 發現沒見過的技能圖示，已存到 {p.relative_to(ROOT)}")
            names = [f"{c['name']}({c['score']:.2f})" for c in cards]
            # 點擊前只「查」卡片 id（三張平行查、不寫檔）；存檔、新增卡片、OCR 都等點完再做
            found = [None] * len(cards)
            if det.db is not None:
                det.db.reload_if_changed()  # 選擇器裡手動合併/刪除過
                def _lookup(c):
                    try:
                        return det.db.lookup(c["card"], c["name"])
                    except Exception as e:
                        print(f"[warn] 卡片查詢失敗：{e}")
                        return None
                found = list(pool.map(_lookup, cards))
                if confirm_more and any(f is None or not f[0] for f in found):
                    # 第一張就有資料庫裡沒有的卡：可能是新卡，也可能是動畫中的半成品，再看一張確認
                    time.sleep(cfg.get("interval", 0.05))
                    continue
                for c, f in zip(cards, found):
                    if f is not None and f[0]:
                        c["id"] = f[0]

            def record():
                """點擊後：把三張卡記進資料庫（新卡在這裡才拿到 id）"""
                if det.db is None:
                    return
                for c, f in zip(cards, found):
                    try:
                        cid, is_new = det.db.observe(c["card"], c["name"], c["icon"], found=f,
                                                       tree=rs.tree if rs is not None else None)
                        c["id"] = cid or ""
                        if cid is None:
                            print(f"[card] {c['name']} 的卡片被東西蓋住或還沒完全展開，不存成新卡")
                        elif is_new:
                            print(f"[card] 新卡片 {c['id']}：{det.db.label(c['id'])}")
                    except Exception as e:
                        print(f"[warn] 卡片存檔失敗：{e}")

            if rs is not None:  # 卡片 → 技能樹節點；出了某系列的升級卡 = 已經有那個系列
                # 有的帳號一進關（00:00）就出第一組卡，比「連續 5 張戰鬥畫面」早：這裡就要開始新的一場，
                # 不然第一張卡沒記到，選的新技能還會被當成開場技能（2026-12-31 問題回報：50 場有 44 場）
                rs.enter()
                for c in cards:
                    c["node"] = rs.node_of(c)
                # 資料庫還沒有的卡（第一次出現，點完才存）：點之前先讀標題/等級/效果對技能樹節點，
                # 不然只看得到系列偏好，看不到新技能、解鎖、封鎖、合成（每張約 0.1 秒，只有新卡才讀）。
                # 圖示不明的卡（?unknown_…，例如換成造型圖示的穿透強化）也要讀：每次存的未知名稱可能不同，lookup 只比同系列，
                # 資料庫有也查不到。2026-12-28 以前跳過不讀，在任務裡只有 +0.05 分，常輸給其實比較差的卡
                fresh = [c for c in cards if not c.get("id") and not c["node"] and not c.get("ult")
                         and c["name"] not in brainmod.ULT_FAMILIES and c["name"] not in brainmod.SKIP_CARDS]
                if fresh:
                    import cards as cardsmod
                    for c, lab in zip(fresh, pool.map(lambda c: cardsmod.ocr_label(c["card"]), fresh)):
                        fix = fix_family_by_title(c, det, rs.tree, lab["title"])
                        if fix:
                            print(f"[new ] 「{lab['title']}」的圖示認成 {fix[0]}（{c['score']:.2f}），標題是 {fix[1]} 系列"
                                  f"（造型圖示？）→ 改成 {fix[1]}，圖示存成參考圖 {fix[2].relative_to(ROOT)}")
                            names = [f"{x['name']}({x['score']:.2f})" for x in cards]
                            if det.db is not None:  # 資料庫可能本來就有這張（存在對的系列底下）：用對的系列再查一次
                                j = next(j for j, x in enumerate(cards) if x is c)
                                try:
                                    found[j] = det.db.lookup(c["card"], c["name"])
                                except Exception as e:
                                    print(f"[warn] 卡片查詢失敗：{e}")
                                if found[j] is not None and found[j][0]:
                                    c["id"] = found[j][0]
                                    c["node"] = rs.node_of(c)
                                    if c["node"]:
                                        continue
                        nid, sc = rs.tree.match_card(c["name"], lab["title"], lab["desc"], lab["level"])
                        nid = c["node"] = rs.settle(nid, c["name"])  # 同名卡看這場有哪個系列、月光折射之1/之2
                        what = "圖示不明的卡" if c["name"].startswith("?") else "第一次出現的卡"
                        print(f"[new ] {what}「{lab['title'] or c['name']}」→ "
                              + (f"技能樹 {nid}（{sc:.2f}）" if nid else "技能樹對不到，只看系列"))
                rs.on_offer(cards)
            before = rs.snapshot() if rs is not None and rs.active else None

            if not auto_pick:  # 你自己選：只把卡存進資料庫（模擬選卡的卡面截圖用），不點
                record()
                if rs is not None:
                    rs.mark_unknown_pick()  # 不知道你選了哪張：出卡不能拿來修正開場技能
                labels = [f"{n}[{c.get('id', '')}]" for n, c in zip(names, cards)]
                print(f"[card] {labels}（自動選技能卡關著，你自己選）")
                handled = True
                continue
            i = None
            if br is not None and rs is not None:  # 1. 依局面（技能樹＋這場狀態＋模擬選卡學到的偏好）
                br.refresh(cfg)
                i, out = br.choose(cards, rs.state, rs.start_guess(), rs.stage, rs.own())
                how, msg = "context", "依局面 " + brainmod.explain(out, [brainmod.card_label(br.tree, c) for c in cards]) + " →"
            if i is not None:
                pass
            elif (i := choose(cards, cfg["priority"])) is not None:  # 2. 系列優先順序
                how, msg = "priority", "→"
            else:  # 3. 都沒有：避開「不要」的技能，照 fallback 位置選
                avoid = set(cfg.get("avoid", [])) | (brainmod.SKIP_CARDS if brainmod is not None else set())
                ok = [j for j, c in enumerate(cards) if c["name"] not in avoid]
                if ok:
                    fb = cfg.get("fallback", "left")
                    i = ok[-1] if fb == "right" else ok[len(ok) // 2] if fb == "middle" else ok[0]
                else:
                    fb, i = "全部都是不要，選最左邊", 0
                how, msg = "fallback", f"→ 沒有技能樹資料也不在優先清單（{fb}），"
            key, ids = tuple(c["name"] for c in cards), tuple(c.get("id") for c in cards)
            # 系列名一樣、卡片 id 也一樣才算同一組（連兩組卡可能系列都一樣、卡不一樣）；
            # 新卡第一下時還沒有 id（點完才存），沒有 id 的那格不比
            same = key == tap_key and all(a is None or b is None or a == b for a, b in zip(ids, tap_ids))
            tap_key, tap_ids, tap_n = key, ids, (tap_n + 1 if same else 1)
            max_tries = cfg.get("card_max_tries", 4)
            if tap_n > max_tries:
                # 2026-12-03 Google Play 版整場點擊都跑到左上角，同一組卡狂點 18 次。點不到就別再點，通知使用者
                if tap_n == max_tries + 1:
                    info = dev.diag()
                    print(f"[warn] 同一組卡點了 {max_tries} 次都沒選到，點擊可能沒作用，先停手 {info}")
                    notify("忍者喵喵：點擊無效",
                           "同一組技能卡點擊多次仍未選取。請手動點一下遊戲視窗或自行選卡，之後會自動繼續")
                    if rs is not None:
                        rs.mark_unknown_pick()  # 可能是你手動選的別張
                time.sleep(0.5)
                continue
            t_tap = time.time()
            # 只點一下：Google Play 遊戲 0.15 秒內連點兩下會讓卡片一直選不到
            # （2026-12-02 同一組卡重選十幾次），沒吃到就靠下一輪再點
            dev.tap(*cards[i]["tap"])
            record()  # 利用點擊後本來就要等的時間存檔
            names = [f"{n}[{c.get('id', '')}]" for n, c in zip(names, cards)]
            print(f"[pick] {names} {msg} 選 {cards[i]['name']}[{cards[i].get('id', '')}]")
            log_pick(run_id, cards, i, how)
            had_ult = bool(rs is not None and rs.has_ult)
            if rs is not None and tap_n == 1:  # 同一組卡重點（上一下沒吃到）不要重複算進這場的狀態
                for c in cards:
                    c["node"] = c.get("node") or rs.node_of(c)  # 新卡點完才有 id
                rs.on_pick(cards, i, "auto", how, before, [o[0] for o in out] if how == "context" else None)
            if tap_n == 1 and rs is not None and rs.active and not had_ult and ult.taps == 0 and not ult.done \
                    and cards[i].get("ult") and cards[i]["name"] not in brainmod.ULT_FAMILIES \
                    and not half_open(cards[i]["card"]):
                ult.expect_confirm(cards[i])
            seen = 0
            # 沒吃到就隔久一點再點（2026-12-14：從工作列把遊戲叫到前景後，接下來 1～2 秒的點擊都沒反應，
            # 原本每 0.8 秒重點，3 下在 1.6 秒內點完就停手通知）。選卡時遊戲是停住的，等久一點沒關係：
            # 第 1 下照 after_tap_delay，之後 1.5、3、5 秒，第 4 下後再 5 秒還在才停手通知（約 10 秒）。
            # 第 1 下照舊睡 after_tap_delay；之後的間隔不睡，記下時間由上面的檢查擋著
            tap_sig = sig
            retry_at = t_tap + (0.0 if tap_n == 1 else CARD_RETRY_GAPS[min(tap_n - 2, len(CARD_RETRY_GAPS) - 1)])
            time.sleep(max(0.0, cfg.get("after_tap_delay", 0.8) - (time.time() - t_tap)))
            continue

        if kind == "wheel":  # 轉盤一出現就按下方跳過/確認，不等動畫
            print("[spin] 轉盤 → 跳過/確認")
            dev.tap(*res["tap"])
            time.sleep(cfg.get("wheel_tap_delay", 0.4))
            continue

        # ---------- 角色大招：Boss 在場且指定的技能變灰（怪到近處了），或防壁剩一半以下 → 放（UltTrigger） ----------
        if not battle and kind is None:
            ult.pause()
        # 變暗的 WARNING 畫面 res["slots"] 為 []，用 "slots" in res 才不會漏看 Boss 出現
        elif kind is None and "slots" in res and ult_on(cfg):
            fire = ult.update(res, cfg, rs, det=det)
            # Boss 走進畫面了（WARNING 後幾秒）：每隻存一張 logs/runshots/，之後對「?」的排列是不是出場順序
            # 畫面要亮著：第一張剛好是選卡淡出的暗畫面就看不清楚（2026-12-23 第 353 關）
            if rs is not None and ult.boss and time.time() - ult.warn_t >= BOSS_SHOT and rs.boss_ids() \
                    and res.get("lit", 0.0) >= cfg.get("ult_lit_min", 0.2):
                rs.save_shot(f"boss{ult.came}", screen)
            if fire:
                print(f"[ult ] {fire} → 放角色大招")
                ux, uy = ult.tap_pos or ULT_BTN
                k = BASE_W / screen.shape[1]
                dev.tap(ux / k, uy / k)
                if rs is not None:
                    rs.event("ult")
                try:  # 留幾張觸發時的畫面，方便之後校正門檻
                    d = ROOT / "logs" / "ult"
                    d.mkdir(parents=True, exist_ok=True)
                    olds = sorted(d.glob("*.jpg"))
                    for o in olds[:max(0, len(olds) - 29)]:
                        o.unlink()
                    imwrite(d / f"ult_{time.strftime('%m%d_%H%M%S')}.jpg", screen)
                except Exception as e:
                    print(f"[warn] 存角色技能畫面失敗：{e}")
        elif kind is None and "slots" in res:
            ult.observe_bar(res, cfg, rs, det=det)

        time.sleep(cfg.get("interval", 0.4))


def test(cfg, path):
    det = Detector(cfg)
    img = imread(path)
    res = det.analyze(img)
    print("畫面類型:", res["kind"], "| 戰鬥判定:", res.get("battle", True), res.get("battle_info", ""))
    if res["kind"] == "cards":
        for c in res["cards"]:
            print(f"  {c['name']}  相似度 {c['score']:.2f}  點擊座標 {tuple(int(v) for v in c['tap'])}")
        i = choose(res["cards"], cfg["priority"])
        print("  會選:", res["cards"][i]["name"] if i is not None else f"(fallback: {cfg.get('fallback', 'left')})")
    elif res["kind"] in ("wheel", "fail"):
        print("  確認按鈕座標:", tuple(int(v) for v in res["tap"]))
    elif res["kind"] == "result":
        print(f"  金色星星: {res['stars']}，確認按鈕座標:", tuple(int(v) for v in res["tap"]))
    elif res["kind"] == "lobby":
        print("  進入關門座標:", tuple(int(v) for v in res["tap"]))
    if "slots" in res:
        n_slots = res.get("n_slots") or count_skill_slots(res["s"])
        pos = ult_pos_by_slots(n_slots)
        k = BASE_W / img.shape[1]
        scores = [f"{slot_border_score(res['s'], i):.2f}" for i in range(max(5, n_slots + 1))]
        print(f"  右側技能欄：偵測到 {n_slots} 格（圓框分數 {', '.join(scores)}）→ 大招位置 1440 座標 {pos}、原圖點擊座標 {(int(pos[0] / k), int(pos[1] / k))}")
        print(f"  WARNING 字幕 {res['warning']:.2f}（≥ {WARN_LINE} 算 Boss 出現）、防壁血條 {res['wall']:.2f}")
        print(f"  畫面亮度（快轉按鈕白色）{res['lit']:.2f}（≥ {cfg.get('ult_lit_min', 0.2)} 才算沒變暗）")
        asap = cfg.get("ult_timing", "wait") == "now"
        want = [] if asap else ult_skills(cfg)
        print("  施放時機：" + ("可施放時立即施放（不看技能變灰）" if asap
                               else f"等待 Boss 靠近，看的技能（照順序）：{'、'.join(want) or '（沒設定）'}"))
        for i, (n, sc, cd, br) in enumerate(res["slots"]):
            hit = ICON_ALIAS.get(n, n) in want and sc >= ULT_SLOT_SIM
            mark = (" ← 看的技能" + ("，變灰中" if cd >= cfg.get("ult_cd_th", 0.3) else "")) if hit else ""
            print(f"  技能欄第 {i + 1} 格：{n}（{sc:.2f}）變灰 {cd:.2f} 亮 {br:.2f}{mark}")


def note_task_loadout(dev, det, cyc, s):
    """任務與陰陽之鏡循環開始時：讀「任務」頁面目前的出戰組合，記下是第幾組（之後從陰陽之鏡回來換回這組）"""
    import loadouts
    if det.stage is None:
        cyc.team_noted = True
        return
    name = det.stage.read_loadout(s)
    got = cyc.team_read(name)
    if got is False:
        return
    if got and not loadouts.slots_named(name):  # 名稱沒讀過、或遊戲裡改過：打開選單讀全部名稱才知道是第幾組
        ch = loadouts.Chooser(dev, det, [])
        new = ch.scan()
        ch.close()
        if new:
            loadouts.save_names(new)
    if got and loadouts.note_task(name):
        print(f"[load] 任務使用的出戰組合：{loadouts.task_label()}")
    else:
        print(f"[warn] 看不出「任務」頁面的出戰組合「{name}」是第幾組")


def restore_task_loadout(dev, det, current):
    """任務與陰陽之鏡循環：陰陽之鏡換過出戰組合的話，在「任務」頁面換回任務用的那組。
    current = 頁面上顯示的名稱。回傳 None = 不用換、True = 換好了、False = 沒換成"""
    import loadouts
    slot = loadouts.task_back(current)
    if slot is None:
        return None
    what = "出戰組合" + loadouts.task_label()
    print(f"[load] 陰陽之鏡換過出戰組合，換回任務使用的{what}")
    ch = loadouts.Chooser(dev, det, [])
    if not ch.pick_slot(slot):
        print(f"[warn] 出戰組合選單沒有打開，或拖不到選單的頭尾，未換回{what}")
        return False
    got = det.stage.read_lobby(S_scaled(dev.screencap())).get("loadout")
    if slot not in loadouts.slots_named(got):  # 名稱沒讀過、或遊戲裡改過：重讀名稱再比一次
        new = ch.scan()
        ch.close()
        if new:
            loadouts.save_names(new)
        if slot not in loadouts.slots_named(got):
            print(f"[warn] 未換回{what}，「任務」頁面目前顯示「{got}」")
            return False
    loadouts.mirror_clear()
    return True


def choose_loadout(dev, det, current, bosses, cfg=None):
    """這關 Boss 會吸收目前配裝的技能時，打開大廳的配裝選單換到沒有技能被吸收的那套；
    排了優先順序時，沒被吸收也換回排最前面、這關沒被吸收的那套。回傳有沒有換"""
    import loadouts
    import tree as treemod
    t = treemod.load()
    cats = t.categories if t else []
    cfg = cfg if cfg is not None else load_config()
    ch = loadouts.Chooser(dev, det, cats)
    names = loadouts.load_names()
    scanned = False
    if not loadouts.slots_named(current, names):  # 還不知道目前這套是第幾組：先讀一次選單
        got = ch.scan()
        if not got:
            ch.close()
            print(f"[load] {ch.why}，這關不換（到面板「出戰組合」頁按「讀取出戰組合名稱」）")
            return False
        loadouts.save_names(got)
        names = loadouts.load_names()
        scanned = True
    # 挑哪一套、排除目前這套都用「第幾組」：兩組可能取一樣的名稱
    slot, cur_fam, cand = loadouts.resolve_current(current, cats, cfg, names)
    where = f"第 {slot} 組" if slot else (f"第 {'/'.join(map(str, cand))} 組" if cand else "第 ? 組")
    if not cur_fam:
        if len(cand) > 1:
            print(f"[load] 第 {'、'.join(map(str, cand))} 組名稱都是「{current}」但技能不同，無法判斷目前是哪一組，"
                  "不依 Boss 換出戰組合（請在遊戲裡把出戰組合改成不同名稱）")
        else:
            print(f"[load] 出戰組合{where}「{current}」尚未填技能，不依 Boss 換出戰組合"
                  "（請到面板「出戰組合」頁填入技能）")
        if scanned:
            ch.close()
        return False
    sc, why = loadouts.score(cur_fam, bosses)
    bad = loadouts.absorbed(cur_fam, bosses)
    pri = loadouts.order(cfg)
    if not bad:  # 只有吸收才非換不可：免疫還打得到（飾品 75% 機率無視免疫）
        # 使用者排了優先順序：沒被吸收也回到排最前面、這關沒被吸收的那套（目前這套也一起比）
        back, _, _ = loadouts.decide(set(), bosses, names, cats, cfg) if pri else (None, None, None)
        if back is None or back in cand or back not in pri:
            print(f"[load] 出戰組合{where}「{current}」（{'、'.join(cur_fam)}）沒有技能被這關的 Boss 吸收，不換"
                  + (f"：{'、'.join(why)}" if why else ""))
            if scanned:
                ch.close()
            return False
        bname = names[back - 1] if back <= len(names) else ""
        print(f"[load] 出戰組合{where}「{current}」沒有技能被這關的 Boss 吸收，"
              f"換回「先用」排較前面的{loadouts.label(back, bname)}")
    else:
        print(f"[load] 出戰組合{where}「{current}」的 {'、'.join(bad)} 會被這關的 Boss 吸收（攻擊會使其回復生命值），尋找其他出戰組合…")
    # 名稱上次讀過就不重讀整個選單（以前會再拖好幾下讀一遍，看起來像在亂點）：點第幾組是固定位置，
    # 點完看大廳名稱對不對，不對才重讀名稱
    target, table, notes = loadouts.decide(cand, bosses, names, cats, cfg)
    for n in notes:
        print(f"[load] {n}")
    for s, n, v, fam, w, _ in sorted(table, key=loadouts.rank_key(cfg)):
        tag = f"先用 {pri.index(s) + 1}，" if s in pri else ""
        print(f"[load]   {loadouts.label(s, n)}：{tag}{v:+.1f}（{'、'.join(fam)}{'；' + '、'.join(w) if w else ''}）")
    if target is None:
        print("[load] 沒有可換的出戰組合，維持原本的")
        ch.close()
        return False
    if not ch.pick_slot(target):
        print("[load] 出戰組合選單沒有打開，或拖不到選單的頭尾，這關不換")
        return False
    tname = names[target - 1] if target <= len(names) else ""
    got = det.stage.read_lobby(S_scaled(dev.screencap())).get("loadout")
    ok = target in loadouts.slots_named(got, names)
    print(f"[load] 換成出戰組合{loadouts.label(target, tname)}"
          + ("" if ok else f"（但「任務」頁面目前顯示「{got}」，可能沒換成功或遊戲裡改過名稱：重新讀取出戰組合名稱）"))
    if not ok and not scanned:
        got = ch.scan()
        ch.close()
        if got:
            loadouts.save_names(got)
            print("[load] 讀到 " + "、".join(f"{i + 1}.{n}" for i, n in enumerate(got)))
    return True


def read_loadout_names(cfg):
    """面板「出戰組合」頁的「讀取出戰組合名稱」：從目前畫面走到「任務」頁面，打開出戰組合選單讀全部名稱，
    存到 logs/loadouts.json"""
    import loadouts
    from bugreport import RecordingDevice
    if not tool_lock():
        return
    det = Detector(cfg)
    if det.stage is None:
        print("[load] 沒有關卡資訊模組，讀不了")
        return
    try:  # 最小化、遊戲關掉時截圖會丟 RuntimeError（GameClosed 也是）：印原因，不要讓面板以為當掉
        dev = RecordingDevice(make_device(cfg), "出戰組合選單")  # 問題回報才看得到讀的過程
        if walk_to(dev, det, "lobby", "[load]") is None:
            return
        ch = loadouts.Chooser(dev, det, [])
        print("[load] 讀取出戰組合名稱中（約 10 秒）…")
        names = ch.scan()
    except RuntimeError as e:
        print(f"[warn] 截圖失敗：{e}")
        return
    if not names:
        ch.close()
        if ch.why == "出戰組合選單沒有打開":
            print("[warn] 出戰組合選單未開啟：請在遊戲關閉彈出視窗後再按一次")
        else:  # 讀不完整就整份不存，免得存進錯的組
            print(f"[warn] 出戰組合名稱未讀取完整（{ch.why}），本次不儲存。請在遊戲將出戰組合切到第 1 組後"
                  "再按一次；仍然失敗請按「回報問題」")
        return
    ch.close()
    loadouts.save_names(names)
    print("[load] 讀到 " + "、".join(f"{i + 1}.{n}" for i, n in enumerate(names)))


def S_scaled(raw):
    import stageinfo
    return stageinfo.scaled(raw)


def read_boss_traits(dev, det, info):
    """「?」畫面上還沒讀過特性的 Boss：點頭像 → 說明框邊讀邊往上捲到底 → 按確認回到「?」畫面。
    每隻 Boss 只讀一次（存在 monsters/index.json），之後直接用"""
    import stageinfo as S
    import tree as treemod
    t = treemod.load()
    cats = t.categories if t else []
    for m in info["monsters"]:
        if not m["boss"] or det.stage.traits(m["id"]) is not None:
            continue
        raw = dev.screencap()
        if not det.stage.is_info(S.scaled(raw)):
            print("[warn] 關卡資訊（?）已經關掉了，Boss 特性下次再讀")
            return
        print(f"[stage] 第一次見到 Boss {m['id']}：點頭像讀它的免疫/弱點（只讀這一次）")
        for k in range(3):  # 點了還停在「?」畫面 = 點擊沒吃到，再點（最多 3 下）
            dev.tap(*S.tap_point(raw, (m["x"], m.get("y", S.MONSTER_Y))))
            time.sleep(1.0)
            opened = False
            for _ in range(2):  # 電腦慢時說明框的動畫還沒播完：多看 1 秒再決定要不要重點
                raw = dev.screencap()
                if not det.stage.is_info(S.scaled(raw)) or det.stage.is_detail(S.scaled(raw)):
                    opened = True
                    break
                time.sleep(1.0)
            if opened:
                break
            if k < 2:
                print(f"[stage] 點了 Boss {m['id']} 的頭像沒反應，再點一次")
        pages, name, last = [], "", None
        for i in range(6):  # 說明框可能要捲好幾次；捲了畫面沒變就是到底了（比圖不比字：OCR 每次讀的空格不一樣）
            raw = dev.screencap()
            s = S.scaled(raw)
            if not det.stage.is_detail(s):
                break
            box = det.stage.detail_box(s)
            if det.stage.detail_same(box, last):
                break
            last = box
            if i == 0:
                name = det.stage.detail_name(s)
            pages += det.stage.detail_lines(s)
            (x0, y0), (x1, y1) = (S.tap_point(raw, p) for p in S.DETAIL_SWIPE)
            dev.swipe(x0, y0, x1, y1, 0.6)
            time.sleep(0.8)
        if pages:
            tr = S.parse_traits(pages, cats)
            det.stage.save_traits(m["id"], name, tr, ["".join(p) for p in pages])
            print(f"[stage] Boss {m['id']} {name}：{S.describe_traits(tr)}")
        else:
            print(f"[warn] Boss {m['id']} 的詳細畫面沒有出來，下次再讀")
        for _ in range(3):  # 關掉說明框；點了還在就再點，不然後面「?」的確認按不到、會卡住
            raw = dev.screencap()
            if not det.stage.is_detail(S.scaled(raw)):
                break
            dev.tap(*S.tap_point(raw, S.DETAIL_CONFIRM))
            time.sleep(0.8)
        else:
            print(f"[warn] Boss {m['id']} 的說明框按了 3 次確認都沒關掉")
            return


WALK_SECS = 45        # 面板工具從目前畫面走到要讀的頁面最多花幾秒
WALK_WAIT = 1.5       # 點了之後等這麼久畫面還沒變才再點（換頁動畫約 0.5~1.3 秒）
WALK_PLACES = {"lobby": "「任務」頁面", "ninjutsu": "「貓莊園→忍術」"}
LV_SWIPE = (1800, 1000)  # 忍術頁往下捲一次從 y 拖到 y（約 1.8 列；一次看得到約 3.5 列，每格都會有一次整格露出來）
LV_SCROLLS = 6           # 往下、往上各最多捲幾次（共 5 列，本來 2 次就到底）
LV_MOVED = 8             # 捲完格子範圍的灰階平均差到這個才算有動（沒動 = 到底／到頂了）


def tool_lock():
    """面板工具要自己點遊戲：跟主迴圈一樣拿鎖，主迴圈在跑就不做（兩邊會搶著點）"""
    import mainlock
    if mainlock.acquire():
        return True
    print("[warn] 自動選技能執行中：請先按「停止」再按一次")
    return False


def is_ninjutsu(s):
    """貓莊園 → 忍術 頁面：下方有「忍術」「作坊」子分頁、右上有「忍術研究」。s = scaled 後的畫面"""
    import ads
    from adwatch import _boxes, _find
    if not ads.AdRunner.farm_tabs(s):
        return False
    y0, y1, x0, x1 = ads.RESEARCH_BTN
    return _find(_boxes(s[y0:y1, x0:x1]), ("忍術研究",)) is not None


def walk_to(dev, det, goal, tag):
    """從目前畫面走到 goal（WALK_PLACES：「任務」頁面 / 貓莊園 → 忍術），連續兩張都是才算到了。
    回傳到了時的原始截圖；戰鬥中（會按到暫停、放棄）或走不到就印原因、回 None。
    走法：「?」、結算、任務失敗按確認；換日通知、標題畫面照主迴圈按；獎勵視窗按「點擊螢幕繼續」；
    主畫面點分頁；「任務」頁面按返回鍵；其他畫面用 Navigator.leave（叉叉／返回鍵／家，有購買字樣不按）"""
    import ads
    import navigate
    from adwatch import continue_btn
    nav, place = navigate.Navigator(), WALK_PLACES[goal]
    t0, tapped, here, leaves, said = time.time(), 0.0, None, 0, False
    # 連續看到要的畫面多久才算到了：「任務」頁面從主畫面點進去會滑進來，太早開選單會點歪（同主迴圈讀大廳的 LOBBY_SLIDE）
    settle = LOBBY_SLIDE if goal == "lobby" else 0.4
    while time.time() - t0 < WALK_SECS:
        raw = dev.screencap()
        s, k = scaled(raw), raw.shape[1] / BASE_W
        res = det.analyze(raw)
        kind = res.get("kind")
        # 暫停中的戰鬥（暫停選單蓋著，不算戰鬥畫面）也不動：叉叉、空白處會讓戰鬥繼續。門檻同主迴圈不點空白處的 BLANK_PAUSE
        if res.get("battle") or kind in ("cards", "wheel", "mcards", "confirm") or res.get("pause", 0) >= BLANK_PAUSE:
            print(f"[warn] 戰鬥中，無法前往{place}：請在本場結束後再按一次")
            return None
        if (kind == "lobby") if goal == "lobby" else (kind is None and is_ninjutsu(s)):
            here = here or time.time()
            if time.time() - here >= settle:
                return raw
            time.sleep(0.3)
            continue
        here = None
        if time.time() - tapped < WALK_WAIT:  # 剛點過：等畫面換好再看
            time.sleep(0.3)
            continue
        if not said:
            print(f"[{tag.strip('[]')}] 前往{place}")
            said = True
        act = None
        if kind in ("stage_info", "result", "fail", "clear") and res.get("tap"):
            dev.tap(*res["tap"])
            act = "按確認"
        elif nav.reset_screen(s):
            act = nav.pass_reset(dev, raw)
        elif continue_btn(s):
            dev.tap(*(v * k for v in continue_btn(s)))
            act = "按「點擊螢幕繼續」"
        elif nav.is_main(s):
            if goal == "lobby":
                act = nav.to_lobby(dev, raw)
            elif ads.AdRunner.farm_tabs(s):
                dev.tap(ads.FARM_NINJUTSU[0] * k, (s.shape[0] + ads.FARM_NINJUTSU[1]) * k)
                act = "點「忍術」"
            else:
                dev.tap(ads.MAIN_TABS["貓莊園"] * k, (s.shape[0] + ads.MAIN_TAB_Y) * k)
                act = "點下方「貓莊園」分頁"
        elif kind == "lobby":  # 要去貓莊園：左下角返回鍵回主畫面（不找叉叉：大廳右上的東西不要亂按）
            gray = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
            hit = nav._match(gray, (("返回鍵", nav.back_tpl, navigate.BACK_AREA, navigate.BACK_TH),))
            if hit:
                dev.tap(hit[1][0] * k, hit[1][1] * k)
                act = "按返回鍵"
        else:  # 其他頁面：叉叉／返回鍵／家；都沒有的話試過兩次才點空白處
            r = nav.leave(dev, raw, blank=leaves >= 2)
            leaves += 1
            act = r[1] if r else None
        if act:
            tapped = time.time()
        else:
            time.sleep(0.5)
    print(f"[warn] 無法前往{place}：請在遊戲回到主畫面後再按一次；仍然失敗請按「回報問題」")
    return None


def _lv_scroll(dev, raw, down):
    """忍術頁往下（down=False 往上）捲一段，回傳捲完停住的原始截圖；沒動（到底／到頂）回 None"""
    import skilllevels as L
    k = raw.shape[1] / BASE_W
    a, b = LV_SWIPE if down else LV_SWIPE[::-1]

    def grid(img):
        g = cv2.cvtColor(scaled(img)[L.TOP:L.BOTTOM], cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (180, 200), interpolation=cv2.INTER_AREA).astype(int)
    before = grid(raw)
    # 放開前停 0.5 秒：不然放開後還會再滑（同作坊頁，ads.scroll_workshop）
    dev.swipe(720 * k, a * k, 720 * k, b * k, 0.6, hold=0.5)
    last, t0 = None, time.time()
    while True:  # 等停住（最多 2 秒）
        time.sleep(0.15)
        img = dev.screencap()
        g = grid(img)
        if last is not None and np.abs(g - last).mean() < 2 or time.time() - t0 > 2:
            break
        last = g
    return img if np.abs(g - before).mean() >= LV_MOVED else None


def read_skill_levels(cfg):
    """面板「讀取忍術等級」：從目前畫面走到 貓莊園 → 忍術，每一頁讀每格的技能圖示 + Lv，
    往下捲到底（還有沒讀到的再往上捲到頂），合併進 config.json 的 skill_levels（只改這個欄位）"""
    import tree as treemod
    from bugreport import RecordingDevice
    if not tool_lock():
        return
    t = treemod.load()
    try:
        dev = RecordingDevice(make_device(cfg), "忍術等級", gap=0)  # 每頁都存，問題回報才看得到
        levels_walk_read(cfg, dev, t)
    except RuntimeError as e:  # 最小化、遊戲關掉（GameClosed）：印原因，不要讓面板以為當掉
        print(f"[warn] 截圖失敗：{e}")


def levels_walk_read(cfg, dev, t):
    """read_skill_levels 的本體：走到忍術頁、一頁一頁捲著讀、存檔"""
    import os
    import skilllevels
    screen = walk_to(dev, Detector(cfg), "ninjutsu", "[lvl ]")
    if screen is None:
        return
    lib = [(t.category_of(n) if t else n, ref) for n, ref in load_library()]
    lib = [(c, ref) for c, ref in lib if c]
    cats = list(t.categories) if t else []
    want = [k for k in skilllevels.ORDER if k in cats] + [k for k in cats if k not in skilllevels.ORDER]

    def score(icon):  # 圖示跟每個系列的相似度（一個系列有好幾張圖取最像的）
        n, out = norm_icon(icon), {}
        for c, ref in lib:
            out[c] = max(out.get(c, -1.0), similarity(n, ref))
        return out
    got, bad, hows = {}, [], set()

    def read(img):
        rows, b, how = skilllevels.read_levels(img, score)
        got.update({name: lv for name, lv in rows if name and lv is not None})
        bad.extend(b)
        hows.add(how)
        return want and all(k in got for k in want)
    done = read(screen)
    for down in (True, False):  # 先往下捲到底；開始時不在最上面的話，上面還沒讀到的再往上捲
        for _ in range(LV_SCROLLS):
            if done:
                break
            moved = _lv_scroll(dev, screen, down)
            if moved is None:  # 到底／到頂：留著目前這張，往另一邊捲還要用
                break
            screen = moved
            done = read(screen)
    if not got:  # 不是忍術頁（別的畫面也會有黑底的東西被當成標籤），不用一格一格說哪裡讀不到
        print("[lvl ] 未讀取到忍術等級：請按「回報問題」")
        return
    for h in sorted(hows):
        if h and not h.startswith("照排列"):
            print(f"[lvl ] {h}")
    for b in dict.fromkeys(bad):  # 別頁讀到了的不算讀不到
        if not any(b.startswith(n + " ") for n in got) and not (done and b.startswith("第 ")):
            print(f"[warn] {b}")
    c = load_config()
    lv = dict(c.get("skill_levels") or {})
    lv.update(got)
    c["skill_levels"] = lv
    tmp = ROOT / "config.json.tmp"
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, ROOT / "config.json")
    order = [k for k in want if k in got] + [k for k in got if k not in want]  # 照遊戲畫面的排列印
    print("[lvl ] 讀到 " + "、".join(f"{k} Lv.{got[k]}" for k in order))
    if t:
        miss = [k for k in want if k not in lv]
        print(f"[lvl ] 尚未讀取：{'、'.join(miss)}" if miss else "[lvl ] 已讀取全部技能的等級")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", action="store_true", help="存一張目前畫面")
    ap.add_argument("--test", metavar="IMG", help="用截圖測試辨識")
    ap.add_argument("--stats", action="store_true", help="統計 logs/picks.csv 的技能出現次數")
    ap.add_argument("--levels", action="store_true", help="走到「貓莊園→忍術」、捲動讀取每個技能的等級，存到 skill_levels")
    ap.add_argument("--loadouts", action="store_true", help="走到「任務」頁面、打開出戰組合選單，讀取全部出戰組合名稱（第幾組）")
    ap.add_argument("--advance", action="store_true",
                    help="這次用「一直進入最新一關」模式（面板「模式」也可以選）")
    ap.add_argument("--ads", action="store_true", help="看廣告領獎勵（面板「看廣告」頁勾選的地方），看完結束")
    a = ap.parse_args()
    cv2.setNumThreads(CV_THREADS)
    cfg = load_config()
    if a.levels:
        read_skill_levels(cfg)
    elif a.loadouts:
        read_loadout_names(cfg)
    elif a.stats:
        stats()
    elif a.test:
        test(cfg, a.test)
    elif a.shot:
        SHOT_DIR.mkdir(exist_ok=True)
        p = SHOT_DIR / f"shot_{time.strftime('%H%M%S')}.png"
        imwrite(p, make_device(cfg).screencap())
        print("已存:", p)
    else:
        # 只允許一個主迴圈：兩個同時跑會搶截圖、重複點擊、互相蓋掉卡片資料庫
        import mainlock
        if not mainlock.acquire():
            print("已有另一個自動選技能在執行中，請先在該面板按「停止」；找不到該面板請重新開機。")
            return
        try:
            run(cfg, a.advance, a.ads)
        except KeyboardInterrupt:
            print("\n已停止")
        except GameClosed:  # 使用者關掉遊戲不是出錯：通知後正常結束，面板顯示「已停止」
            if getattr(run, "rs", None) is not None:
                run.rs.finish()
            notify("忍者喵喵：遊戲已關閉", "找不到遊戲視窗，已停止")
        except Exception:  # 面板會顯示「意外停止」，人不在電腦前看不到，也要通知
            notify("忍者喵喵：意外停止", "請查看面板「狀態」頁的紀錄")
            raise


if __name__ == "__main__":
    main()
