"""Makes icon/tether-1-phone.ico, the icon beside the clock while a phone is connected: the approved icon, untouched, with a
green dot in its empty corner at the bottom left. Needs Pillow. python tools/make-phone-ico.py"""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent.parent / "icon"
GREEN = (62, 207, 112, 255)
with Image.open(HERE / "tether-1.ico") as ico:
    pages = []
    for size in sorted(ico.info["sizes"]):
        page = ico.ico.getimage(size).convert("RGBA")
        n, big = page.width, 8  # drawn eight times as large, then scaled down: smooth edges
        dot = Image.new("L", (n * big, n * big))
        x, y, r = n * big * .15, n * big * .83, n * big * .125
        ImageDraw.Draw(dot).ellipse((x - r, y - r, x + r, y + r), fill=255)
        page.paste(GREEN, (0, 0), dot.resize((n, n), Image.BOX))
        pages.append(page)
pages[-1].save(HERE / "tether-1-phone.ico", sizes=[p.size for p in pages], append_images=pages[:-1])
