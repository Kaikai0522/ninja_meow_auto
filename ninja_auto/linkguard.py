"""從源頭攔截廣告開的 Play 商店網頁（2026-12-20 擁有者要求：全螢幕看影片時瀏覽器也會跳出來）。

Google Play 遊戲電腦版（Service.exe）收到廣告的開網頁請求就交給 Windows 預設瀏覽器開、還主動把瀏覽器叫到前景，
它自己沒有關掉的設定（Service.exe.config、功能旗標都查過，見 docs/dev/ads.md）。所以改在 Windows 開網址這一步：

- `--install`：預設瀏覽器的 ProgId（http/https 的 UserChoice，例：ChromeHTML）在 HKCU\\Software\\Classes 底下
  另外登記開網址的指令，指到這支程式（HKCU 蓋過 HKLM，不用管理員權限；UserChoice 不動，預設瀏覽器不變）。
  原本的指令存在 local/linkguard.json。
- 開網址時（`--open ProgId 網址`）：網址是 Play 商店頁、而且 Service.log 最近 RECENT 秒內寫了
  「Opening browser with URL <一模一樣的網址>」（確定是遊戲開的）就丟掉、記在 logs/blocked_links.log；
  其他一律照原本的指令開（出任何錯也照開，不能讓連結打不開）。
- `--uninstall`：還原（只刪自己建的登錄機碼）。`--status`：看裝了沒。
- 面板「看廣告」頁最下面「攔截廣告網頁」卡片的「啟用」／「解除」呼叫 `install()`／`uninstall()`、狀態看 `active()`。
只用標準函式庫：每開一次網址都會跑一次，不能載入 OpenCV。
注意：在 Claude 桌面版裡跑，HKCU 的修改只有它自己看得到，要在一般的終端機跑 --install / --uninstall。
"""
import ctypes
import json
import os
import subprocess
import sys
import time
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "local" / "linkguard.json"
BLOCK_LOG = ROOT / "logs" / "blocked_links.log"
SERVICE_LOG = Path(os.environ.get("LINKGUARD_SERVICE_LOG") or
                   Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Play Games" / "Logs" / "Service.log")
OPEN_LINE = "Opening browser with URL "
STORE = ("https://play.google.com/store/", "http://play.google.com/store/", "market://")
RECENT = 15     # Service.log 寫了開網頁之後幾秒內算數
TAIL = 65536    # 讀 Service.log 最後幾 byte
SCHEMES = ("https", "http")


def _cmd_key(progid):
    return rf"Software\Classes\{progid}\shell\open\command"


def _read(root, path):
    return _read_t(root, path)[0]


def _read_t(root, path):
    """(值, 型別)：型別要留著，REG_EXPAND_SZ 的 %ProgramFiles% 之類要展開、還原時也要照原型別寫回"""
    try:
        with winreg.OpenKey(root, path) as k:
            return winreg.QueryValueEx(k, "")
    except OSError:
        return None, winreg.REG_SZ


def _progids():
    out = []
    for s in SCHEMES:
        p = rf"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{s}\UserChoice"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, p) as k:
                v = winreg.QueryValueEx(k, "ProgId")[0]
        except OSError:
            continue
        if v and v not in out:
            out.append(v)
    return out


def _pythonw():
    return Path(sys.executable).with_name("pythonw.exe")


def _mine(progid):
    return f'"{_pythonw()}" "{Path(__file__).resolve()}" --open {progid} "%1"'


def _can_run(log):
    """登錄寫進去的 pythonw + 這支程式真的跑得起來：跑不起來的話裝上去所有連結都打不開"""
    pythonw = _pythonw()
    if not pythonw.is_file():
        log(f"找不到 {pythonw}")
        return False
    try:
        r = subprocess.run([str(pythonw), str(Path(__file__).resolve()), "--check"], timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"無法執行 {pythonw}：{e}")
        return False
    if r.returncode != 0:
        log(f"試跑失敗（結束代碼 {r.returncode}）")
        return False
    return True


def _load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _notify_shell():
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)   # SHCNE_ASSOCCHANGED
    except Exception:
        pass


def _ours(progid):
    cur = _read(winreg.HKEY_CURRENT_USER, _cmd_key(progid))
    return bool(cur and "linkguard.py" in cur)


def installed():
    """預設瀏覽器（http、https）都已經接手了才算"""
    ids = _progids()
    return bool(ids) and all(_ours(p) for p in ids)


def active():
    """還有任何一個 ProgId 被接手（包含預設瀏覽器換掉之前裝的、只裝好一部分的）：面板要給「解除」"""
    return any(_ours(p) for p in set(_load()) | set(_progids()))


def install(log=print):
    """回傳有沒有全部裝好（沒有可接手的 ProgId 也算失敗）"""
    state = _load()
    ids = _progids()
    if not ids:
        log("找不到預設瀏覽器的設定")
        return False
    if not _can_run(log):
        return False
    for progid in ids:
        cur_hkcu, cur_type = _read_t(winreg.HKEY_CURRENT_USER, _cmd_key(progid))
        if cur_hkcu and "linkguard.py" in cur_hkcu:
            log(f"{progid}：已經裝過")
            continue
        orig, orig_type = (cur_hkcu, cur_type) if cur_hkcu else _read_t(winreg.HKEY_LOCAL_MACHINE, _cmd_key(progid))
        if not orig or "%1" not in orig:
            log(f"{progid}：找不到原本開網址的指令，略過")
            continue
        # 記下哪些機碼原本就有：還原時只刪自己建的
        made = []
        parts = ["Software", "Classes", progid, "shell", "open", "command"]
        for i in range(3, len(parts) + 1):
            p = "\\".join(parts[:i])
            try:
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, p))
            except OSError:
                made.append(p)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _cmd_key(progid)) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, _mine(progid))
        state[progid] = {"command": orig, "type": orig_type, "hkcu_old": cur_hkcu, "hkcu_old_type": cur_type,
                         "made": made}
        # 每裝好一個就存：中途出錯時已經改掉的也還原得回來
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"{progid}：已安裝（原本：{orig}）")
    _notify_shell()
    return installed()


