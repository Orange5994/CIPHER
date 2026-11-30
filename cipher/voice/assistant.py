from __future__ import annotations

import logging
import re
import time
from datetime import date

from ..config import DATA_DIR, Config
from ..control.controller import Controller
from ..security.audit_log import AuditLog
from ..security.identity import Identity
from .stt import Transcriber
from .vad import VoiceActivityDetector
from .wakeword import WakeWord

timing = logging.getLogger("cipher.timing")


def _timing_log() -> None:
    if timing.handlers:
        return
    folder = DATA_DIR / "activity"
    folder.mkdir(parents=True, exist_ok=True)
    h = logging.FileHandler(folder / f"timing-{date.today()}.log", encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    timing.addHandler(h)
    timing.setLevel(logging.INFO)
    timing.propagate = False


_GREETING = {"hi", "hey", "hello", "heya", "yo", "how", "is", "it", "are", "you",
             "hows", "whats", "what", "up", "good", "morning", "evening",
             "afternoon", "there", "ok", "okay", "so", "well", "doing", "going",
             "today", "buddy", "the", "a"}

_DORMANT = ("go to sleep", "stand down", "never mind", "that's all", "thats all",
            "goodbye", "good bye", "that is all", "go quiet")

_STOP = ("stop listening", "shut yourself down", "exit cipher", "quit cipher",
         "terminate", "power off yourself")

_DICTATE_START = ("take a note", "start typing", "start dictation", "take dictation",
                  "type this", "write this down", "write this")
_DICTATE_STOP = ("stop typing", "stop dictation", "end note", "done typing",
                 "stop writing", "that's the note")

_HALLUCINATIONS = (
    "thanks for watching",
    "thank you for watching",
    "see you next time",
    "see you later",
    "subscribe",
    "like and subscribe",
    "bye bye",
)


_TRAILING = {
    "the", "a", "an", "to", "about", "for", "of", "in", "on", "at", "with",
    "and", "or", "but", "so", "because", "that", "my", "your", "is", "are",
    "was", "want", "wanted", "i", "me", "like", "um", "uh", "if", "from",
    "into", "can", "could", "would", "should", "will", "open", "search",
    "research", "please", "this", "these", "some", "any", "what", "which",
    "और", "कि", "के", "का", "की", "में", "से", "को", "पर", "तो", "या",
}


def _unfinished(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    if t.endswith(("...", "…", ",", "-", "—")):
        return True
    last = t.rstrip(".!?।").split()[-1].lower().strip("\"'") if t.rstrip(".!?।") else ""
    return last in _TRAILING


def _is_hallucination(text: str) -> bool:
    low = text.lower().strip().strip(".!?,")
    if not low or low == "you":
        return True
    if re.match(r"(closed )?(captions?|captioning|subtitles?|transcription)"
                r"( \w+)? by\b", low):
        return True
    words = "".join(ch if ch.isalnum() or ch == "'" else " " for ch in low).split()
    grams = [tuple(words[i:i + 5]) for i in range(len(words) - 4)]
    if len(grams) != len(set(grams)):
        return True
    rest = low
    for p in _HALLUCINATIONS:
        rest = rest.replace(p, " ")
    if rest != low and len("".join(ch for ch in rest if ch.isalnum())) < 5:
        return True
    words = low.replace(",", " ").split()
    return len(words) >= 3 and len(set(words)) == 1


class Assistant:
    def __init__(
        self,
        config: Config | None = None,
        speak: bool = True,
        require_owner: bool = True,
        verbose: bool = True,
    ) -> None:
        import threading

        self.cfg = config or Config.load()
        self.verbose = verbose
        self._running = False

        self.audit = AuditLog()
        self.on_event = None
        self.confirm_fn = self._confirm_console
        self.pin_fn = self._pin_console
        self.identity = Identity()
        self.controller = Controller(self.cfg, self.audit, self.identity)
        self.wake = WakeWord(self.cfg.wake_word)

        self._speaking = threading.Event()
        self._interrupt = threading.Event()
        self.vad = VoiceActivityDetector(
            device=self.cfg.input_device,
            silence_ms=self.cfg.vad_silence_ms,
            preroll_ms=getattr(self.cfg, "vad_preroll_ms", 400),
            min_voiced_ms=getattr(self.cfg, "vad_min_voiced_ms", 200),
            gate=self._speaking.is_set,
            barge_factor=getattr(self.cfg, "barge_in_factor", 0.0),
            on_barge=self._barge,
            end_check=self._turn_done,
            hold_ms=getattr(self.cfg, "vad_hold_ms", 2000),
        )
        self._heard = (0, "")
        self._t_heard = 0.0
        _timing_log()

        self.stt = None
        self.tts = None
        self.verifier = None
        self._ready_lock = threading.Lock()
        self._notes: dict[str, list[str]] = {}
        stt_thread = threading.Thread(target=self._load_stt, args=(self._notes,))
        tts_thread = threading.Thread(target=self._load_tts, args=(self._notes, speak))

        def lock_after_voice() -> None:
            tts_thread.join()
            self._load_voice_lock(self._notes, require_owner)

        lock_thread = threading.Thread(target=lock_after_voice)
        self._loading = {"stt": stt_thread, "tts": tts_thread, "lock": lock_thread}
        print(f"Loading speech-to-text ('{self.cfg.stt_model}'), speech and the "
              f"voice lock ...")
        voice_loads = [tts_thread, lock_thread]
        for w in (stt_thread, *voice_loads):
            w.start()
        self._preload_brain_quietly()
        self._ready("stt")

        if getattr(self.cfg, "use_chat_llm", True):
            def chat_after_voice() -> None:
                for w in voice_loads:
                    w.join()
                self._preload_chat()

            threading.Thread(target=chat_after_voice, daemon=True).start()

        threading.Thread(target=self._learn_books, daemon=True).start()

    def _learn_books(self) -> None:
        try:
            from ..config import DATA_DIR
            from ..knowledge.library import Library
            new = Library().sync_folder(DATA_DIR / "books")
        except Exception as e:
            print(f"  (couldn't read the books folder: {e})")
            return
        if new:
            print(f"Learned {len(new)} new book(s): {', '.join(new)}")
        from .. import chat
        chat._library_context("warm up")


    def _load_stt(self, notes: dict) -> None:
        out = []
        try:
            name = self.cfg.wake_word.capitalize()
            from ..control.actions import KNOWN_APPS
            apps = ", ".join(sorted({k.title() for k in KNOWN_APPS if " " not in k})[:14])
            self.stt = Transcriber(
                self.cfg.stt_model,
                languages=getattr(self.cfg, "stt_languages", ["en"]),
                hotwords=name,
                initial_prompt=(
                    f"The user gives short commands to a voice assistant named {name}. "
                    f"Commands look like: open Notepad, open Google Chrome, "
                    f"what time is it, take a screenshot, turn the volume up, "
                    f"lock the screen, list the files in a folder. "
                    f"App names include: {apps}."
                ),
                device=self.cfg.stt_device,
            )
            out.append(f"  speech-to-text on the "
                       f"{'GPU' if self.stt.device == 'cuda' else 'CPU'}")
            if self.stt.gpu_error:
                out.append(f"  (GPU not used: {self.stt.gpu_error})")
            if self.stt.device != "cuda":
                import numpy as np
                self.stt.transcribe_audio(np.zeros(16_000, dtype="float32"))
        except Exception as e:
            out.append(f"  (speech-to-text unavailable: {e})")
        notes["stt"] = out

    def _load_tts(self, notes: dict, speak: bool) -> None:
        out = []
        if speak:
            try:
                from .tts import Speaker
                self.tts = Speaker(self.cfg.tts_voice,
                                   hindi=getattr(self.cfg, "tts_voice_hi", ""))
            except Exception as e:
                out.append(f"(TTS unavailable: {e})")
        notes["tts"] = out

    def _load_voice_lock(self, notes: dict, require_owner: bool) -> None:
        out = []
        if require_owner:
            try:
                import numpy as np
                from .speaker_id import SpeakerVerifier
                sv = SpeakerVerifier(threshold=self.cfg.voice_threshold)
                if sv.is_enrolled():
                    sv.verify(np.zeros(16_000, dtype="float32"))
                    self.verifier = sv
            except Exception as e:
                out.append(f"(Speaker verification unavailable: {e})")
        notes["lock"] = out

    def _preload_chat(self) -> None:
        try:
            from .. import chat
            from ..chat import server
            if chat.is_available():
                server.start(self.cfg)
                from .. import agent
                agent.warm(self.cfg)
        except Exception as e:
            if self.verbose:
                print(f"  (warm-up skipped for conversation: {e})")

    def _preload_brain(self) -> None:
        if not self.cfg.use_brain_router:
            return
        from ..control import brain_router
        brain_router.parse("warm up the brain")

    def _preload_brain_quietly(self) -> None:
        try:
            self._preload_brain()
        except Exception as e:
            if self.verbose:
                print(f"  (warm-up skipped for intent brain: {e})")

    def _ready(self, key: str) -> None:
        lock = getattr(self, "_ready_lock", None)
        if lock is None:
            return
        with lock:
            w = getattr(self, "_loading", {}).pop(key, None)
            if w is None:
                return
            w.join()
            for line in self._notes.get(key, []):
                print(line)


    def _greeting(self) -> str:
        import random
        from datetime import datetime

        hour = datetime.now().hour
        if 5 <= hour < 12:
            part = "Good morning"
        elif 12 <= hour < 17:
            part = "Good afternoon"
        else:
            part = "Good evening"
        title = self.cfg.owner_title.strip()
        who = f", {title}" if title else ""
        tail = random.choice([
            "How's it going?", "What can I do for you?",
            "I'm listening.", "Ready when you are.",
        ])
        return f"{part}{who}. {tail}"

    def _greet(self) -> None:
        import threading

        def work() -> None:
            try:
                self._ready("tts")
                self._say(self._greeting())
            except Exception as e:
                if self.verbose:
                    print(f"  (greeting skipped: {e})")

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _spoken(text: str, limit: int = 110, summarize: bool = True) -> str:
        text = " ".join(text.split())
        if len(text) <= limit:
            return text
        if summarize:
            head = text.find(": ")
            if 20 < head < limit:
                return text[:head]
        cut = text[:limit]
        for sep in (". ", "; ", ", "):
            i = cut.rfind(sep)
            if i > 60:
                return cut[:i + 1]
        return cut.rsplit(" ", 1)[0] + "..."

    def _say(self, text: str, speak: str | None = None,
             limit: int = 110, summarize: bool = True) -> None:
        print(f"[{self.cfg.assistant_name}] {text}")
        self._event("said", text)
        text = self._spoken(speak if speak is not None else text,
                            limit=limit, summarize=summarize)
        self._ready("tts")
        if self.tts:
            self._event("state", "speaking")
            speaking = getattr(self, "_speaking", None)
            stop = getattr(self, "_interrupt", None)
            if stop is not None and self._running:
                stop.clear()
            if speaking is not None:
                speaking.set()
            try:
                self.tts.say(text, stop_event=stop)
            except Exception:
                pass
            finally:
                if speaking is not None:
                    speaking.clear()
        self._event("state", "listening")

    def _turn_done(self, audio) -> bool:
        try:
            text = self.stt.transcribe_audio(audio)
        except Exception:
            return True
        self._heard = (len(audio), text)
        return not _unfinished(text)

    def stop(self) -> None:
        self._running = False
        self._interrupt.set()
        self.vad.halt.set()

    def _barge(self) -> None:
        self._interrupt.set()
        print("  (interrupted - listening)")
        self._event("state", "listening")

    def _event(self, kind: str, payload: str = "") -> None:
        handler = getattr(self, "on_event", None)
        if handler is None:
            return
        try:
            handler(kind, payload)
        except Exception:
            pass

    @staticmethod
    def _contains(low: str, phrases) -> bool:
        return any(p in low for p in phrases)

    def _is_owner(self, audio, where: str) -> bool:
        self._ready("lock")
        if not self.verifier:
            return True
        ok, score = self.verifier.verify(audio)
        if not ok:
            print(f"  [ignored {where}: not the owner (score={score:.2f}, "
                  f"threshold={self.verifier.threshold:.2f})]")
            self.audit.record("unknown", "voice_command",
                              f"{where} rejected, score={score:.2f}", "denied_not_owner")
            self._say("Sorry, I didn't recognise your voice.")
        return ok


    def run(self) -> None:
        import threading

        self._running = True
        self.vad.halt.clear()
        self.active = False
        self.dictating = False
        timeout = self.cfg.conversation_timeout

        w = getattr(self, "_loading", {}).get("lock")
        if w is not None and w.is_alive():
            lock = "still loading (ready before your first command)"
        else:
            self._ready("lock")
            lock = "ON" if self.verifier else "OFF (run: python -m cipher voice-enroll)"
        print(f"Owner voice lock: {lock}")
        if self.stt is None:
            print("Speech-to-text did not load - nothing can be heard. "
                  "See the message above.")
            return

        self._greet()
        self.active = True
        last = time.monotonic()
        print(f"Listening - no need to say '{self.cfg.wake_word}' first. "
              f"After {timeout:.0f}s of quiet it goes back to needing the name.")
        print("(Ctrl+C to stop.)\n")
        self._event("state", "listening")

        gen = self.vad.utterances()
        try:
            for utt in gen:
                if not self._running:
                    break
                n, text = getattr(self, "_heard", (0, ""))
                t0 = time.monotonic()
                if n != len(utt):
                    text = self.stt.transcribe_audio(utt)
                self._t_heard = time.monotonic()
                timing.info("heard %.1fs of speech | transcribing %.2fs%s | %r",
                            len(utt) / 16000, self._t_heard - t0,
                            "" if n != len(utt) else " (done during the pause)",
                            (text or "")[:60])
                if not text or _is_hallucination(text):
                    continue
                if self.verbose:
                    print(f"  heard: {text!r}")
                self._event("heard", text)

                woke, cmd = self.wake.detect(text)
                now = time.monotonic()
                in_session = self.active and timeout > 0 and (now - last) <= timeout
                if not woke and not in_session:
                    if self.active and (now - last) > timeout:
                        self.active = False
                        self.dictating = False
                        if self.verbose:
                            print("  (conversation timed out - say my name)")
                        self._event("note", f"say '{self.cfg.wake_word}' first - "
                                    "I stopped listening after the quiet")
                    continue
                if not self._is_owner(utt, "command"):
                    continue

                self.active = True
                phrase = cmd if woke else text
                if not phrase.strip(" .,!?"):
                    self._say("Yes?")
                    last = time.monotonic()
                    continue

                self._event("state", "thinking")
                self._dispatch(phrase)
                self._event("state", "listening")
                if not self._running:
                    break
                last = time.monotonic()
        finally:
            if hasattr(gen, "close"):
                gen.close()
            self._event("state", "idle")

    def _dispatch(self, phrase: str) -> None:
        low = phrase.lower().strip().strip(".!?")

        if self._contains(low, _STOP):
            self._say("Shutting down. Goodbye.")
            self._running = False
            return
        if low in ("sleep",) or self._contains(low, _DORMANT):
            self._say("Okay, going quiet. Say my name when you need me.")
            self.active = False
            self.dictating = False
            try:
                from .. import chat
                chat.reset()
            except Exception:
                pass
            return

        if self.dictating:
            if self._contains(low, _DICTATE_STOP):
                self.dictating = False
                self._say("Stopped typing.")
                return
            from ..control import actions
            actions.type_text(phrase + " ")
            return
        if self._contains(low, _DICTATE_START):
            from ..security.permissions import Action, Risk
            try:
                ok = self.controller._authorize(
                    Action("type_text", "Type everything I say into the active "
                           "window until 'stop typing'", Risk.MEDIUM),
                    getattr(self, "confirm_fn", None) or self._confirm_console,
                    getattr(self, "pin_fn", None) or self._pin_console)
            except Exception as e:
                self._say(str(e))
                return
            if ok:
                self.dictating = True
                self._say("Typing. Say 'stop typing' when you're done.")
            return

        res = self.controller.execute(
            phrase,
            getattr(self, "confirm_fn", None) or self._confirm_console,
            getattr(self, "pin_fn", None) or self._pin_console,
            chat_fn=self._speak_chat_stream)
        timing.info("turn done (%s) %.2fs after you finished",
                    res.kind, time.monotonic() - self._t_heard)
        if res.kind == "chat":
            return
        if not res.handled:
            words = set(low.replace(",", " ").replace("'", "").split())
            if words and words <= _GREETING:
                self._say(self._greeting())
                return
            self._say(f"I didn't get that - can you say it again? "
                      f"(heard: {phrase!r})",
                      speak="Sorry, I didn't get that. Can you say it again?")
            return
        self._say(res.message, limit=int(getattr(self.cfg, "chat_reply_chars", 160)))

    def _speak_chat_stream(self, phrase: str) -> str | None:
        from .. import chat
        timing.info("planner/routing done %.2fs after you finished - chat starts",
                    time.monotonic() - self._t_heard)
        stream = chat.reply_stream(phrase, self.cfg)
        if stream is None:
            return None
        stop = getattr(self, "_interrupt", None)
        if stop is not None and self._running:
            stop.clear()
        self._event("state", "speaking")
        said = False

        def shown():
            nonlocal said
            for sentence in stream:
                print((f"[{self.cfg.assistant_name}] " if not said else " ") + sentence,
                      end="", flush=True)
                said = True
                yield sentence

        self._ready("tts")
        if self.tts is None:
            out = " ".join(shown())
        else:
            speaking = getattr(self, "_speaking", None)
            if speaking is not None:
                speaking.set()
            try:
                out = self.tts.say_stream(shown(), stop_event=stop)
            finally:
                if speaking is not None:
                    speaking.clear()
        if said:
            print()
        if out:
            self._event("said", out)
        self._event("state", "listening")
        return out or None


    def _confirm_console(self, prompt: str) -> bool:
        print(f"\n  {prompt}")
        return input("  Type 'yes' to confirm: ").strip().lower() in ("y", "yes")

    def _pin_console(self, prompt: str) -> bool:
        import getpass
        print(f"  {prompt}")
        return self.identity.verify_pin(getpass.getpass("  Enter PIN: "))
