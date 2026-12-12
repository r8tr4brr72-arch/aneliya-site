"""Synthesize the built-in sound effects (pop, whoosh, click) into assets/sfx.

The WAVs are already shipped with the skill; run this only to regenerate them.
"""
import wave

import numpy as np

from common import SFX_DIR

SR = 48000


def write(name: str, x: np.ndarray) -> None:
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.9
    pcm = (x * 32767).astype("<i2")
    stereo = np.repeat(pcm[:, None], 2, axis=1)
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    with wave.open(str(SFX_DIR / name), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo.tobytes())


def pop() -> np.ndarray:
    t = np.arange(int(SR * 0.12)) / SR
    freq = 320 + 900 * np.exp(-t * 45)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    env = np.exp(-t * 38) * np.minimum(1, t * 800)
    return np.sin(phase) * env


def whoosh() -> np.ndarray:
    n = int(SR * 0.45)
    t = np.arange(n) / SR
    rng = np.random.default_rng(7)
    noise = rng.standard_normal(n)
    out = np.zeros(n)
    # time-varying one-pole lowpass: cutoff sweeps up then down
    cutoff = 300 + 4200 * np.sin(np.pi * t / t[-1]) ** 2
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = 0.0
    for i in range(n):
        y = a[i] * y + (1 - a[i]) * noise[i]
        out[i] = y
    env = np.sin(np.pi * t / t[-1]) ** 1.5
    return out * env


def click() -> np.ndarray:
    t = np.arange(int(SR * 0.03)) / SR
    rng = np.random.default_rng(3)
    return (rng.standard_normal(t.size) * 0.5 + np.sin(2 * np.pi * 2400 * t)) * np.exp(-t * 260)


def soft_pop() -> np.ndarray:
    t = np.arange(int(SR * 0.09)) / SR
    freq = 520 + 380 * np.exp(-t * 60)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    return np.sin(phase) * np.exp(-t * 55) * np.minimum(1, t * 1500) * 0.6


def swish() -> np.ndarray:
    n = int(SR * 0.22)
    t = np.arange(n) / SR
    noise = np.random.default_rng(11).standard_normal(n)
    out = np.zeros(n)
    cutoff = 1500 + 6000 * (t / t[-1])
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = 0.0
    for i in range(n):
        y = a[i] * y + (1 - a[i]) * noise[i]
        out[i] = y
    return out * np.sin(np.pi * t / t[-1]) ** 2


def ding() -> np.ndarray:
    t = np.arange(int(SR * 0.9)) / SR
    tone = sum(a * np.sin(2 * np.pi * f * t) for f, a in ((1318, 1.0), (2637, 0.35), (3951, 0.12)))
    return tone * np.exp(-t * 5) * np.minimum(1, t * 3000)


def tick() -> np.ndarray:
    t = np.arange(int(SR * 0.018)) / SR
    return np.sin(2 * np.pi * 3200 * t) * np.exp(-t * 400)


def counter() -> np.ndarray:
    """~1.2 s of accelerating-then-slowing ticks, for count-up numbers."""
    out = np.zeros(int(SR * 1.25))
    tk = tick()
    times = np.cumsum(np.linspace(0.035, 0.11, 18))
    for tt in times[times < 1.2]:
        i = int(tt * SR)
        out[i:i + tk.size] += tk[: out.size - i]
    return out


# ---------------------------------------------------------------- soft, natural set (2026-12-09)
def _lp(x, cutoff):
    a = np.exp(-2 * np.pi * np.asarray(cutoff, float) / SR) * np.ones(x.size)
    out, y = np.zeros(x.size), 0.0
    for i in range(x.size):
        y = a[i] * y + (1 - a[i]) * x[i]
        out[i] = y
    return out


def paper() -> np.ndarray:
    """Sheet of paper sliding onto a table: soft, dry rustle."""
    n = int(SR * 0.26)
    t = np.arange(n) / SR
    rng = np.random.default_rng(21)
    noise = rng.standard_normal(n)
    grains = (rng.random(n) < 0.004) * rng.standard_normal(n) * 3     # tiny crinkles
    x = _lp(noise + grains, 2600) - _lp(noise + grains, 700)          # band 0.7–2.6 kHz
    env = np.sin(np.pi * np.minimum(t / 0.2, 1)) ** 1.2 * np.exp(-t * 6)
    return x * env


