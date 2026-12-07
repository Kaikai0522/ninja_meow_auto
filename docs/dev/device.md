# 截圖/點擊後端（`device`）

標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

`make_device(cfg)` 依 config `device` 選：`adb`（雷電，預設）或 `window`（Google Play 遊戲電腦版，沒有 ADB）。面板「遊戲 → 在哪裡玩」切換，主迴圈偵測到 `DEVICE_KEYS` 改變會熱切換。

驗證點擊要看「選中的是不是那張卡」或問使用者；選卡畫面消失不代表點到了（使用者可能自己點了）。

## `adb`（雷電模擬器）

- `adb.exe`：config `adb` 的路徑存在就用；不存在（別人的電腦、雷電裝在別處）由 `find_adb` 自動找：登錄檔解除安裝資訊裡 `DisplayIcon` 是 `dnplayer.exe` 的資料夾，再加 C~J 槽的 `LDPlayer\*`、`leidian\*`、`Program Files\LDPlayer\*`、`ChangZhi\*`，版本號大的優先（哪一版的 adb 都連得到任何一版的模擬器）。都找不到就 `sys.exit` 印中文說明。
- **關機時不開 adb.exe**：Windows 關機/登出途中新開的程式會啟動失敗，跳「adb.exe 應用程式無法正確啟動 (0xc0000142)」視窗（2026-12 事件記錄的時間都落在關機那一刻）。所以 `Adb._run` 每次先看 `shutting_down()`（`GetSystemMetrics(SM_SHUTTINGDOWN)`），是就直接結束；面板也在 `WM_SAVE_YOURSELF`（Tk 由 `WM_QUERYENDSESSION` 轉來）停掉背景程式。
- 截圖用 raw `screencap`（不加 `-p`，快 3 倍）。1440×2560 每張 0.3~0.6 秒，是整體速度瓶頸。
- 拖曳用 `input swipe`。

## `window`（Google Play 遊戲電腦版）

### 截圖

- `PrintWindow(PW_RENDERFULLCONTENT)` 擷取標題含 `win_title` 的頂層視窗底下 class `CROSVM_*` 的子視窗 = 只有遊戲畫面（頂層視窗含 Google Play 的標題列/側欄）。被蓋住也抓得到，最小化抓不到。
- **PrintWindow 給的是遊戲內部繪圖面，不會縮成視窗大小**（例：視窗 1344×2389，繪圖面 2011×3579；畫布只開視窗大小時只抓到左上角約 2/3）。所以 `_probe` 先用 2.5 倍畫布量有內容的範圍（比例不對就下次再量，每 30 秒/視窗變大小時重量）。截圖是繪圖面座標，`tap` 再按比例換回視窗座標。每張約 0.08 秒。
- 要 `SetProcessDpiAwareness(2)` 拿實體像素。

### 點擊

- **定案**：只用背景的 `PostMessage`（`SendInput` 移動滑鼠的版本已刪：要搶前景、使用者動滑鼠會點歪）。送 WM_MOUSEMOVE / LBUTTONDOWN / LBUTTONUP（lParam = 視窗座標）給 **CROSVM_1**（送給裡面的 subWin 沒反應）。不搶前景、不動游標、被蓋住也點得到。
- 遊戲被別的視窗蓋住後點擊會跑到左上角，所以每次點擊前先 PostMessage 一組啟用訊息：WM_ACTIVATEAPP / WM_NCACTIVATE / WM_ACTIVATE(WA_CLICKACTIVE) 給頂層視窗、WM_SETFOCUS 給 CROSVM_1（不會真的拉到最前面）。遊戲全程被蓋住跑過一整場：選卡、轉盤、角色大招、結算 → 大廳 → 進入關門 → 下一場全部有效。
- **`Window.tap` 每下加 ±3 像素隨機偏移且跟上一下不同，別拿掉**：使用者從工作列把遊戲叫到前景再切走後，按在跟上一下完全相同的位置會沒反應（選卡三個位置固定，所以整場點不到、看起來在狂點左上角）；按在旁邊幾像素就點到、之後恢復。只先 MOUSEMOVE 到旁邊再按回原位、不送啟用訊息、按久一點、WM_MOUSEACTIVATE、送給 subWin 都沒用。上一下可能是別的程序點的，所以用隨機。重現：SetForegroundWindow 遊戲頂層視窗（先送 Alt）→ 切回原視窗 → 在選卡畫面點跟上一下相同的座標。
- **選卡只點一下**（忽略 `card_taps`）：0.15 秒內連點兩下會讓同一組卡一直選不到。太早點（卡片還在進場）只是沒反應，主迴圈 0.8 秒後看到卡還在會再點；快速路徑也要等卡片停住（`settled`）才點（不等時一場 35 次有 15 次第一下沒吃到）。
- 同一組卡點了 `card_max_tries`（3）次還在就停手並通知，印出 `Window.diag()`（游標/前景/視窗位置）。
- 拖曳用按住拖曳的滑鼠訊息。

### 其他差異

- 每張快很多，所以「卡片停住了沒」改成比 ≥ 0.25 秒前的那張、最多等 3 秒；`ult_streak` 仍是張數。
- 門檻沿用雷電的不用改（`shots/gpg/` 有一整場的樣本）：戰鬥 pause 0.98、四項全有；光環亮著約 0.7、畫面亮度 0.4~0.5；卡片文字 IoU 同卡約 0.82~0.92，高於 0.80 門檻。卡片彈出動畫中那張會被壓扁、三個圖示都 `?`（約 0.27），等停住就好。
