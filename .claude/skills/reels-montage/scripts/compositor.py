"""Frame-by-frame graphics layer: every overlay (headers, cards, CTA, scene pills, bars, counters…)
is an Element with its own animation. The layer is streamed as raw RGBA frames into ffmpeg."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable

from PIL import Image, ImageFilter

import graphics as g
from common import Timeline

POP = 0.38      # spring pop-in duration, s
MAX_W = 960     # widest a scene block may be (px)
FADE_OUT = 0.15


@dataclass
class Element:
    img: Image.Image | None
    x: int
    y: int
    start: float
    end: float
    anim: str = "pop"            # pop | fade | slide | wipe | grow | none
    anim_dur: float = POP
    sfx: str | None = None
    z: int = 0
    hold_to_end: bool = False    # no fade-out (last element of the video)
    dynamic: Callable[[float], Image.Image] | None = None   # re-rendered per frame (counters)
    dyn_dur: float = 0.0
    meta: dict = field(default_factory=dict)

    def size(self):
        im = self.img if self.img is not None else self.dynamic(1e9)
        return im.size


def spring(p: float) -> float:
    return 1 - math.exp(-5.5 * p) * math.cos(9.5 * p)


def ease_out(p: float) -> float:
    return 1 - (1 - p) ** 3


def _tilt(img: Image.Image, ang: float) -> Image.Image:
    """Rotate a flat element around its horizontal axis in perspective (ang in radians, >0: top leans away)."""
    if abs(ang) < 0.01:
        return img
    w, h = img.size
    k = 0.28 * math.sin(abs(ang))              # how much the far edge narrows
    nh = max(1, round(h * math.cos(ang)))
    far = w * k / 2
    # target quad (tl, tr, br, bl) in the output; far edge is the top when ang > 0
    if ang > 0:
        quad = [(far, 0), (w - far, 0), (w, nh), (0, nh)]
    else:
        quad = [(0, 0), (w, 0), (w - far, nh), (far, nh)]
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    import numpy as np
    A, B = [], []
    for (xo, yo), (xs, ys) in zip(quad, src):       # solve output->source homography
        A.append([xo, yo, 1, 0, 0, 0, -xs * xo, -xs * yo]); B.append(xs)
        A.append([0, 0, 0, xo, yo, 1, -ys * xo, -ys * yo]); B.append(ys)
    c = np.linalg.solve(np.array(A, float), np.array(B, float))
    return img.transform((w, nh), Image.PERSPECTIVE, tuple(c), Image.BICUBIC)


def _depth_shadow(img: Image.Image, blur: int = 22, dy: int = 18, alpha: float = 0.32) -> tuple[Image.Image, int]:
    """Soft long shadow + tight contact shadow under the element; returns the image and the added padding."""
    pad = blur * 2 + dy
    a = img.split()[3]
    out = Image.new("RGBA", (img.width + 2 * pad, img.height + 2 * pad), (0, 0, 0, 0))
    for b, oy, al in ((blur, dy, alpha), (max(2, blur // 5), max(2, dy // 5), alpha * 0.9)):
        sh = Image.new("RGBA", img.size, (12, 6, 4, 255))
        sh.putalpha(a.point(lambda v, al=al: int(v * al)))
        lay = Image.new("RGBA", out.size, (0, 0, 0, 0))
        lay.alpha_composite(sh, (pad, pad + oy))
        out.alpha_composite(lay.filter(ImageFilter.GaussianBlur(b)))
    out.alpha_composite(img, (pad, pad))
    return out, pad


class Compositor:
    def __init__(self, W: int, H: int, fps: int, depth: bool = False):
        self.W, self.H, self.fps = W, H, fps
        self.depth = depth          # «объём»: 3D-вход с наклоном и смазом, тени, лёгкое парение, мягкий уход
        self.els: list[Element] = []
        self.overlay_intervals: list[tuple[float, float]] = []   # top-of-frame inserts: subtitles step aside
        self.hide_sub_intervals: list[tuple[float, float]] = []  # full-frame chapter wipes: no subtitles
        self.top_intervals: list[tuple[float, float]] = []       # graphics panel on top, speaker in the lower half

    def add(self, el: Element):
        if el.end - el.start < 0.12:
            return
        if self.depth and el.img is not None and 8 <= el.z <= 35 and not el.meta.get("flat") \
                and el.anim not in ("none", "wipe", "grow"):
            a = el.img.split()[3]
            cover = sum(1 for v in a.resize((40, 20)).getdata() if v > 128) / 800
            # bare text gets only a faint lift; plates and cards get the full long shadow
            el.img, pad = _depth_shadow(el.img, 10, 6, 0.16) if cover < 0.45 else _depth_shadow(el.img)
            el.x, el.y = el.x - pad, el.y - pad
            el.meta["depth"] = True
            el.meta["phase"] = (len(self.els) * 1.7) % 6.28
        self.els.append(el)

    # ------------------------------------------------------------------ per-frame
    def _state(self, el: Element, t: float):
        """Return (image, x, y, alpha) for element at time t, or None."""
        lt = t - el.start
        img = el.dynamic(lt) if el.dynamic else el.img
        x, y, alpha = el.x, el.y, 1.0
        if el.dynamic and "cx" in el.meta:
            x = round(el.meta["cx"] - img.width / 2)
        if el.meta.get("depth"):
            return self._depth_state(el, img, x, y, lt, t)
        if el.anim in ("pop", "fade", "slide") and lt < el.anim_dur:
            p = max(lt / el.anim_dur, 0.0)
            alpha = min(1.0, p / 0.45)
            if el.anim == "pop":
                s = 0.55 + 0.45 * spring(p)
                w, h = max(1, round(img.width * s)), max(1, round(img.height * s))
                cx, cy = x + img.width / 2, y + img.height / 2
                img = img.resize((w, h), Image.BILINEAR)
                x, y = round(cx - w / 2), round(cy - h / 2)
            elif el.anim == "slide":
                y = round(y + 40 * (1 - ease_out(p)))
        elif el.anim == "wipe" and lt < el.anim_dur:
            w = max(1, round(img.width * ease_out(max(lt / el.anim_dur, 0))))
            img = img.crop((0, 0, w, img.height))
        elif el.anim == "grow" and lt < el.anim_dur:
            h = max(1, round(img.height * ease_out(max(lt / el.anim_dur, 0))))
            img = img.crop((0, img.height - h, img.width, img.height))
            y = y + (el.img.height - h)
        if not el.hold_to_end and el.end - t < FADE_OUT:
            alpha *= max(0.0, (el.end - t) / FADE_OUT)
        return img, x, y, alpha

    DEPTH_IN, DEPTH_OUT = 0.55, 0.32

    def _depth_state(self, el: Element, img, x, y, lt, t):
        """Entrance: comes from depth (tilted back, smaller, motion-blurred) and settles with a spring;
        idle: floats a few px; exit: sinks back and blurs out."""
        alpha, ang, s, blur, dy = 1.0, 0.0, 1.0, 0.0, 0.0
        if lt < self.DEPTH_IN:
            p = max(lt / self.DEPTH_IN, 0.0)
            sp = spring(p)
            alpha = min(1.0, p / 0.35)
            ang = 0.9 * (1 - sp)                     # ~50° back → flat, with a small overshoot past flat
            s = 0.78 + 0.22 * sp
            dy = 90 * (1 - ease_out(p))
            blur = 9 * (1 - ease_out(min(1.0, p * 1.6)))
        dy += 5 * math.sin(2 * math.pi * lt / 3.4 + el.meta.get("phase", 0))   # idle float
        out_left = el.end - t
        if not el.hold_to_end and out_left < self.DEPTH_OUT:
            q = 1 - max(out_left, 0) / self.DEPTH_OUT
            alpha *= 1 - q
            s *= 1 - 0.08 * q
            ang -= 0.5 * q
            blur = max(blur, 7 * q)
        if ang:
            img = _tilt(img, ang)
        if abs(s - 1) > 0.005:
            img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.BILINEAR)
        if blur > 0.5:
            img = img.filter(ImageFilter.GaussianBlur(blur))
        cx, cy = x + el.img.width / 2, y + el.img.height / 2
        return img, round(cx - img.width / 2), round(cy - img.height / 2 + dy), alpha

    def _key(self, t: float, active: list[Element]):
        parts = []
        for el in active:
            lt = t - el.start
            if el.meta.get("depth"):     # always moving a little
                parts.append((id(el), round(t, 3)))
                continue
            animating = lt < max(el.anim_dur, el.dyn_dur) or (not el.hold_to_end and el.end - t < FADE_OUT)
            parts.append((id(el), round(t, 3) if animating else None))
        return tuple(parts)

    def frames(self, duration: float):
        """Yield raw RGBA bytes for every frame; static frames are reused."""
        n = int(round(duration * self.fps))
        els = sorted(self.els, key=lambda e: e.z)
        last_key, last_bytes = None, None
        blank = bytes(self.W * self.H * 4)
        for i in range(n):
            t = i / self.fps
            active = [e for e in els if e.start <= t < e.end]
            if not active:
                last_key = None
                yield blank
                continue
            key = self._key(t, active)
            if key == last_key:
                yield last_bytes
                continue
            canvas = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
            for el in active:
                img, x, y, alpha = self._state(el, t)
                if alpha <= 0.01:
                    continue
                if alpha < 0.999:
                    img = img.copy()
                    img.putalpha(img.split()[3].point(lambda v, a=alpha: int(v * a)))
                # clip to canvas
                sx, sy = max(0, -x), max(0, -y)
                if sx or sy:
                    img = img.crop((sx, sy, img.width, img.height))
                    x, y = x + sx, y + sy
                if x >= self.W or y >= self.H:
                    continue
                canvas.alpha_composite(img, (x, y))
            last_key, last_bytes = key, canvas.tobytes()
            yield last_bytes

    def sfx_events(self):
        return [(e.start, e.sfx) for e in self.els if e.sfx]


# ====================================================================== scenes
def _clip_frames(it: dict, plan: dict, width: int):
    """Decode a clip once to a raw RGBA cache next to it and return (frame(lt) -> Image, duration)."""
    import json
    import subprocess
    from pathlib import Path
    import numpy as np
    f = Path(it["file"])
    if not f.is_absolute():
        f = (Path(plan.get("video", ".")).parent / f).resolve()
    if not f.exists():
        print(f"  ! вставка-клип не найдена: {f}")
        return None, 0
    pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=width,height,r_frame_rate", "-of", "json", str(f)],
                                   capture_output=True, text=True).stdout)["streams"][0]
    w = width // 2 * 2
    h = int(pr["height"] * w / pr["width"]) // 2 * 2
    raw = f.with_suffix(f".{w}x{h}.rgba")
    if not raw.exists() or raw.stat().st_mtime < f.stat().st_mtime:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-vf", f"scale={w}:{h},fps=30",
                        "-f", "rawvideo", "-pix_fmt", "rgba", str(raw)], check=True)
    data = np.memmap(raw, dtype=np.uint8, mode="r")
    n = data.size // (w * h * 4)
    frames = data[: n * w * h * 4].reshape(n, h, w, 4)
    r = float(it.get("radius", 26))

    def frame(lt, frames=frames, n=n):
        k = min(max(int(lt * 30), 0), n - 1)
        im = Image.fromarray(np.array(frames[k]), "RGBA")
        if r:
            msk = Image.new("L", im.size, 0)
            from PIL import ImageDraw
            ImageDraw.Draw(msk).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=int(r), fill=255)
            im.putalpha(msk)
        return im
    return frame, n / 30


def _fmt_num(v: float, decimals: int = 0) -> str:
    s = f"{v:,.{decimals}f}".replace(",", " ").replace(" ", " ")
    return s


def build_scenes(comp: Compositor, plan: dict, style: dict, tl: Timeline, video_end: float) -> list[tuple[float, float]]:
    """Adds scene elements; returns split-layout intervals (output time)."""
    scenes = sorted(plan.get("scenes", []), key=lambda s: s["at"])
    splits = []
    prev_end_panel = -1.0
    sfx = style["sfx"]
    W = style["width"]
    hard_starts: set[float] = set()   # card swaps that must be instant (scene opens with an insert, e.g. on a jump cut)
    for si, sc in enumerate(scenes):
        s0 = tl.map(sc["at"])
        if sc.get("until") is not None:
            s1 = tl.map(sc["until"])
        elif si + 1 < len(scenes):
            s1 = tl.map(scenes[si + 1]["at"])
        else:
            s1 = s0 + float(sc.get("dur", 4))
        s1 = min(s1, video_end)
        # panel layouts must butt up against the next panel scene: a gap of a few frames shows the raw
        # full-frame video in between and reads as "a frame laid over the top" (a visible glitch)
        if si + 1 < len(scenes):
            nxt = scenes[si + 1]
            n0 = tl.map(nxt["at"])
            same = sc.get("layout", "split") in ("top", "split") and nxt.get("layout", "split") in ("top", "split")
            if same and 0 < n0 - s1 < float(style.get("panel_gap_fill", 1.5)):
                s1 = n0
            if s1 > n0 > s0:      # scenes never overlap: the next one takes over (no two cards at once)
                s1 = n0
        if si > 0 and s0 - prev_end_panel < 0.05 and s0 > prev_end_panel:
            s0 = prev_end_panel
        # snap to the frame grid (keep pieces are cut on whole frames): a scene that opens on a cut
        # must switch on the cut frame itself, not one frame later
        fg_ = float(comp.fps)
        s0, s1 = math.floor(s0 * fg_ + 1e-6) / fg_, min(math.floor(s1 * fg_ + 1e-6) / fg_, video_end)
        if s1 - s0 < 0.3:
            continue
        layout = sc.get("layout", "split")
        layout = (style.get("force_layout") or {}).get(layout, layout)   # e.g. editorial: panels → inserts over the full frame
        prev_end_panel = s1 if layout in ("top", "split") else -1
        theme = sc.get("theme", "light")
        plain = layout == "overlay" and (sc.get("card") is False or sc.get("plain"))   # words right on the video, no card
        if layout == "overlay" and style.get("overlay_card") and not plain:
            theme = "light"     # inserts sit on the cream card: always dark ink
        sst = dict(style)
        if plain:
            theme = "plain"
            sst.update(ink=style["text"], card_text=style["text"], strike=style.get("plain_strike", style["accent"]),
                       plain_shadow=True, body_size=int(style.get("body_size", 54) * 1.35))
        if theme == "dark":   # dark panel: light ink, dark cards
            sst.update(bar_colors=[style["accent"], style["text"]], pill_bg=style.get("pill_bg_dark", style["accent"]),
                       ink=style["text"], card_text=style["text"], card_bg=style.get("card_bg_dark", "#232323"),
                      placeholder=style.get("placeholder_dark", "#3A3A3A"), muted=style.get("muted_dark", "#9A9A9A"))
        if layout == "top":
            comp.top_intervals.append((s0, s1, theme))
            top, bottom = style.get("top_panel_area", [200, 740])
        elif layout == "split":
            splits.append((s0, s1))
            top, bottom = style["panel_area"]
        else:
            top, bottom = style["overlay_area"]
            face, tight = style.get("face"), False
            if face and style.get("overlay_auto"):   # inserts live in the headroom, never on the face
                top = int(style.get("overlay_top", top))
                for h in plan.get("headers", []):   # a header on screen keeps the card below it (cream on cream vanishes)
                    hs = tl.map(h["at"])
                    he = hs + float(h.get("dur", 2.5))
                    if hs < s1 and he > s0:
                        top = max(top, int(style.get("header_y", 240)) + int(style.get("header_clear", 70))
                                  + int(style.get("overlay_card_pad", 0)))
                if plain:   # no card: no card padding to clear, the words may start higher
                    top = int(style.get("overlay_top_plain", top - 60))
                gap = 40 + (int(style.get("overlay_card_pad", 0)) if style.get("overlay_card") and not plain else 0)   # the card's padding must clear the hair too
                bottom = int(min(style.get("overlay_bottom_max", 1000), face[1] - face[3] * 0.3 - gap))
                min_h = int(style.get("overlay_min_h", 0))
                tight = bool(min_h) and bottom - top < min_h
                if tight:   # little headroom: the card keeps a readable size — it rises to the safe top edge
                    top = min(top, int(style.get("overlay_top_min", 190)))   # and may lie over the crown of the hair,
                    bottom = int(max(bottom, min(top + min_h, face[1] - face[3] * 0.06 - gap)))   # never the forehead
                if bottom - top < 260:
                    bottom = top + 260
            comp.overlay_intervals.append((s0, s1))

        # ---- build blocks: each block = list of (img, dx, dy, start, anim, sfx, extra)
        blocks = []
        for k_it, it in enumerate(sc.get("items", [])):
            typ = it.get("type", "pill")
            at = tl.map(it.get("at", sc["at"]))
            if at >= s1 - 0.6:
                # the moment fell into a cut (pause/retake) or past the scene: never drop the insert silently,
                # show it early in the scene instead, staggered by its order
                at = s0 + 0.3 + 0.4 * k_it
                if at >= s1 - 0.3:
                    continue
            at = max(at, s0)
            if typ == "strike":
                blocks.append({"strike": True, "at": at, "targets": it.get("targets")})
                continue
            parts = []   # (img, dx, dy, start, anim, sfx, dynamic)
            if typ == "title":
                parts.append((g.title(sst, it["text"], it.get("size")), 0, 0, at, "pop", sfx.get("title"), None))
            elif typ == "text":
                parts.append((g.body_text(sst, it["text"], it.get("size")), 0, 0, at, "slide", None, None))
            elif typ == "pill":
                parts.append((g.pill(sst, it["text"], it.get("emoji"), it.get("variant", sst.get("pill_variant", "dark"))),
                              0, 0, at, "pop", sfx.get("pill"), None))
            elif typ == "clip":   # a short video inside the scene (drawn watercolor insert, screen recording)
                dyn_c, cdur = _clip_frames(it, plan, int(it.get("width", 600)))
                if dyn_c:
                    parts.append((None, 0, 0, at, "fade", sfx.get("card"), (dyn_c, cdur)))
            elif typ == "emoji":
                parts.append((g.emoji(it["emoji"], int(it.get("size", 150))), 0, 0, at, "pop", sfx.get("pill"), None))
            elif typ == "card":
                parts.append((g.doc_card(sst, it.get("title", ""), it.get("text", ""), it.get("emoji"), int(it.get("lines", 3))),
                              0, 0, at, "pop", sfx.get("card"), None))
            elif typ == "row":
                # pills side by side, wrapped into centred lines that fit the screen width
                ims = []
                for sub in it.get("items", []):
                    sat = max(tl.map(sub["at"]), s0) if "at" in sub else at
                    if sat >= s1 - 0.4:
                        sat = min(at + 0.3 * len(ims), s1 - 0.5)
                    im = g.pill(sst, sub["text"], sub.get("emoji"), sub.get("variant", sst.get("pill_variant", "dark")),
                                size=sub.get("size", sst.get("pill_size", 46) - 4))
                    ims.append((im, sat))
                lines, cur, cw = [], [], 0
                for im, sat in ims:
                    if cur and cw + 18 + im.width > MAX_W:
                        lines.append((cur, cw))
                        cur, cw = [], 0
                    cw += (18 if cur else 0) + im.width
                    cur.append((im, sat))
                if cur:
                    lines.append((cur, cw))
                full_w = max(w for _, w in lines)
                yy = 0
                for ln, lw in lines:
                    x = (full_w - lw) // 2
                    lh = max(im.height for im, _ in ln)
                    for im, sat in ln:
                        parts.append((im, x, yy + (lh - im.height) // 2, sat, "pop", sfx.get("pill"), None))
                        x += im.width + 18
                    yy += lh + 16
            elif typ == "flow":
                x = 0
                for k, step in enumerate(it.get("steps", [])):
                    sat = max(tl.map(step["at"]), s0) if "at" in step else at + 0.5 * k
                    if sat >= s1 - 0.4:
                        sat = min(at + 0.5 * k, s1 - 0.5)
                    if k:
                        ar = g.arrow(sst)
                        parts.append((ar, x, None, sat, "wipe", None, None))
                        x += ar.width + 16
                    im = g.body_text(sst, step["text"], step.get("size", sst.get("flow_size", 54)))
                    parts.append((im, x, None, sat, "pop", sfx.get("pill"), None))
                    x += im.width + 16
            elif typ == "bars":
                bars = it.get("bars", [])
                bw, gap, maxh = 220, 120, max(320, int(it.get("height", 400)))
                x = 0
                for k, b in enumerate(bars):
                    sat = max(tl.map(b["at"]), s0) if "at" in b else at + 0.35 * k
                    if sat >= s1 - 0.4:
                        sat = min(at + 0.35 * k, s1 - 0.5)
                    col = b.get("color") or sst["bar_colors"][k % len(sst["bar_colors"])]
                    h = max(40, int(maxh * max(0.12, float(b.get("value", 0.5)))))
                    lab = g.pill(sst, b.get("label", ""), b.get("emoji"), "light", size=44)
                    cx = x + max(bw, lab.width) // 2
                    parts.append((g.bar_rect(sst, bw, h, col), cx - bw // 2, maxh - h, sat, "grow", sfx.get("bar"), None))
                    parts.append((lab, cx - lab.width // 2, maxh + 16, sat, "pop", None, None))
                    x += max(bw, lab.width) + gap
            elif typ == "window":
                lines_w = it.get("lines", [])
                tdur = float(it.get("type_dur", max(1.0, sum(len(x) for x in lines_w) * 0.04)))

                def dyn(lt, title=it.get("title", ""), lines_w=lines_w, tdur=tdur, dark=it.get("dark", theme != "dark")):
                    return g.window_frame(sst, title, lines_w, lt, tdur, dark)
                parts.append((None, 0, 0, at, "fade", sfx.get("card"), (dyn, tdur + 0.5)))
            elif typ == "chat":
                user, reply = it.get("user", ""), it.get("reply", "")
                tdur = float(it.get("type_dur", max(1.2, len(user) * 0.045)))

                def dyn(lt, user=user, reply=reply, tdur=tdur, label=it.get("label", "ИИ")):
                    return g.chat_frame(sst, user, reply, lt, tdur, label)
                parts.append((None, 0, 0, at, "fade", sfx.get("card"), (dyn, tdur + 2.0)))
            elif typ == "counter":
                v0, v1 = float(it.get("from", 0)), float(it["to"])
                pre, suf, dec = it.get("prefix", ""), it.get("suffix", ""), int(it.get("decimals", 0))
                size = it.get("size")
                dur = float(it.get("count_dur", 1.2))

                def dyn(lt, v0=v0, v1=v1, pre=pre, suf=suf, dec=dec, size=size, dur=dur):
                    p = ease_out(min(max(lt / dur, 0), 1))
                    return g.title(sst, f"{pre}{_fmt_num(v0 + (v1 - v0) * p, dec)}{suf}", size)
                parts.append((None, 0, 0, at, "fade", sfx.get("counter"), (dyn, dur)))
            else:
                continue
            if parts and it.get("anim"):   # e.g. "none": the hook is fully on screen from its first frame, no entrance
                parts = [(p[0], p[1], p[2], p[3], it["anim"], *p[5:]) for p in parts]
            if parts:
                blocks.append({"parts": parts, "at": at})

        # ---- measure & stack
        def part_size(p):
            img, _, _, _, _, _, dynp = p
            return (dynp[0](1e9) if dynp else img).size

        laid = []
        for b in blocks:
            if b.get("strike"):
                continue
            ws = [p[1] + part_size(p)[0] for p in b["parts"]]
            hs = [(p[2] or 0) + part_size(p)[1] for p in b["parts"]]
            b["w"], b["h"] = max(ws), max(hs)
            max_w = int(style.get("overlay_max_w", MAX_W)) if layout == "overlay" else MAX_W
            b["fit"] = min(1.0, max_w / b["w"]) if b["w"] else 1.0   # shrink wide blocks to screen width
            laid.append(b)
        gap = sst.get("scene_gap", 30)
        total = sum(b["h"] * b["fit"] for b in laid) + gap * max(0, len(laid) - 1)
        if layout == "overlay" and style.get("overlay_card") and style.get("overlay_items_together", True) and sc.get("together", True) and laid:
            # editorial rule: the card never hangs half-empty — every insert on it arrives with the first one,
            # in a quick cascade (0.15 s apart) instead of waiting for its word
            starts = sorted({p[3] for b in laid for p in b["parts"]})
            base = s0 if si > 0 and starts[0] - s0 <= 0.1 else starts[0]   # opens on a cut: text lands with the card
            casc = {st: base + 0.15 * i for i, st in enumerate(starts)}
            on_cut = base == s0 and si > 0
            for b in laid:   # on a cut the first insert is fully there on the cut frame (static ones only), the rest cascade
                b["parts"] = [(p[0], p[1], p[2], casc[p[3]],
                               "none" if on_cut and p[3] == starts[0] and p[6] is None else p[4], *p[5:]) for p in b["parts"]]
        avail = bottom - top
        scale = min(1.0, avail / total) if total else 1.0
        if layout == "overlay" and not plain and not (face and style.get("overlay_auto") and tight):
            scale *= float(style.get("overlay_scale", 1.0))   # editorial: a little smaller than ample free space
        y = top + (avail - total * scale) / 2 if sst.get("scene_valign", "center") == "center" else top
        for b in laid:
            k = scale * b["fit"]
            bw, bh = b["w"] * k, b["h"] * k
            bx = (W - bw) / 2
            b["box"] = (bx, y, bw, bh)
            for img, dx, dy, st, anim, sf, dynp in b["parts"]:
                if dynp:
                    fn, dd = dynp
                    if k < 1:
                        def fn(lt, f=fn, k=k):
                            im = f(lt)
                            return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
                    w0, h0 = fn(1e9).size
                    comp.add(Element(None, int(W / 2 - w0 / 2), int(y + (bh - h0) / 2), st, s1, "fade", sfx=sf,
                                     z=10, dynamic=fn, dyn_dur=dd, hold_to_end=s1 >= video_end - 0.01,
                                     meta={"cx": W / 2}))
                    continue
                if k < 1:
                    img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
                py = y + (dy * k if dy is not None else (bh - img.height) / 2)
                comp.add(Element(img, int(bx + dx * k), int(py), st, s1, anim,
                                 anim_dur=0.3 if anim == "wipe" else (0.8 if anim == "grow" else POP),
                                 sfx=sf, z=10, hold_to_end=s1 >= video_end - 0.01))
            y += bh + gap * scale

        if layout == "overlay" and style.get("overlay_card") and laid and not plain:   # one soft card under the floating inserts
            pad = int(style.get("overlay_card_pad", 44))
            x0 = min(b["box"][0] for b in laid) - pad
            y0 = min(b["box"][1] for b in laid) - pad
            x1 = max(b["box"][0] + b["box"][2] for b in laid) + pad
            y1 = max(b["box"][1] + b["box"][3] for b in laid) + pad
            x0, x1 = max(x0, 40), min(x1, W - 40)
            cimg = g.overlay_card(style, int(x1 - x0), int(y1 - y0))
            sp = 26 * 2   # _shadowed padding
            first = min(p[3] for b in laid for p in b["parts"])
            hard = si > 0 and first - s0 <= 0.1   # opens with an insert: swap cards on the cut itself, no empty frame
            if hard:
                hard_starts.add(round(s0, 3))
            comp.add(Element(cimg, int(x0 - sp), int(y0 - sp), max(s0, first - 0.15), s1, "none" if hard else "fade",
                             anim_dur=0.25, z=5, hold_to_end=s1 >= video_end - 0.01))
        face = style.get("face")
        if style.get("step_numerals") and sc.get("step") and face:   # big step number beside the speaker
            m = re.match(r"\s*(.*?)\s*(\d+)\s*(?:/\s*(\d+))?\s*$", str(sc["step"]))
            if m:
                lab = m.group(1) or style.get("step_label", "")
                im = g.step_numeral(style, m.group(2), lab, m.group(3) or "")
                fx, fy, fw, fh = face
                right_room = style.get("ig_right_edge", 920) - (fx + fw + 40)
                left_room = fx - 40 - 30
                if max(left_room, right_room) >= im.width * float(style.get("numeral_min_scale", 0.5)):   # wide digits (2, 3) shrink rather than vanish
                    k = min(1.0, max(left_room, right_room) / im.width)
                    if k < 1:
                        im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                    nx = fx + fw + 40 - 36 if right_room >= left_room else max(0, fx - 40 - im.width + 36)
                    ny = int(fy + fh * 0.5 - im.height / 2)
                    nd = float(style.get("numeral_dur", 3.2))
                    comp.add(Element(im, int(nx), ny, s0 + 0.15, min(s1, s0 + 0.15 + nd), "slide",
                                     sfx=sfx.get("title"), z=12))

        # ---- strikes: line through earlier blocks
        for bi, b in enumerate(blocks):
            if not b.get("strike"):
                continue
            prev = [x for x in blocks[:bi] if "box" in x]
            if b.get("targets"):
                prev = [prev[i] for i in b["targets"] if i < len(prev)]
            for k, tb in enumerate(prev):
                bx, by, bw, bh = tb["box"]
                ln = g.line(sst, int(bw + 40))
                comp.add(Element(ln, int(bx - 20), int(by + bh / 2 - 4), b["at"] + 0.07 * k, s1, "wipe",
                                 anim_dur=0.28, sfx=sfx.get("strike") if k == 0 else None, z=11,
                                 hold_to_end=s1 >= video_end - 0.01))

        if layout == "top":
            ph = style["split_y"]
            bg = style.get("panel_dark", "#151515") if theme == "dark" else style["panel_bg"]
            panel = Image.new("RGBA", (W, ph), g._rgba(bg))
            g.panel_marks(sst, panel, sc.get("step"), f"[ {si + 1:02d} / {len(scenes):02d} ]" if plan.get("counter", True) else None)
            comp.add(Element(panel, 0, 0, s0, s1, "none", z=1,
                             sfx=sfx.get("scene") if sc.get("sfx", True) else None, hold_to_end=True))
        if layout == "split":
            panel = Image.new("RGBA", (W, style["height"] - style["split_y"]), g._rgba(style["panel_bg"]))
            comp.add(Element(panel, 0, style["split_y"], s0, s1, "none", z=1,
                             sfx=sfx.get("scene") if sc.get("sfx", True) else None, hold_to_end=True))
    if hard_starts:   # the outgoing card holds to the cut instead of fading into an empty frame
        for el in comp.els:
            if el.z in (5, 10, 11) and round(el.end, 3) in hard_starts:
                el.hold_to_end = True
    return splits


# ====================================================================== classic overlays
def build_overlays(comp: Compositor, plan: dict, style: dict, tl: Timeline, video_end: float, env=None,
                   splits: list[tuple[float, float]] | None = None):
    cta = plan.get("cta") or {}
    final_s = video_end - float(cta.get("final_seconds", 0) or 0) if cta.get("keyword") else video_end
    final_s = max(final_s, 0.0)
    sfx = style["sfx"] if plan.get("sfx", True) else {}

    def add(img_xy, start, end, kind, anim="pop", z=20):
        img, x, y = img_xy
        comp.add(Element(img, x, y, max(0.0, start), min(end, video_end), anim, sfx=sfx.get(kind), z=z,
                         hold_to_end=end >= video_end - 0.01))

    veil = plan.get("veil")
    if veil:   # full-frame tint (brand "Вариант А" for text-first videos)
        im = Image.new("RGBA", (style["width"], style["height"]), (*g.hex_rgb(veil.get("color", "#3A2A20")), int(255 * float(veil.get("alpha", 0.5)))))
        comp.add(Element(im, 0, 0, 0.0, video_end, "none", z=1, hold_to_end=True))
    ag = plan.get("audiogram")
    if ag and env is not None:
        fps = comp.fps
        pill = g.audiogram_base(style, ag.get("label", ""))

        def draw(lt, env=env, pill=pill, fps=fps):
            return g.audiogram_frame(style, pill, env, int(lt * fps))
        comp.add(Element(None, (style["width"] - pill.width) // 2, int(ag.get("y", 640)), 0.0, video_end, "fade",
                         z=15, dynamic=draw, dyn_dur=1e9, hold_to_end=True))

    scrim = style.get("sub_scrim")
    if scrim:   # soft cinematic gradient under the subtitles, so thin serif text reads on any footage
        y0, y1, a = int(scrim.get("from", 1120)), int(scrim.get("full", 1460)), float(scrim.get("alpha", 0.5))
        col = g.hex_rgb(scrim.get("color", "#1A0F0C"))
        im = Image.new("RGBA", (style["width"], style["height"] - y0), (0, 0, 0, 0))
        for y in range(im.height):
            t = min(1.0, y / max(1, y1 - y0))
            im.paste((*col, int(255 * a * t * t * (3 - 2 * t))), (0, y, im.width, y + 1))
        # the light split panel needs no shade: show the scrim only between split scenes
        t0 = 0.0
        for a0, b0 in sorted(splits or []) + [(video_end, video_end)]:
            if a0 - t0 > 0.01:
                comp.add(Element(im, 0, y0, t0, a0, "none", z=2, hold_to_end=a0 >= video_end - 0.01))
            t0 = max(t0, b0)

    top = style.get("top_scrim")
    if top and plan.get("headers"):   # soft shade from the top edge so the small caps header reads on light footage
        y1, a = int(top.get("to", 460)), float(top.get("alpha", 0.45))
        col = g.hex_rgb(top.get("color", "#1A0F0C"))
        im = Image.new("RGBA", (style["width"], y1), (0, 0, 0, 0))
        for y in range(y1):
            t = 1 - y / y1
            im.paste((*col, int(255 * a * t * t * (3 - 2 * t))), (0, y, im.width, y + 1))
        comp.add(Element(im, 0, 0, 0.0, video_end, "none", z=2, hold_to_end=True))

    for ch in plan.get("chapters", []):   # full-frame brand wipe between blocks
        s0 = tl.map(ch["at"])
        cd = float(ch.get("dur", 1.1))

        def cfn(lt, ch=ch, cd=cd):
            return g.chapter_frame(style, ch.get("num", ""), ch.get("title", ""), lt, cd)
        comp.hide_sub_intervals.append((s0, min(s0 + cd, video_end)))
        comp.add(Element(None, 0, 0, s0, min(s0 + cd, video_end), "none", sfx=(style["sfx"].get("chapter", style["sfx"].get("header")) if plan.get("sfx", True) else None),
                         z=40, dynamic=cfn, dyn_dur=cd, hold_to_end=True))

    heads = sorted(plan.get("headers", []), key=lambda h: h["at"])
    hdr = {"serif": g.serif_header, "caps": g.header_caps}.get(style.get("header_kind"), g.header)
    minimal = style.get("graphics") == "minimal"
    card_fn = g.card_min if minimal else g.card
    bar_fn = g.cta_bar_min if minimal else g.cta_bar
    final_fn = g.cta_final_min if minimal else g.cta_final
    for i, h in enumerate(heads):
        s = tl.map(h["at"])
        e = s + float(h["dur"]) if h.get("dur") else (tl.map(heads[i + 1]["at"]) if i + 1 < len(heads) else final_s)
        add(hdr(style, h["text"]), s, min(e, final_s), "header", "slide")
    for c in plan.get("cards", []):
        s = tl.map(c["at"])
        add(card_fn(style, c.get("title", ""), c.get("text", "")), s, min(s + float(c.get("dur", 2.5)), final_s), "card")
    for st in plan.get("stickers", []):
        s = tl.map(st["at"])
        if st.get("image"):   # an illustration (oiran, geisha...) cut out as a sticker beside the face
            from pathlib import Path as _P
            f = _P(st["image"])
            if not f.is_absolute():   # next to the video, in its *_montage folder, or in the current folder
                v = _P(plan.get("video", ".") or ".")
                cands = [v.parent / f, v.parent / (v.stem + "_montage") / f, _P.cwd() / f]
                f = next((c.resolve() for c in cands if c.exists()), cands[0].resolve())
            if not f.exists():
                raise SystemExit(f"ОШИБКА: картинка-стикер не найдена: {f} — положи файл рядом с видео "
                                 f"или в папку *_montage и пересобери (видео без стикера не собираю)")
            H, W = style["height"], style["width"]
            face = style.get("face")
            h = int(st.get("size", style.get("sticker_size", 560)))
            im = g.picture_sticker(style, str(f), h, float(st.get("rotate", -4 if st.get("side") != "left" else 4)))
            if "x" in st and "y" in st:
                x = int(st["x"] * W - im.width / 2)
                y = int(st["y"] * H - im.height / 2)
            elif face and st.get("place", style.get("sticker_place", "top")) == "right":
                fx, fy, fw, fh = face   # right of the head, level with it: may lie over the hair, never the face
                room_w = W - (fx + fw * float(style.get("sticker_face_clear", 1.08))) + 24
                top_y = int(style.get("overlay_top_min", 190))
                room_h = int(fy + fh * 0.75 - top_y)
                k = min(room_w / im.width, room_h / im.height, 1.0)
                if k < 1:
                    im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                x = int(W - im.width + 18)
                y = int(max(top_y, min(fy + fh * 0.35 - im.height / 2, fy + fh * 0.75 - im.height)))
            elif face and st.get("place", style.get("sticker_place", "top")) == "top" and \
                    face[1] - face[3] * 0.06 - 30 - int(style.get("overlay_top_min", 190)) >= 300:
                fx, fy, fw, fh = face   # in the headroom above the head, where the cards live (no card at that moment)
                top = int(style.get("overlay_top", 250))
                room_h = int(fy - fh * 0.3 - 40 - top)
                if room_h < int(style.get("sticker_min_h", 420)):   # little headroom: rise to the safe top edge and
                    top = int(style.get("overlay_top_min", 190))     # lie over the crown of the hair, never the forehead
                    room_h = int(fy - fh * 0.06 - 30 - top)
                if im.height > room_h:
                    k = room_h / im.height
                    im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                x = int(W / 2 - im.width / 2)
                y = top + (room_h - im.height) // 2
            elif face:   # the emptier side of the face; never over the face or hair
                fx, fy, fw, fh = face
                left, right = fx - fw * 0.35, W - (fx + fw * 1.35)
                side = st.get("side") or ("left" if left > right else "right")
                room = max(left if side == "left" else right, 1)
                if im.width > room * 1.05:   # shrink to the free space
                    k = max(room * 1.05 / im.width, 0.45)
                    im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                x = int((room - im.width) / 2) if side == "left" else int(W - room + (room - im.width) / 2)
                x = max(-20, min(x, W - im.width + 20))
                y = int(max(style.get("overlay_top", 250), fy + fh * 0.5 - im.height / 2))
                y = min(y, int(style.get("sub_y", 1450)) - 90 - im.height)   # stays above the subtitles
            else:
                x, y = W - im.width - 30, int(H * 0.22)
            e = min(s + float(st.get("dur", 2.5)), video_end)
            add((im, x, y), s, e, "sticker", z=25)
            print(f"  Стикер: {_P(str(f)).name} {s:.2f}–{e:.2f} с, {im.width}×{im.height} в ({x}, {y})")
            if st.get("petals", True):   # sakura petals drift down around the sticker (not onto the face)
                pw, ph = im.width + 260, im.height + 90
                px, py = max(0, x - 130), max(0, y - 60)
                if face:
                    ph = max(200, min(ph, int(face[1] - face[3] * 0.25) - py))
                pd, cnt = e - s, int(st.get("petals_count", 14))

                def pfn(lt, pw=pw, ph=ph, pd=pd, cnt=cnt, sd=len(comp.els)):
                    return g.petals_frame(pw, ph, lt, pd, cnt, sd)
                comp.add(Element(None, px, py, s, e, "none", z=26, dynamic=pfn, dyn_dur=pd))
            continue
        im = g.emoji(st["emoji"], int(st.get("size", 140)))
        x = int(st.get("x", 0.78) * style["width"] - im.width / 2)
        y = int(st.get("y", 0.30) * style["height"] - im.height / 2)
        add((im, x, y), s, min(s + float(st.get("dur", 1.6)), video_end), "sticker", z=25)
    for wd in plan.get("words", []):   # a single word straight on the video (no plate): big serif italic, cream, soft shadow
        s = tl.map(wd["at"])
        im = g.word_on_video(style, wd["text"], int(wd.get("size", 170)))
        x = int(float(wd.get("x", 0.5)) * style["width"] - im.width / 2)
        y = int(wd.get("y", 360)) - im.height // 2
        comp.add(Element(im, x, y, s, min(s + float(wd.get("dur", 1.8)), final_s), "fade", sfx=None, z=7, anim_dur=0.8))
    if cta.get("keyword"):
        if cta.get("bar_text"):
            add(bar_fn(style, cta["bar_text"]), float(cta.get("bar_from", 3.0)), final_s, "bar", "slide")
        if final_s < video_end:
            fin = final_fn(style, cta.get("title", ""), cta["keyword"], cta.get("subtitle", ""))
            face = style.get("face")
            if style.get("cta_in_headroom") and face:   # editorial: the final card sits above the head, never on the face
                im, _, _ = fin
                top = int(style.get("overlay_top", 250))
                bottom = int(face[1] - face[3] * 0.3 - 40)
                want = float(style.get("cta_scale", 0.8))
                if (bottom - top) / im.height < want:   # little headroom: rise to the safe top edge, may lie over the
                    top = int(style.get("overlay_top_min", 190))   # crown of the hair — never the forehead
                    bottom = int(face[1] - face[3] * 0.06 - 20)
                k = min(want, max(bottom - top, 1) / im.height)
                k = max(k, float(style.get("cta_min_scale", 0.72)))
                im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                fin = (im, (style["width"] - im.width) // 2, top)
                for el in comp.els:   # the headroom belongs to the final card: scene cards end where it starts
                    if el.z < 30 and el.start < final_s < el.end and el.y is not None and el.y < bottom:
                        el.end, el.hold_to_end = final_s, False
            add(fin, final_s, video_end, "cta", z=30)
