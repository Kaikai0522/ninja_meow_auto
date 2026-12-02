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
import json
import re
import threading
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
BASE_W = 1440

Q_BTN = (1196, 922)                 # 大廳關卡卡片右上角的「?」
INFO_CONFIRM = (720, 2030)          # 「?」畫面下方的確認（關掉）
LOBBY_BUFF = (525, 600, 420, 1080)  # (y0, y1, x0, x1)「水遁屬性忍術傷害▲10% +9」
LOBBY_TITLE = (745, 840, 480, 900)  # 「第 152 關門」
LOBBY_LOADOUT = (1630, 1715, 440, 960)  # 配裝名稱下拉選單（10 套配裝＋角色設定，使用者自己取名，例如「閃電雲」）
PORTRAIT = (1850, 2010, 640, 800)   # 主角頭像（MAIN）
INFO_HEADER = (580, 740, 480, 960)  # 找「出現妖魔」樣板的範圍
INFO_TITLE = (450, 560, 300, 1140)
INFO_MULT = (700, 810, 190, 1260)
MONSTER_X = [298, 511, 723, 937, 1150]  # 妖魔頭像框中心
MONSTER_Y, MONSTER_R = 955, 72
BOSS_Y = (1040, 1070)
MATCH_TH = 0.85  # 同一隻妖魔/角色的頭像相似度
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
TRAITS_V = 2  # 解析規則改了就加 1：StageReader 會用存下來的原文（traits_raw）重新解析，不用再去遊戲裡點

ELEMENTS = "火水雷土風秘光暗"
_lock = threading.Lock()


def _imread(p):
    return cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)


def _imwrite(p, img):
    cv2.imencode(".png", img)[1].tofile(str(p))


def scaled(screen):
    k = BASE_W / screen.shape[1]
    return screen if screen.shape[1] == BASE_W else cv2.resize(screen, None, fx=k, fy=k,
                                                                interpolation=cv2.INTER_AREA)


def _crop(s, r):
    y0, y1, x0, x1 = r
    return s[y0:y1, x0:x1]


def _ocr(img, scale=None):
    """關卡/大廳/妖魔名稱：用準的 PaddleOCR（ocr.read_accurate，沒裝時退回 Windows OCR）"""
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
        self.dir, self.prefix = ROOT / folder, prefix
        self.index = self.dir / "index.json"
        self.data, self.vecs, self._mt = {}, {}, None
        self._sync()

    def _mtime(self):
        try:
            return self.index.stat().st_mtime_ns
        except OSError:
            return None

    def _sync(self):
        mt = self._mtime()
        if mt == self._mt:
            return
        try:
            self.data = json.loads(self.index.read_text(encoding="utf-8")) if mt else {}
        except (OSError, ValueError):
            return
        self._mt = mt
        for k in self.data:
            if k not in self.vecs and (self.dir / f"{k}.png").exists():
                img = _imread(self.dir / f"{k}.png")
                if img is not None:
                    self.vecs[k] = _vec(img)

    def _save(self):
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.index)
        self._mt = self._mtime()

    def find(self, img, **extra):
        """回傳 (編號, 是不是新的)"""
        v = _vec(img)
        best, bs = None, -1.0
        for k, ref in self.vecs.items():
            s = float(v @ ref)
            if s > bs:
                best, bs = k, s
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with _lock:
            self._sync()
            if best is not None and bs >= MATCH_TH and best in self.data:
                e = self.data[best]
                e["seen"] = e.get("seen", 0) + 1
                e["last"] = now
                for k2, v2 in extra.items():
                    if v2:
                        e[k2] = e.get(k2, 0) + 1
                new = False
            else:
                n = max([int(k[1:]) for k in self.data] + [0]) + 1
                best = f"{self.prefix}{n:04d}"
                self.dir.mkdir(parents=True, exist_ok=True)
                _imwrite(self.dir / f"{best}.png", img)
                self.data[best] = {"name": "", "seen": 1, "first": now, "last": now,
                                   **{k2: int(bool(v2)) for k2, v2 in extra.items()}}
                self.vecs[best] = v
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
    t = t.replace("屬牲", "屬性").replace("特黴", "特徵")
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
            els, skills = _targets(tgt, categories)
            keys = list(els) or list(skills) or (["投射體"] if "投射" in tgt else ["全部"] if "全" in tgt else [])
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
                els, skills = _targets(clause, categories)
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
        parts.append("飛行（土遁打不到）")
    if tr.get("weak"):
        parts.append("弱點 " + "、".join(f"{k}{v}%" for k, v in tr["weak"].items()))
    if tr.get("resist"):
        parts.append("耐性 " + "、".join(f"{k}{v}%" for k, v in tr["resist"].items()))
    return "；".join(parts) or "沒有特別的免疫/弱點"


