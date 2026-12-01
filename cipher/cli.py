"""Command line: `python -m cipher <command>`.

Rebuilt 2026-10-07. cmd_run, cmd_listen, cmd_log, cmd_identify, cmd_do,
cmd_chat, cmd_gui and the voice-enroll tail are the recovered originals; the
rest follow the command set recorded in the project notes. Heavy modules
(voice, chat, analysis) are imported inside the command that needs them.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from .config import DATA_DIR, Config
from .security.audit_log import AuditLog
from .security.identity import Identity

_ATTEST_PHRASE = "I OWN THIS OR HAVE WRITTEN PERMISSION"


# --- confirmation callbacks (typed, at the keyboard) -----------------------

def _confirm(prompt: str) -> bool:
    print(f"\n  {prompt}")
    return input("  Type 'yes' to confirm: ").strip().lower() in ("y", "yes")


def _second_factor(identity: Identity):
    def ask(prompt: str) -> bool:
        print(f"  {prompt}")
        return identity.verify_pin(getpass.getpass("  Enter PIN: "))
    return ask


def _new_secret(label: str, min_len: int) -> str | None:
    a = getpass.getpass(f"  New {label}: ")
    if len(a) < min_len:
        print(f"  Too short (at least {min_len} characters).")
        return None
    if getpass.getpass(f"  Repeat {label}: ") != a:
        print("  They don't match.")
        return None
    return a


def _controller():
    from .control.controller import Controller
    identity = Identity()
    return Controller(identity=identity), identity


# --- setup & identity ------------------------------------------------------

def cmd_enroll(args) -> int:
    identity = Identity()
    if identity.is_enrolled() and not getattr(args, "reset", False):
        print("A PIN is already set. Use --reset to change it.")
        return 1
    pin = _new_secret("PIN", 4)
    if pin is None:
        return 2
    identity.enroll_pin(pin)
    AuditLog().record("user", "enroll_pin", "second-factor PIN set", "authorized")
    print("  PIN saved (hashed; the PIN itself is never stored).")
    return 0


def _record_samples(n: int, seconds: float = 4.0) -> list:
    import numpy as np
    import sounddevice as sd
    samples = []
    print(f"  Speak naturally each time (a sentence or two). A quiet room helps.")
    for i in range(n):
        input(f"  Sample {i + 1}/{n}: press Enter, then speak for ~{seconds:.0f}s ...")
        audio = sd.rec(int(seconds * 16000), samplerate=16000, channels=1, dtype="float32")
        sd.wait()
        samples.append(np.squeeze(audio))
    return samples


def cmd_voice_enroll(args) -> int:
    """Record the owner's voiceprint; turns the owner voice lock ON."""
    from .voice.speaker_id import SpeakerVerifier
    sv = SpeakerVerifier(threshold=args.threshold)
    samples = _record_samples(args.samples)
    sv.enroll(samples)
    # Persist the strictness, or the run loop silently falls back to the default
    # and this flag is a lie.
    cfg = Config.load()
    cfg.voice_threshold = args.threshold
    cfg.save()
    AuditLog().record("user", "voice_enroll",
                      f"voiceprint enrolled from {len(samples)} samples "
                      f"(threshold {args.threshold})", "authorized")
    print(f"\nVoiceprint saved. Owner voice lock is now ON (threshold {args.threshold}).")
    print("Test it:  python -m cipher run")
    return 0


def cmd_setup(args) -> int:
    """PIN, then voiceprint, then (optionally) encryption - in one pass."""
    print("Step 1/3 - second-factor PIN (guards destructive actions)")
    if Identity().is_enrolled() and not args.reset:
        print("  already set - skipping (use --reset to change it)")
    elif cmd_enroll(args) != 0:
        return 2
    print("\nStep 2/3 - owner voiceprint (so only you can command it)")
    if input("  Record now? [Y/n] ").strip().lower() in ("", "y", "yes"):
        args.threshold, args.samples = Config.load().voice_threshold, 5
        try:
            cmd_voice_enroll(args)
        except Exception as e:
            print(f"  Skipped: {e}")
    print("\nStep 3/3 - encryption passphrase (lock/unlock, backups)")
    from .security import vault
    if vault.is_initialized():
        print("  already set - skipping")
    elif input("  Set one now? [Y/n] ").strip().lower() in ("", "y", "yes"):
        pw = _new_secret("passphrase", 8)
        if pw:
            vault.init(pw)
            print("  Passphrase set. 'python -m cipher lock' encrypts your data.")
    print("\nDone. Start talking:  python -m cipher run")
    return 0


