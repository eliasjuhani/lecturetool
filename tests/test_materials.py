"""A course's slides and past exams (PDFs), the lecture pages written with them, problem steps, and
välitentit: revision pages over lectures x-y with a printable summary."""
import json, sys

import pytest

import materials
import notes
from conftest import make_pdf, write_page, write_run
from test_app import add_job, app, client  # noqa: F401  (fixtures)

KEY = "CSE.SIG.100"
TOPICS = {
    "l1": "signaali näyte analoginen digitaalinen muunnin mikrofoni jännite esisuodin kvantisointi bitti",
    "l2": "näytteenotto taajuus nyquist laskostuminen alias näytteenottotaajuus sinisignaali rajataajuus",
    "l3": "fourier muunnos diskreetti taajuustaso spektri ikkuna dft fft kompleksi eksponentti vaihe",
    "l4": "suodin fir impulssivaste konvoluutio kerroin ikkunamenetelmä kaistanpäästö alipäästö viive",
}


def lecture(out, stem, n, words, **extra):
    """A lecture page of the course whose text is about `words`, dated so it sorts as lecture n."""
    page = write_page(out, stem, title=f"Luento {n}", rid=f"rec-{stem}", courseKey=KEY, courseKeySet=True,
                      date=f"2026-09-0{n}", **extra)
    page["steps"][1]["blocks"] = [{"type": "p", "text": " ".join([words] * 6)}]
    page["steps"].insert(2, {"kind": "check", "title": f"Kysymys {n}", "options": [{"text": "a"}, {"text": "b"}],
                             "correct": 0})
    (out / f"{stem}.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    return page


@pytest.fixture
def course(home):
    out = home / "lectures"
    for n, (stem, words) in enumerate(TOPICS.items(), 1):
        lecture(out, stem, n, words)
    return out


def test_a_pdf_is_kept_with_its_text_and_what_it_is(home):
    out = home / "lectures"
    data = make_pdf([["Tentti 12.10.2024", "Tehtävä 1 (6 p)", "Laske näytteenottotaajuus."], ["Tehtävä 2 (6 p)"]])
    item, fresh = materials.add_pdf(out, KEY, data, "Tentti_2024.pdf")
    assert fresh and item["kind"] == "exam" and item["year"] == "2024" and item["pages"] == 2
    assert materials.read_text(out, KEY, item)[0].startswith("Tentti 12.10.2024")
    assert (materials.course_dir(out, KEY) / f"{item['id']}.pdf").read_bytes() == data
    again, fresh = materials.add_pdf(out, KEY, data, "copy.pdf")          # the same file twice
    assert not fresh and again["id"] == item["id"] and len(materials.load_materials(out, KEY)) == 1
    with pytest.raises(ValueError):
        materials.add_pdf(out, KEY, b"<html>not a pdf</html>", "x.pdf")


@pytest.mark.parametrize("name, kind, midterm", [
    ("Luento 3 kalvot.pdf", "slides", False),
    ("Välikoe_1_2023.pdf", "exam", True),
    ("vk2-ratkaisut.pdf", "exam", True),
    ("Harjoitus 4.pdf", "exercise", False),
    ("Luentotentti syksy.pdf", "exam", False),
])
def test_the_kind_comes_from_the_name(home, name, kind, midterm):
    item, _ = materials.add_pdf(home / "lectures", KEY, make_pdf([[name]]), name)
    assert (item["kind"], item["midterm"]) == (kind, midterm)


def test_a_whole_course_deck_is_split_between_its_lectures(course):
    pages = [["Johdatus signaalinkäsittelyyn 2026"]]
    for words in TOPICS.values():
        pages += [[" ".join(words.split()[k:k + 5])] for k in range(0, 10, 3)] + [["Kysymyksiä?"]]
    item, _ = materials.add_pdf(course, KEY, make_pdf(pages), "kalvot.pdf")
    materials.relink(course, KEY, notes.lecture_docs(course, KEY))
    links = {l["lecture"]: l["pages"] for l in materials.load_materials(course, KEY)[0]["links"]}
    assert list(links) == ["l1", "l2", "l3", "l4"]
    assert links["l2"][0] > links["l1"][1] and links["l4"][1] <= len(pages)
    assert all(l["auto"] for l in materials.load_materials(course, KEY)[0]["links"])


def test_links_set_by_hand_are_kept(course):
    item, _ = materials.add_pdf(course, KEY, make_pdf([[TOPICS["l3"]], [TOPICS["l3"]]]), "kalvot.pdf")
    materials.update_item(course, KEY, item["id"], links=[{"lecture": "l1", "pages": [1, 2]}])
    materials.relink(course, KEY, notes.lecture_docs(course, KEY))
    [kept] = materials.load_materials(course, KEY)[0]["links"]
    assert kept == {"lecture": "l1", "pages": [1, 2], "auto": False}
    assert materials.slides_for(course, KEY, "l1")[0][1] == [1, 2]


def test_a_new_lecture_finds_its_slides_while_it_is_written(course):
    words = "kvanttimekaniikka aaltofunktio schrödinger operaattori ominaisarvo tila superpositio mittaus"
    item, _ = materials.add_pdf(course, KEY, make_pdf([[TOPICS["l4"]], [words], [words], ["Kiitos"]]), "kalvot.pdf")
    found = notes.lecture_slides(course, KEY, "l5", transcript=" ".join([words] * 20), day="2026-09-09")
    assert [(m["id"], pages) for m, pages in found] == [(item["id"], [2, 3])]
    saved = materials.load_materials(course, KEY)[0]["links"]
    assert {"lecture": "l5", "pages": [2, 3]} in [{k: l[k] for k in ("lecture", "pages")} for l in saved]


def test_parse_range():
    assert materials.parse_range("1-3, 5", 6) == [1, 2, 3, 5]
    assert materials.parse_range("4–2", 6) == [2, 3, 4]
    assert materials.range_label([1, 2, 3, 5]) == "1–3, 5"
    with pytest.raises(ValueError):
        materials.parse_range("yksi", 6)


def test_problem_steps_are_kept_whole_or_read_as_lessons():
    page = notes.normalize_page({"title": "x", "steps": [
        {"kind": "problem", "title": "T1", "points": "6", "hints": "katso kaavaa",
         "statement": [{"type": "p", "text": "Laske."}], "solution": ["Ensin.", {"type": "math", "tex": "x=2"}]},
        {"kind": "problem", "title": "Puolikas", "statement": [{"type": "p", "text": "Vain tehtävä."}]},
    ]})
    whole, half = page["steps"][0], page["steps"][1]
    assert whole["kind"] == "problem" and whole["points"] == 6 and whole["hints"] == ["katso kaavaa"]
    assert whole["solution"][0] == {"type": "p", "text": "Ensin."}
    assert half["kind"] == "lesson" and half["blocks"][0]["text"] == "Vain tehtävä."


# ---------- building with the stand-in model ----------

REVISION = {
    "course": KEY, "title": "Välitentti 1: kertaus", "language": "fi", "ui": {},
    "steps": [{"kind": "intro", "paragraphs": ["Kertaus."]},
              {"kind": "lesson", "section": "Näytteistys", "title": "Nyquist", "blocks": [{"type": "p", "text": "fs > 2f"}]},
              {"kind": "problem", "title": "Tentti 2024 t. 1", "source": "Tentti 2024 · tehtävä 1", "points": 6,
               "statement": [{"type": "p", "text": "Mikä fs?"}], "hints": ["Nyquist"],
               "solution": [{"type": "p", "text": "fs = 2 · 4 kHz"}, {"type": "p", "text": "8 kHz"}]},
              {"kind": "done"}],
    "recap": [{"head": "Nyquist", "body": "fs > 2 fmax"}],
}
SHEET = {"formulas": [{"tex": "f_s > 2 f_{max}", "what": "näytteenottoehto", "lecture": "L2"}],
         "concepts": [{"name": "Laskostuminen", "what": "liian harva näytteistys"}],
         "checklist": ["Osaan laskea fs:n"], "practice": [{"title": "fs kun fmax=3 kHz?", "answer": "yli 6 kHz", "points": "3"}]}


class Model:
    """Remembers what it was asked; answers a revision page and its summary."""
    def __init__(self):
        self.prompts = []

    def __call__(self, prompt, schema=None, label=None):
        self.prompts.append((label, prompt))
        if label == "sheet":
            return json.loads(json.dumps(SHEET))
        if prompt.startswith("Translate each string"):
            return {"t": json.loads(prompt[prompt.index("["):])}
        return json.loads(json.dumps(REVISION))


def kb(out):
    notes.save_course(out, KEY, {"name": "Johdatus signaalinkäsittelyyn", "concepts": [
        {"name": "Näyte", "what": "arvo hetkellä", "lectures": ["l1.html"]},
        {"name": "Nyquist", "what": "fs > 2 fmax", "lectures": ["l2.html"], "depends": ["Näyte"]},
        {"name": "DFT", "what": "taajuustaso", "lectures": ["l3.html"]},
        {"name": "FIR", "what": "suodin", "lectures": ["l4.html"]}], "threads": [], "pitfalls": ["alias"]})


def run_notes(monkeypatch, model, *argv):
    monkeypatch.setattr(notes, "make_ask", lambda args: model)
    monkeypatch.setattr(sys, "argv", ["notes.py", *argv])
    notes.main()


def test_a_välitentti_covers_only_its_lectures(course, monkeypatch):
    kb(course)
    exam, _ = materials.add_pdf(course, KEY, make_pdf([["Välikoe 2024", "Tehtävä 1 (6 p) Nyquist"]]), "Välikoe 2024.pdf")
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--lectures", "2-3", "--name", "Välitentti 1", "--out", str(course))
    prompt = next(p for label, p in model.prompts if label == "exam")
    covered = json.loads(prompt[prompt.index("\nTHE LECTURES IT COVERS ("):].split("\n", 3)[2])
    assert [x["lecture"] for x in covered] == [2, 3]
    assert '"Nyquist"' in prompt and '"DFT"' in prompt and '"FIR"' not in prompt
    assert '"background": [{"name": "Näyte"' in prompt              # what lecture 2 builds on, kept apart
    assert "PAST EXAMS AND EXERCISES" in prompt and "Välikoe 2024" in prompt   # a past midterm, picked by default
    page = json.loads((course / f"exam-{notes.slug(KEY)}-vt1.json").read_text(encoding="utf-8"))
    assert page["scope"] == {"id": "vt1", "name": "Välitentti 1", "label": "2–3", "date": "", "lectures": ["l2", "l3"]}
    assert page["sheet"]["practice"][0]["points"] == 3 and page["sheet"]["checklist"] == [{"text": "Osaan laskea fs:n"}]
    assert [s["kind"] for s in page["steps"]].count("problem") == 1
    [saved] = materials.load_assessments(course, KEY)
    assert saved["page"] == f"exam-{notes.slug(KEY)}-vt1.html" and set(saved["built_from"]) == {"l2", "l3"}
    index = (course / "index.html").read_text(encoding="utf-8")
    assert "Välitentti 1: luennot 2–3" in index
    review = (course / f"review-{notes.slug(KEY)}.html").read_text(encoding="utf-8")
    assert '"hrefs": ["l2.html", "l3.html"]' in review


def test_the_whole_course_exam_uses_every_past_exam_and_no_lectures_slides(course, monkeypatch):
    """The knowledge base already holds what the lectures taught; slides matched to a lecture add nothing."""
    kb(course)
    materials.add_pdf(course, KEY, make_pdf([["Tentti 2023", "Tehtävä 1 (6 p)"]]), "Tentti 2023.pdf")
    deck, _ = materials.add_pdf(course, KEY, make_pdf([[TOPICS["l2"]]]), "kalvot.pdf")
    materials.update_item(course, KEY, deck["id"], links=[{"lecture": "l2", "pages": [1, 1]}])
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--out", str(course))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "Tentti 2023" in prompt and "THE LECTURES IT COVERS" not in prompt
    assert "SLIDES" not in prompt and "THE COURSE MATERIALS" not in prompt and "nyquist" not in prompt
    assert (course / f"exam-{notes.slug(KEY)}.html").exists()


def test_a_lecture_is_written_with_its_slides(home, monkeypatch):
    out = home / "lectures"
    run = write_run(home, "rec-new", title="Luento 1", channel="CSE.SIG.100 Luennot", duration=5400)
    (run / "batched.json").write_text(json.dumps({"segments": [
        {"start": 0, "end": 5, "text": " ".join([TOPICS["l2"]] * 20)}]}), encoding="utf-8")
    deck, _ = materials.add_pdf(out, KEY, make_pdf([["Otsikko"], [TOPICS["l2"]], [TOPICS["l2"]]]), "kalvot.pdf")
    import test_build
    seen = []
    def ask(prompt, schema=None, label=None):
        seen.append((label, prompt))
        return test_build.fake_ask(prompt, schema, label)
    monkeypatch.setattr(notes, "make_ask", lambda args: ask)
    monkeypatch.setattr(sys, "argv", ["notes.py", str(run), "--out", str(out), "--course-key", KEY, "--no-translate"])
    notes.main()
    build = next(p for label, p in seen if label == "page")
    verify = next(p for label, p in seen if label == "verify")
    assert "THE LECTURER'S SLIDES FOR THIS LECTURE" in build and "[s. 2]" in build
    assert "SLIDES" in verify
    page = json.loads((out / "luento-1.json").read_text(encoding="utf-8"))
    assert page["slides"][0]["id"] == deck["id"]


# ---------- the app ----------

def test_uploading_and_linking_through_the_app(app, client, course):
    data = make_pdf([[TOPICS["l3"]], [TOPICS["l3"]]])
    r = client.post(f"/api/courses/{KEY}/materials?name=Luento3_kalvot.pdf", content=data,
                    headers={"Content-Type": "application/pdf"}).json()
    assert r["ok"] and "kalvot" in r["message"]
    assert client.post(f"/api/courses/{KEY}/materials?name=x.pdf", content=b"nope").json()["ok"] is False
    d = client.get(f"/api/courses/{KEY}").json()
    [m] = d["materials"]
    assert m["links"][0]["lecture"] == "l3" and m["url"].endswith(".pdf")
    assert next(ch for ch in d["chapters"] if ch["stem"] == "l3")["slides"][0]["id"] == m["id"]
    assert client.post(f"/api/courses/{KEY}/materials/{m['id']}", json={"kind": "exam", "year": "2021"}).json()["ok"]
    assert client.get(f"/api/courses/{KEY}").json()["materials"][0]["kind"] == "exam"
    assert client.post(f"/api/courses/{KEY}/materials/nope", json={"kind": "exam"}).status_code == 400
    assert client.delete(f"/api/courses/{KEY}/materials/{m['id']}").json()["ok"]
    assert client.get(f"/api/courses/{KEY}").json()["materials"] == []


def test_välitentit_through_the_app(app, client, course):
    r = client.post(f"/api/courses/{KEY}/assessments", json={"name": "Välitentti 1", "lectures": ["l3", "l1", "zzz"],
                                                               "date": "2026-10-15"}).json()
    assert r["ok"] and r["id"] == "vt1"
    [a] = client.get(f"/api/courses/{KEY}").json()["assessments"]
    assert (a["lectures"], a["label"], a["page"], a["stale"]) == (["l1", "l3"], "1, 3", "", False)
    job = client.post(f"/api/courses/{KEY}/assessments/vt1/build").json()
    again = client.post(f"/api/courses/{KEY}/assessments/vt1/build").json()
    whole = client.post(f"/api/courses/{KEY}/exam").json()
    assert job["job"] == again["job"] != whole["job"]            # one per välitentti, apart from the whole exam
    cmd = app.notes_cmd(app.job_row(job["job"]), "deepseek-v4-pro")
    assert cmd[cmd.index("--assessment") + 1] == "vt1"
    # built, then a lecture in its range is rewritten: it shows as out of date
    materials.mark_built(course, KEY, "vt1", "exam-x-vt1.html", {"l1": notes.page_version(json.loads(
        (course / "l1.json").read_text(encoding="utf-8"))), "l3": "old"})
    (course / "exam-x-vt1.html").write_text("<html></html>", encoding="utf-8")
    [a] = client.get(f"/api/courses/{KEY}").json()["assessments"]
    assert a["page"] == "exam-x-vt1.html" and a["stale"] is True
    assert client.delete(f"/api/courses/{KEY}/assessments/vt1").json()["ok"]
    assert not (course / "exam-x-vt1.html").exists()
    assert client.post(f"/api/courses/{KEY}/assessments", json={"lectures": []}).json()["ok"] is False


@pytest.mark.parametrize("name", ["Kurssikirja 2025.pdf", "luentomoniste.pdf", "Signals_textbook.pdf",
                                  "Lecture notes.pdf", "Oppenheim book.pdf"])
def test_a_course_book_is_told_by_its_name(name):
    assert materials.guess_kind(name, ["teksti " * 300] * 3) == "book"


def test_a_long_full_pdf_without_a_telling_name_is_a_book():
    assert materials.guess_kind("Oppenheim.pdf", ["sana " * 400] * 120) == "book"
    assert materials.guess_kind("notebook.pdf", ["sana " * 400] * 3) == "other"     # a Jupyter notebook is no book


def test_the_book_pages_like_a_lecture_are_found_for_it(home):
    out = home / "lectures"
    pages = [["johdanto kurssiin"], [TOPICS["l1"]], [TOPICS["l2"]], [TOPICS["l2"] + " esimerkki"],
             [TOPICS["l3"]], [TOPICS["l4"]]]
    book, _ = materials.add_pdf(out, KEY, make_pdf(pages), "kurssikirja.pdf")
    assert book["kind"] == "book"
    found = materials.relevant_pages(out, KEY, " ".join([TOPICS["l2"]] * 10))
    assert found and found[0][0]["id"] == book["id"] and set(found[0][1]) == {3, 4}
    text = materials.pages_block(out, KEY, found)
    assert "(kurssikirja)" in text and "[s. 3]" in text and "[s. 6]" not in text
    assert materials.relevant_pages(out, KEY, "aivan muuta sisältöä kuten kokkaus resepti uuni") == []


def test_a_lecture_is_written_with_the_book_pages_that_fit_it(home, monkeypatch):
    out = home / "lectures"
    run = write_run(home, "rec-book", title="Luento 1", channel="CSE.SIG.100 Luennot", duration=5400)
    (run / "batched.json").write_text(json.dumps({"segments": [
        {"start": 0, "end": 5, "text": " ".join([TOPICS["l3"]] * 20)}]}), encoding="utf-8")
    book, _ = materials.add_pdf(out, KEY, make_pdf([[TOPICS["l1"]], [TOPICS["l3"]], [TOPICS["l4"]]]), "kurssikirja.pdf")
    tasks, _ = materials.add_pdf(out, KEY, make_pdf([[TOPICS["l3"] + " matlab fft"]]), "harjoitus 3.pdf")
    import test_build
    seen = []
    def ask(prompt, schema=None, label=None):
        seen.append((label, prompt))
        return test_build.fake_ask(prompt, schema, label)
    monkeypatch.setattr(notes, "make_ask", lambda args: ask)
    monkeypatch.setattr(sys, "argv", ["notes.py", str(run), "--out", str(out), "--course-key", KEY, "--no-translate"])
    notes.main()
    build = next(p for label, p in seen if label == "page")
    assert "COURSE MATERIAL THAT MAY FIT THIS LECTURE" in build
    assert "(kurssikirja)" in build and "(harjoitukset)" in build and "matlab fft" in build
    page = json.loads((out / "luento-1.json").read_text(encoding="utf-8"))
    assert {m["id"]: m["pages"] for m in page["material"]} == {book["id"]: [2], tasks["id"]: [1]}


def test_what_you_know_about_the_exam_and_the_cheat_sheet_shape_the_revision(course, monkeypatch):
    kb(course)
    materials.add_pdf(course, KEY, make_pdf([["Tentti 2023", "Tehtävä 1 (6 p)"]]), "Tentti 2023.pdf")
    sheet, _ = materials.add_pdf(course, KEY, make_pdf([["Kaavakokoelma", "X[k] = sum x[n] e^-j2pikn/N"]]),
                                 "Tentin kaavakokoelma.pdf")
    assert sheet["kind"] == "sheet"                                 # by its name, before "tentti"
    model = Model()
    said = "Tehtävä 1 on aina näytteenottoteoreeman johto.\nNeljä laskutehtävää."
    run_notes(monkeypatch, model, "--exam", KEY, "--out", str(course), "--instructions", said)
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "WHAT THE STUDENT KNOWS ABOUT THIS EXAM" in prompt and "näytteenottoteoreeman johto" in prompt
    assert "THE CHEAT SHEET THE STUDENT MAY TAKE TO THE EXAM" in prompt and "X[k] = sum" in prompt
    assert materials.exam_settings(course, KEY)["instructions"] == said          # kept for the next writing
    # a cheat sheet left out by hand stays out; so does a past exam
    materials.save_exam_settings(course, KEY, {"materials": [], "date": "2026-12-14"})
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--out", str(course))
    prompt = next(p for label, p in model.prompts if label == "exam")
    assert "CHEAT SHEET" not in prompt and "Tentti 2023" not in prompt and "on 2026-12-14" in prompt


def test_a_practice_exam_carries_its_own_instructions_and_the_exams(course, monkeypatch):
    kb(course)
    materials.save_exam_settings(course, KEY, {"instructions": "Kaavakokoelma saa olla mukana."})
    model = Model()
    run_notes(monkeypatch, model, "--exam", KEY, "--practice", "new", "--types", "calc", "--out", str(course),
              "--instructions", "Vain laskutehtäviä, 6 p kukin.")
    prompt = next(p for label, p in model.prompts if label == "practice")
    assert "Vain laskutehtäviä, 6 p kukin." in prompt and "Kaavakokoelma saa olla mukana." in prompt
    [p] = materials.load_practice(course, KEY)
    assert p["instructions"] == "Vain laskutehtäviä, 6 p kukin."
