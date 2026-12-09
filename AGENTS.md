# 忍者喵喵 自動選技能

截取 Google Play 遊戲電腦版的畫面（雷電模擬器 + ADB 的版本 2026-12-09 刪掉了），以 OpenCV 辨識手機遊戲「忍者喵喵」戰鬥中的技能卡（3 選 1）、Boss 轉盤、大廳和關卡資訊，再模擬點擊。選卡依據技能樹＋這場狀態＋Boss 特性，加上從使用者在本機網頁「模擬選卡」的回答學到的選法。使用者用繁體中文溝通，Windows 環境。
增加功能或修改功能時，應考慮到會有不同角色、技能、情況的方式去做出通用版本，詳細遊戲畫面會出現什麼情況可詢問使用者，因為目前測試環境只有這個帳號與這台電腦。

遊戲規則和每個畫面的版面／操作：[docs/game_guide.md](docs/game_guide.md)。

## 改哪塊先讀哪份

| 要動的地方 | 先讀 |
|---|---|
| 控制面板 `panel.py`、模擬選卡網頁 `picker.py` / `picker.html` 的介面 | [docs/dev/ui.md](docs/dev/ui.md) |
| 畫面分類、選卡畫面時機、轉盤、角色大招、結算星數、打法/進關方式、切關、任務失敗、座標 | [docs/dev/screens.md](docs/dev/screens.md) |
| 卡片資料庫、同卡判斷、系列圖示、卡片 → 技能樹節點 | [docs/dev/cards.md](docs/dev/cards.md) |
| 選卡打分 `brain.py`、學習、這場狀態 `runstate.py`、技能樹規則、模擬出卡 `sim.py` | [docs/dev/brain.md](docs/dev/brain.md) |
| 大廳、關卡「?」、Boss 特性、換配裝、角色頭像、忍術等級 | [docs/dev/stage.md](docs/dev/stage.md) |
| Google Play 視窗的截圖和點擊 | [docs/dev/device.md](docs/dev/device.md) |

文件裡標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

## 入口

- `start.bat` 是唯一的啟動檔 → `ninja_auto/panel.py`（控制面板）。面板在背景跑主迴圈和模擬選卡，不開主控台視窗。
- Python 環境是專案根目錄的 `.venv`：`start.bat` 找到 Python 後交給 `ninja_auto/launch.py`（只用標準函式庫），第一次執行（或 `requirements.txt` 跟 `.venv\requirements.txt` 不一樣時）建立/補裝，再用 `.venv` 的 `pythonw` 開面板。面板用 `sys.executable` 開子程式，所以子程式也跑在 `.venv`。**`start.bat` 只能寫 ASCII**：cmd 會把含中文的行切壞（`chcp 65001` 也一樣），中文訊息放 `launch.py` 或用 `type` 印 `no_python.txt`。`requirements.txt` 的 `rapidocr`、`onnxruntime` 固定在實測過的版本。OpenCV 用 `opencv-python-headless`（RapidOCR 依賴它）；別裝 `opencv-contrib-python`，兩個都裝在 `cv2` 資料夾會互相蓋掉。`launch.py` 的 `OBSOLETE` 補裝時先移除舊套件（contrib、Paddle 三個），裝完 `ocr.warmup()` 先下載辨識模型。
- 指令都在 `ninja_auto/` 裡執行，模組用相對 import：
  - `python auto_skill.py`：主迴圈。`--test 圖.png` 離線辨識、`--shot` 截圖到 `shots/`、`--stats` 統計、`--advance` 強制自動通關、`--levels` 讀忍術等級、`--loadouts` 讀配裝名稱。
  - `python picker.py`：模擬選卡網頁（127.0.0.1:8765）；測試用 `--no-browser --port 8766`。
  - `python sim.py`：檢查模擬出卡分布。`python tree.py --update / --check / --selftest`：重抓技能樹、看卡片對應、自我測試。

## 架構

