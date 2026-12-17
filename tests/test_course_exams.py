"""Exams for a course known only from its materials, how far a revision goes, and practice exams made of
the kinds of question the course really asks."""
import json

import materials
import notes
from conftest import make_pdf, write_page
from test_materials import KEY, TOPICS, Model, kb, run_notes, course  # noqa: F401  (fixture)

SLUG = notes.slug(KEY)


def bare_course(home):
    """A course added by hand: a name, slide sets and past exams, and not one lecture."""
    out = home / "lectures"
    notes.save_course(out, KEY, {"name": "Signaalinkäsittelyn perusteet", "concepts": []})
    decks = {}
    for label, words in (("Luento 10", TOPICS["l4"]), ("Luento 2", TOPICS["l2"]), ("Luento 1", TOPICS["l1"])):
        item, _ = materials.add_pdf(out, KEY, make_pdf([[f"{label} otsikko"], [words], [words + " jatkuu"]]),
                                    f"{label} kalvot.pdf")
        decks[label] = item
    exam, _ = materials.add_pdf(out, KEY, make_pdf([["Tentti 2024", "Tehtävä 1 (6 p) Laske Nyquist"]]), "Tentti 2024.pdf")
    return out, decks, exam


def test_a_course_with_no_lectures_gets_its_exam_from_its_materials(home, monkeypatch):
    out, decks, exam = bare_course(home)
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--out", str(out))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "No lectures were recorded for this" in prompt and "THE LECTURES IT COVERS" not in prompt
    assert "THE COURSE MATERIALS IT COVERS" in prompt and "PAST EXAMS AND EXERCISES" in prompt
    assert prompt.index("=== Luento 1 ") < prompt.index("=== Luento 2 ") < prompt.index("=== Luento 10 ")
    assert "22-32 lesson steps" in prompt and "combining concepts from two or more DIFFERENT parts of the material" in prompt
    assert '"name": "Signaalinkäsittelyn perusteet"' in prompt
    page = json.loads((out / f"exam-{SLUG}.json").read_text(encoding="utf-8"))
    assert page["exam"] is True and page["courseKey"] == KEY and "scope" not in page
    index = (out / "index.html").read_text(encoding="utf-8")
    assert f'href="exam-{SLUG}.html"' in index and "0 lukua" not in index      # a book with no chapters


def test_a_välitentti_can_cover_slides_instead_of_lectures(home, monkeypatch):
    out, decks, exam = bare_course(home)
    deck = decks["Luento 2"]
    materials.upsert_assessment(out, KEY, {"name": "Välitentti 1", "slides": [{"id": deck["id"], "pages": [2, 3]},
                                                                              {"id": "nope"}, {"id": exam["id"]}],
                                           "covers": "Näytteenotto ja laskostuminen", "depth": "short",
                                           "materials": [exam["id"]]})
    [saved] = materials.load_assessments(out, KEY)
    assert saved["slides"] == [{"id": deck["id"], "pages": [2, 3]}] and saved["depth"] == "short"
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--assessment", "vt1", "--out", str(out))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "It covers ONLY what the material under THE COURSE MATERIALS IT COVERS teaches" in prompt
    assert "What it covers, as the course puts it: Näytteenotto ja laskostuminen" in prompt
    assert "[s. 2]" in prompt and "[s. 3]" in prompt and "Luento 2 otsikko" not in prompt   # page 1 left out
    assert "Luento 10" not in prompt and "Tentti 2024" in prompt
    assert "8-12 lesson steps" in prompt and "a quick revision for someone short of time" in prompt
    sheet = next(p for label, p in model.prompts if label == "sheet")
    assert "two A4 pages" in sheet
    page = json.loads((out / f"exam-{SLUG}-vt1.json").read_text(encoding="utf-8"))
    assert page["scope"]["label"] == "" and page["scope"]["parts"] == "Luento 2 kalvot s. 2–3"
    assert page["depth"] == "short"
    [saved] = materials.load_assessments(out, KEY)
    assert saved["built_from"] == {f"m:{deck['id']}": "2-3"}
    assert "Välitentti 1" in (out / "index.html").read_text(encoding="utf-8")
    lib = json.loads((out / "library.json").read_text(encoding="utf-8"))
    assert {"href": f"exam-{SLUG}-vt1.html", "id": f"exam-{SLUG}-vt1", "label": "Välitentti 1"} \
        in lib["courses"][0]["revisions"]