class StageReader:
    def __init__(self):
        tpl = _imread(ROOT / "templates" / "stage_info.png")
        self.header = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY) if tpl is not None else None
        self.monsters = Gallery("monsters", "m")
        self.chars = Gallery("characters", "p")
        self._reparse()

    def _reparse(self):
        """解析規則改過（TRAITS_V）：用存下來的原文重新解析 Boss 特性"""
        old = [k for k, e in self.monsters.data.items() if e.get("traits_raw") and e.get("traits_v") != TRAITS_V]
        if not old:
            return
        import tree as treemod
        t = treemod.load()
        cats = t.categories if t else []
        for k in old:
            e = self.monsters.data[k]
            self.monsters.update(k, traits=parse_traits([[x] for x in e["traits_raw"]], cats), traits_v=TRAITS_V)

    def is_info(self, s):
        """s = 寬 1440 的畫面。是不是關卡「?」畫面（「出現妖魔」標題）"""
        if self.header is None:
            return False
        g = cv2.cvtColor(_crop(s, INFO_HEADER), cv2.COLOR_BGR2GRAY)
        if g.shape[0] < self.header.shape[0] or g.shape[1] < self.header.shape[1]:
            return False
        r = cv2.matchTemplate(g, self.header, cv2.TM_CCOEFF_NORMED)
        return float(np.nan_to_num(r, nan=-1).max()) >= 0.7

    def read_lobby(self, s):
        buff = _ocr(_crop(s, LOBBY_BUFF))
        m = re.search(f"([{ELEMENTS}])遁屬性忍術傷害", buff)
        title = _ocr(_crop(s, LOBBY_TITLE))
        st = re.search(r"第(\d+)關", title)
        char, new = self.chars.find(_crop(s, PORTRAIT))
        return {"stage": int(st.group(1)) if st else None, "buff_raw": buff,
                "buff_element": m.group(1) if m else None, "loadout": _ocr(_crop(s, LOBBY_LOADOUT)),
                "char": char, "char_new": new}

    def read_info(self, s):
        title = _ocr(_crop(s, INFO_TITLE))
        st = re.search(r"第(\d+)關", title)
        mult = _ocr(_crop(s, INFO_MULT))
        mons = []
        hsv = cv2.cvtColor(s[BOSS_Y[0]:BOSS_Y[1]], cv2.COLOR_BGR2HSV)
        red = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 170)) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 90)
        for x in MONSTER_X:
            img = s[MONSTER_Y - MONSTER_R:MONSTER_Y + MONSTER_R, x - MONSTER_R:x + MONSTER_R]
            hs = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            if float((hs[..., 2] < 70).mean()) > 0.5:  # 空格（深藍底）
                continue
            boss = float(red[:, x - 50:x + 50].mean()) >= 0.3
            mid, _ = self.monsters.find(img, boss_seen=boss)
            mons.append({"id": mid, "boss": boss, "x": x})
        return {"stage": int(st.group(1)) if st else None, "mult_raw": mult, "monsters": mons}

    # ---------- 妖魔詳細 ----------
    def is_detail(self, s):
        """點了妖魔頭像後的詳細視窗：說明框下方有橘色確認鈕（「?」畫面的確認在更下面）"""
        hsv = cv2.cvtColor(_crop(s, DETAIL_BTN), cv2.COLOR_BGR2HSV)
        orange = (hsv[..., 0] >= 8) & (hsv[..., 0] <= 30) & (hsv[..., 1] >= 120) & (hsv[..., 2] >= 190)
        box = cv2.cvtColor(_crop(s, DETAIL_BOX), cv2.COLOR_BGR2HSV)
        return float(orange.mean()) >= 0.4 and float((box[..., 2] < 110).mean()) >= 0.6

    def detail_lines(self, s):
        """說明框 OCR，回傳 [這一頁的每一行]。PaddleOCR 讀一次就夠；退回 Windows OCR 時同一頁用三種倍率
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

    def detail_name(self, s):
        return _ocr(_crop(s, DETAIL_NAME))

    def traits(self, mid):
        with _lock:
            self.monsters._sync()  # 面板按了「重新讀取」會清掉 traits
        return (self.monsters.data.get(mid) or {}).get("traits")

    def save_traits(self, mid, name, traits, raw):
        self.monsters.update(mid, name=name or self.monsters.data.get(mid, {}).get("name", ""), traits=traits,
                             traits_raw=raw, traits_v=TRAITS_V, traits_t=time.strftime("%Y-%m-%d %H:%M:%S"))


def tap_point(screen, p):
    """寬 1440 座標 → 原始截圖座標"""
    k = BASE_W / screen.shape[1]
    return p[0] / k, p[1] / k
