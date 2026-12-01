# 1. CIPHER

Private AI assistant that runs on one Windows laptop: voice control, a
password-protected ChatGPT-style chat window, laptop control behind a permission
guard, learning from your PDFs/books/pictures, and guarded web research. Local
model, nothing sent to AI companies.

## 2. Badges

![Python](https://img.shields.io/badge/python-3.14-blue)
![Platform](https://img.shields.io/badge/platform-Windows%2011-lightgrey)
![Model](https://img.shields.io/badge/model-Qwen3.5--4B%20(local)-teal)
![Status](https://img.shields.io/badge/status-personal%20project-orange)

## 3. Table of Contents

1. [Project Title & Description](#1-cipher)
2. [Badges](#2-badges)
3. [Table of Contents](#3-table-of-contents)
4. [Project Overview](#4-project-overview)
5. [Features](#5-features)
6. [Screenshots / Demo](#6-screenshots--demo)
7. [Technology Stack](#7-technology-stack)
8. [System Architecture](#8-system-architecture)
9. [Project Structure](#9-project-structure)
10. [Installation & Setup](#10-installation--setup)
11. [Environment Variables](#11-environment-variables)
12. [Usage Guide](#12-usage-guide)
13. [API Documentation](#13-api-documentation)
14. [Database Schema](#14-database-schema)
15. [Testing](#15-testing)
16. [Deployment](#16-deployment)
17. [Security](#17-security)
18. [Contributing](#18-contributing)
19. [License](#19-license)
20. [Contact & Acknowledgements](#20-contact--acknowledgements)

## 4. Project Overview

CIPHER is a personal assistant for one owner and one laptop. You can talk to it
or type to it. It answers with a language model that runs on the laptop's own
GPU, so conversations never go to an AI company. It can also act on the laptop
(open apps, manage files, take screenshots and more), but every action passes a
permission guard that asks first and writes a tamper-evident audit log.

It learns from what you give it (books, PDFs, notes, pictures, spreadsheets) and
can look things up online through a gateway that only lets your own words leave.

## 5. Features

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

## 6. Screenshots / Demo

The chat window answering a question, running on the laptop:

![CIPHER chat window](docs/chat-window.jpg)

## 7. Technology Stack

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

## 8. System Architecture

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

## 9. Project Structure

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

## 10. Installation & Setup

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

## 11. Environment Variables

| Variable | Default | What it does |
|---|---|---|
| `CIPHER_HOME` | `./data` | Where CIPHER keeps all its data. Tests point it at a throwaway folder. |

Everything else is a setting in `data/config.json`, created on first run.
The ones you are most likely to change:

| Setting | Default | What it does |
|---|---|---|
| `allow_web` | `false` | Lets the web gateway go online |
| `airplane_mode` | `true` | Stops the AI libraries ever phoning home |
| `confirm_all_actions` | `true` | Ask before every action, not just risky ones |
| `chat_model_path` | auto | Which `.gguf` model to load |
| `tts_voice` | `en_US-amy-low` | Piper voice |
| `chat_public_hosts` | `[]` | Public address(es) of the chat window behind a tunnel |

## 12. Usage Guide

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

## 13. API Documentation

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

## 14. Database Schema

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

## 15. Testing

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

## 16. Deployment

The model runs on the laptop's GPU, so CIPHER cannot be hosted on Vercel,
Netlify or Render. The chat window is online only while the laptop is on and
`python -m cipher chatbot` is running. It listens on `127.0.0.1` only. A tunnel
makes it reachable, and its address must be passed with `--public-host`.

- **Tailscale (private, recommended):** run `tailscale serve --bg 8765`, then
  `python -m cipher chatbot --port 8765 --no-browser --public-host <laptop>.<tailnet>.ts.net`.
  Only people you invite can reach it.
- **Cloudflare Tunnel (public):** run `cloudflared tunnel --url http://127.0.0.1:8765`,
  then start CIPHER with the address it prints. Anyone can reach the sign-in page.

## 17. Security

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

## 18. Contributing

This is a personal project and does not take outside contributions. Run the
tests in the Testing section after any change.

## 19. License

No license has been chosen yet, so all rights are reserved by the author.

## 20. Contact & Acknowledgements

Author: [Orange5994](https://github.com/Orange5994) on GitHub.

Built on llama.cpp, Qwen, faster-whisper, Piper, Resemblyzer, PyTorch and pandas.
