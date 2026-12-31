"""
作者用：把別人（或自己）本機記錄到的卡片、Boss、角色頭像、技能圖示收進共用資料夾。

來源是問題回報的 zip（裡面有 local/）、解開的資料夾，或 --mine（這台電腦的 local/）。
跟共用資料比對（卡片用 CardDB.find、頭像用 Gallery.match，跟主迴圈判斷同一張的方法一樣）：
  - 新的：照原本的編號（c-3f9a01bc）加進共用資料夾，出現次數不帶過去。使用者更新後本機那份會被換成共用的，紀錄檔不用改。
  - 已經有的：寫進共用資料夾的 aliases.json {本機編號: 共用編號}。使用者更新後 update.py --resume 把紀錄檔的編號改掉。
  - 技能圖示：同資料夾已經有一模一樣的就跳過，檔名撞到就換成 名稱_N.png。
  - 廣告的關閉鈕（local/ad_close/，見 adlearn.py）→ templates/ad_close/：程式認不出形狀、在角落、知道那台螢幕密度的才收。
    加 --ads 只收這個，不動卡片、Boss、角色、技能圖示。
不加 --apply 只列出來，看過沒問題再加 --apply。

指令（在 ninja_auto/ 裡執行）：
  python collect.py 回報_20261209_120000.zip [更多 zip 或資料夾…]
  python collect.py --mine
  python collect.py ... --apply
  python collect.py --mine --ads --apply
"""
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import adlearn
import cards as cm
import localdata
import stageinfo as si

ROOT = localdata.ROOT


def _sources(args, tmp):
    out = []
    for a in args:
        p = Path(a)
        if p.suffix.lower() == ".zip":
            d = Path(tmp) / f"src{len(out)}"
            with zipfile.ZipFile(p) as z:
                z.extractall(d)
            p = d
        local = p / "local" if (p / "local").is_dir() else p
        if not any((local / d).exists() for d in ("cards", "skills", "ad_close")):
            print(f"[skip] {a}：找不到 local/ 資料夾")
            continue
        if not any(local.rglob("*.png")):  # bugreport.make_report(github=True) 不放圖片
            print(f"[skip] {a}：沒有圖片，無法收進共用資料。上傳 GitHub 用的 zip 不含圖片，請對方按「只打包」再傳一次")
            continue
        out.append((a, local))
    return out


def _local_entries(local, folder):
    """來源 local/ 裡本機新增的（有圖片、共用沒有的）"""
    idx = localdata.read_json(local / folder / "index.json", {})
    shared = localdata.read_json(ROOT / folder / "index.json", {})
    return {k: e for k, e in idx.items()
            if k not in shared and not e.get(localdata.REMOVED) and (local / folder / f"{k}.png").exists()}


