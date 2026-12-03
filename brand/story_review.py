"""Единый шаблон сторис с отзывом (ANELI.M).

Пример:
  python3 brand/story_review.py --game "Лила" --out review.jpg shot1.jpg [shot2.jpg ...]

Скриншоты переписки (тёмная тема) режутся на отдельные пузыри автоматически,
серая рамка вокруг убирается. Фон, шрифты, заголовок и подпись — всегда одни и те же.
"""
import argparse
import os
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1080, 1920
CREAM = (246, 236, 218)
GOLD = (232, 196, 140)
SERIF = os.path.join(HERE, "fonts", "PT_Serif-Web-Italic.ttf")
SANS = os.path.join(HERE, "fonts", "Montserrat.ttf")
BG = os.path.join(HERE, "bg-review.jpg")


def serif(size):
    return ImageFont.truetype(SERIF, size)


def sans(size, weight=600):
    font = ImageFont.truetype(SANS, size)
    try:
        font.set_variation_by_axes([weight])
    except Exception:
        pass
    return font


def background():
    b = Image.open(BG).convert("RGB")
    s = max(H / b.height, W / b.width)
    b = b.resize((int(b.width * s) + 1, int(b.height * s) + 1), Image.LANCZOS)
    x, y = (b.width - W) // 2, (b.height - H) // 2
    b = b.crop((x, y, x + W, y + H)).filter(ImageFilter.GaussianBlur(2))
    b = ImageEnhance.Color(b).enhance(0.9).convert("RGBA")
    ov = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(ov)
    for yy in range(H):
        t = yy / H
        a = 0.45 + 0.25 * max(0, 1 - t * 3) + 0.15 * max(0, t * 3 - 2)
        d.line([(0, yy), (W, yy)], fill=(20, 12, 6, int(255 * min(a, 0.85))))
    b.alpha_composite(ov)
    return b


def center(d, y, text, font, fill):
    d.text(((W - d.textlength(text, font=font)) / 2, y), text, font=font, fill=fill)


def bubbles(path):
    """Вырезает пузыри сообщений из скриншота тёмной темы; иначе — весь скрин."""
    im = Image.open(path).convert("RGB")
    w, h = im.size
    lum = lambda p: sum(p) / 3
    border = lum(im.getpixel((2, h // 2)))
    # левая граница пузыря
    bx = next((x for x in range(0, w // 4) if abs(lum(im.getpixel((x, h // 2))) - border) > 20), None)
    if bx is None:
        return [im]
    # строка принадлежит пузырю, если хоть одна точка в середине ширины отличается от рамки
    cols = [w // 3, w // 2, 2 * w // 3]
    inside = [any(abs(lum(im.getpixel((c, y))) - border) > 20 for c in cols) for y in range(h)]
    runs, start = [], None
    for y, v in enumerate(inside + [False]):
        if v and start is None:
            start = y
        elif not v and start is not None:
            if y - start > 60:
                runs.append((start, y))
            start = None
    out = []
    for y0, y1 in runs:
        mid = (y0 + y1) // 2
        x1 = max(x for x in range(w) if abs(lum(im.getpixel((x, mid))) - border) > 20)
        out.append(im.crop((bx, y0, x1 + 1, y1)))
    return out or [im]


def render(game, shots, out):
    img = background()
    d = ImageDraw.Draw(img)
    y0 = 200
    center(d, y0, "ОТЗЫВ УЧАСТНИЦЫ ПОСЛЕ ИГРЫ", sans(30), GOLD)
    center(d, y0 + 48, f"«{game}»", serif(96), CREAM)
    d.line([(W / 2 - 60, y0 + 188), (W / 2 + 60, y0 + 188)], fill=GOLD, width=2)

    parts = [p for s in shots for p in bubbles(s)]
    gap, top, bottom = 24, 470, 1700
    sw = 900
    total = sum(int(p.height * sw / p.width) for p in parts) + gap * (len(parts) - 1)
    if total > bottom - top:  # длинный отзыв — уменьшаем ширину
        sw = int(sw * (bottom - top) / total)
        total = bottom - top
    # короткий отзыв — ставим блок по центру свободной зоны (но не выше top)
    y = top + max(0, (bottom - top - total) // 2 - 80)
    for p in parts:
        sh = int(p.height * sw / p.width)
        p = p.resize((sw, sh), Image.LANCZOS).convert("RGBA")
        m = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, sw, sh], 48, fill=255)
        x = (W - sw) // 2
        sl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sl).rounded_rectangle([x + 8, y + 20, x + sw + 8, y + sh + 20], 48, fill=(0, 0, 0, 130))
        img.alpha_composite(sl.filter(ImageFilter.GaussianBlur(26)))
        img.paste(p, (x, y), m)
        y += sh + gap
    d = ImageDraw.Draw(img)
    center(d, 1760, "ANELI.M", sans(28), GOLD)
    img.convert("RGB").save(out, quality=95)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", required=True, help="Гейша / Лила / Территория денег / МАК-вечер ...")
    ap.add_argument("--out", required=True)
    ap.add_argument("shots", nargs="+")
    a = ap.parse_args()
    render(a.game, a.shots, a.out)
