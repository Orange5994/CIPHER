# 1. CIPHER

Private AI assistant that runs on one Windows laptop: voice control, a
password-protected ChatGPT-style chat window, laptop control behind a permission
guard, learning from your PDFs/books/pictures, and guarded web research. Local
model, nothing sent to AI companies.

## 2. Table of Contents

1. [Project Title & Description](#1-cipher)
2. [Table of Contents](#2-table-of-contents)
3. [Project Overview](#3-project-overview)
4. [Features](#4-features)
5. [Screenshots / Demo](#5-screenshots--demo)
6. [Technology Stack](#6-technology-stack)
7. [System Architecture](#7-system-architecture)
8. [Project Structure](#8-project-structure)
9. [Installation & Setup](#9-installation--setup)
10. [Usage Guide](#10-usage-guide)
11. [API Documentation](#11-api-documentation)
12. [Database Schema](#12-database-schema)
13. [Testing](#13-testing)
14. [Security](#14-security)
15. [Contributing](#15-contributing)
16. [Contact & Acknowledgements](#16-contact--acknowledgements)

## 3. Project Overview

CIPHER is a personal assistant for one owner and one laptop. You can talk to it
or type to it. It answers with a language model that runs on the laptop's own
GPU, so conversations never go to an AI company. It can also act on the laptop
(open apps, manage files, take screenshots and more), but every action passes a
permission guard that asks first and writes a tamper-evident audit log.

It learns from what you give it (books, PDFs, notes, pictures, spreadsheets) and
can look things up online through a gateway that only lets your own words leave.

## 4. Features

- **Voice assistant:** always-listening, wake word, owner voice lock, talk-over
  to interrupt, English and Hindi.
- **Chat window:** ChatGPT-style page in the browser with saved conversations,
  streamed answers with formatting, file attachments, sign-in with roles.
- **Laptop control:** apps, files and folders, volume, brightness, windows,
  typing, screenshots, lock screen. Deleting only moves files to quarantine.
- **Permission guard:** low-risk actions run, medium ones ask Allow/Deny,
  high-risk ones also need your PIN. Everything is audited (SHA-256 hash chain).
- **Library:** learns from PDFs, text, pictures and scanned pages (offline OCR)
  and answers with quotes from your own documents.
- **Data and images:** CSV/Excel statistics, object recognition in pictures.
- **Web research:** "who is saying what" summaries from several sites, news and
  trending feeds, all through a multi-layer privacy gateway.
- **Security testing:** port scans and posture checks, only on this machine or
  targets you have authorised.
- **Encryption at rest:** `lock` / `unlock` and encrypted backups of your data.

## 5. Screenshots / Demo

The chat window answering a question, running on the laptop:

![CIPHER chat window](docs/chat-window.jpg)

## 6. Technology Stack

| Part | Technology |
|---|---|
| Language | Python 3.14 (stdlib first) |
| Language model | Qwen3.5-4B (GGUF, Q4_K_M) served by llama.cpp `llama-server` on 127.0.0.1 |
| Speech to text | faster-whisper |
| Text to speech | Piper (local neural voices) |
| Voice lock | Resemblyzer |
| Intent router | A 10.8M-parameter GPT trained from scratch (PyTorch) |
| Vision / OCR | MobileNetV2 (PyTorch), Windows.Media.Ocr |
| Data | pandas, openpyxl, pypdf |
| Security | scrypt (PIN, passwords), Fernet (`cryptography`) encryption |
| Interfaces | CLI, tkinter desktop window, browser chat page (plain HTML/JS, no CDN) |

## 7. System Architecture

```
voice: mic -> VAD -> Whisper -> wake word / voice lock ─┐
chat:  browser -> local chat server (sign-in, roles) ───┼─> controller
CLI:   python -m cipher do "..." ───────────────────────┘
controller:
  1. rules (regex)          -> an action
  2. planner (local model)  -> an action, or "just talk"
  3. intent brain           -> an action (offline fallback)
  4. chat (local model)     -> words only, never acts
every action -> scope gate -> permission guard (ask / PIN) -> audit log -> run
going online -> web gateway (owner's words only, leak scan, https only, ...)
```

## 8. Project Structure

```
cipher/
  agent.py        planner: the model picks tools, the guard decides
  cli.py          all commands (python -m cipher --help)
  config.py       settings (data/config.json)
  analysis/       dataset statistics, object recognition
  chat/           model server, persona, sessions, streaming
  control/        router, actions, file paths, web gateway, news
  knowledge/      library: ingest (PDF/text/pictures), search
  pentest/        scope gate, recon
  security/       guard, PIN, audit log, vault (encryption)
  ui/             desktop window, browser chat window (webchat.py/.html)
  voice/          voice loop, speech in/out, voice lock
brain/            the from-scratch intent model: data, training, inference
tests/            21 test scripts (throwaway data folder each)
tools/            build-time scripts (fetch and learn open texts)
docs/             screenshots
```

Not in this repository, by design: `data/` (PIN, voiceprint, audit log, chats,
uploads, accounts, settings), `models/`, `runtime/` (llama.cpp) and the virtual
environment.

## 9. Installation & Setup

1. Python 3.14 on Windows 11, and an NVIDIA GPU (6 GB is enough).
2. Create the environment:
   ```bash
   python -m venv .venv
   .venv/Scripts/pip install -r requirements.txt
   ```
3. Put `llama-server.exe` (llama.cpp **b10819, CUDA 12.4** build) under
   `runtime/llama/`, and the model `.gguf` under `models/`.
4. Put Piper voices (`.onnx` + `.onnx.json`) under `models/piper/`.
5. First-time setup (PIN, voiceprint, encryption):
   ```bash
   python -m cipher setup
   ```

## 10. Usage Guide

```bash
python -m cipher run                      # the voice assistant
python -m cipher do "open notepad"        # one command, typed
python -m cipher learn notes.pdf          # add a document to the library
python -m cipher ask "what is a stateful firewall"
python -m cipher log                      # read / verify the audit log
python -m cipher lock                     # encrypt your data
```

The chat window:

```bash
python -m cipher chatbot-user add <your-name> --owner   # once: your account
python -m cipher chatbot                                 # opens in your browser
python -m cipher chatbot-user add friend                 # a member (chat only)
python -m cipher chatbot-user list
python -m cipher chatbot-user remove friend
```

| Role | Can do |
|---|---|
| owner | everything: actions (ask first), your library, web research, attachments |
| member | chat with the model only; never sees your chats or files |

## 11. API Documentation

The chat window's server (`cipher/ui/webchat.py`) is for its own page, not a
public API. Every POST needs the `X-Cipher: 1` header; everything except
sign-in needs the session cookie.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/login` | `{user, password}` -> session cookie |
| POST | `/api/logout` | End the session |
| GET | `/api/me` | Who is signed in, and their role |
| GET | `/api/chats` | This person's conversations |
| GET | `/api/chats/<id>` | One conversation |
| POST | `/api/send` | `{chat, text, files}` -> streamed NDJSON events |
| POST | `/api/answer` | Answer an Allow/Deny or PIN card |
| POST | `/api/upload?name=` | Attach a file (owner only) |
| POST | `/api/delete` | Move a conversation to quarantine |

## 12. Database Schema

No database. Everything is JSON files under `data/`:

| File | Holds |
|---|---|
| `config.json` | Settings |
| `identity.json` | PIN as a salted scrypt hash |
| `chat_users.json` | Chat accounts: role and salted scrypt password hash |
| `audit/` | Audit log, one JSONL file per day, SHA-256 hash-chained |
| `library/docs.json`, `chunks.jsonl` | Learned documents and their indexed passages |
| `chats/<id>.json` | One conversation: owner, title, messages, attached files |
| `uploads/` | Attached files |
| `quarantine/` | Anything "deleted" |

## 13. Testing

Each test is a plain script and always uses a throwaway data folder:

```bash
.venv/Scripts/python.exe tests/test_security.py
.venv/Scripts/python.exe tests/test_routing.py         # command vs conversation
.venv/Scripts/python.exe tests/test_controller.py      # scope gate, PIN, quarantine
.venv/Scripts/python.exe tests/test_voice_sim.py       # the real voice loop
.venv/Scripts/python.exe tests/test_agent_tools.py
.venv/Scripts/python.exe tests/test_planner_memory.py
.venv/Scripts/python.exe tests/test_library.py
.venv/Scripts/python.exe tests/test_webchat.py         # chat window, sign-in, roles
.venv/Scripts/python.exe tests/test_web_gateway.py     # every gateway layer attacked
.venv/Scripts/python.exe tests/test_privacy.py         # nothing leaves the laptop
```

Run all of them after any change to routing. Typed commands and voice take
different paths, so a change that works typed can still break voice.

Windows Smart App Control on some machines blocks native DLLs (PyAV, scipy,
torchvision's `_C.pyd`). CIPHER stubs or works around each of these; it never
needs Smart App Control turned off.

## 14. Security

- Every action goes through the permission guard; risk levels come from the
  code, never from the model.
- PIN and chat passwords are stored only as salted scrypt hashes.
- Chat sign-in: 5 wrong passwords lock a name for 15 minutes; HttpOnly,
  SameSite=Strict cookies; cross-site requests refused; members can only chat.
- The web gateway lets only your own words leave, scans for private data, uses
  https to public addresses only, and treats everything it brings back as data.
- Documents and web pages are never followed as instructions.
- The audit log is hash-chained, so editing it shows.
- `lock` encrypts your data at rest (Fernet, scrypt key).

## 15. Contributing

This is a personal project and does not take outside contributions. Run the
tests in the Testing section after any change.

## 16. Contact & Acknowledgements

Author: [Orange5994](https://github.com/Orange5994) on GitHub.

Built on llama.cpp, Qwen, faster-whisper, Piper, Resemblyzer, PyTorch and pandas.
