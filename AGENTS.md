# 忍者喵喵 自動選技能

截取 Google Play 遊戲電腦版視窗的畫面，以 OpenCV 辨識手機遊戲「忍者喵喵」戰鬥中的技能卡（3 選 1）、Boss 轉盤、大廳和關卡資訊，再模擬點擊。選卡依據技能樹＋這場狀態＋Boss 特性，加上從使用者在本機網頁「模擬選卡」的回答學到的選法。使用者用繁體中文溝通，Windows 環境。

功能一律做成**通用版本**：換角色、技能、情況都適用。測試環境只有這個帳號和這台電腦，遊戲畫面會出現什麼情況就問使用者。

遊戲規則和每個畫面的版面／操作：[docs/game_guide.md](docs/game_guide.md)。

## 改哪塊先讀哪份

| 要動的地方 | 先讀 |
|---|---|
| 控制面板 `panel.py`、模擬選卡網頁 `picker.py` / `picker.html`、啟動（`start.bat`、`launch.py`、套件）、問題回報、更新 | [docs/dev/ui.md](docs/dev/ui.md) |
| 畫面分類、選卡畫面時機、轉盤、角色大招、結算星數、打法/進關方式、切關、任務失敗、座標 | [docs/dev/screens.md](docs/dev/screens.md) |
| 卡片資料庫、同卡判斷、系列圖示、卡片 → 技能樹節點、本機/共用資料兩層 | [docs/dev/cards.md](docs/dev/cards.md) |
| 選卡打分 `brain.py`、學習、這場狀態 `runstate.py`、技能樹規則、模擬出卡 `sim.py` | [docs/dev/brain.md](docs/dev/brain.md) |
| 大廳、關卡「?」、Boss 特性、換配裝、角色頭像、忍術等級 | [docs/dev/stage.md](docs/dev/stage.md) |
| Google Play 視窗的截圖和點擊 | [docs/dev/device.md](docs/dev/device.md) |
| OCR 引擎、讀字速度、字形修正 | [docs/dev/ocr.md](docs/dev/ocr.md) |

文件裡標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

## 入口

- `start.bat` → `launch.py`（準備專案根目錄的 `.venv`）→ `panel.py`（控制面板）。面板在背景跑主迴圈和模擬選卡，不開主控台視窗。
- 指令都在 `ninja_auto/` 裡執行，模組用相對 import：
  - `python auto_skill.py`：主迴圈。`--test 圖.png` 離線辨識、`--shot` 截圖到 `shots/`、`--stats` 統計、`--advance` 強制自動通關、`--levels` 讀忍術等級、`--loadouts` 讀配裝名稱。
  - `python picker.py`：模擬選卡網頁（127.0.0.1:8765）；測試用 `--no-browser --port 8766`。
  - `python sim.py`：檢查模擬出卡分布。`python tree.py --update / --check / --selftest`：重抓技能樹、看卡片對應、自我測試。

## 架構

