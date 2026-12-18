# 控制面板與模擬選卡網頁

標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

## 控制面板（`panel.py`）

### 啟動與背景程序

- **定案**：`start.bat` 是唯一的啟動檔 → `launch.py` 準備 `.venv` 後用它的 `pythonw` 開 `panel.py`；沒有 `config.json` 時從 `config.example.json` 複製。第一次安裝套件時會開視窗顯示進度、失敗時停住讓使用者看錯誤，平常只閃一下。舊的 `控制面板.bat`、`自動通關.bat`、`選擇技能順序.bat` 都已刪掉。
- `.venv` 在專案根目錄：`start.bat` 找到 Python 後交給 `launch.py`（只用標準函式庫），第一次執行（或 `requirements.txt` 跟 `.venv\requirements.txt` 不一樣時）建立/補裝。面板用 `sys.executable` 開子程式，所以子程式也跑在 `.venv`。
- **`start.bat` 只寫 ASCII**：cmd 會把含中文的行切壞（`chcp 65001` 也一樣），中文訊息放 `launch.py` 或用 `type` 印 `no_python.txt`。
- 套件：`rapidocr`、`onnxruntime` 固定在實測過的版本。OpenCV 只裝 `opencv-python-headless`（RapidOCR 依賴它）：`opencv-contrib-python` 跟它裝在同一個 `cv2` 資料夾會互相蓋掉。`launch.py` 的 `OBSOLETE` 補裝時先移除舊套件（contrib、Paddle 三個），裝完 `ocr.warmup()` 先下載辨識模型。
- **定案**：不開主控台視窗。「開始」在背景跑 `auto_skill.py`：`python.exe` + `CREATE_NO_WINDOW`、stdout 用管道、`PYTHONIOENCODING=utf-8`；「停止」= `terminate`；關面板會一起停掉。「模擬選卡」一樣用無視窗開 `picker.py`。
- 主迴圈輸出顯示在右邊：狀態列；計數（進入次數／通關次數／3星次數／失敗次數，從按「開始」算起；數 `runstate` 每場印的 `[run ] 這場結束：結算 N 星／任務成功／任務失敗`，進入次數在這時跟通關或失敗一起加，所以進入 = 通關 + 失敗（「沒看到結果」、還在打的那場都不算；2026-12-16 改，原本數 `[run ] 新的一場`），每種打法、陰陽之鏡、手動打都一樣。陰陽之鏡的任務成功只算通關。2026-12-15 使用者要求取代選技能／轉盤／角色大招次數；別改回數 `[auto]` 的句子，各打法印的不一樣，重複進入同一關的 3 星就是這樣漏算的）；日誌（依 `[tag]` 上色、重複行計次）。
- **定案**：`[pick]` 縮成三張的卡名和分數，例如「太陽光增幅 +2.77 / 天照 +0.30 / 獲得苦無 -1.26 → 太陽光增幅（理由）」。
- 狀態要有文字，不能只靠顏色；程式非正常結束顯示「意外停止」。

### 設定

