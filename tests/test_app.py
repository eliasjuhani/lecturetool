"""The local app: who may talk to it, and the queue fixes that protect pages and money."""
import json, sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import write_page, write_run


@pytest.fixture
def app(home, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "ensure_worker", lambda: None)      # no lanes picking jobs up in tests
    monkeypatch.setattr(app_module, "do_publish", lambda test=False: (True, "published"))
    with app_module.db() as c:
        for table in ("jobs", "events", "ledger"):
            c.execute(f"DELETE FROM {table}")
    app_module.setup()
    return app_module


@pytest.fixture
def client(app):
    return TestClient(app.app, base_url="http://127.0.0.1:8000")


def add_job(app, **fields):
    cols = {"url": "https://example/x", "status": "done", "created": "t", "updated": "t", **fields}
    with app.db() as c:
        cur = c.execute(f"INSERT INTO jobs ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(cols.values()))
        return cur.lastrowid


def test_a_page_elsewhere_cannot_press_the_buttons(client):
    r = client.post("/api/jobs/999/now", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/jobs/999/now", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    # the app's own page (same origin) and tools without an Origin header still work
    assert client.post("/api/jobs/999/now", headers={"Origin": "http://127.0.0.1:8000"}).status_code == 200
    assert client.post("/api/jobs/999/now").status_code == 200


def test_dns_rebinding_host_is_refused(client):
    assert client.get("/api/courses", headers={"Host": "attacker.example:8000"}).status_code == 400
    assert client.get("/api/courses").status_code == 200


def test_course_keys_from_urls_are_validated(client):
    assert client.post("/api/courses/..%5C..%5Cevil/uses", json={"uses": "x"}).status_code == 400
    assert client.post("/api/courses/a b/exam").status_code == 400


def test_usage_lines_are_never_read_as_a_401(app):
    tail = ["30429 in / 8401 out (stop)", "error: the reply holds no complete json object (cut off?)"]
    text = app.failure_text(tail, 1)
    assert "8401" not in text
    assert not app.KEY_ERR.search(text)
    assert app.KEY_ERR.search("openai.AuthenticationError: Error code: 401 - {'error': 'invalid'}")
    assert app.KEY_ERR.search("error: Anthropic rejected the key ending ...abcd (401)")
    assert app.KEY_ERR.search("Invalid API key · Please run /login")
    assert app.KEY_ERR.search("openai.BadRequestError: Error code: 400 - [{'error': {'message': 'Please pass a valid API key'}}]")


def test_haiku_model_id_is_corrected(app):
    app.setting("model", "claude-haiku-4.5")
    app.setup()
    assert app.setting("model") == "claude-haiku-4-5"


def test_room_course_keys_are_worked_out_again(app):
    jid = add_job(app, course_key="LS104")
    kept = add_job(app, course_key="LS104", course_set=1)
    app.setup()
    assert app.job_row(jid)["course_key"] is None
    assert app.job_row(kept)["course_key"] == "LS104"


def test_peru_puts_the_finished_page_back_exactly(app, client, home):
    out = home / "lectures"
    write_page(out, "luento-3", title="Luento 3", rid="rec-3")
    (out / "luento-3.html").write_text("<html>finished</html>", encoding="utf-8")
    before = {ext: (out / f"luento-3{ext}").read_bytes() for ext in (".json", ".html")}
    run = write_run(home, "rec-3", title="Luento 3")
    jid = add_job(app, page="luento-3.html", run_dir=str(run), detail="34 steps")

    assert client.post(f"/api/jobs/{jid}/regenerate").json()["ok"]
    # the rewrite overwrites the files early, as notes.py does after its first reply
    (out / "luento-3.json").write_text('{"half": "written"}', encoding="utf-8")
    (out / "luento-3.html").write_text("<html>half</html>", encoding="utf-8")
    app.update(jid, status="writing")

    r = client.post(f"/api/jobs/{jid}/cancel").json()
    assert r["ok"] and "palautettu" in r["message"]
    assert {ext: (out / f"luento-3{ext}").read_bytes() for ext in (".json", ".html")} == before
    row = app.job_row(jid)
    assert row["status"] == "done" and row["page"] == "luento-3.html" and not row["regen_from"]


def test_a_finished_rewrite_drops_its_backup(app, home):
    out = home / "lectures"
    write_page(out, "p", rid="r")
    assert app.backup_page("p.html")
    assert (app.REGEN / "p.json").exists()
    app.discard_backup("p.html")
    assert not (app.REGEN / "p.json").exists()


def test_a_second_rewrite_keeps_the_first_backup(app, home):
    out = home / "lectures"
    write_page(out, "p", title="finished", rid="r")
    app.backup_page("p.html")
    write_page(out, "p", title="half written", rid="r")
    app.backup_page("p.html")
    assert json.loads((app.REGEN / "p.json").read_text(encoding="utf-8"))["title"] == "finished"


def test_a_lecture_nobody_can_place_waits_for_its_course(app, client, home):
    run = write_run(home, "rec-9", channel="Luennot", title="Luennot To 3.9.2026 LS104")
    jid = add_job(app, status="transcribed", run_dir=str(run))
    row = app.job_row(jid)
    meta = app.read_info(str(run))
    assert app.job_course(row, meta, meta["title"]) == ("", True)

    app.update(jid, status="needs_course", course_pending=1)
    other = add_job(app, status="needs_course", course_pending=1, run_dir=str(run))
    r = client.post(f"/api/jobs/{jid}/course", json={"course": "CSE.SIG.100", "remember": True}).json()
    assert r["ok"]
    for j in (jid, other):                          # the same folder's other lecture got the answer too
        assert app.job_row(j)["status"] == "new_course"         # a course not seen before: set it up first
        assert app.job_row(j)["course_key"] == "CSE.SIG.100"
    assert client.post("/api/courses/CSE.SIG.100/start").json()["ok"]
    for j in (jid, other):
        assert app.job_row(j)["status"] == "transcribed"
    # and the next recording from that folder is placed without asking
    later = app.job_row(add_job(app, status="transcribed", run_dir=str(run)))
    assert app.job_course(later, meta, meta["title"]) == ("CSE.SIG.100", False)


def test_a_folder_that_names_its_course_is_filed_without_asking(app, home):
    run = write_run(home, "rec-5", channel="DSC.ML.100 Introduction to ML", title="Lecture Mon 14.9.2026 LS104")
    row = app.job_row(add_job(app, status="transcribed", run_dir=str(run)))
    meta = app.read_info(str(run))
    assert app.job_course(row, meta, meta["title"]) == ("DSC.ML.100", False)


def test_bad_course_codes_are_refused(client, app):
    jid = add_job(app, status="needs_course", course_pending=1)
    r = client.post(f"/api/jobs/{jid}/course", json={"course": "../x y"}).json()
    assert r["ok"] is False


def test_the_first_lectures_of_a_new_course_wait_to_be_written_once(app, client, home):
    import notes
    out = home / "lectures"
    assert app.course_waits("DSC.ML.200", "DSC.ML.200 Machine Learning 2")      # nothing known of it yet
    kb = notes.load_course(out, "DSC.ML.200")
    assert kb["waiting"] and kb["name"] == "Machine Learning 2"                 # set up, so materials can go in
    assert app.course_waits("DSC.ML.200")                                     # its next lecture waits too
    first = add_job(app, status="new_course", course_key="DSC.ML.200", kind="lecture")
    second = add_job(app, status="new_course", course_key="DSC.ML.200", kind="lecture")
    other = add_job(app, status="new_course", course_key="CSE.PRG.110", kind="lecture")
    detail = client.get("/api/courses/DSC.ML.200").json()
    assert detail["waiting"] == 2
    assert next(c for c in client.get("/api/course-list").json()["courses"] if c["key"] == "DSC.ML.200")["new"] == 2
    r = client.post("/api/courses/DSC.ML.200/start").json()
    assert r["ok"] and "2 luentoa" in r["message"]
    assert [app.job_row(j)["status"] for j in (first, second, other)] == ["transcribed", "transcribed", "new_course"]
    assert "waiting" not in notes.load_course(out, "DSC.ML.200")
    assert not app.course_waits("DSC.ML.200")                                  # started: later lectures go straight on


def test_a_course_added_by_hand_or_already_written_does_not_wait(app, client, home):
    assert client.post("/api/courses", json={"key": "MATH.APP.120", "name": "Matriisit", "uses": "MATLAB"}).json()["ok"]
    assert not app.course_waits("MATH.APP.120")
    write_page(home / "lectures", "l1", rid="r1", courseKey="PHYS.1010", courseKeySet=True)
    assert not app.course_waits("PHYS.1010")
    assert not app.course_waits("") and not app.course_waits("Muut")
    import notes
    assert app.course_waits("TBM.010", "LS103 Luennot") and "name" not in notes.load_course(home / "lectures", "TBM.010")


def test_an_expired_login_holds_the_downloads_until_cookies_are_new(app, client, tmp_path, monkeypatch):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("old", encoding="utf-8")
    monkeypatch.setattr(app, "COOKIES", cookies)
    jid = add_job(app, status="queued")
    waiting = add_job(app, status="queued")
    # the download lane takes one job; Panopto turns it away
    monkeypatch.setattr(app, "download_job", lambda row: (_ for _ in ()).throw(app.LoginExpired(app.LOGIN_HINT)))
    calls = {"n": 0}

    def once(_):
        calls["n"] += 1
        if calls["n"] > 1:
            raise SystemExit
    monkeypatch.setattr(app.time, "sleep", once)
    with pytest.raises(SystemExit):
        app.lane_worker("dl", "queued", app.download_job)
    row = app.job_row(jid)
    assert row["status"] == "error" and row["failed_on"] == "login"
    assert client.get("/api/state").json()["login_bad"] is True
    # the next download is not tried while the login is known to be stale
    assert app.login_blocked() and app.job_row(waiting)["status"] == "queued"
    # a new cookies.txt (login.py) lifts it and sends the failed one back to the queue
    cookies.write_text("new", encoding="utf-8")
    import os
    os.utime(cookies, ns=(1, 10**18))
    assert not app.login_blocked()
    assert app.job_row(jid)["status"] == "queued"
    assert client.get("/api/state").json()["login_bad"] is False


def test_failures_from_before_are_recognised_as_the_login(app, client):
    jid = add_job(app, status="error", error=app.LOGIN_HINT + "\n\nERROR: This video is only available for registered users.")
    app.setup()
    assert app.job_row(jid)["failed_on"] == "login"
    assert client.get("/api/state").json()["login_bad"] is True


def test_matlab_code_runs_here_and_brings_back_its_print_and_figures(app, client, monkeypatch):
    import sys
    fake = ("print('kopio 3 kHz'); open('kuva1.png', 'wb').write(b'PNG'); "
            "import pathlib; print(pathlib.Path('koodi.m').read_text())")
    monkeypatch.setattr(app, "code_engine", lambda lang: ("MATLAB", lambda cmd: [sys.executable, "-c", fake]))
    r = client.post("/api/run", json={"lang": "matlab", "code": "x = 3; disp(x)"}).json()
    assert r["ok"] and r["engine"] == "MATLAB"
    assert "kopio 3 kHz" in r["out"] and "disp(x)" in r["out"]          # the code was there to run
    assert r["images"] == ["UE5H"]                                         # base64 of the figure file


def test_without_matlab_or_octave_the_page_is_told_what_to_install(app, client, monkeypatch):
    monkeypatch.setattr(app, "code_engine", lambda lang: None)
    r = client.post("/api/run", json={"lang": "matlab", "code": "disp(1)"}).json()
    assert r["ok"] is False and "Octave" in r["message"]
    assert client.post("/api/run", json={"lang": "bash", "code": "ls"}).json()["ok"] is False
    # a page elsewhere cannot make this computer run code
    assert client.post("/api/run", json={"lang": "matlab", "code": "disp(1)"},
                       headers={"Origin": "https://evil.example"}).status_code == 403


def test_a_lectures_reading_text_and_translation_are_written_when_asked(app, client, home):
    from conftest import write_page
    write_page(home / "lectures", "l-en", title="Lecture", language="en")
    r = client.post("/api/pages/l-en.html/paper").json()
    assert r["ok"]
    cmd = app.notes_cmd(app.job_row(r["job"]), "deepseek-v4-pro")
    assert "--paper" in cmd and cmd[cmd.index("--only") + 1] == "l-en"
    assert client.post("/api/pages/l-en.html/paper").json()["message"] == "on jo jonossa"   # not twice
    t = client.post("/api/pages/l-en/translate").json()
    cmd = app.notes_cmd(app.job_row(t["job"]), "deepseek-v4-pro")
    assert "--translate-all" in cmd and cmd[cmd.index("--only") + 1] == "l-en"
    bad = client.post("/api/pages/..%2Fqueue/paper")
    assert bad.status_code == 404 or bad.json()["ok"] is False
    assert client.post("/api/pages/nope/translate").json()["ok"] is False


def test_lectures_are_written_without_the_reading_text_unless_asked(app):
    job = app.job_row(add_job(app, status="writing", kind="lecture", run_dir="runs/x/full"))
    app.setting("reading_text", "0")
    assert "--no-paper" in app.notes_cmd(job, "deepseek-v4-pro")
    app.setting("reading_text", "1")
    assert "--no-paper" not in app.notes_cmd(job, "deepseek-v4-pro")
    app.setting("reading_text", "0")
