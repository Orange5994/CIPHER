"""The desktop window, laid out like the owner's HUD mockup (2026-10-17).

    python -m cipher gui

Header (name, status pill, clock) / left panel (system stats, status, latest
system changes) / centre HUD (orb.py) / right panel (conversation) / footer
(last heard, start-stop button, TERMINAL drawer with a badge).

SYSTEM CHANGES comes straight from the audit log, so nothing acts on this PC
without showing up. The mockup's weather box would need the internet, which
this assistant never uses, so that slot shows local status instead.

Threading: the voice loop runs on a worker thread and Tk owns the main
thread. The worker never touches a widget - everything crosses a queue that
the main thread drains on a timer. Confirm/PIN prompts are dialogs handed to
the same Controller; the guard still decides.
"""

from __future__ import annotations

import queue
import re
import sys
import threading
from datetime import datetime

from . import sysinfo
from .activity import ActivityLog
from .orb import Orb

BG = "#0b1116"
PANEL = "#0f171d"
EDGE = "#1b2a33"
CYAN = "#4fe3ff"
FG = "#c9d4df"
MUTED = "#6b7d8a"
GREEN = "#4ade80"
AMBER = "#f5a524"
RED = "#ff6b6b"
HEAD = ("Segoe UI Semibold", 8)
BODY = ("Segoe UI", 9)
SMALL = ("Segoe UI", 8)

# guard decision -> (plain words, colour)
DECISION = {
    "allowed": ("DONE", GREEN),
    "authorized": ("DONE (you approved)", GREEN),
    "authorized_trusted": ("DONE (trusted)", GREEN),
    "denied_no_confirm": ("REFUSED (you said no)", RED),
    "denied_bad_second_factor": ("REFUSED (wrong PIN)", RED),
    "denied_no_second_factor_enrolled": ("REFUSED (no PIN set)", RED),
    "denied_out_of_scope": ("BLOCKED (out of scope)", RED),
}


class _Tee:
    """Write to the real stream AND to the queue the window drains."""

    def __init__(self, real, q: "queue.Queue") -> None:
        self.real, self.q = real, q

    def write(self, s: str) -> int:
        if self.real is not None:
            try:
                self.real.write(s)
            except Exception:
                pass
        if s:
            self.q.put(("out", s))
        return len(s)

    def flush(self) -> None:
        if self.real is not None:
            try:
                self.real.flush()
            except Exception:
                pass

    def isatty(self) -> bool:
        return False