def cmd_setup_gui(args) -> int:
    """Open the pop-up setup window (for when the terminal won't take input)."""
    try:
        from .enroll_gui import main as gui_main
        return gui_main()
    except Exception as e:
        print(f"Couldn't open the setup window: {e}")
        return 1


def cmd_gui(args) -> int:
    """Open the desktop window: listening orb, terminal, activity log."""
    from .ui.app import run_app
    return run_app()


def cmd_status(args) -> int:
    from .security import vault
    cfg = Config.load()
    audit = AuditLog()
    ok, msg = audit.verify()
    print(f"Assistant        : {cfg.assistant_name} (wake word '{cfg.wake_word}')")
    print(f"Data             : {DATA_DIR}")
    print(f"Airplane mode    : {'ON' if cfg.airplane_mode else 'off'}"
          f"{'  (news allowed)' if cfg.allow_web else ''}")
    print(f"Second factor    : {'PIN set' if Identity().is_enrolled() else 'NOT SET - run setup'}")
    print(f"Owner voice lock : {'ON' if (DATA_DIR / 'voiceprint.npy').exists() else 'off'}"
          f" (threshold {cfg.voice_threshold})")
    enc = ("LOCKED" if vault.is_locked() else "passphrase set (lockable)"
           if vault.is_initialized() else "not set up")
    print(f"Encryption       : {enc}")
    print(f"Trusted actions  : {', '.join(cfg.trusted_actions) or 'none'}"
          f"{'  (overridden: confirm_all_actions)' if cfg.confirm_all_actions else ''}")
    print(f"Audit entries    : {len(audit.entries())}")
    print(f"Audit chain      : {'OK' if ok else 'PROBLEM'} - {msg}")
    brain = (DATA_DIR.parent / "brain" / "out" / "intent" / "ckpt.pt").exists()
    print(f"Intent brain     : {'trained' if brain else 'not trained yet'}")
    try:
        from .chat import server
        m = server.find_model()
        print(f"Conversation     : {m.name + ' (local, on this machine)' if m else 'no model'}")
    except Exception:
        print("Conversation     : unavailable")
    return 0


# --- the audit log ---------------------------------------------------------

def _apply_log_filters(entries, args):
    from .security.logview import filter_entries
    return filter_entries(entries,
                          action=getattr(args, "action", None),
                          decision=getattr(args, "decision", None),
                          since=getattr(args, "since", None),
                          contains=getattr(args, "contains", None))


def cmd_log(args) -> int:
    audit = AuditLog()
    if args.log_cmd == "verify":
        ok, msg = audit.verify()
        print(("OK: " if ok else "PROBLEM: ") + msg)
        return 0 if ok else 2

    if args.log_cmd == "days":
        days = audit.days()
        if audit.legacy.exists():
            from .security.audit_log import _read
            print(f"  {audit.legacy.name:24} {len(_read(audit.legacy)):5} entries"
                  f"   (before rotation)")
        for day in days:
            print(f"  audit-{day}.jsonl{'':4} {len(audit.entries(day)):5} entries")
        if not days:
            print("  (no per-day logs yet - today's starts at the next action)")
        return 0

    day = getattr(args, "day", None)
    try:
        entries = audit.entries(day) if day else audit.entries()
    except ValueError:
        print(f"Not a date: {day!r}. Use YYYY-MM-DD, e.g. --day 2026-09-16.")
        return 2
    entries = _apply_log_filters(entries, args)

    if args.log_cmd == "summary":
        from .security.logview import summarize
        print(summarize(entries))
        return 0

    if args.log_cmd == "report":
        from .security.logview import html_report
        ok, msg = audit.verify()
        out = args.out or str(DATA_DIR / "activity-report.html")
        path = html_report(entries, out, ok, msg)
        print(f"HTML report written: {path}")
        return 0

    # show
    for e in entries[-args.last:]:
        print(f"#{e['seq']:<5} {e['ts'][:19]}  {e['actor']:<6} {e['action']:<16} "
              f"{e['decision']:<22} {e['detail']}")
    return 0


