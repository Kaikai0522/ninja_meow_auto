# 截圖/點擊後端（`device`）

標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

`make_device(cfg)` 只有 `Window`（Google Play 遊戲電腦版）。雷電模擬器 + ADB 的版本 2026-12-09 使用者決定刪掉（有 Google Play 版就不需要了），舊 config 的 `device`、`adb`、`serial`、`card_taps` 不再讀。

驗證點擊要看「選中的是不是那張卡」或問使用者；選卡畫面消失不代表點到了（使用者可能自己點了）。

## 關機時不開新程式

Windows 關機/登出途中新開的程式會啟動失敗，跳「應用程式無法正確啟動 (0xc0000142)」視窗（2026-12 事件記錄的時間都落在關機那一刻，當時是雷電的 adb.exe）。所以 `notify` 開 powershell 前先看 `shutting_down()`（`GetSystemMetrics(SM_SHUTTINGDOWN)`）；面板也在 `WM_SAVE_YOURSELF`（Tk 由 `WM_QUERYENDSESSION` 轉來）停掉背景程式。

## `Window`（Google Play 遊戲電腦版）

### 截圖

- **用 Windows Graphics Capture（`windows-capture` 套件）**：擷取 Google Play 頂層視窗（WGC 只能抓頂層），回呼裡照 `_game_box` 切出遊戲那塊（`cvtColor` BGRA→BGR，1.7 ms），等主迴圈要拿時（`_wgc_scale`）才放大回視窗內容區大小。**WGC 畫面是整個頂層視窗（`GetWindowRect`，例 1440×2443）縮到外框大小（例 1437×2440）**，切的位置要乘這個比例：只照外框位置切的第一版左上對齊、右下偏 3 像素，技能欄（在右側）偏 3~4 像素，跟舊欄樣板只剩 0.57~0.67，開場就另存了沙暴/閃電雲/冰雪監獄欄樣板，大廳頭像也多存了兩個重複的（p0004 = p0001、p0005 = p0002，已刪掉合併）。修正後跟 PrintWindow 分區比對偏移 ≤ 0.4 像素，舊欄樣板相似度 0.99。`screencap` 拿最新那張，有新的才縮放（約 5 ms；畫面沒變時 WGC 不送新的，沿用最後一張）。為什麼不在回呼裡縮放（2026-12-16 實測，1344×2389）：戰鬥中 WGC 每秒送約 23 張，主迴圈只拿 6～8 張，回呼裡每張都縮放（直接讀 `buf[..., :3]` 要 27～33 ms）白吃 CPU；改成用到才縮放後，每秒拿 7 張的截圖 CPU 從 1.1～1.2 核心降到 0.4～0.65 核心，新舊畫面逐像素相同。複製時別用 numpy 的 `buf[..., :3].copy()`（跳著讀第 4 個通道，19 ms）。截圖 = 視窗內容區大小（例：1344×2389），`surf = None`，點擊不換算。`cursor_capture=False`、`draw_border=False`（Windows 10 不支援就用預設）。
- **為什麼不用 PrintWindow**（2026-12-08 使用者反映角色一直抽動、畫面閃爍）：`PrintWindow(PW_RENDERFULLCONTENT)` 每抓一張遊戲就掉一格。用另一個 WGC 當錄影機量 8 秒：PrintWindow 49 張 → 遊戲重複畫格 21 格；WGC 截 151 張 → 0 格。解析度從 2011 寬降到視窗大小，`shots/gpg/` 和 `logs/result/` 縮到 1344 寬重跑辨識：畫面類型、卡名、星數全部一樣，分數差 ≤ 0.02。
- 安裝：`windows-capture` 宣告依賴完整版 `opencv-python`（會跟 headless 版互相蓋掉 cv2），所以不寫進 `requirements.txt`，由 `launch.py` 的 `NODEPS` 用 `--no-deps` 另外裝。
- **殘影過濾 `GhostFilter`**（2026-12-09 回報）：有人的 Google Play 遊戲，WGC 每 0.1 秒在現在的畫面（結算）和幾分鐘前的 Loading 之間跳，Loading 那張每次逐像素相同。戰鬥判定一直切換、結算等不到連續 2 秒 3 星而 90 秒逾時。不開工具只用 Discord 直播（也是 WGC）一樣閃，使用者自己看正常，原因是 Windows 的 MPO（見下一點），工具這邊先把舊畫面濾掉。回呼裡每 4 像素取樣算 CRC，同一張在 3 秒內「隔著別張又回來」3 次、且沒有別張也回來 2 次以上，就當殘影丟掉；認定後 3 秒內還出現就繼續擋。回報的 180 張截圖只漏過剛開始的 3 張；正常動畫、兩張交替、靜止畫面都不丟；本機 8 秒 197 張丟 0 張。限制：真實畫面完全靜止又夾著殘影時分不出誰是殘影，就都不擋。
  - **原因：Windows 的 MPO（多平面疊加）**。MPO 開著時，DWM 可以把 crosvm 的 DirectComposition 交換鏈直接升到顯示卡的疊加層，由螢幕硬體直接顯示，DWM 不再把它合成進視窗畫面。使用者在螢幕上看到的是疊加層，所以正常；WGC（這個工具、Discord、OBS 視窗擷取）拿的是 DWM 的畫面，會在新畫面和「升到疊加層那一刻 DWM 最後合成的那張」之間交替，所以殘影是某個時間點凍住的畫面（回報裡一次是 Loading，一次是 Wave 7）。關掉 MPO，DWM 每格都自己合成，擷取就正常。**根治（使用者自己改，工具不動系統設定）**：登錄檔 `HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\Dwm` 新增 DWORD（32 位元）`OverlayTestMode` = 5，重新開機（專案根目錄附了 `修正截圖閃爍/修正閃爍（關閉MPO）.reg`、`還原MPO.reg`，UTF-16 LE + BOM、CRLF，regedit 才讀得懂；**定案**（2026-12-09）：使用者說這是例外情況，不放進面板，只用 .reg 檔＋日誌提示＋通知＋README；解法來自 [Reddit](https://www.reddit.com/r/googleplay/comments/1qryv03/desktop_google_play_games_flickering_on_discord/)）。
  - 佐證：作者電腦（RTX 4070 Ti SUPER、驅動 610.88）主螢幕 dxdiag 寫 MPO MaxPlanes 4，但登錄檔早就設了 `OverlayTestMode=5`，所以一直重現不出來。[NVIDIA 論壇](https://www.nvidia.com/en-us/geforce/forums/geforce-graphics-cards/5/591636/google-play-games-on-pc-crosvmvulkan-window-flick/)的 RTX 5080 回報換成內顯就好，也符合（內顯不把這種畫面升到疊加層）。crosvm 繪圖程序載入 `vulkan-1`/`nvoglv64` + `d3d11`/`dcomp`：Vulkan 畫、D3D11 + DirectComposition 呈現。
  - 一次認定裡濾掉 `LOG_DROPS`（3）張才寫日誌：靜止畫面（例如選卡停手、等使用者自己選）偶爾被誤判、只濾掉 1 張，日誌寫出來使用者會以為又出錯（2026-12-14）。
  - 一次認定裡濾掉 `NOTIFY_DROPS`（10）張時（每個程序一次，`GhostFilter.hinted`）跳 `notify`「截圖會閃爍」（2026-12-10 使用者要求：有閃爍要通知，不能只寫日誌）。不是一認定就通知：同一天關了 MPO 的電腦在選卡畫面誤判一次（靜止畫面剛好回來 3 次，只濾掉 1 張、畫面沒閃），跳了通知；真的殘影每 0.1 秒夾一次，1～2 秒就到 10 張。通知內容：沒設 `OverlayTestMode=5` 就寫「雙擊 .reg 檔、重新開機」（日誌也印），已經關了 MPO 還閃就請使用者出錯時按「回報問題」。問題回報「環境.txt」寫顯示卡、驅動、crosvm 用哪張卡（`bugreport.gpu_info`）和 MPO 有沒有關（`bugreport.mpo_state`）。
- **關掉遊戲只會隱藏視窗**（2026-12-25 實測）：Google Play 不銷毀視窗，`IsWindow` 還是 True，大小也變了；以前只查 `IsWindow`，關遊戲後每秒印「遊戲視窗大小在變」空轉 1.5 小時、沒有通知。所以 `_hwnd` 連 `IsWindowVisible(top)` 一起查（最小化時仍是 True），不見了就停掉擷取、重新找視窗，5 秒都找不到才丟 `GameClosed`。
- WGC 開不起來（沒裝、系統不支援、3 秒沒送畫面）才退回下面的 PrintWindow。
- 退回時：`PrintWindow(PW_RENDERFULLCONTENT)` 擷取標題含 `win_title` 的頂層視窗底下 class `CROSVM_*` 的子視窗 = 只有遊戲畫面（頂層視窗含 Google Play 的標題列/側欄）。被蓋住也抓得到，最小化抓不到。
- **PrintWindow 給的是遊戲內部繪圖面，不會縮成視窗大小**（例：視窗 1344×2389，繪圖面 2011×3579；畫布只開視窗大小時只抓到左上角約 2/3）。所以 `_probe` 先用 2.5 倍畫布量有內容的範圍（比例不對就下次再量，每 30 秒/視窗變大小時重量）。截圖是繪圖面座標，`tap` 再按比例換回視窗座標。每張約 0.08 秒。
- 要 `SetProcessDpiAwareness(2)` 拿實體像素。

### 點擊

- **定案**：只用背景的 `PostMessage`（`SendInput` 移動滑鼠的版本已刪：要搶前景、使用者動滑鼠會點歪）。送 WM_MOUSEMOVE / LBUTTONDOWN / LBUTTONUP（lParam = 視窗座標）給 **CROSVM_1**（送給裡面的 subWin 沒反應）。不搶前景、不動游標、被蓋住也點得到。
- 遊戲被別的視窗蓋住後點擊會跑到左上角，所以每次點擊前先 PostMessage 一組啟用訊息：WM_ACTIVATEAPP / WM_NCACTIVATE / WM_ACTIVATE(WA_CLICKACTIVE) 給頂層視窗、WM_SETFOCUS 給 CROSVM_1（不會真的拉到最前面）。遊戲全程被蓋住跑過一整場：選卡、轉盤、角色大招、結算 → 大廳 → 進入關門 → 下一場全部有效。
- **`Window.tap` 每下加 ±3 像素隨機偏移且跟上一下不同，別拿掉**：使用者從工作列把遊戲叫到前景再切走後，按在跟上一下完全相同的位置會沒反應（選卡三個位置固定，所以整場點不到、看起來在狂點左上角）；按在旁邊幾像素就點到、之後恢復。只先 MOUSEMOVE 到旁邊再按回原位、不送啟用訊息、按久一點、WM_MOUSEACTIVATE、送給 subWin 都沒用。上一下可能是別的程序點的，所以用隨機。重現：SetForegroundWindow 遊戲頂層視窗（先送 Alt）→ 切回原視窗 → 在選卡畫面點跟上一下相同的座標。
- **選卡只點一下**：0.15 秒內連點兩下會讓同一組卡一直選不到。太早點（卡片還在進場）只是沒反應，主迴圈 0.8 秒後看到卡還在會再點；快速路徑也要等卡片停住（`settled`）才點（不等時一場 35 次有 15 次第一下沒吃到）。
- **點了沒反應要重點**（使用者 2026-12-08）：背景點擊送出去不知道遊戲有沒有吃到，每個點擊都要看下一張畫面有沒有變、沒變就再點。選卡、轉盤、大廳進入關門、結算確認（主迴圈每 3 秒重按，到 `advance_timeout` 才停）、「?」的開/關、Boss 說明框、配裝選單都有；只點一下就不管的流程會卡在那個畫面（2026-12-08 第 193 關卡在「?」）。
- 同一組卡點了 `card_max_tries`（4）次還在就停手並通知，印出 `Window.diag()`（游標/前景/視窗位置）。重點要越隔越久（`CARD_RETRY_GAPS`：第 1 下照 `after_tap_delay`，之後 1.5、3、5 秒，約 10 秒才通知）：2026-12-14 使用者從工作列把遊戲叫到前景後，接下來 1～2 秒的點擊都沒反應（隨機偏移也沒用），原本每 0.8 秒重點、1.6 秒就點完 3 下跳通知。選卡時遊戲停住，等久一點沒關係。等的時候不睡、繼續看畫面（卡面跟點的時候一樣才擋著），使用者自己選了卡就馬上接著處理戰鬥。系列名一樣、卡片 id 也一樣才算同一組（沒有 id 的新卡那格不比），連兩組卡系列相同不會被當成重點。
- 拖曳用按住拖曳的滑鼠訊息。

### 時間與門檻

- 每張很快（約 0.003~0.04 秒），所以「卡片停住了沒」改成比 ≥ 0.25 秒前的那張、最多等 3 秒；`ult_streak` 仍是張數。
- 門檻跟以前雷電 ADB 時一樣（`shots/gpg/` 有一整場的樣本）：戰鬥 pause 0.98、四項全有；光環亮著約 0.7、畫面亮度 0.4~0.5；卡片文字 IoU 同卡約 0.82~0.92，高於 0.80 門檻。卡片彈出動畫中那張會被壓扁、三個圖示都 `?`（約 0.27），等停住就好。
