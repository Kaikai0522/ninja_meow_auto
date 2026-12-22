"""
更新工具：換成 GitHub 上最新發佈（Release）的版本。

本機記錄的東西（新卡、出現次數、手動改的 Boss 特性、技能圖示）都在 local/，共用資料夾（cards/、monsters/、
characters/、skills/）程式只讀，所以更新就是把程式和共用資料換掉，local/、logs/、config.json 不動（見 localdata.py、
docs/dev/update_redesign.md）。

  1. 檢查：GitHub API 列出 Release（一次），比 VERSION 檔的版本號。
  2. 備份 local/、logs/ 的紀錄檔、config.json 到 logs/update_backup/時間/（只留 KEEP_BACKUPS 份）。
  3. 換成新版：
     - 有 git：git fetch 那個 tag，git merge --ff-only。改過程式或有自己的 commit 就不動，請使用者自己用 git。
     - 下載版：下載那個 tag 的 zip 蓋過去；上一版有、新版刪掉、本機沒改過的檔案刪掉（上一版的清單在 local/installed.json）。
  4. 用新版的程式跑 update.py --resume：套用作者的合併表（共用資料夾的 aliases.json：本機的出現次數併過去、
     紀錄檔的舊編號改掉）、已經收進共用資料的本機項目改用共用的（localdata.apply_aliases / tidy）。

中途失敗：local/update_pending.json 記著要換成哪一版，下次 start.bat（launch.py 跑 --resume）或再按更新時接著做；
還沒做完之前面板不讓按「開始」。一直失敗的話面板可以「略過」（--skip）。

第一次跑新版（還沒有 local/migrated.json）：舊的版面是本機新增的東西混在共用資料夾裡，--resume 先遷移（migrate）：
跟版本庫（git 的 HEAD，或下載版的 data/installed.json）不一樣的檔案搬進 local/，出現次數搬進 local/ 的 index.json，
本機新增的流水號換成新的亂數編號（兩個人的 c0180 才不會撞號），紀錄檔一起改。
舊版更新做到一半留下的備份（pending.json 有 base 的）先用舊的合併程式（update_legacy.py）做完。

指令：
  python update.py --check    印出 JSON：有沒有新版、目前/最新版本、更新內容
  python update.py            更新（面板的「更新」按鈕在背景跑這個，跑完重開 start.bat）
  python update.py --resume   把上次沒做完的做完、遷移、套用作者的合併表（launch.py 每次開面板前跑）
  python update.py --skip     放棄上次沒做完的（備份留著）
不認得的參數會直接停止，不會更新。
"""
import argparse
import io
import json
import os
import re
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

import localdata
import mainlock
from localdata import blob_sha, file_sha, same_file, write_atomic

ROOT = Path(__file__).resolve().parent          # ninja_auto/
TOP = ROOT.parent                               # 專案根目錄
REPO = "Kaikai0522/ninja_meow_auto"
API = f"https://api.github.com/repos/{REPO}"
VERSION_FILE = ROOT / "VERSION"                 # 這一版的版本號（作者發佈時 release.py 改）
INSTALLED = localdata.LOCAL / "installed.json"  # 下載版：這一版的檔案清單 {tag, files: {相對專案根目錄: hash}}
OLD_INSTALLED = ROOT / "data" / "installed.json"  # 舊版更新寫的（commit、files）
PENDING = localdata.LOCAL / "update_pending.json"
MIGRATED = localdata.LOCAL / "migrated.json"
MIGRATING = localdata.LOCAL / "migrating.json"  # 遷移中：決定好的新編號（中途停掉重跑時用同一組）
BACKUPS = ROOT / "logs" / "update_backup"
KEEP_BACKUPS = 2
DATA_DIRS = ["cards", "monsters", "characters", "skills"]
# 本機也會改、但用新版蓋掉就好的檔案：技能樹（python tree.py --update 會重抓）
UPSTREAM_WINS = ["ninja_auto/data/skill_tree.json"]
LEGACY_PENDING = "pending.json"   # 舊版更新的備份資料夾裡有這個 = 還沒合併回去
SKIPPED = "skipped.json"
EXIT_LATEST = 3                   # 已經是最新版（面板看到 0 才重新開啟）
PICKER_PORT = 8765   # picker.py 的網頁
NO_WINDOW = 0x08000000
CHILD_ENV = "NINJA_UPDATE_CHILD"      # _resume_new 開的子程式：再看到 VERSION 比 tag 舊就報錯，不再重裝


