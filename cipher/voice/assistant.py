"""The always-listening assistant loop.

    mic --> VAD (segment speech) --> Whisper (transcribe)
        --> wake word / conversation window --> owner voice lock
        --> controller (router -> planner -> brain -> chat) --> guard --> act
        --> speak the result (Piper)

Rebuilt 2026-10-07. Startup ordering, the greeting, _say/_spoken, the
hallucination filter, the self-hearing gate and the open-on-start window are
the recovered originals; the core of run(), _dispatch and _speak_chat_stream
were lost and are rewritten from the project notes.
"""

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

# Where the time goes in a voice turn (2026-10-31): transcription, routing,
# model vs voice per sentence, and how loud a talk-over was against the bar.
# Local file only, next to the activity log.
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


# Words that are just conversational filler around a wake/greeting.
_GREETING = {"hi", "hey", "hello", "heya", "yo", "how", "is", "it", "are", "you",
             "hows", "whats", "what", "up", "good", "morning", "evening",
             "afternoon", "there", "ok", "okay", "so", "well", "doing", "going",
             "today", "buddy", "the", "a"}

# Leave the active conversation but keep CIPHER running (must say the name again).
_DORMANT = ("go to sleep", "stand down", "never mind", "that's all", "thats all",
            "goodbye", "good bye", "that is all", "go quiet")

# End the program. Deliberately NOT "shut down"/"power down": those are the
# power action, and confusing the two would be a bad way to find out.
_STOP = ("stop listening", "shut yourself down", "exit cipher", "quit cipher",
         "terminate", "power off yourself")

_DICTATE_START = ("take a note", "start typing", "start dictation", "take dictation",
                  "type this", "write this down", "write this")
_DICTATE_STOP = ("stop typing", "stop dictation", "end note", "done typing",
                 "stop writing", "that's the note")

# Whisper does not return an empty string for noise - it returns fluent caption
# filler, because that is what the end of a video sounds like in its training
# data. The VAD's min_voiced gate stops most of these segments ever being
# transcribed; this is the second layer, for noise loud enough to pass it.
# Every phrase below was taken from CIPHER's own activity log on 2026-09-16,
# where they were logged as things the owner had said.
_HALLUCINATIONS = (
    "thanks for watching",
    "thank you for watching",
    "see you next time",
    "see you later",
    "subscribe",
    "like and subscribe",
    "bye bye",
)


# Words a finished sentence does not end on. Taken from the owner's cut-off
# turns on 2026-10-25: "Do you want to...", "research the...", "I cannot open",
# "I just wanted to research about the".
_TRAILING = {
    "the", "a", "an", "to", "about", "for", "of", "in", "on", "at", "with",
    "and", "or", "but", "so", "because", "that", "my", "your", "is", "are",
    "was", "want", "wanted", "i", "me", "like", "um", "uh", "if", "from",
    "into", "can", "could", "would", "should", "will", "open", "search",
    "research", "please", "this", "these", "some", "any", "what", "which",
    # Hindi joiners: a sentence does not end on these either.
    "और", "कि", "के", "का", "की", "में", "से", "को", "पर", "तो", "या",
}


def _unfinished(text: str) -> bool:
    """Does this sound like the owner stopped mid-sentence?"""
    t = text.strip()
    if not t:
        return False
    if t.endswith(("...", "…", ",", "-", "—")):    # Whisper marks trailing off
        return True
    last = t.rstrip(".!?।").split()[-1].lower().strip("\"'") if t.rstrip(".!?।") else ""
    return last in _TRAILING