# --- voice -----------------------------------------------------------------

def cmd_say(args) -> int:
    from .voice.tts import Speaker
    Speaker(Config.load().tts_voice).say(" ".join(args.text))
    return 0


def cmd_listen(args) -> int:
    """Record from the mic and transcribe (push-to-talk, fixed window)."""
    cfg = Config.load()
    from .voice.stt import Transcriber
    print(f"Loading STT model '{cfg.stt_model}' ...")
    # Same name-biasing the run loop uses, so what you see here is what the wake
    # word actually gets. Without it this command was a misleading diagnostic.
    stt = Transcriber(
        cfg.stt_model,
        hotwords=cfg.assistant_name,
        initial_prompt=(f"The user gives commands to a voice assistant "
                        f"named {cfg.assistant_name}."),
        device=cfg.stt_device,
    )
    print(f"  speech-to-text on the {'GPU' if stt.device == 'cuda' else 'CPU'}")
    if stt.gpu_error:
        print(f"  (GPU not used: {stt.gpu_error})")
    input(f"Press Enter, then speak for ~{args.seconds:.0f}s ...")
    print("Listening...")
    text = stt.listen(args.seconds)
    print(f"\nHeard: {text!r}")
    if args.speak and text:
        from .voice.tts import Speaker
        try:
            Speaker(cfg.tts_voice).say(f"You said: {text}")
        except FileNotFoundError as e:
            print(f"(no voice: {e})")
    return 0


def cmd_run(args) -> int:
    """Start the always-listening assistant loop."""
    cfg = Config.load()
    from .voice.assistant import Assistant
    a = Assistant(
        cfg,
        speak=not args.no_speak,
        require_owner=not args.any_voice,
        verbose=not args.quiet,
    )
    try:
        a.run()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


# --- commands without voice ------------------------------------------------

def cmd_do(args) -> int:
    """Run a single laptop command through the guard (no voice needed)."""
    ctrl, identity = _controller()
    text = " ".join(args.command)
    res = ctrl.execute(text, _confirm, _second_factor(identity))
    print(res.message)
    return 0 if res.authorized or not res.handled else 2


def cmd_chat(args) -> int:
    """Talk to the local conversational model - no mic, no voice lock.

    This is the chat layer ONLY. It cannot run actions: use `do` for those.
    Handy for checking the model is alive and for tuning the persona without
    sitting through the voice loop.
    """
    from . import chat

    cfg = Config.load()
    if not chat.is_available():
        from .chat import server
        print("The conversational model isn't installed.")
        print(f"  llama-server: {server.find_binary() or 'MISSING'}")
        print(f"  model .gguf : {server.find_model() or 'MISSING'}")
        return 1

    def stream_reply(text: str, prefix: str) -> bool:
        """Print the reply sentence by sentence, as the model writes it."""
        stream = chat.reply_stream(text, cfg)
        if stream is None:
            print("(no reply - the model server could not be reached)")
            return False
        said = False
        for sentence in stream:
            print((prefix if not said else " ") + sentence, end="", flush=True)
            said = True
        print()
        return said

    if args.text:
        return 0 if stream_reply(" ".join(args.text), f"{cfg.assistant_name}: ") else 1
    print(f"Chatting with {cfg.assistant_name} (empty line to quit).")
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            break
        stream_reply(line, f"{cfg.assistant_name}: ")
    return 0


def cmd_chatbot(args) -> int:
    """The chat window: a ChatGPT-style page on 127.0.0.1, CIPHER's brain behind it."""
    from .ui import webchat
    return webchat.serve(port=args.port, open_browser=not args.no_browser,
                         public_hosts=args.public_host)


