"""The library and what a lecture reads from it: library.json, the course name, progress markup."""
import json
import re

import notes
import publish
from conftest import write_page

CHECK = {"kind": "check", "title": "Kumpi?", "options": [{"text": "a"}, {"text": "b"}], "correct": 0}


def lecture(out, stem, title, day, **extra):
    return write_page(out, stem, title=title, rid=f"id-{stem}", courseKey="CSE.SIG.100", courseKeySet=True,
                      date=day, **extra)


def course(home):
    out = home / "lectures"
    lecture(out, "second", "Luento 2", "8.9.2026",
            steps=[{"kind": "intro", "paragraphs": ["x"]}, CHECK, {"kind": "done"}],
            i18n={"en": {"Luento 2": "Lecture 2"}})
    lecture(out, "first", "Luento 1", "1.9.2026")
    write_page(out, "vieras", title="Vierailija", rid="guest")
    write_page(out, "exam-comp-sgn-100-vt1", title="Välitentti 1", rid="exam-comp-sgn-100-vt1", exam=True,
               courseKey="CSE.SIG.100", courseKeySet=True,
               scope={"id": "vt1", "name": "Välitentti 1", "label": "1–2", "lectures": ["first", "second"]})
    notes.save_course(out, "CSE.SIG.100", {"course": "CSE.SIG.100", "name": "CSE.SIG.100 Signaalinkäsittelyn perusteet",
                                            "concepts": [{"name": "Näyte", "what": "arvo hetkellä t"}]})
    notes.write_index(out)
    return out


def test_library_json_gives_each_course_its_order_and_pages(home):
    out = course(home)
    lib = json.loads((out / "library.json").read_text(encoding="utf-8"))
    assert [c["key"] for c in lib["courses"]] == ["CSE.SIG.100"]          # "Muut" has no order to follow
    c = lib["courses"][0]
    assert c["name"] == "Signaalinkäsittelyn perusteet"
    assert [(ch["n"], ch["href"], ch["id"], ch["title"]) for ch in c["chapters"]] == [
        (1, "first.html", "id-first", "Luento 1"), (2, "second.html", "id-second", "Luento 2")]
    assert c["chapters"][1]["tr"] == {"en": "Lecture 2"} and "tr" not in c["chapters"][0]
    assert c["revisions"] == [{"href": "exam-comp-sgn-100-vt1.html", "id": "exam-comp-sgn-100-vt1",
                               "label": "Välitentti 1: luennot 1–2"}]
    assert c["review"] == f"review-{notes.slug('CSE.SIG.100')}.html" and (out / c["review"]).exists()
    assert c["glossary"] == f"glossary-{notes.slug('CSE.SIG.100')}.html" and (out / c["glossary"]).exists()


def test_library_json_is_not_taken_for_a_lecture(home):
    out = course(home)
    assert "library" not in [f.stem for f, _ in notes.read_pages(out)]
    notes.write_index(out)                                   # a second pass reads the folder it wrote
    assert len(json.loads((out / "library.json").read_text(encoding="utf-8"))["courses"][0]["chapters"]) == 2


def test_the_library_shows_the_course_name_and_what_each_row_needs(home):
    out = course(home)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "<p>Signaalinkäsittelyn perusteet</p>" in html              # the knowledge base's name, code left off
    assert 'data-id="id-first" data-v="' in html                       # stale progress is told apart by version
    assert '<span class="prog" hidden>' in html and 'id="resume"' in html
    assert 'data-t="steps" data-n="3">3 askelta<' in html               # not "3 · 1 ?"
    assert 'data-id="exam-comp-sgn-100-vt1"' in html                   # a revision can be picked up again too
    assert 'id="move"' not in html and "CompressionStream" not in html    # moving progress by code was taken out


def test_library_json_goes_up_before_the_library(home, monkeypatch):
    out = course(home)
    monkeypatch.setattr(publish, "LECTURES", out)
    for with_json in (False, True):
        sent = [rel for rel, _ in publish.local_files(with_json=with_json)]
        assert sent.count("library.json") == 1
        assert sent.index("library.json") == len(sent) - 2 and sent[-1] == "index.html"


