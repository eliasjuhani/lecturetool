"""Figures from the slides and the book: found on their pages, cut out once, offered to the page, and
copied beside the page that shows them (and published with it)."""
import json, shutil
from pathlib import Path

import pytest

import materials
import notes

DECK = Path(__file__).parent / "fixtures" / "deck.pdf"      # made by fixtures/make_deck.py
KEY = "CSE.SIG.100"


@pytest.fixture
def deck(home):
    """The demo deck stored as a course's slides: a title slide, a plot, a photo, a text slide and a
    block diagram, each under the same header bar and logo."""
    out = home / "lectures"
    item = {"id": "m0123456789", "file": "m0123456789.pdf", "label": "Luento 3 kalvot", "kind": "slides", "pages": 5}
    folder = materials.course_dir(out, KEY)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DECK, folder / item["file"])
    materials.write_text(folder / f"{item['id']}.txt", materials.extract_pages(folder / item["file"]))
    return out, item


def test_figures_are_found_and_the_decoration_and_text_slides_are_not():
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(str(DECK))
    template = materials._template(pdf, len(pdf))
    found = [materials.find_figures(pdf[i], template) for i in range(len(pdf))]
    assert [len(f) for f in found] == [0, 1, 1, 0, 1]      # the bar and logo on every page are not figures
    l, b, r, t = found[1][0]
    assert r - l > 300 and t - b > 180                      # the whole plot, with its axis labels


def test_candidates_carry_what_a_model_needs_to_place_them(deck):
    out, item = deck
    cands = materials.figure_candidates(out, KEY, [(item, [1, 2, 3, 4, 5])])
    assert [f["page"] for _, f in cands] == [2, 3, 5]
    plot = cands[0][1]
    assert "x(t)" in plot["words"] and plot["head"].startswith("Vaimeneva")
    assert plot["w"] >= 1000 and materials.figure_file(out, KEY, plot["file"])
    block = materials.figures_block(cands)
    assert block.startswith("[K1] Luento 3 kalvot (kalvot), s. 2") and "[K3]" in block
    # a photo has no words of its own: where it sits and its caption tell it apart
    assert "of the page" in block and 'text under it: "Mittausjärjestely laboratoriossa."' in block
    # worked out once: the second time reads the index instead of the PDF
    index = materials.course_dir(out, KEY) / "figs" / f"{item['id']}.json"
    before = index.stat().st_mtime_ns
    assert materials.figure_candidates(out, KEY, [(item, [2, 3])]) and index.stat().st_mtime_ns == before


def test_the_page_shows_the_figures_it_chose_and_drops_made_up_ones(deck):
    out, item = deck
    cands = materials.figure_candidates(out, KEY, [(item, [2, 3, 5])])
    (out / "fig").mkdir(exist_ok=True)
    (out / "fig" / "luento-3-9.webp").write_bytes(b"old")          # from this page's last writing
    page = {"steps": [
        {"kind": "lesson", "blocks": [{"type": "p", "text": "x"},
                                      {"type": "figure", "kind": "image", "src": "K2", "caption": "Mittaus"},
                                      {"type": "figure", "kind": "image", "src": "K9", "caption": "keksitty"}]},
        {"kind": "lesson", "anchor": {"type": "figure", "kind": "image", "src": "[k2]"}, "blocks": []},
        {"kind": "lesson", "blocks": [{"type": "figure", "kind": "plot", "series": []}]}]}
    assert notes.attach_figures(page, cands, out, KEY, "luento-3") == 1
    shown = page["steps"][0]["blocks"]
    assert len(shown) == 2 and shown[1]["src"] == "fig/luento-3-1.webp"
    assert shown[1]["origin"] == {"deck": "Luento 3 kalvot", "page": 3} and shown[1]["w"] > 0
    assert page["steps"][1]["anchor"]["src"] == "fig/luento-3-1.webp"       # the same figure, copied once
    assert page["steps"][2]["blocks"][0]["kind"] == "plot"
    assert sorted(p.name for p in (out / "fig").iterdir()) == ["luento-3-1.webp"]