| 檔案 | 職責 |
|---|---|
| `panel.py` | 控制面板（tkinter）：設定開關（`SECTIONS`）、開始/停止主迴圈、日誌、工具按鈕 |
| `auto_skill.py` | 主迴圈：截圖、畫面分類、戰鬥判定、選卡、轉盤、角色大招、讀「?」、換配裝、自動通關、紀錄 |
| `localdata.py` | 共用資料（作者發佈，程式只讀）疊上本機 `local/` 的兩層存取；新編號 `c-` + 亂數；作者的合併表 `aliases.json` |
| `cards.py` | 卡片資料庫（`localdata.Store("cards")`）：同卡判斷、合併重複卡 |
| `tree.py` | 技能樹（前置/衝突/跨系列/技能等級解鎖）、`TreeState`、`match_card` 卡片 → 節點。資料 `data/skill_tree.json` 抓自 catshino.org、進版本庫，沒有時按開始會自動下載 |
| `runstate.py` | 這一場的狀態（開場技能、已有系列、選過的節點）；寫 `logs/decisions.jsonl`、`runs.jsonl`、`characters.json` |
| `brain.py` | 依局面選卡（線性特徵 × 權重 + 學到的偏好，可解釋）與 `train()` |
| `sim.py` | 模擬戰鬥：照技能樹出 3 張卡、選了更新狀態；寫 `logs/sim*` |
| `picker.py` + `picker.html` | 模擬選卡網頁伺服器與前端 |
| `stageinfo.py` | 大廳（關卡號碼、屬性加成、配裝名稱、主角頭像）與關卡「?」（妖魔頭像、Boss 特性）；頭像在 `monsters/`、`characters/` |
| `loadouts.py` | 依這關 Boss 換大廳配裝 |
| `navigate.py` | 走到要打的關卡：主畫面分頁 → 大廳「任務」、選關視窗 |
| `skilllevels.py` | 讀 貓莊園 → 忍術 每個技能的 Lv，存 `config.json` 的 `skill_levels` |
| `ocr.py` | 兩種 OCR，見下方 |
| `update.py` | 面板「更新」：比 `VERSION` 和 GitHub Release、備份、換新版、`--resume`；`update_legacy.py` 只接手舊版更新做到一半的 |
| `release.py`、`collect.py` | 作者用：發佈新版；把問題回報 zip 裡別人的 `local/` 收進共用資料 |
| `bugreport.py` | 問題回報：`logs/run.log`、`logs/recent_shots/`、打包 zip、GitHub issue 網址 |
| `icon.*`、`make_icon.py` | 面板和模擬選卡網頁的圖示 |
| `skills/` | 技能**系列**圖示庫（檔名 = 系列名）；`_ult/` 是角色大招清單、`_bar/` 技能欄樣板 |
| `templates/` | 畫面元素樣板（`confirm.png`、`digits/` 已不再使用） |

## 工作規則

- **使用者的遊戲在跑**：實機點擊會影響使用者正在玩的那一場。離線驗證優先用 `--test` 和 `shots/` 的截圖。改跟時間有關的流程（大廳、「?」、進關、換配裝）要自己用實機跑一遍，做法見 [stage.md](docs/dev/stage.md)。
- **只能有一個主迴圈**：兩個會搶截圖、重複點擊、互相蓋掉卡片資料庫，所以主迴圈綁 127.0.0.1:8799 當鎖，第二個直接退出。背景任務停掉後確認 python 子程序真的結束了。
- **`config.json` 會被熱更新**：執行中的腳本看 mtime 重新載入，面板和模擬選卡也寫這個檔。測試會寫入它的功能之前先備份、測完還原；測試模擬選卡會寫 `logs/sim*` 和 config 的 `brain_weights`/`brain_taste`，測完刪掉/還原。
- **存檔一律寫 `local/`**（`localdata.Store`、`new_icon_path`）：`cards/`、`monsters/`、`characters/`、`skills/` 是共用資料，程式只讀，寫進去 git 使用者 `git pull` 會衝突、更新會蓋掉。改卡片用 `CardDB.merge/delete/merge_duplicates`（同步改寫紀錄檔的舊 id），見 [cards.md](docs/dev/cards.md#資料庫維護)。
- **個人資料不進版本庫**：`config.json`（含學到的偏好）、`logs/`（含模擬選卡的回答、`picks.csv`）、`shots/`、`local/`。其餘資料都進版本庫，新環境直接能用。
- **新設定**加在 `panel.py` 的 `SECTIONS`。新行為先用現有選項的組合表達；使用者要求的才加新開關（例：進關方式由「打法」單選一個設定決定，見 [screens.md](docs/dev/screens.md#進關方式打法)）。
- **路徑有中文**：一律用 `imread`/`imwrite` 輔助函式（`np.fromfile` + `imdecode`），`cv2.imread/imwrite` 讀不到。主控台輸出前 `sys.stdout.reconfigure(encoding="utf-8")`。
- **座標**以寬 1440 為基準（`BASE_W`），校正用 `--shot` 抓實機畫面量，見 [screens.md](docs/dev/screens.md#座標)。

## OCR

兩種引擎分工固定（**定案**），細節和實測見 [ocr.md](docs/dev/ocr.md)：

- `read_accurate` = RapidOCR：技能卡標題、Boss 特性、關卡資訊、大廳文字、忍術等級、配裝名稱。
- `read_lines` = Windows 內建 OCR：只讀技能卡的等級和效果文字。資料庫存的效果文字是它讀的，換引擎會被當成新卡。
- RapidOCR 的 CPU 限制（2 執行緒、`_no_spin`、`_rlock`）和 `read_lines` 的鎖都要留著：拿掉會跟遊戲搶 CPU、平行讀卡時產生重複卡。