def say(msg):
    """面板在更新中被關掉時管線會斷，寫不出去也要繼續做完"""
    try:
        print(msg, flush=True)
    except (OSError, ValueError):
        pass


# ---------- 版本 ----------
def current_version():
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def vkey(tag):
    """v2026.12.09.2 → (2026, 12, 9, 2)：比大小用"""
    return tuple(int(x) for x in re.findall(r"\d+", tag or ""))


def _get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "ninja-meow-auto-updater",
                                               "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) and url.startswith(API):
            raise RuntimeError("GitHub 暫時限制查詢次數（未登入每小時 60 次），請一小時後再試") from e
        raise


def releases():
    """發佈過的版本，新的在前（不含草稿、預先發佈）。GitHub API 一次"""
    rel = json.loads(_get(f"{API}/releases?per_page=30"))
    rel = [r for r in rel if not r.get("draft") and not r.get("prerelease") and vkey(r.get("tag_name"))]
    return sorted(rel, key=lambda r: vkey(r["tag_name"]), reverse=True)


def _notes(r):
    """Release 說明 → 一行一項"""
    out = []
    for ln in (r.get("body") or "").splitlines():
        ln = re.sub(r"^\s*([-*+]|\d+\.)\s+", "", ln).strip()
        if ln and not ln.startswith("#"):
            out.append(ln)
    return out or [r.get("name") or r["tag_name"]]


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


def git_problem(tag):
    """不能自動更新的原因（改過程式、有自己的 commit）；可以就回 None"""
    dirty = [ln[3:].strip('"') for ln in _git("status", "--porcelain", "--untracked-files=no").splitlines() if ln]
    dirty = [p for p in dirty if p not in UPSTREAM_WINS]
    if dirty:
        return "檔案或資料已被修改（" + "、".join(dirty[:3]) + (" 等" if len(dirty) > 3 else "") + "），請自行用 git 更新"
    _git("fetch", "--quiet", "--no-tags", "origin", f"+refs/tags/{tag}:refs/tags/{tag}", timeout=120)
    try:
        _git("merge-base", "--is-ancestor", "HEAD", tag)
    except RuntimeError:
        return "此資料夾有本機的 commit，請自行用 git 更新"
    # 新版要加的檔案這裡已經有（沒進版本庫、也沒被忽略）：git merge --ff-only 會失敗
    added = {ln.strip('"') for ln in _git("diff", "--name-only", "--diff-filter=A", "HEAD", tag).splitlines() if ln}
    if added:
        clash = [p.strip('"') for p in _git("ls-files", "--others", "--exclude-standard").splitlines()
                 if p.strip('"') in added]
        if clash:
            return "新版要加入的檔案已存在（" + "、".join(clash[:3]) + (" 等" if len(clash) > 3 else "") + \
                "），請先移至其他位置或自行用 git 更新"
    return None


def git_install(tag):
    _git("checkout", "HEAD", "--", *UPSTREAM_WINS)
    _git("fetch", "--quiet", "--no-tags", "origin", f"+refs/tags/{tag}:refs/tags/{tag}", timeout=120)
    _git("merge", "--ff-only", "--quiet", tag, timeout=300)


# ---------- 下載版 ----------
def _installed_files():
    """上一版的檔案清單 {相對專案根目錄的路徑: hash}（舊版更新寫的 data/installed.json 也算）"""
    for p in (INSTALLED, OLD_INSTALLED):
        files = localdata.read_json(p, {}).get("files")
        if files:
            return files
    return {}


_ZIPS = {}  # 同一個程序裡同一版只下載一次（遷移時三個資料夾都要讀上一版的 index.json）


def download_zip(tag):
    """下載那個版本的 zip，回傳 {相對專案根目錄的路徑: 內容}（先下載完，失敗就什麼都還沒動）"""
    if tag in _ZIPS:
        return _ZIPS[tag]
    say(f"下載 {tag}…")
    raw = _get(f"https://codeload.github.com/{REPO}/zip/refs/tags/{tag}", timeout=300)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        prefix = names[0].split("/", 1)[0] + "/"
        _ZIPS[tag] = {n[len(prefix):]: z.read(n) for n in names if n.startswith(prefix)}
    return _ZIPS[tag]


DATA_PREFIX = tuple(f"ninja_auto/{d}/" for d in DATA_DIRS)


