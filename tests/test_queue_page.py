"""What the control page reads and presses: cheap polling, the timeline, a job's details,
priority, model jobs, folders and the course page."""
import shutil, subprocess
from pathlib import Path

import pytest

from conftest import ROOT, write_page, write_run
from test_app import add_job, app, client  # noqa: F401  (fixtures)


class Alive:
    def is_alive(self):
        return True


def test_state_answers_unchanged_until_something_changes(app, client, monkeypatch):
    for lane in app.lanes.values():           # lanes that died make every answer a full one
        monkeypatch.setitem(lane, "thread", Alive())
    v = client.get("/api/state").json()["v"]
    assert client.get(f"/api/state?v={v}").json() == {"v": v, "unchanged": True}
    client.post("/api/settings", json={"keep_video": True})
    fresh = client.get(f"/api/state?v={v}").json()
    assert not fresh.get("unchanged") and fresh["v"] != v
    assert fresh["settings"]["keep_video"] == "1"


def test_every_database_write_moves_the_version(app):
    v = app.VERSION["n"]
    with app.db() as c:                       # a write no endpoint bumps by hand
        c.execute("UPDATE settings SET v='en' WHERE k='language'")
    assert app.VERSION["n"] > v
    v = app.VERSION["n"]
    with app.db() as c:
        c.execute("SELECT * FROM jobs").fetchall()
    assert app.VERSION["n"] == v              # reading changes nothing


def test_the_timeline_holds_each_status_once(app, client):
    jid = add_job(app, status="queued")
    for p in (0.1, 0.2, 0.3):                 # progress lines repeat the status
        app.update(jid, status="downloading", progress=p)
    app.update(jid, status="transcribing", progress=0.5)
    app.update(jid, status="transcribing", progress=0.6)
    with app.db() as c:                       # the off-peak wait changes status with plain SQL
        c.execute("UPDATE jobs SET status='waiting' WHERE id=?", (jid,))
    app.event(jid, "writing", "page")         # a step inside a status
    d = client.get(f"/api/jobs/{jid}").json()
    assert [e["status"] for e in d["events"]] == ["queued", "downloading", "transcribing", "waiting", "writing"]
    assert d["events"][-1]["detail"] == "page"


def test_job_details_carry_costs_by_stage_and_the_log(app, client):
    jid = add_job(app, status="done")
    app.spend(jid, "lecture", "deepseek-v4-pro", 1000, 500, 0.01, stage="page")
    app.spend(jid, "lecture", "deepseek-v4-pro", 800, 200, 0.004, stage="verify")
    log = app.log_file(jid)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(f"line {i}" for i in range(600)), encoding="utf-8")
    d = client.get(f"/api/jobs/{jid}").json()
    assert [c["stage"] for c in d["costs"]] == ["page", "verify"]
    assert d["has_log"]
    tail = client.get(f"/api/jobs/{jid}/log?tail=400").text.splitlines()
    assert len(tail) == 400 and tail[-1] == "line 599"
    assert client.get("/api/jobs/999999").status_code == 404


def test_moved_to_the_top_is_written_first(app, client):
    first, second, third = (add_job(app, status="transcribed", write_ok=1) for _ in range(3))
    client.post(f"/api/jobs/{third}/move", json={"to": "top"})
    client.post(f"/api/jobs/{first}/move", json={"to": "bottom"})
    order = [app.claim("transcribed", "writing")["id"] for _ in range(3)]
    assert order == [third, second, first]


def test_a_new_lecture_waits_for_kirjoita_unless_writing_straight_away_is_on(app, client):
    waiting = add_job(app, status="transcribed", kind="lecture", course_key="CSE.SIG.100")
    other = add_job(app, status="transcribed", kind="lecture", course_key="DSC.ML.100")
    rewrite = add_job(app, status="transcribed", kind="lecture", page="old.html")
    review = add_job(app, status="transcribed", kind="exam")
    assert {app.claim("transcribed", "writing")["id"] for _ in range(2)} == {rewrite, review}
    assert app.claim("transcribed", "writing") is None                 # the new ones wait
    r = client.post("/api/courses/CSE.SIG.100/write", json={}).json()
    assert r["ok"] and app.claim("transcribed", "writing")["id"] == waiting
    assert app.claim("transcribed", "writing") is None                 # the other course's still waits
    app.setting("auto_write", "1")
    try:
        assert app.claim("transcribed", "writing")["id"] == other
    finally:
        app.setting("auto_write", "0")


