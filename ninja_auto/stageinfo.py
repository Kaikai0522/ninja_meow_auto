"""
關卡資訊：大廳（關卡、屬性加成、選的技能、主角頭像）和關卡「?」畫面（妖魔加成、出現的妖魔）

「?」畫面本身只有妖魔頭像（含 BOSS 標記）和「妖魔的攻擊力增加 N%、生命力增加 M%」。
妖魔用頭像自己編號：monsters/mXXXX.png（第一次看到就存），角色頭像同樣存 characters/pXXXX.png。
點妖魔頭像會跳出「妖魔詳細」：名稱 + 可捲動的說明框，例如
    弱點：火遁術傷害 100%▲/秘遁術傷害 50%▼
    特徵：水/雷 屬性免疫，免疫時移動速度提升，免疫燃燒/麻痺/暈眩效果
（▲ 是弱點、▼ 是耐性；說明框要往上拖才看得到後半段）。Boss 的這些特性存在 monsters/index.json 的 traits，
每隻只在第一次見到時讀（auto_skill 點頭像、捲動、OCR），brain 拿來判斷哪些技能打 Boss 沒用（免疫、吸收、
投射體遮斷、飛行打不到土遁）或特別有效（弱點）。名詞對照參考攻略 wiki gamerch.com/naynshino 的「妖魔図鑑」。
大廳屬性加成只記錄，不影響選卡（使用者要求無視）。

座標以寬 1440 為基準（2026-12-03 Google Play 版 shots/shot_035432.png 大廳、shot_035241.png「?」畫面量的）。
妖魔加成數字的「9」這個字型 Windows OCR 會漏讀（94000% 讀成 4000%），所以加成只存原文，不拿來算。
"""
import re
import threading
import time
from pathlib import Path

import cv2
import numpy as np

import localdata
from scaling import BASE_W, scaled  # noqa: F401

ROOT = Path(__file__).resolve().parent

Q_BTN = (1196, 922)                 # 大廳關卡卡片右上角的「?」（下層任務；上層任務的關門造型不同，在 (1192, 1000)）
Q_AREA = (780, 1200, 1000, 1400)    # 用 templates/q_btn.png 找「?」的範圍；兩種大廳 ≥ 0.99，其他畫面 ≤ 0.5
Q_TH = 0.75
INFO_CONFIRM = (720, 2030)          # 「?」畫面下方的確認（關掉）
LOBBY_BUFF = (525, 600, 420, 1080)  # (y0, y1, x0, x1)「水遁屬性忍術傷害▲10% +9」
LOBBY_TITLE = (745, 840, 480, 900)  # 「第 152 關門」
LOBBY_LOADOUT = (1630, 1715, 440, 960)  # 配裝名稱下拉選單（10 套配裝＋角色設定，使用者自己取名，例如「閃電雲」）
PORTRAIT = (1850, 2010, 640, 800)   # 主角頭像（MAIN）
# 關門卡片右邊的「>」（切到下一關）：發光的藍色箭頭，有下一關才有（最新一關沒有）。下層/上層位置一樣。
# 量自 shots/shot_053546.png（上層第 95 關 2 星，有 >）、shots/gpg/231219_5_lobby.png（第 142 關最新，沒有）
NEXT_ARROW = (1340, 1160)
NEXT_AREA = (1050, 1280, 1260, 1400)  # (y0, y1, x0, x1) 找藍色箭頭的範圍：有箭頭約 0.026、沒有 0.0
NEXT_TH = 0.01
INFO_HEADER = (500, 1250, 400, 1040)  # 找「出現妖魔」樣板的範圍（下層 y≈657、上層 y≈1044，見 info_layout）
INFO_TITLE_AREA = (300, 600, 300, 1140)  # 「第 152 關門」：下層 y≈505、上層 y≈365
MONSTER_X = [298, 511, 723, 937, 1150]  # 妖魔頭像框中心
MONSTER_Y, MONSTER_R = 955, 72
BOSS_Y = (1040, 1070)
MATCH_TH = 0.85  # 同一隻妖魔/角色的頭像相似度
# 主角頭像：找位置後同一個角色 0.97~1.0、不同角色最高 0.48（2026-12-09 量 4 個角色、30 張大廳截圖），
# 大廳被彈出視窗蓋暗時同一個角色 0.74。所以低於 CHAR_NEW_TH 才存新角色，中間的算最像的那個
# （妖魔不能這樣：鬼將軍跟鬼將軍(上層)這種不同編號的就有 0.6~0.84）
CHAR_NEW_TH = 0.6
TRAIT_FIELDS = ("traits", "traits_raw", "traits_t", "traits_v", "traits_manual")  # Boss 特性存的欄位
PORTRAIT_PAD = 40  # 主角頭像四周多留幾像素找位置
# 妖魔詳細（點「?」畫面的頭像後跳出來的）：2026-12-04 Google Play 版 shots/mon_mon_044656.png 量的
DETAIL_NAME = (630, 740, 300, 1140)
DETAIL_BOX = (1255, 1760, 165, 1280)    # 可捲動的說明框
DETAIL_CONFIRM = (720, 1880)
DETAIL_BTN = (1845, 1915, 600, 840)     # 確認鈕（橘色）的範圍，用來認這個畫面
DETAIL_SWIPE = ((720, 1680), (720, 1350))  # 說明框往上拖一段

