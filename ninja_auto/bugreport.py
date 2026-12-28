"""
問題回報：平常一直寫的紀錄（logs/run.log、logs/recent_shots/）和按「回報問題」時打包的 zip。

- RunLog：面板把主迴圈、模擬選卡、面板自己的輸出都寫進 run.log，只留最近 KEEP_LINES 行。
- ShotSaver：主迴圈每秒最多存 1 張縮小的截圖，畫面種類變了也存；只留最近 KEEP_SHOTS 張。
  縮圖、存檔、刪舊檔都在背景執行緒做，主迴圈只把畫面丟進佇列（滿了就丟掉，不會等）。
- make_report：打包 run.log、截圖、描述、環境資訊、config.json 到 logs/reports/，只留最近 KEEP_REPORTS 個。
  上傳到 GitHub 用的（github=True）不放 local/ 的圖片，截圖從最新的開始放，不超過 GITHUB_MAX。
- issue_url：GitHub 新 issue 的網址，標題和內文先填好（zip 要使用者自己拖進去，面板的 _report_steps 顯示步驟）。

上傳到 GitHub 的內容是公開的：路徑裡的 Windows 使用者名稱換成 ~（scrub）。截圖裡的遊戲暱稱沒辦法自動遮，
對話框會提醒使用者先看過。
"""
import json
import os
import platform
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
RUN_LOG = LOGS / "run.log"
SHOTS = LOGS / "recent_shots"
HELD = LOGS / "held_shots"      # 讀到購買／抽獎字樣、不敢按叉叉或空白處的畫面（navigate._held），原尺寸。
                                # 可能是好幾天前的，不打包進問題回報（2026-12-24 使用者選的）
REPORTS = LOGS / "reports"
REPO = "Kaikai0522/ninja_meow_auto"
KEEP_LINES, KEEP_SHOTS, KEEP_REPORTS, KEEP_HELD = 3000, 180, 10, 10
SHOT_W, SHOT_GAP = 540, 1.0     # 截圖縮成寬 540；同一種畫面最多每秒 1 張
MAX_URL = 7500                  # GitHub 網址太長會打不開（中文一個字編碼後 9 個字元）
GITHUB_MAX = 24_000_000         # GitHub 附件上限 25 MB，超過會上傳失敗（2026-12-29：#8、#9 拖了 zip 都失敗）
NO_WINDOW = 0x08000000
TRACEBACK = "Traceback (most recent call last)"


def scrub(text):
    """把路徑裡的使用者資料夾（C:\\Users\\某某）換成 ~，大小寫、正反斜線都換"""
    home = str(Path.home())
    for h in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = re.sub(re.escape(h), "~", text, flags=re.I)
    user = os.environ.get("USERNAME")
    if user:  # 其他寫法的路徑（例如 8.3 短檔名、別的磁碟）
        text = re.sub(r"(?i)([\\/]Users[\\/]+)" + re.escape(user) + r"(?=[\\/\"']|$)", r"\1~", text)
    return text