def test_each_course_has_a_tile_and_a_book_of_its_own(home):
    out = course(home)
    write_page(out, "exam-math-101-k1", title="Kertaus kokeeseen", rid="exam-math-101-k1", exam=True,
               courseKey="MATH.101", courseKeySet=True, scope=None)      # a course with its exam but no lectures
    notes.write_index(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    spines = dict(re.findall(r'<button type="button" class="bk" data-book="([^"]+)"[^>]*style="--c:([^;"]+)', html))
    books = dict(re.findall(r'<section class="book[^"]*" id="book-[^"]+" data-book="([^"]+)" style="--c:([^"]+)"', html))
    assert spines == books and len(books) == 3                        # one tile per book, in the book's own colour
    assert '<span class="bk-code">CSE.SIG.100</span><span class="bk-name">Signaalinkäsittelyn perusteet</span>' in html
    assert '<span class="bk-t"><span class="bk-name">MATH.101</span></span></button>' in html   # no name, no lectures
    assert '<span class="bk-tag"><span class="tally"></span><span data-t="chapters" data-n="2">2 luentoa</span></span>' in html
    empty = re.search(r'<section class="book unnamed empty"[^>]*data-book="([^"]+)"', html)
    assert empty and empty.group(1) == notes.slug("MATH.101")
    assert html.count('data-t="tocHead">Luennot</h3>') == 2           # no contents page for a book with no chapters
    assert 'data-t="glossLink">Käsitteet</a>' in html                  # plain words, no arrow


def test_a_course_colour_stays_when_another_course_arrives(home):
    out = course(home)
    first = re.search(r'data-book="csesig100" style="--c:([^"]+)"', (out / "index.html").read_text(encoding="utf-8"))
    write_page(out, "other", title="Luento 1", rid="id-other", courseKey="AAA.100", courseKeySet=True, date="2.9.2026")
    notes.write_index(out)
    again = re.search(r'data-book="csesig100" style="--c:([^"]+)"', (out / "index.html").read_text(encoding="utf-8"))
    assert first and again and first.group(1) == again.group(1)


def test_a_book_title_leaves_out_the_code_and_the_lecture_hall():
    title = notes.course_title
    assert title("CSE SIG 100 Signaalinkäsittelyn perusteet", "CSE.SIG.100") == "Signaalinkäsittelyn perusteet"
    assert title("LS103 – Teknologiajohtamisen perusteet", "TBM.010") == "Teknologiajohtamisen perusteet"
    assert title("TBM.010 LS103 – Teknologiajohtamisen perusteet", "TBM.010") == "Teknologiajohtamisen perusteet"
    assert title("Signaalinkäsittely (LS104)", "CSE.SIG.100") == "Signaalinkäsittely"
    assert title("cse.sig.100: Signaalit", "CSE.SIG.100") == "Signaalit"
    assert title("Fysiikka 1: Mekaniikka", "PHYS.1010") == "Fysiikka 1: Mekaniikka"
    assert title("Data-analyysi LS104-luennot", "DSC.100") == "Data-analyysi LS104-luennot"
    assert title("CSE SIG 100", "CSE.SIG.100") == "" and title("PK202", "X.100") == ""


def test_each_lecture_is_a_numbered_step_on_its_course_path(home):
    out = course(home)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<span class="node" aria-hidden="true"><b>1</b></span><div class="ncard"><a href="first.html">' in html
    assert '<span class="sides"><a class="side read" href="second.html#read"' in html


def test_fonts_stay_online_until_the_vendored_set_has_them(home):
    out = home / "lectures"
    (out / "vendor").mkdir(parents=True)
    (out / "vendor" / "katex.min.css").write_text("", encoding="utf-8")
    link = '<link href="https://fonts.googleapis.com/css2?family=Lexend:wght@400;600&display=swap" rel="stylesheet">'
    (out / "vendor" / "fonts.css").write_text("@font-face { font-family: 'Archivo'; }", encoding="utf-8")
    assert link in notes.local_assets(link, out)                      # an older vendor/ without Lexend
    (out / "vendor" / "fonts.css").write_text("@font-face { font-family: 'Lexend'; }", encoding="utf-8")
    assert notes.local_assets(link, out) == '<link rel="stylesheet" href="vendor/fonts.css">'


def test_pages_and_library_are_redrawn_once_after_an_update(tmp_path, monkeypatch):
    import notes
    calls = []
    monkeypatch.setattr(notes, "respread_all", lambda out, respread=True: calls.append(respread))
    (tmp_path / "luento-1.json").write_text("{}", encoding="utf-8")
    assert notes.refresh_site(tmp_path) and calls == [False]          # redrawn, answers left where they are
    assert not notes.refresh_site(tmp_path) and calls == [False]      # and not again until the code changes
    (tmp_path / ".site-version").write_text("old", encoding="utf-8")
    assert notes.refresh_site(tmp_path) and len(calls) == 2
