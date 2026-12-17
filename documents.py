"""Free-form documents written from a course: a learning diary (oppimispäiväkirja), or whatever else
you ask for ("a one-page summary of lectures 3-5 for the exam", "answers to exercise 4").

    python documents.py build --course CSE.SIG.100 --doc d1
    python documents.py edit  --course CSE.SIG.100 --doc d1 --request "shorten the first part"

A document lives in lectures/courses/<CODE>/documents.json (what was asked: which lectures, which
material, the instructions) and in lectures/doc-<code>-<id>.json/.html (what was written). Every
version that gets replaced is kept in lectures/courses/<CODE>/docs/, so an edit can be undone.

Pictures are whole slide pages. They are rendered once to courses/<CODE>/slides/ and copied next to the
document when it uses them, which keeps it working when it's published.
"""
import argparse
import html
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import materials
import notes

KINDS = {"diary": "Oppimispäiväkirja", "custom": "Muu teksti"}
MAX_LECTURE_CHARS = 9000       # per lecture in the prompt; a long lecture is cut, not dropped
MAX_PICTURES = 40              # slide pages offered to the model and to the picker
VERSIONS_KEPT = 20
FILE_FORMATS = ("pdf", "docx", "md")   # what a document can also be made into as soon as it's written (export.py)


# ---------- where things are ----------

def index_path(out, key):
    return materials.course_dir(out, key) / "documents.json"


def load_index(out, key):
    try:
        data = json.loads(index_path(out, key).read_text(encoding="utf-8"))
        return [d for d in data.get("items") or [] if isinstance(d, dict) and d.get("id")]
    except (OSError, ValueError):
        return []