def zip_install(files, tag):
    """新版的檔案蓋過去；上一版有、新版刪掉、本機沒改過的刪掉；記下這一版的檔案清單。
    VERSION 最後才寫：resume 看 VERSION 比 update_pending.json 的版本舊才知道沒裝完，
    先寫的話（zip 裡它排第一個）裝到一半斷掉，重開會以為裝好了，永遠補不回來。
    還沒遷移（本機的混在共用資料夾裡）：共用資料夾先不動、清單留上一版的，新程式遷移完再換（data_behind）"""
    keep_data = not migrated()
    if keep_data and not any(k.startswith(DATA_PREFIX) for k in _installed_files()):
        try:  # 遷移要跟「現在這一版」的清單比：VERSION 還沒換之前先記下來
            _release_files()
        except Exception as e:
            say(f"  [warn] 無法取得目前版本的檔案清單：{type(e).__name__}: {e}")
    old = _installed_files()
    new = {}
    version = "ninja_auto/VERSION"
    for rel, data in files.items():
        if rel.startswith("ninja_auto/local/") or keep_data and rel.startswith(DATA_PREFIX):
            continue
        new[rel] = blob_sha(data)
        if rel == version:
            continue
        p = TOP / rel
        if file_sha(p) != new[rel]:
            write_atomic(p, data)
    for rel, h in old.items():
        if keep_data and rel.startswith(DATA_PREFIX):
            new[rel] = h
        elif rel not in new and same_file(TOP / rel, h):
            (TOP / rel).unlink()
    localdata.write_json(INSTALLED, {"tag": tag, "files": new, **({"data_behind": True} if keep_data else {})},
                         indent=None)
    if version in files and file_sha(TOP / version) != new[version]:
        write_atomic(TOP / version, files[version])


# ---------- 備份 ----------
LOG_GLOBS = localdata.LOG_GLOBS


def backup():
    """複製 local/、紀錄檔、config.json（還沒遷移的話連共用資料夾）到 logs/update_backup/時間/"""
    dst = BACKUPS / time.strftime("%Y%m%d_%H%M%S")
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    dirs = ["local"] + ([] if migrated() else DATA_DIRS)
    for d in dirs:
        if (ROOT / d).exists():
            shutil.copytree(ROOT / d, tmp / d)
    for g in LOG_GLOBS:
        for p in ROOT.glob(g):
            (tmp / p.parent.relative_to(ROOT)).mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, tmp / p.relative_to(ROOT))
    if dst.exists():
        shutil.rmtree(tmp, ignore_errors=True)
        return dst
    tmp.rename(dst)  # 複製完才改名：複製到一半停掉的不會被當成備份
    return dst


def prune_backups():
    """只留最近 KEEP_BACKUPS 份；舊版更新還沒合併回去／略過的那份不刪"""
    if not BACKUPS.exists():
        return
    old = sorted(p for p in BACKUPS.iterdir() if p.is_dir() and not p.name.endswith(".tmp")
                 and not (p / LEGACY_PENDING).exists() and not (p / SKIPPED).exists())
    for p in old[:-KEEP_BACKUPS]:
        shutil.rmtree(p, ignore_errors=True)


def legacy_pending():
    """舊版更新做到一半的備份（pending.json 有 base 的）"""
    if not BACKUPS.exists():
        return []
    return sorted(p for p in BACKUPS.glob("*") if p.is_dir() and not p.name.endswith(".tmp")
                  and (p / LEGACY_PENDING).exists())


def pending_backups():
    """還沒做完的更新（面板：有的話不讓按「開始」、更新按鈕變「更新沒做完」）"""
    return legacy_pending() + ([PENDING] if PENDING.exists() else [])


def last_error():
    """上次沒做完的錯誤（面板顯示用）；沒有失敗過回 None"""
    err = localdata.read_json(PENDING, {}).get("error")
    if err:
        return err
    for snap in reversed(legacy_pending()):
        err = localdata.read_json(snap / LEGACY_PENDING, {}).get("error")
        if err:
            return err
    return None


