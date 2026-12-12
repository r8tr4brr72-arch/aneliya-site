"""Step 3: render the finished Reel from plan.json.

Usage:  python render.py VIDEO [--draft] [--out PATH]

--draft  fast low-quality encode for checking the edit (same layout & timing).
Output: <video name>_REELS.mp4 (or _DRAFT.mp4) next to the source video.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from common import (FONTS_DIR, SFX_DIR, Timeline, ass_color, die, fmt_ts, load_json, load_style,
                    need, probe, run, workdir_for)
from compositor import Compositor, build_overlays, build_scenes


# ---------------------------------------------------------------- plan checks
def validate(plan: dict, info: dict, fps: int) -> list[dict]:
    keep = sorted(plan.get("keep", []), key=lambda k: k["start"])
    if not keep:
        die("в plan.json пустой список keep")
    out, last_end = [], 0.0
    for k in keep:
        s = round(max(float(k["start"]), 0.0) * fps) / fps
        e = round(min(float(k["end"]), info["duration"]) * fps) / fps
        s = max(s, last_end)
        if e - s < 2 / fps:
            continue
        out.append({**k, "start": s, "end": e})
        last_end = e
    return out


# ---------------------------------------------------------------- 0a. where is the face
class FaceTrack:
    """Face rectangle at any moment of the cut video (output time), detected on demand and cached.
    Subtitles are checked phrase by phrase against it — the speaker moves, a median face is not enough."""

    def __init__(self, body: Path, fallback=None):
        self.body, self.fallback, self.cache = body, fallback, {}
        try:
            import cv2
            self.cv2 = cv2
            self.casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            self.cap = cv2.VideoCapture(str(body))
        except ImportError:
            self.cv2 = None

    def _detect(self, t: float):
        if self.cv2 is None:
            return None
        self.cap.set(self.cv2.CAP_PROP_POS_MSEC, max(t, 0) * 1000)
        ok, fr = self.cap.read()
        if not ok:
            return None
        g = self.cv2.cvtColor(self.cv2.resize(fr, (fr.shape[1] // 2, fr.shape[0] // 2)), self.cv2.COLOR_BGR2GRAY)
        faces = self.casc.detectMultiScale(g, scaleFactor=1.1, minNeighbors=6, minSize=(60, 60))
        if not len(faces):
            return None
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        return (int(x) * 2, int(y) * 2, int(w) * 2, int(h) * 2)

    def at(self, a: float, b: float):
        """Face during [a, b]: the frame in the middle, then near the ends, else the median face."""
        key = (round(a, 2), round(b, 2))
        if key not in self.cache:
            box = None
            for t in ((a + b) / 2, a + 0.15, b - 0.15):
                box = self._detect(t)
                if box:
                    break
            self.cache[key] = box or self.fallback
        return self.cache[key]


def clear_of_face(face, x: float, y: float, bw: float, bh: float, style: dict):
    """Move a caption box (centre x, y; size bw × bh) off the face. Order: as is → under the chin (≤ sub_y_max)
    → beside the face → above the head. Returns (x, y, how) — how is None when nothing had to move."""
    if not face:
        return x, y, None
    fx, fy, fw, fh = face
    m = 16                                              # safety margin: face detection jitters by a few px
    top, bot = fy - 0.15 * fh - m, fy + 1.1 * fh + m  # forehead … chin (mouth ≈ fy+0.55·fh … fy+1.1·fh)
    left, right = fx - 10 - m, fx + fw + 10 + m

    def hits(cx, cy):
        return not (cx + bw / 2 < left or cx - bw / 2 > right or cy + bh / 2 < top or cy - bh / 2 > bot)
    if not hits(x, y):
        return x, y, None
    yb = bot + 24 + bh / 2
    if yb <= style.get("sub_y_max", 1640):
        return x, yb, "под подбородок"
    sy = fy + 0.8 * fh
    rx = right + 24 + bw / 2
    if rx + bw / 2 <= style.get("ig_right_edge", 920):
        return rx, sy, "справа от лица"
    lx = left - 24 - bw / 2
    if lx - bw / 2 >= 40:
        return lx, sy, "слева от лица"
    return x, max(top - 24 - bh / 2, 260), "над головой"


def face_box(body: Path, duration: float, samples: int = 14):
    """Median face rectangle (x, y, w, h) in output-frame pixels, or None (no OpenCV / no face)."""
    try:
        import cv2
    except ImportError:
        return None
    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if casc.empty():
        return None
    boxes = []
    for i in range(samples):
        t = duration * (i + 0.5) / samples
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(body), "-frames:v", "1",
                              "-vf", "scale=540:960,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
        if len(raw) != 540 * 960:
            continue
        img = np.frombuffer(raw, dtype=np.uint8).reshape(960, 540)
        faces = casc.detectMultiScale(img, scaleFactor=1.1, minNeighbors=6, minSize=(60, 60))
        if len(faces):
            x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
            boxes.append((x * 2, y * 2, w * 2, h * 2))
    if len(boxes) < max(3, samples // 4):
        return None
    a = np.median(np.array(boxes), axis=0)
    return tuple(int(v) for v in a)


def place_subtitles(style: dict, face) -> str:
    """Keep subtitles off the face: in the headroom above it when there is room, else under the chin."""
    if not face or style.get("sub_position", "auto") != "auto":
        return "фиксированно"
    x, y, w, h = face
    top_limit = style.get("header_y", 240) + 150          # below the header
    above = y - int(h * 0.35) - 110                         # above the hair line, centre of a 2-line block
    below = y + int(h * style.get("sub_below_k", 1.25)) + int(style.get("sub_below_pad", 120))   # under the chin / on the chest
    if style.get("sub_pref") == "below" and below > style.get("sub_below_max", 1560):   # too low for the IG caption zone
        below = int(style.get("sub_below_max", 1560))
    if style.get("sub_pref") == "below" and below <= style.get("sub_below_max", 1560):   # editorial: captions on the chest, headroom for inserts
        style["sub_y"] = below
        style.pop("sub_y_alt", None)
        return f"под подбородком (y={below})"
    if above >= top_limit:
        style["sub_y"] = above
        style["sub_y_alt"] = below if below <= 1560 else 1430   # where subtitles go while a top insert is on screen
        style.pop("sub_scrim", None)        # nothing to shade at the bottom any more
        return f"над головой (y={above})"
    if below <= 1560:
        style["sub_y"] = below
        return f"под подбородком (y={below})"
    return "фиксированно"


# ---------------------------------------------------------------- 0. colour grade
def measure_luma(video: Path, duration: float, samples: int = 24) -> float:
    """Average brightness (0-255) of the source, sampled across its length."""
    vals = []
    for i in range(samples):
        t = duration * (i + 0.5) / samples
        out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                              "-vf", "scale=96:-2,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
        if out:
            vals.append(sum(out) / len(out))
    return sum(vals) / len(vals) if vals else 118.0


def pick_grade(style: dict, plan: dict) -> dict | None:
    """The style's grade; plan "grade": false turns it off, "<name>" picks one of grade_options, {...} is a custom one."""
    pg = plan.get("grade")
    if pg is False:
        return None
    if isinstance(pg, str):
        opts = style.get("grade_options", {})
        if pg not in opts:
            raise SystemExit(f"ОШИБКА: нет фильтра «{pg}»; есть: {', '.join(opts)}")
        return {**opts[pg], "name": pg}
    if isinstance(pg, dict):
        return pg
    return style.get("grade")


