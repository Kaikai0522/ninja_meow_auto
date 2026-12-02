"""
「只紀錄」模式：看使用者自己點了哪裡，才知道選了哪張卡

- 雷電（ADB）：背景跑 `adb shell getevent -lt` 讀觸控座標。程式自己用 `input tap` 點的不會出現在這裡。
- Google Play 遊戲（視窗）：WH_MOUSE_LL 低階滑鼠攔截，只收在遊戲畫面內的左鍵放開。
  程式自己用 PostMessage 點的不經過輸入系統，不會被收到。

兩者都只記「(時間, 截圖座標 x, y)」，存最近 50 筆。
"""
import re
import subprocess
import threading
import time
from collections import deque


class _Base:
    def __init__(self):
        self.taps = deque(maxlen=50)
        self.ok = False      # 有沒有成功開始監聽
        self.error = ""

    def since(self, t0, t1=None):
        t1 = t1 or time.time()
        return [(t, x, y) for t, x, y in list(self.taps) if t0 <= t <= t1]

    def stop(self):
        pass


class AdbTouches(_Base):
    def __init__(self, exe, serial, screen_size):
        super().__init__()
        self.cmd = [exe] + (["-s", serial] if serial else []) + ["shell"]
        self.w, self.h = screen_size
        self.maxes = {}  # 裝置 → (max_x, max_y)
        self.proc = None
        try:
            out = subprocess.run(self.cmd + ["getevent", "-lp"], capture_output=True, text=True, timeout=10,
                                 creationflags=0x08000000).stdout
            dev = None
            for line in out.splitlines():
                m = re.match(r"add device \d+: (\S+)", line)
                if m:
                    dev = m.group(1)
                m = re.search(r"ABS_MT_POSITION_([XY])\s*:.*max (\d+)", line)
                if m and dev:
                    mx = self.maxes.setdefault(dev, [0, 0])
                    mx[0 if m.group(1) == "X" else 1] = int(m.group(2))
            self.proc = subprocess.Popen(self.cmd + ["getevent", "-lt"], stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                         creationflags=0x08000000)
            threading.Thread(target=self._loop, daemon=True).start()
            self.ok = True
        except Exception as e:
            self.error = str(e)

    def _loop(self):
        x = y = None
        down = False
        for line in self.proc.stdout:
            m = re.search(r"(/dev/input/event\d+): (\w+)\s+(\w+)\s+(\w+)", line)
            if not m:
                continue
            dev, typ, code, val = m.groups()
            if code == "ABS_MT_POSITION_X":
                x = (dev, int(val, 16))
            elif code == "ABS_MT_POSITION_Y":
                y = (dev, int(val, 16))
            elif code == "BTN_TOUCH" and val == "DOWN" or code == "ABS_MT_TRACKING_ID" and val != "ffffffff":
                down = True
            elif (code == "BTN_TOUCH" and val == "UP" or code == "ABS_MT_TRACKING_ID" and val == "ffffffff") \
                    and down and x and y:
                down = False
                mx, my = self.maxes.get(dev, [0, 0])
                px = x[1] * self.w / mx if mx else x[1]
                py = y[1] * self.h / my if my else y[1]
                self.taps.append((time.time(), px, py))

    def stop(self):
        if self.proc:
            self.proc.kill()


class WindowClicks(_Base):
    def __init__(self, win):
        """win = auto_skill.Window（用它的 game 視窗與繪圖面大小換算座標）"""
        super().__init__()
        self.win = win
        self.tid = None
        threading.Thread(target=self._loop, daemon=True).start()
        time.sleep(0.2)

    def _loop(self):
        import ctypes
        from ctypes import wintypes as W
        u, k = ctypes.windll.user32, ctypes.windll.kernel32

        class MSLL(ctypes.Structure):
            _fields_ = [("pt", W.POINT), ("mouseData", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                        ("extra", ctypes.c_void_p)]

        LRESULT = ctypes.c_ssize_t
        PROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)
        u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, W.WPARAM, W.LPARAM]
        u.CallNextHookEx.restype = LRESULT

        def hook(code, wp, lp):
            try:
                if code == 0 and wp == 0x0202:  # WM_LBUTTONUP
                    info = ctypes.cast(lp, ctypes.POINTER(MSLL)).contents
                    self._click(info.pt.x, info.pt.y)
            except Exception:
                pass
            return u.CallNextHookEx(None, code, wp, lp)

        self._proc = PROC(hook)
        self.tid = k.GetCurrentThreadId()
        h = u.SetWindowsHookExW(14, self._proc, None, 0)  # WH_MOUSE_LL
        if not h:
            self.error = "SetWindowsHookEx 失敗"
            return
        self.ok = True
        msg = W.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        u.UnhookWindowsHookEx(h)

    def _click(self, sx, sy):
        import ctypes
        from ctypes import wintypes as W
        win = self.win
        g = win.game
        if not g or not win.surf:
            return
        u = ctypes.windll.user32
        p = W.POINT(sx, sy)
        u.ScreenToClient(g, ctypes.byref(p))
        cw, ch = win._client()
        if 0 <= p.x < cw and 0 <= p.y < ch:
            self.taps.append((time.time(), p.x * win.surf[0] / cw, p.y * win.surf[1] / ch))

    def stop(self):
        if self.tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)  # WM_QUIT


def make_watcher(device, screen_size):
    """device = Adb 或 Window 物件"""
    if hasattr(device, "surf"):
        return WindowClicks(device)
    return AdbTouches(device.exe, device.serial, screen_size)
