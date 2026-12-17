"""A document as a file to hand in (export.py), the library linking a course's documents, a streamed
reply put back together, and a queue paused over a key that the chosen model doesn't need."""
import io
import zipfile
from types import SimpleNamespace

import documents
import export
import materials
import notes
from test_app import add_job, app, client  # noqa: F401  (fixtures)
from test_documents import KEY, fake_ask, setup_course


def written(home, **fields):
    out, deck = setup_course(home)
    doc = documents.upsert(out, KEY, {"kind": "diary", "lectures": ["l1"], **fields})
    documents.build(out, KEY, doc, fake_ask({"title": "Viikko 37", "blocks": [
        {"type": "h", "text": "Mitä opin"},
        {"type": "p", "text": "Opin, että $f_s > 2f$ ratkaisee.\nToinen rivi."},
        {"type": "list", "items": ["yksi", "kaksi"]},
        {"type": "quote", "text": "lainaus"},
        {"type": "math", "tex": "x = 1"},
        {"type": "picture", "src": f"{deck['id']}:2", "caption": "Laskostuminen"}]})[0])
    return out, documents.find(out, KEY, doc["id"])


def word_parts(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


def test_word_file_has_real_styles_the_text_and_the_picture(home):
    out, doc = written(home)
    path = export.make(out, KEY, doc["id"], "docx")
    parts = word_parts(path.read_bytes())
    body = parts["word/document.xml"].decode("utf-8")
    assert 'w:val="Title"' in body and 'w:val="Heading2"' in body and 'w:val="ListBullet"' in body
    assert "Mitä opin" in body and "f_s &gt; 2f" in body and "<w:br/>" in body
    assert 'w:val="Caption"' in body and "Laskostuminen" in body
    assert any(n.startswith("word/media/") for n in parts)
    assert b'Extension="png"' in parts["[Content_Types].xml"]
    # made once; asked again with the text unchanged, the same file comes back
    assert export.make(out, KEY, doc["id"], "docx").stat().st_mtime == path.stat().st_mtime


def test_an_attached_word_template_lends_its_styles_and_page(home):
    out, _ = setup_course(home)
    # a Finnish Word's template: its heading's id is "Otsikko2", found by the built-in name "heading 2"
    styles = ('<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
              '<w:style w:type="paragraph" w:styleId="Otsikko2"><w:name w:val="heading 2"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="Otsikko"><w:name w:val="Title"/></w:style></w:styles>')
    sect = '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:left="1800" w:right="1800"/></w:sectPr>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   f'<Override PartName="/word/document.xml" ContentType="{export.TEMPLATE_MAIN}"/></Types>')
        z.writestr("word/document.xml", '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
                   'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Kirjoita tähän</w:t></w:r></w:p>' + sect
                   + "</w:body></w:document>")
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
                   '2006/relationships"></Relationships>')
    meta = materials.add_attachment(out, KEY, buf.getvalue(), "pohja.dotx")
    out, doc = written(home, attachments=[meta["id"]])
    assert export.template_for(out, KEY, doc)
    parts = word_parts(export.make(out, KEY, doc["id"], "docx").read_bytes())
    body = parts["word/document.xml"].decode("utf-8")
    assert 'w:val="Otsikko2"' in body and 'w:val="Otsikko"' in body
    assert "Kirjoita tähän" not in body and '<w:pgSz w:w="12240"' in body      # its page, not its sample text
    assert 'xmlns:wp=' in body and 'xmlns:pic=' in body
    types = parts["[Content_Types].xml"].decode("utf-8")
    assert export.DOC_MAIN in types and export.TEMPLATE_MAIN not in types        # opens as a document


def test_markdown_and_the_chosen_format_made_with_the_writing(home):
    out, doc = written(home, format="md")
    assert doc["format"] == "md"
    md = (export.exports_dir(out, KEY) / f"{documents.stem_of(KEY, doc['id'])}.md").read_text(encoding="utf-8")
    assert md.startswith("# Viikko 37") and "## Mitä opin" in md and "- yksi" in md and "$$\nx = 1\n$$" in md


