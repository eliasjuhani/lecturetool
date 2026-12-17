"""A course's spoken language, set by hand or learned, reaches the transcriber and wins; a lecture
that came out in the wrong one is heard again. Starting over clears every lecture and keeps what
was set by hand."""
import json

import pytest

import notes
from conftest import write_page, write_run
from test_app import add_job, app, client  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def no_course_languages(app):
    """Each test starts with no course language set and nothing waiting to be pruned."""
    with app.db() as c:
        c.execute("DELETE FROM settings WHERE k LIKE 'spoken:%' OR k='prune_next'")


def fake_whisper(app, monkeypatch, home, rid, language, heard=None, title="Lecture 3"):
    """Stands in for the transcriber: leaves a transcript in `language` and remembers the job it got."""
    seen = {}

    def run_whisper(jid, payload, on_line):
        seen["payload"] = payload
        full = write_run(home, rid, title=title, channel="Luennot")
        (full / "batched.json").write_text(json.dumps({"language": language, "heard": heard, "segments": []}),
                                           encoding="utf-8")
        return "done", []

    monkeypatch.setattr(app, "run_whisper", run_whisper)
    return seen


def test_a_course_set_to_english_is_transcribed_in_english(app, monkeypatch, home):
    app.setting("spoken:DSC.ML.100", "en")
    app.setting("language", "fi")                       # the add box was left on Finnish
    app.add_course(app.NewCourse(key="DSC.ML.100"))     # a course already set up, so nothing waits for it
    jid = add_job(app, status="transcribing", language="fi", course_key="DSC.ML.100", course_set=1, kind="lecture",
                  run_dir=str(home / "runs" / "rec-a"))
    seen = fake_whisper(app, monkeypatch, home, "rec-a", "en")
    app.transcribe_job(app.job_row(jid))
    assert seen["payload"]["language"] == "en" and seen["payload"]["fixed"]
    table = json.loads((home / "runs" / "course_languages.json").read_text(encoding="utf-8"))
    assert table["codes"]["DSC.ML.100"] == {"lang": "en", "fixed": True, "course": "DSC.ML.100"}
    assert app.job_row(jid)["status"] == "transcribed"


def test_a_transcript_in_the_wrong_language_is_heard_again(app, monkeypatch, home):
    app.setting("spoken:DSC.ML.100", "en")
    jid = add_job(app, status="transcribing", language="", course_key="DSC.ML.100", course_set=1, kind="lecture",
                  run_dir=str(home / "runs" / "rec-b"))
    fake_whisper(app, monkeypatch, home, "rec-b", "fi")
    app.transcribe_job(app.job_row(jid))
    row = app.job_row(jid)
    assert (row["status"], row["language"], row["retranscribe"]) == ("queued", "en", 1)


def test_a_course_learns_its_language_from_how_its_lectures_sounded(app, home):
    out = home / "lectures"
    for n, (lang, share) in enumerate([("en", 0.95), ("en", 0.9), ("en", 0.8), ("fi", 0.3)]):
        rid = f"rec-{n}"
        write_page(out, f"l{n}", title=f"Lecture {n}", rid=rid, courseKey="DSC.ML.100", courseKeySet=True)
        full = write_run(home, rid, title=f"Lecture {n}")
        (full / "batched.json").write_text(json.dumps({"language": lang, "heard": {"language": lang, "share": share}}),
                                           encoding="utf-8")
    assert app.course_languages()["DSC.ML.100"] == {"lang": "en", "fixed": False, "course": "DSC.ML.100"}


def test_the_course_page_sets_the_language_and_lists_the_wrong_ones(app, client, home):
    out = home / "lectures"
    for n, lang in enumerate(["en", "fi"]):
        write_page(out, f"l{n}", title=f"Lecture {n}", rid=f"rec-{n}", courseKey="DSC.ML.100", courseKeySet=True)
        full = write_run(home, f"rec-{n}", title=f"Lecture {n}")
        (full / "batched.json").write_text(json.dumps({"language": lang}), encoding="utf-8")
    assert client.post("/api/courses/DSC.ML.100/spoken", json={"language": "en"}).json()["ok"]
    assert client.post("/api/courses/DSC.ML.100/spoken", json={"language": "english"}).json()["ok"] is False
    d = client.get("/api/courses/DSC.ML.100").json()
    assert d["spoken"]["set"] == "en" and d["spoken"]["wrong"] == ["l1.html"]
    assert [ch["spoken"] for ch in d["chapters"]] == ["en", "fi"]


