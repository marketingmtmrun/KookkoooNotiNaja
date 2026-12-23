"""สร้างรูปเมนูตาราง 6 ช่อง (Rich Menu 2500x1686) -> app/assets/richmenu.png

รันเฉพาะตอนอยากเปลี่ยนหน้าตา/ข้อความเมนู:  python scripts/make_menu_image.py
ต้องมีฟอนต์ไทย (ค่าเริ่มต้นใช้ Loma ของ tlwg; ระบุเองได้ด้วย MENU_FONT=/path/to/font.ttf)
ข้อความของแต่ละช่องต้องตรงกับ app/richmenu.py (CELLS)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.richmenu import CELLS, HEIGHT, WIDTH  # noqa: E402

RED, YELLOW, CREAM, INK, GREY = (226, 35, 26), (255, 210, 0), (255, 246, 224), (43, 43, 43), (110, 100, 90)
FONTS = [os.environ.get("MENU_FONT", ""), "/usr/share/fonts/opentype/tlwg/Loma-Bold.otf",
         "/usr/share/fonts/truetype/tlwg/Loma-Bold.ttf", "C:/Windows/Fonts/tahomabd.ttf"]


def font(size: int) -> ImageFont.FreeTypeFont:
    for f in FONTS:
        if f and os.path.exists(f):
            return ImageFont.truetype(f, size)
    raise SystemExit("ไม่พบฟอนต์ไทย: ตั้งค่า MENU_FONT=/path/to/thai-font.ttf")


def icon(d: ImageDraw.ImageDraw, kind: str, cx: int, cy: int, r: int) -> None:
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=RED)
    w = (255, 255, 255)
    if kind == "money":
        f = font(int(r * 1.5))
        d.text((cx, cy + r * 0.05), "฿", font=f, fill=w, anchor="mm")
    elif kind == "bell":
        d.pieslice([cx - r * .5, cy - r * .62, cx + r * .5, cy + r * .38], 180, 360, fill=w)
        d.polygon([(cx - r * .5, cy - r * .12), (cx + r * .5, cy - r * .12), (cx + r * .62, cy + r * .38), (cx - r * .62, cy + r * .38)], fill=w)
        d.ellipse([cx - r * .14, cy + r * .42, cx + r * .14, cy + r * .68], fill=w)
        d.rectangle([cx - r * .05, cy - r * .78, cx + r * .05, cy - r * .58], fill=w)
    elif kind == "list":
        for i in (-1, 0, 1):
            y = cy + i * r * .42
            d.ellipse([cx - r * .55, y - r * .1, cx - r * .35, y + r * .1], fill=w)
            d.rounded_rectangle([cx - r * .2, y - r * .07, cx + r * .55, y + r * .07], radius=8, fill=w)
    elif kind == "folder":
        d.rounded_rectangle([cx - r * .6, cy - r * .42, cx - r * .05, cy - r * .1], radius=10, fill=w)
        d.rounded_rectangle([cx - r * .6, cy - r * .25, cx + r * .6, cy + r * .5], radius=14, fill=w)
    elif kind == "chart":
        for i, h in enumerate((.35, .65, .95)):
            x = cx - r * .5 + i * r * .42
            d.rounded_rectangle([x, cy + r * .5 - r * h, x + r * .28, cy + r * .5], radius=6, fill=w)
    else:
        d.text((cx, cy + r * .05), "?", font=font(int(r * 1.5)), fill=w, anchor="mm")


def main() -> None:
    img = Image.new("RGB", (WIDTH, HEIGHT), CREAM)
    d = ImageDraw.Draw(img)
    cw, ch, gap = WIDTH // 3, HEIGHT // 2, 26
    f_big, f_small = font(112), font(58)
    for i, c in enumerate(CELLS):
        col, row = i % 3, i // 3
        x0, y0 = col * cw + gap, row * ch + gap
        x1, y1 = (col + 1) * cw - gap, (row + 1) * ch - gap
        d.rounded_rectangle([x0, y0 + 10, x1, y1 + 10], radius=70, fill=(235, 220, 185))   # เงา
        d.rounded_rectangle([x0, y0, x1, y1], radius=70, fill=(255, 255, 255), outline=YELLOW, width=12)
        cx = (x0 + x1) // 2
        icon(d, c["icon"], cx, y0 + 270, 175)
        d.text((cx, y0 + 560), c["label"], font=f_big, fill=INK, anchor="mm")
        d.text((cx, y0 + 685), c["hint"], font=f_small, fill=GREY, anchor="mm")
    out = Path(__file__).resolve().parent.parent / "app" / "assets" / "richmenu.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, optimize=False)
    print(out, out.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