def grade_chain(style: dict, plan: dict, avg_luma: float | None) -> str:
    """One brand look for every video: exposure matched to a target, then the same fixed grade."""
    g = pick_grade(style, plan)
    if not g:
        return ""
    parts = []
    if avg_luma and g.get("exposure_target"):
        import math
        a = min(max(avg_luma / 255, 0.05), 0.95)
        gamma = math.log(a) / math.log(g["exposure_target"] / 255)
        gamma = min(max(gamma, 0.7), float(g.get("exposure_max_gamma", 1.45)))   # 1.0 = never brighten a dark source
        if abs(gamma - 1) > 0.03:
            parts.append(f"eq=gamma={gamma:.3f}")
    parts.append(g["look"])
    return "," + ",".join(parts)


# ---------------------------------------------------------------- 1. segments
def ffmpeg_filter_flag() -> str:
    """ffmpeg ≥7.1 replaced -filter_complex_script with -/filter_complex."""
    h = subprocess.run(["ffmpeg", "-hide_banner", "-h", "full"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace").stdout
    return "-filter_complex_script" if "filter_complex_script" in h else "-/filter_complex"


def render_segments(video: Path, keep: list[dict], style: dict, wd: Path, draft: bool, has_audio: bool,
                    grade: str = "") -> Path:
    W, H, fps = style["width"], style["height"], style["fps"]
    segdir = wd / "segments"
    segdir.mkdir(exist_ok=True)
    files = []
    mtime = int(video.stat().st_mtime)
    for i, k in enumerate(keep):
        d = k["end"] - k["start"]
        z = style["zoom_punch"] if k.get("zoom") else 1.0
        key = f"{video.name}|{mtime}|{k['start']:.3f}|{k['end']:.3f}|{z}|{k.get('bw')}|{draft}|{W}x{H}@{fps}|{grade}|{style.get('sharpen')}"
        name = f"seg_{hashlib.md5(key.encode()).hexdigest()[:12]}.mkv"
        files.append(name)
        if (segdir / name).exists():
            continue
        zw, zh = int(W * z) // 2 * 2, int(H * z) // 2 * 2
        anchor = style["zoom_anchor_y"] if z > 1 else 0.5
        vf = (f"scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={W}:{H}:(iw-{W})/2:(ih-{H})*{anchor},fps={fps},setsar=1")
        if style.get("sharpen"):   # crisper features: a gentle unsharp mask on luma only, before the grade's grain
            vf += "," + style["sharpen"]
        vf += grade
        if k.get("bw"):
            vf += ",hue=s=0"
        vf += f",tpad=stop_mode=clone:stop_duration=0.5,trim=duration={d:.4f},setpts=PTS-STARTPTS"
        af = (f"aresample=48000,apad,atrim=duration={d:.4f},asetpts=PTS-STARTPTS,"
              f"afade=t=in:d=0.012,afade=t=out:st={max(d - 0.02, 0):.4f}:d=0.02")
        cmd = ["ffmpeg", "-y", "-ss", f"{k['start']:.4f}", "-t", f"{d + 0.3:.4f}", "-i", video]
        if not has_audio:
            cmd += ["-f", "lavfi", "-t", f"{d + 0.3:.4f}", "-i", "anullsrc=r=48000:cl=stereo"]
        cmd += ["-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0", "-vf", vf, "-af", af,
                "-c:v", "libx264", "-preset", "ultrafast" if draft else "veryfast",
                "-crf", "26" if draft else "15", "-pix_fmt", "yuv420p", "-g", str(fps),
                "-c:a", "pcm_s16le", "-ac", "2", segdir / name]
        run(cmd)
        print(f"  кусок {i + 1}/{len(keep)}  {fmt_ts(k['start'])}–{fmt_ts(k['end'])}")
    lst = wd / "concat.txt"
    lst.write_text("".join(f"file 'segments/{n}'\n" for n in files), encoding="utf-8")
    body = wd / "body.mkv"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst.name, "-c", "copy", body.name], cwd=wd)
    used = set(files)
    for old in segdir.glob("seg_*.mkv"):   # drop stale cache from earlier plans
        if old.name not in used:
            old.unlink()
    return body


