"""Check jump cuts: frames every 0.05 s, ±0.5 s around each cut — contact sheet + face box per frame.

Usage:  python cutcheck.py VIDEO_REELS.mp4 OUT_DIR CUT_TIME [CUT_TIME ...]   (times in the finished video)

Prints per frame: face box in the speaker strip (studio: lower half), frame difference and panel
brightness. A face that changes size or jumps > ~40 px at a cut that only removed a pause → merge
those keep pieces. A frame difference spike of ~60 with a tiny face = raw-frame flash (a bug).
"""
import sys, subprocess
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageDraw

video, out_dir = sys.argv[1], Path(sys.argv[2])
cuts = [float(x) for x in sys.argv[3:]]
out_dir.mkdir(exist_ok=True)
det = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
cap = cv2.VideoCapture(video)
fps = cap.get(cv2.CAP_PROP_FPS)

for c in cuts:
    times = [round(c + k * 0.05, 3) for k in range(-10, 11)]
    tiles, rows = [], []
    prev_gray = None
    for t in times:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(t * fps)))
        ok, fr = cap.read()
        if not ok:
            continue
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)          # whole frame: works for studio (strip) and editorial (full frame)
        faces = det.detectMultiScale(cv2.resize(g, None, fx=0.5, fy=0.5), 1.1, 6, minSize=(75, 75)) * 2
        box = max(faces, key=lambda f: f[2] * f[3]) if len(faces) else None
        diff = float(np.mean(cv2.absdiff(g, prev_gray))) if prev_gray is not None else 0.0
        prev_gray = g
        top_mean = float(np.mean(fr[:960]))                 # panel brightness: a raw-frame flash changes it
        rows.append((t, box, diff, top_mean))
        im = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)).resize((180, 320))
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, 70, 14), fill=(0, 0, 0))
        d.text((2, 1), f"{t:.2f}", fill=(255, 220, 120))
        if box is not None:
            x, y, w, h = box
            d.rectangle((x / 6, y / 6, (x + w) / 6, (y + h) / 6), outline=(0, 255, 0))
        tiles.append(im)
    sheet = Image.new("RGB", (7 * 182, 3 * 322), (20, 20, 20))
    for i, im in enumerate(tiles):
        sheet.paste(im, ((i % 7) * 182, (i // 7) * 322))
    sheet.save(out_dir / f"cut_{c:.2f}.png")
    print(f"\n== склейка {c:.2f} c ==")
    for t, box, diff, tm in rows:
        b = f"x={box[0]:4d} y={box[1]:4d} w={box[2]:4d}" if box is not None else "лицо не найдено"
        mark = "  <-- склейка" if abs(t - c) < 0.026 else ""
        print(f"{t:6.2f}  {b}  Δкадра={diff:5.1f}  панель={tm:5.1f}{mark}")