def wood() -> np.ndarray:
    """Soft wooden tap (like a small wooden block), warm and short."""
    t = np.arange(int(SR * 0.16)) / SR
    tone = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-t * d) for f, a, d in ((620, 1.0, 38), (1480, 0.45, 60), (2650, 0.15, 90)))
    tap = np.random.default_rng(5).standard_normal(t.size) * np.exp(-t * 900) * 0.3
    return (tone + tap) * np.minimum(1, t * 2500)


def kalimba() -> np.ndarray:
    """Thumb-piano pluck: gentle, musical, slightly inharmonic."""
    t = np.arange(int(SR * 0.7)) / SR
    f = 880.0
    tone = (np.sin(2 * np.pi * f * t) * np.exp(-t * 6) + 0.25 * np.sin(2 * np.pi * f * 2.76 * t) * np.exp(-t * 18)
            + 0.08 * np.sin(2 * np.pi * f * 5.4 * t) * np.exp(-t * 30))
    return tone * np.minimum(1, t * 900) * 0.7


def drop() -> np.ndarray:
    """Water drop: a soft rising 'bloop'."""
    t = np.arange(int(SR * 0.14)) / SR
    freq = 520 + 900 * (1 - np.exp(-t * 40))
    phase = 2 * np.pi * np.cumsum(freq) / SR
    return np.sin(phase) * np.exp(-t * 32) * np.minimum(1, t * 1200) * 0.7


def breath() -> np.ndarray:
    """Airy, low whoosh — like a breath, quieter and darker than swish."""
    n = int(SR * 0.4)
    t = np.arange(n) / SR
    noise = np.random.default_rng(17).standard_normal(n)
    x = _lp(noise, 500 + 1400 * np.sin(np.pi * t / t[-1]) ** 2)
    return x * np.sin(np.pi * t / t[-1]) ** 2


def felt() -> np.ndarray:
    """Felt-piano note: muffled, warm, no click — for drawn elements appearing (very soft)."""
    t = np.arange(int(SR * 0.6)) / SR
    f = 392.0
    tone = sum(a * np.sin(2 * np.pi * f * k * t) * np.exp(-t * d) for k, a, d in ((1, 1.0, 7), (2, 0.28, 12), (3, 0.08, 18)))
    return _lp(tone * (1 - np.exp(-t * 160)), 1800) * 0.55


def brush() -> np.ndarray:
    """A brush stroke on paper: a short, very soft, dark swell of air."""
    n = int(SR * 0.32)
    t = np.arange(n) / SR
    noise = np.random.default_rng(23).standard_normal(n)
    return _lp(noise, 380 + 520 * np.sin(np.pi * t / t[-1])) * np.sin(np.pi * t / t[-1]) ** 3 * 0.8


def pencil() -> np.ndarray:
    """A pencil line drawn across a word: short dry scratch that rises and fades — for strike-throughs."""
    n = int(SR * 0.3)
    t = np.arange(n) / SR
    rng = np.random.default_rng(31)
    grain = rng.standard_normal(n) * (0.6 + 0.4 * np.sin(2 * np.pi * 38 * t) ** 2)   # paper tooth
    x = _lp(grain, 4200) - _lp(grain, 1500)
    env = np.minimum(1, t * 60) * np.exp(-((t - 0.12) / 0.12) ** 2)
    return x * env * 1.4


def bell() -> np.ndarray:
    """Tiny soft bell for list pills appearing one by one: short, round, not piercing."""
    t = np.arange(int(SR * 0.45)) / SR
    tone = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-t * d) for f, a, d in ((1318, 1.0, 11), (2637, 0.18, 20), (3520, 0.06, 28)))
    return tone * np.minimum(1, t * 700) * 0.5


def chime() -> np.ndarray:
    """Tiny bamboo-like chime, very soft, for final cards."""
    t = np.arange(int(SR * 0.9)) / SR
    tone = sum(a * np.sin(2 * np.pi * f * t) * np.exp(-t * d) for f, a, d in ((1046, 1.0, 5), (1568, 0.5, 7), (2349, 0.2, 10)))
    return tone * np.minimum(1, t * 400) * 0.5


def _bp(x, lo, hi):
    return _lp(x, hi) - _lp(x, lo)


