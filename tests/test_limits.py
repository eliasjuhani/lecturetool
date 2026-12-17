"""A spent usage limit is waited out, as often as it takes; half a lecture is never kept as a whole one."""
from datetime import datetime, timedelta, timezone

import pytest

from conftest import write_run
from test_app import add_job, app, client  # noqa: F401  (fixtures)


NOW = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_holds(app):
    """A spent limit set here must not hold up another test's writing."""
    yield
    with app.db() as c:
        c.execute("DELETE FROM settings WHERE k LIKE 'hold:%'")


def test_limit_reset_reads_the_ways_a_limit_says_when_it_resets(app):
    epoch = int((NOW + timedelta(hours=3)).timestamp())
    assert app.limit_reset(f"Claude AI usage limit reached|{epoch}", NOW) == NOW + timedelta(hours=3, minutes=2)
    assert app.limit_reset("rate limited, try again in 45 seconds", NOW) == NOW + timedelta(seconds=45, minutes=1)
    assert app.limit_reset("quota exceeded, resets in 2 hours", NOW) == NOW + timedelta(hours=2, minutes=1)
    at = app.limit_reset("5-hour limit reached ∙ resets 3pm", NOW)
    local = at.astimezone()
    assert (local.hour, local.minute) == (15, 2) and NOW < at <= NOW + timedelta(days=1, minutes=2)
    assert app.limit_reset("limit reached", NOW) is None


def test_a_usage_limit_waits_as_often_as_it_takes_and_holds_the_provider(app):
    jid = add_job(app, status="writing", kind="lecture", retries=0)
    said = "Error: Claude AI usage limit reached · resets in 3 hours"
    for _ in range(app.MAX_AUTO_RETRIES + 3):     # never runs out of tries: a limit passes by itself
        assert app.requeue_after_limit(app.job_row(jid), said, "claude-code-sonnet") is True
    row = app.job_row(jid)
    assert row["status"] == "transcribed" and row["error"] is None and row["retry_at"]
    assert row["limit_waits"] == app.MAX_AUTO_RETRIES + 3
    assert app.hold_until("claude-code") is not None and app.hold_until("deepseek") is None


