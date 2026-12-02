"""
忍者喵喵 控制面板：啟動/停止自動選技能、看目前狀態和紀錄、調整設定、打開技能排序選擇器。
設定改了馬上存進 config.json，執行中的自動選技能會自動套用。

用法: 雙擊 start.bat（或 pythonw panel.py）

自動選技能和選擇器都在背景跑（不開主控台視窗），輸出直接顯示在面板裡；關掉面板會一起停掉。
要加新設定：在 SECTIONS（或 ADVANCED）加一列即可（key 就是 config.json 的欄位名）。
外觀：Material 3 深色，左邊導覽列切換「狀態／設定／進階設定」三頁；狀態除了顏色一定要有文字。
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
UI = "Microsoft JhengHei UI"

# ---------- 外觀（Material 3 深色）----------
C = dict(bg="#111318", card="#1D2024", rail="#191C20", muted="#282A2F", hover="#33353A",
         text="#E2E2E9", hint="#C4C6D0", ring="#A8C7FA", sel="#3E4759", sel_fg="#DCE2F9",
         go="#A8C7FA", go_hi="#BCD3FB", go_fg="#062E6F", stop="#FFB4AB", stop_hi="#FFC9C3", stop_fg="#690005",
         run="#8DD5A4", ok="#8DD5A4", err="#FFB4AB", warn="#F5D58A", idle="#8E9099",
         log_bg="#0C0E13", track="#33353A", knob_on="#062E6F", knob_off="#8E9099")
LOG_COLORS = {"pick": "#A8C7FA", "spin": "#FFB68A", "ult": "#D0BCFF", "auto": "#8DD5A4", "card": "#7FD3E6",
              "new": "#7FD3E6", "sys": "#F5D58A", "warn": C["warn"], "通知": C["err"], "stat": C["hint"],
              "init": C["hint"], "win": C["hint"], "cfg": C["hint"]}
CARD_R, CHIP_R, PILL = 16, 8, 999   # 圓角：卡片、單選小方塊、膠囊形（按鈕/開關/數字）
PAD, GAP = (20, 16), 12             # 卡片內距、卡片間距

# 每一列：(種類, config 欄位, 顯示文字, 預設值, 其他參數, 說明)
#   check：開關；choice：單選（opts = [(值, 文字), ...]）；num：數字（lo, hi, step）
SECTIONS = [
    ("遊戲", [
        ("choice", "device", "在哪裡玩", "adb",
         {"opts": [("adb", "雷電模擬器"), ("window", "Google Play 遊戲")]},
         "Google Play 遊戲可以被其他視窗蓋住，但不能最小化。"),
    ]),
    ("自動操作", [
        ("check", "auto_pick", "自動選技能卡", True, None, "照你的技能排序挑分數最高的。"),
        ("check", "auto_confirm", "自動跳過Boss轉盤", True, None, ""),
        ("check", "auto_ult", "自動放角色技能", True, None, ""),
        ("check", "auto_advance", "3星自動進下一關", False, None, "沒3星或任務失敗會停手並通知你。"),
    ]),
    ("角色技能時機", [
        ("choice", "ult_slot", "看技能欄第幾格（由上往下）", 2, {"opts": [(i, str(i)) for i in range(1, 6)]},
         "選射程短的技能，它一出手（變灰）就代表怪靠近了。"),
        ("num", "ult_streak", "連續幾張變灰才放", 2, {"lo": 1, "hi": 5, "step": 1}, ""),
        ("num", "ult_cooldown", "兩次至少隔幾秒", 5, {"lo": 1, "hi": 120, "step": 1}, ""),
    ]),
    ("選卡", [
        ("choice", "fallback", "三張都沒分數時選", "left",
         {"opts": [("left", "左邊"), ("middle", "中間"), ("right", "右邊")]}, ""),
    ]),
]
ADVANCED = [
    ("num", "ult_cd_th", "技能格變灰門檻", 0.3, {"lo": 0.05, "hi": 0.95, "step": 0.05}, "可用時約0.02"),
    ("num", "ult_ring", "頭像光環門檻", 0.25, {"lo": 0.05, "hi": 0.9, "step": 0.05}, "可以放時約0.6~0.7"),
    ("num", "ult_lit_min", "畫面亮度門檻", 0.2, {"lo": 0.05, "hi": 0.5, "step": 0.05}, "畫面變暗時不放技能"),
    ("num", "card_taps", "雷電技能卡點幾下", 2, {"lo": 1, "hi": 4, "step": 1}, ""),
    ("num", "result_wait", "結算畫面先等幾秒", 6, {"lo": 1, "hi": 30, "step": 1}, ""),
]
STATS = (("pick", "選卡"), ("spin", "轉盤"), ("ult", "角色技能"), ("clear", "3星通關"))
SCALE = 1.0  # 顯示縮放（Panel 啟動時量）


def d(n):
    """把「100% 縮放時的像素」換成實際像素；Tk 的字會跟著縮放，但數字邊距不會"""
    return max(1, int(round(n * SCALE))) if n else 0


def load_cfg():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def save_keys(values):
    """只改指定的欄位；每次都重讀檔案，不會蓋掉選擇器寫進去的卡片分數"""
    cfg = load_cfg()
    cfg.update(values)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG)  # 一次換掉，執行中的程式不會讀到寫一半的檔案


def python_exe():
    """面板用 pythonw 開；子程式用 python.exe（搭配 CREATE_NO_WINDOW 一樣不會跳視窗）才拿得到輸出"""
    exe = Path(sys.executable)
    return str(exe.with_name("python" + exe.suffix)) if exe.stem.lower() == "pythonw" else str(exe)


def mono():
    fam = set(tkfont.families())
    return next((f for f in ("Cascadia Mono", "Consolas") if f in fam), UI)


def dark_titlebar(win):
    """Windows 10/11 的標題列也改成深色（舊版 Windows 沒這功能就算了）"""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE（新/舊編號）
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                break
    except Exception:
        pass


# ---------- 元件 ----------
def rrect(cv, x0, y0, x1, y1, r, fill="", outline="", width=1):
    """圓角矩形（r 會自動限制在高度/寬度的一半，所以 PILL = 膠囊形）"""
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    if outline:  # 外框（鍵盤焦點）：平滑多邊形
        p = [x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r,
             x1, y1 - r, x1, y1, x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r,
             x0, y1 - r, x0, y0 + r, x0, y0 + r, x0, y0]
        cv.create_polygon(p, smooth=True, fill=fill, outline=outline, width=width)
        return
    # 填色：四個圓 + 兩個矩形，角最圓
    for cx, cy in ((x0, y0), (x1 - 2 * r, y0), (x0, y1 - 2 * r), (x1 - 2 * r, y1 - 2 * r)):
        cv.create_oval(cx, cy, cx + 2 * r, cy + 2 * r, fill=fill, outline=fill)
    cv.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline=fill)
    cv.create_rectangle(x0, y0 + r, x1, y1 - r, fill=fill, outline=fill)


class Box(tk.Frame):
    """圓角卡片：背後一張畫布畫底，內容放在 .inner（大小自動跟著內容）"""

    def __init__(self, parent, fill=None, pad=PAD, r=CARD_R):
        pbg = parent.cget("bg")
        super().__init__(parent, bg=pbg)
        self.fill, self.r = fill or C["card"], d(r)
        self.cv = tk.Canvas(self, bg=pbg, highlightthickness=0, bd=0)
        self.cv.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner = tk.Frame(self, bg=self.fill)
        self.inner.pack(fill="both", expand=True, padx=d(pad[0]), pady=d(pad[1]))
        self.cv.bind("<Configure>", self._draw)

    def _draw(self, _=None):
        self.cv.delete("all")
        rrect(self.cv, 0, 0, self.winfo_width() - 1, self.winfo_height() - 1, self.r, fill=self.fill)


BTN_COLORS = {  # (底色, 滑過底色, 文字)；底色 None = 平常不畫底
    "go": (C["go"], C["go_hi"], C["go_fg"]),
    "stop": (C["stop"], C["stop_hi"], C["stop_fg"]),
    "ghost": (C["muted"], C["hover"], C["text"]),
    "chip": (C["muted"], C["hover"], C["hint"]),
    "chip_on": (C["sel"], C["sel"], C["sel_fg"]),
    "nav": (None, C["hover"], C["hint"]),
    "nav_on": (C["sel"], C["sel"], C["sel_fg"]),
    "link": (None, None, C["hint"]),
}


class Btn(tk.Canvas):
    """按鈕：滑過變色、手指游標、Tab 選到有外框、空白鍵/Enter 可按"""

    def __init__(self, parent, text, kind, command, font=None, padx=16, pady=7, r=PILL, width=None, anchor="c"):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self.text, self.kind, self.cmd, self.anchor = text, kind, command, anchor
        self.font = tkfont.Font(font=font or (UI, 10))
        self.padx, self.pady, self.minw, self.r = d(padx), d(pady), width and d(width), d(r)
        self.hover = self.focus = False
        for ev, fn in (("<Enter>", lambda e: self._set(hover=True)), ("<Leave>", lambda e: self._set(hover=False)),
                       ("<ButtonRelease-1>", self._click), ("<space>", lambda e: self.cmd()),
                       ("<Return>", lambda e: self.cmd()), ("<FocusIn>", lambda e: self._set(focus=True)),
                       ("<FocusOut>", lambda e: self._set(focus=False))):
            self.bind(ev, fn)
        self.set(text, kind)

    def _click(self, e):
        if 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self.cmd()

    def _set(self, **kw):
        self.__dict__.update(kw)
        self.draw()

    def set(self, text=None, kind=None):
        self.text, self.kind = text or self.text, kind or self.kind
        m = d(3)
        w = max(self.font.measure(self.text) + 2 * self.padx, self.minw or 0)
        self.configure(width=w + 2 * m, height=self.font.metrics("linespace") + 2 * self.pady + 2 * m)
        self.draw()

    def draw(self):
        self.delete("all")
        W, H, m = int(self.cget("width")), int(self.cget("height")), d(3)
        x0, y0, x1, y1 = m, m, W - m - 1, H - m - 1
        bg, hi, fg = BTN_COLORS[self.kind]
        fill = hi if self.hover and hi else bg
        if self.focus:
            rrect(self, 1, 1, W - 2, H - 2, self.r + m, outline=C["ring"], width=d(1.5))
        if fill:
            rrect(self, x0, y0, x1, y1, self.r, fill=fill)
        if self.kind == "link" and self.hover:
            fg = C["text"]
        x = (x0 + x1) / 2 if self.anchor == "c" else x0 + self.padx
        self.create_text(x, (y0 + y1) / 2, text=self.text, fill=fg, font=self.font,
                         anchor="center" if self.anchor == "c" else "w")


class Panel(tk.Tk):
    def __init__(self):
        try:  # Windows 有開顯示縮放時，不設這個字會糊
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        super().__init__()
        global SCALE
        SCALE = self.winfo_fpixels("1i") / 96
        self.title("忍者喵喵 自動選技能")
        self.configure(bg=C["bg"])
        self.option_add("*Font", (UI, 10))
        self.mono = mono()
        self.proc = None            # 自動選技能
        self.stopping = False       # 是使用者按停止的（不算出錯）
        self.started = None
        self.helpers = []           # 選擇器等其他背景程式（關面板時一起停）
        self.lines = queue.Queue()
        self.counts = {k: 0 for k, _ in STATS}
        self.last_line, self.repeat = None, 0
        self.cfg = load_cfg()
        style = ttk.Style(self)  # ttk 只拿來畫深色捲軸（Windows 原生捲軸改不了顏色）
        style.theme_use("clam")
        style.configure("Log.Vertical.TScrollbar", troughcolor=C["log_bg"], background=C["muted"],
                        bordercolor=C["log_bg"], lightcolor=C["muted"], darkcolor=C["muted"],
                        arrowcolor=C["hint"], gripcount=0, arrowsize=d(10))
        style.map("Log.Vertical.TScrollbar", background=[("active", C["hover"])])
        self._layout()
        dark_titlebar(self)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(100, self._poll)
        self._fit_screen()

    # ---------- 版面 ----------
    def _layout(self):
        """左邊導覽列（開始/停止 + 三頁 + 技能排序），右邊是目前那一頁"""
        g = d(GAP)
        rail = tk.Frame(self, bg=C["rail"], padx=d(14), pady=d(18))
        rail.pack(side="left", fill="y")
        tk.Label(rail, text="忍者喵喵", bg=C["rail"], fg=C["text"], font=(UI, 15, "bold")).pack(anchor="w", padx=d(6))
        tk.Label(rail, text="自動選技能", bg=C["rail"], fg=C["hint"], font=(UI, 9)).pack(anchor="w", padx=d(6))
        self.run_btn = Btn(rail, "▶  開始", "go", self._toggle_run, font=(UI, 12, "bold"), padx=22, pady=12,
                           r=16, width=150)
        self.run_btn.pack(anchor="w", pady=(d(20), d(22)))
        main = tk.Frame(self, bg=C["bg"], padx=d(24), pady=d(20))
        main.pack(side="left", fill="both", expand=True)
        self.page, self.nav = {}, {}
        for name in ("狀態", "設定", "進階設定"):
            self.nav[name] = Btn(rail, name, "nav", lambda n=name: self.show_page(n), padx=18, pady=8, width=150,
                                 anchor="w")
            self.nav[name].pack(anchor="w", pady=(0, d(4)))
            self.page[name] = p = tk.Frame(main, bg=C["bg"])
            tk.Label(p, text=name, bg=C["bg"], fg=C["text"], font=(UI, 18)).pack(anchor="w", pady=(0, g))
        Btn(rail, "⇅  技能排序", "ghost", self._open_picker, padx=16, pady=8, width=150).pack(side="bottom", anchor="w")

        # 狀態：目前在做什麼 + 計數 + 紀錄
        box = Box(self.page["狀態"])
        box.pack(fill="x", pady=(0, g))
        self._status_head(box.inner)
        self._stats(box.inner).pack(fill="x", pady=(d(12), 0))
        self._log(self.page["狀態"]).pack(fill="both", expand=True)

        # 設定：兩欄
        cols = tk.Frame(self.page["設定"], bg=C["bg"])
        cols.pack(fill="x")
        for i, part in enumerate((SECTIONS[:2], SECTIONS[2:])):
            col = tk.Frame(cols, bg=C["bg"])
            col.pack(side="left", fill="both", expand=True, padx=(0 if i == 0 else g, 0), anchor="n")
            for title, rows in part:
                self._section(col, title, rows).pack(fill="x", pady=(0, g))
        self.saved = tk.Label(self.page["設定"], text="設定改了會馬上存檔、馬上套用", bg=C["bg"], fg=C["hint"],
                              font=(UI, 9))
        self.saved.pack(anchor="w")

        # 進階設定
        adv = self.page["進階設定"]
        tk.Label(adv, text="辨識門檻；不確定就不要動。", bg=C["bg"], fg=C["hint"]).pack(anchor="w", pady=(0, g))
        box = Box(adv)
        box.pack(fill="x")
        for row in ADVANCED:
            self._row(box.inner, *row)
        self.show_page("狀態")

    def show_page(self, name):
        for n, p in self.page.items():
            p.pack_forget()
            self.nav[n].set(kind="nav_on" if n == name else "nav")
        self.page[name].pack(fill="both", expand=True)

    def _fit_screen(self):
        """視窗大小取三頁裡最大的；高度不超過螢幕工作區（扣掉工作列），放在正中間"""
        w = h = 0
        for name in self.page:
            self.show_page(name)
            self.update_idletasks()
            w, h = max(w, self.winfo_reqwidth()), max(h, self.winfo_reqheight())
        self.show_page("狀態")
        x0, y0, x1, y1 = 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):  # SPI_GETWORKAREA
                x0, y0, x1, y1 = r.left, r.top, r.right, r.bottom
        except Exception:
            pass
        h = min(h, y1 - y0 - d(48))  # 扣掉標題列
        self.geometry(f"{w}x{h}+{x0 + max(0, (x1 - x0 - w) // 2)}+{y0 + max(0, (y1 - y0 - h - d(32)) // 2)}")
        self.minsize(min(w, d(900)), min(h, d(560)))

    # ---------- 區塊 ----------
    def _section(self, parent, title, rows):
        box = Box(parent)
        tk.Label(box.inner, text=title, bg=C["card"], fg=C["hint"], font=(UI, 9, "bold")).pack(anchor="w", pady=(0, d(4)))
        for row in rows:
            self._row(box.inner, *row)
        return box

    def _row(self, box, kind, key, label, default, extra, hint):
        value, extra = self.cfg.get(key, default), extra or {}
        bg = box.cget("bg")
        row = tk.Frame(box, bg=bg)
        row.pack(fill="x", pady=d(4))
        if kind == "check":
            line = tk.Frame(row, bg=bg)
            line.pack(fill="x")
            self._switch(line, label, bool(value), lambda on: self._save(key, on))
        elif kind == "choice":
            tk.Label(row, text=label, bg=bg, fg=C["text"]).pack(anchor="w")
            self._chips(row, extra["opts"], value, lambda val: self._save(key, val))
        else:  # num
            tk.Label(row, text=label, bg=bg, fg=C["text"]).pack(side="left")
            self._stepper(row, key, value, extra)
            if hint:
                tk.Label(row, text=hint, bg=bg, fg=C["hint"], font=(UI, 9)).pack(side="right", padx=d(10))
                hint = ""
        if hint:
            tk.Label(row, text=hint, bg=bg, fg=C["hint"], font=(UI, 9), wraplength="3.2i",
                     justify="left").pack(anchor="w", pady=(d(2), 0))

    def _switch(self, row, label, on, changed):
        """開關：點文字、點滑塊、Tab 選到後按空白鍵都能切換"""
        bg = row.cget("bg")
        fh = tkfont.Font(font=(UI, 10)).metrics("linespace")
        w, h, pad, ring = int(fh * 1.9), int(fh * 1.05), d(3), d(1.5)
        cv = tk.Canvas(row, width=w + 2 * pad, height=h + 2 * pad, bg=bg, highlightthickness=0,
                       cursor="hand2", takefocus=1)
        lab = tk.Label(row, text=label, bg=bg, fg=C["text"], cursor="hand2")
        lab.pack(side="left")
        cv.pack(side="right")
        st = {"on": on, "focus": False, "hover": False}

        def draw():
            cv.delete("all")
            if st["focus"]:
                rrect(cv, ring / 2, ring / 2, w + 2 * pad - ring / 2, h + 2 * pad - ring / 2, PILL,
                      outline=C["ring"], width=ring)
            col = (C["go_hi"] if st["hover"] else C["go"]) if st["on"] else (C["hover"] if st["hover"] else C["track"])
            rrect(cv, pad, pad, pad + w, pad + h, PILL, fill=col)
            x, r = pad + (w - h / 2 if st["on"] else h / 2), h / 2 - d(4)
            knob = C["knob_on"] if st["on"] else C["knob_off"]
            cv.create_oval(x - r, pad + h / 2 - r, x + r, pad + h / 2 + r, fill=knob, outline=knob)

        def toggle(_=None):
            st["on"] = not st["on"]
            draw()
            changed(st["on"])

        def setv(k, v):
            st[k] = v
            draw()
        for wdg in (cv, lab):
            wdg.bind("<Button-1>", toggle)
            wdg.bind("<Enter>", lambda e: setv("hover", True))
            wdg.bind("<Leave>", lambda e: setv("hover", False))
        cv.bind("<space>", toggle)
        cv.bind("<Return>", toggle)
        cv.bind("<FocusIn>", lambda e: setv("focus", True))
        cv.bind("<FocusOut>", lambda e: setv("focus", False))
        draw()

    def _chips(self, row, opts, value, changed):
        """單選：一排小方塊，選到的變色並打勾"""
        frame = tk.Frame(row, bg=row.cget("bg"))
        frame.pack(anchor="w", pady=(d(4), 0))
        cur = {"v": str(value)}
        chips = []

        def pick(val):
            cur["v"] = str(val)
            paint()
            changed(val)

        def paint():
            for b, val, text in chips:
                on = str(val) == cur["v"]
                b.set(("✓ " if on else "") + text, "chip_on" if on else "chip")
        for val, text in opts:
            b = Btn(frame, text, "chip", lambda v=val: pick(v), padx=12, pady=4, r=CHIP_R)
            b.minw = b.font.measure("✓ " + text) + 2 * b.padx  # 寬度以有打勾為準，換選項時不會跳動
            b.pack(side="left", padx=(0, d(4)))
            chips.append((b, val, text))
        paint()

    def _stepper(self, row, key, value, extra):
        """數字：（−  數值  ＋）；也可以直接打字（Enter 或離開就存）、上下鍵調整"""
        is_int = isinstance(extra["step"], int)
        v = tk.StringVar(value=str(value))
        box = Box(row, fill=C["muted"], pad=(8, 2), r=PILL)
        box.pack(side="right")
        f = box.inner

        def step(dlt):
            try:
                x = float(v.get())
            except ValueError:
                x = extra["lo"]
            v.set(str(x + dlt * extra["step"]))
            self._save_num(key, v, extra, is_int)

        def btn(text, dlt):
            b = tk.Label(f, text=text, bg=C["muted"], fg=C["hint"], cursor="hand2", width=2, font=(UI, 11))
            b.bind("<Button-1>", lambda e: step(dlt))
            b.bind("<Enter>", lambda e: b.configure(bg=C["hover"], fg=C["text"]))
            b.bind("<Leave>", lambda e: b.configure(bg=C["muted"], fg=C["hint"]))
            return b
        btn("−", -1).pack(side="left")
        ent = tk.Entry(f, textvariable=v, width=5, justify="center", relief="flat", bd=0, bg=C["muted"],
                       fg=C["text"], insertbackground=C["text"], font=(self.mono, 10), highlightthickness=d(1),
                       highlightcolor=C["ring"], highlightbackground=C["muted"])
        ent.pack(side="left", fill="y", ipady=d(3))
        btn("+", 1).pack(side="left")
        for ev in ("<FocusOut>", "<Return>"):
            ent.bind(ev, lambda e: self._save_num(key, v, extra, is_int))
        ent.bind("<Up>", lambda e: step(1))
        ent.bind("<Down>", lambda e: step(-1))

    def _status_head(self, f):
        line = tk.Frame(f, bg=C["card"])
        line.pack(fill="x")
        self.dot = tk.Canvas(line, width=d(10), height=d(10), bg=C["card"], highlightthickness=0)
        self.dot.pack(side="left")
        self.state = tk.Label(line, text="已停止", bg=C["card"], fg=C["text"], font=(UI, 13, "bold"))
        self.state.pack(side="left", padx=(d(8), 0))
        self.clock = tk.Label(line, text="", bg=C["card"], fg=C["hint"], font=(self.mono, 10))
        self.clock.pack(side="right")
        self.now = tk.Label(f, text="按「開始」啟動自動選技能", bg=C["card"], fg=C["hint"], anchor="w")
        self.now.pack(fill="x", pady=(d(6), 0))
        self._paint_dot(C["idle"])

    def _stats(self, parent):
        frame = tk.Frame(parent, bg=C["card"])
        self.stat_labels = {}
        for i, (key, name) in enumerate(STATS):
            frame.columnconfigure(i, weight=1, uniform="stat")
            t = Box(frame, fill=C["muted"], pad=(12, 6), r=10)
            t.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else d(8), 0))
            n = tk.Label(t.inner, text="0", bg=C["muted"], fg=C["text"], font=(UI, 18, "bold"), anchor="w")
            n.pack(fill="x")
            tk.Label(t.inner, text=name, bg=C["muted"], fg=C["hint"], font=(UI, 9), anchor="w").pack(fill="x")
            self.stat_labels[key] = n
        return frame

    def _log(self, parent):
        box = Box(parent, fill=C["log_bg"], pad=(14, 10))
        f = box.inner
        head = tk.Frame(f, bg=C["log_bg"])
        head.pack(fill="x", pady=(0, d(6)))
        tk.Label(head, text="紀錄", bg=C["log_bg"], fg=C["hint"], font=(UI, 9, "bold")).pack(side="left")
        Btn(head, "清除", "link", self._clear_log, font=(UI, 9), padx=4, pady=0).pack(side="right")
        self.log = tk.Text(f, bg=C["log_bg"], fg=C["text"], insertbackground=C["text"], relief="flat", bd=0,
                           wrap="char", font=(UI, 9), width=56, height=14, state="disabled", spacing1=d(2),
                           selectbackground=C["hover"], cursor="arrow")
        sb = ttk.Scrollbar(f, command=self.log.yview, style="Log.Vertical.TScrollbar")
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        for tag, color in LOG_COLORS.items():
            self.log.tag_configure(tag, foreground=color)
        return box

    def _paint_dot(self, color):
        self.dot.delete("all")
        n = int(self.dot.cget("width"))
        self.dot.create_oval(0, 0, n - 1, n - 1, fill=color, outline=color)

    # ---------- 設定 ----------
    def _save_num(self, key, var, extra, is_int):
        try:
            x = float(var.get())
        except ValueError:
            return self._flash(f"「{var.get()}」不是數字", error=True)
        x = min(max(x, extra["lo"]), extra["hi"])
        x = int(round(x)) if is_int else round(x, 3)
        var.set(str(x))
        self._save(key, x)

    def _save(self, key, value):
        try:
            if load_cfg().get(key) == value:
                return
            save_keys({key: value})
            self._flash(f"✓ 已儲存  {time.strftime('%H:%M:%S')}")
        except Exception as e:
            self._flash(f"儲存失敗：{e}", error=True)

    def _flash(self, msg, error=False):
        self.saved.configure(text=msg, fg=C["err"] if error else C["ok"])

    # ---------- 背景程式 ----------
    def _spawn(self, *args, capture=False):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        out = subprocess.PIPE if capture else subprocess.DEVNULL
        return subprocess.Popen([python_exe(), "-u", *args], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)

    def _toggle_run(self):
        if self.proc and self.proc.poll() is None:
            self._append("[sys ] 停止中…")
            self.stopping = True
            self.proc.terminate()
            return
        self.counts = dict.fromkeys(self.counts, 0)
        self._refresh_counts()
        self.stopping = False
        self.proc = self._spawn("auto_skill.py", capture=True)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self._append(f"[sys ] {time.strftime('%H:%M:%S')} 開始")
        self._set_running(True)
        self.show_page("狀態")

    def _reader(self, proc):
        for raw in proc.stdout:
            self.lines.put(raw.decode("utf-8", "replace").rstrip())
        self.lines.put(("exit", proc.wait()))

    def _open_picker(self):
        self.helpers = [p for p in self.helpers if p.poll() is None]
        self.helpers.append(self._spawn("picker.py"))  # 已經開著的話，它會只開瀏覽器然後自己結束
        self._flash("已開啟技能排序（瀏覽器）")

    def _set_running(self, on, error=None):
        self.run_btn.set("■  停止" if on else "▶  開始", "stop" if on else "go")
        if on:
            self.started = time.time()
            self._paint_dot(C["run"])
            self.state.configure(text="執行中", fg=C["text"])
            self.now.configure(text="啟動中…", fg=C["hint"])
        elif error:
            self._paint_dot(C["err"])
            self.state.configure(text="意外停止", fg=C["err"])
            self.now.configure(text=error, fg=C["err"])
        else:
            self._paint_dot(C["idle"])
            self.state.configure(text="已停止", fg=C["text"])
            self.now.configure(text="按「開始」再跑一次", fg=C["hint"])
        if not on:
            self.started = None

    def _poll(self):
        try:
            while True:
                line = self.lines.get_nowait()
                if isinstance(line, tuple):  # 程式結束
                    code = line[1]
                    self._append(f"[sys ] {time.strftime('%H:%M:%S')} 已停止")
                    err = None if self.stopping or code == 0 else f"程式結束（代碼 {code}），原因看紀錄"
                    self._set_running(False, err)
                    continue
                self._handle(line)
        except queue.Empty:
            pass
        if self.started:
            s = int(time.time() - self.started)
            self.clock.configure(text=f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")
        self.after(100, self._poll)

    def _handle(self, line):
        m = re.match(r"\[(\S+?)\s*\]\s*(.*)", line)
        tag, msg = (m.group(1), m.group(2)) if m else ("", line)
        if tag in ("pick", "spin", "ult"):
            self.counts[tag] += 1
        if tag == "auto" and "3 星通關" in msg:
            self.counts["clear"] += 1
        self._refresh_counts()
        if tag == "pick":  # 原始紀錄很長（含分數和卡片 id），只留三張卡名和選了哪張
            names = re.findall(r"'([^'(]+)\([\d.]+\)", msg)
            chosen = re.search(r"→ 選 ([^\[\s]+)", msg)
            if names and chosen:
                line = f"[pick] {' / '.join(names)}  →  {chosen.group(1)}"
        now = {"pick": "選了技能卡 → " + msg.split("選 ")[-1].split("[")[0] if "選 " in msg else msg,
               "spin": "按了轉盤跳過", "ult": "放了角色技能"}.get(tag, msg)
        if tag in ("stat", "auto", "pick", "spin", "ult", "通知", "warn") and now:
            fg = C["err"] if tag == "通知" else C["warn"] if tag == "warn" else C["hint"]
            self.now.configure(text=("⚠ " if fg != C["hint"] else "") + now, fg=fg)
        self._append(line, tag)

    def _refresh_counts(self):
        for k, lab in self.stat_labels.items():
            lab.configure(text=str(self.counts[k]))

    def _append(self, line, tag=None):
        tag = tag or (re.match(r"\[(\S+?)\s*\]", line) or [None, None])[1]
        self.log.configure(state="normal")
        if line == self.last_line:  # 一樣的訊息（例如找不到視窗）不要洗版，改成計次
            self.repeat += 1
            self.log.delete("end-2l", "end-1c")
            line = f"{line}  ×{self.repeat}"
        else:
            self.last_line, self.repeat = line, 1
        self.log.insert("end", line + "\n", tag if tag in LOG_COLORS else ())
        if int(self.log.index("end-1c").split(".")[0]) > 1500:
            self.log.delete("1.0", "500.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.last_line, self.repeat = None, 0

    def _close(self):
        for p in [self.proc, *self.helpers]:
            if p and p.poll() is None:
                p.terminate()
        self.destroy()


if __name__ == "__main__":
    Panel().mainloop()
