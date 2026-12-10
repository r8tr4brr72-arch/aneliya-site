"""PNG overlays (headers, cards, CTA funnel) drawn with Pillow."""
from __future__ import annotations

import re
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from common import FONTS_DIR, hex_rgb

_cache: dict = {}


def font(style: dict, kind: str, size: int) -> ImageFont.FreeTypeFont:
    key = (style[f"font_{kind}"], size)
    if key not in _cache:
        _cache[key] = ImageFont.truetype(str(FONTS_DIR / style[f"font_{kind}"]), size)
    return _cache[key]


def wrap(text: str, f: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in str(text).split("\n"):
        cur = ""
        for word in [w for w in para.split(" ") if w]:   # a non-breaking space keeps «30 минут» together
            test = f"{cur} {word}".strip()
            if f.getlength(test) <= max_w or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return [line for line in lines if line] or [""]


def _text_block(lines, f, spacing):
    asc, desc = f.getmetrics()
    lh = asc + desc
    w = max(int(f.getlength(line)) for line in lines)
    h = lh * len(lines) + spacing * (len(lines) - 1)
    return w, h, lh


def _shadowed(card: Image.Image, radius: int = 22, offset: int = 10, alpha: int = 90) -> Image.Image:
    pad = radius * 2
    out = Image.new("RGBA", (card.width + pad * 2, card.height + pad * 2), (0, 0, 0, 0))
    mask = card.split()[3].point(lambda a: alpha if a > 0 else 0)
    shadow = Image.new("RGBA", card.size, (0, 0, 0, 255))
    shadow.putalpha(mask)
    out.alpha_composite(shadow, (pad, pad + offset))
    out = out.filter(ImageFilter.GaussianBlur(radius))
    out.alpha_composite(card, (pad, pad))
    return out


def header(style: dict, text: str):
    """Accent pill with white bold text. Returns (image, x, y)."""
    f = font(style, "bold", style["header_size"])
    lines = wrap(text, f, 900)
    tw, th, lh = _text_block(lines, f, 6)
    px, py = 38, 22
    img = Image.new("RGBA", (tw + px * 2, th + py * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius=28, fill=hex_rgb(style["accent"]))
    y = py
    for line in lines:
        d.text(((img.width - f.getlength(line)) / 2, y), line, font=f, fill=hex_rgb(style["text"]))
        y += lh + 6
    img = _shadowed(img)
    return img, (style["width"] - img.width) // 2, style["header_y"] - 44


def card(style: dict, title: str, text: str = ""):
    """White rounded card: accent title + dark body text."""
    W = 900
    ft = font(style, "heavy", 64)
    fb = font(style, "regular", 46)
    tl = wrap(title, ft, W - 100)
    bl = wrap(text, fb, W - 100) if text else []
    _, th, tlh = _text_block(tl, ft, 4)
    bh = _text_block(bl, fb, 8)[1] if bl else 0
    H = 60 + th + (28 + bh if bl else 0) + 60
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=40, fill=hex_rgb(style["card_bg"]))
    d.rounded_rectangle([0, 0, 14, H - 1], radius=7, fill=hex_rgb(style["accent"]))
    y = 60
    for line in tl:
        d.text((60, y), line, font=ft, fill=hex_rgb(style["accent"]))
        y += tlh + 4
    if bl:
        y += 24
        a, de = fb.getmetrics()
        for line in bl:
            d.text((60, y), line, font=fb, fill=hex_rgb(style["card_text"]))
            y += a + de + 8
    img = _shadowed(img)
    return img, (style["width"] - img.width) // 2, style["card_y"] - 44


def cta_bar(style: dict, text: str):
    """Persistent bottom funnel bar (dark translucent pill, keyword in accent)."""
    f = font(style, "bold", 40)
    lines = wrap(text, f, 860)
    tw, th, lh = _text_block(lines, f, 4)
    px, py = 36, 20
    img = Image.new("RGBA", (tw + px * 2, th + py * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius=img.height // 2 if len(lines) == 1 else 30,
                        fill=(15, 15, 15, 205), outline=hex_rgb(style["accent"]), width=4)
    y = py
    for line in lines:
        d.text(((img.width - f.getlength(line)) / 2, y), line, font=f, fill=hex_rgb(style["text"]))
        y += lh + 4
    return img, (style["width"] - img.width) // 2, style["cta_bar_y"]


def cta_final(style: dict, title: str, keyword: str, subtitle: str):
    """Big final call-to-action card with the keyword badge."""
    W = 920
    ft = font(style, "bold", 60)
    fk = font(style, "heavy", 150)
    fs = font(style, "regular", 44)
    tl = wrap(title, ft, W - 100)
    sl = wrap(subtitle, fs, W - 100) if subtitle else []
    _, th, tlh = _text_block(tl, ft, 4)
    kw_w = int(fk.getlength(keyword))
    ka, kd = fk.getmetrics()
    badge_w, badge_h = min(kw_w + 110, W - 60), ka + kd + 40
    sh = _text_block(sl, fs, 8)[1] if sl else 0
    H = 60 + th + 36 + badge_h + (36 + sh if sl else 0) + 64
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=44, fill=hex_rgb(style["card_bg"]))
    y = 60
    for line in tl:
        d.text(((W - ft.getlength(line)) / 2, y), line, font=ft, fill=hex_rgb(style["card_text"]))
        y += tlh + 4
    y += 32
    bx = (W - badge_w) // 2
    d.rounded_rectangle([bx, y, bx + badge_w, y + badge_h], radius=34, fill=hex_rgb(style["accent"]))
    d.text(((W - kw_w) / 2, y + 14), keyword, font=fk, fill=hex_rgb(style["text"]))
    y += badge_h + 36
    a, de = fs.getmetrics()
    for line in sl:
        d.text(((W - fs.getlength(line)) / 2, y), line, font=fs, fill=hex_rgb(style["card_text"]))
        y += a + de + 8
    img = _shadowed(img)
    return img, (style["width"] - img.width) // 2, style["card_y"] - 44


# ================================================================ scene primitives
# Used by compositor.py for plan["scenes"]. All return bare RGBA images; layout is done there.

EMOJI_FONT = FONTS_DIR / "NotoColorEmoji.ttf"


def _rgba(h: str, a: int = 255):
    return (*hex_rgb(h), a)


def emoji(ch: str, size: int) -> Image.Image:
    """Colour emoji rendered from Noto Color Emoji (bitmap font, native size 109)."""
    ch = ch.replace("️", "")
    key = ("emoji", ch, size)
    if key in _cache:
        return _cache[key].copy()
    f = ImageFont.truetype(str(EMOJI_FONT), 109)
    im = Image.new("RGBA", (360, 160), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((10, 10), ch, font=f, embedded_color=True)
    bb = im.getbbox()
    if not bb:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))
    im = im.crop(bb)
    im = im.resize((max(1, round(im.width * size / im.height)), size), Image.LANCZOS)
    _cache[key] = im
    return im.copy()