def uninstall(log=print):
    """回傳還原後是不是都沒有接手了。local/linkguard.json 不見了（清掉 local/、複製專案沒帶到）也要還原得了：
    登錄還指向這支程式、狀態檔卻沒記的 ProgId，刪掉 HKCU 的開網址指令，回到 HKLM 原本的（2026-12-20 審查）"""
    state = _load()
    for progid in _progids():
        if progid not in state and _ours(progid):
            state[progid] = {"made": [rf"Software\Classes\{progid}\shell\open\command"]}
    for progid, v in state.items():
        if not _ours(progid):
            log(f"{progid}：沒有裝（或已被別的程式改掉），不動")
            continue
        if v.get("hkcu_old"):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _cmd_key(progid)) as k:
                winreg.SetValueEx(k, "", 0, v.get("hkcu_old_type", winreg.REG_SZ), v["hkcu_old"])
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _cmd_key(progid), 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, "")
            except OSError:
                pass
            for p in sorted(v.get("made", []), key=len, reverse=True):   # 由深到淺，只刪空的、自己建的
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, p)
                except OSError:
                    pass
        log(f"{progid}：已還原")
    left = [p for p in state if _ours(p)]
    if not left:
        try:
            STATE.unlink()
        except OSError:
            pass
    _notify_shell()
    return not left


def status():
    for progid in _progids():
        cur = _read(winreg.HKEY_CURRENT_USER, _cmd_key(progid))
        print(f"{progid}：{'已安裝' if cur and 'linkguard.py' in cur else '未安裝'}（{cur or _read(winreg.HKEY_LOCAL_MACHINE, _cmd_key(progid))}）")


# ---------- 開網址 ----------
def _url_from_cmdline(progid):
    """%1 原封不動的內容：從原始命令列取 ProgId 後面的全部（去掉一對引號），跟 Windows 代進原本指令的一模一樣。
    拿不到原始命令列才用 sys.argv"""
    try:
        k = ctypes.windll.kernel32
        k.GetCommandLineW.restype = ctypes.c_wchar_p
        raw = k.GetCommandLineW()
        mark = f" --open {progid} "
        i = raw.find(mark)
        if i >= 0:
            rest = raw[i + len(mark):].strip()
            if len(rest) >= 2 and rest[0] == rest[-1] == '"':
                rest = rest[1:-1]
            return rest
    except Exception:
        pass
    return " ".join(sys.argv[4:]) if len(sys.argv) > 4 else (sys.argv[3] if len(sys.argv) > 3 else "")


def _from_game(url):
    """url 是不是 Google Play 遊戲剛剛開的（Service.log 最近 RECENT 秒內有一模一樣的「Opening browser with URL」）"""
    if not url.lower().startswith(STORE):
        return False
    try:
        size = SERVICE_LOG.stat().st_size
        with open(SERVICE_LOG, "rb") as f:
            f.seek(max(0, size - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return False
    now = time.time()
    for line in reversed(lines):
        if not line.rstrip().endswith(OPEN_LINE + url):
            continue
        try:   # 「261220 06:58:31.027+8 64 INFO …」：當地時間
            t = time.mktime(time.strptime(line[:15], "%y%m%d %H:%M:%S"))
        except ValueError:
            continue
        return -2 <= now - t <= RECENT
    return False


def _launch(progid, url):
    v = _load().get(progid, {})
    tpl, typ = (v["command"], v.get("type", winreg.REG_SZ)) if v.get("command") else \
        _read_t(winreg.HKEY_LOCAL_MACHINE, _cmd_key(progid))
    if not tpl:
        _fallback(url)   # 最後手段（照理不會走到：沒有原本指令的不會安裝）
        return
    if typ == winreg.REG_EXPAND_SZ:   # 跟 Windows 一樣先展開 %ProgramFiles% 之類（展開完才代網址，網址裡的 % 不動）
        tpl = winreg.ExpandEnvironmentStrings(tpl)
    cmd = tpl.replace("%1", url).replace("%L", url).replace("%l", url).replace("%*", "")
    try:   # 前景權限是 Windows 給這支程式的，不會自動轉給瀏覽器：沒交出去，瀏覽器只會在背景開、工作列閃
        ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
    except Exception:
        pass
    try:
        subprocess.Popen(cmd, close_fds=True)
    except OSError:
        _fallback(url)   # 原本的指令跑不起來也要讓連結打得開


def _fallback(url):
    """交給 Windows 開。開網址還是會再叫到這支程式：用環境變數（子程序會繼承）標記，第二層就不再轉手，免得無限循環"""
    if os.environ.get("LINKGUARD_FALLBACK"):
        return
    os.environ["LINKGUARD_FALLBACK"] = "1"
    os.startfile(url)


def handle(progid):
    url = _url_from_cmdline(progid)
    try:
        if _from_game(url):
            BLOCK_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(BLOCK_LOG, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%m-%d %H:%M:%S')} 擋掉遊戲開的網頁 {url}\n")
            return
    except Exception:
        pass
    _launch(progid, url)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--open":
        handle(sys.argv[2])
        sys.exit(0)
    if sys.argv[1:] == ["--check"]:   # install() 試跑用：跑得到這裡就代表 pythonw 和這支程式都能啟動
        sys.exit(0)
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    arg = sys.argv[1] if len(sys.argv) > 1 else "--status"
    {"--install": install, "--uninstall": uninstall}.get(arg, status)()
