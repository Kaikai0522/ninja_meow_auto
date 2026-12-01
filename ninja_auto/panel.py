"""
忍者喵喵 控制面板：設定自動化選項（改了馬上存進 config.json，執行中的自動選技能會自動套用），
並可以從這裡啟動自動選技能、打開技能排序選擇器。

用法: python panel.py   （或雙擊 控制面板.bat）

要加新功能：在 SECTIONS 加一個區塊／一列設定即可（key 就是 config.json 的欄位名）。
"""
import json
import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
FONT = ("Microsoft JhengHei", 11)

# 每一列：(種類, config 欄位, 顯示文字, 預設值, 其他參數, 說明)
#   check：勾選框；choice：單選（opts = [(值, 文字), ...]）；num：數字（lo, hi, step）
SECTIONS = [  # 前兩個放左欄，其餘放右欄
    ("自動通關", [
        ("check", "auto_advance", "打完自動進下一關", False, None,
         "拿到3星才會按確認→進入關門；沒3星會停手通知你。"),
    ]),
    ("角色技能", [
        ("check", "auto_ult", "自動放角色技能", True, None,
         "指定的技能格開始冷卻（變灰）= 怪到近處了，就按右下角色頭像。"),
        ("choice", "ult_slot", "看技能欄第幾格", 2,
         {"opts": [(i, str(i)) for i in range(1, 6)]},
         "由上往下數（1＝最上面）。選一個射程短的技能（例如月光線），它一出手就代表怪靠近了。"),
        ("num", "ult_streak", "連續幾張變灰才放", 2, {"lo": 1, "hi": 5, "step": 1},
         "數字越小放得越快；越大越不容易誤放（每張約0.5秒）。"),
        ("num", "ult_cooldown", "兩次之間至少隔幾秒", 5, {"lo": 1, "hi": 120, "step": 1}, ""),
    ]),
    ("選技能卡", [
        ("check", "auto_pick", "自動點技能卡", True, None, "關掉 = 只紀錄出現了哪些卡，由你自己選。"),
        ("check", "auto_confirm", "自動按 Boss 轉盤的跳過/確認", True, None, ""),
        ("choice", "fallback", "三張都沒有分數時選", "left",
         {"opts": [("left", "左邊"), ("middle", "中間"), ("right", "右邊")]}, ""),
    ]),
    ("進階（不確定就不要動）", [
        ("num", "ult_cd_th", "技能格變灰比例門檻", 0.3, {"lo": 0.05, "hi": 0.95, "step": 0.05},
         "變灰比例 ≥ 這個值才算在冷卻（可用時約 0.02）。"),
        ("num", "ult_ring", "角色頭像光環門檻", 0.25, {"lo": 0.05, "hi": 0.9, "step": 0.05},
         "光環比例 ≥ 這個值才算可以放（亮著時約 0.6~0.7）。"),
        ("num", "ult_lit_min", "畫面亮度門檻", 0.2, {"lo": 0.05, "hi": 0.5, "step": 0.05},
         "右上快轉按鈕的白色比例；低於這個值 = 畫面變暗（WARNING、選卡淡出），不放技能。"),
        ("num", "card_taps", "技能卡點幾下", 2, {"lo": 1, "hi": 4, "step": 1}, "第一下常常沒吃到，所以預設點兩下。"),
        ("num", "result_wait", "結算畫面先等幾秒", 6, {"lo": 1, "hi": 30, "step": 1}, ""),
    ]),
]


def load_cfg():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def save_keys(values):
    """只改指定的欄位；每次都重讀檔案，不會蓋掉選擇器寫進去的卡片分數"""
    cfg = load_cfg()
    cfg.update(values)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG)  # 一次換掉，執行中的程式不會讀到寫一半的檔案