| 檔案 | 職責 |
|---|---|
| `panel.py` | 控制面板（tkinter）：所有設定開關（`SECTIONS`）、開始/停止主迴圈、日誌 |
| `auto_skill.py` | 主迴圈：截圖、畫面分類、戰鬥判定、選卡、轉盤、角色大招、讀「?」、換配裝、自動通關、紀錄 |
| `localdata.py` | 本機資料和共用資料分兩層：共用的 `cards/`、`monsters/`、`characters/`、`skills/`（作者發佈，程式只讀）疊上本機的 `local/`（不進版本庫）；新編號 `c-` + 亂數；作者的合併表 `aliases.json`。見 [cards.md](docs/dev/cards.md#資料庫維護) |
| `cards.py` | 卡片資料庫（`localdata.Store("cards")`）：同卡判斷、合併重複卡 |
| `tree.py` | 技能樹（前置/衝突/跨系列/技能等級解鎖），資料抓自 catshino.org 存 `data/skill_tree.json`（放進版本庫，新環境直接能用；`python tree.py --update` 更新，沒有檔案時按開始也會自動下載）；`TreeState`；`match_card` 卡片 → 節點 |
| `runstate.py` | 這一場的狀態（開場技能、已有系列、選過的節點）；寫 `logs/decisions.jsonl`、`logs/runs.jsonl`、`logs/characters.json` |
| `brain.py` | 依局面選卡（線性特徵 × 權重 + 學到的偏好，可解釋）與 `train()` |
| `sim.py` | 模擬戰鬥：開一場、照技能樹出 3 張卡、選了更新狀態；寫 `logs/sim.jsonl`、`logs/sim_session.json`、`logs/sim_model.json` |
| `picker.py` + `picker.html` | 模擬選卡網頁伺服器與前端 |
| `stageinfo.py` | 大廳（關卡號碼、屬性加成、配裝名稱、主角頭像）與關卡「?」（妖魔頭像、Boss 特性）；頭像在 `monsters/`、`characters/`（共用）＋ `local/` 同名資料夾（本機新看到的、Boss 特性）。不進版本庫的只有個人資料：`config.json`（含模擬選卡學到的偏好）、`logs/`（含模擬選卡的回答）、`shots/`、`local/` |
| `loadouts.py` | 依這關 Boss 換大廳配裝 |
| `navigate.py` | 走到要打的關卡：主畫面分頁 → 大廳「任務」、選關視窗（分頁、第幾關、📍 最新一關） |
| `skilllevels.py` | 讀 貓莊園 → 忍術 頁面每個技能的 Lv，存 `config.json` 的 `skill_levels` |
| `ocr.py` | 兩種 OCR，見下方 |
| `update.py` | 面板「更新」：比 `VERSION` 和 GitHub Release → 備份 `local/` 和紀錄 → 換成新版（git 或下載 zip）→ 套用作者的合併表；`--resume` 接著做沒做完的、第一次把舊版面搬進 `local/`（`update_legacy.py` 只接手舊版更新做到一半的），見 [ui.md](docs/dev/ui.md#更新updatepy) |
| `release.py`、`collect.py` | 作者用：發佈新版（改 `VERSION`、tag、`gh release create`）；把問題回報 zip 裡別人的 `local/` 收進共用資料 |
| `bugreport.py` | 問題回報：`logs/run.log`、`logs/recent_shots/`（主迴圈存的最近截圖）、打包 `logs/reports/*.zip`、GitHub issue 網址，見 [ui.md](docs/dev/ui.md#問題回報bugreportpy) |
| `icon.ico`、`icon.png` | 面板和模擬選卡網頁的圖示（選卡貓爪，`make_icon.py` 產生），見 [ui.md](docs/dev/ui.md#外觀) |
| `skills/*.png` | 技能**系列**圖示庫（檔名 = 系列名）；技能樹沒有的卡（緊急屏障修復）用標題當檔名；`skills/_ult/` 放角色大招圖示，這個資料夾就是大招清單；`skills/_bar/` 技能欄樣板。主迴圈新存的圖示都寫 `local/skills/` 同樣的位置；標題讀不出來、或系列不能確定的放 `local/skills/_unknown/` |
| `templates/` | 畫面元素樣板（`confirm.png`、`digits/` 已不再使用） |
| `logs/picks.csv` | 每次選卡紀錄 |

## 工作規則

- **使用者的遊戲在跑**：實機點擊會影響使用者正在玩的那一場。離線驗證優先用 `--test` 和 `shots/` 的截圖。改跟時間有關的流程（大廳、「?」、進關、換配裝）要自己用實機跑一遍，做法見 [stage.md](docs/dev/stage.md)。
- **`config.json` 會被熱更新**：執行中的腳本看 mtime 重新載入，面板和模擬選卡也寫這個檔。測試會寫入它的功能之前先備份、測完還原；測試模擬選卡會寫 `logs/sim*` 和 config 的 `brain_weights`/`brain_taste`，測完刪掉/還原。
- **新設定**加在 `panel.py` 的 `SECTIONS`。新行為先用現有勾選的組合表達；使用者要求的才加新開關（例：進關方式由「打法」單選一個設定決定，取代以前兩個勾選，見 [screens.md](docs/dev/screens.md#進關方式打法)）。
- **只能有一個主迴圈**：兩個會搶截圖、重複點擊、互相蓋掉卡片資料庫，所以主迴圈綁 127.0.0.1:8799 當鎖，第二個直接退出。背景任務停掉後確認 python 子程序真的結束了。
- **共用資料夾程式只讀**：存檔一律寫 `local/`（`localdata.Store`、`new_icon_path`），不然 git 使用者 `git pull` 會衝突、更新會蓋掉。改卡片用 `CardDB.merge/delete/merge_duplicates`（同步改寫紀錄檔的舊 id），見 [cards.md](docs/dev/cards.md#資料庫維護)。
- **路徑有中文**：`cv2.imread/imwrite` 讀不到，一律用 `imread`/`imwrite` 輔助函式（`np.fromfile` + `imdecode`）。主控台輸出前 `sys.stdout.reconfigure(encoding="utf-8")`。
- **座標**以寬 1440 為基準（`BASE_W`），校正用 `--shot` 抓實機畫面量，見 [screens.md](docs/dev/screens.md#座標)。

## OCR

兩種引擎分工固定，別混用：

- `read_accurate` = RapidOCR（PP-OCRv5 mobile，ONNX Runtime）：**技能卡標題**、Boss 特性、關卡資訊、大廳文字、忍術等級、配裝名稱。卡片標題約 0.04 秒、Boss 說明框約 0.4 秒。沒裝或載入失敗時退回 Windows OCR。
- `read_lines` = Windows 內建 OCR（zh-Hant-TW，`winrt-*`，約 0.01 秒）：**只讀技能卡的等級和效果文字**。資料庫存的效果文字是它讀的，`_same_text` 拿新讀的跟存的逐字比，換引擎寫法不同會被當成新卡。OCR 會漏字，不能當卡片身分。
- **定案**（2026-12-05 選引擎）：34 張代表性卡片標題（24 張難的 + 10 張簡單的）限 2 核心比過：Windows OCR 全對 16 張；PaddleOCR v5 mobile 32 張、0.15 秒；**RapidOCR v5 mobile 33 張、0.08 秒**；v6 small 33 張、0.11 秒；v6 tiny 22 張；v5 server 34 張但 2.5 秒；OneOCR（剪取工具的引擎）32 張、0.05 秒，但 DLL 不能散佈、剪取工具改版就可能壞。Boss 說明、大廳、忍術等級、配裝名稱 63 張截圖的解析結果跟 PaddleOCR 完全一樣，總時間 94 → 21 秒。
- RapidOCR 設定（`ocr._load_rapid`）：`Det.limit_type="max"` + `limit_side_len=640`（預設把短邊放大到 736，卡片標題一張 1.3 秒）；ONNX Runtime 限 2 執行緒、關掉空轉（`_no_spin`，不關的話限 2 執行緒實際吃 2.9 核心），加 `_rlock` 一次只讓一個執行緒讀（三張平行讀時才不會變 6 執行緒）。**預設會用滿全部核心**，會跟模擬器搶 CPU，別拿掉限制。模型第一次讀到字時才下載到 `.venv\Lib\site-packages\rapidocr\models`，載入不會印東西。
- 簡體/日文字形統一換掉（`ocr._fix`）：祕→秘、壊→壞、撃→擊、手里劍→手裏劍、沖擊→衝擊；卡片標題結尾的「十」是「＋」（`cards.ocr_label` 換成「+」）。
- `ocr.read_lines` 有加鎖，保留：三張卡平行 `lookup` 時共用的 `OcrEngine` 會回傳空字串，卡被當成新卡（曾因此產生 19 張重複卡）。
