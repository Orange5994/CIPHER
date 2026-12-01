"""CIPHER settings and the on-disk layout. Rebuilt 2026-10-07 from fragments.

Everything CIPHER keeps lives under DATA_DIR. Settings are a dataclass mirrored
to data/config.json; unknown keys in the file are ignored and missing keys take
the defaults below, so old and new config files both keep working.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# All local state lives here. Override with the CIPHER_HOME environment variable.
DATA_DIR = Path(os.environ.get("CIPHER_HOME", PROJECT_ROOT / "data"))
CONFIG_PATH = DATA_DIR / "config.json"

# The audit log is one file per day in AUDIT_DIR. AUDIT_LOG_PATH is the
# single file used before rotation existed: it is still read as the first
# segment of the chain, and never written to again.
AUDIT_LOG_PATH = DATA_DIR / "audit.log.jsonl"
AUDIT_DIR = DATA_DIR / "audit"


@dataclass
class Config:
    assistant_name: str = "Kanishka"
    wake_word: str = "kanishka"
    # Stay in an active conversation for this many seconds of QUIET before
    # requiring the name again. Set 0 to always require the name.
    # RAISED 30 -> 300 on 2026-09-28, from a real session: the owner answered
    # a greeting 47 seconds later - ordinary human latency, already past a 30s
    # window. The window costs nothing on its own: the voiceprint still gates
    # who, and confirm_all_actions still gates what.
    conversation_timeout: float = 300.0

    # --- the guard ------------------------------------------------------------
    # HIGH actions (delete, power, scans) always confirm; these add the typed PIN.
    require_second_factor_for_high: bool = True
    require_second_factor_for_medium: bool = False
    # MEDIUM actions the owner has chosen to run without a spoken confirmation.
    # HIGH actions can never be trusted - see `python -m cipher trust`.
    trusted_actions: list[str] = field(default_factory=lambda: ["open_app", "open_url"])
    # When True, even trusted MEDIUM actions confirm. Overrides trusted_actions.
    confirm_all_actions: bool = True

    # Master switch: when True, no outbound network calls are allowed at all.
    airplane_mode: bool = True
    # The ONE deliberate exception, and it is off until you say otherwise:
    # `world_brief` may read public news RSS from the fixed allowlist in
    # control/news.py. Nothing is uploaded, there is no account or API key,
    # and every brief still confirms and is audited. Everything else - models,
    # the chat server, the library - stays local regardless of this flag.
    allow_web: bool = False

    # --- understanding --------------------------------------------------------
    # The from-scratch intent brain (brain/out/intent), consulted only when no
    # regex rule matches. Proposes; never authorizes.
    use_brain_router: bool = True
    # The local tool-using planner (cipher/agent.py) on top of the chat model.
    use_agent: bool = True
    # Conversation through a pretrained LOCAL model (llama.cpp server on
    # 127.0.0.1). "" = auto-discover a .gguf under models/.
    use_chat_llm: bool = True
    chat_model_path: str = ""
    chat_ctx: int = 4096
    chat_max_tokens: int = 120
    chat_reply_chars: int = 160      # spoken replies are cut to this
    # Require a per-run random bearer token on the local chat server, so other
    # local processes cannot drive it.
    chat_local_token: bool = True
    # The chat window's public address(es) when a tunnel puts it online, e.g.
    # ["cipher.example.com"]. Empty = it answers on this laptop only.
    chat_public_hosts: list[str] = field(default_factory=list)

    # --- voice ----------------------------------------------------------------
    # Owner voice lock strictness (cosine similarity, 0..1). Resemblyzer scores
    # the SAME speaker around 0.65-0.85 and short commands score at the low
    # end, so 0.75 rejected the owner. This gate is convenience-grade by design
    # (a recording can pass it); the typed PIN is what protects destructive
    # actions.
    voice_threshold: float = 0.55
    # Trailing quiet (ms) before an utterance is considered finished. RAISED
    # back to 650 on 2026-09-16: 450 ms is shorter than an ordinary pause
    # mid-sentence, so "cipher, open google chrome" was cut in two and the half
    # carrying the name was routed on its own.
    vad_silence_ms: int = 650
    # After a pause that ends mid-sentence ("research the..."), keep listening
    # this much longer before answering. A finished sentence still ends at
    # vad_silence_ms. Raise it if you are still cut off while thinking.
    vad_hold_ms: int = 2000
    # Audio kept from BEFORE speech is declared, so the start of the first word
    # is not clipped. This is what makes the wake word audible: see the preroll
    # note in cipher/voice/vad.py.
    vad_preroll_ms: int = 400
    # A segment with less loud audio than this is treated as room noise and
    # never transcribed - Whisper answers noise with confident caption filler.
    vad_min_voiced_ms: int = 200
    # BARGE-IN: talk over it and it stops to listen. While it speaks, your
    # voice must be this many times louder than its own echo at the mic
    # (measured live over the last second) for ~180 ms.
    # Cuts itself off -> raise it. Ignores you -> lower it. 0 = off.
    barge_in_factor: float = 2.0
    # How CIPHER addresses you in its greeting. Set to "" for no title.
    owner_title: str = "sir"
    stt_model: str = "base.en"        # faster-whisper model (tiny/base.en/small.en)
    # "auto" = the GPU if it provably works (checked at startup), else the CPU.
    # "cpu" forces the CPU, e.g. to leave all of the VRAM to the chat model.
    stt_device: str = "auto"
    tts_voice: str = "en_US-amy-low"  # Piper voice (models/piper/<name>.onnx)
    # Bilingual (2026-10-21): what it listens for, and the voice for replies
    # written in Hindi (Devanagari). "" = no Hindi voice: Hindi replies are
    # shown on screen but not spoken.
    stt_languages: list[str] = field(default_factory=lambda: ["en", "hi"])
    tts_voice_hi: str = ""
    input_device: str | None = None    # microphone; None = system default

    @classmethod
    def load(cls) -> "Config":
        """Load config from disk, creating it with defaults on first run."""
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            # Ignore unknown keys so old config files keep working.
            known = {k: data[k] for k in data if k in cls.__dataclass_fields__}
            return cls(**known)
        cfg = cls()
        cfg.save()
        return cfg

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