def _rng(seed):
    return np.random.default_rng(seed)


# ---- strike-through options (2026-12-12: «как маркер», crisper than pencil)
def strike_marker() -> np.ndarray:
    """Felt-tip marker across a word: bright felt hiss with a faint squeak, even stroke, clean end."""
    n = int(SR * 0.32)
    t = np.arange(n) / SR
    x = _bp(_rng(41).standard_normal(n), 1800, 7500)
    squeak = 0.10 * np.sin(2 * np.pi * np.cumsum(2300 + 140 * np.sin(2 * np.pi * 9 * t)) / SR)
    env = np.minimum(1, t * 90) * np.clip((0.30 - t) / 0.05, 0, 1) * (0.85 + 0.15 * np.sin(2 * np.pi * 23 * t))
    return (x + squeak) * env


def strike_zip() -> np.ndarray:
    """A quick 'zzip' stroke: short, rising, crisp — the most energetic option."""
    n = int(SR * 0.2)
    t = np.arange(n) / SR
    noise = _rng(43).standard_normal(n)
    x = _lp(noise, 2500 + 9000 * t / 0.2) - _lp(noise, 1200 + 3000 * t / 0.2)
    env = np.minimum(1, t * 120) * np.clip((0.2 - t) / 0.04, 0, 1)
    return x * env


def strike_pen() -> np.ndarray:
    """Ballpoint pen scratched across paper: dry, grainy, a little rough."""
    n = int(SR * 0.3)
    t = np.arange(n) / SR
    r = _rng(47)
    tooth = 0.45 + 0.55 * (r.random(n // 120 + 1).repeat(120)[:n] > 0.35)
    x = _bp(r.standard_normal(n), 3000, 9000) * tooth
    env = np.minimum(1, t * 70) * np.clip((0.3 - t) / 0.06, 0, 1)
    return x * env


def strike_double() -> np.ndarray:
    """Two quick marker strokes, 'вжик-вжик' — crossing out with emphasis."""
    a = strike_zip()[: int(SR * 0.16)]
    gap = np.zeros(int(SR * 0.05))
    return np.concatenate([a, gap, a[::-1] * 0.0 + strike_zip()[: int(SR * 0.16)] * 0.8])


# ---- fine ticks for inserts appearing (like the iPhone alarm picker)
def _tick(freq: float, decay: float, seed: int, air: float = 0.35) -> np.ndarray:
    n = int(SR * 0.03)
    t = np.arange(n) / SR
    ring = np.sin(2 * np.pi * freq * t) * np.exp(-t / decay)
    burst = _bp(_rng(seed).standard_normal(n), 2500, 12000) * np.exp(-t / 0.0007) * air
    return (ring + burst) * np.minimum(1, t * 20000)


def tick_fine() -> np.ndarray:
    """Tiny, thin picker tick — closest to the iPhone wheel."""
    return _tick(4200, 0.0022, 51)


def tick_soft() -> np.ndarray:
    """Softer, rounder picker tick."""
    return _tick(2600, 0.0035, 53, air=0.2)


def tick_glass() -> np.ndarray:
    """Glassy, very high tick with a short ring."""
    return _tick(6200, 0.004, 55, air=0.25) + 0.3 * _tick(9300, 0.002, 56, air=0)


def tick_roll() -> np.ndarray:
    """The wheel being scrolled and settling: 4 fine ticks slowing down."""
    one = tick_fine()
    out = np.zeros(int(SR * 0.3))
    for at, a in ((0.0, 1.0), (0.05, 0.85), (0.11, 0.7), (0.19, 0.55)):
        i = int(at * SR)
        out[i:i + one.size] += one * a
    return out


if __name__ == "__main__":
    write("soft_pop.wav", soft_pop())
    write("swish.wav", swish())
    write("ding.wav", ding())
    write("counter.wav", counter())
    write("pop.wav", pop())
    write("whoosh.wav", whoosh())
    write("click.wav", click())
    for fn in (wood, kalimba, drop, breath, chime, felt, brush, pencil, bell, strike_marker, strike_zip, strike_pen,
               strike_double, tick_fine, tick_soft, tick_glass, tick_roll):   # paper — убран по просьбе Анелии
        write(f"{fn.__name__}.wav", fn())
    print("ok:", ", ".join(p.name for p in SFX_DIR.glob("*.wav")))