# 遊戲說明文字 → 統一的狀態異常名稱（攻略 wiki 的 点火/氷結/麻痺/気絶/ノックバック）
STATUS_WORDS = {"燃燒": "燃燒", "點燃": "燃燒", "點火": "燃燒", "冰凍": "冰凍", "凍結": "冰凍", "冰結": "冰凍",
                "凍傷": "凍傷", "麻痺": "麻痺", "暈眩": "暈眩", "暈": "暈眩", "昏迷": "暈眩", "氣絕": "暈眩",
                "擊退": "擊退", "推擠": "擊退",
                "烙印": "烙印", "束縛": "束縛", "中毒": "中毒"}
ALL_STATUS = ("所有狀態", "所有異常", "狀態異常", "異常狀態", "全部狀態")
# 給「別的妖魔」的效果（例：麒麟復活時「範圍內怪物…所有異常狀態免疫」），不是這隻自己的免疫
OTHERS = ("範圍內", "周圍", "其他妖魔", "其他怪物", "召喚")
TRAITS_V = 4  # 解析規則改了就加 1：StageReader 會用存下來的原文（traits_raw）重新解析，不用再去遊戲裡點

ELEMENTS = "火水雷土風秘光暗"
_lock = threading.Lock()


def _imread(p):
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)


def _imwrite(p, img):
    cv2.imencode(".png", img)[1].tofile(str(p))


def _crop(s, r):
    y0, y1, x0, x1 = r
    return s[y0:y1, x0:x1]


RESULT_TITLE = (300, 420, 420, 1020)  # 結算／任務失敗畫面「任務成功!」下面的「第 248 關門」


def result_stage(screen):
    """結算／任務失敗畫面上寫的是第幾關，讀不到回 None。
    程式開始時已經在戰鬥中、沒經過大廳，就只能從這裡知道剛打的是哪關（「重試關卡一次」要用）。
    2026-12-09 量：本機 30 張結算（含失敗、2 星）和 751 寬的 Google Play 截圖都讀對，約 0.05 秒"""
    m = re.search(r"第(\d+)關", _ocr(_crop(scaled(screen), RESULT_TITLE)))
    return int(m.group(1)) if m else None


def _ocr(img, scale=None):
    """關卡/大廳/妖魔名稱：用準的 RapidOCR（ocr.read_accurate，沒裝時退回 Windows OCR）"""
    try:
        import ocr
        return "".join(ocr.read_accurate(img)).replace(" ", "").replace("祕", "秘")
    except Exception:
        return ""


