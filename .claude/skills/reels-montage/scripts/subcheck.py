"""Check every subtitle phrase against the speaker's face in that very moment.

Usage:  python subcheck.py VIDEO [SUBS.ass]
        (VIDEO = the source, as for render.py; SUBS defaults to <video>_montage/subs.ass)

For each caption over the speaker (style "Sub": the editorial plate, or plain centred captions) it takes the
frame in the middle of the phrase from the cut video (body.mkv, no graphics), finds the face and tests whether
the caption box crosses the face zone: forehead … chin (fy − 0.15·fh … fy + 1.1·fh; the mouth is
fy + 0.55·fh … fy + 1.1·fh). Prints every crossing with its time; exit code 1 if there is any.
Side captions (studio) and captions on panels are not over the face and are skipped.
"""
import re
import sys
from pathlib import Path

import cv2

from common import workdir_for

TIME = re.compile(r"(\d+):(\d\d):(\d\d)\.(\d\d)")


def secs(s: str) -> float:
    h, m, sec, cs = map(int, TIME.match(s).groups())
    return h * 3600 + m * 60 + sec + cs / 100


def captions(ass: Path):
    """[(start, end, (x0, y0, x1, y1), text)] for captions over the speaker."""
    style_size, out, plates = 50, [], {}
    for line in ass.read_text(encoding="utf-8").splitlines():
        if line.startswith("Style: Sub,"):
            style_size = int(line.split(",")[2])
        if not line.startswith("Dialogue:"):
            continue
        f = line.split(",", 9)
        layer, a, b, sty, text = int(f[0].split(":")[1]), secs(f[1]), secs(f[2]), f[3], f[9]
        if sty != "Sub":
            continue
        pos = re.search(r"\\pos\(([-\d.]+),([-\d.]+)\)", text)
        if not pos:
            continue
        px, py = float(pos.group(1)), float(pos.group(2))
        if "\\p1" in text:                                   # editorial plate: drawing, top-left at \pos
            nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text.split("}", 1)[1])]
            bw, bh = max(nums[0::2]), max(nums[1::2])
            plates[(a, b)] = (px, py, px + bw, py + bh)
            continue
        plain = re.sub(r"\{[^}]*\}", "", text).replace("\\N", " ")
        box = plates.get((a, b))
        if box is None:                                      # plain caption, centred at \pos
            w, h = len(plain) * style_size * 0.5, style_size * 1.3
            box = (px - w / 2, py - h / 2, px + w / 2, py + h / 2)
        out.append((a, b, box, plain))
    seen, uniq = set(), []
    for c in out:                                            # karaoke pieces repeat a phrase: keep one per box
        key = (round(c[2][1]), c[3])
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    return uniq


def main():
    video = Path(sys.argv[1]).resolve()
    wd = workdir_for(video)
    ass = Path(sys.argv[2]) if len(sys.argv) > 2 else wd / "subs.ass"
    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(wd / "body.mkv"))
    bad, checked, noface = [], 0, 0
    for a, b, (x0, y0, x1, y1), text in captions(ass):
        face = None
        for t in ((a + b) / 2, a + 0.15, b - 0.15):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, fr = cap.read()
            if not ok:
                continue
            g = cv2.cvtColor(cv2.resize(fr, (fr.shape[1] // 2, fr.shape[0] // 2)), cv2.COLOR_BGR2GRAY)
            fs = casc.detectMultiScale(g, scaleFactor=1.1, minNeighbors=6, minSize=(60, 60))
            if len(fs):
                fx, fy, fw, fh = (int(v) * 2 for v in max(fs, key=lambda f: f[2] * f[3]))
                face = (fx, fy, fw, fh)
                break
        if not face:
            noface += 1
            continue
        checked += 1
        fx, fy, fw, fh = face
        top, bot = fy - 0.15 * fh, fy + 1.1 * fh
        mouth = fy + 0.55 * fh
        if x1 < fx - 10 or x0 > fx + fw + 10 or y1 < top or y0 > bot:
            continue
        zone = "рот/подбородок" if y1 >= mouth else "лицо"
        bad.append((a, text, zone, int(y0), int(y1), int(mouth), int(bot)))
    print(f"Проверено фраз: {checked} (без лица в кадре: {noface}). Плашка на лице: {len(bad)}")
    for a, text, zone, y0, y1, m, bt in bad:
        print(f"  {a:6.2f} c  «{text}» — {zone} (плашка y {y0}–{y1}, рот с {m}, подбородок до {bt})")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