def test_an_id_nobody_offered_leaves_no_empty_figure(home):
    page = {"steps": [{"kind": "lesson", "anchor": {"type": "figure", "kind": "image", "src": "K1"}, "blocks": []}]}
    assert notes.attach_figures(page, [], home / "lectures", KEY, "x") == 0
    assert "anchor" not in page["steps"][0]


def test_the_figures_go_to_the_site_with_the_pages(home, monkeypatch):
    import publish
    lectures = home / "lectures"
    (lectures / "fig").mkdir(parents=True, exist_ok=True)
    (lectures / "fig" / "luento-3-1.webp").write_bytes(b"x")
    (lectures / "luento-3.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(publish, "LECTURES", lectures)
    sent = [rel for rel, _ in publish.local_files(with_json=False)]
    assert "fig/luento-3-1.webp" in sent and sent.index("fig/luento-3-1.webp") < sent.index("luento-3.html")


def test_the_figure_id_reaches_the_schema_and_never_the_translator():
    kinds = notes.BLOCK["properties"]["kind"]["enum"]
    assert "image" in kinds and "src" in notes.BLOCK["properties"]
    assert "origin" not in notes.TEXT_KEYS and "deck" not in notes.TEXT_KEYS and "src" not in notes.TEXT_KEYS


@pytest.mark.parametrize("linked", [True, False])
def test_a_lecture_written_with_its_slides_shows_their_figures(home, monkeypatch, linked):
    """From the uploaded deck to the page: the figures are offered to the model, the one it picks is copied
    beside the page, and the page shows it. With the deck linked to the lecture, and without (then the slide
    pages most like the lecture are used)."""
    import sys
    import test_build
    from conftest import write_run
    out = home / "lectures"
    words = "vaimeneva värähtely mittaus laboratoriossa lohkokaavio suodin signaali järjestelmä"
    run = write_run(home, "rec-fig", title="Luento 3", channel="CSE.SIG.100 Luennot", duration=5400)
    (run / "batched.json").write_text(json.dumps({"segments": [{"start": 0, "end": 5, "text": " ".join([words] * 30)}]}),
                                      encoding="utf-8")
    deck, _ = materials.add_pdf(out, KEY, DECK.read_bytes(), "Luento 3 kalvot.pdf")
    if linked:
        materials.update_item(out, KEY, deck["id"], links=[{"lecture": "luento-3", "pages": [1, 5]}])
    seen = []

    def ask(prompt, schema=None, label=None):
        seen.append((label, prompt))
        page = test_build.fake_ask(prompt, schema, label)
        if label == "page":
            lesson = next(st for st in page["steps"] if st.get("kind") == "lesson")
            lesson["blocks"].append({"type": "figure", "kind": "image", "src": "K1", "caption": "Vaimeneva värähtely kalvolta."})
        return page
    monkeypatch.setattr(notes, "make_ask", lambda args: ask)
    monkeypatch.setattr(sys, "argv", ["notes.py", str(run), "--out", str(out), "--course-key", KEY, "--no-translate"])
    notes.main()
    build = next(p for label, p in seen if label == "page")
    assert "FIGURES FROM THE SLIDES AND THE BOOK" in build and "[K1]" in build and "x(t)" in build
    page = json.loads((out / "luento-3.json").read_text(encoding="utf-8"))
    shown = [b for st in page["steps"] for b in st.get("blocks") or [] if b.get("kind") == "image"]
    assert len(shown) == 1 and shown[0]["src"] == "fig/luento-3-1.webp" and shown[0]["origin"]["page"] == 2
    assert (out / "fig" / "luento-3-1.webp").stat().st_size > 1000
    assert "fig/luento-3-1.webp" in (out / "luento-3.html").read_text(encoding="utf-8")


def test_a_slide_that_is_one_big_picture_is_a_figure():
    import pypdfium2 as pdfium
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (800, 450), (120, 160, 200)).save(buf, "PDF")         # a scanned slide: one picture, no text
    pdf = pdfium.PdfDocument(buf.getvalue())
    [fig] = materials.find_figures(pdf[0])
    w, h = pdf[0].get_size()
    assert fig[2] - fig[0] > 0.9 * w and fig[3] - fig[1] > 0.9 * h
