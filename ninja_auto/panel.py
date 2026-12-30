"""
忍者喵喵 控制面板：啟動/停止自動選技能、看目前狀態和紀錄、調整設定、打開模擬選卡。
設定改了馬上存進 config.json，執行中的自動選技能會自動套用。

用法: 雙擊 start.bat（或 pythonw panel.py）

自動選技能和選擇器都在背景跑（不開主控台視窗），輸出直接顯示在面板裡；關掉面板會一起停掉。
要加新設定：在 SECTIONS（或 ADVANCED）加一列即可（key 就是 config.json 的欄位名）。
外觀：Material 3 深色，左邊導覽列切換「狀態／設定／選技能／配裝／Boss／進階設定」六頁；狀態除了顏色一定要有文字。
要使用者按的工具（讀忍術等級、模擬選卡）放在「選技能」頁的卡片裡：標題、現在的狀態、一句用途、步驟、按鈕、結果，
不要只在導覽列丟一顆按鈕（使用者看不懂在幹嘛）。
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

import adstate
import bugreport
import localdata
import update as updater

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
UI = "Microsoft JhengHei UI"

# ---------- 外觀（Material 3 深色）----------
C = dict(bg="#111318", card="#1D2024", rail="#191C20", muted="#282A2F", hover="#33353A",
         text="#E2E2E9", hint="#C4C6D0", ring="#A8C7FA", sel="#3E4759", sel_fg="#DCE2F9",
         go="#A8C7FA", go_hi="#BCD3FB", go_fg="#062E6F", stop="#FFB4AB", stop_hi="#FFC9C3", stop_fg="#690005",
         run="#8DD5A4", ok="#8DD5A4", err="#FFB4AB", warn="#F5D58A", idle="#8E9099",
         log_bg="#0C0E13", track="#33353A", chip="#2A2D33", line="#4A4E57", knob_on="#062E6F", knob_off="#8E9099")
# 「看廣告」頁的地方（順序 = 卡片順序；ads.py 看的順序是飯糰先看）：(設定 ads_<key>, 標題, 獎勵)，2026-12-18 擁有者選的文字；
# 作坊、每日運勢 2026-12-19 使用者選的文字
ADS_PLACES = (("exchange", "交易所", "每日幸運商店、每日商店"), ("rice", "飯糰", "每次 +5"),
              ("gacha", "抽獎單抽", "忍者、飾品"), ("research", "忍術研究", "貓賀秘傳書"),
              ("workshop", "作坊", "生產立即完成"), ("fortune", "每日運勢", "隨機能力加成"))
# 任務獎勵 2 倍（ads_double）2026-12-20 擁有者要求移到「設定 → 自動操作」：只在打任務時看，「開始看廣告」不看
PER_DAY = {"rice": 6}   # 卡片顯示「看了幾次／每天幾次」的地方
LOG_COLORS = {"pick": "#A8C7FA", "spin": "#FFB68A", "ult": "#D0BCFF", "auto": "#8DD5A4", "card": "#7FD3E6",
              "new": "#7FD3E6", "sys": "#F5D58A", "warn": C["warn"], "通知": C["err"], "stat": C["hint"],
              "init": C["hint"], "win": C["hint"], "cfg": C["hint"], "run": "#8DD5A4", "state": C["hint"],
              "rec": "#7FD3E6", "stage": "#F5D58A", "lvl": "#8DD5A4", "train": "#C9B6F2", "鏡": "#F5D58A"}
CARD_R, CHIP_R, PILL = 16, 8, 999   # 圓角：卡片、單選小方塊、膠囊形（按鈕/開關/數字）
PAD, GAP = (20, 16), 12             # 卡片內距、卡片間距

MIRROR_ELEMENTS = ["秘遁", "火遁", "風遁", "雷遁", "水遁", "土遁"]  # 陰陽之鏡的屬性（遊戲畫面：中間秘遁，外圈 12 點起順時針）

# 每一列：(種類, config 欄位, 顯示文字, 預設值, 其他參數, 說明)
#   order：有順序的清單（opts 沒給 = 技能樹的技能；btn/empty/ask = 按鈕文字、沒選時、小視窗說明）
#   bosses：勾選 Boss（btn/empty/ask 同 order），存成 [妖魔編號]
#   teams：每個屬性一個下拉選單，選第幾組出戰組合（存成 {屬性: 第幾組}）
#   check：開關；choice：單選（opts = [(值, 文字), ...]）；num：數字（lo, hi, step）
SECTIONS = [
    ("自動操作", [
        ("check", "auto_pick", "自動選技能卡", True, None, ""),
        ("check", "auto_confirm", "自動跳過Boss轉盤", True, None, ""),
        ("check", "auto_ult", "自動施放角色大招", True, None, ""),
        # 2026-12-23 擁有者要求：怪物資訊一定會讀，這個開關只管換不換出戰組合（欄位名沒改）
        ("check", "read_stage_info", "自動換出戰組合", True, None, ""),
        # 2026-12-18 擁有者要求：飯糰冷卻 5 分鐘，「看廣告」不再乾等，改成打任務時回到「任務」頁面、冷卻好了就看一支
        # （預設關；擁有者要放在這裡）。只在進入任務時看，陰陽之鏡不看
        ("check", "ads_rice_in_task", "回到任務頁面時觀看飯糰廣告", False, None, ""),
        # 2026-12-19 協作者要求：自動進關時在結算畫面按「AD 獲得2倍!」，任務失敗不看；預設關。
        # 原本是「看廣告」頁的卡片，2026-12-20 擁有者要求移到這裡、選的文字
        ("check", "ads_double", "任務成功時觀看 2 倍獎勵廣告", False, None, ""),
        # 2026-12-25 使用者要求（名稱和數字的寫法也是他選的），見 screens.md「任務與陰陽之鏡循環」
        ("check", "cycle", "任務與陰陽之鏡循環", False, None, ""),
        ("num", "cycle_start", "飯糰達到多少時進入任務", 30, {"lo": 1, "hi": 9999, "step": 1, "parent": "cycle"}, ""),
        ("num", "cycle_low", "飯糰少於多少時進入陰陽之鏡", 1, {"lo": 1, "hi": 9999, "step": 1, "parent": "cycle"}, ""),
    ]),
    # 2026-12-17 使用者要求：可選「可施放時立即施放」（選到大招卡就按），或維持等 Boss 靠近
    ("角色大招時機", [
        ("choice", "ult_timing", "施放時機", "wait",
         {"opts": [("now", "可施放時立即施放"), ("wait", "等待 Boss 靠近")],
          "notes": {"now": "選到角色大招卡後立即施放"}}, ""),
        ("order", "ult_skills", "偵測哪個技能變灰", ["月光線"], {"parent": "ult_timing", "when": "wait"},
         "選擇射程較短的技能，該技能開始冷卻時立即施放大招"),
        ("num", "ult_streak", "變灰確認次數", 2, {"lo": 1, "hi": 5, "step": 1, "parent": "ult_timing", "when": "wait"}, ""),
        ("num", "ult_cooldown", "大招最短間隔（秒）", 5,
         {"lo": 1, "hi": 120, "step": 1, "parent": "ult_timing", "when": "wait"}, ""),
        # 2026-12-23 擁有者要求：大招留給特定 Boss，兩種施放時機都適用；放在這裡，不放「Boss」頁（沒人知道要去那邊按）
        ("bosses", "ult_bosses", "優先施放的 Boss", [],
         {"btn": "選 Boss", "empty": "（未選擇，依施放時機施放）",
          "ask": "勾選的 Boss 全部出現後才施放大招，防壁低於一半時除外。只計算該關卡有的 Boss，都沒有時不受影響。"}, ""),
    ]),
    # 打法（2026-12-09 使用者要求：取代「3星自動進下一關」「沒3星但通關也繼續」兩個勾選）。
    # 子選項的 extra 寫 {"parent": 上層欄位, "when": 上層選到哪個值才顯示}；
    # 上層的 "notes" = 沒有子選項的值要顯示的一行短說明（子選項區高度固定，換選項時版面不跳）
    # 2026-12-11 使用者要求：先選「任務／陰陽之鏡」，再顯示各自的設定（子選項可以再有子選項）
    ("模式", [
        # 看廣告 2026-12-18 改成獨立的「看廣告」頁（擁有者要求另外一顆按鈕開始），不在這裡
        ("choice", "play_target", "", "task", {"opts": [("task", "任務"), ("mirror", "陰陽之鏡")]}, ""),
        ("choice", "play_mode", "進關", "once",
         {"opts": [("once", "只進入一次"), ("latest", "一直進入最新一關"), ("repeat", "重複進入同一關")],
          "notes": {"once": "進入「任務」頁面目前顯示的關卡，完成後停止"},
          "parent": "play_target", "when": "task"}, ""),
        # 2026-12-22 擁有者要求：最新一關可以選下層／上層／極意（文字沿用「重複進入同一關」的）
        ("choice", "latest_tab", "任務種類", "lower",
         {"opts": [("lower", "下層"), ("upper", "上層"), ("extreme", "極意")],
          "parent": "play_mode", "when": "latest"}, ""),
        ("choice", "latest_partial", "通關但未達 3 星時", "stop",
         {"opts": [("next", "進入下一關"), ("stop", "停止")],
          "parent": "play_mode", "when": "latest"}, ""),
        # 2026-12-25 擁有者要求：任務失敗重試一次，再失敗才停止；「不自動進關」、未達 3 星的「重試關卡一次」同時拿掉
        ("choice", "latest_fail", "任務失敗時", "stop",
         {"opts": [("retry", "重試關卡一次"), ("stop", "停止")],
          "parent": "play_mode", "when": "latest"}, ""),
        ("choice", "repeat_tab", "任務種類", "lower",
         {"opts": [("lower", "下層"), ("upper", "上層"), ("extreme", "極意")],
          "parent": "play_mode", "when": "repeat"}, ""),
        ("num", "repeat_stage", "第幾關", 1, {"lo": 1, "hi": 9999, "step": 1, "parent": "play_mode", "when": "repeat"}, ""),
        ("num", "repeat_times", "進入幾次", 10,
         {"lo": 1, "hi": 999, "step": 1, "parent": "play_mode", "when": "repeat"}, ""),
        ("order", "mirror_elements", "要進入的屬性", [],
         {"opts": MIRROR_ELEMENTS, "btn": "選屬性", "empty": "（未選擇，無法開始）",
          "ask": "依序點選，從 1 開始。今日未開放的屬性會跳過。", "parent": "play_target", "when": "mirror"}, ""),
        # 2026-12-22 協作者要求：每個屬性自己指定隊伍，不再自動挑主技能符合的
        ("teams", "mirror_teams", "各屬性的出戰組合", {}, {"parent": "play_target", "when": "mirror"}, ""),
        ("num", "mirror_retry", "同一層連續失敗幾次後換下個屬性", 3,
         {"lo": 1, "hi": 99, "step": 1, "parent": "play_target", "when": "mirror"}, ""),
    ]),
]
PICK_SECTION = (  # 放在「選技能」頁（「技能樹沒載入時選左邊/中間/右邊」2026-12-04 使用者說用處不大、拿掉了，config 的 fallback 預設 left 照舊）
    ("選技能方式", [
        ("num", "max_trees", "技能欄位", 5, {"lo": 1, "hi": 10, "step": 1}, ""),
    ]),
)
TREE_FILE = ROOT / "data" / "skill_tree.json"
SIM_LOG = ROOT / "logs" / "sim.jsonl"          # 模擬選卡的回答（picker.py / sim.py 寫的）
BOSS_STORE = localdata.Store("monsters")   # Boss 特性（stageinfo.Gallery 寫的；共用 monsters/ + 本機 local/monsters/）
LOADOUTS = ROOT / "logs" / "loadouts.json"     # 從遊戲配裝選單讀到的名稱（loadouts.save_names 寫的）
RUNS = ROOT / "logs" / "runs.jsonl"
SLOTS, MAX_SKILLS, MAX_OWN = 10, 5, 2  # 配裝 10 組、每組最多 5 個技能（角色自帶 1~2 個 + 飾品給的開場技能）
MISS_RUNS = 3  # 同一組配裝最近幾場的開場技能都跟填的不一樣（多了或少了同一個），「開始前檢查」才提醒
ADVANCED = [
    ("num", "ult_cd_th", "技能格變灰門檻", 0.3, {"lo": 0.05, "hi": 0.95, "step": 0.05}, "可使用時約 0.02"),
    ("num", "ult_lit_min", "畫面亮度門檻", 0.2, {"lo": 0.05, "hi": 0.5, "step": 0.05}, "畫面變暗時不施放大招"),
    ("num", "result_wait", "結算畫面等待秒數", 6, {"lo": 1, "hi": 30, "step": 1}, ""),
]
# 狀態頁四格，從按「開始」算起。照 runstate 每場開始／結束印的 [run ] 紀錄算，每種打法（含陰陽之鏡、手動）都一樣
# （2026-12-15 使用者要求：取代選技能／轉盤／角色大招次數；以前 3 星只認「一直進入最新一關」的紀錄，重複打同一關算不到）
STATS = (("enter", "進入次數"), ("clear", "通關次數"), ("star3", "3星次數"), ("fail", "失敗次數"))
RUN_END = re.compile(r"這場結束：(?:結算 (\S+) 星|(任務成功)|(任務失敗))")
SCALE = 1.0  # 顯示縮放（Panel 啟動時量）


def d(n):
    """把「100% 縮放時的像素」換成實際像素；Tk 的字會跟著縮放，但數字邊距不會"""
    return max(1, int(round(n * SCALE))) if n else 0


# ---------- 字型（Ctrl＋滾輪、Ctrl＋加減 調大小）----------
# 全部字型都是具名字型：F(9) 拿到「基準 9 點」那個字型，ZOOM 改了就把每個字型重設大小，
# 元件不用重建字就會變大；Btn、開關這種自己量字寬的，登記在 REDRAW 裡重新量。
# 2026-12-10 使用者：本來拉大視窗字就跟著放大，但要重排 0.5~1.4 秒、畫面一塊塊變大像壞掉，改成快捷鍵（跟瀏覽器一樣）
FONTS = {}     # (基準大小, 粗細, 字族) → tkfont.Font
ZOOM = 1.0     # 目前放大倍數（config.json 的 ui_zoom）
ZOOMS = (0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.6)  # 每按一下跳一級
REDRAW = []    # 字變大後要重新量大小的元件（已經刪掉的會自動移除）


def F(size, weight="normal", fam=UI):
    key = (size, weight, fam)
    if key not in FONTS:
        FONTS[key] = tkfont.Font(family=fam, size=round(size * ZOOM), weight=weight)
    return FONTS[key]


def set_zoom(z):
    global ZOOM
    ZOOM = z
    for (size, _, _), f in FONTS.items():
        f.configure(size=round(size * z))
    alive = []
    for fn in REDRAW:
        try:
            fn()
            alive.append(fn)
        except tk.TclError:  # 元件已經刪掉了
            pass
    REDRAW[:] = alive


def load_cfg():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


# 不再用的設定：auto_advance／advance_any_clear 換成「打法」play_mode／latest_partial（開面板時先換算好才清），
# adb／serial／device 是 2026-12-09 刪掉的雷電版，ult_slot 換成 ult_skills，其他是更早拿掉的功能
OBSOLETE_KEYS = ("auto_advance", "advance_any_clear", "adb", "serial", "device", "ult_slot",
                 "player_level", "card_taps", "card_tap_gap")


def save_keys(values, drop=()):
    """只改指定的欄位（drop 裡的刪掉）；每次都重讀檔案，不會蓋掉選擇器寫進去的卡片分數"""
    cfg = load_cfg()
    cfg.update(values)
    for k in drop:
        cfg.pop(k, None)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG)  # 一次換掉，執行中的程式不會讀到寫一半的檔案


def mirror_team(cfg, element):
    """陰陽之鏡這個屬性選的出戰組合（第幾組）；沒選回傳 None。跟 mirror.team_of 同一套規則（面板不載入 OpenCV）"""
    v = str((cfg.get("mirror_teams") or {}).get(element, ""))
    return int(v) if v.isdigit() and 1 <= int(v) <= SLOTS else None


def python_exe():
    """面板用 pythonw 開；子程式用 python.exe（搭配 CREATE_NO_WINDOW 一樣不會跳視窗）才拿得到輸出"""
    exe = Path(sys.executable)
    return str(exe.with_name("python" + exe.suffix)) if exe.stem.lower() == "pythonw" else str(exe)


_ICONS = {}    # 視窗路徑 → (wm_frame, 自己載入的 HICON)：換外框或關視窗時 DestroyIcon
_USER32 = []


def _user32():
    """自己的 user32 實例：設 argtypes 不會改到 ctypes.windll.user32 那份全程式共用的"""
    if not _USER32:
        import ctypes
        u = ctypes.WinDLL("user32")
        p = ctypes.c_void_p
        u.LoadImageW.restype = p
        u.LoadImageW.argtypes = [p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SendMessageW.restype = p
        u.SendMessageW.argtypes = [p, ctypes.c_uint, p, p]
        u.DestroyIcon.argtypes = [p]
        _USER32.append(u)
    return _USER32[0]


def _free_icons(key):
    for h in (_ICONS.pop(key, None) or (None, []))[1]:
        _user32().DestroyIcon(h)


def win_icon(win):
    """工作列和標題列的圖示直接用 WM_SETICON 給剛好的大小（顯示縮放 225% 時大 72、小 36）。
    Tk 的 iconbitmap 只設在視窗類別上，工作列拿小的去放大顯示，糊成一團（2026-12-10 使用者反映）。
    視窗第一次顯示時 Tk 會換一個外框視窗（wm_frame 變了），之前設的跟著丟掉，所以每次 <Map> 都看一下"""
    try:
        frame = win.wm_frame()
        if (_ICONS.get(str(win)) or (None,))[0] == frame:
            return
        u = _user32()
        hs = []
        for metric in (11, 49):  # SM_CXICON（ICON_BIG）、SM_CXSMICON（ICON_SMALL）
            n = u.GetSystemMetrics(metric)
            h = u.LoadImageW(None, str(ROOT / "icon.ico"), 1, n, n, 0x10)  # IMAGE_ICON、LR_LOADFROMFILE
            if not h:  # 讀不到（例如更新正在換檔）：不記下來，下次 <Map> 再試
                for h in hs:
                    u.DestroyIcon(h)
                return
            hs.append(h)
        hwnd = int(frame, 16)
        for which, h in zip((1, 0), hs):
            u.SendMessageW(hwnd, 0x80, which, h)  # WM_SETICON
        _free_icons(str(win))  # 舊外框已經被 Tk 換掉，它的圖示沒人用了
        _ICONS[str(win)] = (frame, hs)
    except Exception:
        pass


def bind_icon(win):
    """win（Tk 或 Toplevel）每次顯示都用 win_icon 設圖示，關掉時釋放。
    <Map>/<Destroy> 綁在視窗上時子元件的事件也會觸發，所以只看 widget 是 win 本身的"""
    key = str(win)
    win.bind("<Map>", lambda e: win_icon(win) if e.widget is win else None, add="+")
    win.bind("<Destroy>", lambda e: _free_icons(key) if e.widget is win else None, add="+")
    if win.winfo_ismapped():
        win_icon(win)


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
    "chip": (C["chip"], C["hover"], C["text"]),   # 有外框（OUTLINED），一看就知道是按鈕
    "chip_on": (C["sel"], C["sel"], C["sel_fg"]),
    "seg": (None, C["hover"], C["hint"]),        # 分段單選：沒選到的只有文字
    "seg_on": (C["sel"], C["sel"], C["sel_fg"]),
    "nav": (None, C["hover"], C["hint"]),
    "nav_on": (C["sel"], C["sel"], C["sel_fg"]),
    "tool": (C["chip"], C["hover"], C["text"]),   # 導覽列下方的工具按鈕（模擬選卡、回報問題、檢查更新）
}
OUTLINED = {"chip", "tool", "ghost"}


class Tip:
    """滑鼠停在元件上 0.4 秒顯示的小提示：細節放這裡，畫面上只留短標題"""

    def __init__(self, w, text):
        self.w, self.text, self.win, self.job = w, text, None, None
        w.bind("<Enter>", self._wait, add="+")
        w.bind("<Leave>", self._hide, add="+")
        w.bind("<ButtonPress>", self._hide, add="+")

    def _wait(self, _=None):
        self._hide()
        self.job = self.w.after(400, self._show)

    def _show(self):
        x, y = self.w.winfo_rootx(), self.w.winfo_rooty() + self.w.winfo_height() + d(4)
        self.win = tw = tk.Toplevel(self.w)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tw.attributes("-topmost", True)
        tk.Label(tw, text=self.text, bg=C["muted"], fg=C["text"], font=F(9), justify="left",
                 padx=d(8), pady=d(5)).pack()

    def _hide(self, _=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.win:
            self.win.destroy()
            self.win = None


class Btn(tk.Canvas):
    """按鈕：滑過變色、手指游標、Tab 選到有外框、空白鍵/Enter 可按"""

    def __init__(self, parent, text, kind, command, font=None, padx=16, pady=7, r=PILL, width=None, anchor="c"):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, cursor="hand2", takefocus=1)
        self.text, self.kind, self.cmd, self.anchor = text, kind, command, anchor
        self.font = font if isinstance(font, tkfont.Font) else F(10)
        self.padx, self.pady, self.minw, self.r = d(padx), d(pady), width and d(width), d(r)
        self.hover = self.focus = False
        for ev, fn in (("<Enter>", lambda e: self._set(hover=True)), ("<Leave>", lambda e: self._set(hover=False)),
                       ("<ButtonRelease-1>", self._click), ("<space>", lambda e: self.cmd()),
                       ("<Return>", lambda e: self.cmd()), ("<FocusIn>", lambda e: self._set(focus=True)),
                       ("<FocusOut>", lambda e: self._set(focus=False)), ("<Configure>", lambda e: self.draw())):
            self.bind(ev, fn)
        self.set(text, kind)
        REDRAW.append(self.set)  # 字放大時重新量按鈕大小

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
        # 被 grid/pack 拉寬時照實際大小畫（分段單選每格等寬）
        W, H, m = max(int(self.cget("width")), self.winfo_width()), max(int(self.cget("height")), self.winfo_height()), d(3)
        x0, y0, x1, y1 = m, m, W - m - 1, H - m - 1
        bg, hi, fg = BTN_COLORS[self.kind]
        fill = hi if self.hover and hi else bg
        if self.focus:
            rrect(self, 1, 1, W - 2, H - 2, self.r + m, outline=C["ring"], width=d(1.5))
        if fill and self.kind in OUTLINED:  # 外框：先畫一層框色，再往內縮 1 像素畫底色
            b = max(1, d(1))
            rrect(self, x0, y0, x1, y1, self.r, fill=C["line"])
            rrect(self, x0 + b, y0 + b, x1 - b, y1 - b, max(0, self.r - b), fill=fill)
        elif fill:
            rrect(self, x0, y0, x1, y1, self.r, fill=fill)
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
        try:  # 工作列用自己的圖示和分組（不然算成 pythonw，顯示 Python 的圖示）
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NinjaMeow.AutoSkill")
        except Exception:
            pass
        super().__init__()
        try:  # 標題列、彈出的小視窗都用 icon.ico（default = 之後開的 Toplevel 也套用）
            self.iconbitmap(default=str(ROOT / "icon.ico"))
        except tk.TclError:
            pass
        bind_icon(self)
        # 量視窗大小時會把每頁輪流顯示一次（_fit_screen），量完前先透明，免得看到分頁一頁頁閃過
        self.attributes("-alpha", 0.0)
        global SCALE
        SCALE = self.winfo_fpixels("1i") / 96
        self.title("忍者喵喵 自動選技能")
        self.configure(bg=C["bg"])
        self.option_add("*Font", F(10))
        self.mono = mono()
        self.proc = None            # 自動選技能
        self.stopping = False       # 是使用者按停止的（不算出錯）
        self.started = None
        self.helpers = []           # 選擇器等其他背景程式（關面板時一起停）
        self.lines = queue.Queue()
        self.counts = {k: 0 for k, _ in STATS}
        self.last_line, self.repeat = None, 0
        self.runlog = bugreport.RunLog()  # logs/run.log：問題回報用，原始輸出（[pick] 沒縮短）
        self.prompted = set()   # 這次已經問過「要回報嗎」的來源（主迴圈每次開始重設），一個來源只問一次
        self.report_win = self.steps_win = None
        self.report_callback_exception = self._panel_error  # 面板自己出錯（按鈕、計時器裡的例外）
        self.bind_all("<Button-1>", self._blur, add="+")  # 點輸入框以外的地方 = 輸入完了
        threading.excepthook = lambda a: self._panel_error(a.exc_type, a.exc_value, a.exc_traceback)
        self.cfg = load_cfg()
        if self.cfg.get("play_target") == "ads":  # 舊版「模式」選了看廣告（2026-12-18 搬到「看廣告」頁）→ 任務
            self.cfg["play_target"] = "task"
            save_keys({"play_target": "task"})
        try:  # 上次調的字大小（建元件前先設好，開視窗時就是那個大小）
            set_zoom(min(ZOOMS, key=lambda z: abs(z - float(self.cfg.get("ui_zoom", 1.0)))))
        except (TypeError, ValueError):
            pass
        if "play_mode" not in self.cfg:  # 舊設定（兩個勾選）換成「打法」單選，算法跟 auto_skill.play_mode 一樣
            mode = "latest" if self.cfg.get("auto_advance") else "once"
            part = "next" if self.cfg.get("advance_any_clear") else "stop"
            try:
                save_keys({"play_mode": mode, "latest_partial": part})
                self.cfg.update(play_mode=mode, latest_partial=part)
            except Exception:
                pass
        # 2026-12-25 拿掉的選項換成現有的，算法跟 auto_skill.play_mode／latest_partial／latest_fail 一樣
        moved = {}
        if self.cfg.get("play_mode") == "manual":
            moved["play_mode"] = "once"
        if self.cfg.get("latest_partial") == "retry":
            moved.update(latest_partial="next", latest_fail=self.cfg.get("latest_fail", "retry"))
        if moved:
            self.cfg.update(moved)
            try:
                save_keys(moved)
            except Exception:
                pass
        old = [k for k in OBSOLETE_KEYS if k in self.cfg]
        if old and "play_mode" in self.cfg:  # 舊設定換算好了才清
            try:
                save_keys({}, drop=old)
                for k in old:
                    self.cfg.pop(k, None)
            except Exception:
                pass
        style = ttk.Style(self)  # ttk 只拿來畫深色捲軸（Windows 原生捲軸改不了顏色）
        style.theme_use("clam")
        style.configure("Log.Vertical.TScrollbar", troughcolor=C["log_bg"], background=C["muted"],
                        bordercolor=C["log_bg"], lightcolor=C["muted"], darkcolor=C["muted"],
                        arrowcolor=C["hint"], gripcount=0, arrowsize=d(10))
        style.map("Log.Vertical.TScrollbar", background=[("active", C["hover"])])
        self._layout()
        dark_titlebar(self)
        self.protocol("WM_DELETE_WINDOW", self._close)
        # Windows 關機/登出時（Tk 把 WM_QUERYENDSESSION 轉成 WM_SAVE_YOURSELF）先停掉背景程式：
        # 不然主迴圈在關機途中還開新程式（通知），會跳「應用程式無法正確啟動 (0xc0000142)」
        self.protocol("WM_SAVE_YOURSELF", self._end_session)
        self.after(100, self._poll)
        self._fit_screen()
        self._zoom_keys()
        self._check_update()

    # ---------- 版面 ----------
    def _layout(self):
        """左邊導覽列（開始/停止 + 各頁 + 模擬選卡），右邊是目前那一頁"""
        g = d(GAP)
        self.rail = rail = tk.Frame(self, bg=C["rail"], padx=d(14), pady=d(18))
        rail.pack(side="left", fill="y")
        tk.Label(rail, text="忍者喵喵", bg=C["rail"], fg=C["text"], font=F(15, "bold")).pack(anchor="w", padx=d(6))
        tk.Label(rail, text="自動選技能", bg=C["rail"], fg=C["hint"], font=F(9)).pack(anchor="w", padx=d(6))
        self.run_btn = Btn(rail, "▶  開始", "go", self._toggle_run, font=F(12, "bold"), padx=22, pady=12,
                           r=16, width=150)
        self.run_btn.pack(anchor="w", pady=(d(20), d(22)))
        self.main = main = tk.Frame(self, bg=C["bg"], padx=d(24), pady=d(20))
        main.pack(side="left", fill="both", expand=True)
        self.page, self.nav = {}, {}
        self.page_head = {}
        for name in ("狀態", "設定", "看廣告", "選技能", "出戰組合", "Boss", "進階設定"):
            self.nav[name] = Btn(rail, name, "nav", lambda n=name: self.show_page(n), padx=18, pady=8, width=150,
                                 anchor="w")
            self.nav[name].pack(anchor="w", pady=(0, d(4)))
            self.page[name] = p = tk.Frame(main, bg=C["bg"])
            self.page_head[name] = head = tk.Frame(p, bg=C["bg"])   # 頁名（右邊可以放這頁的按鈕）
            head.pack(fill="x", pady=(0, g))
            tk.Label(head, text=name, bg=C["bg"], fg=C["text"], font=F(18)).pack(side="left")
        # 導覽列下方：每頁都用得到的工具，一樣大小、有外框的按鈕（回報問題以前藏在紀錄框角落，找不到）
        tools = tk.Frame(rail, bg=C["rail"])
        tools.pack(side="bottom", fill="x")
        tk.Frame(tools, bg=C["muted"], height=d(1)).pack(fill="x", pady=(0, d(12)))
        tk.Label(tools, text="工具", bg=C["rail"], fg=C["hint"], font=F(9, "bold")).pack(anchor="w", padx=d(6),
                                                                                       pady=(0, d(6)))
        self.upd_info, self.upd_win, self.upd_proc = None, None, None
        for text, cmd in (("◇  模擬選卡", self._open_picker), ("⚑  回報問題", self._report_dialog),
                          ("⟳  檢查更新", self._update_dialog)):
            b = Btn(tools, text, "tool", cmd, padx=16, pady=7, r=CHIP_R + 2, width=150, anchor="w")
            b.pack(fill="x", pady=(0, d(6)))
        self.upd_btn = b
        tk.Label(tools, text="Ctrl＋滾輪 調整字體大小", bg=C["rail"], fg=C["hint"], font=F(8)).pack(anchor="w",
                                                                                          padx=d(6))
        Tip(self.upd_btn, "查看是否有新版本")
        if updater.pending_backups():
            self.upd_btn.set("⚠  更新未完成", "stop")

        # 狀態：開始前檢查（有沒做好的才顯示）+ 目前在做什麼 + 計數 + 紀錄
        self.check_box = Box(self.page["狀態"])
        self.check_items = None
        self._runs_cache = (None, [])  # (runs.jsonl 的 mtime, _run_starts 讀到的)
        box = Box(self.page["狀態"])
        box.pack(fill="x", pady=(0, g))
        self._status_head(box.inner)
        self._stats(box.inner).pack(fill="x", pady=(d(12), 0))
        self.status_box = box
        self._log(self.page["狀態"]).pack(fill="both", expand=True)
        self._refresh_checks()

        # 設定：兩欄
        self.set_warn = tk.Label(self.page["設定"], text="",
                                 bg=C["bg"], fg=C["err"], font=F(10, "bold"))
        cols = tk.Frame(self.page["設定"], bg=C["bg"])
        cols.pack(fill="x")
        self.set_top = cols
        for i, part in enumerate((SECTIONS[:2], SECTIONS[2:])):
            col = tk.Frame(cols, bg=C["bg"])
            col.pack(side="left", fill="both", expand=True, padx=(0 if i == 0 else g, 0), anchor="n")
            for title, rows in part:
                self._section(col, title, rows).pack(fill="x", pady=(0, g))
        self.saved = tk.Label(self.page["設定"], text="更動會立刻套用", bg=C["bg"], fg=C["hint"],
                              font=F(9))
        self.saved.pack(anchor="w")

        self._ads_page(self.page["看廣告"])

        # 選技能：選技能方式 + 兩個要使用者按的工具
        self.tools, self.tool_busy = {}, set()
        cols = tk.Frame(self.page["選技能"], bg=C["bg"])
        cols.pack(fill="x")
        left, right = (tk.Frame(cols, bg=C["bg"]) for _ in range(2))
        left.pack(side="left", fill="both", expand=True, anchor="n")
        right.pack(side="left", fill="both", expand=True, padx=(g, 0), anchor="n")
        for title, rows in PICK_SECTION:
            self._section(left, title, rows).pack(fill="x", pady=(0, g))
        self._tool_box(left, "levels", "忍術等級",
                       "合成卡需要忍術達到一定等級才會出現；讀取等級後，權重不會計入不可能出現的合成卡。",
                       ["在遊戲打開「貓莊園→忍術」", "按下方按鈕；未顯示全部技能時，往下捲動再按一次"],
                       "讀取忍術等級", lambda: self._run_tool("levels", "--levels"))
        self._last_box.pack(fill="x", pady=(0, g))
        self._tool_box(right, "train", "學習個人選法",
                       "在模擬戰鬥中選卡，不需開啟遊戲。學習結果自動套用。",
                       ["按下方按鈕開啟網頁", "選擇想選的技能", "每回答 1 題自動學習一次"],
                       "開啟模擬選卡", self._open_picker).pack(fill="x", pady=(0, g))
        self._levels_editor(right)
        self._refresh_tools()

        # 配裝：每組帶哪些技能（依 Boss 換配裝用）
        self._loadout_page(self.page["出戰組合"])

        # Boss：讀到的免疫/弱點
        self._boss_page(self.page["Boss"])

        # 進階設定
        adv = self.page["進階設定"]
        tk.Label(adv, text="辨識門檻，不確定請勿調整。", bg=C["bg"], fg=C["err"]).pack(anchor="w", pady=(0, g))
        box = Box(adv)
        box.pack(fill="x")
        for row in ADVANCED:
            self._row(box.inner, *row)
        self.show_page("狀態")

    def show_page(self, name):
        for w in ("lo_warn", "set_warn"):
            if hasattr(self, w):
                getattr(self, w).pack_forget()
        if name == "狀態" and hasattr(self, "check_box"):
            self._refresh_checks()
        if name in ("選技能", "出戰組合") and hasattr(self, "tools"):
            self._refresh_tools()
            if name == "選技能" and hasattr(self, "lv_vars"):
                self._fill_levels()
        if name == "出戰組合" and hasattr(self, "slot_rows"):
            self._refresh_loadouts()
        if name == "設定" and hasattr(self, "team_btns"):
            self._paint_teams()
        if name == "Boss" and hasattr(self, "boss_list"):
            self._refresh_bosses()
        for n, p in self.page.items():
            p.pack_forget()
            self.nav[n].set(kind="nav_on" if n == name else "nav")
        self.page[name].pack(fill="both", expand=True)

    def _fit_screen(self):
        """視窗大小取每頁裡最大的；高度不超過螢幕工作區（扣掉工作列），放在正中間

        只排版一次：沒顯示的頁面也會算出自己要多大，不用每頁輪流顯示再量（那樣要多花 1.5 秒）"""
        self.update_idletasks()
        cur = self.page["狀態"]
        pw = max(p.winfo_reqwidth() for p in self.page.values())
        ph = max(p.winfo_reqheight() for p in self.page.values())
        w = self.winfo_reqwidth() - cur.winfo_reqwidth() + pw
        h = max(self.rail.winfo_reqheight(), self.main.winfo_reqheight() - cur.winfo_reqheight() + ph)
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
        self.update_idletasks()  # 先畫好「狀態」頁、移到正中間，再顯示
        self.attributes("-alpha", 1.0)
        self.after(300, self._refresh_bosses)  # 面板出現後再建 Boss 卡片，第一次點 Boss 頁才不會卡

    def _zoom_keys(self):
        """Ctrl＋滾輪、Ctrl＋加號/減號 調字的大小，Ctrl＋0 回到 100%（每個視窗都有效）"""
        self.zoom_job, self.zoom_want, self.zoom_tip = None, ZOOM, None
        for ev, step in (("<Control-equal>", 1), ("<Control-plus>", 1), ("<Control-KP_Add>", 1),
                         ("<Control-minus>", -1), ("<Control-KP_Subtract>", -1),
                         ("<Control-Key-0>", 0), ("<Control-KP_0>", 0)):
            self.bind_all(ev, lambda e, s=step: self._zoom_step(s))
        self.bind_all("<Control-MouseWheel>", lambda e: self._zoom_step(1 if e.delta > 0 else -1))

    def _zoom_step(self, step):
        cur = min(range(len(ZOOMS)), key=lambda k: abs(ZOOMS[k] - self.zoom_want))
        self.zoom_want = 1.0 if step == 0 else ZOOMS[max(0, min(len(ZOOMS) - 1, cur + step))]
        self._zoom_toast(f"字體大小：{self.zoom_want:.0%}")  # 先馬上顯示，重排要一下子
        if self.zoom_job:  # 連續滾好幾格只重排一次
            self.after_cancel(self.zoom_job)
        self.zoom_job = self.after(60, self._apply_zoom)
        return "break"

    def _zoom_toast(self, text):
        if not self.zoom_tip:
            self.zoom_tip = tk.Label(self, bg=C["sel"], fg=C["sel_fg"], font=(UI, 11, "bold"),
                                     padx=d(14), pady=d(6))
        self.zoom_tip.configure(text=text)
        self.zoom_tip.place(relx=1.0, y=d(16), x=-d(24), anchor="ne")
        self.zoom_tip.lift()
        self.zoom_tip.update_idletasks()
        if getattr(self, "zoom_hide", None):
            self.after_cancel(self.zoom_hide)
        self.zoom_hide = self.after(1500, self.zoom_tip.place_forget)

    def _apply_zoom(self):
        self.zoom_job = None
        if self.zoom_want == ZOOM:
            return
        self.configure(cursor="watch")
        self.update_idletasks()
        set_zoom(self.zoom_want)
        if hasattr(self, "slot_cols"):  # 配裝列表的欄寬是照字寬量的：重量、重畫
            del self.slot_cols
            self._slot_grid(self.slot_head)
            if self.page["出戰組合"].winfo_ismapped():
                self._refresh_loadouts()
        self.update_idletasks()
        # 字變大後放不下就把視窗加大（不超過螢幕；最大化時不動）
        if self.wm_state() == "normal":  # self.state 是狀態文字的 Label
            w = min(max(self.winfo_width(), self.winfo_reqwidth()), self.winfo_screenwidth() - d(16))
            h = min(max(self.winfo_height(), self.winfo_reqheight()), self.winfo_screenheight() - d(80))
            if (w, h) != (self.winfo_width(), self.winfo_height()):
                self.geometry(f"{w}x{h}+{max(0, min(self.winfo_x(), self.winfo_screenwidth() - w))}"
                              f"+{max(0, min(self.winfo_y(), self.winfo_screenheight() - h - d(48)))}")
        self.configure(cursor="")
        try:
            save_keys({"ui_zoom": ZOOM})
        except Exception:
            pass

    # ---------- 區塊 ----------
    def _section(self, parent, title, rows):
        box = Box(parent)
        tk.Label(box.inner, text=title, bg=C["card"], fg=C["hint"], font=F(9, "bold")).pack(anchor="w", pady=(0, d(4)))
        for row in rows:
            self._row(box.inner, *row)
        for key in getattr(self, "stacks", {}):  # 子選項裡的子選項也要套目前的值
            if key in self.rows and self._inside(self.rows[key], box.inner):
                self._show_subs(key, self.cfg.get(key, next(r[3] for r in rows if r[1] == key)))
        return box

    @staticmethod
    def _inside(w, top):
        while w is not None:
            if w is top:
                return True
            w = w.master
        return False

    def _row(self, box, kind, key, label, default, extra, hint):
        value, extra = self.cfg.get(key, default), extra or {}
        bg = box.cget("bg")
        parent = extra.get("parent")  # 子選項：放在上層底下的固定高度區，上層選到對應的值才顯示
        if parent:
            box = self._sub_page(parent, extra.get("when"))
        row = tk.Frame(box, bg=bg)
        row.pack(fill="x", pady=d(4))
        self.rows = getattr(self, "rows", {})
        self.rows[key] = row
        if kind == "check":
            line = tk.Frame(row, bg=bg)
            line.pack(fill="x")

            self.sw_sync = getattr(self, "sw_sync", {})

            def changed(on):
                self._save(key, on)
                for s in self.sw_sync.get(key, []):  # 別頁同一個欄位的開關（例：出戰組合頁的「自動換出戰組合」）
                    if s is not setter:
                        s(on)
                self._show_subs(key, on)
            setter = self._switch(line, label, bool(value), changed)
            self.sw_sync.setdefault(key, []).append(setter)
            if any((r[4] or {}).get("parent") == key for _, rs in SECTIONS for r in rs):
                self._sub_stack(box, key, {})
        elif kind == "choice":
            if label:  # 「任務／陰陽之鏡」自己就看得懂，不加標題
                tk.Label(row, text=label, bg=bg, fg=C["text"]).pack(anchor="w")

            def picked(val):
                self._save(key, val)
                self._show_subs(key, val)
            self._chips(row, extra["opts"], value, picked, wrap=extra.get("wrap"))
            if any((r[4] or {}).get("parent") == key for _, rs in SECTIONS for r in rs):
                self._sub_stack(box, key, extra.get("notes") or {})
        elif kind == "order":  # 有順序的技能清單：顯示目前的順序，按鈕開小視窗依序點選
            line = tk.Frame(row, bg=bg)
            line.pack(fill="x")
            tk.Label(line, text=label, bg=bg, fg=C["text"]).pack(side="left")
            shown = tk.Label(row, text="", bg=bg, fg=C["text"], font=F(10, "bold"), anchor="w",
                             wraplength="3.2i", justify="left")

            empty = extra.get("empty", "（未選擇，不自動施放大招）")

            def show(v):
                shown.configure(text=" → ".join(f"{i + 1}.{s}" for i, s in enumerate(v)) or empty)
            Btn(line, extra.get("btn", "選技能"), "chip",
                lambda: self._pick_order(key, label, show, default, extra), font=F(9), padx=10, pady=3,
                r=CHIP_R).pack(side="right")
            shown.pack(fill="x", pady=(d(2), 0))
            show(value if isinstance(value, list) else default)
        elif kind == "bosses":  # 勾選 Boss：顯示勾了哪幾隻，按鈕開小視窗（頭像＋名稱）
            line = tk.Frame(row, bg=bg)
            line.pack(fill="x")
            tk.Label(line, text=label, bg=bg, fg=C["text"]).pack(side="left")
            shown = tk.Label(row, text="", bg=bg, fg=C["text"], font=F(10, "bold"), anchor="w",
                             wraplength="3.2i", justify="left")

            def show(v):
                data = BOSS_STORE.load() if v else {}
                shown.configure(text="、".join(self._boss_name(b, data.get(b)) for b in v) or extra["empty"])
            Btn(line, extra["btn"], "chip", lambda: self._pick_bosses(key, label, show, extra), font=F(9),
                padx=10, pady=3, r=CHIP_R).pack(side="right")
            shown.pack(fill="x", pady=(d(2), 0))
            show(value if isinstance(value, list) else [])
        elif kind == "teams":
            self._team_menus(row, key, label)
        else:  # num
            tk.Label(row, text=label, bg=bg, fg=C["text"]).pack(side="left")
            self._stepper(row, key, value, extra)
            if hint:
                tk.Label(row, text=hint, bg=bg, fg=C["hint"], font=F(9)).pack(side="right", padx=d(10))
                hint = ""
        if hint:
            lab = tk.Label(row, text=hint, bg=bg, fg=C["hint"], font=F(9), wraplength="3.2i", justify="left",
                           anchor="w")
            lab.pack(fill="x", pady=(d(2), 0))
            lab.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width - d(4))))

    def _team_menus(self, row, key, label):
        """每個屬性一個下拉選單（兩欄三列）：選第幾組出戰組合"""
        bg = row.cget("bg")
        tk.Label(row, text=label, bg=bg, fg=C["text"]).pack(anchor="w")
        grid = tk.Frame(row, bg=bg)
        grid.pack(fill="x", pady=(d(2), 0))
        self.team_btns = {}
        for i, el in enumerate(MIRROR_ELEMENTS):
            r, c = divmod(i, 2)
            tk.Label(grid, text=el, bg=bg, fg=C["hint"], font=F(9)).grid(row=r, column=2 * c, sticky="w",
                                                                         padx=(d(12) if c else 0, d(4)))
            b = Btn(grid, "未選擇 ▾", "chip", lambda e=el: self._team_popup(key, e), font=F(9), padx=10, pady=3,
                    r=CHIP_R, anchor="w")
            b.grid(row=r, column=2 * c + 1, sticky="ew", pady=d(1))
            self.team_btns[el] = b
        for c in (1, 3):
            grid.columnconfigure(c, weight=1, uniform="team")
        self._paint_teams()

    @staticmethod
    def _team_text(slot, names, cut=None):
        """「4　如月」；沒取名的（遊戲顯示編號）寫「第 5 組」。cut = 名稱最多幾個字"""
        name = names[slot - 1]
        if not name or name == str(slot):
            return f"第 {slot} 組"
        return f"{slot}　{name[:cut] + '…' if cut and len(name) > cut else name}"

    def _paint_teams(self):
        """下拉按鈕上的字：選的組＋名稱（名稱可能剛在「出戰組合」頁改過或重讀過）"""
        try:
            cfg = load_cfg()
        except (OSError, ValueError):
            return
        names = self._loadout_names()
        for el, b in self.team_btns.items():
            slot = mirror_team(cfg, el)
            b.set((self._team_text(slot, names, 5) if slot else "未選擇") + " ▾", "chip_on" if slot else "chip")

    def _team_popup(self, key, el):
        names, now = self._loadout_names(), mirror_team(load_cfg(), el)
        m = tk.Menu(self, tearoff=0, bg=C["muted"], fg=C["text"], activebackground=C["go"],
                    activeforeground=C["bg"], font=F(10), bd=0, relief="flat")

        def pick(slot):
            teams = dict(load_cfg().get(key) or {})
            teams.pop(el, None)
            if slot:
                teams[el] = slot
            self._save(key, teams)
            self._paint_teams()
            if self.set_warn.winfo_ismapped():  # 紅字還開著：補完就收掉，還有缺的更新成剩下的
                self._show_mirror_warn(self._mirror_missing(load_cfg()))
        for slot in range(1, SLOTS + 1):
            m.add_command(label=("✓ " if slot == now else "　 ") + self._team_text(slot, names),
                          command=lambda n=slot: pick(n))
        m.add_command(label=("　 " if now else "✓ ") + "未選擇", command=lambda: pick(None))
        b = self.team_btns[el]
        try:
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            m.grab_release()

    @staticmethod
    def _mirror_missing(cfg):
        """陰陽之鏡還不能開始的原因（設定頁的紅字）；都選好了回傳空字串"""
        want = cfg.get("mirror_elements") or []
        if not want:
            return "陰陽之鏡尚未選擇屬性：在「模式」按「選屬性」。"
        miss = [e for e in want if not mirror_team(cfg, e)]
        return f"陰陽之鏡尚未選擇出戰組合：{'、'.join(miss)}。" if miss else ""

    def _show_mirror_warn(self, text):
        self.set_warn.configure(text=text)
        if text:
            self.set_warn.pack(anchor="w", pady=(0, d(GAP)), before=self.set_top)
        else:
            self.set_warn.pack_forget()

    @staticmethod
    def _loadout_names():
        """第 1~10 組出戰組合的名稱：面板改過的優先，其他是從遊戲讀到的，都沒有是空字串"""
        try:
            lo = json.loads(LOADOUTS.read_text(encoding="utf-8")) if LOADOUTS.exists() else {}
        except (OSError, ValueError):
            lo = {}
        read, edited = lo.get("names") or [], lo.get("edited") or {}
        return [edited.get(str(i)) or (read[i - 1] if i <= len(read) else "") for i in range(1, SLOTS + 1)]

    @staticmethod
    def _sub_visible(value, when):
        return value == when if when is not None else bool(value)

    def _sub_stack(self, box, key, notes):
        """上層底下的子選項區：每個值一頁疊在同一格，換選項只換最上面那頁，
        區塊高度 = 最高那頁，所以版面不會跳動"""
        bg = box.cget("bg")
        stack = tk.Frame(box, bg=bg)
        stack.pack(fill="x", pady=(d(2), 0))
        stack.grid_columnconfigure(0, weight=1)
        stack.grid_rowconfigure(0, weight=1)
        self.stacks = getattr(self, "stacks", {})
        self.stacks[key] = {"frame": stack, "pages": {}}
        self._sub_page(key, "")  # 沒有子選項、也沒有說明的值顯示空白頁
        for val, text in notes.items():
            tk.Label(self._sub_page(key, val), text=text, bg=bg, fg=C["hint"], font=F(9),
                     anchor="w").pack(fill="x", pady=d(4))

    def _sub_page(self, parent, when):
        st = self.stacks[parent]
        if when not in st["pages"]:
            page = tk.Frame(st["frame"], bg=st["frame"].cget("bg"))
            page.grid(row=0, column=0, sticky="nsew")
            st["pages"][when] = page
        return st["pages"][when]

    def _show_subs(self, key, value):
        """上層改了：把對應的子選項頁移到最上面"""
        st = getattr(self, "stacks", {}).get(key)
        if not st:
            return
        hit = next((k for k in st["pages"] if k != "" and self._sub_visible(value, None if k is None else k)), "")
        st["pages"][hit].tkraise()

    def _switch(self, row, label, on, changed):
        """開關：點文字、點滑塊、Tab 選到後按空白鍵都能切換"""
        bg = row.cget("bg")
        pad, ring = d(3), d(1.5)
        cv = tk.Canvas(row, bg=bg, highlightthickness=0, cursor="hand2", takefocus=1)
        lab = tk.Label(row, text=label, bg=bg, fg=C["text"], cursor="hand2")
        lab.pack(side="left")
        cv.pack(side="right")
        st = {"on": on, "focus": False, "hover": False}

        def draw():
            fh = F(10).metrics("linespace")  # 大小跟著字（視窗放大時一起變大）
            w, h = int(fh * 1.9), int(fh * 1.05)
            cv.configure(width=w + 2 * pad, height=h + 2 * pad)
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
        REDRAW.append(draw)
        return lambda on: setv("on", bool(on))  # 從外面改狀態（不觸發 changed）

    def _chips(self, row, opts, value, changed, wrap=None):
        """單選：分段按鈕（一條底色軌道，每格等寬，選到的那格變色）；
        wrap = 每行最多幾格（選項字多時排兩行）。寬度固定，換選項不會跳動"""
        track = Box(row, fill=C["muted"], pad=(4, 4), r=CHIP_R + 4)
        track.pack(fill="x", pady=(d(6), 0))
        f = track.inner
        cols = wrap or len(opts)
        for c in range(cols):
            f.grid_columnconfigure(c, weight=1, uniform="seg")
        cur = {"v": str(value)}
        segs = []

        def pick(val):
            cur["v"] = str(val)
            paint()
            changed(val)

        def paint():
            for b, val in segs:
                b.set(None, "seg_on" if str(val) == cur["v"] else "seg")
        for i, (val, text) in enumerate(opts):
            b = Btn(f, text, "seg", lambda v=val: pick(v), padx=10, pady=5, r=CHIP_R)
            b.grid(row=i // cols, column=i % cols, sticky="ew")
            segs.append((b, val))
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
            b = tk.Label(f, text=text, bg=C["muted"], fg=C["hint"], cursor="hand2", width=2, font=F(11))
            b.bind("<Button-1>", lambda e: step(dlt))
            b.bind("<Enter>", lambda e: b.configure(bg=C["hover"], fg=C["text"]))
            b.bind("<Leave>", lambda e: b.configure(bg=C["muted"], fg=C["hint"]))
            return b
        btn("−", -1).pack(side="left")
        ent = tk.Entry(f, textvariable=v, width=5, justify="center", relief="flat", bd=0, bg=C["muted"],
                       fg=C["text"], insertbackground=C["text"], font=F(10, fam=self.mono), highlightthickness=d(1),
                       highlightcolor=C["ring"], highlightbackground=C["muted"])
        ent.pack(side="left", fill="y", ipady=d(3))
        btn("+", 1).pack(side="left")
        for ev in ("<FocusOut>", "<Return>"):
            ent.bind(ev, lambda e: self._save_num(key, v, extra, is_int))
        ent.bind("<Up>", lambda e: step(1))
        ent.bind("<Down>", lambda e: step(-1))

    def _tool_box(self, parent, key, title, desc, steps, btn_text, cmd, wrap="3.4i"):
        """一個要使用者按的工具：標題、現在的狀態（大字）、一句用途、步驟、按鈕、這次的結果"""
        box = Box(parent)
        f, bg = box.inner, C["card"]
        tk.Label(f, text=title, bg=bg, fg=C["hint"], font=F(9, "bold")).pack(anchor="w")
        status = tk.Label(f, text="", bg=bg, fg=C["text"], font=F(13, "bold"), anchor="w", justify="left")
        status.pack(fill="x", pady=(d(4), 0))
        sub = tk.Label(f, text="", bg=bg, fg=C["hint"], font=F(9), anchor="w", justify="left", wraplength=wrap)
        sub.pack(fill="x")
        about = tk.Label(f, text=desc, bg=bg, fg=C["text"], wraplength=wrap, justify="left", anchor="w")
        about.pack(fill="x", pady=(d(10), d(6)))
        for i, s in enumerate(steps, 1):
            row = tk.Frame(f, bg=bg)
            row.pack(fill="x", pady=(0, d(3)))
            tk.Label(row, text=str(i), bg=C["muted"], fg=C["text"], font=F(8, "bold"),
                     width=2).pack(side="left", anchor="n", padx=(0, d(8)))
            tk.Label(row, text=s, bg=bg, fg=C["hint"], wraplength=wrap, justify="left").pack(side="left", anchor="w")
        btn = Btn(f, btn_text, "go", cmd, padx=18, pady=7)
        btn.pack(anchor="w", pady=(d(10), d(4)))
        result = tk.Label(f, text="", bg=bg, fg=C["hint"], font=F(9), anchor="w", justify="left", wraplength=wrap)
        result.pack(fill="x")
        for lab in (sub, result, about):  # 換行寬度跟著卡片實際寬度（固定英吋寬會被切掉）
            lab.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width - d(4))))
        self.tools[key] = {"status": status, "sub": sub, "btn": btn, "text": btn_text, "result": result}
        self._last_box = box
        return box

    # ---------- 技能清單 / 忍術等級手動修正 ----------
    @staticmethod
    def _categories():
        """技能樹的技能（系列）名稱，照網站順序"""
        try:
            out = []
            for n in json.loads(TREE_FILE.read_text(encoding="utf-8"))["nodes"]:
                if n["category"] not in out:
                    out.append(n["category"])
            return out
        except (OSError, ValueError, KeyError):
            return []

    @classmethod
    def _level_order(cls, cats=None):
        """忍術頁的排法（由左到右、由上到下，skilllevels.ORDER）；技能樹有、排列沒有的（遊戲改版新加的）接在最後"""
        from skilllevels import ORDER
        cats = cls._categories() if cats is None else list(cats)
        return [c for c in ORDER if c in cats] + [c for c in cats if c not in ORDER]

    def _levels_editor(self, parent):
        """右欄一張卡片：每個技能的等級輸入框，「讀取忍術等級」讀錯、讀不到時自己改（清空 = 當作沒讀過）"""
        box = Box(parent)
        box.pack(fill="x")
        f, bg = box.inner, C["card"]
        tk.Label(f, text="手動修正忍術等級", bg=bg, fg=C["hint"], font=F(9, "bold")).pack(anchor="w")
        about = tk.Label(f, text="讀取錯誤或未讀取時可在此修改，Enter儲存", bg=bg,
                         fg=C["text"], wraplength="3.4i", justify="left", anchor="w")
        about.pack(fill="x", pady=(d(4), d(8)))
        about.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width - d(4))))
        grid = tk.Frame(f, bg=bg)
        grid.pack(fill="x")
        self.lv_vars = {}
        # 跟遊戲 貓莊園 → 忍術 一樣：4 欄，每格名稱在上、等級在下，方便對照
        for c in range(4):
            grid.columnconfigure(c, weight=1, uniform="lv")
        for i, cat in enumerate(self._level_order()):
            r, c = divmod(i, 4)
            v = tk.StringVar()
            self.lv_vars[cat] = v
            tk.Label(grid, text=cat, bg=bg, fg=C["text"], font=F(9)).grid(
                row=2 * r, column=c, pady=(d(6) if r else 0, d(1)))
            ent = tk.Entry(grid, textvariable=v, width=4, justify="center", relief="flat", bd=0, bg=C["muted"],
                           fg=C["text"], insertbackground=C["text"], font=F(10, fam=self.mono), highlightthickness=d(1),
                           highlightcolor=C["ring"], highlightbackground=C["muted"])
            ent.grid(row=2 * r + 1, column=c, ipady=d(2))
            for ev in ("<FocusOut>", "<Return>"):
                ent.bind(ev, lambda e, k=cat: self._save_level(k))
        self.lv_note = tk.Label(f, text="", bg=bg, fg=C["hint"], font=F(9), anchor="w")
        self.lv_note.pack(fill="x", pady=(d(6), 0))
        self._fill_levels()

    def _fill_levels(self):
        try:
            lv = load_cfg().get("skill_levels") or {}
        except (OSError, ValueError):
            return
        for k, v in getattr(self, "lv_vars", {}).items():
            v.set(str(lv[k]) if k in lv else "")

    def _save_level(self, key):
        txt = self.lv_vars[key].get().strip()
        try:
            cfg = load_cfg()
            lv = dict(cfg.get("skill_levels") or {})
            if not txt:
                if key not in lv:
                    return
                lv.pop(key)
            else:
                if not txt.isdigit() or not 1 <= int(txt) <= 999:
                    self.lv_note.configure(text=f"{key}：「{txt}」不是數字", fg=C["err"])
                    self.lv_vars[key].set(str(lv.get(key, "")))
                    return
                if lv.get(key) == int(txt):
                    return
                lv[key] = int(txt)
            save_keys({"skill_levels": lv})
            self.lv_note.configure(text=f"✓ 已儲存 {key}" + (f" Lv.{txt}" if txt else ""), fg=C["ok"])
            self._refresh_tools()
        except Exception as e:
            self.lv_note.configure(text=f"儲存失敗：{e}", fg=C["err"])

    # ---------- 配裝頁 ----------
    def _loadout_page(self, p):
        g = d(GAP)
        # 按「模擬選卡」但每組都還沒填技能時，切到這頁顯示這行（離開這頁就收起來）
        self.lo_warn = tk.Label(p, text="模擬選卡需要出戰組合的開場技能：請先為任一組按「選技能」填入技能。",
                                bg=C["bg"], fg=C["err"], font=F(10, "bold"), wraplength="6.4i", justify="left")
        # 最上面就是這頁功能的開關（跟「設定」頁同一個 read_stage_info，兩邊同步），一句話說做什麼
        top = Box(p)
        top.pack(fill="x", pady=(0, g))
        self.lo_top = top
        line = tk.Frame(top.inner, bg=C["card"])
        line.pack(fill="x")
        self._sync_switch(line, "read_stage_info", "自動換出戰組合", True)
        tk.Label(top.inner, text="這關Boss會吸收目前出戰組合的技能時，進關前換成另一組", bg=C["card"], fg=C["hint"],
                 font=F(9)).pack(anchor="w", pady=(d(2), 0))
        box = Box(p)
        box.pack(fill="both", expand=True)
        f, bg = box.inner, C["card"]
        # 標題列：每組出戰組合 ｜ 讀到幾組
        head = tk.Frame(f, bg=bg)
        head.pack(fill="x")
        tk.Label(head, text="每組出戰組合", bg=bg, fg=C["hint"], font=F(9, "bold")).pack(side="left")
        sub = tk.Label(head, text="", bg=bg, fg=C["hint"], font=F(9))
        sub.pack(side="right")
        status = tk.Label(head, text="", bg=bg, fg=C["text"], font=F(9, "bold"))
        status.pack(side="right", padx=(0, d(6)))
        # 讀名稱這一列：按鈕左邊同一行寫用途和要先停在哪個畫面，按之前就看得懂
        # （2026-12-11 使用者：警告放在表格上方，看不出是在說按鈕還是下面的表格）
        read = tk.Frame(f, bg=bg)
        read.pack(fill="x", pady=(d(6), 0))
        btn = Btn(read, "讀取出戰組合名稱", "go", lambda: self._run_tool("loadouts", "--loadouts"), font=F(9),
                  padx=12, pady=4)
        btn.pack(side="right")
        # 字放大或視窗窄時跟著寬度換行，不被按鈕擠掉（width=1：不要用整行字的寬度去撐大視窗）
        about = tk.Label(read, text="從遊戲讀取 10 組出戰組合的名稱。按之前先停在「任務」頁面（大廳左下角黃色「任務」按鈕）",
                         bg=bg, fg=C["hint"], font=F(9), anchor="w", justify="left", width=1)
        about.pack(side="left", fill="x", expand=True, padx=(0, d(10)))
        about.bind("<Configure>", lambda e: about.configure(wraplength=max(1, e.width)))
        Tip(btn, "此工具將自動打開出戰組合選單，從第 1 組捲到第 10 組讀取名稱，讀完後關閉。\n"
                 "讀錯可直接在下方名稱欄修改。")
        # 欄位標題（跟每一列同一套欄寬才對得齊）；詳細說明放滑鼠移上去的提示，不佔版面
        cols = self.slot_head = self._slot_grid(tk.Frame(f, bg=bg))
        cols.pack(fill="x", pady=(d(10), d(2)))
        for c, text, tip in ((2, "名稱", "可直接修改，Enter儲存"),
                             (3, "帶的技能", "按「選技能」填入，並標出角色自帶的技能"),
                             (4, "先用", "平時使用 1，1 被 Boss 吸收時改用 2…\n點一下加入順序，再點一下取消"),
                             (5, "可換成這組", "關閉的組不會被自動換上（例如尚未培養完成的角色）")):
            lab = tk.Label(cols, text=text + " ⓘ", bg=bg, fg=C["hint"], font=F(9))
            lab.grid(row=0, column=c, sticky="w", padx=(d(10), 0) if c == 3 else 0)
            Tip(lab, tip)
        self.slot_rows = tk.Frame(f, bg=bg)
        self.slot_rows.pack(fill="x")
        # 存檔訊息、讀取配裝名稱的結果都顯示在列表下面這行
        self.slot_note = tk.Label(f, text="", bg=bg, fg=C["hint"], font=F(9), anchor="w", justify="left")
        self.tools["loadouts"] = {"status": status, "sub": sub, "btn": btn, "text": "讀取出戰組合名稱",
                                  "result": self.slot_note}
        self.slot_note.pack(fill="x", pady=(d(6), 0))
        # 列表等切到這頁才畫（show_page 會呼叫 _refresh_loadouts）：角色頭像要載入 loadouts，放啟動時會慢 0.2 秒

    def _slot_grid(self, fr):
        """配裝列表的欄寬（標題列和每一列共用才對得齊）：第N組｜頭像｜名稱｜技能｜先用｜可換成這組｜選技能"""
        if not hasattr(self, "slot_cols"):
            f9, f10b = F(9), F(10, "bold")
            probe = tk.Entry(self, width=12)
            ent = probe.winfo_reqwidth()
            probe.destroy()
            self.slot_cols = {0: f10b.measure("第 10 組") + d(8), 1: d(40), 2: ent + d(4),
                              4: f9.measure("先用 ⓘ") + d(16), 5: f9.measure("可換成這組 ⓘ") + d(12),
                              6: f9.measure("選技能") + d(24)}
        for c, w in self.slot_cols.items():
            fr.columnconfigure(c, minsize=w)
        fr.columnconfigure(3, weight=1)
        return fr

    def _sync_switch(self, parent, key, label, default):
        """綁 config 欄位的開關；同一個欄位在別頁也有開關時兩邊一起變"""
        self.sw_sync = getattr(self, "sw_sync", {})

        def changed(on):
            self._save(key, on)
            for s in self.sw_sync[key]:
                if s is not setter:
                    s(on)
        setter = self._switch(parent, label, bool(self.cfg.get(key, default)), changed)
        self.sw_sync.setdefault(key, []).append(setter)

    def _loadout_guess(self):
        """沒填的那幾組，程式自己推得出的技能：名稱 → 打過的場次開場技能"""
        seen = {}
        try:
            for line in RUNS.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                lo = re.sub(r"\s", "", (r.get("stage") or {}).get("loadout") or "")
                if lo and r.get("start"):
                    seen.setdefault(lo, {})
                    k = tuple(r["start"])
                    seen[lo][k] = seen[lo].get(k, 0) + 1
        except OSError:
            pass
        return {k: list(max(v, key=v.get)) for k, v in seen.items()}

    def _refresh_loadouts(self):
        for w in self.slot_rows.winfo_children():
            w.destroy()
        try:
            cfg = load_cfg()
        except (OSError, ValueError):
            cfg = {}
        names = self._loadout_names()
        manual = cfg.get("loadout_skills") or {}
        owns = cfg.get("loadout_own") or {}
        subs = cfg.get("loadout_sub") or {}
        guess = self._loadout_guess()
        cats = self._categories()
        auto = cfg.get("loadout_auto")
        allow = set(range(1, SLOTS + 1)) if auto is None else {int(x) for x in auto if str(x).isdigit()}
        pri = self._loadout_order(cfg)
        chars = self._slot_chars(cfg)
        self.char_imgs = []
        av = d(32)
        bg = C["card"]
        for i in range(1, SLOTS + 1):
            name = names[i - 1] if i <= len(names) else ""
            # 一組一行：第N組｜頭像｜名稱｜技能（太長會換行）｜按鈕
            row = self._slot_grid(tk.Frame(self.slot_rows, bg=bg))
            row.pack(fill="x", pady=d(3))
            tk.Label(row, text=f"第 {i} 組", bg=bg, fg=C["text"], font=F(10, "bold"), width=6,
                     anchor="w").grid(row=0, column=0, sticky="w")
            # 這組的角色（用這組打過的場次的大廳主角頭像；沒打過就看技能一樣的另一組）
            hold = tk.Frame(row, bg=bg, width=av, height=av)
            hold.pack_propagate(False)
            hold.grid(row=0, column=1, padx=(0, d(8)))
            img = self._char_img(chars.get(i))
            if img:
                tk.Label(hold, image=img, bg=bg, bd=0).pack(expand=True)
            # 名稱：可以直接改（OCR 讀錯、或想先填好）；清空 = 用遊戲讀到的
            v = tk.StringVar(value=name)
            ent = tk.Entry(row, textvariable=v, width=12, relief="flat", bd=0, bg=C["muted"], fg=C["text"],
                           insertbackground=C["text"], highlightthickness=d(1), highlightcolor=C["ring"],
                           highlightbackground=C["muted"])
            ent.grid(row=0, column=2, sticky="w", ipady=d(3))
            for ev in ("<FocusOut>", "<Return>"):
                ent.bind(ev, lambda e, n=i, var=v, old=name: self._save_slot_name(n, var.get(), old))
            sk = manual.get(str(i)) or []
            own = owns.get(str(i))
            if sk:
                txt, fg = "、".join(sk), C["text"]
                if own is not None:
                    stone = [c for c in sk if c not in own]
                    sub = subs.get(str(i)) or []
                    txt = "角色：" + ("、".join(c + ("（副）" if c in sub else "") for c in own) or "無") + \
                          "　飾品：" + ("、".join(stone) or "無")
                else:
                    txt += "（尚未標示角色自帶技能）"
            else:
                auto = list(guess.get(name, [])) + [c for c in cats if name and c in name and c not in guess.get(name, [])]
                txt, fg = ("尚未填寫，可能是：" + "、".join(auto)) if auto else "尚未填技能，不會被換上", C["hint"]
            # 先用：1、2…（沒排是「–」），點一下排到最後、再點取消
            rk = pri.index(i) + 1 if i in pri else 0
            pb = Btn(row, str(rk) if rk else "–", "chip_on" if rk else "chip",
                     lambda n=i: self._flip_order(n), font=F(9, "bold"), padx=10, pady=3, r=CHIP_R)
            pb.minw = pb.font.measure("10") + 2 * pb.padx
            pb.set()
            pb.grid(row=0, column=4, sticky="w")
            # 可換成這組：開關
            sw = tk.Frame(row, bg=bg)
            sw.grid(row=0, column=5, sticky="w")
            self._switch(sw, "", i in allow, lambda on, n=i: self._flip_auto(n))
            Btn(row, "選技能", "chip", lambda n=i: self._pick_skills(n), font=F(9), padx=10, pady=3,
                r=CHIP_R).grid(row=0, column=6, sticky="e")
            sk_lab = tk.Label(row, text=txt, bg=bg, fg=fg, font=F(9), anchor="w", justify="left",
                              wraplength="3i")
            sk_lab.grid(row=0, column=3, sticky="ew", padx=(d(10), 0))
            sk_lab.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width - d(4))))

    @staticmethod
    def _slot_chars(cfg):
        """第幾組 → 角色頭像編號（pXXXX；不知道的組不放）"""
        try:
            import loadouts  # 用到才載入（會連帶載入 numpy）
            names, hist = loadouts.load_names(), loadouts.char_history()
            out = {}
            for i in range(1, SLOTS + 1):
                c = loadouts.char_of(slot=i, cfg=cfg, names=names, hist=hist)
                if c:
                    out[i] = c
            return out
        except Exception:
            return {}

    def _char_img(self, cid):
        """角色頭像（160px）縮成約 32px"""
        if not cid:
            return None
        try:
            img = tk.PhotoImage(file=str(localdata.Store("characters").image(cid)))
            img = img.subsample(max(1, round(img.width() / d(32))))
            self.char_imgs.append(img)
            return img
        except tk.TclError:
            return None

    @staticmethod
    def _loadout_order(cfg):
        """config.json 的 loadout_order：要換配裝時先選的組（前面的先選）"""
        out = []
        for x in cfg.get("loadout_order") or []:
            if str(x).isdigit() and 1 <= int(x) <= SLOTS and int(x) not in out:
                out.append(int(x))
        return out

    def _flip_order(self, slot):
        """沒排的組 → 排到最後；排了的 → 拿掉（後面的往前補）"""
        try:
            pri = self._loadout_order(load_cfg())
            if slot in pri:
                pri.remove(slot)
                msg = f"✓ 第 {slot} 組不排入順序"
            else:
                pri.append(slot)
                msg = f"✓ 第 {slot} 組排在第 {len(pri)} 順位"
            save_keys({"loadout_order": pri})
            self.slot_note.configure(text=msg + ("　順序：" + " → ".join(map(str, pri)) if pri else ""),
                                     fg=C["ok"])
        except Exception as e:
            self.slot_note.configure(text=f"儲存失敗：{e}", fg=C["err"])
        self.after(10, self._refresh_loadouts)

    def _flip_auto(self, slot):
        """第 slot 組可不可以被自動換過去（config.json 的 loadout_auto，沒設定 = 全部可以）"""
        try:
            auto = load_cfg().get("loadout_auto")
            allow = set(range(1, SLOTS + 1)) if auto is None else {int(x) for x in auto if str(x).isdigit()}
            allow ^= {slot}
            save_keys({"loadout_auto": sorted(allow)})
            self.slot_note.configure(text=f"✓ 第 {slot} 組" + ("可被換上" if slot in allow else "不會被換上"),
                                     fg=C["ok"])
        except Exception as e:
            self.slot_note.configure(text=f"儲存失敗：{e}", fg=C["err"])
        self.after(10, self._refresh_loadouts)

    def _save_slot_name(self, slot, txt, old):
        txt = re.sub(r"\s", "", txt)
        if txt == old:
            return
        try:
            lo = json.loads(LOADOUTS.read_text(encoding="utf-8")) if LOADOUTS.exists() else {}
            read = lo.get("names") or []
            ed = dict(lo.get("edited") or {})
            if txt and not (slot <= len(read) and read[slot - 1] == txt):
                ed[str(slot)] = txt
            else:
                ed.pop(str(slot), None)
            lo["edited"] = ed
            LOADOUTS.parent.mkdir(parents=True, exist_ok=True)
            tmp = LOADOUTS.with_suffix(".tmp")
            tmp.write_text(json.dumps(lo, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, LOADOUTS)
            self.slot_note.configure(text=f"✓ 已儲存第 {slot} 組名稱", fg=C["ok"])
        except Exception as e:
            self.slot_note.configure(text=f"儲存失敗：{e}", fg=C["err"])
        self.after(10, self._refresh_loadouts)

    def _center(self, win):
        """小視窗放在面板正中間（不然 Windows 會丟在螢幕左上角），圖示也跟面板一樣給剛好的大小"""
        bind_icon(win)  # 要在 update_idletasks 之前綁：視窗在那裡第一次顯示
        win.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _pick_order(self, key, title, shown, default, extra):
        """小視窗：依序點選項排順序（再點一次取消、後面的往前補），按儲存存成 config 的 key（list）。
        選項是 extra["opts"]，沒給就是技能樹的技能"""
        v = load_cfg().get(key)
        cur = list(v) if isinstance(v, list) else list(default)
        empty = extra.get("empty", "（未選擇，不自動施放大招）")
        win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title(title)
        win.transient(self)
        win.resizable(False, False)
        tk.Label(win, text=title + "？", bg=C["bg"], fg=C["text"], font=F(12, "bold")).pack(anchor="w")
        tk.Label(win, text=extra.get("ask", "依序點選，1 最優先，再點一次取消。只偵測這場有的技能，都沒有時不施放大招。"),
                 bg=C["bg"], fg=C["hint"], font=F(9), wraplength="4.6i", justify="left").pack(anchor="w")
        msg = tk.Label(win, text="", bg=C["bg"], fg=C["text"], font=F(10, "bold"), wraplength="4.6i", justify="left")
        msg.pack(anchor="w", pady=(d(6), d(8)))
        grid = tk.Frame(win, bg=C["bg"])
        grid.pack(fill="x")
        chips = {}

        def paint():
            for c, b in chips.items():
                b.set(f"{cur.index(c) + 1}. {c}" if c in cur else c, "chip_on" if c in cur else "chip")
            msg.configure(text=" → ".join(f"{i + 1}.{s}" for i, s in enumerate(cur)) or empty)

        def flip(c):
            cur.remove(c) if c in cur else cur.append(c)
            paint()
        for i, c in enumerate(extra.get("opts") or self._categories()):
            b = Btn(grid, c, "chip", lambda c=c: flip(c), font=F(9), padx=10, pady=4, r=CHIP_R)
            b.minw = b.font.measure("9. " + c) + 2 * b.padx
            b.grid(row=i // 4, column=i % 4, sticky="w", padx=(0, d(4)), pady=d(2))
            chips[c] = b
        paint()

        def done():
            self._save(key, list(cur))
            shown(cur)
            win.destroy()
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(10), 0))
        Btn(acts, "儲存", "go", done, padx=18, pady=6).pack(side="right")
        Btn(acts, "取消", "ghost", win.destroy, padx=14, pady=6).pack(side="right", padx=(0, d(6)))
        self._center(win)
        dark_titlebar(win)
        win.grab_set()

    @staticmethod
    def _known_bosses():
        """讀過特性或出現過的 Boss：[(編號, 資料)]，最近出現的在前"""
        bosses = [(k, e) for k, e in BOSS_STORE.load().items() if e.get("traits") is not None or e.get("boss_seen")]
        return sorted(bosses, key=lambda kv: kv[1].get("last", ""), reverse=True)

    @staticmethod
    def _boss_name(key, e):
        return (e or {}).get("name") or key

    def _pick_bosses(self, key, title, shown, extra):
        """小視窗：點頭像或名稱勾選 Boss，按儲存存成 config 的 key（[妖魔編號]）"""
        v = load_cfg().get(key)
        cur = list(v) if isinstance(v, list) else []
        win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title(title)
        win.transient(self)
        win.resizable(False, False)
        tk.Label(win, text=title + "？", bg=C["bg"], fg=C["text"], font=F(12, "bold")).pack(anchor="w")
        tk.Label(win, text=extra["ask"], bg=C["bg"], fg=C["hint"], font=F(9), wraplength="5i",
                 justify="left").pack(anchor="w", pady=(0, d(8)))
        bosses = self._known_bosses()
        if not bosses:
            tk.Label(win, text="尚未讀取任何 Boss。按「開始」後，遊戲打開怪物資訊時自動讀取。",
                     bg=C["bg"], fg=C["text"]).pack(anchor="w")
        wrap = tk.Frame(win, bg=C["bg"])
        wrap.pack(fill="both", expand=True)
        cv = tk.Canvas(wrap, bg=C["bg"], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, command=cv.yview, style="Log.Vertical.TScrollbar")
        cv.configure(yscrollcommand=sb.set)
        grid = tk.Frame(cv, bg=C["bg"])
        cv.create_window(0, 0, window=grid, anchor="nw")
        chips, cells, win.imgs = {}, {}, []  # 圖要有人留著參考，不然不顯示

        def paint(k):
            """勾選的：亮藍色外框＋亮藍色按鈕＋✓（只用 chip_on 的深藍底看不出來，擁有者 2026-12-23）"""
            on, name = k in cur, names[k]
            cells[k].configure(highlightbackground=C["go"] if on else C["bg"])
            chips[k].set("✓ " + name if on else name, "go" if on else "chip")

        def flip(k):
            cur.remove(k) if k in cur else cur.append(k)
            paint(k)
        names = {k: self._boss_name(k, e) for k, e in bosses}
        for i, (k, e) in enumerate(bosses):
            cell = cells[k] = tk.Frame(grid, bg=C["bg"], highlightthickness=d(2), padx=d(4), pady=d(4))
            cell.grid(row=i // 4, column=i % 4, padx=d(3), pady=d(3), sticky="nsew")
            try:
                img = tk.PhotoImage(file=str(BOSS_STORE.image(k))).subsample(2 if SCALE >= 1.5 else 3)
                win.imgs.append(img)
                pic = tk.Label(cell, image=img, bg=C["bg"], cursor="hand2")
                pic.pack()
                pic.bind("<Button-1>", lambda _e, k=k: flip(k))
            except tk.TclError:
                pass
            b = chips[k] = Btn(cell, names[k], "chip", lambda k=k: flip(k), font=F(9), padx=10, pady=4, r=CHIP_R)
            b.minw = b.font.measure("✓ " + names[k]) + 2 * b.padx  # 先留 ✓ 的寬度，勾選時版面不跳
            b.pack(pady=(d(2), 0))
            paint(k)
        if bosses:
            grid.update_idletasks()
            w, h = grid.winfo_reqwidth(), grid.winfo_reqheight()
            top = min(h, d(380), self.winfo_screenheight() // 2)  # 太多隻就捲動，視窗別超出螢幕
            cv.configure(width=w, height=top, scrollregion=(0, 0, w, h))
            cv.pack(side="left", fill="both", expand=True)
            if h > top:
                sb.pack(side="right", fill="y")
                cv.bind("<Enter>", lambda e: cv.bind_all("<MouseWheel>", lambda e: cv.yview_scroll(int(-e.delta / 120), "units")))
                cv.bind("<Leave>", lambda e: cv.unbind_all("<MouseWheel>"))
                cv.bind("<Destroy>", lambda e: cv.unbind_all("<MouseWheel>"))

        def done():
            self._save(key, list(cur))
            shown(cur)
            win.destroy()
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(10), 0))
        Btn(acts, "儲存", "go", done, padx=18, pady=6).pack(side="right")
        Btn(acts, "取消", "ghost", win.destroy, padx=14, pady=6).pack(side="right", padx=(0, d(6)))
        self._center(win)
        dark_titlebar(win)
        win.grab_set()

    def _pick_skills(self, slot):
        """小視窗：點技能切換選/不選（最多 5 個），按完成存到 config.json 的 loadout_skills"""
        cfg = load_cfg()
        cur = list((cfg.get("loadout_skills") or {}).get(str(slot)) or [])
        own0 = (cfg.get("loadout_own") or {}).get(str(slot))
        own = [c for c in own0 or [] if c in cur]
        sub = [c for c in (cfg.get("loadout_sub") or {}).get(str(slot)) or [] if c in own]
        win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title(f"第 {slot} 組出戰組合的技能")
        win.transient(self)
        win.resizable(False, False)
        tk.Label(win, text=f"第 {slot} 組帶了哪些技能？（最多 {MAX_SKILLS} 個）", bg=C["bg"], fg=C["text"],
                 font=F(12, "bold")).pack(anchor="w")
        msg = tk.Label(win, text="", bg=C["bg"], fg=C["hint"], font=F(9))
        msg.pack(anchor="w", pady=(d(2), d(8)))
        grid = tk.Frame(win, bg=C["bg"])
        grid.pack(fill="x")
        chips = {}
        tk.Label(win, text=f"哪些是角色自帶的？（最多 {MAX_OWN} 個）",
                 bg=C["bg"], fg=C["text"], font=F(10, "bold")).pack(anchor="w", pady=(d(12), 0))
        tk.Label(win, text="點一下切換：飾品→角色主→角色副。角色副是角色自帶、但沒有專屬強化的技能。",
                 bg=C["bg"], fg=C["hint"], font=F(9), wraplength="4.6i",
                 justify="left").pack(anchor="w", pady=(0, d(4)))
        own_row = tk.Frame(win, bg=C["bg"])
        own_row.pack(fill="x")

        def paint():
            for c, b in chips.items():
                on = c in cur
                b.set(("✓ " if on else "") + c, "chip_on" if on else "chip")
            msg.configure(text=f"已選 {len(cur)}／{MAX_SKILLS}：" + ("、".join(cur) or "（無）"), fg=C["hint"])
            for w in own_row.winfo_children():
                w.destroy()
            if not cur:
                tk.Label(own_row, text="（請先在上方選擇技能）", bg=C["bg"], fg=C["hint"]).pack(side="left")
            for c in cur:
                on = c in own
                tag = ("角色副 " if c in sub else "角色主 ") if on else "飾品 "
                b = Btn(own_row, tag + c, "chip_on" if on else "chip",
                        lambda c=c: flip_own(c), font=F(9), padx=10, pady=4, r=CHIP_R)
                b.minw = b.font.measure("角色副 " + c) + 2 * b.padx
                b.set()
                b.pack(side="left", padx=(0, d(4)))

        def flip_own(c):
            # 飾品 → 角色主技能 → 角色副技能 → 飾品
            if c in sub:
                sub.remove(c)
                own.remove(c)
            elif c in own:
                sub.append(c)
            elif len(own) >= MAX_OWN:
                msg.configure(text=f"角色自帶最多 {MAX_OWN} 個，請先取消一個", fg=C["warn"])
                return
            else:
                own.append(c)
            paint()

        def flip(c):
            if c in cur:
                cur.remove(c)
                if c in own:
                    own.remove(c)
                if c in sub:
                    sub.remove(c)
            elif len(cur) >= MAX_SKILLS:
                msg.configure(text=f"最多 {MAX_SKILLS} 個，請先取消一個", fg=C["warn"])
                return
            else:
                cur.append(c)
            paint()
        for i, c in enumerate(self._categories()):
            b = Btn(grid, c, "chip", lambda c=c: flip(c), font=F(9), padx=10, pady=4, r=CHIP_R)
            b.minw = b.font.measure("✓ " + c) + 2 * b.padx
            b.grid(row=i // 4, column=i % 4, sticky="w", padx=(0, d(4)), pady=d(2))
            chips[c] = b

        def done():
            try:
                c2 = load_cfg()
                ls = dict(c2.get("loadout_skills") or {})
                lo = dict(c2.get("loadout_own") or {})
                lsub = dict(c2.get("loadout_sub") or {})
                lt = dict(c2.get("loadout_t") or {})
                if set(cur) != set(ls.get(str(slot)) or []):  # 開始前檢查只拿這之後的場次來比（_loadout_diff）
                    lt[str(slot)] = time.strftime("%Y-%m-%d %H:%M:%S")
                if cur:
                    ls[str(slot)] = cur
                else:
                    ls.pop(str(slot), None)
                # 一個都沒標 = 還不知道（不是「角色沒有自帶技能」）
                if cur and own:
                    lo[str(slot)] = [c for c in cur if c in own]
                else:
                    lo.pop(str(slot), None)
                subs = [c for c in cur if c in own and c in sub]
                if cur and own and subs:
                    lsub[str(slot)] = subs
                else:
                    lsub.pop(str(slot), None)
                save_keys({"loadout_skills": ls, "loadout_own": lo, "loadout_sub": lsub, "loadout_t": lt})
            except Exception as e:
                msg.configure(text=f"儲存失敗：{e}", fg=C["err"])
                return
            win.destroy()
            self._refresh_loadouts()
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(12), 0))
        Btn(acts, "完成", "go", done, padx=18, pady=6).pack(side="right")
        Btn(acts, "全部清除", "ghost", lambda: (cur.clear(), own.clear(), sub.clear(), paint()), padx=14, pady=6).pack(side="right", padx=(0, d(6)))
        paint()
        self._center(win)
        dark_titlebar(win)
        win.grab_set()

    # ---------- Boss 頁 ----------
    def _boss_page(self, p):
        tk.Label(p, text="首次在怪物資訊出現的 Boss 會讀取特性，選卡時避開會被吸收或免疫的技能。",
                 bg=C["bg"], fg=C["hint"], wraplength="6i", justify="left").pack(anchor="w", pady=(0, d(GAP)))
        wrap = tk.Frame(p, bg=C["bg"])
        wrap.pack(fill="both", expand=True)
        cv = tk.Canvas(wrap, bg=C["bg"], highlightthickness=0, bd=0, height=d(420))
        sb = ttk.Scrollbar(wrap, command=cv.yview, style="Log.Vertical.TScrollbar")
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        self.boss_list = tk.Frame(cv, bg=C["bg"])
        win = cv.create_window(0, 0, window=self.boss_list, anchor="nw")
        self.boss_list.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width - d(4)))
        wheel = lambda e: cv.yview_scroll(int(-e.delta / 120), "units")
        cv.bind("<Enter>", lambda e: cv.bind_all("<MouseWheel>", wheel))
        cv.bind("<Leave>", lambda e: cv.unbind_all("<MouseWheel>"))
        # 卡片等第一次打開 Boss 頁（show_page）才建，啟動快 0.2 秒；清單在固定高度的捲動區裡，不影響視窗大小
        self.boss_imgs, self._boss_mt = [], False  # False ≠ 檔案不存在時的 None，第一次一定會畫

    def _refresh_bosses(self, force=False):
        mt = BOSS_STORE.stamp()
        if mt == self._boss_mt and not force:
            return
        self._boss_mt = mt
        for w in self.boss_list.winfo_children():
            w.destroy()
        self.boss_imgs = []
        bosses = self._known_bosses()
        if not bosses:
            tk.Label(self.boss_list, text="尚未讀取任何 Boss。按「開始」後，遊戲打開怪物資訊時自動讀取。",
                     bg=C["bg"], fg=C["hint"]).pack(anchor="w")
            return
        for k, e in bosses:
            self._boss_card(k, e).pack(fill="x", pady=(0, d(10)))

    def _boss_card(self, key, e):
        box = Box(self.boss_list)
        f, bg = box.inner, C["card"]
        row = tk.Frame(f, bg=bg)
        row.pack(fill="x")
        try:  # 頭像 144px
            img = tk.PhotoImage(file=str(BOSS_STORE.image(key)))
            if SCALE < 1.5:  # 有開 150% 以上的顯示縮放就用原尺寸，不然太小
                img = img.subsample(2)
            self.boss_imgs.append(img)
            tk.Label(row, image=img, bg=bg).pack(side="left", anchor="n", padx=(0, d(14)))
        except tk.TclError:
            pass
        info = tk.Frame(row, bg=bg)
        info.pack(side="left", fill="x", expand=True, anchor="n")
        head = tk.Frame(info, bg=bg)
        head.pack(fill="x")
        tk.Label(head, text=e.get("name") or "（尚未讀取名稱）", bg=bg, fg=C["text"],
                 font=F(12, "bold")).pack(side="left")
        tk.Label(head, text=f"  {key}・出現 {e.get('seen', 0)} 次", bg=bg, fg=C["hint"],
                 font=F(9)).pack(side="left")
        tr = e.get("traits")
        if tr is None:
            tk.Label(info, text="尚未讀取特性，下次打開怪物資訊時讀取", bg=bg, fg=C["warn"]).pack(anchor="w", pady=(d(6), 0))
            Btn(info, "手動填寫", "chip", lambda: self._edit_boss(key), font=F(9), padx=10, pady=3,
                r=CHIP_R).pack(anchor="w", pady=(d(6), 0))
            return box
        grid = tk.Frame(info, bg=bg)
        grid.pack(fill="x", pady=(d(6), 0))
        rows = self._trait_rows(tr)
        if not rows:
            rows = [("", "無特殊特性", C["hint"])]
        for i, (name, text, color) in enumerate(rows):
            tk.Label(grid, text=name, bg=bg, fg=C["hint"], font=F(9)).grid(row=i, column=0, sticky="nw",
                                                                             padx=(0, d(12)), pady=d(1))
            tk.Label(grid, text=text, bg=bg, fg=color, anchor="w", justify="left",
                     wraplength="4.6i").grid(row=i, column=1, sticky="w", pady=d(1))
        acts = tk.Frame(info, bg=bg)
        acts.pack(fill="x", pady=(d(6), 0))
        raw = tk.Label(info, text="\n".join(e.get("traits_raw") or []) or "（無原文）", bg=C["muted"],
                       fg=C["hint"], font=F(9), anchor="w", justify="left", wraplength="5.2i", padx=d(10), pady=d(6))
        note = tk.Label(acts, text="", bg=bg, fg=C["ok"], font=F(9))

        def toggle_raw():
            if raw.winfo_ismapped():
                raw.pack_forget()
                show.set("查看原文")
            else:
                raw.pack(fill="x", pady=(d(6), 0))
                show.set("收起原文")
        show = Btn(acts, "查看原文", "chip", toggle_raw, font=F(9), padx=10, pady=3, r=CHIP_R)
        show.pack(side="left")
        Btn(acts, "手動修改", "chip", lambda: self._edit_boss(key), font=F(9), padx=10, pady=3,
            r=CHIP_R).pack(side="left", padx=(d(6), 0))
        Btn(acts, "重新讀取", "chip", lambda: self._reread_boss(key, note), font=F(9), padx=10, pady=3,
            r=CHIP_R).pack(side="left", padx=(d(6), 0))
        if e.get("traits_manual"):
            tk.Label(acts, text="（已手動修改）", bg=bg, fg=C["hint"], font=F(9)).pack(side="left", padx=(d(8), 0))
        note.pack(side="left", padx=(d(10), 0))
        return box

    @staticmethod
    def _trait_rows(tr):
        """traits → [(欄名, 文字, 顏色)]：免疫/吸收（這些技能打它沒用）、弱點、耐性、其他"""
        el = lambda xs: [x + "遁" if len(x) == 1 else x for x in xs]
        rows = []
        imm = el(tr.get("immune_el", []))
        sts = ["所有狀態異常"] if tr.get("all_status") else tr.get("immune_status", [])
        if imm or sts:
            rows.append(("免疫", "、".join(imm + sts), C["err"]))
        ab = el(tr.get("absorb_el", [])) + tr.get("absorb_skill", [])
        if ab:
            rows.append(("吸收", "、".join(ab) + "（攻擊會使 Boss 回復生命值）", C["err"]))
        if tr.get("weak"):
            rows.append(("弱點", "、".join(f"{el([k])[0]} +{v}%" for k, v in tr["weak"].items()), C["ok"]))
        if tr.get("resist"):
            rows.append(("耐性", "、".join(f"{el([k])[0]} −{v}%" for k, v in tr["resist"].items()), C["warn"]))
        other = (["投射體遮斷（苦無、火球的穿透無效）"] if tr.get("projectile_block") else []) + \
                (["飛行（土遁無法命中）"] if tr.get("flying") else [])
        if other:
            rows.append(("其他", "、".join(other), C["text"]))
        return rows

    def _reread_boss(self, key, note):
        """清掉這隻 Boss 的特性：下次打開「?」時程式會重新點開讀（執行中的也會，stageinfo 會看檔案有沒有被改）"""
        try:
            data = BOSS_STORE.load()
            if key in data:
                data[key]["traits"] = None
                data[key].pop("traits_v", None)
                data[key].pop("traits_manual", None)
                BOSS_STORE.save(data)
            self._refresh_bosses(force=True)
        except (OSError, ValueError) as ex:
            note.configure(text=f"重新讀取失敗：{ex}", fg=C["err"])

    def _multi(self, parent, opts, chosen, label):
        """一列：標題 + 一排可多選的小方塊（chosen 是 list，直接改它）"""
        row = tk.Frame(parent, bg=C["bg"])
        row.pack(fill="x", pady=(d(6), 0))
        tk.Label(row, text=label, bg=C["bg"], fg=C["hint"], font=F(9), width=8, anchor="nw").pack(side="left", anchor="n")
        box = tk.Frame(row, bg=C["bg"])
        box.pack(side="left", fill="x", expand=True)
        chips = {}

        def paint():
            for o, b in chips.items():
                b.set(("✓ " if o in chosen else "") + o, "chip_on" if o in chosen else "chip")

        def flip(o):
            chosen.remove(o) if o in chosen else chosen.append(o)
            paint()
        for i, o in enumerate(opts):
            b = Btn(box, o, "chip", lambda o=o: flip(o), font=F(9), padx=8, pady=2, r=CHIP_R)
            b.minw = b.font.measure("✓ " + o) + 2 * b.padx
            b.grid(row=i // 7, column=i % 7, sticky="w", padx=(0, d(3)), pady=d(1))
            chips[o] = b
        paint()

    def _edit_boss(self, key):
        """手動修改 Boss 特性（OCR 讀錯時）：存進本機的 local/monsters/index.json，標 traits_manual，之後不會被重新解析蓋掉"""
        e = BOSS_STORE.load().get(key) or {}
        tr = dict(e.get("traits") or {})
        els = list("火水雷土風秘光暗")
        sts = ["燃燒", "冰凍", "凍傷", "麻痺", "暈眩", "擊退", "烙印", "束縛", "中毒"]
        cats = self._categories()
        imm_el, imm_st = list(tr.get("immune_el", [])), list(tr.get("immune_status", []))
        ab_el, ab_sk = list(tr.get("absorb_el", [])), list(tr.get("absorb_skill", []))
        flags = [f for f, k in (("所有狀態異常", "all_status"), ("投射體遮斷", "projectile_block"),
                                ("飛行（土遁無法命中）", "flying")) if tr.get(k)]
        fmt = lambda dct: " ".join(f"{k}{v}" for k, v in (dct or {}).items())

        win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title(f"修改 Boss 特性：{e.get('name') or key}")
        win.transient(self)
        win.resizable(False, False)
        top = tk.Frame(win, bg=C["bg"])
        top.pack(fill="x")
        tk.Label(top, text="名稱", bg=C["bg"], fg=C["hint"], font=F(9), width=8, anchor="w").pack(side="left")
        name = tk.StringVar(value=e.get("name", ""))
        ent_style = dict(relief="flat", bd=0, bg=C["muted"], fg=C["text"], insertbackground=C["text"],
                         highlightthickness=d(1), highlightcolor=C["ring"], highlightbackground=C["muted"])
        tk.Entry(top, textvariable=name, width=16, **ent_style).pack(side="left", ipady=d(3))
        tk.Label(top, text=f"  {key}", bg=C["bg"], fg=C["hint"], font=F(9)).pack(side="left")
        self._multi(win, els, imm_el, "免疫屬性")
        self._multi(win, sts, imm_st, "免疫狀態")
        self._multi(win, els, ab_el, "吸收屬性")
        self._multi(win, cats, ab_sk, "吸收技能")
        texts = {}
        for k, label in (("weak", "弱點"), ("resist", "耐性")):
            row = tk.Frame(win, bg=C["bg"])
            row.pack(fill="x", pady=(d(6), 0))
            tk.Label(row, text=label, bg=C["bg"], fg=C["hint"], font=F(9), width=8, anchor="w").pack(side="left")
            texts[k] = tk.StringVar(value=fmt(tr.get(k)))
            tk.Entry(row, textvariable=texts[k], width=30, **ent_style).pack(side="left", ipady=d(3))
            tk.Label(row, text="  例：風100 月光線50", bg=C["bg"], fg=C["hint"], font=F(9)).pack(side="left")
        self._multi(win, ["所有狀態異常", "投射體遮斷", "飛行（土遁無法命中）"], flags, "其他")
        msg = tk.Label(win, text="", bg=C["bg"], fg=C["hint"], font=F(9), anchor="w")
        msg.pack(fill="x", pady=(d(8), 0))

        def parse(txt):
            out = {}
            for k, v in re.findall(r"([^\d\s,，、%]+?)\s*(\d+)", txt):
                k = re.sub(r"(遁術|遁|屬性)$", "", k)
                if k not in els and k not in cats and k not in ("投射體", "全部"):
                    raise ValueError(f"無法辨識「{k}」：請填寫屬性（火水雷土風秘光暗）或技能名稱")
                out[k] = int(v)
            return out

        def save():
            try:
                new = {"weak": parse(texts["weak"].get()), "resist": parse(texts["resist"].get()),
                       "immune_el": imm_el, "immune_status": imm_st, "absorb_el": ab_el, "absorb_skill": ab_sk,
                       "projectile_block": "投射體遮斷" in flags, "flying": "飛行（土遁無法命中）" in flags,
                       "all_status": "所有狀態異常" in flags}
            except ValueError as ex:
                msg.configure(text=str(ex), fg=C["err"])
                return
            try:
                d2 = BOSS_STORE.load()
                ent = d2.setdefault(key, {})
                ent.update(name=name.get().strip(), traits=new, traits_manual=True,
                           traits_t=time.strftime("%Y-%m-%d %H:%M:%S"))
                BOSS_STORE.save(d2)
            except (OSError, ValueError) as ex:
                msg.configure(text=f"儲存失敗：{ex}", fg=C["err"])
                return
            win.destroy()
            self._refresh_bosses(force=True)
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(10), 0))
        Btn(acts, "儲存", "go", save, padx=18, pady=6).pack(side="right")
        Btn(acts, "取消", "ghost", win.destroy, padx=14, pady=6).pack(side="right", padx=(0, d(6)))
        self._center(win)
        dark_titlebar(win)
        win.grab_set()

    # ---------- 開始前檢查 ----------
    def _check_list(self):
        """還沒做好的準備：[(說明, 按鈕文字, 按了做什麼)]，都做好了回傳 []"""
        try:
            cfg = load_cfg()
        except (OSError, ValueError):
            return []
        out = []
        if not cfg.get("game_settings_ok"):  # 遊戲內的設定程式看不到，只能請使用者自己確認一次
            out.append(("遊戲「設置」：特效選「不套用造型專屬特效」、勾選「自動進入最高關卡」",
                        "已設定", self._game_settings_done))
        cats = self._categories()
        manual = cfg.get("loadout_skills") or {}
        if not self._has_loadout():
            out.append(("出戰組合尚未填技能（自動換出戰組合、模擬選卡都需要）",
                        "填寫出戰組合", lambda: self.show_page("出戰組合")))
        else:
            owns = cfg.get("loadout_own") or {}
            miss = sorted((int(k) for k, sk in manual.items() if sk and k not in owns and k.isdigit()))
            if miss:
                out.append((f"第 {'、'.join(map(str, miss))} 組尚未標示角色自帶技能",
                            "標示角色", lambda: self.show_page("出戰組合")))
            for slot, (add, gone) in sorted(self._loadout_diff(cfg, cats).items()):
                a, g = "、".join(add), "、".join(gone)
                if add and gone:
                    text, btn = f"第 {slot} 組出戰組合填入的是{g}，但近 {MISS_RUNS} 場開場皆為{a}", "更換"
                elif gone:
                    text, btn = f"第 {slot} 組出戰組合的{g}已不在開場技能中（近 {MISS_RUNS} 場）", "移除"
                else:
                    text, btn = f"第 {slot} 組出戰組合未填入{a}，但近 {MISS_RUNS} 場技能欄皆有{a}", "補上"
                out.append((text, btn, lambda s=slot, a=add, g=gone: self._fix_loadout_skills(s, a, g)))
        lv = cfg.get("skill_levels") or {}
        if not lv:
            out.append(("尚未讀取忍術等級（權重可能計入不會出現的合成卡）",
                        "讀取等級", lambda: self.show_page("選技能")))
        elif cats and set(cats) - set(lv):
            out.append((f"忍術等級還有 {len(set(cats) - set(lv))} 個技能未讀取",
                        "讀取等級", lambda: self.show_page("選技能")))
        if not self._answered():
            out.append(("選卡尚未套用個人選法：請先在模擬選卡回答幾場", "開啟模擬選卡", self._open_picker))
        else:
            untrained = self._untrained_recent_char(cfg)
            if untrained:
                out.append(("最近使用的角色尚未進行模擬選卡", "開啟模擬選卡",
                            lambda c=untrained: self._open_picker(c if isinstance(c, str) else None)))
        return out

    @staticmethod
    def _slots_named(name, lo):
        """配裝名稱 → 叫這個名稱的組（1 起算）。跟 loadouts.slots_named 一樣比面板改過的和遊戲讀到的名稱、
        沒取名的「5」當第 5 組；不 import loadouts：它會載入 numpy，這裡每 3 秒跑一次"""
        def norm(t):
            return re.sub(r"\s", "", t or "").replace("祕", "秘")
        name = norm(name)
        if not name:
            return []
        read, edited = lo.get("names") or [], lo.get("edited") or {}
        shown = [norm(edited.get(str(i)) or (read[i - 1] if i <= len(read) else "")) for i in range(1, SLOTS + 1)]
        out = {i + 1 for lst in (shown, [norm(n) for n in read]) for i, n in enumerate(lst) if n == name}
        if not out and re.fullmatch(r"\d{1,2}", name) and 1 <= int(name) <= SLOTS:
            out = {int(name)}
        return sorted(out)

    def _run_starts(self):
        """[(配裝名稱, 開始時間, 開場技能, 戰鬥中選到的新技能)]，照時間順序：runs.jsonl 裡開場技能是技能欄／出卡看到的場次
        （history = 用角色以前的補，partial = 程式開始時已在戰鬥中，都不算）。檔案沒變就用上次讀的"""
        try:
            mt = RUNS.stat().st_mtime
        except OSError:
            return []
        if self._runs_cache[0] == mt:
            return self._runs_cache[1]
        out = []
        try:
            for line in RUNS.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                lo = (r.get("stage") or {}).get("loadout")
                # 舊紀錄沒有 start_from（2026-12-11 以前）：當作技能欄看到的
                if lo and r.get("start") and not r.get("partial") and r.get("start_from") != "history":
                    got = {p["node"].split(":")[0] for p in r.get("picks") or [] if p.get("root") and p.get("node")}
                    out.append((lo, r.get("t0") or "", list(r["start"]), got))
        except OSError:
            return []
        self._runs_cache = (mt, out)
        return out

    def _loadout_diff(self, cfg, cats):
        """{第幾組: ([沒填的技能], [已經不在的技能])}：面板「配裝」頁填的跟最近幾場實際的開場技能不一樣的組。
        只看有填技能的組（沒填的另外提醒），而且只看在「選技能」改過那組（loadout_t）之後才開始的場次：
        換飾品先填好、還沒進關時，之前的場次都是舊飾品的。
          沒填的：最近 MISS_RUNS 場技能欄都認出、卻沒填
          不在的：最近 MISS_RUNS 場開場都沒有，而且其中有一場選到「獲得X」（已經有的技能不會再出這張）。
                  光是沒看到不算，多半是技能欄沒認出來（2026-12-12 沙爆颶風的月光線一直都在，卻連續 4 場
                  沒認出）。證據不能是更早的場次（可能後來又裝回去），也不能用「技能欄 5 格滿了、沒有 X」
                  （X 的造型圖示被認成別的技能時一樣會滿）"""
        runs = self._run_starts()
        if not runs:
            return {}
        try:
            lo = json.loads(LOADOUTS.read_text(encoding="utf-8")) if LOADOUTS.exists() else {}
        except (OSError, ValueError):
            lo = {}
        manual, edited = cfg.get("loadout_skills") or {}, cfg.get("loadout_t") or {}
        by_slot, slot_of = {}, {}
        for name, t0, start, got in runs:
            if name not in slot_of:
                s = self._slots_named(name, lo)
                slot_of[name] = s[0] if len(s) == 1 else None  # 同名的不只一組：分不出是哪組
            if slot_of[name] and t0 >= edited.get(str(slot_of[name]), ""):
                by_slot.setdefault(slot_of[name], []).append((start, got))
        out = {}
        for slot, seen in by_slot.items():
            filled = manual.get(str(slot)) or []
            if not filled or len(seen) < MISS_RUNS:
                continue
            last = seen[-MISS_RUNS:]
            add = [c for c in last[-1][0] if c in cats and c not in filled and all(c in s for s, _ in last)]
            gone = [c for c in filled if not any(c in s for s, _ in last) and any(c in got for _, got in last)]
            if len(filled) - len(gone) + len(add) > MAX_SKILLS:
                add = []
            if add or gone:
                out[slot] = (add, gone)
        return out

    def _fix_loadout_skills(self, slot, add, gone):
        """「補上」「移除」「更換」：把 add 加進這組配裝（算飾品給的；角色自帶的到「配裝」頁點技能改）、gone 拿掉"""
        key, a, g = str(slot), "、".join(add), "、".join(gone)
        try:
            cfg = load_cfg()
            new = {k: dict(cfg.get(k) or {}) for k in ("loadout_skills", "loadout_own", "loadout_sub")}
            cur = [c for c in new["loadout_skills"].get(key) or [] if c not in gone]
            new["loadout_skills"][key] = cur + [c for c in add if c not in cur][:MAX_SKILLS - len(cur)]
            for k in ("loadout_own", "loadout_sub"):  # 拿掉的是角色自帶的：標記也拿掉；一個都不剩 = 還不知道，不留空的
                if key in new[k]:
                    new[k][key] = [c for c in new[k][key] if c not in gone]
                    if not new[k][key]:
                        del new[k][key]
            save_keys(new)
        except Exception as e:
            return self._flash(f"儲存失敗：{e}", error=True)
        note = "（視為飾品技能；若是角色自帶技能，請到「出戰組合」頁修改）"
        if add and gone:
            self._flash(f"已將第 {slot} 組出戰組合的{g}更換為{a}{note}")
        elif gone:
            self._flash(f"已從第 {slot} 組出戰組合移除{g}")
        else:
            self._flash(f"已在第 {slot} 組出戰組合補上{a}{note}")
        self._refresh_checks()  # 「配裝」頁切過去時才重畫（show_page）

    def _game_settings_done(self):
        try:
            save_keys({"game_settings_ok": True})
        except Exception as e:
            return self._flash(f"儲存失敗：{e}", error=True)
        self._refresh_checks()

    def _refresh_checks(self):
        """重畫「開始前檢查」卡片；內容沒變就不動（定時呼叫才不會閃）"""
        items = self._check_list()
        key = [t for t, _, _ in items]
        if key == self.check_items:
            return
        self.check_items = key
        f = self.check_box.inner
        for w in f.winfo_children():
            w.destroy()
        if not items:
            self.check_box.pack_forget()
            return
        bg = C["card"]
        tk.Label(f, text="開始前檢查", bg=bg, fg=C["warn"], font=F(10, "bold"), anchor="w").pack(fill="x")
        for text, btn, cmd in items:
            row = tk.Frame(f, bg=bg)
            row.pack(fill="x", pady=(d(6), 0))
            Btn(row, btn, "chip", cmd, font=F(9), padx=10, pady=3, r=CHIP_R).pack(side="right", anchor="n")
            tk.Label(row, text="•", bg=bg, fg=C["text"]).pack(side="left", anchor="n", padx=(0, d(6)))
            # 半形空格換成不換行空格：tkinter 只在半形空格斷行，「566 題（32」會被切在數字中間
            tk.Label(row, text=text.replace(" ", " "), bg=bg, fg=C["text"], anchor="w", justify="left",
                     wraplength="5.2i").pack(side="left", fill="x", expand=True)
        if not self.check_box.winfo_manager():
            self.check_box.pack(fill="x", pady=(0, d(GAP)), before=self.status_box)

    @staticmethod
    def _answered():
        """模擬選卡回答過沒有。每 3 秒查一次，所以不讀內容"""
        try:
            return SIM_LOG.stat().st_size > 0
        except OSError:
            return False

    def _untrained_recent_char(self, cfg):
        """最近一場實戰使用的開場技能（且在出戰組合有填技能）若從未回答過模擬選卡，回傳對應組別的 "@slot"。
        只讀 runs.jsonl 尾端 16 KB，並以 mtime 快取，不拖慢每 3 秒檢查"""
        try:
            rmt = RUNS.stat().st_mtime
            smt = SIM_LOG.stat().st_mtime
        except OSError:
            return None
        lo_sig = repr(cfg.get("loadout_skills"))
        cache = getattr(self, "_untrained_cache", None)
        if cache and cache[0] == (rmt, smt, lo_sig):
            return cache[1]
        import tree as treemod
        norm_set = lambda seq: frozenset(treemod.ALIAS.get(c, c) for c in (seq or ()) if c)
        recent_start = None
        try:
            with open(RUNS, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 16384))
                tail = f.read().decode("utf-8", "replace").splitlines()
            for line in reversed(tail):
                try:
                    rec = json.loads(line)
                    if rec.get("start"):
                        recent_start = norm_set(rec["start"])
                        break
                except ValueError:
                    continue
        except OSError:
            pass
        # 找出開場技能相同的第一個出戰組合 slot（回傳 "@slot" 避免同角色多組時開錯）
        slot = None
        if recent_start:
            for k, sk in sorted((cfg.get("loadout_skills") or {}).items(), key=lambda kv: int(kv[0])):
                if sk and norm_set(sk) == recent_start:
                    slot = int(k)
                    break
        found = False
        if recent_start and slot is not None:
            try:
                with open(SIM_LOG, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        try:
                            st = json.loads(line).get("state") or {}
                            if norm_set(st.get("start")) == recent_start:
                                found = True
                                break
                        except ValueError:
                            continue
            except OSError:
                pass
        res = f"@{slot}" if (recent_start and slot is not None and not found) else None
        self._untrained_cache = ((rmt, smt, lo_sig), res)
        return res

    @staticmethod
    def _sim_answers():
        """模擬選卡的回答：(題數, 場次 id 的集合, 每題 (預測對了幾成, 隨機猜會對幾成) 的清單)；4 選 2 記的是兩個編號"""
        n, runs, graded = 0, set(), []
        try:
            for line in SIM_LOG.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                picked, pred = ({v} if isinstance(v, int) else set(v or []) for v in (rec.get("chosen"), rec.get("pred")))
                if picked:
                    n += 1
                    runs.add(rec.get("run"))
                    if pred:
                        graded.append((len(picked & pred) / len(picked), len(picked) / max(1, len(rec.get("options") or []))))
        except OSError:
            pass
        return n, runs, graded

    def _refresh_tools(self):
        """從 config.json、技能樹、紀錄檔算出兩個工具目前的狀態"""
        try:
            cfg = load_cfg()
        except (OSError, ValueError):
            return
        lv = cfg.get("skill_levels") or {}
        try:
            cats = {n["category"] for n in json.loads(TREE_FILE.read_text(encoding="utf-8"))["nodes"]}
        except (OSError, ValueError, KeyError):
            cats = set()
        t = self.tools["levels"]
        if not lv:
            t["status"].configure(text="尚未讀取")
            t["sub"].configure(text="未讀取的技能視為所有卡片都可能出現")
        elif cats:
            miss = [c for c in self._level_order(cats) if c not in lv]
            t["status"].configure(text=f"已讀取 {len(cats & set(lv))}／{len(cats)} 個技能")
            t["sub"].configure(text=("尚未讀取：" + "、".join(miss)) if miss else "已讀取全部技能")
        else:
            t["status"].configure(text=f"已讀取 {len(lv)} 個技能")
            t["sub"].configure(text="")
        n, runs, graded = self._sim_answers()
        if "loadouts" in self.tools:
            t = self.tools["loadouts"]
            try:
                lo = json.loads(LOADOUTS.read_text(encoding="utf-8"))
                t["status"].configure(text=f"已讀取 {len(lo.get('names') or [])} 組名稱")
                t["sub"].configure(text=lo.get("t", "")[:16])
            except (OSError, ValueError):
                t["status"].configure(text="尚未讀取名稱")
                t["sub"].configure(text="（不讀取也能照順序填技能）")
        t = self.tools["train"]
        t["status"].configure(text=f"已回答 {n} 題（{len(runs)} 場）" if n else "尚未回答")
        recent = graded[-50:]
        hit = ""
        if recent:
            right, rand = (sum(x) / len(recent) for x in zip(*recent))
            hit = f"預測準確率：{right:.0%}（最近 {len(recent)} 題，隨機猜約 {rand:.0%}）"
        t["sub"].configure(text=hit + ("選卡方式：個人選法" if n else "選卡方式：預設（尚未學習）"))

    def _run_tool(self, key, arg):
        """背景跑 auto_skill.py 的單次指令；結果顯示在那個工具的卡片上（也寫進狀態頁的紀錄）"""
        if key in self.tool_busy:
            return
        t = self.tools[key]
        self.tool_busy.add(key)
        t["btn"].set("處理中…", "ghost")
        t["result"].configure(text="", fg=C["hint"])
        p = self._spawn("auto_skill.py", arg, capture=True)
        self.helpers.append(p)

        def rd():
            out = []
            for raw in p.stdout:
                line = raw.decode("utf-8", "replace").rstrip()
                out.append(line)
                self._record(line, "工具")
                self.lines.put(line)
            p.wait()
            self.lines.put(("tool", key, out))

        threading.Thread(target=rd, daemon=True).start()

    def _tool_done(self, key, out):
        t = self.tools[key]
        self.tool_busy.discard(key)
        t["btn"].set(t["text"], "go")
        warn = any(x.startswith("[warn]") or "失敗" in x or "沒有" in x or "未讀取到" in x for x in out)
        msgs = [re.sub(r"^\[\S+?\s*\]\s*", "", x) for x in out if x.strip()]
        if key == "levels":  # 尚未讀取哪些，卡片上面已經有寫
            msgs = [m for m in msgs if not m.startswith(("尚未讀取", "已讀取全部"))]
            self._fill_levels()
        elif key == "loadouts":
            self._refresh_loadouts()
        else:
            msgs = [m for m in msgs if not m.startswith("權重：")]
        t["result"].configure(text="\n".join(msgs[-4:]) or "完成", fg=C["warn"] if warn else C["ok"])
        self._refresh_tools()

    def _status_head(self, f):
        line = tk.Frame(f, bg=C["card"])
        line.pack(fill="x")
        self.dot = tk.Canvas(line, width=d(10), height=d(10), bg=C["card"], highlightthickness=0)
        self.dot.pack(side="left")
        self.state = tk.Label(line, text="已停止", bg=C["card"], fg=C["text"], font=F(13, "bold"))
        self.state.pack(side="left", padx=(d(8), 0))
        self.clock = tk.Label(line, text="", bg=C["card"], fg=C["hint"], font=F(10, fam=self.mono))
        self.clock.pack(side="right")
        self.now = tk.Label(f, text="按「開始」啟動", bg=C["card"], fg=C["hint"], anchor="w")
        self.now.pack(fill="x", pady=(d(6), 0))
        self._paint_dot(C["idle"])

    def _stats(self, parent):
        frame = tk.Frame(parent, bg=C["card"])
        self.stat_labels = {}
        for i, (key, name) in enumerate(STATS):
            frame.columnconfigure(i, weight=1, uniform="stat")
            t = Box(frame, fill=C["muted"], pad=(12, 6), r=10)
            t.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else d(8), 0))
            n = tk.Label(t.inner, text="0", bg=C["muted"], fg=C["text"], font=F(18, "bold"), anchor="w")
            n.pack(fill="x")
            tk.Label(t.inner, text=name, bg=C["muted"], fg=C["hint"], font=F(9), anchor="w").pack(fill="x")
            self.stat_labels[key] = n
        return frame

    def _log(self, parent):
        box = Box(parent, fill=C["log_bg"], pad=(14, 10))
        f = box.inner
        head = tk.Frame(f, bg=C["log_bg"])
        head.pack(fill="x", pady=(0, d(6)))
        tk.Label(head, text="紀錄", bg=C["log_bg"], fg=C["hint"], font=F(9, "bold")).pack(side="left")
        Btn(head, "清除", "chip", self._clear_log, font=F(9), padx=10, pady=2, r=CHIP_R).pack(side="right")
        self.log = tk.Text(f, bg=C["log_bg"], fg=C["text"], insertbackground=C["text"], relief="flat", bd=0,
                           wrap="char", font=F(9), width=56, height=14, state="disabled", spacing1=d(2),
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

    # ---------- 看廣告 ----------
    def _ads_page(self, page):
        """右上「開始看廣告」+ 每個地方一張卡片（開關、獎勵、今日進度，進度讀 logs/ads_today.json）。
        2026-12-18 擁有者選的版面（導覽列一頁）和文字"""
        g = d(GAP)
        self.ads_btn = Btn(self.page_head["看廣告"], "▶  開始看廣告", "go", lambda: self._toggle_run(ads=True),
                           font=F(11, "bold"), padx=18, pady=8, r=14)
        self.ads_btn.pack(side="right")
        grid = tk.Frame(page, bg=C["bg"])
        grid.pack(fill="x")
        self.ads_status = {}
        for i, (key, title, note) in enumerate(ADS_PLACES):
            grid.columnconfigure(i % 2, weight=1, uniform="ads")
            box = Box(grid)
            box.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else g, 0), pady=(0, g))
            line = tk.Frame(box.inner, bg=C["card"])
            line.pack(fill="x")
            self._switch(line, title, bool(self.cfg.get(f"ads_{key}", True)),
                         lambda on, k=key: self._save(f"ads_{k}", on))
            for w in line.winfo_children():   # 標題用粗體（_switch 建的文字）
                if isinstance(w, tk.Label):
                    w.configure(font=F(11, "bold"))
            tk.Label(box.inner, text=note, bg=C["card"], fg=C["hint"], font=F(9), anchor="w").pack(fill="x")
            st = tk.Label(box.inner, text="", bg=C["card"], fg=C["hint"], font=F(10), anchor="w")
            st.pack(fill="x", pady=(d(6), 0))
            self.ads_status[key] = st
        self._link_card(page)
        self._refresh_ads()

    def _link_card(self, page):
        """「攔截廣告網頁」卡片（linkguard.py）：廣告開的 Google Play 下載頁不讓瀏覽器彈出。
        2026-12-20 擁有者要求做成按鈕、按了先說明會影響什麼、要有解除；擁有者選的文字"""
        box = Box(page)
        box.pack(fill="x")
        line = tk.Frame(box.inner, bg=C["card"])
        line.pack(fill="x")
        left = tk.Frame(line, bg=C["card"])
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text="攔截廣告網頁", bg=C["card"], fg=C["text"], font=F(11, "bold"), anchor="w").pack(fill="x")
        tk.Label(left, text="廣告開啟的 Google Play 下載頁不再彈出瀏覽器", bg=C["card"], fg=C["hint"], font=F(9),
                 anchor="w").pack(fill="x")
        self.link_status = tk.Label(left, text="", bg=C["card"], fg=C["hint"], font=F(10), anchor="w")
        self.link_status.pack(fill="x", pady=(d(6), 0))
        self.link_btn = Btn(line, "啟用", "go", self._link_toggle, padx=18, pady=6)
        self.link_btn.pack(side="right", anchor="n")
        self._link_paint()

    def _link_paint(self):
        import linkguard
        try:
            on = linkguard.active()   # 不用 installed()：預設瀏覽器換過或只裝好一部分時會顯示未啟用、按不到解除
        except Exception:
            on = False
        self.link_status.configure(text="狀態：已啟用" if on else "狀態：未啟用", fg=C["ok"] if on else C["hint"])
        self.link_btn.set("解除" if on else "啟用", "ghost" if on else "go")
        self.link_on = on

    def _link_toggle(self):
        import linkguard
        from tkinter import messagebox
        msgs = []
        if self.link_on:   # 解除不用再確認：還原成原本的設定
            try:
                ok = linkguard.uninstall(msgs.append)
            except Exception as e:
                ok, msgs = False, msgs + [str(e)]
            if not ok:
                messagebox.showerror("攔截廣告網頁", "解除失敗：\n" + "\n".join(msgs), parent=self)
            self._link_paint()
            return
        win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title("攔截廣告網頁")
        win.transient(self)
        win.resizable(False, False)
        tk.Label(win, text="啟用攔截廣告網頁？", bg=C["bg"], fg=C["text"], font=F(12, "bold")).pack(anchor="w")
        # 第二段紅字粗體（2026-12-20 擁有者要求）：忘了解除就刪資料夾，所有程式的連結都打不開
        for t, fg, bold in (("啟用後，所有程式開啟的連結都會先經過此工具，只攔截 Google Play 遊戲開啟的下載頁，"
                             "其他連結照常開啟（約慢 0.1 秒）。", C["text"], False),
                            ("搬移或刪除此工具的資料夾前請先按「解除」，否則連結將無法開啟。", C["err"], True)):
            tk.Label(win, text=t, bg=C["bg"], fg=fg, font=F(10, "bold") if bold else F(10), wraplength="4.6i",
                     justify="left").pack(anchor="w", pady=(d(10), 0))

        def go():
            win.destroy()
            try:
                ok = linkguard.install(msgs.append)
            except Exception as e:
                ok, msgs[:] = False, msgs + [str(e)]
            if not ok:
                messagebox.showerror("攔截廣告網頁", "啟用失敗：\n" + "\n".join(msgs), parent=self)
            self._link_paint()
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(14), 0))
        Btn(acts, "確定啟用", "go", go, padx=18, pady=6).pack(side="right")
        Btn(acts, "取消", "ghost", win.destroy, padx=14, pady=6).pack(side="right", padx=(0, d(6)))
        self._center(win)
        dark_titlebar(win)
        win.grab_set()

    def _refresh_ads(self):
        if not getattr(self, "ads_status", None):
            return
        try:
            day = adstate.load()
        except Exception:
            return
        now = time.time()
        for key, lab in self.ads_status.items():
            v = day[key]
            done, left, nxt = v["done"], v["left"], v["next"]
            if key in PER_DAY and left is not None:
                if left == 0:
                    text, fg = "今日已完成", C["ok"]
                else:
                    text = f"{PER_DAY[key] - left}／{PER_DAY[key]}"
                    if nxt and nxt > now:
                        text += f"・下次 {time.strftime('%H:%M', time.localtime(nxt))}"
                    fg = C["text"]
            elif left == 0:
                text, fg = "今日已完成", C["ok"]
            elif done:
                text, fg = f"今日 {done} 支", C["text"]
            else:
                text, fg = "今日尚未確認", C["hint"]
            if lab.cget("text") != text:
                lab.configure(text=text, fg=fg)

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

    def _toggle_run(self, ads=False):
        """ads = 「看廣告」頁的按鈕（auto_skill.py --ads）；執行中兩顆按鈕都是停止"""
        if self.proc and self.proc.poll() is None:
            self._append("[sys ] 停止中…")
            self.stopping = True
            self.proc.terminate()
            return
        if self._update_unfinished():
            return
        try:
            cfg = load_cfg()
        except (OSError, ValueError):
            cfg = {}
        if not ads and (cfg.get("play_target") == "mirror" or cfg.get("cycle")):
            # 陰陽之鏡一定要選屬性和每個屬性的出戰組合
            missing = self._mirror_missing(cfg)
            if missing:
                self.show_page("設定")
                self._show_mirror_warn(missing)
                return
        self.counts = dict.fromkeys(self.counts, 0)
        self._refresh_counts()
        self.stopping = False
        self.prompted.discard("主迴圈")
        self.proc = self._spawn("auto_skill.py", *(["--ads"] if ads else []), capture=True)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self._append(f"[sys ] {time.strftime('%H:%M:%S')} 開始")
        self._set_running(True)
        self.show_page("狀態")

    def _reader(self, proc):
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            self._record(line, "主迴圈")
            self.lines.put(line)
        self.lines.put(("exit", proc.wait()))

    def _record(self, line, source, prefix=""):
        """（背景執行緒）原始輸出寫進 run.log；看到 Python 的 Traceback 就請面板問要不要回報"""
        self.runlog.write(prefix + line)
        if bugreport.TRACEBACK in line:
            self.lines.put(("crash", source))

    def _helper_reader(self, proc, name):
        """模擬選卡的輸出只寫 run.log（不放面板的紀錄框）"""
        for raw in proc.stdout:
            self._record(raw.decode("utf-8", "replace").rstrip(), name, f"[{name}] ")
        code = proc.wait()
        if code not in (0, None) and not self.stopping:
            self.runlog.write(f"[{name}] 結束（代碼 {code}）")

    def _has_loadout(self):
        """有沒有哪一組配裝填了技能樹裡的技能（模擬選卡開場要用；判斷跟 sim.loadout_options 一樣）"""
        try:
            manual = load_cfg().get("loadout_skills") or {}
        except (OSError, ValueError):
            return False
        cats = set(self._categories())
        return any(c in cats or not cats for sk in manual.values() for c in sk or [])

    def _update_unfinished(self):
        """上次更新沒做完（launch.py 會接著做）：先別讓主迴圈、模擬選卡用還沒改好的編號寫紀錄"""
        if not updater.pending_backups():
            return False
        self._append("[warn] 上次更新未完成，請按左下角「更新未完成」重試或略過", "warn")
        self.show_page("狀態")
        self._update_dialog()
        return True

    def _open_picker(self, key=None):
        if self._update_unfinished():
            return
        if not self._has_loadout():  # 還沒填配裝：先去「配裝」頁填，不開瀏覽器
            self.show_page("出戰組合")
            self.lo_warn.pack(anchor="w", pady=(0, d(GAP)), before=self.lo_top)
            return
        self.helpers = [p for p in self.helpers if p.poll() is None]
        args = ("picker.py", "--key", key) if key else ("picker.py",)
        p = self._spawn(*args, capture=True)  # 已經開著的話，它會只開瀏覽器然後自己結束
        self.helpers.append(p)
        threading.Thread(target=self._helper_reader, args=(p, "模擬選卡"), daemon=True).start()
        self._flash("已在瀏覽器開啟模擬選卡")

    def _set_running(self, on, error=None):
        self.run_btn.set("■  停止" if on else "▶  開始", "stop" if on else "go")
        self.ads_btn.set("■  停止" if on else "▶  開始看廣告", "stop" if on else "go")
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
            self.now.configure(text="按「開始」重新執行", fg=C["hint"])
        if not on:
            self.started = None

    def _poll(self):
        try:
            while True:
                line = self.lines.get_nowait()
                if isinstance(line, tuple) and line[0] == "tool":  # 選技能頁的工具跑完了
                    self._tool_done(line[1], line[2])
                    continue
                if isinstance(line, tuple) and line[0].startswith("upd"):  # 檢查更新／更新的輸出
                    self._update_event(*line)
                    continue
                if isinstance(line, tuple) and line[0] == "crash":  # 輸出裡有 Traceback
                    self._offer_report(line[1])
                    continue
                if isinstance(line, tuple):  # 程式結束
                    code = line[1]
                    self._append(f"[sys ] {time.strftime('%H:%M:%S')} 已停止")
                    err = None if self.stopping or code == 0 else f"意外結束（代碼 {code}），請查看下方紀錄"
                    self._set_running(False, err)
                    if err:
                        self.runlog.write(f"[sys ] 主迴圈意外結束（代碼 {code}）")
                        self._offer_report("主迴圈")
                    continue
                self._handle(line)
        except queue.Empty:
            pass
        if time.time() - getattr(self, "checked", 0) > 3:  # 開始前檢查：別頁改了設定、主迴圈存了新圖示
            self.checked = time.time()
            self._refresh_checks()
            self._refresh_ads()
        if self.started:
            s = int(time.time() - self.started)
            self.clock.configure(text=f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")
        self.after(100, self._poll)

    def _handle(self, line):
        m = re.match(r"\[(\S+?)\s*\]\s*(.*)", line)
        tag, msg = (m.group(1), m.group(2)) if m else ("", line)
        tapped_ult = tag == "ult" and "→ 放角色大招" in msg  # 其他 [ult ] 是說明（這場看哪個技能、Boss 出現…）
        if tag == "run":
            end = RUN_END.match(msg)
            if end:  # 進入次數跟通關／失敗一起加，進入 = 通關 + 失敗（「沒看到結果」的不算）
                self.counts["enter"] += 1
                stars, _, lost = end.groups()
                if lost:
                    self.counts["fail"] += 1
                else:  # 結算畫面一定是通關（至少 1 星）；陰陽之鏡只有任務成功、沒有星數
                    self.counts["clear"] += 1
                    if stars and stars.isdigit() and int(stars) >= 3:
                        self.counts["star3"] += 1
            self._refresh_counts()
        if tag == "pick" and msg.startswith("陰陽之鏡") and "→ 選 " in msg:
            # 4 選 2：列出每張卡的分數和選了哪兩張，加上分數最高那張的前兩個理由
            body, chosen = msg.rsplit("→ 選 ", 1)
            opts = re.findall(r"(?:(\S+) )?([+-][\d.]+)(?:\(([^)]*)\))?(?:, |$)",
                              body.split("依局面 ", 1)[1].strip()) if "依局面 " in body else []
            if opts:
                best = max(opts, key=lambda o: float(o[1]))
                line = (f"[pick] 陰陽之鏡 {' / '.join(f'{n} {float(v):+.2f}' for n, v, _ in opts)}  →  {chosen.strip()}"
                        + (f"（{best[0]}：{best[2]}）" if best[2] else ""))
            else:  # 沒有技能樹資料：照優先順序，沒有分數
                line = "[pick] " + msg.replace("沒有技能樹資料，照優先順序：", "").replace("→ 選 ", " →  ")
        elif tag == "pick":  # 原始紀錄很長（含圖示相似度和卡片 id），只留三張卡、分數和選了哪張
            names = re.findall(r"'([^'(]+)\([\d.]+\)", msg)
            chosen = re.search(r"→ 選 ([^\[\s]+)", msg)
            if names and chosen:
                line = f"[pick] {' / '.join(names)}  →  {chosen.group(1)}"
                why = re.search(r"依局面 (.*) →", msg)
                # 依局面選的：每張「卡名 分數」，再附上被選那張（分數最高）的前兩個理由
                opts = re.findall(r"(?:(\S+) )?([+-][\d.]+)(?:\(([^)]*)\))?(?:, |$)", why.group(1)) if why else []
                if len(opts) == len(names):
                    cards = [f"{n or names[j]} {float(v):+.2f}" for j, (n, v, _) in enumerate(opts)]
                    best = max(opts, key=lambda o: float(o[1]))
                    line = f"[pick] {' / '.join(cards)}  →  {best[0] or chosen.group(1)}" + (f"（{best[2]}）" if best[2] else "")
        now = {"pick": "已選擇技能卡：" + msg.split("選 ")[-1].split("[")[0] if "選 " in msg else msg,
               "spin": "已跳過Boss轉盤", "ult": "已施放角色大招" if tapped_ult else ""}.get(tag, msg)  # 其他 [ult ] 只進日誌，不改狀態列
        if tag in ("stat", "auto", "pick", "spin", "ult", "通知", "warn", "鏡", "ad") and now:
            fg = C["err"] if tag == "通知" else C["warn"] if tag == "warn" else C["hint"]
            self.now.configure(text=("⚠ " if fg != C["hint"] else "") + now, fg=fg)
        self._append(line, tag)

    def _refresh_counts(self):
        for k, lab in self.stat_labels.items():
            lab.configure(text=str(self.counts[k]))

    def _append(self, line, tag=None):
        tag = tag or (re.match(r"\[(\S+?)\s*\]", line) or [None, None])[1]
        if tag == "sys":  # 面板自己的訊息（開始、停止），子程式的輸出在讀的時候就寫了
            self.runlog.write(line)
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

    # ---------- 問題回報 ----------
    @staticmethod
    def _blur(e):
        """點到輸入框以外的地方：焦點移到那個視窗本身，輸入框收到 FocusOut 就會存
        （Tk 點標籤、空白處不會搶焦點，不加這個的話游標會一直停在輸入框裡）"""
        w = e.widget
        if not isinstance(w, tk.Misc) or isinstance(w, (tk.Entry, tk.Text, tk.Spinbox, ttk.Entry)):
            return
        try:
            if isinstance(w.focus_get(), (tk.Entry, ttk.Entry)):
                w.winfo_toplevel().focus_set()
        except (KeyError, tk.TclError):  # 下拉選單等 Tk 內部元件
            pass

    def _panel_error(self, typ, val, tb):
        """面板自己的例外：寫進 run.log、問要不要回報（可能在背景執行緒，所以經過佇列）"""
        import traceback
        self.runlog.write("[面板] " + "".join(traceback.format_exception(typ, val, tb)).rstrip())
        self.lines.put(("crash", "面板"))

    def _offer_report(self, source):
        if source in self.prompted:
            return
        self.prompted.add(source)
        self._report_dialog(source)

    def _report_dialog(self, source=None):
        """回報問題的小視窗：寫描述 → 打包 zip（logs/reports/）→ 開 GitHub 新 issue 並顯示步驟（_report_steps），或只開資料夾。
        source 有值 = 程式出錯自動跳出來的"""
        if self.report_win is not None and self.report_win.winfo_exists():
            self.report_win.lift()
            return
        win = self.report_win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title("回報問題")
        win.transient(self)
        win.resizable(False, False)
        head = f"{source}發生錯誤，是否回報？" if source else "回報問題"
        tk.Label(win, text=head, bg=C["bg"], fg=C["err"] if source else C["text"],
                 font=F(12, "bold")).pack(anchor="w")
        tk.Label(win, text="發生了什麼問題？原本預期的結果是？（可不填）", bg=C["bg"], fg=C["hint"],
                 font=F(9)).pack(anchor="w", pady=(d(6), d(4)))
        box = tk.Text(win, bg=C["card"], fg=C["text"], insertbackground=C["text"], relief="flat", bd=0,
                      wrap="char", font=F(10), width=48, height=7, padx=d(8), pady=d(6),
                      highlightthickness=1, highlightbackground=C["muted"], highlightcolor=C["ring"])
        box.pack(fill="x")
        box.focus_set()
        tk.Label(win, text="將打包最近的紀錄、約 3 分鐘內的遊戲截圖、設定和電腦環境。"
                           "上傳到 GitHub 的內容會公開，請先開啟資料夾確認截圖中沒有不想公開的資訊（例如暱稱）。",
                 bg=C["bg"], fg=C["hint"], font=F(9), wraplength="4.6i", justify="left").pack(
            anchor="w", pady=(d(8), 0))
        msg = tk.Label(win, text="", bg=C["bg"], fg=C["err"], font=F(9), wraplength="4.6i", justify="left")
        msg.pack(anchor="w")

        busy = []

        def go(github):
            """在背景執行緒打包：環境資訊要跑 PowerShell 查顯示卡（約 3 秒，最多 20 秒），在 Tk 主執行緒做面板會卡住"""
            if busy:
                return
            busy.append(1)
            desc = box.get("1.0", "end").strip()
            msg.configure(text="打包中…", fg=C["hint"])
            out = {}

            def work():
                try:
                    out["ok"] = bugreport.make_report(desc, github)
                except Exception as e:
                    out["err"] = e
            th = threading.Thread(target=work, daemon=True)
            th.start()

            def done():
                if th.is_alive():
                    self.after(100, done)
                    return
                busy.clear()
                alive = win.winfo_exists()
                if "err" in out:
                    if alive:
                        msg.configure(text=f"打包失敗：{out['err']}", fg=C["err"])
                    else:
                        self._append(f"[warn] 打包問題回報失敗：{out['err']}")
                    return
                path, info = out["ok"]
                if github:
                    import webbrowser
                    webbrowser.open(bugreport.issue_url(desc, info, path.name))
                    self._report_steps(path)
                    self.after(1500, lambda: self._show_file(path))  # 等瀏覽器開好，資料夾才不會被蓋住
                else:
                    self._show_file(path)
                self._append(f"[sys ] 已打包問題回報 {path.name}" + ("，請拖曳到 GitHub 頁面上傳" if github else ""))
                if alive:
                    win.destroy()
            done()
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(10), 0))
        Btn(acts, "打包並開啟 GitHub", "go", lambda: go(True), padx=16, pady=6).pack(side="right")
        Btn(acts, "只打包", "ghost", lambda: go(False), padx=14, pady=6).pack(side="right", padx=(0, d(6)))
        Btn(acts, "取消" if not source else "不回報", "ghost", win.destroy, padx=14, pady=6).pack(side="left")
        self._center(win)
        dark_titlebar(win)

    @staticmethod
    def _show_file(path):
        subprocess.Popen(["explorer", "/select,", str(path)])

    def _report_steps(self, path):
        """GitHub 不能代為上傳：zip 要使用者自己拖。步驟視窗留在最上層的右下角，瀏覽器打開後還看得到"""
        if self.steps_win is not None and self.steps_win.winfo_exists():
            self.steps_win.destroy()
        win = self.steps_win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.withdraw()
        bind_icon(win)
        win.title("回報問題")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        tk.Label(win, text="尚未送出，請完成以下步驟", bg=C["bg"], fg=C["text"], font=F(12, "bold")).pack(anchor="w")
        steps = tk.Frame(win, bg=C["bg"])
        steps.pack(anchor="w")

        def text(parent, t, fg=C["text"], weight="normal"):
            return tk.Label(parent, text=t, bg=C["bg"], fg=fg, font=F(10, weight))
        first = tk.Frame(steps, bg=C["bg"])  # 檔名紅色粗體（2026-12-29 擁有者要求；C["err"] 偏粉不夠紅）
        text(first, "將自動打開的資料夾中").pack(side="left")
        text(first, path.name, "#ff4d4d", "bold").pack(side="left")
        rows = (("1.", first), ("", text(steps, "拖曳到「回報檔案」欄位")),
                ("2.", text(steps, "等待檔案上傳完成（顯示為下載連結）")),
                ("3.", text(steps, "勾選「送出前確認」")),
                ("4.", text(steps, "按 GitHub 頁面的「Create」")))
        for r, (no, w) in enumerate(rows):
            top = d(8) if no else 0
            text(steps, no).grid(row=r, column=0, sticky="w", pady=(top, 0))
            w.grid(row=r, column=1, sticky="w", padx=(d(4), 0), pady=(top, 0))
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(14), 0))
        Btn(acts, "完成", "go", win.destroy, padx=16, pady=6).pack(side="right")
        Btn(acts, "開啟資料夾", "ghost", lambda: self._show_file(path), padx=14, pady=6).pack(side="left")
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        win.geometry(f"+{win.winfo_screenwidth() - w - d(24)}+{win.winfo_screenheight() - h - d(100)}")
        win.deiconify()
        dark_titlebar(win)

    # ---------- 更新（update.py） ----------
    def _check_update(self):
        """背景跑 update.py --check；有新版就把導覽列的「檢查更新」換成「有新版本」"""
        def work():
            try:
                r = subprocess.run([python_exe(), "update.py", "--check"], cwd=ROOT, capture_output=True,
                                   timeout=180, creationflags=NO_WINDOW,
                                   env=dict(os.environ, PYTHONIOENCODING="utf-8"))
                info = json.loads(r.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
            except Exception as e:
                info = {"error": f"檢查更新失敗：{e}"}
            self.lines.put(("upd_info", info))
        threading.Thread(target=work, daemon=True).start()

    def _update_event(self, kind, val):
        if kind == "upd_info":
            self.upd_info = val
            if updater.pending_backups():
                self.upd_btn.set("⚠  更新未完成", "stop")
            elif val.get("available"):
                self.upd_btn.set("⬆  有新版本", "go")
            if self.upd_win is not None and self.upd_win.winfo_exists() and not self.upd_proc:
                self._fill_update()
        elif kind == "upd_line":
            self.runlog.write("[更新] " + val)
            if self.upd_win is not None and self.upd_win.winfo_exists():
                self.upd_text.configure(state="normal")
                self.upd_text.insert("end", val + "\n")
                self.upd_text.see("end")
                self.upd_text.configure(state="disabled")
        elif kind == "upd_exit":
            self.upd_proc = None
            if val == 0:  # 換成新版了：用 start.bat 重開（requirements 有變的話 launch.py 會補裝套件）
                self.runlog.write("[sys ] 更新完成，重新開啟")
                subprocess.Popen(["cmd", "/c", "start.bat"], cwd=ROOT.parent,
                                 creationflags=subprocess.CREATE_NEW_CONSOLE)
                self.destroy()
                return
            if self.upd_win is not None and self.upd_win.winfo_exists() and updater.pending_backups():
                self._fill_update()  # 沒做完：顯示錯誤，換成「重試」／「略過」
            elif self.upd_win is not None and self.upd_win.winfo_exists():
                latest = val == updater.EXIT_LATEST
                self.upd_msg.configure(text="已是最新版本" if latest else
                                       "更新失敗，請查看上方訊息。本機資料已備份，重新開啟面板時會繼續更新。",
                                       fg=C["ok"] if latest else C["err"])
                self.upd_go.set("關閉", "ghost")
                self.upd_go.cmd = self.upd_win.destroy

    def _update_dialog(self):
        if self.upd_win is not None and self.upd_win.winfo_exists():
            self.upd_win.lift()
            return
        win = self.upd_win = tk.Toplevel(self, bg=C["bg"], padx=d(18), pady=d(16))
        win.title("更新")
        win.transient(self)
        win.resizable(False, False)
        tk.Label(win, text="更新", bg=C["bg"], fg=C["text"], font=F(12, "bold")).pack(anchor="w")
        self.upd_ver = tk.Label(win, text="", bg=C["bg"], fg=C["hint"], font=F(9), justify="left")
        self.upd_ver.pack(anchor="w", pady=(d(6), d(4)))
        self.upd_text = tk.Text(win, bg=C["card"], fg=C["text"], relief="flat", bd=0, wrap="char", font=F(9),
                                width=60, height=9, padx=d(8), pady=d(6), highlightthickness=0)
        self.upd_text.pack(fill="x")
        tk.Label(win, text="卡片、Boss、角色頭像、技能圖示（local 資料夾）、設定、模擬選卡的回答和紀錄皆會保留，"
                           "並在更新前備份。執行中的自動選技能和模擬選卡會先停止，更新完成後自動重新開啟。",
                 bg=C["bg"], fg=C["hint"], font=F(9), wraplength="4.8i", justify="left").pack(anchor="w",
                                                                                                pady=(d(8), 0))
        self.upd_msg = tk.Label(win, text="", bg=C["bg"], fg=C["err"], font=F(9), wraplength="4.8i",
                                justify="left")
        self.upd_msg.pack(anchor="w")
        acts = tk.Frame(win, bg=C["bg"])
        acts.pack(fill="x", pady=(d(10), 0))
        self.upd_go = Btn(acts, "更新並重新開啟", "go", self._run_update, padx=16, pady=6)
        self.upd_go.pack(side="right")
        Btn(acts, "取消", "ghost", win.destroy, padx=14, pady=6).pack(side="left")
        # 一直失敗時的退路：放棄上次沒做完的（備份留著），面板才能繼續用；平常不顯示
        self.upd_skip = Btn(acts, "略過", "ghost", self._skip_merge, padx=14, pady=6)
        self._fill_update()
        if self.upd_info is None or self.upd_info.get("error"):  # 還沒檢查過、上次失敗：再檢查一次
            self.upd_info = None
            self._check_update()
        self._center(win)
        dark_titlebar(win)

    def _fill_update(self):
        info = self.upd_info
        self.upd_go.cmd = self._run_update
        self.upd_skip.pack_forget()
        self.upd_text.configure(state="normal")
        self.upd_text.delete("1.0", "end")
        if updater.pending_backups():  # 上次更新沒做完：先處理這個
            err = updater.last_error()
            self.upd_ver.configure(text="上次更新未完成")
            if err:
                self.upd_text.insert("end", err)
                self.upd_skip.pack(side="right", padx=(0, d(8)))
            self.upd_msg.configure(text="更新失敗。請按「重試」；持續失敗時按「略過」（本機資料備份會保留）"
                                   if err else "", fg=C["err"])
            self.upd_go.set("重試", "go")
            self.upd_text.configure(state="disabled")
            return
        if info is None:
            self.upd_ver.configure(text="檢查中…")
            self.upd_go.set("更新並重新開啟", "ghost")
        else:
            self.upd_ver.configure(text=f"目前版本：{info.get('current', '?')}\n最新版本：{info.get('latest', '?')}")
            if info.get("changes"):
                self.upd_text.insert("end", "更新內容：\n" + "\n".join("・" + c for c in info["changes"]))
            problem = info.get("error") or info.get("problem")
            ok = info.get("available") and not problem
            self.upd_msg.configure(text=problem or ("" if ok else "已是最新版本"), fg=C["err"] if problem else C["ok"])
            self.upd_go.set("更新並重新開啟", "go" if ok else "ghost")
        self.upd_text.configure(state="disabled")

    def _run_update(self):
        info = self.upd_info
        resume = bool(updater.pending_backups())  # 上次沒做完：只重跑 --resume（程式可能已經是新版，更新按鈕本來按不了）
        if self.upd_proc or not resume and (not info or not info.get("available") or info.get("error")
                                             or info.get("problem")):
            return
        self.upd_skip.pack_forget()
        self.upd_msg.configure(text="更新中，請勿關閉面板…", fg=C["hint"])
        self.upd_go.set("更新中…", "ghost")
        self.upd_text.configure(state="normal")
        self.upd_text.delete("1.0", "end")
        self.upd_text.configure(state="disabled")
        self.upd_proc = True  # 還在停背景程式，還沒開 update.py：也不能關面板
        self._stop_all()
        procs = [p for p in [self.proc, *self.helpers] if p]

        def work():  # 在背景等，面板不會卡住
            for p in procs:  # 等背景程式真的結束（主迴圈會寫卡片資料庫）
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            proc = self.upd_proc = self._spawn("update.py", *(["--resume"] if resume else []), capture=True)
            for raw in proc.stdout:
                self.lines.put(("upd_line", raw.decode("utf-8", "replace").rstrip()))
            self.lines.put(("upd_exit", proc.wait()))
        threading.Thread(target=work, daemon=True).start()

    def _skip_merge(self):
        """放棄上次沒做完的更新（update.py --skip）：面板才能繼續用；備份資料夾留著"""
        if self.upd_proc or not updater.pending_backups():
            return
        from tkinter import messagebox
        if not messagebox.askyesno("略過", "略過上次未完成的更新後，本機的卡片、Boss、頭像可能未整理完成，"
                                             "紀錄檔中的編號也不會更新。備份保留在 logs\\update_backup。\n\n確定略過？",
                                   parent=self.upd_win):
            return
        try:
            out = subprocess.run([python_exe(), "update.py", "--skip"], cwd=ROOT, capture_output=True, timeout=30,
                                 creationflags=NO_WINDOW, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            for ln in out.stdout.decode("utf-8", "replace").splitlines():
                self.runlog.write("[更新] " + ln)
        except (OSError, subprocess.SubprocessError) as e:
            self.upd_msg.configure(text=f"略過失敗：{e}", fg=C["err"])
            return
        self.upd_btn.set("⟳  檢查更新", "tool")
        self.upd_win.destroy()
        self._flash("已略過，可按「開始」")

    def _stop_all(self):
        self.stopping = True
        for p in [self.proc, *self.helpers]:
            if p and p.poll() is None:
                p.terminate()

    def _end_session(self):
        self._stop_all()
        self._append("[sys ] Windows 正在關機或登出，已停止背景執行的工作")

    def _close(self):
        if self.upd_proc:  # 更新到一半關掉：換了新版卻還沒整理好本機資料
            self._update_dialog()
            self.upd_msg.configure(text="更新中，完成後會自動重新開啟，請勿關閉面板。", fg=C["err"])
            return
        self._stop_all()
        self.destroy()


if __name__ == "__main__":
    Panel().mainloop()
