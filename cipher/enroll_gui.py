"""Pop-up setup window: PIN, voiceprint, encryption passphrase.

Exists because the owner could not enter a PIN in the terminal (getpass hides
input and some terminals never deliver it). tkinter is in the standard
library, so this needs nothing extra. Recording runs on a worker thread and
reports back through root.after, so the window never freezes.
Rebuilt 2026-10-07 from the Phase 1 notes.
"""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from .config import Config
from .security.audit_log import AuditLog
from .security.identity import Identity

SAMPLES, MIN_SAMPLES, SECONDS = 5, 3, 4.0


def main() -> int:
    root = tk.Tk()
    root.title("CIPHER setup")
    root.resizable(False, False)
    frm = ttk.Frame(root, padding=16)
    frm.grid()
    status = tk.StringVar(value="Set a PIN first - it protects destructive actions.")
    samples: list = []

    # --- 1. PIN -----------------------------------------------------------
    ttk.Label(frm, text="1. Second-factor PIN", font=("", 11, "bold")).grid(sticky="w")
    pin, pin2 = tk.StringVar(), tk.StringVar()
    e1 = ttk.Entry(frm, textvariable=pin, show="*", width=24)
    e2 = ttk.Entry(frm, textvariable=pin2, show="*", width=24)
    ttk.Label(frm, text="PIN").grid(sticky="w")
    e1.grid(sticky="w")
    ttk.Label(frm, text="Repeat").grid(sticky="w")
    e2.grid(sticky="w")

    def toggle():
        ch = "" if e1.cget("show") else "*"
        e1.config(show=ch)
        e2.config(show=ch)

    ttk.Checkbutton(frm, text="show", command=toggle).grid(sticky="w")

    def save_pin():
        if len(pin.get()) < 4:
            status.set("PIN must be at least 4 characters.")
        elif pin.get() != pin2.get():
            status.set("The two PINs don't match.")
        else:
            Identity().enroll_pin(pin.get())
            AuditLog().record("user", "enroll_pin", "second-factor PIN set (gui)",
                              "authorized")
            pin.set("")
            pin2.set("")
            status.set("PIN saved. Now record your voice.")

    ttk.Button(frm, text="Save PIN", command=save_pin).grid(sticky="w", pady=(4, 12))

    # --- 2. voiceprint ----------------------------------------------------
    ttk.Label(frm, text="2. Owner voiceprint", font=("", 11, "bold")).grid(sticky="w")
    ttk.Label(frm, text=f"Speak a sentence or two each time (~{SECONDS:.0f}s).").grid(sticky="w")
    rec_btn = ttk.Button(frm, text=f"Record a sample (0/{SAMPLES})")
    rec_btn.grid(sticky="w")

    def record():
        rec_btn.state(["disabled"])
        status.set("Recording - speak now...")

        def work():
            try:
                import numpy as np
                import sounddevice as sd
                a = sd.rec(int(SECONDS * 16000), samplerate=16000, channels=1,
                           dtype="float32")
                sd.wait()
                samples.append(np.squeeze(a))
                msg = f"Sample {len(samples)} recorded."
            except Exception as e:
                msg = f"Recording failed: {e}"

            def done():
                status.set(msg)
                rec_btn.config(text=f"Record a sample ({len(samples)}/{SAMPLES})")
                if len(samples) < SAMPLES:
                    rec_btn.state(["!disabled"])
            root.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    rec_btn.config(command=record)

    def save_voice():
        if len(samples) < MIN_SAMPLES:
            status.set(f"Record at least {MIN_SAMPLES} samples first.")
            return
        status.set("Building the voiceprint...")

        def work():
            try:
                from .voice.speaker_id import SpeakerVerifier
                cfg = Config.load()
                SpeakerVerifier(threshold=cfg.voice_threshold).enroll(samples)
                AuditLog().record("user", "voice_enroll",
                                  f"voiceprint enrolled from {len(samples)} samples (gui)",
                                  "authorized")
                msg = "Voiceprint saved - the owner voice lock is ON."
            except Exception as e:
                msg = f"Couldn't build the voiceprint: {e}"
            root.after(0, lambda: status.set(msg))

        threading.Thread(target=work, daemon=True).start()

    ttk.Button(frm, text="Save voiceprint", command=save_voice).grid(sticky="w", pady=(4, 12))

    # --- 3. encryption (optional) ----------------------------------------
    ttk.Label(frm, text="3. Encryption passphrase (optional)",
              font=("", 11, "bold")).grid(sticky="w")
    pw = tk.StringVar()
    ttk.Entry(frm, textvariable=pw, show="*", width=32).grid(sticky="w")

    def save_pw():
        from .security import vault
        try:
            vault.init(pw.get())
            status.set("Passphrase set. 'python -m cipher lock' encrypts your data.")
        except (ValueError, RuntimeError) as e:
            status.set(str(e))
        pw.set("")

    ttk.Button(frm, text="Set passphrase", command=save_pw).grid(sticky="w", pady=(4, 12))

    ttk.Label(frm, textvariable=status, foreground="#1f6feb", wraplength=320).grid(sticky="w")
    ttk.Button(frm, text="Done", command=root.destroy).grid(sticky="e", pady=(8, 0))
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