def _text_img(text: str, f: ImageFont.FreeTypeFont, color, max_w: int | None = None, spacing: int = 6,
              align: str = "center", leading: float | None = None) -> Image.Image:
    lines = wrap(text, f, max_w) if max_w else str(text).split("\n")
    asc, desc = f.getmetrics()
    lh = asc + desc
    if leading:   # serif fonts report a tall line box: set the line step from the font size instead
        spacing = int(f.size * leading) - lh
    w = max(1, max(int(f.getlength(line)) for line in lines))
    h = lh * len(lines) + spacing * (len(lines) - 1)
    pad = 8  # italic overhang
    im = Image.new("RGBA", (w + pad * 2, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        lw = f.getlength(line)
        x = pad + ((w - lw) / 2 if align == "center" else 0)
        d.text((x, i * (lh + spacing)), line, font=f, fill=color)
    return im


def _plain(style: dict, im: Image.Image) -> Image.Image:
    """Words straight on the video (no card): a soft dark halo keeps cream text readable on any background."""
    return _soft_shadow(im, 12, 0.75) if style.get("plain_shadow") else im


def title(style: dict, text: str, size: int | None = None, color: str | None = None) -> Image.Image:
    f = font(style, "title", size or style.get("title_size", 104))
    return _plain(style, _text_img(text, f, _rgba(color or style["ink"]), max_w=940,
                                   leading=style.get("title_leading")))


def body_text(style: dict, text: str, size: int | None = None, color: str | None = None) -> Image.Image:
    f = font(style, "body", size or style.get("body_size", 54))
    return _plain(style, _text_img(text, f, _rgba(color or style["ink"]), max_w=940))


def pill(style: dict, text: str, emo: str | None = None, variant: str = "dark", size: int | None = None) -> Image.Image:
    """dark: emoji outside on the left + filled pill.  light: white rounded badge, emoji inside."""
    fs = size or style.get("pill_size", 46)
    f = font(style, "pill", fs)
    a, de = f.getmetrics()
    th = a + de
    tw = int(f.getlength(text)) + 8
    ph = th + 30
    em = emoji(emo, int(fs * 1.15)) if emo else None
    if variant == "light":
        inner = (em.width + 18 if em else 0) + tw
        badge = Image.new("RGBA", (inner + 64, ph + 12), (0, 0, 0, 0))
        d = ImageDraw.Draw(badge)
        d.rounded_rectangle([0, 0, badge.width - 1, badge.height - 1], radius=int(ph * 0.42),
                            fill=_rgba(style.get("card_bg", "#FFFFFF")))
        x = 32
        if em:
            badge.alpha_composite(em, (x, (badge.height - em.height) // 2))
            x += em.width + 18
        d.text((x, (badge.height - th) // 2), text, font=f, fill=_rgba(style["ink"]))
        return _shadowed(badge, radius=14, offset=6, alpha=45)
    body = Image.new("RGBA", (tw + 56, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(body)
    d.rounded_rectangle([0, 0, body.width - 1, ph - 1], radius=ph // 2, fill=_rgba(style["pill_bg"]))
    d.text((28, (ph - th) // 2 - 2), text, font=f, fill=_rgba(style["pill_text"]))
    if not em:
        return body
    out = Image.new("RGBA", (em.width + 16 + body.width, max(em.height, ph)), (0, 0, 0, 0))
    out.alpha_composite(em, (0, (out.height - em.height) // 2))
    out.alpha_composite(body, (em.width + 16, (out.height - ph) // 2))
    return out


def doc_card(style: dict, heading: str, sub: str = "", emo: str | None = None, lines: int = 3) -> Image.Image:
    """White 'document / app' mockup card: emoji + heading, subheading, grey placeholder lines."""
    W = 820
    fh = font(style, "title", 52)
    fs = font(style, "body", 40)
    em = emoji(emo, 64) if emo else None
    hx = 48 + (em.width + 20 if em else 0)
    hl = wrap(heading, fh, W - hx - 48)
    a, de = fh.getmetrics()
    sa, sd = fs.getmetrics()
    H = 44 + len(hl) * (a + de) + (14 + sa + sd if sub else 0) + 30 + lines * 40 + 30
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=36, fill=_rgba(style.get("card_bg", "#FFFFFF")))
    y = 44
    if em:
        img.alpha_composite(em, (48, y))
    for line in hl:
        d.text((hx, y), line, font=fh, fill=_rgba(style["ink"]))
        y += a + de
    if sub:
        y += 14
        d.text((hx, y), sub, font=fs, fill=_rgba(style.get("muted", "#8A817A")))
        y += sa + sd
    y += 30
    grey = _rgba(style.get("placeholder", "#E7E1DA"))
    for i in range(lines):
        w = int((W - 96) * (1.0, 0.82, 0.6, 0.9)[i % 4])
        d.rounded_rectangle([48, y, 48 + w, y + 18], radius=9, fill=grey)
        y += 40
    return _shadowed(img, radius=18, offset=8, alpha=50)


def arrow(style: dict, length: int = 70, color: str | None = None) -> Image.Image:
    c = _rgba(color or style["ink"])
    im = Image.new("RGBA", (length + 8, 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.line([(4, 20), (length - 6, 20)], fill=c, width=5)
    d.polygon([(length + 4, 20), (length - 14, 8), (length - 14, 32)], fill=c)
    return im


def bar_rect(style: dict, w: int, h: int, color: str) -> Image.Image:
    im = Image.new("RGBA", (w, max(h, 2)), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([0, 0, w - 1, max(h, 2) - 1], radius=min(22, w // 4), fill=_rgba(color))
    return im


def line(style: dict, w: int, thickness: int = 8, color: str | None = None) -> Image.Image:
    im = Image.new("RGBA", (w, thickness), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([0, 0, w - 1, thickness - 1], radius=thickness // 2,
                                         fill=_rgba(color or style["strike"]))
    return im


def serif_header(style: dict, text: str):
    """Hook/header variant: big serif text with soft shadow, straight on the video."""
    f = font(style, "title", style.get("header_size", 64))
    im = _text_img(text, f, _rgba(style.get("header_text", "#FFFFFF")), max_w=920)
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh.putalpha(im.split()[3].point(lambda v: int(v * 0.55)))
    out = Image.new("RGBA", (im.width + 40, im.height + 40), (0, 0, 0, 0))
    out.alpha_composite(sh, (20, 24))
    out = out.filter(ImageFilter.GaussianBlur(8))
    out.alpha_composite(im, (20, 20))
    return out, (style["width"] - out.width) // 2, style["header_y"] - 40


# ================================================================ minimal brand variants
# Quiet, editorial look: spaced caps labels, thin rules, serif italic, translucent brand panels.

def _spaced(d, cx, y, text, f, fill, track):
    widths = [f.getlength(c) for c in text]
    x = cx - (sum(widths) + track * (len(text) - 1)) / 2
    for c, w in zip(text, widths):
        d.text((x, y), c, font=f, fill=fill)
        x += w + track


def _soft_shadow(im: Image.Image, blur: int = 10, alpha: float = 0.55) -> Image.Image:
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh.putalpha(im.split()[3].point(lambda v: int(v * alpha)))
    pad = blur * 3
    out = Image.new("RGBA", (im.width + pad * 2, im.height + pad * 2), (0, 0, 0, 0))
    out.alpha_composite(sh, (pad, pad + 3))
    out = out.filter(ImageFilter.GaussianBlur(blur))
    out.alpha_composite(im, (pad, pad))
    return out


def word_on_video(style: dict, text: str, size: int = 170) -> Image.Image:
    """One word over the footage, no plate: serif italic, cream, soft dark shadow (e.g. «Ойран» above the head)."""
    f = font(style, "title", size)
    im = _text_img(text, f, _rgba(style.get("word_color", "#F0E4CE")), max_w=1000)
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh.putalpha(im.split()[3].point(lambda v: int(v * 0.6)))
    pad = 40
    out = Image.new("RGBA", (im.width + pad * 2, im.height + pad * 2), (0, 0, 0, 0))
    out.alpha_composite(sh, (pad + 3, pad + 8))
    out = out.filter(ImageFilter.GaussianBlur(12))
    out.alpha_composite(im, (pad, pad))
    return out


def header_caps(style: dict, text: str):
    """Small spaced capitals + thin rule, cream, on the video (no plate)."""
    f = font(style, "label", style.get("header_size", 30))
    cream = _rgba(style["text"], 235)
    t = text.upper()
    w = int(sum(f.getlength(c) for c in t) + 9 * (len(t) - 1)) + 40
    im = Image.new("RGBA", (min(w, 1000), 90), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    _spaced(d, im.width / 2, 8, t, f, cream, 9)
    d.line([(im.width / 2 - 50, 66), (im.width / 2 + 50, 66)], fill=cream, width=2)
    im = _soft_shadow(im)
    return im, (style["width"] - im.width) // 2, style["header_y"] - 30


def card_min(style: dict, title: str, text: str = ""):
    """Translucent brand-colour panel, cream serif text, no shadow."""
    W = 880
    ft = font(style, "title", 60)
    fb = font(style, "body", 42)
    tl = wrap(title, ft, W - 120)
    bl = wrap(text, fb, W - 120) if text else []
    a, de = ft.getmetrics()
    ba, bd = fb.getmetrics()
    H = 56 + len(tl) * (a + de) + (24 + len(bl) * (ba + bd + 6) if bl else 0) + 56
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=22, fill=_rgba(style["accent"], 242))
    y = 56
    for line in tl:
        d.text(((W - ft.getlength(line)) / 2, y), line, font=ft, fill=_rgba(style["text"]))
        y += a + de
    if bl:
        y += 24
        d.line([(W / 2 - 40, y - 12), (W / 2 + 40, y - 12)], fill=_rgba(style["text"], 160), width=2)
        for line in bl:
            d.text(((W - fb.getlength(line)) / 2, y), line, font=fb, fill=_rgba(style["text"], 235))
            y += ba + bd + 6
    return im, (style["width"] - W) // 2, style["card_y"]


def cta_bar_min(style: dict, text: str):
    """One line of spaced caps near the bottom, cream with a soft shadow — no pill."""
    f = font(style, "label", 26)
    t = text.upper()
    w = int(sum(f.getlength(c) for c in t) + 6 * (len(t) - 1)) + 40
    im = Image.new("RGBA", (min(w, 1040), 60), (0, 0, 0, 0))
    _spaced(ImageDraw.Draw(im), im.width / 2, 12, t, f, _rgba(style["text"], 230), 6)
    im = _soft_shadow(im, blur=8, alpha=0.7)
    return im, (style["width"] - im.width) // 2, style["cta_bar_y"]


def cta_final_min(style: dict, title: str, keyword: str, subtitle: str):
    """Quiet closing card: caps label, keyword in serif italic, thin rules, translucent brand panel."""
    W = 860
    fl = font(style, "label", 28)
    fk = font(style, "title", 132)
    fs = font(style, "body", 40)
    ka, kd = fk.getmetrics()
    subtitle = re.sub(r"(\d+) ", "\\1\u00a0", subtitle or "")   # «30 минут» never breaks apart
    sl = wrap(subtitle, fs, W - 120) if subtitle else []
    H = 70 + 40 + 30 + ka + kd + 30 + len(sl) * 56 + 70
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=26, fill=_rgba(style.get("cta_bg", style["accent"]), 245))
    cream = _rgba(style["text"])
    y = 70
    _spaced(d, W / 2, y, title.upper(), fl, _rgba(style["text"], 200), 9)
    y += 40 + 30
    d.text(((W - fk.getlength(keyword)) / 2, y), keyword, font=fk, fill=_rgba(style.get("cta_key_color", style["text"])))
    y += ka + kd + 10
    d.line([(W / 2 - 60, y), (W / 2 + 60, y)], fill=_rgba(style["text"], 170), width=2)
    y += 26
    for line in sl:
        d.text(((W - fs.getlength(line)) / 2, y), line, font=fs, fill=_rgba(style["text"], 235))
        y += 56
    return im, (style["width"] - W) // 2, style.get("cta_y", style["card_y"])


# ================================================================ audiogram (voice message pill)
AG_W, AG_H, AG_BARS = 760, 132, 34


def audiogram_base(style: dict, label: str = "") -> Image.Image:
    """Static part: translucent pill, play mark, optional caps label above."""
    top = 46 if label else 0
    im = Image.new("RGBA", (AG_W, AG_H + top), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if label:
        _spaced(d, AG_W / 2, 0, label.upper(), font(style, "label", 22), _rgba(style["text"], 200), 7)
    d.rounded_rectangle([0, top, AG_W - 1, top + AG_H - 1], radius=AG_H // 2, fill=_rgba(style["accent"], 225))
    cx, cy = 66, top + AG_H // 2
    d.ellipse([cx - 34, cy - 34, cx + 34, cy + 34], fill=_rgba(style["text"], 240))
    d.polygon([(cx - 9, cy - 15), (cx - 9, cy + 15), (cx + 16, cy)], fill=_rgba(style["accent"]))
    return im


def audiogram_frame(style: dict, base: Image.Image, env, frame: int) -> Image.Image:
    """Bars follow the voice: the newest loudness enters on the right and scrolls left."""
    im = base.copy()
    d = ImageDraw.Draw(im)
    top = im.height - AG_H
    x0, x1 = 128, AG_W - 44
    step = (x1 - x0) / AG_BARS
    col = _rgba(style["text"], 235)
    for k in range(AG_BARS):
        i = frame - (AG_BARS - 1 - k) * 2
        v = float(env[i]) if 0 <= i < len(env) else 0.0
        h = 8 + v * (AG_H - 52)
        x = x0 + k * step + step / 2
        d.rounded_rectangle([x - 4, top + AG_H / 2 - h / 2, x + 4, top + AG_H / 2 + h / 2], radius=4, fill=col)
    return im


# ================================================================ chapter wipe & typing chat
def chapter_frame(style: dict, num: str, title: str, lt: float, dur: float) -> Image.Image:
    """Full-frame brand-colour wipe: slides in from the left, holds the chapter title, slides out."""
    W, H = style["width"], style["height"]
    tin, tout = 0.28, 0.28
    if lt < tin:
        cover = ease(lt / tin)
        x0, x1 = 0, int(W * cover)
    elif lt > dur - tout:
        cover = ease((lt - (dur - tout)) / tout)
        x0, x1 = int(W * cover), W
    else:
        x0, x1 = 0, W
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if x1 <= x0:
        return im
    d = ImageDraw.Draw(im)
    d.rectangle([x0, 0, x1, H], fill=_rgba(style["accent"]))
    if tin * 0.8 < lt < dur - tout * 0.6:
        cream = _rgba(style["text"])
        _spaced(d, W / 2, H / 2 - 110, num.upper(), font(style, "label", 30), _rgba(style["text"], 210), 10)
        d.line([(W / 2 - 50, H / 2 - 50), (W / 2 + 50, H / 2 - 50)], fill=_rgba(style["text"], 180), width=2)
        ft = font(style, "title", 104)
        y = H / 2 - 20
        for line in wrap(title, ft, 900):
            d.text(((W - ft.getlength(line)) / 2, y), line, font=ft, fill=cream)
            y += 120
    return im


def ease(p: float) -> float:
    p = min(max(p, 0.0), 1.0)
    return p * p * (3 - 2 * p)


def chat_frame(style: dict, user: str, reply: str, lt: float, type_dur: float, label: str = "ИИ") -> Image.Image:
    """Messenger-style card: the prompt types itself, then the AI answers (dots, then text)."""
    W = 900
    fb = font(style, "body", 40)
    fl = font(style, "label", 22)
    a, de = fb.getmetrics()
    lh = a + de + 6
    ul = wrap(user, fb, W - 260)
    rl = wrap(reply, fb, W - 260) if reply else []
    uh = len(ul) * lh + 44
    rh = max(1, len(rl)) * lh + 44
    H = 90 + uh + 30 + (rh if reply else 0) + 50
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=34, fill=_rgba(style.get("card_bg", "#F4F0E8"), 245))
    _spaced(d, W / 2, 34, label.upper(), fl, _rgba(style.get("muted", "#8D8077")), 7)
    # user bubble (right), typed progressively
    shown = int(len(user) * min(1.0, max(0.0, lt / type_dur)))
    txt = user[:shown]
    y = 90
    bw = max(fb.getlength(line) for line in ul) + 56
    d.rounded_rectangle([W - 40 - bw, y, W - 40, y + uh], radius=26, fill=_rgba(style["accent"]))
    yy, count = y + 22, 0
    for line in ul:
        part = txt[count:count + len(line)]
        d.text((W - 40 - bw + 28, yy), part, font=fb, fill=_rgba(style["text"]))
        count += len(line) + 1
        if len(part) < len(line):
            if int(lt * 2) % 2 == 0:
                cx = W - 40 - bw + 28 + fb.getlength(part) + 3
                d.rectangle([cx, yy + 6, cx + 3, yy + a], fill=_rgba(style["text"]))
            break
        yy += lh
    # reply bubble (left): thinking dots, then the answer
    if reply and lt > type_dur + 0.25:
        y2 = y + uh + 30
        think = lt - type_dur - 0.25
        rw = (max(fb.getlength(line) for line in rl) + 56) if think > 0.9 else 170
        d.rounded_rectangle([40, y2, 40 + rw, y2 + (rh if think > 0.9 else 84)], radius=26, fill=_rgba(style.get("placeholder", "#E6DED2")))
        if think <= 0.9:
            for k in range(3):
                on = int(think * 6) % 3 == k
                d.ellipse([78 + k * 34, y2 + 32, 96 + k * 34, y2 + 50], fill=_rgba(style["ink"], 230 if on else 110))
        else:
            yy = y2 + 22
            for line in rl:
                d.text((68, yy), line, font=fb, fill=_rgba(style["ink"]))
                yy += lh
    return im


# ================================================================ "studio" panel: marks and app window
def panel_marks(style: dict, panel: Image.Image, step: str | None, counter: str | None):
    """Registration crosses in the corners, a step tag on top and a [ 01 / 10 ] counter at the bottom."""
    d = ImageDraw.Draw(panel)
    W, H = panel.size
    col = _rgba(style.get("muted", "#9A9A9A"), 200)
    for cx, cy in ((48, 150), (W - 48, 150), (48, H - 48), (W - 48, H - 48)):
        d.line([(cx - 12, cy), (cx + 12, cy)], fill=col, width=2)
        d.line([(cx, cy - 12), (cx, cy + 12)], fill=col, width=2)
    if step:
        f = font(style, "label", 22)
        t = step.upper()
        w = sum(f.getlength(c) for c in t) + 4 * (len(t) - 1) + 44
        x0 = (W - w) / 2
        d.rounded_rectangle([x0, 136, x0 + w, 176], radius=20, outline=col, width=2)
        _spaced(d, W / 2, 144, t, f, col, 4)
    if counter:
        _spaced(d, W / 2, H - 62, counter, font(style, "label", 22), col, 3)


def window_frame(style: dict, title: str, lines: list, lt: float, type_dur: float, dark: bool = True) -> Image.Image:
    """macOS-style window; its lines type themselves (terminal / document)."""
    W = 900
    fb = font(style, "body", 36)
    a, de = fb.getmetrics()
    lh = a + de + 10
    H = 74 + 36 + max(1, len(lines)) * lh + 40
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    bg, bar, ink = (("#1B1B1D", "#2A2A2D", "#EDEDED") if dark else ("#FFFFFF", "#ECEBE8", "#1A1A1A"))
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=22, fill=_rgba(bg))
    d.rounded_rectangle([0, 0, W - 1, 74], radius=22, fill=_rgba(bar))
    d.rectangle([0, 50, W - 1, 74], fill=_rgba(bar))
    for k, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        d.ellipse([30 + k * 34, 26, 52 + k * 34, 48], fill=_rgba(c))
    if title:
        ft = font(style, "label", 22)
        d.text(((W - ft.getlength(title)) / 2, 25), title, font=ft, fill=_rgba(ink, 170))
    total = sum(len(x) for x in lines)
    shown = int(total * min(1.0, max(0.0, lt / type_dur)))
    y, used = 74 + 36, 0
    for line in lines:
        part = line[: max(0, shown - used)]
        d.text((44, y), part, font=fb, fill=_rgba(ink))
        if len(part) < len(line):
            if int(lt * 2) % 2 == 0:
                cx = 44 + fb.getlength(part) + 3
                d.rectangle([cx, y + 6, cx + 12, y + a], fill=_rgba(style["accent"]))
            break
        used += len(line)
        y += lh
    return im


# ---------------------------------------------------------------- editorial
def step_numeral(style: dict, num: str, label: str = "", total: str = "") -> Image.Image:
    """Big serif step number beside the speaker, small spaced caps above it and a thin accent rule."""
    fn = font(style, "title", int(style.get("numeral_size", 300)))
    fl = font(style, "label", 24)
    cap = (label or "").upper()
    cap_w = sum(fl.getlength(c) for c in cap) + 5 * max(0, len(cap) - 1) if cap else 0
    nb = fn.getbbox(num)
    nw, nh = nb[2] - nb[0], nb[3] - nb[1]
    tot = f"/ {total}" if total else ""
    ft = font(style, "label", 26)
    tw = ft.getlength(tot) if tot else 0
    W = int(max(nw + (tw + 14 if tot else 0), cap_w) + 60)
    H = int(nh + 120)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    col = _rgba(style["text"])
    if cap:
        _spaced(d, 30 + cap_w / 2, 20, cap, fl, _rgba(style["text"], 230), 5)
        d.line([(30, 62), (30 + max(60, min(cap_w, 140)), 62)], fill=_rgba(style["accent"]), width=3)
    d.text((30 - nb[0], 84 - nb[1]), num, font=fn, fill=col)
    if tot:
        d.text((30 + nw + 14, 84 + nh - ft.getbbox(tot)[3]), tot, font=ft, fill=_rgba(style["text"], 200))
    return _soft_shadow(im, 12, 0.5)


def overlay_card(style: dict, w: int, h: int) -> Image.Image:
    """Soft cream card that carries floating inserts over the footage (editorial), with a thin accent rule."""
    r = int(style.get("overlay_card_radius", 34))
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=_rgba(style.get("overlay_card_bg", style["card_bg"]),
                                                                   int(255 * float(style.get("overlay_card_alpha", 0.94)))))
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, outline=_rgba(style["accent"], 150), width=2)
    return _shadowed(im, 26, 12, 70)


# ================================================================ picture stickers (illustrations cut out of a light background)
def picture_sticker(style: dict, path: str, height: int, rot: float = 0.0, border: int = 11) -> Image.Image:
    """An illustration as a die-cut sticker: the light background connected to the edges is removed
    (PNG with transparency is used as is), then a cream outline and a soft brand-coloured shadow."""
    from PIL import ImageChops
    im = Image.open(path)
    if im.mode in ("RGBA", "LA") and im.getextrema()[-1][0] < 250:
        cut = im.convert("RGBA")
    else:
        rgb = im.convert("RGB")
        w, h = rgb.size
        light = rgb.convert("L").point(lambda v: 255 if v > int(style.get("sticker_bg_level", 236)) else 0)
        ff = light.copy()
        for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)):
            if ff.getpixel(xy) == 255:
                ImageDraw.floodfill(ff, xy, 128)
        bg = ff.point(lambda v: 255 if v == 128 else 0)
        alpha = ImageChops.invert(bg)
        # drop specks: anything not attached to the main figure (small islands of petals/dust)
        alpha = alpha.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(0.8))
        cut = rgb.convert("RGBA")
        cut.putalpha(alpha)
    bb = cut.split()[3].point(lambda v: 255 if v > 30 else 0).getbbox()
    cut = cut.crop(bb)
    cut = cut.resize((max(1, round(cut.width * height / cut.height)), height), Image.LANCZOS)
    pad = border * 2 + 4
    c = Image.new("RGBA", (cut.width + 2 * pad, cut.height + 2 * pad), (0, 0, 0, 0))
    c.alpha_composite(cut, (pad, pad))
    a = c.split()[3].point(lambda v: 255 if v > 60 else 0)
    ring = a.filter(ImageFilter.MaxFilter(border * 2 + 1)).filter(ImageFilter.GaussianBlur(1.1))
    plate = Image.new("RGBA", c.size, _rgba(style.get("sticker_border", style.get("overlay_card_bg", "#F4F0E8"))))
    plate.putalpha(ring)
    plate.alpha_composite(c)
    out = _shadowed(plate, radius=16, offset=9, alpha=80)
    return out.rotate(rot, resample=Image.BICUBIC, expand=True) if rot else out


# ================================================================ falling sakura petals (around picture stickers)
_PETALS: list = []


def _petal_sprites() -> list:
    """A handful of soft sakura petals: an oval with a small notch at the tip and a deeper pink base."""
    if _PETALS:
        return _PETALS
    import random
    rnd = random.Random(7)
    for col, deep in (("#F6D3DB", "#E59AAE"), ("#F2C2CE", "#D9839A"), ("#FBE4E8", "#EDB3C1"), ("#EFB6C4", "#D27891")):
        for size in (34, 46):
            S = size * 4
            im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.ellipse([S * 0.18, S * 0.06, S * 0.82, S * 0.94], fill=_rgba(col))
            d.ellipse([S * 0.34, S * 0.55, S * 0.66, S * 0.94], fill=_rgba(deep, 150))    # deeper pink at the base
            d.polygon([(S * 0.42, S * 0.04), (S * 0.5, S * 0.17), (S * 0.58, S * 0.04)], fill=(0, 0, 0, 0))   # notch
            im = im.filter(ImageFilter.GaussianBlur(S * 0.012))
            _PETALS.append(im.resize((int(size * (0.75 + 0.1 * rnd.random())), size), Image.LANCZOS))
    return _PETALS


def petals_frame(w: int, h: int, lt: float, dur: float, n: int = 14, seed: int = 1) -> Image.Image:
    """Petals drift down and sway across a w×h area; they fade in at the top and out near the bottom."""
    import math
    import random
    sprites = _petal_sprites()
    rnd = random.Random(seed)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fade_all = min(1.0, lt / 0.35, max(0.0, (dur - lt) / 0.35))
    for i in range(n):
        spr = sprites[rnd.randrange(len(sprites))]
        x0 = rnd.uniform(0.05, 0.95) * w
        speed = rnd.uniform(110, 190)                       # px per second
        phase = rnd.uniform(0, 1)
        sway, wob = rnd.uniform(18, 46), rnd.uniform(1.2, 2.4)
        spin = rnd.uniform(-90, 90)
        y = ((phase * (h + 80) + speed * lt) % (h + 80)) - 60
        x = x0 + sway * math.sin(wob * lt + i)
        k = y / h
        a = fade_all * min(1.0, (k + 0.1) / 0.2) * min(1.0, max(0.0, (1 - k) / 0.25))
        if a <= 0.02:
            continue
        flip = abs(math.cos(wob * lt * 0.8 + i))            # the petal turns in the air
        im = spr.resize((max(4, int(spr.width * (0.45 + 0.55 * flip))), spr.height), Image.BILINEAR)
        im = im.rotate(spin * lt + i * 40, resample=Image.BICUBIC, expand=True)
        if a < 0.99:
            im.putalpha(im.split()[3].point(lambda v, a=a: int(v * a)))
        out.alpha_composite(im, (int(x - im.width / 2), int(y - im.height / 2)))
    return out

