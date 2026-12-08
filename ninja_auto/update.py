"""
更新工具：抓 GitHub 上的新版，但保留本機自己記錄到的辨識資料。

卡片、Boss、角色頭像、技能圖示（cards/、monsters/、characters/、skills/）放在版本庫裡大家共用，
主迴圈又會一直往裡面加東西、改出現次數。直接 git pull 會因為 index.json 被改過而失敗，
兩邊各自新增的卡片又都是流水號（c0334），會撞號。所以更新分三步：

  1. 備份：這些資料夾和會被改寫的紀錄檔複製到 logs/update_backup/時間/（只留最近 KEEP_BACKUPS 份）。
  2. 換成新版：
     - 有 git（.git 在、git 指令能用）：資料夾先還原成目前 commit 的樣子，再 git merge --ff-only。
       有改過程式碼或有自己的 commit 就不動，請使用者自己用 git 更新。
     - 下載版（Download ZIP 下載的）：下載 main 的 zip，檔案整個蓋過去；上一版有、新版刪掉、
       本機沒改過的檔案一起刪。版本記在 data/installed.json（不進版本庫）。
  3. 合併回去（merge_data）：拿備份跟新版比，本機新增的才加回去。
     - 卡片：同系列裡是同一張卡（cards.CardDB.find）就對到新版那張；不是就加進去，撞號就換新編號。
     - Boss／角色頭像：找位置後頭像相似（stageinfo.Gallery.match）就是同一隻；手動修改過的 Boss 特性保留本機的。
     - 技能圖示：新版沒有的檔案複製回去；同檔名但內容不同就換個檔名（系列_N.png）。
     - 出現次數、第一次/最後一次看到的時間是本機自己的，保留本機的。
     - 編號有換的，logs/ 裡的紀錄檔和 config.json 一起改（完全等於舊編號的字串才換）。
     「本機新增」= 備份裡的檔案跟上一版（git 的 HEAD 或 installed.json）、新版都不一樣。

中途失敗（斷電、關面板、合併出錯）：備份資料夾裡的 pending.json 記著「還沒合併回去」，這份備份不會被輪替刪掉。
下次 start.bat（launch.py 跑 --resume）或再按更新時先把它合併完；合併可以重跑（已經加回去的會對到自己）。
沒合併完之前面板不讓按「開始」，免得主迴圈用還沒改好的編號寫紀錄。
合併出錯時錯誤記進 pending.json（error），面板的更新視窗顯示出來，可以「重試合併」或「略過」（--skip：
pending.json 改名成 skipped.json，備份留著不刪）。不然合併一直出錯時程式已經是最新版、更新按鈕按不了，就永遠卡住。

指令：
  python update.py --check    印出 JSON：有沒有新版、目前/最新版本、更新內容
  python update.py            更新（面板的「更新」按鈕在背景跑這個，跑完重開 start.bat）
  python update.py --resume   把上次沒合併完的備份合併回去（沒有就什麼都不做）
  python update.py --skip     放棄合併上次沒合併完的備份（備份留著）
"""
import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent          # ninja_auto/
TOP = ROOT.parent                               # 專案根目錄
REPO = "Kaikai0522/ninja_meow_auto"
BRANCH = "main"
API = f"https://api.github.com/repos/{REPO}"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/heads/{BRANCH}"
INSTALLED = ROOT / "data" / "installed.json"    # 下載版：目前版本的 commit 和每個檔案的 hash
BACKUPS = ROOT / "logs" / "update_backup"
KEEP_BACKUPS = 2
# 主迴圈會寫進去、要合併的資料夾（相對 ninja_auto/）；skills/_unknown 不進版本庫，不用管
DATA_DIRS = ["cards", "monsters", "characters", "skills"]
DATA_PREFIX = tuple(f"ninja_auto/{d}/" for d in DATA_DIRS)
NOT_MERGED = ("skills/_unknown",)
# 本機也會改、但用新版蓋掉就好的檔案：技能樹（python tree.py --update 會重抓）
UPSTREAM_WINS = ["data/skill_tree.json"]
PENDING = "pending.json"        # 備份資料夾裡有這個 = 還沒合併回去
SKIPPED = "skipped.json"        # 使用者按了「略過」：不合併，但備份留著（不輪替刪掉）
EXIT_LATEST = 3                 # 已經是最新版（面板看到 0 才重新開啟）
MAIN_LOCK, PICKER_PORT = 8799, 8765   # auto_skill.py 綁的鎖、picker.py 的網頁
NO_WINDOW = 0x08000000