- 開關改了馬上寫進 `config.json`：只改那個欄位、重讀再寫、tmp + `os.replace`。執行中的主迴圈會熱更新。
- 新的自動化設定加在 `SECTIONS`。子選項在那列的 extra 寫 `{"parent": key, "when": 值}`：上層單選選到那個值才顯示（例：「模式」選「重複進入同一關」才出現分頁、第幾關、打幾場）。
- **定案**：設定越簡潔越好，每列說明最多一句；「自動操作」那區不放說明，所以開關名稱要寫出它做的所有事（`read_stage_info` 叫「進關前看「?」＋依Boss換配裝」）。
- 「模式」第一列是不加標題的任務／陰陽之鏡單選（`play_target`），`play_mode`（進關）是它「任務」那頁的子選項，子選項裡可以再有子選項（`_section` 用 `_inside` 找出所有層的上層、套目前的值）。陰陽之鏡那頁見 [screens.md](screens.md#陰陽之鏡打法-play_target--mirror)。`order` 列（有順序的清單）可以在 extra 給 `opts`／`btn`／`empty`／`ask`，沒給就是技能樹的技能（大招看哪個技能變灰）。
- 「模式」的「進關」是單選（`play_mode`），子選項用 `{"parent": 欄位, "when": 值}`。**定案**（2026-12-09 使用者：按鈕醜、點了整體布局會變）子選項不用 pack/藏起來：上層底下一塊固定區（`_sub_stack`），每個值一頁疊在同一格，換選項只 `tkraise`（`_show_subs`），區塊高度 = 最高那頁，下面的卡片不會移動；沒有子選項的值在上層 extra 的 `"notes"` 放一行短說明。選項多的用 `"wrap": 每行幾格` 排兩行。不再在開始按鈕下面放說明：找不到關卡時主迴圈會通知（見 [screens.md](screens.md#進關方式打法)）。`auto_ult` 顯示成「自動施放角色大招」。

### 外觀

- **定案**：Material 3 深色 + 左側導覽列（使用者從 Bento、Material 3、黏土、霓虹四種挑的；原本的純黑高對比版使用者不喜歡）。
- 導覽列：開始／停止（膠囊大按鈕）、「狀態／設定／看廣告／選技能／出戰組合／Boss／進階設定」七頁；最下面分隔線＋「工具」：模擬選卡、回報問題、檢查更新三顆一樣大、有外框的按鈕（2026-12-10 使用者：回報問題放在紀錄框角落找不到、按鈕不清晰）。
- **按鈕要看得出是按鈕**：`chip`／`tool`／`ghost` 都有外框（`OUTLINED`，先畫框色 `line` 再內縮 1 像素畫底）、文字用 `text` 色；不再用沒有底色的 `link` 按鈕。
- **字的大小用快捷鍵調**：**定案**（2026-12-10）先做過「視窗拉大字就跟著放大」，但每次要重排 6 頁 0.5~1.6 秒、畫面一塊塊變大，使用者說像壞掉，改成跟瀏覽器一樣：Ctrl＋滾輪、Ctrl＋加號/減號一級一級調（`ZOOMS` 80%~160%），Ctrl＋0 回 100%；右上角馬上顯示「字的大小 120%」，連續按只重排一次（`_zoom_step` → `_apply_zoom`），放不下就把視窗加大（不超過螢幕），存 `config.json` 的 `ui_zoom`，開面板時建元件前先套用。導覽列「工具」下面有一行「Ctrl＋滾輪 調字的大小」。實作：所有字型都是 `F(基準大小, 粗細)` 拿的具名字型，`set_zoom` 改每個字型大小；`Btn`、開關這種自己量大小的登記在 `REDRAW` 重量，配裝列表欄寬重算。邊距不放大。新元件別寫 `font=(UI, 9)`，要用 `F(9)`。`self.state` 是狀態文字的 Label，視窗狀態要用 `wm_state()`。
- 圓角卡片、開關、單選、膠囊形 − 數值 + 都是 Canvas 自畫。單選是分段按鈕（`_chips`）：一條 `muted` 底色軌道撐滿卡片寬，每格等寬（grid `uniform`），選到的那格 `seg_on` 底色，沒選到的只有文字；`Btn` 被拉寬時照實際大小畫。`rrect` 用四個圓＋兩個矩形畫（平滑多邊形畫出來是方的）；邊距用 `d()` 跟著顯示縮放放大。
- 有開 Windows 顯示縮放，所以要 `SetProcessDpiAwareness`；說明文字的 `wraplength` 用英吋。tkinter 只在半形空格斷行，說明文字少放空格，要放就用不換行空格 ` `。
- 彈出的小視窗用 `_center` 放在面板中間（預設會跑到螢幕左上角）。
- **圖示**（2026-12-10 使用者從 4 個自畫的候選和網路素材裡選了「選卡貓爪」）：`icon.ico`（16~256 多尺寸）、`icon.png`（256，模擬選卡的 `/favicon.png`）。面板 `iconbitmap(default=...)` 讓之後開的小視窗也套用；`SetCurrentProcessExplicitAppUserModelID` 讓工作列用自己的圖示，不然算成 pythonw 的 Python 圖示。**工作列會糊**（2026-12-10 使用者反映）：`iconbitmap` 只設在視窗類別上，工作列拿小的放大；所以 `win_icon` 再用 `WM_SETICON` 給剛好的大小（`bind_icon`：面板和 `_center` 的小視窗都綁，關視窗時 `DestroyIcon`）（`SM_CXICON`／`SM_CXSMICON`，225% 時 72／36），而且要在 `<Map>` 之後設：視窗第一次顯示時 Tk 換了外框視窗（`wm_frame` 變了），之前設的會跟著丟掉。ico 裡要有各種縮放剛好的大小（16~256，含 36、54、72），沒有的話 Windows 拿相近的放大也會糊。圖用 `python make_icon.py`（Pillow）畫，改設計就改它再重產生。
- **舊設定**：開面板時把 `OBSOLETE_KEYS`（`auto_advance`、`advance_any_clear`、雷電版的 `adb`/`serial`/`device`、`ult_slot` 等）從 `config.json` 刪掉，要先換算成 `play_mode` 才刪；`save_keys(values, drop=...)`。

### 各頁

- **狀態**：最上面「開始前檢查」卡片（`_check_list` / `_refresh_checks`），只列還沒做好的，全做好就整張不顯示。每項一個按鈕：遊戲「設置」要選「不套用造型專屬特效」、勾「自動進入最高關卡」（程式讀不到遊戲設定，使用者按「已設定好」存 `game_settings_ok`，之後不再顯示）；配裝都沒填技能 →「出戰組合」頁；有填技能但沒標角色自帶（`loadout_own` 沒那組）→「出戰組合」頁；有填技能的組，最近 `MISS_RUNS`（3）場技能欄都認出同一個沒填的開場技能 →「補上」（2026-12-11 使用者要求：程式不自動改配裝，提醒加一鍵補，補的算飾品給的。`_loadout_missing` 讀 `runs.jsonl`，配裝名稱對到唯一一組才算；`start_from` 是 history 的和 partial 的場次不算，舊紀錄沒有 `start_from` 當作技能欄看到的；技能欄認出的比填的少不提醒，多半是沒認出來）；忍術等級沒讀或缺技能 →「選技能」頁；還沒套用學到的選法（沒有 `brain_taste`/`brain_weights`）→ 開模擬選卡。切到這頁和每 3 秒重算一次，內容沒變不重畫。說明文字的半形空格換成不換行空格，不然會在「566 題（32」中間斷行。
- **看廣告**（2026-12-18 擁有者從三個版本選的）：頁名右邊一顆「▶ 開始看廣告」（`auto_skill.py --ads`，執行中變「■ 停止」，跟「開始」共用同一個子程式），下面兩欄卡片（交易所、飯糰、抽獎單抽、忍術研究、作坊、每日運勢；後兩張 2026-12-19 協作者加的）：標題＋開關（`ads_<地點>`）、一行獎勵、今日進度（`_refresh_ads` 每 3 秒讀 `logs/ads_today.json`）。頁首是 `page_head[頁名]`，別頁要放按鈕也放這裡。流程見 [ads.md](ads.md)。
- **選技能**：**定案** 要使用者按的工具（讀忍術等級、模擬選卡）各做成一張卡片：標題、現在狀態（大字，例如「已讀 19／19 個技能」「已記錄你選卡 N 次」）、一句用途、編號步驟、按鈕、這次的結果（做成導覽列按鈕＋長說明時使用者看不懂）。右邊是「手動修正忍術等級」：每個技能一個輸入框，清空 = 當作沒讀過。
- **配裝**：**定案**（2026-12-09 使用者：整段說明丟上去沒人看，「優先」「自動換」看不懂、不知道怎麼關）畫面只留短標題，細節放滑鼠停留提示（`Tip`，標題後面加 ⓘ）。最上面一張卡是「進關前讀取怪物資訊並換出戰組合」開關（兩頁同名，2026-12-11 使用者定）（跟「設定」頁同一個 `read_stage_info`，`sw_sync` 讓兩邊同步）＋一句用途。下面清單一組一行，欄位標題「名稱｜帶的技能｜先用｜可換成這組」跟每列共用欄寬（`_slot_grid`）：第N組｜頭像｜名稱（可直接改，Enter 存；清空＝用遊戲讀到的）｜技能 `loadout_skills`（最多 5 個；「選技能」視窗裡角色小方塊點一下依序切換 飾品 → 角色主 → 角色副，存 `loadout_own`、`loadout_sub`）｜先用：1、2…或「–」，點一下排到最後、再點取消、後面的往前補（`loadout_order`）｜可換成這組：開關（`loadout_auto`）｜選技能。頭像是 `loadouts.char_of`（打過的場次的大廳主角）。「讀取出戰組合名稱」在清單標題列下面一行的右邊，按鈕左邊同一行寫用途和要先停在「任務」頁面（2026-12-10 使用者說只放滑鼠提示看不出要在哪讀；2026-12-11 使用者說警告放在表格上方看不出是在說按鈕還是表格）。這頁的列表切到這頁才畫，`loadouts` 也這時才載入（會連帶載入 numpy，放啟動時慢 0.2 秒）。這些設定怎麼用見 [stage.md](stage.md#依-boss-換配裝) 和 [brain.md](brain.md#角色自帶技能與飾品)。
- **Boss**：讓使用者自己檢查讀到的 Boss 特性。每隻讀過／見過的 Boss 一張卡片：頭像、名稱、免疫／吸收（紅）、弱點（綠）、耐性（黃）、其他（投射體遮斷、會飛）。
  - 「看遊戲裡的原文」展開 `traits_raw`。
  - 「讀錯了，重新讀取」把 `traits` 設成 null，下次打開「?」時主迴圈會重讀。`stageinfo.Gallery` 每次讀寫前看檔案 mtime，所以執行中也有效。
  - 「手動修改」：屬性／狀態／吸收技能用多選小方塊，弱點耐性打「風100 月光線50」；存成 `traits_manual`，程式重新讀到時清掉這個標記。

### 問題回報（`bugreport.py`）

2026-12-08 跟使用者逐項定下的設計，改之前先問。

- **一直在寫的紀錄**（都在 `logs/`，不進版本庫）：
  - `run.log`：面板寫，內容是主迴圈、模擬選卡（前綴 `[模擬選卡]`）、選技能頁工具的原始輸出（`[pick]` 不縮短），加上面板自己的 `[sys ]` 訊息和例外。每行前面加時間，只留最近 3000 行（多 10% 才砍一次）。
  - `recent_shots/`：主迴圈每張截圖都呼叫 `ShotSaver.add(畫面, 種類)`，同一種畫面每秒最多存 1 張，種類一變就存。縮成寬 540 的 JPEG（約 50 KB），檔名帶原尺寸，只留最近 180 張（約 3 分鐘）。縮圖和存檔在背景執行緒做，佇列滿了就丟掉，不擋主迴圈（實測一張 1.5 ms；SSD 一年約寫 0.35 TB，可以忽略）。讀忍術等級（`ShotSaver.save`，馬上存）和讀配裝名稱（`RecordingDevice` 包住裝置，每 0.5 秒一張）跑完程式就結束、背景執行緒來不及存，所以直接存。
- **路徑去掉使用者名稱**：寫進 run.log、打包 config.json 時，`scrub` 會把 `C:\Users\某某` 換成 `~`。
- **觸發**：導覽列下方「工具」的「回報問題」（每頁都看得到）；另外，程式出錯時會自動跳出同一個視窗，標題是「○○出錯了，要回報嗎？」。出錯指的是子程式輸出裡有 `Traceback`、主迴圈非正常結束（不是按停止），或面板自己出例外（`report_callback_exception`、`threading.excepthook`）。同一個來源只問一次，主迴圈每次按開始時重設。卡在同一個畫面很久不算出錯。
- **視窗**：一個描述框（可以不寫）、公開提醒，以及「打包並開啟 GitHub」和「只打包」兩個按鈕。兩個按鈕都會在檔案總管裡選取打包好的 zip。前者還會開 GitHub 的新 issue 頁面，標題（描述第一行，沒寫就用「問題回報 日期」）、內文（描述、環境、拖 zip 的提示）和 `bug` 標籤都先填好。網址超過 7500 字就把描述截短。
- **打包在背景執行緒**：環境資訊要跑 PowerShell 查顯示卡（約 3 秒、最多 20 秒），在 Tk 主執行緒做面板會卡住；打包中再按按鈕不會重複打包。
- **zip**：`logs/reports/回報_時間.zip`，只留最近 10 個。內容有 `描述.txt`、`環境.txt`（版本：`VERSION` 的版本號，有 git 再加 commit 和日期，沒有就寫「下載版」；Windows、Python、遊戲在哪跑、截圖解析度、顯示卡和驅動版本、Google Play 遊戲用哪張卡、MPO 有沒有關，見 [device.md](device.md)）、`run.log`、`config.json`、`截圖/`、`local/`（本機記錄的卡片、Boss、頭像、技能圖示：使用者決定 2026-12-09 用問題回報收別人的新卡，作者用 `collect.py` 收進共用資料，見 [cards.md](cards.md#資料庫維護)）。
- 不自動上傳：上傳要放金鑰，不適合公開 repo。

### 更新（`update.py`）

2026-12-09 使用者要求：別人照網路教學 `git pull` 會失敗或把自己記錄的卡片刪掉，所以做成面板按鈕。同一天改成本機資料和共用資料分開放（[update_redesign.md](update_redesign.md)），更新不再需要猜哪些是本機新增的、再合併回去。

- **資料放哪**（`localdata.py`）：`cards/`、`monsters/`、`characters/`、`skills/` 是作者發佈的共用資料，程式只讀；本機記錄的全部寫 `local/`（不進版本庫），讀的時候兩層疊起來，見 [cards.md](cards.md#資料庫維護)。所以更新就是把程式和共用資料換掉，`local/`、`logs/`、`config.json` 不動，git 版直接 `git pull` 也不會衝突。
- **版本**：使用者決定（2026-12-09）只看 **GitHub Release**，不看 main 的每個 commit。目前版本是 `ninja_auto/VERSION`（例 `2026.12.09`），比 Release 的 tag（`v2026.12.09`，數字逐段比大小）。檢查只打 1 次 API（`/releases`），更新內容 = 比目前新的各版 Release 說明。還沒有 Release 時顯示「還沒有發佈的版本」。作者發佈用 `python release.py`（改 VERSION、commit、tag、push、`gh release create`；`--dry-run` 只印出來）。
- **面板**：導覽列左下「檢查更新」。開面板時背景跑 `update.py --check`，有新版就變成「⬆ 有新版本」。點了開視窗：目前／最新版本、更新內容、不能自動更新的原因（紅字）、「更新並重新開啟」。按下先停掉主迴圈和模擬選卡並等它們結束，背景跑 `update.py`，輸出顯示在視窗也寫進 run.log（`[更新]`）；結束代碼 0 = 換了新版 → 用新主控台開 `start.bat`（requirements 變了 `launch.py` 會補裝）再關掉面板；3 = 已經是最新；其他 = 失敗。
- **流程**（`run()`）：先做完上次沒做完的（`resume()`）→ 檢查 → 備份 `local/`、`logs/*.json*`、`logs/*.csv`、`config.json` 到 `logs/update_backup/時間/`（留 2 份）→ 換成新版 → 用**新版的程式**跑 `update.py --resume`（記憶體裡的還是舊程式；子程序要明確給 `stdout`，`CREATE_NO_WINDOW` 不會自動繼承，面板會看不到輸出）。
  - git 版：`git fetch` 那個 tag，`merge --ff-only`。有改過的檔案（`data/skill_tree.json` 除外，`tree.py --update` 會改）、HEAD 不是那個 tag 的祖先（自己的 commit、作者的開發環境）、或新版要加的檔案這裡已經有未追蹤的同名檔（ff merge 會失敗）就拒絕，請使用者自己用 git。git 指令一律加 `-c core.quotepath=off`。
  - 下載版：下載 `codeload.github.com/…/zip/refs/tags/<tag>`（不算 API 次數）蓋過去；上一版有、新版刪掉、本機沒改過的檔案刪掉。上一版的清單在 `local/installed.json`（沒有的話用舊版更新寫的 `data/installed.json`；都沒有時遷移算出來的清單也存進去）。**還沒遷移也能更新**（新版可能修好了遷移）：共用資料夾先不動、清單留上一版的，標 `data_behind`，新程式遷移成功後才換上新版的共用資料。**`VERSION` 最後才寫**：`--resume` 靠「VERSION 比 `update_pending.json` 的版本舊」判斷沒裝完，zip 裡 `VERSION` 排第一個，先寫的話裝到一半斷掉，重開會當成裝好了、之後按更新也說已經是最新（2026-12-09 測到）。
- **`--resume`**（`launch.py` 每次開面板前跑、更新完也跑；都沒事做就馬上結束；主迴圈或模擬選卡在跑時整個跳過）：
  1. 舊版更新做到一半的備份（`pending.json` 有 `base` 的）：用舊的合併程式 `update_legacy.py` 做完。這份程式只為了過渡，跟新版的 `CardDB`／`Gallery` 一起跑過（所以 `CardDB.data/image_path/find/save`、`Gallery.dir/data/match/_save` 這些名字要留著；`Store.image()` 回本機路徑時要先建好資料夾）。
  2. 遷移（還沒有 `local/migrated.json`）：見下面。
  3. `local/update_pending.json` 記著要換成的版本、VERSION 還比它舊 → 換新版做到一半，再換一次，再用新程式跑 `--resume`。
  4. 套用作者的合併表（`localdata.apply_aliases`）、收進共用資料的本機項目改用共用的（`localdata.tidy`，只看亂數編號；失敗只印警告）。
  同一個沒做完的步驟只備份一次（路徑記在 `update_pending.json`／`migrated.json`），做完只留最近 2 份。`_resume_new` 開的子程式帶 `NINJA_UPDATE_CHILD`：裝完 VERSION 還是比 tag 舊就報錯，不會一直重裝。
- **遷移**（`migrate()`，舊的版面 → `local/`，每台電腦只做一次）：共用資料夾裡跟版本庫不一樣的檔案（git：`ls-tree HEAD`；下載版：`installed.json` 的 hash，沒有就下載 VERSION 那一版的 zip 比；還沒用過就全部當共用的）搬進 `local/`；`skills/_unknown` 搬到 `local/skills/_unknown`；`data/node_overrides.json` 搬到 `local/`；index.json 跟版本庫那份比（下載版從 VERSION 那一版的 zip 拿；拿不到時只能從清單推出本機刪掉的，手動改的欄位記不到），出現次數和不一樣的欄位搬進本機那份、本機刪掉的記 `_removed`；git 版再把共用資料夾 `checkout HEAD`。本機新增的流水號（`c0173`）換成亂數編號、改寫紀錄檔：不換的話兩個人的 `c0173` 被作者收進共用資料時會撞號。共用的 index.json 有出現次數的拿掉（作者的版本庫）。測過的三種狀況：作者的版本庫、舊版 `update.py`（git／下載版）換成新版後才跑、舊版更新做到一半。
- **作者的合併表**：別人的卡收進共用資料（`collect.py`）時，已經有的寫進共用資料夾的 `aliases.json` {本機編號: 共用編號 或 null}。使用者更新後把本機的出現次數併過去、紀錄檔（`logs/` 的 json/jsonl/csv、`config.json`）的舊編號改掉，套用過的記在 `local/aliases_applied.json`。這張表是作者看過才寫的，不像以前用圖片相似度在每個人電腦上自動猜。
- **中途失敗**：錯誤記進 `local/update_pending.json`（`error`、`trace`），`update.py` 失敗時把 traceback 印進 run.log；`launch.py` 失敗就停下來等 Enter 再開面板。有 `update_pending.json` 或舊版的 `pending.json` 時（`updater.pending_backups()`）：導覽列按鈕變「⚠ 更新沒做完」，「開始」和「模擬選卡」不讓按（`_update_unfinished`），按了跳出更新視窗，按鈕變「重試」（跑 `--resume`，成功就跟更新成功一樣重開）；出過錯才出現「略過」（`--skip`：舊版的 `pending.json` 改名 `skipped.json`、刪掉 `update_pending.json`；遷移失敗的就記成不遷移、之後每次開面板再試；合併表失敗的記成套用過）。
- **擋下的情況**：面板以外還有主迴圈（`mainlock.held()`）或模擬選卡（8765 連得上）在跑，就拒絕更新；更新中按關閉面板會被擋下。`say()` 寫不出輸出（管線斷了）也繼續做完。下載版先下載完 zip 才備份、動檔案。
- 重開面板用新主控台開 `start.bat`，是「不開主控台視窗」的例外：`launch.py` 補裝套件和 `--resume` 要讓使用者看到進度。
- **測試**：別在這個資料夾按更新。用暫存資料夾：`git clone --bare` 當遠端，clone 一份當作者（改完 commit、打 tag、push）、一份當使用者；`update.releases` 換成回傳假的 Release 清單，下載版的 `update._get` 換成讀 `git -c core.autocrlf=false archive` 做的 zip（GitHub 的 zip 是 LF）。舊版更新的過渡：使用者那份停在舊的 commit，先跑**舊的** `update.run()`（`busy` 換掉），再跑新的 `--resume`。要測：撞號的本機卡換了編號、紀錄檔跟著改；本機刪掉的共用卡還是不見；手動改的 Boss 特性留著；合併表套用後出現次數加總、重跑不再改；收進共用的本機卡改用共用的圖；下載版刪掉新版沒有的檔案；`update_pending.json` 裡的版本比 VERSION 新時會重裝；出錯能重試、略過；`git status` 共用資料夾保持乾淨。中途失敗用替換函式丟例外：下載版 `update.write_atomic` 寫到第 N 個檔案、git 版 `_git("merge")`、套用合併表時的 `localdata.rewrite_ids`；之後跑 `--resume` 或再按更新，結果要跟沒失敗一樣（出現次數不能加兩次）。使用者那份的 `core.autocrlf` 別在 clone 之後才改，不然整個資料夾都算改過。

## 模擬選卡網頁（`picker.py` + `picker.html` + `sim.py`）

本機網頁 http://127.0.0.1:8765，從面板導覽列「模擬選卡」或「選技能」頁「學習個人選法」的「開啟模擬選卡」開。按的時候面板先看 `loadout_skills` 有沒有任何一組填了技能樹的技能（`Panel._has_loadout`）；都沒填就不開瀏覽器，切到「出戰組合」頁並在頂端顯示紅字提示（離開那頁就收起來）。網頁裡「還沒有設定好的配裝／先用隨機的開場技能」只在面板以外的方式開網頁時才看得到。模擬一場場戰鬥讓使用者選卡，程式從中學選法（學習見 [brain.md](brain.md#從模擬選卡學braintrain)，出卡規則見 [brain.md](brain.md#模擬出卡simsessiondraw)）。

- **定案**：這個網頁只做模擬選卡，自動化設定都放面板。舊的「技能排序」（隨機兩三張比較、排名頁、排行榜、`card_scores`、手動玩時記錄點擊的 `inputwatch.py`）已刪掉，舊資料在 `logs/old_ranking_backup_20261204/`。
- 目標是讓使用者**看得懂現在的局面**：
  - 上面：技能欄（最多 `max_trees` 格，開場技能標「角色」／「飾品」，每格升級幾次、忍術 Lv）、這關的 Boss（吸收紅、免疫黃、弱點綠）、這場選過的卡。
  - 下面：3 張卡。有實際截圖就用截圖，截圖上的等級條蓋成「這場第 N 次／新技能」；沒有就畫文字卡。
  - 卡下面的標籤只寫**事實**：新技能放第幾格、進化、Boss 吸收／免疫／弱點、選了會開放／封鎖什麼。
  - 選卡區上方固定一行「點你在遊戲裡會選的那張」。第一次打開跳「怎麼用」說明（localStorage 記住，導覽列「怎麼用」可再開）。
- 標題旁顯示這場的角色（頭像 + 名字，沒取名就用大招稱呼）；選配裝的卡片右上角也有每組的角色頭像（`/char/pXXXX.png`）。
- 一場的流程：先抽好這場的 Boss → 使用者選一組配裝當開場（配裝卡片標出哪個技能會被 Boss 吸收／免疫）→ 選 `RUN_PICKS` 18 次 → 換 Boss、再選配裝。「上一題重選」(Z) 退回狀態並刪掉那筆紀錄。
- **鍵盤一直選下去**（2026-12-10 使用者要求）：只用數字鍵和 Enter 就能一場接一場：數字選配裝、1／2／3 選卡，一場選完按 Enter（`primary()`，等於畫面上的實心按鈕；N 也還能用）。實戰題目答完、還有沒答的實戰就 Enter 接下一場實戰（「改回模擬」是 N），都答完了才回模擬。Enter 一律 `preventDefault` 自己處理，不然滑鼠點過的按鈕（例如「上一題重選」）留著焦點，Enter 會再按它一次；按住不放的重複 keydown（`e.repeat`）不理，免得一次跳過好幾題。
- **按鍵提示**：明顯的是最下面那行鍵盤說明；每張卡正上方只有一顆低調的小鍵帽（`.opt .k`，2026-12-10 使用者：卡片上的不用那麼明顯，最下面有了）。**不能蓋在卡面上**：2026-12-10 放卡面左上角時擋到卡名，所以放卡面外面，`fitCards` 算卡面高度要扣掉它；視窗矮、說明放右邊時鍵帽在卡面左邊。按鍵只在最下面的鍵盤說明寫一次（`<kbd>` 鍵帽），選卡區上方那行不重複寫（2026-12-10 使用者：上下只要有一次 123）；最下面那行只列這個畫面按得到的鍵（`KEYS(n)`：3 個以內一顆顆列，多了寫 1～n）。
- 右側「程式學你的選法」：程式在使用者選之前先猜（`pred`）；顯示最近 50 題猜中率（對照亂猜 33%）、上次學習的交叉驗證、學到最想要／不想要的技能（這場角色的合計偏好）、跟預設比更在意／不在意什麼。
- **實戰題目**（2026-12-10 使用者要求，輸的贏的都出）：選配裝畫面和一場選完的畫面有「用實戰出過的卡出題」（R），還有沒答的實戰場次時才出現。照 `decisions.jsonl` 一場一場出（打完的先、新的先；還在打的那場最後），局面和卡都是實戰當時的、卡面用那張卡的截圖；標題「實戰・第 N 關（輸了／3 星通關）・第 i／n 題」。答完的提示和右邊「上一題」多一句「實戰時選了 X」。下一題的局面是實戰真的走下去的，不是照你選的。做法見 [brain.md](brain.md#從模擬選卡學braintrain)。
- 「卡片」頁：把截錯的卡合併到同系列的另一張或刪除。
- 外觀沿用 Material 3 深色，顏色跟 `panel.py` 的 `C` 同一套；圖示用內嵌 SVG。
- 生命週期：網頁每 20 秒 `/api/ping`，關分頁送 `/api/bye`（sendBeacon）；所有分頁關掉 5 秒後（或 150 秒沒 ping）`picker.py` 自己結束，學習中會等學完。
- 測試：用 `--no-browser --port 8766`。`allow_reuse_address` 是 False（Windows 上 True 會讓兩個程序同時綁 8765、請求被舊的接走）。背景任務停掉後確認 python 子程序真的結束了。會寫 `logs/sim.jsonl`、`logs/sim_session.json`、`logs/sim_model.json` 和 config 的 `brain_weights`／`brain_taste`，測完刪掉／還原。
