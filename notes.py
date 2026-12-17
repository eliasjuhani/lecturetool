"""Turn a transcript into a standalone lecture study page.

    python notes.py runs\\<id>\\full --out lectures
    python notes.py runs\\<id>\\full --out lectures --rerender   # rebuild HTML, no API call
"""
import argparse, contextlib, copy, hashlib, json, math, os, random, re, shutil, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import materials
from env import load_env, viewer_url

load_env()

UI_DEFAULT = {
    "contents": "Lesson", "close": "Close", "question": "question", "watch": "Watch this part",
    "flag": "Check this against the recording", "note": "Hold onto this",
    "right": "Correct", "wrong": "Not that one", "begin": "Begin", "continue_": "Continue",
    "toStart": "Back to start", "doneTitle": "That's the lecture",
    "doneLead": "You got {score} of {total} checkpoints right. Here is the lecture in a few lines.",
    "pdf": "Save as PDF", "again": "Run through again", "restart": "Start over",
    "tryAgain": "Not quite — try another one", "pickOne": "Pick an answer to carry on",
    "resumed": "Continuing from {n}",
    "readMode": "Read as text", "walkMode": "Walk through it", "done": "Done", "recapTitle": "In short",
    "figure": "Figure", "partOf": "Part {n} of {total}", "parts": "parts",
    "stepsTab": "Steps", "paperTab": "Paper", "recall": "From memory",
    "recallPrompt": "Write it out, then check yourself.", "showAnswer": "Show the answer",
    "gotIt": "I knew it", "missedIt": "I didn't", "hint": "Hint",
    "walkBlurb": "One idea at a time, with questions along the way.",
    "readBlurb": "The whole lecture as one paper, figures included.",
    "answerLabel": "Answer", "copy": "Copy", "copied": "Copied",
    # The done screen, retry mode and the controls that came with them.
    "missedTitle": "What you missed", "missWrong": "Wrong first time", "missMissed": "You didn't know it",
    "missSkipped": "Not answered", "noneMissed": "Nothing left to go back to.",
    "retryMissed": "Retry what I missed", "retryOf": "Retry {n} / {total}", "finishRetry": "Finish",
    "fixedOnRetry": "{n} put right on a retry", "showWhy": "Show me why", "markYourself": "How did you do?",
    "back": "Back", "darkTheme": "Switch to dark theme", "lightTheme": "Switch to light theme",
    "viewLabel": "View", "timeline": "Time",
}
UI_DEFAULTS = UI_DEFAULT  # the name the other tools use for it

# The same strings in Finnish, written by hand, so a page can switch its interface language in the
# browser without asking the model again.
UI_FI = {
    "contents": "Sisältö", "close": "Sulje", "question": "kysymys", "watch": "Katso tämä kohta",
    "flag": "Tarkista tämä tallenteesta", "note": "Pidä tämä mielessä",
    "right": "Oikein", "wrong": "Ei tuo", "begin": "Aloita", "continue_": "Jatka",
    "toStart": "Alkuun", "doneTitle": "Siinä oli luento",
    "doneLead": "Sait {score}/{total} tarkistuskohtaa oikein. Tässä luento muutamalla rivillä.",
    "pdf": "Tallenna PDF:ksi", "again": "Käy läpi uudestaan", "restart": "Aloita alusta",
    "tryAgain": "Ei aivan, kokeile toista", "pickOne": "Valitse vastaus jatkaaksesi",
    "resumed": "Jatketaan kohdasta {n}",
    "readMode": "Lue tekstinä", "walkMode": "Käy läpi askel kerrallaan", "done": "Valmis", "recapTitle": "Lyhyesti",
    "figure": "Kuva", "partOf": "Osa {n} / {total}", "parts": "osaa",
    "stepsTab": "Vaiheet", "paperTab": "Teksti", "recall": "Muistista",
    "recallPrompt": "Kirjoita vastaus ensin, sitten tarkista itse.", "showAnswer": "Näytä vastaus",
    "gotIt": "Osasin", "missedIt": "En osannut", "hint": "Vihje",
    "walkBlurb": "Yksi asia kerrallaan, kysymyksiä matkan varrella.",
    "readBlurb": "Koko luento yhtenä tekstinä, kuvat mukana.",
    "answerLabel": "Vastaus", "copy": "Kopioi", "copied": "Kopioitu",
    "missedTitle": "Mitkä menivät ohi", "missWrong": "Väärin ensimmäisellä", "missMissed": "Et osannut",
    "missSkipped": "Vastaamatta", "noneMissed": "Ei mitään kerrattavaa.",
    "retryMissed": "Kertaa virheet", "retryOf": "Kertaus {n} / {total}", "finishRetry": "Valmis",
    "fixedOnRetry": "{n} korjattu kertauksessa", "showWhy": "Näytä miksi", "markYourself": "Miten meni?",
    "back": "Takaisin", "darkTheme": "Vaihda tummaan teemaan", "lightTheme": "Vaihda vaaleaan teemaan",
    "viewLabel": "Näkymä", "timeline": "Aika",
}
# Strings for problems and the revision summary. They're kept out of UI_DEFAULT, which every page asks
# the model to translate; pages are written in Finnish or English, and both versions come from here.
UI_MORE = {
    "problem": "Problem", "showHint": "Show a hint", "showSolution": "Show the solution step by step",
    "nextSolStep": "Next step", "wholeSolution": "Whole solution", "solution": "Solution", "solutions": "Solutions",
    "pointsShort": "p", "workHere": "Work it out here first…",
    "sheetTab": "Summary", "sheetBlurb": "Formulas, concepts and worked practice problems to print.",
    "printSheet": "Print", "formulas": "Formulas", "concepts": "Concepts", "checklist": "I can…",
    "pitfalls": "Pitfalls", "practice": "Practice problems", "lecturesRange": "lectures {range}",
    "moreBelow": "More below ↓", "pinFigure": "Keep the figure in view", "unpinFigure": "Let the figure scroll with the text",
    "densityCompact": "Smaller text, more on screen", "densityNormal": "Larger text",
    "confirmReset": "Start over? Your answers on this lecture will be cleared.",
    "figure": "Figure", "listing": "Listing", "exercise": "Exercise", "question": "Question",
    "finalAnswer": "Answer", "library": "Library", "reviewLink": "Review missed questions", "glossLink": "Glossary", "nextLecture": "Next lecture",
    "lectureOf": "lecture {n} of {total}", "keysTitle": "Keys", "keyStep": "step", "keyAnswer": "answer",
    "keyText": "text", "keyContents": "contents", "srcPage": "p. {n}", "fullSize": "Open full size",
    "checkAnswer": "Check", "yourAnswer": "Your answer", "typeAnswer": "Work it out and type the answer to carry on",
    "notNumber": "Type a number, e.g. 0.25 or 3/8", "goal": "Goal", "goalMet": "Goal reached",
    "runCode": "Run", "editCode": "Edit", "running": "Running…", "loadingPy": "Running… (Python loads on the first run)",
    "output": "Output", "noOutput": "Ran without printing anything.", "yourTurn": "Your turn", "showModel": "Show a solution",
    "pyFailed": "Python could not be loaded (no connection?).",
    "matlabLocal": "MATLAB code cannot be run on this page.",
    "loadingMatlab": "Running… (MATLAB loads on the first run)",
    "runRealMatlab": "Run it in this computer's MATLAB",
    "skipTry": "Skip the try", "tests": "Checks", "testsPassed": "{n}/{total} checks pass",
    "allPassed": "All checks pass", "testNotRun": "not checked: the code stopped with an error first",
}
UI_MORE_FI = {
    "problem": "Tehtävä", "showHint": "Näytä vihje", "showSolution": "Näytä ratkaisu vaihe kerrallaan",
    "nextSolStep": "Seuraava vaihe", "wholeSolution": "Koko ratkaisu", "solution": "Ratkaisu", "solutions": "Ratkaisut",
    "pointsShort": "p", "workHere": "Laske ensin tähän…",
    "sheetTab": "Tiivistelmä", "sheetBlurb": "Kaavat, käsitteet ja ratkaistut harjoitustehtävät tulostettavaksi.",
    "printSheet": "Tulosta", "formulas": "Kaavat", "concepts": "Käsitteet", "checklist": "Osaan…",
    "pitfalls": "Sudenkuopat", "practice": "Harjoitustehtävät", "lecturesRange": "luennot {range}",
    "moreBelow": "Lisää alempana ↓", "pinFigure": "Pidä kuva näkyvissä", "unpinFigure": "Anna kuvan vieriä tekstin mukana",
    "densityCompact": "Pienempi teksti, enemmän ruudulle", "densityNormal": "Isompi teksti",
    "confirmReset": "Aloitetaanko alusta? Vastauksesi tältä luennolta poistetaan.",
    "figure": "Kuva", "listing": "Listaus", "exercise": "Tehtävä", "question": "Kysymys",
    "finalAnswer": "Vastaus", "library": "Kirjasto", "reviewLink": "Kertaa väärin menneet", "glossLink": "Käsitteet", "nextLecture": "Seuraava luento",
    "lectureOf": "luento {n}/{total}", "keysTitle": "Näppäimet", "keyStep": "askel", "keyAnswer": "vastaa",
    "keyText": "teksti", "keyContents": "sisältö", "srcPage": "s. {n}", "fullSize": "Avaa täysikokoisena",
    "checkAnswer": "Tarkista", "yourAnswer": "Vastauksesi", "typeAnswer": "Laske ja kirjoita vastaus jatkaaksesi",
    "notNumber": "Kirjoita luku, esimerkiksi 0,25 tai 3/8", "goal": "Tavoite", "goalMet": "Tavoite saavutettu",
    "runCode": "Aja", "editCode": "Muokkaa", "running": "Ajetaan…", "loadingPy": "Ajetaan… (Python latautuu ensimmäisellä kerralla)",
    "output": "Tuloste", "noOutput": "Ajettiin, mutta mitään ei tulostettu.", "yourTurn": "Sinun vuorosi",
    "showModel": "Näytä malliratkaisu", "pyFailed": "Pythonia ei voitu ladata (ei yhteyttä?).",
    "matlabLocal": "MATLAB-koodia ei voi ajaa tällä sivulla.",
    "loadingMatlab": "Ajetaan… (MATLAB latautuu ensimmäisellä kerralla)",
    "runRealMatlab": "Aja tämän koneen MATLABilla",
    "skipTry": "Ohita kokeilu", "tests": "Tarkistukset", "testsPassed": "{n}/{total} tarkistusta menee läpi",
    "allPassed": "Kaikki tarkistukset menevät läpi", "testNotRun": "ei tarkistettu: koodi pysähtyi ensin virheeseen",
}
UI_PACKS = {"en": {**UI_DEFAULT, **UI_MORE}, "fi": {**UI_FI, **UI_MORE_FI}}

# The language pages are written in: "auto" follows each lecture, fi or en fixes it for all of them.
WRITE_LANGS = {"fi": "Finnish", "en": "English"}


SPOKEN_NAMES = {"en": "English", "fi": "Finnish", "sv": "Swedish", "de": "German", "fr": "French", "es": "Spanish"}


def language_rule(write_in=None, what="page", spoken=None):
    """The prompt line that decides the output language: always the lecture's own. Nothing is ever
    translated: an English lecture gets an English page, a Finnish one a Finnish page. (write_in is
    only still accepted so older callers keep working; a fixed language is no longer possible.)"""
    name = SPOKEN_NAMES.get(str(spoken or "").lower()[:2])
    if name:     # named outright, so course notes in another language don't pull the page into that language
        return (f"- The lecture is spoken in {name}. Write the whole {what} in {name}, and never translate: keep "
                f"the lecturer's own words and terms. Every visible string, including the ui strings, in {name}, "
                f"even where the course notes or the ui defaults given here are in another language.")
    return (f"- Write the {what} in the same language the lecture is spoken in, and never translate: keep the "
            f"lecturer's own words and terms. Every visible string, including the ui strings, in that language.")

# Placeholders the page fills in. A translated UI string that loses one breaks the sentence.
UI_PLACEHOLDERS = (("doneLead", ("{score}", "{total}")), ("resumed", ("{n}",)),
                   ("partOf", ("{n}", "{total}")), ("retryOf", ("{n}", "{total}")),
                   ("fixedOnRetry", ("{n}",)), ("lecturesRange", ("{range}",)))

# Both API providers go through the same OpenAI-style client. Anthropic's compatibility endpoint ignores
# response_format, so JSON has to be asked for in words and dug out of the reply.
# "sampling": whether the model accepts a temperature at all. Current Claude models answer a
# request that sets one with a 400, so for Anthropic it's left out.
PROVIDERS = {
    "deepseek": {"base": "https://api.deepseek.com", "key_env": "DEEPSEEK_API_KEY",
                 "json_mode": True, "max_out": 384000, "default": "deepseek-v4-pro", "sampling": True},
    "anthropic": {"base": "https://api.anthropic.com/v1/", "key_env": "ANTHROPIC_API_KEY",
                  "json_mode": False, "max_out": 64000, "default": "claude-sonnet-5-5", "sampling": False},
    # Not an API at all: the Claude Code CLI, signed in with a Pro or Max subscription.
    # Current Claude models write up to 128k tokens in a reply. The CLI reads the limit
    # from CLAUDE_CODE_MAX_OUTPUT_TOKENS and caps it at what the model allows.
    "claude-code": {"base": None, "key_env": None, "json_mode": True, "max_out": 128000,
                    "default": "claude-code-sonnet", "sampling": False},
}
ACTIVE_PROVIDER = {"name": "deepseek"}   # set by make_ask, so an error message names the right provider

# Where the data lives (runs/ and lectures/ by default). The tests point this somewhere else.
HOME = Path(os.environ.get("LUENNOT_HOME") or Path(__file__).parent)


def provider_of(model, chosen=None):
    if chosen and chosen != "auto":
        return chosen
    model = str(model)
    if model.startswith("claude-code"):
        return "claude-code"
    return "anthropic" if model.startswith("claude") else "deepseek"


def claude_cli():
    """Where the Claude Code CLI lives, if it is installed."""
    import shutil

    found = shutil.which("claude")
    if found:
        return found
    for guess in (Path.home() / ".local/bin/claude.exe", Path.home() / ".local/bin/claude"):
        if guess.exists():
            return str(guess)
    return None


def claude_code_model(model):
    """The --model to hand the Claude Code CLI, or None to let it use its own default.

    claude-code-sonnet -> sonnet, claude-opus-4-1 -> claude-opus-4-1. Anything that is not
    a Claude model (the app's default deepseek-v4-pro, say) must not reach the CLI.
    """
    name = str(model or "").strip()
    if name.startswith("claude-code"):
        name = name[len("claude-code"):].strip("-")
    if not name:
        return None
    if re.fullmatch(r"(?:sonnet|opus|haiku|opusplan|default)(?:\[1m\])?", name, re.I) \
            or re.match(r"claude-(?:[\w.-]*-)?(?:sonnet|opus|haiku)\b", name, re.I):
        return name
    return None


CMD_ROOM = 30000     # Windows refuses a command line over 32,767 characters; the rest of the command is short
CMD_ROOM_BATCH = 7800   # ...and one that goes through cmd.exe (a .cmd or .bat file) over 8,191


def claude_command(exe, windows=None):
    """(the start of the command that runs Claude Code, how long its schema argument may be).

    An npm install puts claude.cmd on the PATH, and Windows starts a .cmd through cmd.exe, whose
    command line stops at 8,191 characters (WinError 206, "the filename or extension is too long").
    Its script is run with node directly instead, which allows 32,767."""
    windows = os.name == "nt" if windows is None else windows
    if not (windows and str(exe).lower().endswith((".cmd", ".bat"))):
        return [str(exe)], CMD_ROOM
    import shutil

    base = Path(exe).parent
    script = base / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    if not script.is_file():                  # whatever .js the shim itself would start
        try:
            if m := re.search(r'%~?dp0%?\\?([^"%]+?\.m?js)"', Path(exe).read_text(encoding="utf-8", errors="ignore")):
                script = base / m[1].replace("\\", "/")
        except OSError:
            pass
    node = base / "node.exe" if (base / "node.exe").is_file() else shutil.which("node")
    if script.is_file() and node:
        return [str(node), str(script)], CMD_ROOM
    return [str(exe)], CMD_ROOM_BATCH


# Measured on Claude Code 2.1: a default call carried about 28,700 tokens of Claude Code's own system
# prompt and tool descriptions, and --json-schema added a second turn in which the whole reply went
# round again. A lecture page took ages that way and used most of a day's subscription limit. So the
# call is kept lean: our own short system prompt, no tools, no MCP servers, the schema in the prompt
# (every prompt has it already), and the reply read from the stream as it arrives.
CLAUDE_SYSTEM = ("You turn university lecture transcripts into study material. Follow the instructions in the "
                 "user's message exactly and reply with exactly one JSON object, with nothing before or after it. "
                 "It must be valid JSON: inside a string every backslash is doubled, so LaTeX \\frac{a}{b} is "
                 "written \\\\frac{a}{b}.")
# only used when an older CLI without --tools "" is installed
NO_TOOLS = ["mcp__*", "Bash", "BashOutput", "KillShell", "Edit", "MultiEdit", "Write", "Read", "Glob", "Grep",
            "LS", "NotebookEdit", "NotebookRead", "WebFetch", "WebSearch", "Task", "Agent", "TodoWrite",
            "ExitPlanMode", "SlashCommand", "Skill"]
THINKING_CAP = "4000"     # thinking is billed as output, and a JSON reply needs little of it
CLAUDE_STALL = 600        # seconds without a word from Claude before the call is given up
_cli_help = {}


def cli_flags(start):
    """The installed Claude Code's --help text, read once per run, so only flags it knows are passed:
    an unknown flag would make every call fail."""
    key = tuple(start)
    if key not in _cli_help:
        try:
            r = subprocess.run(start + ["--help"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=60)
            _cli_help[key] = (r.stdout or "") + (r.stderr or "")
        except (OSError, subprocess.SubprocessError):
            _cli_help[key] = ""
    return _cli_help[key]


def has_flag(help_text, flag):
    return re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_text) is not None


def lean_flags(start, label=None):
    """What keeps a call small, as far as this version of the CLI supports it."""
    known = cli_flags(start)
    extra = []
    if has_flag(known, "--system-prompt"):              # instead of Claude Code's own, which is tens of thousands of tokens
        extra += ["--system-prompt", CLAUDE_SYSTEM]
    if has_flag(known, "--tools"):
        extra += ["--tools", ""]
    elif has_flag(known, "--disallowedTools"):
        extra += ["--disallowedTools", ",".join(NO_TOOLS)]
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        if has_flag(known, flag):
            extra.append(flag)
    if has_flag(known, "--effort"):                     # the page is worth thinking hard about; the other calls less so
        extra += ["--effort", "medium" if label in ("page", "exam") else "low"]
    if has_flag(known, "--include-partial-messages"):    # the text as it's written, for the progress line
        extra.append("--include-partial-messages")
    return extra


def call_claude_code(model, prompt, schema=None, timeout=1800, max_tokens=None, label=None):
    """Ask the signed-in Claude Code CLI instead of an API, as lean as the installed version allows.

    Non-bare mode is deliberate: --bare skips the subscription login and demands an API key, which
    is the whole thing we are avoiding here. The reply streams in; a progress line goes out every
    15 seconds, and a call that says nothing for CLAUDE_STALL seconds is stopped rather than left
    to hang."""
    import threading

    exe = claude_cli()
    if not exe:
        raise RuntimeError("Claude Code is not installed — run: irm https://claude.ai/install.ps1 | iex")
    start, _room = claude_command(exe)
    cmd = start + ["-p", "Follow the instructions in the input.", "--output-format", "stream-json", "--verbose",
                   "--permission-mode", "dontAsk"]
    if chosen := claude_code_model(model):
        cmd += ["--model", chosen]
    cmd += lean_flags(start, label)
    if schema and schema_text(schema) not in prompt and json.dumps(schema, ensure_ascii=False) not in prompt:
        prompt += "\n\nTHE JSON REPLY MUST FOLLOW THIS SCHEMA\n" + json.dumps(schema, ensure_ascii=False)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    # Capped even when it's already set: a Claude Code session the app was started from leaves its own (31999) behind.
    have = str(os.environ.get("MAX_THINKING_TOKENS") or "")
    env["MAX_THINKING_TOKENS"] = have if have.isdigit() and int(have) < int(THINKING_CAP) else THINKING_CAP
    if max_tokens:   # the CLI has no flag for it; this variable is how it takes a reply limit
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(int(max_tokens))
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", env=env)
    except OSError as e:            # say what was started and how long its command line was
        raise RuntimeError(f"could not start Claude Code ({cmd[0]}, a {len(subprocess.list2cmdline(cmd))}-character "
                           f"command line): {e}") from e

    def feed():
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
        except (OSError, ValueError):
            pass
    errors = []
    threading.Thread(target=feed, daemon=True).start()
    threading.Thread(target=lambda: errors.extend(proc.stderr.read().splitlines()), daemon=True).start()
    began = last = time.time()
    why = []

    def watch():                    # stop a call that has gone quiet or run past its time
        while proc.poll() is None:
            now = time.time()
            if now - last > CLAUDE_STALL or now - began > timeout:
                why.append("no reply for %d minutes" % (CLAUDE_STALL // 60) if now - last > CLAUDE_STALL
                           else "still running after %d minutes" % (timeout // 60))
                proc.kill()
                return
            time.sleep(2)
    threading.Thread(target=watch, daemon=True).start()

    written, shown, envelope, texts, streamed = 0, time.time(), None, [], []
    for line in proc.stdout:
        last = time.time()
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "stream_event":
            delta = (event.get("event") or {}).get("delta") or {}
            if delta.get("type") == "text_delta":
                streamed.append(delta.get("text") or "")
                written += len(streamed[-1])
        elif kind == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(block.get("text") or "")
        elif kind == "result":
            envelope = event
        if time.time() - shown > 15:
            shown = time.time()
            print(f"progress: {written} characters", flush=True)
    proc.wait()
    expect = (schema or {}).get("required")
    if why:
        return salvage(streamed, texts, label, expect, f"Claude Code was stopped: {why[0]}")
    if envelope is None:
        tail = " ".join(errors[-4:]) or f"exit {proc.returncode}"
        return salvage(streamed, texts, label, expect,
                       f"claude gave no result ({tail}); is it signed in? try running: claude")
    usage = envelope.get("usage") or {}
    tin = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    print(f"  {tin} in / {usage.get('output_tokens', 0)} out "
          f"(subscription, ${envelope.get('total_cost_usd') or 0:.4f} est)" + (f" [{label}]" if label else ""))
    if envelope.get("is_error"):
        said = str(envelope.get("result"))[:300]
        if "output token" in said.lower():
            said += f" — ran out of room at max_tokens={max_tokens}"
        return salvage(streamed, texts, label, expect, said)
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"]
    # Every text block of the reply, in order: the final "result" may only hold the last one.
    joined = "".join(texts)
    text = joined if len(joined) > len(str(envelope.get("result") or "")) else str(envelope.get("result") or "")
    kept = keep_reply(text, label)
    try:
        return extract_json(text, expect=expect)
    except RuntimeError as e:
        raise RuntimeError(f"{e}; the reply is kept in {kept}")


def salvage(streamed, texts, label, expect, failed):
    """A call that stopped, errored or was cut off after writing part of its reply. The text that came
    is kept, and when the answer asked for can be read from it (a page: every step complete before the
    stop) that is returned instead of the whole reply being thrown away. Otherwise raises."""
    got = "".join(texts) or "".join(streamed)
    if not got.strip():
        raise RuntimeError(failed)
    kept = keep_reply(got, label)
    if expect:
        try:
            answer = extract_json(got, expect=expect)
        except RuntimeError:
            answer = None
        if answer is not None:
            print(f"  {failed}; using what came before it ({len(got)} characters, kept in {kept})")
            if answer.get("_cut"):
                answer["_cut"] = failed            # why it stopped: a usage limit is waited out, a cut-off reply isn't
            return answer
    raise RuntimeError(f"{failed}; what came is kept in {kept}")


BLOCK = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["p", "math", "note", "steps", "figure", "demo", "code"]},
        "code": {"type": "string", "description": "code only: a short, runnable snippet in the language the course "
                                                  "programs in (see HOW THIS COURSE WORKS), max ~15 lines"},
        "lang": {"type": "string", "description": "code only: python, matlab, r, cpp, java, javascript, sql, bash..."},
        "kind": {"type": "string", "enum": ["flow", "plot", "bars", "scatter", "diagram", "image"],
                 "description": "figure only. image: a figure cut from the course's slides or book, shown as it is "
                                "(src: an id from the list of such figures, only when one is given). "
                                "flow: a chain of stages with arrows (pipelines, architectures, signal chains). "
                                "plot: curves or sampled points against x. bars: comparing named quantities. "
                                "scatter: 2-D points in up to 3 labelled groups, optionally with a dividing line. "
                                "diagram: a drawn setup — a pendulum, a free-body sketch, a circuit, a geometry "
                                "construction — anything a lecturer would draw on the board."},
        "parts": {"type": "array", "description": "diagram: the pieces to draw, in a 100 wide by 62 tall space "
                                                  "with x running right and y running DOWN from the top",
                  "items": {"type": "object", "properties": {
                      "shape": {"type": "string", "enum": ["line", "arrow", "circle", "rect", "arc", "path", "text", "icon",
                                                           "mass", "spring", "wave", "brace", "axis", "grid", "resistor",
                                                           "capacitor", "inductor", "battery"],
                                "description": "icon: a real object from the icon list (never draw a real object as a labelled "
                                               "box). mass: a physical block. spring/wave/brace/axis/resistor/capacitor/"
                                               "inductor/battery go from 'from' to 'to'. grid: pixels, a matrix or a kernel."},
                      "icon": {"type": "string", "description": "icon: one of: ai anchor antenna apple arrow-down arrow-left arrow-right arrow-up atom ball bar-chart battery bell bicycle binary bird book box brain bug building bus calculator calendar camera car cart cat chart check check-circle chip clock cloud cloud-sun code coin computer cpu credit-card cross cross-circle database dice dish dna document dog download drone droplet ear ecg eye face factory filter fingerprint fish flag flame flask folder gamepad gauge gear globe gpu graph hammer hand hard-drive headphones heart heartbeat hospital hourglass house image inbox infinity key keyboard laptop layers leaf lightbulb lightning link lock loop magnet mail map-pin message microphone microscope money moon mountain mouse music network neural-net neuron orbit pencil pendulum person phone pill plane plant plug power printer question radar rain refresh robot rocket router ruler satellite scale school search send server settings shield ship shop shuffle sigma sliders snow sparkles speaker spreadsheet star stethoscope stopwatch student sun syringe table tablet tag target telescope terminal thermometer thumbs-down thumbs-up train trash tree trophy truck tv upload user users video warning watch waveform waves weight wheel wifi wind wrench"},
                      "on": {"type": "array", "items": {}, "description": "icon: [x, y] it stands on (its bottom edge), e.g. the floor"},
                      "size": {"type": "number", "description": "icon: larger side, 8-12 in a pipeline, 16-28 for the main object"},
                      "flip": {"type": "boolean", "description": "icon: mirror it (a car driving left)"},
                      "side": {"type": "string", "enum": ["above", "below", "left", "right"],
                               "description": "ground line: which side the hatching is on; brace: which side it opens to"},
                      "both": {"type": "boolean", "description": "arrow: a head at both ends"},
                      "arrow": {"type": "boolean", "description": "path: a head at the last point"},
                      "coils": {"type": "number"}, "cycles": {"type": "number"}, "amp": {"type": "number"},
                      "phase": {"type": "number"},
                      "samples": {"type": "number", "description": "wave: draw this many sample stems and dots on it"},
                      "ticks": {"type": "number", "description": "axis: number of tick marks"},
                      "rows": {"type": "number"}, "cols": {"type": "number"},
                      "values": {"type": "array", "items": {}, "description": "grid: rows of numbers 0..1 (shade)"},
                      "from": {"description": "line/arrow: where it starts — the label of the part it leaves (preferred: the line then meets that part's edge wherever it is drawn), or [x, y]. arc: start angle in degrees (0 points right, 90 points down)"},
                      "to": {"description": "line/arrow: where it ends — the label of the part it points at (preferred), or [x, y]. arc: end angle in degrees"},
                      "at": {"type": "array", "description": "circle/rect/arc/text: [x, y] of the centre",
                             "items": {}},
                      "r": {"description": "circle/arc radius"},
                      "w": {"description": "rect width"}, "h": {"description": "rect height"},
                      "points": {"type": "array", "description": "path: [[x, y], ...]", "items": {}},
                      "close": {"type": "boolean", "description": "path: join the last point back to the first"},
                      "text": {"type": "string", "description": "text shape: what it says"},
                      "label": {"type": "string", "description": "a word next to the piece; also its focus name"},
                      "labelAt": {"type": "string", "enum": ["above", "below", "left", "right"]},
                      "part": {"type": "string", "description": "focus name, if it differs from the label"},
                      "color": {"type": "string", "enum": ["ink", "blue", "accent", "green", "amber", "muted"]},
                      "style": {"type": "string", "enum": ["solid", "dashed", "dotted", "ground"],
                                "description": "ground: a line drawn as a floor or wall with hatching"},
                      "fill": {"type": "string", "enum": ["solid", "open", "soft"],
                               "description": "soft: a light tint of the colour (a rect, or a disc behind an icon)"},
                      "width": {"type": "number", "description": "stroke width, default 0.7"}},
                      "required": ["shape"]}},
        "nodes": {"type": "array", "description": "flow: the stages in order",
                  "items": {"type": "object", "properties": {
                      "label": {"type": "string", "description": "1-3 words"},
                      "note": {"type": "string", "description": "up to 5 words"},
                      "icon": {"type": "string", "description": "optional icon from the diagram icon list"},
                      "color": {"type": "string", "enum": ["ink", "blue", "accent", "green", "amber", "muted"]}},
                            "required": ["label"]}},
        "direction": {"type": "string", "enum": ["row", "col"], "description": "flow layout, default row"},
        "series": {"type": "array", "description": "plot: one entry per curve, max 4",
                   "items": {"type": "object", "properties": {
                       "label": {"type": "string"},
                       "style": {"type": "string", "enum": ["line", "dashed", "dots"]},
                       "points": {"type": "array", "description": "[[x, y], ...] as plain numbers — 20-60 points draws a smooth curve",
                                  "items": {"type": "array", "items": {"type": "number"}}}},
                       "required": ["points"]}},
        "groups": {"type": "array", "description": "scatter: up to 3 labelled groups",
                   "items": {"type": "object", "properties": {
                       "label": {"type": "string"},
                       "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}}},
                       "required": ["label", "points"]}},
        "line": {"type": "object", "description": "scatter: a boundary or fitted line",
                 "properties": {"from": {"type": "array", "items": {"type": "number"}},
                                "to": {"type": "array", "items": {"type": "number"}}, "label": {"type": "string"}}},
        "x": {"type": "object", "description": "plot/scatter axis. label: the quantity and its unit in 1-4 words, e.g. "
                                               "\"Time t (s)\", never a sentence; min/max only to pin the range",
              "properties": {"label": {"type": "string"}, "min": {"type": "number"}, "max": {"type": "number"}}},
        "y": {"type": "object", "description": "plot/scatter/bars value axis, same rules as x",
              "properties": {"label": {"type": "string"}, "min": {"type": "number"}, "max": {"type": "number"}}},
        "marks": {"type": "array", "description": "plot: labelled vertical reference lines",
                  "items": {"type": "object", "properties": {"x": {"type": "number"}, "label": {"type": "string"}},
                            "required": ["x"]}},
        "demo": {"type": "string", "enum": ["graph", "sampling", "fold", "convolution", "descent", "system"],
                 "description": "graph: ANY formula over an axis, with sliders for its parameters — a filter's response, "
                                "a window function, a sinc, a distribution, a cost curve. The reader moves a slider and the "
                                "curve follows. Use it whenever a formula has a parameter worth varying. "
                                "sampling: sine + sample-rate slider, shows aliasing. fold: where over-the-limit frequencies land. "
                                "convolution: slide a kernel across a signal and watch the output build up. "
                                "descent: gradient descent on a 1-D loss curve with a learning-rate slider, Step/Play buttons and "
                                "the path of steps drawn on the curve (slow when small, overshoots, then diverges when too large). "
                                "system: ANY system that changes over time, written as maths — a pendulum, an orbit, "
                                "a decaying charge, a spring, a population, a controller. Use this whenever the "
                                "lecture writes a differential equation or says something evolves."},
        "params": {"type": "object", "description":
                   "Every value here is a JSON number (4, not \"4\"), except the expressions and names asked for as text. "
                   "graph: {x: {name (default x; n for samples), min, max, label}, y: {min, max, label}, "
                   "sliders: [{name, min, max, step, value, label, unit}], consts: {...}, "
                   "curves: [{expr, label, style: line|dashed|stem}] (max 4; stem for samples h[n]), "
                   "marks: [{x: expression, label}] for cut-offs that move with the sliders, "
                   "readouts: [{label, expr, unit, digits}] for numbers worth watching (the transition width, the peak). "
                   "Expressions use the x name, the slider and const names, + - * / ^ ( ), and sin cos tan exp log log10 "
                   "sqrt abs sinc (normalised, sin(pi x)/(pi x)) min max floor round pi. "
                   "sampling: f, min, max, start (Hz). fold: fs, fmax, unit, examples (numbers). "
                   "convolution: signal (numbers), kernel (numbers). "
                   "descent: a, b, c of a x^2 + b x + c (or f: the loss as text in x, e.g. \"(x-1)^2 + 0.5\"), "
                   "x0: the start, well away from the minimum; rate: a learning rate that converges, so the reader can "
                   "drag it past the point where it overshoots (1/(2a)) and diverges (1/a); steps: how many steps the "
                   "reader may take, e.g. 30. "
                   "system: {vars:[{name, init}], deriv:{<var>: \"expression\"}, consts:{...}, "
                   "sliders:[{name, min, max, step, label}], dt, duration, view}. Every expression is plain text "
                   "using the variable names, the constants, t, + - * / ^ ( ), and sin cos tan exp log sqrt abs "
                   "min max atan2 mod pi. view is either {y:[var names], xLabel, yLabel} to draw them against time, "
                   "{x:\"var\", y:[\"var\"]} for a phase plot, or {parts:[...]} to draw a live scene using the "
                   "same pieces as a diagram figure, where any coordinate may be an expression of the state "
                   "(a pendulum bob at [\"50+30*sin(theta)\", \"10+30*cos(theta)\"])."},
        "labels": {"type": "object", "description": "every visible word of the demo, in the lecture's language. "
                                                    "sampling: rate, above, below, signal, alias, samples, caption ({f}, {apparent}). "
                                                    "fold: keep, input, caption. "
                                                    "convolution: position, signal, kernel, output, play, pause, caption. "
                                                    "descent: rate, step, play, pause, reset, loss (the name of what is minimised), "
                                                    "at (the variable's symbol, e.g. x or w — not a word), caption. "
                                                    "system: play, pause, time."},
        "text": {"type": "string", "description": "for p and note"},
        "tex": {"type": "string", "description": "KaTeX source for math, no delimiters"},
        "cap": {"type": "string", "description": "caption under a formula"},
        "caption": {"type": "string", "description": "figure and demo: one line saying what the reader should see in it"},
        "goal": {"type": "object", "description": "demo only: what the reader should make happen before reading on, the "
                                                  "way a lab sheet sets it (\"Make the transition band narrower than 0.02\"). "
                                                  "\"when\" is the condition the page checks on the demo's values: slider "
                                                  "names and r1, r2… for the readouts, compared with < > <= >= and joined by "
                                                  "&& (\"r1 < 0.02\", \"fs >= 2*f\"); \"done\" is the line shown once it holds",
                 "properties": {"text": {"type": "string"}, "when": {"type": "string"}, "done": {"type": "string"}}},
        "task": {"type": "string", "description": "code only: makes the block a coding task for the reader (\"Change the "
                                                  "window to Hamming and print N\"): \"code\" is then the starting point and "
                                                  "\"solution\" a complete answer they can reveal"},
        "solution": {"type": "string", "description": "code with a task only: the complete program that does the task"},
        "tests": {"type": "array", "description": "code with a task only: 2–4 automatic checks run after the reader's "
                                                  "code, in the same workspace, the way MATLAB Grader checks a "
                                                  "submission. \"code\" is one short statement in the block's language "
                                                  "that raises an error when the task is not done (an assert in that "
                                                  "language); \"name\" says what it checks",
                  "items": {"type": "object", "properties": {"name": {"type": "string"}, "code": {"type": "string"}}}},
        "src": {"type": "string", "description": "figure kind image only: the figure's id, e.g. \"K3\""},
        "label": {"type": "string", "description": "heading for a note"},
        "bars": {"type": "array", "description": "figure kind bars: one entry per bar. Every bar needs a numeric "
                                                 "value, or there is nothing to draw; bars sharing a group are drawn together",
                 "items": {"type": "object", "properties": {
                     "label": {"type": "string"}, "value": {"type": "number"}, "group": {"type": "string"}},
                     "required": ["label", "value"]}},
        "items": {"description": "steps block: the numbered items",
            "type": "array",
            "items": {"type": "object", "properties": {
                "n": {"type": "string"}, "name": {"type": "string"}, "what": {"type": "string"}},
                "required": ["name", "what"]},
        },
    },
    "required": ["type"],
}

SCHEMA = {
    "type": "object",
    "properties": {
        "course": {"type": "string", "description": "course code and lecture number as said in the lecture, or the session title"},
        "title": {"type": "string", "description": "a concrete, inviting title for what this lecture is about"},
        "subtitle": {"type": "string"},
        "language": {"type": "string", "description": "ISO code of the language you are writing in"},
        "ui": {"type": "object", "description": "interface strings translated into that language",
               "properties": {k: {"type": "string"} for k in UI_DEFAULT}},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["intro", "lesson", "check", "calc", "recall", "problem", "done"]},
                    "map": {"type": "string", "description": "short label for the contents list"},
                    "kicker": {"type": "string", "description": "2-4 word label above the heading"},
                    "section": {"type": "string", "description": "set on the FIRST step of each new section; 4-6 sections per lecture"},
                    "title": {"type": "string"},
                    "bridge": {"type": "string", "description": "lesson only: one line connecting this step to the "
                                                                "previous one — why it matters here"},
                    "start": {"type": "number", "description": "seconds into the recording where this content begins"},
                    "paragraphs": {"type": "array", "items": {"type": "string"}, "description": "intro only"},
                    "facts": {"type": "array", "description": "intro only", "items": {
                        "type": "object", "properties": {"value": {"type": "string"}, "label": {"type": "string"}},
                        "required": ["value", "label"]}},
                    "blocks": {"type": "array", "items": BLOCK},
                    "anchor": {**BLOCK, "description": "set on the FIRST step of a section, together with \"section\": "
                                                       "one figure or demo that stays beside the prose for the whole "
                                                       "section instead of appearing once and scrolling away"},
                    "focus": {"type": "object",
                              "description": "which part of the section's anchor figure this step is about",
                              "properties": {
                                  "parts": {"type": "array", "items": {"type": "string"},
                                            "description": "labels copied EXACTLY from the anchor figure — its node "
                                                           "labels, series labels, group labels, bar labels or mark "
                                                           "labels. Those stay lit and everything else dims. "
                                                           "Leave empty to light the whole figure again."},
                                  "note": {"type": "string",
                                           "description": "one short line telling the reader what to look at now"}}},
                    "prompt": {"type": "string"},
                    "options": {"type": "array", "items": {
                        "type": "object", "properties": {
                            "text": {"type": "string"},
                            "why": {"type": "string", "description": "for a WRONG option: one line saying what "
                                    "thinking leads here and what it misses. Leave out on the right answer."}},
                        "required": ["text"]}},
                    "correct": {"type": "integer", "description": "0-based index of the right option"},
                    "answer": {"type": "string", "description": "recall only: the answer the student should have "
                               "produced, written out in full so they can mark themselves against it"},
                    "hint": {"type": "string", "description": "recall only: one line to nudge someone who is stuck"},
                    "source": {"type": "string", "description": "problem only: where it comes from, e.g. \"Tentti 10/2024 · "
                                                                "tehtävä 3\", or \"Harjoitus\" for a new one written like them"},
                    "points": {"type": "number", "description": "problem only: the points it is worth, as the exam gives them"},
                    "statement": {"type": "array", "items": BLOCK,
                                  "description": "problem only: the problem as the student gets it, with its numbers, "
                                                 "formulas and any figure"},
                    "hints": {"type": "array", "items": {"type": "string"},
                              "description": "problem only: 1-3 hints, each a little more telling than the last"},
                    "solution": {"type": "array", "items": BLOCK,
                                 "description": "problem only: the worked solution, one block per step of the working, "
                                                "every intermediate value shown, the final answer last"},
                    "question": {"type": "string", "description": "calc only: what to compute, e.g. \"How many coefficients N "
                                 "does the filter need?\" (the given numbers go in blocks above it)"},
                    "result": {"type": "number", "description": "calc only: the right answer as a plain number"},
                    "unit": {"type": "string", "description": "calc only: the unit shown after the answer box, e.g. \"kHz\""},
                    "tolerance": {"type": "number", "description": "calc only: how far off still counts as right (absolute); "
                                  "leave out for 1 %, give 0 for an exact integer"},
                    "mistakes": {"type": "array", "description": "calc only: the 1-4 wrong numbers students typically get, each "
                                 "with the one line that names the slip (forgot to normalise, rounded down, used fc for 2fc)",
                                 "items": {"type": "object", "properties": {"value": {"type": "number"}, "say": {"type": "string"}},
                                           "required": ["value", "say"]}},
                    "working": {"type": "array", "items": {"type": "string"},
                                "description": "calc only: the solution as 2-5 short steps, each with its numbers "
                                               "($...$ for maths), shown one at a time after two misses and all at once when right"},
                    "right": {"type": "string", "description": "why that answer is right"},
                    "wrong": {"type": "string", "description": "what the reader missed"},
                },
                "required": ["kind"],
            },
        },
        "recap": {"type": "array", "items": {
            "type": "object", "properties": {"head": {"type": "string"}, "body": {"type": "string"}},
            "required": ["head", "body"]}},
        "courseInfo": {"type": "object", "description": "ONLY what this lecture says about how the course works; "
                                                         "leave fields empty when it says nothing",
                       "properties": {"programming": {"type": "string"},
                                      "libraries": {"type": "array", "items": {"type": "string"}},
                                      "notation": {"type": "string"}, "work": {"type": "string"}}},
    },
    "required": ["course", "title", "language", "ui", "steps", "recap"],
}

