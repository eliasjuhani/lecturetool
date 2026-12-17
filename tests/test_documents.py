"""Documents written from a course (documents.py): a learning diary built from chosen lectures, with
slide pages as pictures, changed on request, undone, and its pictures swapped by hand."""
import json

import documents
import materials
from conftest import make_pdf, write_page
from test_app import app, client  # noqa: F401  (fixtures)

KEY = "CSE.SIG.100"


def setup_course(home):
    out = home / "lectures"
    write_page(out, "l1", title="Näytteenotto", rid="r1", courseKey=KEY, courseKeySet=True)
    write_page(out, "l2", title="Fourier-muunnos", rid="r2", courseKey=KEY, courseKeySet=True)
    deck, _ = materials.add_pdf(out, KEY, make_pdf([["Näytteenotto", "Nyquist"], ["Laskostuminen", "5 Hz"],
                                                    ["DFT", "taajuus"]]), "kalvot.pdf")
    materials.update_item(out, KEY, deck["id"], kind="slides",
                          links=[{"lecture": "l1", "pages": [1, 2]}, {"lecture": "l2", "pages": [3, 3]}])
    return out, deck


def fake_ask(reply):
    seen = []

    def ask(prompt, schema=None, label="page"):
        seen.append(prompt)
        return json.loads(json.dumps(reply))
    return ask, seen


def test_a_diary_is_written_from_the_chosen_lectures_with_a_slide_as_its_picture(home):
    out, deck = setup_course(home)
    doc = documents.upsert(out, KEY, {"kind": "diary", "lectures": ["l1"], "instructions": "1-2 sivua"})
    pic = f"{deck['id']}:2"
    ask, seen = fake_ask({"title": "Viikko 37", "blocks": [
        {"type": "p", "text": "Opin, että $f_s$ ratkaisee."},
        {"type": "picture", "src": pic, "caption": "Laskostuminen"},
        {"type": "picture", "src": f"{deck['id']}:3", "caption": "ei tämän luennon kalvo"},
        {"type": "oops", "text": "dropped"}]})
    documents.build(out, KEY, doc, ask)
    assert "Näytteenotto" in seen[0] and "Fourier" not in seen[0]           # only the chosen lecture
    assert "1-2 sivua" in seen[0] and f"[{pic}]" in seen[0]
    content = documents.load_content(out, KEY, doc["id"])
    assert [b["type"] for b in content["blocks"]] == ["p", "picture"]       # unknown picture and block dropped
    html = (out / f"{documents.stem_of(KEY, doc['id'])}.html").read_text(encoding="utf-8")
    assert "Viikko 37" in html and "fig/doc-" in html and "Näytteenotto" in html
    assert documents.find(out, KEY, doc["id"])["page"].endswith(".html")


def test_an_edit_can_be_undone_and_a_picture_swapped_without_the_model(home):
    out, deck = setup_course(home)
    doc = documents.upsert(out, KEY, {"kind": "custom", "lectures": ["l1"]})
    first = {"title": "A", "blocks": [{"type": "p", "text": "eka"},
                                      {"type": "picture", "src": f"{deck['id']}:1", "caption": "x"}]}
    documents.build(out, KEY, doc, fake_ask(first)[0])
    documents.edit(out, KEY, doc, "lyhennä", fake_ask({"title": "B", "blocks": [{"type": "p", "text": "toka"}]})[0])
    assert documents.load_content(out, KEY, doc["id"])["title"] == "B"
    assert documents.undo(out, KEY, doc["id"])
    content = documents.load_content(out, KEY, doc["id"])
    assert content["title"] == "A"
    assert documents.set_picture(out, KEY, doc["id"], 1, f"{deck['id']}:2")
    assert documents.load_content(out, KEY, doc["id"])["blocks"][1]["src"] == f"{deck['id']}:2"
    assert documents.set_picture(out, KEY, doc["id"], 1, "")                 # removed
    assert len(documents.load_content(out, KEY, doc["id"])["blocks"]) == 1


def test_the_app_queues_documents_and_their_edits(app, client, home):
    setup_course(home)
    r = client.post(f"/api/courses/{KEY}/documents", json={"kind": "diary", "lectures": ["l1.html", "nope"]}).json()
    assert r["ok"]
    cmd = app.notes_cmd(app.job_row(r["job"]), "deepseek-flash")
    assert cmd[1:3] == ["documents.py", "build"] and cmd[cmd.index("--doc") + 1] == r["id"]
    assert documents.find(home / "lectures", KEY, r["id"])["lectures"] == ["l1"]
    e = client.post(f"/api/courses/{KEY}/documents/{r['id']}/edit", json={"request": "lyhennä"}).json()
    cmd = app.notes_cmd(app.job_row(e["job"]), "deepseek-flash")
    assert "edit" in cmd and cmd[cmd.index("--request") + 1] == "lyhennä"
    assert client.post(f"/api/courses/{KEY}/documents", json={"lectures": []}).json()["ok"] is False
    d = client.get(f"/api/courses/{KEY}/documents/{r['id']}").json()
    assert d["build"]["building"] and len(d["pictures"]) == 2              # slides 1-2 linked to l1
