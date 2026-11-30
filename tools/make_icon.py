"""Draws the VidGrab mark and writes vidgrab/assets/icon.ico (+ logo.png).

The mark: a play triangle (the video) turned to point down into a tray bar (saved to
your PC). One shape reads as both "play" and "download", which is the whole product.
Ink on Signal Yellow, square tile, the same as the in-app header mark (ui.Mark).

Run:  python tools/make_icon.py
"""
import os

from PIL import Image, ImageDraw

YELLOW = (245, 196, 0, 255)
INK = (16, 18, 20, 255)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "vidgrab", "assets")

# Geometry on a unit square; ui.Mark uses the same numbers.
TRIANGLE = ((0.24, 0.17), (0.76, 0.17), (0.50, 0.62))   # equilateral, like a play button
TRAY = (0.24, 0.72, 0.76, 0.82)        # x0, y0, x1, y1
RADIUS = 0.0                           # square tile, like every corner in the app


def draw(size: int) -> Image.Image:
    big = size * 8                     # supersample, then shrink for clean edges
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, big - 1, big - 1), radius=int(RADIUS * big), fill=YELLOW)
    d.polygon([(x * big, y * big) for x, y in TRIANGLE], fill=INK)
    x0, y0, x1, y1 = TRAY
    d.rectangle((x0 * big, y0 * big, x1 * big, y1 * big), fill=INK)
    return img.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(OUT, exist_ok=True)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [draw(s) for s in sizes]
    frames[-1].save(os.path.join(OUT, "icon.ico"), format="ICO",
                    sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    draw(512).save(os.path.join(OUT, "logo.png"))
    print("wrote", os.path.join(OUT, "icon.ico"))


if __name__ == "__main__":
    main()