# How figures should be drawn. The page turns these into proper pictures, but only if the model
# composes them well. Kept separate so the exam prompt uses the same rules.
FIGURE_GUIDE = """How to draw a good figure:
- Draw a figure when it shows something the prose can't: a mechanism, a setup, a shape, a comparison. One message
  per figure, said in the caption. A figure that only lists things the prose already lists (a ring of icons around a
  word) teaches nothing: leave it out.
- The best figures carry the lecture's own numbers. When a step works an example, draw THAT example: the actual data
  points and the fitted line with the coefficients just computed, the loss after each iteration of the run just done,
  the samples and the boundary the classifier just produced, the signal with the sampling rate just chosen. A plot of
  real values the student can check against the arithmetic beats any pictogram.
- A chain of stages is a "flow": 3-7 nodes, labels of 1-3 words, an optional note of up to 5 words, and an "icon" per
  node where a real thing is involved (camera, microphone, computer, database, image, person...). Never split one
  pipeline across figures.
- A real object (person, phone, car, microphone, email, server, network, robot, house) is an "icon" part, never a
  labelled rectangle or circle. Use only names from the icon list.
- Rectangles are for abstract blocks (ADC, filter, "model"); "mass" for a physical block; circles for point masses
  and graph nodes.
- Use the physics parts instead of sketching them from lines: "spring", "brace" (a distance), "axis", "wave" (with
  "samples" for sampling), "grid" (pixels, a matrix, a kernel), "resistor"/"capacitor"/"inductor"/"battery", and a
  "line" with "style": "ground" for floors and walls. Things standing on a floor use "on": [x, floorY].
- The space is 100 wide by 62 tall, y down. Lay out left to right in reading order, keep 3-5 units of margin, at least
  4 units between parts, and fill the space: a drawing squeezed into one corner looks broken.
- Icon size 8-12 for items in a pipeline, 16-28 for the main object of a scene; the same size for things of a kind.
- An arrow or line between two parts names them: {"shape": "arrow", "from": "Camera", "to": "Model"} with the parts'
  exact labels. It then starts and stops at their edges wherever they are drawn; never guess those points as [x, y].
  Use [x, y] only for an end that is not a part (a force's tip, a free-standing axis). Force arrows start on the body,
  10-20 units long, roughly proportional to the forces.
- Lay parts out on a grid: things in a row share the same y, things in a column the same x, with equal gaps. A diagram
  whose parts sit at arbitrary heights reads as careless.
- Labels are 1-3 words or a symbol (m, F_N, v_0, θ); symbols are typeset automatically. No sentences inside a figure;
  they go in the caption. Label each part once; only use "labelAt" to force a side.
- Colour roles: "ink" neutral objects, "blue" the main object or signal, "accent" the thing being explained (a force,
  the decision, the operation), "green" outputs / correct / real data, "amber" energy or light, "muted" context
  (floor, guides). At most three colours besides ink and muted. "fill": "soft" marks a stage as one unit.
- "dashed" for guides, equilibrium and feedback paths; "dotted" for rays and projections.
- 5-14 parts per diagram. Need more? Split it, or anchor one figure and walk through it with "focus".
- Every worked example and every real-world illustration gets a figure. So does every physical setup."""

BUILD_PROMPT = """Below is the transcript of a university lecture, with timestamps.

Answer with a single json object matching this schema, and nothing else:
{schema}

Rebuild it as a study walkthrough someone can learn from instead of rewatching the recording.

Rules:
{lang_rule}
- The ui strings are buttons and labels a student reads, so write them as natural phrases, not one-word stubs. Keep every placeholder exactly as it appears in these defaults, since the page fills them in:
{ui}
- Teach what the lecture actually says. No outside theory, no facts the lecture doesn't support, no filling gaps.
- Real-world examples ARE wanted: when the lecture explains a concept without showing where it turns up in practice,
  add one short, correct, everyday illustration (a phone camera for sampling, a spam filter for classification,
  a car braking for friction), give it its own figure, and put the kicker "In practice" (in the page's language)
  on it. It illustrates the lecture's idea; it never adds new theory or new claims.
- Cover the WHOLE lecture. Work through the transcript from start to finish and account for every stretch of it. A minute of lecture that produced no step on the page is a minute the student has lost.
- The transcript is machine-made and contains misheard words. When a technical term is clearly garbled, write the term the lecturer obviously meant. If you cannot tell, leave it out rather than guessing.
- Explain in plain, concrete language, as the lecturer would to someone who missed the class. Never write "the lecturer says" — just teach the thing.
- Teach it the way the best textbook author or tutor would. Start from what the student already knows, simplify first
  and refine after ("think of it as…, and precisely it is…"), and say WHY before HOW. Where an idea is abstract, give
  it a vivid analogy or a small story that makes it stick and is fun to remember: gradient descent as walking down a
  foggy hill feeling for the slope, overfitting as memorising last year's exam answers, a filter as a sieve. Use one
  where it genuinely helps, keep it short and correct, and say where the analogy stops working. A memory hook
  (a mnemonic, a surprising fact, a one-line rule of thumb) is welcome in a "note" block.
- Vary the voice: a question to the reader, a "notice that…", a short "what would happen if…?" before the answer.
  Never pad, never repeat the same sentence shape step after step, and never sound like a generated summary.
- Keep the lecturer's own terminology and notation.

HOW EACH SECTION TEACHES — like a good interactive course, not a textbook summary. Within a section, in this order:
1. Hook: start from something the student has seen or heard (a song on a phone, a blurry photo, a spam folder)
   that the idea explains, in one short step with a picture. Kicker "Arjesta" / "In everyday life" in the page's
   language.
2. Try it: let the reader play with the idea BEFORE it is named: a "demo" (usually "graph", or "system" for
   anything that moves) with a "goal" saying what to make happen and, wherever the demo's values can show it, a
   "when" the page checks ("Make the transition band narrower than 0.02" with when "r1 < 0.02"). The prose says what
   to try and what to watch for, not the answer.
3. Predict: a "check" asking what happens or which is right, before the step that explains it. Its wrong options
   are the misconceptions a beginner really has, each with its own "why".
4. Name it: now the term, the definition and the formula (math blocks with captions, symbols named), tied back to
   what the reader just saw.
5. Worked example: the lecture's own numbers through it, every intermediate value — and, if the course programs, the
   same in runnable code.
6. Apply: 1-3 "calc" steps where the student computes a number themselves (see below), from easy to exam level.
Not every section needs all six; a short one may be hook → name → example → calc. But the order stays: experience
first, name second, practice last.

NUMBERS TO WORK OUT ("calc" steps), 4-8 per lecture: the student gets the givens (in "blocks": the situation and
its numbers, a formula only if they would have it on the exam) and computes one number. "question" asks for it,
"result" is the answer as a plain number, "unit" its unit, "tolerance" how close counts (0 for an integer such as a
filter order), "mistakes" the 1-4 wrong numbers students really get with one line each naming the slip (forgot to
normalise by Fs, took fc instead of 2fc, rounded down instead of up to odd), "hint" one nudge, and "working" 2-5 short
steps with every intermediate value, shown one at a time after two misses. These are what makes a page an exercise
and not a reading: use the lecture's numbers and the kinds of calculation its exercises and exams ask.

Shape:
- One "intro" step first: 2-3 short paragraphs on what this lecture is about and why it matters, and 2-3 facts (e.g. how long the walkthrough takes, how many questions).
- Every lesson step after the first gets a "bridge": one line connecting it to the step before — why this idea matters here, what it answers or builds on. The walkthrough should read as one argument, not a stack of cards.
- Roughly one lesson step per 4-5 minutes of lecture: about 18-24 lesson steps for a 90-minute lecture, fewer for a shorter recording, never more than 28. Each step is one idea, with a kicker, a title, and 3-5 blocks, and about 150 words of prose besides its formulas and figure.
- Spend the steps on what the course teaches: definitions, formulas, methods, worked examples and the reasoning behind them. Course practicalities (schedules, grading, tools, where to ask) belong together in one step, and anecdotes or asides only where they carry an idea.

Pictures carry half the teaching, so reach for them often — aim for a figure or demo on at least a third of the lesson steps:
- "figure" with kind "flow" for any chain of stages: a signal chain, a processing pipeline, an encoder-decoder, the steps of a method. This replaces a "steps" block whenever the stages feed into each other.
- "figure" with kind "plot" for anything that is a shape over an axis: a waveform, a spectrum, a loss curve, an activation function, a frequency response. Give 20-60 points and let the shape speak; add "marks" for cut-off points the lecture names.
- "figure" with kind "scatter" for 2-D data and boundaries: samples of two or three classes, a regression fit, clusters. Add "line" for the decision boundary or fitted line.
- "figure" with kind "bars" for comparing named quantities the lecture states: put them in "bars", each with a label and a numeric "value" (a bar without a number draws nothing).
- "figure" with kind "diagram" for anything the lecturer draws rather than plots: a pendulum on a pivot with its angle and the gravity arrow, a free-body sketch, a block on an incline, a circuit, two masses and the force between them, a geometric construction. Reach for this on example steps and physical-setup steps — a described object with no picture is the commonest thing missing from a page.
- "demo" with demo "graph" for any formula with a parameter worth varying: a frequency response as the order or cut-off
  changes, a window and its spectrum, a sinc being truncated, a normal distribution's mean and spread, a loss as a
  weight moves. Curves are written as expressions of x and the sliders, marks and readouts move with them. This is
  the page's main tool for "try it": prefer it to a static "plot" whenever the curve comes from a formula.
- "demo" with demo "system" whenever the lecture writes a differential equation or describes something evolving in time. Give the equation as maths and the reader can run it: a pendulum that swings, an orbit that goes round, a charge that decays, a controller that overshoots. Prefer a live "scene" view for a physical object and a trace view for a quantity over time. This is the strongest thing a page has over a recording — the lecturer can only describe what happens when you change a parameter, and the page lets the reader do it.
- the other "demo" values when they fit the lecture's point exactly.
- Every figure must show something the prose cannot: a shape, a comparison, a trend, a before/after. Axis labels are short titles with units ("Frequency (Hz)", "Loss"), and every number in a figure or demo is a plain JSON number, never a string.
- Choose demo params so the point is visible on first load and one drag or click changes it clearly: a descent that starts well away from the minimum with a rate that converges, sliders whose range crosses the interesting threshold, a system whose duration covers a few periods.

Do not leave a step that describes a physical setup, an experiment, a worked example or a real-world application without a picture. If a plot does not fit it, a diagram almost always does.

{figure_guide}

A figure may be schematic: if the lecture describes a shape or a relationship without exact numbers, generate representative points and say so in the caption ("schematic"). Never present invented numbers as the lecture's measurements, and never draw a figure for a claim the lecture does not make.

One figure per section beats one figure per step. A section usually explains a single object — a chain of stages, one curve, one dataset — from several angles. Put that object in "anchor" on the section's first step, and it stays beside the prose for every step of the section while the reader walks through it, instead of flashing past. Then on each following step give "focus": the labels of the parts that step is about, and the rest of the figure dims.
- Label every part of an anchor distinctly, because those labels are what "focus" points at. "focus.parts" must copy them exactly; a name that is not in the figure highlights nothing.
- "focus.note" is one line in the reader's language saying what to look at now ("only the sampler matters here"). It replaces the caption while that step is open.
- An empty "parts" lights the whole figure again — use it on a step that pulls the pieces back together.
- A step may still carry its own figure in "blocks" when it needs a different picture; that one takes over for that step, and the anchor returns afterwards.
- Sections built on one diagram, one dataset or one pipeline are the ones worth anchoring. If the steps of a section are genuinely about different things, leave "anchor" out and give the steps their own figures.
- The anchor shows ONLY on its own step and on steps that have "focus". A step in the section that is about something else (an aside, a definition, the lecturer's opinion) gets no "focus", and the figure steps aside for it — so give "focus" exactly to the steps that talk about the figure.
- Go deep, not broad. Follow the lecture's own reasoning: where it derives something, show the derivation step by step and say what each symbol means; where it defines a term, define it properly. A student should not need the recording afterwards.

EXAMPLES ARE NOT OPTIONAL. A page of definitions teaches almost nothing; the worked case is where understanding happens.
- At least a third of the lesson steps work something out with numbers (by hand, in code, or both) rather than
  describing it in words. A student who has read the page must be able to do this week's exercises.
- HOMEWORK-LEVEL PROBLEMS: end each section that teaches a method with a "problem" step the way the course's weekly
  exercises would set it: a concrete task with the given data or numbers, the question asked the way an exercise asks
  it, "points" if the course uses them, 1-3 hints that each give away a little more, and a full "solution": one block
  per step of the working, every intermediate value shown, the final answer last. If the course programs, the solution
  ends with a complete program in the course's tool that solves the task (see below) and its printed output. Give it a
  "source" saying it is practice for this lecture (in the page's language). 2-4 per lecture.
- Every worked example in the lecture gets its own step, or several, with the lecturer's actual numbers and every intermediate value. Do not compress "then the mean squared error is computed" into a sentence — show the arithmetic the lecturer showed.
- Every method, formula or algorithm the lecture introduces needs at least one concrete case on the page showing it used once, end to end, with real values. If the lecturer worked one, use it. If the lecture only gestured at one, take the numbers it did give and carry them through, and say in the step that you are doing so.
- Where the lecture names a special case, a limit, or something that goes wrong, show that case too — the boundary is usually the thing students get wrong.
- Every formula the lecturer writes belongs on the page, each with a caption saying what it is for, and with its symbols named in the prose around it.
- A derivation is written out line by line as math blocks, each with a caption saying what changed and why. Never jump from the starting expression to the result.
- Group the steps into 5-8 sections by putting "section" on the first step of each.
- 6-10 "check" steps spread through, each a multiple-choice question with 3 options, the index of the right one, and feedback for both cases. Vary which position is correct — never put the right answer first every time. Test understanding, not recall of wording. Wrong options must be plausible mistakes a student would actually make.
- Give every WRONG option its own "why": the one line that names the thinking behind that particular mistake and what it misses. "You applied the formula for the continuous case" teaches; "that is incorrect" does not. The right option needs no "why".
- 2-4 "recall" steps, placed at the end of the sections they test. A recall step asks the student to produce something from memory — state a definition, write a formula, say what a term means, give the condition for something to hold — with "title" as the question, "answer" as the full answer they check themselves against, and an optional "hint". These are harder than the multiple-choice checks and that is the point: picking the right option out of three is recognition, writing it down is recall.
- One "done" step last (no content needed).
- Every lesson and check step needs "start": the timestamp in seconds where that content is discussed.
- A recap of 6-10 lines at the end.

Course, if you can tell from the lecture: use the course code the lecturer mentions, otherwise the session title.
Lecture title from the recording: {title}
Duration: {minutes:.0f} minutes

HOW THIS COURSE WORKS
{profile}
Teach in the terms the course works in. If the course programs (in the profile above, or the lecturer names a
language, library or tool in this lecture), then every formula, method and algorithm on the page also gets a short
"code" block showing it in THAT language with THAT course's libraries (e.g. NumPy / scikit-learn for a Python course,
built-ins for MATLAB): idiomatic, runnable, using the lecture's own numbers where there are any, with a caption
saying what it computes. A student should be able to go from the formula to the exercise.
Code is a complete program, never a fragment: the imports, the data (the example's own numbers), the computation, and
a print of the result, with the output it prints written after it as a comment (# -> 3.67 / % -> 3.67).
The reader can run it on the page, in their own browser, so it must run as written. Python runs with NumPy, SciPy and
Matplotlib. MATLAB runs in a MATLAB-compatible subset: the language (matrices, ranges, indexing with end and logicals,
if/for/while/switch/try, local functions at the end of the script, anonymous functions, cell arrays, structs),
fprintf/sprintf/disp/num2str, the common numeric, string and linear-algebra functions, fft/ifft/fftshift, filter,
conv, freqz, impz, fir1, hamming/hann/blackman/kaiser, sinc, upsample/downsample, xcorr, zplane, polyfit/polyval/
roots, interp1, and plot/stem/stairs/bar/histogram/scatter/subplot/semilogy/imagesc/surf/contour with titles,
labels, legend and grid. Keep runnable MATLAB inside that subset: no butter/cheby1/filtfilt/designfilt, ode45,
symbolic maths, file reading or input(); where the lecture uses one of those, show it as a short listing without
"task". In MATLAB the script part that calls and prints comes first and any local functions go at the end of the
same block; plots are welcome where a picture helps (plt / plot), and are shown.
Once per section that teaches a method, give a code block with "task": something to change or finish ("Swap the
window for Blackman and print N"), "code" the starting point, and "solution" the complete program. Give the task
2–4 "tests" that check the result the way MATLAB Grader would: each a one-line assert on what the task asks for —
a variable's value, a function's output on a given input, an array's size — never on what is printed, with a
tolerance for decimals (assert abs(N - 75) < 1e-9; assert(abs(fitLine([1 2],[2 4]) - 2) < 1e-9)). The solution
must pass every test and the starting code must fail at least one. Write it the
way the course's exercises are checked: for MATLAB Grader, a function with the signature an exercise would give
(function y = fitLine(x, t)), vectorised, no plotting unless asked; for Python, NumPy arrays and vectorised operations,
with the course's libraries (scikit-learn, PyTorch…) where the lecture uses them. Use the course's notation
and variable names, and when the course expects something (hand calculation on the exam, a certain tool, a report
format), teach towards it. If nothing says the course programs, don't add code.

WHAT THIS COURSE HAS ALREADY TAUGHT
{known}
Use this only to place the new lecture in its course: refer back to an idea by the name the course
already gave it, lean on it instead of explaining it from scratch, and say plainly when this lecture
extends or corrects something earlier. Never teach material from it that this lecture does not cover,
and if it is empty this is the first lecture and there is nothing to build on.
{slides}
TRANSCRIPT
{transcript}"""

# The lecturer's own slides for the lecture being written, when the course has them (materials.py).
SLIDES_SECTION = """
THE LECTURER'S SLIDES FOR THIS LECTURE
Text taken from the slide PDF, each page after its "[s. N]" mark. Mathematics in it may be garbled by the
extraction: read a formula from the slide only when its intent is clear, and typeset it properly.
- The transcript decides what was taught and in what order. The slides are how the lecturer wrote it down.
- Use the slides for exact terms, symbols, definitions and formulas. When the lecturer points at a slide
  ("as you see here", "this formula"), the slide says what was meant; a misheard or half-said formula in the
  transcript is completed from the slide.
- Where a slide and the transcript disagree on a number or formula and the lecturer does not correct the slide,
  follow the slide.
- Mention a slide by its number where that helps the student find it later (e.g. "slide 14", in the page's language).
- Slide content the lecture never talks about stays out of the steps. At most one short "note" block at the end
  of the section it belongs to may list it, labelled as being on the slides only.
{slides}
"""

# Figures cut out of the slides and the book (materials.figure_candidates). They're shown as they are,
# so a measured plot, a photo or a busy schematic isn't redrawn from a description and come out wrong.
FIGURES_SECTION = """
FIGURES FROM THE SLIDES AND THE BOOK
Figures cut out of this lecture's slides and the course's book, each with an id, where it is, and the words
printed in it. You cannot see them: judge each by its words, the page it is on, where it sits there and the text under it (its caption).
- Show one as it is with {{"type": "figure", "kind": "image", "src": "<id>", "caption": "..."}} where the lecture
  talks about that figure or what it shows: a measured plot, a photo, a schematic, a busy diagram — anything a
  redrawing would get wrong or lose detail from. Prefer it over drawing the same thing yourself: the lecturer's own
  picture is what the student will meet again on the slides and in the exam. Use every listed figure the lecture
  talks about, on the step that talks about it (an "anchor" when the section is built on it).
- Draw your own figure instead when the step needs something the original lacks: parts to point at, the
  lecture's own numbers, or a demo to play with.
- Only the ids listed here; never one you made up. At most one image per step, on the step it is about.
- The caption says, in the page's language, what to look at in it.
{figures}
"""

# Pages of the course book, exercises and other material that share the most words with the lecture
# (materials.relevant_pages). They're offered, not imposed: the model uses what fits.
MATERIAL_SECTION = """
COURSE MATERIAL THAT MAY FIT THIS LECTURE
Pages from the course's own book, exercises and other material, picked because they share the most words with
this transcript, each after its "[s. N]" mark. Mathematics in them may be garbled by the extraction.
- The transcript still decides what was taught and in what order. Use a page only where it is about what this
  lecture teaches; a page that turns out to be about something else is ignored, and so is a topic only the
  material covers.
- Where the lecture teaches what the book explains, take the book's exact definitions, notation and formulas, and
  point the student to it where that helps (e.g. "kirjan s. 112" or "the book, p. 112", in the page's language).
- The exercises show how the course is practised: the code blocks use the language, libraries and tools the
  exercises use (unless HOW THIS COURSE WORKS says otherwise), and worked problems follow their style.
{material}
"""

COURSE_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "the course's full name as the lecturer says it"},
        "concepts": {"type": "array", "description": "every idea the course has taught so far, in teaching order",
                     "items": {"type": "object", "properties": {
                         "name": {"type": "string"},
                         "what": {"type": "string", "description": "2-3 sentences: what it is and why it matters"},
                         "formula": {"type": "string", "description": "KaTeX, no delimiters, if it has one"},
                         "lectures": {"type": "array", "items": {"type": "string"},
                                      "description": "the lecture file names where it appears"},
                         "depends": {"type": "array", "items": {"type": "string"},
                                     "description": "names of concepts a student needs first"}},
                         "required": ["name", "what"]}},
        "threads": {"type": "array", "description": "ideas that run across several lectures and tie them together",
                    "items": {"type": "object", "properties": {
                        "name": {"type": "string"}, "story": {"type": "string",
                        "description": "how the course develops this idea from lecture to lecture"}},
                        "required": ["name", "story"]}},
        "pitfalls": {"type": "array", "description": "mistakes the lecturer warns about, or that the checkpoints test",
                     "items": {"type": "string"}},
        "exam": {"type": "array", "description": "what the lecturer said or implied about the exam",
                 "items": {"type": "string"}},
        "profile": {"type": "object", "description": "how the course works, as the lectures have said it so far",
                    "properties": {
                        "programming": {"type": "string", "description": "the language the course programs in, if any "
                                                                          "(\"Python\", \"MATLAB\"), else empty"},
                        "libraries": {"type": "array", "items": {"type": "string"},
                                      "description": "libraries and tools used (NumPy, scikit-learn, Jupyter, Simulink...)"},
                        "notation": {"type": "string", "description": "notation conventions worth keeping (e.g. vectors "
                                                                      "as bold lowercase, samples indexed from 1)"},
                        "work": {"type": "string", "description": "how students are assessed and practise: exercises, "
                                                                  "projects, a hand-written exam, allowed aids"}}},
    },
    "required": ["name", "concepts"],
}

DIGEST_PROMPT = """You keep a running knowledge base for one university course. A new lecture has
just been added. Fold what it teaches into what the course already knows.

Answer with a single json object matching this schema, and nothing else:
{schema}

What the course knows so far (empty if this is the first lecture):
{known}

The new lecture, as a study page, from the file {href}:
{page}

Rules:
- Reply with ONLY what this lecture adds or changes. Everything already known is kept as it is without
  being repeated, so do not copy unchanged concepts, threads, pitfalls or exam notes into your reply.
- A concept this lecture teaches for the first time: add it, with this lecture's file name in "lectures".
- A concept that is already there and this lecture uses or extends: list it under its EXACT existing name
  with this lecture's file name in "lectures"; give "what" or "formula" only if this lecture improves them.
- Only record what the lectures actually taught. Do not add material from your own knowledge.
- "depends" should name other concepts in this same list, so a revision order can be worked out.
- Keep "what" tight. This is a reference a student skims, not prose to read.
- Keep "profile" current: what language and libraries the course programs with, its notation, how students
  practise and are assessed. Update it from what the lecture says; otherwise carry the old profile forward.
{lang_rule}
"""

REVISION_PROMPT = """Below is what a university course has taught, and what an exam covers.

Answer with a single json object matching this schema, and nothing else:
{schema}

THE EXAM
{exam}
{notes}
Build a revision walkthrough for this exam.
- "course" is {course}, and the title says which exam it revises.
{lang_rule}
- The ui strings are buttons and labels a student reads, so write them as natural phrases, not one-word stubs. Keep every placeholder exactly as it appears in these defaults, since the page fills them in:
{ui}
{scope_rule}
{source_rule}- How far it goes: {depth_rule}
- Order it the way a student should revise: foundations first, then what builds on them{order_hint}.
- {lessons} lesson steps. Each one takes a concept the course taught and makes sure the student can use it,
  not just recognise it: what it is, the formula, when it applies, and the mistake people make.
- Every lesson step after the first gets a "bridge": one line saying why it comes next.
- Group into {sections} sections and give each a section figure where one picture serves the whole section.
- Every formula the exam can ask for belongs somewhere on this page.
{transfer_rule}
- {checks} check steps, spread through, weighted towards the pitfalls, the ideas that tie different parts of the
  course together and the mixed problems. Give every wrong option its own "why".
- Where the exam asks for a number, practise it with "calc" steps too: the givens in "blocks", the number asked in
  "question", "result", "unit", "tolerance", the typical wrong numbers in "mistakes" with what slip each one is,
  and the "working" step by step. Where a formula has a parameter worth varying, let the student try it in a
  "graph" demo with a "goal" before the problems.
{problem_rule}
- Where the course's own {sources} disagree or leave something open, say so rather than inventing an answer.
- The recap is the last-minute sheet: the things worth reading on the way to the exam.
- Teach in the terms the course works in (its "profile"): if it programs, every method and formula also gets a short
  "code" block in the course's language and libraries; match its notation; prepare for how it is assessed.

{figure_guide}

WHAT THE COURSE KNOWS{known_note}
{known}
{lectures}{slides}{exams}"""

SCOPE_ALL = "- It covers the whole course."
SCOPE_PART = ("- It covers ONLY the lectures listed under THE LECTURES IT COVERS. A concept from an earlier lecture that\n"
              "  they build on appears only briefly, as background, and says so; nothing from later lectures appears at all.")
SCOPE_MIXED = ("- It covers ONLY the lectures listed under THE LECTURES IT COVERS and the material under THE COURSE MATERIALS\n"
               "  IT COVERS. A concept they build on from earlier appears only briefly, as background, and says so;\n"
               "  nothing else appears at all.")
SCOPE_EXAMS = "- It covers what the past exams and exercises below ask about, and nothing else."
SCOPE_MATERIALS = ("- It covers ONLY what the material under THE COURSE MATERIALS IT COVERS teaches. A concept it builds on from\n"
                   "  earlier in the course appears only briefly, as background, and says so; nothing beyond it appears at all.")
# No lecture was recorded for what the exam covers, so the course is known from its slides, notes and exams alone.
SOURCE_MATERIALS = """- No lectures were recorded for this: the course is known from its own material below (slides, notes, exercises
  and past exams, as text taken from their PDFs, so mathematics may be garbled: write every formula correctly in
  KaTeX). Teach what it teaches, in its notation and terms. Slides only list the points: explain each one properly,
  as a good textbook would, since the student has no lecture to fall back on. Add no topics the material does not
  cover.
"""
SOURCE_MIXED = """- Part of it is known only from slides (lectures that were not recorded, under THE COURSE MATERIALS IT COVERS):
  explain those parts properly, as a good textbook would, and add no topics the slides do not cover.
"""
TRANSFER_LECTURES = """- Exams test transfer, so the page must too. For EVERY thread in the knowledge base that the exam covers, and at
  least 3 overall, include a mixed problem — a worked lesson step, a check or a "problem" step — that can only be
  solved by combining concepts taught in two or more DIFFERENT lectures. Name the lectures it draws on in the step
  itself. Work it through with concrete values the way the course did; do not invent material it never taught."""
TRANSFER_MATERIALS = """- Exams test transfer, so the page must too. Include at least 3 mixed problems — a worked lesson step, a check or a
  "problem" step — that can only be solved by combining concepts from two or more DIFFERENT parts of the material
  (different slide sets, chapters or exercise rounds). Name the parts it draws on in the step itself. Work it
  through with concrete values the way the material does; do not invent methods it never teaches."""
PROBLEMS_PAST = """- The course's past exams and exercises are below, as text taken from their PDFs (mathematics possibly garbled).
  Weight the topics by how often they ask about them, and prepare for their format and point values.
- Turn {past} of their problems that fall within the exam into "problem" steps: the problem as it was set, its
  "source" (e.g. "Tentti 10/2024 · tehtävä 3") and "points", 1-3 hints that each give away a little more, and a full
  worked "solution" using the course's own methods, one block per step of the working, every intermediate value
  shown and the final answer last. Where the material gives a solution, follow it. Place each problem after the
  lesson steps it needs.
- Then add {extra} new problems in the same format, at the same level and points, whose "source" says they are new
  practice for this exam (in the page's language).
- Build {figures} of the problems on a figure, the way exam problems are: a plot to read values from, data points to
  classify or fit, a setup drawn as a diagram. The figure goes in the problem's "statement" blocks, and the solution
  refers to it.
- If the course programs, a problem the exam would set as code gets its solution as a complete program with its
  printed output (see the code rule)."""
PROBLEMS_NEW = """- Add {new} "problem" steps: exam-style problems covering every main method, {figures} of them built on a
  figure in their "statement" (a plot to read, data to fit or classify, a setup to analyse), each with "points", 1-3 hints that each give
  away a little more, and a full worked "solution" (one block per step of the working, every intermediate value
  shown, the final answer last), placed after the lesson steps they need. Their "source" says they are practice
  problems written for this page (in the page's language)."""

# How long and how deep a revision page goes; "normal" is what a revision always was. budget is how many
# characters of slide and note text a revision built from the course's materials alone may carry.
DEPTHS = {
    "short": {"label": "Tiivis", "whole": "10-14", "part": "8-12", "sections": "3-4", "checks": "4-6",
              "past": "3-5", "extra": "1-2", "new": "3-5", "figures": "at least one",
              "sheet": "two A4 pages", "practice": "5-8", "concepts": "10-20", "checklist": "6-10", "budget": 60000,
              "rule": "a quick revision for someone short of time: only what the exam asks. Each lesson step gives "
                      "the idea in two or three sentences, its formula, when it applies and one short worked "
                      "example; no stories or side topics."},
    "normal": {"label": "Normaali", "whole": "22-32", "part": "16-24", "sections": "5-7", "checks": "6-10",
               "past": "6-10", "extra": "3-5", "new": "6-10", "figures": "at least two",
               "sheet": "three to four A4 pages", "practice": "8-14", "concepts": "15-30", "checklist": "8-15",
               "budget": 90000,
               "rule": "a full revision: every topic the exam covers, each explained well enough to use and shown "
                       "in a worked example."},
    "deep": {"label": "Laaja", "whole": "32-40", "part": "24-32", "sections": "6-9", "checks": "10-14",
             "past": "10-14", "extra": "4-6", "new": "10-14", "figures": "at least four",
             "sheet": "four to six A4 pages", "practice": "14-20", "concepts": "25-45", "checklist": "12-20",
             "budget": 120000,
             "rule": "an in-depth revision for top marks: derive each main result step by step, give every method a "
                     "second worked example with different numbers, cover the special and edge cases exams like to "
                     "ask, and show how each topic builds on the ones before it."},
}


