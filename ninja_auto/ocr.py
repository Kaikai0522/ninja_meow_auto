"""Windows 內建 OCR（繁體中文 zh-Hant-TW），讀技能卡上的文字"""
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
    """回傳辨識到的每一行文字（中文字之間的空白會被去掉）"""
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    with _lock:
        lines = asyncio.run(_recognize(img))
    return [l.replace(" ", "") for l in lines if l.strip()]