def test_a_held_provider_puts_its_job_back_without_a_call(app, monkeypatch, tmp_path):
    app.setting("hold:claude-code", (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    run = write_run(tmp_path, "rec-held")
    jid = add_job(app, status="writing", kind="lecture", run_dir=str(run), model_pin="claude-code-sonnet", write_now=1)
    monkeypatch.setattr(app, "stream", lambda *a, **k: pytest.fail("no call while the limit is spent"))
    app.write_job(app.job_row(jid))
    row = app.job_row(jid)
    assert row["status"] == "transcribed" and row["retry_at"] and "käyttöraja" in row["detail"]
    assert not row["write_now"]                    # or the lanes would take it straight back, again and again
    assert "claude-code" in app.state()["holds"]


def test_one_lecture_can_be_rewritten_with_sonnet(app, client, home):
    from conftest import write_run
    app.setting("model", "deepseek-v4-pro")
    full = write_run(home, "rec-s", title="Lecture S")
    jid = add_job(app, status="done", kind="lecture", run_dir=str(full), page="s.html")
    assert client.post(f"/api/jobs/{jid}/regenerate?model=nonsense-9").json()["ok"] is False
    assert client.post(f"/api/jobs/{jid}/regenerate?model=claude-code-sonnet").json()["ok"] is True
    row = app.job_row(jid)
    assert row["model_pin"] == "claude-code-sonnet" and row["status"] == "transcribed"
    assert app.setting("model") == "deepseek-v4-pro"             # the rest keep the chosen model
    client.post(f"/api/jobs/{jid}/cancel")
    assert app.job_row(jid)["model_pin"] is None


def test_half_a_lecture_is_written_again_not_kept():
    import notes
    steps = [{"kind": "lesson", "title": f"s{i}", "start": i * 300} for i in range(5)]   # up to 20 min
    with pytest.raises(RuntimeError, match="usage limit.*20%"):
        notes.whole_lecture({"steps": list(steps), "_cut": "Claude AI usage limit reached"}, 6000)
    page = {"steps": list(steps), "_cut": True}
    notes.whole_lecture(page, 1300)                       # reaches 92 %: what was missing was the wrap-up
    assert "_cut" not in page
    notes.whole_lecture({"steps": steps}, 6000)           # not cut off: nothing to judge


def test_a_cut_reply_is_closed_only_when_allowed():
    import notes
    cut = '{"title": "T", "language": "fi", "steps": [{"kind": "lesson", "title": "a"}, {"kind": "les'
    assert notes.extract_json(cut, expect=["title", "steps", "recap"])["_cut"] is True
    with pytest.raises(RuntimeError):
        notes.extract_json(cut, expect=["title", "steps", "recap"], salvage=False)


def test_matlab_checks_are_marked_and_read_back(app):
    script = app.test_script(["assert(N == 71)", "assert(mod(N, 2) == 1)"])
    assert "disp('LUENNOT_PASS 0')" in script and "LUENNOT_FAIL 1" in script
    printed = "71\nLUENNOT_PASS 0\nLUENNOT_FAIL 1 assert (mod (N, 2) == 1) failed\n"
    rest, results = app.test_results(printed, 2)
    assert rest.strip() == "71"
    assert results == [{"ok": True, "msg": ""}, {"ok": False, "msg": "assert (mod (N, 2) == 1) failed"}]
    # the code stopped before the checks: none ran, none passed
    assert app.test_results("error: oops", 2)[1] == [{"ok": False, "msg": None}] * 2


def test_a_course_tells_the_transcriber_its_own_terms(app, home):
    import json
    out = home / "lectures"
    (out / "courses").mkdir(parents=True, exist_ok=True)
    (out / "courses" / "DSC.ML.100.json").write_text(json.dumps({"concepts": [
        {"name": "tukivektorikone (SVM)", "lectures": ["a", "b", "c"]},
        {"name": "k-NN", "lectures": ["a"]},
        {"name": "$\\lambda$", "lectures": ["a", "b"]},
        {"name": "Tukivektorikone", "lectures": ["a"]}]}), encoding="utf-8")
    table = json.loads(app.write_course_languages({}).read_text(encoding="utf-8"))
    assert table["codes"]["DSC.ML.100"]["vocab"] == ["tukivektorikone", "k-NN"]
    assert "lang" not in table["codes"]["DSC.ML.100"]       # no language known: Whisper still decides


def test_the_review_page_links_questions_on_a_figure_to_their_lecture(home):
    import json
    import notes
    from conftest import write_page
    out = home / "lectures"
    write_page(out, "l1", title="Luento 1", courseKey="CSE.SIG.100", steps=[
        {"kind": "intro", "paragraphs": ["x"]},
        {"kind": "check", "title": "Lue kuvaajasta", "options": ["a", "b"], "correct": 1,
         "blocks": [{"type": "figure", "kind": "plot"}]},
        {"kind": "calc", "title": "Montako kerrointa?", "question": "N?", "result": 71, "unit": "kerrointa",
         "working": ["Δf = 0,047", "N = 71"]},
        {"kind": "done"}])
    path, n = notes.build_review(out, "CSE.SIG.100")
    html = path.read_text(encoding="utf-8")
    items = json.loads(html.split('<script id="items" type="application/json">', 1)[1].split("</script>", 1)[0])
    assert n == 2
    assert items[0]["visual"] is True and "visual" not in items[1]
    assert items[1]["kind"] == "calc" and items[1]["answer"].startswith("71 kerrointa.")


def test_one_lecture_of_a_course_can_be_rewritten_with_sonnet_without_its_job(app, client, home):
    from conftest import write_page, write_run
    out = home / "lectures"
    write_page(out, "ml3", title="Lecture 3", rid="rec-ml3", courseKey="DSC.ML.100")
    write_page(out, "ml4", title="Lecture 4", rid="rec-ml4", courseKey="DSC.ML.100")
    write_run(home, "rec-ml3", title="Lecture 3")
    write_run(home, "rec-ml4", title="Lecture 4")
    r = client.post("/api/courses/DSC.ML.100/regenerate?only=ml3.html&model=claude-code-sonnet").json()
    assert r["ok"] and r["queued"] == 1
    with app.db() as c:
        rows = [dict(x) for x in c.execute("SELECT page, model_pin, status FROM jobs")]
    assert rows == [{"page": "ml3.html", "model_pin": "claude-code-sonnet", "status": "transcribed"}]


def test_the_fact_check_and_reading_text_can_be_left_out(app, client):
    job = {"kind": "lecture", "run_dir": "runs/x/full", "course_set": 0, "course_key": "", "max_tokens": None, "write_now": 0}
    assert "--no-verify" not in app.notes_cmd(job, "claude-code-sonnet")
    client.post("/api/settings", json={"fact_check": False, "reading_text": False})
    cmd = app.notes_cmd(job, "claude-code-sonnet")
    assert "--no-verify" in cmd and "--no-paper" in cmd
    assert app.state()["settings"]["fact_check"] == "0"
    client.post("/api/settings", json={"fact_check": True, "reading_text": True})