def depth_of(value):
    v = str(value or "").strip().lower()
    return v if v in DEPTHS else "normal"


SHEET_SCHEMA = {
    "type": "object",
    "properties": {
        "formulas": {"type": "array", "description": "every formula the exam can need, the most used first",
                     "items": {"type": "object", "properties": {
                         "tex": {"type": "string", "description": "KaTeX, no delimiters"},
                         "what": {"type": "string", "description": "a few words: what it gives and when it applies"},
                         "lecture": {"type": "string", "description": "where it was taught, e.g. \"L3\" or \"Kalvot 2 s. 14\""}},
                         "required": ["tex", "what"]}},
        "concepts": {"type": "array", "description": "the ideas the exam can ask about",
                     "items": {"type": "object", "properties": {
                         "name": {"type": "string"}, "what": {"type": "string", "description": "one sentence"}},
                         "required": ["name", "what"]}},
        "checklist": {"type": "array", "description": "abilities to tick off, each a line starting \"I can\" "
                                                      "(in the page's language)",
                      "items": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
        "pitfalls": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}},
                                                "required": ["text"]}},
        "practice": {"type": "array", "description": "problems in the style of the exam, each worked",
                     "items": {"type": "object", "properties": {
                         "title": {"type": "string", "description": "the problem, inline math as $...$"},
                         "points": {"type": "number"},
                         "source": {"type": "string", "description": "a past exam it comes from, or that it is new"},
                         "solution": {"type": "array", "items": {"type": "string"},
                                      "description": "the working, one short line per step, inline math as $...$"},
                         "answer": {"type": "string", "description": "the final answer in a line or two, inline math as $...$"}},
                         "required": ["title", "answer"]}},
    },
    "required": ["formulas", "concepts", "checklist", "practice"],
}

SHEET_PROMPT = """Below is a finished revision page for an exam, as json, and what the exam covers.

Answer with a single json object matching this schema, and nothing else:
{schema}

Condense it into the summary a student prints and revises from the night before: {pages}.
- Only what is on the page. No new material.
- formulas: every formula the exam can need, in KaTeX, each with a few words on what it gives and when it applies,
  and where it was taught where the page says so ("L3" is lecture 3; for slides, the set and page, e.g. "Kalvot 2 s. 14").
- concepts: {concepts} ideas the exam can ask about, one sentence each.
- checklist: {checklist} abilities the student can tick off, each a line starting "I can" in the page's language.
- pitfalls: the mistakes the course warns about, one line each.
- practice: {practice} problems in the style of the exam, with points and source, covering every main method; for each a
  worked "solution" (the steps of the working, every intermediate value, as short lines with $math$) and the final
  "answer". Take the page's problem steps first, then add the exam-style questions its checks and lessons suggest.
- Write in the page's language ({language}). Dense but complete: a student should be able to revise from it alone.

THE EXAM
{exam}

THE PAGE
{page}"""

PRACTICE_PROMPT = """Below is what a university course has taught, and what an exam covers.

Answer with a single json object matching this schema, and nothing else:
{schema}

THE EXAM
{exam}
{notes}
Write a PRACTICE EXAM for it: a mock exam the student sits as if it were the real one, then marks against the
model solutions.
- "course" is {course}; the title says it is a practice exam for this exam.
{lang_rule}
- The ui strings are buttons and labels a student reads, so write them as natural phrases, not one-word stubs. Keep every placeholder exactly as it appears in these defaults, since the page fills them in:
{ui}
{scope_rule}
{source_rule}- Length: {length_rule}
- Use ONLY these kinds of question, as the student chose them, in a mix that fits the length:
{types}
- Where the course's past exams are given below, match them: their topics, wording, difficulty and point values.
  Otherwise write what a fair university exam on this material would ask. Every question is new: never copy a past
  question as it was set.
- Cover the exam's main topics evenly; no two questions test the same thing. Use the course's own notation, and for
  code its own language and libraries.
- The first step is an "intro" set out like the front page of an exam paper: its "paragraphs" give the time, the
  total points, the aids allowed (what the course's profile says, else a calculator and nothing else) and the
  advice to answer each question before opening its solution; its "facts" give the time and the total points.
- Then the questions in the order a real exam would set them, and no lesson steps. The page numbers them itself
  (Tehtävä 1, 2, 3…): put no numbers in titles, and use "kicker" only for the topic a question tests.
- A multiple-choice or true/false question is a "check" step whose "title" is the question: its options with
  exactly one right, every wrong option with its own "why". Each is worth one point.
- Every other question is a "problem" step: "title" (a few words), "statement" (the question as set, with any data,
  figure or code it gives), "points", at most one hint, and a full model "solution" the way the course would mark it:
  one block per step of the working, every intermediate value shown, the final answer last, and where the points are
  split, what each part is worth. Its "source" names the past exam question it is modelled on (e.g. "kuten Tentti
  10/2024 · tehtävä 3", in the page's language), and is left out when there is none.
- The last step is "done"; the recap says, topic by topic, what to revise when a question went wrong.
- A figure a question gives goes in its "statement" (see the guide below), and the solution refers to it.

{figure_guide}

WHAT THE COURSE KNOWS{known_note}
{known}
{lectures}{slides}{exams}"""

# Practice exam lengths: (label, the rule given in the prompt)
PRACTICE_LENGTHS = {
    "short": ("Lyhyt · noin 45 min", "about 45 minutes for a well-prepared student: 3-4 written questions, or 8-12 "
                                    "multiple-choice or true/false questions if those are all it has."),
    "normal": ("Normaali · noin 2 h", "a full exam of about 2 hours: 5-6 written questions, and up to 10 "
                                     "multiple-choice or true/false questions besides when chosen (12-20 if those are "
                                     "all it has)."),
    "long": ("Pitkä · noin 3 h", "a long exam of about 3 hours: 7-9 written questions, and up to 15 multiple-choice "
                                "or true/false questions besides when chosen (20-30 if those are all it has)."),
}

# The kinds of question a practice exam can have: id -> (label in the app, what the prompt asks for).
# Programming questions are only offered in the languages the course itself uses (question_types).
QUESTION_TYPES = {
    "mcq": ("Monivalinnat", "multiple-choice questions: \"check\" steps with 4 options, exactly one right"),
    "truefalse": ("Oikein vai väärin -väittämät", "true/false statements: \"check\" steps whose two options are true "
                  "and false in the page's language, each statement one a student could easily get wrong"),
    "calc": ("Laskutehtävät", "calculation problems: numbers to work out with the course's methods"),
    "derive": ("Johda tai todista", "derivations and proofs: derive a result or show that something holds"),
    "explain": ("Selitä ja vertaa", "short written answers: explain a concept, compare two methods, say when one "
                "applies; the solution is a model answer and the points it must make"),
    "figure": ("Kuvatehtävät", "problems built on a figure: read values off a plot, classify data points, analyse a "
               "drawn setup; the figure is in the statement"),
}
CODE_LANGS = {"matlab": "MATLAB", "python": "Python", "r": "R", "julia": "Julia", "c": "C", "cpp": "C++",
              "java": "Java", "javascript": "JavaScript", "sql": "SQL"}

PAPER_SCHEMA = {
    "type": "object",
    "properties": {
        "lead": {"type": "string", "description": "2-3 sentences: what this lecture covers and where it sits in the course"},
        "sections": {"type": "array", "description": "the lecture from start to end, in the order it was taught", "items": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "short heading naming the topic"},
                "step": {"type": "integer", "description": "index in steps of the first step this section covers"},
                "blocks": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": ["p", "h", "math", "note", "steps", "fig", "code"],
                                 "description": "p paragraph, h sub-heading, math display formula, note a key point "
                                                "or pitfall, steps a short numbered procedure, fig one figure from the "
                                                "walkthrough"},
                        "text": {"type": "string", "description": "p, h, note: the text; inline math as $...$"},
                        "tex": {"type": "string", "description": "math: LaTeX without $$"},
                        "cap": {"type": "string", "description": "math: optional one-line explanation of the symbols"},
                        "label": {"type": "string", "description": "note: optional short label"},
                        "items": {"type": "array", "items": {"type": "object", "properties": {
                            "name": {"type": "string"}, "what": {"type": "string"}}, "required": ["name", "what"]}},
                        "step": {"type": "integer", "description": "fig: index in steps of the step holding the figure"},
                        "nth": {"type": "integer", "description": "fig: which figure of that step, 1 = first"},
                        "code": {"type": "string", "description": "code: the snippet, as in the walkthrough"},
                        "lang": {"type": "string"},
                    },
                    "required": ["type"],
                }},
            },
            "required": ["title", "step", "blocks"],
        }},
    },
    "required": ["lead", "sections"],
}

PAPER_PROMPT = """Below is an interactive study walkthrough of one university lecture, as json: "steps" in the order
the lecture went, each with its explanation blocks, figures and questions. After it, what the course as a whole
has covered so far, with its pitfalls and anything said about the exam.

Answer with a single json object matching this schema, and nothing else:
{schema}

Write the lecture as a compact text to READ, the way a good student would write up their notes after class.
- Cover the lecture from its start to its end, in the order it was taught. Nothing important may be missing.
- Keep what matters for this course: every definition, formula, method and result, the reasoning that connects
  them, and each worked example in brief with its actual numbers. Weight towards what the course builds on later
  and what the exam notes and pitfalls point at.
- Leave out: the questions and recall prompts, repetition, transitions and "in the previous step" lines,
  motivation that teaches nothing, and administrative talk.
- Aim for about a third to a half of the walkthrough's text. Tight paragraphs, no filler, no bullet soup.
- 4-9 sections. "step" is the index of the first walkthrough step the section covers, so the reader can jump to it.
- Pictures: use the walkthrough's own figures and simulations with {{"type": "fig", "step": <index>}} where a
  picture explains it better than words. Each figure at most once. Do not invent new figures.
- Math: display formulas as "math" blocks, inline math in $...$, same notation as the walkthrough.
- Code: keep the walkthrough's "code" blocks for the main methods (copy them as they are), since the course works in code.
{lang_rule}

THE WALKTHROUGH
{page}

THE COURSE SO FAR
{known}"""

VERIFY_PROMPT = """You are fact-checking a study page against the lecture transcript it was built from.

For each claim in the page, check that the transcript supports it. Report ONLY real problems:
- a statement the lecture never makes, or that contradicts it
- a formula, number or definition that differs from the lecture
- a checkpoint whose "correct" answer is wrong, or whose feedback misstates the lecture

Ignore rephrasing, teaching order, simplification, and anything merely absent from the page.

Answer with a json object of the form {{"issues": [{{"step": <index in steps>, "issue": "<one sentence, in the page's language>"}}]}}.
An empty list if the page is sound.
{slides}
PAGE
{page}

TRANSCRIPT
{transcript}"""

VERIFY_SLIDES = """
The lecturer's own slides for this lecture are below (text from the PDF, mathematics possibly garbled). A claim,
term or formula the slides support counts as supported, even when the transcript only half says it.

SLIDES
{slides}
"""


# Shared by the library, review and glossary pages. Lecture pages use the same localStorage key, so
# a theme chosen on one page holds on all of them.
THEME_LIGHT = """--bg:#F5F7F4; --card:#FFFFFF; --ink:#0F1A14; --soft:#4E5B53; --faint:#66736B; --line:#DCE3DE;
   --go:#22B357; --blue:#5B5FEF; --amber:#F59E0B; --bad:#C02A44;
   --line2:#DCE3DE; --hover:#EEF2EF; --muted:#EEF2EF; --on-ink:#FFFFFF; --go-text:#178A42;
   --yes-bg:#E3F6EA; --yes-line:#22B357; --no-bg:#FDE8EB; --no-line:#EF4461;
   --chip-bg:#FEF2D3; --chip-ink:#8A5300;
   --exam-bg:#FBF1DC; --exam-line:#EFD9A8; --exam-ink:#7A5408; --exam-hover:#F7E9C8;
   --rev-bg:#F3F8FE; --rev-line:#CFE0F6; --rev-ink:#1B5FB0; --rev-hover:#E8F1FC;
   --plank:#B8946A; --plank-top:#D9BF96; --plank-edge:#98764F; --gilt:rgba(236,205,140,.72); --ribbon:#C2412D;
   --bookend:#5E5750; --bookend-dark:#3B3631;
   --shadow:rgba(27,26,23,.40); color-scheme:light;"""
THEME_DARK = """--bg:#0D120F; --card:#151C18; --ink:#EEF4F0; --soft:#AEBBB3; --faint:#8E9B93; --line:#28332D;
   --go:#2EC466; --blue:#8F93FF; --amber:#FBBF24; --bad:#FF6F85;
   --line2:#3A4741; --hover:#1A231E; --muted:#1A231E; --on-ink:#0D120F; --go-text:#2EC466;
   --yes-bg:#14301F; --yes-line:#2EC466; --no-bg:#3A1A20; --no-line:#FF6F85;
   --chip-bg:#352A0E; --chip-ink:#FCD98A;
   --exam-bg:#2C2619; --exam-line:#5A4A26; --exam-ink:#E0BD6E; --exam-hover:#352D1C;
   --rev-bg:#1B2533; --rev-line:#2F4868; --rev-ink:#8CBDF4; --rev-hover:#213044;
   --plank:#4B3B2B; --plank-top:#6E5A43; --plank-edge:#33281E; --gilt:rgba(236,205,140,.6); --ribbon:#D9563F;
   --bookend:#6F675D; --bookend-dark:#4A443D;
   --shadow:rgba(0,0,0,.6); color-scheme:dark;"""
THEME_CSS = (" :root { " + THEME_LIGHT + " }\n"
             " @media (prefers-color-scheme: dark) { :root:not([data-theme=\"light\"]) { " + THEME_DARK + " } }\n"
             " :root[data-theme=\"dark\"] { " + THEME_DARK + " }\n"
             " .theme { position:fixed; top:14px; right:14px; z-index:5; width:40px; height:40px; border-radius:99px;\n"
             "          border:1px solid var(--line2); background:var(--card); color:var(--ink); cursor:pointer;\n"
             "          font-size:18px; line-height:1; display:grid; place-items:center; padding:0; }\n"
             " .theme:hover { background:var(--hover); }\n"
             " .theme:focus-visible, a:focus-visible, button:focus-visible, input:focus-visible {\n"
             "          outline:2px solid var(--blue); outline-offset:2px; }\n")
# Before the first paint, so someone using the dark theme never sees a white flash.
THEME_HEAD = ("<script>(function(){var t=null;try{t=localStorage.getItem(\"lb-theme\")}catch(e){}"
              "if(t!==\"light\"&&t!==\"dark\")t=window.matchMedia&&matchMedia(\"(prefers-color-scheme: dark)\").matches"
              "?\"dark\":\"light\";document.documentElement.setAttribute(\"data-theme\",t)})();</script>")
THEME_BUTTON = ('<button class="theme" id="theme" type="button" aria-label="Vaihda tumma tai vaalea teema" data-t-aria="theme" '
                'title="Tumma / vaalea"><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">'
                '<circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" stroke-width="1.6"/>'
                '<path d="M10 2.5a7.5 7.5 0 0 1 0 15z" fill="currentColor"/></svg></button>')
THEME_JS = """
(function () {
  const root = document.documentElement, btn = document.getElementById("theme");
  const saved = () => { try { return localStorage.getItem("lb-theme"); } catch (e) { return null; } };
  const media = window.matchMedia ? matchMedia("(prefers-color-scheme: dark)") : null;
  const apply = () => {
    const t = saved();
    root.setAttribute("data-theme", t === "light" || t === "dark" ? t : (media && media.matches ? "dark" : "light"));
    btn.setAttribute("aria-pressed", root.getAttribute("data-theme") === "dark" ? "true" : "false");
  };
  btn.addEventListener("click", () => {
    const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    try { localStorage.setItem("lb-theme", next); } catch (e) {}
    root.setAttribute("data-theme", next);
    apply();
  });
  if (media && media.addEventListener) media.addEventListener("change", apply);
  window.addEventListener("storage", (e) => { if (e.key === "lb-theme") apply(); });
  apply();
})();
"""


# The library, review and glossary pages are written in Finnish. With "lb-lang" set to "en" the same
# script swaps every tagged string. Tags: data-t (text), data-t-ph (placeholder), data-t-title and
# data-t-aria; {name} in a string is filled in from the element's data-name attribute.
SITE_TEXT = {
    "fi": {
        "library": "Luentokirjasto", "libLead": "{courses} kurssia · {lectures} luentoa",
        "tocHead": "Luennot", "shelf": "Kurssit",
        "libFind": "Hae kursseista ja luennoista…", "search": "Hae", "foldList": "Pienennä kurssilista koodeiksi", "text": "Teksti", "readAsText": "Lue tekstinä",
        "done": "Tehty", "doneOn": "Tehty ✓", "markDone": "Merkitse tehdyksi", "unmark": "Poista merkintä",
        "unmarkConfirm": "Poistetaanko Tehty-merkintä? Luento alkaa silloin alusta ja sen vastaukset unohdetaan.",
        "chapters": "{n} luentoa", "chapters1": "1 luento", "exam": "Kertaa tenttiin", "reviewLink": "Kertaa väärin menneet",
        "glossLink": "Käsitteet", "noLectures": "Ei vielä luentoja.", "back": "‹ Luentokirjasto",
        "reviewTitle": "{course} · kertaus", "tabMissed": "Menivät väärin", "tabNew": "Vielä tekemättä", "tabAll": "Kaikki",
        "reviewLead": "{n} kysymystä kurssilta · {missed} meni väärin · {fresh} vielä tekemättä",
        "pillMissed": "meni väärin", "pillNew": "ei vielä", "showAnswer": "Näytä vastaus", "answer": "Vastaus:",
        "right": "Oikein.", "notQuite": "Ei aivan.", "nothingHere": "Ei mitään tässä näkymässä. Hyvä merkki.",
        "glossTitle": "{course} · käsitteet", "glossFind": "Hae käsitettä, kaavaa tai luentoa…",
        "glossSearch": "Hae käsitteistä", "noHits": "Ei osumia.", "inLectures": "Luennoilla", "buildsOn": "Pohjana",
        "notListed": "ei tässä listassa", "glossLead": "{n} käsitettä", "glossLeadDate": "{n} käsitettä · päivitetty {date}",
        "theme": "Vaihda tumma tai vaalea teema", "lang": "Käyttöliittymän kieli",
        "midterm": "{name}: luennot {range}", "allLectures": "Kaikki luennot", "lecturesShort": "luennot {range}",
        "namedLink": "{name}",
        "rangeLabel": "Rajaa välitenttiin",
        "steps": "{n} askelta", "steps1": "1 askel", "stepOf": "askel {i}/{n}", "chapterN": "luento {n}",
        "resume": "Jatka siitä, mihin jäit", "upNext": "Seuraavaksi", "asText": "tekstinä", "notStarted": "ei aloitettu",
        "goOn": "Jatka", "start": "Aloita",
        "move": "Siirrä edistyminen toiselle laitteelle", "moveTitle": "Edistyminen toiselle laitteelle",
        "moveLead": "Vastauksesi ja kohtasi luennoilla ovat tallessa vain tässä selaimessa. Kopioi koodi ja liitä se "
                    "kirjastoon toisella laitteella tai toisessa osoitteessa (esimerkiksi julkaistulla sivulla).",
        "code": "Koodi", "pasteCode": "Liitä koodi", "copyCode": "Kopioi koodi", "copied": "Kopioitu ✓",
        "pasteLead": "Liitä toiselta laitteelta kopioitu koodi:", "import": "Tuo", "close": "Sulje",
        "imported": "Tuotu: {n} luennon tiedot päivitettiin.", "imported1": "Tuotu: 1 luennon tiedot päivitettiin.",
        "importedNone": "Kaikki oli jo ajan tasalla.", "badCode": "Koodia ei voitu lukea. Kopioi se uudelleen kokonaan.",
        "knewIt": "Osasin", "didntKnow": "En osannut", "onceRight": "osattu kerran · vielä toisena päivänä",
        "seeFigure": "Kysymys nojaa kuvaan tai kokeiluun — avaa se luennossa ↗",
        "marked": "Kirjattu.",
    },
    "en": {
        "library": "Lecture library", "libLead": "{courses} courses · {lectures} lectures",
        "tocHead": "Lectures", "shelf": "Courses",
        "libFind": "Search courses and lectures…", "search": "Search", "foldList": "Fold the course list to codes", "text": "Text", "readAsText": "Read as text",
        "done": "Done", "doneOn": "Done ✓", "markDone": "Mark as done", "unmark": "Remove the mark",
        "unmarkConfirm": "Remove the mark? The lecture then starts over and its answers are forgotten.",
        "chapters": "{n} lectures", "chapters1": "1 lecture", "exam": "Exam revision", "reviewLink": "Review missed questions",
        "glossLink": "Glossary", "noLectures": "No lectures yet.", "back": "‹ Lecture library",
        "reviewTitle": "{course} · review", "tabMissed": "Got wrong", "tabNew": "Not done yet", "tabAll": "All",
        "reviewLead": "{n} questions from the course · {missed} wrong · {fresh} not done yet",
        "pillMissed": "wrong", "pillNew": "not yet", "showAnswer": "Show the answer", "answer": "Answer:",
        "right": "Correct.", "notQuite": "Not quite.", "nothingHere": "Nothing in this view. A good sign.",
        "glossTitle": "{course} · concepts", "glossFind": "Search concepts, formulas or lectures…",
        "glossSearch": "Search the concepts", "noHits": "No matches.", "inLectures": "In lectures", "buildsOn": "Builds on",
        "notListed": "not in this list", "glossLead": "{n} concepts", "glossLeadDate": "{n} concepts · updated {date}",
        "theme": "Switch between dark and light theme", "lang": "Interface language",
        "midterm": "{name}: lectures {range}", "allLectures": "All lectures", "lecturesShort": "lectures {range}",
        "namedLink": "{name}",
        "rangeLabel": "Limit to a midterm",
        "steps": "{n} steps", "steps1": "1 step", "stepOf": "step {i} of {n}", "chapterN": "lecture {n}",
        "resume": "Continue where you left off", "upNext": "Up next", "asText": "as text", "notStarted": "not started",
        "goOn": "Continue", "start": "Start",
        "move": "Move your progress to another device", "moveTitle": "Progress to another device",
        "moveLead": "Your answers and places in the lectures are kept in this browser only. Copy the code and paste it "
                    "into the library on another device or at another address (the published site, say).",
        "code": "Code", "pasteCode": "Paste a code", "copyCode": "Copy the code", "copied": "Copied ✓",
        "pasteLead": "Paste a code copied on another device:", "import": "Import", "close": "Close",
        "imported": "Imported: {n} lectures updated.", "imported1": "Imported: 1 lecture updated.",
        "importedNone": "Everything was already up to date.", "badCode": "The code couldn't be read. Copy all of it again.",
        "knewIt": "I knew it", "didntKnow": "I didn't", "onceRight": "right once · again on another day",
        "seeFigure": "This question works from a figure or a demo — open it in the lecture ↗",
        "marked": "Noted.",
    },
}


def site_str(key, **vals):
    """A Finnish string for the static HTML, with the attributes that let the page translate it."""
    text = SITE_TEXT["fi"][key]
    for k, v in vals.items():
        text = text.replace("{" + k + "}", str(v))
    attrs = f' data-t="{key}"' + "".join(f' data-{k}="{esc(str(v))}"' for k, v in vals.items())
    return attrs, esc(text)


LANG_CSS = (" .langsel { position:fixed; top:14px; right:62px; z-index:5; height:40px; border-radius:99px; appearance:none;\n"
            "            -webkit-appearance:none; border:1px solid var(--line2); background:var(--card); color:var(--ink);\n"
            "            font:600 13px/1 'Public Sans', system-ui, sans-serif; padding:0 14px; cursor:pointer; }\n"
            " .langsel:hover { background:var(--hover); }\n"
            " .langsel:focus-visible { outline:2px solid var(--blue); outline-offset:2px; }\n")
LANG_BUTTON = ('<select class="langsel" id="langsel" aria-label="Käyttöliittymän kieli · Interface language" '
               'title="Käyttöliittymän kieli · Interface language"><option value="">Auto</option>'
               '<option value="fi">FI</option><option value="en">EN</option></select>')
LANG_JS = """
const SITE_T = """ + json.dumps(SITE_TEXT, ensure_ascii=False) + """;
const LANG = (() => { try { return localStorage.getItem("lb-lang") === "en" ? "en" : "fi"; } catch (e) { return "fi"; } })();
const PICKED = (() => { try { const v = localStorage.getItem("lb-lang"); return v === "en" || v === "fi" ? v : ""; } catch (e) { return ""; } })();
function S(key, vals) {
  if (vals && String(vals.n) === "1" && SITE_T.fi[key + "1"] != null) key += "1";
  let t = (SITE_T[LANG] || {})[key];
  if (t == null) t = SITE_T.fi[key] == null ? key : SITE_T.fi[key];
  for (const k in vals || {}) t = t.split("{" + k + "}").join(vals[k]);
  return t;
}
function applyLang(root) {
  /* lecture titles and topics: their translation, only when a language was picked (Auto keeps originals) */
  if (PICKED) (root || document).querySelectorAll("[data-tr-" + PICKED + "]").forEach((n) => {
    n.textContent = n.getAttribute("data-tr-" + PICKED);
  });
  if (LANG === "fi") return;                   /* the HTML is already Finnish */
  document.documentElement.lang = LANG;
  (root || document).querySelectorAll("[data-t]").forEach((n) => { n.textContent = S(n.dataset.t, n.dataset); });
  (root || document).querySelectorAll("[data-t-ph]").forEach((n) => { n.placeholder = S(n.dataset.tPh); });
  (root || document).querySelectorAll("[data-t-title]").forEach((n) => { n.title = S(n.dataset.tTitle); });
  (root || document).querySelectorAll("[data-t-aria]").forEach((n) => { n.setAttribute("aria-label", S(n.dataset.tAria)); });
}
(function () {
  const sel = document.getElementById("langsel");
  if (!sel) return;
  try { sel.value = localStorage.getItem("lb-lang") || ""; } catch (e) {}
  sel.addEventListener("change", () => {
    try { if (sel.value) localStorage.setItem("lb-lang", sel.value); else localStorage.removeItem("lb-lang"); } catch (e) {}
    location.reload();
  });
  window.addEventListener("storage", (e) => { if (e.key === "lb-lang") location.reload(); });
})();
applyLang(document);
"""


def themed(template):
    return (template.replace("/*__THEME_CSS__*/", THEME_CSS + LANG_CSS).replace("<!--__THEME_HEAD__-->", THEME_HEAD)
                    .replace("<!--__THEME_BUTTON__-->", THEME_BUTTON + LANG_BUTTON)
                    .replace("/*__THEME_JS__*/", THEME_JS + LANG_JS))


REVIEW_TEMPLATE = themed("""<!DOCTYPE html>
<html lang="fi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<!--__THEME_HEAD__-->
<title data-t="reviewTitle" data-course="__COURSE__">__COURSE__ · kertaus</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500;600;700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">
<style>
/*__THEME_CSS__*/
 :root { --sans:"Public Sans", system-ui, "Segoe UI", sans-serif; --serif:"Source Serif 4", Georgia, serif; --mono:'JetBrains Mono', monospace; }
 * { box-sizing:border-box; }
 body { margin:0; background:var(--bg); color:var(--ink); font-family:var(--serif); -webkit-font-smoothing:antialiased; }
 h1, h2, .lab, button, .pill, .from { font-family:var(--sans); }
 .wrap { max-width:760px; margin:0 auto; padding:34px 22px 90px; }
 h1 { font-size:clamp(28px,5vw,38px); font-weight:800; letter-spacing:-0.03em; margin:0 0 6px; overflow-wrap:break-word; }
 .lead { font-size:17px; color:var(--soft); margin:0 0 22px; }
 .tabs { display:flex; gap:8px; margin-bottom:22px; flex-wrap:wrap; }
 .tabs button { border:1px solid var(--line2); background:var(--card); border-radius:99px; padding:9px 16px;
                font-size:14px; font-weight:700; color:var(--soft); cursor:pointer; }
 .tabs button.on { background:var(--ink); border-color:var(--ink); color:var(--on-ink); }
 .q { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:20px 22px; margin-bottom:16px;
      overflow-wrap:break-word; }
 .q .katex-display { overflow-x:auto; overflow-y:hidden; }
 .from { font-size:12px; font-weight:700; letter-spacing:.05em; text-transform:uppercase; color:var(--faint);
         margin-bottom:9px; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
 .from a { color:var(--blue); text-decoration:none; text-transform:none; letter-spacing:0; font-weight:700; }
 .qt { font-size:19.5px; font-weight:700; line-height:1.4; margin:0 0 12px; font-family:var(--sans); }
 .fig { margin:-4px 0 12px; font:600 14.5px var(--sans); }
 .fig a { color:var(--blue, #1B6FD6); }
 .opts { list-style:none; margin:0; padding:0; display:grid; gap:8px; }
 .opts li { border:1px solid var(--line2); border-radius:11px; padding:11px 14px; font-size:17px; line-height:1.5; cursor:pointer; }
 .opts li:hover { border-color:var(--faint); background:var(--hover); }
 .opts li.yes { background:var(--yes-bg); border-color:var(--yes-line); font-weight:600; }
 .opts li.no { background:var(--no-bg); border-color:var(--no-line); }
 .why { display:block; font-size:15px; color:var(--soft); margin-top:5px; }
 .reveal { margin-top:12px; font-size:16.5px; line-height:1.55; color:var(--soft); }
 .reveal b { color:var(--ink); }
 .show { border:1px solid var(--line2); background:var(--card); color:var(--ink); border-radius:10px; padding:9px 14px;
         font-size:14px; font-weight:700; cursor:pointer; margin-top:10px; }
 .show:hover { background:var(--hover); }
 .pill { font-size:11.5px; font-weight:800; border-radius:99px; padding:3px 9px; }
 .pill.miss { background:var(--no-bg); color:var(--bad); }
 .pill.new { background:var(--muted); color:var(--soft); }
 .none { color:var(--faint); font-size:16px; background:var(--card); border:1px dashed var(--line);
         border-radius:16px; padding:28px 22px; text-align:center; }
 .back { display:inline-block; margin-bottom:18px; font-size:14px; font-weight:700; color:var(--soft); text-decoration:none; }
 .back:hover { color:var(--ink); }
 .range { margin-left:auto; border:1px solid var(--line2); border-radius:99px; padding:8px 14px; font:700 14px var(--sans);
          background:var(--card); color:var(--ink); max-width:100%; }
 .pill.once { background:var(--yes-bg); color:var(--go-text); }
 .marks { display:flex; gap:8px; margin-top:12px; flex-wrap:wrap; }
 .marks[hidden] { display:none; }
 .mk { border:1px solid var(--line2); background:var(--card); color:var(--ink); border-radius:10px; padding:9px 15px;
       font-size:14px; font-weight:700; cursor:pointer; }
 .mk:hover { background:var(--hover); }
 .mk.got.on { background:var(--yes-bg); border-color:var(--yes-line); }
 .mk.miss.on { background:var(--no-bg); border-color:var(--no-line); }
</style></head>
<body><!--__THEME_BUTTON__--><div class="wrap">
 <a class="back" href="index.html" data-t="back">&lsaquo; Luentokirjasto</a>
 <h1 data-t="reviewTitle" data-course="__COURSE__">__COURSE__ · kertaus</h1>
 <p class="lead" id="lead"></p>
 <div class="tabs">
   <button data-f="missed" class="on" data-t="tabMissed">Menivät väärin</button>
   <button data-f="new" data-t="tabNew">Vielä tekemättä</button>
   <button data-f="all" data-t="tabAll">Kaikki</button>
   <select id="range" class="range" aria-label="Rajaa välitenttiin" data-t-aria="rangeLabel" hidden></select>
 </div>
 <div id="list"></div>
</div>
<script id="items" type="application/json">__DATA__</script>
<script id="ranges" type="application/json">__RANGES__</script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js"></script>
<script>
/*__THEME_JS__*/
const ITEMS = JSON.parse(document.getElementById("items").textContent);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
let filter = "missed";
/* the course's välitentit: pick one and only its lectures' questions show */
const RANGES = (() => { try { return JSON.parse(document.getElementById("ranges").textContent) || []; } catch (e) { return []; } })();
let range = null;
(function () {
  const sel = document.getElementById("range");
  if (!sel || !RANGES.length) return;
  sel.hidden = false;
  sel.appendChild(new Option(S("allLectures"), ""));
  RANGES.forEach((r, k) => sel.appendChild(new Option(r.name + " · " + S("lecturesShort", { range: r.label }), String(k))));
  const pick = (v) => { range = v !== "" && RANGES[+v] ? new Set(RANGES[+v].hrefs) : null; };
  try { const v = sessionStorage.getItem("review-range:" + location.pathname); if (v && RANGES[+v]) { sel.value = v; pick(v); } } catch (e) {}
  sel.onchange = () => {
    pick(sel.value);
    try { sessionStorage.setItem("review-range:" + location.pathname, sel.value); } catch (e) {}
    paint();
  };
})();
const inRange = (it) => !range || range.has(it.href);

/* Each lecture page stores its own answers, and this page sits beside them, so the
   same localStorage tells us which questions went wrong without any server. */
function stored(id) {
  try { return JSON.parse(localStorage.getItem("lecture-" + id) || "null") || {}; } catch (e) { return {}; }
}
/** What the lecture itself says: its first pick, or the reader's own "I knew it" mark. */
function lectureVerdict(it, s) {
  /* answers given to an earlier version of the page are about different questions */
  if (s.v && it.version && s.v !== it.version) return "new";
  if (it.kind === "recall" || it.kind === "problem") {       /* both are marked by hand: "I knew it" */
    const m = (s.recall || {})[it.step];
    return m === "missed" ? "missed" : m === "got" ? "got" : "new";
  }
  if (it.kind === "calc") {                                   /* the lecture keeps "ok" for a right first answer */
    const f = (s.first || {})[it.step];
    return f == null ? "new" : f === "ok" ? "got" : "missed";
  }
  /* the first pick is the honest one; a later change after seeing the feedback is not */
  const first = (s.first || {})[it.step];
  const a = first !== undefined ? first : (s.answers || {})[it.step];
  if (a == null) return "new";
  return a === it.correct ? "got" : "missed";
}
/* This page keeps its own record beside the lecture's, never in place of it (the lecture's first pick
   stays its score): review[step] = {ok, at, days, m}, the last answer given here, when, the days it
   has been right since it was last wrong, and whether it ever went wrong here. rv is the version of
   the lecture's questions the record is about. */
function reviewOf(it) {
  const s = stored(it.id);
  return s.rv && s.rv === it.version && s.review && typeof s.review === "object" ? s.review[it.step] || null : null;
}
const today = () => { const d = new Date(); return d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate(); };
/** Record an answer. "before" is the record as it was before this card was first answered, so changing
    a self-mark replaces that answer instead of counting twice; the record it replaced is returned. */
function record(it, ok, before) {
  try {
    const key = "lecture-" + it.id;
    const s = JSON.parse(localStorage.getItem(key) || "null") || {};
    if (s.rv !== it.version || !s.review || typeof s.review !== "object") { s.review = {}; s.rv = it.version; }
    const prev = before !== undefined ? before : (s.review[it.step] || null);
    const r = prev || {};
    const days = ok ? Array.from(new Set((Array.isArray(r.days) ? r.days : []).concat(today()))).slice(-4) : [];
    s.review[it.step] = { ok: !!ok, at: Date.now(), days: days, m: !!(r.m || !ok) };
    localStorage.setItem(key, JSON.stringify(s));
    return prev;
  } catch (e) { return before === undefined ? null : before; }
}
/* Wrong once, here or in the lecture: it stays in "got wrong" until it has been right on two
   different days since. Right the first time: one right answer is enough. */
function verdict(it) {
  const base = lectureVerdict(it, stored(it.id));
  const r = reviewOf(it);
  if (!r) return base;
  if (!r.ok) return "missed";
  if (base === "missed" || r.m) return (Array.isArray(r.days) ? r.days.length : 0) >= 2 ? "got" : "missed";
  return "got";
}
function pillHtml(it) {
  const v = verdict(it), r = reviewOf(it);
  if (v === "missed" && r && r.ok) return '<span class="pill once">' + esc(S("onceRight")) + '</span>';
  return v === "missed" ? '<span class="pill miss">' + esc(S("pillMissed")) + '</span>'
       : v === "new" ? '<span class="pill new">' + esc(S("pillNew")) + '</span>' : "";
}

function card(it, n) {
  const at = esc(it.href) + '#step-' + it.step;
  const link = '<a href="' + at + '">' + esc(it.lecture) + '</a>';
  const from = '<div class="from">' + link + '<span class="pills">' + pillHtml(it) + '</span>'
    + (it.source ? ' <span class="src">' + esc(it.source) + '</span>' : '') + '</div>';
  const fig = it.visual ? '<p class="fig"><a href="' + at + '" target="_blank" rel="noopener">' + esc(S("seeFigure")) + '</a></p>' : '';
  if (it.kind === "recall" || it.kind === "problem" || it.kind === "calc") {
    return '<div class="q" data-n="' + n + '">' + from
      + '<p class="qt">' + esc(it.q) + '</p>' + fig
      + '<button class="show" type="button">' + esc(S("showAnswer")) + '</button>'
      + '<div class="reveal" hidden><b>' + esc(S("answer")) + '</b> ' + esc(it.answer) + '</div>'
      + '<div class="marks" hidden><button type="button" class="mk got">' + esc(S("knewIt")) + '</button>'
      + '<button type="button" class="mk miss">' + esc(S("didntKnow")) + '</button></div></div>';
  }
  const opts = (it.options || []).map((o, k) =>
    '<li data-k="' + k + '">' + esc(o.text) + '</li>').join("");
  return '<div class="q" data-n="' + n + '">' + from
    + '<p class="qt">' + esc(it.q) + '</p>' + fig
    + (it.prompt ? '<p>' + esc(it.prompt) + '</p>' : "")
    + '<ul class="opts">' + opts + '</ul>'
    + '<div class="reveal" hidden></div></div>';
}

function tally() {
  const here = ITEMS.filter(inRange);
  const missed = here.filter((it) => verdict(it) === "missed").length;
  const fresh = here.filter((it) => verdict(it) === "new").length;
  document.getElementById("lead").textContent =
    S("reviewLead", { n: here.length, missed: missed, fresh: fresh });
}
/* After an answer only the card's label and the counts change: the card stays where it is until
   the list is shown again, so nothing jumps away under the reader. */
function answered(q, it) {
  q.querySelector(".pills").innerHTML = pillHtml(it);
  tally();
}

function paint() {
  const box = document.getElementById("list");
  const shown = ITEMS.map((it, n) => [it, n]).filter(([it]) =>
    inRange(it) && (filter === "all" ? true : verdict(it) === filter));
  tally();
  box.innerHTML = shown.length
    ? shown.map(([it, n]) => card(it, n)).join("")
    : '<div class="none">' + esc(S("nothingHere")) + '</div>';

  box.querySelectorAll(".q").forEach((q) => {
    const it = ITEMS[+q.dataset.n];
    const rev = q.querySelector(".reveal");
    const btn = q.querySelector(".show");
    const marks = q.querySelector(".marks");
    if (btn) btn.onclick = () => { rev.hidden = false; btn.remove(); if (marks) marks.hidden = false; typeset(rev); };
    let before;            /* this card's answers replace each other; the page's earlier ones stay */
    if (marks) marks.querySelectorAll(".mk").forEach((mk) => mk.onclick = () => {
      const ok = mk.classList.contains("got");
      before = record(it, ok, before);
      marks.querySelectorAll(".mk").forEach((x) => x.classList.toggle("on", x === mk));
      answered(q, it);
    });
    let picked = false;    /* the first pick is the one that counts, as in the lecture */
    q.querySelectorAll(".opts li").forEach((li) => li.onclick = () => {
      const k = +li.dataset.k, ok = k === it.correct;
      q.querySelectorAll(".opts li").forEach((x, j) => {
        x.classList.toggle("yes", j === it.correct);
        x.classList.toggle("no", j === k && !ok);
      });
      const why = (it.options[k] || {}).why;
      rev.innerHTML = ok ? "<b>" + esc(S("right")) + "</b> " + esc(it.right || "")
                         : "<b>" + esc(S("notQuite")) + "</b> " + esc(why || it.right || "");
      rev.hidden = false;
      typeset(rev);
      if (!picked) { picked = true; record(it, ok); answered(q, it); }
    });
  });
  typeset(box);
}

function typeset(node) {
  if (!window.renderMathInElement) return;
  try {
    window.renderMathInElement(node, {
      delimiters: [{ left: "$$", right: "$$", display: true }, { left: "$", right: "$", display: false }],
      throwOnError: false,
    });
  } catch (e) {}
}

document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => {
  filter = b.dataset.f;
  document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
  paint();
});
window.addEventListener("pageshow", paint);
paint();
</script>
</body></html>
""")


