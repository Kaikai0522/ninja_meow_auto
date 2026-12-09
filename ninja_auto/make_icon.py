"""作者用：畫面板和模擬選卡網頁的圖示「選卡貓爪」→ icon.ico、icon.png。
要 Pillow：requirements.txt 沒列（面板用不到），是 rapidocr 順便裝進 .venv 的；沒有就 pip install pillow。

設計稿是 100×100 的座標，先放大畫成 1024px，每個尺寸各自用 LANCZOS 縮下來。
ico 要放進 Windows 各種顯示縮放會要的大小：Tk 照 SM_CXSMICON／SM_CXICON 跟 ico 拿圖
（225% 時是 36 和 72），ico 裡沒有剛好的大小，Windows 會拿相近的放大、糊掉（2026-12-10 使用者反映）。

用法: python make_icon.py
"""
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:
    raise SystemExit("make_icon.py 要 Pillow：先執行 pip install pillow")

HERE = Path(__file__).resolve().parent
N = 1024
K = N / 100
# 小圖示 16×縮放（100%~300%）、大圖示 32×縮放、工作列 24×縮放，再加上常見的大尺寸
SIZES = sorted({16, 20, 24, 28, 30, 32, 36, 40, 42, 48, 54, 56, 60, 64, 72, 80, 96, 128, 256})


def P(*v):
    return [x * K for x in v]


def layer():
    return Image.new("RGBA", (N, N), (0, 0, 0, 0))


def draw():
    img = layer()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(P(0, 0, 100, 100), radius=22 * K, fill="#2A2D33")
    for ang, x, cx in ((14, 14, 29), (-14, 56, 71)):  # 兩旁斜放的卡
        L = layer()
        ImageDraw.Draw(L).rounded_rectangle(P(x, 26, x + 30, 72), radius=5 * K, fill="#4A5266")
        img = Image.alpha_composite(img, L.rotate(ang, resample=Image.BICUBIC, center=(cx * K, 49 * K)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(P(32, 18, 68, 74), radius=6 * K, fill="#A8C7FA")  # 中間選到的卡
    paw = "#062E6F"
    d.ellipse(P(41, 44.5, 59, 59.5), fill=paw)
    for x, y in ((40.5, 41), (46.5, 35.5), (53.5, 35.5), (59.5, 41)):
        d.ellipse(P(x - 3.6, y - 3.6, x + 3.6, y + 3.6), fill=paw)
    d.ellipse(P(59, 66, 81, 88), fill="#8DD5A4")  # 右下的勾
    pts = [(64.5 * K, 77 * K), (68.5 * K, 81 * K), (76 * K, 73 * K)]
    w = 3 * K
    d.line(pts, fill="#0B3B1F", width=int(w), joint="curve")
    for x, y in (pts[0], pts[2]):
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill="#0B3B1F")
    return img


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    img = draw()
    frames = [img.resize((s, s), Image.LANCZOS) for s in SIZES]
    frames[-1].save(HERE / "icon.png")
    # append_images 給每個大小自己縮好的圖（不然 Pillow 用最大那張再縮一次）
    frames[-1].save(HERE / "icon.ico", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
    print(f"icon.ico：{', '.join(map(str, SIZES))}；icon.png：256")


if __name__ == "__main__":
    main()