class CipherWindow:
    def __init__(self, root) -> None:
        import tkinter as tk

        from ..config import DATA_DIR, Config

        self.tk = tk
        self.root = root
        self.cfg = Config.load()
        self.name = self.cfg.assistant_name
        self.data_dir = DATA_DIR
        self.q: "queue.Queue" = queue.Queue()
        self.activity = ActivityLog()
        self.assistant = None
        self.thread = None
        self.running = False
        self._stop_wanted = False
        self.unseen = 0
        self._stdout, self._stderr = sys.stdout, sys.stderr

        root.title(self.name)
        root.configure(bg=BG)
        root.geometry("1280x760")
        root.minsize(1060, 620)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        self._build_header()
        self._build_left()
        self._build_center()
        self._build_right()
        self._build_footer()
        self._build_drawer()

        from ..security import audit_log
        self._listener = lambda e: self.q.put(("ev", "audit", e))
        audit_log.listeners.append(self._listener)

        self._load_history()
        sysinfo.cpu_percent()               # first call only primes the delta
        self.root.after(60, self._drain)
        self._tick_clock()
        self._tick_stats()

    # --- helpers ------------------------------------------------------------

    def _box(self, column: int):
        f = self.tk.Frame(self.root, bg=PANEL, highlightthickness=1,
                          highlightbackground=EDGE)
        f.grid(row=1, column=column, sticky="nsew", padx=10, pady=6)
        return f

    def _title(self, parent, text: str, top: int = 12) -> None:
        self.tk.Label(parent, text=text, bg=PANEL, fg=CYAN, font=HEAD,
                      anchor="w").pack(fill="x", padx=14, pady=(top, 4))

    def _kv(self, parent, key: str, value: str = "", colour: str = FG):
        tk = self.tk
        r = tk.Frame(parent, bg=PANEL)
        r.pack(fill="x", padx=14, pady=3)
        tk.Label(r, text=key, bg=PANEL, fg=MUTED, font=SMALL).pack(side="left")
        v = tk.Label(r, text=value, bg=PANEL, fg=colour, font=HEAD)
        v.pack(side="right")
        return v

    def _meter(self, parent, key: str):
        tk = self.tk
        r = tk.Frame(parent, bg=PANEL)
        r.pack(fill="x", padx=14, pady=4)
        tk.Label(r, text=key, bg=PANEL, fg=MUTED, font=SMALL, width=9,
                 anchor="w").pack(side="left")
        val = tk.Label(r, text="--", bg=PANEL, fg=FG, font=SMALL, width=5, anchor="e")
        val.pack(side="right")
        c = tk.Canvas(r, height=4, bg="#16232a", highlightthickness=0)
        c.pack(side="left", fill="x", expand=True, padx=(4, 8))
        bar = c.create_rectangle(0, 0, 0, 4, fill=CYAN, outline="")
        return c, bar, val

    # --- header ---------------------------------------------------------------

    def _build_header(self) -> None:
        tk = self.tk
        h = tk.Frame(self.root, bg=BG)
        h.grid(row=0, column=0, columnspan=3, sticky="ew", padx=18, pady=(12, 4))
        h.columnconfigure(1, weight=1)

        brand = tk.Frame(h, bg=BG)
        brand.grid(row=0, column=0, sticky="w")
        logo = tk.Canvas(brand, width=20, height=20, bg=BG, highlightthickness=0)
        logo.create_polygon(10, 1, 19, 10, 10, 19, 1, 10, outline=CYAN, fill="", width=2)
        logo.create_polygon(10, 6, 14, 10, 10, 14, 6, 10, fill=CYAN, outline="")
        logo.pack(side="left", padx=(0, 8))
        tk.Label(brand, text="  ".join(self.name.upper()), bg=BG, fg="#e6f4f8",
                 font=("Segoe UI Semibold", 13)).pack(side="left")
        tk.Label(brand, text="   v1.0 // OFFLINE", bg=BG, fg=MUTED,
                 font=SMALL).pack(side="left", pady=(4, 0))

        self.pill = tk.Label(h, text="●  STANDBY", bg="#102a31", fg=CYAN,
                             font=HEAD, padx=14, pady=4)
        self.pill.grid(row=0, column=1)

        clock = tk.Frame(h, bg=BG)
        clock.grid(row=0, column=2, sticky="e")
        self.time_lbl = tk.Label(clock, bg=BG, fg="#e6f4f8", font=("Segoe UI Semibold", 18))
        self.time_lbl.pack(anchor="e")
        self.date_lbl = tk.Label(clock, bg=BG, fg=MUTED, font=SMALL)
        self.date_lbl.pack(anchor="e")

    # --- left panel -------------------------------------------------------------

    def _build_left(self) -> None:
        left = self._box(0)
        left.configure(width=290)
        left.pack_propagate(False)

        self._title(left, "SYSTEM")
        self.cpu = self._meter(left, "CPU")
        self.mem = self._meter(left, "MEMORY")
        self.bat = self._meter(left, "BATTERY")

        self._title(left, "STATUS", top=16)
        self.mic_lbl = self._kv(left, "MICROPHONE", "IDLE", MUTED)
        lock_on = (self.data_dir / "voiceprint.npy").exists()
        self._kv(left, "VOICE LOCK", "ON" if lock_on else "OFF", GREEN if lock_on else AMBER)
        web = bool(getattr(self.cfg, "allow_web", False))
        self._kv(left, "INTERNET", "ON" if web else "OFF (private)", AMBER if web else GREEN)
        self.books_lbl = self._kv(left, "BOOKS LEARNED", str(self._book_count()), CYAN)

        self._title(left, "SYSTEM CHANGES", top=16)
        self.recent = self.tk.Text(left, bg=PANEL, fg=FG, font=SMALL, relief="flat",
                                   height=8, wrap="word", padx=14, pady=2,
                                   highlightthickness=0, state="disabled")
        self.recent.pack(fill="both", expand=True, pady=(0, 10))
        for tag, (_, colour) in DECISION.items():
            self.recent.tag_configure(tag, foreground=colour)
        self.recent.tag_configure("muted", foreground=MUTED)

    def _book_count(self) -> int:
        import json
        p = self.data_dir / "library" / "docs.json"
        try:
            return len(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            return 0

    # --- centre ----------------------------------------------------------------

    def _build_center(self) -> None:
        self.canvas = self.tk.Canvas(self.root, bg=BG, highlightthickness=0)
        self.canvas.grid(row=1, column=1, sticky="nsew", pady=6)
        self.orb = Orb(self.canvas)

    # --- right panel: conversation ---------------------------------------------

    def _build_right(self) -> None:
        right = self._box(2)
        right.configure(width=360)
        right.pack_propagate(False)
        self._title(right, "CONVERSATION")
        t = self.convo = self.tk.Text(
            right, bg=PANEL, fg=FG, font=BODY, relief="flat", wrap="word",
            padx=14, pady=4, highlightthickness=0, spacing1=2, spacing3=2,
            state="disabled", cursor="arrow")
        t.pack(fill="both", expand=True, pady=(0, 10))
        t.tag_configure("who", foreground=CYAN, font=HEAD, spacing1=10)
        t.tag_configure("when", foreground=MUTED, font=SMALL)
        t.tag_configure("me_head", foreground=MUTED, font=SMALL, justify="right", spacing1=10)
        t.tag_configure("me", background="#13232c", lmargin1=50, lmargin2=50,
                        rmargin=4, justify="left")
        t.tag_configure("note", foreground=MUTED, font=SMALL, justify="center", spacing1=10)

    def _say_line(self, who: str, text: str, when: str | None = None) -> None:
        when = when or datetime.now().strftime("%H:%M")
        t = self.convo
        t.configure(state="normal")
        if who == "you":
            t.insert("end", f"YOU  {when}\n", "me_head")
            t.insert("end", f" {text} \n", "me")
        elif who == "note":
            t.insert("end", f"——  {text.upper()} · {when}  ——\n", "note")
        else:
            t.insert("end", f"{self.name.upper()}  ", "who")
            t.insert("end", f"{when}\n", "when")
            t.insert("end", text + "\n")
        t.see("end")
        t.configure(state="disabled")

    def _load_history(self) -> None:
        """Last few exchanges from the activity log, as conversation."""
        heard = re.compile(r'^\[\d+ \w+ \d+, (\d+:\d+):\d+\] You said: "(.*)"$')
        note = re.compile(r"^\[\d+ \w+ \d+, (\d+:\d+):\d+\] -- (session \w+)$")
        lines = self.activity.tail(60).splitlines()
        for line in lines:
            s = line.strip()
            m = heard.match(s)
            if m:
                self._say_line("you", m.group(2), m.group(1))
                continue
            m = note.match(s)
            if m:
                self._say_line("note", m.group(2), m.group(1))
                continue
            for label in ("CIPHER: ", f"{self.name}: "):
                if s.startswith(label):
                    self._say_line("bot", s[len(label):], "")

    # --- footer ------------------------------------------------------------------

    def _build_footer(self) -> None:
        tk = self.tk
        f = tk.Frame(self.root, bg=BG)
        f.grid(row=2, column=0, columnspan=3, sticky="ew", padx=18, pady=(4, 12))
        f.columnconfigure(0, weight=1, uniform="side")
        f.columnconfigure(2, weight=1, uniform="side")

        self.heard_lbl = tk.Label(f, text="> press start to listen", bg=BG, fg=MUTED,
                                  font=("Consolas", 9), anchor="w")
        self.heard_lbl.grid(row=0, column=0, sticky="w")

        b = self.btn = tk.Canvas(f, width=56, height=56, bg=BG,
                                 highlightthickness=0, cursor="hand2")
        b.grid(row=0, column=1)
        b.create_oval(4, 4, 52, 52, outline="#1f6f80", width=2)
        b.create_oval(9, 9, 47, 47, outline=CYAN, width=1)
        self.btn_icon = b.create_polygon(23, 18, 23, 38, 39, 28, fill=CYAN, outline="")
        b.bind("<Button-1>", lambda _e: self.stop() if self.running else self.start())

        term = tk.Frame(f, bg=BG)
        term.grid(row=0, column=2, sticky="e")
        self.scan_btn = tk.Label(term, text="  SCAN AREA  ", bg=PANEL, fg=CYAN, font=HEAD,
                                 padx=8, pady=6, cursor="hand2",
                                 highlightthickness=1, highlightbackground=EDGE)
        self.scan_btn.pack(side="left", padx=(0, 10))
        self.scan_btn.bind("<Button-1>", lambda _e: self._scan_area())
        self.term_btn = tk.Label(term, text="  TERMINAL  ", bg=PANEL, fg=FG, font=HEAD,
                                 padx=8, pady=6, cursor="hand2",
                                 highlightthickness=1, highlightbackground=EDGE)
        self.term_btn.pack(side="left")
        self.badge = tk.Label(term, text="0", bg=CYAN, fg=BG, font=HEAD, padx=5)
        self.badge.pack(side="left", padx=(4, 0))
        for w in (self.term_btn, self.badge):
            w.bind("<Button-1>", lambda _e: self._toggle_drawer())

    def _set_button(self, running: bool) -> None:
        self.running = running
        if running:      # square = stop
            self.btn.coords(self.btn_icon, 21, 21, 35, 21, 35, 35, 21, 35)
        else:            # triangle = start
            self.btn.coords(self.btn_icon, 23, 18, 23, 38, 39, 28)

    def _scan_area(self) -> None:
        """WiFi motion scan. Goes through the Controller like a spoken command,
        so the guard confirms it and the audit log records it."""
        if self.scan_btn.cget("fg") == AMBER:
            return                          # one already running
        self.scan_btn.configure(text="  SCANNING 15s...  ", fg=AMBER)
        self._say_line("you", "scan the area")
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self) -> None:
        try:
            from ..control.controller import Controller
            c = self.assistant.controller if self.assistant else Controller(self.cfg)
            msg = c.execute("scan the area", self._confirm, self._pin).message
        except Exception as e:
            msg = f"Scan failed: {e}"
        self.q.put(("ev", "said", msg))
        self.q.put(("ev", "scan_done", ""))

    # --- terminal drawer ---------------------------------------------------------

    def _build_drawer(self) -> None:
        tk = self.tk
        d = self.drawer = tk.Toplevel(self.root, bg=BG)
        d.title(f"{self.name} - terminal & system changes")
        d.geometry("980x520")
        d.protocol("WM_DELETE_WINDOW", self._toggle_drawer)
        d.columnconfigure(0, weight=1)
        d.columnconfigure(1, weight=1)
        d.rowconfigure(1, weight=1)
        panes = []
        for col, (title, sub) in enumerate((
                ("TERMINAL", "everything it prints, as it happens"),
                ("SYSTEM CHANGES", "every action on this PC and who allowed it - from the audit log"))):
            tk.Label(d, text=f"{title}   {sub}", bg=BG, fg=CYAN, font=HEAD,
                     anchor="w").grid(row=0, column=col, sticky="ew", padx=10, pady=(10, 4))
            t = tk.Text(d, bg=PANEL, fg=FG, font=("Consolas", 9), relief="flat",
                        wrap="word", padx=8, pady=6, width=40, state="disabled",
                        highlightthickness=1, highlightbackground=EDGE)
            t.grid(row=1, column=col, sticky="nsew", padx=10, pady=(0, 10))
            panes.append(t)
        self.term, self.changes = panes
        for tag, (_, colour) in DECISION.items():
            self.changes.tag_configure(tag, foreground=colour)
        d.withdraw()

    def _toggle_drawer(self) -> None:
        if self.drawer.state() == "withdrawn":
            self.drawer.deiconify()
            self.drawer.lift()
            self.unseen = 0
            self.badge.configure(text="0", bg=CYAN)
        else:
            self.drawer.withdraw()

    # --- timers ------------------------------------------------------------------

    def _tick_clock(self) -> None:
        now = datetime.now()
        self.time_lbl.configure(text=now.strftime("%H:%M:%S"))
        self.date_lbl.configure(text=now.strftime("%a · %d %b %Y").upper())
        self.root.after(1000, self._tick_clock)

    def _tick_stats(self) -> None:
        def show(meter, pct: float | None, text: str) -> None:
            c, bar, val = meter
            w = c.winfo_width()
            c.coords(bar, 0, 0, w * (pct or 0) / 100, 4)
            val.configure(text=text)

        try:
            cpu = sysinfo.cpu_percent()
            show(self.cpu, cpu, f"{cpu:.0f}%")
            mem = sysinfo.memory_percent()
            show(self.mem, mem, f"{mem:.0f}%")
            b = sysinfo.battery()
            show(self.bat, b[0] if b else 0,
                 (f"{b[0]:.0f}%" + (" +" if b[1] else "")) if b else "n/a")
        except Exception:
            pass                # stats are decoration; never break the window
        self.root.after(2000, self._tick_stats)

    # --- the voice loop -----------------------------------------------------------

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self._set_button(True)
        self._stop_wanted = False
        self.orb.set_hint("loading models...")
        self.heard_lbl.configure(text="> loading models...")
        self.activity.note("session started")
        self._say_line("note", "session started")
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        """Stop now: cut the speech, close the mic (see Assistant.stop)."""
        self._stop_wanted = True            # in case the models are still loading
        if self.assistant is not None:
            self.assistant.stop()
        self.orb.set_hint("stopping...")

    def _worker(self) -> None:
        try:
            from ..voice.assistant import Assistant

            a = Assistant()
            self.assistant = a
            a.on_event = lambda kind, payload="": self.q.put(("ev", kind, payload))
            a.confirm_fn = self._confirm
            a.pin_fn = self._pin
            sys.stdout = _Tee(self._stdout, self.q)
            sys.stderr = _Tee(self._stderr, self.q)
            if not self._stop_wanted:       # stop pressed while loading
                a.run()
        except Exception as e:
            self.q.put(("out", f"\n[gui] the voice loop stopped: {e!r}\n"))
        finally:
            sys.stdout, sys.stderr = self._stdout, self._stderr
            self.q.put(("ev", "state", "idle"))
            self.q.put(("ev", "stopped", ""))

    # --- prompts (still the guard's decision, only a different keyboard) ----------

    def _on_main(self, fn):
        """Run `fn` on the Tk thread and block this one until it answers."""
        done = threading.Event()
        box = {}

        def call():
            try:
                box["v"] = fn()
            finally:
                done.set()

        self.root.after(0, call)
        done.wait()
        return box.get("v")

    def _confirm(self, prompt: str) -> bool:
        from tkinter import messagebox

        ok = self._on_main(lambda: messagebox.askyesno(
            f"{self.name} needs permission", prompt, parent=self.root))
        if not ok:
            self.activity.note("you refused permission")
        return bool(ok)

    def _pin(self, prompt: str) -> bool:
        from tkinter import simpledialog

        pin = self._on_main(lambda: simpledialog.askstring(
            "PIN required", f"{prompt}\n\nEnter your PIN:", show="*",
            parent=self.root))
        if not pin:
            return False
        if self.assistant is not None:
            return bool(self.assistant.identity.verify_pin(pin))
        from ..security.identity import Identity
        return bool(Identity().verify_pin(pin))   # scan button, voice loop off

    # --- queue -> widgets (main thread only) --------------------------------------

    def _append(self, widget, text: str, tag: str | None = None) -> None:
        widget.configure(state="normal")
        widget.insert("end", text, tag or ())
        widget.see("end")
        widget.configure(state="disabled")

    def _drain(self) -> None:
        chunks = []
        for _ in range(400):                 # bounded, so the UI stays alive
            try:
                item = self.q.get_nowait()
            except queue.Empty:
                break
            if item[0] == "out":
                chunks.append(item[1])
            else:
                self._event(item[1], item[2])
        if chunks:
            self._append(self.term, "".join(chunks))
        self.root.after(60, self._drain)

    def _event(self, kind: str, payload) -> None:
        if kind == "state":
            self.orb.set_state(payload)
            label = {"idle": "STANDBY"}.get(payload, str(payload).upper())
            self.pill.configure(text=f"●  {label}")
            live = payload != "idle"
            self.mic_lbl.configure(text="ACTIVE" if live else "IDLE",
                                   fg=GREEN if live else MUTED)
            if payload == "listening":
                self.orb.set_hint("just talk - interrupt any time")
        elif kind == "heard":
            self.activity.heard(payload)
            self._say_line("you", payload)
            short = payload if len(payload) <= 48 else payload[:47] + "..."
            self.heard_lbl.configure(text=f"> heard: '{short}'")
        elif kind == "said":
            self.activity.did(payload)
            self._say_line("bot", payload)
        elif kind == "audit":
            self._show_change(payload)
        elif kind == "note":
            self._say_line("note", payload)
            self.orb.set_hint(payload)
        elif kind == "scan_done":
            self.scan_btn.configure(text="  SCAN AREA  ", fg=CYAN)
        elif kind == "stopped":
            self.activity.note("session stopped")
            self._say_line("note", "session stopped")
            self._set_button(False)
            self.orb.set_hint("press start to listen")
            self.books_lbl.configure(text=str(self._book_count()))

    def _show_change(self, e: dict) -> None:
        """One audit entry -> SYSTEM CHANGES (panel + drawer) and the daily log."""
        from ..control.router import HIGH_ACTIONS, MEDIUM_ACTIONS

        name = e.get("action", "?")
        if name == "chat":
            return                      # talking changes nothing on the PC
        decision = e.get("decision", "")
        risk = ("HIGH" if name in HIGH_ACTIONS else
                "MEDIUM" if name in MEDIUM_ACTIONS else "read-only")
        word, _ = DECISION.get(decision, (decision.upper(), FG))
        try:
            when = datetime.fromisoformat(e["ts"]).astimezone().strftime("%H:%M:%S")
        except Exception:
            when = "--:--:--"
        line = f"[{when}] {word} - {name} ({risk}) - {e.get('detail', '')}"
        self._append(self.changes, line + "\n", decision)
        self._append(self.recent, f"{when[:5]}  ", "muted")
        self._append(self.recent, f"{word.split(' ')[0]}  ", decision)
        self._append(self.recent, f"{name}\n")
        self.activity.note("system change: " + line.split("] ", 1)[1])
        if self.drawer.state() == "withdrawn":
            self.unseen += 1
            self.badge.configure(text=str(self.unseen), bg=AMBER)

    # --- shutdown --------------------------------------------------------------

    def close(self) -> None:
        if self.assistant is not None:
            self.assistant.stop()
        self.orb.stop()
        from ..security import audit_log
        if self._listener in audit_log.listeners:
            audit_log.listeners.remove(self._listener)
        sys.stdout, sys.stderr = self._stdout, self._stderr
        self.root.destroy()


def run_app() -> int:
    try:
        import tkinter as tk
    except Exception as e:      # a Python built without Tk
        print(f"The window needs Tkinter, which isn't available: {e}")
        return 1
    try:    # crisp text on scaled displays instead of Windows' blurry upscale
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    CipherWindow(root)
    root.mainloop()
    return 0
