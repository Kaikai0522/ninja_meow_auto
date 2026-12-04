# 忍者喵喵 自動選技能

用 ADB 截取雷電模擬器（LDPlayer 14）或 Google Play 遊戲電腦版的畫面，以 OpenCV 辨識手機遊戲「忍者喵喵」戰鬥中的技能卡（3 選 1）、Boss 轉盤、大廳和關卡資訊，再模擬點擊。選卡依據技能樹＋這場狀態＋Boss 特性，加上從使用者在本機網頁「模擬選卡」的回答學到的選法。使用者用繁體中文溝通，Windows 環境。

遊戲規則和每個畫面的版面／操作：[docs/game_guide.md](docs/game_guide.md)。

## 改哪塊先讀哪份

| 要動的地方 | 先讀 |
|---|---|
| 控制面板 `panel.py`、模擬選卡網頁 `picker.py` / `picker.html` 的介面 | [docs/dev/ui.md](docs/dev/ui.md) |
| 畫面分類、選卡畫面時機、轉盤、角色大招、結算星數、自動通關/進關方式、任務失敗、座標 | [docs/dev/screens.md](docs/dev/screens.md) |
| 卡片資料庫、同卡判斷、系列圖示、卡片 → 技能樹節點 | [docs/dev/cards.md](docs/dev/cards.md) |
| 選卡打分 `brain.py`、學習、這場狀態 `runstate.py`、技能樹規則、模擬出卡 `sim.py` | [docs/dev/brain.md](docs/dev/brain.md) |
| 大廳、關卡「?」、Boss 特性、換配裝、角色頭像、忍術等級 | [docs/dev/stage.md](docs/dev/stage.md) |
| 雷電 ADB / Google Play 視窗的截圖和點擊 | [docs/dev/device.md](docs/dev/device.md) |

文件裡標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

## 入口

- `start.bat` 是唯一的啟動檔 → `ninja_auto/panel.py`（控制面板）。面板在背景跑主迴圈和模擬選卡，不開主控台視窗。
- Python 環境是專案根目錄的 `.venv`：`start.bat` 找到 Python 後交給 `ninja_auto/launch.py`（只用標準函式庫），第一次執行（或 `requirements.txt` 跟 `.venv\requirements.txt` 不一樣時）建立/補裝，再用 `.venv` 的 `pythonw` 開面板。面板用 `sys.executable` 開子程式，所以子程式也跑在 `.venv`。**`start.bat` 只能寫 ASCII**：cmd 會把含中文的行切壞（`chcp 65001` 也一樣），中文訊息放 `launch.py` 或用 `type` 印 `no_python.txt`。`requirements.txt` 的 Paddle 三個套件固定在實測過的版本；opencv 下限只能到 4.10（PaddleX 要 4.10，寫 4.11 會裝不起來）。
- 指令都在 `ninja_auto/` 裡執行，模組用相對 import：
  - `python auto_skill.py`：主迴圈。`--test 圖.png` 離線辨識、`--shot` 截圖到 `shots/`、`--stats` 統計、`--advance` 強制自動通關、`--levels` 讀忍術等級、`--loadouts` 讀配裝名稱。
  - `python picker.py`：模擬選卡網頁（127.0.0.1:8765）；測試用 `--no-browser --port 8766`。
  - `python sim.py`：檢查模擬出卡分布。`python tree.py --update / --check / --selftest`：重抓技能樹、看卡片對應、自我測試。

## 架構

| 檔案 | 職責 |
|---|---|
| `panel.py` | 控制面板（tkinter）：所有設定開關（`SECTIONS`）、開始/停止主迴圈、日誌 |
| `auto_skill.py` | 主迴圈：截圖、畫面分類、戰鬥判定、選卡、轉盤、角色大招、讀「?」、換配裝、自動通關、紀錄 |
| `cards.py` | 卡片資料庫 `cards/index.json` + `cards/cXXXX.png`：同卡判斷、合併重複卡 |
| `tree.py` | 技能樹（前置/衝突/跨系列/技能等級解鎖），資料抓自 catshino.org 存 `data/skill_tree.json`（不進版本庫，沒有就自動下載）；`TreeState`；`match_card` 卡片 → 節點 |
| `runstate.py` | 這一場的狀態（開場技能、已有系列、選過的節點）；寫 `logs/decisions.jsonl`、`logs/runs.jsonl`、`logs/characters.json` |
| `brain.py` | 依局面選卡（線性特徵 × 權重 + 學到的偏好，可解釋）與 `train()` |
| `sim.py` | 模擬戰鬥：開一場、照技能樹出 3 張卡、選了更新狀態；寫 `logs/sim.jsonl`、`logs/sim_session.json`、`logs/sim_model.json` |
| `picker.py` + `picker.html` | 模擬選卡網頁伺服器與前端 |
| `stageinfo.py` | 大廳（關卡號碼、屬性加成、配裝名稱、主角頭像）與關卡「?」（妖魔頭像、Boss 特性）；頭像存 `monsters/mXXXX.png`、`characters/pXXXX.png`（不進版本庫） |
| `loadouts.py` | 依這關 Boss 換大廳配裝 |
| `skilllevels.py` | 讀 貓莊園 → 忍術 頁面每個技能的 Lv，存 `config.json` 的 `skill_levels` |
| `ocr.py` | 兩種 OCR，見下方 |
| `skills/*.png` | 技能**系列**圖示庫（檔名 = 系列名）；`skills/_unknown/` 沒見過的；`skills/_bar/` 技能欄樣板 |
| `templates/` | 畫面元素樣板（`confirm.png`、`digits/` 已不再使用） |
| `logs/picks.csv` | 每次選卡紀錄 |