def _vec(img):
    i = cv2.resize(img, (64, 64), interpolation=cv2.INTER_AREA)
    m = np.zeros((64, 64), np.uint8)
    cv2.circle(m, (32, 32), 30, 1, -1)
    v = i[m > 0].astype(np.float32).ravel()
    v -= v.mean()
    return v / (np.linalg.norm(v) + 1e-6)


class Gallery:
    """頭像編號庫：dir/前綴XXXX.png + index.json。
    面板「Boss」頁會改這個檔（重新讀取 = 清掉 traits），所以每次讀寫前看檔案有沒有被別人改過（_sync）"""

    def __init__(self, folder, prefix):
        # 共用的 folder/ 疊上本機的 local/folder/（localdata.Store）；dir 是共用的資料夾（只讀）
        self.store = localdata.Store(folder)
        self.dir, self.prefix = self.store.shared_dir, prefix
        self.data, self.vecs, self.imgs, self._mt = {}, {}, {}, None
        self._sync()

    def image(self, key):
        return self.store.image(key)

    def only_shared(self):
        """只留共用的（collect.py 跟共用資料比對用；不存檔）"""
        shared = self.store.shared
        self.data = {k: dict(v) for k, v in shared.items()}
        self.vecs = {k: v for k, v in self.vecs.items() if k in shared}
        self.imgs = {k: v for k, v in self.imgs.items() if k in shared}
        return self

    def find_file(self, png, pad=12):
        """頭像圖檔（別台電腦存的，可能是不同截圖方式）是哪一隻：(編號, 分數, 算不算同一隻, 圖)。
        四周補 pad 像素再用 match 找位置（見 match 的說明）"""
        img = _imread(png)
        best, s, _ = self.match(cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_REPLICATE), pad)
        th = CHAR_NEW_TH if self.prefix == "p" else MATCH_TH
        return best, s, best is not None and s >= th, img

    def remember(self, key, entry, img):
        """先記在記憶體裡（collect.py：同一批後面的也要能對到它）"""
        self.data[key] = entry
        self.vecs[key], self.imgs[key] = _vec(img), img

    def _sync(self):
        mt = self.store.stamp()
        if mt == self._mt:
            return
        self.data = self.store.load()
        self._mt = mt
        for k in self.data:
            if k not in self.vecs and self.image(k).exists():
                img = _imread(self.image(k))
                if img is not None:
                    self.vecs[k], self.imgs[k] = _vec(img), img

    def _save(self):
        self.store.save(self.data)
        self._mt = self.store.stamp()

    def align(self, big, r, pad):
        """big = 頭像框中心附近多留 pad 像素的裁圖。在 ±pad 內找跟已知頭像最像的位置，回傳那個 2r×2r 的裁圖。
        頭像底紋細，差 2 像素相似度就從 1.0 掉到 0.8（< MATCH_TH）；上層/下層任務的頭像列是量出來的，會差一兩像素"""
        refs = list(self.vecs.values())
        best, bs = big[pad:pad + 2 * r, pad:pad + 2 * r], -2.0
        if not refs:
            return best
        M = np.stack(refs)
        for dy in range(2 * pad + 1):
            for dx in range(2 * pad + 1):
                c = big[dy:dy + 2 * r, dx:dx + 2 * r]
                if c.shape[:2] != (2 * r, 2 * r):
                    continue
                sc = float((M @ _vec(c)).max())
                if sc > bs:
                    best, bs = c, sc
        return best

    def match(self, big, pad):
        """big = 頭像四周各多留 pad 像素的裁圖。每個已知頭像先用中間那塊（避開角落會變的徽章）在 big 裡找位置，
        再在那個位置用 _vec（圓形遮罩）算分數。回傳 (最像的編號, 分數, 正中間那塊裁圖)。
        頭像底紋細，偏 2 像素 _vec 就從 1.0 掉到 0.8；而不同截圖來源縮成寬 1440 後版面會差幾個像素
        （2026-12-09 量：Google Play 舊截法 PrintWindow 高 2563 → 偏 0；WGC 高 2560 → 垂直偏 5；
        雷電 → dx −2、dy −9），所以只比固定位置的話，每換一種截圖方式同一個角色就多存一個編號"""
        h, w = big.shape[0] - 2 * pad, big.shape[1] - 2 * pad
        center = big[pad:pad + h, pad:pad + w]
        gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
        best, bs = None, -1.0
        for k, ref in self.imgs.items():
            if ref.shape[:2] != (h, w) or k not in self.vecs:
                continue
            m = int(min(h, w) * 0.3)
            t = cv2.cvtColor(ref[m:h - m, m:w - m], cv2.COLOR_BGR2GRAY)
            res = cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED)[m:m + 2 * pad + 1, m:m + 2 * pad + 1]
            _, _, _, (x, y) = cv2.minMaxLoc(res)  # 只看整張頭像放得進 big 的位置
            s = float(_vec(big[y:y + h, x:x + w]) @ self.vecs[k])
            if s > bs:
                best, bs = k, s
        return best, bs, center

    def find(self, img, **extra):
        """回傳 (編號, 是不是新的)"""
        v = _vec(img)
        best, bs = None, -1.0
        for k, ref in self.vecs.items():
            s = float(v @ ref)
            if s > bs:
                best, bs = k, s
        return self._record(img, best, bs, MATCH_TH, extra)

    def find_shifted(self, big, pad, new_below=MATCH_TH, **extra):
        """像 find，但先在 big 裡找位置（見 match）。分數 < new_below 才當新的存起來（存正中間那塊）"""
        best, bs, center = self.match(big, pad)
        return self._record(center, best, bs, new_below, extra)

    def _record(self, img, best, bs, th, extra):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        v = _vec(img)
        with _lock:
            self._sync()
            if best is not None and bs >= th and best in self.data:
                e = self.data[best]
                e["seen"] = e.get("seen", 0) + 1
                e["last"] = now
                for k2, v2 in extra.items():
                    if v2:
                        e[k2] = e.get(k2, 0) + 1
                new = False
            else:
                best = localdata.new_id(self.prefix, self.data)  # 亂數編號：別台電腦新增的不會撞號
                _imwrite(self.store.local_path(best), img)
                self.data[best] = {"name": "", "seen": 1, "first": now, "last": now,
                                   **{k2: int(bool(v2)) for k2, v2 in extra.items()}}
                self.vecs[best], self.imgs[best] = v, img.copy()
                new = True
            self._save()
        return best, new

    def update(self, key, **fields):
        with _lock:
            self._sync()
            if key in self.data:
                self.data[key].update(fields)
                self._save()


