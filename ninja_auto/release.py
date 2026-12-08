"""
作者用：發佈新版本（使用者的面板「更新」只看 GitHub Release）。

  1. 檢查：在 main、沒有沒 commit 的改動、跟 origin/main 同步（先 push 好）。
  2. 版本號：沒給就用今天的日期 2026.12.09，同一天第二次是 2026.12.09.2。
  3. 改 VERSION、commit「發佈 版本號」、打 tag v版本號、push main 和 tag。
  4. gh release create：說明沒給（--notes）就用上一版以來的 commit 標題。

指令（在 ninja_auto/ 裡執行，要先裝好 gh 並登入）：
  python release.py --dry-run          只印出會做什麼
  python release.py                    發佈
  python release.py 2026.12.10 --notes "修正……"
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOP = ROOT.parent
VERSION_FILE = ROOT / "VERSION"


def sh(*args, check=True):
    r = subprocess.run(args, cwd=TOP, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise SystemExit(f"{' '.join(args)} 失敗：{(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    dry = "--dry-run" in argv
    notes = None
    if "--notes" in argv:
        notes = argv[argv.index("--notes") + 1]
    pos = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--notes")]

    if sh("git", "rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise SystemExit("要在 main 分支發佈")
    if sh("git", "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("有還沒 commit 的改動")
    sh("git", "fetch", "--quiet", "--tags", "origin")
    if sh("git", "rev-parse", "HEAD") != sh("git", "rev-parse", "origin/main"):
        raise SystemExit("本機的 main 跟 origin/main 不一樣，先 push／pull")
    tags = set(sh("git", "tag", "--list", "v*").split())
    ver = pos[0] if pos else time.strftime("%Y.%m.%d")
    if not pos:
        base, k = ver, 2
        while f"v{ver}" in tags:
            ver, k = f"{base}.{k}", k + 1
    tag = f"v{ver}"
    if tag in tags:
        raise SystemExit(f"{tag} 已經有了")
    if notes is None:
        last = sh("git", "describe", "--tags", "--abbrev=0", "--match", "v*", check=False)
        rng = f"{last}..HEAD" if last else "HEAD~20..HEAD"
        notes = "\n".join(f"- {s}" for s in sh("git", "log", "--format=%s", rng).splitlines() if s) or "- 更新"
    print(f"版本：{tag}\n說明：\n{notes}")
    if dry:
        print("（--dry-run，什麼都沒做）")
        return 0
    VERSION_FILE.write_text(ver + "\n", encoding="utf-8")
    sh("git", "add", str(VERSION_FILE))
    sh("git", "commit", "-m", f"發佈 {tag}")
    sh("git", "tag", "-a", tag, "-m", tag)
    sh("git", "push", "origin", "main", tag)
    sh("gh", "release", "create", tag, "--title", tag, "--notes", notes)
    print(f"已發佈 {tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
