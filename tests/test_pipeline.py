"""The pipeline's own rules: every DeepSeek call waits for the cheap hours when asked to, the app asks
for that, the language is picked from the middle of the recording, and every page the site is made
of carries scripts a browser can run."""
import json, os, re, shutil, subprocess, sys
from datetime import datetime, timedelta, timezone

import pytest

import transcribe
import notes
from conftest import write_page
from test_app import add_job, app  # noqa: F401  (fixture)


def test_a_call_in_the_peak_waits_for_the_cheap_hours(capsys):
    clock = {"t": datetime(2026, 9, 21, 2, 30, tzinfo=timezone.utc)}          # a Monday, inside 01–04 UTC
    slept = []

    def sleep(s):
        slept.append(s)
        clock["t"] += timedelta(seconds=s)

    assert notes.hold_for_offpeak(sleep=sleep, now=lambda: clock["t"]) is True
    assert clock["t"] >= datetime(2026, 9, 21, 4, 0, tzinfo=timezone.utc) and max(slept) <= 60
    out = capsys.readouterr().out.splitlines()
    assert out == ["waiting for the cheap hours until 04:00 UTC", "cheap hours: carrying on"]   # once, not every minute
    assert notes.hold_for_offpeak(sleep=sleep, now=lambda: clock["t"]) is False                # cheap already: no wait


def test_the_app_has_every_deepseek_call_wait_unless_written_now(app):
    app.setting("offpeak_only", 1)
    job = app.job_row(add_job(app, status="transcribed", run_dir="/tmp/run", kind="lecture"))
    assert "--offpeak-only" in app.notes_cmd(job, "deepseek-v4-pro")
    assert "--offpeak-only" not in app.notes_cmd(job, "claude-sonnet-5")          # one price all day
    now = app.job_row(add_job(app, status="transcribed", run_dir="/tmp/run", kind="lecture", write_now=1))
    assert "--offpeak-only" not in app.notes_cmd(now, "deepseek-v4-pro")
    app.setting("offpeak_only", 0)
    assert "--offpeak-only" not in app.notes_cmd(job, "deepseek-v4-pro")
    assert any(line.startswith(prefix) for prefix, _, _ in app.STEP_LINES
               for line in ["waiting for the cheap hours until 04:00 UTC", "cheap hours: carrying on"])


def listens(*tops):
    """Stretches Whisper listened to: each (language, p) with the rest of its probability elsewhere."""
    other = {"en": "fi", "fi": "en"}
    return [(lang, p, {lang: p, other.get(lang, "en"): round(1 - p, 3)}) for lang, p in tops]


@pytest.mark.parametrize("asked, fixed, heard, want", [
    ("fi", False, listens(*[("en", 0.9)] * 7, ("fi", 0.8)), "en"),        # told Finnish, the lecture is English
    ("fi", False, listens(("en", 0.55), ("fi", 0.6), ("fi", 0.7)), "fi"),  # not plainly English: the hint stands
    ("en", True, listens(("fi", 0.7), ("en", 0.6), ("fi", 0.6), ("en", 0.8)), "en"),   # the course's language settles it
    ("en", True, listens(*[("fi", 0.95)] * 8), "fi"),                      # plainly Finnish: never translated
    (None, False, listens(("fi", 0.9), *[("en", 0.85)] * 7), "en"),        # small talk in Finnish, then English
    (None, False, listens(("en", 0.6), ("fi", 0.55), ("en", 0.7), ("fi", 0.5)), "en"),
    (None, False, [], None),                                               # nothing heard: Whisper decides
])
def test_the_language_is_what_most_of_the_recording_is_in(asked, fixed, heard, want):
    lang, record = transcribe.pick_language(asked, heard, fixed=fixed)
    assert lang == want
    assert record["stretches"] == len(heard) and record["fixed"] == bool(fixed and asked)