# ---------- 妖魔詳細：說明文字 → 特性 ----------
_SEP = re.compile(r"[,，。·・;；]")
_ARROW_UP, _ARROW_DOWN = "▲A△ΔＡ", "▼vV▽ｖＶ"


def _norm_text(t):
    t = t.replace(" ", "").replace("：", ":").replace("遯", "遁").replace("盾", "遁").replace("祕", "秘")
    t = t.replace("屬牲", "屬性").replace("特黴", "特徵").replace("特征", "特徵")
    # 各行直接接起來（一句話可能被折成兩行），但「弱點:」「特徵:」這些欄位前面要斷開，不然上一欄的屬性會算進下一欄
    return re.sub(r"(速度|弱點|耐性|特徵|特性|技能|免疫|吸收)(?=:)", lambda m: "，" + m.group(1), t)


def _targets(text, categories):
    """一段文字裡提到的屬性（「火遁」「水/雷屬性」）和技能名（「月光術」）"""
    els = set(re.findall(f"([{ELEMENTS}])遁", text))
    for grp in re.findall(f"((?:[{ELEMENTS}]/?)+)屬性", text):
        els |= set(c for c in grp if c in ELEMENTS)
    skills = {c for c in categories if c[:2] in text}
    if "日光" in text:
        skills.add("太陽光線")
    return els, skills