def say(msg):
    """面板在更新中被關掉時管線會斷，寫不出去也要繼續做完"""
    try:
        print(msg, flush=True)
    except (OSError, ValueError):
        pass


def blob_sha(data):
    """跟 git 一樣的檔案 hash（git ls-tree 給的就是這個）"""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_sha(p):
    try:
        return blob_sha(Path(p).read_bytes())
    except OSError:
        return None


def data_files(base):
    """base（ninja_auto 或備份資料夾）底下 DATA_DIRS 的所有檔案，回傳 {相對路徑: Path}"""
    out = {}
    for d in DATA_DIRS:
        for p in (base / d).rglob("*"):
            rel = p.relative_to(base).as_posix()
            if p.is_file() and not rel.startswith(NOT_MERGED):
                out[rel] = p
    return out


# ---------- git ----------
def _git(*args, timeout=60):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    # core.quotepath=off：中文檔名（skills/冰矛.png）照原樣輸出，不要變成八進位跳脫字元
    r = subprocess.run(["git", "-C", str(TOP), "-c", "core.quotepath=off", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}：{(r.stderr or r.stdout).strip()}")
    return r.stdout.rstrip()  # 開頭不能去空白：git status --porcelain 的第一行是「 M 檔名」


def has_git():
    if not (TOP / ".git").exists():
        return False
    try:
        _git("--version", timeout=10)
        return True
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


def _data_path(path):
    """git 的路徑（ninja_auto/cards/...）是不是更新時會處理掉的資料（本機改過也不算改過程式）"""
    rel = path[len("ninja_auto/"):] if path.startswith("ninja_auto/") else None
    return rel is not None and (rel in UPSTREAM_WINS or any(rel.startswith(d + "/") for d in DATA_DIRS))


def git_state(fetch=True):
    """回傳 {mode, current, latest, changes, problem}；problem 是不能自動更新的原因"""
    if fetch:
        _git("fetch", "--quiet", "origin", timeout=120)
    try:
        up = _git("rev-parse", "--abbrev-ref", "@{u}")
    except RuntimeError:
        return {"mode": "git", "changes": [], "problem": "目前的分支沒有對應的遠端分支，請自己用 git 更新"}
    cur = _git("log", "-1", "--format=%h %cd", "--date=short")
    new = _git("log", "-1", "--format=%h %cd", "--date=short", up)
    ahead = int(_git("rev-list", "--count", f"{up}..HEAD") or 0)
    changes = [ln for ln in _git("log", "--format=%cd  %s", "--date=short", f"HEAD..{up}").splitlines() if ln]
    st = {"mode": "git", "current": cur, "latest": new, "changes": changes, "upstream": up}
    dirty = [ln[3:] for ln in _git("status", "--porcelain", "--untracked-files=no").splitlines()
             if ln and not _data_path(ln[3:].strip('"'))]
    if ahead:
        st["problem"] = f"這個資料夾有 {ahead} 個自己的 commit，請自己用 git 更新"
    elif dirty:
        st["problem"] = "改過程式或文件（" + "、".join(dirty[:3]) + (" 等" if len(dirty) > 3 else "") + \
            "），請自己用 git 更新"
    return st


def git_base():
    """目前 commit 裡資料夾的檔案 hash {相對 ninja_auto 的路徑: hash}"""
    out = {}
    for ln in _git("ls-tree", "-r", "HEAD", "--", *[f"ninja_auto/{d}" for d in DATA_DIRS]).splitlines():
        meta, path = ln.split("\t", 1)
        out[path[len("ninja_auto/"):]] = meta.split()[2]
    return out


def git_install(st):
    """資料夾還原成目前 commit（本機的已經備份了），再快轉到遠端的新版"""
    paths = [f"ninja_auto/{d}" for d in DATA_DIRS]
    _git("checkout", "HEAD", "--", *paths, *[f"ninja_auto/{f}" for f in UPSTREAM_WINS])
    _git("clean", "-fdq", "--", *paths)  # 沒加 -x：不進版本庫的 skills/_unknown 不會被刪
    _git("merge", "--ff-only", "--quiet", st["upstream"], timeout=300)


# ---------- 下載版 ----------
def _get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "ninja-meow-auto-updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) and url.startswith(API):
            raise RuntimeError("GitHub 暫時限制查詢次數（沒登入每小時 60 次），請過一小時再試") from e
        raise


def _installed():
    try:
        return json.loads(INSTALLED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def zip_state(walk=False):
    """walk=False（--check，每次開面板都跑）：不知道目前版本時只跟最新版比一次；
    walk=True（真的要更新）才往回找舊版。GitHub API 沒登入每小時只有 60 次"""
    head = json.loads(_get(f"{API}/commits/{BRANCH}"))
    sha, date = head["sha"], head["commit"]["committer"]["date"][:10]
    inst = _installed()
    cur = inst.get("commit")
    if not cur:  # 第一次：找出本機是哪一版
        cur = _adopt(sha, date, walk)
        inst = _installed()
    st = {"mode": "zip", "latest": f"{sha[:7]} {date}", "sha": sha,
          "current": f"{cur[:7]} {inst.get('date', '')}".strip() if cur else "下載版（不知道是哪一版）"}
    changes = []
    if cur and cur != sha:
        try:
            cmp = json.loads(_get(f"{API}/compare/{cur}...{sha}"))
            changes = [f"{c['commit']['committer']['date'][:10]}  {c['commit']['message'].splitlines()[0]}"
                       for c in reversed(cmp.get("commits", []))]
        except Exception:
            pass
    st["changes"] = changes
    return st


ADOPT_MAX = 20  # 沒有 installed.json 時最多往回看幾個舊版（每個一次 GitHub API；沒登入一小時限 60 次）


def _same_code(rel, h):
    """本機的 rel 跟版本庫的 blob h 一樣。換行被轉成 CRLF 的（用 git 匯出、解壓工具轉過）也算一樣"""
    try:
        b = (TOP / rel).read_bytes()
    except OSError:
        return False
    return h in (blob_sha(b), blob_sha(b.replace(b"\r\n", b"\n")))


def _tree(sha):
    tree = json.loads(_get(f"{API}/git/trees/{sha}?recursive=1"))
    if tree.get("truncated"):
        raise RuntimeError("檔案清單太長被截斷")
    return {t["path"]: t["sha"] for t in tree.get("tree", []) if t.get("type") == "blob"}


LOOSE = {f"ninja_auto/{f}" for f in UPSTREAM_WINS}  # 本機會改、更新時用新版蓋掉的（tree.py --update）


def _fit(files):
    """本機跟某一版的檔案清單 files {路徑: hash} 有多像。程式檔有一個不一樣 → None（不是這版）；
    不然回傳 (資料檔對得上的個數, 對不上的個數（不在、或圖片內容不同）)。
    index.json（出現次數本機會改）和 LOOSE 只看在不在。
    圖片要比內容：卡片、頭像是流水號，本機自己新增的 c0200 跟新版的 c0200 檔名一樣、內容不同，
    只看在不在的話，只更新資料的新版會被當成已經裝好（2026-12-09 審查發現）"""
    ok = miss = 0
    for rel, h in files.items():
        if rel.startswith(DATA_PREFIX) or rel in LOOSE:
            loose = rel in LOOSE or rel.endswith("/index.json")
            if (TOP / rel).exists() if loose else _same_code(rel, h):
                ok += 1
            else:
                miss += 1
        elif not _same_code(rel, h):
            return None
    return ok, miss


def _adopt(sha, date, walk):
    """還沒有 installed.json 的下載版：找出本機是哪一版，記進 installed.json。
    先比最新版：程式檔都一樣、資料檔也都對得上 → 已經是最新版。
    walk=True 才往回找舊版（每版一次 API）：程式檔一樣的那幾版裡，「對得上 − 對不上」最多的就是本機那版
    （只更新資料的 commit 程式檔都一樣，要靠圖片分出是哪一版。不能只看對不上最少：舊版的檔案比較少，
    對不上的一定比較少；本機刪掉的卡兩邊都算對不上）。一樣多取舊的：猜舊了只是多下載一次，
    猜新了新版的卡會被當成本機的、本機刪掉的判斷也會錯。
    以前找不到上一版，合併時每張新版沒有的卡片、頭像都被當成本機新增，新版刪掉的垃圾卡又被加回去。
    都對不上（改過程式、或比 ADOPT_MAX 版還舊）回 None：照舊全部當本機新增，寧可多加回去也不弄丟本機的。
    對不上也記進 installed.json（checked），同一個最新版不再重比：不然每次開面板都打二十幾次 API，
    沒登入每小時 60 次很快用完，連更新都會失敗"""
    inst = _installed()
    if inst.get("checked") == sha and (inst.get("walked") or not walk):
        return None
    try:
        files = _tree(sha)
    except Exception:
        return None
    fit = _fit(files)
    if fit is not None and fit[1] == 0:
        save_installed(sha, date, files)
        return sha
    if walk:
        def score(f, i):  # 越小越像；一樣的話舊的（i 大）在前
            return f[1] - f[0], -i
        cands = [(score(fit, 0), sha, date, files)] if fit is not None else []
        try:
            commits = json.loads(_get(f"{API}/commits?sha={BRANCH}&per_page={ADOPT_MAX + 1}"))
        except Exception:
            return None
        for i, c in enumerate(commits):
            if c["sha"] == sha:
                continue
            try:
                old = _tree(c["sha"])
            except Exception:
                return None  # 網路、次數用完：不記下來，下次再找
            f = _fit(old)
            if f is None:
                if cands:  # 程式一樣的版本是連在一起的，再往前程式就不一樣了
                    break
                continue
            cands.append((score(f, i), c["sha"], c["commit"]["committer"]["date"][:10], old))
            if f[1] == 0:  # 全部對得上；更舊的檔案更少、分數只會更差，不用再找
                break
        if cands:
            _, s, d, fl = min(cands, key=lambda x: x[0])
            save_installed(s, d, fl)
            return s
    INSTALLED.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(INSTALLED, json.dumps({"commit": None, "checked": sha, "walked": walk}))
    return None


def download_zip():
    """下載新版 zip，回傳 {相對專案根目錄的路徑: 內容}（先下載完，失敗就什麼都還沒動）"""
    say("下載新版…")
    raw = _get(ZIP_URL, timeout=300)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        prefix = names[0].split("/", 1)[0] + "/"
        return {n[len(prefix):]: z.read(n) for n in names if n.startswith(prefix)}


def zip_install(files):
    """新版的檔案蓋過去；回傳新版的 hash（相對專案根目錄）"""
    base = _installed().get("files", {})
    new = {}
    # 資料夾整個換成新版（本機的已經備份了，等一下合併回去）
    for rel in data_files(ROOT):
        if f"ninja_auto/{rel}" not in files:
            (ROOT / rel).unlink()
    for rel, data in files.items():
        new[rel] = blob_sha(data)
        p = TOP / rel
        if file_sha(p) == new[rel]:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(p, data)
    # 上一版有、新版刪掉的：本機沒改過才刪（資料夾裡的上面已經處理）
    for rel, h in base.items():
        if rel not in files and not rel.startswith(DATA_PREFIX) and file_sha(TOP / rel) == h:
            (TOP / rel).unlink()
    return new


def _write_atomic(p, data):
    """先寫 .tmp 再一次換掉，執行到一半停掉也不會留下寫一半的檔案"""
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    tmp.replace(p)


def save_installed(sha, date, files):
    INSTALLED.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(INSTALLED, json.dumps({"commit": sha, "date": date, "files": files}, ensure_ascii=False))


# ---------- 備份 ----------
LOG_GLOBS = ["logs/*.json", "logs/*.jsonl", "logs/*.csv", "config.json"]


def backup(base):
    """複製一份本機資料，標成「還沒合併回去」（pending.json 記著上一版的 hash，合併要用）"""
    dst = BACKUPS / time.strftime("%Y%m%d_%H%M%S")
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    for d in DATA_DIRS:
        if (ROOT / d).exists():
            shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("_unknown") if d == "skills" else None)
    for g in LOG_GLOBS:
        for p in ROOT.glob(g):
            (tmp / p.parent.relative_to(ROOT)).mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, tmp / p.relative_to(ROOT))
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / PENDING).write_text(json.dumps({"base": base}), encoding="utf-8")
    tmp.rename(dst)  # 複製完才改名：複製到一半停掉的不會被當成備份
    return dst