INDEX_TEMPLATE = themed("""<!DOCTYPE html>
<html lang="fi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<!--__THEME_HEAD__-->
<title data-t="library">Luentokirjasto</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500;600;700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
/*__THEME_CSS__*/
 /* The same look as the app: a bar across the top with the courses as tabs, the chosen course below it,
    its lectures in one card. */
 :root { --sans:"Public Sans", system-ui, "Segoe UI", sans-serif; --serif:"Source Serif 4", Georgia, serif;
         --mono:"JetBrains Mono", ui-monospace, monospace;
         --a-bg:#E9E8E3; --a-card:#FFFFFF; --a-panel:#F3F2EE; --a-ink:#1A1A19; --a-body:#2B2A27; --a-muted:#6B6A65;
         --a-faint:#8A887F; --a-line:#D6D4CE; --a-line-soft:#E6E4DE; --a-line2:#B9B6AE; --a-go:#1F3A93; --a-go-deep:#142661;
         --a-go-soft:#EEF1FA; --a-go-ink:#1F3A93; --a-on-go:#FFFFFF; --a-hover:#F3F2EE; }
 :root[data-theme="dark"] { --a-bg:#151514; --a-card:#1F1F1D; --a-panel:#262624; --a-ink:#ECEBE7; --a-body:#C2C0B9;
         --a-muted:#9A988F; --a-faint:#7E7C75; --a-line:#3A3936; --a-line-soft:#2E2D2A; --a-line2:#55534E; --a-go:#9DB2F0;
         --a-go-deep:#7F95D8; --a-go-soft:#232A40; --a-go-ink:#9DB2F0; --a-on-go:#12172A; --a-hover:#262624; }
 * { box-sizing:border-box; }
 body { margin:0; background:var(--a-bg); color:var(--a-body); font:16px/1.55 var(--sans); -webkit-font-smoothing:antialiased; }
 a { color:inherit; }
 :focus-visible { outline:2px solid var(--a-go); outline-offset:2px; }

 /* ---- the bar: the library's name, a tab per course, search, theme and language ---- */
 .appbar { position:sticky; top:0; z-index:4; background:var(--a-card); border-bottom:1px solid var(--a-line); }
 .appbar .inner { max-width:1536px; margin:0 auto; min-height:60px; padding:0 32px; display:flex; align-items:center; gap:24px; }
 .brand { font:600 22px/1 var(--serif); color:var(--a-ink); white-space:nowrap; flex:none; }
 .shelf { display:flex; align-items:center; gap:4px; flex:1 1 auto; min-width:0; }
 .bk { flex:0 1 auto; min-width:4em; padding:8px 12px; border:0; border-radius:6px; background:none; color:var(--a-muted);
       font:500 15px/1.3 var(--sans); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; cursor:pointer; text-align:left; }
 .bk:hover { background:var(--a-hover); }
 .bk[aria-pressed="true"] { flex-shrink:.2; background:var(--a-go-soft); color:var(--a-go-ink); font-weight:600; }
 /* a tab is the course's code; its name is the tooltip and the heading below */
 .bk-tag, .bk-bar, .bk-code + .bk-name { display:none; }
 .end { display:flex; align-items:center; gap:8px; flex:none; }
 #find { width:240px; height:38px; border:1px solid var(--a-line); border-radius:6px; padding:0 12px; font:inherit; font-size:14px;
         background:var(--a-bg); color:var(--a-ink); }
 #find::placeholder { color:var(--a-muted); }
 #find:focus { outline:none; border-color:var(--a-go); background:var(--a-card); }
 .end .theme, .end .langsel { position:static; width:auto; height:38px; border-radius:6px; border:1px solid var(--a-line);
                              background:var(--a-card); color:var(--a-ink); }
 .end .theme { width:38px; }
 .end .theme:hover, .end .langsel:hover { background:var(--a-hover); }

 /* ---- the page ---- */
 main { max-width:1536px; margin:0 auto; padding:28px 32px 64px; }
 .btn { display:inline-flex; align-items:center; justify-content:center; height:38px; padding:0 16px; border-radius:6px;
        border:1px solid var(--a-line2); background:var(--a-card); color:var(--a-ink); font:500 15px var(--sans);
        text-decoration:none; white-space:nowrap; cursor:pointer; }
 .btn:hover { background:var(--a-hover); }
 .btn.primary { background:var(--a-go); border-color:var(--a-go); color:var(--a-on-go); }
 .btn.primary:hover { background:var(--a-go-deep); }

 /* where you left off */
 .resume { display:flex; align-items:center; gap:20px; text-decoration:none; color:inherit; background:var(--a-card);
           border:1px solid var(--a-line); border-radius:8px; padding:16px 20px; margin:0 0 28px; }
 .resume[hidden] { display:none; }
 .resume .txt { display:grid; gap:2px; min-width:0; flex:1; }
 .resume .lab { font-size:13px; color:var(--a-muted); }
 .resume .rt { font:600 19px/1.3 var(--serif); color:var(--a-ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
 .resume .rs { font-size:14px; color:var(--a-muted); }
 .resume .bar { height:4px; border-radius:2px; background:var(--a-line-soft); overflow:hidden; margin-top:6px; max-width:360px; }
 .resume .bar[hidden] { display:none; }
 .prog i, .resume .bar i { display:block; height:100%; width:0; background:var(--a-go); border-radius:2px; }
 .resume:hover .go { background:var(--a-go-deep); }

 /* the chosen course: its name, then what there is to revise, then its lectures */
 .books .book { display:none; scroll-margin-top:84px; }
 .books .book.open, body.searching .books .book { display:block; margin-bottom:40px; }
 .book header { display:flex; align-items:flex-end; justify-content:space-between; gap:24px; flex-wrap:wrap; margin:0 0 24px; }
 .head { display:flex; flex-direction:column; min-width:0; }
 .book header p { order:1; margin:0; font:600 36px/1.15 var(--serif); color:var(--a-ink); text-wrap:balance; overflow-wrap:break-word; }
 .book .sub { order:2; display:flex; flex-wrap:wrap; gap:0 6px; margin-top:6px; font-size:15px; color:var(--a-muted); }
 .book h2 { margin:0; font:inherit; color:inherit; }
 .book .sub .chapters::before { content:"· "; }
 .book.unnamed .sub { order:1; margin:0; }
 .book.unnamed h2 { font:600 36px/1.15 var(--serif); color:var(--a-ink); }
 .book.unnamed .sub .chapters { display:none; }
 .book.unnamed header p { display:none; }
 .chapters { color:var(--a-muted); }
 .chapters .tally { color:var(--a-go-ink); font-weight:600; }
 .links { display:flex; flex-wrap:wrap; gap:8px; }
 .links:empty { display:none; }
 .links a { display:inline-flex; align-items:center; height:38px; padding:0 16px; border-radius:6px; text-decoration:none;
            font:500 15px var(--sans); color:var(--a-ink); background:var(--a-card); border:1px solid var(--a-line2); white-space:nowrap; }
 .links a:hover { background:var(--a-hover); }

 /* its lectures, in one card: number (a tick once done), title and topics, date, steps, and the two things to do */
 .lectures { background:var(--a-card); border:1px solid var(--a-line); border-radius:8px; overflow:hidden; }
 .tochead { margin:0; padding:16px 20px; font:600 21px/1.3 var(--serif); color:var(--a-ink); border-bottom:1px solid var(--a-line); }
 .book ul { list-style:none; margin:0; padding:0; }
 .book li { display:grid; grid-template-columns:36px minmax(0,1fr); gap:12px; align-items:center; padding:14px 20px;
            border-top:1px solid var(--a-line-soft); }
 .book li:first-child { border-top:0; }
 .book li:hover { background:var(--a-panel); }
 .node { width:26px; height:26px; border-radius:50%; display:grid; place-items:center; font-size:14px; color:var(--a-muted);
         font-variant-numeric:tabular-nums; position:relative; }
 li.done .node { background:var(--a-go); color:transparent; }
 li.done .node::after { content:""; position:absolute; width:9px; height:5px; border-left:2px solid var(--a-on-go);
                        border-bottom:2px solid var(--a-on-go); transform:translateY(-1px) rotate(-45deg); }
 li.going .node { box-shadow:inset 0 0 0 2px var(--a-go); color:var(--a-go); font-weight:600; }
 .ncard { min-width:0; display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:center; gap:0 20px; }
 .ncard > a { min-width:0; display:grid; grid-template-columns:minmax(0,1fr) 110px 100px; align-items:center; gap:0 20px;
              text-decoration:none; color:inherit; }
 .ncard > a:hover .t { color:var(--a-go-ink); }
 .ch { display:none; }
 .body { min-width:0; display:grid; gap:2px; }
 .t { font-size:16px; font-weight:500; line-height:1.4; color:var(--a-ink); overflow-wrap:break-word; }
 .s { font-size:14px; color:var(--a-muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
 .prog { display:block; height:4px; max-width:220px; border-radius:2px; background:var(--a-line-soft); margin-top:6px; overflow:hidden; }
 .prog[hidden] { display:none; }
 .meta { font-size:14px; color:var(--a-muted); white-space:nowrap; font-variant-numeric:tabular-nums; }
 .meta.num { color:var(--a-faint); }
 .sides { display:flex; gap:6px; }
 .side { display:inline-flex; align-items:center; height:32px; padding:0 12px; border-radius:6px; border:1px solid var(--a-line);
         background:var(--a-card); color:var(--a-body); font:500 14px var(--sans); text-decoration:none; white-space:nowrap; cursor:pointer; }
 .side:hover { background:var(--a-hover); color:var(--a-ink); }
 li.done .mark { color:var(--a-go-ink); border-color:transparent; background:none; }
 .none { color:var(--a-muted); font-size:15px; }

 @media (max-width:900px) {
   .appbar .inner { flex-wrap:wrap; gap:8px 16px; padding:10px 16px; }
   .shelf { order:3; flex-basis:100%; overflow-x:auto; scrollbar-width:none; }
   .bk { flex:none; max-width:70vw; }
   .end { margin-left:auto; }
   #find { width:min(200px, 40vw); }
   main { padding:20px 16px 48px; }
   .book header p, .book.unnamed h2 { font-size:28px; }
   .book header { align-items:flex-start; }
 }
 @media (max-width:640px) {
   .book li { padding:12px 14px; gap:10px; grid-template-columns:28px minmax(0,1fr); }
   .ncard { grid-template-columns:minmax(0,1fr); gap:8px; }
   .ncard > a { grid-template-columns:minmax(0,1fr) auto; gap:2px 12px; }
   .meta.num { display:none; }
   .s { white-space:normal; }
 }
</style></head>
<body>
<header class="appbar"><div class="inner">
 <span class="brand" data-t="library">Luentokirjasto</span>
__SHELF__
 <div class="end">
  <input id="find" type="search" placeholder="Hae kursseista ja luennoista…" aria-label="Hae" autocomplete="off"
         data-t-ph="libFind" data-t-aria="search">
  <!--__THEME_BUTTON__-->
 </div>
</div></header>
<main>
 <a class="resume" id="resume" href="#" hidden><span class="txt"><span class="lab"></span><span class="rt"></span><span class="rs"></span>
   <span class="bar" hidden><i></i></span></span><span class="go btn primary"><span class="gt"></span></span></a>
 <div class="books">
__BOOKS__
 </div>
</main>
<script>
/*__THEME_JS__*/
/* Progress lives in each lecture page's own localStorage, and this page sits in the
   same folder, so it can read it back without a server. */
const stored = (id) => {
  try { const s = JSON.parse(localStorage.getItem("lecture-" + id) || "null"); return s && typeof s === "object" ? s : null; }
  catch (e) { return null; }
};
const readDone = (id) => !!(stored(id) || {}).done;
const writeDone = (id, on) => {
  try {
    const k = "lecture-" + id;
    const s = stored(id) || {};
    s.done = on;
    s.doneAt = on ? (s.doneAt || Date.now()) : 0;
    if (!on) {   /* clearing it also puts the walkthrough back to the start, with every answer forgotten */
      s.i = 0;
      ["answers", "first", "recall", "shown", "draft", "retry", "tries", "revealed", "hints", "sol", "can"]
        .forEach((f) => { s[f] = {}; });
      delete s.pos;
    }
    localStorage.setItem(k, JSON.stringify(s));
  } catch (e) {}
};
/** How far into a lecture: the step it was left on, when that was on the version of the page listed here. */
function stepAt(node, s) {
  if (!s || s.done || (node.dataset.v && s.v && s.v !== node.dataset.v)) return 0;
  return Math.max(0, Math.floor(Number(s.i)) || 0);
}

function paint() {
  document.querySelectorAll(".book").forEach((bk) => {
    let done = 0;
    bk.querySelectorAll("li[data-id]").forEach((li) => {
      const s = li.dataset.id ? stored(li.dataset.id) : null;
      const on = !!(s && s.done);
      li.classList.toggle("done", on);
      li.querySelector(".mark").textContent = S(on ? "doneOn" : "done");
      li.querySelector(".mark").title = S(on ? "unmark" : "markDone");
      if (on) done++;
      /* under way: which step, and a bar for how far */
      const at = stepAt(li, s), total = Number(s && s.total) || 0;
      const going = at > 0 && total > 1;
      li.classList.toggle("going", going && !on);
      const prog = li.querySelector(".prog"), num = li.querySelector(".meta.num");
      if (prog) {
        prog.hidden = !going;
        prog.firstChild.style.width = going ? Math.min(100, Math.round(at / (total - 1) * 100)) + "%" : "0";
      }
      if (num) num.textContent = going ? S("stepOf", { i: at + 1, n: total }) : S("steps", { n: num.dataset.n });
    });
    const tally = bk.querySelector(".tally");
    if (tally) tally.textContent = done ? done + "/" : "";
  });
  paintResume();
}

/* One course is open: the one the address names, else the one opened last, else the course of
   what was read last, else the first. */
let resumeBook = null;
function openBook(ids, keep) {
  const books = Array.from(document.querySelectorAll(".books .book"));
  const bk = ids.map((id) => books.find((b) => b.dataset.book === id)).find(Boolean) || books[0];
  if (!bk) return;
  books.forEach((b) => b.classList.toggle("open", b === bk));
  document.querySelectorAll(".bk").forEach((c) => c.setAttribute("aria-pressed", String(c.dataset.book === bk.dataset.book)));
  if (!keep) return;
  try { localStorage.setItem("lb-book", bk.dataset.book); } catch (e) {}
  try { history.replaceState(null, "", "#" + bk.dataset.book); } catch (e) {}
  window.scrollTo(0, 0);
}
const openNow = () => { const b = document.querySelector(".books .book.open"); return b && b.dataset.book; };
document.addEventListener("click", (e) => {
  const tab = e.target.closest(".bk");
  if (!tab) return;
  const q = document.getElementById("find");       /* choosing a course ends a search */
  if (q.value) { q.value = ""; q.dispatchEvent(new Event("input")); }
  openBook([tab.dataset.book], true);
});
window.addEventListener("hashchange", () => openBook([location.hash.slice(1), openNow()], false));

/* "Jatka": the page used last, at the step (or in the text) it was left; a finished lecture
   hands over to the next one of its course that isn't done yet. */
function paintResume() {
  const box = document.getElementById("resume");
  if (!box) return;
  box.hidden = true;
  let last = null;
  document.querySelectorAll("li[data-id], a.exam[data-id]").forEach((node) => {
    const s = node.dataset.id ? stored(node.dataset.id) : null;
    const at = Number(s && s.at) || 0;
    if (at && (!last || at > last.at)) last = { node, s, at };
  });
  if (!last) return;
  let node = last.node, s = last.s, next = false;
  if (s.done) {
    if (node.tagName !== "LI") return;
    const rows = Array.from(node.parentElement.querySelectorAll("li[data-id]"));
    node = rows.slice(rows.indexOf(node) + 1).find((li) => li.dataset.id && !readDone(li.dataset.id));
    if (!node) return;
    s = stored(node.dataset.id) || {};
    next = true;
  }
  const lecture = node.tagName === "LI";
  const link = lecture ? node.querySelector("a") : node;
  const book = node.closest(".book");
  resumeBook = book ? book.dataset.book : null;
  const at = stepAt(node, s), total = Number(s.total) || 0;
  const read = s.mode === "read" && !s.done;
  box.href = link.getAttribute("href") + (read ? "#read" : "");
  box.querySelector(".lab").textContent = S(next ? "upNext" : "resume");
  box.querySelector(".rt").textContent = lecture ? node.querySelector(".t").textContent : link.textContent.replace(/\\s*→\\s*$/, "");
  box.querySelector(".rs").textContent = [
    book ? book.querySelector("h2").textContent : "",
    lecture ? S("chapterN", { n: Number(node.querySelector(".ch").textContent) }) : "",
    read ? S("asText") : at > 0 && total > 1 ? S("stepOf", { i: at + 1, n: total }) : S("notStarted"),
  ].filter(Boolean).join(" · ");
  const bar = box.querySelector(".bar");
  bar.hidden = read || !(at > 0 && total > 1);
  bar.firstChild.style.width = bar.hidden ? "0" : Math.min(100, Math.round(at / (total - 1) * 100)) + "%";
  box.querySelector(".gt").textContent = S(at > 0 || read ? "goOn" : "start");
  box.hidden = false;
}

document.addEventListener("click", (e) => {
  const btn = e.target.closest(".mark");
  if (!btn) return;
  const li = btn.closest("li[data-id]");
  if (!li || !li.dataset.id) return;
  const on = readDone(li.dataset.id);
  if (on && !window.confirm(S("unmarkConfirm"))) return;     /* un-ticking forgets the lecture's answers */
  writeDone(li.dataset.id, !on);
  paint();
});
/* coming back from a lecture should show it ticked straight away */
window.addEventListener("pageshow", paint);
paint();
openBook([location.hash.slice(1), (() => { try { return localStorage.getItem("lb-book"); } catch (e) { return null; } })(),
          resumeBook], false);

const find = document.getElementById("find");
find.addEventListener("input", () => {
  const q = find.value.trim().toLowerCase();
  document.body.classList.toggle("searching", !!q);      /* a search lists its finds from every course */
  document.querySelectorAll(".book").forEach((bk) => {
    const hitBook = !q || bk.dataset.find.includes(q);
    let shown = 0;
    bk.querySelectorAll("li").forEach((li) => {
      const hit = hitBook || li.dataset.find.includes(q);
      li.style.display = hit ? "" : "none";
      shown += hit ? 1 : 0;
    });
    bk.style.display = shown || (hitBook && q) ? "" : "none";
  });
});
</script>
</body></html>
""")


GLOSSARY_TEMPLATE = themed("""<!DOCTYPE html>
<html lang="fi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<!--__THEME_HEAD__-->
<title data-t="glossTitle" data-course="__COURSE__">__COURSE__ · käsitteet</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500;600;700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">
<style>
/*__THEME_CSS__*/
 :root { --sans:"Public Sans", system-ui, "Segoe UI", sans-serif; --serif:"Source Serif 4", Georgia, serif; --mono:'JetBrains Mono', monospace; }
 * { box-sizing:border-box; }
 html { scroll-padding-top:20px; }
 body { margin:0; background:var(--bg); color:var(--ink); font-family:var(--serif); -webkit-font-smoothing:antialiased; }
 h1, h2, .lab, .dep, .lec, #find, .count, .back { font-family:var(--sans); }
 .wrap { max-width:760px; margin:0 auto; padding:34px 22px 90px; }
 .back { display:inline-block; margin-bottom:18px; font-size:14px; font-weight:700; color:var(--soft); text-decoration:none; }
 .back:hover { color:var(--ink); }
 h1 { font-size:clamp(28px,5vw,38px); font-weight:800; letter-spacing:-0.03em; margin:0 0 4px; overflow-wrap:break-word; }
 .name { font-size:18px; color:var(--soft); margin:0 0 4px; overflow-wrap:break-word; }
 .lead { font-size:15px; color:var(--faint); margin:0 0 22px; font-family:var(--sans); }
 #find { width:100%; border:1px solid var(--line); border-radius:13px; padding:13px 16px; font-size:16px;
         background:var(--card); color:var(--ink); }
 #find::placeholder { color:var(--faint); }
 #find:focus { outline:none; border-color:var(--faint); }
 .count { font-size:13px; font-weight:700; color:var(--faint); margin:10px 2px 18px; min-height:1em; }
 .c { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:18px 20px; margin-bottom:14px;
      overflow-wrap:break-word; transition:border-color .3s ease, box-shadow .3s ease; }
 .c:target, .c.hit { border-color:var(--blue); box-shadow:0 0 0 3px color-mix(in srgb, var(--blue) 25%, transparent); }
 .c h2 { font-size:19px; font-weight:800; letter-spacing:-0.01em; margin:0 0 6px; }
 .what { font-size:16.5px; line-height:1.55; color:var(--soft); margin:0 0 10px; }
 .tex { font-family:var(--mono); font-size:14px; color:var(--ink); background:var(--hover); border:1px solid var(--line);
        border-radius:10px; padding:10px 12px; margin:0 0 10px; overflow-x:auto; overflow-y:hidden; }
 .tex.ok { font-family:inherit; font-size:inherit; background:none; border-color:transparent; padding:2px 0; }
 .tex .katex-display { margin:0; }
 .row { display:flex; flex-wrap:wrap; align-items:center; gap:6px 8px; margin-top:8px; }
 .lab { font-size:11.5px; font-weight:800; letter-spacing:.05em; text-transform:uppercase; color:var(--faint); margin-right:2px; }
 .lec { font-size:14px; font-weight:700; color:var(--blue); text-decoration:none; }
 .lec:hover { text-decoration:underline; }
 .lec + .lec::before { content:"·"; color:var(--faint); margin-right:8px; }
 .dep { font-size:13px; font-weight:700; border-radius:99px; padding:4px 10px; text-decoration:none;
        color:var(--chip-ink); background:var(--chip-bg); border:1px solid transparent; }
 a.dep:hover { border-color:var(--chip-ink); }
 .dep.off { color:var(--soft); background:var(--muted); }
 .none { color:var(--faint); font-size:16px; background:var(--card); border:1px dashed var(--line);
         border-radius:16px; padding:28px 22px; text-align:center; }
 @media (max-width:620px) { .wrap { padding-top:62px; } }
</style></head>
<body><!--__THEME_BUTTON__--><div class="wrap">
 <a class="back" href="index.html" data-t="back">&lsaquo; Luentokirjasto</a>
 <h1 data-t="glossTitle" data-course="__COURSE__">__COURSE__ · käsitteet</h1>
 <p class="name">__NAME__</p>
 <p class="lead"__LEADATTR__>__LEAD__</p>
 <input id="find" type="search" placeholder="Hae käsitettä, kaavaa tai luentoa…" aria-label="Hae käsitteistä" autocomplete="off"
        data-t-ph="glossFind" data-t-aria="glossSearch">
 <div class="count" id="count" aria-live="polite"></div>
 <div id="list">
__CARDS__
 </div>
 <p class="none" id="none" hidden data-t="noHits">Ei osumia.</p>
</div>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js"></script>
<script>
/*__THEME_JS__*/
const cards = [...document.querySelectorAll(".c")];
const find = document.getElementById("find"), count = document.getElementById("count");

/* formulas: KaTeX when it loaded, the source text otherwise */
if (window.katex) document.querySelectorAll(".tex").forEach((el) => {
  try { katex.render(el.dataset.tex, el, { displayMode: true, throwOnError: false }); el.classList.add("ok"); } catch (e) {}
});
if (window.renderMathInElement) try {
  renderMathInElement(document.getElementById("list"), {
    delimiters: [{ left: "$$", right: "$$", display: true }, { left: "$", right: "$", display: false }],
    ignoredClasses: ["tex"], throwOnError: false });
} catch (e) {}

function filter() {
  const words = find.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);
  let shown = 0;
  cards.forEach((c) => {
    const hit = words.every((w) => c.dataset.find.includes(w));
    c.hidden = !hit;
    shown += hit ? 1 : 0;
  });
  count.textContent = words.length ? shown + " / " + cards.length : "";
  document.getElementById("none").hidden = shown > 0;
}
find.addEventListener("input", filter);

/* a dependency chip jumps to that concept, even when the search has hidden it */
document.addEventListener("click", (e) => {
  const a = e.target.closest("a.dep");
  if (!a) return;
  const target = document.getElementById(decodeURIComponent(a.getAttribute("href").slice(1)));
  if (!target) return;
  e.preventDefault();
  if (target.hidden) { find.value = ""; filter(); }
  history.pushState(null, "", "#" + target.id);
  target.scrollIntoView({ block: "start", behavior: "smooth" });
  cards.forEach((c) => c.classList.toggle("hit", c === target));
  setTimeout(() => target.classList.remove("hit"), 1600);
});
filter();
</script>
</body></html>
""")


def transcript_lines(segments):
    out = []
    for s in segments:
        t = int(s["start"])
        out.append(f"[{t // 60:02}:{t % 60:02}] {s['text']}")
    return "\n".join(out)


def course_file(out, key):
    # The key comes from URLs and model output, so it may only ever name a file, never a path.
    safe = re.sub(r"[^\w.\-]", "_", str(key or "")).lstrip(".") or "muut"
    return Path(out) / "courses" / f"{safe}.json"


def load_course(out, key):
    """The course's knowledge base, or {} if there is none or it can't be read."""
    f = course_file(out, key)
    if not f.exists():
        return {}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        print(f"  could not read {f.name} ({e}) — treating the course as empty")
        return {}
    return d if isinstance(d, dict) else {}


def write_atomic(path, text):
    """Write to a temp file beside the target, then swap it in, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


@contextlib.contextmanager
def course_lock(out, key, wait=300):
    """A lock file next to the course's knowledge base, shared by every notes.py process."""
    lock = course_file(out, key).with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    end, fd = time.time() + wait, None
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:   # a writer that crashed leaves its lock behind; ten minutes is far longer than any merge takes
                if time.time() - lock.stat().st_mtime > 600:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.time() > end:
                break                    # an unlocked merge is better than none, and the merge still protects existing concepts
            time.sleep(0.5)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                lock.unlink()
            except OSError:
                pass


def save_course(out, key, data):
    f = course_file(out, key)
    data["course"] = key
    data["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return write_atomic(f, json.dumps(data, ensure_ascii=False, indent=1))


def _text(v):
    """A model-written field as a string, whatever type it arrived as."""
    if v is None:
        return ""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)


def _correct_option(st):
    """The right option of a check as a dict, or None if the step doesn't say which."""
    options, c = st.get("options"), st.get("correct")
    if not isinstance(options, list) or isinstance(c, bool) or not isinstance(c, int) or not 0 <= c < len(options):
        return None
    o = options[c]
    return o if isinstance(o, dict) else {"text": _text(o)}


