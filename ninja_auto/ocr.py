"""
OCR 兩種：
  read_lines     Windows 內建 OCR（繁體中文 zh-Hant-TW）：快（約 0.01 秒）但常漏字，只讀技能卡的效果/等級文字。
                 卡片資料庫存的效果文字是它讀的，判斷同一張卡會拿新讀的跟存的逐字比，所以效果文字別換引擎。
  read_accurate  RapidOCR（PP-OCRv5 mobile，ONNX Runtime）：準，技能卡標題約 0.08 秒。讀技能卡標題、Boss 特性、
                 關卡資訊、大廳文字、忍術等級、配裝名稱。2026-12-05 用 34 張代表性卡片標題比過：Windows OCR 全對 16 張、
                 PaddleOCR v5 mobile 32 張 0.15 秒、RapidOCR v5 mobile 33 張 0.08 秒、v5 server 34 張但 2.5 秒。
                 沒裝 RapidOCR（或載入失敗）時退回 Windows OCR。
"""
import asyncio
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


# ---------- RapidOCR ----------
THREADS = 2  # 一次只用 2 個 CPU 核心：預設會用滿全部核心，跟模擬器搶 CPU
# 模型會寫成簡體/日文字形的，統一成遊戲用的繁體
_FIX = str.maketrans({"祕": "秘", "壊": "壞", "撃": "擊"})
_rlock = threading.Lock()  # 一次只讓一個執行緒用：同時跑會各開 2 個執行緒，等於沒限制核心數
_rapid, _rapid_err = None, None


def _no_spin():
    """ONNX Runtime 的工作執行緒做完會空轉等下一份工作：限 2 執行緒實際卻吃 2.9 個核心。關掉空轉後 1.8 個、速度一樣。
    RapidOCR 3.10 沒開這個設定，只好包住它建 SessionOptions 的函式（requirements 固定版本；改版找不到就跳過）"""
    try:
        from rapidocr.inference_engine.onnxruntime import main as m
        orig = m.OrtInferSession.__dict__["_init_sess_opts"].__func__
    except Exception:
        return

    def opts(cfg):
        o = orig(cfg)
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        o.add_session_config_entry("session.inter_op.allow_spinning", "0")
        return o
    m.OrtInferSession._init_sess_opts = staticmethod(opts)


def _load_rapid():
    global _rapid, _rapid_err
    if _rapid is not None or _rapid_err is not None:
        return _rapid
    try:
        from rapidocr import LangDet, LangRec, ModelType, OCRVersion, RapidOCR
        _no_spin()
        # Det.limit_*：預設會把短邊放大到 736，卡片標題（高 110）變成 2800×736，一張 1.3 秒；改成長邊縮到 640 只要 0.08 秒
        _rapid = RapidOCR(params={
            "Global.log_level": "critical", "Global.use_cls": False,
            "Det.limit_type": "max", "Det.limit_side_len": 640,
            "EngineConfig.onnxruntime.intra_op_num_threads": THREADS,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Det.ocr_version": OCRVersion.PPOCRV5, "Det.model_type": ModelType.MOBILE, "Det.lang_type": LangDet.CH,
            "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.model_type": ModelType.MOBILE, "Rec.lang_type": LangRec.CH})
    except Exception as e:  # 沒裝、模型下載失敗等：退回 Windows OCR
        _rapid_err = e
        print(f"[warn] RapidOCR 無法使用，改用 Windows OCR（比較不準）：{e}")
    return _rapid


def warmup():
    """偵測/辨識模型要第一次真的讀到字才載入（沒有就下載，約 20 MB）：安裝時先讀一張假的，免得第一次讀大廳才下載"""
    img = np.zeros((80, 320, 3), np.uint8)
    cv2.putText(img, "Lv.12", (20, 58), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3)
    return read_accurate(img)


def is_loaded():
    return _rapid is not None or _rapid_err is not None


def has_accurate():
    return _load_rapid() is not None


def _run(img):
    eng = _load_rapid()
    if eng is None:
        return None
    with _rlock:
        r = eng(np.ascontiguousarray(img))
    return [(_fix(t), b) for t, b in zip(r.txts or (), r.boxes if r.boxes is not None else ()) if t.strip()]


def _fix(t):
    return t.strip().translate(_FIX).replace("手里劍", "手裏劍").replace("沖擊", "衝擊")


def read_accurate(img):
    """RapidOCR 讀每一行；不能用時退回 Windows OCR（放大 1.5 倍）"""
    r = _run(img)
    return read_lines(img, 1.5) if r is None else [t for t, _ in r]


def read_boxes(img):
    """RapidOCR 讀每一行，回傳 [(文字, (x0, y0, x1, y1)), ...]（座標是 img 裡的）；不能用時回傳 []"""
    r = _run(img)
    if r is None:
        return []
    out = []
    for t, b in r:
        b = np.asarray(b)
        x0, y0 = b.min(0)
        x1, y1 = b.max(0)
        out.append((t, (int(x0), int(y0), int(x1), int(y1))))
    return out


def read_text(img):
    """RapidOCR 讀出的字照閱讀順序接成一串（上到下一行一行、同一行左到右）；不能用時退回 Windows OCR。
    read_accurate 的框是照上緣高低排的，一行字被拆成幾個框時順序會亂：飯糰「6/30」拆成「/30」「6」，
    斜線比數字高，接起來變「/306」（2027-01-01 讀不到個位數的飯糰）。要把幾個框接成一串都用這個"""
    r = _run(img)
    if r is None:
        return "".join(read_lines(img, 1.5))
    boxes = []
    for t, b in r:
        b = np.asarray(b)
        boxes.append((t, *b.min(0), *b.max(0)))
    rows = []   # [上緣, 下緣, [(左緣, 字), ...]]：高度是這一行第一個框的
    for t, x0, y0, x1, y1 in sorted(boxes, key=lambda e: (e[2] + e[4]) / 2):
        cy = (y0 + y1) / 2
        # 中線落在那一行的高度裡 = 同一行。行高不跟著加進來的框變大：跨兩行的高框會把上下兩行串成一行
        row = next((w for w in rows if w[0] <= cy <= w[1]), None)
        if row is None:
            rows.append([y0, y1, [(x0, t)]])
        else:
            row[2].append((x0, t))
    return "".join(t for w in sorted(rows, key=lambda w: w[0]) for _, t in sorted(w[2], key=lambda e: e[0]))
