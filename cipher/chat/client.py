"""Talk to the local llama-server (OpenAI-compatible API, 127.0.0.1 only).

Qwen3.5 runs in "thinking mode" by default, which emits a <think>...</think>
block before the answer - seconds of tokens nobody hears. It is switched off
per request (chat_template_kwargs) AND stripped defensively, because a template
that ignores the flag would otherwise read the model's private reasoning aloud.

Streaming matters for voice: speaking the first sentence while the rest is
still being generated is the difference between ~1.5s and ~5s of dead air.
Rebuilt 2026-10-07 around the recovered names and comments.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

# Non-greedy, DOTALL: a think block can span newlines. Also handles the
# unterminated case (the model was cut off mid-thought) by running to the end.
_THINK = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)
# "।" is the Hindi full stop: without it a Hindi reply was one "sentence",
# spoken only after the whole reply had been written.
_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
_CLAUSE_END = re.compile(r"[,;:]\s")
_FIRST_CLAUSE = 40       # chars before the first piece may end at a clause
# A full stop that does not end a sentence: "e.g. X", "Dr. Rao", "U.S. law",
# "1. First". Split there and the voice drops and pauses mid-sentence.
_NOT_END = re.compile(r"(?:\b(?:e\.g|i\.e|vs|mr|mrs|ms|dr|prof|fig|approx)"
                      r"|\b[A-Za-z]|^\s*\d{1,2})\.$", re.IGNORECASE)
# No comma by 80 characters (2026-11-13: first pieces of 138 and 157 chars,
# ~2.6 s of silence to write and voice them): break before a joining word,
# where a speaker would breathe anyway.
_SOFT_AFTER = 70
_SOFT_BREAK = re.compile(
    r"\s(?=(?:and|but|or|because|which|when|while|where|although|so|than"
    r"|before|after|until|since|unless|if|by|with|from|into|through)\s|\()",
    re.IGNORECASE)


class ChatClientError(RuntimeError):
    pass


def strip_thinking(text: str) -> str:
    return _THINK.sub("", text or "").strip()


def _request(handle, body: dict, stream: bool):
    data = json.dumps({**body, "stream": stream,
                       # Qwen3.x: answer directly, no <think> preamble.
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    headers = {"Content-Type": "application/json"}
    if handle.token:
        headers["Authorization"] = f"Bearer {handle.token}"
    req = urllib.request.Request(f"{handle.url}/v1/chat/completions",
                                 data=data, headers=headers)
    try:
        return urllib.request.urlopen(req, timeout=120)
    except (urllib.error.URLError, OSError) as e:
        raise ChatClientError(str(e)) from e


def without_thinking(deltas):
    """Drop <think>...</think> spans from a delta stream.

    Works on the stream rather than the finished text, and copes with tags
    split across chunk boundaries, since "<think>" routinely arrives split in two.
    """
    thinking = False
    pending = ""
    for d in deltas:
        pending += d
        while pending:
            if thinking:
                end = pending.lower().find("</think>")
                if end < 0:
                    pending = pending[-8:]      # might hold a split "</think>"
                    break
                pending = pending[end + len("</think>"):]
                thinking = False
                continue
            start = pending.lower().find("<think>")
            if start >= 0:
                if start:
                    yield pending[:start]
                pending = pending[start + len("<think>"):]
                thinking = True
                continue
            # A trailing "<" might be the start of "<think>" - hold it back.
            cut = pending.rfind("<")
            if cut >= 0 and "<think>".startswith(pending[cut:].lower()):
                if cut:
                    yield pending[:cut]
                pending = pending[cut:]
                break
            yield pending
            pending = ""
    if pending and not thinking:
        yield pending


def stream(handle, messages: list[dict], max_tokens: int = 120,
           temperature: float = 0.7):
    """Yield text deltas as the model writes them (thinking removed)."""
    def raw_deltas():
        with _request(handle, {"messages": messages, "max_tokens": max_tokens,
                               "temperature": temperature}, stream=True) as r:
            for line in r:
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    return
                try:
                    delta = json.loads(payload)["choices"][0]["delta"].get("content")
                except (ValueError, KeyError, IndexError):
                    continue
                if delta:
                    yield delta

    yield from without_thinking(raw_deltas())


def sentences(deltas):
    """Regroup a delta stream into whole sentences, for the speech synthesiser.

    The OPENING may end at a clause instead (2026-10-25): nothing is heard
    until it is written and synthesised, and an opening sentence of 191
    characters cost ~1.5 s of extra silence. Later pieces are synthesised
    while earlier ones play, so they stay whole sentences.

    "Opening" means the first 40 characters handed over, not the first piece:
    after "Okay, sir." (1 s of audio) a 98-character sentence still left 0.9 s
    of silence (measured 2026-11-13).
    """
    buf = ""
    said = 0                # characters handed to the voice so far
    for d in deltas:
        buf += d
        parts = [""]
        for p in _SENTENCE_END.split(buf):
            if parts[-1] and _NOT_END.search(parts[-1]):
                parts[-1] += " " + p            # that stop was not an ending
            else:
                parts.append(p)
        for done in parts[:-1]:
            if done.strip():
                said += len(done)
                yield done.strip()
        buf = parts[-1]
        if said < _FIRST_CLAUSE and len(buf) > _FIRST_CLAUSE:
            m = _CLAUSE_END.search(buf, _FIRST_CLAUSE)
            cut = m.start() + 1 if m else 0
            if not m and len(buf) > _SOFT_AFTER:
                m = _SOFT_BREAK.search(buf, _FIRST_CLAUSE)
                cut = m.start() if m else 0
            if m:
                said += cut
                yield buf[:cut].strip()
                buf = buf[m.end():]
    if buf.strip():
        yield buf.strip()


def complete(handle, messages: list[dict], max_tokens: int = 200,
             temperature: float = 0.7) -> str:
    """One whole reply (non-streaming), thinking removed."""
    with _request(handle, {"messages": messages, "max_tokens": max_tokens,
                           "temperature": temperature}, stream=False) as r:
        try:
            text = json.loads(r.read())["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError) as e:
            raise ChatClientError(f"bad reply from the model server: {e}") from e
    return strip_thinking(text or "")