class RunLog:
    """寫 logs/run.log：每行前面加時間，超過 KEEP_LINES 一段就砍掉最舊的"""

    def __init__(self, path=RUN_LOG, keep=KEEP_LINES):
        self.path, self.keep = Path(path), keep
        self.lock = threading.Lock()
        try:
            self.n = len(self.path.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            self.n = 0

    def write(self, line):
        line = scrub(str(line).rstrip("\r\n"))
        stamp = time.strftime("%m-%d %H:%M:%S")
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    for part in line.split("\n"):
                        f.write(f"{stamp} {part}\n")
                        self.n += 1
                if self.n > self.keep + self.keep // 10:  # 多 10% 才砍一次，不要每行都重寫整個檔
                    lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()[-self.keep:]
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    os.replace(tmp, self.path)
                    self.n = len(lines)
            except OSError:
                pass  # 寫紀錄失敗不能讓面板當掉


class ShotSaver:
    """主迴圈用：add(畫面, 畫面種類)。存成 logs/recent_shots/時間_種類_原尺寸.jpg"""

    def __init__(self, folder=SHOTS, keep=KEEP_SHOTS, width=SHOT_W, gap=SHOT_GAP):
        self.folder, self.keep, self.width, self.gap = Path(folder), keep, width, gap
        self.last_t, self.last_kind = 0.0, object()
        self.q = queue.Queue(maxsize=4)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.files = sorted(self.folder.glob("*.jpg"))
        except OSError:
            self.files = []
        threading.Thread(target=self._work, daemon=True).start()

    def add(self, img, kind):
        now = time.time()
        if img is None or (kind == self.last_kind and now - self.last_t < self.gap):
            return
        self.last_t, self.last_kind = now, kind
        try:
            self.q.put_nowait((img, kind, now))
        except queue.Full:
            pass

    def _work(self):
        while True:
            img, kind, t = self.q.get()
            self.save(img, kind, t)

    def save(self, img, kind, t=None):
        """馬上存一張（不排隊）：讀忍術等級、配裝名稱這種跑完就結束的程式用，背景執行緒來不及存"""
        import cv2
        t = time.time() if t is None else t
        try:
            h, w = img.shape[:2]
            small = cv2.resize(img, (self.width, round(h * self.width / w)), interpolation=cv2.INTER_AREA)                 if w > self.width else img
            ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                return
            name = time.strftime("%Y%m%d_%H%M%S", time.localtime(t)) + f"_{int(t * 1000) % 1000:03d}"
            p = self.folder / f"{name}_{kind or '其他'}_{w}x{h}.jpg"
            buf.tofile(str(p))  # 路徑有中文：cv2.imwrite 寫不進去
            self.files.append(p)
            while len(self.files) > self.keep:
                try:
                    self.files.pop(0).unlink()
                except OSError:
                    pass
        except Exception:
            pass  # 存截圖失敗不能影響主迴圈


class RecordingDevice:
    """包住截圖/點擊裝置：每次截圖也存進 logs/recent_shots/（同一種最多每 gap 秒一張，存完才回傳）"""

    def __init__(self, dev, kind, gap=0.5):
        self.dev, self.kind, self.gap, self.last = dev, kind, gap, 0.0
        self.saver = ShotSaver()

    def screencap(self):
        img = self.dev.screencap()
        if img is not None and time.time() - self.last >= self.gap:
            self.last = time.time()
            self.saver.save(img, self.kind)
        return img

    def __getattr__(self, name):
        return getattr(self.dev, name)


def _git(*args):
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8",
                       timeout=5, creationflags=NO_WINDOW)
    return r.stdout.strip() if r.returncode == 0 else None


def version():
    """VERSION 檔的版本號（發佈時 release.py 改）；有 git 再加 commit 短碼＋日期"""
    try:
        ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        ver = ""
    try:
        v = _git("log", "-1", "--format=%h %cd", "--date=short")
        if v:
            dirty = _git("status", "--porcelain", "--untracked-files=no")
            return f"{ver} {v}".strip() + ("（有改過的檔案）" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        pass
    if ver:
        return f"{ver} 下載版"
    newest = max((p.stat().st_mtime for p in ROOT.glob("*.py")), default=0)
    return "下載版，檔案最新修改 " + time.strftime("%Y-%m-%d", time.localtime(newest))


def _adapters():
    """DXGI 列出顯示卡：[(名稱, LUID 字串 '0x高_0x低')]。LUID 用來對 GPU 效能計數器裡的 pid_X_luid_..."""
    import ctypes
    from ctypes import wintypes as W

    class DESC1(ctypes.Structure):
        _fields_ = [("Description", W.WCHAR * 128), ("VendorId", W.UINT), ("DeviceId", W.UINT),
                    ("SubSysId", W.UINT), ("Revision", W.UINT), ("Ded", ctypes.c_size_t),
                    ("DedSys", ctypes.c_size_t), ("Shared", ctypes.c_size_t),
                    ("LuidLow", W.DWORD), ("LuidHigh", W.LONG), ("Flags", W.UINT)]

    def call(obj, idx, restype, *args):  # COM 第 idx 個方法；參數都當成指標大小的整數傳
        vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *[ctypes.c_void_p] * len(args))(vt[idx])
        return fn(obj, *args)

    iid = (ctypes.c_byte * 16).from_buffer_copy(  # IID_IDXGIFactory1 770aae78-f26f-4dba-a829-253c83d1b387
        bytes.fromhex("78ae0a776ff2ba4da829253c83d1b387"))
    fac = ctypes.c_void_p()
    if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(fac)) != 0:
        return []
    out = []
    try:
        i = 0
        while True:
            ad = ctypes.c_void_p()
            if call(fac, 12, ctypes.c_long, i, ctypes.addressof(ad)) != 0:  # EnumAdapters1
                break
            d = DESC1()
            call(ad, 10, ctypes.c_long, ctypes.addressof(d))  # GetDesc1
            call(ad, 2, W.ULONG)  # Release
            if not d.Flags & 2:  # 2 = 軟體轉譯器（Microsoft Basic Render Driver）
                out.append((d.Description, f"0x{d.LuidHigh & 0xffffffff:08x}_0x{d.LuidLow:08x}"))
            i += 1
    finally:
        call(fac, 2, W.ULONG)
    return out


