# 忍者喵喵 自動選技能

截取 Google Play 遊戲電腦版視窗的畫面，以 OpenCV 辨識手機遊戲「忍者喵喵」戰鬥中的技能卡（3 選 1）、Boss 轉盤、大廳和關卡資訊，再模擬點擊。選卡依據技能樹＋這場狀態＋Boss 特性，加上從使用者在本機網頁「模擬選卡」的回答學到的選法。Windows 環境。

- **回覆一律用繁體中文**：包含工作中途的進度短句、工具呼叫前的說明、最後的總結。程式碼識別字和檔名保持原樣。
- **功能一律做成通用版本**：使用第一性原理，從根本解決問題。
- **多人在用，包括不懂電腦的人**：使用者不只開發的兩個人。功能要在面板上按按鈕就能完成，不能要求使用者開終端機、改設定檔或看紀錄檔；出問題時，畫面上直接寫出要按什麼。每個人的電腦、解析度、角色和關卡進度都不同，不要只照開發者的情況做。
- **兩個人在開發**：擁有者 Kaikai0522 和一位協作者，各自用自己的遊戲帳號和電腦測試。遊戲畫面會出現什麼情況，就問正在跟你對話的人。

## 改哪塊先讀哪份

程式都在 `ninja_auto/`，每個 `.py` 開頭有自己的說明。遊戲規則和每個畫面的版面／操作見 [docs/game_guide.md](docs/game_guide.md)。

| 要動的地方 | 檔案 | 先讀 |
|---|---|---|
| 控制面板、啟動和套件、圖示 | `panel.py`、`start.bat`、`launch.py`、`make_icon.py` | [ui.md](docs/dev/ui.md) |
| 模擬選卡網頁 | `picker.py`、`picker.html` | [ui.md](docs/dev/ui.md) |
| 問題回報、更新、發佈 | `bugreport.py`、`update.py`（`update_legacy.py` 只接手舊版更新做到一半的）、`release.py` | [ui.md](docs/dev/ui.md) |
| 主迴圈：畫面分類、選卡畫面時機、轉盤、角色大招、結算星數、任務失敗、座標 | `auto_skill.py`、`templates/` | [screens.md](docs/dev/screens.md) |
| 打法／進關方式、切關、陰陽之鏡、任務與陰陽之鏡循環 | `navigate.py`、`mirror.py`、`cycle.py` | [screens.md](docs/dev/screens.md) |
| 卡片資料庫、同卡判斷、系列圖示、卡片 → 技能樹節點、本機／共用資料兩層 | `cards.py`、`localdata.py`、`collect.py`、`tree.py` 的 `match_card`、`skills/` | [cards.md](docs/dev/cards.md) |
| 選卡打分、學習、這場狀態、每場紀錄（訓練資料）、技能樹規則、模擬出卡 | `brain.py`、`runstate.py`、`battleinfo.py`、`speedwatch.py`（遊戲變慢）、`tree.py`、`sim.py`、`learncheck.py`（檢查學習） | [brain.md](docs/dev/brain.md) |
| 大廳、關卡「?」、Boss 特性、換配裝、角色頭像、忍術等級 | `stageinfo.py`、`loadouts.py`、`skilllevels.py` | [stage.md](docs/dev/stage.md) |
| 看廣告領獎勵、關掉廣告、攔截廣告網頁 | `ads.py`（走到哪裡看）、`adwatch.py`（看完一支）、`adbtn.py`、`adlog.py`、`adlearn.py`、`adstate.py`、`linkguard.py` | [ads.md](docs/dev/ads.md) |
| Google Play 視窗的截圖、點擊、自動放大，截圖縮放 | `auto_skill.py` 的 `Window`、`scaling.py` | [device.md](docs/dev/device.md) |
| OCR 引擎、讀字速度、字形修正 | `ocr.py` | [ocr.md](docs/dev/ocr.md) |
| 使用者看得到的文字（面板、網頁、通知） | | [wording.md](docs/dev/wording.md) |

文件裡標 **定案** 的是擁有者明確要求、或試過別的做法失敗後定下的，改之前先問。跟協作者對話時要改定案，先告訴他這是定案，問過擁有者同意才 push，commit 訊息寫出改了哪條、為什麼。

## 執行

`start.bat` → `launch.py`（準備專案根目錄的 `.venv`）→ `panel.py`，面板在背景跑主迴圈和模擬選卡。

指令都在 `ninja_auto/` 裡執行（模組直接 `import` 同資料夾的檔案）。`auto_skill.py`、`tree.py`、`update.py`、`release.py` 的參數看 `--help`；其他檔案不認得 `--help`，會照常執行（例如 `python ads.py --help` 會直接操作遊戲看廣告），參數看檔案開頭的說明：

- `python auto_skill.py`：主迴圈。`--test 圖.png` 離線辨識，`--shot` 截圖到 `shots/`。
- `python picker.py --no-browser --port 8766`：測試模擬選卡網頁（平常用 8765）。
- `python sim.py`：檢查模擬出卡分布。
- `python learncheck.py`：檢查選卡學得準不準、換選法後多快跟上（不到 1 分鐘，只讀紀錄）。
- `python tree.py --check`、`--selftest`：看卡片對應、自我測試。

## 測試

