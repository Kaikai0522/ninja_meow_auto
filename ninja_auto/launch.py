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


def main():
    if not in_venv():
        if not VPY.exists():
            print("第一次執行：建立 Python 虛擬環境 .venv ...", flush=True)
            venv.EnvBuilder(with_pip=True).create(VENV)
        # 改用 .venv 的 Python 繼續（裝套件要裝進 .venv）
        return subprocess.call([str(VPY), str(Path(__file__).resolve())])

    if not STAMP.exists() or STAMP.read_bytes() != REQ.read_bytes():
        print("安裝套件（第一次要下載約 1 GB，需要幾分鐘）...", flush=True)
        pip = [sys.executable, "-m", "pip", "--disable-pip-version-check"]
        subprocess.call(pip + ["install", "--upgrade", "pip", "-q"])
        if subprocess.call(pip + ["install", "-r", str(REQ)]) != 0:
            print("\n安裝失敗。請把上面的錯誤訊息截圖回報；修好後重新執行 start.bat 會接著裝。")
            return 1
        shutil.copyfile(REQ, STAMP)
        print("安裝完成，開啟控制面板。", flush=True)

    cfg = HERE / "config.json"
    if not cfg.exists():
        shutil.copyfile(HERE / "config.example.json", cfg)

    subprocess.Popen([str(VPYW), "panel.py"], cwd=HERE, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
