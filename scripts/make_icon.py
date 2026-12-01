"""Regenerate the app icon (assets/icon.ico) and the window favicon from the UI brand badge.

The artwork mirrors `.brand-badge` in web_ui/styles.css: a rounded square with a
cyan -> blue diagonal gradient and a bold white "D10". Requires Pillow (Windows fonts).

    python scripts/make_icon.py
"""

from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = pathlib.Path(__file__).resolve().parents[1]
ICO_PATH = ROOT / "assets" / "icon.ico"
FAVICON_PATH = ROOT / "d10_configurator" / "web_ui" / "favicon.png"

CYAN = (0, 212, 255)
BLUE = (37, 99, 235)
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\seguibl.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
)
SS = 4  # supersampling factor for smooth edges


def _font(size: int) -> ImageFont.FreeTypeFont:
    for cand in FONT_CANDIDATES:
        if pathlib.Path(cand).is_file():
            return ImageFont.truetype(cand, size)
    raise SystemExit("No bold TrueType font found (expected Segoe UI / Arial on Windows).")


def render(size: int = 256) -> Image.Image:
    big = size * SS
    # Diagonal gradient
    grad = Image.new("RGB", (big, big))
    px = grad.load()
    for y in range(big):
        for x in range(big):
            t = (x + y) / (2 * (big - 1))
            px[x, y] = tuple(round(CYAN[i] + (BLUE[i] - CYAN[i]) * t) for i in range(3))

    margin = round(big * 0.04)
    radius = round(big * 0.22)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (margin, margin, big - margin, big - margin), radius=radius, fill=255
    )
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    # Soft inner highlight on the top half for depth
    gloss = Image.new("L", (big, big), 0)
    ImageDraw.Draw(gloss).rounded_rectangle(
        (margin, margin, big - margin, big // 2), radius=radius, fill=38
    )
    gloss = Image.composite(gloss, Image.new("L", (big, big), 0), mask)
    img = Image.alpha_composite(img, Image.merge("RGBA", (*[Image.new("L", (big, big), 255)] * 3, gloss)))

    draw = ImageDraw.Draw(img)
    font = _font(round(big * 0.40))
    text = "D10"
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    pos = ((big - tw) / 2 - box[0], (big - th) / 2 - box[1])

    shadow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((pos[0], pos[1] + big * 0.015), text, font=font, fill=(7, 10, 16, 140))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(big * 0.012)))
    ImageDraw.Draw(img).text(pos, text, font=font, fill=(255, 255, 255, 255))

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    master = render(256)
    ICO_PATH.parent.mkdir(parents=True, exist_ok=True)
    master.save(ICO_PATH, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    master.resize((64, 64), Image.LANCZOS).save(FAVICON_PATH, optimize=True)
    print(f"Wrote {ICO_PATH.relative_to(ROOT)} and {FAVICON_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
