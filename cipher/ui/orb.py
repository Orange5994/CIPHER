"""The centre HUD - concentric rings, glowing core, radars and a waveform.

Drawn on one Tk canvas with no extra dependency. Items are created ONCE and
only moved/recoloured per frame; recreating them every frame is what makes Tk
animation stutter.

    idle       dim, slow             nothing running
    listening  cyan, core STILL      hearing you
    thinking   cyan, rings race      routing / the model is working
    speaking   bright, core pulses   talking (voice-like beat), wave jumps

Restyled 2026-10-17 to the owner's mockup (cyan HUD). Same API as before:
Orb(canvas), set_state(state), stop().
"""

from __future__ import annotations

import math
import random

BG = "#0b1116"
# (bright, mid, dim) per state
_PALETTE = {
    "idle": ("#4a6b78", "#2a3f48", "#16232a"),
    "listening": ("#4fe3ff", "#2a9fb8", "#123d48"),
    "thinking": ("#7af0ff", "#36b5cc", "#15505c"),
    "speaking": ("#9ff4ff", "#45c9e0", "#18596a"),
}
# (ring speed, core pulse depth, wave height)
_MOTION = {
    "idle": (0.15, 0.0, 0.04),
    "listening": (0.35, 0.0, 0.18),
    "thinking": (2.2, 0.06, 0.10),
    "speaking": (0.6, 0.22, 1.0),
}
_TITLE = {"idle": "STANDBY", "listening": "LISTENING",
          "thinking": "THINKING", "speaking": "SPEAKING"}
_TICKS = 90
_BARS = 48
_GLOW = 7


def _mix(a: str, b: str, t: float) -> str:
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(pa, pb))