def skip():
    """放棄上次沒做完的：舊版的備份 pending.json 改名成 skipped.json（備份留著）；
    遷移失敗的記成略過：不擋「開始」，之後每次開面板再試一次（resume）"""
    n = 0
    for snap in legacy_pending():
        (snap / LEGACY_PENDING).replace(snap / SKIPPED)
        say(f"略過合併，本機資料備份保留在 {snap}")
        n += 1
    if PENDING.exists():
        info = localdata.read_json(PENDING, {})
        if not MIGRATED.exists() and info.get("step") == "migrate":
            localdata.write_json(MIGRATED, {"skipped": time.strftime("%Y-%m-%d %H:%M:%S")})
        if info.get("step") == "aliases":  # 記成套用過：不然下次開面板又失敗、又擋住「開始」
            localdata.mark_aliases_applied()
        PENDING.unlink()
        say("略過上次未完成的更新")
        n += 1
    return n


# ---------- 遷移（舊的版面 → local/） ----------
def _shipped(git):
    """版本庫裡共用資料夾的檔案 {相對 ninja_auto 的路徑: hash}"""
    if git:
        out = {}
        for ln in _git("ls-tree", "-r", "HEAD", "--", *[f"ninja_auto/{d}" for d in DATA_DIRS]).splitlines():
            meta, path = ln.split("\t", 1)
            out[path[len("ninja_auto/"):]] = meta.split()[2]
        return out
    files = _installed_files()
    if not any(k.startswith(DATA_PREFIX) for k in files):  # 沒有清單，或清單裡沒有共用資料夾的
        files = _release_files()
    return {k[len("ninja_auto/"):]: v for k, v in files.items() if k.startswith("ninja_auto/")}


def _release_files():
    """下載版又沒有檔案清單（舊版更新沒記、自己解壓縮的）：
    共用的 index.json 沒有出現次數 = 剛下載、還沒用過，沒有本機的東西要搬，共用資料夾現在的樣子就是版本庫的；
    有出現次數 = 舊的版面用過，下載 VERSION 那一版的 zip 拿檔案清單來比，不然本機新增的會被當成共用的留在原地。
    清單記進 local/installed.json：下次更新才知道新版刪掉了哪些檔案"""
    used = any(f in e for d in ("cards", "monsters", "characters")
               for e in localdata.read_json(ROOT / d / "index.json", {}).values() for f in localdata.STAT_FIELDS)
    ver = current_version()
    if not used:
        files = {p.relative_to(TOP).as_posix(): file_sha(p)
                 for d in DATA_DIRS for p in (ROOT / d).rglob("*") if p.is_file()}
    else:
        if not vkey(ver) or vkey(ver) == (0,):
            raise RuntimeError("無法判斷此資料夾的版本，無法區分哪些卡片是本機記錄的。請按「回報問題」")
        say(f"下載 v{ver} 的檔案清單比對…")
        files = {rel: blob_sha(b) for rel, b in download_zip(f"v{ver}").items()}
    if files and vkey(ver):
        old = localdata.read_json(INSTALLED, {})
        localdata.write_json(INSTALLED, {**old, "tag": old.get("tag") or f"v{ver}",
                                         "files": {**files, **old.get("files", {})}}, indent=None)
    return files


def _shipped_index(folder, base):
    """下載版：上一版真正的 index.json（VERSION 那一版的 zip 裡、hash 跟清單一樣才用）；拿不到回 None"""
    h, ver = base.get(f"{folder}/index.json"), current_version()
    if not h or not vkey(ver):
        return None
    try:
        data = download_zip(f"v{ver}").get(f"ninja_auto/{folder}/index.json")
        return json.loads(data) if data is not None and blob_sha(data) == h else None
    except Exception as e:
        say(f"  [warn] 無法取得 v{ver} 的 {folder}/index.json：{type(e).__name__}: {e}")
        return None


def _pristine(folder, git, work, ok, base):
    """版本庫裡的 index.json（還沒被本機改過的樣子）"""
    if git:
        try:
            return json.loads(_git("show", f"HEAD:ninja_auto/{folder}/index.json"))
        except (RuntimeError, ValueError):
            return {}
    if ok(f"{folder}/index.json"):
        return work
    real = _shipped_index(folder, base)
    if real is not None:
        return real
    # 下載版、index.json 被改過：圖片跟版本庫一樣的那幾筆算共用的（拿掉出現次數）
    return {k: {f: v for f, v in e.items() if f not in localdata.STAT_FIELDS}
            for k, e in work.items() if ok(f"{folder}/{k}.png")}