def save_index(out, key, items):
    path = index_path(out, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    materials._write_atomic(path, json.dumps({"items": items}, ensure_ascii=False, indent=1))


def find(out, key, doc_id):
    return next((d for d in load_index(out, key) if d["id"] == doc_id), None)


def stem_of(key, doc_id):
    return f"doc-{notes.slug(key)}-{doc_id}"


def content_path(out, key, doc_id):
    return Path(out) / f"{stem_of(key, doc_id)}.json"


def load_content(out, key, doc_id):
    try:
        return json.loads(content_path(out, key, doc_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def versions_dir(out, key, doc_id):
    return materials.course_dir(out, key) / "docs" / doc_id


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- creating and changing the request ----------

def upsert(out, key, fields):
    """Create a document (no id) or change what it asks for. fields: kind, title, lectures (page stems),
    materials (ids), instructions."""
    with materials.locked(out, key):
        items = load_index(out, key)
        doc = next((d for d in items if d["id"] == fields.get("id")), None) if fields.get("id") else None
        if doc is None:
            taken = {d["id"] for d in items}
            n = 1
            while f"d{n}" in taken:
                n += 1
            doc = {"id": f"d{n}", "created": now()}
            items.append(doc)
        if fields.get("kind") in KINDS:
            doc["kind"] = fields["kind"]
        doc.setdefault("kind", "diary")
        for k in ("title", "instructions"):
            if fields.get(k) is not None:
                doc[k] = str(fields[k]).strip()[:materials.INSTRUCTIONS_MAX if k == "instructions" else 200]
        for k in ("lectures", "materials"):
            if fields.get(k) is not None:
                doc[k] = [str(x) for x in fields[k]][:80]
        if fields.get("attachments") is not None:
            doc["attachments"] = materials.clean_attachments(fields["attachments"])
        if fields.get("format") is not None:
            doc["format"] = fields["format"] if fields["format"] in FILE_FORMATS else ""
        save_index(out, key, items)
        return dict(doc)


def remove(out, key, doc_id):
    with materials.locked(out, key):
        items = load_index(out, key)
        save_index(out, key, [d for d in items if d["id"] != doc_id])
    for ext in (".json", ".html"):
        (Path(out) / f"{stem_of(key, doc_id)}{ext}").unlink(missing_ok=True)
    shutil.rmtree(versions_dir(out, key, doc_id), ignore_errors=True)
    for f in (Path(out) / "fig").glob(f"{stem_of(key, doc_id)}-*.webp"):
        f.unlink(missing_ok=True)


# ---------- what the model gets to read ----------

def lectures_text(out, key, stems):
    """The chosen lectures' content, oldest first, from their written pages."""
    pages = {f.stem: d for f, d in notes.read_pages(out)}
    chosen = [(st, pages[st]) for st in stems if st in pages]
    chosen.sort(key=lambda x: notes.lecture_sort_date(x[1], x[0]))
    parts = []
    for n, (st, page) in enumerate(chosen, 1):
        body = json.dumps(notes.lecture_summary(page), ensure_ascii=False)
        if len(body) > MAX_LECTURE_CHARS:
            body = body[:MAX_LECTURE_CHARS] + " …"
        parts.append(f"=== Luento: {notes._text(page.get('title')) or st} ({page.get('date') or 'ei päivää'})\n{body}")
    return "\n\n".join(parts), chosen


def slide_pages(out, key, stems):
    """The slide pages linked to the chosen lectures: [(item, page number)], in lecture order."""
    found, seen = [], set()
    for st in stems:
        for item, (a, b) in materials.slides_for(out, key, st):
            for n in range(a, b + 1):
                if (item["id"], n) not in seen:
                    seen.add((item["id"], n))
                    found.append((item, n))
    return found[:MAX_PICTURES]


def picture_id(item, n):
    return f"{item['id']}:{n}"


def pictures_block(out, key, pages):
    """One line per offered slide page: its id and the first lines of its text, so the model can tell
    what is on it without seeing it."""
    lines = []
    for item, n in pages:
        text = materials.read_text(out, key, item)
        words = re.sub(r"\s+", " ", text[n - 1] if 0 < n <= len(text) else "").strip()[:200]
        lines.append(f"[{picture_id(item, n)}] {item.get('label') or item['id']}, s. {n}: {words or '(ei tekstiä)'}")
    return "\n".join(lines)


def material_text(out, key, ids, about):
    """The chosen material (exercises, instructions, book…): the pages most like the lectures."""
    items = [m for m in materials.load_materials(out, key) if m["id"] in set(ids or [])]
    if not items:
        return ""
    whole = [m for m in items if len(materials.read_text(out, key, m)) <= 6]     # a short task sheet goes whole
    picks = [(m, list(range(1, len(materials.read_text(out, key, m)) + 1))) for m in whole]
    rest = {m["id"] for m in items} - {m["id"] for m in whole}
    if rest:
        kinds = tuple({m.get("kind") for m in items if m["id"] in rest})
        picks += [(m, pp) for m, pp in materials.relevant_pages(out, key, about, kinds=kinds, top=8)
                  if m["id"] in rest]
    return materials.pages_block(out, key, picks, budget=20000)


# ---------- the prompts ----------

SCHEMA = {
    "type": "object",
    "required": ["title", "blocks"],
    "properties": {
        "title": {"type": "string"},
        "blocks": {"type": "array", "items": {"type": "object", "required": ["type"], "properties": {
            "type": {"type": "string", "enum": ["h", "p", "list", "math", "picture", "quote"]},
            "text": {"type": "string", "description": "h, p, quote: the text; inline math between $...$"},
            "items": {"type": "array", "items": {"type": "string"}, "description": "list: its points"},
            "tex": {"type": "string", "description": "math: one display formula in LaTeX, without $$"},
            "src": {"type": "string", "description": "picture: an id from the list of slide pages, e.g. m1a2b3c4d5e:7"},
            "caption": {"type": "string", "description": "picture: one sentence saying what it shows"},
        }}},
    },
}

DIARY = """You are helping a university student write their learning diary (oppimispäiväkirja) for a course.
Write it in the student's voice, in the first person, as a thoughtful student would: what was taught, what
they understood, how the ideas connect, and what is still unclear. Be concrete and tie each thought to
something that was actually taught. Where the instructions ask for the student's own experience or
opinion and the material can't tell you what it is, write a short, clearly bracketed suggestion for
them to replace, like [oma kokemus: ...]. Never invent things that happened to them."""

CUSTOM = """You write a document for a university student from the material of their course, exactly as the
instructions below ask. Use only what the lectures and the material support; leave out anything you
would have to guess."""

PROMPT = """{role}

Write in {language}. Use the subject's standard terms in that language.

INSTRUCTIONS
{instructions}
{attached}
How to write it:
- Answer with one json object: {{"title": "...", "blocks": [...]}}, following this schema:
{schema}
- Use headings ("h") only where the text really has parts. Paragraphs ("p") carry the writing; a "list" only
  for things that are a list. Inline math goes between $...$, a displayed formula in a "math" block.
- Pictures: where a slide shows something the text talks about (a figure, a diagram, a plot), add a
  "picture" block with its id from the list below and a one-sentence caption. Use a picture only when it
  helps, and never one whose text doesn't match what you're writing about. Use no ids that aren't listed.
- Write it the way a person writes, not a report generator: no filler, no "In conclusion", no lists of
  adjectives.

THE LECTURES
{lectures}

{material}SLIDE PAGES YOU CAN USE AS PICTURES
{pictures}"""

EDIT = """Below is a document a student had written from their course, as json, and a change they asked for.
Make exactly that change and keep everything else as it is, word for word where nothing needs to change.
Answer with the whole document as json in the same form: {{"title": "...", "blocks": [...]}}. Pictures must
keep using ids from the list at the end.

THE CHANGE ASKED FOR
{request}

THE DOCUMENT
{document}

THE LECTURES IT WAS WRITTEN FROM (for reference)
{lectures}

SLIDE PAGES YOU CAN USE AS PICTURES
{pictures}"""


ATTACHED = """
FILES THE STUDENT ATTACHED TO THE INSTRUCTIONS (their text, each under its file name)
These are part of the instructions: an assignment, the teacher's guidelines, a template (tyylipohja) or an
example. Do what an assignment asks, keep to the guidelines, and where a file is a template write the
document in its structure: its headings, its order and the parts it requires.
{text}
"""


def attached_block(out, key, doc):
    text = materials.attachments_text(out, key, doc.get("attachments"))
    return ATTACHED.format(text=text) if text else ""


def language_of(pages):
    langs = [notes.langcode(p.get("language")) for _, p in pages if p.get("language")]
    lang = max(set(langs), key=langs.count) if langs else "fi"
    return {"fi": "Finnish", "en": "English", "sv": "Swedish"}.get(lang, lang)


def default_instructions(doc):
    if doc.get("kind") == "diary":
        return ("A learning diary entry about these lectures, about 1-2 pages: what I learned, how it connects "
                "to what came before, and what is still unclear to me.")
    return "(none given: write a clear study document about these lectures)"


# ---------- writing ----------

def normalize(content, allowed):
    """Keep only the blocks we can show, and pictures that point at offered slide pages."""
    blocks = []
    for b in content.get("blocks") or []:
        if not isinstance(b, dict) or b.get("type") not in ("h", "p", "list", "math", "picture", "quote"):
            continue
        if b["type"] == "picture":
            src = str(b.get("src") or "").strip().strip("[]")
            if src not in allowed:
                continue
            b = {"type": "picture", "src": src, "caption": notes._text(b.get("caption"))}
        elif b["type"] == "list":
            items = [notes._text(x) for x in b.get("items") or [] if notes._text(x)]
            if not items:
                continue
            b = {"type": "list", "items": items}
        elif b["type"] == "math":
            if not notes._text(b.get("tex")):
                continue
            b = {"type": "math", "tex": notes._text(b.get("tex"))}
        else:
            if not notes._text(b.get("text")):
                continue
            b = {"type": b["type"], "text": notes._text(b.get("text"))}
        blocks.append(b)
    return {"title": notes._text(content.get("title")) or "Nimetön", "blocks": blocks}


def keep_version(out, key, doc_id, why):
    """Save the current text before it's replaced, so it can be brought back."""
    current = load_content(out, key, doc_id)
    if not current:
        return
    folder = versions_dir(out, key, doc_id)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    (folder / f"{stamp}.json").write_text(json.dumps({**current, "replaced_by": why}, ensure_ascii=False),
                                          encoding="utf-8")
    for old in sorted(folder.glob("*.json"))[:-VERSIONS_KEPT]:
        old.unlink(missing_ok=True)


def build(out, key, doc, ask):
    stems = doc.get("lectures") or []
    lectures, pages = lectures_text(out, key, stems)
    if not pages:
        raise RuntimeError("none of the chosen lectures has a written page yet")
    offered = slide_pages(out, key, [st for st, _ in pages])
    about = " ".join(json.dumps(notes.lecture_summary(p), ensure_ascii=False) for _, p in pages)
    mat = material_text(out, key, doc.get("materials"), about)
    print(f"writing {KINDS.get(doc['kind'], doc['kind']).lower()} {doc['id']} from {len(pages)} lecture(s)"
          + (", with material" if mat else "") + (f", {len(offered)} slide pages offered" if offered else ""))
    reply = ask(PROMPT.format(
        role=DIARY if doc.get("kind") == "diary" else CUSTOM,
        language=language_of(pages),
        instructions=doc.get("instructions") or (
            "(only the files attached below)" if doc.get("attachments") and doc.get("kind") != "diary" else default_instructions(doc)),
        attached=attached_block(out, key, doc),
        schema=notes.schema_text(SCHEMA),
        lectures=lectures,
        material=f"THE COURSE MATERIAL YOU WERE GIVEN\n{mat}\n\n" if mat else "",
        pictures=pictures_block(out, key, offered) or "(none)",
    ), SCHEMA, label="document")
    content = normalize(reply, {picture_id(i, n) for i, n in offered})
    keep_version(out, key, doc["id"], "rewrite")
    finish(out, key, doc, content)


def edit(out, key, doc, request, ask):
    current = load_content(out, key, doc["id"])
    if not current:
        raise RuntimeError("nothing written yet to change")
    lectures, pages = lectures_text(out, key, doc.get("lectures") or [])
    offered = slide_pages(out, key, [st for st, _ in pages])
    print(f"changing {doc['id']}: {request[:80]}")
    reply = ask(EDIT.format(
        request=request,
        document=json.dumps({"title": current.get("title"), "blocks": current.get("blocks")}, ensure_ascii=False),
        lectures=lectures or "(none)",
        pictures=pictures_block(out, key, offered) or "(none)",
    ), SCHEMA, label="document")
    content = normalize(reply, {picture_id(i, n) for i, n in offered} | {
        b["src"] for b in current.get("blocks") or [] if b.get("type") == "picture"})
    keep_version(out, key, doc["id"], request[:200])
    finish(out, key, doc, content)


def finish(out, key, doc, content):
    content = {**content, "id": doc["id"], "course": key, "kind": doc["kind"], "written": now(),
               "lectures": doc.get("lectures") or []}
    notes.write_atomic(content_path(out, key, doc["id"]), json.dumps(content, ensure_ascii=False, indent=1))
    render(out, key, content)
    with materials.locked(out, key):
        items = load_index(out, key)
        for d in items:
            if d["id"] == doc["id"]:
                d["page"] = f"{stem_of(key, doc['id'])}.html"
                d["built"] = content["written"]
                d["title"] = d.get("title") or content["title"]
        save_index(out, key, items)
    if doc.get("format") in FILE_FORMATS:
        # The file asked for when the writing was asked for, ready to download. A failure here costs
        # nothing written: the page is saved, and the download button tries again.
        print(f"making the {doc['format']} file")
        try:
            import export

            print(f"file: {export.make(out, key, doc['id'], doc['format']).name}")
        except Exception as e:
            print(f"  the {doc['format']} file could not be made: {e}")
    print(f"page: {stem_of(key, doc['id'])}.html")


def undo(out, key, doc_id):
    """Bring back the version before the last change. Returns False if there is none."""
    folder = versions_dir(out, key, doc_id)
    older = sorted(folder.glob("*.json")) if folder.exists() else []
    if not older:
        return False
    content = json.loads(older[-1].read_text(encoding="utf-8"))
    content.pop("replaced_by", None)
    notes.write_atomic(content_path(out, key, doc_id), json.dumps(content, ensure_ascii=False, indent=1))
    older[-1].unlink()
    render(out, key, content)
    return True


def set_picture(out, key, doc_id, block, src):
    """Swap the picture in one block for another slide page (or remove it, src ""). No model involved."""
    content = load_content(out, key, doc_id)
    if not content or not (0 <= block < len(content.get("blocks") or [])):
        return False
    b = content["blocks"][block]
    if b.get("type") != "picture":
        return False
    keep_version(out, key, doc_id, "picture")
    if src:
        b["src"] = src
    else:
        content["blocks"].pop(block)
    notes.write_atomic(content_path(out, key, doc_id), json.dumps(content, ensure_ascii=False, indent=1))
    render(out, key, content)
    return True


# ---------- slide pages as pictures ----------

def page_image(out, key, item_id, n, width=1200):
    """A slide page rendered to webp (once), or None if it can't be."""
    folder = materials.course_dir(out, key) / "slides"
    path = folder / f"{item_id}-p{n}.webp"
    if path.is_file():
        return path
    item = next((m for m in materials.load_materials(out, key) if m["id"] == item_id), None)
    if not item:
        return None
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(materials.course_dir(out, key) / (item.get("file") or f"{item_id}.pdf")))
        try:
            if not 1 <= n <= len(pdf):
                return None
            page = pdf[n - 1]
            scale = width / page.get_size()[0]
            folder.mkdir(parents=True, exist_ok=True)
            page.render(scale=scale).to_pil().convert("RGB").save(path, "WEBP", quality=82)
        finally:
            pdf.close()
    except Exception:
        return None
    return path


def picture_choices(out, key, doc):
    """The slide pages the picker offers: [{id, label, page, url}]. Nothing is rendered here: the app
    renders each page when the browser asks for it, so a long deck doesn't hold the page up."""
    return [{"id": picture_id(item, n), "label": item.get("label") or item["id"], "page": n,
             "url": f"/api/courses/{materials.safe_key(key)}/slides/{item['id']}/{n}"}
            for item, n in slide_pages(out, key, doc.get("lectures") or [])]


# ---------- the finished page ----------

def render(out, key, content):
    """The document as a clean page (the Valmis view): just the text and its pictures."""
    stem = stem_of(key, content["id"])
    figs = Path(out) / "fig"
    for old in figs.glob(f"{stem}-*.webp"):
        old.unlink(missing_ok=True)
    parts, n = [], 0
    for b in content.get("blocks") or []:
        t = b.get("type")
        if t == "h":
            parts.append(f"<h2>{inline(b['text'])}</h2>")
        elif t == "p":
            parts.append(f"<p>{inline(b['text'])}</p>")
        elif t == "quote":
            parts.append(f"<blockquote>{inline(b['text'])}</blockquote>")
        elif t == "list":
            parts.append("<ul>" + "".join(f"<li>{inline(x)}</li>" for x in b["items"]) + "</ul>")
        elif t == "math":
            parts.append(f'<div class="math">$${html.escape(b["tex"])}$$</div>')
        elif t == "picture":
            item_id, _, page = b["src"].partition(":")
            src = page_image(out, key, item_id, int(page)) if page.isdigit() else None
            if not src:
                continue
            n += 1
            figs.mkdir(parents=True, exist_ok=True)
            name = f"{stem}-{n}.webp"
            shutil.copyfile(src, figs / name)
            cap = f"<figcaption>{inline(b.get('caption') or '')}</figcaption>" if b.get("caption") else ""
            parts.append(f'<figure><img src="fig/{name}" alt="{html.escape(b.get("caption") or "")}">{cap}</figure>')
    title = html.escape(content.get("title") or "")
    sources = f"<p class=\"sources\">Kirjoitettu luennoista: {html.escape(', '.join(source_titles(out, content)))}</p>" \
        if content.get("lectures") else ""
    page = PAGE.replace("__TITLE__", title).replace("__COURSE__", html.escape(key)) \
        .replace("__BODY__", "\n".join(parts)).replace("__SOURCES__", sources)
    notes.write_atomic(Path(out) / f"{stem}.html", page)


def source_titles(out, content):
    titles = []
    for st in content.get("lectures") or []:
        try:
            d = json.loads((Path(out) / f"{st}.json").read_text(encoding="utf-8"))
            titles.append(notes._text(d.get("title")) or st)
        except (OSError, ValueError):
            titles.append(st)
    return titles


def inline(text):
    """Escape text but keep $...$ for KaTeX."""
    return html.escape(text or "").replace("\n", "<br>")


PAGE = """<!doctype html>
<html lang="fi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=Public+Sans:wght@400;500;600&display=swap" rel="stylesheet">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js"
        onload="renderMathInElement(document.body, {delimiters: [{left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false}]})"></script>
<style>
  :root { --ink: #1A1A19; --muted: #3F3E3A; --line: #D6D4CE; --ground: #E9E8E3; --paper: #FFFFFF; --accent: #1F3A93; }
  @media (prefers-color-scheme: dark) {
    :root { --ink: #ECEBE7; --muted: #B9B7B0; --line: #3A3936; --ground: #161615; --paper: #1F1F1D; --accent: #9DB2F0; }
  }
  body { margin: 0; background: var(--ground); color: var(--ink); font: 16px/1.55 "Public Sans", system-ui, sans-serif; }
  article { max-width: 760px; margin: 40px auto 64px; padding: 56px 72px; background: var(--paper);
            border: 1px solid var(--line); border-radius: 8px; box-sizing: border-box; }
  .course { margin: 0 0 6px; color: var(--muted); }
  h1 { margin: 0 0 20px; font: 600 34px/1.15 "Source Serif 4", Georgia, serif; }
  h2 { margin: 28px 0 8px; font: 600 23px/1.25 "Source Serif 4", Georgia, serif; }
  p, li, blockquote { font: 19px/1.7 "Source Serif 4", Georgia, serif; }
  p { margin: 0 0 14px; }
  blockquote { margin: 0 0 14px; padding-left: 18px; border-left: 3px solid var(--line); color: var(--muted); }
  figure { margin: 18px 0; }
  figure img { display: block; max-width: 100%; border: 1px solid var(--line); border-radius: 4px; }
  figcaption { margin-top: 6px; font-size: 14px; color: var(--muted); }
  .math { margin: 12px 0; overflow-x: auto; }
  .sources { margin-top: 28px; padding-top: 14px; border-top: 1px solid var(--line); font: 14px/1.5 "Public Sans", sans-serif; color: var(--muted); }
  .course a { color: inherit; text-decoration: none; }
  .course a:hover { color: var(--accent); }
  @media (max-width: 720px) { article { margin: 0; padding: 28px 20px; border: 0; border-radius: 0; } }
  /* paper (and the PDF made from this page): A4 type sizes, black on white, nothing that only works on screen */
  @media print {
    :root { --ink: #111; --muted: #444; --line: #BBB; --paper: #fff; --ground: #fff; }
    body { background: #fff; }
    article { max-width: none; margin: 0; border: 0; padding: 0; }
    .course .back, .sources { display: none; }
    .course { font-size: 9.5pt; }
    h1 { font-size: 21pt; margin-bottom: 14pt; }
    h2 { font-size: 14pt; margin: 16pt 0 5pt; break-after: avoid; }
    p, li, blockquote { font-size: 11.5pt; line-height: 1.55; orphans: 3; widows: 3; }
    p { margin-bottom: 8pt; }
    figure { break-inside: avoid; margin: 10pt 0; }
    figure img { max-height: 110mm; width: auto; margin: 0 auto; }
    figcaption { font-size: 9pt; text-align: center; }
    .math { overflow: visible; }
  }
</style>
</head>
<body>
<article>
<p class="course"><a class="back" href="index.html">‹ Luentokirjasto</a><span class="back"> · </span>__COURSE__</p>
<h1>__TITLE__</h1>
__BODY__
__SOURCES__
</article>
</body>
</html>
"""


# ---------- command line ----------

def main():
    p = argparse.ArgumentParser(description="Write or change a document from a course.")
    p.add_argument("action", choices=["build", "edit"])
    p.add_argument("--course", required=True)
    p.add_argument("--doc", required=True)
    p.add_argument("--request", help="edit: the change to make")
    p.add_argument("--out", default="lectures")
    p.add_argument("--model", default="deepseek-v4-pro")
    p.add_argument("--provider", default="auto")
    p.add_argument("--max-tokens", type=int, default=64000)
    p.add_argument("--offpeak-only", action="store_true")
    args = p.parse_args()
    args.key_env = args.base_url = None
    out = Path(args.out)
    doc = find(out, args.course, args.doc)
    if not doc:
        sys.exit(f"error: no document {args.doc} in {args.course}")
    ask = notes.make_ask(args)
    notes.REPLY.update(dir=out / "raw", name=stem_of(args.course, args.doc))
    if args.action == "build":
        build(out, args.course, doc, ask)
    else:
        if not args.request:
            sys.exit("error: edit needs --request")
        edit(out, args.course, doc, args.request, ask)


if __name__ == "__main__":
    main()
