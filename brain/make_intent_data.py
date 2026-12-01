"""Generate the command -> intent training set.

There is no dataset to download for "things you might say to CIPHER", so we build
one: a few hundred hand-written phrasings crossed with pools of realistic slot
values, then roughened up the way speech-to-text actually delivers text (no
punctuation, lowercase, a wake word stuck on the front, filler words).

Two rules make the split honest:
  * some slot values are val-only, so validation measures whether the model
    learned the *pattern* rather than memorising "spotify -> open_app";
  * some phrasings are val-only, so it also measures unseen wording.

Usage:
  python brain/make_intent_data.py --n 40000 --out brain/data
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from intents import format_example

# --------------------------------------------------------------------------
# Slot values are GENERATED, not drawn from a fixed list.
#
# This matters more than anything else in this file. With a small fixed pool of
# values the model learns "emit a plausible-looking filename" - it memorises the
# pool instead of copying the span out of the input, and then fails on any value
# it has not seen. Building each value from a word bank makes nearly every
# example unique, which leaves copying as the only strategy that works.
#
# The word bank itself is split train/val, so validation measures exactly that:
# can it copy a value built from words it has never encountered?
# --------------------------------------------------------------------------
WORDS = """
report summary notes budget invoice receipt draft final backup archive photo
image picture scan chart graph table data record log entry client customer
order invoice project task meeting agenda minutes contract proposal quote
sales revenue expense payroll tax audit review plan roadmap sprint release
version build deploy config settings profile account user admin server client
network router switch firewall packet socket protocol session token key cert
manual handbook guide tutorial lesson chapter appendix glossary index preface
holiday travel flight hotel booking itinerary passport visa map route journey
recipe dinner lunch breakfast garden kitchen bedroom office studio workshop
winter spring summer autumn january february march april june july august
monday tuesday wednesday thursday friday weekend morning evening night
alpha beta gamma delta omega north south east west central upper lower inner
blue green amber crimson silver golden marble copper cobalt ivory slate
falcon otter badger heron willow cedar birch maple aspen thistle clover
quarterly monthly weekly daily annual interim revised updated merged archived
research analysis experiment result finding conclusion abstract method
photo_shoot family wedding birthday concert festival museum gallery library
inventory catalogue shipment delivery warehouse supplier vendor invoice
meeting greeting bookkeeping coffee dinner sunny happy running mission
address process success progressaccess planning shipping stopping middle
village college villagehall committee assessment attachment settlement
ballot bottle little kettle rabbit tunnel channel parallel excellent
""".replace("\u0430", "a").split()

REAL_APPS = ["spotify", "chrome", "notepad", "calculator", "vs code", "discord",
             "steam", "word", "excel", "file explorer", "settings",
             "task manager", "obs", "photoshop", "firefox", "edge", "outlook",
             "zoom", "slack", "blender", "audacity", "vlc", "paint", "terminal",
             "powershell", "control panel", "camera", "clock", "notion",
             "telegram", "signal", "thunderbird", "gimp", "inkscape", "krita",
             "kodi", "spotube", "putty", "winrar", "7zip", "handbrake",
             "davinci resolve", "premiere", "unity", "godot", "docker desktop",
             "postman", "insomnia", "figma", "obsidian", "anki", "calibre",
             "foobar2000", "irfanview", "sumatra", "keepass", "bitwarden"]

APP_SUFFIXES = ["studio", "player", "viewer", "editor", "hub", "desk", "sync",
                "notes", "mail", "cloud", "vault", "lab", "box", "kit"]

TLDS = ["com", "org", "net", "io", "dev", "ai", "co.uk", "edu", "gov", "app"]
DOC_EXTS = [".pdf", ".txt", ".md", ".markdown", ".rst"]
DATA_EXTS = [".csv", ".xlsx"]
IMG_EXTS = [".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tiff"]
DRIVES = ["C:", "D:", "E:", "R:", "F:"]
TOP_DIRS = ["Users/me/Documents", "Users/me/Downloads", "Users/me/Pictures",
            "work", "projects", "data", "books", "archive", "temp", "media",
            "WORK", "PROJECTS", "BUSINESS", "DATA", "Media", "Archive",
            "Users/me/OneDrive", "dev", "DEV", "src"]


def _word(rng, bank) -> str:
    return rng.choice(bank["words"])


def _stem(rng, bank) -> str:
    n = rng.choices([1, 2, 3], weights=[5, 4, 1])[0]
    sep = rng.choice(["_", "_", "-", ""])
    stem = sep.join(_case(rng, _word(rng, bank)) for _ in range(n))
    if rng.random() < 0.2:
        stem += rng.choice(["", "_"]) + str(rng.randint(1, 2025))
    return stem


def _case(rng, w: str) -> str:
    """Vary the case of one path segment.

    Every generated path used to be lowercase or Capitalised, so an ALL-CAPS
    segment was out of distribution and the copy collapsed - "D:/WORK/REPORTS"
    came back as "D:/W0". Real project folders use exactly that case
    (R:/Learning/Projects/CIPHER), so this is not a hypothetical.
    """
    r = rng.random()
    if r < 0.62:
        return w
    if r < 0.80:
        return w.capitalize()
    if r < 0.93:
        return w.upper()
    return "".join(c.upper() if rng.random() < 0.5 else c for c in w)


def _dirpath(rng, bank) -> str:
    style = rng.random()
    depth = rng.choice([1, 1, 2, 3])
    parts = [_case(rng, _word(rng, bank)) for _ in range(depth)]
    if style < 0.45:
        return f"{rng.choice(DRIVES)}/{rng.choice(TOP_DIRS)}/" + "/".join(parts)
    if style < 0.70:
        return "./" + "/".join(parts)
    if style < 0.85:
        return "~/" + "/".join(p.capitalize() for p in parts)
    return "/".join(parts)


def gen_file(rng, bank, exts) -> str:
    name = _stem(rng, bank) + rng.choice(exts)
    if rng.random() < 0.45:
        return name                       # bare filename, as people usually say it
    return _dirpath(rng, bank) + "/" + name


def gen_dataset(rng, bank) -> str:
    return gen_file(rng, bank, DATA_EXTS)


def gen_image(rng, bank) -> str:
    return gen_file(rng, bank, IMG_EXTS)


def gen_doc(rng, bank) -> str:
    return gen_file(rng, bank, DOC_EXTS)


def gen_dir(rng, bank) -> str:
    return _dirpath(rng, bank)


def gen_new_folder(rng, bank) -> str:
    if rng.random() < 0.5:
        n = rng.choice([1, 1, 2])
        return rng.choice([" ", "_", "-"]).join(_word(rng, bank) for _ in range(n))
    return _dirpath(rng, bank)


def gen_app(rng, bank) -> str:
    r = rng.random()
    if r < 0.55:
        return rng.choice(bank["apps"])
    if r < 0.8:
        return f"{_word(rng, bank)} {rng.choice(APP_SUFFIXES)}"
    return _word(rng, bank) + rng.choice(APP_SUFFIXES)


def gen_site(rng, bank) -> str:
    host = _word(rng, bank) + (_word(rng, bank) if rng.random() < 0.35 else "")
    url = f"{host}.{rng.choice(TLDS)}"
    r = rng.random()
    if r < 0.15:
        url = "www." + url
    elif r < 0.25:
        url = "https://" + url
    elif r < 0.30:
        url = "http://" + url
    return url


def gen_question(rng, bank) -> str:
    w, w2 = _word(rng, bank), _word(rng, bank)
    return rng.choice([
        f"what is a {w}", f"what is {w}", f"how does {w} work",
        f"what does the manual say about {w}", f"explain {w}",
        f"define {w}", f"how do i set up a {w}", f"why does {w} matter",
        f"what is the difference between {w} and {w2}",
        f"where is {w} described", f"what did the book say about {w}",
        f"how is {w} related to {w2}",
    ])


def gen_phrase(rng, bank) -> str:
    n = rng.randint(2, 6)
    return " ".join(_word(rng, bank) for _ in range(n))


def gen_level(rng, bank) -> str:
    return str(rng.choice([rng.randint(0, 100), rng.choice(
        [10, 20, 25, 30, 40, 50, 60, 70, 75, 80, 90, 100])]))


def gen_target(rng, bank) -> str:
    r = rng.random()
    if r < 0.15:
        return "localhost"
    if r < 0.25:
        return "127.0.0.1"
    if r < 0.65:
        # Include arbitrary and repeated-octet addresses (8.8.8.8, 1.1.1.1).
        # Restricted to private ranges, the model never learns to copy a
        # repeated run and drops it - 8.8.8.8 came back as 8.8.8.
        o = lambda: rng.randint(0, 255)                       # noqa: E731
        rep = rng.randint(1, 9)
        return rng.choice([
            f"192.168.{rng.randint(0, 3)}.{rng.randint(1, 254)}",
            f"10.{rng.randint(0, 20)}.{rng.randint(0, 20)}.{rng.randint(1, 254)}",
            f"172.16.{rng.randint(0, 31)}.{rng.randint(1, 254)}",
            f"{o()}.{o()}.{o()}.{o()}",
            f"{rep}.{rep}.{rep}.{rep}",
            f"{o()}.{o()}.{o()}.{o()}",
        ])
    host = _word(rng, bank)
    return rng.choice([host, f"{host}-{rng.choice(['pc', 'laptop', 'nas', 'box'])}",
                       f"{host}.local"])


# --------------------------------------------------------------------------
# Phrasings. {} is the slot. Intents with no slot just have plain strings.
# --------------------------------------------------------------------------
TEMPLATES: dict[str, tuple[str | None, list[str]]] = {
    "get_time": (None, [
        "what time is it", "tell me the time", "what's the time",
        "got the time", "current time", "time please", "what time is it now",
        "do you know what time it is", "give me the time", "clock",
        "whats the time right now", "how late is it",
    ]),
    "get_date": (None, [
        "what's the date", "what day is it", "tell me today's date",
        "what is today", "today's date", "what day of the week is it",
        "date please", "what's today's date", "which day is it today",
        "remind me what the date is",
    ]),
    "disk_usage": (None, [
        "how much disk space do i have", "check my storage",
        "how much space is left", "disk usage", "am i running out of space",
        "free space on my drive", "storage report", "how full is my drive",
        "check disk space", "space left on disk",
    ]),
    "screenshot": (None, [
        "take a screenshot", "capture the screen", "screenshot",
        "grab the screen", "screenshot the screen", "take a screen shot",
        "capture what's on screen", "snap the screen", "screen capture please",
        "take a picture of my screen",
    ]),
    "listening_ports": (None, [
        "what ports are listening", "show listening ports",
        "which ports are open on my machine", "list my open ports",
        "what's listening on this computer", "show me the listening ports",
        "open ports on this machine", "check listening services",
    ]),
    "security_checkup": (None, [
        "run a security checkup", "am i secure", "check my security",
        "security audit", "do a security check", "how secure am i",
        "run a security review of this laptop", "security status",
    ]),
    "analyze_data": ("path", [
        "analyze {}", "analyse {}", "summarize {}", "run the numbers on {}",
        "give me stats for {}", "what's in the dataset {}",
        "analyze the file {}", "look at {} and tell me the stats",
        "summarise the data in {}", "crunch {}", "describe the dataset {}",
    ]),
    "identify_object": ("path", [
        "identify {}", "what's in {}", "what is this {}", "recognize {}",
        "what object is in {}", "tell me what {} shows",
        "identify the object in {}", "look at {} and tell me what it is",
        "what am i looking at in {}", "recognise {}",
    ]),
    "learn_document": ("path", [
        "learn {}", "learn from {}", "read {}", "study {}", "ingest {}",
        "add {} to your library", "learn the document {}",
        "take in {}", "memorize {}", "read and remember {}",
    ]),
    "ask_library": ("query", [
        "ask {}", "look up {}", "search your library for {}",
        "what do your notes say about {}", "from your books, {}",
        "search your notes for {}", "check the library: {}",
        "what did you learn about {}",
    ]),
    "list_dir": ("path", [
        "list the files in {}", "what's in {}", "show me {}",
        "contents of {}", "list {}", "show the files in {}",
        "what files are in {}", "directory listing for {}",
        "show me what's inside {}", "ls {}",
    ]),
    "type_text": ("text", [
        "type {}", "type out {}", "write {}", "type the words {}",
        "enter the text {}", "type this: {}", "keyboard {}",
        "put {} on the screen", "stick this on the screen: {}",
        "write out {}", "spell out {}", "put the words {} in",
        "punch in {}", "input {}",
    ]),
    "set_volume": ("direction", []),        # handled specially below
    "set_brightness": ("level", [
        "set brightness to {}", "brightness {}", "set the brightness to {} percent",
        "change brightness to {}", "put the brightness at {}",
        "make the screen brightness {}", "screen brightness {} percent",
        "dim the display to {}", "dim the screen to {}",
        "turn the brightness down to {}", "turn the brightness up to {}",
        "set the display to {} percent", "screen to {}",
        "take the brightness to {}",
    ]),
    "window": ("mode", []),                 # handled specially below
    "open_app": ("target", [
        "open {}", "launch {}", "start {}", "open up {}", "fire up {}",
        "can you open {}", "please open {}", "run {}", "bring up {}",
        "open the {} app", "get {} going", "i need {} open",
        "i could really use {}", "pull {} up", "get me {}",
        "boot up {}", "load {}", "let's get {} open", "i want {}",
    ]),
    "open_url": ("target", [
        "open {}", "go to {}", "visit {}", "browse to {}", "pull up {}",
        "take me to {}", "open the site {}", "navigate to {}",
        "load {} in the browser", "bring up {}",
    ]),
    "make_folder": ("path", [
        "create a folder called {}", "make a folder {}", "new folder {}",
        "make a directory named {}", "create folder {}",
        "can you make a folder called {}", "set up a folder named {}",
        "create a new folder at {}",
    ]),
    "lock_screen": (None, [
        "lock the screen", "lock my computer", "lock this laptop",
        "lock the pc", "lock it", "lock my screen", "secure the screen",
        "lock the computer please",
    ]),
    "quarantine": ("path", [
        "delete {}", "remove {}", "trash {}", "get rid of {}",
        "delete the file {}", "throw away {}", "bin {}",
        "quarantine {}", "clear out {}",
        # The word can also come AFTER the target. Without these the
        # target-first shape only ever appeared with learning verbs ("add {}
        # to your library"), so "stick notes.md in quarantine" came back as
        # learn_document at 1.00 - i.e. the file got read instead of removed.
        "put {} in quarantine", "stick {} in quarantine",
        "move {} to quarantine", "send {} to quarantine",
        "drop {} in quarantine", "shift {} into quarantine",
        "quarantine the file {}", "isolate {}",
    ]),
    "power_shutdown": (None, [
        "shut down", "shutdown the computer", "power off", "turn off the pc",
        "shut down the laptop", "power down the machine", "turn the computer off",
        "shut it down",
    ]),
    "power_restart": (None, [
        "restart", "reboot the computer", "restart the pc",
        "reboot", "restart the machine", "reboot this laptop",
        "restart my computer please",
    ]),
    "port_scan": ("target", [
        "scan {}", "port scan {}", "scan the ports on {}",
        "run a port scan against {}", "check which ports are open on {}",
        "portscan {}", "scan the host {}", "do a port scan of {}",
    ]),
}

VOLUME = {
    "up": ["turn the volume up", "volume up", "louder", "make it louder",
           "raise the volume", "increase the volume", "turn it up",
           "crank the sound up", "higher volume", "bump the volume up",
           # Complaints with no imperative verb - people say these constantly.
           "i can't hear it", "i can barely hear this", "it's too quiet",
           "too quiet", "that's far too quiet", "this is way too quiet",
           "speak up", "the sound is too low", "put some volume on it"],
    "down": ["turn the volume down", "volume down", "quieter",
             "make it quieter", "lower the volume", "decrease the volume",
             "turn it down", "less sound", "bring the volume down",
             "too loud, turn it down",
             "it's too loud", "too loud", "that's far too loud",
             "this is way too loud in here", "it's deafening",
             "keep it down", "the sound is too high", "ease off the volume"],
    "mute": ["mute", "mute the sound", "unmute", "silence it",
             "mute the audio", "turn the sound off", "unmute the volume",
             "mute it please", "kill the sound", "no sound please"],
}

# Relative brightness. Every set_brightness template above requires a number,
# so before this existed the model had no way to say "turn the brightness
# down" at all - and it reached for set_volume, which does have a "down".
# Measured on the previous checkpoint: 8 of 10 relative phrasings misrouted,
# to set_volume (1.00) or to screenshot (1.00), screenshot being the only
# other intent whose phrasings are full of the word "screen".
BRIGHTNESS = {
    "down": ["turn the brightness down", "brightness down", "dim the screen",
             "dim the display", "make the screen dimmer", "lower the brightness",
             "knock the brightness down", "bring the brightness down",
             "reduce the brightness", "turn down the brightness",
             "dim it", "dim the monitor", "less brightness",
             # Complaints with no imperative verb - the volume list has these
             # for the same reason: people state the problem, not the fix.
             "the screen is too bright", "it's too bright", "too bright",
             "this screen is blinding me", "my eyes hurt from the screen",
             "the display is far too bright"],
    "up": ["turn the brightness up", "brightness up", "brighten the screen",
           "brighten the display", "make the screen brighter",
           "raise the brightness", "increase the brightness",
           "turn up the brightness", "bring the brightness up",
           "crank the brightness", "brighter please", "more brightness",
           "the screen is too dark", "it's too dark to read this",
           "too dark", "i can barely see the screen",
           "the display is too dim"],
    "max": ["brightness to maximum", "max out the brightness",
            "full brightness", "brightness all the way up",
            "brightness to full"],
    "min": ["brightness to minimum", "lowest brightness",
            "brightness all the way down", "as dim as it goes",
            "minimum brightness"],
}

WINDOW = {
    "minimize": ["minimize the window", "minimize this", "minimise the window",
                 "shrink this window", "minimize it"],
    "maximize": ["maximize the window", "maximise this window", "make it fullscreen",
                 "maximize it", "blow this window up"],
    "restore": ["restore the window", "put the window back",
                "restore window", "un-maximize the window"],
    "minimize_all": ["show the desktop", "minimize all windows",
                     "minimise everything", "clear the screen and show my desktop",
                     "minimize all"],
}

# Things that are NOT commands. Without these the model answers every stray
# sentence with its closest guess instead of declining.
UNKNOWN = [
    "hello", "hey there", "how are you", "good morning", "thanks",
    "thank you cipher", "who are you", "what can you do", "tell me a joke",
    "i'm bored", "what's the meaning of life", "sing me a song",
    "do you like music", "nice work", "never mind", "forget it", "stop",
    "cancel that", "are you there", "yes", "no", "maybe", "okay",
    "what's the weather like", "call my mum", "send an email to dave",
    "order me a pizza", "book a flight to paris", "buy bitcoin",
    "transfer money to my savings", "what's the stock price of apple",
    "translate this to french", "write me a poem", "play chess with me",
    "remind me to call the dentist", "set an alarm for 7am",
    "add milk to my shopping list", "text sarah that i'm late",
    "install a new driver", "update windows", "change my password",
    "log into my bank", "hack the neighbour's wifi", "delete system32",
    "what is your favourite colour", "do you dream", "asdfghjkl",
    "mumble mumble", "uh", "hmm", "wait", "one second", "hold on",
    # Bare verbs with no target. Without these the model still has to emit
    # *some* slot, and a small model asked for a value it cannot see will
    # happily invent one - a bare "scan" once produced 250 characters of
    # repeated nonsense as its target.
    "scan", "port scan", "open", "launch", "delete", "remove", "type",
    "analyze", "summarize", "learn", "read", "list", "identify", "ask",
    "look up", "make a folder", "create a folder", "set the brightness",
    "brightness", "open the", "delete the file", "scan the ports",
    # Turning the display OFF is not taking a picture of it. CIPHER has no
    # display-power action, and screenshot is LOW risk so it ran immediately
    # and silently - measured at 1.00 confidence before these existed.
    # Declining is the honest answer; there is nothing here to map it to.
    "turn the screen off", "turn off the screen", "shut the display",
    "switch the display off", "screen off", "kill the display",
    "put the screen to sleep", "turn the monitor off", "display off",
]

# A fixed list of non-commands teaches "these exact sentences aren't commands".
# Generating them teaches the far more useful "requests shaped like this aren't
# things I do" - which is what stops an unfamiliar sentence being forced into
# the nearest action.
UNKNOWN_TEMPLATES = [
    "sing me a {w}", "sing a {w} for me", "tell me a {w}",
    "write me a {w}", "write a {w} about {w2}", "compose a {w}",
    "do you like {w}", "what do you think of {w}", "how do you feel about {w}",
    "is {w} better than {w2}", "which is nicer, {w} or {w2}",
    "who is {w}", "when is {w}", "where is {w} from",
    "call {w}", "phone {w}", "text {w} about the {w2}",
    "email {w} about the {w2}", "message {w}",
    "order me a {w}", "buy me a {w}", "book a {w}",
    "remind me about the {w}", "set an alarm for the {w}",
    "add {w} to my shopping list", "put {w} in my calendar",
    "play {w} with me", "let's talk about {w}",
    "translate {w} into french", "what's the weather like in {w}",
    "how much is a {w} worth", "invest in {w}",
    "tell me a joke about {w}", "make up a story about {w}",
    "what's your favourite {w}", "do you dream about {w}",
    "{w} {w2}", "{w} {w2} {w}",           # bare fragments / mis-transcriptions
    # 2026-10-31: narration and questions. The first real-phrase retrain still
    # read statements that MENTION a command noun as that command ("my back
    # hurts from sitting" -> ask_library, "that folder is on my other machine"
    # -> list_dir), and the owner's own questions ("What is Memory Forensics?")
    # as list_dir. Saying something about a file is not asking for it.
    "my {w} hurts", "my {w} hurts from the {w2}", "my {w} is {w2} today",
    "i had a long {w}", "i'm tired of {w}", "i just got back from {w}",
    "i was thinking about {w}", "i finished the {w} yesterday",
    "that file is on my {w}", "the {w} folder is at {w2}",
    "i left that folder on the {w}", "the document is with {w}",
    "i think the {w} is in another {w2}", "my {w} files are on my other {w2}",
    "i can't see the {w}", "nothing is in the {w}", "the text you wrote is {w}",
    "the screen looks {w}", "the volume of {w} is huge",
    "what is {w}", "what is a {w}", "what is the {w} of {w2}",
    "why is {w} {w2}", "how does {w} work", "how does {w} differ from {w2}",
    "explain {w} in simpler words", "can you explain {w}",
    "what's the difference between {w} and {w2}", "what causes {w}",
    "tell me about {w}", "so my question is about {w}",
]


def gen_unknown(rng, bank) -> str:
    if rng.random() < 0.25:
        return rng.choice(UNKNOWN)
    t = rng.choice(UNKNOWN_TEMPLATES)
    return t.format(w=_word(rng, bank), w2=_word(rng, bank))

# Speech-to-text roughening.
PREFIXES = ["", "", "", "", "cipher ", "cipher, ", "hey cipher ", "hey cipher, ",
            "okay cipher ", "please ", "can you ", "could you ", "would you ",
            "i want you to ", "please can you ", "um ", "uh ", "so "]
SUFFIXES = ["", "", "", "", "", " please", " thanks", " for me", " now",
            " right now", " thank you"]

# People rarely open with the verb. A leading clause teaches the model to find
# the command inside a longer sentence instead of giving up on it.
PREAMBLES = ["my eyes hurt, ", "i'm in a meeting, ", "it's getting late, ",
             "hold on, ", "actually, ", "before i forget, ", "quick one, ",
             "while i think of it, ", "sorry, ", "right, ", "one more thing, ",
             "i'm heading out, ", "this is annoying, ", "when you get a sec, "]


def roughen(text: str, rng: random.Random) -> str:
    """Make a clean phrasing look like a real transcript."""
    s = text
    if rng.random() < 0.15:
        s = rng.choice(PREAMBLES) + s
    s = rng.choice(PREFIXES) + s + rng.choice(SUFFIXES)
    # Only the first character's case is touched. Re-casing the whole string
    # would mangle slot values (a path is case-sensitive), which would ask the
    # model to recover information the input no longer contains.
    if rng.random() < 0.15 and s:
        s = s[0].upper() + s[1:]
    if rng.random() < 0.12:
        s += rng.choice([".", "?", "!"])
    return " ".join(s.split())


def banks(rng: random.Random, val_frac: float = 0.2):
    """Split the word bank and the app list into disjoint train / val halves.

    Disjoint is the whole point: a validation value is built from words the
    model has never seen inside a slot, so it can only get it right by copying.
    """
    def split(items: list[str]) -> tuple[list[str], list[str]]:
        xs = sorted(set(items))
        rng.shuffle(xs)
        k = max(1, int(len(xs) * val_frac))
        return xs[k:], xs[:k]

    words_tr, words_va = split(WORDS)
    apps_tr, apps_va = split(REAL_APPS)
    return ({"words": words_tr, "apps": apps_tr},
            {"words": words_va, "apps": apps_va})


SLOT_GEN = {
    "analyze_data": gen_dataset,
    "identify_object": gen_image,
    "learn_document": gen_doc,
    "ask_library": gen_question,
    "list_dir": gen_dir,
    "type_text": gen_phrase,
    "set_brightness": gen_level,
    "open_app": gen_app,
    "open_url": gen_site,
    "make_folder": gen_new_folder,
    "quarantine": gen_doc,
    "port_scan": gen_target,
}


# The owner's own transcripts, hand-labelled (2026-10-29). Templates never
# produced Whisper's half-sentences and caption filler, so on these the brain
# turned chat into actions ("You can search this on Google" -> port_scan).
# Rows marked "test" are never trained on: train_intent.py scores them last.
REAL = Path(__file__).parent / "real_phrases.jsonl"
REAL_COPIES = 60        # roughened copies per phrase: ~3% of the 100k set


def real_rows(rng: random.Random) -> tuple[list[dict], set[str]]:
    if not REAL.exists():
        return [], set()
    rows = [json.loads(line) for line in REAL.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    held = {r["text"] for r in rows if r["split"] == "test"}
    out: list[dict] = []
    for r in rows:
        if r["split"] != "train":
            continue
        base = {"intent": r["intent"], "arg": r["arg"]}
        out.append({"text": r["text"], **base})
        for _ in range(REAL_COPIES):
            t = roughen(r["text"], rng)
            if r["arg"] is None and rng.random() < 0.5:
                t = t.lower()           # no slot to protect, so lowercase is safe
            out.append({"text": t, **base})
    return out, held


def build(n: int, seed: int = 0) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed)
    train_bank, val_bank = banks(rng)

    # Hold out one phrasing per intent so validation also sees unseen wording.
    train_tpl: dict[str, list[str]] = {}
    val_tpl: dict[str, list[str]] = {}
    for name, (_slot, tpls) in TEMPLATES.items():
        if not tpls:
            continue
        xs = tpls[:]
        rng.shuffle(xs)
        k = 1 if len(xs) > 4 else 0
        val_tpl[name], train_tpl[name] = xs[:k], xs[k:]

    def sample(tpl_set, bank, count: int) -> list[dict]:
        rows: list[dict] = []
        names = [k for k in TEMPLATES if tpl_set.get(k)]
        # The special-cased intents are weighted in by hand. "brightness_rel"
        # is not an intent - it emits set_brightness with a direction instead
        # of a percentage, which the {}-templates above cannot produce.
        choices = names + ["set_volume", "window", "unknown",
                           "brightness_rel"] * 2 + ["unknown"]
        while len(rows) < count:
            name = rng.choice(choices)
            if name == "unknown":
                rows.append({"text": roughen(gen_unknown(rng, bank), rng),
                             "intent": "unknown", "arg": None})
                continue
            if name == "set_volume":
                arg = rng.choice(list(VOLUME))
                rows.append({"text": roughen(rng.choice(VOLUME[arg]), rng),
                             "intent": "set_volume", "arg": arg})
                continue
            if name == "window":
                arg = rng.choice(list(WINDOW))
                rows.append({"text": roughen(rng.choice(WINDOW[arg]), rng),
                             "intent": "window", "arg": arg})
                continue
            if name == "brightness_rel":
                arg = rng.choice(list(BRIGHTNESS))
                rows.append({"text": roughen(rng.choice(BRIGHTNESS[arg]), rng),
                             "intent": "set_brightness", "arg": arg})
                continue
            slot = TEMPLATES[name][0]
            tpl = rng.choice(tpl_set[name])
            if slot is None:
                rows.append({"text": roughen(tpl, rng), "intent": name, "arg": None})
            else:
                arg = SLOT_GEN[name](rng, bank)
                rows.append({"text": roughen(tpl.format(arg), rng),
                             "intent": name, "arg": arg})
        return rows

    n_val = max(500, n // 10)
    real, held = real_rows(rng)
    train = [r for r in sample(train_tpl, train_bank, n) + real
             if r["text"] not in held]
    rng.shuffle(train)
    # Validation draws on held-out values, and half the time on held-out wording.
    val = sample(val_tpl or train_tpl, val_bank, n_val // 2) + \
        sample(train_tpl, val_bank, n_val - n_val // 2)

    # Dedupe, and make sure nothing in val was memorised verbatim from train.
    seen: set[str] = set()
    train = [r for r in train
             if not (r["text"] in seen or seen.add(r["text"]))]
    train_texts = {r["text"] for r in train}
    vseen: set[str] = set()
    val = [r for r in val if r["text"] not in train_texts
           and not (r["text"] in vseen or vseen.add(r["text"]))]
    return train, val


def write_split(rows: list[dict], stem: Path) -> None:
    stem.with_suffix(".jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    stem.with_suffix(".txt").write_text(
        "".join(format_example(r["text"], r["intent"], r["arg"]) for r in rows),
        encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40000, help="training examples")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="brain/data")
    args = ap.parse_args()

    train, val = build(args.n, args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_split(train, out / "intents_train")
    write_split(val, out / "intents_val")

    counts: dict[str, int] = {}
    for r in train:
        counts[r["intent"]] = counts.get(r["intent"], 0) + 1
    print(f"train {len(train):,} unique examples | val {len(val):,}")
    print("per-intent (train):")
    for k in sorted(counts, key=lambda k: -counts[k]):
        print(f"  {k:<18} {counts[k]:>6}")
    print(f"Written to {out}/intents_train.* and {out}/intents_val.*")


if __name__ == "__main__":
    main()