def blocks_text(blocks):
    """Blocks as one line of text: prose as it is, formulas as $$…$$ (the review page typesets them)."""
    out = []
    for b in blocks if isinstance(blocks, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "math" and b.get("tex"):
            out.append(f"$${_text(b['tex'])}$$")
        elif b.get("type") in ("p", "note") and b.get("text"):
            out.append(_text(b["text"]))
        elif b.get("type") == "steps":
            out.extend(f"{_text(it.get('name'))}: {_text(it.get('what'))}" for it in b.get("items") or []
                       if isinstance(it, dict))
        elif b.get("type") == "code" and b.get("code"):
            out.append(_text(b["code"]))
    return " ".join(x for x in out if x.strip())


def lecture_summary(page):
    """The teaching content of a page, without the interface scaffolding."""
    out = {"title": page.get("title"), "course": page.get("course"), "date": page.get("date"), "steps": []}
    for st in page.get("steps") or []:
        if not isinstance(st, dict) or st.get("kind") not in ("lesson", "check", "problem"):
            continue
        item = {"title": st.get("title"), "section": st.get("section")}
        if st.get("kind") == "problem":
            item["problem"] = blocks_text(st.get("statement"))
            item["source"] = st.get("source")
        elif st.get("kind") == "check":
            item["question"] = st.get("title")
            item["answer"] = (_correct_option(st) or {}).get("text")
            item["why"] = st.get("right")
        else:
            blocks = [b for b in (st.get("blocks") or []) if isinstance(b, dict)]
            item["text"] = " ".join(_text(b.get("text")) for b in blocks if b.get("type") in ("p", "note"))
            item["formulas"] = [b.get("tex") for b in blocks if b.get("type") == "math" and b.get("tex")]
        out["steps"].append({k: v for k, v in item.items() if v})
    return out


# Course codes: DSC.ML.100, CSE.PRG.100, PHYS.103 (dotted) and MATH-01100, SIG-11007 (plain).
# Lecture capture names recordings after the hall they were filmed in ("Lecture Thu 3.9.2026 LS104"),
# and many courses share a hall. Two letters and three or four digits with no hyphen is a room
# (LS104, PK202, SA032), never a course, unless someone chose it by hand.
_ROOM = re.compile(r"[A-ZÅÄÖ]{1,2}\d{3,4}[A-Z]?")
_DOTTED_HEAD = r"[A-ZÅÄÖ]{2,}[^\W_]*\.[^\W_.]*(?:\.[^\W_]+)*"
_PLAIN_HEAD = r"[A-ZÅÄÖ]{2,}-?\d{2,}[^\W_]*"
# Anywhere in the string and in any case, a code has to look like a code: letters, then a 2-5 digit
# number. A run of 6-8 digits is a date like 2782026, not a course number.
_DOTTED_ANY = r"(?<![0-9a-zåäöA-ZÅÄÖ.])[a-zåäö]{2,8}(?:\.[a-zåäö]{1,8})*\.\d{2,5}[a-z]?(?![0-9a-zåäöA-ZÅÄÖ]|\.\w)"
_PLAIN_ANY = r"(?<![0-9a-zåäöA-ZÅÄÖ.])[a-zåäö]{2,5}-?\d{2,5}[a-z]?(?![0-9a-zåäöA-ZÅÄÖ]|\.\w)"
_NOT_CODES = {"mon", "tue", "wed", "thu", "fri", "sat", "sun", "ma", "ti", "ke", "to", "pe", "la", "su",
              "week", "vk", "osa", "part", "luento", "lec", "ex", "ht", "demo", "mp", "no", "nro", "id"}


def is_room(code):
    """LS104, PK202, B1702: a lecture hall, not a course."""
    return bool(_ROOM.fullmatch(str(code or "").strip().upper()))


def course_title(full, key):
    """A course's name as its book's title: "CSE SIG 100 Signaalinkäsittelyn perusteet" and
    "LS103 – Teknologiajohtamisen perusteet" lose the course's code, however it is spelled, and the
    lecture hall a recording was named after. Nothing left means the course has no name of its own."""
    text, words = _text(full).strip(), re.findall(r"[^\W_]+", _text(key))
    code = r"[\s._-]*".join(map(re.escape, words)) if words else None
    sep = r"[\s·|:—–-]*"
    room = r"[A-ZÅÄÖ]{1,2}\d{3,4}[A-Z]?(?![^\W_])"
    for _ in range(3):                  # "TBM.010 LS103 - ...": the code, then the hall
        before = text
        if code:
            text = re.sub(rf"^{sep}{code}(?![^\W_]){sep}", "", text, flags=re.I)
        text = re.sub(rf"^{sep}{room}{sep}", "", text)
        text = re.sub(rf"{sep}\(?{room}\)?{sep}$", "", text)
        if text == before:
            break
    return text.strip(" ·|:—–-")


def course_key(course, rooms=False):
    """DSC.ML.100 · Lecture 1 -> DSC.ML.100, and Signal Processing math-01100 -> MATH-01100.

    A room code (LS104) is skipped unless rooms=True, which is for codes a person typed."""
    text = course if isinstance(course, str) else ""
    ok = lambda code: rooms or not is_room(code)
    # A hyphen only separates two codes when it has spaces around it; MATH-01100 is one code.
    head = re.split(r"[·|:—]|\s-\s|\s–\s", text, 1)[0].strip()
    for pattern in (_DOTTED_HEAD, _PLAIN_HEAD):
        if (m := re.match(pattern, head)) and ok(m[0]):
            return m[0].upper()
    for pattern in (_DOTTED_ANY, _PLAIN_ANY):
        for m in re.finditer(pattern, text, re.I):
            letters = re.match(r"[^\W\d_]+", m[0])[0].lower()
            if letters not in _NOT_CODES and ok(m[0]):
                return m[0].upper()
    return ""


def resolve_course(*candidates, rooms=False):
    """The first course code found in any of the candidates, in the order given."""
    for c in candidates:
        if key := course_key(c, rooms=rooms):
            return key
    return ""


# Which course a Panopto folder holds, confirmed once in the app (or read from the folder's name), so
# every later recording from that folder is filed without guessing. It's kept next to the knowledge
# bases so that notes.py run by hand files lectures the same way the app does.
def folders_file(out):
    return Path(out) / "courses" / "_meta" / "folders.json"


def _folder_norm(name):
    return re.sub(r"\s+", " ", _text(name)).strip().casefold()


def load_folder_map(out):
    """{normalised folder name: {"course": code or "", "name": folder name, "auto": bool}}"""
    try:
        d = json.loads(folders_file(out).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    folders = d.get("folders") if isinstance(d, dict) else None
    return {k: v for k, v in folders.items() if isinstance(v, dict)} if isinstance(folders, dict) else {}


FOLDER_PREFIX = re.compile(r"^\S+?-\d{4}-\d{4}(?:-\d+)?\s+")                 # CSE.EMB.110-2026-2027-1
FOLDER_TAIL = re.compile(r"\s*\((?:[^()]|\([^()]*\))*\)\s*$")               # (Luento-opetus (suomi))
FOLDER_LANG = re.compile(r",\s*(?:FIN|ENG|SWE|EN|FI|SV)\s*$", re.I)          # , FIN


def folder_course_names(out):
    """{course code: its name} from the Panopto folders mapped to courses: "CSE.EMB.110-2026-2027-1 Johdatus
    sulautettuihin järjestelmiin, FIN (Luento-opetus)" → "Johdatus sulautettuihin järjestelmiin". The
    university's own name, so it wins over the one the writing model guessed from the first lecture."""
    names = {}
    for _, v in sorted(load_folder_map(out).items()):
        code, name = _text(v.get("course")).strip().upper(), _text(v.get("name")).strip()
        if not code or not name:
            continue
        name = FOLDER_LANG.sub("", FOLDER_TAIL.sub("", FOLDER_PREFIX.sub("", name))).strip(" ,–-")
        if name:
            names.setdefault(code, name)
    return names


def folder_course(out, folder, fmap=None):
    """The course a folder is mapped to: a code, "" for "no course", or None when it is not mapped."""
    k = _folder_norm(folder)
    if not k:
        return None
    entry = (load_folder_map(out) if fmap is None else fmap).get(k)
    return _text(entry.get("course")).strip() if entry else None


def map_folder(out, folder, course, auto=False):
    """Remember which course a folder holds. A mapping someone confirmed is never replaced by a guess."""
    k = _folder_norm(folder)
    if not k:
        return False
    f = folders_file(out)
    with course_lock(out, "_folders"):
        fmap = load_folder_map(out)
        if auto and k in fmap and not fmap[k].get("auto"):
            return False
        fmap[k] = {"course": _text(course).strip(), "name": _text(folder).strip(), "auto": bool(auto),
                   "at": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
        write_atomic(f, json.dumps({"version": 1, "folders": fmap}, ensure_ascii=False, indent=1))
    return True


def unmap_folder(out, folder):
    """Forget which course a folder holds; its recordings are placed by their names again."""
    k = _folder_norm(folder)
    with course_lock(out, "_folders"):
        fmap = load_folder_map(out)
        if fmap.pop(k, None) is None:
            return False
        write_atomic(folders_file(out), json.dumps({"version": 1, "folders": fmap}, ensure_ascii=False, indent=1))
    return True


def lecture_course_key(args, info, out=None, page=None):
    """The course a lecture belongs to — the SAME answer before the build (to look up what
    the course already knows) and after it (to fold the new lecture in).

    In order: a course chosen by hand (--course-key); the course its Panopto folder is mapped
    to; a code in --course / --group; a code in the folder's name or the recording title (never
    a room code: those name the hall); pages already written from the same folder (a folder like
    "Signaalinkäsittely syksy" has no code, but the lecture filed from it last week knew its
    course); then this page's own group and course line.
    """
    info = info or {}
    chosen = getattr(args, "course_key", None)
    if chosen is not None:
        return _text(chosen).strip()
    group = getattr(args, "group", None) or info.get("channel")
    if out is not None:
        fmap = load_folder_map(out)
        for folder in (info.get("channel"), getattr(args, "group", None)):
            if (mapped := folder_course(out, folder, fmap)) is not None:
                return mapped
    if key := resolve_course(getattr(args, "course", None), getattr(args, "group", None), rooms=True):
        return key
    if key := resolve_course(info.get("channel"), info.get("title")):
        return key
    if out is not None and group:
        for f in sorted(Path(out).glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if isinstance(d, dict) and not d.get("exam") and str(d.get("group") or "").strip().lower() == str(group).strip().lower():
                if key := (_text(d.get("courseKey")).strip() if d.get("courseKeySet") else
                           resolve_course(d.get("courseKey"), d.get("course"))):
                    return key
    if page:
        return resolve_course(page.get("group"), page.get("course"))
    return ""


def page_course(out, d, fmap=None, info=None):
    """The course a written page is filed under, by today's rules: a course chosen by hand wins,
    then the course its folder is mapped to, then a (non-room) code on the page or its recording.
    Cheap enough to run for every page: no model call and no scan of the other pages."""
    if not isinstance(d, dict):
        return ""
    if d.get("courseKeySet"):
        return _text(d.get("courseKey")).strip()
    info = recording_info(d.get("id")) if info is None else info
    fmap = load_folder_map(out) if fmap is None else fmap
    for folder in (info.get("channel"), d.get("group")):
        if (mapped := folder_course(out, folder, fmap)) is not None:
            return mapped
    return resolve_course(d.get("courseKey"), d.get("group"), info.get("channel"), info.get("title"), d.get("course"))


def slug(text):
    s = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
    return re.sub(r"[\s_]+", "-", s).strip("-")[:60] or "lecture"


def page_stem(out, info, run):
    """The file name (without extension) for a recording's page.

    The page this recording already has keeps its name, so links and saved progress survive a
    rewrite even when Panopto renames the session. Otherwise the title's slug, unless another
    recording already owns that name ("Luento 7" of two courses, or two long titles that share
    their first 60 characters): then the recording id is added, and nothing is overwritten."""
    rid = str(info.get("id") or Path(run).parent.name).strip().lower()
    base = slug(info.get("title") or Path(run).parent.name)
    owner = {}
    for f in sorted(Path(out).glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(d, dict) and isinstance(d.get("steps"), list):
            pid = _text(d.get("id")).strip().lower()
            if pid == rid and not d.get("exam"):
                return f.stem
            owner[f.stem] = pid or f"?{f.stem}"          # a page without an id still owns its name
    # The library's own pages: a recording called "Index" must not replace the library.
    reserved = base in ("index", "library") or base.startswith(("review-", "glossary-", "exam-"))
    if base not in owner and not reserved:
        return base
    stem = f"{base}-{re.sub(r'[^0-9a-z]', '', rid)[:8] or 'x'}"
    n = 2
    while stem in owner:
        stem, n = f"{base}-{re.sub(r'[^0-9a-z]', '', rid)[:8]}-{n}", n + 1
    return stem


MAX_OUT = 384000  # DeepSeek's maximum for a single reply


def schema_text(schema, min_len=800):
    """The schema as the prompts show it. A part that repeats (the block of a lesson, of a section figure,
    of a problem's statement and solution) is written out once under "$defs" and referred to after that:
    the same schema in about a third of the text, some 8,000 tokens less for every page."""
    import collections

    counts = collections.Counter()

    def walk(x):
        if isinstance(x, dict):
            counts[json.dumps(x, sort_keys=True, ensure_ascii=False)] += 1
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(schema)
    repeated = {k for k, n in counts.items() if n > 1 and len(k) >= min_len}
    defs, names = {}, {}
    # A repeated part is named after the field it describes ("blocks", "parts"), not "items".
    inner = lambda key, kk: key if kk in ("items", "properties") else kk

    def sub(x, key):
        if isinstance(x, dict):
            k = json.dumps(x, sort_keys=True, ensure_ascii=False)
            # Only a whole schema can be referred to, not a map of fields (which might have a field called "type").
            if k in repeated and isinstance(x.get("type"), (str, list)):
                if k not in names:
                    base = re.sub(r"\W", "", str(key or "part")) or "part"
                    name, n = base, 2
                    while name in defs:
                        name, n = f"{base}{n}", n + 1
                    names[k], defs[name] = name, None
                    defs[name] = {kk: sub(vv, inner(key, kk)) for kk, vv in x.items()}
                return {"$ref": f"#/$defs/{names[k]}"}
            return {kk: sub(vv, inner(key, kk)) for kk, vv in x.items()}
        if isinstance(x, list):
            return [sub(v, key) for v in x]
        return x
    body = sub(schema, None)
    if defs:
        body = {**body, "$defs": defs}
    return json.dumps(body, ensure_ascii=False)


# Where each reply's text is kept exactly as it came, before anything reads it. A reply has been paid
# for, and a bug in reading it must never lose it. main() points this at lectures/raw/<page>.<label>.txt.
REPLY = {"dir": None, "name": None}


def keep_reply(text, label=None):
    try:
        if REPLY["dir"] and REPLY["name"]:
            f = Path(REPLY["dir"]) / f"{REPLY['name']}.{label or 'reply'}.txt"
            f.parent.mkdir(parents=True, exist_ok=True)
        else:
            f = Path("last_reply.txt")
        f.write_text(text or "", encoding="utf-8")
        return f
    except OSError:
        return None


def repair_json(text):
    r"""The ways a long reply written as plain text (no JSON mode) breaks JSON, put right: a LaTeX
    backslash that is not a JSON escape (\alpha, \sum, \underline), a raw newline or tab inside a
    string, and a quote inside a string that does not end it. Escapes that are valid JSON are left alone."""
    out, in_str, i, n = [], False, 0, len(text)
    while i < n:
        ch = text[i]
        if not in_str:
            in_str = ch == '"'
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt in '"\\/bfnrt' and nxt:
                out.append(ch + nxt)
                i += 2
            elif nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2:i + 6]):
                out.append(text[i:i + 6])
                i += 6
            else:                                   # \alpha, \sum, \underline: LaTeX, so a literal backslash
                out.append("\\\\")
                i += 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] not in ",:}]":      # a quote inside the text, like he said "hi" there
                out.append('\\"')
                i += 1
                continue
            in_str = False
        out.append({"\n": "\\n", "\t": "\\t", "\r": "\\r"}.get(ch, ch))
        i += 1
    return "".join(out)


def close_cut(text):
    """A reply cut off part way: keep everything up to the last complete element of a list and close
    what is still open, so the complete steps before the cut survive. None if nothing can be kept."""
    stack, in_str, esc, keep = [], False, False, None
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack:
                return None
            stack.pop()
            if not stack:
                return None                       # it did close after all, so it wasn't cut off
            if stack[-1] == "[":
                keep = (i + 1, list(stack))       # a whole element of a list ends here
    if keep is None:
        return None
    at, open_ = keep
    return text[:at] + "".join("]" if c == "[" else "}" for c in reversed(open_))


_TEX_CTRL = {"\x0c": "\\f", "\x08": "\\b"}


def fix_tex_escapes(v, key=None):
    r"""LaTeX that JSON read as control characters: "\frac" arrives as a form feed and "rac", "\beta"
    as a backspace. Put the backslash back; in a formula also before "\nabla", "\theta", "\right"."""
    if isinstance(v, dict):
        return {k: fix_tex_escapes(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [fix_tex_escapes(x, key) for x in v]
    if not isinstance(v, str):
        return v
    v = "".join(_TEX_CTRL.get(c, c) for c in v)
    if key == "code":                                # a program may be indented with real tabs
        return v
    v = re.sub(r"\t(?=[a-zA-Z])", r"\\t", v)
    v = re.sub(r"\r(?=[a-zA-Z])", r"\\r", v)
    if key in ("tex", "formula", "fx"):              # a formula has no line breaks of its own: \nabla, \nu
        v = re.sub(r"\n(?=[a-z])", r"\\n", v)
    elif "$" in v:                                   # and neither does math in the text: $\nabla f$
        v = re.sub(r"\$\$[^$]*\$\$|\$[^$]*\$", lambda m: re.sub(r"\n(?=[a-z])", r"\\n", m[0]), v)
    return v


def top_level_braces(text):
    """Where an object can start that is not inside another one: the first "{", and every "{" outside
    all brackets and strings. An object inside a broken or cut-off reply (one step of a page) never is."""
    starts, depth, in_str, esc = [], 0, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            if ch == "{" and (depth == 0 or not starts):
                starts.append(i)
            depth += 1
        elif ch in "}]":
            depth = max(depth - 1, 0)
    return starts


def extract_json(text, expect=None, salvage=True):
    """The JSON object in a reply. Without a JSON mode the reply may carry a sentence or a code fence
    around it, a LaTeX backslash JSON does not allow, or be cut off.

    expect: keys the answer must have at its top level (a page has "steps"). An object without them is
    never taken for the answer: an inner object of a broken reply (its "ui" strings, one step) once
    was, and a whole paid-for page was thrown away as "the page has no steps".

    salvage: a cut-off reply may be closed after its last complete element. What comes back that way
    carries "_cut": True, so the caller can tell half a lecture from a whole one."""
    text = re.sub(r"^```(?:json)?|```$", "", text or "", flags=re.M).strip()
    want = [k for k in (expect or []) if k]

    need = 2 if len(want) >= 3 else 1             # a lesson step has a "title" too, but a page has much more

    def fits(obj):
        return isinstance(obj, dict) and (not want or sum(k in obj for k in want) >= need)

    def unwrap(obj):
        if fits(obj):
            return obj
        if isinstance(obj, dict) and want:        # {"page": {...}}: the answer is one level down
            inner = [v for v in obj.values() if fits(v)]
            if len(inner) == 1:
                return inner[0]
        return None

    decoder = json.JSONDecoder()
    tries = [text]
    fixed = repair_json(text)
    if fixed != text:
        tries.append(fixed)
    for t in tries:
        try:
            if (got := unwrap(json.loads(t))) is not None:
                return fix_tex_escapes(got)
        except ValueError:
            pass
    for t in tries:                                # the object with text around it (a sentence, a code fence)
        for n, start in enumerate(top_level_braces(t)):
            try:
                obj, end = decoder.raw_decode(t, start)
                # After the first one, an object followed by closing brackets may be sitting inside another object.
                if (n == 0 or not re.search(r"[}\]]", t[end:])) and (got := unwrap(obj)) is not None:
                    return fix_tex_escapes(got)
            except ValueError:
                pass
    first = fixed.find("{")                        # cut off: keep what is complete
    if salvage and first >= 0 and (closed := close_cut(fixed[first:])):
        try:
            if (got := unwrap(json.loads(closed))) is not None:
                print("  the reply was cut off: kept everything complete before the cut")
                return {**fix_tex_escapes(got), "_cut": True}
        except ValueError:
            pass
    if want:
        raise RuntimeError(f"the reply is not the json object asked for (no {' / '.join(want[:3])})")
    raise RuntimeError("the reply holds no complete json object (cut off?)")


def gather_stream(chunks, prompt=""):
    """A streamed chat completion put back together in the shape of an unstreamed one, printing
    "progress: N characters" every 15 seconds on the way (reasoning counts: it's what the model is
    doing while the text hasn't started). A provider that sends no usage gets an estimate from the
    lengths, never zero, so the ledger doesn't record a long reply as free."""
    from types import SimpleNamespace

    text, why, usage, thought = [], None, None, 0
    shown = time.time()
    for chunk in chunks:
        if getattr(chunk, "usage", None):
            usage = chunk.usage
        for ch in getattr(chunk, "choices", None) or []:
            delta = getattr(ch, "delta", None)
            if delta is not None:
                if getattr(delta, "content", None):
                    text.append(delta.content)
                thought += len(getattr(delta, "reasoning_content", None) or "")
            if getattr(ch, "finish_reason", None):
                why = ch.finish_reason
        if time.time() - shown > 15:
            shown = time.time()
            print(f"progress: {sum(map(len, text)) + thought} characters", flush=True)
    body = "".join(text)
    if usage is None:
        usage = SimpleNamespace(prompt_tokens=len(prompt) // 4, completion_tokens=(len(body) + thought) // 4,
                                total_tokens=0)
    message = SimpleNamespace(content=body)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=why or "stop")], usage=usage)


def call(client, model, prompt, max_tokens=64000, tries=2, json_mode=True, cap=None, sampling=True, label=None,
         expect=None):
    max_tokens = min(max_tokens, cap or MAX_OUT)
    for attempt in range(tries):
        extra = {"response_format": {"type": "json_object"}} if json_mode else {}
        if sampling:
            extra["temperature"] = 0.2
        # Streamed, so the app can show "N characters written" while a long reply comes in instead of
        # a line that doesn't move for minutes; the usage arrives in the last chunk.
        r = client.chat.completions.create(
            model=model, max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
            stream=True, stream_options={"include_usage": True}, **extra,
        )
        if not hasattr(r, "choices"):
            r = gather_stream(r, prompt)
        u, choice = r.usage, r.choices[0]
        why = getattr(choice, "finish_reason", "?")
        text = (choice.message.content or "").strip()
        # Thinking is paid for as output. A provider that leaves it out of completion_tokens still counts it
        # in the total, so the output is whichever of the two is larger.
        out = max(u.completion_tokens or 0, (getattr(u, "total_tokens", 0) or 0) - (u.prompt_tokens or 0))
        # "[label]" names what the call was for (page, verify, digest...), so the app can show what each step cost.
        print(f"  {u.prompt_tokens} in / {out} out ({why})" + (f" [{label}]" if label else ""))

        problem = None
        if not text:
            problem = "the model replied with nothing"
            if why == "length":
                problem += f" — it ran out of room at max_tokens={max_tokens}, raise --max-tokens"
        else:
            kept = keep_reply(text, label)
            # Cut off with room left to grow: ask again with more room instead of keeping half a page.
            grow = why == "length" and attempt < tries - 1 and max_tokens < (cap or MAX_OUT)
            try:
                got = extract_json(text, expect=expect, salvage=not grow)
                if got.get("_cut"):
                    got["_cut"] = f"cut off at max_tokens={max_tokens}" if why == "length" else "the reply was cut off"
                return got
            except (ValueError, RuntimeError) as e:
                problem = f"the reply was not valid json ({e}); it is kept in {kept}"
                if why == "length":
                    problem += f" — cut off at max_tokens={max_tokens}"
        if attempt == tries - 1:
            raise RuntimeError(problem)
        if why == "length" and max_tokens < (cap or MAX_OUT):
            # The same limit again would be cut off at the same place.
            max_tokens = min(max_tokens * 2, cap or MAX_OUT)
            problem += f"; trying again with max_tokens={max_tokens}"
        print("  " + problem + ", retrying")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", nargs="?", help=r"the folder holding the transcripts, e.g. runs\<id>\full")
    p.add_argument("--config", default="batched", help="which transcript to use")
    p.add_argument("--out", default="lectures")
    p.add_argument("--model", default="deepseek-v4-pro", help="deepseek-flash is ~5x cheaper; claude-* switches provider")
    p.add_argument("--provider", default="auto", choices=["auto", "deepseek", "anthropic", "claude-code"])
    p.add_argument("--base-url", help="override the provider's endpoint")
    p.add_argument("--key-env", help="override which environment variable holds the key")
    p.add_argument("--rerender", action="store_true", help="rebuild the HTML from the saved JSON")
    p.add_argument("--respread", action="store_true",
                   help="reshuffle where the right answers sit, from the saved JSON (implies --rerender)")
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--no-course", action="store_true", help="skip updating the course knowledge base")
    p.add_argument("--no-paper", action="store_true", help="skip writing the condensed reading text (Teksti)")
    p.add_argument("--paper", action="store_true",
                   help="write the reading text for every page in --out that has none (one model call each)")
    p.add_argument("--redo-paper", action="store_true", help="with --paper: rewrite it even where one exists")
    p.add_argument("--no-translate", action="store_true", help=argparse.SUPPRESS)   # the default now
    p.add_argument("--translate", action="store_true",
                   help="also add a Finnish translation of a page written in another language (off by default: "
                        "pages stay in the lecture's own language)")
    p.add_argument("--translate-all", action="store_true",
                   help="translate every page in --out that is not (fully) translated yet")
    p.add_argument("--write-in", default="auto", choices=["auto", "fi", "en"], help=argparse.SUPPRESS)
    p.add_argument("--exam", metavar="COURSE", help="write a revision page for a course, e.g. --exam CSE.SIG.100")
    p.add_argument("--lectures", metavar="RANGE",
                   help="with --exam: a välitentti over lectures RANGE of the course, e.g. 1-6 (saved for the course)")
    p.add_argument("--name", help="with --exam --lectures: its name, e.g. \"Välitentti 1\"")
    p.add_argument("--date", help="with --exam --lectures: its date, YYYY-MM-DD")
    p.add_argument("--assessment", metavar="ID", help="with --exam: build a välitentti already saved for the course (vt1…)")
    p.add_argument("--depth", choices=list(DEPTHS), help="with --exam: how far the revision goes (a välitentti keeps its own)")
    p.add_argument("--instructions", metavar="TEXT",
                   help="with --exam: what you know about the exam (questions that will be asked, question types…); "
                        "kept for the exam, välitentti or practice exam being written")
    p.add_argument("--practice", metavar="ID", help="with --exam: write a practice exam saved for the course (k1…), "
                                                    "or 'new' with --types")
    p.add_argument("--types", help="with --practice new: kinds of question, e.g. mcq,calc,code:matlab")
    p.add_argument("--length", choices=list(PRACTICE_LENGTHS), help="with --practice new: how long the exam is")
    p.add_argument("--materials", metavar="COURSE", help="list a course's slides, past exams and välitentit")
    p.add_argument("--add-material", nargs=2, metavar=("COURSE", "PDF"),
                   help="add a slide deck or past exam (a PDF with text) to a course")
    p.add_argument("--kind", choices=materials.KINDS, help="with --add-material: what it is, when the name doesn't say")
    p.add_argument("--link-slides", metavar="COURSE",
                   help="suggest again which slides belong to which lecture (links set by hand stay)")
    p.add_argument("--courses", action="store_true", help="list what each course knows so far")
    p.add_argument("--review", metavar="COURSE", help="collect a course's questions into one revision page")
    p.add_argument("--vendor", action="store_true", help="download KaTeX and the fonts into lectures/vendor")
    p.add_argument("--course", help="override the course line, e.g. \"DSC.ML.100 · Lecture 1\"")
    p.add_argument("--group", help="which course this lecture is filed under on the index page")
    p.add_argument("--course-key", help="the course this lecture belongs to, chosen by hand (e.g. CSE.SIG.100); "
                                        "\"\" files it under no course. Wins over every guess.")
    p.add_argument("--refile", action="store_true",
                   help="show which pages today's course rules would file differently (add --apply to save it)")
    p.add_argument("--apply", action="store_true", help="with --refile: write the new course into the pages")
    p.add_argument("--map-folder", nargs=2, metavar=("FOLDER", "COURSE"),
                   help="file every recording from this Panopto folder under COURSE (\"-\" for no course)")
    p.add_argument("--rebuild-course", metavar="COURSE",
                   help="build a course's knowledge base again from its own lectures, oldest first (one call each)")
    p.add_argument("--offpeak-only", action="store_true",
                   help="DeepSeek: wait for the cheap hours before every call, not just the first")
    # A DeepSeek page with its reasoning has gone past 100k tokens; this is enough room that one is never cut off.
    p.add_argument("--max-tokens", type=int, default=300000, help=f"room for the model's reply (capped at {MAX_OUT})")
    p.add_argument("--only", metavar="PAGE", help="with --paper or --translate-all: just this page (its file name "
                                                  "without .html)")
    p.add_argument("--reindex", action="store_true", help="only rebuild the library page from the pages already written")
    args = p.parse_args()
    # Pages are always in the lecture's own language; nothing is translated unless asked for by name.
    if args.write_in != "auto":
        print(f"--write-in {args.write_in} is no longer used: pages stay in the language the lecture is in")
        args.write_in = "auto"
    args.no_translate = not args.translate

    if args.materials or args.add_material or args.link_slides:
        return materials_cli(args, Path(args.out))
    if args.map_folder:
        folder, course = args.map_folder
        course = "" if course.strip() in ("-", "") else course.strip()
        map_folder(Path(args.out), folder, course)
        write_index(Path(args.out))
        return print(f"\"{folder}\" -> {course or '(no course)'}")
    if args.refile:
        return refile(Path(args.out), apply=args.apply)
    if args.rebuild_course:
        return rebuild_course(args, Path(args.out), args.rebuild_course)
    if args.reindex:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        return print(f"index: {write_index(out)} lectures")
    if args.vendor:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        vendor(out)
        write_index(out)
        return print("run --respread or regenerate a page to point the lectures at it")
    if args.courses:
        return list_courses(Path(args.out))
    if args.review:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        path, count = build_review(out, course_key(args.review) or args.review)
        if not path:
            return print(f"no questions found for {args.review}")
        write_index(out)
        print(f"page: {path.name}")
        return print(f"{path}  -  {count} questions")
    if args.paper or args.translate_all:
        if args.paper:
            paper_all(args, Path(args.out))
        if args.translate_all:
            translate_all(args, Path(args.out))
        return
    if args.exam:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        return build_exam(args, out, make_ask(args))
    if (args.respread or args.rerender) and not args.run:
        return respread_all(Path(args.out), respread=args.respread)
    if not args.run:
        sys.exit("error: give a run folder, or --reindex")
    if args.respread and not args.rerender:
        # Reshuffling answers never needs the model; without this it would pay for a whole new page.
        print("--respread works on the saved page (as --rerender), no model call")
        args.rerender = True

    run = Path(args.run)
    info_file = run.parent / "info.json"
    info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    name = page_stem(out, info, run)
    page_json, page_html = out / f"{name}.json", out / f"{name}.html"
    REPLY.update(dir=out / "raw", name=name)      # every reply's text is saved before it's read

    if args.rerender:
        if not page_json.exists():
            sys.exit(f"error: no saved page {page_json} to rerender")
        page = normalize_page(json.loads(page_json.read_text(encoding="utf-8")), name)
        if args.respread:
            spread_answers(page, seed=page.get("id") or 0)
    else:
        data = json.loads((run / f"{args.config}.json").read_text(encoding="utf-8"))
        transcript = transcript_lines(data["segments"])
        ask = make_ask(args)
        known_key = lecture_course_key(args, info, out=out)
        known = load_course(out, known_key) if known_key and not args.no_course else {}
        if known.get("concepts"):
            print(f"{len(known['concepts'])} concepts already known for {known_key}")
        day = ""
        if d := _text(info.get("upload_date")):
            day = f"{d[:4]}-{d[4:6]}-{d[6:]}" if re.fullmatch(r"\d{8}", d) else ""
        slides = guarded("slides", lecture_slides, out, known_key, name, transcript, day) or []
        slide_text = materials.material_block(out, known_key, slides) if slides else ""
        if slide_text:
            print(f"using slides: " + ", ".join(f"{m.get('label')} s. {a}-{b}" for m, (a, b) in slides))
        # The course book, exercises and the rest: the pages most like this lecture, for the model to use as it sees fit.
        extra = (guarded("course material", materials.relevant_pages, out, known_key, transcript) or []) \
            if known_key else []
        extra_text = materials.pages_block(out, known_key, extra) if extra else ""
        # The figures on those pages, cut out, so the page can show them as they are.
        fig_src = [(m, list(range(a, b + 1))) for m, (a, b) in slides] + [(m, list(pp)) for m, pp in extra]
        if not slides and known_key:
            # Slides that aren't linked to this lecture: the pages most like it still have its pictures.
            fig_src = (guarded("slide pages", materials.relevant_pages, out, known_key, transcript,
                               kinds=("slides",), top=12) or []) + fig_src
        figs = (guarded("figures", materials.figure_candidates, out, known_key, fig_src) or []) if fig_src else []
        if figs:
            print(f"offering {len(figs)} figure(s) from the slides and the book")
        if extra_text:
            print("offering course material: " + ", ".join(f"{m.get('label') or m['id']} s. {', '.join(map(str, pp))}"
                                                          for m, pp in extra))

        # A reply the last run got and then failed to read is read again, not paid for again.
        page = reuse_reply(out, name, run / f"{args.config}.json", page_json)
        if page is None:
            print(f"building with {args.model}...")
            page = ask(BUILD_PROMPT.format(
                lang_rule=language_rule(spoken=data.get("language")),
                figure_guide=FIGURE_GUIDE,
                profile=course_profile(known),
                schema=schema_text(SCHEMA),
                ui=json.dumps(UI_DEFAULT, ensure_ascii=False, indent=1),
                known=json.dumps({"concepts": known.get("concepts") or [],
                                  "threads": known.get("threads") or []}, ensure_ascii=False)
                      if known.get("concepts") else "(this is the first lecture of the course)",
                title=info.get("title") or "unknown",
                minutes=(info.get("duration") or data["segments"][-1]["end"]) / 60,
                slides=(SLIDES_SECTION.format(slides=slide_text) if slide_text else "")
                       + (MATERIAL_SECTION.format(material=extra_text) if extra_text else "")
                       + (FIGURES_SECTION.format(figures=materials.figures_block(figs)) if figs else ""),
                transcript=transcript,
            ), SCHEMA, label="page")
            whole_lecture(page, info.get("duration") or data["segments"][-1]["end"])
        # The reply has been paid for, so keep it exactly as it came before anything can go wrong with it.
        save_raw(out, name, page)
        page = normalize_page(page, info.get("title") or name)
        shown = guarded("figures", attach_figures, page, figs, out, known_key, name)
        if shown:
            print(f"  {shown} figure(s) shown from the slides and the book")
        page["id"] = info.get("id") or run.parent.name
        page["video"] = viewer_url(page["id"]) or info.get("webpage_url") or ""
        if slides:     # which slides it was written with, for the course page
            page["slides"] = [{"id": m["id"], "label": _text(m.get("label")), "pages": list(pp)} for m, pp in slides]
        if extra:      # and which other material was offered with it
            page["material"] = [{"id": m["id"], "label": _text(m.get("label")), "kind": m.get("kind"),
                                 "pages": list(pp)} for m, pp in extra]
        spoken = str(data.get("language") or "").lower()[:2]
        if spoken in UI_PACKS:          # the page is in the language the lecture was heard in, whatever the model said
            page["language"] = spoken
        page["ui"] = {**ui_base(page), **page["ui"]}
        save_page_json(page, page_json)   # the page can be rendered from here on, whatever happens next

        guarded("ui strings", fix_ui, page)
        if args.course:
            page["course"] = args.course
        page["group"] = args.group or info.get("channel") or course_key(page.get("course", ""))
        if key := guarded("course key", lecture_course_key, args, info, out, page):
            page["courseKey"] = key
        if args.course_key is not None:          # chosen by hand: kept as it is, even if it looks like a room code
            page["courseKeySet"] = True
            if not key:
                page.pop("courseKey", None)
        guarded("focus check", check_focus, page)
        guarded("answer spread", spread_answers, page, seed=page.get("id") or 0)
        try:
            if ts := info.get("timestamp"):
                page["date"] = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            elif d := info.get("upload_date"):
                page["date"] = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        except Exception as e:
            print(f"  date skipped: {e}")
        save_page_json(page, page_json)

        # The fact-check, the knowledge-base merge and the reading text all read the finished page and none
        # needs another's result, so they run at the same time, each on its own copy.
        snap = copy.deepcopy(page)
        write_in = getattr(args, "write_in", "auto")
        print("checking, filing and writing the reading text at the same time...")
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_verify = None if args.no_verify else pool.submit(
                ask, VERIFY_PROMPT.format(page=json.dumps(verify_view(snap), ensure_ascii=False), transcript=transcript,
                                          slides=VERIFY_SLIDES.format(slides=slide_text) if slide_text else ""),
                None, "verify")
            f_digest = None if args.no_course else pool.submit(
                guarded, "course knowledge", digest_lecture, args, info, out, copy.deepcopy(snap), page_html.name, ask)
            f_paper = None if args.no_paper else pool.submit(
                guarded, "reading text", make_paper, copy.deepcopy(snap), known, ask, write_in)
            if f_verify:
                try:
                    print(f"  fact-check: {apply_issues(page, f_verify.result())} flagged")
                except Exception as e:
                    # The page is already good; losing the check isn't worth losing the page.
                    print(f"  fact-check skipped: {e}")
                    page["verified"] = False
            if f_paper and (paper := f_paper.result()):
                page["paper"] = paper
            if f_digest:
                f_digest.result()
        save_page_json(page, page_json)
        if not args.no_translate and not args.rerender:
            if guarded("translation", add_translations, page, ask):
                save_page_json(page, page_json)

    page_html = render_page(page, out, name)
    checks = sum(s.get("kind") == "check" for s in page["steps"])
    flags = sum(len(s.get("flags") or []) for s in page["steps"])
    print(f"page: {page_html.name}")
    print(f"{page_html}  -  {len(page['steps'])} steps, {checks} questions, {flags} flagged")
    write_index(out)


def attach_figures(page, cands, out, key, stem):
    """Turns the page's image figures ({"kind": "image", "src": "K3"}) into the figures themselves: each one
    used is copied to fig/<stem>-<n>.webp beside the page (published with it), and an id that was not
    offered is dropped. Returns how many are shown."""
    by_id = {f"K{k}": c for k, c in enumerate(cands or [], 1)}
    folder = Path(out) / "fig"
    for old in folder.glob(f"{stem}-*.webp"):        # this page's figures from the last time it was written
        old.unlink(missing_ok=True)
    used = {}

    def fix(b):
        src = _text(b.get("src")).strip().strip("[]").upper()
        if src not in by_id:
            return None
        item, f = by_id[src]
        if src not in used:
            path = materials.figure_file(out, key, f["file"])
            if not path:
                return None
            used[src] = f"{stem}-{len(used) + 1}.webp"
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, folder / used[src])
        return {**b, "src": "fig/" + used[src], "w": f["w"], "h": f["h"],
                "origin": {"deck": _text(item.get("label")) or _text(item.get("name")), "page": f["page"]}}

    def walk(x):
        if isinstance(x, list):
            return [y for y in (walk(v) for v in x) if y is not None]
        if isinstance(x, dict):
            if x.get("type") == "figure" and x.get("kind") == "image":
                return fix(x)
            return {k: w for k, v in x.items() if (w := walk(v)) is not None or v is None}
        return x
    page["steps"] = walk(page.get("steps") or [])
    return len(used)


def guarded(label, fn, *a, **kw):
    """Run one post-processing step; if it trips on odd model output, say so and carry on."""
    try:
        return fn(*a, **kw)
    except Exception as e:
        print(f"  {label} skipped: {type(e).__name__}: {e}")


def whole_lecture(page, seconds, share=0.8):
    """A page made of a reply that stopped part way is kept only when it still reaches near the end of
    the lecture. Otherwise it raises with why it stopped, so the job is written again: with more room
    after a cut-off, after the reset after a usage limit. Half a lecture marked done would be worse."""
    why = page.pop("_cut", None)
    if not why:
        return
    starts = [float(st["start"]) for st in page.get("steps") or []
              if isinstance(st, dict) and isinstance(st.get("start"), (int, float, str))
              and re.fullmatch(r"\s*\d+(\.\d+)?\s*", str(st["start"]))]
    reach = max(starts) / seconds if starts and seconds else 0
    if reach >= share:
        print(f"  {why}, but its steps reach {reach:.0%} of the lecture: kept")
        return
    why = why if isinstance(why, str) else "the reply was cut off"
    raise RuntimeError(f"{why} — the page stopped at {reach:.0%} of the lecture, so it is written again")


def reuse_reply(out, name, transcript_file, page_json):
    """The page reply the last run got but never finished with (it failed after the reply came), read
    again instead of paid for again. Only one that came after the transcript was made and after the
    page was last written: a rewrite asked for by hand still gets a new reply."""
    raw = Path(out) / "raw"
    since = max([f.stat().st_mtime for f in (Path(transcript_file), Path(page_json)) if f.exists()] or [0])
    for f in (raw / f"{name}.page.txt", raw / f"{name}.json"):
        try:
            if not f.exists() or f.stat().st_mtime <= since:
                continue
            # Never half a lecture: a reply that was cut off is asked for again.
            page = extract_json(f.read_text(encoding="utf-8"), expect=["steps"], salvage=False)
            if isinstance(page.get("steps"), list) and page["steps"]:
                print(f"  using the reply the last run got ({f.name}): no new call")
                return page
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def save_raw(out, name, reply):
    """The model's reply as it came, in lectures/raw/ (not published, not indexed)."""
    try:
        f = write_atomic(out / "raw" / f"{name}.json", json.dumps(reply, ensure_ascii=False, indent=1))
        print(f"  reply saved to {f}")
    except Exception as e:
        print(f"  could not save the raw reply: {e}")