def test_lectures_can_be_added_straight_to_a_course(app, client):
    r = client.post("/api/jobs", json={"urls": "https://x.example/Viewer.aspx?id=11111111-2222-3333-4444-555555555555",
                                       "course": "CSE.SIG.100"}).json()
    assert r["added"] == 1
    with app.db() as c:
        row = c.execute("SELECT course_key, course_set FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["course_key"], row["course_set"]) == ("CSE.SIG.100", 1)
    assert client.post("/api/jobs", json={"urls": "https://x", "course": "bad key!"}).json()["added"] == 0


def test_retry_all_sends_each_failed_job_back_where_it_failed(app, client, home):
    run = write_run(home, "rec-9")
    wrote = add_job(app, status="error", run_dir=str(run), error="x")      # has its transcript
    fetched = add_job(app, status="error", error="y")                      # never downloaded
    assert client.post("/api/jobs/retry-errors").json()["n"] == 2
    assert app.job_row(wrote)["status"] == "transcribed"
    assert app.job_row(fetched)["status"] == "queued"


def test_a_course_revision_is_queued_once(app, client):
    first = client.post("/api/courses/CSE.SIG.100/exam").json()
    again = client.post("/api/courses/CSE.SIG.100/exam").json()
    other = client.post("/api/courses/DSC.ML.100/exam").json()
    assert first["job"] == again["job"] and again["message"] == "on jo jonossa"
    assert other["job"] != first["job"]
    row = app.job_row(first["job"])
    assert (row["kind"], row["status"], row["course_key"]) == ("exam", "transcribed", "CSE.SIG.100")


def test_folders_are_mapped_and_forgotten(app, client):
    assert client.post("/api/folders", json={"folder": "Signaalit Luennot 2026", "course": "CSE.SIG.100"}).json()["ok"]
    rows = client.get("/api/folders").json()["folders"]
    assert [(f["name"], f["course"], f["auto"]) for f in rows] == [("Signaalit Luennot 2026", "CSE.SIG.100", False)]
    assert client.post("/api/folders", json={"folder": "x", "course": "../evil"}).json()["ok"] is False
    client.post("/api/folders", json={"folder": "Signaalit Luennot 2026", "remove": True})
    assert client.get("/api/folders").json()["folders"] == []


def test_the_course_page_lists_lectures_in_library_order(app, client, home):
    out = home / "lectures"
    write_page(out, "l10", title="Luento 10", rid="r10", courseKey="CSE.SIG.100", courseKeySet=True)
    write_page(out, "l2", title="Luento 2", rid="r2", courseKey="CSE.SIG.100", courseKeySet=True)
    write_page(out, "vieras", title="Vierailija", rid="r3")
    d = client.get("/api/courses/CSE.SIG.100").json()
    assert [(c["n"], c["title"]) for c in d["chapters"]] == [(1, "Luento 2"), (2, "Luento 10")]
    keys = [c["key"] for c in client.get("/api/course-list").json()["courses"]]
    assert keys == ["CSE.SIG.100", "Muut"]
    assert [c["title"] for c in client.get("/api/courses/Muut").json()["chapters"]] == ["Vierailija"]


def test_state_says_what_a_lecture_has_cost(app, client):
    add_job(app, status="done", model="deepseek-v4-pro", cost=0.1)
    add_job(app, status="done", model="deepseek-v4-pro", cost=0.2)
    s = client.get("/api/state").json()
    assert s["per_lecture"]["deepseek-v4-pro"] == {"avg": 0.15, "n": 2}
    assert s["rates"]["deepseek-v4-pro"]["offpeak"] == [0.66, 1.98]


def test_publishing_needs_a_site(app, client, monkeypatch):
    for k in ("SITE_HOST", "SITE_USER", "SITE_PATH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(app, "refresh_env", lambda: False)
    assert client.post("/api/publish?test=true").json()["ok"] is False


def test_the_page_and_its_modules_are_served(client):
    assert "<title>Luennot</title>" in client.get("/").text
    r = client.get("/ui/app.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("module", sorted(p.name for p in (ROOT / "ui").glob("*.js")))
def test_ui_modules_parse(module):
    src = (ROOT / "ui" / module).read_text(encoding="utf-8")
    r = subprocess.run(["node", "--input-type=module", "--check"], input=src, capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stderr