def cmd_chatbot_user(args) -> int:
    """Accounts for the chat window. Passwords are typed here, never shown,
    and stored only as salted scrypt hashes (data/chat_users.json)."""
    from datetime import datetime
    from .ui import webchat
    if args.op == "list":
        users = webchat._users()
        for name, rec in sorted(users.items()):
            print(f"  {name:20} {rec['role']:7} since {datetime.fromtimestamp(rec['created']):%Y-%m-%d}")
        print("" if users else "  No accounts yet: python -m cipher chatbot-user add <name> --owner")
        return 0
    if not args.name:
        print("Which account? e.g. python -m cipher chatbot-user add sahil --owner")
        return 2
    if args.op == "remove":
        ok = webchat.remove_user(args.name)
        print(f"Removed {args.name} - signed out everywhere." if ok else f"No account {args.name!r}.")
        return 0 if ok else 1
    role = "owner" if args.owner else "member"
    pw = getpass.getpass(f"  Password for {args.name} ({webchat.MIN_PASSWORD}+ characters): ")
    if getpass.getpass("  Again: ") != pw:
        print("They don't match - nothing changed.")
        return 1
    try:
        webchat.add_user(args.name, pw, role)
    except ValueError as e:
        print(f"Not saved: {e}.")
        return 1
    print(f"Saved {args.name.lower()} as {role}."
          + (" Members can chat, nothing else." if role == "member" else ""))
    return 0


def _via_controller(text: str) -> int:
    ctrl, identity = _controller()
    res = ctrl.execute(text, _confirm, _second_factor(identity))
    print(res.message)
    return 0 if res.handled else 2


def cmd_analyze(args) -> int:
    """Summarize a dataset (CSV/Excel) or identify an image."""
    return _via_controller(f"analyze {args.path}")


def cmd_identify(args) -> int:
    """Identify the main object in an image."""
    return _via_controller(f"identify {args.path}")


def cmd_learn(args) -> int:
    from .control import actions
    print(actions.learn_document(args.path))
    return 0


def cmd_learn_books(args) -> int:
    from .config import DATA_DIR
    from .knowledge.library import Library
    folder = DATA_DIR / "books"
    print(f"Reading new or changed books in {folder} ...")
    new = Library().sync_folder(folder)
    print(f"Learned {len(new)}: {', '.join(new)}" if new else "Nothing new to learn.")
    return 0


def cmd_ask(args) -> int:
    from .control import actions
    print(actions.ask_library(" ".join(args.question), doc=args.doc or ""))
    return 0


def cmd_library(args) -> int:
    from .knowledge.library import Library
    docs = Library().list_docs()
    for d in docs:
        print(f"  {d['name']}  ({d['n_chunks']} sections)")
    if not docs:
        print("  The library is empty. Add a book:  python -m cipher learn <file>")
    return 0


def cmd_scope(args) -> int:
    """Manage authorized security-testing scopes."""
    from .pentest import scope
    if args.scope_cmd == "list":
        for s in scope.list_scopes():
            print(f"  {s['target']:24} added {s['added'][:19]}")
        print("  (this machine is always in scope)")
        return 0
    if not args.target:
        print("Give a target, e.g.  python -m cipher scope add 192.168.1.10")
        return 2
    if args.scope_cmd == "remove":
        print("Removed." if scope.remove_scope(args.target) else "Not in scope.")
        return 0
    print("Only add systems you OWN or have WRITTEN PERMISSION to test.")
    print("Scanning other people's systems is illegal in most countries.")
    typed = input(f'Type exactly "{_ATTEST_PHRASE}": ').strip()
    if typed != _ATTEST_PHRASE:
        print("Not added.")
        return 2
    scope.add_scope(args.target, typed)
    AuditLog().record("user", "scope_add", f"authorized scope {args.target}", "authorized")
    print(f"Added {args.target} to the authorized scope.")
    return 0


def cmd_scan(args) -> int:
    return _via_controller(f"scan {args.target}")


def cmd_trust(args) -> int:
    """Choose which MEDIUM actions run hands-free. HIGH can never be trusted."""
    from .control.router import HIGH_ACTIONS, MEDIUM_ACTIONS
    cfg = Config.load()
    if args.action is None:
        print(f"Trusted: {', '.join(cfg.trusted_actions) or 'none'}")
        print(f"Can be trusted: {', '.join(sorted(MEDIUM_ACTIONS))}")
        return 0
    name = args.action
    if name in HIGH_ACTIONS:
        print(f"{name} is HIGH risk and can never be trusted.")
        return 2
    if name not in MEDIUM_ACTIONS:
        print(f"Unknown action {name!r}.")
        return 2
    if args.remove:
        cfg.trusted_actions = [a for a in cfg.trusted_actions if a != name]
    elif name not in cfg.trusted_actions:
        cfg.trusted_actions.append(name)
    cfg.save()
    AuditLog().record("user", "trust", f"{'untrusted' if args.remove else 'trusted'} {name}",
                      "authorized")
    print(f"Trusted: {', '.join(cfg.trusted_actions) or 'none'}")
    return 0