class Orb:
    def __init__(self, canvas, fps: int = 30) -> None:
        c = self.c = canvas
        self.delay = max(15, int(1000 / fps))
        self.t = 0.0
        self.spin = 0.0
        self.state = ""
        self.hint = "press start to listen"
        self._alive = True

        self.ticks = [c.create_line(0, 0, 0, 0) for _ in range(_TICKS)]
        self.outer = [c.create_arc(0, 0, 0, 0, style="arc", width=w, extent=e)
                      for w, e in ((5, 64), (5, 38), (5, 82), (2, 150))]
        self.ring = c.create_oval(0, 0, 0, 0, width=1)
        self.dashes = [c.create_arc(0, 0, 0, 0, style="arc", width=3, extent=14)
                       for _ in range(16)]
        self.inner = [c.create_arc(0, 0, 0, 0, style="arc", width=6, extent=34)
                      for _ in range(6)]
        self.glow = [c.create_oval(0, 0, 0, 0, outline="") for _ in range(_GLOW)]
        self.core_ring = c.create_oval(0, 0, 0, 0, width=2)
        self.core = c.create_oval(0, 0, 0, 0, outline="")
        # two little radars, like the mockup's corner dials
        self.radars = []
        for _ in range(2):
            self.radars.append({
                "rings": [c.create_oval(0, 0, 0, 0, width=1) for _ in range(3)],
                "sweep": c.create_arc(0, 0, 0, 0, style="pieslice", outline="", extent=40),
                "dot": c.create_oval(0, 0, 0, 0, outline=""),
            })
        self.title = c.create_text(0, 0, font=("Segoe UI Light", 22), text="")
        self.sub = c.create_text(0, 0, font=("Segoe UI", 9), text="")
        self.bars = [c.create_line(0, 0, 0, 0, width=2) for _ in range(_BARS)]
        self.set_state("idle")
        self._tick()

    # --- public -------------------------------------------------------------

    def set_state(self, state: str) -> None:
        if state not in _PALETTE:
            state = "idle"
        if state == self.state:
            return
        self.state = state
        bright, mid, dim = _PALETTE[state]
        c = self.c
        for i in self.ticks:
            c.itemconfig(i, fill=dim)
        for k, i in enumerate(self.outer):
            c.itemconfig(i, outline=bright if k < 3 else mid)
        c.itemconfig(self.ring, outline=dim)
        for i in self.dashes:
            c.itemconfig(i, outline=mid)
        for i in self.inner:
            c.itemconfig(i, outline=mid)
        for k, i in enumerate(self.glow):      # dark rim -> bright centre
            c.itemconfig(i, fill=_mix(BG, mid, (k + 1) / (_GLOW + 2)))
        c.itemconfig(self.core_ring, outline=bright)
        c.itemconfig(self.core, fill=bright)
        for r in self.radars:
            for i in r["rings"]:
                c.itemconfig(i, outline=dim)
            c.itemconfig(r["sweep"], fill=_mix(BG, mid, 0.45))
            c.itemconfig(r["dot"], fill="#ffb648")
        for i in self.bars:
            c.itemconfig(i, fill=mid)
        c.itemconfig(self.title, fill="#e6f4f8", text=" ".join(_TITLE[state]))
        c.itemconfig(self.sub, fill="#6b7d8a")

    def set_hint(self, text: str) -> None:
        self.hint = text

    def stop(self) -> None:
        self._alive = False

    # --- animation ----------------------------------------------------------

    def _tick(self) -> None:
        if not self._alive:
            return
        try:
            self._frame()
        except Exception:
            self._alive = False             # canvas gone (window closing)
            return
        self.c.after(self.delay, self._tick)

    @staticmethod
    def _box(x, y, r):
        return x - r, y - r, x + r, y + r

    def _frame(self) -> None:
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50 or h < 50:
            return
        speed, depth, wave = _MOTION[self.state]
        self.t += 0.05
        self.spin += speed
        cx, cy = w / 2, h * 0.39
        R = min(w * 0.22, h * 0.24)
        # Uneven beat: three sines at odd ratios read as a voice, not a metronome.
        beat = (math.sin(self.t * 9) + 0.6 * math.sin(self.t * 21.3)
                + 0.4 * math.sin(self.t * 35.1)) / 2.0

        for k, i in enumerate(self.ticks):
            a = 2 * math.pi * k / _TICKS
            r1, r2 = R * 1.10, R * (1.16 if k % 5 == 0 else 1.13)
            c.coords(i, cx + r1 * math.cos(a), cy + r1 * math.sin(a),
                     cx + r2 * math.cos(a), cy + r2 * math.sin(a))
        for k, i in enumerate(self.outer):
            c.coords(i, *self._box(cx, cy, R * (0.98 if k < 3 else 1.03)))
            c.itemconfig(i, start=(self.spin * (1 if k % 2 else -0.7) + k * 115) % 360)
        c.coords(self.ring, *self._box(cx, cy, R * 0.86))
        for k, i in enumerate(self.dashes):
            c.coords(i, *self._box(cx, cy, R * 0.74))
            c.itemconfig(i, start=(k * 22.5 - self.spin * 0.8) % 360)
        for k, i in enumerate(self.inner):
            c.coords(i, *self._box(cx, cy, R * 0.55))
            c.itemconfig(i, start=(k * 60 + self.spin * 1.6) % 360)

        pulse = 1.0 + depth * max(-0.3, beat)
        core = R * 0.17 * pulse
        for k, i in enumerate(self.glow):
            c.coords(i, *self._box(cx, cy, core * (2.3 - 1.2 * k / _GLOW)))
        c.coords(self.core_ring, *self._box(cx, cy, R * 0.27))
        c.coords(self.core, *self._box(cx, cy, core))

        for n, (rx, ry, rr) in enumerate(((cx - R * 1.45, cy - R * 0.95, R * 0.30),
                                          (cx + R * 1.40, cy + R * 0.80, R * 0.22))):
            rad = self.radars[n]
            for k, i in enumerate(rad["rings"]):
                c.coords(i, *self._box(rx, ry, rr * (1 - k * 0.33)))
            c.coords(rad["sweep"], *self._box(rx, ry, rr))
            ang = (self.spin * 2.5 + n * 140) % 360
            c.itemconfig(rad["sweep"], start=ang)
            da = math.radians(ang + 20)
            c.coords(rad["dot"], *self._box(rx + rr * 0.55 * math.cos(da),
                                            ry - rr * 0.55 * math.sin(da), 2.5))

        c.coords(self.title, cx, cy + R * 1.42)
        c.coords(self.sub, cx, cy + R * 1.42 + 36)
        c.itemconfig(self.sub, text=self.hint)
        y = cy + R * 1.42 + 66
        span = min(w * 0.5, 320)
        for k, i in enumerate(self.bars):
            x = cx - span / 2 + span * k / (_BARS - 1)
            edge = math.sin(math.pi * k / (_BARS - 1))      # taper at the ends
            amp = 2 + 16 * wave * edge * (0.35 + 0.65 * abs(
                math.sin(self.t * 7 + k * 0.7) * (0.6 + 0.4 * random.random())))
            c.coords(i, x, y - amp, x, y + amp)
