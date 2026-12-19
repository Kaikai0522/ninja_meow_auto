# 忍者喵喵 自動選技能

截取 Google Play 遊戲電腦版視窗的畫面，以 OpenCV 辨識手機遊戲「忍者喵喵」戰鬥中的技能卡（3 選 1）、Boss 轉盤、大廳和關卡資訊，再模擬點擊。選卡依據技能樹＋這場狀態＋Boss 特性，加上從使用者在本機網頁「模擬選卡」的回答學到的選法。使用者用繁體中文溝通，Windows 環境。

功能一律做成**通用版本**：換角色、技能、情況都適用。專案有兩個人在改（擁有者 Kaikai0522 和一位協作者，見下方「協作」），各自用自己的遊戲帳號和電腦測試；遊戲畫面會出現什麼情況就問正在跟你對話的人。

遊戲規則和每個畫面的版面／操作：[docs/game_guide.md](docs/game_guide.md)。

## 改哪塊先讀哪份

| 要動的地方 | 先讀 |
|---|---|
| 控制面板 `panel.py`、模擬選卡網頁 `picker.py` / `picker.html`、啟動（`start.bat`、`launch.py`、套件）、問題回報、更新 | [docs/dev/ui.md](docs/dev/ui.md) |
| 畫面分類、選卡畫面時機、轉盤、角色大招、結算星數、打法/進關方式、切關、任務失敗、陰陽之鏡、座標 | [docs/dev/screens.md](docs/dev/screens.md) |
| 卡片資料庫、同卡判斷、系列圖示、卡片 → 技能樹節點、本機/共用資料兩層 | [docs/dev/cards.md](docs/dev/cards.md) |
| 選卡打分 `brain.py`、學習、這場狀態 `runstate.py`、技能樹規則、模擬出卡 `sim.py` | [docs/dev/brain.md](docs/dev/brain.md) |
| 大廳、關卡「?」、Boss 特性、換配裝、角色頭像、忍術等級 | [docs/dev/stage.md](docs/dev/stage.md) |
| 使用者看得到的文字（面板、網頁、通知） | [docs/dev/wording.md](docs/dev/wording.md) |
| Google Play 視窗的截圖和點擊 | [docs/dev/device.md](docs/dev/device.md) |
| 看廣告領獎勵（面板「看廣告」頁：交易所、飯糰、抽獎單抽、忍術研究） | [docs/dev/ads.md](docs/dev/ads.md) |
| OCR 引擎、讀字速度、字形修正 | [docs/dev/ocr.md](docs/dev/ocr.md) |

文件裡標 **定案** 的是擁有者明確要求、或試過別的做法失敗後定下的，改之前先問。跟協作者對話時要改定案，先告訴他這是定案，問過擁有者同意才 push，commit 訊息寫出改了哪條、為什麼。

## 入口