# --- encryption ------------------------------------------------------------

def cmd_vault(args) -> int:
    from .security import vault
    if args.vault_cmd == "init":
        if vault.is_initialized():
            print("Already set up.")
            return 1
        pw = _new_secret("passphrase", 8)
        if not pw:
            return 2
        vault.init(pw)
        print("Passphrase set. Nothing is encrypted until you run:  python -m cipher lock")
        return 0
    print("locked" if vault.is_locked() else
          "unlocked" if vault.is_initialized() else "not set up")
    return 0


def cmd_lock(args) -> int:
    from .security import vault
    try:
        n = vault.lock(getpass.getpass("Passphrase: "))
    except (ValueError, RuntimeError) as e:
        print(e)
        return 2
    print(f"Locked: {n} item(s) encrypted into vault.enc; plaintext removed.")
    return 0


def cmd_unlock(args) -> int:
    from .security import vault
    try:
        n = vault.unlock(getpass.getpass("Passphrase: "))
    except (ValueError, RuntimeError) as e:
        print(e)
        return 2
    print(f"Unlocked: {n} item(s) restored.")
    return 0


def cmd_backup(args) -> int:
    from datetime import datetime
    from .security import vault
    out = args.out or str(DATA_DIR.parent / f"cipher-backup-{datetime.now():%Y%m%d-%H%M}.kbak")
    pw = _new_secret("backup passphrase", 8)
    if not pw:
        return 2
    print(f"Encrypted backup written: {vault.backup(pw, out)}")
    print("Keep it somewhere OTHER than this laptop.")
    return 0


def cmd_restore(args) -> int:
    from .security import vault
    try:
        names = vault.restore(getpass.getpass("Backup passphrase: "), args.file)
    except ValueError as e:
        print(e)
        return 2
    print(f"Restored {len(names)} item(s) into {DATA_DIR}.")
    return 0


