"""How a streamed reply is cut into spoken pieces, and what the voice reads.

The first piece may end at a clause so the first sound comes sooner; Hindi's
"।" ends a sentence. Run:  ./.venv/Scripts/python.exe tests/test_speech_chunks.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cipher  # noqa: E402
from cipher.chat.client import sentences  # noqa: E402
from cipher.voice.tts import speakable  # noqa: E402

long = ("A buffer overflow happens when a program tries to store more data in a memory buffer "
        "than it was designed to hold, causing the extra data to spill over. It is dangerous.")
out = list(sentences(iter(long[i:i + 3] for i in range(0, len(long), 3))))
# 70+ characters with no comma yet: the first piece ends before a joining word.
assert out[0].endswith("memory buffer") and out[1].startswith("than it was") \
    and len(out) == 3, out
assert list(sentences(iter(["Well, a buffer overflow is an old memory bug, and it still matters."]))) == \
    ["Well, a buffer overflow is an old memory bug,", "and it still matters."]   # a comma wins
# Short openings are not chopped: "Sure," alone would sound clipped.
assert list(sentences(iter(["Sure, sir. I am fine, thank you."]))) == \
    ["Sure, sir.", "I am fine, thank you."]
assert list(sentences(iter("जी हाँ सर, मैं ठीक हूँ। आप कैसे हैं?"))) == \
    ["जी हाँ सर, मैं ठीक हूँ।", "आप कैसे हैं?"]

# A stop that is not an ending keeps the sentence in one piece.
assert list(sentences(iter(["Use a tool, e.g. Nmap. Ask Dr. Rao about U.S. law. Done."]))) == \
    ["Use a tool, e.g. Nmap.", "Ask Dr. Rao about U.S. law.", "Done."]
assert list(sentences(iter(["Two steps. 1. Open it. 2. Save it."]))) == \
    ["Two steps.", "1. Open it.", "2. Save it."]
assert list(sentences(iter(["It came out in 2024. Then it grew."]))) == \
    ["It came out in 2024.", "Then it grew."]

# No comma for 80+ characters: the first piece ends before a joining word, so
# the first sound does not wait for a 150-character sentence.
nocomma = ("I cannot tell you how to get into WiFi networks that belong to other people "
           "because that is against the law and it is not what I am here for. Sorry.")
out = list(sentences(iter(nocomma[i:i + 4] for i in range(0, len(nocomma), 4))))
assert out[0] == ("I cannot tell you how to get into WiFi networks that belong to "
                  "other people"), out
assert out[1].startswith("because that is") and out[-1] == "Sorry.", out
assert " ".join(out) == nocomma, out            # nothing lost, nothing added

# What the voice reads: no markdown or code marks, a link by its site name.
assert speakable("**Bold**: run `ipconfig /all` - see https://www.example.com/a/b?c=d.") == \
    "Bold : run ipconfig /all - see example.com", speakable("**Bold**: run `ipconfig /all` - see https://www.example.com/a/b?c=d.")
assert speakable("# Heading\n- C# and snake_case") == "Heading - C# and snake case"
assert speakable("मैं ठीक हूँ।") == "मैं ठीक हूँ।"

# Windows must not throttle the voice when CIPHER's window is in the background.
if sys.platform == "win32":
    assert cipher._full_speed(), "could not opt out of Windows power throttling"
print("test_speech_chunks: OK")
