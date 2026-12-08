# 忍者喵喵 自動選技能

手機遊戲「忍者喵喵」的戰鬥輔助工具，支援雷電模擬器（LDPlayer，透過 ADB）和 Google Play 遊戲電腦版。程式截圖後用 OpenCV 認出畫面，再模擬點擊：

- **自動選技能卡**：遇到 3 選 1 技能卡時，看這場的開場技能（角色）、已學的技能、技能樹和這關 Boss 的特性打分選卡。
- **學你的選法**：在本機網頁「模擬選卡」模擬一場場戰鬥讓你選，程式會學你的選法（學到的比預設準才套用）。
- **Boss 資訊**：進關前打開關卡「?」讀妖魔的免疫、吸收、弱點；目前配裝的技能會被 Boss 吸收時，自動換成合適的配裝。
- **Boss 轉盤**：自動按跳過。
- **角色大招**：指定技能欄裡的某一格（例如射程短的技能），那格開始出手時就放大招。
- **自動通關**（選用）：拿到 3 星就自動進入下一關，沒有 3 星就通知你並停止。

## 需求

- Windows 10/11
  - 技能卡文字用 Windows 內建 OCR，需要安裝繁體中文（zh-TW）語言套件。
  - 技能卡標題、Boss 特性與關卡資訊用 RapidOCR，安裝時會自動下載辨識模型（約 20 MB）。
- Python 3.12（3.10~3.13 也可以）。還沒裝的話：

  ```powershell
  winget install Python.Python.3.12
  ```

- 雷電模擬器 14（解析度 1080×1920 或 1440×2560，直向），或 Google Play 遊戲電腦版。

## 安裝與啟動

雙擊 **`start.bat`** 就好，不用自己裝套件：

1. 第一次執行會在專案資料夾建立 Python 虛擬環境 `.venv`，並安裝 `requirements.txt` 的套件（約 200 MB，需要幾分鐘，會開一個視窗顯示進度）。套件只裝在 `.venv` 裡，不會動到電腦上其他的 Python。
2. 從 `ninja_auto/config.example.json` 複製一份 `config.json`。雷電模擬器的 `adb.exe` 會自動找（登錄檔和各磁碟的 `LDPlayer`、`leidian` 資料夾）；裝在特別的位置找不到時，面板會說明，把完整路徑填進 `config.json` 的 `adb` 就好。
3. 打開控制面板。之後再執行只會直接開面板；`requirements.txt` 有更新時會自動補裝。

想重新安裝：刪掉 `.venv` 資料夾，再執行 `start.bat`。安裝失敗時視窗會停住顯示錯誤，修好（例如網路恢復）後重新執行 `start.bat` 會接著裝。

## 使用

1. 開啟雷電模擬器（或 Google Play 遊戲）和遊戲。
2. 執行 `start.bat` 打開控制面板，在「設定」頁選遊戲在哪裡玩、要開哪些功能。
3. 按「開始」。

在控制面板改的設定會馬上存進 `config.json`，執行中的程式也會自動套用。

### 指令列

在 `ninja_auto/` 裡用虛擬環境的 Python 執行：

```powershell
..\.venv\Scripts\python.exe auto_skill.py              # 主迴圈
..\.venv\Scripts\python.exe auto_skill.py --shot       # 抓一張遊戲畫面到 shots/
..\.venv\Scripts\python.exe auto_skill.py --test 圖.png # 離線辨識一張截圖
..\.venv\Scripts\python.exe auto_skill.py --stats      # 選卡統計
..\.venv\Scripts\python.exe picker.py                  # 模擬選卡網頁（http://127.0.0.1:8765）
```

## 資料夾

| 路徑 | 內容 |
|---|---|
| `ninja_auto/*.py` | 程式本體 |
| `ninja_auto/templates/` | 畫面元素樣板（暫停鈕、重新抽出、轉盤中心等） |
| `ninja_auto/skills/` | 技能系列圖示，檔名就是系列名稱 |
| `ninja_auto/cards/` | 卡片資料庫（`index.json` + 卡片截圖），執行時會持續新增 |
| `ninja_auto/logs/` | 選卡紀錄、模擬選卡的回答、除錯截圖（不納入版控） |
| `.venv/` | `start.bat` 建立的 Python 虛擬環境（不納入版控） |

開發說明請看 [AGENTS.md](AGENTS.md) 和 [docs/dev/](docs/dev/)；遊戲規則與 UI 操作整理在 [docs/game_guide.md](docs/game_guide.md)。

## 免責聲明

- **非官方工具**：本專案是個人製作的非官方程式，與「忍者喵喵」的開發商、發行商沒有任何關係，也沒有獲得他們的授權或認可。遊戲名稱與商標屬於各自的權利人。
- **僅供學習研究**：本專案用來練習影像辨識（OpenCV、OCR）與 Android 自動化，不提供任何修改遊戲資料、記憶體或網路封包的功能，只透過截圖辨識畫面、模擬點擊。
- **可能違反服務條款**：多數遊戲禁止使用自動化工具。使用本工具可能導致遊戲帳號被警告、限制或永久停權，**所有後果由使用者自行承擔**，作者不負任何責任。
- **遊戲素材版權**：`ninja_auto/skills/`、`ninja_auto/cards/`、`ninja_auto/templates/`、`ninja_auto/monsters/`、`ninja_auto/characters/` 裡的圖片擷取自遊戲畫面，版權屬於原遊戲公司，只為了讓辨識功能能夠運作而附上，**不包含在本專案的授權範圍內**。如果權利人要求移除，會立即配合下架。
- **技能樹資料**：`ninja_auto/data/skill_tree.json` 整理自非官方粉絲網站 [catshino.org](https://catshino.org/skill-tree/)，版權屬於原作者，不包含在本專案的授權範圍內；可用 `python ninja_auto/tree.py --update` 重新下載最新版。
- **不保證正確**：辨識可能出錯，導致點錯卡片、誤觸按鈕或跳過關卡。本軟體依「現狀」提供，不做任何保證。

## 授權

程式碼以 [MIT License](LICENSE) 釋出。遊戲畫面擷取的圖片不在授權範圍內，詳見上方免責聲明。
