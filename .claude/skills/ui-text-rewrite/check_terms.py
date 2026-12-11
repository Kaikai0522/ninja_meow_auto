"""
檢查介面文字：
  1. 用語表裡「不要用」的舊詞還出現在哪些字串
  2. 文字裡提到的頁面／按鈕（「X」頁、按「X」…）找不到同名的字串，可能已經改名

只看程式裡的字串，不看註解。Python 用 ast（略過 docstring），其他檔案先去掉註解再整行看。
結果是「請確認」清單，不是一定錯：例如「任務」頁面指的是遊戲畫面，程式裡本來就沒有這個字串。

用法：python check_terms.py [--root 專案根目錄] [--glossary 用語文件] [--ext .py,.html,...]
用語文件沒給時依序找 docs/wording.md、docs/dev/wording.md、wording.md；
用語表是 markdown 表格，表頭第一欄含「不要用」，第一欄多個詞用「、」分開。
"""
import argparse
import ast
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", "logs", "local", ".claude"}
DEFAULT_EXT = ".py,.html,.htm,.js,.jsx,.ts,.tsx,.vue,.svelte,.bat,.cmd,.ps1"
QUAL = re.compile(r"（[^）]*）|\([^)]*\)")  # 詞上的限定說明，例如「打（關卡）」
REF = re.compile(r"(?:按|點|點選|到|去|在)「([^」\n]{1,20})」|「([^」\n]{1,20})」(?:頁面|分頁|頁|按鈕|視窗|欄)")
ICON = re.compile(r"^[^\w一-鿿]+")  # 標籤前面的圖示，例如「◇  模擬選卡」


def find_glossary(root):
    for p in ("docs/wording.md", "docs/dev/wording.md", "wording.md"):
        if (root / p).exists():
            return root / p
    return None


def read_terms(md):
    """回傳 (可以直接搜尋的舊詞, 帶限定說明、要人判斷的舊詞)"""
    plain, manual, on = [], [], False
    for line in md.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.strip().startswith("|") else None
        if not cells:
            on = False
            continue
        if "不要用" in cells[0]:
            on = True
            continue
        if not on or set(cells[0]) <= set("-: "):
            continue
        for t in (x.strip() for x in cells[0].split("、")):
            if not t:
                continue
            (manual if QUAL.search(t) else plain).append(t)
    return plain, manual


def py_strings(src):
    """Python 檔的字串（不含 docstring），回傳 [(行號, 文字)]"""
    tree = ast.parse(src)
    doc, inj, out = set(), set(), []
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body:
            b = n.body[0]
            if isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant):
                doc.add(id(b.value))
        if isinstance(n, ast.JoinedStr):
            inj.update(id(v) for v in n.values)
            out.append((n.lineno, "".join(v.value if isinstance(v, ast.Constant) else "{…}" for v in n.values)))
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc | inj:
            out.append((n.lineno, n.value))
    return out


def other_lines(src):
    """非 Python 檔：去掉註解後的每一行"""
    src = re.sub(r"<!--.*?-->|/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), src, flags=re.S)
    out = []
    for i, line in enumerate(src.splitlines(), 1):
        line = re.sub(r"(^|\s)//.*$", "", line)
        if re.match(r"\s*(rem\s|::|#)", line, re.I):
            continue
        if line.strip():
            out.append((i, line))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--glossary")
    ap.add_argument("--ext", default=DEFAULT_EXT)
    a = ap.parse_args()
    root = Path(a.root).resolve()
    gl = Path(a.glossary) if a.glossary else find_glossary(root)
    if not gl or not gl.exists():
        sys.exit("找不到用語文件，用 --glossary 指定")
    plain, manual = read_terms(gl)
    exts = {e.strip().lower() for e in a.ext.split(",")}
    texts = []  # (檔案, 行號, 文字)
    for f in sorted(root.rglob("*")):
        if f.suffix.lower() not in exts or not f.is_file() or SKIP_DIRS & set(f.relative_to(root).parts):
            continue
        try:
            src = f.read_text(encoding="utf-8")
            rows = py_strings(src) if f.suffix == ".py" else other_lines(src)
        except (UnicodeDecodeError, SyntaxError):
            continue
        texts += [(f.relative_to(root).as_posix(), n, t) for n, t in rows]

    print(f"用語文件：{gl}")
    print("\n== 舊詞還在 ==")
    hit = 0
    for term in plain:
        for f, n, t in texts:
            if term in t:
                hit += 1
                print(f"{f}:{n}  [{term}]  {t.strip()[:120]}")
    print(f"（{hit} 處）" if hit else "（沒有）")
    if manual:
        print("要看上下文才知道算不算，沒有自動檢查：" + "、".join(manual))

    print("\n== 提到的頁面／按鈕找不到同名字串（可能已改名；指遊戲畫面的不用管）==")
    labels = {ICON.sub("", t).strip() for _, _, t in texts}
    body = "\n".join(re.sub(r"「[^」\n]*」", "", t) for _, _, t in texts)
    seen, miss = set(), 0
    for f, n, t in texts:
        for m in REF.finditer(t):
            name = m.group(1) or m.group(2)
            if "{" in name or (f, n, name) in seen:
                continue
            seen.add((f, n, name))
            if name not in labels and name not in body:
                miss += 1
                print(f"{f}:{n}  「{name}」  {t.strip()[:120]}")
    print(f"（{miss} 處）" if miss else "（沒有）")


if __name__ == "__main__":
    main()