def gpu_info():
    """顯示卡、驅動版本、Google Play 遊戲（crosvm.exe）實際用哪張卡畫。
    2026-12-09：Google Play 遊戲在某些 NVIDIA 卡/驅動上，擷取視窗（Discord、這個工具）會夾著凍結的舊畫面，
    換成內顯畫就正常，所以回報要知道用的是哪張卡、哪版驅動"""
    out = {}
    try:
        ps = ("Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name + '|' + $_.DriverVersion + '|' + "
              "$_.CurrentRefreshRate };'---';"
              "$p = (Get-Process crosvm -ErrorAction SilentlyContinue).Id;"
              "Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine | "
              "Where-Object { $_.UtilizationPercentage -gt 0 } | ForEach-Object { $_.Name + '|' + $_.UtilizationPercentage } |"
              "Where-Object { $n = $_; $p | Where-Object { $n -like \"pid_$($_)_*\" } }")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        txt = (r.stdout or b"").decode("mbcs", "replace")  # Windows PowerShell 5.1 輸出是系統字碼頁
        cards, _, engines = txt.partition("---")
        names = []
        for line in cards.strip().splitlines():
            name, drv, hz = (line.split("|") + ["", "", ""])[:3]
            nv = ""
            if "NVIDIA" in name.upper() and drv.count(".") == 3:  # 32.0.16.1088 → 610.88
                tail = drv.replace(".", "")[-5:]
                nv = f"（NVIDIA {int(tail[:3])}.{tail[3:]}）"
            names.append(f"{name.strip()} 驅動 {drv.strip()}{nv}" + (f"、{hz.strip()} Hz" if hz.strip() else ""))
        out["顯示卡"] = "；".join(names) or "（讀不到）"
        use = {}
        for line in engines.strip().splitlines():
            m = re.search(r"luid_(0x[0-9a-f]+_0x[0-9a-f]+)", line, re.I)
            if m:
                k = m.group(1).lower()
                use[k] = use.get(k, 0) + int(line.rsplit("|", 1)[-1] or 0)
        if use:
            luids = {l: n for n, l in _adapters()}
            out["Google Play 遊戲用的顯示卡"] = "、".join(
                f"{luids.get(k, k)}（{v}%）" for k, v in sorted(use.items(), key=lambda x: -x[1]))
        else:
            out["Google Play 遊戲用的顯示卡"] = "（遊戲沒開，或讀不到）"
    except Exception as e:
        out["顯示卡"] = f"（讀不到：{e}）"
    return out


