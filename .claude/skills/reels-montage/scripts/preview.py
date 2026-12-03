"""Storyboard for approval BEFORE the final render.

Usage:  python preview.py VIDEO

Makes a fast draft render and a sheet of key frames (start of every scene, chapter, card,
header, the final CTA, plus a frame every ~6 s), each labelled with its timecode and what is
on screen. Writes <video>_STORYBOARD.png next to the video. Show it to Anelia and render the
final video (render.py without --draft) only after she approves.
"""
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from common import FONTS_DIR, Timeline, fmt_ts, load_json, load_style, probe, workdir_for
import render

TW, TH = 360, 640


def key_moments(plan: dict, tl: Timeline) -> list[tuple[float, str]]:
    marks = []
    for h in plan.get("headers", []):
        marks.append((tl.map(h["at"]) + 0.6, f"заголовок: {h['text']}"))
    for i, sc in enumerate(sorted(plan.get("scenes", []), key=lambda s: s["at"])):
        items = sc.get("items", [])
        what = ", ".join(filter(None, (it.get("text") or it.get("title") or it.get("user") or it.get("type") for it in items)))
        tag = f"{sc.get('step') or 'сцена ' + str(i + 1)} · {sc.get('layout', 'split')}"
        def ready(it):   # when the element is fully on screen (typing items need their text typed out)
            t = tl.map(it.get("at", sc["at"]))
            if it.get("type") == "chat":
                t += float(it.get("type_dur", max(1.2, len(it.get("user", "")) * 0.045))) + 1.6
            elif it.get("type") == "window":
                t += float(it.get("type_dur", max(1.0, sum(len(x) for x in it.get("lines", [])) * 0.04))) + 0.4
            elif it.get("type") in ("bars", "counter"):
                t += 1.4
            return t
        s0 = tl.map(sc["at"])
        nxt = sorted(plan.get("scenes", []), key=lambda s: s["at"])
        s1 = tl.map(nxt[i + 1]["at"]) if i + 1 < len(nxt) else tl.duration
        if sc.get("until") is not None:
            s1 = tl.map(sc["until"])
        last = max([ready(it) for it in items] or [s0 + 1.2])
        marks.append((min(max(last + 0.6, s0 + 1.0), s1 - 0.15), f"{tag}: {what}"[:90]))
    for ch in plan.get("chapters", []):
        marks.append((tl.map(ch["at"]) + 0.5, f"заставка: {ch.get('num', '')} {ch.get('title', '')}"))
    for b in plan.get("broll", []):
        marks.append((tl.map(b["at"]) + 0.5, f"вставка-видео: {Path(b['file']).name}"))
    for c in plan.get("cards", []):
        marks.append((tl.map(c["at"]) + 0.8, f"карточка: {c.get('title', '')}"))
    cta = plan.get("cta") or {}
    if cta.get("keyword"):
        marks.append((tl.duration - 1.0, f"финал: {cta.get('title', '')} {cta['keyword']}"))
    t = 1.0
    while t < tl.duration:
        if all(abs(t - m) > 2.5 for m, _ in marks):
            marks.append((t, "общий план"))
        t += 6.0
    marks = sorted((min(max(m, 0.2), tl.duration - 0.2), lab) for m, lab in marks)
    return marks


def main():
    video = Path(sys.argv[1]).resolve()
    wd = workdir_for(video)
    plan = load_json(wd / "plan.json")
    style = load_style(plan.get("style"))
    tl = Timeline(render.validate(plan, probe(video), style["fps"]))
    draft = video.parent / f"{video.stem}_PREVIEW.mp4"
    print("Черновой рендер для раскадровки…")
    subprocess.run([sys.executable, str(Path(__file__).with_name("render.py")), str(video), "--draft", "--out", str(draft)], check=True)

    marks = key_moments(plan, tl)
    f = ImageFont.truetype(str(FONTS_DIR / "Montserrat_500Medium.ttf"), 15)
    cols = 4
    rows = (len(marks) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (TW + 8), rows * (TH + 76)), (24, 24, 24))
    for i, (t, label) in enumerate(marks):
        frame = wd / f"_sb_{i}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(draft), "-frames:v", "1",
                        "-vf", f"scale={TW}:{TH}", str(frame)], check=True)
        x, y = (i % cols) * (TW + 8) + 4, (i // cols) * (TH + 76) + 4
        sheet.paste(Image.open(frame).convert("RGB"), (x, y))
        d = ImageDraw.Draw(sheet)
        d.text((x + 4, y + TH + 6), f"{i + 1}. {fmt_ts(t)}", font=f, fill=(240, 200, 120))
        words, line, yy = label.split(), "", y + TH + 26
        for w in words:
            if f.getlength(line + " " + w) > TW - 8 and line:
                d.text((x + 4, yy), line, font=f, fill=(230, 225, 215))
                yy += 18
                line = w
            else:
                line = (line + " " + w).strip()
        d.text((x + 4, yy), line, font=f, fill=(230, 225, 215))
        frame.unlink(missing_ok=True)
    out = video.parent / f"{video.stem}_STORYBOARD.png"
    sheet.save(out)
    print(f"\nРАСКАДРОВКА: {out}  ({len(marks)} кадров). Финальный монтаж — только после одобрения.")


if __name__ == "__main__":
    main()
