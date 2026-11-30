from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.environ.get("CIPHER_HOME", PROJECT_ROOT / "data"))
CONFIG_PATH = DATA_DIR / "config.json"

AUDIT_LOG_PATH = DATA_DIR / "audit.log.jsonl"
AUDIT_DIR = DATA_DIR / "audit"


@dataclass
class Config:
    assistant_name: str = "Kanishka"
    wake_word: str = "kanishka"
    conversation_timeout: float = 300.0

    require_second_factor_for_high: bool = True
    require_second_factor_for_medium: bool = False
    trusted_actions: list[str] = field(default_factory=lambda: ["open_app", "open_url"])
    confirm_all_actions: bool = True

    airplane_mode: bool = True
    allow_web: bool = False

    use_brain_router: bool = True
    use_agent: bool = True
    use_chat_llm: bool = True
    chat_model_path: str = ""
    chat_ctx: int = 4096
    chat_max_tokens: int = 120
    chat_reply_chars: int = 160
    chat_local_token: bool = True

    voice_threshold: float = 0.55
    vad_silence_ms: int = 650
    vad_hold_ms: int = 2000
    vad_preroll_ms: int = 400
    vad_min_voiced_ms: int = 200
    barge_in_factor: float = 2.0
    owner_title: str = "sir"
    stt_model: str = "base.en"
    stt_device: str = "auto"
    tts_voice: str = "en_US-amy-low"
    stt_languages: list[str] = field(default_factory=lambda: ["en", "hi"])
    tts_voice_hi: str = ""
    input_device: str | None = None

    @classmethod
    def load(cls) -> "Config":
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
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
