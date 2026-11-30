from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

_THINK = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
_CLAUSE_END = re.compile(r"[,;:]\s")
_FIRST_CLAUSE = 40
_NOT_END = re.compile(r"(?:\b(?:e\.g|i\.e|vs|mr|mrs|ms|dr|prof|fig|approx)"
                      r"|\b[A-Za-z]|^\s*\d{1,2})\.$", re.IGNORECASE)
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
    thinking = False
    pending = ""
    for d in deltas:
        pending += d
        while pending:
            if thinking:
                end = pending.lower().find("</think>")
                if end < 0:
                    pending = pending[-8:]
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
    buf = ""
    said = 0
    for d in deltas:
        buf += d
        parts = [""]
        for p in _SENTENCE_END.split(buf):
            if parts[-1] and _NOT_END.search(parts[-1]):
                parts[-1] += " " + p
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
    with _request(handle, {"messages": messages, "max_tokens": max_tokens,
                           "temperature": temperature}, stream=False) as r:
        try:
            text = json.loads(r.read())["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError) as e:
            raise ChatClientError(f"bad reply from the model server: {e}") from e
    return strip_thinking(text or "")
