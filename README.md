# 忍者喵喵 自動選技能

手機遊戲「忍者喵喵」的戰鬥輔助工具，跑在雷電模擬器（LDPlayer）上。程式透過 ADB 截圖，用 OpenCV 認出畫面，再模擬點擊：

- **自動選技能卡**：遇到 3 選 1 技能卡時，依照你自己排出來的卡片偏好分數選卡。
- **Boss 轉盤**：自動按跳過或確認。
- **角色技能**：指定技能欄裡的某一格（例如射程短的技能），那格開始出手時就放角色技能。
- **自動通關**（選用）：拿到 3 星就自動進入下一關，沒有 3 星就通知你並停下來。

卡片偏好是在本機網頁選擇器裡回答「N 選 1」問題，再用 Plackett-Luce 模型算出每張卡的分數。

## 需求

- Windows 10/11（OCR 用 Windows 內建引擎，需要安裝繁體中文 zh-TW 語言套件）
- Python 3.12
- 雷電模擬器 14，解析度設成 1080×1920 或 1440×2560（直向）

## 安裝

```powershell
pip install -r requirements.txt
```

第一次執行 `start.bat` 時，會從 `ninja_auto/config.example.json` 複製一份 `config.json`。如果雷電模擬器沒有裝在預設位置，請修改 `config.json` 裡的 `adb` 路徑。

## 使用

1. 開啟雷電模擬器和遊戲。
2. 執行 **`start.bat`**，打開控制面板。
3. 在控制面板設定要開啟的功能，再按按鈕啟動「自動選技能」或「選擇器」。

在控制面板改的設定會馬上存進 `config.json`，執行中的程式也會自動套用。

### 指令列（在 `ninja_auto/` 裡執行）

```powershell
python auto_skill.py              # 主迴圈
python auto_skill.py --shot       # 抓一張模擬器畫面到 shots/
python auto_skill.py --test 圖.png # 離線辨識一張截圖
python auto_skill.py --stats      # 選卡統計
python picker.py                  # 卡片偏好選擇器（http://127.0.0.1:8765）
```

## 資料夾

| 路徑 | 內容 |
|---|---|
| `ninja_auto/*.py` | 程式本體 |
| `ninja_auto/templates/` | 畫面元素樣板（暫停鈕、重新抽出、轉盤中心等） |
| `ninja_auto/skills/` | 技能系列圖示，檔名就是系列名稱 |
| `ninja_auto/cards/` | 卡片資料庫（`index.json` + 卡片截圖），執行時會持續新增 |
| `ninja_auto/logs/` | 選卡紀錄、偏好回答、除錯截圖（不納入版控） |

開發細節、辨識門檻和已知陷阱請看 [AGENTS.md](AGENTS.md)。

## 注意

本工具僅供個人學習研究使用。遊戲畫面素材的版權屬於原遊戲公司；使用自動化工具可能違反遊戲服務條款，請自行承擔風險。
