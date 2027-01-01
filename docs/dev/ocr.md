# 文字辨識（`ocr.py`）

標 **定案** 的是使用者明確要求、或試過別的做法失敗後定下的，改之前先問使用者。

## 兩種引擎

分工固定，別混用：

- `read_accurate` = RapidOCR（PP-OCRv5 mobile，ONNX Runtime）：**技能卡標題**、Boss 特性、關卡資訊、大廳文字、忍術等級、配裝名稱。卡片標題約 0.04 秒、Boss 說明框約 0.4 秒。沒裝或載入失敗時退回 Windows OCR。
  - **要把讀到的框接成一串用 `read_text`**，不要 `"".join(read_accurate(...))`：`read_accurate` 的框照上緣高低排，一行字被拆成幾個框時順序會亂。2027-01-01 擁有者回報讀不到飯糰：個位數「6/30」常拆成「/30」「6」兩個框，斜線比數字高排在前面，接成「/306」。`read_text` 先分行（框的中線落在同一行高度裡），行由上到下、同一行由左到右。讀飯糰、陰陽之鏡頁面標題／層數、關卡號碼、大廳文字都用它；卡片標題和效果文字（`cards.py`）還是舊接法，資料庫存的就是那樣讀的。
- `read_lines` = Windows 內建 OCR（zh-Hant-TW，`winrt-*`，約 0.01 秒）：**只讀技能卡的等級和效果文字**。資料庫存的效果文字是它讀的，`_same_text` 拿新讀的跟存的逐字比，換引擎寫法不同會被當成新卡。OCR 會漏字，不能當卡片身分（見 [cards.md](cards.md#同一張卡)）。

## 選引擎（**定案**，2026-12-05）

34 張代表性卡片標題（24 張難的 + 10 張簡單的）限 2 核心比過：

| 引擎 | 全對 | 每張 |
|---|---|---|
| Windows OCR | 16 | |
| PaddleOCR v5 mobile | 32 | 0.15 秒 |
| **RapidOCR v5 mobile** | **33** | **0.08 秒** |
| RapidOCR v6 small | 33 | 0.11 秒 |
| RapidOCR v6 tiny | 22 | |
| RapidOCR v5 server | 34 | 2.5 秒 |
| OneOCR（剪取工具的引擎） | 32 | 0.05 秒，但 DLL 不能散佈、剪取工具改版就可能壞 |

Boss 說明、大廳、忍術等級、配裝名稱 63 張截圖的解析結果跟 PaddleOCR 完全一樣，總時間 94 → 21 秒。

## RapidOCR 設定（`ocr._load_rapid`）

- `Det.limit_type="max"` + `limit_side_len=640`：預設把短邊放大到 736，卡片標題一張 1.3 秒。
- **限制 CPU**：ONNX Runtime 限 2 執行緒、關掉空轉（`_no_spin`，不關的話限 2 執行緒實際吃 2.9 核心），加 `_rlock` 一次只讓一個執行緒讀（三張平行讀時才不會變 6 執行緒）。預設會用滿全部核心、跟遊戲搶 CPU，這些限制要留著。
- 模型第一次讀到字時才下載到 `.venv\Lib\site-packages\rapidocr\models`，載入不會印東西（`launch.py` 裝完套件先跑 `ocr.warmup()`）。

## 字形修正（`ocr._fix`）

簡體/日文字形統一換掉：祕→秘、壊→壞、撃→擊、手里劍→手裏劍、沖擊→衝擊。卡片標題結尾的「十」是「＋」（`cards.ocr_label` 換成「+」）。

## Windows OCR 的鎖

`ocr.read_lines` 有加鎖，要留著：三張卡平行 `lookup` 時共用的 `OcrEngine` 會回傳空字串，卡被當成新卡（曾因此產生 19 張重複卡）。