def page_version(page):
    """A fingerprint of a page's questions. The review page compares it with the one the
    lecture stored beside its answers, so answers to an old version don't count against a new one."""
    steps = [st for st in page.get("steps") or [] if isinstance(st, dict)]
    blob = json.dumps([[st.get("kind"), st.get("title"),
                        [o.get("text") if isinstance(o, dict) else o for o in (st.get("options") or [])],
                        st.get("correct"), st.get("answer")] for st in steps], ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def stamp_version(page):
    page["version"] = page_version(page)
    return page


def save_page_json(page, path):
    stamp_version(page)
    return write_atomic(path, json.dumps(page, ensure_ascii=False, indent=1))


STEP_KINDS = ("intro", "lesson", "check", "calc", "recall", "problem", "done")
STEP_TEXT = ("map", "kicker", "section", "title", "bridge", "prompt", "answer", "hint", "right", "wrong", "source",
             "question", "unit")


def _number(v):
    """A number from 0.25, "0,25", "1/8", "3.3e-2" or "−2"; None for anything else."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    t = str(v if v is not None else "").strip().replace("−", "-").replace("–", "-").replace(" ", "")
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)
    m = re.fullmatch(r"([-+]?\d*\.?\d+(?:e[-+]?\d+)?)(?:/([-+]?\d*\.?\d+(?:e[-+]?\d+)?))?", t, re.I)
    if not m:
        return None
    try:
        x = float(m[1]) / float(m[2]) if m[2] else float(m[1])
    except (ValueError, ZeroDivisionError):
        return None
    return x if math.isfinite(x) else None


def _int(v):
    """3, 3.0, "3", "step 3", "B" (an option letter) -> an int; anything else -> None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        if m := re.search(r"-?\d+", v):
            return int(m[0])
        if re.fullmatch(r"\s*[A-Ha-h]\s*[).]?\s*", v):
            return ord(v.strip()[0].upper()) - ord("A")
    return None


def normalize_page(page, fallback_title="Lecture"):
    """Coerce a model's page into the shape the renderer and the rest of this file expect.

    Every field is the model's, so any of them can arrive as the wrong type: a string
    where an object belongs, null in the ui strings, an answer index past the options.
    """
    if not isinstance(page, dict):
        raise RuntimeError(f"the model returned {type(page).__name__}, not a page object")
    page.pop("_cut", None)                       # already judged for the whole lecture (whole_lecture)
    for k in ("course", "title", "subtitle", "language"):
        if k in page and not isinstance(page[k], str):
            page[k] = _text(page[k])
    page["title"] = page.get("title") or fallback_title
    ui = page.get("ui") if isinstance(page.get("ui"), dict) else {}
    page["ui"] = {k: v for k, v in ui.items() if isinstance(v, str) and v.strip()}

    raw_steps = page.get("steps")
    if isinstance(raw_steps, dict):
        raw_steps = list(raw_steps.values())
    steps = []
    for st in raw_steps if isinstance(raw_steps, list) else []:
        if isinstance(st, str) and st.strip():
            st = {"kind": "lesson", "blocks": [{"type": "p", "text": st}]}
        if not isinstance(st, dict):
            continue
        if st.get("kind") not in STEP_KINDS:
            st["kind"] = "lesson"
        for k in STEP_TEXT:
            if k in st:
                if st[k] is None:
                    st.pop(k)
                elif not isinstance(st[k], str):
                    st[k] = _text(st[k])
        if "start" in st:
            try:
                st["start"] = float(st["start"])
            except (TypeError, ValueError):
                st.pop("start")
        blocks = st.get("blocks")
        st["blocks"] = [b if isinstance(b, dict) else {"type": "p", "text": b}
                        for b in (blocks if isinstance(blocks, list) else [])
                        if isinstance(b, dict) or (isinstance(b, str) and b.strip())]
        if st["kind"] == "problem" or any(k in st for k in ("statement", "solution")):
            for k in ("statement", "solution"):
                v = st.get(k)
                v = [v] if isinstance(v, (str, dict)) else v if isinstance(v, list) else []
                st[k] = [b if isinstance(b, dict) else {"type": "p", "text": _text(b)}
                         for b in v if isinstance(b, dict) or (isinstance(b, str) and b.strip())]
            hints = st.get("hints")
            hints = [hints] if isinstance(hints, str) else hints if isinstance(hints, list) else []
            st["hints"] = [_text(h) for h in hints if _text(h).strip()][:4]
            if "points" in st:
                try:
                    st["points"] = float(st["points"])
                    if st["points"].is_integer():
                        st["points"] = int(st["points"])
                except (TypeError, ValueError):
                    st.pop("points")
            if st["kind"] == "problem" and not st["statement"]:
                st["statement"], st["blocks"] = st["blocks"], []   # written into "blocks" instead
            if st["kind"] == "problem" and not (st["statement"] and st["solution"]):
                # Half a problem is still worth reading, so keep what it says as a lesson step.
                st["kind"] = "lesson"
                st["blocks"] = st["statement"] + st["solution"] + st["blocks"]
        if st["kind"] == "calc":
            r = _number(st.get("result"))
            work = st.get("working")
            work = [work] if isinstance(work, str) else work if isinstance(work, list) else []
            st["working"] = [_text(w) for w in work if _text(w).strip()][:8]
            if r is None:
                # No number to check the answer against, but what it says is still a worked example.
                st["kind"] = "lesson"
                if st.get("question"):
                    st["blocks"].append({"type": "p", "text": st["question"]})
                if st["working"]:
                    st["blocks"].append({"type": "steps", "items": [{"name": w, "what": ""} for w in st["working"]]})
            else:
                st["result"] = r
                tol = _number(st.get("tolerance"))
                if tol is None or tol < 0:
                    st.pop("tolerance", None)
                else:
                    st["tolerance"] = tol
                ms = st.get("mistakes") if isinstance(st.get("mistakes"), list) else []
                st["mistakes"] = [{"value": _number(m.get("value")), "say": _text(m.get("say"))} for m in ms
                                  if isinstance(m, dict) and _number(m.get("value")) is not None and _text(m.get("say")).strip()][:6]
        if "anchor" in st and not isinstance(st["anchor"], dict):
            st.pop("anchor")
        if "paragraphs" in st:
            st["paragraphs"] = [_text(x) for x in st["paragraphs"]] if isinstance(st["paragraphs"], list) \
                else [_text(st["paragraphs"])]
        if "facts" in st:
            st["facts"] = [f for f in st["facts"] if isinstance(f, dict)] if isinstance(st["facts"], list) else []
        if "flags" in st:
            st["flags"] = [_text(f) for f in st["flags"]] if isinstance(st["flags"], list) else [_text(st["flags"])]
        focus = st.get("focus")
        if isinstance(focus, str):
            st["focus"] = {"parts": [], "note": focus} if focus.strip() else None
        elif isinstance(focus, list):
            st["focus"] = {"parts": focus}
        elif focus is not None and not isinstance(focus, dict):
            st["focus"] = None
        if isinstance(st.get("focus"), dict):
            parts = st["focus"].get("parts")
            parts = [parts] if isinstance(parts, str) else parts if isinstance(parts, list) else []
            st["focus"]["parts"] = [x for x in parts if isinstance(x, str)]
            if "note" in st["focus"] and not isinstance(st["focus"]["note"], str):
                st["focus"]["note"] = _text(st["focus"]["note"])
        if st.get("focus") is None:
            st.pop("focus", None)
        if "options" in st or st["kind"] == "check":
            opts = st.get("options") if isinstance(st.get("options"), list) else []
            st["options"] = [o if isinstance(o, dict) else {"text": _text(o)} for o in opts if o is not None]
            for o in st["options"]:
                if not isinstance(o.get("text"), str):
                    o["text"] = _text(o.get("text"))
        if st["kind"] == "check":
            if len(st["options"]) < 2:
                # A question with nothing to choose from: keep what it says as a lesson step.
                st["kind"] = "lesson"
                if st.get("prompt"):
                    st["blocks"].insert(0, {"type": "p", "text": st["prompt"]})
            else:
                c = _int(st.get("correct"))
                if c is None or not 0 <= c < len(st["options"]):
                    print(f"  \"{st.get('title', '')}\": the right answer ({st.get('correct')!r}) is not one "
                          f"of the options — marking the first, check it by hand")
                    st.setdefault("flags", []).append("The right answer to this question was missing from the "
                                                      "generated page; the first option is shown as correct.")
                    c = 0
                st["correct"] = c
        steps.append(st)
    if not steps:
        raise RuntimeError("the page has no steps")
    if steps[-1].get("kind") != "done":
        steps.append({"kind": "done"})
    page["steps"] = steps

    recap = page.get("recap")
    page["recap"] = [r if isinstance(r, dict) else {"head": _text(r), "body": ""}
                     for r in (recap if isinstance(recap, list) else []) if r]
    return page


def verify_view(page):
    """The page as the fact-check reads it: every word, formula, question and answer, in the same step
    order (the issues it returns point at step numbers), without the long runs of numbers a figure is
    drawn from, which it would pay for and never check."""
    def numbers(v):
        return isinstance(v, list) and len(v) > 12 and all(
            isinstance(x, (int, float)) or (isinstance(x, list) and all(isinstance(y, (int, float)) for y in x))
            for x in v)

    def slim(x):
        if isinstance(x, dict):
            return {k: slim(v) for k, v in x.items() if not numbers(v)}
        if isinstance(x, list):
            return [slim(v) for v in x]
        return x
    return {"title": page.get("title"), "steps": slim(page.get("steps") or []), "recap": page.get("recap")}


def paper_view(page):
    """What the paper pass reads: the walkthrough's text and which figure sits where, without
    the figure data itself (the paper points at figures, it never rewrites them)."""
    steps = []
    for i, st in enumerate(page.get("steps") or []):
        if not isinstance(st, dict):
            continue
        blocks = []
        for b in st.get("blocks") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") in ("figure", "demo"):
                blocks.append({"type": b.get("type"), "kind": b.get("kind") or b.get("demo") or "",
                               "caption": _text(b.get("cap") or b.get("caption") or (b.get("labels") or {}).get("caption"))})
            else:
                blocks.append({k: v for k, v in b.items() if k in ("type", "text", "tex", "cap", "label", "items",
                                                                    "code", "lang")})
        entry = {"i": i, "kind": st.get("kind"), "section": st.get("section"), "title": st.get("title"),
                 "blocks": blocks}
        if st.get("kind") == "intro":
            entry["paragraphs"] = st.get("paragraphs")
        if isinstance(st.get("anchor"), dict):
            a = st["anchor"]
            entry["section_figure"] = {"kind": a.get("kind") or a.get("demo") or a.get("type"),
                                       "caption": _text(a.get("cap") or a.get("caption"))}
        if st.get("kind") in ("check", "calc", "recall"):
            entry = {"i": i, "kind": st.get("kind"), "title": st.get("title")}
        elif st.get("kind") == "problem":
            entry = {"i": i, "kind": "problem", "title": st.get("title"), "source": st.get("source"),
                     "statement": blocks_text(st.get("statement"))}
        steps.append(entry)
    return {"title": page.get("title"), "course": page.get("course"), "language": page.get("language"),
            "steps": steps, "recap": page.get("recap")}


def normalize_paper(paper, page):
    """Keep only what the page can show: known block types, figure references that exist."""
    if not isinstance(paper, dict):
        return None
    n = len(page.get("steps") or [])
    has_fig = lambda i: 0 <= i < n and any(isinstance(b, dict) and b.get("type") in ("figure", "demo")
                                           for b in (page["steps"][i].get("blocks") or []))
    def as_int(x):
        try:
            return int(float(x))
        except (TypeError, ValueError):
            return None
    sections = []
    for sec in paper.get("sections") or []:
        if not isinstance(sec, dict) or not _text(sec.get("title")).strip():
            continue
        blocks = []
        for b in sec.get("blocks") or []:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "fig":
                i = as_int(b.get("step"))
                if i is not None and (has_fig(i) or page_anchor(page, i)):
                    blocks.append({"type": "fig", "step": i, "nth": as_int(b.get("nth")) or 1})
            elif t in ("p", "h", "note") and _text(b.get("text")).strip():
                blocks.append({k: _text(b[k]) for k in ("type", "text", "label") if b.get(k) is not None})
            elif t == "code" and _text(b.get("code")).strip():
                blocks.append({k: _text(b[k]) for k in ("type", "code", "lang", "cap") if b.get(k) is not None})
            elif t == "math" and _text(b.get("tex")).strip():
                blocks.append({k: _text(b[k]) for k in ("type", "tex", "cap") if b.get(k) is not None})
            elif t == "steps" and isinstance(b.get("items"), list):
                items = [{"name": _text(x.get("name")), "what": _text(x.get("what"))}
                         for x in b["items"] if isinstance(x, dict)]
                if items:
                    blocks.append({"type": "steps", "items": items})
        if blocks:
            step = as_int(sec.get("step"))
            sections.append({"title": _text(sec["title"]).strip(), "step": min(max(step, 0), n - 1) if step is not None and n else None,
                             "blocks": blocks})
    if not sections:
        return None
    return {"lead": _text(paper.get("lead")).strip(), "sections": sections}


def page_anchor(page, i):
    """Whether step i sits in a section with a pinned figure the paper can show."""
    steps = page.get("steps") or []
    if not (0 <= i < len(steps)):
        return False
    for st in steps[:i + 1][::-1]:          # the same walk as anchorFor() in page.html
        if isinstance(st, dict) and isinstance(st.get("anchor"), dict):
            return True
        if isinstance(st, dict) and st.get("section"):
            return False
    return False


def add_paper(page, known, ask, write_in="auto"):
    """One extra call that writes the reading text (the Teksti view). Returns True when one was added."""
    paper = make_paper(page, known, ask, write_in)
    if not paper:
        return False
    page["paper"] = paper
    return True


def make_paper(page, known, ask, write_in="auto"):
    """The reading text for a page, or None. Reads the page, never changes it (safe in a thread)."""
    lang = langcode(page.get("language"))          # the walkthrough's own, which is the lecture's
    print("writing the reading text...")
    reply = ask(PAPER_PROMPT.format(
        schema=schema_text(PAPER_SCHEMA),
        page=json.dumps(paper_view(page), ensure_ascii=False),
        known=json.dumps({k: known.get(k) for k in ("concepts", "pitfalls", "exam") if known.get(k)},
                         ensure_ascii=False) if known else "(this is the first lecture of the course)",
        lang_rule=language_rule(what="text", spoken=lang)), PAPER_SCHEMA,
        label="paper")
    paper = normalize_paper(reply, page)
    if not paper:
        print("  the reading text came back empty; the Teksti view keeps using the walkthrough")
        return None
    words = sum(len(_text(b.get("text") or b.get("tex") or "").split())
                for sec in paper["sections"] for b in sec["blocks"])
    print(f"  reading text: {len(paper['sections'])} sections, about {words} words")
    return paper


def paper_all(args, out):
    """Give every page that lacks one its reading text, without touching anything else."""
    only = getattr(args, "only", None)
    todo = [(f, d) for f, d in read_pages(out) if not d.get("exam") and (not only or f.stem == only)
            and (args.redo_paper or only or not d.get("paper"))]
    if not todo:
        return print("every page already has its reading text (--redo-paper rewrites them)")
    ask = make_ask(args)
    done = 0
    for f, page in todo:
        print(f.stem + ":")
        try:
            page = normalize_page(page, f.stem)
            key = page_key(page)
            if add_paper(page, load_course(out, key) if key else {}, ask, getattr(args, "write_in", "auto")):
                render_page(page, out, f.stem)
                done += 1
        except Exception as e:
            print(f"  skipped: {type(e).__name__}: {e}")
    write_index(out)
    print(f"reading text written for {done} of {len(todo)} pages")


# ---- translations: the same page in another language, switched in the browser ----
# Which string fields are words a reader sees. Everything else (part names the focus refers to,
# formulas, expressions, ids, colours) must never change, or the page stops working. page.html walks
# the page with the same rules (translateContent), so keep the two in step.
TEXT_KEYS = {"title", "subtitle", "course", "kicker", "section", "map", "bridge", "prompt", "answer", "hint",
             "right", "wrong", "text", "cap", "caption", "label", "name", "what", "why", "head", "body", "note",
             "lead", "group", "source", "question", "say", "task", "done"}
PARAM_TEXT = {"label", "caption", "cap", "title", "text"}      # inside a demo's params, but never "name"
ROOT_SKIP = {"group", "courseKey", "id", "video", "language", "date", "version", "ui", "i18n", "slides", "scope",
             "practice", "depth", "material"}
PARALLEL = max(1, int(os.environ.get("NOTES_PARALLEL") or 4))   # model calls running at once within one lecture
TR_SCHEMA = {"type": "object", "properties": {"t": {"type": "array", "items": {"type": "string"}}}, "required": ["t"]}

TRANSLATE_PROMPT = """Translate each string in the list below into {lang}. They are the texts of a university study
page (explanations, headings, figure labels, questions and answers), in the order they appear.

Answer with a single json object {{"t": [...]}}: exactly {n} strings, in the same order, one for each input.
- Keep unchanged: math between $...$ or $$...$$ and any LaTeX, numbers, units, variable and function names,
  code, people's and product names, and placeholders like {{n}}.
- Use the standard terms of the field in {lang}, as a textbook in {lang} would.
- Keep the length and tone: a short label stays a short label.
- A string that should stay as it is (a symbol, a formula, a name) comes back unchanged.

{strings}"""


def text_strings(node, key=None, in_params=False, in_labels=False, root=True, out=None):
    """Every reader-visible string in a page, in reading order (duplicates removed)."""
    out = [] if out is None else out
    if isinstance(node, dict):
        for k, v in node.items():
            if root and k in ROOT_SKIP:
                continue
            if isinstance(v, str):
                ok = in_labels or (k in PARAM_TEXT if in_params else k in TEXT_KEYS)
                if ok and v.strip() and v not in out:
                    out.append(v)
            elif k in ("paragraphs", "hints", "working") and isinstance(v, list):
                out.extend(x for x in v if isinstance(x, str) and x.strip() and x not in out)
            elif isinstance(v, (dict, list)):
                text_strings(v, k, in_params or k == "params", k == "labels", False, out)
    elif isinstance(node, list):
        for x in node:
            if isinstance(x, (dict, list)):
                text_strings(x, key, in_params, False, False, out)
    return out


def translation_targets(page):
    """Every page that isn't Finnish gets a Finnish copy; Finnish pages need nothing."""
    return [] if langcode(page.get("language")) == "fi" else ["fi"]


def add_translations(page, ask, only_missing=True):
    """Fill page["i18n"][lang] = {original: translated}. Returns how many strings were translated."""
    strings = [x for x in text_strings(page) if re.search(r"[^\W\d_]{2,}", x)]   # words, not bare symbols
    page.setdefault("i18n", {})
    done = 0
    for lang in translation_targets(page):
        have = page["i18n"].get(lang) if isinstance(page["i18n"].get(lang), dict) else {}
        todo = [x for x in strings if not (only_missing and have.get(x))]
        if not todo:
            continue
        print(f"translating {len(todo)} strings into {WRITE_LANGS[lang]}...")
        chunk, size = [], 0
        batches = []
        for x in todo:                    # about 12k characters per call keeps every reply well inside the limit
            if chunk and size + len(x) > 12000:
                batches.append(chunk)
                chunk, size = [], 0
            chunk.append(x)
            size += len(x)
        if chunk:
            batches.append(chunk)
        def one(batch, lang=lang):
            try:
                return batch, ask(TRANSLATE_PROMPT.format(lang=WRITE_LANGS[lang], n=len(batch),
                                                          strings=json.dumps(batch, ensure_ascii=False)), TR_SCHEMA,
                                   label="translate")
            except Exception as e:
                print(f"  a batch was skipped: {type(e).__name__}: {e}")
                return batch, None
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:   # the batches don't depend on each other, so all at once
            results = list(pool.map(one, batches))
        for batch, reply in results:
            if reply is None:
                continue
            got = reply.get("t") if isinstance(reply, dict) else reply
            if not isinstance(got, list) or len(got) != len(batch):
                print(f"  a batch came back with {len(got) if isinstance(got, list) else 'no'} strings "
                      f"for {len(batch)} — skipped")
                continue
            for src, dst in zip(batch, got):
                if isinstance(dst, str) and dst.strip():
                    have[src] = dst
                    done += 1
        # Only what the page still says: a rewritten page mustn't carry old sentences along.
        page["i18n"][lang] = {x: have[x] for x in strings if x in have}
    return done


def translate_all(args, out):
    """Translate whatever is not yet translated, page by page (only the new strings of a page)."""
    ask = None
    total = 0
    only = getattr(args, "only", None)
    for f, page in read_pages(out):
        if only and f.stem != only:
            continue
        strings = [x for x in text_strings(page) if re.search(r"[^\W\d_]{2,}", x)]
        tr = page.get("i18n") or {}
        missing = sum(1 for lang in translation_targets(page) for x in strings if not (tr.get(lang) or {}).get(x))
        if not missing:
            continue
        print(f.stem + ":")
        ask = ask or make_ask(args)
        try:
            page = normalize_page(page, f.stem)
            n = add_translations(page, ask)
            render_page(page, out, f.stem)
            total += n
        except Exception as e:
            print(f"  skipped: {type(e).__name__}: {e}")
    write_index(out)
    print(f"translations: {total} strings translated")


def langcode(x):
    x = _text(x).lower()
    return "fi" if x.startswith("fi") else "en" if x.startswith("en") else ""


def pin_language(page, write_in):
    """With a fixed page language, the interface comes from the hand-written strings,
    so every lecture of a course reads the same whatever the model called its buttons."""
    if write_in in UI_PACKS:
        page["language"] = write_in
        page["ui"] = dict(UI_PACKS[write_in])
    return page


def ui_base(page):
    """The built-in strings in the page's own language, for anything the model left out."""
    return UI_PACKS.get(langcode(page.get("language")), UI_PACKS["en"])


def fix_ui(page):
    """Fill in missing interface strings and put back any that lost their placeholders."""
    base = ui_base(page)
    page["ui"] = {**base, **{k: v for k, v in (page.get("ui") or {}).items()
                             if isinstance(v, str) and v.strip()}}
    for k, need in UI_PLACEHOLDERS:
        if any(t not in page["ui"].get(k, "") for t in need):
            page["ui"][k] = base[k]
            print(f"  ui.{k} lost its placeholders, using the default")
    return page


def apply_issues(page, reply):
    """Attach the fact-checker's findings to the steps they name; returns how many landed."""
    issues = reply.get("issues") if isinstance(reply, dict) else reply
    if isinstance(issues, dict):
        issues = [issues]
    steps, n = page.get("steps") or [], 0
    for it in issues if isinstance(issues, list) else []:
        if isinstance(it, dict):
            at, text = _int(it.get("step")), it.get("issue") or it.get("text") or it.get("problem")
        else:
            at, text = None, it
        if at is None or not 0 <= at < len(steps) or not text:
            continue
        flags = steps[at].get("flags")
        steps[at]["flags"] = (flags if isinstance(flags, list) else []) + [_text(text)]
        n += 1
    return n


def _norm_name(s):
    return re.sub(r"[\s\W_]+", " ", _text(s)).strip().casefold()


def _union(first, second):
    """Both lists, first's order, without repeats (case-insensitive)."""
    out, seen = [], set()
    for x in list(first or []) + list(second or []):
        if x is None:
            continue
        k = _norm_name(x) if isinstance(x, str) else json.dumps(x, sort_keys=True)
        if k and k not in seen:
            seen.add(k)
            out.append(x)
    return out


def merge_profile(old, new):
    """Fields the new profile states replace the old ones; libraries accumulate."""
    old = old if isinstance(old, dict) else {}
    new = new if isinstance(new, dict) else {}
    out = {}
    for f in ("programming", "notation", "work"):
        v = _text(new.get(f)).strip() or _text(old.get(f)).strip()
        if v:
            out[f] = v
    libs = _union(old.get("libraries") if isinstance(old.get("libraries"), list) else [],
                  new.get("libraries") if isinstance(new.get("libraries"), list) else [])
    if libs:
        out["libraries"] = [_text(x) for x in libs if _text(x).strip()]
    return out


def course_profile(known):
    """The course profile as prompt text: what the user typed in the app wins over what the lectures said."""
    known = known if isinstance(known, dict) else {}
    lines = []
    if _text(known.get("uses")).strip():
        lines.append(f"- Set by the student: {_text(known['uses']).strip()}")
    prof = known.get("profile") if isinstance(known.get("profile"), dict) else {}
    if prof.get("programming"):
        lines.append(f"- Programs in: {prof['programming']}")
    if prof.get("libraries"):
        lines.append(f"- Libraries and tools: {', '.join(map(str, prof['libraries']))}")
    if prof.get("notation"):
        lines.append(f"- Notation: {prof['notation']}")
    if prof.get("work"):
        lines.append(f"- How it is practised and assessed: {prof['work']}")
    return "\n".join(lines) or ("(nothing known yet — use what this lecture says, and the course material below "
                                 "when there is some)")


def merge_course(known, merged):
    """The model's merge, with nothing the course already knew allowed to go missing."""
    if not isinstance(merged, dict):
        raise RuntimeError(f"the knowledge base reply is {type(merged).__name__}, not an object")
    known = known if isinstance(known, dict) else {}
    result = {**known, **merged}
    old_name, new_name = _text(known.get("name")).strip(), _text(merged.get("name")).strip()
    result["name"] = new_name if len(new_name) >= len(old_name) else old_name
    if known.get("name_set") and old_name:          # named by hand in the app, so that name stays
        result["name"] = old_name

    def named(items, key="name"):
        return [x for x in (items if isinstance(items, list) else [])
                if isinstance(x, dict) and _norm_name(x.get(key))]

    concepts, index = [], {}
    for c in named(merged.get("concepts")):
        k = _norm_name(c["name"])
        if k in index:   # the same concept twice, capitalised differently
            have = index[k]
            for f in ("lectures", "depends"):
                have[f] = _union(have.get(f), c.get(f))
            for f in ("what", "formula"):
                have[f] = have.get(f) or c.get(f)
            continue
        index[k] = c
        concepts.append(c)
    fresh = [c["name"] for c in concepts]
    restored = 0
    for c in named(known.get("concepts")):
        k = _norm_name(c["name"])
        if k in index:
            fresh = [n for n in fresh if _norm_name(n) != k]
            now = index[k]
            now["name"] = c["name"]   # keep the name the glossary and "depends" already use
            for f in ("lectures", "depends"):   # the lectures it came from mustn't be forgotten
                now[f] = _union(c.get(f), now.get(f))
            for f in ("what", "formula"):
                if not now.get(f) and c.get(f):
                    now[f] = c[f]
        else:
            concepts.append(c)
            index[k] = c
            restored += 1
    result["concepts"] = concepts
    result["profile"] = merge_profile(known.get("profile"), merged.get("profile"))
    if known.get("uses"):
        result["uses"] = known["uses"]            # typed in by hand in the app, so never the model's to change

    threads, tindex = [], {}
    for t in named(merged.get("threads")) + named(known.get("threads")):
        k = _norm_name(t["name"])
        if k in tindex:
            if len(_text(t.get("story"))) > len(_text(tindex[k].get("story"))) and t in named(merged.get("threads")):
                tindex[k]["story"] = t.get("story")
            continue
        tindex[k] = t
        threads.append(t)
    result["threads"] = threads
    for f in ("pitfalls", "exam"):
        a = [x for x in merged.get(f) or [] if isinstance(x, str)] if isinstance(merged.get(f), list) else []
        b = [x for x in known.get(f) or [] if isinstance(x, str)] if isinstance(known.get(f), list) else []
        result[f] = _union(a, b)
    return result, fresh, restored


def known_view(known):
    """What the knowledge-base call needs to see of what the course knows: each concept's name and
    gist (to reuse the names and merge), the threads' names, the profile. The rest stays on disk and
    merge_course keeps it, so it is neither sent nor written back each lecture."""
    concepts = [{"name": c.get("name"), "what": _text(c.get("what"))[:160]}
                for c in known.get("concepts") or [] if isinstance(c, dict) and c.get("name")]
    threads = [t.get("name") for t in known.get("threads") or [] if isinstance(t, dict) and t.get("name")]
    return {k: v for k, v in (("name", known.get("name")), ("concepts", concepts), ("threads", threads),
                              ("profile", known.get("profile")), ("pitfalls", known.get("pitfalls")))
            if v}


def digest_lecture(args, info, out, page, href, ask):
    """Fold a new lecture into its course's knowledge base."""
    key = lecture_course_key(args, info, out=out, page=page)
    f = course_file(out, key)
    known = load_course(out, key)
    if f.exists() and not known:
        # Unreadable isn't the same as empty: merging into nothing would overwrite everything it held.
        return print(f"  {f} could not be read — left alone, knowledge not updated")
    print(f"folding into the {key or 'course'} knowledge base"
          f" ({len(known.get('concepts') or [])} concepts so far)...")
    reply = ask(DIGEST_PROMPT.format(
        lang_rule="- Write in the language the lectures are in; never translate.",
        schema=schema_text(COURSE_SCHEMA),
        known=json.dumps(known_view(known), ensure_ascii=False) if known else "(nothing yet)",
        href=href,
        page=json.dumps(lecture_summary(page), ensure_ascii=False)), COURSE_SCHEMA, label="digest")
    # Several lectures of a course can be written at the same time, so merge against the file as it is
    # right now, under a lock, and a lecture that finished meanwhile is never overwritten.
    with course_lock(out, key):
        now = load_course(out, key)
        if f.exists() and not now:
            return print(f"  {f} could not be read — left alone, knowledge not updated")
        merged, fresh, restored = merge_course(now, reply)
        # What the lecture itself said about the course (language, tools, exam) goes in even if the merge missed it.
        merged["profile"] = merge_profile(merged.get("profile"), page.get("courseInfo"))
        save_course(out, key, merged)
    if restored:
        print(f"  kept {restored} concept(s) the merge had not carried")
    print(f"  {len(merged['concepts'])} concepts, {len(fresh)} new"
          + (": " + ", ".join(fresh[:6]) if fresh else ""))


WEEKDAYS_EN = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
               "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
WEEKDAYS_FI = {"ma": 0, "ti": 1, "ke": 2, "to": 3, "pe": 4, "la": 5, "su": 6,
               "maanantai": 0, "tiistai": 1, "keskiviikko": 2, "torstai": 3, "perjantai": 4,
               "lauantai": 5, "sunnuntai": 6}
WEEKDAYS = {**WEEKDAYS_FI, **WEEKDAYS_EN}


def _name_tokens(href):
    return [t for t in re.split(r"[-_\s.]+", str(href).lower()) if t]


def weekday_in_name(href):
    """The weekday a recording title names for its date, or None.

    Only the word right before the digits counts as-is ("thu-2782026", "to-2782026");
    elsewhere only an unambiguous English name does, so the "to" in "Introduction to
    filters" is not read as Finnish Thursday.
    """
    toks = _name_tokens(href)
    at = next((i for i, t in enumerate(toks) if re.fullmatch(r"\d{6,8}", t)), None)
    if at is not None:
        if at and toks[at - 1] in WEEKDAYS:
            return WEEKDAYS[toks[at - 1]]
        if at + 1 < len(toks) and toks[at + 1] in WEEKDAYS_EN:
            return WEEKDAYS_EN[toks[at + 1]]
    english = [(abs(i - (at or 0)), WEEKDAYS_EN[t]) for i, t in enumerate(toks) if t in WEEKDAYS_EN]
    if english:
        return min(english)[1]
    long_fi = [(abs(i - (at or 0)), WEEKDAYS_FI[t]) for i, t in enumerate(toks) if t in WEEKDAYS_FI and len(t) > 2]
    return min(long_fi)[1] if long_fi else None


def valid_day(y, m, d):
    """The date as YYYY-MM-DD, or None if it isn't a real or plausible lecture day."""
    try:
        day = date(int(y), int(m), int(d))
    except ValueError:
        return None
    this_year = datetime.now(timezone.utc).year
    return day.isoformat() if this_year - 10 <= day.year <= this_year + 1 else None


def date_from_name(href):
    """The date Panopto put in the recording title, e.g. lecture-thu-2782026-ls104.

    The digits run together, so 2782026 could be 27.8. or 2.78. — the weekday in
    the same name settles it.
    """
    digits = next((t for t in _name_tokens(href) if re.fullmatch(r"\d{6,8}", t)), None)
    if not digits:
        return ""
    year, dm = digits[-4:], digits[:-4]
    wanted = weekday_in_name(href)

    hits = []
    for cut in (2, 1):  # the day as two digits or one
        day, mon = dm[:cut], dm[cut:]
        if day and mon and (iso := valid_day(year, mon, day)):
            hits.append(iso)
    if not hits:
        return ""
    if wanted is not None:
        matching = [h for h in hits if date.fromisoformat(h).weekday() == wanted]
        if matching:
            return matching[0]
    return hits[0]


def date_from_text(raw):
    """An ISO or Finnish date out of a free-text date field."""
    raw = (raw if isinstance(raw, str) else "").strip()
    if m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw):
        return valid_day(m[1], m[2], m[3]) or ""
    if m := re.search(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", raw):
        return valid_day(m[3], m[2], m[1]) or ""
    return ""


def spread_badness(seq, sizes):
    """How guessable a run of right-answer positions is: 0 is fine."""
    bad = 0
    run = 1
    for a, b in zip(seq, seq[1:]):
        run = run + 1 if a == b else 1
        if run >= 3:                       # A, A, A
            bad += 10
    if len(set(sizes)) == 1 and len(seq) >= 4:
        k = sizes[0]
        if len({(b - a) % k for a, b in zip(seq, seq[1:])}) == 1:
            bad += 10                      # A, B, C, A, B, C or C, B, A, C, B, A
        if len(seq) >= 2 * k and all(seq[i] == seq[i + k] for i in range(len(seq) - k)):
            bad += 10                      # the same order over and over
    for pos in range(max(sizes)):
        expect = sum(1 / k for k in sizes if k > pos)
        off = abs(seq.count(pos) - expect)
        if off > 1:
            bad += int(off * 3)
    return bad


def plan_positions(sizes, seed):
    """Where each check's right answer goes: shuffled, but about as often in every position,
    with no long runs and no pattern to learn. The same seed gives the same plan."""
    if not sizes:
        return []
    rng = random.Random(f"spread|{seed}|{','.join(map(str, sizes))}")
    uniform = len(set(sizes)) == 1
    best, best_bad = None, None
    for _ in range(4000):
        if uniform:
            k, n = sizes[0], len(sizes)
            seq = [i % k for i in range(n - n % k)] + rng.sample(range(k), n % k)
            rng.shuffle(seq)
        else:
            seq = [rng.randrange(k) for k in sizes]
        bad = spread_badness(seq, sizes)
        if bad == 0:
            return seq
        if best is None or bad < best_bad:
            best, best_bad = seq, bad
    return best


def spread_answers(page, seed=0):
    """Models put the right option first almost every time, which teaches the reader
    to click A. Deal the correct positions out from a seeded shuffle instead."""
    checks = [s for s in (page.get("steps") or [])
              if isinstance(s, dict) and s.get("kind") == "check" and isinstance(s.get("options"), list)
              and len(s["options"]) > 1 and isinstance(s.get("correct"), int)
              and not isinstance(s.get("correct"), bool) and 0 <= s["correct"] < len(s["options"])]
    if not checks:
        return
    plan = plan_positions([len(s["options"]) for s in checks], seed)
    was, moved = [], 0
    for step, want in zip(checks, plan):
        options, cur = step["options"], step["correct"]
        was.append(cur)
        if want != cur:
            options.insert(want, options.pop(cur))
            step["correct"] = want
            moved += 1
        for option in options:
            if isinstance(option, dict):
                option.pop("key", None)  # the letter is positional, so it mustn't travel with the text
    if was and len(set(was)) == 1 and len(was) > 2:
        print(f"  every answer was in position {was[0] + 1} — spread across positions")
    elif moved:
        print(f"  moved {moved} of {len(checks)} answers to spread the right positions")


def anchor_parts(block):
    """Every label in an anchor figure that a step's focus is allowed to name."""
    if not isinstance(block, dict):
        return set()
    names = []

    def each(v):
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    for node in each(block.get("nodes")):
        names.append(node.get("label"))
    for series in each(block.get("series")):
        names.append(series.get("label"))
    for group in each(block.get("groups")):
        names.append(group.get("label"))
    for bar in each(block.get("bars")):
        names.append(bar.get("label"))
        names.append(bar.get("group"))
    for item in each(block.get("items")):
        names.append(item.get("label") or item.get("name"))
    for mark in each(block.get("marks")):
        names.append(mark.get("label"))
    for piece in each(block.get("parts")):
        names.append(piece.get("part") or piece.get("label"))
    params = block.get("params") if isinstance(block.get("params"), dict) else {}
    view = params.get("view") if isinstance(params.get("view"), dict) else {}
    for piece in each(view.get("parts")):
        names.append(piece.get("part") or piece.get("label"))
    line = block.get("line") if isinstance(block.get("line"), dict) else {}
    names.append(line.get("label"))
    return {n.strip().lower() for n in names if isinstance(n, str) and n.strip()}


def check_focus(page):
    """A focus naming a part the figure lacks would dim everything and light nothing."""
    allowed, where = set(), ""
    for step in page.get("steps") or []:
        if step.get("anchor"):
            allowed = anchor_parts(step["anchor"])
            where = step.get("section") or step.get("title") or ""
            if not allowed:
                print(f"  anchor in \"{where}\" has no labelled parts — nothing can be highlighted")
        elif step.get("section"):
            allowed, where = set(), ""
        focus = step.get("focus")
        if not focus:
            continue
        if isinstance(focus, str):
            focus = step["focus"] = {"parts": [], "note": focus}
        if not isinstance(focus, dict) or not allowed:
            step.pop("focus")
            continue
        parts = focus.get("parts")
        parts = [parts] if isinstance(parts, str) else parts if isinstance(parts, list) else []
        parts = [p for p in parts if isinstance(p, str)]
        kept = [p for p in parts if p.strip().lower() in allowed]
        dropped = [p for p in parts if p.strip().lower() not in allowed]
        if dropped:
            print(f"  \"{step.get('title', '')}\": no part named {', '.join(dropped)} in the "
                  f"\"{where}\" figure — ignored")
        focus["parts"] = kept


def esc(text):
    """Titles and section names are model-written and land in raw HTML."""
    return (str(text if text is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def lecture_date(page, href=""):
    """A sortable YYYY-MM-DD for one lecture.

    The file name comes from the Panopto recording title, so its date is a fact.
    The page's own "date" is only as good as its source: it is the recording
    timestamp when there was one, but otherwise the model wrote it, and a model
    guessing a date from a transcript invents lectures weeks into the future.
    The name wins wherever the two disagree.
    """
    return date_from_name(href) or date_from_text(page.get("date")) or ""


def lecture_sort_date(page, href=""):
    """lecture_date, falling back to when the recording itself was made (runs/<id>/info.json), so a
    lecture whose title carries no date ("Luento 7") still sorts among the others by its real day."""
    if iso := lecture_date(page, href):
        return iso
    info = recording_info(page.get("id"))
    try:
        if ts := info.get("timestamp"):
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if (d := _text(info.get("upload_date"))) and re.fullmatch(r"\d{8}", d):
            return valid_day(d[:4], d[4:6], d[6:]) or ""
    except (TypeError, ValueError, OSError):
        pass
    return ""


def natural(text):
    """A sort key that puts "Luento 2" before "Luento 10"."""
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", _text(text))]


def chapter_order(p):
    """How a course's lectures are ordered everywhere: oldest first, then by title in natural order,
    so chapter numbers mean the same thing in the library, the app and välitentti ranges."""
    return (p.get("sort") or "9999-99-99", natural(p.get("title")))


def course_chapters(out, key, pages=None):
    """A course's lectures in library order: [{n, stem, href, title, date, sort, id}], n from 1."""
    rows = []
    for f, d in (read_pages(out) if pages is None else pages):
        if d.get("exam") or page_key(d) != key:
            continue
        sort = lecture_sort_date(d, f.stem)
        rows.append({"stem": f.stem, "href": f.with_suffix(".html").name, "title": _text(d.get("title")) or f.stem,
                     "sort": sort, "id": _text(d.get("id")),
                     "date": f"{int(sort[8:10])}.{int(sort[5:7])}.{sort[:4]}" if sort else ""})
    rows.sort(key=chapter_order)
    for n, r in enumerate(rows, 1):
        r["n"] = n
    return rows


def lecture_doc(out, stem, page=None, rid=None):
    """The words one lecture is about, for matching slides to it: its transcript (the language the
    slides are usually in) and the text of its page."""
    parts = []
    if page is None:
        try:
            page = json.loads((Path(out) / f"{stem}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            page = {}
    rid = rid or _text(page.get("id"))
    if rid:
        try:
            data = json.loads((HOME / "runs" / rid / "full" / "batched.json").read_text(encoding="utf-8"))
            parts.append(" ".join(_text(s.get("text")) for s in data.get("segments") or [] if isinstance(s, dict)))
        except (OSError, ValueError, AttributeError):
            pass
    parts.append(" ".join(text_strings(page)) if isinstance(page, dict) else "")
    return " ".join(parts)


def lecture_docs(out, key, chapters=None):
    """[{stem, text}] for every lecture of a course, in course order."""
    chapters = course_chapters(out, key) if chapters is None else chapters
    return [{"stem": ch["stem"], "text": lecture_doc(out, ch["stem"], rid=ch.get("id"))} for ch in chapters]


def lecture_slides(out, key, stem, transcript="", day=""):
    """[(material, [first, last])] of the slides for the lecture being written.

    Slides linked to it (by hand, or by an earlier suggestion) are used as they are. Otherwise every deck
    of the course whose links are only suggestions is matched again with this lecture among the others
    (placed by its date), and its suggested links are saved for the course page to show."""
    if not key:
        return []
    found = materials.slides_for(out, key, stem)
    if found:
        return found
    decks = [m for m in materials.load_materials(out, key)
             if m.get("kind") == "slides" and not any(not l.get("auto") for l in m.get("links") or [])]
    if not decks or not transcript:
        return []
    chapters = [ch for ch in course_chapters(out, key) if ch["stem"] != stem]
    docs = lecture_docs(out, key, chapters)
    at = len(chapters) if not day else sum(1 for ch in chapters if ch["sort"] and ch["sort"] <= day)
    docs.insert(at, {"stem": stem, "text": transcript})
    with materials.locked(out, key):
        items = materials.load_materials(out, key)
        for m in items:
            if m["id"] not in {d["id"] for d in decks}:
                continue
            m["links"] = materials.suggest_links(materials.read_text(out, key, m), docs)
            found += [(m, l["pages"]) for l in m["links"] if l["lecture"] == stem]
        materials.save_materials(out, key, items)
    return found


def hold_for_offpeak(sleep=time.sleep, now=lambda: datetime.now(timezone.utc)):
    """--offpeak-only: DeepSeek costs half outside its peak hours, and a lecture takes several calls,
    so each call waits for the cheap hours rather than only the first: a job that runs into the
    peak stops there instead of paying double for the rest. The app shows the lines it prints."""
    import pricing
    waited = False
    while not pricing.is_offpeak(now()):
        until = pricing.next_offpeak(now())
        if not waited:
            print(f"waiting for the cheap hours until {until:%H:%M} UTC", flush=True)
            waited = True
        sleep(max(5.0, min(60.0, (until - now()).total_seconds())))
    if waited:
        print("cheap hours: carrying on", flush=True)
    return waited


def make_ask(args):
    """One way to ask the chosen model, whichever provider it belongs to."""
    which = provider_of(args.model, args.provider)
    who = PROVIDERS[which]
    ACTIVE_PROVIDER["name"] = which
    if which == "claude-code":
        if not claude_cli():
            sys.exit("Claude Code is not installed — run: irm https://claude.ai/install.ps1 | iex")
        print("using your Claude Code login (no API tokens)")
        if args.model and not claude_code_model(args.model) and not str(args.model).startswith("claude-code"):
            print(f"  {args.model} is not a Claude model — Claude Code will use its own default")
        room = min(args.max_tokens, who["max_out"], 64000 if "haiku" in str(args.model).lower() else who["max_out"])

        def ask(prompt, schema=None, label="page"):
            return settled(call_claude_code(args.model, prompt, schema, max_tokens=room, label=label), label)
        return ask

    from openai import OpenAI

    key_env = args.key_env or who["key_env"]
    key = os.environ.get(key_env)
    if not key:
        sys.exit(f"no {key_env} — paste it in the app, or put {key_env}=... in .env")
    # One automatic retry instead of the default two: a long page that times out would be paid for again.
    client = OpenAI(api_key=key, base_url=args.base_url or who["base"], max_retries=1)
    cheap_only = bool(getattr(args, "offpeak_only", False)) and which == "deepseek"

    def ask(prompt, schema=None, label="page"):
        if cheap_only:
            hold_for_offpeak()
        return settled(call(client, args.model, prompt, max_tokens=args.max_tokens,
                            json_mode=who["json_mode"], cap=who["max_out"], sampling=who.get("sampling", True),
                            label=label, expect=(schema or {}).get("required")), label)
    return ask


def settled(answer, label):
    """Only a lecture's page is judged by how far a cut-off reply got (whole_lecture); any other answer
    keeps what came, as before, without the marker."""
    if label != "page" and isinstance(answer, dict):
        answer.pop("_cut", None)
    return answer


KATEX = "https://cdn.jsdelivr.net/npm/katex@0.16.9/dist"
FONT_CSS = ("https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500;600;700"
            "&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400"
            "&family=JetBrains+Mono:wght@400;500&display=swap")


def vendor(out):
    """Copy KaTeX and the web fonts into the pages' own folder.

    Without this every formula on the site depends on two CDNs staying reachable;
    with it the pages render from their own files, offline included.
    """
    import urllib.request

    dest = out / "vendor"
    (dest / "fonts").mkdir(parents=True, exist_ok=True)

    def get(url, path, binary=True):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
        except Exception as e:
            raise RuntimeError(f"could not fetch {url.split('?')[0]} ({e}). "
                               "Vendoring needs to reach jsdelivr and Google Fonts once; "
                               "the pages keep using the CDNs until it succeeds.")
        path.write_bytes(data)
        return data

    print("fetching katex...")
    css = get(f"{KATEX}/katex.min.css", dest / "katex.min.css").decode("utf-8")
    get(f"{KATEX}/katex.min.js", dest / "katex.min.js")
    get(f"{KATEX}/contrib/auto-render.min.js", dest / "auto-render.min.js")

    # katex.min.css looks for fonts/*.woff2 next to itself
    faces = sorted(set(re.findall(r"url\(fonts/([\w.-]+\.(?:woff2|woff|ttf))\)", css)))
    want = [f for f in faces if f.endswith(".woff2")] or faces
    print(f"  {len(want)} katex font files")
    for name in want:
        get(f"{KATEX}/fonts/{name}", dest / "fonts" / name)
    css = re.sub(r",?\s*url\(fonts/[\w.-]+\.(?:woff|ttf)\)\s*format\((\"|')(?:woff|truetype)\1\)", "", css)
    (dest / "katex.min.css").write_text(css, encoding="utf-8")

    print("fetching fonts...")
    sheet = get(FONT_CSS, dest / "fonts.css").decode("utf-8")
    urls = sorted(set(re.findall(r"url\((https://fonts\.gstatic\.com/[^)]+)\)", sheet)))
    print(f"  {len(urls)} font files")
    for i, url in enumerate(urls):
        name = url.rsplit("/", 1)[-1].split("?")[0]
        if "." not in name:
            name = f"f{i}.woff2"
        get(url, dest / "fonts" / name)
        sheet = sheet.replace(url, f"fonts/{name}")
    (dest / "fonts.css").write_text(sheet, encoding="utf-8")

    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
    print(f"vendored {size // 1024} KB into {dest} — pages will use it automatically")


def local_assets(html, out):
    """Point a page at the vendored copies when they are there."""
    if not (out / "vendor" / "katex.min.css").exists():
        return html
    html = html.replace(f'<link rel="stylesheet" href="{KATEX}/katex.min.css">',
                        '<link rel="stylesheet" href="vendor/katex.min.css">')
    html = html.replace(f'<script src="{KATEX}/katex.min.js"></script>',
                        '<script src="vendor/katex.min.js"></script>')
    html = html.replace(f'<script src="{KATEX}/contrib/auto-render.min.js"></script>',
                        '<script src="vendor/auto-render.min.js"></script>')
    if (fonts := out / "vendor" / "fonts.css").exists():
        have = fonts.read_text(encoding="utf-8", errors="replace")

        def vendored(m):
            # only when every font family the page asks for was vendored (an older vendor/ may lack one)
            wanted = [f.split(":")[0].replace("+", " ") for f in re.findall(r"family=([^&\"]+)", m[0])]
            ok = all(f"'{f}'" in have or f'"{f}"' in have for f in wanted)
            return '<link rel="stylesheet" href="vendor/fonts.css">' if ok else m[0]
        html = re.sub(r'<link href="https://fonts\.googleapis\.com/css2[^"]*" rel="stylesheet">', vendored, html)
        if "fonts.googleapis.com" not in html:
            html = re.sub(r'<link rel="preconnect" href="https://fonts\.g[^"]*"[^>]*>', "", html)
    return html


def has_matlab(page):
    found = []

    def walk(v):
        if isinstance(v, dict):
            if v.get("type") == "code" and str(v.get("lang") or "").lower() in ("matlab", "octave"):
                found.append(1)
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(page.get("steps"))
    return bool(found)


_MLITE = {}


def mlite_payload():
    """mlite.py, compressed for the page (about a quarter of its size)."""
    import base64
    import zlib
    if "gz" not in _MLITE:
        # A Windows checkout has \r\n line endings; sending them would only make every page bigger.
        src = (Path(__file__).parent / "mlite.py").read_bytes().replace(b"\r\n", b"\n")
        _MLITE["gz"] = base64.b64encode(zlib.compress(src, 9)).decode("ascii")
    return _MLITE["gz"]


def render_page(page, out, stem):
    """Write one page's json and html and return the html path.

    Every page goes out through here, so every page carries its version.
    """
    template = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
    if "paper" in page:
        try:
            page["paper"] = normalize_paper(page["paper"], page)
        except Exception:
            page["paper"] = None
        if not page["paper"]:
            page.pop("paper")
    save_page_json(page, out / f"{stem}.json")
    template = template.replace("/*__UI_PACKS__*/null", json.dumps(UI_PACKS, ensure_ascii=False).replace("</", "<\\/"))
    if has_matlab(page):                         # the MATLAB interpreter only goes into pages that have MATLAB code
        template = template.replace('/*__MLITE__*/""', json.dumps(mlite_payload()))
    html = (template.replace("<html>", f'<html lang="{langcode(page.get("language")) or "fi"}">', 1)
                    .replace("__TITLE__", esc(page.get("title") or stem))
                    .replace("__DATA__", json.dumps(page, ensure_ascii=False).replace("</", "<\\/")))
    html = local_assets(html, out)
    return write_atomic(out / f"{stem}.html", html)


def list_courses(out):
    files = sorted((out / "courses").glob("*.json")) if (out / "courses").exists() else []
    if not files:
        return print("no course knowledge yet — it builds up as lectures are written")
    for f in files:
        d = load_course(out, f.stem)
        seen = {h for c in d.get("concepts") or [] if isinstance(c, dict)
                for h in (c.get("lectures") or []) if isinstance(h, str)}
        print(f"{d.get('course') or f.stem}: {len(d.get('concepts') or [])} concepts, "
              f"{len(d.get('threads') or [])} threads, {len(seen)} lectures, updated {d.get('updated', '?')}")


def refile(out, apply=False):
    """Which course every page is filed under by today's rules, and what that changes.

    Dry run by default. With apply the new course is written into the pages, and a knowledge base
    named after a lecture hall (courses/LS104.json) is moved aside: it mixes every course taught
    there, and the real courses rebuild theirs with --rebuild-course."""
    out = Path(out)
    fmap = load_folder_map(out)
    changes, unfiled = [], {}
    for f in sorted(out.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(d, dict) or not isinstance(d.get("steps"), list) or d.get("exam"):
            continue
        old, new = _text(d.get("courseKey")).strip(), page_course(out, d, fmap)
        if not new:
            folder = recording_info(d.get("id")).get("channel") or _text(d.get("group")) or "(no folder)"
            unfiled.setdefault(folder, []).append(f.stem)
        if new != old:
            changes.append((f, d, old, new))
    rooms = sorted(f for f in (out / "courses").glob("*.json") if is_room(f.stem)) if (out / "courses").exists() else []
    for f, d, old, new in changes:
        print(f"  {f.stem}: {old or '(none)'} -> {new or '(no course)'}")
    print(f"{len(changes)} page(s) would move" if not apply else f"{len(changes)} page(s) moved")
    for folder, stems in unfiled.items():
        print(f"  no course for {len(stems)} page(s) from folder \"{folder}\" — map it with:\n"
              f"      notes.py --map-folder \"{folder}\" <COURSE CODE> --out {out}")
    for kb in rooms:
        print(f"  courses/{kb.name} is named after a lecture hall" +
              (" — moved aside" if apply else " — --apply moves it aside"))
    if not apply:
        return print("nothing was changed; run again with --apply to save it")
    for f, d, old, new in changes:
        if new:
            d["courseKey"] = new
        else:
            d.pop("courseKey", None)
        save_page_json(d, f)           # only the course changes, so the page version stays the same
    for kb in rooms:
        os.replace(kb, kb.with_name(kb.name + ".room-bak"))
    write_index(out)
    codes = sorted({new for *_, new in changes if new})
    if codes:
        print("to rebuild what these courses know from their own lectures: " +
              "  ".join(f"notes.py --rebuild-course {c} --out {out}" for c in codes))


def rebuild_course(args, out, code):
    """Start a course's knowledge base over and fold its own lectures in again, oldest first.

    For a knowledge base that mixed two courses (they shared a lecture hall's code): the old file
    is kept as a .bak beside it, its name and hand-typed "uses" carry over."""
    out, code = Path(out), _text(code).strip()
    chapters = course_chapters(out, code)
    if not chapters:
        sys.exit(f"no lectures are filed under {code} — see `notes.py --refile --out {out}` first")
    f = course_file(out, code)
    old = load_course(out, code)
    if f.exists():
        bak = f.with_name(f"{f.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
        os.replace(f, bak)
        print(f"old knowledge base kept as {bak.name}")
    save_course(out, code, {**{k: old[k] for k in ("name", "uses") if old.get(k)},
                            "concepts": [], "threads": [], "pitfalls": [], "exam": []})
    print(f"rebuilding {code} from {len(chapters)} lecture(s), oldest first — one model call each")
    ask = make_ask(args)
    dargs = argparse.Namespace(course_key=code, course=None, group=None, write_in=getattr(args, "write_in", "auto"))
    for ch in chapters:
        try:
            page = json.loads((out / f"{ch['stem']}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"  {ch['stem']}: unreadable ({e}) — skipped")
            continue
        print(f"{ch['n']:02} {ch['title']}")
        guarded("course knowledge", digest_lecture, dargs, recording_info(page.get("id")), out, page, ch["href"], ask)
    write_index(out)


def scoped_course(known, hrefs):
    """The knowledge base cut to the lectures an exam covers: their concepts, threads that run through
    them, and the concepts they build on from earlier lectures, kept apart as background."""
    names = {h.lower() for h in hrefs} | {h.lower()[:-5] for h in hrefs if h.lower().endswith(".html")}
    def taught_in(c):
        return any(_text(x).strip().lower() in names or _text(x).strip().lower().removesuffix(".html") in names
                   for x in c.get("lectures") or [])
    concepts = [c for c in known.get("concepts") or [] if isinstance(c, dict)]
    inside = [c for c in concepts if taught_in(c)]
    wanted = {_norm_name(d) for c in inside for d in c.get("depends") or []}
    have = {_norm_name(c.get("name")) for c in inside}
    background = [{"name": c.get("name"), "what": c.get("what"), "formula": c.get("formula")}
                  for c in concepts if _norm_name(c.get("name")) in wanted - have]
    return {**{k: known[k] for k in ("name", "profile", "uses", "pitfalls", "exam") if known.get(k)},
            "concepts": inside, "background": background,
            "threads": [t for t in known.get("threads") or [] if isinstance(t, dict)]}


def course_basics(known):
    """How a course works, from its knowledge base without the concepts: for an exam written from the
    course's materials rather than from its lectures."""
    return {k: known[k] for k in ("name", "profile", "uses", "pitfalls", "exam") if known.get(k)}


def teaching_items(items):
    """The course's slide sets and notes in course order ("Luento 2" before "Luento 10")."""
    return sorted((m for m in items if m.get("kind") in ("slides", "other")),
                  key=lambda m: natural(_text(m.get("label")) or m["id"]))


def picked_decks(items, assessment):
    """[(item, [first, last] or None)]: the slide sets and notes chosen by hand for a välitentti."""
    by_id = {m["id"]: m for m in items}
    return [(by_id[d["id"]], d.get("pages") or None) for d in (assessment or {}).get("slides") or []
            if isinstance(d, dict) and d.get("id") in by_id and by_id[d["id"]].get("kind") in ("slides", "other")]


def exam_items(items, assessment=None, chosen=None):
    """Past exams and exercises for a revision: a välitentti's chosen ones (by default its past midterms),
    the whole course's chosen ones (by default all of them); newest first, as they are the best guide."""
    if assessment is not None:
        chosen = assessment.get("materials")          # None means its past midterms; a list means exactly those
        found = [m for m in items if m.get("kind") in ("exam", "exercise")
                 and (m["id"] in chosen if chosen is not None else m.get("midterm"))]
    else:
        found = [m for m in items if m.get("kind") in ("exam", "exercise") and (chosen is None or m["id"] in chosen)]
    return sorted(found, key=lambda m: _text(m.get("year")), reverse=True)


def sheet_items(items, chosen=None):
    """The cheat sheets a revision is built around: those chosen, or every one the course has."""
    return [m for m in items if m.get("kind") == "sheet" and (chosen is None or m["id"] in chosen)]


def deck_label(item, pages=None):
    return (_text(item.get("label")) or item["id"]) + (f" s. {pages[0]}–{pages[1]}" if pages else "")


def revision_scope(out, key, assessment=None, depth="normal"):
    """Everything a revision page or a practice exam is written from: what the exam covers (lectures, slide
    sets chosen by hand, or for a course without lectures its materials alone), the knowledge base cut to it,
    and the text of its slides and past exams. Exits when there is nothing to write from."""
    known = load_course(out, key)
    chapters = course_chapters(out, key)
    items = materials.load_materials(out, key)
    budget = DEPTHS[depth_of(depth)]["budget"]
    whole = materials.exam_settings(out, key) if assessment is None else {}
    picked = assessment.get("materials") if assessment is not None else whole.get("materials")
    exams = exam_items(items, assessment, picked)
    sheets = sheet_items(items, picked)
    r = {"known": known, "name": "", "label": "", "chosen": [], "decks": [], "lectures": "", "known_note": "",
         "source_rule": "", "transfer_rule": TRANSFER_LECTURES, "order_hint": ', using "depends"',
         "sources": "lectures", "linked": "", "sheets": sheets,
         "instructions": _text((assessment or whole).get("instructions")).strip(),
         "attachments": materials.attachments_text(out, key, (assessment or whole).get("attachments"))}
    if assessment is not None:
        name = _text(assessment.get("name")) or "Välitentti"
        chosen = [ch for ch in chapters if ch["stem"] in set(assessment.get("lectures") or [])]
        decks = picked_decks(items, assessment)
        if not chosen and not decks and not exams:
            sys.exit(f"{name}: choose the lectures or the slides it covers")
        label = materials.range_label([ch["n"] for ch in chosen]) if chosen else ""
        what = [f"lectures {label} of the course, listed below"] if chosen else []
        if decks:
            what.append("the course material listed below under THE COURSE MATERIALS IT COVERS")
        exam = f"{name} of {key}: " + (" and ".join(what) or "what its past exams below ask")
        if assessment.get("date"):
            exam += f", on {assessment['date']}"
        exam += ". Nothing beyond it is asked."
        if covers := _text(assessment.get("covers")).strip():
            exam += f" What it covers, as the course puts it: {covers}"
        r.update(name=name, label=label, chosen=chosen, decks=decks, exam=exam,
                 stem=f"exam-{slug(key)}-{assessment['id']}",
                 scope_rule=SCOPE_MIXED if chosen and decks else SCOPE_PART if chosen else
                            SCOPE_MATERIALS if decks else SCOPE_EXAMS)
        if chosen:
            r["kb"] = scoped_course(known, [ch["href"] for ch in chosen])
            summaries = []
            for ch in chosen:
                try:
                    page = json.loads((out / f"{ch['stem']}.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                summaries.append({"lecture": ch["n"], "file": ch["href"], "date": ch["date"], **lecture_summary(page)})
            r["lectures"] = ("\nTHE LECTURES IT COVERS (what each one taught)\n"
                             + json.dumps(summaries, ensure_ascii=False) + "\n")
            r["known_note"] = " (cut to these lectures; \"background\" is what they build on from earlier ones)"
            r["source_rule"] = SOURCE_MIXED if decks else ""
            stems, own = {ch["stem"] for ch in chosen}, {m["id"] for m, _ in decks}
            linked = [(m, l["pages"]) for m in items if m.get("kind") == "slides" and m["id"] not in own
                      for l in m.get("links") or [] if l.get("lecture") in stems]
            r["linked"] = materials.material_block(out, key, linked, budget=30000)
        else:
            r["kb"] = course_basics(known)
    else:
        lectured = bool(known.get("concepts"))
        # A course with lectures: its knowledge base, plus any slides no lecture was matched to (lectures that
        # weren't recorded). A course without lectures: every slide set and note it has.
        decks = [(m, None) for m in teaching_items(items) if not lectured or not m.get("links")]
        if not lectured and not decks and not exams and not sheets:
            sys.exit(f"nothing known about {key} yet — write some lectures, or add its slides and past exams")
        exam = f"The course exam of {key}: the whole course" + (f", on {whole['date']}" if whole.get("date") else "") + "."
        r.update(chosen=chapters if lectured else [], decks=decks, exam=exam,
                 stem="exam-" + slug(key), scope_rule=SCOPE_ALL, kb=known if lectured else course_basics(known),
                 source_rule=SOURCE_MIXED if lectured and decks else "")
    if not r["chosen"]:                               # known from its materials alone
        r.update(source_rule=SOURCE_MATERIALS, transfer_rule=TRANSFER_MATERIALS, sources="materials",
                 order_hint=", in the order the material builds up",
                 known_note=" (no lectures were recorded: the course is known from its material below)")
    r["decks_text"] = materials.material_block(out, key, r["decks"], budget=budget if not r["chosen"] else 30000)
    r["exams"] = materials.material_block(out, key, [(m, None) for m in exams], budget=40000)
    r["sheet_text"] = materials.material_block(out, key, [(m, None) for m in sheets], budget=12000) if sheets else ""
    return r


INSTRUCTIONS_BLOCK = """
WHAT THE STUDENT KNOWS ABOUT THIS EXAM (their own words, from the teacher or the course; follow it)
{text}
- A question or topic it says will be asked is certain: teach everything it needs, and include it, or one just like
  it, as a worked problem.
- The question types, format, points, allowed aids and emphasis it names decide what the page practises and how much.
- Where it disagrees with the course material on a fact, follow the material and say so on the page.
"""

SHEET_BLOCK = """
THE CHEAT SHEET THE STUDENT MAY TAKE TO THE EXAM (text from the PDF)
{text}
- Build the page around this sheet. Teach each formula in the sheet's own notation and say where on the sheet it
  is ("{label}, s. 1"), and practise finding and applying what is on it rather than memorising it.
- What the exam needs that is NOT on the sheet must be memorised: point it out where it comes up, and list it all
  in the recap under its own heading.
"""


ATTACHED_BLOCK = """
FILES THE STUDENT ATTACHED (their text, each under its file name: an exam's instructions, the teacher's notes on
what will be asked, an old exam or an example; follow them as you follow the student's own words above)
{text}
"""


def notes_block(r):
    """The student's instructions, the files attached to them and the cheat sheet, for right after THE EXAM in a prompt."""
    out = ""
    if r.get("instructions"):
        out += INSTRUCTIONS_BLOCK.format(text=r["instructions"])
    if r.get("attachments"):
        out += ATTACHED_BLOCK.format(text=r["attachments"])
    if r.get("sheet_text"):
        label = deck_label(r["sheets"][0]) if r.get("sheets") else "lunttilappu"
        out += SHEET_BLOCK.format(text=r["sheet_text"], label=label)
    return out


def scope_sections(r):
    """The material part of a revision or practice prompt: its slides, notes and past exams."""
    return {
        "notes": notes_block(r),
        "known": json.dumps(r["kb"], ensure_ascii=False) if r["kb"] else "(nothing beyond the material below)",
        "lectures": r["lectures"],
        "slides": (("\nTHE LECTURER'S SLIDES FOR THESE LECTURES (text from the PDFs)\n" + r["linked"] + "\n")
                   if r["linked"] else "")
                  + (("\nTHE COURSE MATERIALS IT COVERS (slides and notes, text from the PDFs)\n" + r["decks_text"] + "\n")
                     if r["decks_text"] else ""),
        "exams": ("\nPAST EXAMS AND EXERCISES OF THIS COURSE (text from the PDFs)\n" + r["exams"] + "\n")
                 if r["exams"] else "",
    }


def revision_lang_rule(lang):
    return (language_rule(lang) if lang in WRITE_LANGS else
            "- Write in the language the course is taught in (its lectures, or its slides when it has no lectures); "
            "never translate. Every visible string, including the ui strings, in that language.")


def page_scope(assessment, r):
    """The page's "scope": the välitentti it was written for and what that covers."""
    scope = {"id": assessment["id"], "name": r["name"], "label": r["label"], "date": _text(assessment.get("date")),
             "lectures": [ch["stem"] for ch in r["chosen"]]}
    if r["decks"]:
        scope["parts"] = ", ".join(deck_label(m, p) for m, p in r["decks"])[:160]
    return scope


def finish_course_page(page, key, known, lang):
    """What every revision and practice page gets once written: its interface strings, language and course."""
    guarded("ui strings", fix_ui, page)
    pin_language(page, lang)
    page["course"] = page.get("course") or known.get("name") or key
    page["group"] = known.get("name") or key
    page["exam"] = True
    page["courseKey"], page["courseKeySet"] = key, True    # the course it was built for, not a guess
    page.pop("video", None)
    return page


def build_revision(args, out, ask, key, assessment=None):
    """A revision page for a course's exam, or for one välitentti (assessment: its entry in
    assessments.json). Writes exam-<course>.html or exam-<course>-<id>.html with a printable summary.
    How far it goes (short, normal, deep) is the välitentti's own, or --depth for the whole course."""
    depth = depth_of((assessment or {}).get("depth") or getattr(args, "depth", None))
    size = DEPTHS[depth]
    r = revision_scope(out, key, assessment, depth)
    lang = getattr(args, "write_in", "auto")
    stem = r["stem"]
    REPLY.update(dir=Path(out) / "raw", name=stem)   # kept like a lecture's replies
    print(f"writing revision for {key}{' · ' + r['name'] if r['name'] else ''} ({size['label'].lower()}) from "
          + (f"{len(r['kb'].get('concepts') or [])} concepts" if r["kb"].get("concepts") else "its materials")
          + (f", lectures {r['label']}" if r["label"] else "") + (", with slides" if r["linked"] or r["decks_text"] else "")
          + (", with past exams" if r["exams"] else "") + "...")
    page = ask(REVISION_PROMPT.format(
        schema=schema_text(SCHEMA),
        exam=r["exam"], course=key,
        lang_rule=revision_lang_rule(lang),
        ui=json.dumps(UI_DEFAULT, ensure_ascii=False, indent=1),
        scope_rule=r["scope_rule"],
        source_rule=r["source_rule"],
        depth_rule=size["rule"],
        order_hint=r["order_hint"],
        lessons=size["part"] if assessment is not None else size["whole"],
        sections=size["sections"],
        transfer_rule=r["transfer_rule"],
        checks=size["checks"],
        problem_rule=(PROBLEMS_PAST.format(past=size["past"], extra=size["extra"], figures=size["figures"])
                      if r["exams"] else PROBLEMS_NEW.format(new=size["new"], figures=size["figures"])),
        sources=r["sources"],
        figure_guide=FIGURE_GUIDE,
        known_note=r["known_note"],
        **scope_sections(r),
    ), SCHEMA, label="exam")
    save_raw(out, stem, page)
    page = normalize_page(page, f"{key} · kertaus")
    # Its own saved answers: the whole-course exam keeps the id it always had, a midterm gets its own.
    page["id"] = stem if assessment is not None else f"exam-{key}"
    finish_course_page(page, key, r["known"], lang)
    page["depth"] = depth
    if assessment is not None:
        page["scope"] = page_scope(assessment, r)
    guarded("focus check", check_focus, page)
    guarded("answer spread", spread_answers, page, seed=stem)
    if sheet := guarded("summary", make_sheet, page, r["exam"], ask, depth):
        page["sheet"] = sheet
    if not args.no_translate:
        guarded("translation", add_translations, page, ask)
    save_page_json(page, out / f"{stem}.json")
    path = render_page(page, out, stem)
    if assessment is not None:
        versions = {}
        for ch in r["chosen"]:
            try:
                versions[ch["stem"]] = page_version(json.loads((out / f"{ch['stem']}.json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        for m, p in r["decks"]:                     # a slide set that was dropped or whose pages changed shows up too
            versions[f"m:{m['id']}"] = f"{p[0]}-{p[1]}" if p else "all"
        materials.mark_built(out, key, assessment["id"], path.name, versions)
    write_index(out)
    checks = sum(s.get("kind") == "check" for s in page["steps"])
    problems = sum(s.get("kind") == "problem" for s in page["steps"])
    print(f"page: {path.name}")
    print(f"{path}  -  {len(page['steps'])} steps, {checks} questions, {problems} problems"
          + (", summary" if page.get("sheet") else ""))
    return path


def make_sheet(page, exam, ask, depth="normal"):
    """The printable summary of a finished revision page (one more, small call)."""
    size = DEPTHS[depth_of(depth)]
    print("writing the summary...")
    reply = ask(SHEET_PROMPT.format(schema=schema_text(SHEET_SCHEMA), exam=exam, pages=size["sheet"],
                                    concepts=size["concepts"], checklist=size["checklist"], practice=size["practice"],
                                    language=page.get("language") or "the page's language",
                                    page=json.dumps(paper_view(page), ensure_ascii=False)), SHEET_SCHEMA, label="sheet")
    return normalize_sheet(reply)


# ---------- practice exams ----------

# What past exams, exercises and what's known of the course say about the kinds of question it asks.
TYPE_SIGNS = {
    "mcq": r"monivalin|multiple[- ]choice|valitse (?:oikea|yksi|kaikki)|rastita|choose (?:the|one)|select (?:the|one)",
    "truefalse": r"oikein\s*/\s*väärin|oikein vai väärin|tosi\s*/\s*epätosi|true\s*/\s*false|true or false|väittämä",
    "calc": r"\blaske|\bcalculate|\bcompute|\bmääritä|\bdetermine|\bratkaise|\bsolve|\bevaluate",
    "derive": r"\bjohda|\bderive|\btodista|\bprove|\bosoita|\bshow that",
    "explain": r"\bselitä|\bkuvaile|\bvertaa|\bvertaile|\bexplain|\bdescribe|\bcompare|\bessee|\bessay|\bpohdi|\bdiscuss",
    "figure": r"\bkuva(?:ssa|an|aaja\w*|ajasta)?\b|\bfigure\b|\bplot\b|\bgraph\b|\bpiirrä|\bsketch\b|\bdraw\b",
}
# ...and which programming language it uses
CODE_SIGNS = {
    "matlab": r"\bmatlab\b|\bgrader\b|\boctave\b|\bsimulink\b|\bfunction\s*\[[^\]\n]*\]\s*=",
    "python": r"\bpython\b|\bnumpy\b|\bnp\.\w+\(|\bdef\s+\w+\s*\(|\bjupyter\b|\bpandas\b|\bsklearn\b|scikit-learn|"
              r"\bmatplotlib\b",
    "r": r"\br-kieli|\brstudio\b|\bggplot|\bdata\.frame\b|<-\s*c\(",
    "julia": r"\bjulia\b",
    "c": r"\bc-kieli|\bc language\b|#include\s*<stdio",
    "cpp": r"\bc\+\+|#include\s*<iostream|\bstd::",
    "java": r"\bjava\b(?!script)|public\s+static\s+void\s+main",
    "javascript": r"\bjavascript\b|\bnode\.js\b|\bconsole\.log\(",
    "sql": r"\bsql\b|\bselect\s+[\w*,.\s]+\s+from\s+\w",
}
CODE_ALIAS = {"m": "matlab", "octave": "matlab", "py": "python", "python3": "python", "ipython": "python",
              "c++": "cpp", "js": "javascript", "node": "javascript", "mysql": "sql", "postgresql": "sql"}


def code_blocks(x):
    """Every code block (its language) anywhere in a step: lesson blocks, figures, problems' working."""
    if isinstance(x, dict):
        if x.get("type") == "code" and x.get("code"):
            yield _text(x.get("lang")).strip().lower()
        for v in x.values():
            yield from code_blocks(v)
    elif isinstance(x, list):
        for v in x:
            yield from code_blocks(v)


def question_types(out, key):
    """The kinds of question a practice exam of the course can be made of, [{id, label, why, suggested}].
    Every written kind is offered; a programming one only in a language the course is seen to work in (its
    profile, what it was said to use, its lectures' code, its exercises, its past exams), so a signal
    processing course that works in MATLAB Grader gets MATLAB tasks and never Python. Suggested (ticked to
    begin with): what its past exams ask, or multiple choice and calculations when there are none."""
    from collections import Counter

    known = load_course(out, key)
    prof = known.get("profile") if isinstance(known.get("profile"), dict) else {}
    items = materials.load_materials(out, key)
    text = lambda kind: " ".join(materials.excerpt(out, key, m, budget=30000)
                                 for m in items if m.get("kind") == kind).lower()
    exam_text, work_text = text("exam"), text("exercise")
    said = " ".join([_text(known.get("uses")), _text(prof.get("programming")), _text(prof.get("work")),
                     " ".join(_text(x) for x in prof.get("libraries") or []),
                     " ".join(_text(x) for x in known.get("exam") or [])]).lower()
    lectured = Counter()
    for f, d in read_pages(out):
        if d.get("exam") or page_key(d) != key:
            continue
        for lang in code_blocks(d.get("steps")):
            lang = CODE_ALIAS.get(lang, lang)
            if lang in CODE_LANGS:
                lectured[lang] += 1
    found = []
    for tid, (label, _) in QUESTION_TYPES.items():
        in_exams = bool(exam_text and re.search(TYPE_SIGNS[tid], exam_text))
        in_said = bool(re.search(TYPE_SIGNS[tid], said))
        found.append({"id": tid, "label": label, "why": "vanhoissa tenteissä" if in_exams else
                      "kurssin tiedoissa" if in_said else "", "suggested": in_exams or in_said})
    if not any(t["suggested"] for t in found):       # nothing to go by, so what most exams have
        for t in found:
            t["suggested"] = t["id"] in (("mcq", "calc") if not exam_text else ("calc",))
    grader = "grader" in " ".join((said, work_text, exam_text))
    # A language the course's own words, exercises or exams name. The lecture pages' code is written by
    # the model, so it only counts when nothing else says what the course programs in.
    seen = {}
    for lang in CODE_LANGS:
        sign = CODE_SIGNS[lang]
        seen[lang] = {"said": bool(re.search(sign, said)), "work": bool(work_text and re.search(sign, work_text)),
                      "exams": bool(exam_text and re.search(sign, exam_text)), "lectures": lectured[lang]}
    strong = [l for l, e in seen.items() if e["said"] or e["work"] or e["exams"]]
    offered = strong or [l for l, e in seen.items() if e["lectures"] >= 2]
    for lang in offered:
        e, name = seen[lang], CODE_LANGS[lang]
        where = (["kurssin tiedoissa"] if e["said"] else []) + \
                ([f"luennoilla {e['lectures']} koodiesimerkkiä"] if e["lectures"] else []) + \
                (["harjoituksissa"] if e["work"] else []) + (["vanhoissa tenteissä"] if e["exams"] else [])
        g = lang == "matlab" and grader
        found.append({"id": f"code:{lang}", "label": "MATLAB Grader -tehtävät" if g else f"{name}-ohjelmointi",
                      "why": ", ".join(where), "suggested": lang in strong, "grader": g})
    return found


def practice_rules(chosen, offered):
    """(labels, prompt lines) for the kinds of question chosen for a practice exam."""
    offered = {t["id"]: t for t in offered}
    labels, rules = [], []
    for tid in chosen or []:
        if tid in QUESTION_TYPES:
            labels.append(QUESTION_TYPES[tid][0])
            rules.append(QUESTION_TYPES[tid][1])
        elif tid.startswith("code:") and (lang := tid[5:]) in CODE_LANGS:
            t, name = offered.get(tid) or {}, CODE_LANGS[lang]
            labels.append(t.get("label") or f"{name}-ohjelmointi")
            if t.get("grader"):
                rules.append("MATLAB Grader programming tasks: the statement gives the function to write with its exact "
                             "signature (inputs and outputs, their sizes and units), what the tests will check, and a "
                             "sample call with its expected result; the solution is a complete reference function in "
                             "MATLAB, vectorised where the course is, then the sample call and what it prints")
            else:
                rules.append(f"{name} programming tasks: the statement gives the function or program to write, its "
                             f"inputs and outputs and a sample run; the solution is a complete program in {name} with "
                             "the libraries the course uses, then what it prints")
    if not rules:                                     # nothing usable was chosen, so an ordinary written exam
        return practice_rules(["mcq", "calc"], offered)
    return labels, rules


def build_practice(args, out, ask, key, item):
    """A practice exam (practice.json entry): questions of the kinds chosen, for the whole course or for one
    välitentti, marked against model solutions. Writes exam-<course>-<id>.html."""
    assessment = None
    if item.get("scope"):
        assessment = next((a for a in materials.load_assessments(out, key) if a["id"] == item["scope"]), None)
        if assessment is None:
            sys.exit(f"{key} has no välitentti {item['scope']!r} any more — choose what the practice exam is for")
    r = revision_scope(out, key, assessment, "normal")
    own = _text(item.get("instructions")).strip()
    r["instructions"] = "\n\n".join(x for x in (own, r["instructions"]) if x)
    r["attachments"] = "\n\n".join(x for x in (materials.attachments_text(out, key, item.get("attachments")),
                                               r["attachments"]) if x)
    labels, rules = practice_rules(item.get("types"), question_types(out, key))
    length = item.get("length") if item.get("length") in PRACTICE_LENGTHS else "normal"
    lang = getattr(args, "write_in", "auto")
    name = _text(item.get("name")) or "Harjoituskoe"
    stem = f"exam-{slug(key)}-{item['id']}"
    REPLY.update(dir=Path(out) / "raw", name=stem)
    print(f"writing practice exam for {key}{' · ' + r['name'] if r['name'] else ''}: " + ", ".join(labels).lower()
          + f" ({PRACTICE_LENGTHS[length][0].lower()})...")
    page = ask(PRACTICE_PROMPT.format(
        schema=schema_text(SCHEMA),
        exam=r["exam"], course=key,
        lang_rule=revision_lang_rule(lang),
        ui=json.dumps(UI_DEFAULT, ensure_ascii=False, indent=1),
        scope_rule=r["scope_rule"],
        source_rule=r["source_rule"],
        length_rule=PRACTICE_LENGTHS[length][1],
        types="\n".join(f"  - {x}" for x in rules),
        figure_guide=FIGURE_GUIDE,
        known_note=r["known_note"],
        **scope_sections(r),
    ), SCHEMA, label="practice")
    save_raw(out, stem, page)
    page = normalize_page(page, f"{key} · {name}")
    page["id"] = stem
    finish_course_page(page, key, r["known"], lang)
    page["practice"] = {"id": item["id"], "name": name, "of": r["name"], "types": labels,
                        "length": PRACTICE_LENGTHS[length][0]}
    if assessment is not None:
        page["scope"] = page_scope(assessment, r)
    guarded("answer spread", spread_answers, page, seed=stem)
    if not args.no_translate:
        guarded("translation", add_translations, page, ask)
    save_page_json(page, out / f"{stem}.json")
    path = render_page(page, out, stem)
    materials.mark_practice_built(out, key, item["id"], path.name)
    write_index(out)
    checks = sum(s.get("kind") == "check" for s in page["steps"])
    problems = sum(s.get("kind") == "problem" for s in page["steps"])
    print(f"page: {path.name}")
    print(f"{path}  -  {checks} multiple-choice questions, {problems} written ones")
    return path


def practice_from_args(args, out, key):
    """The practice exam a command line asks for: --practice ID (saved in the app), or --practice new with
    --types mcq,calc,code:matlab [--length short|normal|long] [--assessment ID]."""
    saved = next((p for p in materials.load_practice(out, key) if p["id"] == args.practice), None)
    types = [t for t in str(getattr(args, "types", "") or "").split(",") if t.strip()]
    if saved and not types:
        return saved
    if not types:
        sys.exit(f"{key} has no practice exam {args.practice!r} — make one with --practice new --types mcq,calc")
    return materials.upsert_practice(out, key, {"id": saved["id"] if saved else None, "types": types,
                                                "length": getattr(args, "length", None) or "normal",
                                                "scope": getattr(args, "assessment", None) or ""})


def normalize_sheet(sheet):
    """The summary in the shape the page draws; every list may arrive as anything."""
    if not isinstance(sheet, dict):
        return None
    def rows(k, fields):
        v = sheet.get(k)
        out = []
        for x in v if isinstance(v, list) else []:
            if isinstance(x, str):
                x = {fields[0]: x}
            if not isinstance(x, dict):
                continue
            row = {f: _text(x.get(f)).strip() for f in fields if x.get(f) is not None and _text(x.get(f)).strip()}
            if row.get(fields[0]):
                out.append(row)
        return out
    out = {"formulas": rows("formulas", ("tex", "what", "lecture")), "concepts": rows("concepts", ("name", "what")),
           "checklist": rows("checklist", ("text",)), "pitfalls": rows("pitfalls", ("text",)),
           "practice": rows("practice", ("title", "answer", "source", "points"))}
    raw = [x for x in sheet.get("practice") or [] if isinstance(x, dict)] if isinstance(sheet.get("practice"), list) else []
    by_title = {_text(x.get("title")).strip(): x for x in raw}
    for pr in out["practice"]:
        steps = (by_title.get(pr["title"]) or {}).get("solution")
        steps = [_text(x).strip() for x in steps if _text(x).strip()] if isinstance(steps, list) else []
        if steps:
            pr["solution"] = steps[:12]
        try:
            pts = float(pr["points"])
            pr["points"] = int(pts) if pts.is_integer() else pts
        except (KeyError, TypeError, ValueError):
            pr.pop("points", None)
    return out if any(out.values()) else None


def assessment_from_args(args, out, key):
    """The välitentti a command line asks for: --assessment ID, or --lectures 1-6 [--name] [--date]
    (which creates or updates it in the course's assessments.json). None for the whole-course exam."""
    if getattr(args, "assessment", None):
        found = next((a for a in materials.load_assessments(out, key) if a["id"] == args.assessment), None)
        if not found:
            sys.exit(f"{key} has no välitentti {args.assessment!r} — see `notes.py --materials {key}`")
        return found
    if not getattr(args, "lectures", None):
        return None
    chapters = course_chapters(out, key)
    try:
        wanted = materials.parse_range(args.lectures, len(chapters))
    except ValueError as e:
        sys.exit(f"error: {e}")
    if not wanted:
        sys.exit(f"{key} has {len(chapters)} lectures — {args.lectures} names none of them")
    stems = [ch["stem"] for ch in chapters if ch["n"] in wanted]
    same = next((a for a in materials.load_assessments(out, key)
                 if (args.name and a.get("name") == args.name) or a.get("lectures") == stems), None)
    return materials.upsert_assessment(out, key, {"id": same["id"] if same else None, "name": args.name,
                                                  "lectures": stems, "date": getattr(args, "date", None) or ""})


def materials_cli(args, out):
    """--materials, --add-material and --link-slides."""
    if args.add_material:
        code, file = args.add_material
        key = course_key(code) or code
        try:
            item, fresh = materials.add_pdf(out, key, Path(file).read_bytes(), Path(file).name)
        except (OSError, ValueError) as e:
            sys.exit(f"error: {e}")
        if args.kind:
            item = materials.update_item(out, key, item["id"], kind=args.kind)
        if item["kind"] == "slides":
            materials.relink(out, key, lecture_docs(out, key), only={item["id"]})
        print(f"{'added' if fresh else 'already there'}: {item['id']} {item['label']} "
              f"({materials.KIND_TEXT[item['kind']]}, {item['pages']} pages, {item['text_pages']} with text)")
    key = course_key(args.materials or args.link_slides or args.add_material[0]) or \
        (args.materials or args.link_slides or args.add_material[0])
    if args.link_slides:
        changed = materials.relink(out, key, lecture_docs(out, key))
        print(f"suggested links for {len(changed)} slide deck(s)")
    chapters = {ch["stem"]: ch for ch in course_chapters(out, key)}
    items = materials.load_materials(out, key)
    print(f"{key}: {len(items)} material(s)")
    for m in items:
        print(f"  {m['id']}  {materials.KIND_TEXT.get(m.get('kind'), '?'):12} {m.get('label')}"
              f"  ({m.get('pages')} s.{', ' + m['year'] if m.get('year') else ''}{', välikoe' if m.get('midterm') else ''})")
        for l in m.get("links") or []:
            ch = chapters.get(l["lecture"], {})
            print(f"      s. {l['pages'][0]}-{l['pages'][1]} -> {ch.get('n', '?'):>2} {ch.get('title', l['lecture'])}"
                  + (" (ehdotus)" if l.get("auto") else ""))
    for a in materials.load_assessments(out, key):
        nums = [chapters[s]["n"] for s in a.get("lectures") or [] if s in chapters]
        print(f"  {a['id']}  {a.get('name')}: luennot {materials.range_label(nums)}"
              + (f", {a['date']}" if a.get("date") else "") + (f" -> {a['page']}" if a.get("page") else ""))


def build_exam(args, out, ask):
    key = course_key(args.exam) or args.exam
    said = getattr(args, "instructions", None)
    if getattr(args, "practice", None):
        item = practice_from_args(args, out, key)
        if said is not None:                          # kept with the practice exam for the next time it's written too
            item = materials.upsert_practice(out, key, {"id": item["id"], "instructions": said})
        return build_practice(args, out, ask, key, item)
    assessment = assessment_from_args(args, out, key)
    if said is not None:
        if assessment is not None:
            assessment = materials.upsert_assessment(out, key, {"id": assessment["id"], "instructions": said})
        else:
            materials.save_exam_settings(out, key, {"instructions": said})
    return build_revision(args, out, ask, key, assessment)


def read_pages(out):
    """Every page json in the folder as (file, data), skipping any that can't be read.

    Each lecture's "courseKey" is worked out again by today's rules (page_course): a page filed
    under a room code by an older version, or one whose folder has since been mapped, lands in
    the right course without being rewritten."""
    found = []
    fmap = load_folder_map(out)
    for f in sorted(Path(out).glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            print(f"  {f.name}: unreadable ({e}) — skipped")
            continue
        if isinstance(d, dict) and isinstance(d.get("steps"), list):
            if not d.get("exam"):
                if key := page_course(out, d, fmap):
                    d["courseKey"] = key
                else:
                    d.pop("courseKey", None)
            found.append((f, d))
    return found


def recording_info(rid):
    """transcribe.py's info.json for a Panopto id, or {}."""
    try:
        f = HOME / "runs" / str(rid or "") / "info.json"
        return json.loads(f.read_text(encoding="utf-8")) if rid and f.exists() else {}
    except (OSError, ValueError):
        return {}


def page_key(d):
    """The course a written page is filed under."""
    if d.get("courseKeySet"):
        return _text(d.get("courseKey")).strip()
    return resolve_course(d.get("courseKey"), d.get("group"), d.get("course"))


VISUAL_BLOCKS = {"figure", "demo", "table", "code"}


def _has_visual(st):
    """A step whose question shows something besides words: a figure, a demo, a table, a program."""
    for k in ("blocks", "statement"):
        for b in st.get(k) or []:
            if isinstance(b, dict) and b.get("type") in VISUAL_BLOCKS:
                return True
    return False


def build_review(out, key):
    """Collect a course's questions into one page. Which ones it shows is decided in the
    browser from the answers each lecture already stored, so this costs no API call."""
    items = []
    for f, d in read_pages(out):
        if d.get("exam") or page_key(d) != key:
            continue
        href = f.with_suffix(".html").name
        version = d.get("version") or page_version(d)
        base = {"lecture": _text(d.get("title")) or f.stem, "id": _text(d.get("id")), "href": href,
                "version": version}
        for i, st in enumerate(d["steps"]):
            if not isinstance(st, dict):
                continue
            # A question about a figure, a demo, a table or code: this page only shows text, so it links to the
            # question in its lecture instead of asking about a picture that isn't there.
            seen = {"visual": True} if _has_visual(st) else {}
            if st.get("kind") == "check" and isinstance(st.get("options"), list) and st["options"]:
                options = [o if isinstance(o, dict) else {"text": _text(o)} for o in st["options"]]
                correct = st.get("correct")
                if isinstance(correct, bool) or not isinstance(correct, int) or not 0 <= correct < len(options):
                    continue
                items.append({**base, **seen, "step": i, "kind": "check", "q": _text(st.get("title")),
                              "prompt": _text(st.get("prompt")), "options": options, "correct": correct,
                              "right": _text(st.get("right")), "start": st.get("start")})
            elif st.get("kind") == "recall":
                items.append({**base, **seen, "step": i, "kind": "recall", "q": _text(st.get("title")),
                              "answer": _text(st.get("answer")), "start": st.get("start")})
            elif st.get("kind") == "problem" and st.get("statement") and st.get("solution"):
                q = " ".join(x for x in (_text(st.get("title")), blocks_text(st.get("statement"))) if x)
                items.append({**base, **seen, "step": i, "kind": "problem", "q": q, "source": _text(st.get("source")),
                              "answer": blocks_text(st.get("solution")), "start": st.get("start")})
            elif st.get("kind") == "calc" and _number(st.get("result")) is not None:
                q = " ".join(x for x in (_text(st.get("title")), blocks_text(st.get("blocks")),
                                         _text(st.get("question"))) if x)
                result = f"{st['result']} {_text(st.get('unit'))}".strip()
                working = " ".join(_text(w) for w in st.get("working") or [] if _text(w))
                items.append({**base, **seen, "step": i, "kind": "calc", "q": q,
                              "answer": f"{result}. {working}".strip() if working else result,
                              "start": st.get("start")})
    if not items:
        return None, 0
    number = {ch["stem"]: ch["n"] for ch in course_chapters(out, key)}
    ranges = []
    for a in materials.load_assessments(out, key):
        stems = [st for st in a.get("lectures") or [] if st in number]
        if stems:
            ranges.append({"name": _text(a.get("name")) or a["id"], "hrefs": [f"{st}.html" for st in stems],
                           "label": materials.range_label([number[st] for st in stems])})
    html = local_assets(REVIEW_TEMPLATE
            .replace("__COURSE__", esc(key))
            .replace("__RANGES__", json.dumps(ranges, ensure_ascii=False).replace("</", "<\\/"))
            .replace("__DATA__", json.dumps(items, ensure_ascii=False).replace("</", "<\\/")), out)
    path = write_atomic(out / f"review-{slug(key)}.html", html)
    return path, len(items)


def respread_all(out, respread=True):
    """Rebuild every page already written from its saved JSON, without touching the API:
    picks up a new page.html, and with respread also reshuffles the right-answer positions."""
    pages = read_pages(out)
    if not pages:
        return print(f"no pages in {out}")
    for f, page in pages:
        print(f.stem + ":")
        try:
            page = normalize_page(page, f.stem)
            if respread:
                spread_answers(page, seed=page.get("id") or f.stem)
            render_page(page, out, f.stem)
        except Exception as e:
            print(f"  skipped: {e}")
    write_index(out)
    print(f"rebuilt {len(pages)} pages")


def site_stamp():
    """A fingerprint of the code that draws the pages and the library."""
    here = Path(__file__).parent
    h = hashlib.sha1()
    for name in ("page.html", "notes.py", "materials.py", "mlite.py"):
        try:
            h.update((here / name).read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:16]


def refresh_site(out):
    """Rebuild every page and the library from their saved JSON when the code that draws them has changed
    since they were last drawn (an update brought a new layout). No model call. True when it rebuilt."""
    out = Path(out)
    stamp, want = out / ".site-version", site_stamp()
    try:
        if stamp.read_text(encoding="utf-8").strip() == want:
            return False
    except OSError:
        pass
    if any(f for f in out.glob("*.json") if not f.name.startswith(".") and f.name != "library.json"):
        respread_all(out, respread=False)
    write_atomic(stamp, want)
    return True


def _lecture_href(h):
    """A concept's lecture reference as a safe relative link to the page, or None."""
    h = _text(h).strip().split("#")[0].split("/")[-1].split("\\")[-1]
    if not re.fullmatch(r"[\w.-]+", h) or h.startswith("."):
        return None
    stem = re.sub(r"\.(html?|json)$", "", h, flags=re.I)
    return stem + ".html" if stem else None


def build_glossary(out, key, course, titles):
    """One searchable page of everything a course has taught: lectures/glossary-<key>.html."""
    concepts = [c for c in course.get("concepts") or [] if isinstance(c, dict) and _text(c.get("name")).strip()]
    if not concepts:
        return None
    ids, used = {}, set()
    for c in concepts:
        base = "c-" + slug(_text(c["name"]))
        cid, n = base, 2
        while cid in used:
            cid, n = f"{base}-{n}", n + 1
        used.add(cid)
        c["_id"] = cid
        ids.setdefault(_norm_name(c["name"]), cid)
    cards = []
    for c in concepts:
        name, what, formula = _text(c["name"]).strip(), _text(c.get("what")).strip(), _text(c.get("formula")).strip()
        deps = [_text(x).strip() for x in (c.get("depends") or []) if _text(x).strip()] \
            if isinstance(c.get("depends"), list) else []
        links = []
        for h in (c.get("lectures") if isinstance(c.get("lectures"), list) else []):
            href = _lecture_href(h)
            if href and href in titles and href not in [x[0] for x in links]:   # only pages that exist
                links.append((href, titles.get(href) or href[:-5]))
        chips = []
        for dname in deps:
            target = ids.get(_norm_name(dname))
            chips.append(('<a class="dep" href="#' + esc(target) + '">' + esc(dname) + '</a>') if target
                         else ('<span class="dep off" title="ei tässä listassa" data-t-title="notListed">' + esc(dname) + '</span>'))
        find = " ".join([name, what, formula] + deps + [t for _, t in links]).lower()
        cards.append(
            '<article class="c" id="' + esc(c["_id"]) + '" data-find="' + esc(find) + '">'
            + '<h2>' + esc(name) + '</h2>'
            + ('<p class="what">' + esc(what) + '</p>' if what else '')
            + ('<div class="tex" data-tex="' + esc(formula) + '">' + esc(formula) + '</div>' if formula else '')
            + ('<div class="row"><span class="lab" data-t="inLectures">Luennoilla</span>'
               + "".join('<a class="lec" href="' + esc(h) + '">' + esc(t) + '</a>' for h, t in links)
               + '</div>' if links else '')
            + ('<div class="row"><span class="lab" data-t="buildsOn">Pohjana</span>' + "".join(chips) + '</div>' if chips else '')
            + '</article>')
        c.pop("_id", None)
    name = _text(course.get("name")).strip()
    lead_attr, lead = (site_str("glossLeadDate", n=len(concepts), date=course["updated"]) if course.get("updated")
                       else site_str("glossLead", n=len(concepts)))
    html = (GLOSSARY_TEMPLATE.replace("__COURSE__", esc(key))
            .replace("__NAME__", esc(name if name and name.upper() != key.upper() else ""))
            .replace("__LEADATTR__", lead_attr).replace("__LEAD__", lead)
            .replace("__CARDS__", "\n".join(cards)))
    return write_atomic(out / f"glossary-{slug(key)}.html", local_assets(html, out))


def write_index(out):
    """The library page, plus each course's review and glossary pages. Returns the lecture count."""
    pages = []
    for f, d in read_pages(out):
        steps = [s for s in d["steps"] if isinstance(s, dict)]
        pages.append({
            "group": _text(d.get("group")) or course_key(_text(d.get("course"))),
            "ckey": _text(d.get("courseKey")),
            "i18n": d.get("i18n") if isinstance(d.get("i18n"), dict) else {},
            "course": _text(d.get("course")),
            "title": _text(d.get("title")) or f.stem,
            "subtitle": _text(d.get("subtitle")),
            "date": _text(d.get("date")),
            "sort": lecture_sort_date(d, f.stem),
            "pkey": page_key(d),
            "steps": len(steps),
            "questions": sum(s.get("kind") == "check" for s in steps),
            "sections": [_text(s["section"]) for s in steps if s.get("section")],
            "id": _text(d.get("id")),
            "version": _text(d.get("version")) or page_version(d),
            "exam": bool(d.get("exam")),
            "scope": d.get("scope") if isinstance(d.get("scope"), dict) else None,
            "practice": d.get("practice") if isinstance(d.get("practice"), dict) else None,
            "href": f.with_suffix(".html").name,
        })
        named, written = date_from_name(f.stem), date_from_text(d.get("date"))
        if named and written and named != written:
            print(f"  {f.stem}: page says {written}, recording title says {named} — using {named}")
        wanted = weekday_in_name(f.stem)
        if named and wanted is not None and date.fromisoformat(named).weekday() != wanted:
            print(f"  {f.stem}: {named} is a {date.fromisoformat(named):%A} — check this one by hand")

    labels = {}
    for p in pages:
        raw = (p["group"] or p["course"] or "").strip()
        p["key"] = p["pkey"] or "Muut"          # the same answer page_key gives the review page
        if p["key"] != "Muut" and len(raw) > len(labels.get(p["key"], "")):
            labels[p["key"]] = raw

    keys = {p["key"] for p in pages if p["key"] != "Muut"}
    for key in keys:
        guarded(f"review for {key}", build_review, out, key)
    reviews = {f.stem.replace("review-", ""): f.name for f in out.glob("review-*.html")}

    titles = {p["href"]: p["title"] for p in pages}
    glossaries = {}
    for f in sorted((out / "courses").glob("*.json")) if (out / "courses").exists() else []:
        course = load_course(out, f.stem)
        key = _text(course.get("course")) or f.stem
        if key.lower() == "muut" or key not in keys:
            continue                    # no lectures filed under it (left over from a room code, say)
        if path := guarded(f"glossary for {key}", build_glossary, out, key, course, titles):
            glossaries[slug(key)] = path.name

    books, exams = {}, {}
    for p in pages:
        if p["exam"]:                    # revision pages belong to the course, not to a chapter
            exams.setdefault(p["key"], []).append(p)
        else:
            books.setdefault(p["key"], []).append(p)
    for revs in exams.values():          # midterms in order, then the whole-course exam, then practice exams
        revs.sort(key=lambda r: (r["practice"] is not None, r["scope"] is None and r["practice"] is None,
                                 natural((r["practice"] or r["scope"] or {}).get("id") or "")))
    for key in exams:
        books.setdefault(key, [])
    for chapters in books.values():
        # Oldest first, so chapter 01 is the first lecture of the course (course_chapters agrees).
        chapters.sort(key=chapter_order)
        for p in chapters:
            if p["sort"]:  # show every date the same way, whatever the model wrote
                y, m, d = p["sort"].split("-")
                p["date"] = f"{int(d)}.{int(m)}.{y}"

    def revision_link(r):
        rid = ' data-id="' + esc(r["id"]) + '"' if r["id"] else ""
        if r["practice"] or (r["scope"] and not _text(r["scope"].get("label"))):
            # A practice exam, or a midterm over slides rather than lectures: recognised by its name.
            attrs, text = site_str("namedLink", name=revision_name(r))
            return '<a class="exam" href="' + esc(r["href"]) + '"' + rid + attrs + '>' + text + '</a>'
        if r["scope"]:
            attrs, text = site_str("midterm", name=_text(r["scope"].get("name")) or "Välitentti",
                                   range=_text(r["scope"].get("label")))
            return '<a class="exam" href="' + esc(r["href"]) + '"' + rid + attrs + '>' + text + '</a>'
        return '<a class="exam" href="' + esc(r["href"]) + '"' + rid + ' data-t="exam">Kertaa tenttiin</a>'

    folder_names = folder_course_names(out)

    def course_name(key):
        """The course's name without its code: its Panopto folder's, else the one its knowledge base settled
        on, else the longest course line a page gave ("CSE.SIG.100 Signaalinkäsittelyn perusteet")."""
        if key != "Muut" and folder_names.get(key.upper()):
            return folder_names[key.upper()]
        full = _text(load_course(out, key).get("name")).strip() if key != "Muut" else ""
        return course_title(full, key) or course_title(labels.get(key, ""), key)

    # each course is a book of its own colour, in shelf order
    order = sorted(books)
    colour = {}                 # a course keeps its colour as others come and go, and neighbours never match
    for k in order:
        i = int(hashlib.sha1(k.encode("utf-8")).hexdigest(), 16) % len(COVER_COLOURS)
        while len(colour) and COVER_COLOURS[i] == list(colour.values())[-1]:
            i = (i + 1) % len(COVER_COLOURS)
        colour[k] = COVER_COLOURS[i]
    book_id = lambda key: slug(key) or "muut"

    def spine_html(key, chapters):
        """A course as a tile above the open book: its colour, code and name, and how much of it is read."""
        name, n = course_name(key), len(chapters)
        return ('<button type="button" class="bk" data-book="' + book_id(key) + '" aria-controls="book-' + book_id(key)
                + '" aria-pressed="false" title="' + esc(key + (" · " + name if name else "")) + '" style="--c:'
                + colour[key] + '">'
                + '<span class="bk-t">' + ('<span class="bk-code">' + esc(key) + '</span>' if name else '')
                + '<span class="bk-name">' + esc(name or key) + '</span></span>'
                + ('<span class="bk-tag"><span class="tally"></span><span data-t="chapters" data-n="' + str(n) + '">'
                   + (f'{n} luentoa' if n != 1 else '1 luento') + '</span></span>' if n else '')
                + ('<span class="bk-bar"><i></i></span>' if n else '')
                + '</button>')

    def book_html(key, chapters):
        name = course_name(key)
        rows = []
        def tr_attrs(c, text, parts=None):
            """data-tr-en / data-tr-fi with the translated text, for the language picker."""
            out = ""
            for lang, table in (c.get("i18n") or {}).items():
                if lang not in ("fi", "en") or not isinstance(table, dict):
                    continue
                t = " · ".join(table.get(x, x) for x in parts) if parts is not None else table.get(text)
                if t and t != text:
                    out += f' data-tr-{lang}="{esc(t)}"'
            return out

        for i, c in enumerate(chapters, 1):
            topics = " · ".join(c["sections"][:3])
            find = " ".join([c["title"], c["subtitle"], topics] +
                             [t.get(c["title"], "") for t in (c.get("i18n") or {}).values() if isinstance(t, dict)]).lower()
            rows.append(
                '<li data-find="' + esc(find) + '" data-id="' + esc(c["id"]) + '" data-v="' + esc(c["version"]) + '">'
                + '<span class="node" aria-hidden="true"><b>' + str(i) + '</b></span>'
                + '<div class="ncard"><a href="' + esc(c["href"]) + '">'
                + '<span class="ch">' + str(i).zfill(2) + '</span>'
                + '<span class="body"><span class="t"' + tr_attrs(c, c["title"]) + '>' + esc(c["title"]) + '</span>'
                + '<span class="s"' + (tr_attrs(c, topics, c["sections"][:3]) if topics else tr_attrs(c, c["subtitle"]))
                + '>' + esc(topics or c["subtitle"]) + '</span><span class="prog" hidden><i></i></span></span>'
                + '<span class="meta">' + esc(c["date"]) + '</span>'
                + '<span class="meta num" data-t="steps" data-n="' + str(c["steps"]) + '">'
                + (f'{c["steps"]} askelta' if c["steps"] != 1 else '1 askel') + '</span>'
                + '</a>'
                + '<span class="sides"><a class="side read" href="' + esc(c["href"]) + '#read" title="Lue tekstinä" data-t="text" '
                  'data-t-title="readAsText">Teksti</a>'
                + '<button class="side mark" type="button" title="Merkitse tehdyksi">Tehty</button></span></div>'
                + '</li>')
        return (
            '<section class="book' + ('' if name else ' unnamed') + ('' if chapters else ' empty') + '" id="book-'
            + book_id(key) + '" data-book="' + book_id(key) + '" style="--c:'
            + colour[key] + '" data-find="' + esc((key + " " + name).lower()) + '">'
            + '<header><div class="head"><p>' + esc(name) + '</p><div class="sub"><h2>' + esc(key).replace(".", ".<wbr>") + '</h2>'
            + ('<span class="chapters"><span class="tally"></span><span data-t="chapters" data-n="' + str(len(chapters))
               + '">' + (str(len(chapters)) + ' luentoa' if len(chapters) != 1 else '1 luento') + '</span></span>'
               if chapters else '')
            + '</div></div>'
            + '<div class="links">'
            + "".join(revision_link(r) for r in exams.get(key, []))
            + (('<a class="review" href="' + esc(reviews[slug(key)]) + '" data-t="reviewLink">Kertaa väärin menneet</a>')
               if slug(key) in reviews else '')
            + (('<a class="gloss" href="' + esc(glossaries[slug(key)]) + '" data-t="glossLink">Käsitteet</a>')
               if slug(key) in glossaries else '')
            + "".join('<a class="doc" href="' + esc(href) + '">' + esc(title) + '</a>'
                      for href, title in course_documents(out, key))
            + '</div></header>'
            + ('<div class="lectures"><h3 class="tochead" data-t="tocHead">Luennot</h3><ul>' + "\n".join(rows) + '</ul></div>'
               if chapters else '')
            + '</section>')

    lectures = sum(not p["exam"] for p in pages)
    body = "\n".join(book_html(k, books[k]) for k in sorted(books))
    write_library(out, [{"key": k, "name": course_name(k), "chapters": books[k], "revisions": exams.get(k, []),
                         "review": reviews.get(slug(k)), "glossary": glossaries.get(slug(k))}
                        for k in sorted(books) if k != "Muut"])
    fi_lead = (f"{len(books)} kurssi" if len(books) == 1 else f"{len(books)} kurssia") + " · " + \
              (f"{lectures} luento" if lectures == 1 else f"{lectures} luentoa")
    html = (INDEX_TEMPLATE.replace("__LIBLEAD__", fi_lead)
            .replace("__COURSES__", str(len(books))).replace("__LECTURES__", str(lectures)))
    html = html.replace("__BOOKS__", body or '<p class="none" data-t="noLectures">Ei vielä luentoja.</p>')
    shelf = "".join(spine_html(k, books[k]) for k in order)
    html = html.replace("__SHELF__", ('<nav class="shelf" aria-label="Kurssit" data-t-aria="shelf">' + shelf + '</nav>')
                        if shelf else "")
    write_atomic(out / "index.html", local_assets(html, out))
    return lectures



def course_documents(out, key):
    """[(page, title)] of the documents written from a course (a learning diary, a summary…) whose page
    exists, oldest first, for the library's links. Read here rather than through documents.py, which
    imports this module."""
    if key == "Muut":
        return []
    try:
        data = json.loads((materials.course_dir(out, key) / "documents.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found = []
    for d in data.get("items") or []:
        page = d.get("page") if isinstance(d, dict) else None
        if page and "/" not in page and (Path(out) / page).is_file():
            found.append((page, _text(d.get("title")) or ("Oppimispäiväkirja" if d.get("kind") == "diary" else "Teksti")))
    return found


def revision_name(r):
    """A practice exam or a välitentti over slides, as the library names it: "Harjoituskoe 1 · Välitentti 1"."""
    if pr := r.get("practice"):
        return " · ".join(x for x in (_text(pr.get("name")) or "Harjoituskoe", _text(pr.get("of"))) if x)
    return _text((r.get("scope") or {}).get("name")) or "Välitentti"


# Book-cloth colours for the courses on the library shelf, deep enough for light lettering in both themes.
COVER_COLOURS = ("#2F4B7C", "#7A2E3A", "#2E6B4F", "#8A5A1F", "#4B3F72", "#2D6A73", "#6B4E3D", "#8C3B2A",
                 "#5E3552", "#5B6B2E", "#46505E")


def write_library(out, courses):
    """lectures/library.json: each course's lectures in library order and its other pages. A lecture
    page reads it to link back to the library, to its course's review and glossary pages and on to
    the next lecture; lectures filed under no course ("Muut") have no order to follow and are left out."""
    def chapter(n, c):
        tr = {lang: t[c["title"]] for lang, t in (c.get("i18n") or {}).items()
              if lang in ("fi", "en") and isinstance(t, dict) and _text(t.get(c["title"])).strip()
              and t[c["title"]] != c["title"]}
        return {"n": n, "href": c["href"], "id": c["id"], "title": c["title"], "date": c["date"], **({"tr": tr} if tr else {})}

    def revision(r):
        scope = r["scope"] or {}
        label = (revision_name(r) if r.get("practice") or (r["scope"] and not _text(scope.get("label")))
                 else f'{_text(scope.get("name")) or "Välitentti"}: luennot {_text(scope.get("label"))}' if r["scope"]
                 else "Kertaa tenttiin")
        return {"href": r["href"], "id": r["id"], "label": label, **({"practice": True} if r.get("practice") else {})}

    data = {"courses": [{"key": c["key"], "name": c["name"],
                         "chapters": [chapter(n, ch) for n, ch in enumerate(c["chapters"], 1)],
                         "revisions": [revision(r) for r in c["revisions"]],
                         "review": c["review"], "glossary": c["glossary"]} for c in courses]}
    return write_atomic(Path(out) / "library.json", json.dumps(data, ensure_ascii=False, indent=1))


def key_rejected(e):
    """Whether an exception is the provider turning the key down (HTTP 401), by its type, not its text:
    a message that merely contains "401" (a token count, a step number) is something else. Google
    answers a bad key with a 400 that says so."""
    if getattr(e, "status_code", None) == 400 and re.search(r"API_KEY_INVALID|API key not valid|pass a valid API key", str(e), re.I):
        return True
    return getattr(e, "status_code", None) == 401 or type(e).__name__ == "AuthenticationError"


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"error: {e}")
    except Exception as e:
        if key_rejected(e):
            who = PROVIDERS.get(ACTIVE_PROVIDER["name"]) or {}
            name = {"deepseek": "DeepSeek", "anthropic": "Anthropic"}.get(
                ACTIVE_PROVIDER["name"], ACTIVE_PROVIDER["name"])
            tail = (os.environ.get(who.get("key_env") or "") or "")[-4:]
            sys.exit(f"error: {name} rejected the key ending ...{tail} (401)")
        raise
