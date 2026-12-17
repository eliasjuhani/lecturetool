"""Files attached to the instructions in Kirjoita kurssista: kept as files with the course, their text read
from a PDF, a Word document or template, or plain text, and given to the model beside the instructions."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

import app
import documents
import materials
from conftest import make_pdf, write_page

KEY = "CSE.SIG.100"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(*paragraphs, styles=None, numbered=(), table=None):
    """A minimal Word file: paragraphs (with a style for some), list items, and a table after them."""
    styles = styles or {}
    body = ""
    for i, text in enumerate(paragraphs):
        ppr = ""
        if i in styles:
            ppr += f'<w:pStyle w:val="{styles[i]}"/>'
        if i in numbered:
            ppr += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        body += f"<w:p>{'<w:pPr>' + ppr + '</w:pPr>' if ppr else ''}<w:r><w:t>{text}</w:t></w:r></w:p>"
    if table:
        body += "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row)
                                    + "</w:tr>" for row in table) + "</w:tbl>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


def test_a_word_template_keeps_its_headings_lists_and_tables():
    data = docx("Oppimispäiväkirja", "Johdanto", "Kirjoita 1–2 sivua.", "Mitä opin", "Mikä jäi auki",
                styles={0: "Title", 1: "Heading1", 3: "Otsikko2"}, numbered=(4,),
                table=[["Osa", "Pituus"], ["Johdanto", "1/2 s."]])
    assert materials.file_text(data, "tyylipohja.dotx").splitlines() == [
        "# Oppimispäiväkirja", "# Johdanto", "Kirjoita 1–2 sivua.", "## Mitä opin", "- Mikä jäi auki",
        "| Osa | Pituus |", "| Johdanto | 1/2 s. |"]


def test_a_pdf_and_plain_text_are_read():
    assert "Palauta viikolla 5" in materials.file_text(make_pdf([["Palauta viikolla 5"]]), "tehtava.pdf")
    assert materials.file_text("Kirjoita 1–2 sivua.".encode("utf-8"), "ohje.txt") == "Kirjoita 1–2 sivua."


@pytest.mark.parametrize("data,name", [(b"\x89PNG....", "kuva.png"), (b"\xd0\xcf\x11\xe0", "vanha.doc"), (b"   \n", "tyhja.txt")])
def test_what_cannot_be_read_says_so(data, name):
    with pytest.raises(ValueError):
        materials.file_text(data, name)


def test_attachments_are_kept_as_files_and_given_to_the_model_in_order(home):
    out = home / "lectures"
    a = materials.add_attachment(out, KEY, docx("Tehtävä 1"), "tehtava.docx")
    b = materials.add_attachment(out, KEY, b"Pituus 2 sivua", "ohje.txt")
    assert materials.add_attachment(out, KEY, b"Pituus 2 sivua", "kopio.txt")["id"] == b["id"]   # the same file twice
    assert (materials.attach_dir(out, KEY) / f"{a['id']}.docx").is_file()                      # the file itself is kept
    assert [x["name"] for x in materials.attachment_info(out, KEY, [b["id"], "nope", a["id"]])] == ["kopio.txt", "tehtava.docx"]
    text = materials.attachments_text(out, KEY, [a["id"], b["id"]])
    assert text.index("=== tehtava.docx ===\nTehtävä 1") < text.index("Pituus 2 sivua")
    assert materials.attachments_text(out, KEY, []) == ""


def test_the_app_takes_several_files_and_a_document_carries_them_to_its_prompt(home):
    out = home / "lectures"
    write_page(out, "l1", title="Näytteenotto", rid="r1", courseKey=KEY, courseKeySet=True)
    c = TestClient(app.app)
    ids = []
    for name, data in (("tyylipohja.docx", docx("Johdanto", styles={0: "Heading1"})), ("tehtava.pdf", make_pdf([["Vastaa kysymyksiin"]]))):
        r = c.post(f"/api/courses/{KEY}/attachments?name={name}", content=data,
                   headers={"Content-Type": "application/octet-stream"}).json()
        assert r["ok"] and r["name"] == name
        ids.append(r["id"])
    bad = c.post(f"/api/courses/{KEY}/attachments?name=kuva.png", content=b"\x89PNG").json()
    assert not bad["ok"] and "kuva.png" in bad["message"]

    doc = documents.upsert(out, KEY, {"kind": "custom", "lectures": ["l1"], "instructions": "", "attachments": ids})
    seen = []
    documents.build(out, KEY, doc, lambda prompt, schema=None, label="": seen.append(prompt) or {"title": "T", "blocks": []})
    assert "(only the files attached below)" in seen[0]
    assert "=== tyylipohja.docx ===\n# Johdanto" in seen[0] and "Vastaa kysymyksiin" in seen[0]
    assert [a["name"] for a in app.doc_view(KEY, documents.load_index(out, KEY)[0])["attachments"]] == ["tyylipohja.docx", "tehtava.pdf"]


def test_a_revision_and_a_practice_exam_put_their_files_after_the_students_words(home):
    import notes
    out = home / "lectures"
    a = materials.add_attachment(out, KEY, b"Kokeessa 4 tehtavaa", "koeohje.txt")
    item = materials.upsert_assessment(out, KEY, {"name": "Välikoe 1", "lectures": [], "instructions": "Laskin sallittu",
                                                  "attachments": [a["id"], "../x"]})
    assert item["attachments"] == [a["id"]]
    block = notes.notes_block({"instructions": "Laskin sallittu", "attachments": materials.attachments_text(out, KEY, item["attachments"])})
    assert block.index("Laskin sallittu") < block.index("=== koeohje.txt ===\nKokeessa 4 tehtavaa")
    p = materials.upsert_practice(out, KEY, {"name": "Harjoituskoe", "types": ["mc"], "attachments": [a["id"]]})
    assert p["attachments"] == [a["id"]]
