"""
問題回報：平常一直寫的紀錄（logs/run.log、logs/recent_shots/）和按「回報問題」時打包的 zip。

- RunLog：面板把主迴圈、模擬選卡、面板自己的輸出都寫進 run.log，只留最近 KEEP_LINES 行。
- ShotSaver：主迴圈每秒最多存 1 張縮小的截圖，畫面種類變了也存；只留最近 KEEP_SHOTS 張。
  縮圖、存檔、刪舊檔都在背景執行緒做，主迴圈只把畫面丟進佇列（滿了就丟掉，不會等）。
- make_report：打包 run.log、截圖、描述、環境資訊、config.json 到 logs/reports/，只留最近 KEEP_REPORTS 個。
- issue_url：GitHub 新 issue 的網址，標題和內文先填好（zip 要使用者自己拖進去）。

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
REPORTS = LOGS / "reports"
REPO = "Kaikai0522/ninja_meow_auto"
KEEP_LINES, KEEP_SHOTS, KEEP_REPORTS = 3000, 180, 10
SHOT_W, SHOT_GAP = 540, 1.0     # 截圖縮成寬 540；同一種畫面最多每秒 1 張
MAX_URL = 7500                  # GitHub 網址太長會打不開（中文一個字編碼後 9 個字元）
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
    """有 git 就用 commit 短碼＋日期；用 Download ZIP 下載的沒有 .git，寫「下載版」＋程式檔最新的修改日期"""
    try:
        v = _git("log", "-1", "--format=%h %cd", "--date=short")
        if v:
            dirty = _git("status", "--porcelain", "--untracked-files=no")
            return v + ("（有改過的檔案）" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        pass
    try:  # 用面板「更新」裝過的下載版會記下 commit（update.py）
        inst = json.loads((ROOT / "data" / "installed.json").read_text(encoding="utf-8"))
        return f"下載版 {inst['commit'][:7]} {inst.get('date', '')}".strip()
    except (OSError, ValueError, KeyError):
        pass
    newest = max((p.stat().st_mtime for p in ROOT.glob("*.py")), default=0)
    return "下載版，程式檔最新修改 " + time.strftime("%Y-%m-%d", time.localtime(newest))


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
        "遊戲在哪裡跑": {"adb": "雷電模擬器", "window": "Google Play 遊戲"}.get(cfg.get("device", "adb"), cfg.get("device")),
        "截圖解析度": size.group(1) if size else "（沒有截圖）",
    }


def make_report(desc=""):
    """打包成 logs/reports/回報_時間.zip，回傳 zip 路徑"""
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
        for p in sorted(SHOTS.glob("*.jpg")) if SHOTS.exists() else []:
            try:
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
    tail = (f"\n\n## 環境\n{env}\n\n## 紀錄和截圖\n"
            f"請把 `{zip_name}` 拖到這個框裡上傳（在 `ninja_auto\\logs\\reports` 資料夾）。\n"
            "上傳的內容是公開的，請先確認截圖裡沒有不想公開的東西。")
    body_desc = desc or "（沒有寫描述）"

    def build(d):
        q = urllib.parse.urlencode({"title": title, "labels": "bug", "body": "## 發生了什麼事\n" + d + tail})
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