def test_a_välitentti_can_be_written_from_past_exams_alone(home, monkeypatch):
    out, decks, exam = bare_course(home)
    materials.upsert_assessment(out, KEY, {"name": "Välitentti 1", "materials": [exam["id"]]})
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--assessment", "vt1", "--out", str(out))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "It covers what the past exams and exercises below ask about" in prompt
    assert "THE COURSE MATERIALS IT COVERS" not in prompt and "Tentti 2024" in prompt


def test_how_far_a_revision_goes_is_asked_for(course, monkeypatch):
    kb(course)
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--depth", "deep", "--out", str(course))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "32-40 lesson steps" in prompt and "10-14 check steps" in prompt and "derive each main result" in prompt
    assert "THE COURSE MATERIALS IT COVERS" not in prompt and "No lectures were recorded" not in prompt
    assert "four to six A4 pages" in next(p for label, p in model.prompts if label == "sheet")


def test_a_course_with_lectures_also_learns_from_slides_no_lecture_was_matched_to(course, monkeypatch):
    kb(course)
    unrecorded, _ = materials.add_pdf(course, KEY, make_pdf([["Luento 9: Z-muunnos"], ["napa nolla stabiilisuus"]]),
                                      "Luento 9 kalvot.pdf")
    materials.update_item(course, KEY, unrecorded["id"], links=[])
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--out", str(course))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "Z-muunnos" in prompt and "Part of it is known only from slides" in prompt


# ---------- practice exams ----------