def _is_hallucination(text: str) -> bool:
    """True if this looks like Whisper's filler rather than something said.

    Deliberately narrow. It matches only when the filler is essentially the
    WHOLE utterance, so a real command that happens to contain one of these
    phrases still gets through - "thanks for watching the log for me" is 34
    characters of real instruction, not a caption.
    """
    low = text.lower().strip().strip(".!?,")
    if not low or low == "you":   # large-v3-turbo's answer to pure noise
        return True
    # Caption credits: "Closed Captioning by Kris Brandhagen." (2026-10-25 log).
    # The name changes every time, so match the credit, not the phrase.
    if re.match(r"(closed )?(captions?|captioning|subtitles?|transcription)"
                r"( \w+)? by\b", low):
        return True
    # Whisper's looping fault: "the user gives short commands to the user, the
    # user gives short commands..." or "X, and X". People do not say the same
    # 5-word run twice in one breath; Whisper does, all the time.
    words = "".join(ch if ch.isalnum() or ch == "'" else " " for ch in low).split()
    grams = [tuple(words[i:i + 5]) for i in range(len(words) - 4)]
    if len(grams) != len(set(grams)):
        return True
    # Strip every known filler phrase and see whether anything is left. Real
    # speech leaves words behind; a caption outro is nothing BUT these, often
    # two of them run together ("thanks for watching, see you next time").
    rest = low
    for p in _HALLUCINATIONS:
        rest = rest.replace(p, " ")
    if rest != low and len("".join(ch for ch in rest if ch.isalnum())) < 5:
        return True
    # "Playlist, Playlist, Playlist." - one short word repeated is a decode
    # that ran away, never a command.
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
        # Optional UI hook: on_event(kind, payload) for "state" changes
        # ("idle"/"listening"/"thinking"/"speaking"), "heard" text and "said"
        # replies. None means nothing is attached and the console path is
        # untouched - see cipher/ui/app.py.
        self.on_event = None
        # Where the guard asks its questions. A window swaps these for dialogs;
        # the guard itself is unchanged, so MEDIUM still confirms and HIGH
        # still needs the PIN - typed either way, never spoken.
        self.confirm_fn = self._confirm_console
        self.pin_fn = self._pin_console
        self.identity = Identity()
        self.controller = Controller(self.cfg, self.audit, self.identity)
        self.wake = WakeWord(self.cfg.wake_word)

        # Set while CIPHER is speaking, so the microphone ignores its own voice.
        # The greeting is spoken with the microphone ALREADY OPEN, and every
        # reply always was, so this is what keeps it from transcribing itself.
        self._speaking = threading.Event()
        # Set to cut a spoken reply off mid-sentence: by the VAD when the owner
        # talks over CIPHER (barge-in). Playback polls it between buffers.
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
        self._heard = (0, "")      # (len of audio, transcript) from _turn_done
        self._t_heard = 0.0        # when the owner's last utterance was ready
        _timing_log()

        # STARTUP. These models used to be built one after another, and the
        # wait was the sum of all of them: 7.8s for the transcriber (CUDA init
        # dominates), 3.3s for Piper, 2.6s for the voice lock - 14.2s of
        # silence before the greeting. Now only the transcriber is waited for;
        # Piper then the voice lock load behind it, one after another (side by
        # side they stretched each other from ~4.5s and ~5.7s to ~9s each).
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
        # The intent brain is small (0.4s), so it loads here on the main thread.
        self._preload_brain_quietly()
        # Wait ONLY for the transcriber - without it nothing can be heard at
        # all. Piper is collected by `_say`, the voice lock by `_is_owner`.
        self._ready("stt")

        # The chat model is a separate PROCESS loading 2.7 GB onto the same 6 GB
        # GPU, about 9s. It waits for Piper and the voice lock first: started
        # alongside them it stretched their load from ~5s to ~15s, which is
        # time the owner CAN already talk but cannot be answered out loud.
        if getattr(self.cfg, "use_chat_llm", True):
            def chat_after_voice() -> None:
                for w in voice_loads:
                    w.join()
                self._preload_chat()

            threading.Thread(target=chat_after_voice, daemon=True).start()

        # Books dropped into data/books/ are learned in the background - CPU
        # only, so it never competes with Whisper or the chat model for VRAM.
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
        # Build the search index now, not during the first question (~3 s).
        from .. import chat
        chat._library_context("warm up")

    # --- startup workers ----------------------------------------------------
    #
    # Each builds ONE model and warms it in the same thread, so the cost of the
    # first real command is paid here too. They never touch shared state beyond
    # their own attribute and their own key in `notes`. Threads must not print:
    # their output would interleave mid-word, and the window tees this stream.

    def _load_stt(self, notes: dict) -> None:
        out = []
        try:
            # Bias the transcriber toward the vocabulary this assistant actually
            # hears. Whisper writes the nearest thing it knows, so without this
            # "open Google Chrome" comes back as "Open Ghoul Chrome" and the app
            # name is lost before any routing happens.
            # Sentence case on purpose: assistant_name is "CIPHER" for display,
            # but feeding all-caps into the prompt biases Whisper toward
            # all-caps transcripts, which dictation would reproduce verbatim.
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
                # The GPU path already proved itself with an encode while
                # loading; the CPU path has not, so warm it here.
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
            except Exception as e:  # missing voice model, no audio out, etc.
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
                    # 2.0s cold, 0.02s warm - and cold would otherwise land on
                    # the first thing the owner says.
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
        """Load the intent model now rather than during the first command."""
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
        """Block until the `key` model has finished loading, once.

        Startup only waits for the transcriber. This is where anything deferred
        is collected - calling it when a model is already loaded costs nothing,
        so callers can use it freely rather than having to know what startup
        happened to wait for.
        """
        # Locked: the greeting waits for the voice on its own thread while the
        # loop may ask for the same thing. Without this, whichever thread
        # popped the entry second would sail past while the model was still
        # loading and find the attribute still None.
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

    # --- helpers ------------------------------------------------------------

    def _greeting(self) -> str:
        """A short, time-aware welcome - what an assistant says when it wakes."""
        import random
        from datetime import datetime

        hour = datetime.now().hour
        if 5 <= hour < 12:
            part = "Good morning"
        elif 12 <= hour < 17:
            part = "Good afternoon"
        else:
            part = "Good evening"          # spoken at night, still the natural form
        title = self.cfg.owner_title.strip()
        who = f", {title}" if title else ""
        tail = random.choice([
            "How's it going?", "What can I do for you?",
            "I'm listening.", "Ready when you are.",
        ])
        return f"{part}{who}. {tail}"

    def _greet(self) -> None:
        """Speak the welcome without holding up the microphone.

        Deliberately fire-and-forget: if Piper never loads, the greeting is
        simply never spoken and the loop is already listening regardless.
        """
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
        """Trim a reply down to what is worth SAYING out loud.

        Printing a 12-item directory listing is useful; reading all twelve
        aloud means sitting through ten seconds of speech before you can talk
        again. The full text still goes to the screen.
        """
        text = " ".join(text.split())
        if len(text) <= limit:
            return text
        # Most long replies are "<summary>: <long list>". Saying just the
        # summary is what a person would do - "12 items in ...\\brain" rather
        # than reading twelve filenames. ": " needs the space, so the colon in
        # "1:44 AM" or "C:/temp" never triggers it.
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
        # Startup does not wait for Piper, so collect it here. Once loaded
        # this costs nothing, which is why callers need not know the difference.
        self._ready("tts")
        if self.tts:
            self._event("state", "speaking")
            # Hold the microphone shut for as long as this is playing, or
            # CIPHER hears itself and answers its own reply.
            speaking = getattr(self, "_speaking", None)
            stop = getattr(self, "_interrupt", None)
            if stop is not None and self._running:
                stop.clear()            # never undo a stop() that is in flight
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
        """Has the owner finished, or only paused? (asked by the VAD)"""
        try:
            text = self.stt.transcribe_audio(audio)
        except Exception:
            return True
        self._heard = (len(audio), text)
        return not _unfinished(text)

    def stop(self) -> None:
        """Stop NOW, from any thread (the window's stop button): cut off any
        speech, stop waiting for the microphone, and let run() return - which
        closes the mic. Used to set _running only, which run() checks after the
        next utterance, so in a quiet room the button never took effect."""
        self._running = False
        self._interrupt.set()
        self.vad.halt.set()

    def _barge(self) -> None:
        """The owner talked over CIPHER: stop speaking, listen. (audio thread)"""
        self._interrupt.set()
        print("  (interrupted - listening)")
        self._event("state", "listening")

    def _event(self, kind: str, payload: str = "") -> None:
        """Tell an attached UI what just happened.

        A broken view must never break the loop: the voice assistant is the
        product, the window is only a picture of it.
        """
        # getattr, not self.on_event: tests/test_voice_sim.py builds an
        # Assistant with __new__ to avoid opening a mic, so __init__ never ran
        # and these attributes may not exist.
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
        # Startup does not wait for the voice lock, so collect it here. By the
        # time anyone has finished speaking a phrase it has long since loaded,
        # which is exactly why waiting for it at startup was wasted time.
        self._ready("lock")
        if not self.verifier:
            return True
        ok, score = self.verifier.verify(audio)
        if not ok:
            print(f"  [ignored {where}: not the owner (score={score:.2f}, "
                  f"threshold={self.verifier.threshold:.2f})]")
            self.audit.record("unknown", "voice_command",
                              f"{where} rejected, score={score:.2f}", "denied_not_owner")
            # Say something. Silent rejection is indistinguishable from a dead
            # microphone, which is exactly how this looked when the threshold
            # was too strict and every command was being dropped.
            self._say("Sorry, I didn't recognise your voice.")
        return ok

    # --- the loop -----------------------------------------------------------

    def run(self) -> None:
        import threading

        self._running = True
        self.vad.halt.clear()
        self.active = False        # in an ongoing conversation?
        self.dictating = False     # typing what is heard?
        timeout = self.cfg.conversation_timeout

        # Report the lock without WAITING for it - blocking here would hand back
        # the startup time that deferring it just saved.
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

        # Keep the spoken greeting SHORT, and speak it on its OWN THREAD so the
        # microphone opens first. That is only safe because `_say` holds the
        # mic shut while it plays.
        self._greet()
        # The greeting ASKS SOMETHING ("How's it going?"), so the conversation
        # window has to be open before it is spoken - otherwise CIPHER poses a
        # question and then ignores the answer because it did not carry the
        # wake word (2026-09-28: greeting at 13:26:08, answered at 13:26:55,
        # dropped in silence). The voiceprint still decides who, and the guard
        # still confirms every action - this changes when CIPHER listens, not
        # what it allows.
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
                # Usually already transcribed by _turn_done while it decided
                # the owner had finished - no second pass, no extra wait.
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
                    # Need the name unless we're mid-conversation.
                    if self.active and (now - last) > timeout:
                        self.active = False
                        self.dictating = False
                        if self.verbose:
                            print("  (conversation timed out - say my name)")
                        # Shown, not just printed: on 2026-10-31 two questions
                        # after a 10-minute pause got no answer and no sign why.
                        self._event("note", f"say '{self.cfg.wake_word}' first - "
                                    "I stopped listening after the quiet")
                    continue
                if not self._is_owner(utt, "command"):
                    continue

                self.active = True
                phrase = cmd if woke else text  # if woken, name already stripped
                if not phrase.strip(" .,!?"):
                    self._say("Yes?")
                    last = time.monotonic()
                    continue

                self._event("state", "thinking")
                self._dispatch(phrase)
                self._event("state", "listening")
                if not self._running:
                    break
                # The window counts from the END of the reply, not from when
                # the owner started speaking, or a long answer eats into it.
                last = time.monotonic()
        finally:
            # A generator holds the microphone open; close it even on Ctrl+C.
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
                chat.reset()          # a new conversation next time
            except Exception:
                pass
            return

        # Dictation: what is heard is TYPED, verbatim, until told to stop.
        if self.dictating:
            if self._contains(low, _DICTATE_STOP):
                self.dictating = False
                self._say("Stopped typing.")
                return
            from ..control import actions
            actions.type_text(phrase + " ")
            return
        if self._contains(low, _DICTATE_START):
            # Authorized ONCE through the guard as type_text (MEDIUM), then
            # every following utterance is typed until "stop typing". Asking
            # per sentence would make dictation unusable; asking never would
            # let a stray "write this down" type into whatever has focus.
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
            # Already printed and spoken, sentence by sentence, as it was
            # generated - saying it again here would repeat the whole reply.
            return
        if not res.handled:
            words = set(low.replace(",", " ").replace("'", "").split())
            if words and words <= _GREETING:
                # No chat model to answer, but a greeting still deserves one.
                self._say(self._greeting())
                return
            # Nothing matched. Silence (or a flat "I don't know how to do that")
            # leaves you guessing whether it even heard you, so ask again and
            # keep the conversation open - the screen still shows what it heard.
            self._say(f"I didn't get that - can you say it again? "
                      f"(heard: {phrase!r})",
                      speak="Sorry, I didn't get that. Can you say it again?")
            return
        # Planner answers can be explanations too; give them the same room as
        # chat. Listings ("12 items in X: a, b, c...") are still cut to the
        # summary by _spoken.
        self._say(res.message, limit=int(getattr(self.cfg, "chat_reply_chars", 160)))

    def _speak_chat_stream(self, phrase: str) -> str | None:
        """Speak a chat reply sentence by sentence as the model writes it.

        Passed to the controller as chat_fn, so routing and auditing stay
        there. Returns what was actually said (None if the model is down).
        """
        from .. import chat
        timing.info("planner/routing done %.2fs after you finished - chat starts",
                    time.monotonic() - self._t_heard)
        stream = chat.reply_stream(phrase, self.cfg)
        if stream is None:
            return None
        stop = getattr(self, "_interrupt", None)
        if stop is not None and self._running:
            stop.clear()                # never undo a stop() that is in flight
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

    # --- confirmation callbacks (typed, at the keyboard) -------------------

    def _confirm_console(self, prompt: str) -> bool:
        print(f"\n  {prompt}")
        return input("  Type 'yes' to confirm: ").strip().lower() in ("y", "yes")

    def _pin_console(self, prompt: str) -> bool:
        import getpass
        print(f"  {prompt}")
        return self.identity.verify_pin(getpass.getpass("  Enter PIN: "))