def test_the_download_is_named_after_the_document(home, client):
    out, doc = written(home)
    r = client.get(f"/api/courses/{KEY}/documents/{doc['id']}/export?format=docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "Viikko%2037.docx" in r.headers["content-disposition"]      # filename*=utf-8'', which the page decodes
    assert client.get(f"/api/courses/{KEY}/documents/{doc['id']}/export?format=exe").status_code == 404


def test_the_library_links_a_courses_documents(home):
    out, doc = written(home, title="Oppimispäiväkirja 1")
    notes.write_index(out)
    index = (out / "index.html").read_text(encoding="utf-8")
    assert f'href="{doc["page"]}"' in index and "Oppimispäiväkirja 1" in index


def test_a_streamed_reply_is_put_back_together_with_its_usage(capsys):
    chunk = lambda text=None, why=None, usage=None: SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text), finish_reason=why)] if text or why else [],
        usage=usage)
    usage = SimpleNamespace(prompt_tokens=7, completion_tokens=3, total_tokens=10)
    r = notes.gather_stream([chunk('{"ok":'), chunk(" true}"), chunk(why="stop"), chunk(usage=usage)])
    assert r.choices[0].message.content == '{"ok": true}' and r.choices[0].finish_reason == "stop"
    assert r.usage.prompt_tokens == 7
    # no usage sent: an estimate, never a free reply
    r = notes.gather_stream([chunk("x" * 400)], prompt="p" * 4000)
    assert r.usage.prompt_tokens == 1000 and r.usage.completion_tokens == 100


def test_a_key_pause_lifts_when_the_model_no_longer_needs_that_key(app, client):
    app.setting("model", "claude-opus-5-5")
    app.setting("paused", 1)
    app.setting("pause_reason", "key:anthropic")
    old = add_job(app, kind="doc", status="error", failed_on="key:anthropic", scope='{"doc": "d1"}')
    again = add_job(app, kind="doc", status="transcribed", scope='{"doc": "d1"}')      # already queued again
    other = add_job(app, kind="doc", status="error", failed_on="key:anthropic", scope='{"doc": "d2"}')
    assert app.key_pause_moot() is False                       # the chosen model still needs that key
    assert client.post("/api/settings", json={"model": "claude-code-opus"}).json()["ok"]
    assert app.setting("paused") == "0"
    rows = {r["id"]: r["status"] for r in app.db().execute("SELECT id, status FROM jobs")}
    assert rows[old] == "error" and rows[again] == "transcribed" and rows[other] == "transcribed"


def test_a_job_pinned_to_that_provider_keeps_the_pause(app):
    app.setting("model", "claude-code-opus")
    app.setting("paused", 1)
    app.setting("pause_reason", "key:anthropic")
    add_job(app, kind="doc", status="transcribed", model_pin="claude-opus-5-5")
    assert app.key_pause_moot() is False and app.setting("paused") == "1"


def test_writing_times_and_start_reach_the_page(app):
    jid = add_job(app, kind="doc", status="done")
    with app.db() as c:
        c.execute("DELETE FROM events")
        for ts, status in (("2026-12-01T09:59:00+00:00", "transcribed"), ("2026-12-01T10:00:00+00:00", "writing"),
                           ("2026-12-01T10:00:30+00:00", "writing"), ("2026-12-01T10:02:30+00:00", "done")):
            c.execute("INSERT INTO events (job_id, ts, status, detail) VALUES (?,?,?,'')", (jid, ts, status))
    with app.db() as c:
        assert app.writing_times(c) == {"doc": 150.0}
    live = add_job(app, kind="doc", status="transcribed")
    app.update(live, status="writing")
    s = app.state()
    assert s["typical"]["doc"] == 150.0
    assert next(j for j in s["jobs"] if j["id"] == live)["started"]