def test_starting_over_clears_every_lecture_and_keeps_what_was_set_by_hand(app, client, home, monkeypatch):
    out = home / "lectures"
    write_page(out, "l1", title="Lecture 1", rid="rec-1", courseKey="DSC.ML.100", courseKeySet=True)
    (out / "l1.html").write_text("page", encoding="utf-8")
    full = write_run(home, "rec-1", title="Lecture 1")
    (full.parent / "source.mp4").write_bytes(b"video")
    notes.save_course(out, "DSC.ML.100", {"course": "DSC.ML.100", "name": "Johdatus", "uses": "Python",
                                           "concepts": [{"name": "Regressio"}]})
    notes.map_folder(out, "Johdatus koneoppimiseen", "DSC.ML.100")
    mats = out / "courses" / "DSC.ML.100"
    mats.mkdir(parents=True, exist_ok=True)
    (mats / "m1.pdf").write_bytes(b"%PDF")
    (mats / "materials.json").write_text(json.dumps({"items": [{"id": "m1", "file": "m1.pdf",
                                                                "links": [{"lecture": "l1", "pages": [1, 5]}]}]}), encoding="utf-8")
    app.setting("spoken:DSC.ML.100", "en")
    jid = add_job(app, status="done", page="l1.html", cost=0.2)
    app.spend(jid, "lecture", "deepseek-v4-pro", 1000, 500, 0.2, stage="page")
    spent = client.get("/api/state").json()["spent"]

    assert client.post("/api/reset", json={"confirm": "yes"}).json()["ok"] is False      # typed by hand only
    r = client.post("/api/reset", json={"confirm": "POISTA"}).json()
    assert r["ok"], r
    assert client.get("/api/state").json()["jobs"] == [] and not (home / "runs" / "rec-1").exists()
    assert not (out / "l1.html").exists() and not (out / "l1.json").exists()
    assert "Ei vielä luentoja" in (out / "index.html").read_text(encoding="utf-8")
    kb = json.loads((out / "courses" / "DSC.ML.100.json").read_text(encoding="utf-8"))
    assert kb == {"course": "DSC.ML.100", "name": "Johdatus", "uses": "Python"}
    assert notes.load_folder_map(out) and app.spoken_set("DSC.ML.100") == "en"
    assert (mats / "m1.pdf").exists()
    assert json.loads((mats / "materials.json").read_text(encoding="utf-8"))["items"][0]["links"] == []
    assert client.get("/api/state").json()["spent"] == spent                              # the money stays counted
    fresh = add_job(app, status="done")
    assert client.get(f"/api/jobs/{fresh}").json()["costs"] == []                         # not the old job's
    assert app.setting("prune_next") == "1"


def test_a_written_lecture_ends_done_with_its_page(app, monkeypatch, home):
    """The whole of write_job's happy path, down to its last line (which once failed every finished
    lecture with "update_if() got multiple values for argument 'status'")."""
    app.setting("model", "claude-code-sonnet")
    app.setting("autopublish", 0)
    full = write_run(home, "rec-ok", title="Lecture 1")
    jid = add_job(app, status="writing", kind="lecture", run_dir=str(full))

    def stream(jid_, cmd, on_line, lane=None, expect=None):
        on_line("  1000 in / 500 out (end_turn) [page]".strip())
        return 0, ["page: l1.html", "l1.html  -  20 steps, 4 questions, 0 flagged"]

    monkeypatch.setattr(app, "stream", stream)
    app.write_job(app.job_row(jid))
    row = app.job_row(jid)
    assert (row["status"], row["page"], row["error"]) == ("done", "l1.html", None)
    assert row["tokens_in"] == 1000 and row["tokens_out"] == 500


def test_lectures_marked_failed_after_they_were_written_are_put_right(app, home):
    out = home / "lectures"
    write_page(out, "l2", title="Lecture 2", rid="rec-two")
    full = write_run(home, "rec-two", title="Lecture 2")
    slip = "update_if() got multiple values for argument 'status'"
    jid = add_job(app, status="error", kind="lecture", run_dir=str(full), error=slip)
    other = add_job(app, status="error", kind="lecture", error="notes.py exited 1")
    app.finish_misfiled()
    row = app.job_row(jid)
    assert (row["status"], row["page"], row["error"]) == ("done", "l2.html", None)
    assert app.job_row(other)["status"] == "error"          # a real failure stays one


def test_a_cut_off_claude_reply_is_not_run_again(app):
    jid = add_job(app, status="writing", kind="lecture", max_tokens=96000)
    said = "RuntimeError: output token maximum reached — ran out of room at max_tokens=96000"
    assert app.requeue_after_limit(app.job_row(jid), said, "claude-code-sonnet") is False
    assert app.requeue_after_limit(app.job_row(jid), said, "deepseek-v4-pro") is True       # cents there: bigger room
