"""截圖縮放成寬 1440（BASE_W）：所有座標、樣板都以這個寬度為基準。每個模組都用這一份，不要自己另外縮放。

放大用 INTER_CUBIC：遊戲視窗比 1440 窄時（橫的 1080p 螢幕最大只有 560 寬）字要放大才讀，
以前用 INTER_AREA 放大會糊掉，604 寬的「點擊螢幕繼續」讀成「點擊萤幕繼」，看廣告一直等到逾時（2026-12-26）。
縮小用 INTER_AREA。實測數字見 docs/dev/device.md 的「視窗大小和畫質」。
"""
import cv2

BASE_W = 1440


def scaled(raw):
    """截圖縮放成寬 1440；本來就是就直接回傳"""
    w = raw.shape[1]
    if w == BASE_W:
        return raw
    k = BASE_W / w
    return cv2.resize(raw, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