class Panel(tk.Tk):
    def __init__(self):
        try:  # Windows 有開顯示縮放時，不設這個字會糊
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        super().__init__()
        self.title("忍者喵喵 控制面板")
        self.option_add("*Font", FONT)
        style = ttk.Style(self)
        for w in ("TLabel", "TCheckbutton", "TRadiobutton", "TButton", "TLabelframe.Label"):
            style.configure(w, font=FONT)
        style.configure("Hint.TLabel", foreground="#666", font=("Microsoft JhengHei", 9))
        style.configure("Big.TButton", font=("Microsoft JhengHei", 12, "bold"), padding=8)
        self.vars, self.pending = {}, None
        cfg = load_cfg()

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        tools = ttk.Frame(outer)
        tools.pack(fill="x", pady=(0, 10))
        ttk.Button(tools, text="▶ 啟動自動選技能", style="Big.TButton",
                   command=lambda: self.launch("忍者喵喵 自動選技能", "auto_skill.py", after="auto_skill.py --stats")
                   ).pack(side="left", expand=True, fill="x", padx=(0, 6))
        ttk.Button(tools, text="⇅ 設定技能排序", style="Big.TButton",
                   command=lambda: self.launch("忍者喵喵 技能排序選擇器", "picker.py")
                   ).pack(side="left", expand=True, fill="x")

        cols = ttk.Frame(outer)
        cols.pack(fill="both", expand=True)
        left, right = ttk.Frame(cols), ttk.Frame(cols)
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))
        right.pack(side="left", fill="both", expand=True, padx=(6, 0))
        for n, (title, rows) in enumerate(SECTIONS):
            box = ttk.LabelFrame(left if n < 2 else right, text=title, padding=(12, 6))
            box.pack(fill="x", pady=5)
            for kind, key, label, default, extra, hint in rows:
                self.add_row(box, kind, key, label, cfg.get(key, default), extra or {}, hint)

        self.status = ttk.Label(outer, text="改了會馬上存檔，執行中的自動選技能會自動套用。", style="Hint.TLabel")
        self.status.pack(anchor="w", pady=(8, 0))

    def add_row(self, box, kind, key, label, value, extra, hint):
        row = ttk.Frame(box)
        row.pack(fill="x", pady=3)
        if kind == "check":
            v = tk.BooleanVar(value=bool(value))
            ttk.Checkbutton(row, text=label, variable=v, command=lambda: self.save(key, v.get())).pack(anchor="w")
        elif kind == "choice":
            v = tk.Variable(value=value)
            ttk.Label(row, text=label).pack(anchor="w")
            opts = ttk.Frame(row)
            opts.pack(anchor="w", padx=(18, 0))
            for val, text in extra["opts"]:
                ttk.Radiobutton(opts, text=text, value=val, variable=v,
                                command=lambda val=val: self.save(key, val)).pack(side="left", padx=(0, 12))
            v.set(value)
        else:  # num
            is_int = isinstance(extra["step"], int)
            v = tk.StringVar(value=str(value))
            line = ttk.Frame(row)
            line.pack(anchor="w")
            ttk.Label(line, text=label).pack(side="left")
            sp = ttk.Spinbox(line, from_=extra["lo"], to=extra["hi"], increment=extra["step"], width=6,
                             textvariable=v, command=lambda: self.save_num(key, v, extra, is_int))
            sp.pack(side="left", padx=8)
            sp.bind("<FocusOut>", lambda e: self.save_num(key, v, extra, is_int))
            sp.bind("<Return>", lambda e: self.save_num(key, v, extra, is_int))
        if hint:
            ttk.Label(row, text=hint, style="Hint.TLabel", wraplength="3.3i", justify="left").pack(anchor="w", padx=(18, 0))
        self.vars[key] = v

    def save_num(self, key, var, extra, is_int):
        try:
            x = float(var.get())
        except ValueError:
            return self.flash(f"「{var.get()}」不是數字", error=True)
        x = min(max(x, extra["lo"]), extra["hi"])
        x = int(round(x)) if is_int else round(x, 3)
        var.set(str(x))
        self.save(key, x)

    def save(self, key, value):
        try:
            if load_cfg().get(key) == value:
                return
            save_keys({key: value})
            self.flash(f"✓ 已儲存 {time.strftime('%H:%M:%S')}：執行中的自動選技能會自動套用")
        except Exception as e:
            self.flash(f"儲存失敗：{e}", error=True)

    def flash(self, msg, error=False):
        self.status.configure(text=msg, foreground="#c62828" if error else "#2e7d32")

    def launch(self, title, script, after=None):
        """開新的主控台視窗跑；結束後 pause 停住，才看得到錯誤訊息或統計。
        自動選技能已經開著的話，第二個會印出提示後自己退出"""
        exe = Path(sys.executable)
        if exe.stem.lower() == "pythonw":  # 面板用 pythonw 開（沒有黑視窗），子程式要用 python 才看得到輸出
            exe = exe.with_name("python" + exe.suffix)
        cmd = f'chcp 65001 >nul & title {title} & "{exe}" {script}'
        if after:
            cmd += f' & echo. & echo 已結束。目前蒐集到的技能統計： & "{exe}" {after}'
        subprocess.Popen(f'cmd /c "{cmd} & pause"', cwd=ROOT, creationflags=NEW_CONSOLE)
        self.flash(f"已開啟 {title}")


if __name__ == "__main__":
    Panel().mainloop()
