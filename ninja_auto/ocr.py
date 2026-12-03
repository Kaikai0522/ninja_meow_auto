"""
OCR 兩種：
  read_lines     Windows 內建 OCR（繁體中文 zh-Hant-TW）：快（約 0.1 秒），讀技能卡文字用。
                 卡片資料庫存的標題/效果都是它讀的，判斷同一張卡會拿新讀的跟存的比，所以卡片別換引擎。
  read_accurate  PaddleOCR（PP-OCRv5 mobile）：準很多但慢（一小塊約 0.3 秒、Boss 說明框約 2 秒），
                 讀 Boss 特性、關卡資訊、大廳文字用。2026-12-04 實測 Windows OCR 在遊戲字型上會漏單獨的字
                 （「水/雷 屬性」→「水/屬性」）、▲▼ 讀成 A/v 或漏掉、9 讀不出來（94000%→4000%）、「暈眩」漏「眩」，
                 PaddleOCR 全部讀對。沒裝 PaddleOCR（或載入失敗）時退回 Windows OCR。
"""
import asyncio
import contextlib
import os
import threading

import cv2
import numpy as np
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

_lock = threading.Lock()  # 同一個 OcrEngine 被多個執行緒同時用會回傳空字串（選卡時三張平行查），一次只讓一個用
_engine = OcrEngine.try_create_from_language(Language("zh-Hant-TW"))
if _engine is None:
    raise RuntimeError("Windows 沒有安裝繁體中文 OCR（設定→時間與語言→語言→中文(台灣)→光學字元辨識）")


def _to_bitmap(img):
    bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    h, w = bgra.shape[:2]
    dw = DataWriter()
    dw.write_bytes(bgra.tobytes())
    return SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                  BitmapAlphaMode.PREMULTIPLIED)


async def _recognize(img):
    res = await _engine.recognize_async(_to_bitmap(img))
    return [ln.text for ln in res.lines]


def read_lines(img, scale=1.0):
    """Windows OCR：回傳辨識到的每一行文字（中文字之間的空白會被去掉）"""
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    with _lock:
        lines = asyncio.run(_recognize(img))
    return [l.replace(" ", "") for l in lines if l.strip()]


# ---------- PaddleOCR ----------
_plock = threading.Lock()
_paddle, _paddle_err = None, None


@contextlib.contextmanager
def _quiet():
    """載入時 paddle 會印一堆模型下載/快取訊息（還有子程序印的 cp950 亂碼）到 stdout/stderr，
    面板會把它們當成紀錄顯示，所以載入那幾秒把檔案描述元 1、2 導到 nul"""
    saved = []
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        for fd in (1, 2):
            saved.append((fd, os.dup(fd)))
            os.dup2(null, fd)
        os.close(null)
    except OSError:
        pass
    try:
        yield
    finally:
        for fd, old in saved:
            os.dup2(old, fd)
            os.close(old)


def _load_paddle():
    global _paddle, _paddle_err
    if _paddle is not None or _paddle_err is not None:
        return _paddle
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")  # 不要每次都先連線檢查模型來源
    os.environ.setdefault("GLOG_minloglevel", "2")
    try:
        with _quiet():
            from paddleocr import PaddleOCR
            # enable_mkldnn=False：paddlepaddle 3.3 在 Windows 開 oneDNN 會直接丟 NotImplementedError
            # text_det_limit_*：預設會把短邊放大到 736，Boss 說明框要 4 秒；改成長邊縮到 640，準確度一樣、快一倍
            _paddle = PaddleOCR(use_doc_orientation_classify=False, use_doc_unwarping=False,
                                use_textline_orientation=False, enable_mkldnn=False,
                                text_detection_model_name="PP-OCRv5_mobile_det",
                                text_recognition_model_name="PP-OCRv5_mobile_rec",
                                text_det_limit_type="max", text_det_limit_side_len=640)
    except Exception as e:  # 沒裝、模型下載失敗等：退回 Windows OCR
        _paddle_err = e
        print(f"[warn] PaddleOCR 無法使用，改用 Windows OCR（比較不準）：{e}")
    return _paddle


def has_accurate():
    return _load_paddle() is not None


def read_accurate(img):
    """PaddleOCR 讀每一行；不能用時退回 Windows OCR（放大 1.5 倍）"""
    eng = _load_paddle()
    if eng is None:
        return read_lines(img, 1.5)
    with _plock:
        r = eng.predict(np.ascontiguousarray(img))[0]
    return [t.strip() for t in r["rec_texts"] if t.strip()]


def read_boxes(img):
    """PaddleOCR 讀每一行，回傳 [(文字, (x0, y0, x1, y1)), ...]（座標是 img 裡的）；不能用時回傳 []"""
    eng = _load_paddle()
    if eng is None:
        return []
    with _plock:
        r = eng.predict(np.ascontiguousarray(img))[0]
    return [(t.strip(), tuple(int(v) for v in b)) for t, b in zip(r["rec_texts"], r["rec_boxes"]) if t.strip()]
