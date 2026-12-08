# 規劃：本機資料和共用資料分開，簡化更新（2026-12-09 已實作）

2026-12-09 寫。目的：讓更新不必再「猜哪些是本機新增的再合併回去」。現在的做法以 [ui.md](ui.md#更新updatepy)、[cards.md](cards.md#資料庫維護) 為準，這份留著當決定的紀錄。

**使用者的決定（2026-12-09）**：1. 版本來源用 GitHub Release；2. 問題回報的 zip 一起打包 `local/`；3. 出現次數只記本機，`merge_duplicates` 用本機的次數；4. 新編號 `c-3f9a01bc` 這種格式。

**跟下面草稿不一樣的地方**：出現次數沒有另外放 `local/stats.json`，跟其他本機欄位一起放在 `local/<資料夾>/index.json`（共用那筆只存不一樣的欄位）；本機合併／刪掉的共用項目記在同一個檔案（`_removed`），沒有 `local/aliases.json`；作者工具是 `ninja_auto/collect.py`、`ninja_auto/release.py`；版本號放 `ninja_auto/VERSION`。

## 現在的問題

- `cards/`、`monsters/`、`characters/`、`skills/` 同時是**作者發佈的共用資料**和**程式一直在寫的本機資料**：
  - 新卡、新 Boss、新頭像、新技能圖示直接加進這些資料夾。
  - 每場都改 `index.json` 的 `seen`／`first`／`last`。
  - 手動合併／刪除卡片（模擬選卡網頁、`merge_duplicates`）、`refresh_families` 改共用卡片的系列、面板手動改 Boss 特性／名稱，都直接改共用檔。
- 編號是流水號（`cards.py` `observe`、`stageinfo.Gallery._record` 都取最大 +1），兩台電腦一定撞號。
- 結果：`update.py`（約 800 行）要用圖片相似度猜哪張是同一張、改寫紀錄檔的編號、往回找本機是哪一版、處理中途失敗。git 使用者照教學 `git pull` 也會因為改過的 `index.json` 失敗。

## 目標

1. 程式**只讀**共用資料夾，本機寫的東西全部放 `local/`（不進版本庫）。
2. 本機新增的編號永遠不會撞號，所以**不必再改寫紀錄檔的編號**（只有作者明確合併時例外，見下面的「別名表」）。
3. 更新 = 換掉程式和共用資料，`local/`、`logs/`、`config.json` 不動。git 版可以直接 `git pull`。
4. 收集其他人的新卡改成作者那邊做，判斷「是不是同一張」由作者看過才發佈。

## 資料怎麼放

| 內容 | 共用（版本庫，程式只讀） | 本機（`local/`，不進版本庫） |
|---|---|---|
| 卡片 | `cards/index.json` + `cXXXX.png`（只有卡片本身的欄位：family、title、level、desc） | `local/cards/index.json` + 本機新卡圖片 |
| 卡片統計 | — | `local/stats.json`：`{id: {seen, first, last}}`，卡片、Boss、角色都放這 |
| 本機合併／刪除 | — | `local/aliases.json`：`{id: 保留的 id 或 null}`，共用的卡也可以被本機「藏起來」 |
| 本機改共用卡的欄位 | — | `local/cards/index.json` 裡同編號的一筆只放要改的欄位（例：`refresh_families` 改的 family） |
| Boss | `monsters/index.json` + `mXXXX.png`（特性、名稱） | `local/monsters/`：新 Boss、本機讀到的特性、手動修改（`traits_manual`） |
| 角色頭像 | `characters/` | `local/characters/` |
| 技能圖示 | `skills/`、`skills/_ult/`、`skills/_bar/`、`skills/_cards/` | `local/skills/` 同樣的子資料夾；載入時兩邊都讀 |
| 未知圖示 | — | `skills/_unknown/` 搬到 `local/skills/_unknown/` |
| 卡片 → 節點手動修正 | — | `data/node_overrides.json` 搬到 `local/`（現在就沒進版本庫） |
| 作者的合併表 | `cards/aliases.json`（`monsters/`、`characters/` 同樣有） | — |

讀取時兩層疊起來：共用 → 本機覆寫 → 套用別名。寫入一律寫 `local/`。

## 編號

- 共用的舊編號 `c0001`～`c0172`、`m0001`… 不變（紀錄檔已經在用）。
- 新編號（本機和作者新增的都一樣）：前綴 + 8 位十六進位亂數，例 `c-3f9a01bc`。不再取最大 +1，所以兩台電腦不會撞號。
  - 要改掉所有 `int(i[1:])` 的地方（`observe` 取號、`merge_duplicates` 的排序、`Gallery._record`、`_next_id`）。
- 作者把別人的新卡收進共用資料時**沿用原本的編號**：使用者更新後，本機那張跟共用的同編號，直接拿掉本機那份，紀錄檔不用改。
- 作者判斷某張其實是已經有的卡：共用的 `aliases.json` 加一筆 `{新編號: 已有的編號}`。使用者更新後依這張表改寫一次紀錄檔（沿用現在 `update.py` 的 `rewrite_logs`），在 `local/aliases_applied.json` 記套用到哪裡，重開不會重做。
  - 這張表是作者明確寫的，不是圖片相似度猜的，所以不會悄悄併錯。
  - 因為新編號全域唯一，別名表套用到所有人身上也不會誤傷別人的卡。

## 更新流程（改完之後）

- **git 版**：`git pull --ff-only`（程式不再寫版本庫裡的檔案，不會衝突）→ 套用新的別名表 → 拿掉已經被收進共用資料的本機項目。作者自己的開發環境照舊不讓按。
- **下載版**：下載 zip → 備份 → 版本庫裡有的資料夾和檔案整個換掉（`local/`、`logs/`、`shots/`、`config.json`、`.venv/` 不動）→ 套用別名表。不必知道本機是哪一版，所以 `_adopt`、往回找 20 版、`installed.json` 的 hash 清單都拿掉。
- **版本來源**：建議改成 GitHub Releases（見下面「要你決定的」第 1 題）。
- 中途失敗：要做的事變少，只剩「檔案換到一半」和「別名表套到一半」。備份留著；別名表的改寫可以重跑（套用過的編號已經不在紀錄裡）。`pending.json`、`--resume`、`--skip` 能大幅簡化，面板的「⚠ 更新沒做完」保留。
- 預估 `update.py` 從約 800 行降到 250 行左右。

## 一次性的遷移（舊結構 → 新結構）

現有的使用者資料夾裡，共用資料夾混著本機新增的東西，第一次跑新版時要分開：

1. 新版下載下來以後（由舊版 `update.py` 下載，或使用者自己 `git pull`），`launch.py` 開面板前跑 `update.py --migrate`（沒有 `local/` 才跑）。
2. 找出本機新增的：用現有 `Merger` 的比對邏輯，**最後用這一次**（共用資料夾裡跟新版不一樣的檔案）。
3. 本機新增的卡片／Boss／頭像／圖示搬進 `local/`，**舊式流水號換成新式亂數編號**，改寫紀錄檔一次（`rewrite_logs`）。不換的話，兩個人各自的 `c0180` 被作者收進共用資料時會撞號。
4. `index.json` 的 `seen`／`first`／`last` 搬到 `local/stats.json`；手動改過的 Boss 特性搬到 `local/monsters/`。
5. 共用資料夾還原成新版的樣子（git：`checkout` + `clean`；下載版：用 zip 的內容）。
6. 舊版 `update.py` 下載新版時會先跑舊的合併邏輯，所以遷移要接受「本機新增的已經被舊版換過編號、放在共用資料夾」的狀態；以上做法本來就是看共用資料夾跟新版的差異，兩種狀態都適用。

## 作者那邊的新工具

- `python tools/collect.py 回報.zip ...`（或指定資料夾）：讀別人的 `local/`，用現有 `CardDB.find`／`Gallery.match` 跟共用資料比對，列出「新的」「可能重複（附分數）」，作者確認後：新的照原編號加進共用資料夾，重複的寫進 `aliases.json`。
- 使用者怎麼交出 `local/`：見「要你決定的」第 2 題。

## 要改的檔案

| 檔案 | 改什麼 |
|---|---|
| `cards.py` | `CardDB` 讀兩層＋別名、寫只寫 `local/`、新編號、統計拆到 `local/stats.json`；`_apply`（合併／刪除）共用卡寫本機別名、本機卡直接刪 |
| `stageinfo.py` | `Gallery` 讀兩層、新編號、`save_traits`／`update` 寫本機 |
| `auto_skill.py` | 存新技能圖示寫到 `local/skills/`；圖示庫兩邊都讀；`_unknown` 路徑 |
| `brain.py` | `ULT_FAMILIES` 讀兩個 `_ult` |
| `panel.py`、`picker.py` | Boss 頁、卡片頁、頭像圖片的路徑和寫入 |
| `tree.py`、`runstate.py`、`sim.py` | `node_overrides` 路徑、讀卡片／圖示的地方 |
| `skilllevels.py` | 技能圖示庫路徑 |
| `update.py` | 重寫成上面的流程＋`--migrate` |
| `launch.py` | 開面板前跑 `--migrate` |
| `bugreport.py` | 依第 2 題決定要不要打包 `local/` |
| `.gitignore` | 加 `local/`；拿掉 `skills/_unknown/` |
| 文件 | `AGENTS.md`、`cards.md`、`stage.md`、`ui.md` |

## 測試

- 遷移：拿目前這台的資料複製一份到暫存資料夾，造一個「作者新增了卡、本機也新增了撞號的卡」的新版，跑 `--migrate`，比對前後：卡片數、`picks.csv`／`decisions.jsonl` 裡每個編號都還對得到圖片、`seen` 總數不變。
- 更新：git 版、下載版各一次；別名表套用後重跑不會再改；中途丟例外後重跑結果一樣。
- 主迴圈：`--test` 跑 `shots/` 的截圖，看認卡、存新卡、合併重複卡都只寫 `local/`，`git status` 共用資料夾保持乾淨。
- 實機跑一場確認統計、Boss 特性、頭像都正常。

## 要你決定的

1. **版本來源**：繼續抓 main 的最新 commit，還是改成你發佈 GitHub Release 時才算新版？（建議 Release：只會拿到你確認過的版本，檢查新版也只要打 1 次 API；代價是你每次要多按「發佈」。）
2. **怎麼收別人的新卡**：
   - (a) 問題回報的 zip 一起打包 `local/`（建議，不用多一個按鈕）
   - (b) 面板加「分享我的新卡」按鈕另外打包
   - (c) 不收，共用資料只有你自己的
3. **本機統計**：`seen`／`first`／`last` 拆出去以後，共用資料裡就沒有出現次數了。`merge_duplicates` 保留「出現最多次的那張」會改用本機統計，這樣可以嗎？
4. **新編號格式**：`c-3f9a01bc` 這種可以嗎？（面板、模擬選卡網頁顯示編號的地方會變長。）