## 工作規則

- **使用者的遊戲在跑**：實機點擊會影響使用者正在玩的那一場。離線驗證優先用 `--test` 和 `shots/` 的截圖。改跟時間有關的流程（大廳、「?」、進關、換配裝）要自己用實機跑一遍，做法見 [stage.md](docs/dev/stage.md)。
- **`config.json` 會被熱更新**：執行中的腳本看 mtime 重新載入，面板和模擬選卡也寫這個檔。測試會寫入它的功能之前先備份、測完還原；測試模擬選卡會寫 `logs/sim*` 和 config 的 `brain_weights`/`brain_taste`，測完刪掉/還原。
- **新設定**加在 `panel.py` 的 `SECTIONS`。新行為先用現有勾選的組合表達；使用者要求的才加新開關（例：進關方式只由兩個勾選決定，見 [screens.md](docs/dev/screens.md#進關方式)）。
- **只能有一個主迴圈**：兩個會搶 ADB 截圖、重複點擊、互相蓋掉卡片資料庫，所以主迴圈綁 127.0.0.1:8799 當鎖，第二個直接退出。背景任務停掉後確認 python 子程序真的結束了。
- **改 `cards/`** 用 `CardDB.merge/delete/merge_duplicates`（同步改寫紀錄檔的舊 id），見 [cards.md](docs/dev/cards.md#資料庫維護)。
- **路徑有中文**：`cv2.imread/imwrite` 讀不到，一律用 `imread`/`imwrite` 輔助函式（`np.fromfile` + `imdecode`）。主控台輸出前 `sys.stdout.reconfigure(encoding="utf-8")`。
- **座標**以寬 1440 為基準（`BASE_W`），校正用 `--shot` 抓實機畫面量，見 [screens.md](docs/dev/screens.md#座標)。

## OCR

兩種引擎分工固定，別混用：

- `read_lines` = Windows 內建 OCR（zh-Hant-TW，`winrt-*`，快）：**只用在技能卡**，產生顯示用標籤。卡片資料庫的標題/效果是它讀的，`judge`/`_same_text` 拿新讀的跟存的逐字比，換引擎標點寫法不同（「:」→「：」）會被當成新卡；點擊前可能要讀標題，PaddleOCR 一張卡 0.75 秒太慢。OCR 會漏字，不能當卡片身分。
- `read_accurate` = PaddleOCR PP-OCRv5 mobile（準、慢）：Boss 特性、關卡資訊、大廳文字、忍術等級。Windows OCR 在遊戲字型上會漏單獨的字（「水/雷 屬性」→「水/屬性」）、▲▼ 讀成 A/v、9 讀不出（94000%→4000%）、「暈眩」漏「眩」。沒裝 PaddleOCR 時退回 Windows OCR。
- `ocr.read_lines` 有加鎖，保留：三張卡平行 `lookup` 時共用的 `OcrEngine` 會回傳空字串，卡被當成新卡（曾因此產生 19 張重複卡）。
- PaddleOCR 設定（`ocr._load_paddle`）：`enable_mkldnn=False`（paddlepaddle 3.3 在 Windows 開 oneDNN 會 NotImplementedError）；`text_det_limit_type="max"` + `side_len=640`（預設把短邊放大到 736，Boss 說明框 4 秒 → 2 秒，準確度一樣）。載入約 4 秒，會把下載/快取訊息印到 fd 1/2，所以載入時導到 nul（面板會把它們當紀錄），也因此別在背景執行緒預先載入。模型在 `%USERPROFILE%\.paddlex\official_models`。PaddleOCR 寫「祕」，統一換成「秘」。