# ---------------------------------------------------------------- 2. subtitles
def _norm(w: str) -> str:
    return re.sub(r"[^\w-]", "", w.lower())


def _ass_time(t: float) -> str:
    cs = int(round(max(t, 0) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc(t: str) -> str:
    return t.replace("\\", "/").replace("{", "(").replace("}", ")")


def build_ass(words: list[dict], tl: Timeline, plan: dict, style: dict, path: Path, sub_end: float,
              splits: list[tuple[float, float]], overlays: list[tuple[float, float]] | None = None,
              hidden: list[tuple[float, float]] | None = None, tops: list[tuple[float, float]] | None = None,
              faces: "FaceTrack | None" = None, moves: list | None = None) -> int:
    moves = moves if moves is not None else []
    replace = {_norm(a): b for a, b in (plan.get("replace") or {}).items()}
    highlights = [_norm(h) for h in plan.get("highlight", []) if _norm(h)]
    ws = []
    for w in words:
        mid = (w["s"] + w["e"]) / 2
        if not tl.contains(mid):
            continue
        text = replace.get(_norm(w["w"]), w["w"])
        if not text:
            continue
        s, e = tl.map(w["s"]), tl.map(w["e"])
        if s >= sub_end:
            continue
        if ws and text.startswith("-") and len(text) > 1:   # Whisper splits particles: «всё» + «-таки» → «всё-таки»
            ws[-1]["w"] += text
            ws[-1]["e"] = max(e, ws[-1]["e"])
            continue
        ws.append({"w": text, "s": s, "e": max(e, s + 0.08), "key": any(_norm(text).startswith(h) for h in highlights)})

    chunks, cur = [], []
    for w in ws:
        chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
        if cur and (len(cur) >= style["sub_max_words"] or chars > style["sub_max_chars"]
                    or w["s"] - cur[-1]["e"] > 0.35 or cur[-1]["w"].endswith((".", "?", "!", ","))):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)

    def in_split(t):
        return any(a <= t < b for a, b in splits)

    acc = ass_color(style.get("sub_key_color", style["accent"]))
    caps = style.get("sub_caps")
    karaoke = style.get("sub_active_highlight", True)
    x = style["width"] // 2
    events = []
    pill = None
    if style.get("sub_pill"):   # measure captions with the same font libass uses, scaled to ASS font size
        from PIL import ImageFont
        sp = style["sub_pill"]
        ff = FONTS_DIR / style.get("sub_font_file", style["font_body"])
        probe_f = ImageFont.truetype(str(ff), 100)
        a_, d_ = probe_f.getmetrics()
        em = style["sub_size"] * 100 / (a_ + d_)
        pill_font = ImageFont.truetype(str(ff), max(8, int(round(em))))
        pill_lh = style["sub_size"]
        pill = {"pad_x": int(sp.get("pad_x", 34)), "pad_y": int(sp.get("pad_y", 14)), "radius": int(sp.get("radius", 18)),
                "bg": ass_color(sp.get("bg", "#2A1D16")), "a": f"&H{255 - int(255 * float(sp.get('alpha', 0.9))):02X}&",
                "line": ass_color(sp.get("line", style["accent"])), "line_w": sp.get("line_w", 1.5)}
    for ci, ch in enumerate(chunks):
        start = ch[0]["s"]
        nxt = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else None
        end = ch[-1]["e"]
        if nxt is not None and nxt - end < 0.4:
            end = nxt
        end = min(max(end, start + 0.35), sub_end)
        if nxt is not None:
            end = min(end, nxt)
        if any(start < b and end > a for a, b in (hidden or [])):
            continue                       # a chapter wipe covers the frame
        split = in_split(start + 0.01)
        sty, y = ("SubSplit", style["sub_y_split"]) if split else ("Sub", style["sub_y"])
        top_hit = next((tt for tt in (tops or []) if start < tt[1] and end > tt[0]), None)
        side = style.get("side_sub") if top_hit else None
        if side:      # small subtitles in the empty space beside the speaker
            sty, y = "SubSide", side["y"]
            base = ass_color(style["text"])
        elif top_hit:   # key phrase on the graphics panel, above the counter — nothing on the speaker
            sty, y = "SubSplit", style.get("sub_y_top", style["split_y"] - 150)
            base = ass_color(style["text"] if top_hit[2] == "dark" else style["ink"])
        elif not split and style.get("sub_y_alt") and any(start < b and end > a for a, b in (overlays or [])):
            y = style["sub_y_alt"]
        if not top_hit:
            base = ass_color(style["sub_split_color"] if split else style["text"])
        cx = x
        if faces is not None and sty == "Sub":   # caption over the speaker: check THIS phrase against THIS face
            plain0 = " ".join(o["w"].upper() if caps else o["w"] for o in ch)
            if pill:
                bw0, bh0 = pill_font.getlength(plain0) + 2 * pill["pad_x"], pill_lh + 2 * pill["pad_y"]
            else:
                bw0, bh0 = len(plain0) * style["sub_size"] * 0.5, style["sub_size"] * 1.3
            fbox = faces.at(start, end)
            cx, y, how = clear_of_face(fbox, x, y, bw0, bh0, style)
            moves.append({"t": round(start, 2), "end": round(end, 2), "text": plain0, "face": fbox,
                          "moved": how, "x": round(cx), "y": round(y), "w": round(bw0), "h": round(bh0)})
        pieces = range(len(ch)) if karaoke else [None]
        for wi in pieces:
            ws_ = start if not wi else ch[wi]["s"]
            we = end if (wi is None or wi == len(ch) - 1) else ch[wi + 1]["s"]
            if we - ws_ < 0.01:
                continue
            parts = []
            for j, o in enumerate(ch):
                t = _esc(o["w"].upper() if (caps or (o["key"] and karaoke)) else o["w"])
                col = acc if (j == wi or o["key"]) else base
                parts.append(f"{{\\c{col}}}{t}")
            if not wi:
                anim = ("\\fscx86\\fscy86\\t(0,90,\\fscx100\\fscy100)" if karaoke
                        else "\\fad(120,0)\\fscx96\\fscy96\\t(0,160,\\fscx100\\fscy100)")
            else:
                anim = ""
            if side:   # left-aligned block, wrapped by measured pixel width so it never runs into the IG buttons
                import graphics as g
                fs = int(style.get("sub_side_size", 40))
                widest = max(g.font(style, "regular", fs).getlength(w_["w"]) for w_ in ch)
                if widest > side["w"]:      # one long word does not fit: shrink this line, never cross the edge
                    fs = max(26, int(fs * side["w"] / widest))
                fnt = g.font(style, "regular", fs)
                rows, cur, cw = [], [], ""
                for wd_, pt in zip(ch, parts):
                    test = f"{cw} {wd_['w']}".strip()
                    if cur and fnt.getlength(test) > side["w"]:
                        rows.append(" ".join(cur))
                        cur, test = [], wd_["w"]
                    cur.append(pt)
                    cw = test
                rows.append(" ".join(cur))
                fstag = f"\\fs{fs}" if fs != int(style.get("sub_side_size", 40)) else ""
                events.append(f"Dialogue: 0,{_ass_time(ws_)},{_ass_time(we)},SubSide,,0,0,0,,"
                              f"{{\\an{side['align']}\\pos({side['x']},{y})\\fad(120,0)\\blur{style.get('sub_side_blur', 7)}{fstag}}}" + "\\N".join(rows))
                continue
            if pill and sty == "Sub":   # editorial: caption on a rounded brand plate with a thin rule
                plain = " ".join(_esc(o["w"].upper() if caps else o["w"]) for o in ch)
                tw = pill_font.getlength(plain)
                bw, bh = tw + 2 * pill["pad_x"], pill_lh + 2 * pill["pad_y"]
                r = min(pill["radius"], bh / 2)
                shape = (f"m {r:.0f} 0 l {bw - r:.0f} 0 b {bw:.0f} 0 {bw:.0f} 0 {bw:.0f} {r:.0f} l {bw:.0f} {bh - r:.0f} "
                        f"b {bw:.0f} {bh:.0f} {bw:.0f} {bh:.0f} {bw - r:.0f} {bh:.0f} l {r:.0f} {bh:.0f} "
                        f"b 0 {bh:.0f} 0 {bh:.0f} 0 {bh - r:.0f} l 0 {r:.0f} b 0 0 0 0 {r:.0f} 0")
                bx, by = cx - bw / 2, y - bh / 2
                events.append(f"Dialogue: 0,{_ass_time(ws_)},{_ass_time(we)},Sub,,0,0,0,,"
                              f"{{\\an7\\pos({bx:.0f},{by:.0f})\\p1\\1c{pill['bg']}\\1a{pill['a']}\\3c{pill['line']}"
                              f"\\bord{pill['line_w']}\\shad0\\fad(120,0)}}{shape}")
                events.append(f"Dialogue: 1,{_ass_time(ws_)},{_ass_time(we)},Sub,,0,0,0,,"
                              f"{{\\pos({cx:.0f},{y:.0f})\\bord0\\shad0\\fad(120,0)}}" + " ".join(parts))
                continue
            events.append(f"Dialogue: 0,{_ass_time(ws_)},{_ass_time(we)},{sty},,0,0,0,,"
                          f"{{\\pos({cx:.0f},{y:.0f}){anim}}}" + " ".join(parts))

    it = 1 if style.get("sub_italic") else 0
    white = ass_color(style["text"])
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {style['width']}
PlayResY: {style['height']}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{style['ass_font']},{style['sub_size']},{white},{white},{ass_color(style['outline'], int(style.get('outline_alpha', 0)))},{ass_color('#000000', int(style.get('shadow_alpha', 0x80)))},0,{it},0,0,100,100,0,0,1,{style['sub_outline']},{style['sub_shadow']},5,70,70,0,1
Style: SubSide,{style['ass_font']},{style.get('sub_side_size', 40)},{white},{white},{ass_color('#000000', 0x58)},{ass_color('#000000', 0xA0)},0,{it},0,0,100,100,0,0,1,{style.get('sub_side_outline', 5)},{style.get('sub_side_shadow', 1)},4,60,60,0,1
Style: SubSplit,{style['ass_font']},{style.get('sub_size_split', style['sub_size'])},{ass_color(style['sub_split_color'])},{white},{ass_color(style['panel_bg'])},{ass_color('#000000', 0xFF)},0,{it},0,0,100,100,0,0,1,0,0,5,70,70,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return len(chunks)


def audio_envelope(body: Path, fps: int):
    """Loudness per video frame (0..1) of the edited voice, for the animated waveform."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(body), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True).stdout
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    hop = 8000 // fps
    n = len(x) // hop
    if n == 0:
        return np.zeros(1)
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    return np.clip(rms / (np.percentile(rms, 95) + 1e-6), 0, 1)


# ---------------------------------------------------------------- 3. sound effects track
def thin_sfx(events: list[tuple[float, str]], gap: float, priority: dict | None = None,
             once: tuple = (), gap_by: dict | None = None) -> list[tuple[float, str]]:
    """One sound per moment: when several inserts appear together (card + pill + title, chapter + final card),
    only the most important plays and the next sound waits at least `gap` seconds.
    Sounds listed in `once` (the final chime) play only once per video."""
    pr = priority or {}
    order = sorted(events, key=lambda e: (-pr.get(e[1], 1), e[0]))
    kept: list[tuple[float, str]] = []
    for t, name in order:
        if name in once and any(n == name for _, n in kept):
            continue
        g = (gap_by or {})   # list pills and strike-throughs keep their own quick rhythm (one sound each)
        if all(abs(t - kt) >= min(g.get(name, gap), g.get(kn, gap)) for kt, kn in kept):
            kept.append((t, name))
    return sorted(kept)


def build_sfx_track(events: list[tuple[float, str]], dur: float, volume: float, path: Path,
                    gains: dict | None = None) -> bool:
    sr = 48000
    track = np.zeros((int(dur * sr) + sr, 2), dtype=np.float32)
    cache, used = {}, 0
    gains = gains or {}
    for t, name in events:
        f = SFX_DIR / name
        if not f.exists():
            continue
        if name not in cache and f.suffix.lower() != ".wav":   # own sound in mp3/m4a/ogg: convert once with ffmpeg
            conv = SFX_DIR / "_converted" / (f.stem + ".wav")
            if not conv.exists():
                conv.parent.mkdir(exist_ok=True)
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-ar", str(sr), "-ac", "2", str(conv)], check=True)
            f = conv
        if name not in cache:
            with wave.open(str(f), "rb") as w:
                data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, w.getnchannels())
                if data.shape[1] == 1:
                    data = np.repeat(data, 2, axis=1)
                cache[name] = data.astype(np.float32) / 32768
        clip = cache[name]
        i = int(max(t, 0) * sr)
        n = min(len(clip), len(track) - i)
        if n > 0:
            track[i:i + n] += clip[:n] * volume * float(gains.get(name, 1.0))
            used += 1
    if not used:
        return False
    pcm = (np.clip(track[: int(dur * sr)], -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return True


# ---------------------------------------------------------------- 4. final pass
def final_pass(body: Path, comp: Compositor, splits, plan: dict, style: dict, dur: float, wd: Path,
               out: Path, draft: bool):
    W, H, fps = style["width"], style["height"], style["fps"]
    inputs = ["-i", body.name, "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-framerate", str(fps),
              "-i", "pipe:0"]
    n_in = 2
    fg = []
    src = "[0:v]"
    bgv = plan.get("background")
    if bgv and bgv.get("video"):
        bp = Path(bgv["video"])
        if not bp.is_absolute():
            bp = (Path(plan["video"]).parent / bp).resolve()
        if not bp.exists():
            die(f"фоновое видео не найдено: {bp}")
        inputs += ["-stream_loop", "-1", "-i", str(bp)]
        blur = f",gblur=sigma={int(bgv['blur'])}" if bgv.get("blur") else ""
        fg.append(f"[{n_in}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                  f"fps={fps},setpts=PTS-STARTPTS{blur}[bgsrc]")
        src, n_in = "[bgsrc]", n_in + 1
    tops = comp.top_intervals
    if splits or tops:
        strip = style["split_y"]
        cy = style["split_crop_y"]
        fg.append(f"{src}split=3[va][vb][vc]")
        cur = "[va]"
        if splits:
            en = "+".join(f"gte(t,{a:.4f})*lt(t,{b:.4f})" for a, b in splits)
            fg.append(f"[vb]crop={W}:{strip}:0:{cy}[vtop]")
            fg.append(f"{cur}[vtop]overlay=0:0:enable='{en}'[vs1]")
            cur = "[vs1]"
        else:
            fg.append("[vb]nullsink")
        if tops:   # graphics on top, the speaker (whole face) in the lower half
            en = "+".join(f"gte(t,{a:.4f})*lt(t,{b:.4f})" for a, b, *_ in tops)
            look = ("," + style["strip_look"]) if style.get("strip_look") else ""
            fg.append(f"[vc]crop={W}:{H - strip}:0:{min(cy, H - (H - strip))}{look}[vlow]")
            fg.append(f"{cur}[vlow]overlay=0:{strip}:enable='{en}'[vs2]")
            cur = "[vs2]"
        else:
            fg.append("[vc]nullsink")
        fg.append(f"{cur}null[base]")
    else:
        fg.append(f"{src}null[base]")
    # privacy: blur (or cover) rectangles from plan["blur"], in output-frame pixels (1080x1920)
    cur = "[base]"
    for i, r in enumerate(plan.get("blur", [])):
        x, y, w, h = (int(r[k]) for k in ("x", "y", "w", "h"))
        w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
        en = ""
        if "from" in r or "to" in r:
            en = f":enable='between(t,{float(r.get('from', 0)):.3f},{float(r.get('to', dur)):.3f})'"
        if r.get("mode") == "cover":
            fg.append(f"{cur}drawbox=x={x}:y={y}:w={w}:h={h}:color={r.get('color', '#2A1A14')}@1:t=fill{en}[pv{i}]")
        else:
            fg.append(f"{cur}split[pa{i}][pc{i}]")
            fg.append(f"[pc{i}]crop={w}:{h}:{x}:{y},gblur=sigma={int(r.get('strength', 40))}:steps=3[pbl{i}]")
            fg.append(f"[pa{i}][pbl{i}]overlay={x}:{y}{en}[pv{i}]")
        cur = f"[pv{i}]"
    # the body's timestamps are rounded down to whole ms (frame 790 = 26.333 s, graphics frame 790 = 26.3333 s), so
    # overlay would pick the previous graphics frame: shift graphics half a frame earlier to keep them frame-exact
    fg.append(f"[1:v]setpts=PTS-0.5/(FRAME_RATE*TB)[gin]")
    fg.append(f"{cur}[gin]overlay=0:0:format=auto[gfx]")
    cur = "[gfx]"
    # b-roll cutaways (screen recording of the site, a clip from another reel): over the frame and the graphics,
    # under the subtitles; the speaker's voice keeps going, the clip's own sound is dropped
    for i, b in enumerate(plan.get("_broll_out", [])):
        bp = Path(b["file"])
        if not bp.is_absolute():
            bp = (Path(plan["video"]).parent / bp).resolve()
        if not bp.exists():
            die(f"вставка-видео не найдена: {bp}")
        s0, d = b["s0"], b["d"]
        inputs += ["-ss", f"{float(b.get('from', 0)):.3f}", "-t", f"{d + 0.5:.3f}", "-i", str(bp)]
        fade = min(0.15, d / 4)
        fade_out = min(float(b.get("fade_out", style.get("broll_fade_out", fade))), d / 2)   # soft dissolve back to the speaker
        cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
        if b.get("fit") == "contain":   # horizontal clip: whole picture over a blurred copy of itself
            fg.append(f"[{n_in}:v]fps={fps},setpts=PTS-STARTPTS,split[bra{i}][brb{i}]")
            fg.append(f"[brb{i}]{cover},gblur=sigma=40[brbg{i}]")
            fg.append(f"[bra{i}]scale={W}:{H}:force_original_aspect_ratio=decrease[brfg{i}]")
            fg.append(f"[brbg{i}][brfg{i}]overlay=(W-w)/2:(H-h)/2,format=yuva420p[brc{i}]")
        else:
            fg.append(f"[{n_in}:v]fps={fps},setpts=PTS-STARTPTS,{cover},format=yuva420p[brc{i}]")
        fg.append(f"[brc{i}]trim=duration={d:.3f},fade=t=in:st=0:d={fade:.3f}:alpha=1,"
                  f"fade=t=out:st={d - fade_out:.3f}:d={fade_out:.3f}:alpha=1,setpts=PTS+{s0:.4f}/TB[br{i}]")
        fg.append(f"{cur}[br{i}]overlay=0:0:eof_action=pass:enable='between(t,{s0:.4f},{s0 + d:.4f})'[bv{i}]")
        cur, n_in = f"[bv{i}]", n_in + 1
        if b.get("label"):
            lab = wd / f"broll_label_{i}.png"
            import graphics as g
            im = g.header_caps(style, b["label"])
            im = im[0] if isinstance(im, tuple) else im
            im.save(lab)
            inputs += ["-loop", "1", "-t", f"{dur:.3f}", "-i", lab.name]
            ly = int(style.get("header_y", 240))
            fg.append(f"{cur}[{n_in}:v]overlay=(W-w)/2:{ly}:enable='between(t,{s0:.4f},{s0 + d:.4f})'[bl{i}]")
            cur, n_in = f"[bl{i}]", n_in + 1
    fg.append(f"{cur}ass=subs.ass:fontsdir=fonts,format=yuv420p[vout]")

    fg.append("[0:a]asplit=2[voice][sc]")
    mix = ["[voice]"]
    events = list(comp.sfx_events())
    draw_snd = style.get("sfx_draw")   # soft sound on each element of a drawn insert as it appears
    for b in plan.get("_broll_out", []):
        snd = b.get("sfx", draw_snd)
        marks = b.get("sfx_marks")
        if marks is None:   # render_motion.js leaves <insert>.marks.json next to a drawn scene
            bp = Path(b["file"])
            if not bp.is_absolute():
                bp = (Path(plan["video"]).parent / bp).resolve()
            mj = bp.with_suffix(".marks.json")
            marks = json.loads(mj.read_text(encoding="utf-8")) if mj.exists() else []
        if snd:
            frm = float(b.get("from", 0))
            events += [(b["s0"] + float(m) - frm, snd) for m in marks if 0 <= float(m) - frm < b["d"] - 0.2]
    if __import__("os").environ.get("SFX_DEBUG"):
        print("  (все звуки до прореживания: " + ", ".join(f"{t:.2f} {Path(n).stem}" for t, n in sorted(events)) + ")")
    gap = float(plan.get("sfx_min_gap", style.get("sfx_min_gap", 0)))
    if gap:
        events = thin_sfx(events, gap, style.get("sfx_priority"), tuple(style.get("sfx_once", ())),
                          style.get("sfx_gap_by_sound"))
    rot = {**style.get("sfx_rotate", {}), **plan.get("sfx_rotate", {})}
    if rot:   # Anelia's favourites take turns: the 1st list item gets one sound, the 2nd the next, and so on
        seen = {}
        out = []
        for t, name in sorted(events):
            opts = rot.get(name)
            if opts:
                k = seen.get(name, 0)
                seen[name] = k + 1
                name = opts[k % len(opts)]
            out.append((t, name))
        events = out
    if plan.get("sfx", True) and events:   # the timeline of sounds, for the report to Anelia
        print("Звуки: " + ", ".join(f"{t:.1f} {Path(n).stem}" for t, n in sorted(events)))
    if plan.get("sfx", True) and build_sfx_track(events, dur, style["sfx_volume"], wd / "sfx.wav",
                                                 style.get("sfx_gain")):
        inputs += ["-i", "sfx.wav"]
        fg.append(f"[{n_in}:a]aresample=48000[sfx]")
        mix.append("[sfx]")
        n_in += 1
    music = plan.get("music")
    if music == "generate":     # original soft score written by code, no rights issues
        gen = wd / "music_gen.wav"
        mscript = Path(__file__).resolve().parents[2] / "video-director" / "scripts" / "music.py"
        subprocess.run([sys.executable, str(mscript), f"{dur + 1:.2f}", str(gen), str(plan.get("music_seed", 1)),
                        style.get("music_scale", "pentatonic")], check=True)
        music = str(gen)
    if music:
        mp = Path(music)
        if not mp.is_absolute():
            mp = (Path(plan["video"]).parent / mp).resolve()
        if not mp.exists():
            die(f"музыка не найдена: {mp}")
        inputs += ["-stream_loop", "-1", "-i", str(mp)]
        fg.append(f"[{n_in}:a]aresample=48000,volume={style['music_volume']},atrim=duration={dur:.3f}[mus]")
        fg.append("[mus][sc]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=350[duck]")
        mix.append("[duck]")
        n_in += 1
    else:
        fg.append("[sc]anullsink")
    fg.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
              f"loudnorm=I={style['loudness_lufs']}:TP=-1.5:LRA=11,aresample=48000,"
              f"afade=t=out:st={max(dur - 0.3, 0):.3f}:d=0.3[aout]")

    script = wd / "filter.txt"
    script.write_text(";\n".join(fg), encoding="utf-8")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, ffmpeg_filter_flag(), script.name,
           "-map", "[vout]", "-map", "[aout]",
           "-c:v", "libx264", "-preset", "ultrafast" if draft else "medium", "-crf", "28" if draft else str(style.get("final_crf", 19)),
           "-profile:v", "high", "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", "-t", f"{dur:.3f}", str(out)]
    log = wd / "ffmpeg_final.log"
    with open(log, "w", encoding="utf-8", errors="replace") as lf:
        proc = subprocess.Popen(cmd, cwd=wd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=lf)
        total = int(round(dur * fps))
        try:
            for i, fr in enumerate(comp.frames(dur)):
                proc.stdin.write(fr)
                if i % (fps * 5) == 0:
                    print(f"  графика: {i / fps:5.1f} / {dur:.1f} c", flush=True)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        rc = proc.wait()
    if rc != 0:
        tail = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-25:])
        die(f"финальная сборка ffmpeg упала (кадров {total}):\n{tail}")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--draft", action="store_true", help="быстрый черновой рендер")
    ap.add_argument("--out")
    args = ap.parse_args()

    video = Path(args.video).resolve()
    need("ffmpeg")
    wd = workdir_for(video)
    for f in ("plan.json", "words.json"):
        if not (wd / f).exists():
            die(f"нет {f} в {wd}")
    plan = load_json(wd / "plan.json")
    if not plan.get("video"):
        plan["video"] = str(video)
    style = load_style(plan.get("style"))
    if plan.get("sfx_map"):        # swap appearance sounds for this video (e.g. softer, natural ones)
        style["sfx"] = {**style["sfx"], **plan["sfx_map"]}
    for k in ("sfx_volume", "sfx_min_gap", "sfx_draw", "overlay_max_w", "overlay_scale", "cta_bg", "cta_key_color"):
        if plan.get(k) is not None:
            style[k] = plan[k]
    if plan.get("split_crop_y") is not None:   # where the top half of the frame starts in split scenes (move it to the face)
        style["split_crop_y"] = int(plan["split_crop_y"])
    info = probe(video)
    keep = validate(plan, info, style["fps"])
    tl = Timeline(keep)
    print(f"Монтаж: {len(keep)} кусков → {tl.duration:.1f} c")

    fonts = wd / "fonts"
    fonts.mkdir(exist_ok=True)
    for f in list(FONTS_DIR.glob("*.otf")) + list(FONTS_DIR.glob("*.ttf")):
        if "Emoji" not in f.name and not (fonts / f.name).exists():
            shutil.copy2(f, fonts / f.name)

    grade = ""
    if pick_grade(style, plan):
        grade = grade_chain(style, plan, measure_luma(video, info["duration"]))
        print(f"Цвет: фильтр «{pick_grade(style, plan).get('name', style['name'])}»")
    body = render_segments(video, keep, style, wd, args.draft, info["has_audio"], grade)
    face = face_box(body, tl.duration)
    style["face"] = face
    if face and style.get("sub_side"):   # studio: subtitles in the empty space beside the speaker, lower half
        fx, fy, fw, fh = face
        cy0 = style.get("split_crop_y") if plan.get("split_crop_y") is None else int(plan["split_crop_y"])
        if plan.get("split_crop_y") is None:
            cy0 = int(min(max(fy + fh / 2 - style["split_y"] * 0.46, 0), style["height"] - style["split_y"]))
        face_y = fy - cy0 + style["split_y"] + fh * 0.55
        left, right = fx - 90, style["width"] - (fx + fw) - 90
        pref = plan.get("sub_side_pref", style.get("sub_side_pref", "auto"))   # "right" | "left" | "auto"
        if pref == "right" and right >= 170:
            on_left = False
        elif pref == "left" and left >= 170:
            on_left = True
        else:
            on_left = left >= right * 0.8
        if max(left, right) >= 170:
            x0 = 60 if on_left else fx + fw + 30
            free = left if on_left else min(right, style.get("ig_right_edge", 920) - x0)   # stay clear of Instagram's like/comment buttons
            style["side_sub"] = {"x": x0, "y": int(face_y), "w": int(max(free, 120)), "align": 4}
            print(f"Субтитры на панели-сценах: сбоку {'слева' if on_left else 'справа'} от лица")
    if plan.get("split_crop_y") is None and face:   # split scenes: the top strip always holds the whole face
        fx, fy, fw, fh = face
        strip = style["split_y"]
        style["split_crop_y"] = int(min(max(fy + fh / 2 - strip * 0.46, 0), style["height"] - strip))
    if plan.get("sub_y"):
        style["sub_y"] = int(plan["sub_y"])
        print(f"Субтитры: y={style['sub_y']} (из плана)")
    else:
        print("Субтитры:", place_subtitles(style, face))
    cta = plan.get("cta") or {}
    sub_end = tl.duration - (float(cta.get("final_seconds", 0) or 0) if cta.get("keyword") and cta.get("hide_subs_on_final", style.get("hide_subs_on_final")) else 0)
    plan["_broll_out"] = []
    for b in plan.get("broll", []):   # map b-roll moments to output time
        s0 = tl.map(b["at"])
        d = float(b["dur"]) if b.get("dur") else max(0.5, tl.map(b["until"]) - s0)
        d = min(d, tl.duration - s0)
        if d > 0.3:
            plan["_broll_out"].append({**b, "s0": s0, "d": d})
    comp = Compositor(style["width"], style["height"], style["fps"],
                      depth=plan.get("motion", style.get("motion")) == "depth")
    splits = build_scenes(comp, plan, style, tl, tl.duration)
    env = audio_envelope(body, style["fps"]) if plan.get("audiogram") else None
    build_overlays(comp, plan, style, tl, tl.duration, env, splits)
    moves: list = []
    faces = FaceTrack(body, face) if face and style.get("sub_face_check", True) else None
    n = build_ass(load_json(wd / "words.json")["words"], tl, plan, style, wd / "subs.ass", sub_end, splits,
                  comp.overlay_intervals, comp.hide_sub_intervals, comp.top_intervals, faces, moves)
    if moves:   # per-phrase report: what had to move off the face (checked again by subcheck.py)
        (wd / "subs_faces.json").write_text(json.dumps(moves, ensure_ascii=False, indent=1), encoding="utf-8")
        moved = [m for m in moves if m["moved"]]
        print(f"Субтитры вне лица: проверено {len(moves)} фраз, сдвинуто {len(moved)}"
              + "".join(f"\n   {m['t']:6.2f} c «{m['text']}» → {m['moved']}" for m in moved))
    print(f"Субтитры: {n} фраз, графика: {len(comp.els)} элементов, сцен-панелей: {len(splits)}. Финальная сборка…")

    out = Path(args.out) if args.out else video.parent / f"{video.stem}_{'DRAFT' if args.draft else 'REELS'}.mp4"
    final_pass(body, comp, splits, plan, style, tl.duration, wd, out.resolve(), args.draft)
    print(f"\nГОТОВО: {out}  ({tl.duration:.1f} c)")


if __name__ == "__main__":
    main()
