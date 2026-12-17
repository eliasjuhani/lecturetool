"""notes.py end to end with a stand-in model: build, fact-check, course knowledge, reading text,
translation, rendering and the library, exactly as a queued lecture goes through them."""
import json, sys

import pytest

import notes
from conftest import write_run

PAGE = {
    "course": "CSE.SIG.100 · Luento 2", "title": "Näytteenottoteoreema", "language": "fi", "ui": {},
    "steps": [
        {"kind": "intro", "paragraphs": ["Mitä tällä luennolla opitaan."], "facts": []},
        {"kind": "lesson", "section": "Näytteistys", "title": "Teoreema", "start": 60,
         "blocks": [{"type": "p", "text": "Näytteenottotaajuuden on oltava yli kaksinkertainen."},
                    {"type": "math", "tex": "f_s > 2 f_{max}", "cap": "ehto"}]},
        {"kind": "check", "title": "Mikä on ehto?", "options": [{"text": "fs > 2f"}, {"text": "fs = f", "why": "ei"}],
         "correct": 0, "right": "Oikein."},
        {"kind": "done"},
    ],
    "recap": [{"head": "Ehto", "body": "fs > 2 fmax"}],
}


def fake_ask(prompt, schema=None, label=None):
    if prompt.startswith("You are fact-checking"):
        return {"issues": []}
    if prompt.startswith("You keep a running knowledge base"):
        return {"name": "Johdatus signaalinkäsittelyyn",
                "concepts": [{"name": "Näytteenottoteoreema", "what": "fs > 2 fmax", "lectures": ["x.html"]}]}
    if prompt.startswith("Below is an interactive study walkthrough"):
        return {"lead": "Tiivis teksti.", "sections": [{"title": "Näytteistys", "step": 1,
                                                        "blocks": [{"type": "p", "text": "Ehto on fs > 2 fmax."}]}]}
    if prompt.startswith("Translate each string"):
        strings = json.loads(prompt[prompt.index("["):])
        return {"t": strings}
    return json.loads(json.dumps(PAGE))


@pytest.fixture
def built(home, monkeypatch):
    run = write_run(home, "fbd72b25-6f16-439b-97ea-b4ab006a77d1", title="Luennot To 3.9.2026 LS104",
                    channel="Luennot", duration=5400, timestamp=1_756_900_000)
    (run / "batched.json").write_text(json.dumps({"segments": [{"start": 0, "end": 5, "text": "Aloitetaan."}]}),
                                      encoding="utf-8")
    monkeypatch.setattr(notes, "make_ask", lambda args: fake_ask)
    return home, run


def run_notes(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["notes.py", *argv])
    notes.main()


def test_a_lecture_goes_all_the_way_through(built, monkeypatch):
    home, run = built
    out = home / "lectures"
    run_notes(monkeypatch, str(run), "--out", str(out), "--course-key", "CSE.SIG.100")
    page = json.loads((out / "luennot-to-392026-ls104.json").read_text(encoding="utf-8"))
    assert page["courseKey"] == "CSE.SIG.100" and page["courseKeySet"] is True
    assert page["paper"]["sections"]
    assert (out / "luennot-to-392026-ls104.html").exists()
    assert "CSE.SIG.100" in (out / "index.html").read_text(encoding="utf-8")
    kb = json.loads((out / "courses" / "CSE.SIG.100.json").read_text(encoding="utf-8"))
    assert kb["concepts"][0]["name"] == "Näytteenottoteoreema"


def test_without_a_hand_chosen_course_the_hall_is_not_used(built, monkeypatch):
    home, run = built
    out = home / "lectures"
    run_notes(monkeypatch, str(run), "--out", str(out), "--no-course")
    page = json.loads((out / "luennot-to-392026-ls104.json").read_text(encoding="utf-8"))
    # the model's course line names the real course; the hall in the title never wins
    assert page.get("courseKey") == "CSE.SIG.100"


def test_rebuilding_keeps_the_same_file(built, monkeypatch):
    home, run = built
    out = home / "lectures"
    run_notes(monkeypatch, str(run), "--out", str(out), "--no-course")
    info = json.loads((run.parent / "info.json").read_text(encoding="utf-8"))
    info["title"] = "Renamed in Panopto"
    (run.parent / "info.json").write_text(json.dumps(info), encoding="utf-8")
    run_notes(monkeypatch, str(run), "--out", str(out), "--no-course")
    assert [f.name for f, _ in notes.read_pages(out)] == ["luennot-to-392026-ls104.json"]


def test_rebuild_course_starts_the_knowledge_over(built, monkeypatch):
    home, run = built
    out = home / "lectures"
    run_notes(monkeypatch, str(run), "--out", str(out), "--course-key", "CSE.SIG.100")
    kb = out / "courses" / "CSE.SIG.100.json"
    data = json.loads(kb.read_text(encoding="utf-8"))
    data["concepts"].append({"name": "From another course", "what": "mixed in"})
    data["uses"] = "Python"
    kb.write_text(json.dumps(data), encoding="utf-8")
    run_notes(monkeypatch, "--rebuild-course", "CSE.SIG.100", "--out", str(out))
    rebuilt = json.loads(kb.read_text(encoding="utf-8"))
    assert [c["name"] for c in rebuilt["concepts"]] == ["Näytteenottoteoreema"]
    assert rebuilt["uses"] == "Python"                              # typed by hand: carried over
    assert list((out / "courses").glob("CSE.SIG.100.json.bak-*"))  # the old one kept beside it


def test_a_page_carries_its_language_and_the_current_layout(home):
    out = home / "lectures"
    page = notes.normalize_page(json.loads(json.dumps(PAGE)))
    html = notes.render_page(page, out, "sivu").read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>\n<html lang=\"fi\">")      # hyphenation works before any script runs
    assert 'id="densbtn"' in html and 'id="modesummary"' in html
    assert 'id="sheet"' not in html                                     # printing prints the paper now
    english = notes.render_page({**page, "language": "en"}, out, "page").read_text(encoding="utf-8")
    assert '<html lang="en">' in english