def _weak_keys(text, categories):
    """弱點／耐性那句的一個目標 → [單字屬性或技能系列名]，投射體 → ["投射體"]，都不是 → []"""
    els, skills = _targets(text, categories)
    return list(els) or list(skills) or (["投射體"] if "投射" in text else [])


def parse_traits(screens, categories=()):
    """screens = 每一頁說明框的 OCR 行（可能同一頁用不同倍率讀了好幾次）。OCR 偶爾漏字，所以各頁各自解析再聯集。
    回傳 {weak: {目標: %}, resist: {目標: %}, immune_el, immune_status, absorb_el, absorb_skill,
          projectile_block, flying, all_status}，目標 = 單字屬性（火）、技能系列名、或「投射體」"""
    tr = {"weak": {}, "resist": {}, "immune_el": set(), "immune_status": set(), "absorb_el": set(),
          "absorb_skill": set(), "projectile_block": False, "flying": False, "all_status": False}
    no_arrow = []  # 行尾的 ▲ 常常被 OCR 漏掉（「月光照射傷害100%」）：別的倍率也沒讀到 ▼ 的話當弱點
    for lines in screens:
        text = _norm_text("".join(lines))
        for m in re.finditer(r"([^\d:/,，、。·]+?)(傷害)?(\d{1,4})%([" + _ARROW_UP + _ARROW_DOWN + "])?", text):
            tgt, dmg, pct, arrow = m.group(1), m.group(2), int(m.group(3)), m.group(4)
            if not arrow and not dmg:
                continue
            keys = _weak_keys(tgt, categories) or (["全部"] if "全" in tgt else [])
            # 「風遁術、雷遁術傷害50%」用「、」列出的共用一個數字（黑麒麟，以前只讀到雷）：往前一項一項加，
            # 遇到不是單純目標的（「火遁術免疫、…」「100%▲、…」）就停
            for item in reversed(re.split(r"[\d:/,，。·]", text[:m.start()])[-1].split("、")[:-1]):
                more = [] if re.search(r"免疫|吸收|恢復|回復|抵抗|擊中", item) else _weak_keys(item, categories)
                if not more:
                    break
                keys += more
            for k in keys:
                if not arrow:
                    no_arrow.append((k, pct))
                    continue
                d = tr["weak"] if arrow in _ARROW_UP else tr["resist"]
                d[k] = max(d.get(k, 0), pct)
        for clause in _SEP.split(text):
            if "免疫" in clause and not any(w in clause for w in OTHERS):
                els, _ = _targets(clause, ())
                tr["immune_el"] |= els
                tr["immune_status"] |= {v for k, v in STATUS_WORDS.items() if k in clause}
                if any(w in clause for w in ALL_STATUS):
                    tr["all_status"] = True
            if ("恢復" in clause or "回復" in clause) and ("擊中" in clause or "攻擊" in clause) \
                    and not any(w in clause for w in OTHERS):  # 「被水遁術&火遁術擊中時恢復體力」= 吸收
                # 只看「被」和「擊中」中間：OCR 把「特征」讀成簡體時沒斷開，前面弱點那句的「風遁/火遁」被算成吸收（赤舌大怪）
                m = re.search(r"被([^被]*?)(擊中|攻擊)", clause)
                els, skills = _targets(m.group(1) if m else clause, categories)
                tr["absorb_el"] |= els
                tr["absorb_skill"] |= skills
            if "吸收" in clause:
                els, skills = _targets(clause, categories)
                tr["absorb_el"] |= els
                tr["absorb_skill"] |= skills
            if "投射" in clause and any(w in clause for w in ("遮斷", "遮擋", "阻擋", "阻斷", "無效", "免疫", "反射")):
                tr["projectile_block"] = True
            if "飛行" in clause or "地上攻擊" in clause or "地面攻擊" in clause:
                tr["flying"] = True
    for k, pct in no_arrow:
        if k not in tr["resist"]:
            tr["weak"][k] = max(tr["weak"].get(k, 0), pct)
    return {k: (sorted(v) if isinstance(v, set) else v) for k, v in tr.items()}


