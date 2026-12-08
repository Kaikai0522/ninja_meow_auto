"""start.bat 呼叫的啟動器：準備好專案的 Python 虛擬環境（.venv），再開控制面板。

- 第一次執行（還沒有 .venv）：用呼叫它的 Python 建立 .venv，再改用 .venv 的 Python 重跑自己。
- requirements.txt 跟 .venv\\requirements.txt（上次裝好時的複本）不一樣：pip install 補裝。
- 沒有 config.json 時從 config.example.json 複製。
- 用 .venv 的 pythonw 開 panel.py（不開主控台視窗），自己就結束。

只用標準函式庫：第一次執行時還沒有任何套件。
"""
import shutil
import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent      # ninja_auto/
ROOT = HERE.parent
VENV = ROOT / ".venv"
VPY = VENV / "Scripts" / "python.exe"
VPYW = VENV / "Scripts" / "pythonw.exe"
REQ = ROOT / "requirements.txt"
STAMP = VENV / "requirements.txt"           # 上次裝好的 requirements.txt 複本


def in_venv():
    return Path(sys.prefix).resolve() == VENV.resolve()


# 以前裝過、現在不用的套件：opencv-contrib-python 跟 RapidOCR 要的 opencv-python-headless 都裝在 cv2 資料夾，
# 留著會互相蓋掉（opencv-python 同理）；Paddle 三個（2026-12-05 換成 RapidOCR）約 1 GB
OBSOLETE = ["opencv-contrib-python", "opencv-python", "paddleocr", "paddlex", "paddlepaddle"]
# 要用 --no-deps 裝的：windows-capture（Google Play 版截圖）宣告依賴完整版 opencv-python，
# 照 requirements.txt 一起裝會把 opencv-python 拉進來、跟 headless 版互相蓋掉 cv2；它實際只用到 cv2.imwrite
NODEPS = ["windows-capture==2.0.1"]


def install():
    print("安裝套件（第一次要下載約 200 MB，需要幾分鐘）...", flush=True)
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check"]
    subprocess.call(pip + ["install", "--upgrade", "pip", "-q"])
    have = subprocess.run(pip + ["list", "--format=freeze"], capture_output=True, text=True).stdout.lower()
    old = [p for p in OBSOLETE if f"\n{p}==" in "\n" + have]
    if any(p.startswith("opencv") for p in old) and "\nopencv-python-headless==" in "\n" + have:
        old.append("opencv-python-headless")  # 共用 cv2 資料夾，移掉舊的會連 headless 的檔案一起刪：一起移掉再重裝
    if old:  # 先移掉舊的 cv2 再裝，headless 版才會完整裝進去
        subprocess.call(pip + ["uninstall", "-y", "-q", *old])
    if subprocess.call(pip + ["install", "-r", str(REQ)]) != 0:
        return 1
    if subprocess.call(pip + ["install", "--no-deps", *NODEPS]) != 0:
        return 1
    # 先下載文字辨識模型（約 20 MB），免得第一次讀大廳時才下載
    subprocess.call([sys.executable, "-c", "import ocr; ocr.warmup()"], cwd=HERE)
    shutil.copyfile(REQ, STAMP)
    return 0


def main():
    if not in_venv():
        if not VPY.exists():
            print("第一次執行：建立 Python 虛擬環境 .venv ...", flush=True)
            venv.EnvBuilder(with_pip=True).create(VENV)
        # 改用 .venv 的 Python 繼續（裝套件要裝進 .venv）
        return subprocess.call([str(VPY), str(Path(__file__).resolve())])

    if not STAMP.exists() or STAMP.read_bytes() != REQ.read_bytes():
        if install() != 0:
            print("\n安裝失敗。請把上面的錯誤訊息截圖回報；修好後重新執行 start.bat 會接著裝。")
            return 1
        print("安裝完成，開啟控制面板。", flush=True)

    cfg = HERE / "config.json"
    if not cfg.exists():
        shutil.copyfile(HERE / "config.example.json", cfg)

    # 上次更新到一半停掉（關面板、斷電）的先做完；第一次跑新的資料夾結構時把本機資料搬到 local/；
    # 套用作者合併掉的編號（都沒有的話馬上結束）。
    # 失敗的話停下來讓使用者看到錯誤（不然視窗馬上關掉，面板又不讓按「開始」，看不出為什麼）
    if (HERE / "update.py").exists() and subprocess.call([sys.executable, "update.py", "--resume"], cwd=HERE):
        print("\n上次更新沒做完（錯誤在上面）。開啟面板後點左下的「更新沒做完」可以重試或略過。")
        try:
            input("按 Enter 開啟控制面板...")
        except EOFError:
            pass

    subprocess.Popen([str(VPYW), "panel.py"], cwd=HERE, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
