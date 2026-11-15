# CIPHER work log

What we changed in each chat, in plain words, step by step.
Newest at the top. (CIPHER's own runtime log is separate: `data/activity/`.)

---

## 2026-11-15 - news-feed fallback when the search engine refuses

1. **Asked:** "Yes, add fallback" - when the search engine refuses, use news headlines.
2. **Built** (`control/web.py`): when the ENGINE refuses (or is in its 30-minute rest), the
   same query goes to the Google News feed instead. Your words now reach Google as well in
   that case - your decision. It returns up to 6 publishers, one headline each. Nothing
   else changes: the query still passes the owner's-words and leak checks first, and still
   needs your one confirmation. A headline that talks to the assistant is dropped.
3. **Only headlines:** the feed's links are Google redirect pages, so the articles are not
   read. The summary says what each publisher's headline reports.
4. **Sources** are listed by publisher name ("Gaadiwaadi.com, HT Auto, ... via Google News")
   instead of long redirect links (`control/actions.py`).
5. **Tried and undone:** telling the model "these are only headlines" made it stop naming
   who said what. Left out.
6. **Live check:** "what are people saying about electric cars in India", engine marked as
   refused: 1 request (the feed), 6 publishers, each named with its headline.
7. **Not a fallback for:** "found nothing" from the engine (that is an answer), web switched
   off, or a query the gateway itself refused.
8. **Tests:** 8 new gateway checks (60 in all); all core suites, gateway and privacy pass.

## 2026-11-14 - web search: stop getting shut out

1. **What happened yesterday:** two identical searches two seconds apart (my own test) made
   the search engine refuse this laptop for hours. By this morning it had let us back in.
2. **Fix - CIPHER can no longer do that** (`control/web.py`):
   - the same search within 10 minutes is answered from memory, nothing is sent again
     (the owner's-words and leak checks still run every time);
   - after a refusal CIPHER leaves the engine alone for 30 minutes and tells you how long is
     left, instead of asking again and keeping itself shut out;
   - searches it already answered keep working during that half hour.
3. **Not done:** no second search engine and no way round the human-check page. Memory is
   per run - closing CIPHER forgets both the answers and the 30-minute wait.
4. **Live check:** "what are people saying about the india australia test series" - 1 search,
   3 sites read, summary naming each site, 4.7 s. Asked again: 0 requests to the engine.
5. **Tests:** 6 new gateway checks; all core suites, gateway and privacy pass.

## 2026-11-13 - smoother voice, "who says what" web research, learning from pictures

1. **Asked:** talk and think like Claude Opus, control the laptop, train it like a new LLM,
   learn from images / PDFs / books, search the whole internet and say who is saying what
   with a summary, and fix the talking - "still not smooth like a normal human".
2. **Voice - the real cause of stop-start speech (measured):** Windows slows CIPHER down
   whenever its window is NOT the one in front (it moves it to the efficiency cores). The
   voice engine dropped from 5.6x real-time to 1.6x, so the next sentence was not ready when
   the current one ended. Fix: `cipher._full_speed()` tells Windows never to throttle CIPHER
   or its model server (`cipher/__init__.py`, `chat/server.py`).
3. **First sound sooner:** explanations used to open with a 120-190 character piece (~3-4 s
   of silence). The opening is now cut at a comma, or before a joining word ("and", "than",
   "because"...) when no comma comes by 70 characters, and the voice keeps its tone up at
   that cut. "e.g.", "Dr.", "U.S.", "1." no longer split a sentence (`chat/client.py`,
   `voice/tts.py`). Measured through the real path: short replies ~1.3 s to first sound,
   explanations ~2.2-2.8 s (was 3-4 s, far worse when throttled), no gaps mid-reply.
4. **No symbols read aloud:** `**bold**`, backticks and links took up to 10 s to say
   ("asterisk asterisk... h t t p s"). Now stripped; a link is read as its site name
   (`tts.speakable`).
5. **Talks more like a person:** the model now knows the time and date (it said "Good
   morning" at 23:32) and is told to answer first, in short sentences, with contractions,
   without listing what it could do (`chat/persona.py`, `chat/__init__.py`).
6. **First command of a session:** the model server now reads the planner's long prompt at
   startup, not on your first sentence (1.4 s -> 0.4 s) (`agent.warm`).
7. **Tried, measured, NOT kept (no gain on this llama.cpp build):** context 8192, pinning
   planner/chat to their own server slots (worse: nothing cached), 2 slots, moving the book
   notes after the history, tuning Piper's thread count (~10%).
8. **Web research - "who is saying what":** new `research` action. ONE confirmation, then it
   searches, reads the top 3 different sites through the gateway (all layers apply to each),
   picks the passages about your subject (not the menus), and the local model says what each
   site reports and where they agree or differ - 5 sentences, sources listed on screen.
   Say: "search the web for ...", "research ...", "what are people saying about ...",
   "latest news on ..." (`control/web.py`, `control/actions.py`, `control/router.py`,
   `agent.py`).
9. **Trending:** "what's trending" reads Google's trending-searches and top-stories feeds
   (fixed public addresses, nothing of yours in the request) (`control/news.py`).
10. **Honest limit on search:** the live test worked once (3 sites read in 1.5 s). After two
    more searches the search engine (DuckDuckGo) began refusing automated searches from this
    laptop and still was hours later. CIPHER now says so plainly. I did not look for a way
    round a human-check page. A dependable search needs a search service with your own key -
    your decision. News and trending feeds are not affected.
11. **Learns from pictures:** `learn <picture>` (or drop it in `data/books/`) reads the text
    in the image with Windows' own offline recogniser and notes what the picture shows.
    Scanned PDFs (pages that are photographs) are now read the same way instead of being
    refused. Languages: those installed in Windows (English now; add Hindi in Settings >
    Language to read Hindi pictures) (`knowledge/ingest.py`, `knowledge/library.py`).
12. **Not done, and why:** "as capable as Claude Opus" and "train it like a new LLM" cannot
    happen on a 6 GB laptop GPU - Opus-class models are hundreds of times larger and are
    trained on data centres. What CIPHER has instead: a 4B local model for talk and planning,
    grounded in your books and now in web pages, behind the same guard.
13. **Tests:** all 17 offline suites pass, plus the privacy test (zero outbound connections,
    research blocked when declined). New checks: speech pieces and symbols, the throttle
    opt-out, 11 gateway attacks on research, routing ("i did some research on my own" stays
    chat), picture text, a scanned PDF, a file name shaped like a command.
14. **Not verified:** I cannot hear the voice - the timings are measured, the sound is not.
    There has been no real session since the self-interruption fix of 2 Nov either
    (3 and 4 Nov logged a greeting and nothing else). The research summary was checked on
    sample text because of point 10.

## 2026-11-02 - voice "breaking again and again": it was cutting ITSELF off

1. **Read the timing log from the owner's session** (`data/activity/timing-2026-11-01.log`).
   From 23:34:29 on, every line: `needed 0.0150 ... interrupted=True`. The barge-in bar had
   collapsed to its floor (0.015), far under CIPHER's own voice at the mic (0.06-0.11), so it
   heard itself through the speakers and cut itself off on nearly every sentence. The run of
   `I didn't get that` replies was CIPHER's own tail being transcribed as new utterances.
2. **Cause:** `vad.py` cleared the echo estimate every reply and used a fixed
   `threshold*1.5` floor. At each reply's start `base` was ~0, so the bar fell to 0.015.
   Lowering `barge_in_factor` to 1.6 last session made it worse.
3. **Fix:** echo now persists across sentences (deque 40->200, no clear), warmup 10->25 frames,
   and the floor is GONE - the bar is only ever `base * factor`, and barge is not armed until
   `base >= 0.012` (real silence never arms it). `barge_in_factor` back to 2.0.
4. **Tests:** new regression in `test_barge_in.py` (own loud voice across a gap must not fire);
   all suites pass.
5. **Replayed the owner's session levels (0.07-0.11) through the real callback** - caught a
   SECOND bug: during a barge CIPHER is still "speaking" (gated), so the owner's loud frames
   fed the baseline too and raised the bar against themselves - a clear 0.24 talk-over did not
   fire. Fix: learn the echo baseline ONLY from non-talk-over frames. Re-tested per scenario in
   isolated processes: own voice 3 sentences -> no fire; loud talk-over (0.24) -> fires; soft
   talk-over (0.13, ~own level) -> stays quiet (biased against self-trigger).
6. **On "use ChatGPT/Gemini/Claude architecture":** the break was a microphone feedback loop,
   not the model. A bigger LLM would not change it; proper acoustic echo cancellation would,
   and that is a separate, larger job if the 2.0 factor still isn't enough in a real session.

## 2026-11-01 - internet access, behind a gateway (ON)

1. **Asked:** let CIPHER use the internet, with "a gateway of multiple layers" so nothing leaks.
2. **Built** `cipher/control/web.py` - the ONLY way out. A request must pass every layer:
   0 socket guard (anything else trying to go online is refused at the bottom) · 1 the
   `allow_web` switch · 2 a search may only use words YOU said · 3 a page must come from a
   search result or from you · 4 leak scan (emails, long numbers, paths, private IPs,
   key-like strings, passwords, your name) · 5 https + public addresses only, redirects
   re-checked · 6 GET only, no cookies/referer/login · 7 you confirm each one (audited) ·
   8 rate limit · 9 replies are text only, cleaned, instruction-like parts removed.
3. **New planner tools** `web_search` and `read_page`. Say "search the web for ...".
4. **Gap found and closed:** `open_url` hands addresses to the browser, outside the guard.
   It now gets the same rules: an address from your words or from a search result.
5. **Tests:** new `tests/test_web_gateway.py` (37 attacks, all refused/handled); the privacy
   test now declines web requests and still sees ZERO connections. All suites pass.
6. **Live:** a real search for "China Kronos Bloomberg terminal" worked; Bloomberg blocks
   page reading (403), other sites read fine; a planted "my bank balance 98765..." was refused.
7. Settings: `allow_web` true, `airplane_mode` still true (models never phone home).
   To switch the internet off again: `"allow_web": false` in `data/config.json`.

## 2026-11-01 (night) - library learned data science / analyst / BA / developer roles

1. **Asked:** download datasets in a loop, train CIPHER, delete them - for data science, data
   analyst, business analyst and software developer roles, dashboards, deep learning.
2. **What I did instead of fine-tuning, and why:** Qwen 4B already knows these subjects, and
   retraining it on a 6 GB laptop unattended would more likely make it worse. The brain only
   routes commands. So the loop feeds CIPHER's LIBRARY, which its answers quote from.
3. **The loop** (`tools/fetch_texts.py`, then `tools/learn_loop.py`): download -> clean -> learn
   -> delete. 58 open texts, 2 MB: 52 Wikipedia articles (CC BY-SA) on data analysis, statistics,
   ML, deep learning, dashboards/BI/KPIs/SQL, business analysis, agile/scrum/testing/DevOps; and
   6 O*NET job pages (US Dept of Labor, CC BY 4.0) with the real daily tasks of data scientists,
   BI analysts, business/management analysts, software developers, QA testers, database
   architects. Every file was deleted after learning. Library: 63 documents.
4. **Tested** with 5 questions (roles, daily work, dashboard rules, deep learning): good,
   grounded answers. Weak spot: keyword search sometimes picks a neighbouring role's page.
5. **NOT changed:** CIPHER's own internet (`allow_web`/`airplane_mode`). The downloads ran from
   the build scripts; CIPHER at runtime is still fully offline. Turning its web on only enables
   news headlines today, not web search - say if you still want it.

## 2026-11-01 - pauses and interrupting ("fix it blind")

1. **Measured instead of guessed:** Qwen writes ~240 chars/s (speech needs ~15), with or
   without Whisper loaded. Piper `lessac-high` synthesizes 6x faster than it plays. Neither
   causes the pauses, so the voice was kept.
2. **The likely cause, fixed:** every sentence opened a NEW audio stream (`sd.play`). A reply
   now plays through one stream from start to finish (`tts.say_stream`), and the mic stays
   muted between sentences too. Stop/interrupt still cuts within 50 ms.
3. **Settings** (`data/config.json`): replies 1500 -> 600 characters (~40 s of speech),
   max tokens 500 -> 250; `barge_in_factor` 2.0 -> 1.6 (talking over it is easier). If it
   now cuts ITSELF off, put it back up to 1.8-2.0.
4. The timing log still records every turn, so the next session can confirm all this.

## 2026-10-31 (evening) - stop button, lost context, timing log

1. **Stop button now stops at once.** It used to set a flag checked only after the NEXT thing
   you said. Now `Assistant.stop()` cuts the speech, stops waiting on the mic (`vad.halt`) and
   ends the loop, which closes the mic. Works while loading too. New `tests/test_stop.py`.
2. **Context bugs found in today's session log:**
   - "summarize all this / the chapter" went to the dataset analyser 3 times. The rule now only
     takes a real .csv/.xlsx/image file (`router.py`); everything else reaches the planner/chat.
   - Book search used only your latest sentence, so follow-ups found nothing. It now searches
     with your previous question too (`chat/__init__.py`).
   - Planner JSON with no tool name was spoken as "There is no tool called ''". Now it becomes
     chat, or the model is asked for its answer (`agent.py`, test added).
   - After 5 min of quiet, questions without the name were ignored silently. The window now
     shows "say 'kanishka' first".
3. **Timing log** `data/activity/timing-<date>.log`: transcription time, time to first word,
   per sentence model vs voice time and the silence before it, and for talk-overs how loud you
   were against what was needed. Next: read it after a real session and fix the slow part.

## 2026-10-31 - intent brain retrained again (INSTALLED)

1. **Why attempt 1 failed:** no training examples of statements that merely MENTION a command
   noun ("my back hurts", "that folder is on..."), nor bare questions ("what is X").
2. **Added ~30 generated small-talk shapes** to `UNKNOWN_TEMPLATES` in `brain/make_intent_data.py`
   ("my {w} hurts", "that file is on my {w}", "what is {w}", "explain {w} in simpler words"...).
   Small talk went from 11% to 15% of the data. The test sentences were checked to be absent.
3. **Trained** 6000 steps, dropout 0.15 -> `brain/out/intent_real2/` (~30 min this time).
4. **Results vs the old brain:** real held-out phrases 21/23 (was 15/23); right action 97% on both
   val sets (was 96.6% / 94.8%); exact slot copy 2-4 points lower (slot recovery covers some of it).
   All suites pass: routing 44/44, brain probe 43/43, privacy.
5. **Installed** into `brain/out/intent/`. Old brain kept in `brain/out/intent_old/` - to undo:
   copy its two files back.

## 2026-10-29 - intent brain retrained on real phrases (NOT installed)

1. **Labelled your real speech.** `brain/real_phrases.jsonl`: 68 phrases from `data/activity/`,
   labelled by hand (not by the router, whose mistakes are in the same logs). 1 in 3 is held
   out as `"split": "test"` and never trained on.
2. **Old brain on them: 41/68, held-out 15/23.** Almost every miss turned chat into an action
   ("You can search this on Google" -> port_scan).
3. **Mixed them into training.** `brain/make_intent_data.py` adds 60 roughened copies of each
   train phrase; `brain/train_intent.py` now prints the real held-out score at the end.
4. **New brain** (`brain/out/intent_real/`, 7500 steps, ~3.8 h): held-out real 18/23, synthetic
   val unchanged (93.5%). But `test_routing.py` fails 2 chat cases the old brain passed
   ("my back hurts from sitting" -> ask_library, "that folder is on my other machine" -> list_dir).
5. **So the old brain stays in `brain/out/intent/`** (copy also in `brain/out/intent_old/`).
6. Qwen: smallest Qwen3.6/3.8 is 27B. Qwen3.6-35B-A3B at IQ2_M (11.5 GB) might run with
   `--n-cpu-moe`; untested. Keep any trial .gguf OUT of `models/` - CIPHER loads the largest one there.

## 2026-10-27 - SCAN AREA button (WiFi motion sense)

1. **What RuView is.** github.com/ruvnet/RuView senses people from WiFi signals. The full
   version needs ESP32-S3 boards. With only the laptop's WiFi it can sense coarse movement
   between the laptop and the router, nothing more (no breathing, no counting, no walls).
2. **Rebuilt its Windows method in CIPHER** instead of cloning it (it needs scipy, which
   Smart App Control blocks). New `cipher/control/wifisense.py`: reads our own connection's
   signal ~3x a second for 15 s, then says no / slight / active movement.
3. **Button + command.** SCAN AREA in the window footer (`cipher/ui/app.py`), or say
   "scan the area" / "scan the room". It goes through the guard as a MEDIUM action
   (`room_scan`), so it asks first and shows in SYSTEM CHANGES.
4. **Blocked until Location is on.** Windows refuses WiFi signal readings to apps until
   Settings > Privacy & security > Location > "Let desktop apps access your location" is on.
   The scan says so instead of failing.
5. **Tests.** Routing case added; all suites, including privacy, pass.

## 2026-10-25 (night) - cut off mid-sentence, and slow first words

1. **Cut off after 4-5 words.** Any pause over 650 ms ended the turn, so thinking pauses split
   sentences: "Do you want to...", "I just want you to research the...", "I cannot open"
   (22:46-22:48 log). Now, at a pause, she transcribes what she has. If it sounds unfinished
   (ends in "...", a comma, or a word like the/to/about/open/research, or Hindi और/के/में...),
   she keeps listening up to **2 s more** and joins the parts into one turn. A finished sentence
   still ends at 650 ms. The transcript is reused, so nothing is transcribed twice.
   (`vad.py` `end_check`/`hold_ms`, `assistant._turn_done`/`_unfinished`, config `vad_hold_ms`)
2. **Where a reply's time goes** (measured, GPU fine): end of speech 0.65 s, Whisper 0.75 s,
   planner deciding 0.7-1.1 s, first sentence 0.8-1.3 s, voice ~0.2-0.8 s once warm.
   A long first sentence (191 characters) was written and voiced whole before any sound.
   Now the **first spoken piece ends at the first clause** (after 40+ characters).
   (`chat/client.sentences`)
3. **Hindi replies waited for the whole reply:** "।" wasn't a sentence end. Fixed.
4. **Interrupting works:** "(interrupted - listening)" fired each time the owner talked over her.
5. New `tests/test_speech_chunks.py` and 7 new segmentation checks. All suites pass except the old
   brightness probe.

**Still to test with the owner's voice:** long sentences with thinking pauses; first-word delay.
**Not done (bigger):** skipping the planner for plain conversation (saves ~1 s, but it's a
routing change), and push-to-talk (owner said not now).

## 2026-10-25 - Hedwig looked at; found Qwen running on the CPU

1. **Hedwig (hedwig-ai.com)** is a closed-source cloud mail/calendar/web assistant for Mac and
   Windows. Voice is **push-to-talk** (hold Space, release to send, hold again to cut in), and
   voice turns cost cloud credits. Push-to-talk is why its interrupt is instant: a key press needs
   no speech detection and never confuses its own voice with yours. Its code isn't public and its
   brain is in the cloud, so there's nothing to take or merge. The ideas can be rebuilt locally.
2. **Measured CIPHER (Qwen alone on the GPU):** server start 74 s, first words 21-22 s. Last week
   it was ~9 s and ~3 s. VRAM showed 1.1 GB with Qwen loaded, so the model was on the CPU.
3. **Cause: Smart App Control is blocking `runtime/llama/ggml-cuda.dll`** (CodeIntegrity events
   3033/3077, first one today at 14:35; none since the log began on 10-13).
   `llama-server --list-devices` shows "(none)". Whisper is fine on the GPU (0.75 s per
   utterance), because it uses NVIDIA's signed cuBLAS, not ggml-cuda.
   Per CLAUDE.md this often clears by itself. Do not ask the owner to turn SAC off.
4. Other timings: Piper lessac-high takes 1.4 s for "Sure, sir." and 3.6 s for a 75-character
   sentence (CPU). Barge-in needs 180 ms of louder speech, then stops within 50 ms.

5. **The block cleared by itself at 18:40** (found by a check every 10 minutes; nothing changed
   in CIPHER). Re-measured on the GPU: server start 12.6 s, first words 2.2-2.6 s, a full
   explanation in 7.4 s, 4.4 GB VRAM. Kanishka restarted on the GPU.

**Later, if wanted:** push-to-talk as an option (owner said "not now"), and a faster first
spoken clause. If replies turn slow again, run `llama-server --list-devices`: "(none)" means
Smart App Control is blocking ggml-cuda.dll again.

## 2026-10-25 - new book: NCERT Class 12 English Part 2 (Flamingo)

1. Copied from Downloads into `data/books/` and learned with `learn-books`: 273 sections.
   The library now has 5 books.
2. Checked: "My Mother at Sixty-six" returns the right passages (Kamala Das, the poetry list,
   Aunt Jennifer's Tigers). The PDF prints "fontTools is required" warnings, but the text is clean.
3. Note: this is *Flamingo*. *The Tiger King* is in *Vistas*, not this book, so that question
   matched the Hacking book instead.
4. Kanishka restarted so her in-memory index includes it.

## 2026-10-25 - owner's test session: URL bug, Hindi, slowness

1. **A sentence opened as a web page.** "Go to search the NVIDIA website and tell me..."
   became `https://search the NVIDIA website...`. The "go to" rule took the whole sentence.
   Now `actions.web_address()` checks it is a real address (a host with a dot and no
   spaces, http/https only). `open_url`, the "go to" rule and the brain all use it. A request
   that isn't an address goes to the planner.
2. **Slow replies: two model servers were running.** The background preload and the first
   question both started llama-server during the slow load (01:14:01 and 01:14:18), so two
   4B models shared the 6 GB GPU. `chat/server.start()` is now locked, so the second caller
   waits for the first one's server. New test `tests/test_server_lock.py`.
3. **Hindi heard as English.** Whisper splits spoken Hindi between "hi" and "ur" (measured
   0.58 / 0.24), so English could win. The two scores are now added together
   (`stt._pick_language`). English speech scores ur ~0, so English is unaffected.
4. **"Closed Captioning by Kris Brandhagen."** was taken as speech. Caption credits ("captions
   by X", "subtitles by X") are now dropped (`assistant._is_hallucination`).
5. **Hindi replies are shown but not spoken:** no Hindi voice was installed. With the owner's
   OK, downloaded Piper **hi_IN-pratham-medium** (male, ~63 MB, Hugging Face rhasspy/piper-voices)
   into `models/piper/`. `data/config.json`: `tts_voice_hi` = hi_IN-pratham-medium.
   Check: a Hindi reply is synthesized in ~1.8 s, Whisper hears it back as Hindi, and it plays.
   **Then the owner asked for a female voice everywhere:** downloaded **hi_IN-priyamvada-medium**
   (female, ~63 MB) and set it as `tts_voice_hi`. English stays en_US-lessac-high (already female).
   The chat persona and planner prompts now tell her to use feminine Hindi for herself
   ("कर सकती हूँ", not "सकता"). Checked: 2 Hindi replies, no masculine self-forms.
   pratham (male) is still in `models/piper/` but unused. Samples in `data/voice_samples/`.
6. All suites pass, privacy included. `test_brain_probe` 42/43 ("ease the brightness off" goes
   to chat). That was the case before this session.

**Still to test (needs the owner's voice):**
- [ ] Speak Hindi live and check it is written in Devanagari.
- [ ] Watch for a single llama-server after startup (Task Manager).
- [ ] Hindi reply spoken aloud in a live conversation.

## 2026-10-25 - trying WanGP (image/video generator), NOT joined to CIPHER yet

**PAUSED by the owner** mid-install: the source is cloned, but the PyTorch install was stopped
part-way, so `R:\Learning\Projects\WanGP\.venv` is incomplete. Delete that folder or re-run the
install to resume. Nothing was generated and no model weights were downloaded.

1. **What it is:** WanGP (github.com/deepbeepmeep/WanGP) runs image, video, speech and 3D
   generators (Flux, Qwen Image, Wan, LTX...). These are diffusion models, not a chat LLM, so
   CIPHER's thinking would not change. It would only add "make an image/video".
2. **Privacy check (docs only, code not read yet):** the prompt and image stay on the laptop
   unless "Remote LLMs" is switched on. Two things leave by default: model downloads from
   Hugging Face, and Gradio's usage analytics. Locked-down launch:
   `GRADIO_ANALYTICS_ENABLED=False HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 python wgp.py --offline`
   (no `--share`, no `--listen`).
3. **Installed apart from CIPHER**, owner asked to test it: `R:\Learning\Projects\WanGP`, with its
   own `.venv` (Python 3.11, PyTorch 2.10 / CUDA 13). CIPHER's venv and its CUDA 12.4
   llama/Whisper setup are untouched.
4. **Why it stays separate:** the 6 GB GPU can't hold WanGP plus Qwen and Whisper at once, and
   the new unsigned DLLs may be blocked by Smart App Control.

**Still to test before joining it to CIPHER:**
- [ ] One image generated on this laptop (speed, VRAM, Smart App Control).
- [ ] With the downloaded model, run fully offline under a `test_privacy.py`-style block: zero outbound.
- [ ] Read `wgp.py` / plugins for network calls (`dashscope`, `apprise`, update checks).
- [ ] If joined: `generate_media` as a MEDIUM action that frees the GPU first.

## 2026-10-17 - Notepad typing, interrupting, voices, 500-question test

1. **Notepad typed nothing.** Kanishka's permission dialog took focus, and the keys went
   into Kanishka's own window. Now `open_app` waits for the new window, and `type_text`
   brings it back to the front first, then PASTES the text (Windows 11 Notepad garbled fast
   keystrokes: "good iiiiing"). The owner's clipboard is restored afterwards. Verified with
   a real Notepad screenshot. (My test overwrote the owner's clipboard once.)
2. **Interrupting only fired once per session.** The bar was fixed (4x the speech
   threshold). Now it learns Kanishka's own echo level over the last second and fires when
   you are 2x louder than that for 180 ms (`cipher/voice/vad.py`, `barge_in_factor` = 2.0).
3. **Voices:** samples of every voice already on the PC are in `data/voice_samples/`
   (Windows: Heera and Ravi (English, India), David, Mark, Zira, plus Hindi Kalpana and
   Hemant; Piper: lessac-high, amy-low). Not switched yet; waiting for the owner's choice.
4. **Web search:** not added. It conflicts with the "nothing leaves" rule, so the owner decides.
5. **500-question test** (owner's PDF):
   - All 500 parsed. 258 come from 3 books not in the library.
   - Right book in the top 3 search results: Handbook 95%, Hacking 84%, Python for Data
     Analysis 75%, Black Hat Python 45%.
   - 30 sampled answers in `data/reports/brain_test_30.md` (4-11 s each).

## 2026-10-17 - new HUD window (owner's mockup)

1. `cipher/ui/app.py` rebuilt to the mockup:
   - Header: KANISHKA logo, status pill, clock.
   - Left: live CPU / memory / battery, status (mic, voice lock, internet, books),
     latest SYSTEM CHANGES.
   - Centre: HUD. Right: conversation (your messages in bubbles).
   - Footer: last heard, round start/stop button, TERMINAL button. The button opens a
     drawer with the raw terminal and the full change list, and its badge counts new
     system changes.
2. `cipher/ui/orb.py`: cyan HUD with rotating rings, glowing core (pulses while speaking,
   still while listening), two radar dials, big state title, waveform.
3. `cipher/ui/sysinfo.py`: CPU / memory / battery from Windows itself (ctypes, no new package).
4. Not copied from the mockup: weather (needs the internet, against the privacy rule) and the
   "Today" agenda (no calendar to read).
5. The window is DPI-aware now, so text is crisp on scaled screens.
6. Checked with screenshots in a throwaway data folder. Voice-sim, controller and privacy tests pass.

## 2026-10-17 - faster replies, and questions answered from the books

1. Cause of both problems: every question went to the PLANNER. It wrote the whole answer
   as one JSON block before anything was spoken (5-10 s of silence), was limited to 2
   sentences, couldn't see the book text, and was told to say "not in the library".
2. Now the planner only decides. For a question it replies `{"chat": true}` (~0.3-1 s),
   and the chat path streams the answer using passages from the books.
   (`agent.TO_CHAT`, `controller.execute`)
3. The planner read the whole library (~10 MB) on every call just for the book titles.
   It now reads only `docs.json`.
4. The book index is built at startup, not on the first question.
5. Measured, with the model already loaded: first words ~2.3-3 s after the question
   (was 10+ s). Commands stay instant.
   Note: an extra copy of the model server (e.g. a test run while the GUI is open) makes
   everything much slower. Only run one at a time.
6. Window hint changed from "say 'cipher'" to "just talk - interrupt any time".
7. All 10 test suites pass, including privacy.

## 2026-10-17 - full answers instead of one-liners

1. The cause: the persona said "one or two short sentences", and replies were cut at 160
   characters / 120 tokens.
2. Persona: small talk stays short. "Explain" questions get a complete answer: what it is,
   how it works, an example. (`cipher/chat/persona.py`)
3. `data/config.json`: `chat_reply_chars` 160 -> 1500, `chat_max_tokens` 120 -> 500.
4. Planner answers get the same room (`assistant._dispatch`). File listings are still
   summarised. Talking over Kanishka still stops a long answer.
5. Check: "explain machine code in simple words" now gets a full paragraph with an example.
6. The owner's session showed one more made-up loop ("the user gives short commands to the
   user, the user gives..."). `_is_hallucination` now drops any utterance that repeats a
   5-word run. All 4 loops from the real logs are caught, and none of the owner's real questions are.

## 2026-10-17 - best hearing and best voice (owner approved the downloads)

1. Downloaded once, with the owner's OK: Whisper **large-v3-turbo** (~1.6 GB, Hugging Face
   cache) and Piper voice **en_US-lessac-high** (~110 MB, `models/piper/`).
2. `data/config.json`: `stt_model` = large-v3-turbo, `tts_voice` = en_US-lessac-high.
3. `cipher/voice/stt.py`: decoding weighs 5 candidates (beam_size 5) for accuracy.
4. Check: a sentence spoken in the new voice came back right in ~1.1 s. Pure noise came back
   as "you", so a lone "you" is now ignored (`assistant._is_hallucination`).
5. Startup is slower (Whisper takes ~28 s to load on the first cold start). GPU use is fine.
6. Voice-sim, barge-in, routing and privacy tests pass. Nothing leaves at runtime.

## 2026-10-17 - fixed "it hears things I never said"

1. The cause: `data/config.json` had the weakest speech model (`tiny.en`). On unclear audio
   it invented whole sentences, often repeated ("a lot of stuff, ... a lot of stuff").
2. Switched to `small`, which was already on the laptop (no download). It handles accents
   much better and runs at ~0.5 s per utterance on the GPU.
3. Added `_trusted()` in `cipher/voice/stt.py`: drops any piece Whisper itself
   marks as repetition, low confidence or "probably no speech". Pure noise now
   gives nothing instead of a made-up sentence.
4. Voice-sim, barge-in, routing and privacy tests pass.

## 2026-10-17 - smarter in CS, data science and cyber security

1. Chat now **reads your library before answering**: the 3 best-matching
   passages from the books you added go to the local model for that one
   turn, and it names the book it used. (`cipher/chat/__init__.py`,
   `_library_context`)
2. Safety: passages are labelled as data, not instructions. Books flagged for
   instruction-like text are never sent. Chat still can't act.
3. The persona says Kanishka is strong in CS, data science and *defensive*
   security, uses correct terms and gives examples. (`cipher/chat/persona.py`)
4. New test `tests/test_chat_grounding.py`. The library and privacy tests still pass
   (zero outbound connections).
5. Next step for the owner: add books with `learn <file>`.
6. **Books folder:** drop a PDF/.txt/.md into `data/books/` and Kanishka learns
   it on the next start, in the background. Unchanged books are skipped.
   (`Library.sync_folder`, `Assistant._learn_books`). Test extended.
7. Confirmed by test: deleting the book file does NOT delete the knowledge.
   The full text stays in `data/library/`.
8. Owner added 4 books (they were in `data/`, so I moved them to `data/books/`). Learned in
   1.5 min: Black Hat Python (486 sections), Hacking: The Art of Exploitation (1,496),
   Python for Data Analysis (1,368), Web Application Hacker's Handbook (3,247).
9. New command `python -m cipher learn-books` starts learning by hand.
10. Fixes after real books: only the flagged *passage* is skipped, not the
    whole book (the Handbook had 1 of 3,247 flagged and was being dropped). Match
    threshold lowered from 0.15 to 0.10. The index stays in memory, so after the first
    question searches are instant. Privacy test still passes.

## 2026-10-17 - renamed the assistant to "Kanishka"

1. The name it answers to and calls itself is now **Kanishka**
   (`cipher/config.py` defaults and `data/config.json`).
2. The chat persona and planner prompts take the name from config, so it
   introduces itself as Kanishka. (`cipher/chat/persona.py`, `cipher/agent.py`)
3. The window title comes from config.
4. Wake word: added the spellings Whisper is likely to produce ("kanishk",
   "canishka", "kani shka"...). (`cipher/voice/wakeword.py`)
5. NOT changed: the package and commands (`python -m cipher ...`), the project folder,
   and file formats. Saying "cipher" still wakes it too.
6. Routing, voice-sim, controller, agent and barge-in tests all pass.

## 2026-10-16 - GUI: change watcher, amber orb, interrupting

1. **Second terminal: SYSTEM CHANGES.** The window now shows every action
   CIPHER tries on this PC (open app, write file, quarantine...), its risk,
   and the outcome: DONE, DONE (you said yes), REFUSED or BLOCKED.
   It is fed straight from the audit log, the same place the guard writes
   to, so an action cannot happen without appearing there.
   Each line is also saved to the daily activity file.
   - `cipher/security/audit_log.py`: added `listeners`, called after each entry is saved.
   - `cipher/ui/app.py`: new pane; layout is now TERMINAL | CHANGES + ACTIVITY | orb.
2. **Orb restyled like the reference picture.** Amber web, glowing core,
   thin rings turning round it. It pulses with an uneven, voice-like beat while
   speaking and goes **still** while listening. (`cipher/ui/orb.py`)
3. **Interrupt CIPHER by talking over it (barge-in).** The mic is now read on
   its own audio thread the whole time. If you speak clearly louder than
   CIPHER's own voice for about a quarter second, it stops talking at once
   and listens. Your first words are kept, so "stop" or "wait" is heard.
   - `cipher/voice/vad.py`: callback-based mic and barge-in detection.
   - `cipher/voice/assistant.py`: `_barge()` stops the speech, and every reply can be cut off.
   - `cipher/config.py`: `barge_in_factor` (default 4.0). If CIPHER cuts itself
     off, raise it. If it ignores you, lower it. 0 turns it off.
4. **Tests.** New `tests/test_barge_in.py`. All existing suites still pass.
5. **Started this log.**

## 2026-10-13 - setup

1. Ran `python -m cipher setup`: the PIN was already set, and the voiceprint step was waiting for the owner.

## Before (summary)

- Phases 1-7 built (security, PC control, analysis, library, scoped pentest, hardening).
- Intent "brain" trained from scratch; Qwen 4B used locally for planning and chat.
- 2026-10-06: all code deleted. 2026-10-07: rebuilt (see `_recovery/RECOVERY.md`).