def signal_course(home):
    """A course that works in MATLAB (its lectures' code, MATLAB Grader exercises) and asks multiple choice."""
    out = home / "lectures"
    notes.save_course(out, KEY, {"name": "Signaalinkäsittely", "concepts": [{"name": "Nyquist", "what": "fs > 2f"}],
                                 "profile": {"programming": "MATLAB", "work": "viikkoharjoitukset"}})
    page = write_page(out, "l1", title="Luento 1", rid="rec-l1", courseKey=KEY, courseKeySet=True, date="2026-09-01")
    page["steps"][1]["blocks"].append({"type": "code", "lang": "matlab", "code": "y = filter(b, a, x);"})
    (out / "l1.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    materials.add_pdf(out, KEY, make_pdf([["Harjoitus 3", "Tee tehtävät MATLAB Grader -ympäristössä."]]), "Harjoitus 3.pdf")
    materials.add_pdf(out, KEY, make_pdf([["Tentti 2024", "1. Monivalinta (6 p)", "2. Laske suotimen vaste (6 p)"]]),
                      "Tentti 2024.pdf")
    return out


def test_the_kinds_of_question_offered_follow_what_the_course_works_in(home):
    out = signal_course(home)
    offered = {t["id"]: t for t in notes.question_types(out, KEY)}
    assert offered["code:matlab"]["label"] == "MATLAB Grader -tehtävät" and offered["code:matlab"]["suggested"]
    assert "luennoilla 1 koodiesimerkkiä" in offered["code:matlab"]["why"]
    assert not any(t.startswith("code:") and t != "code:matlab" for t in offered)     # no Python for this course
    assert offered["mcq"]["suggested"] and offered["calc"]["suggested"] and offered["mcq"]["why"] == "vanhoissa tenteissä"
    assert not offered["derive"]["suggested"] and not offered["truefalse"]["suggested"]


def test_code_the_model_wrote_in_another_language_does_not_make_it_a_course_subject(home):
    """Early pages of a MATLAB course may carry Python examples the model chose before the course's language
    was known; its MATLAB Grader exercises decide."""
    out = signal_course(home)
    for n in (2, 3):
        page = write_page(out, f"l{n}", title=f"Luento {n}", rid=f"rec-l{n}", courseKey=KEY, courseKeySet=True,
                          date=f"2026-09-0{n}")
        page["steps"][1]["blocks"] += [{"type": "code", "lang": "python", "code": "import numpy as np"}] * 3
        (out / f"l{n}.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    assert [t["id"] for t in notes.question_types(out, KEY) if t["id"].startswith("code:")] == ["code:matlab"]
    # with nothing else to go by, the lectures' code is offered, but not ticked
    other = home / "other"
    other.mkdir()
    for n in (1, 2):
        page = write_page(other, f"x{n}", title=f"Lecture {n}", rid=f"rec-x{n}", courseKey="DATA.X.1", courseKeySet=True)
        page["steps"][1]["blocks"].append({"type": "code", "lang": "python", "code": "print(1)"})
        (other / f"x{n}.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    [py] = [t for t in notes.question_types(other, "DATA.X.1") if t["id"].startswith("code:")]
    assert py["id"] == "code:python" and not py["suggested"] and py["why"] == "luennoilla 2 koodiesimerkkiä"


def test_a_course_nothing_is_known_about_is_offered_the_usual_kinds(home):
    out = home / "lectures"
    notes.save_course(out, "MATH.100", {"name": "Matikka", "concepts": []})
    offered = {t["id"]: t for t in notes.question_types(out, "MATH.100")}
    assert {t for t, v in offered.items() if v["suggested"]} == {"mcq", "calc"}
    assert not any(t.startswith("code:") for t in offered)


def test_a_practice_exam_asks_only_for_the_kinds_chosen(home, monkeypatch):
    out = signal_course(home)
    item = materials.upsert_practice(out, KEY, {"types": ["mcq", "code:matlab", "Bad Type!"], "length": "short"})
    assert (item["id"], item["name"], item["types"]) == ("k1", "Harjoituskoe 1", ["mcq", "code:matlab"])
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--practice", "k1", "--out", str(out))
    [(label, prompt)] = [(label, p) for label, p in model.prompts if label != "sheet"]
    assert label == "practice" and prompt.startswith("Below is what a university course has taught")
    assert "Write a PRACTICE EXAM" in prompt and "about 45 minutes" in prompt
    assert "multiple-choice questions" in prompt and "MATLAB Grader programming tasks" in prompt
    assert "Python" not in prompt and "calculation problems" not in prompt
    assert not any(label == "sheet" for label, _ in model.prompts)                  # no printed summary
    page = json.loads((out / f"exam-{SLUG}-k1.json").read_text(encoding="utf-8"))
    assert page["practice"] == {"id": "k1", "name": "Harjoituskoe 1", "of": "",
                                "types": ["Monivalinnat", "MATLAB Grader -tehtävät"], "length": "Lyhyt · noin 45 min"}
    [saved] = materials.load_practice(out, KEY)
    assert saved["page"] == f"exam-{SLUG}-k1.html" and saved["built"]
    assert ">Harjoituskoe 1<" in (out / "index.html").read_text(encoding="utf-8")


def test_a_practice_exam_for_a_välitentti_keeps_to_it(course, monkeypatch):
    kb(course)
    materials.upsert_assessment(course, KEY, {"name": "Välitentti 1", "lectures": ["l1", "l2"]})
    materials.upsert_practice(course, KEY, {"types": ["calc", "explain"], "scope": "vt1", "length": "long"})
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--practice", "k1", "--out", str(course))
    prompt = next(p for label, p in model.prompts if label == "practice")
    assert "It covers ONLY the lectures listed under THE LECTURES IT COVERS" in prompt and "about 3 hours" in prompt
    assert '"FIR"' not in prompt and "short written answers" in prompt
    page = json.loads((course / f"exam-{SLUG}-k1.json").read_text(encoding="utf-8"))
    assert page["practice"]["of"] == "Välitentti 1" and page["scope"]["label"] == "1–2"
    assert ">Harjoituskoe 1 · Välitentti 1<" in (course / "index.html").read_text(encoding="utf-8")


def test_a_practice_exam_can_be_made_from_the_command_line(course, monkeypatch):
    kb(course)
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--practice", "new", "--types", "truefalse,calc",
              "--length", "normal", "--out", str(course))
    [item] = materials.load_practice(course, KEY)
    assert item["types"] == ["truefalse", "calc"] and item["page"] == f"exam-{SLUG}-k1.html"


# ---------- the app ----------

from test_app import app, client  # noqa: E402,F401  (fixtures)


def test_a_course_is_added_by_hand_and_filled_with_materials(app, client, home):
    out = home / "lectures"
    assert client.post("/api/courses", json={"key": "a/b"}).json()["ok"] is False
    r = client.post("/api/courses", json={"key": "cse.sig.120", "name": "Signaalit"}).json()
    assert r["ok"] and r["key"] == "CSE.SIG.120"
    row = next(c for c in client.get("/api/course-list").json()["courses"] if c["key"] == "CSE.SIG.120")
    assert (row["lectures"], row["materials"], row["name"]) == (0, 0, "Signaalit")
    deck = client.post("/api/courses/CSE.SIG.120/materials?name=Luento1_kalvot.pdf",
                       content=make_pdf([[TOPICS["l1"]], [TOPICS["l2"]]]), headers={"Content-Type": "application/pdf"}).json()
    d = client.get("/api/courses/CSE.SIG.120").json()
    assert d["name"] == "Signaalit" and d["chapters"] == [] and d["materials"][0]["id"] == deck["id"]
    # a välitentti over its slides alone, and how far it goes
    r = client.post("/api/courses/CSE.SIG.120/assessments", json={
        "name": "VT1", "slides": [{"id": deck["id"], "pages": [1, 1]}], "covers": "luku 1", "depth": "deep"}).json()
    assert r["ok"]
    [a] = client.get("/api/courses/CSE.SIG.120").json()["assessments"]
    assert a["slides"] == [{"id": deck["id"], "pages": [1, 1], "label": "Luento1 kalvot"}]
    assert (a["covers"], a["depth"], a["lectures"]) == ("luku 1", "deep", [])
    assert client.post("/api/courses/CSE.SIG.120/assessments", json={"slides": []}).json()["ok"] is False
    # named by hand, a lecture digest later keeps that name
    known = notes.load_course(out, "CSE.SIG.120")
    assert notes.merge_course(known, {"name": "CSE.SIG.120 Signaalinkäsittelyn jatkokurssi"})[0]["name"] == "Signaalit"
    # the whole course's exam remembers how far it goes, and notes.py is told
    job = client.post("/api/courses/CSE.SIG.120/exam", json={"depth": "short"}).json()
    cmd = app.notes_cmd(app.job_row(job["job"]), "deepseek-v4-pro")
    assert cmd[cmd.index("--depth") + 1] == "short"
    assert client.get("/api/courses/CSE.SIG.120").json()["exam_depth"] == "short"
    again = client.post("/api/courses/CSE.SIG.120/exam", json={"depth": "deep"}).json()
    assert again["job"] == job["job"]                                   # still waiting: it takes the new depth
    cmd = app.notes_cmd(app.job_row(job["job"]), "deepseek-v4-pro")
    assert cmd[cmd.index("--depth") + 1] == "deep"
    # removed with everything it had
    assert client.delete("/api/courses/CSE.SIG.120").json()["ok"]
    assert not notes.course_file(out, "CSE.SIG.120").exists() and not materials.course_dir(out, "CSE.SIG.120").exists()
    assert "CSE.SIG.120" not in [c["key"] for c in client.get("/api/course-list").json()["courses"]]


def test_a_course_with_lectures_is_never_deleted(app, client, course):
    kb(course)
    assert client.delete(f"/api/courses/{KEY}").json()["ok"] is False
    assert notes.course_file(course, KEY).exists()


def test_practice_exams_through_the_app(app, client, home):
    out = signal_course(home)
    types = client.get(f"/api/courses/{KEY}/question-types").json()["types"]
    assert "code:matlab" in [t["id"] for t in types] and "code:python" not in [t["id"] for t in types]
    assert client.post(f"/api/courses/{KEY}/practice", json={"types": []}).json()["ok"] is False
    assert client.post(f"/api/courses/{KEY}/practice", json={"types": ["mcq"], "scope": "vt9"}).json()["ok"] is False
    r = client.post(f"/api/courses/{KEY}/practice", json={"types": ["mcq", "code:matlab"], "length": "short"}).json()
    assert r["ok"] and r["id"] == "k1"
    cmd = app.notes_cmd(app.job_row(r["job"]), "deepseek-v4-pro")
    assert cmd[cmd.index("--practice") + 1] == "k1" and "--assessment" not in cmd
    whole = client.post(f"/api/courses/{KEY}/exam").json()
    assert whole["job"] != r["job"]                                     # its own job, apart from the exam's
    [pr] = client.get(f"/api/courses/{KEY}").json()["practice"]
    assert pr["type_labels"] == ["Monivalinnat", "MATLAB"] and pr["build"]["building"] and pr["scope_name"] == ""
    assert client.post(f"/api/courses/{KEY}/practice/k1/build").json()["job"] == r["job"]
    (out / f"exam-{SLUG}-k1.html").write_text("<html></html>", encoding="utf-8")
    materials.mark_practice_built(out, KEY, "k1", f"exam-{SLUG}-k1.html")
    assert client.delete(f"/api/courses/{KEY}/practice/k1").json()["ok"]
    assert not (out / f"exam-{SLUG}-k1.html").exists() and materials.load_practice(out, KEY) == []


def test_the_whole_course_exam_is_set_up_like_a_välitentti(app, client, home):
    import materials
    from conftest import make_pdf
    out = home / "lectures"
    old, _ = materials.add_pdf(out, "CSE.SIG.100", make_pdf([["Tentti 2023"]]), "Tentti 2023.pdf")
    r = client.post("/api/courses/CSE.SIG.100/exam", json={"depth": "deep", "date": "2026-12-14", "materials": [],
                                                              "instructions": "Essee aina lopussa.", "build": False}).json()
    assert r["ok"]
    got = client.get("/api/courses/CSE.SIG.100").json()
    assert got["exam_settings"] == {"instructions": "Essee aina lopussa.", "date": "2026-12-14", "materials": [],
                                    "attachments": []}
    assert got["exam_depth"] == "deep"
    client.post("/api/courses/CSE.SIG.100/exam", json={"materials": None, "build": False})
    assert client.get("/api/courses/CSE.SIG.100").json()["exam_settings"]["materials"] is None   # all again


def test_a_pdf_attached_in_an_exam_form_takes_the_kind_chosen_there(app, client, home):
    from conftest import make_pdf
    pdf = make_pdf([["Omat kaavat", "N = 3.3/df"]])
    r = client.post("/api/courses/CSE.SIG.100/materials?name=omat.pdf&kind=sheet", content=pdf,
                    headers={"Content-Type": "application/pdf"}).json()
    assert r["ok"] and r["kind"] == "sheet"
    again = client.post("/api/courses/CSE.SIG.100/materials?name=omat.pdf&kind=exam", content=pdf,
                        headers={"Content-Type": "application/pdf"}).json()
    assert again["kind"] == "exam"                                  # the same file, now said to be a past exam
    assert client.post("/api/courses/CSE.SIG.100/materials?name=x.pdf&kind=bogus", content=pdf).json()["ok"] is False