- **使用者的遊戲在跑**：實機點擊會影響使用者正在玩的那一場，離線驗證優先用 `--test` 和 `shots/` 的截圖。
- **跟時間有關的流程要用實機跑一遍**（大廳、「?」、進關、換配裝）：假裝置重播測不出版面差異和時間問題。自己確認最後停在對的畫面和資料才算完成，不要讓使用者一步步回報 bug。
  1. 先 `--shot` 看目前畫面，使用者停在大廳、不在戰鬥中才點。
  2. 備份 `local/` 和 `config.json`。
  3. 照 [stage.md](docs/dev/stage.md) 的做法跑。除非使用者要求，別按「進入關門」（耗體力、會開戰鬥）。
- **只能有一個主迴圈**：兩個會搶截圖、重複點擊、互相蓋掉卡片資料庫，所以第二個會直接退出。背景任務停掉後確認 python 子程序真的結束了。鎖用具名 mutex，不要改回綁網路埠（原因見 `mainlock.py`）。
- **`config.json` 會被熱更新**：執行中的主迴圈看 mtime 重新載入，面板和模擬選卡也寫這個檔。測試會寫入它的功能，先備份、測完還原。
- **測試模擬選卡**會寫 `logs/sim*`，執行中的主迴圈會馬上照著選，測完還原。

## 寫程式

- **存檔一律寫 `local/`**（`localdata.Store`、`new_icon_path`）：`cards/`、`monsters/`、`characters/`、`skills/` 是共用資料，程式只讀；寫進去的話 `git pull` 會衝突、更新會蓋掉。改卡片用 `CardDB.merge/delete/merge_duplicates`，紀錄檔的舊 id 才會跟著改，見 [cards.md](docs/dev/cards.md#資料庫維護)。
- **個人資料不進版本庫**：`config.json`（含學到的偏好）、`logs/`（含模擬選卡的回答、`picks.csv`）、`shots/`、`local/`。其餘資料都進版本庫，新環境直接能用。
- **路徑有中文**：讀寫圖片一律用 `auto_skill.py` 的 `imread`／`imwrite`，`cv2.imread/imwrite` 讀不到。主控台輸出前 `sys.stdout.reconfigure(encoding="utf-8")`。
- **座標**以寬 1440 為基準（`BASE_W`），校正用 `--shot` 抓實機畫面量，見 [screens.md](docs/dev/screens.md#座標)。
- **OCR 分工固定**（**定案**）：一般文字都用 `read_accurate`（RapidOCR）；`read_lines`（Windows 內建）只讀技能卡的等級和效果文字，資料庫存的是它讀的，換引擎會被當成新卡。RapidOCR 的 CPU 限制（2 執行緒、`_no_spin`、`_rlock`）和 `read_lines` 的鎖都要留著：拿掉會跟遊戲搶 CPU、平行讀卡時產生重複卡。見 [ocr.md](docs/dev/ocr.md)。

## 介面

- **新設定**加在 `panel.py` 的 `SECTIONS`。新行為先用現有選項的組合表達：要加面板選項前，先列出現有選項的各種組合會怎麼運作，能涵蓋就不加；真的要加先問使用者（例：進關方式由「模式」單選一個設定決定，見 [screens.md](docs/dev/screens.md#進關方式打法)）。
- **介面文字先給選項**：新增或修改使用者看得到的文字，照 [wording.md](docs/dev/wording.md) 寫 2～3 個說法讓使用者選，選好才寫進程式（`/ui-text-write`）；整份重寫用 `/ui-text-rewrite`。
- **面板讓人一眼看懂**：用短標題、欄位標題、開關、單選，說明超過一句就放 ⓘ 滑鼠停留提示（`panel.Tip`）。需要使用者注意的事，由程式發現問題時才通知，不放常駐說明。

## 協作

兩個人都用 Claude Code 改這個專案。使用者糾正過、以後要照做的事，寫進這份或對應的 `docs/dev/*.md`，不要只存在自己電腦的 Claude 記憶：別人的 Claude 讀不到。

- **動手改程式碼前**：先 `git fetch`，本機 `main` 落後 `origin/main` 就先 `git pull --rebase` 再改；有還沒 commit 的改動，先問使用者怎麼處理。
- **commit 前**：等使用者說要 commit 或要 code-review 時才跑 `/code-review`，改完程式碼不要自己先跑。這次改了程式碼（`.py`、`.html`、`.bat`）就要先跑過才 commit：回報的問題修掉，或在 commit 訊息寫清楚為什麼不修。只改文件不用跑。
- **push**：先 `git fetch` 並 rebase 到最新的 `origin/main`，直接 push `main`，不用開 PR。
- **發佈新版**：兩個人都可以，在 `main` 上跑 `release.py`（`main` 沒有分支保護，就是為了讓它能直接 push）。發佈前確認 `main` 上沒有對方還在實機測的改動。`VERSION` 只由 `release.py` 改。
- **共用資料只由擁有者收**（`cards/`、`monsters/`、`characters/`、`skills/`、`aliases.json`、廣告關閉鈕 `templates/ad_close/`，用 `collect.py`）：兩人同時改 `index.json` 一定衝突。協作者那邊認出新卡就留在他的 `local/`，要收進共用資料就用面板的問題回報按「只打包」，把 zip 傳給擁有者（上傳 GitHub 用的 zip 不含卡片圖片）。
- **文件衝突**：`docs/dev/*.md` 很多是一段一行，兩人改同一段就衝突。只改跟這次改動有關的那段，別順手重寫整段。
- **兩台電腦不一樣**：顯示卡、解析度、Windows 縮放、MPO 設定都可能不同（見 [device.md](docs/dev/device.md)）。座標、辨識門檻在自己電腦上調好後，commit 訊息寫出是在哪台、什麼解析度驗證的，別把另一台調好的值改掉。