def _move(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        src.unlink()
    else:
        shutil.move(str(src), str(dst))


def _split(name):
    """c0173_icon.png → ("c0173", "_icon.png")"""
    stem = Path(name).stem
    return (stem[:-5], "_icon.png") if stem.endswith("_icon") else (stem, ".png")


def migrated():
    """遷移做完了（略過的不算：每次開面板再試一次）"""
    info = localdata.read_json(MIGRATED, None)
    return info is not None and not info.get("skipped")


def migrate():
    """舊的版面（本機新增的混在共用資料夾、出現次數寫在共用的 index.json）搬成新的。
    順序是為了中途停掉可以重跑：先決定新編號並記下來（MIGRATING）→ 寫本機的 index → 搬圖片 → 改紀錄檔
    → 最後才還原共用資料夾。共用資料夾還沒動之前，重跑看到的都一樣；動了之後，本機那份已經寫好了"""
    say("首次使用新的資料夾結構：將本機記錄的卡片、Boss、頭像、技能圖示移至 local/…")
    git = has_git()
    base = _shipped(git)

    def ok(rel):  # 這個檔案跟版本庫的一樣（不知道版本庫有什麼的話全部算一樣）
        return not base or (rel in base and same_file(ROOT / rel, base[rel]))

    mapping = localdata.read_json(MIGRATING, {}).get("mapping", {})
    stores = []
    for folder, prefix in localdata.STORES:
        st = localdata.Store(folder)
        work = localdata.read_json(st.shared_index, {})
        pristine = _pristine(folder, git, work, ok, base)
        over = localdata.read_json(st.local_index, {})
        taken = set(work) | set(over) | set(pristine) | set(mapping.values())
        for k in list(work) + list(over):  # 本機新增的流水號換成亂數編號（兩個人的 c0173 收進共用時才不會撞號）
            if k not in pristine and k not in mapping and localdata.is_legacy(k) \
                    and not (over.get(k) or {}).get(localdata.REMOVED):
                mapping[k] = localdata.new_id(prefix, taken)
                taken.add(mapping[k])
        stores.append((st, work, pristine, over))
    localdata.write_json(MIGRATING, {"mapping": mapping})  # 先記下來再動檔案

    moved = 0
    for st, work, pristine, over in stores:
        for k in [k for k in over if k in mapping]:  # 舊版合併程式加進本機那份的
            over[mapping[k]] = {**over.pop(k), **over.get(mapping[k], {})}
        for k, e in work.items():
            if k in pristine:
                d = {f: v for f, v in e.items() if f in localdata.STAT_FIELDS or pristine[k].get(f) != v}
            else:
                d = dict(e)
            if d:
                key = mapping.get(k, k)
                over[key] = {**d, **over.get(key, {})}
        if work != pristine:
            for k in pristine:
                if k not in work:
                    over[k] = {localdata.REMOVED: True}
        if not git:  # 下載版拿不到上一版的 index.json 時：清單裡有圖、本機 index 和圖都沒有的 = 本機刪掉的
            for rel in base:
                folder_, _, name = rel.partition("/")
                if folder_ == st.folder and "/" not in name and name.endswith(".png"):
                    k = _split(name)[0]
                    if k not in work and k not in pristine and not (ROOT / rel).exists():
                        over[k] = {localdata.REMOVED: True}
        localdata.write_json(st.local_index, over)
        for p in sorted(st.shared_dir.glob("*.png")):
            if not ok(f"{st.folder}/{p.name}"):
                k, suffix = _split(p.name)
                _move(p, st.local_dir / f"{mapping.get(k, k)}{suffix}")
                moved += 1
        for p in sorted(st.local_dir.glob("*.png")) if st.local_dir.is_dir() else []:
            k, suffix = _split(p.name)
            if k in mapping:
                _move(p, st.local_dir / f"{mapping[k]}{suffix}")
    for p in sorted(localdata.SHARED_SKILLS.rglob("*")):
        if not p.is_file():
            continue
        sub = p.relative_to(localdata.SHARED_SKILLS)
        if sub.parts[0] == "_unknown":
            _move(p, localdata.UNKNOWN_DIR / Path(*sub.parts[1:]))
            moved += 1
        elif not ok(p.relative_to(ROOT).as_posix()):
            _move(p, localdata.LOCAL_SKILLS / sub)
            moved += 1
    shutil.rmtree(localdata.SHARED_SKILLS / "_unknown", ignore_errors=True)
    old_ov = ROOT / "data" / "node_overrides.json"
    if old_ov.exists() and not localdata.NODE_OVERRIDES.exists():
        _move(old_ov, localdata.NODE_OVERRIDES)
    if mapping:  # 重跑也一樣：已經換過的舊編號不在紀錄檔裡了
        n = localdata.rewrite_ids(mapping)
        localdata.remap_node_overrides(mapping)
        say(f"  本機新增的 {len(mapping)} 筆資料已換成新編號，改寫 {n} 個紀錄檔")

    # 最後才動共用資料夾：本機的都搬走、記好了
    if git:
        paths = [f"ninja_auto/{d}" for d in DATA_DIRS]
        _git("checkout", "HEAD", "--", *paths)
        _git("clean", "-fdq", "--", *paths)  # 沒加 -x：不進版本庫的檔案不刪
    for st, work, pristine, over in stores:
        shared = {k: {f: v for f, v in e.items() if f not in localdata.STAT_FIELDS} for k, e in pristine.items()}
        if shared != localdata.read_json(st.shared_index, {}):
            localdata.write_json(st.shared_index, shared)  # 出現次數從共用的拿掉（作者的版本庫）
    localdata.write_json(MIGRATED, {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "moved": moved,
                                    "renamed": mapping})
    MIGRATING.unlink(missing_ok=True)
    say(f"  已將 {moved} 個檔案移至 local/")
    return True


# ---------- 接著做 ----------
def _set_pending(**kw):
    info = localdata.read_json(PENDING, {})
    info.update(kw)
    localdata.write_json(PENDING, info)


def resume():
    """上次沒做完的做完、遷移、套用作者的合併表。可以重跑。回傳 True = 換了程式（要用新的程式再跑一次）。
    update_pending.json 記的版本比 VERSION 新 = 換新版做到一半：會再下載一次（只有這種時候 launch.py 會連網）"""
    import update_legacy
    who = busy()
    if who:  # start.bat 開第二次：別跟正在跑的主迴圈、模擬選卡搶著改本機資料和紀錄檔
        say(f"{who}執行中，本次暫不整理本機資料")
        return False
    for snap in legacy_pending():  # 舊版更新做到一半：用舊的合併程式做完
        say(f"上次更新尚未將本機資料合併回去，繼續處理（{snap.relative_to(ROOT)}）…")
        for line in update_legacy.merge_data(snap).report:
            say("  " + line)
    if not migrated() and MIGRATED.exists():  # 上次遷移失敗、按了略過：再試一次，失敗也不擋「開始」
        try:
            info = localdata.read_json(MIGRATED, {})
            if not info.get("backup"):  # 只備份一次：不然每次開面板都多一份
                info["backup"] = str(backup())
                localdata.write_json(MIGRATED, info)
            migrate()
        except Exception as e:
            say(f"[warn] 本機資料仍未移至 local/：{type(e).__name__}: {e}")
    step = "migrate"
    try:
        if not MIGRATED.exists():
            _set_pending(step=step)
            _backup_once()
            migrate()
        inst = localdata.read_json(INSTALLED, {})
        if inst.get("data_behind") and migrated() and not has_git():  # 沒遷移時更新的：共用資料夾現在才換
            step = "install"
            say("本機資料已移至 local/，正在換上新版共用資料…")
            install(inst["tag"])
        info = localdata.read_json(PENDING, {})
        tag = info.get("tag")
        if tag and vkey(current_version()) < vkey(tag):  # 換新版做到一半
            step = "install"
            if os.environ.get(CHILD_ENV):  # 新程式還是看到舊的 VERSION：再裝也一樣，別一直開新程序
                raise RuntimeError(f"已換成 {tag}，但 VERSION 仍是 {current_version()}，版本號不一致。請按「回報問題」")
            say(f"上次換成 {tag} 未完成，繼續處理…")
            install(tag)
            return True
        step = "aliases"
        if localdata.pending_aliases():
            _set_pending(step=step)
            _backup_once()
        localdata.apply_aliases(say)
    except Exception as e:
        _set_pending(step=step, error=f"{type(e).__name__}: {e}", trace=traceback.format_exc(),
                     error_time=time.strftime("%Y-%m-%d %H:%M:%S"))
        raise
    try:  # 只是清掉重複的：失敗也不擋「開始」，下次開面板再試
        localdata.tidy(say)
    except Exception as e:
        say(f"[warn] 整理本機資料失敗：{type(e).__name__}: {e}")
    PENDING.unlink(missing_ok=True)
    prune_backups()
    return False


def _backup_once():
    """這次沒做完的更新已經備份過就不再備份（一直失敗時每次開面板都會跑到這裡）"""
    if not localdata.read_json(PENDING, {}).get("backup"):
        _set_pending(backup=str(backup()))


def install(tag, files=None):
    """換成 tag 那一版。下載版的 files 先下載好再傳進來（網路斷了就什麼都還沒動，不會留下「沒做完」）"""
    if not has_git() and files is None:
        files = download_zip(tag)
    _set_pending(tag=tag, step="install")
    if files is None:
        say(f"用 git 換成 {tag}…")
        git_install(tag)
    else:
        say(f"安裝 {len(files)} 個檔案…")
        zip_install(files, tag)


def _resume_new():
    """換了程式之後，用新的程式跑 --resume（記憶體裡的還是舊的）"""
    say("整理本機資料…")
    sys.stdout.flush()
    # 要明確給 stdout：CREATE_NO_WINDOW 不會自動繼承輸出，面板就看不到新程式印的東西
    r = subprocess.call([sys.executable, str(ROOT / "update.py"), "--resume"], cwd=ROOT,
                        creationflags=NO_WINDOW, stdout=sys.stdout, stderr=sys.stdout,
                        env=dict(os.environ, **{CHILD_ENV: "1"}))
    if r:
        raise RuntimeError("已換成新版，但整理本機資料失敗（錯誤訊息在上方）。請按「重試」或「略過」")


# ---------- 入口 ----------
def check():
    cur = current_version()
    try:
        rel = releases()
    except Exception as e:
        return {"error": f"檢查更新失敗：{e}"}
    if not rel:
        return {"current": cur or "?", "latest": "（尚無發佈的版本）", "available": False, "changes": []}
    newer = [r for r in rel if vkey(r["tag_name"]) > vkey(cur)]
    st = {"current": cur or "未知", "latest": rel[0]["tag_name"], "tag": rel[0]["tag_name"],
          "available": bool(newer), "changes": [f"{r['tag_name']}：{ln}" for r in newer for ln in _notes(r)]}
    # 還沒遷移也能更新（新版可能修好了遷移）：下載版先不動共用資料夾（zip_install），git 版改過的 index.json 會被 git_problem 擋下
    if newer and has_git():
        try:
            st["problem"] = git_problem(st["tag"])
        except Exception as e:
            st["problem"] = f"git 失敗：{e}"
        if not st["problem"]:
            st.pop("problem")
    return st


def busy():
    """面板以外還有自動選技能或模擬選卡在跑：它們會寫本機資料、紀錄檔、config.json"""
    if mainlock.held():  # 跟 auto_skill.py 同一個鎖
        return "自動選技能"
    try:
        socket.create_connection(("127.0.0.1", PICKER_PORT), timeout=0.5).close()
        return "模擬選卡"
    except OSError:
        return None


def run():
    who = busy()
    if who:
        raise RuntimeError(f"{who}執行中，請先關閉後再更新（包括在面板以外開啟的）")
    if resume():
        _resume_new()
        return True
    say("檢查新版本…")
    st = check()
    if st.get("error") or st.get("problem"):
        raise RuntimeError(st.get("error") or st["problem"])
    if not st.get("available"):
        say("已是最新版本")
        return False
    tag = st["tag"]
    files = None if has_git() else download_zip(tag)  # 先下載完才備份、動檔案
    say("備份本機資料…")
    snap = backup()
    say(f"  備份位置：{snap.relative_to(ROOT)}")
    try:
        install(tag, files)
        _resume_new()
    except Exception:
        say(f"更新失敗。本機資料備份在 {snap}，下次開啟面板或按「重試」時會繼續")
        raise
    prune_backups()
    say(f"更新完成：{st['current']} → {tag}")
    return True


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--check", action="store_true", help="印出有沒有新版（JSON）")
    ap.add_argument("--resume", action="store_true", help="把上次沒做完的做完")
    ap.add_argument("--skip", action="store_true", help="放棄上次沒做完的")
    a = ap.parse_args()
    if a.check:
        print(json.dumps(check(), ensure_ascii=False))
        return 0
    try:
        if a.skip:
            skip()
            return 0
        if a.resume:
            if resume():
                _resume_new()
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