- `start.bat` → `launch.py`（準備專案根目錄的 `.venv`）→ `panel.py`（控制面板）。面板在背景跑主迴圈和模擬選卡，不開主控台視窗。
- 指令都在 `ninja_auto/` 裡執行，模組用相對 import：
  - `python auto_skill.py`：主迴圈。`--test 圖.png` 離線辨識、`--shot` 截圖到 `shots/`、`--stats` 統計、`--advance` 強制自動通關、`--ads` 看廣告、`--levels` 讀忍術等級、`--loadouts` 讀配裝名稱。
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
| `runstate.py` | 這一場的狀態（開場技能、已有系列、選過的節點）；寫 `logs/decisions.jsonl`、`runs.jsonl`（含訓練資料）、`characters.json`、`logs/runshots/` |
| `battleinfo.py` | 戰鬥中的波數／經過時間、結束畫面的忍術傷害量和打到第幾波（訓練資料，見 [brain.md](docs/dev/brain.md#每場紀錄訓練資料)） |
| `brain.py` | 依局面選卡（線性特徵 × 權重 + 學到的偏好，可解釋）與 `train()` |
| `sim.py` | 模擬戰鬥：照技能樹出 3 張卡、選了更新狀態；寫 `logs/sim*` |
| `picker.py` + `picker.html` | 模擬選卡網頁伺服器與前端 |
| `stageinfo.py` | 大廳（關卡號碼、屬性加成、配裝名稱、主角頭像）與關卡「?」（妖魔頭像、Boss 特性）；頭像在 `monsters/`、`characters/` |
| `loadouts.py` | 依這關 Boss 換大廳配裝 |
| `navigate.py` | 走到要打的關卡：主畫面分頁 → 大廳「任務」、選關視窗 |
| `mirror.py` | 陰陽之鏡：試煉 → 屬性選擇（開放的屬性）→ 屬性頁（挑隊伍、入場）、4 選 2 畫面、要打的屬性和連輸次數 |
| `ads.py` | 看廣告：交易所、飯糰、抽獎單抽、忍術研究，找 AD 按鈕、關廣告、領獎勵 |
| `webguard.py` | 看廣告時馬上關掉廣告自己開的瀏覽器分頁（看 Google Play 遊戲的 Service.log，只用標準函式庫） |
| `linkguard.py` | 從源頭擋掉廣告開的 Play 商店網頁：在 HKCU 接手預設瀏覽器的開網址指令；面板「看廣告」頁「攔截廣告網頁」的「啟用」／「解除」，或 `--install`／`--uninstall`（在 Claude 桌面版裡跑無效） |
| `adstate.py` | 看廣告的今日進度 `logs/ads_today.json`（面板「看廣告」頁讀，只用標準函式庫） |
| `skilllevels.py` | 讀 貓莊園 → 忍術 每個技能的 Lv，存 `config.json` 的 `skill_levels` |
| `ocr.py` | 兩種 OCR，見下方 |
| `mainlock.py` | 只允許一個主迴圈的鎖（具名 mutex）；`update.py` 用它查主迴圈是否在跑 |
| `update.py` | 面板「更新」：比 `VERSION` 和 GitHub Release、備份、換新版、`--resume`；`update_legacy.py` 只接手舊版更新做到一半的 |
| `release.py`、`collect.py` | 作者用：發佈新版；把問題回報 zip 裡別人的 `local/` 收進共用資料 |
| `bugreport.py` | 問題回報：`logs/run.log`、`logs/recent_shots/`、打包 zip、GitHub issue 網址 |
| `icon.*`、`make_icon.py` | 面板和模擬選卡網頁的圖示 |
| `skills/` | 技能**系列**圖示庫（檔名 = 系列名）；`_ult/` 是角色大招清單、`_bar/` 技能欄樣板（`_bar/<角色頭像編號>/` 是角色專屬的造型圖示） |
| `templates/` | 畫面元素樣板（`confirm.png`、`digits/` 已不再使用） |

## 協作

兩個人都用 Claude Code 改這個專案，規則都寫在版本庫裡（AGENTS.md、`docs/`），不要只存在自己電腦的 Claude 記憶：別人的 Claude 讀不到。使用者糾正過、以後要照做的事，寫進這份或對應的 `docs/dev/*.md`。

- **改程式碼前先確認是最新版**：動手改之前先 `git fetch`，看本機 `main` 有沒有落後 `origin/main`。有落後就先 `git pull --rebase` 再改；有還沒 commit 的改動，先問使用者怎麼處理。
- **commit 時才跑 code-review**：改完程式碼不要自己先跑 `/code-review`，等使用者說要 commit 或要 code-review 時才跑。改了程式碼（`.py`、`.html`、`.bat`）要 commit 時，先對這次的改動跑 `/code-review`，回報的問題修掉，或在 commit 訊息寫清楚為什麼不修，然後才 commit、push。可以直接 push `main`，不用開 PR。push 前先 `git fetch` 並 rebase 到最新的 `origin/main`。只改文件不用跑。
- **發佈新版**：兩個人都可以，在 `main` 上跑 `release.py`（`main` 沒有分支保護，就是為了讓它能直接 push）。它會先檢查跟 `origin/main` 同步、版本號撞到會自動加 `.2`。發佈前確認 `main` 上沒有對方還在實機測的改動。`VERSION` 只由 `release.py` 改，平常的 commit 不要動。
- **只有擁有者做的事**：把回報裡的卡收進共用資料（`collect.py`）。
- **共用資料**（`cards/`、`monsters/`、`characters/`、`skills/`、`aliases.json`）一律由擁有者用 `collect.py` 收：兩人同時改 `index.json` 一定衝突。協作者那邊認出新卡就留在他的 `local/`，要收進共用資料就用面板的問題回報打包給擁有者。
- **文件衝突**：`docs/dev/*.md` 很多是一段一行，兩人改同一段就衝突。只改跟這次改動有關的那段，別順手重寫整段。
- **兩台電腦不一樣**：顯示卡、解析度、Windows 縮放、MPO 設定都可能不同（見 [device.md](docs/dev/device.md)）。座標、辨識門檻在自己電腦上調好後，commit 訊息寫出是在哪台、什麼解析度驗證的，別把另一台調好的值改掉。

## 工作規則

- **回覆一律用繁體中文**：包含工作中途的進度短句、工具呼叫前的說明、最後的總結。程式碼識別字和檔名保持原樣。
- **使用者的遊戲在跑**：實機點擊會影響使用者正在玩的那一場。離線驗證優先用 `--test` 和 `shots/` 的截圖。改跟時間有關的流程（大廳、「?」、進關、換配裝）要自己用實機跑一遍、確認最後停在對的畫面和資料才算完成，不要讓使用者一步步回報 bug（假裝置重播測不出版面差異和時間問題）。做法見 [stage.md](docs/dev/stage.md)：先 `--shot` 看目前畫面、備份 `local/` 和 `config.json`，使用者停在大廳、不在戰鬥中才點；除非使用者要求，別按「進入關門」（耗體力、會開戰鬥）。
- **只能有一個主迴圈**：兩個會搶截圖、重複點擊、互相蓋掉卡片資料庫，所以主迴圈拿 Windows 具名 mutex 當鎖（`mainlock.py`），第二個直接退出。不要改回綁網路埠：別的軟體占用或 Hyper-V 保留那個埠時會誤判成已在執行（2026-12-15 回報）。背景任務停掉後確認 python 子程序真的結束了。
- **`config.json` 會被熱更新**：執行中的腳本看 mtime 重新載入，面板和模擬選卡也寫這個檔。測試會寫入它的功能之前先備份、測完還原；測試模擬選卡會寫 `logs/sim*` 和 config 的 `brain_weights`/`brain_taste`，測完刪掉/還原。
- **存檔一律寫 `local/`**（`localdata.Store`、`new_icon_path`）：`cards/`、`monsters/`、`characters/`、`skills/` 是共用資料，程式只讀，寫進去 git 使用者 `git pull` 會衝突、更新會蓋掉。改卡片用 `CardDB.merge/delete/merge_duplicates`（同步改寫紀錄檔的舊 id），見 [cards.md](docs/dev/cards.md#資料庫維護)。
- **個人資料不進版本庫**：`config.json`（含學到的偏好）、`logs/`（含模擬選卡的回答、`picks.csv`）、`shots/`、`local/`。其餘資料都進版本庫，新環境直接能用。
- **新設定**加在 `panel.py` 的 `SECTIONS`。新行為先用現有選項的組合表達：要加面板選項前，先列出現有選項的各種組合會怎麼運作，能涵蓋就不加；真的要加先問使用者（例：進關方式由「模式」單選一個設定決定，見 [screens.md](docs/dev/screens.md#進關方式打法)）。
- **介面文字先給選項**：新增或修改使用者看得到的文字，照 [docs/dev/wording.md](docs/dev/wording.md) 的規則和用語表寫 2～3 個說法讓使用者選（`/ui-text-write`），不要直接寫進程式；整份重寫用 `/ui-text-rewrite`。
- **面板別貼整段說明**：用短標題、欄位標題、開關、單選讓人一眼看懂；說明超過一句就放 ⓘ 滑鼠停留提示（`panel.Tip`）。需要使用者注意的事改成程式發現問題時才通知，不放常駐說明。見 [ui.md](docs/dev/ui.md)。
- **路徑有中文**：一律用 `imread`/`imwrite` 輔助函式（`np.fromfile` + `imdecode`），`cv2.imread/imwrite` 讀不到。主控台輸出前 `sys.stdout.reconfigure(encoding="utf-8")`。
- **座標**以寬 1440 為基準（`BASE_W`），校正用 `--shot` 抓實機畫面量，見 [screens.md](docs/dev/screens.md#座標)。

## OCR

兩種引擎分工固定（**定案**），細節和實測見 [ocr.md](docs/dev/ocr.md)：

- `read_accurate` = RapidOCR：技能卡標題、Boss 特性、關卡資訊、大廳文字、忍術等級、配裝名稱。
- `read_lines` = Windows 內建 OCR：只讀技能卡的等級和效果文字。資料庫存的效果文字是它讀的，換引擎會被當成新卡。
- RapidOCR 的 CPU 限制（2 執行緒、`_no_spin`、`_rlock`）和 `read_lines` 的鎖都要留著：拿掉會跟遊戲搶 CPU、平行讀卡時產生重複卡。