def test_a_new_recording_finds_its_course_language_by_folder_or_code(tmp_path):
    table = tmp_path / "course_languages.json"
    table.write_text(json.dumps({
        "codes": {"DSC.ML.100": {"lang": "en", "course": "DSC.ML.100", "fixed": True}},
        "folders": {"johdatus koneoppimiseen": {"lang": "en", "course": "DSC.ML.100", "fixed": False}}}), encoding="utf-8")
    run = tmp_path / "rec"
    run.mkdir()
    for info, want in ((dict(channel="Johdatus koneoppimiseen", title="Lecture 3"), False),
                       (dict(channel="Luennot", title="DSC.ML.100 Lecture 4"), True),
                       (dict(channel="Luennot", title="DSC.ML.1000 Lecture"), None)):
        (run / "info.json").write_text(json.dumps(info), encoding="utf-8")
        found = transcribe.course_language(run, table)
        assert (found and found["fixed"]) == want if want is not None else found is None


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_every_page_of_the_site_carries_scripts_that_parse(home):
    out = home / "lectures"
    page = notes.normalize_page({
        "title": "Näytteenotto", "course": "CSE.SIG.100", "language": "fi", "ui": {}, "id": "rec-1",
        "steps": [{"kind": "intro", "paragraphs": ["x"]},
                  {"kind": "lesson", "section": "Osa", "title": "Askel", "blocks": [{"type": "math", "tex": "f_s > 2f"}]},
                  {"kind": "check", "title": "Kumpi?", "options": [{"text": "a"}, {"text": "b"}], "correct": 1},
                  {"kind": "recall", "title": "Mikä?", "answer": "tämä"},
                  {"kind": "done"}],
        "recap": [{"head": "Ehto", "body": "fs > 2f"}]})
    page.update(courseKey="CSE.SIG.100", courseKeySet=True)
    (out / "sivu.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    notes.render_page(page, out, "sivu")
    write_page(out, "toinen", title="Toinen", rid="rec-2", courseKey="CSE.SIG.100", courseKeySet=True)
    notes.save_course(out, "CSE.SIG.100", {"course": "CSE.SIG.100", "concepts": [{"name": "Näyte", "what": "x"}]})
    notes.write_index(out)
    pages = ["sivu.html", "index.html", f"review-{notes.slug('CSE.SIG.100')}.html", f"glossary-{notes.slug('CSE.SIG.100')}.html"]
    for name in pages:
        html = (out / name).read_text(encoding="utf-8")
        scripts = [m[1] for m in re.finditer(r"<script(?![^>]*(?:src=|application/json))[^>]*>(.*?)</script>", html, re.S)]
        assert scripts, name
        for src in scripts:
            r = subprocess.run(["node", "--check", "--input-type=commonjs"], input=src, capture_output=True, text=True,
                               encoding="utf-8")
            assert r.returncode == 0, f"{name}: {r.stderr[:400]}"


FAKE_CLAUDE = r"""
import json, os, sys
if "--help" in sys.argv:
    print(os.environ.get("FAKE_HELP", ""))
    sys.exit(0)
prompt = sys.stdin.read()
open(os.environ["FAKE_SEEN"], "w", encoding="utf-8").write(json.dumps({"argv": sys.argv, "prompt": prompt,
    "thinking": os.environ.get("MAX_THINKING_TOKENS")}))
if os.environ.get("FAKE_HANG"):
    import time; time.sleep(60)
say = lambda e: print(json.dumps(e), flush=True)
say({"type": "system", "subtype": "init", "tools": []})
if cut := os.environ.get("FAKE_CUT"):          # a reply that runs out of room part way
    say({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": cut}}})
    say({"type": "result", "subtype": "success", "is_error": True, "usage": {"output_tokens": 32000},
         "result": "Claude's response exceeded the 32000 output token maximum."})
    sys.exit(1)
say({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "```json\n"}}})
say({"type": "result", "subtype": "success", "is_error": False, "result": "```json\n{\"ok\": 1}\n```",
     "usage": {"input_tokens": 5, "cache_read_input_tokens": 900, "output_tokens": 40}, "total_cost_usd": 0.001})
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """A stand-in for the claude CLI: answers --help with FAKE_HELP, records what it was given, streams a reply."""
    script = tmp_path / "claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    seen = tmp_path / "seen.json"
    monkeypatch.setattr(notes, "claude_cli", lambda: str(script))
    monkeypatch.setattr(notes, "claude_command", lambda exe, windows=None: ([sys.executable, exe], notes.CMD_ROOM))
    monkeypatch.setattr(notes, "_cli_help", {})
    monkeypatch.setenv("FAKE_SEEN", str(seen))
    monkeypatch.setenv("MAX_THINKING_TOKENS", "31999")         # as a parent Claude Code leaves it
    monkeypatch.setattr(notes, "REPLY", {"dir": tmp_path / "raw", "name": "t"})
    return lambda: json.loads(seen.read_text(encoding="utf-8"))


HELP = ("--system-prompt <prompt>  System prompt\n--system-prompt-file <f>\n--tools <tools...>\n--strict-mcp-config\n"
        "--disable-slash-commands\n--no-session-persistence\n--effort <level>\n--include-partial-messages\n")


def test_claude_calls_are_lean_and_carry_the_schema_in_the_prompt(fake_claude, monkeypatch, capsys):
    """Measured on the real CLI: Claude Code's own system prompt and tools were ~28,700 tokens a call and
    --json-schema added a whole second turn. Now: our short system prompt, no tools, no MCP, one turn."""
    monkeypatch.setenv("FAKE_HELP", HELP)
    schema = {"type": "object", "properties": {"ok": {"type": "integer"}}, "required": ["ok"]}
    assert notes.call_claude_code("claude-code-sonnet", "PROMPT", schema, label="page") == {"ok": 1}
    seen = fake_claude()
    argv = seen["argv"]
    assert argv[argv.index("--system-prompt") + 1] == notes.CLAUDE_SYSTEM
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv and "--json-schema" not in argv
    assert argv[argv.index("--effort") + 1] == "medium" and argv[argv.index("--output-format") + 1] == "stream-json"
    assert seen["prompt"].startswith("PROMPT") and "THE JSON REPLY MUST FOLLOW THIS SCHEMA" in seen["prompt"]
    assert seen["thinking"] == notes.THINKING_CAP
    assert "905 in / 40 out" in capsys.readouterr().out            # cached input counts too


def test_an_older_claude_gets_only_the_flags_it_knows(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_HELP", "-p, --print\n--disallowedTools <tools...>\n")
    assert notes.call_claude_code("claude-code-sonnet", "PROMPT") == {"ok": 1}
    argv = fake_claude()["argv"]
    assert "--system-prompt" not in argv and "--tools" not in argv and "--effort" not in argv
    assert argv[argv.index("--disallowedTools") + 1] == ",".join(notes.NO_TOOLS)


def test_a_claude_call_that_goes_quiet_is_stopped(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_HELP", HELP)
    monkeypatch.setenv("FAKE_HANG", "1")
    monkeypatch.setattr(notes, "CLAUDE_STALL", 3)
    with pytest.raises(RuntimeError, match="no reply for"):
        notes.call_claude_code("claude-code-sonnet", "PROMPT")


def test_an_npm_installed_claude_runs_through_node_not_cmd(tmp_path):
    """A .cmd goes through cmd.exe, which stops at 8,191 characters; its script goes to node instead."""
    shim = tmp_path / "claude.cmd"
    shim.write_text('@"%~dp0\\node.exe"  "%~dp0\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*\r\n', encoding="utf-8")
    assert notes.claude_command(shim, windows=True) == ([str(shim)], notes.CMD_ROOM_BATCH)
    script = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    script.parent.mkdir(parents=True)
    script.write_text("// cli", encoding="utf-8")
    (tmp_path / "node.exe").write_bytes(b"")
    assert notes.claude_command(shim, windows=True) == ([str(tmp_path / "node.exe"), str(script)], notes.CMD_ROOM)


def test_pages_stay_in_the_lectures_own_language():
    rule = notes.language_rule("fi")                      # a fixed language asked for by an old caller
    assert "same language the lecture is spoken in" in rule and "never translate" in rule and "Finnish" not in rule


def test_the_heard_language_is_named_in_the_prompt():
    rule = notes.language_rule(spoken="en")
    assert "The lecture is spoken in English" in rule and "even where the course notes" in rule


PAGE_REPLY = ('{"course": "DSC.ML.100", "title": "Regression", "language": "en", "ui": {"begin": "Begin"}, '
              '"steps": [{"kind": "intro", "paragraphs": ["x"]}, '
              '{"kind": "lesson", "title": "Loss", "blocks": [{"type": "math", "tex": "\\alpha + \\sum_i x_i"}]}, '
              '{"kind": "lesson", "title": "Fit", "blocks": [{"type": "p", "text": "ok"}]}], "recap": []}')


def test_a_latex_backslash_does_not_lose_the_page():
    """\\alpha is not a JSON escape. The old reader skipped to the first object inside that parsed
    (the "ui" strings) and the paid-for page was thrown away as "the page has no steps"."""
    page = notes.extract_json("```json\n" + PAGE_REPLY + "\n```", expect=["steps"])
    assert len(page["steps"]) == 3 and page["steps"][1]["blocks"][0]["tex"] == "\\alpha + \\sum_i x_i"


def test_an_inner_object_is_never_taken_for_the_page():
    broken = '{"title": "x", "ui": {"begin": "Begin"}, "steps": [{"kind": "intro",, "slip": 1}]}'
    # the old reader kept {"begin": "Begin"}, the first object inside that parsed
    with pytest.raises(RuntimeError, match="not the json object asked for"):
        notes.extract_json(broken, expect=notes.SCHEMA["required"])   # a step has a "title" too
    with pytest.raises(RuntimeError, match="no complete json object"):
        notes.extract_json(broken)
    assert notes.extract_json('Here it is: {"a": {"b": 1}} Hope it helps.') == {"a": {"b": 1}}


def test_a_quote_inside_the_text_does_not_lose_the_page():
    page = notes.extract_json(PAGE_REPLY.replace('"paragraphs": ["x"]', '"paragraphs": ["he said "hi" there"]'),
                              expect=notes.SCHEMA["required"])
    assert page["steps"][0]["paragraphs"] == ['he said "hi" there'] and len(page["steps"]) == 3


def test_a_slip_after_complete_steps_keeps_them():
    page = notes.extract_json(PAGE_REPLY.replace('"recap": []}', '"recap": [}'), expect=["steps"])
    assert len(page["steps"]) == 3


def test_a_cut_off_page_keeps_its_complete_steps():
    cut = PAGE_REPLY[:PAGE_REPLY.index('{"kind": "lesson", "title": "Fit"') + 30]
    page = notes.extract_json(cut, expect=["steps"])
    assert [s["kind"] for s in page["steps"]] == ["intro", "lesson"]


def test_latex_read_as_control_characters_is_put_back():
    page = notes.extract_json('{"steps": [{"blocks": [{"type": "math", "tex": "\\frac{a}{b} \\beta \\nabla"}]}]}',
                              expect=["steps"])
    assert page["steps"][0]["blocks"][0]["tex"] == "\\frac{a}{b} \\beta \\nabla"
    # "\times" in prose math comes back; a program indented with real tabs keeps them
    page = notes.extract_json('{"steps": [{"blocks": [{"type": "p", "text": "$a \\times b$"},'
                              ' {"type": "code", "code": "for i in x:\\n\\tprint(i)"}]}]}', expect=["steps"])
    assert page["steps"][0]["blocks"][0]["text"] == "$a \\times b$"
    assert page["steps"][0]["blocks"][1]["code"] == "for i in x:\n\tprint(i)"


def test_an_answer_wrapped_in_another_object_is_unwrapped():
    assert notes.extract_json('{"page": ' + PAGE_REPLY + '}', expect=["steps"])["title"] == "Regression"


def test_a_reply_the_last_run_failed_on_is_read_again_not_bought_again(tmp_path, capsys):
    import os, time
    transcript = tmp_path / "batched.json"
    transcript.write_text("{}", encoding="utf-8")
    raw = tmp_path / "raw"
    raw.mkdir()
    reply = raw / "l1.page.txt"
    reply.write_text(PAGE_REPLY, encoding="utf-8")
    past = time.time() - 60
    os.utime(transcript, (past, past))
    page_json = tmp_path / "l1.json"
    assert notes.reuse_reply(tmp_path, "l1", transcript, page_json)["title"] == "Regression"
    assert "no new call" in capsys.readouterr().out
    page_json.write_text("{}", encoding="utf-8")                  # the page was written after it: a rewrite
    os.utime(reply, (past + 10, past + 10))
    assert notes.reuse_reply(tmp_path, "l1", transcript, page_json) is None


def test_every_claude_reply_is_kept_before_it_is_read(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_HELP", HELP)
    monkeypatch.setattr(notes, "REPLY", {"dir": tmp_path / "raw", "name": "l1"})
    notes.call_claude_code("claude-code-sonnet", "PROMPT", label="page")
    assert "{\"ok\": 1}" in (tmp_path / "raw" / "l1.page.txt").read_text(encoding="utf-8")


def test_a_claude_reply_cut_off_part_way_still_gives_its_complete_steps(fake_claude, monkeypatch, tmp_path, capsys):
    """It used to raise, and the whole reply (a big share of the day's limit) was lost."""
    monkeypatch.setenv("FAKE_HELP", HELP)
    monkeypatch.setenv("FAKE_CUT", PAGE_REPLY[:PAGE_REPLY.index('{"kind": "lesson", "title": "Fit"') + 30])
    page = notes.call_claude_code("claude-code-sonnet", "PROMPT", notes.SCHEMA, label="page")
    assert [s["kind"] for s in page["steps"]] == ["intro", "lesson"]
    assert "using what came before it" in capsys.readouterr().out
    assert (tmp_path / "raw" / "t.page.txt").read_text(encoding="utf-8") == os.environ["FAKE_CUT"]
    with pytest.raises(RuntimeError, match="output token maximum.*kept in"):   # nothing usable: said, and kept
        monkeypatch.setenv("FAKE_CUT", '{"title": "Regre')
        notes.call_claude_code("claude-code-sonnet", "PROMPT", notes.SCHEMA, label="page")


def test_the_prompts_schema_is_the_same_schema_in_a_third_of_the_text():
    """Each part that repeats (a block in lessons, figures, problems) is written once under $defs."""
    jsonschema = pytest.importorskip("jsonschema")
    compact = json.loads(notes.schema_text(notes.SCHEMA))
    assert len(notes.schema_text(notes.SCHEMA)) < 0.5 * len(json.dumps(notes.SCHEMA, ensure_ascii=False))
    jsonschema.Draft202012Validator.check_schema(compact)
    page = {"course": "C", "title": "T", "language": "en", "ui": {}, "recap": [],
            "steps": [{"kind": "lesson", "title": "x", "blocks": [{"type": "math", "tex": "a"}],
                       "anchor": {"type": "figure", "kind": "diagram", "parts": [{"shape": "circle", "at": [1, 2]}]}}]}
    bad = json.loads(json.dumps(page))
    bad["steps"][0]["blocks"][0]["type"] = "nope"
    for doc in (page, bad):
        full = not list(jsonschema.Draft202012Validator(notes.SCHEMA).iter_errors(doc))
        assert full == (not list(jsonschema.Draft202012Validator(compact).iter_errors(doc)))