# --- parser ----------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cipher", description="CIPHER - private voice assistant")
    sub = p.add_subparsers(dest="cmd", required=True)

    setupp = sub.add_parser("setup", help="guided setup: PIN + voiceprint + encryption (start here)")
    setupp.add_argument("--reset", action="store_true", help="reset the PIN even if already set")
    setupp.set_defaults(func=cmd_setup)

    sub.add_parser("setup-gui", help="open a pop-up setup window (if terminal input won't work)").set_defaults(func=cmd_setup_gui)
    sub.add_parser("gui", help="open the desktop window (orb + terminal + activity log)").set_defaults(func=cmd_gui)
    sub.add_parser("status", help="show what is set up").set_defaults(func=cmd_status)

    enp = sub.add_parser("enroll", help="set the second-factor PIN")
    enp.add_argument("--reset", action="store_true")
    enp.set_defaults(func=cmd_enroll)

    vep = sub.add_parser("voice-enroll", help="record your voiceprint (owner voice lock)")
    vep.add_argument("--threshold", type=float, default=Config.load().voice_threshold)
    vep.add_argument("--samples", type=int, default=5)
    vep.set_defaults(func=cmd_voice_enroll)

    logp = sub.add_parser("log", help="view/verify/summarize the audit log or export HTML")
    logp.add_argument("log_cmd", choices=["show", "verify", "summary", "report", "days"],
                      nargs="?", default="show")
    logp.add_argument("--day", help="only this day's log file (YYYY-MM-DD)")
    logp.add_argument("--action", help="filter by action name")
    logp.add_argument("--decision", help="filter by decision prefix, e.g. denied")
    logp.add_argument("--since", help="ISO date/time, e.g. 2026-10-01")
    logp.add_argument("--contains", help="substring of the detail")
    logp.add_argument("--last", type=int, default=30, help="how many to show")
    logp.add_argument("--out", help="report output path")
    logp.set_defaults(func=cmd_log)

    sayp = sub.add_parser("say", help="speak text aloud")
    sayp.add_argument("text", nargs="+")
    sayp.set_defaults(func=cmd_say)

    lisp = sub.add_parser("listen", help="record and transcribe once")
    lisp.add_argument("--seconds", type=float, default=5.0)
    lisp.add_argument("--speak", action="store_true", help="read back what was heard")
    lisp.set_defaults(func=cmd_listen)

    runp = sub.add_parser("run", help="start the always-listening assistant")
    runp.add_argument("--no-speak", action="store_true", help="text replies only")
    runp.add_argument("--any-voice", action="store_true", help="skip the owner voice lock")
    runp.add_argument("--quiet", action="store_true", help="don't print every heard phrase")
    runp.set_defaults(func=cmd_run)

    dop = sub.add_parser("do", help="run one laptop command through the guard")
    dop.add_argument("command", nargs="+")
    dop.set_defaults(func=cmd_do)

    chp = sub.add_parser("chat", help="talk to the local model (cannot act)")
    chp.add_argument("text", nargs="*")
    chp.set_defaults(func=cmd_chat)

    cbp = sub.add_parser("chatbot", help="open the chat window in your browser "
                         "(same brain as voice, actions still ask first)")
    cbp.add_argument("--port", type=int, default=0, help="fixed port (default: any free one)")
    cbp.add_argument("--no-browser", action="store_true", help="just print the address")
    cbp.add_argument("--public-host", action="append", default=[], metavar="NAME",
                     help="the address your tunnel serves it at, e.g. cipher.example.com")
    cbp.set_defaults(func=cmd_chatbot)

    cup = sub.add_parser("chatbot-user", help="add, remove or list chat window accounts")
    cup.add_argument("op", choices=["add", "remove", "list"])
    cup.add_argument("name", nargs="?")
    cup.add_argument("--owner", action="store_true",
                     help="full access (actions, your library). Default: member, chat only")
    cup.set_defaults(func=cmd_chatbot_user)

    for name, fn, h in (("analyze", cmd_analyze, "summarize a dataset or image"),
                        ("identify", cmd_identify, "identify the object in an image"),
                        ("learn", cmd_learn, "add a PDF/text file to the library")):
        sp = sub.add_parser(name, help=h)
        sp.add_argument("path")
        sp.set_defaults(func=fn)

    sub.add_parser("learn-books", help="learn every new book in data/books/ now"
                   ).set_defaults(func=cmd_learn_books)
    askp = sub.add_parser("ask", help="look something up in your books")
    askp.add_argument("question", nargs="+")
    askp.add_argument("--doc", help="limit to one book")
    askp.set_defaults(func=cmd_ask)
    sub.add_parser("library", help="list learned documents").set_defaults(func=cmd_library)

    scp = sub.add_parser("scope", help="manage authorized security-testing targets")
    scp.add_argument("scope_cmd", choices=["list", "add", "remove"], nargs="?", default="list")
    scp.add_argument("target", nargs="?")
    scp.set_defaults(func=cmd_scope)
    scnp = sub.add_parser("scan", help="port-scan an authorized target")
    scnp.add_argument("target")
    scnp.set_defaults(func=cmd_scan)

    trp = sub.add_parser("trust", help="let a MEDIUM action run without confirming")
    trp.add_argument("action", nargs="?")
    trp.add_argument("--remove", action="store_true")
    trp.set_defaults(func=cmd_trust)

    vp = sub.add_parser("vault", help="set up encryption at rest")
    vp.add_argument("vault_cmd", choices=["init", "status"], nargs="?", default="status")
    vp.set_defaults(func=cmd_vault)
    sub.add_parser("lock", help="encrypt your data at rest").set_defaults(func=cmd_lock)
    sub.add_parser("unlock", help="decrypt your data").set_defaults(func=cmd_unlock)
    bp = sub.add_parser("backup", help="write an encrypted backup file")
    bp.add_argument("--out")
    bp.set_defaults(func=cmd_backup)
    rp = sub.add_parser("restore", help="restore from an encrypted backup")
    rp.add_argument("file")
    rp.set_defaults(func=cmd_restore)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