def prune_backups():
    """只留最近 KEEP_BACKUPS 份；還沒合併回去的那份永遠不刪"""
    old = sorted(p for p in BACKUPS.iterdir() if p.is_dir() and not (p / PENDING).exists()
                 and not (p / SKIPPED).exists())
    for p in old[:-KEEP_BACKUPS]:
        shutil.rmtree(p, ignore_errors=True)


def pending_backups():
    return sorted(p for p in BACKUPS.glob("*") if p.is_dir() and not p.name.endswith(".tmp")
                  and (p / PENDING).exists()) if BACKUPS.exists() else []


def _pending_info(snap):
    try:
        return json.loads((snap / PENDING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def last_error():
    """上次合併失敗的錯誤（面板顯示用）；沒有失敗過回 None"""
    for snap in reversed(pending_backups()):
        err = _pending_info(snap).get("error")
        if err:
            return err
    return None


def skip():
    """放棄合併：pending.json 改名成 skipped.json，備份資料夾留著（裡面是更新前的卡片、紀錄，可以自己找回來）"""
    todo = pending_backups()
    for snap in todo:
        (snap / PENDING).replace(snap / SKIPPED)
        say(f"略過合併，本機資料的備份留在 {snap}")
    return len(todo)


# ---------- 合併 ----------
STATS = ("seen", "first", "last")


def _add_stats(acc, key, e):
    """本機的出現次數/時間（同一個新編號可能對到好幾筆本機的，加起來）"""
    a = acc.setdefault(key, {})
    for k, v in e.items():
        if k == "first" and v:
            a[k] = min(a.get(k) or v, v)
        elif k == "last" and v:
            a[k] = max(a.get(k) or v, v)
        elif k in ("seen", "boss_seen", "count") and isinstance(v, int):
            a[k] = a.get(k, 0) + v


def _combine(a, b):
    """兩個舊編號換成同一個新編號、在紀錄裡撞在一起時合起來：次數加總、dict 逐項合併、其他留前面那個"""
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = _combine(out[k], v) if k in out else v
        return out
    if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool):
        return a + b
    if isinstance(a, str) and isinstance(b, str) and len(a) == len(b) == 19 and a[4] == "-":  # 時間：留晚的
        return max(a, b)
    return a


def _next_id(prefix, *taken):
    n = max([int(k[1:]) for t in taken for k in t if k[:1] == prefix and k[1:].isdigit()] + [0]) + 1
    return f"{prefix}{n:04d}"


class Merger:
    def __init__(self, snap):
        """snap = 備份資料夾（更新前本機的樣子）；它的 pending.json 有上一版的 hash {相對 ninja_auto 的路徑: hash}"""
        self.snap = snap
        self.base = json.loads((snap / PENDING).read_text(encoding="utf-8")).get("base") or {}
        self.mapping = {}   # 舊編號 → 新編號（None = 新版刪掉了）
        self.report = []

    def local_new(self, rel):
        """備份裡這個檔案是本機新增/改過的（跟上一版、新版都不一樣）"""
        h = file_sha(self.snap / rel)
        return h is not None and h != self.base.get(rel) and h != file_sha(ROOT / rel)

    def local_removed(self, rel):
        """上一版就有、本機刪掉了（模擬選卡網頁手動刪除／合併、主迴圈自動合併重複卡、自己刪檔），新版也沒改過：
        換成新版時它會被放回來，要再拿掉。新版改過的（作者重新截過圖）就用新版的"""
        return rel in self.base and (self.snap / rel.split("/")[0]).is_dir() and not (self.snap / rel).exists() \
            and file_sha(ROOT / rel) == self.base[rel]

    def cards(self):
        import cards as cm
        idx = self.snap / "cards" / "index.json"
        if not idx.exists():
            return
        local = json.loads(idx.read_text(encoding="utf-8"))
        db = cm.CardDB()
        stats, added, mapped = {}, 0, 0
        for cid, e in sorted(local.items()):
            png = self.snap / "cards" / f"{cid}.png"
            if not png.exists():
                continue
            new_here = self.local_new(f"cards/{cid}.png")
            if not new_here and cid in db.data:
                _add_stats(stats, cid, {k: e.get(k) for k in STATS})
                continue
            img = cm._imread(png)
            target = db.find(img, e.get("family", ""), masks=cm._masks(img), loose=True, read=lambda e=e: e)
            if target is None and not new_here:
                self.mapping[cid] = None  # 新版刪掉的垃圾卡
                continue
            if target is None:
                target = cid if cid not in db.data and f"cards/{cid}.png" not in self.base \
                    else _next_id("c", db.data, local)
                shutil.copy2(png, db.image_path(target))
                icon = self.snap / "cards" / f"{cid}_icon.png"
                if icon.exists():
                    shutil.copy2(icon, cm.CARD_DIR / f"{target}_icon.png")
                db.data[target] = dict(e)
                db._mask_cache.pop(target, None)
                added += 1
            else:
                mapped += 1
            if target != cid:
                self.mapping[cid] = target
            _add_stats(stats, target, {k: e.get(k) for k in STATS})
        for k, s in stats.items():
            if k in db.data:
                db.data[k].update(s)
        # 本機刪掉／合併掉的卡別加回來。紀錄檔不動，跟更新前本機的樣子一樣
        # （CardDB.merge/delete 當時只改了 picks.csv；合併到哪張這裡也不知道）。
        # 本機有卡對到它的就留著：例如本機的 c0210 合併了上一版的 c0050，這次 c0210 對回 c0050
        keep = set(stats) | {v for v in self.mapping.values() if v}
        removed = 0
        for cid in [c for c in db.data if c not in keep and self.local_removed(f"cards/{c}.png")]:
            db.data.pop(cid)
            db._mask_cache.pop(cid, None)
            for suffix in (".png", "_icon.png"):
                (cm.CARD_DIR / f"{cid}{suffix}").unlink(missing_ok=True)
            removed += 1
        db.save()
        self.report.append(f"卡片：保留本機新增 {added} 張，對到新版已有的 {mapped} 張，本機刪掉的 {removed} 張不加回來")

    def gallery(self, folder, prefix, label):
        import cv2
        import stageinfo as si
        idx = self.snap / folder / "index.json"
        if not idx.exists():
            return
        local = json.loads(idx.read_text(encoding="utf-8"))
        g = si.Gallery(folder, prefix)
        stats, added = {}, 0
        for k, e in sorted(local.items()):
            png = self.snap / folder / f"{k}.png"
            if not png.exists():
                continue
            new_here = self.local_new(f"{folder}/{k}.png")
            target = k if not new_here and k in g.data else None
            if target is None:
                # 兩邊的頭像可能是不同截圖方式存的，位置差幾個像素：用 match 找位置再比（見 stageinfo.Gallery.match）
                img = si._imread(png)
                P = 12
                best, s, _ = g.match(cv2.copyMakeBorder(img, P, P, P, P, cv2.BORDER_REPLICATE), P)
                th = si.CHAR_NEW_TH if folder == "characters" else si.MATCH_TH
                target = best if s >= th else None
            if target is None and not new_here:  # 上一版就有、新版刪掉了（跟卡片一樣不加回去）
                self.mapping[k] = None
                continue
            if target is None:
                target = k if k not in g.data and f"{folder}/{k}.png" not in self.base \
                    else _next_id(prefix, g.data, local)
                shutil.copy2(png, g.dir / f"{target}.png")
                g.data[target] = dict(e)
                g.vecs[target], g.imgs[target] = si._vec(img), img
                added += 1
            else:
                u = g.data[target]
                if e.get("name") and not u.get("name"):
                    u["name"] = e["name"]
                # 使用者手動改過的 Boss 特性、或新版還沒讀到特性的，用本機的
                if e.get("traits_manual") or (e.get("traits") and not u.get("traits")):
                    for f in ("traits", "traits_raw", "traits_t", "traits_v", "traits_manual"):
                        if f in e:
                            u[f] = e[f]
            if target != k:
                self.mapping[k] = target
            _add_stats(stats, target, {f: v for f, v in e.items() if f in STATS + ("boss_seen",)})
        for k, s in stats.items():
            if k in g.data:
                g.data[k].update(s)
        keep = set(stats) | {v for v in self.mapping.values() if v}
        removed = 0
        for k in [k for k in g.data if k not in keep and self.local_removed(f"{folder}/{k}.png")]:
            g.data.pop(k)
            g.vecs.pop(k, None)
            g.imgs.pop(k, None)
            (g.dir / f"{k}.png").unlink(missing_ok=True)
            removed += 1
        g._save()
        self.report.append(f"{label}：保留本機新增 {added} 個" + (f"，本機刪掉的 {removed} 個不加回來" if removed else ""))

    def icons(self):
        added = 0
        for rel, p in sorted(data_files(self.snap).items()):
            if not rel.startswith("skills/") or not self.local_new(rel):
                continue
            dst = ROOT / rel
            same_dir = {file_sha(q) for q in dst.parent.glob("*.png")} if dst.parent.exists() else set()
            if file_sha(p) in same_dir:  # 新版已經有一樣的圖（可能換了檔名）
                continue
            if dst.exists():
                name, k = p.stem.split("_")[0], 2
                while (dst.parent / f"{name}_{k}{p.suffix}").exists():
                    k += 1
                dst = dst.parent / f"{name}_{k}{p.suffix}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            added += 1
        removed = 0
        for rel in [r for r in self.base if r.startswith("skills/") and self.local_removed(r)]:
            (ROOT / rel).unlink(missing_ok=True)
            removed += 1
        self.report.append(f"技能圖示：保留本機新增 {added} 個" + (f"，本機刪掉的 {removed} 個不加回來" if removed else ""))

    # 紀錄檔裡的編號
    def _remap(self, v):
        if isinstance(v, str):
            return self.mapping.get(v, v)
        if isinstance(v, list):
            return [self._remap(x) for x in v]
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                k2 = self.mapping.get(k, k)
                if k2 is None:
                    continue
                x = self._remap(x)
                out[k2] = _combine(out[k2], x) if k2 in out else x  # 兩個舊編號對到同一個新編號：合起來
            return out
        return v

    def rewrite_logs(self):
        """改寫紀錄檔裡的編號。一律拿備份裡的那份來改：中途停掉重跑時不會改兩次
        （改兩次會連鎖：c0202→c0201 改完，再改一次 c0201→c0204 又會把它換掉）。
        合併完之前面板不讓主迴圈、模擬選卡開始，紀錄檔在備份之後不會多出新的內容"""
        if not self.mapping:
            return
        n = 0
        for g in LOG_GLOBS:
            for src in self.snap.glob(g):
                p = ROOT / src.relative_to(self.snap)
                text = src.read_text(encoding="utf-8-sig" if p.suffix == ".csv" else "utf-8")
                if not any(k in text for k in self.mapping):
                    continue
                if p.suffix == ".csv":
                    import csv
                    rows = list(csv.reader(io.StringIO(text)))
                    rows = [[c if c not in self.mapping else (self.mapping[c] or "") for c in r] for r in rows]
                    buf = io.StringIO()
                    csv.writer(buf, lineterminator="\n").writerows(rows)
                    out, enc = buf.getvalue(), "utf-8-sig"
                elif p.suffix == ".jsonl":
                    lines = []
                    for ln in text.splitlines():
                        try:
                            lines.append(json.dumps(self._remap(json.loads(ln)), ensure_ascii=False))
                        except ValueError:
                            lines.append(ln)
                    out, enc = "\n".join(lines) + "\n", "utf-8"
                elif p.name == "config.json":
                    # 設定檔只換「備份裡有舊編號的欄位」，其他欄位用現在的：下載新版那幾分鐘使用者可能在面板改了設定，
                    # 整份拿備份蓋回去會把那些改動弄丟（ui.md：寫 config.json 要重讀、只改那個欄位）
                    try:
                        old = json.loads(text)
                        cur = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
                    except ValueError:
                        continue
                    if not isinstance(old, dict) or not isinstance(cur, dict):
                        continue
                    for k, v in old.items():
                        v2 = self._remap(v)
                        if v2 != v:
                            cur[k] = v2
                    out, enc = json.dumps(cur, ensure_ascii=False, indent=2), "utf-8"
                else:
                    try:
                        out = json.dumps(self._remap(json.loads(text)), ensure_ascii=False, indent=1)
                    except ValueError:
                        continue
                    enc = "utf-8"
                _write_atomic(p, out.encode(enc))
                n += 1
        changed = sum(1 for k, v in self.mapping.items() if v)
        self.report.append(f"換了編號的 {changed} 個、新版刪掉的 {len(self.mapping) - changed} 個，改寫紀錄檔 {n} 個")


def merge_data(snap):
    """把備份 snap 合併回目前的資料夾；做完拿掉 pending.json。可以重跑"""
    m = Merger(snap)
    try:
        m.cards()
        m.gallery("monsters", "m", "Boss 頭像")
        m.gallery("characters", "p", "角色頭像")
        m.icons()
        m.rewrite_logs()
    except Exception as e:
        # 記進 pending.json：面板的更新視窗會顯示，讓使用者重試或略過（不然看不到原因、一直卡著）
        info = _pending_info(snap)
        info.update(error=f"{type(e).__name__}: {e}", trace=traceback.format_exc(),
                    error_time=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            _write_atomic(snap / PENDING, json.dumps(info, ensure_ascii=False))
        except OSError:
            pass
        raise
    (snap / PENDING).unlink()
    return m


def resume():
    """上次更新沒合併完的備份（中途停掉、出錯）先合併回去；回傳處理了幾份"""
    todo = pending_backups()
    for snap in todo:
        say(f"上次更新還沒把本機資料合併回去，接著做（{snap.relative_to(ROOT)}）…")
        for line in merge_data(snap).report:
            say("  " + line)
    return len(todo)


# ---------- 入口 ----------
def _latest(st):
    return not st.get("changes") if st["mode"] == "git" else _installed().get("commit") == st["sha"]


def check():
    try:
        st = git_state() if has_git() else zip_state()
        st["available"] = not st.get("problem") and not _latest(st)
    except Exception as e:
        return {"error": f"檢查更新失敗：{e}"}
    return st


def busy():
    """面板以外還有自動選技能或模擬選卡在跑：它們會用舊編號寫卡片資料庫、紀錄檔、config.json"""
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", MAIN_LOCK))  # 跟 auto_skill.py 同一個鎖
    except OSError:
        return "自動選技能"
    finally:
        lock.close()
    try:
        socket.create_connection(("127.0.0.1", PICKER_PORT), timeout=0.5).close()
        return "模擬選卡"
    except OSError:
        return None


def run():
    who = busy()
    if who:
        raise RuntimeError(f"{who}還在執行，請先關掉（包括面板以外另外開的）再更新")
    resume()
    git = has_git()
    say("檢查新版…")
    st = git_state() if git else zip_state(walk=True)
    if st.get("problem"):
        raise RuntimeError(st["problem"])
    if _latest(st):
        say("已經是最新版")
        return False
    files = None if git else download_zip()  # 先下載完再動本機的檔案
    base = git_base() if git else {k[len("ninja_auto/"):]: v for k, v in _installed().get("files", {}).items()
                                   if k.startswith("ninja_auto/")}
    say("備份本機資料…")
    snap = backup(base)
    say(f"  備份在 {snap.relative_to(ROOT)}")
    try:
        if git:
            say("用 git 換成新版…")
            git_install(st)
        else:
            say(f"安裝 {len(files)} 個檔案…")
            save_installed(st["sha"], st["latest"].split()[-1], zip_install(files))
        say("把本機新增的卡片、Boss、角色頭像、技能圖示合併回去…")
        m = merge_data(snap)
    except Exception:
        say(f"更新失敗。本機資料的備份在 {snap}，下次開啟或再按更新時會接著合併回去")
        raise
    prune_backups()
    for line in m.report:
        say("  " + line)
    say(f"更新完成：{st['current']} → {st['latest']}")
    return True


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    if "--check" in sys.argv:
        print(json.dumps(check(), ensure_ascii=False))
        return 0
    try:
        if "--skip" in sys.argv:
            skip()
            return 0
        if "--resume" in sys.argv:
            resume()
            return 0
        changed = run()
    except Exception as e:
        say(f"[錯誤] {e}")
        for ln in traceback.format_exc().rstrip().splitlines():  # 寫進 run.log，回報問題時看得到在哪一行
            say("  " + ln)
        return 1
    return 0 if changed else EXIT_LATEST


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
