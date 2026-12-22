"""看廣告領獎勵。交易所：主畫面 → 雜貨店 → 交易所，把「每日幸運商店」「每日商店」裡有 AD 圖示的按鈕都看一遍。

面板「看廣告」頁按「開始看廣告」（auto_skill.py --ads），勾選的地方看完就結束：交易所、飯糰（大廳上方，每天 6 次、
冷卻 5 分鐘）、抽獎每個卡池的廣告單抽、貓莊園 → 忍術 → 忍術研究（2026-12-18 擁有者加的三個地方）、
貓莊園 → 作坊、大廳右邊的每日運勢（2026-12-19 使用者加的）。
量自 Google Play 版實機（2026-12-17，751×1335 → 寬 1440），樣本流程：
  點紫色「▶AD 1/1」→ 廣告（AdMob）。WGC 和 PrintWindow 都截不到影片（上半黑、下半停在點之前的商店畫面，
  所以廣告中商店的 AD 按鈕還「看得到」，不能拿來判斷）。5 秒左右右上角出現圓形 ✕（提早關會沒有獎勵，不按），
  看完（實測 55～67 秒）右上變成「Reward in 0 seconds」→「Reward granted ✕」膠囊，按膠囊上的 ✕（在文字左邊或右邊）
  → 遊戲跳「今天的運勢」獎勵視窗，下面「點擊螢幕繼續」→ 點了回交易所，那格變灰色「領取完成」。
安全規則（2026-12-17 使用者要求只看交易所的廣告；2026-12-18 擁有者加上飯糰、抽獎單抽、忍術研究）：
- 廣告播放中只按控制鈕：「Reward granted」旁邊的 ✕、Meta 的「▶|」、多段廣告的喇叭、Unity 試玩廣告的「▶▶|」、角落的大 ✕、使用者按過的關閉鈕，其他地方都不點（點到廣告內容會開商店／瀏覽器）。
- 交易所其他按鈕是用藍貓石／金幣買東西，只點比得到 AD 圖示的按鈕；每日商店最下面的「重置」（看廣告重置品項）不點。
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
from navigate import TASK_TH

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
# 膠囊在左上角的 ✕ 在文字左邊（2026-12-23 三國志・戰棋版「✕ Reward granted」：OCR 連 ✕ 一起讀成「X Reward granted」、✕ 在 87,85），按右邊會落空 3 次、誤跳
# 「廣告無法自動關閉」通知。先找文字同一列、左右 GRANTED_NEAR 內的 ✕ 圖形，再照膠囊在哪一邊用 CLOSE_DX 算（圖形可能認錯，兩個都試）
GRANTED_NEAR = 130
GRANTED_XS_TH = 0.6             # 已經讀到「Reward granted」，旁邊的 ✕ 不用像通用關閉鈕（XS_TH）那麼嚴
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
# 通用關閉鈕（每個人看到的廣告不同，2026-12-18 擁有者要求能適應任何廣告）：上面那些認得的種類都沒出現時，
# 找左上／右上角落「像 ✕ 的圖形」（深色或淺色都找，跟周圍比）。2026-12-18 實測（三國志戰棋版）：
# 影片播完換成靜止的結尾圖，約 13 秒後右上出現白圓底的大 ✕（字形 42 像素，分數 0.9），按它才會關；
# 影片播放中就一直在的灰圓小 ×、結尾圖角落的小 ×（字形約 23 像素）擁有者說不要按，所以字形至少 XS_SIZE[0]。
# 其他東西（影片內容、商店畫面）分數都 ≤ 0.5
XS_SIZE = (30, 100)             # ✕ 字形的寬高範圍（寬 1440 座標）
XS_TH = 0.85                    # 跟理想 ✕ 的重疊率：真的關閉鈕 0.88～0.91；廣告裡遊戲畫面的「⚔」交叉雙劍圖示 0.74～0.77（2026-12-18 飯糰廣告被按過兩下）
XS_TOP, XS_EDGE = 420, 320      # 只找上面這段、離左右邊這麼近的
GENERIC_AFTER = 30              # 進廣告幾秒後才按通用的關閉鈕（太早按可能拿不到獎勵）
RESUME_DELAY = 20               # 按了之後跳「關閉影片會失去獎勵」、按了繼續觀看：幾秒內不再按通用的關閉鈕
# 「還在倒數」：上面這段讀到這些就不按通用的關閉鈕（Reward in 5 seconds、5 秒後可略過、角落的倒數數字）
COUNTDOWN = re.compile(r"\d+(s|秒|sec)|rewardin|skipin|獎勵.*\d|\d.*秒")
RESUME = ("resumevideo", "resume", "繼續觀看", "繼續播放", "恢復播放", "继续观看", "继续播放")
# 學使用者的點法：廣告播放中使用者自己按了遊戲視窗、LEARN_END 秒內廣告就結束，存按的位置附近那塊當樣板，
# 之後的廣告比得到（≥ LEARN_TH）就照按（一樣要過 GENERIC_AFTER、沒在倒數）
LEARN_DIR = ROOT / "local" / "ad_close"
LEARN_R = 40                    # 樣板半邊長（80×80）
LEARN_TH = 0.9
LEARN_FLAT = 15                 # 那塊的灰階標準差低於這個 = 平的（看不出按鈕）不記
LEARN_STD = 8                   # 結尾是此工具按掉、按之前在按之後不見（_pressed_gone）的才放寬到這個：白底淺灰的「▶▶|」約 14.5，平的 1～3。
                                # 一般的不放寬：低對比的樣板整張畫面比 TM_CCOEFF_NORMED 容易在平滑的地方誤比到（2026-12-18 審查）
LEARN_END = 6
# 使用者按了（例：提早按「▶▶|」），結尾的 ✕ 卻是此工具按掉的（2026-12-18 擁有者要求這種也要記）：使用者那一串要在此工具按之前
# LEARN_TOOL_GAP 秒內（工具要等 GENERIC_AFTER 才按，使用者可能更早按）、廣告在工具最後一次按後 LEARN_END 秒內結束。
# 證據比較弱（關掉廣告的不是使用者），每一下都要在上方或兩側、按之前那塊就在、按了之後附近找不到（見 _pressed_gone）
LEARN_TOOL_GAP = 30
LEARN_GONE = 0.6
# 要按兩下以上才關得掉的廣告（例：先按影片上的 ✕、跳出結尾圖再按另一個 ✕；2026-12-18 擁有者要求每一下都記）：
# 廣告結束前使用者連續按的（中間此工具沒按過）都考慮。最後一下照舊；前面的要在上方或左右兩側（LEARN_TOP、XS_EDGE），
# 而且按下 LEARN_AFTER 秒後那塊（80×80）明顯變了（平均灰階差 ≥ LEARN_DIFF）才記：只是點一下讓視窗到前景的不會變
LEARN_TOP = 600
LEARN_AFTER = 1.5
LEARN_DIFF = 15
LEARN_MAX = 40                  # 最多留幾個（舊的刪掉）
# 記住的關閉鈕只在上方（y ≤ LEARN_TOP）或當初按的位置附近 LEARN_NEAR 內比：整張畫面比會按到廣告內容裡像的圖案
# （2026-12-23 按過 225,1602 和 48,2469，都沒關掉）
LEARN_NEAR = 120
SAME_BTN = 40                   # 兩個關閉鈕候選離這麼近就當同一顆
GRANTED_TRY = 3                 # 已播完：獎勵文字旁的 ✕ 最多按幾次、其他候選各 CLOSE_TRY 次，都試過還關不掉才通知使用者
CLOSE_TRY = 2
CLICK_DIR = ROOT / "logs" / "ad_clicks"   # 廣告中使用者按的那幾下：左 = 按下那一刻（紅圈 = 按的位置）、右 = 按之後，沒學到時查原因用
CLICK_KEEP = 30
# Unity 試玩廣告（2026-12-18 飯糰廣告 Hero Wars）：第 33 秒右上出現白色「▶▶|」略過鈕，不按要到第 156 秒才換成結尾圖和 ✕
# （超過 AD_MAX 會先跳「請手動關」通知）。擁有者選「出現就按」，跟通用關閉鈕一樣要過 GENERIC_AFTER、沒在倒數。
# 白色遮罩樣板 ad_skip.png：這支 1.0，其他 480 多張截圖（廣告錄影、遊戲畫面）≤ 0.53
SKIP_AREA = (0, 300, 1000, 1440)
SKIP_TH = 0.8
# 另一種樣式（2026-12-18 Merge Maid Cafe）：影片播完變白底，右上淺灰圓裡白色「▶▶|」，白色遮罩整片都白比不到 → 灰階樣板
# ad_skip_grey.png：這支 1.0，其他 700 多張 ≤ 0.74（最高的是 Hero Wars 那顆深色的同一種鈕）。等了 2 分鐘才由使用者手動關
SKIP_GREY_TH = 0.85
HELP_WAIT = 60                  # 超過 AD_MAX 先通知使用者手動關（2026-12-18 擁有者選 60 秒），等不到才重開遊戲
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


def x_marks(s):
    """左上、右上角落像 ✕ 的圖形 [(分數, x, y)]，分數高的在前。深色、淺色都找（跟 61 像素範圍的平均亮度比）"""
    g = cv2.cvtColor(s[:XS_TOP], cv2.COLOR_BGR2GRAY).astype(np.int16)
    bg = cv2.blur(g, (61, 61))
    lo, hi = XS_SIZE
    out = []
    for m in (g < bg - 30, g > bg + 30):
        cnt, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
        for i in range(1, cnt):
            x, y, w, h, a = (int(v) for v in st[i])
            cx = x + w // 2
            if not (lo <= w <= hi and lo <= h <= hi and 0.75 <= w / h <= 1.33 and 0.1 <= a / (w * h) <= 0.6):
                continue
            if XS_EDGE <= cx <= s.shape[1] - XS_EDGE:
                continue
            comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
            t = max(2, round(a / (2 * np.hypot(w, h))))   # 線的粗細（同 navigate.x_shape）
            r = t // 2
            ideal = np.zeros_like(comp)
            cv2.line(ideal, (r, r), (w - 1 - r, h - 1 - r), 1, t)
            cv2.line(ideal, (w - 1 - r, r), (r, h - 1 - r), 1, t)
            iou = int((comp & ideal).sum()) / int((comp | ideal).sum())
            out.append((iou, cx, y + h // 2))
    return sorted(out, reverse=True)


class ClickWatcher:
    """廣告播放中記下使用者自己在遊戲視窗按的位置（寬 1440 座標）。
    此工具的點擊是 PostMessage，不會動到滑鼠鍵的狀態，所以這裡只會看到真人的點擊"""

    def __init__(self, dev):
        import threading
        self.dev, self.events = dev, []
        self.stopped = threading.Event()
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        import ctypes
        from ctypes import wintypes as W
        u = ctypes.windll.user32
        u.WindowFromPoint.restype = W.HWND
        u.WindowFromPoint.argtypes = [W.POINT]
        u.GetAncestor.restype = W.HWND
        was = False
        while not self.stopped.wait(0.02):
            down = bool(u.GetAsyncKeyState(0x01) & 0x8000)   # VK_LBUTTON
            if down and not was:
                try:
                    p = W.POINT()
                    u.GetCursorPos(ctypes.byref(p))
                    top, game = self.dev.top, self.dev.game
                    if game and u.GetAncestor(u.WindowFromPoint(p), 2) == top:   # GA_ROOT：點在遊戲視窗上
                        u.ScreenToClient(game, ctypes.byref(p))
                        r = W.RECT()
                        u.GetClientRect(game, ctypes.byref(r))
                        if 0 <= p.x < r.right and 0 <= p.y < r.bottom and r.right > 0:
                            k = BASE_W / r.right
                            self.events.append((time.time(), int(p.x * k), int(p.y * k), self._frame()))
                except Exception:
                    pass
            was = down

    def _frame(self):
        """按下那一刻的畫面（寬 1440），拿 WGC 最新送來的那張；沒用 WGC 回 None（不學）。
        主迴圈的截圖一圈約 2.5 秒，拿上一張的話 ✕ 可能還沒出現，存到的只是廣告內容。
        不能呼叫 _wgc_scale（只能主迴圈的執行緒用），所以這裡只讀、自己縮放"""
        d = self.dev
        if getattr(d, "wgc_failed", True) or getattr(d, "wgc", None) is None:
            return None
        with d.wgc_lock:
            raw = d.wgc_raw
        if raw is not None:
            crop, m, size = raw
            img = cv2.warpAffine(crop, m, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                 borderMode=cv2.BORDER_REPLICATE)
        else:
            img = d.wgc_frame
        return None if img is None else scaled(img)

    def stop(self):
        self.stopped.set()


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


def _same(a, b):
    """兩次讀到的卡池名稱是不是同一個：字數一樣、最多差一個字（OCR 偶爾讀錯一個字，例如「特裝／特装」）。
    不用相似度：「忍者抽卡」和「特裝忍者抽卡」是不同的池"""
    return bool(a and b) and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 1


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
        p = ROOT / "templates" / "ad_icon_dark.png"   # 深藍底按鈕上的 AD 圖示（每日商店藍貓石「AD 免費」，同大小）
        self.icon_dark = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "fortune_roof.png"   # 每日運勢視窗的神社屋頂
        self.fortune_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "ad_next.png"
        self.next_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "ad_sound.png"
        self.sound_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "ad_skip.png"
        self.skip_tpl = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        p = ROOT / "templates" / "ad_skip_grey.png"
        self.skip_grey = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        self.learned = self._load_learned()
        self.tapped = 0.0
        self.taps = []      # 此工具每次按的時間（學使用者點法用，只留最近的）
        self.restarts = 0   # 這次看廣告重開過幾次遊戲
        self.done = 0
        self.k = None       # 截圖縮成寬 1440 的比例（cap 算）
        self.home = self.is_exchange   # 廣告結束會回到的畫面（看哪裡的廣告就換成那裡的判斷）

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
        return self.home(s) and not self.continue_btn(s)

    def tap(self, x, y, wait=1.2):
        self.tapped = time.time()   # 學使用者點法用：使用者按了之後此工具又按過，廣告結束就不算使用者關的
        self.taps = self.taps[-50:] + [self.tapped]
        if self.k is None:   # 還沒截過圖（「任務」頁面看飯糰廣告一開始就點）：先截一張算比例
            self.cap()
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

    def granted_spots(self, s, top=None):
        """「Reward granted ✕」的 ✕ 可能在哪 [(x, y)]，先試的在前：文字旁的 ✕ 圖形、照文字框算的位置
        （圖形可能認錯，兩個都要試）。沒有這段文字回 []。top = 已經讀好的上方那段文字"""
        h = _find(_boxes(s[:AD_TOP]) if top is None else top, GRANTED)
        if not h:
            return []
        text, b = h[0].strip().lower(), h[1]
        cy, half = (b[1] + b[3]) // 2, (b[3] - b[1]) // 2
        out = []
        for v, x, y in x_marks(s):   # 分數高的在前
            if v >= GRANTED_XS_TH and abs(y - cy) <= 40 and b[0] - GRANTED_NEAR <= x <= b[2] + GRANTED_NEAR:
                out.append((x, y))
                break
        if text[0] in "x×✕":         # OCR 把 ✕ 讀進文字裡：在文字框的那一端裡面
            out.append((b[0] + half, cy))
        elif text[-1] in "x×✕":
            out.append((b[2] - half, cy))
        elif b[0] + b[2] < BASE_W:   # 膠囊在左半邊：✕ 在文字左邊
            out.append((max(b[0] - CLOSE_DX, 20), cy))
        else:
            out.append((min(b[2] + CLOSE_DX, BASE_W - 20), cy))
        return out

    @staticmethod
    def counting(top):
        """上方那段文字有沒有倒數（還不能關）：Reward in 5 seconds、5 秒後可略過、角落單獨的倒數數字"""
        for t, b in top:
            tt = t.replace(" ", "").lower()
            if COUNTDOWN.search(tt):
                return t
            cx = (b[0] + b[2]) // 2
            if re.fullmatch(r"\d{1,2}", tt) and not XS_EDGE <= cx <= BASE_W - XS_EDGE:
                return t
        return None

    @staticmethod
    def resume_btn(boxes):
        """按了關閉鈕卻跳「關閉影片會失去獎勵」：回傳「繼續觀看」的位置，沒有回 None"""
        for t, b in boxes:
            tt = t.replace(" ", "").lower()
            if any(tt.startswith(w) for w in RESUME):   # 「RESUME VIDEO ▶」「繼續播放影片」
                return _center(b)
        return None

    # ---------- 學使用者的點法 ----------
    @staticmethod
    def _load_learned():
        out = []
        for p in sorted(LEARN_DIR.glob("*.png"))[-LEARN_MAX:]:
            t = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
            if t is not None:
                out.append((p.name, t))
        return out

    def learned_btns(self, s):
        """畫面上比得到的所有記住的關閉鈕 [(分數, x, y, 檔名)]，分數高的在前"""
        if not self.learned:
            return []
        g = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        hits = []
        for name, t in self.learned:
            th, tw = t.shape
            areas = [(0, LEARN_TOP + th // 2, 0, g.shape[1])]
            m = re.match(r"\d+_\d+_(\d+)_(\d+)", name)   # 檔名裡是當初按的位置
            if m:
                x, y = int(m[1]), int(m[2])
                # 靠邊的按鈕樣板會往畫面內移，夾進畫面再取範圍
                x, y = min(max(x, tw // 2), g.shape[1] - tw // 2), min(max(y, th // 2), g.shape[0] - th // 2)
                areas.append((max(0, y - th // 2 - LEARN_NEAR), y + th // 2 + LEARN_NEAR,
                              max(0, x - tw // 2 - LEARN_NEAR), x + tw // 2 + LEARN_NEAR))
            for y0, y1, x0, x1 in areas:
                a = g[y0:y1, x0:x1]
                if a.shape[0] < th or a.shape[1] < tw:
                    continue
                r = np.nan_to_num(cv2.matchTemplate(a, t, cv2.TM_CCOEFF_NORMED), nan=-1)
                _, v, _, (x, y) = cv2.minMaxLoc(r)
                if v >= LEARN_TH:
                    hits.append((float(v), x0 + x + tw // 2, y0 + y + th // 2, name))
        return sorted(hits, reverse=True)

    def close_cands(self, s, granted=()):
        """畫面上所有像關閉鈕的 [(名稱, x, y, 分數)]，先試的在前：獎勵文字旁的 ✕（granted_spots）、記住的、Unity 的「▶▶|」、角落的大 ✕。
        同一顆被不同方法找到只留前面那個"""
        cand = [("獎勵旁的 ✕", x, y, 1.0) for x, y in granted]
        cand += [("記住的關閉鈕", x, y, v) for v, x, y, _ in self.learned_btns(s)]
        hit = self.skip_btn(s)
        if hit:
            cand.append(("略過鈕 ▶▶|", *hit))
        cand += [("關閉鈕 ✕", x, y, v) for v, x, y in x_marks(s) if v >= XS_TH]
        out = []
        for c in cand:
            if not any(self._same_btn(c[1:3], o[1:3]) for o in out):
                out.append(c)
        return out

    @staticmethod
    def _same_btn(a, b):
        return abs(a[0] - b[0]) <= SAME_BTN and abs(a[1] - b[1]) <= SAME_BTN

    @classmethod
    def _slot(cls, tries, x, y):
        """tries = [[x, y, 按了幾次], …]：這個位置那一筆，沒有就加一筆"""
        for t in tries:
            if cls._same_btn(t, (x, y)):
                return t
        tries.append([x, y, 0])
        return tries[-1]

    def learn(self, frame, x, y, flat=LEARN_FLAT):
        """存使用者按的位置附近那塊（frame = 按之前的畫面）。太平（灰階標準差 < flat，看不出按鈕）或已經記過的不存"""
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = g.shape
        x0, y0 = min(max(0, x - LEARN_R), w - 2 * LEARN_R), min(max(0, y - LEARN_R), h - 2 * LEARN_R)
        crop = g[y0:y0 + 2 * LEARN_R, x0:x0 + 2 * LEARN_R]
        if float(crop.std()) < flat:
            return False
        if any(abs(hx - x) <= LEARN_R and abs(hy - y) <= LEARN_R for _, hx, hy, _ in self.learned_btns(frame)):
            return False
        LEARN_DIR.mkdir(parents=True, exist_ok=True)
        name, n = f"{time.strftime('%Y%m%d_%H%M%S')}_{x}_{y}.png", 1
        while (LEARN_DIR / name).exists():   # 同一秒記了好幾下（要按兩下才關的廣告）
            n += 1
            name = f"{time.strftime('%Y%m%d_%H%M%S')}_{x}_{y}_{n}.png"
        cv2.imencode(".png", crop)[1].tofile(str(LEARN_DIR / name))
        old = sorted(LEARN_DIR.glob("*.png"))
        for p in old[:-LEARN_MAX]:
            try:
                p.unlink()
            except OSError:
                pass
        self.learned = self._load_learned()
        self.log(f"[ad  ] 已記住廣告的關閉鈕（{x},{y}），之後的廣告比得到就自動按")
        return True

    def next_btn(self, s):
        """Meta 廣告右上的「▶|」中心，沒有回 None"""
        y0, y1, x0, x1 = NEXT_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        r = np.nan_to_num(cv2.matchTemplate(g, self.next_tpl, cv2.TM_CCOEFF_NORMED), nan=-1)
        _, v, _, (x, y) = cv2.minMaxLoc(r)
        if v < NEXT_TH:
            return None
        return x0 + x + self.next_tpl.shape[1] // 2, y0 + y + self.next_tpl.shape[0] // 2

    def skip_btn(self, s):
        """Unity 廣告右上的「▶▶|」略過鈕 (x, y, 分數)，沒有回 None。兩種樣式：深色底（白色遮罩比對，見 SKIP_TH）、
        白底淺灰圓（灰階比對，見 SKIP_GREY_TH）"""
        y0, y1, x0, x1 = SKIP_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        for img, tpl, th in (((g > 220) * 255).astype(np.uint8), self.skip_tpl, SKIP_TH), (g, self.skip_grey, SKIP_GREY_TH):
            r = np.nan_to_num(cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED), nan=-1)
            _, v, _, (x, y) = cv2.minMaxLoc(r)
            if v >= th:
                return x0 + x + tpl.shape[1] // 2, y0 + y + tpl.shape[0] // 2, float(v)
        return None

    @staticmethod
    def confirm_btn(s, boxes=None):
        """有些 AD 按鈕（每日商店的「重置」）先跳「觀看廣告」確認視窗：標題和按鈕都叫「觀看廣告」，只回橘色按鈕那個的中心。
        下面常疊「刪除廣告」推銷（300 紅貓石，也是橘色按鈕），所以一定要文字完全等於「觀看廣告」。
        上方的標題也要看得到（按鈕上面約 900 像素）：有種廣告只蓋住畫面上面一段，下面停著確認視窗的舊畫面，
        只看按鈕會在廣告播放中一直按「確認」（2026-12-19 實測按了 3 次，點在廣告上）"""
        hits = [b for t, b in (_boxes(s) if boxes is None else boxes) if t.replace(" ", "") == "觀看廣告"]
        for b in hits:
            x0, y0, x1, y1 = b
            hsv = cv2.cvtColor(s[y0:y1, max(0, x0 - 40):x0 + 1], cv2.COLOR_BGR2HSV).reshape(-1, 3).mean(0)
            if not (8 <= hsv[0] <= 30 and hsv[1] >= 150 and hsv[2] >= 200):   # 實測 19/210/255；標題是深藍底 115/163/88
                continue
            cx = (x0 + x1) // 2
            if any(600 <= y0 - t[1] <= 1200 and abs((t[0] + t[2]) // 2 - cx) <= 200 for t in hits if t is not b):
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
        keep = []
        for x, y, v in out:
            top = max(0, y - SKIP_ABOVE)
            w = _find(_boxes(s[top:y + 40, max(0, x - 200):min(BASE_W, x + 400)]), SKIP_WORDS)
            if w:
                continue
            keep.append((x, y, v))
        return sorted(keep, key=lambda p: (p[1] // 50, p[0]))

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
            self.tap(*hit, 2.0)
        return False

    def open_tab(self, name):
        """分頁列可以左右捲：上次停在右邊的分頁（例：忍者積分商店）時，每日商店、每日幸運商店捲到左邊看不到
        （2026-12-20 擁有者回報）。找不到就往右拖、露出左邊的分頁，拖不動（到底）就換方向；換方向前下一輪會先在原位置
        重讀一次（OCR 偶發沒讀到時不會白白捲走），碰到底 3 次（右 → 左 → 右，整列都看過）才放棄"""
        right, ends = True, 0
        for _ in range(12):
            s = self.cap()
            y0, y1, x0, x1 = TAB_AREA
            # 「每日商店」是「每日幸運商店」的一部分字串之外的完整名稱：比完整字，免得點錯
            hits = [(t, b) for t, b in _boxes(s[y0:y1, x0:x1], y0, x0) if t.replace(" ", "") == name]
            if hits:
                self.tap(*_center(hits[0][1]), 1.5)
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
        self.tapped = time.time()
        time.sleep(1.2)
        s = self.cap()
        g0 = cv2.cvtColor(before[y0:y1], cv2.COLOR_BGR2GRAY).astype(int)
        g1 = cv2.cvtColor(s[y0:y1], cv2.COLOR_BGR2GRAY).astype(int)
        return s if float(np.abs(g1 - g0).mean()) >= 8 else None

    # ---------- 看一支廣告 ----------
    def watch(self, x, y, tap=True):
        """點 (x, y) 的 AD 按鈕看完一支廣告、領完獎勵回到 self.home 的畫面。回傳 "ok" / "no_ad"（點了沒進廣告）/ "popup" / "stuck"。
        tap=False：廣告已經在播（測試接手用），不點"""
        if tap:
            self.tap(x, y, 1.0)
        t0 = time.time()
        in_ad = False
        while time.time() - t0 < AD_START:
            s = self.cap()
            # 先跳「觀看廣告」確認視窗的（抽獎「特裝忍者抽卡」2026-12-18）：視窗沒蓋到卡池標題，home 還成立，
            # 不算進來會當成沒開始播。確認鈕交給 _watch_ad 按
            left = not self.home(s)
            if left or self.confirm_btn(s):
                in_ad = True
                break
            time.sleep(1)
        if not in_ad:
            return "no_ad"
        self.log("[ad  ] 廣告播放中，等待播完…")
        watcher = ClickWatcher(self.dev)
        try:
            return self._watch_ad(t0, watcher, left)
        finally:
            watcher.stop()

    def _user_closed(self, clicks):
        """廣告剛結束：記住使用者連續按的那幾下（clicks = [時間, x, y, 按下那一刻的畫面, LEARN_AFTER 秒後的畫面, 上一張截圖, 按後畫面的截圖時間]）。
        - 使用者按完 LEARN_END 秒內廣告就結束、之後此工具沒再按過：最後一下照舊記；前面的要在上方或兩側、按了那塊有變才記
          （見 LEARN_DIFF）。
        - 使用者按完，結尾是此工具按掉的（見 LEARN_TOOL_GAP）：每一下都要在上方或兩側、按之前那塊就在、按了之後不見。
        按的時候已經是獎勵視窗／原本的畫面（按的是「點擊螢幕繼續」）的不記"""
        if not clicks:
            return
        last, now = clicks[-1][0], time.time()   # 先取時間再存圖：存圖要一點時間，會讓間隔超過 LEARN_END
        self._save_clicks(clicks)
        after = [t for t in self.taps if t > last]   # 使用者最後一下之後此工具按的

        def skip(x, y, why):   # 使用者按了卻沒學：寫出原因，不然看日誌查不出來（2026-12-23 擁有者回報）
            self.log(f"[ad  ] 手動點擊（{x},{y}）沒有記住：{why}")
        gap = after[0] - last if after else now - last
        if gap > (LEARN_TOOL_GAP if after else LEARN_END) or (after and now - after[-1] > LEARN_END):
            return skip(*clicks[-1][1:3], "按完隔太久廣告才結束")
        before = max([t for t in self.taps if t < last], default=0.0)   # 使用者這一串之前此工具最後一次按
        # 跟最後一下連續的那幾下（相鄰兩下間隔 ≤ LEARN_END）：廣告前段隨手點的（讓視窗到前景、喇叭、「立即下載」）不算，
        # 影片一直在動，那塊幾乎都會「有變」（2026-12-18 審查抓到）
        chain = [clicks[-1]]
        for c in reversed(clicks[:-1]):
            if c[0] <= before or chain[0][0] - c[0] > LEARN_END:
                break
            chain.insert(0, c)
        for i, (_, x, y, f, after_f, prev, after_t) in enumerate(chain):
            if f is None:
                skip(x, y, "沒有按下那一刻的畫面")
                continue
            if after or i < len(chain) - 1:
                if not (y <= LEARN_TOP or x <= XS_EDGE or x >= BASE_W - XS_EDGE):
                    skip(x, y, "不在上方或兩側")
                    continue
                if after:
                    # 按後的畫面要在此工具按之前截的：工具按掉 ✕ 之後截到的是獎勵畫面，哪裡都「有變、不見」（2026-12-18 審查）
                    if after_t is None or after_t >= after[0]:
                        skip(x, y, "沒有截到按之後的畫面")
                        continue
                    # 不另外看 _changed：白底上細小的 ✕ 消失，80×80 平均只差不到 15；「不見了」的證據比較強
                    if not self._pressed_gone(f, prev, after_f, x, y):
                        skip(x, y, "按之前那塊一直在動，或按之後那塊還在")
                        continue
                elif not self._changed(f, after_f, x, y):
                    skip(x, y, "按之後那塊沒有變")
                    continue
            if self.continue_btn(f) or self.home(f):
                continue
            if not self.learn(f, x, y, LEARN_STD if after else LEARN_FLAT):
                skip(x, y, "已經記過，或那塊看不出按鈕")

    @staticmethod
    def _save_clicks(clicks):
        try:
            CLICK_DIR.mkdir(parents=True, exist_ok=True)
            for n, (_, x, y, f, after_f, *_rest) in enumerate(clicks[-5:]):
                if f is None:
                    continue
                a = f.copy()
                cv2.circle(a, (x, y), 60, (0, 0, 255), 6)
                pair = np.hstack([a, after_f if after_f is not None and after_f.shape == f.shape else np.zeros_like(f)])
                small = cv2.resize(pair, None, fx=0.375, fy=0.375, interpolation=cv2.INTER_AREA)
                p = CLICK_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{n}_{x}_{y}.jpg"
                cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tofile(str(p))
            for p in sorted(CLICK_DIR.glob("*.jpg"))[:-CLICK_KEEP]:
                p.unlink(missing_ok=True)
        except Exception as e:   # 只是留證據，存不了不影響看廣告
            print(f"[warn] 存廣告點擊畫面失敗：{e}")

    @staticmethod
    def _near(f, other, x, y):
        """按的那塊（80×80）在另一張截圖同一個位置附近（±LEARN_R）比得到的最高分；平的、沒有那張回 None"""
        if other is None or other.shape != f.shape:
            return None
        h, w = f.shape[:2]
        x0, y0 = min(max(0, x - LEARN_R), w - 2 * LEARN_R), min(max(0, y - LEARN_R), h - 2 * LEARN_R)
        g, go = (cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in (f, other))
        t = g[y0:y0 + 2 * LEARN_R, x0:x0 + 2 * LEARN_R]
        if float(t.std()) < LEARN_STD:
            return None
        area = go[max(0, y0 - LEARN_R):min(h, y0 + 3 * LEARN_R), max(0, x0 - LEARN_R):min(w, x0 + 3 * LEARN_R)]
        return float(np.nan_to_num(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED), nan=-1).max())

    def _pressed_gone(self, f, prev, after, x, y):
        """結尾是此工具按掉的時，使用者按的那下要像按了一顆按鈕：按之前那塊就在（上一張截圖比得到 ≥ LEARN_TH，
        影片一直在動比不到），按了之後附近找不到（< LEARN_GONE；試玩廣告的場景只是晃一下還找得到，例：Hero Wars 寶箱 0.81～0.87）"""
        before, later = self._near(f, prev, x, y), self._near(f, after, x, y)
        return before is not None and later is not None and before >= LEARN_TH and later < LEARN_GONE

    @staticmethod
    def _changed(f, after, x, y):
        """按的位置附近那塊（80×80）在按之後有沒有明顯改變（按鈕消失、換畫面）"""
        if after is None or after.shape != f.shape:
            return False
        h, w = f.shape[:2]
        x0, y0 = min(max(0, x - LEARN_R), w - 2 * LEARN_R), min(max(0, y - LEARN_R), h - 2 * LEARN_R)
        a, b = (cv2.cvtColor(im[y0:y0 + 2 * LEARN_R, x0:x0 + 2 * LEARN_R], cv2.COLOR_BGR2GRAY) for im in (f, after))
        return float(cv2.absdiff(a, b).mean()) >= LEARN_DIFF

    def _watch_ad(self, t0, watcher, left=True):
        """left = 已經離開過 self.home 的畫面（只看到確認視窗時是 False）"""
        confirm_n = 0
        done_tries = []         # 已播完（獎勵視窗出現）後每個關閉鈕候選按了幾次（同 tries）
        muted, seg_t = {}, {}   # 多段廣告：按過喇叭的段 → (上次按的時間, 按了幾次)、每段第一次看到的時間
        t_ad = time.time()      # 進廣告的時間：通用關閉鈕要過 GENERIC_AFTER 秒才按
        hold = pressed = 0.0    # hold 之前不按通用關閉鈕；pressed = 上次按通用關閉鈕的時間
        tries = []              # 通用關閉鈕：[x, y, 按了幾次]，見 _slot（同一個位置最多 CLOSE_TRY 次）
        last = None             # 上次按的通用關閉鈕在 tries 的那一筆
        clicks = []             # 使用者自己按的 [時間, x, y, 按下那一刻的畫面, LEARN_AFTER 秒後的畫面, 按之前的上一張截圖, 那張按後畫面的截圖時間]
        asked = False           # 超過 AD_MAX 已經通知使用者手動關
        help_t = None           # 獎勵關閉鈕按不掉、通知使用者手動關的時間
        gone_n = 0              # 連續幾張沒看到獎勵關閉鈕
        s = None
        while True:
            # 使用者剛按過、還沒看到按之後的畫面：可能就是這下關掉的，先別算卡住（會重開遊戲）
            waiting = bool(watcher.events) or any(c[4] is None for c in clicks)
            if help_t is not None and time.time() - help_t >= HELP_WAIT and not waiting:
                return "stuck"
            if time.time() - t0 >= AD_MAX + (HELP_WAIT if asked else 0) and not (asked and waiting):
                if asked:
                    return "stuck"
                asked = True
                self.log(f"[warn] 廣告超過 {AD_MAX} 秒沒有結束：請在 {HELP_WAIT} 秒內按下廣告的關閉鈕")
                if self.notify:
                    self.notify("廣告無法自動關閉", f"請在 {HELP_WAIT} 秒內按下廣告的關閉鈕，下次將自動按同一個按鈕。")
            prev, s = s, self.cap()
            t_cap = time.time()
            while watcher.events:
                clicks.append([*watcher.events.pop(0), None, prev, None])
            for c in clicks:   # 按了 LEARN_AFTER 秒後的畫面（看按的那塊有沒有變）
                if c[4] is None and t_cap - c[0] >= LEARN_AFTER:
                    c[4], c[6] = s, t_cap
            now = time.time()
            boxes = _boxes(s) if confirm_n < 3 or now - pressed < 10 else None
            c = self.confirm_btn(s, boxes) if confirm_n < 3 else None
            if c:
                self.log("[ad  ] 確認觀看廣告")
                confirm_n += 1
                self.tap(*c, 2.0)
                t0 = t_ad = time.time()
                continue
            c = self.resume_btn(boxes) if boxes is not None and now - pressed < 10 else None
            if c:
                self.log(f"[ad  ] 廣告還沒播完，繼續觀看（{RESUME_DELAY} 秒內不再按關閉鈕）")
                hold = time.time() + RESUME_DELAY
                if last:   # 跳出這個代表那顆 ✕ 有效，只是還沒播完：不算次數，之後還要再按
                    last[2] -= 1
                    last = None   # 這個視窗沒按掉、下一圈又看到時別重複扣
                self.tap(*c, 2.0)
                continue
            c = self.continue_btn(s)
            if c:
                self._user_closed(clicks)
                self.log("[ad  ] 領取獎勵")
                self.tap(*c, 1.5)
                for _ in range(5):
                    if self.at_home():
                        return "ok"
                    c = self.continue_btn(self.cap())
                    if c:
                        self.tap(*c, 1.5)
                    else:
                        time.sleep(1)
                return "popup"
            # 使用者剛按過：先等到 LEARN_AFTER 秒後的畫面，此工具再按。下一顆 ✕ 常常馬上就出現，搶先按掉就不知道
            # 使用者那下有沒有用，永遠學不到（2026-12-23 擁有者回報：第一顆自己按、第二顆此工具按，第一顆沒記住）
            if any(c[4] is None for c in clicks):
                time.sleep(0.3)
                continue
            top = _boxes(s[:AD_TOP])
            got = self.granted_spots(s, top)
            if got:
                gone_n = 0
                # 按了還在 = 那下沒用：換下一個候選，不要一直按同一點（2026-12-23 擁有者回報：✕ 在另一邊，同一點按空 3 次
                # 就通知使用者，其實別的方法找得到）。按最少次的先按，全部試過還關不掉才通知
                best = None
                for n, (name, x, y, v) in enumerate(self.close_cands(s, got)):
                    slot = self._slot(done_tries, x, y)
                    if slot[2] < (GRANTED_TRY if n == 0 else CLOSE_TRY) and (best is None or slot[2] < best[0][2]):
                        best = slot, name, x, y
                if best:
                    slot, name, x, y = best
                    act = "還沒關掉，再按一次" if slot[2] else "還沒關掉，改按" if any(d[2] for d in done_tries) else "按下"
                    self.log(f"[ad  ] 廣告播完（{time.time() - t0:.0f} 秒），{act}{name}（{x},{y}）")
                    slot[2] += 1
                    self.tap(x, y, 2.5)
                    continue
                # 都關不掉：跟超過 AD_MAX 一樣先請使用者手動關（按了會學起來），HELP_WAIT 秒後才算卡住
                # （2026-12-19 擁有者要求，之前直接重開遊戲）。等的時候出現新的候選，上面照常會按
                if help_t is None:
                    help_t = time.time()
                    self.log(f"[warn] 廣告已播完但無法關閉，{HELP_WAIT} 秒內未手動關閉將重新啟動遊戲")
                    if self.notify and not asked:
                        self.notify("廣告無法自動關閉", f"請在 {HELP_WAIT} 秒內按下廣告的關閉鈕，下次將自動按同一個按鈕。")
                    asked = True
            else:
                gone_n += 1
                if gone_n >= 3:   # 連續 3 張都沒有獎勵關閉鈕（換下一段、跳到別的畫面）：不再等使用者，按過的次數重新算
                    help_t, done_tries = None, []
            p = self.next_btn(s)
            if p:
                # 只在進度條滿了才按：影片播到一半「▶|」就會出現（實測約 28 秒，進度條還沒滿），太早按可能拿不到獎勵
                if self.bar_full(s):
                    self.log("[ad  ] 這段廣告播完，按「▶|」")
                    self.tap(*p, 2.5)
                    t0 = time.time()   # 可能還有下一支（Ad 2 of 2），重新計時
                    help_t, done_tries = None, []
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
            if not self.home(s):
                left = True
            elif self.at_home():  # 回到原本的畫面卻沒看到獎勵視窗（可能已經點掉了）
                if not left:   # 按了確認視窗卻沒離開過原本的畫面：廣告沒載入，不算看完
                    return "no_ad"
                self._user_closed(clicks)
                return "ok"
            # 認得的種類都沒有：找通用的關閉鈕（記住的優先，再來是 Unity 的「▶▶|」、角落的大 ✕）。還在倒數就不按
            # 已播完（got）的上面全試過了
            if not got and now - t_ad >= GENERIC_AFTER and now >= hold and not self.counting(top):
                cand = [c for c in self.close_cands(s) if self._slot(tries, *c[1:3])[2] < CLOSE_TRY]
                if cand:
                    name, x, y, v = cand[0]
                    last = self._slot(tries, x, y)
                    last[2] += 1
                    self.log(f"[ad  ] 按下廣告的{name}（{x},{y}，分數 {v:.2f}，進廣告 {now - t_ad:.0f} 秒）")
                    pressed = time.time()
                    self.tap(x, y, 2.5)
                    continue
            time.sleep(1)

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
            c = self.continue_btn(s)
            if c:
                self.tap(*c)
                continue
            if self.is_fortune(s):   # 每日運勢視窗沒有返回鍵：按 ✕（結果卡的「觀看廣告重抽」不按）
                self.tap(*(FORTUNE_CLOSE if self.fortune_ad(s) else FORTUNE_RESULT_CLOSE), 2.0)
                continue
            hit = self._back(s)
            if not hit:
                return False
            self.log("[ad  ] 按返回鍵回主畫面")
            self.tap(*hit, 2.0)
        return False

    def main_tab(self, name, wait=2.5):
        """點主畫面最下面的分頁"""
        self.log(f"[ad  ] 點擊下方「{name}」分頁")
        self.tap(MAIN_TABS[name], self.cap().shape[0] + MAIN_TAB_Y, wait)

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

    def wait_home(self, secs):
        """secs 秒內回到 self.home 的畫面就回 True；中間有「點擊螢幕繼續」就按"""
        t0 = time.time()
        while time.time() - t0 < secs:
            if self.at_home():
                return True
            c = self.continue_btn(self.cap())
            if c:
                self.tap(*c, 1.5)
            else:
                time.sleep(1)
        return False

    def close_popup(self, pos, still):
        """按視窗右上的 ✕（pos），直到 still(畫面) 不成立。回傳有沒有關掉"""
        for _ in range(3):
            self.tap(*pos, 1.5)
            if not still(self.cap()):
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
            while self.done < MAX_ADS:
                if not self.at_home():  # 找按鈕前確定在交易所：廣告中下半截停著舊的商店畫面，按鈕也比得到
                    raise Stop("沒有回到交易所，已停止。請到遊戲畫面確認", "未回到交易所")
                s = self.cap()
                btns = [b for b in self.ad_buttons(s) if (tab, b[0] // 60, b[1] // 60) not in failed]
                if not btns:
                    break
                x, y, _ = btns[0]
                label = self.btn_text(s, x, y)
                self.log(f"[ad  ] 觀看廣告（剩 {len(btns)} 個）")
                r = self.watch(x, y)
                if r == "ok":
                    if not self.is_exchange(self.cap()):
                        self.to_exchange()
                    self.open_tab(tab)
                    key = (tab, x // 60, y // 60)
                    s2 = self.cap()
                    if (any(abs(bx - x) < 60 and abs(by - y) < 60 for bx, by, _ in self.ad_buttons(s2))
                            and self.btn_text(s2, x, y) == label):   # 字變了（例：「AD 1/3」→「AD 2/3」）就是有看到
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
                    failed.add((tab, x // 60, y // 60))
                elif not (self.to_exchange() and self.open_tab(tab)):
                    raise Stop("重新啟動遊戲後找不到交易所，已停止", "重新啟動遊戲後找不到交易所")
            else:
                unchecked = True   # 到了一次最多看幾支（MAX_ADS），後面還沒看
        # left = 點了沒播的（同一天之後可能看得到）；有分頁沒看完記 None（今天尚未確認），下次「開始看廣告」才會再來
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
            if self.nav.task_score(self.cap()) < TASK_TH:   # 不在「大廳」分頁（別的分頁上方沒有飯糰）
                self.main_tab("大廳")
            btn = RICE_BTN
        for _ in range(2):
            self.tap(*btn, 1.5)
            s = self.cap()
            if self.is_rice(s):
                return s
        return None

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
                left, wait = self.rice_card(self.cap())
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
        self.main_tab("貓莊園")
        h = self.cap().shape[0]
        self.tap(FARM_NINJUTSU[0], h + FARM_NINJUTSU[1], 1.5)   # 下方子分頁「忍術」
        y0, y1, x0, x1 = RESEARCH_BTN
        hit = _find(_boxes(self.cap()[y0:y1, x0:x1], y0, x0), ("忍術研究",))
        if not hit:
            return None
        for _ in range(2):
            self.tap(*_center(hit[1]), 1.5)
            s = self.cap()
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
                adstate.update("research", add=1, left=0 if not self.research_ad(self.cap()) else None)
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

    def do_gacha(self):
        """按 » 把每個卡池走一圈（繞回看過的就停），左下有 AD 圖示的就看廣告單抽。
        抽完是「點擊螢幕繼續」（擁有者 2026-12-18 說的，還沒實機看過），watch 裡會按掉，回到同一個卡池才算完成"""
        n0, left = self.done, 0
        for _ in range(2):   # 卡住重開遊戲後再走一次（看過的池左下已經不是 AD，不會重看）
            if not self.to_main():
                self.log("[warn] 回不到主畫面，略過抽獎")
                return
            self.main_tab("抽獎")
            seen, restarted, unchecked = [], False, False
            for _ in range(GACHA_MAX):
                s = self.cap()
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
                self.tap(*GACHA_NEXT, 2.0)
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

    def workshop_ready(self, s):
        """作坊頁上整顆露出來、亮著的「領取」中心 [(x, y)]，由上往下。灰色的（還沒做好）不算"""
        y0, y1 = WORKSHOP_AREA
        out = []
        for t, b in _boxes(s[y0:y1 + 60, 700:1400], y0, 700):
            if t.replace(" ", "") not in ("領取", "须取", "須取") or _center(b)[1] > y1:
                continue
            sat = cv2.cvtColor(s[b[1]:b[3], b[0]:b[2]], cv2.COLOR_BGR2HSV)[..., 1].mean()
            if sat >= WORKSHOP_LIT:   # 亮的是橘色底；還沒做好是灰色（飽和度低）
                out.append(_center(b))
        return sorted(out, key=lambda p: p[1])

    def collect_workshop(self):
        """廣告都看完後：捲回最上面，由上往下把亮著的「領取」都按掉（2026-12-19 使用者選順便領取；
        2026-12-23 擁有者：找廣告時已經往下捲，不捲回去就領不到最上面的鑄幣廠）。回傳領了幾個"""
        for _ in range(WORKSHOP_SCROLLS + 1):
            if self.scroll_workshop(up=True) is None:
                break
        n = 0
        for i in range(WORKSHOP_SCROLLS + 1):
            btns = self.workshop_ready(self.cap())
            for _ in range(4):   # 一個畫面最多露出 2 顆，多的次數給沒按到的重按
                if not btns:
                    break
                p = btns[0]
                self.log("[ad  ] 作坊：領取")
                self.tap(*p, 1.5)
                if not self.wait_home(10):   # 有獎勵視窗就按「點擊螢幕繼續」
                    self.log("[warn] 作坊：領取後沒有回到作坊頁面")
                    return n
                btns = self.workshop_ready(self.cap())
                if not any(self._same_btn(p, q) for q in btns):   # 還亮著 = 沒按到，不算
                    n += 1
            if i == WORKSHOP_SCROLLS or self.scroll_workshop() is None:
                break
        return n

    def open_workshop(self):
        if not self.to_main():
            return None
        self.main_tab("貓莊園")
        for _ in range(2):
            self.tap(FARM_WORKSHOP[0], self.cap().shape[0] + FARM_WORKSHOP[1], 1.5)
            s = self.cap()
            if self.is_workshop(s):
                return s
        return None

    def scroll_workshop(self, up=False):
        """作坊頁往下（up=True 往上）捲一段，回傳捲完的截圖；捲不動（到底／到頂了）回 None"""
        before = cv2.cvtColor(self.cap(), cv2.COLOR_BGR2GRAY)
        k = self.k
        a, b = (900, 1800) if up else (1800, 900)
        self.dev.swipe(720 * k, a * k, 720 * k, b * k, 0.6)
        self.tapped = time.time()
        time.sleep(1.5)
        s = self.cap()
        after = cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)
        y0, y1 = WORKSHOP_AREA
        diff = float(np.abs(after[y0:y1].astype(int) - before[y0:y1].astype(int)).mean())
        return s if diff >= 8 else None

    def do_workshop(self):
        n0, failed = self.done, set()
        for attempt in range(2):   # 卡住重開遊戲後再走一次
            s = self.open_workshop()
            if s is None:
                self.log("[warn] 打不開「作坊」頁面，略過作坊")
                return
            self.home = self.is_workshop
            restarted, scrolls, unchecked = False, 0, False
            for _ in range(WORKSHOP_MAX):
                btns = [p for p in self.workshop_ads(s) if (scrolls, p[1] // 100) not in failed]
                if not btns:
                    if scrolls >= WORKSHOP_SCROLLS:
                        break
                    s = self.scroll_workshop()
                    if s is None:
                        break
                    scrolls += 1
                    continue
                x, y = btns[0]
                self.log("[ad  ] 作坊：觀看廣告")
                r = self.watch(x, y)
                if r == "ok":
                    self.done += 1
                    adstate.update("workshop", add=1)
                elif self._ad_failed(r, "作坊"):
                    restarted = True
                    break
                else:
                    failed.add((scrolls, y // 100))
                s = self.cap()
            else:
                unchecked = True
            if not restarted:
                break
        else:
            unchecked = True   # 兩次都卡住重開：後面的作坊還沒找
        n = self.done - n0
        # 今天看過就領（不只看這次看了幾支：上次看完、還沒領就被停止的，這次要補領）。兩次都卡住重開時在主畫面，要再走過去
        if adstate.load()["workshop"]["done"] and (not restarted or self.open_workshop() is not None):
            if not self.collect_workshop() and n:
                self.log("[warn] 作坊：看完廣告但沒有找到亮著的「領取」，沒有領取")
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
        if self.nav.task_score(self.cap()) < TASK_TH:   # 不在「大廳」分頁
            self.main_tab("大廳")
        # OCR 常把「運」讀錯（實測「每日通勢」）
        hit = _find(_boxes(self.cap()[700:1700, 1100:1440], 700, 1100), ("每日運", "日運勢", "日通勢", "日運势"))
        if not hit:
            return None
        x, y = _center(hit[1])
        for _ in range(2):
            self.tap(x, y - 60, 2.0)   # 字上面的圖示
            s = self.cap()
            if self.is_fortune(s):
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
            p = self.fortune_ad(self.cap())
            if p or time.time() - t0 >= FORTUNE_BTN_WAIT:
                return p
            time.sleep(1)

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
            r = self.watch(*p)
            if r == "ok":
                self.done += 1
                adstate.update("fortune", add=1, left=None)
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
        r = self.watch(x, y)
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