def mpo_disabled():
    """登錄檔 HKLM\\SOFTWARE\\Microsoft\\Windows\\Dwm 的 OverlayTestMode = 5 就是關掉 MPO（多平面疊加）。
    MPO 開著時 Google Play 遊戲的畫面會被直接送到螢幕的疊加層，DWM 不再合成它，
    擷取視窗（這個工具、Discord）就會夾著凍結的舊畫面，見 docs/dev/device.md"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\Dwm") as k:
            return winreg.QueryValueEx(k, "OverlayTestMode")[0] == 5
    except OSError:
        return False


def mpo_state():
    return "已關閉（OverlayTestMode=5）" if mpo_disabled() else "開著（沒設 OverlayTestMode=5）"


def env_info():
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    shots = sorted(SHOTS.glob("*.jpg")) if SHOTS.exists() else []
    size = re.search(r"_(\d+x\d+)\.jpg$", shots[-1].name) if shots else None
    return {
        "版本": version(),
        "Windows": platform.platform(),
        "Python": platform.python_version(),
        "截圖解析度": size.group(1) if size else "（沒有截圖）",
        **gpu_info(),
        "MPO": mpo_state(),
    }


def make_report(desc="", github=False):
    """打包成 logs/reports/回報_時間.zip，回傳 (zip 路徑, 環境資訊)。
    github=True：要上傳到 GitHub，不放 local/ 的圖片（有的人 30 MB 以上），整個 zip 不超過 GITHUB_MAX"""
    REPORTS.mkdir(parents=True, exist_ok=True)
    info = env_info()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = REPORTS / f"回報_{stamp}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("描述.txt", desc.strip() or "（沒有寫描述）")
        z.writestr("環境.txt", "\n".join(f"{k}：{v}" for k, v in info.items()))
        if RUN_LOG.exists():
            z.writestr("run.log", scrub(RUN_LOG.read_text(encoding="utf-8", errors="replace")))
        cfg = ROOT / "config.json"
        if cfg.exists():
            z.writestr("config.json", scrub(cfg.read_text(encoding="utf-8", errors="replace")))
        # 本機記錄到的卡片、Boss、頭像、技能圖示（作者用 collect.py 收進共用資料，要有圖片才能收）
        local = ROOT / "local"
        kinds = (".json",) if github else (".png", ".json")
        for p in sorted(local.rglob("*")) if local.exists() else []:
            if p.is_file() and p.suffix in kinds and p.name != "installed.json":  # 檔案清單很大、沒用
                try:
                    z.write(p, p.relative_to(ROOT).as_posix(), compress_type=zipfile.ZIP_STORED
                            if p.suffix == ".png" else zipfile.ZIP_DEFLATED)
                except OSError:
                    pass
        # 每支廣告的經過（adwatch.py 的 Record）。logs/ad_history/ 的圖可能是好幾天前的，跟 HELD 一樣不打包
        ads = LOGS / "ad_history.jsonl"
        if ads.exists():
            z.writestr("ad_history.jsonl", scrub(ads.read_text(encoding="utf-8", errors="replace")))
        # 截圖最後放、從最新的開始：放不下時少的是最舊的
        for p in sorted(SHOTS.glob("*.jpg"), reverse=True) if SHOTS.exists() else []:
            try:
                if github and z.fp.tell() + p.stat().st_size > GITHUB_MAX:
                    break
                z.write(p, f"截圖/{p.name}", compress_type=zipfile.ZIP_STORED)  # JPEG 壓不小了
            except OSError:
                pass  # 剛好被輪替刪掉
    for old in sorted(REPORTS.glob("回報_*.zip"))[:-KEEP_REPORTS]:
        try:
            old.unlink()
        except OSError:
            pass
    return path, info


def issue_url(desc, info, zip_name):
    desc = desc.strip()
    first = desc.splitlines()[0][:60] if desc else ""
    title = first or "問題回報 " + time.strftime("%Y-%m-%d %H:%M")
    env = "\n".join(f"- {k}：{v}" for k, v in info.items())
    # 拖 zip 的提示放第一行：以前放在環境後面，回報的人看不到（2026-12-29）
    # 編輯框只顯示純文字，不能上色；** 送出後才變粗體，紅字放在面板的步驟視窗
    head = f"請將自動打開的資料夾中 **{zip_name}** 拖曳到此文字框。沒有這個檔案，將無法查出問題原因\n\n## 發生了什麼事\n"
    tail = f"\n\n## 環境\n{env}\n\n上傳的內容是公開的，請先確認截圖裡沒有不想公開的東西。"
    body_desc = desc or "（沒有寫描述）"

    def build(d):
        q = urllib.parse.urlencode({"title": title, "labels": "bug", "body": head + d + tail})
        return f"https://github.com/{REPO}/issues/new?{q}"
    url = build(body_desc)
    while len(url) > MAX_URL and len(body_desc) > 20:  # 太長：描述砍短，完整的在 zip 的 描述.txt
        body_desc = body_desc[:int(len(body_desc) * 0.8)]
        url = build(body_desc + "…（完整描述在 zip 的 描述.txt）")
    return url


if __name__ == "__main__":  # 手動測試：python bugreport.py → 打包並印出 issue 網址
    sys.stdout.reconfigure(encoding="utf-8")
    p, info = make_report("手動測試")
    print(p)
    print(issue_url("手動測試", info, p.name))