class Collector:
    def __init__(self, apply):
        self.apply = apply
        self.db = cm.CardDB().only_shared()  # 只跟共用的比
        self.galleries = {folder: si.Gallery(folder, prefix).only_shared()
                          for folder, prefix in (("monsters", "m"), ("characters", "p"))}
        self.aliases = {f: localdata.read_json(ROOT / f / "aliases.json", {}) for f, _ in localdata.STORES}
        self.changed = set()

    def cards(self, local):
        for k, e in sorted(_local_entries(local, "cards").items()):
            png = local / "cards" / f"{k}.png"
            if cm.half_open(cm._imread(png)):
                print(f"  卡片 {k} {e.get('family', '')}「{e.get('title', '')}」：彈出動畫中壓扁的，不收")
                continue
            same, masks = self.db.find_file(png, e)
            label = f"{k} {e.get('family', '')}「{e.get('title', '')}」"
            if same:
                print(f"  卡片 {label} = 已有的 {same}「{self.db.data[same].get('title', '')}」→ 合併表")
                self.aliases["cards"][k] = same
                self.changed.add("cards")
                continue
            print(f"  卡片 {label}：新的")
            self.db.remember(k, {f: v for f, v in e.items() if f not in localdata.STAT_FIELDS}, masks)
            if self.apply:
                shutil.copy2(png, ROOT / "cards" / png.name)
                icon = local / "cards" / f"{k}_icon.png"
                if icon.exists():
                    shutil.copy2(icon, ROOT / "cards" / icon.name)
            self.changed.add("cards")

    def gallery(self, local, folder, label):
        g = self.galleries[folder]
        for k, e in sorted(_local_entries(local, folder).items()):
            png = local / folder / f"{k}.png"
            best, s, same, img = g.find_file(png)
            name = e.get("name") or k
            if same:
                u = g.data[best]
                note = ""
                if e.get("traits") and (not u.get("traits") or e.get("traits_manual") and not u.get("traits_manual")):
                    for f in si.TRAIT_FIELDS:
                        if f in e:
                            u[f] = e[f]
                    note = "，用它讀到的特性"
                if e.get("name") and not u.get("name"):
                    u["name"] = e["name"]
                print(f"  {label} {k}「{name}」= 已有的 {best}「{u.get('name', '')}」（{s:.2f}）→ 合併表{note}")
                self.aliases[folder][k] = best
                self.changed.add(folder)
                continue
            print(f"  {label} {k}「{name}」：新的（最像 {best} {s:.2f}）")
            g.remember(k, {f: v for f, v in e.items() if f not in localdata.STAT_FIELDS}, img)
            if self.apply:
                shutil.copy2(png, ROOT / folder / png.name)
            self.changed.add(folder)

    def icons(self, local):
        src = local / "skills"
        if not src.is_dir():
            return
        for p in sorted(src.rglob("*.png")):
            rel = p.relative_to(src)
            if rel.parts[0] == "_unknown":
                continue
            if rel.parts[0] == "_bar" and len(rel.parts) == 3:  # 角色專屬的技能欄樣板：角色編號照合併表換
                char = localdata._resolve(self.aliases["characters"], rel.parts[1])
                if not char:
                    continue
                rel = Path("_bar", char, rel.name)
            dst_dir = localdata.SHARED_SKILLS / rel.parent
            b = p.read_bytes()
            if dst_dir.is_dir() and any(q.read_bytes() == b for q in dst_dir.glob("*.png")):
                continue
            name, k = p.stem, 2
            dst = dst_dir / p.name
            while dst.exists():
                dst = dst_dir / f"{name.split('_')[0]}_{k}.png"
                k += 1
            print(f"  技能圖示 {rel.as_posix()} → skills/{dst.relative_to(localdata.SHARED_SKILLS).as_posix()}")
            if self.apply:
                dst_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)

    def ad_buttons(self, local):
        have = adlearn.Learned(folder=local / "ad_close" / "_none")   # 只看共用的
        for p in sorted((local / "ad_close").glob("*.png")):
            ok, why = adlearn.shareable(p)
            if not ok:
                print(f"  關閉鈕 {p.name}：{why}，不收")
                continue
            x, y, scale, t = adlearn.read(p)
            if not scale:   # 以前存的沒記。不能拿現在的代替：之後可能改過解析度，標錯了別人就比不到
                print(f"  關閉鈕 {p.name}：不知道那台電腦的螢幕密度，不收")
                continue
            if have.find(adlearn._paste(x, y, t), scale):
                print(f"  關閉鈕 {p.name}：共用的已經有")
                continue
            dst = adlearn.SHARED / f"{'_'.join(p.stem.split('_')[:4])}_s{round(scale * 1000)}.png"
            print(f"  關閉鈕 {p.name}：新的 → templates/ad_close/{dst.name}")
            if self.apply:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
                have.load()

    def save(self):
        if not self.apply:
            return
        if "cards" in self.changed:
            localdata.write_json(cm.INDEX, self.db.data)
        for folder, g in self.galleries.items():
            if folder in self.changed:
                localdata.write_json(g.store.shared_index, g.data)
        for folder, al in self.aliases.items():
            if al:
                localdata.write_json(ROOT / folder / "aliases.json", al)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--apply" in sys.argv
    if "--mine" in sys.argv:
        args.append(str(localdata.LOCAL))
    if not args:
        print(__doc__)
        return 1
    c = Collector(apply)
    with tempfile.TemporaryDirectory() as tmp:
        for name, local in _sources(args, tmp):
            print(f"[{name}]")
            if "--ads" not in sys.argv:
                c.cards(local)
                c.gallery(local, "monsters", "Boss")
                c.gallery(local, "characters", "角色")
                c.icons(local)
            c.ad_buttons(local)
        c.save()
    print("已收進共用資料夾，記得 commit。" if apply else "\n只列出來；沒問題的話加 --apply 收進共用資料夾。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