def describe_traits(tr):
    parts = []
    if tr.get("immune_el"):
        parts.append("免疫 " + "/".join(tr["immune_el"]) + "遁")
    if tr.get("all_status"):
        parts.append("免疫所有狀態異常")
    elif tr.get("immune_status"):
        parts.append("免疫 " + "/".join(tr["immune_status"]))
    if tr.get("absorb_el") or tr.get("absorb_skill"):
        parts.append("吸收 " + "/".join([e + "遁" for e in tr.get("absorb_el", [])] + tr.get("absorb_skill", [])))
    if tr.get("projectile_block"):
        parts.append("投射體遮斷")
    if tr.get("flying"):
        parts.append("飛行（土遁無法命中）")
    if tr.get("weak"):
        parts.append("弱點 " + "、".join(f"{k}{v}%" for k, v in tr["weak"].items()))
    if tr.get("resist"):
        parts.append("耐性 " + "、".join(f"{k}{v}%" for k, v in tr["resist"].items()))
    return "；".join(parts) or "沒有特別的免疫/弱點"


class StageReader:
    def __init__(self):
        tpl = _imread(ROOT / "templates" / "stage_info.png")
        self.header = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY) if tpl is not None else None
        q = _imread(ROOT / "templates" / "q_btn.png")
        self.q_tpl = cv2.cvtColor(q, cv2.COLOR_BGR2GRAY) if q is not None else None
        self.monsters = Gallery("monsters", "m")
        self.chars = Gallery("characters", "p")
        self._reparse()

    def _reparse(self):
        """解析規則改過（TRAITS_V）：用存下來的原文重新解析 Boss 特性。
        traits_manual（面板「手動修改」存的）不動；traits 是 null 的也不動：那是面板按了「讀錯了，重新讀取」，要回遊戲重點（以前會被這裡用舊原文還原，按了沒用）"""
        old = [k for k, e in self.monsters.data.items()
               if e.get("traits_raw") and e.get("traits") is not None and e.get("traits_v") != TRAITS_V
               and not e.get("traits_manual")]  # 使用者在面板手動改過的不動
        if not old:
            return
        import tree as treemod
        t = treemod.load()
        cats = t.categories if t else []
        for k in old:
            e = self.monsters.data[k]
            self.monsters.update(k, traits=parse_traits([[x] for x in e["traits_raw"]], cats), traits_v=TRAITS_V)

    def info_layout(self, s):
        """s = 寬 1440 的畫面。關卡「?」畫面的版面，不是的話回 None。
        下層任務：標題、「出現妖魔」(y≈657)、加成橫條、妖魔頭像 (y≈957)、確認 (y≈2030)；
        上層任務多一欄「關門強化」，「出現妖魔」被推到 y≈1044、頭像 y≈1211、確認 y≈2175，沒有加成橫條
        （2026-12-04 上層任務的「?」被當成大廳）。所以「出現妖魔」用樣板在大範圍找，
        頭像列 = 下面米色頭像框的上下緣中間，確認 = 再下面的橘色按鈕"""
        if self.header is None:
            return None
        y0, y1, x0, x1 = INFO_HEADER
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        th, tw = self.header.shape
        if g.shape[0] < th or g.shape[1] < tw:
            return None
        r = cv2.matchTemplate(g, self.header, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(np.nan_to_num(r, nan=-1))
        if mx < 0.7:
            return None
        hy = y0 + loc[1] + th // 2
        hsv = cv2.cvtColor(s[hy:min(s.shape[0], hy + 1600)], cv2.COLOR_BGR2HSV)
        h, sat, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        beige = ((h >= 10) & (h <= 30) & (sat >= 25) & (sat <= 110) & (v >= 170))[:, 200:1250].mean(1)
        rows = np.flatnonzero(beige[:600] > 0.3)
        if len(rows) < 20:
            return None
        my = hy + int(rows[0] + rows[-1]) // 2
        orange = ((h >= 8) & (h <= 30) & (sat >= 120) & (v >= 190))[:, 520:920].mean(1)
        cy = INFO_CONFIRM[1] + (my - MONSTER_Y)
        i0 = my - hy + 300
        o = np.flatnonzero(orange[i0:] > 0.6)
        if len(o):  # 第一段連續的橘色列 = 確認鈕（下面還有幾列是視窗底邊）
            a = b = i0 + int(o[0])
            while b + 1 < len(orange) and orange[b + 1] > 0.6:
                b += 1
            cy = hy + (a + b) // 2
        return {"header_y": hy, "mon_y": my, "confirm": (INFO_CONFIRM[0], cy)}

    def is_info(self, s):
        """s = 寬 1440 的畫面。是不是關卡「?」畫面（「出現妖魔」標題）"""
        return self.info_layout(s) is not None

    def find_q(self, s):
        """大廳的「?」在哪（寬 1440 座標），找不到回 None。下層/上層/極意任務的關門造型不一樣，「?」位置也不同，
        所以用樣板找，不用固定座標（2026-12-04 上層任務固定點 Q_BTN 點不到）"""
        if self.q_tpl is None:
            return None
        y0, y1, x0, x1 = Q_AREA
        g = cv2.cvtColor(s[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        th, tw = self.q_tpl.shape
        if g.shape[0] < th or g.shape[1] < tw:
            return None
        r = cv2.matchTemplate(g, self.q_tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(np.nan_to_num(r, nan=-1))
        return (x0 + loc[0] + tw // 2, y0 + loc[1] + th // 2) if mx >= Q_TH else None

    def find_next(self, s):
        """大廳關門卡片右邊有沒有「>」（有下一關）：有就回傳點擊位置（寬 1440 座標），沒有回 None"""
        hsv = cv2.cvtColor(_crop(s, NEXT_AREA), cv2.COLOR_BGR2HSV)
        blue = (hsv[..., 0] >= 90) & (hsv[..., 0] <= 110) & (hsv[..., 1] >= 80) & (hsv[..., 2] >= 200)
        return NEXT_ARROW if float(blue.mean()) >= NEXT_TH else None

    @staticmethod
    def read_loadout(s):
        """「任務」頁面目前的出戰組合名稱"""
        return _ocr(_crop(s, LOBBY_LOADOUT))

    def read_lobby(self, s):
        buff = _ocr(_crop(s, LOBBY_BUFF))
        m = re.search(f"([{ELEMENTS}])遁屬性忍術傷害", buff)
        title = _ocr(_crop(s, LOBBY_TITLE))
        st = re.search(r"第(\d+)關", title)
        y0, y1, x0, x1 = PORTRAIT
        P = PORTRAIT_PAD
        char, new = self.chars.find_shifted(s[y0 - P:y1 + P, x0 - P:x1 + P], P, new_below=CHAR_NEW_TH)
        return {"stage": int(st.group(1)) if st else None, "buff_raw": buff,
                "buff_element": m.group(1) if m else None, "loadout": self.read_loadout(s),
                "char": char, "char_new": new}

    def read_info(self, s):
        lay = self.info_layout(s) or {"header_y": 657, "mon_y": MONSTER_Y, "confirm": INFO_CONFIRM}
        hy, my = lay["header_y"], lay["mon_y"]
        title = _ocr(_crop(s, INFO_TITLE_AREA))
        st = re.search(r"第(\d+)關", title)
        # 下層：「出現妖魔」和頭像中間的加成橫條；上層：標題和「出現妖魔」中間的「關門強化」清單（可捲動，只讀看得到的）
        mult = _ocr(s[hy + 45:my - 85, 190:1260]) if my - hy > 200 else ""
        if not mult and hy > 800:
            mult = _ocr(s[hy - 560:hy - 90, 190:1260])
        mons = []
        by = my + BOSS_Y[0] - MONSTER_Y
        hsv = cv2.cvtColor(s[by:by + BOSS_Y[1] - BOSS_Y[0]], cv2.COLOR_BGR2HSV)
        red = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 170)) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 90)
        for x in MONSTER_X:
            img = s[my - MONSTER_R:my + MONSTER_R, x - MONSTER_R:x + MONSTER_R]
            hs = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            if float((hs[..., 2] < 70).mean()) > 0.5:  # 空格（深藍底）
                continue
            boss = float(red[:, x - 50:x + 50].mean()) >= 0.3
            P = 6
            img = self.monsters.align(s[my - MONSTER_R - P:my + MONSTER_R + P, x - MONSTER_R - P:x + MONSTER_R + P],
                                      MONSTER_R, P)
            mid, _ = self.monsters.find(img, boss_seen=boss)
            mons.append({"id": mid, "boss": boss, "x": x, "y": my})
        return {"stage": int(st.group(1)) if st else None, "mult_raw": mult, "monsters": mons}

    # ---------- 妖魔詳細 ----------
    def is_detail(self, s):
        """點了妖魔頭像後的詳細視窗：說明框下方有橘色確認鈕（「?」畫面的確認在更下面）"""
        hsv = cv2.cvtColor(_crop(s, DETAIL_BTN), cv2.COLOR_BGR2HSV)
        orange = (hsv[..., 0] >= 8) & (hsv[..., 0] <= 30) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 190)
        box = cv2.cvtColor(_crop(s, DETAIL_BOX), cv2.COLOR_BGR2HSV)
        return float(orange.mean()) >= 0.4 and float((box[..., 2] < 110).mean()) >= 0.6

    def detail_lines(self, s):
        """說明框 OCR，回傳 [這一頁的每一行]。RapidOCR 讀一次就夠；退回 Windows OCR 時同一頁用三種倍率
        各讀一次（單字的「雷」有時只有某個倍率讀得到），parse_traits 會各自解析再聯集"""
        box = _crop(s, DETAIL_BOX)
        out = []
        try:
            import ocr
            if ocr.has_accurate():
                out.append(ocr.read_accurate(box))
            else:
                for sc in (1.0, 1.5, 2.0):
                    out.append(ocr.read_lines(box, sc))
        except Exception:
            pass
        return out

    @staticmethod
    def detail_box(s):
        """說明框的灰階小圖，拿來比「捲了有沒有動」：OCR 同一行每次讀的空格不一樣（「5 秒」/「5秒」），不能用文字比"""
        g = cv2.cvtColor(_crop(s, DETAIL_BOX), cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (g.shape[1] // 4, g.shape[0] // 4), interpolation=cv2.INTER_AREA)

    @staticmethod
    def detail_same(a, b):
        return a is not None and b is not None and a.shape == b.shape \
            and float(cv2.absdiff(a, b).mean()) < 3.0

    def detail_name(self, s):
        return _ocr(_crop(s, DETAIL_NAME))

    def traits(self, mid):
        with _lock:
            self.monsters._sync()  # 面板按了「重新讀取」會清掉 traits
        return (self.monsters.data.get(mid) or {}).get("traits")

    def save_traits(self, mid, name, traits, raw):
        self.monsters.update(mid, name=name or self.monsters.data.get(mid, {}).get("name", ""), traits=traits,
                             traits_raw=raw, traits_v=TRAITS_V, traits_manual=False,
                             traits_t=time.strftime("%Y-%m-%d %H:%M:%S"))


def tap_point(screen, p):
    """寬 1440 座標 → 原始截圖座標"""
    k = BASE_W / screen.shape[1]
    return p[0] / k, p[1] / k
