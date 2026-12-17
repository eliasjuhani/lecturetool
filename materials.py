"""A course's own materials: the slide decks and past exams uploaded for it (PDFs with text), and its
välitentit (which lectures each midterm covers).

Everything lives beside the course's knowledge base, in lectures/courses/<CODE>/, which is never
published:

    materials.json     {"items": [{id, file, name, kind, label, year, midterm, pages, text_pages, sha1,
                                    added, links: [{lecture, pages: [first, last], auto}]}]}
    <id>.pdf           the file as it was uploaded
    <id>.txt           its text page by page, each page after a "[s. N]" line
    assessments.json   {"items": [{id, name, lectures: [stems], slides: [{id, pages}], covers, depth, date,
                                   materials: [ids], page, built, built_from: {stem: page version}}]}
    practice.json      {"items": [{id, name, scope, types, length, page, built}]}  (practice exams)

A slide deck is linked to the lectures it belongs to by page ranges. A link made by hand is kept as
it is; a suggested one ("auto") is worked out from the words the slides and the lectures share, and
may be replaced by a better suggestion later. A course book, exercises and other material are not
linked: when a lecture is written, the pages of them that share the most words with its transcript
go to the model with it (relevant_pages), and the model uses what fits.
"""
import contextlib, hashlib, json, math, os, re, time, unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 200 * 2**20                 # a slide deck is rarely over 20 MB; a course book can be far bigger
KINDS = ("slides", "book", "exam", "exercise", "sheet", "other")
KIND_TEXT = {"slides": "kalvot", "book": "kurssikirja", "exam": "tentti", "exercise": "harjoitukset",
             "sheet": "lunttilappu", "other": "muu"}


# ---------- files ----------

def safe_key(key):
    """The course code as a file name: it arrives from URLs and model output, and names a folder
    here, never a path. The same rule as the knowledge base's own file (notes.course_file)."""
    return re.sub(r"[^\w.\-]", "_", str(key or "")).lstrip(".") or "muut"


def course_dir(out, key):
    return Path(out) / "courses" / safe_key(key)


def _write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


@contextlib.contextmanager
def locked(out, key, wait=60):
    """One writer at a time for a course's materials and välitentit: the app and notes.py both write
    them. A lock left behind by a crash is taken over after ten minutes."""
    lock = course_dir(out, key) / ".lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    end, fd = time.time() + wait, None
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 600:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.time() > end:
                break
            time.sleep(0.2)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                lock.unlink()
            except OSError:
                pass


def _load(path):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = d.get("items") if isinstance(d, dict) else None
    return [x for x in items if isinstance(x, dict) and x.get("id")] if isinstance(items, list) else []


INSTRUCTIONS_MAX = 16000        # room for a teacher's whole assignment pasted in, plus your own notes


def clean_instructions(text):
    """The student's own words about an exam ("question 3 is always the derivation of X"): kept as written,
    lines and all, within a length a prompt can carry."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:INSTRUCTIONS_MAX]


def file_text(data, name):
    """The text of an attached assignment or instructions file: a PDF, a Word document (.docx) or plain
    text. Raises ValueError for anything else, or for a file with no text in it (a scanned PDF)."""
    import io, zipfile
    from xml.etree import ElementTree
    suffix = Path(str(name)).suffix.lower()
    if data.startswith(b"%PDF"):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "liite.pdf"
            path.write_bytes(data)
            try:
                pages = extract_pages(path)
            except Exception as e:
                raise ValueError(f"PDF:ää ei voitu lukea ({str(e)[:120]})")
        text = "\n\n".join(p for p in pages if p.strip())
    elif data.startswith(b"PK") and suffix in (".docx", ".dotx", ".docm", ".dotm", ""):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                root = ElementTree.fromstring(z.read("word/document.xml"))
        except (KeyError, zipfile.BadZipFile, ElementTree.ParseError):
            raise ValueError("Word-tiedostoa ei voitu lukea")
        text = "\n".join(_docx_lines(root))
    elif suffix in (".txt", ".md", ".text", ""):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    elif suffix == ".doc":
        raise ValueError("vanhaa .doc-muotoa ei voi lukea; tallenna se .docx- tai PDF-muotoon")
    else:
        raise ValueError("vain PDF, Word (.docx) ja tekstitiedostot käyvät")
    text = _clean(text)
    if not text:
        raise ValueError("tiedostossa ei ole tekstiä (skannattu PDF?)")
    return text


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_HEADING = re.compile(r"(?:heading|otsikko|rubrik)\s*(\d)", re.I)


def _docx_run_text(node):
    parts = []
    for el in node.iter():
        if el.tag == _W + "t" and el.text:
            parts.append(el.text)
        elif el.tag == _W + "tab":
            parts.append(" ")
        elif el.tag in (_W + "br", _W + "cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _docx_lines(root):
    """A Word document's text with its shape kept, which is what a template (tyylipohja) is for: headings as
    "#", "##"…, list items as "- ", table rows as cells between "|", in the order they appear."""
    body = root.find(_W + "body")
    for el in (body if body is not None else root):
        if el.tag == _W + "p":
            text = _docx_run_text(el)
            if not text:
                continue
            style = el.find(f"{_W}pPr/{_W}pStyle")
            val = style.get(_W + "val", "") if style is not None else ""
            if m := _HEADING.search(val):
                yield "#" * min(6, int(m.group(1) or 1)) + " " + text
            elif val.lower() in ("title", "otsikko"):
                yield "# " + text
            elif el.find(f"{_W}pPr/{_W}numPr") is not None or "list" in val.lower():
                yield "- " + text
            else:
                yield text
        elif el.tag == _W + "tbl":
            for row in el.iter(_W + "tr"):
                cells = [_docx_run_text(c) for c in row.iter(_W + "tc")]
                if any(cells):
                    yield "| " + " | ".join(c.replace("\n", " ") for c in cells) + " |"


# ---------- files attached to what is written (an assignment, a template, the teacher's instructions) ----------

ATTACH_ID = re.compile(r"a[0-9a-f]{10}")
ATTACH_MAX = 10                  # files on one piece of writing
ATTACH_BYTES = 30 * 2**20
ATTACH_CHARS = 40000             # of one file's text in a prompt
ATTACH_TOTAL = 90000             # of all of them


def attach_dir(out, key):
    return course_dir(out, key) / "attachments"


def add_attachment(out, key, data, name):
    """Keep an attached file and its text beside the course's materials: {id, name, chars, bytes}. The same
    file attached again is the same attachment. Raises ValueError for a file whose text can't be read."""
    if len(data) > ATTACH_BYTES:
        raise ValueError(f"tiedosto on yli {ATTACH_BYTES // 2**20} MB")
    text = file_text(data, name)
    aid = "a" + hashlib.sha1(data).hexdigest()[:10]
    folder = attach_dir(out, key)
    folder.mkdir(parents=True, exist_ok=True)
    suffix = Path(str(name)).suffix.lower()
    (folder / (aid + (suffix if re.fullmatch(r"\.[a-z0-9]{1,6}", suffix) else ""))).write_bytes(data)
    _write_atomic(folder / f"{aid}.txt", text)
    meta = {"id": aid, "name": Path(str(name)).name[:200] or aid, "chars": len(text), "bytes": len(data), "added": now_iso()}
    _write_atomic(folder / f"{aid}.json", json.dumps(meta, ensure_ascii=False))
    return meta


def clean_attachments(ids):
    return list(dict.fromkeys(str(x) for x in (ids or []) if ATTACH_ID.fullmatch(str(x))))[:ATTACH_MAX]


def attachment_info(out, key, ids):
    """[{id, name, chars, bytes}] for the attachments that are still there, in the order given."""
    found = []
    for aid in clean_attachments(ids):
        try:
            found.append(json.loads((attach_dir(out, key) / f"{aid}.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return found


def attachments_text(out, key, ids):
    """The attached files' text for a prompt, each under its file name, within ATTACH_CHARS a file and
    ATTACH_TOTAL in all. "" when there are none."""
    parts, room = [], ATTACH_TOTAL
    for meta in attachment_info(out, key, ids):
        try:
            text = (attach_dir(out, key) / f"{meta['id']}.txt").read_text(encoding="utf-8")
        except OSError:
            continue
        cut = text[:min(ATTACH_CHARS, room)]
        if not cut:
            break
        parts.append(f"=== {meta['name']} ===\n{cut}" + ("\n[... the rest of the file was left out]" if len(cut) < len(text) else ""))
        room -= len(cut)
    return "\n\n".join(parts)


def exam_settings(out, key):
    """The whole course's exam as set up by hand (exam.json beside the materials): {"instructions", "date",
    "materials": [ids] or None (None: every past exam, exercise and cheat sheet)}."""
    try:
        d = json.loads((course_dir(out, key) / "exam.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    mats = d.get("materials")
    date = str(d.get("date") or "")
    return {"instructions": clean_instructions(d.get("instructions")),
            "date": date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else "",
            "materials": [str(m) for m in mats] if isinstance(mats, list) else None,
            "attachments": clean_attachments(d.get("attachments"))}


def save_exam_settings(out, key, fields):
    with locked(out, key):
        cur = exam_settings(out, key)
        if "instructions" in fields:
            cur["instructions"] = clean_instructions(fields.get("instructions"))
        if "date" in fields:
            d = str(fields.get("date") or "").strip()
            cur["date"] = d if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else ""
        if "materials" in fields:
            m = fields.get("materials")
            cur["materials"] = [str(x) for x in m if str(x).strip()] if isinstance(m, list) else None
        if "attachments" in fields:
            cur["attachments"] = clean_attachments(fields.get("attachments"))
        _write_atomic(course_dir(out, key) / "exam.json", json.dumps(cur, ensure_ascii=False, indent=1))
        return cur


def load_materials(out, key):
    return _load(course_dir(out, key) / "materials.json")


def save_materials(out, key, items):
    return _write_atomic(course_dir(out, key) / "materials.json",
                         json.dumps({"items": items}, ensure_ascii=False, indent=1))


def load_assessments(out, key):
    return _load(course_dir(out, key) / "assessments.json")


def save_assessments(out, key, items):
    return _write_atomic(course_dir(out, key) / "assessments.json",
                         json.dumps({"items": items}, ensure_ascii=False, indent=1))


def load_practice(out, key):
    return _load(course_dir(out, key) / "practice.json")


def save_practice(out, key, items):
    return _write_atomic(course_dir(out, key) / "practice.json",
                         json.dumps({"items": items}, ensure_ascii=False, indent=1))


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- reading a PDF ----------

def _clean(text):
    text = unicodedata.normalize("NFC", str(text or "")).replace("\x00", "")
    lines = [re.sub(r"[ \t ]+", " ", l).strip() for l in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def extract_pages(path):
    """The text of each page, in order. A page with no text layer (a scan) comes back empty."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        reader.decrypt("")           # most "encrypted" course PDFs only forbid editing
    pages = []
    for page in reader.pages:
        try:
            pages.append(_clean(page.extract_text() or ""))
        except Exception:
            pages.append("")
    return pages


PAGE_MARK = re.compile(r"^\[s\. (\d+)\]$", re.M)


def write_text(path, pages):
    return _write_atomic(path, "\n\n".join(f"[s. {n}]\n{t}" for n, t in enumerate(pages, 1)) + "\n")


def read_text(out, key, item):
    """The item's pages as a list of strings (page 1 first)."""
    try:
        raw = (course_dir(out, key) / f"{item['id']}.txt").read_text(encoding="utf-8")
    except OSError:
        return []
    parts = PAGE_MARK.split(raw)
    pages = {}
    for n, text in zip(parts[1::2], parts[2::2]):
        pages[int(n)] = text.strip()
    return [pages.get(n, "") for n in range(1, max(pages, default=0) + 1)]


EXAM_NAME = re.compile(r"tentti|tentit|exam|välikoe|valikoe|välitentti|valitentti|midterm|kuulustelu|"
                       r"(?<![a-zåäö])(?:koe|vk\s?\d|vt\s?\d)(?![a-zåäö])", re.I)
MIDTERM_NAME = re.compile(r"välikoe|valikoe|välitentti|valitentti|midterm|(?<![a-zåäö])(?:vk|vt)\s?\d", re.I)
EXERCISE_NAME = re.compile(r"harjoitu|exercise|laskari|demo|tehtäv|tehtav|problem.?set|assignment|homework|"
                           r"(?<![a-zåäö])(?:viikko|week)\s?\d", re.I)
# "notebook" means an exercise (Jupyter), not a book
BOOK_NAME = re.compile(r"kirja|textbook|(?<![a-zåäö])book(?![a-zåäö])|moniste|lecture.?notes|handbook|course.?notes", re.I)
SLIDES_NAME = re.compile(r"kalvo|slide|luento|lecture|(?<![a-zåäö])lec\s?\d|presentation|(?<![a-zåäö])diat?(?![a-zåäö])", re.I)


# A sheet the student may bring to the exam; a revision is built around it.
SHEET_NAME = re.compile(r"luntti|kaavakokoelma|kaavaliite|kaavasivu|kaavapaperi|taulukkokirja|cheat.?sheet|"
                        r"formula.?sheet|crib.?sheet|reference.?sheet|formulary|formelsamling", re.I)


def guess_kind(name, pages):
    """slides | book | exam | exercise | sheet | other, from the file's name first and its pages second."""
    base = Path(str(name)).stem.replace("_", " ")
    if SHEET_NAME.search(base):          # checked before exams: "tentin kaavakokoelma" is a formula sheet, not an exam
        return "sheet"
    if EXAM_NAME.search(base):
        return "exam"
    if EXERCISE_NAME.search(base):
        return "exercise"
    if BOOK_NAME.search(base):          # checked before slides: "luentomoniste" is a book, not a lecture's slides
        return "book"
    if SLIDES_NAME.search(base):
        return "slides"
    head = " ".join(pages[:2])[:4000]
    if re.search(r"\b(tentti|exam|välikoe|midterm)\b", head, re.I) and \
            re.search(r"\d+\s*(p\b|pts|pistettä|points)", head, re.I):
        return "exam"
    if re.search(r"\b(tehtävä|problem|exercise)\s*\d", head, re.I):
        return "exercise"
    if pages and sum(len(p) for p in pages) / len(pages) < 1500:
        return "slides"                  # many pages with a little text each
    if len(pages) >= 80:
        return "book"                    # long, and full pages
    return "other"


def guess_year(name, pages):
    for text in (Path(str(name)).stem, " ".join(pages[:1])[:2000]):
        if m := re.search(r"(?<!\d)(?:\d{1,2}\.\d{1,2}\.)?((?:19|20)\d{2})(?!\d)", text):
            return m[1]
    return ""


def guess_label(name):
    stem = Path(str(name)).stem
    return re.sub(r"\s+", " ", re.sub(r"[_]+", " ", stem)).strip()[:80] or "materiaali"


def add_pdf(out, key, data, name):
    """Store an uploaded PDF and its text. (item, True) when it is new, (the earlier item, False)
    when the same file was uploaded before. Raises ValueError for what is not a usable PDF."""
    if not data.startswith(b"%PDF"):
        raise ValueError("tiedosto ei ole PDF")
    if len(data) > MAX_BYTES:
        raise ValueError(f"tiedosto on yli {MAX_BYTES // 2**20} MB")
    sha = hashlib.sha1(data).hexdigest()
    folder = course_dir(out, key)
    with locked(out, key):
        items = load_materials(out, key)
        if same := next((m for m in items if m.get("sha1") == sha), None):
            return same, False
        mid = "m" + sha[:10]
        folder.mkdir(parents=True, exist_ok=True)
        pdf = folder / f"{mid}.pdf"
        pdf.write_bytes(data)
        try:
            pages = extract_pages(pdf)
        except Exception as e:
            pdf.unlink(missing_ok=True)
            raise ValueError(f"PDF:ää ei voitu lukea ({str(e)[:120]})")
        write_text(folder / f"{mid}.txt", pages)
        kind = guess_kind(name, pages)
        item = {"id": mid, "file": pdf.name, "name": Path(str(name)).name[:200], "kind": kind,
                "label": guess_label(name), "year": guess_year(name, pages),
                "midterm": bool(MIDTERM_NAME.search(Path(str(name)).stem) or
                                MIDTERM_NAME.search(" ".join(pages[:1])[:1500])),
                "pages": len(pages), "text_pages": sum(bool(p.strip()) for p in pages),   # a scan reads as nothing
                "sha1": sha, "added": now_iso(), "links": []}
        items.append(item)
        save_materials(out, key, items)
    return item, True


def update_item(out, key, mid, **fields):
    """Change what a person may change (kind, label, year, midterm, links). None if there is no such item."""
    with locked(out, key):
        items = load_materials(out, key)
        item = next((m for m in items if m["id"] == mid), None)
        if item is None:
            return None
        if "kind" in fields and fields["kind"] in KINDS:
            item["kind"] = fields["kind"]
        if "label" in fields and str(fields["label"] or "").strip():
            item["label"] = str(fields["label"]).strip()[:80]
        if "year" in fields:
            item["year"] = re.sub(r"[^\d]", "", str(fields["year"] or ""))[:4]
        if "midterm" in fields:
            item["midterm"] = bool(fields["midterm"])
        if "links" in fields and isinstance(fields["links"], list):
            item["links"] = clean_links(fields["links"], item.get("pages") or 0, auto=False)
        save_materials(out, key, items)
    return item


def remove_item(out, key, mid):
    with locked(out, key):
        items = load_materials(out, key)
        keep = [m for m in items if m["id"] != mid]
        if len(keep) == len(items):
            return False
        save_materials(out, key, keep)
        for suffix in (".pdf", ".txt"):
            (course_dir(out, key) / f"{mid}{suffix}").unlink(missing_ok=True)
    # A midterm that listed it simply stops using it.
    with locked(out, key):
        found = load_assessments(out, key)
        changed = False
        for a in found:
            if mid in (a.get("materials") or []):
                a["materials"] = [x for x in a["materials"] if x != mid]
                changed = True
        if changed:
            save_assessments(out, key, found)
    return True


def clean_links(links, pages, auto):
    """[{lecture, pages: [first, last]}] with the pages inside the file and in order."""
    out = []
    for l in links:
        if not isinstance(l, dict) or not str(l.get("lecture") or "").strip():
            continue
        try:
            a, b = (int(x) for x in (l.get("pages") or [1, pages])[:2])
        except (TypeError, ValueError):
            continue
        a, b = max(1, min(a, b)), min(max(a, b), max(pages, 1))
        if a <= b:
            out.append({"lecture": str(l["lecture"]).strip(), "pages": [a, b], "auto": bool(l.get("auto", auto))})
    return out


# ---------- which slides belong to which lecture ----------

_WORD = re.compile(r"[^\W\d_]{3,}", re.U)
STOP = set("""
ja tai sekä että kun jos niin kuin mutta vaan myös vain sitten nyt siis eli esim esimerkiksi mikä mitä
miten joka jotka jonka joita tämä tämän tätä nämä näiden tuo tuon se sen sitä ne niiden hän olla olen
ole oli olivat ovat ollut ollaan olisi voi voidaan voisi pitää täytyy kanssa ilman yli alle ennen
jälkeen aina koska vielä jo hyvin paljon vähän kaikki kaikkia jokin jotain toinen toisen tässä siinä
sitä siitä tähän siihen näin noin kaikki the and for that with this from are was were been have has had
not but can will would should could into than then there their they them these those what when where
which while who whom why how all any each few more most other some such only own same very just also
over under again further once here out off our your you its it's lecture luento luennolla slide kalvo
""".split())


_MIXED = re.compile(r"(?<![^\W_])(?=[a-zåäö]*\d)(?=\d*[a-zåäö])[a-zåäö0-9]{2,6}(?![^\W_])")


def terms(text):
    """Words as stems: Finnish inflects at the end of a word, so its first seven letters stand in for it.
    Short names made of letters and digits (L1, L2, 2D, R2, H2) count too: plain words skip them."""
    low = str(text or "").lower()
    return [w[:7] for w in _WORD.findall(low) if w not in STOP] + _MIXED.findall(low)


def _vectors(docs):
    df = Counter()
    counts = []
    for d in docs:
        c = Counter(d)
        counts.append(c)
        df.update(c.keys())
    n = len(docs)
    vecs = []
    for c in counts:
        v = {t: (1 + math.log(k)) * math.log((n + 1) / (df[t] + 0.5)) for t, k in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return vecs


def _cos(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(t, 0.0) for t, x in a.items())


def assign_pages(sims, skip=0.03, switch=0.05):
    """sims[p][l]: how much slide page p is about lecture l, lectures in course order. Each page gets
    a lecture, or None when it is about none of them (a title page, "questions?"). A deck runs through
    the course in order, so the lecture never goes back, and each change of lecture costs a little: a
    page does not hop to a neighbour on one shared word."""
    if not sims or not sims[0]:
        return [None] * len(sims)
    lanes = len(sims[0])
    best = [max(s, skip) for s in sims[0]]
    back = []
    for p in range(1, len(sims)):
        prev_best, came = [], []
        run, run_at = -math.inf, -1
        for l in range(lanes):
            stay = best[l]
            if run - switch > stay:
                prev_best.append(run - switch)
                came.append(run_at)
            else:
                prev_best.append(stay)
                came.append(l)
            if best[l] > run:
                run, run_at = best[l], l
        back.append(came)
        best = [prev_best[l] + max(sims[p][l], skip) for l in range(lanes)]
    path = [max(range(lanes), key=lambda l: best[l])]
    for came in reversed(back):
        path.append(came[path[-1]])
    path.reverse()
    return [l if sims[p][l] >= skip else None for p, l in enumerate(path)]


def suggest_links(pages, lectures, min_score=0.04):
    """Page ranges of a deck for the lectures they belong to: [{lecture, pages: [a, b], score, auto}].

    pages: the deck's text, page by page. lectures: [{"stem", "text"}] in course order. A run of pages
    for one lecture may have a page about nothing in it (a divider slide) without breaking it."""
    if not pages or not lectures:
        return []
    docs = [terms(l["text"]) for l in lectures] + [terms(p) for p in pages]
    vecs = _vectors(docs)
    lec, pg = vecs[:len(lectures)], vecs[len(lectures):]
    sims = [[_cos(v, lv) if v else 0.0 for lv in lec] for v in pg]
    path = assign_pages(sims)
    runs = []
    for n, l in enumerate(path, 1):
        if l is None:
            continue
        if runs and runs[-1]["l"] == l:
            runs[-1]["pages"][1] = n
            runs[-1]["scores"].append(sims[n - 1][l])
        else:
            runs.append({"l": l, "pages": [n, n], "scores": [sims[n - 1][l]]})
    out = []
    for r in runs:
        score = sum(r["scores"]) / len(r["scores"])
        if score < min_score and len(r["scores"]) < 3:
            continue                     # a stray page or two that happened to share a word
        out.append({"lecture": lectures[r["l"]]["stem"], "pages": r["pages"], "score": round(score, 3), "auto": True})
    return out


def relink(out, key, lectures, only=None):
    """Suggest links again for every slide deck (or the ids in `only`), keeping each deck's links made by
    hand. Returns {id: links}."""
    changed = {}
    with locked(out, key):
        items = load_materials(out, key)
        for m in items:
            if m.get("kind") != "slides" or (only and m["id"] not in only):
                continue
            if any(not l.get("auto") for l in m.get("links") or []):
                continue                 # someone set this deck's links by hand, so suggestions stay out of it
            m["links"] = suggest_links(read_text(out, key, m), lectures)
            changed[m["id"]] = m["links"]
        if changed:
            save_materials(out, key, items)
    return changed


def slides_for(out, key, stem):
    """[(item, [first, last])] of the slides linked to one lecture."""
    found = []
    for m in load_materials(out, key):
        if m.get("kind") != "slides":
            continue
        for l in m.get("links") or []:
            if l.get("lecture") == stem:
                found.append((m, l["pages"]))
    return found


def excerpt(out, key, item, pages=None, budget=24000):
    """The text of an item (or of its pages first..last), each page after its "[s. N]" line, cut to
    about `budget` characters by shortening every page alike rather than dropping the end."""
    text = read_text(out, key, item)
    a, b = pages or (1, len(text))
    chosen = [(n, t) for n, t in enumerate(text, 1) if a <= n <= b and t.strip()]
    if not chosen:
        return ""
    total = sum(len(t) for _, t in chosen)
    cap = max(200, budget // len(chosen)) if total > budget else None
    return "\n".join(f"[s. {n}] {t if cap is None or len(t) <= cap else t[:cap] + ' …'}" for n, t in chosen)


def material_block(out, key, items_pages, budget=24000):
    """Several items' text for a prompt, each under its own heading, sharing one budget."""
    parts = [x for x in items_pages if x]
    if not parts:
        return ""
    each = budget // len(parts)
    out_parts = []
    for item, pages in parts:
        text = excerpt(out, key, item, pages, each)
        if not text:
            continue
        where = f", s. {pages[0]}–{pages[1]}" if pages else ""
        year = f", {item['year']}" if item.get("year") else ""
        out_parts.append(f"=== {item.get('label') or item['id']} ({KIND_TEXT.get(item.get('kind'), 'muu')}{year}{where})\n{text}")
    return "\n\n".join(out_parts)


def relevant_pages(out, key, text, kinds=("book", "exercise", "other"), top=8, min_score=0.05):
    """The pages of a course's book, exercises and other material most like `text` (a lecture's
    transcript): [(item, [page numbers])], each item's pages in order. At most `top` pages of one item,
    and none that shares too little with the lecture to be about it."""
    items = [m for m in load_materials(out, key) if m.get("kind") in kinds]
    if not items or not text:
        return []
    pages = [(m, n, t) for m in items for n, t in enumerate(read_text(out, key, m), 1) if t.strip()]
    if not pages:
        return []
    vecs = _vectors([terms(text)] + [terms(t) for _, _, t in pages])
    lecture = vecs[0]
    scored = sorted(((_cos(v, lecture), i) for i, v in enumerate(vecs[1:]) if v), reverse=True)
    picked = {}
    for score, i in scored:
        if score < min_score:
            break
        m, n, _ = pages[i]
        if len(picked.setdefault(m["id"], [])) < top:
            picked[m["id"]].append(n)
    return [(m, sorted(picked[m["id"]])) for m in items if picked.get(m["id"])]


def pages_block(out, key, picks, budget=16000):
    """The pages relevant_pages chose, for a prompt: each item under its own heading, sharing one budget."""
    count = sum(len(pp) for _, pp in picks)
    if not count:
        return ""
    cap = max(400, budget // count)
    parts = []
    for item, numbers in picks:
        text = read_text(out, key, item)
        body = "\n".join(f"[s. {n}] {t if len(t) <= cap else t[:cap] + ' …'}" for n in numbers
                         for t in [text[n - 1]] if 0 < n <= len(text))
        year = f", {item['year']}" if item.get("year") else ""
        parts.append(f"=== {item.get('label') or item['id']} ({KIND_TEXT.get(item.get('kind'), 'muu')}{year})\n{body}")
    return "\n\n".join(parts)


# ---------- figures ----------
# The graphs, photos and diagrams in a deck or a book, cut out of their pages so a lecture page can
# show the original instead of redrawing it. They're found from the page's drawing objects: images and
# vector paths that sit together, minus whatever repeats on most pages (a header bar, the logo).
# Kept in courses/<CODE>/figs/: <id>.json lists them page by page, with an image file for each.

FIG_VERSION = 2


def _fig_dir(out, key):
    return course_dir(out, key) / "figs"


def _graphics(page):
    """[(kind, (l, b, r, t))] of a page's images and vector paths, in PDF points."""
    import pypdfium2.raw as raw
    found = []
    for obj in page.get_objects(max_depth=6):
        if obj.type not in (raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_SHADING):
            continue
        try:
            box = tuple(obj.get_bounds())
        except Exception:
            continue
        found.append(("img" if obj.type == raw.FPDF_PAGEOBJ_IMAGE else "path", box))
    return found


def _sig(box):
    return tuple(round(v / 2) for v in box)


def _template(pdf, count):
    """The boxes that repeat on at least half of the pages: the deck's own decoration."""
    if count < 3:
        return set()
    step = max(1, count // 40)
    seen, sampled = Counter(), 0
    for i in range(0, count, step):
        sampled += 1
        seen.update({_sig(b) for _, b in _graphics(pdf[i])})
    return {s for s, n in seen.items() if n >= max(3, sampled / 2)}


def _clusters(boxes, gap, big=0.0):
    """Boxes that touch or nearly touch, merged: [[l, b, r, t, paths, images]], where paths counts only
    lines at least `big` long (a bullet or a plot's dots add nothing on their own)."""
    groups = [[*b, k == "path" and max(b[2] - b[0], b[3] - b[1]) >= big, k == "img"] for k, b in boxes]
    merged = True
    while merged:
        merged = False
        out = []
        for g in groups:
            for o in out:
                if g[0] <= o[2] + gap and o[0] <= g[2] + gap and g[1] <= o[3] + gap and o[1] <= g[3] + gap:
                    o[0], o[1], o[2], o[3] = min(o[0], g[0]), min(o[1], g[1]), max(o[2], g[2]), max(o[3], g[3])
                    o[4] += g[4]
                    o[5] += g[5]
                    merged = True
                    break
            else:
                out.append(g)
        groups = out
    return groups


def find_figures(page, template=frozenset()):
    """The figures on one page: [(l, b, r, t)] in PDF points, largest first, at most three. A figure is an
    image, or at least two sizeable lines drawn together (a plot's axes and curve, a diagram's boxes), that
    is not mostly text: a framed definition or a bulleted list is not one."""
    w, h = page.get_size()
    area, diag = w * h, math.hypot(w, h)
    try:
        tp = page.get_textpage()
        rects = [tp.get_rect(i) for i in range(tp.count_rects())]
    except Exception:
        rects = []
    # A page-sized drawn shape is the background. A page-sized picture that isn't on every page is the
    # slide's actual content (a photo, a scanned slide), so it stays.
    boxes = [(k, b) for k, b in _graphics(page)
             if _sig(b) not in template
             and (k == "img" or (b[2] - b[0]) * (b[3] - b[1]) < 0.92 * area)
             and b[2] > 0 and b[3] > 0 and b[0] < w and b[1] < h]

    def texty(l, b, r, t):
        inside = sum(max(0, min(r, rr) - max(l, rl)) * max(0, min(t, rt) - max(b, rb)) for rl, rb, rr, rt in rects)
        return inside > 0.35 * (r - l) * (t - b)

    figs = []
    for l, b, r, t, paths, images in _clusters(boxes, 0.02 * diag, big=0.02 * diag):
        bw, bh = r - l, t - b
        if bw * bh < 0.025 * area or (bw < 0.15 * w and bh < 0.15 * h):
            continue                                                  # an underline, a small icon
        if not images and (paths < 2 or texty(l, b, r, t)):
            continue                                                  # text in a frame or beside bullets
        figs.append([l, b, r, t])
    if not figs:
        return []
    # the words that belong to it: axis labels and legends just outside its lines
    m = 9
    for f in figs:
        for rl, rb, rr, rt in rects:
            if rl < f[2] + m and rr > f[0] - m and rb < f[3] + m and rt > f[1] - m and (rr - rl) < 1.2 * (f[2] - f[0]) + 40:
                f[0], f[1], f[2], f[3] = min(f[0], rl), min(f[1], rb), max(f[2], rr), max(f[3], rt)
    pad = 6
    figs = [(max(0, l - pad), max(0, b - pad), min(w, r + pad), min(h, t + pad)) for l, b, r, t in figs]
    figs.sort(key=lambda f: (f[2] - f[0]) * (f[3] - f[1]), reverse=True)
    return figs[:3]


def _render(page, box, path):
    """The box cut out of the page as an image, about 1100 px wide (sharp on a phone, light to send)."""
    w, h = page.get_size()
    l, b, r, t = box
    scale = max(1.0, min(4.0, 1100 / max(1.0, r - l)))
    img = page.render(scale=scale).to_pil()
    crop = img.crop((int(l * scale), int((h - t) * scale), int(r * scale), int((h - b) * scale))).convert("RGB")
    crop.save(path, "WEBP", quality=88, method=4)
    return crop.size


def page_figures(out, key, item, numbers):
    """The figures on some pages of an item, worked out once and kept: [{page, n, file, w, h, words}]
    (file under courses/<CODE>/figs/). Pages that cannot be read give none."""
    folder = _fig_dir(out, key)
    index_path = folder / f"{item['id']}.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
        if index.get("v") != FIG_VERSION:
            index = None
    except (OSError, ValueError):
        index = None
    index = index or {"v": FIG_VERSION, "template": None, "pages": {}}
    wanted = [n for n in numbers if str(n) not in index["pages"]]
    if wanted:
        pdf_path = course_dir(out, key) / (item.get("file") or f"{item['id']}.pdf")
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(str(pdf_path))
        except Exception:
            return []
        try:
            count = len(pdf)
            if index["template"] is None:
                index["template"] = [list(s) for s in _template(pdf, count)]
            template = {tuple(s) for s in index["template"]}
            folder.mkdir(parents=True, exist_ok=True)
            for n in wanted:
                found = []
                if 1 <= n <= count:
                    try:
                        page = pdf[n - 1]
                        tp = page.get_textpage()
                        pw, ph = page.get_size()
                        for k, box in enumerate(find_figures(page, template), 1):
                            name = f"{item['id']}-p{n}-{k}.webp"
                            fw, fh = _render(page, box, folder / name)
                            words = _clean(tp.get_text_bounded(*box))
                            found.append({"page": n, "n": k, "file": name, "w": fw, "h": fh,
                                          "words": re.sub(r"\s+", " ", words)[:240],
                                          "pos": _position(box, pw, ph), "near": _near_text(tp, box, ph)})
                    except Exception:
                        found = []
                index["pages"][str(n)] = found
        finally:
            pdf.close()
        _write_atomic(index_path, json.dumps(index, ensure_ascii=False))
    return [f for n in numbers for f in index["pages"].get(str(n), [])]


def _position(box, pw, ph):
    """Where a figure sits on its page, in words: two pictures on one slide are told apart by it."""
    l, b, r, t = box
    cx, cy = (l + r) / 2 / pw, 1 - (b + t) / 2 / ph          # PDF y grows upwards
    across = "left" if cx < 0.4 else "right" if cx > 0.6 else ""
    down = "top" if cy < 0.4 else "bottom" if cy > 0.6 else ""
    return " ".join(x for x in (down, across) if x) or "middle"


def _near_text(tp, box, ph):
    """The text just under a figure, where its caption or label sits ("" when there is none). Not the text
    over it: that is the slide's heading more often than not, cut to the figure's width."""
    l, b, r, t = box
    if b <= 0:
        return ""
    try:
        got = re.sub(r"\s+", " ", _clean(tp.get_text_bounded(l, max(b - 0.07 * ph, 0), r, b))).strip()
    except Exception:
        return ""
    return got[:120] if len(got) > 2 else ""


def figure_file(out, key, name):
    """Where a figure's image is kept (None for a name that is not one of ours)."""
    if not re.fullmatch(r"m[0-9a-f]{10}-p\d+-\d\.webp", str(name)):
        return None
    path = _fig_dir(out, key) / name
    return path if path.is_file() else None


def figure_candidates(out, key, sources, limit=24):
    """The figures to offer for one lecture: [(item, figure)], from (item, [page numbers]) in order, the
    slides first. Each carries its page's first line, so a model that cannot see it can still place it."""
    found = []
    for item, numbers in sources:
        if len(found) >= limit:
            break
        text = read_text(out, key, item)
        for f in page_figures(out, key, item, numbers):
            head = next((l for l in (text[f["page"] - 1] if 0 < f["page"] <= len(text) else "").splitlines()
                         if l.strip()), "")
            found.append((item, {**f, "head": head[:100]}))
            if len(found) >= limit:
                break
    return found


def figures_block(cands):
    """The offered figures for a prompt, one line each: its id, where it is, and the words in it."""
    lines = []
    for k, (item, f) in enumerate(cands, 1):
        where = f"{item.get('label') or item['id']} ({KIND_TEXT.get(item.get('kind'), 'muu')}), s. {f['page']}"
        shape = "wide" if f["w"] > 1.6 * f["h"] else "tall" if f["h"] > 1.3 * f["w"] else "square-ish"
        pos = f", {f['pos']} of the page" if f.get("pos") else ""
        near = f"; text under it: \"{f['near']}\"" if f.get("near") and f["near"] not in f.get("head", "") else ""
        lines.append(f"[K{k}] {where}, {shape}{pos} — page heading: \"{f.get('head', '')}\"; words in the figure: "
                     f"\"{f.get('words') or '(none: a photo or a drawing without text)'}\"{near}")
    return "\n".join(lines)


# ---------- midterms (välitentit) ----------

def upsert_assessment(out, key, fields):
    """Create or change a välitentti. fields: id (absent = new), name, lectures (stems), date, materials."""
    with locked(out, key):
        items = load_assessments(out, key)
        aid = str(fields.get("id") or "").strip()
        item = next((a for a in items if a["id"] == aid), None) if aid else None
        if item is None:
            taken = {a["id"] for a in items}
            n = 1
            while f"vt{n}" in taken:
                n += 1
            # materials None means the course's past midterms by default; a list (even an empty one) is a choice.
            item = {"id": f"vt{n}", "name": f"Välitentti {n}", "lectures": [], "date": "", "materials": None,
                    "created": now_iso()}
            items.append(item)
        if str(fields.get("name") or "").strip():
            item["name"] = str(fields["name"]).strip()[:80]
        if isinstance(fields.get("lectures"), list):
            item["lectures"] = [str(s) for s in fields["lectures"] if str(s).strip()]
        if "date" in fields:
            d = str(fields.get("date") or "").strip()
            item["date"] = d if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else ""
        if isinstance(fields.get("materials"), list):
            item["materials"] = [str(m) for m in fields["materials"] if str(m).strip()]
        if isinstance(fields.get("slides"), list):      # slide sets and notes it covers, chosen by hand
            item["slides"] = clean_decks(fields["slides"], {m["id"]: m for m in load_materials(out, key)})
        if "covers" in fields:
            item["covers"] = re.sub(r"\s+", " ", str(fields.get("covers") or "")).strip()[:500]
        if "instructions" in fields:
            item["instructions"] = clean_instructions(fields.get("instructions"))
        if "depth" in fields:
            item["depth"] = fields["depth"] if fields.get("depth") in DEPTH_KEYS else "normal"
        if "attachments" in fields:
            item["attachments"] = clean_attachments(fields.get("attachments"))
        save_assessments(out, key, items)
    return item


DEPTH_KEYS = ("short", "normal", "deep")          # how far a revision goes (notes.DEPTHS)
LENGTH_KEYS = ("short", "normal", "long")         # how long a practice exam is (notes.PRACTICE_LENGTHS)


def clean_decks(decks, by_id):
    """[{id, pages: [first, last] | None}] for slide sets and notes that exist, pages within the file, each once."""
    out, seen = [], set()
    for d in decks:
        if not isinstance(d, dict):
            continue
        m = by_id.get(str(d.get("id") or ""))
        if not m or m.get("kind") not in ("slides", "other") or m["id"] in seen:
            continue
        seen.add(m["id"])
        pages = d.get("pages")
        try:
            a, b = sorted(int(x) for x in pages) if isinstance(pages, (list, tuple)) and len(pages) == 2 else (0, 0)
        except (TypeError, ValueError):
            a = b = 0
        n = int(m.get("pages") or 0)
        whole = not a or (a <= 1 and b >= n)
        out.append({"id": m["id"], "pages": None if whole else [max(1, a), min(b, n) if n else b]})
    return out


# ---------- practice exams ----------

def upsert_practice(out, key, fields):
    """Create or change a practice exam: its name, what it is for ("" the whole course, or a välitentti's
    id), the kinds of question (notes.QUESTION_TYPES ids, "code:<language>") and its length."""
    with locked(out, key):
        items = load_practice(out, key)
        pid = str(fields.get("id") or "").strip()
        item = next((p for p in items if p["id"] == pid), None) if pid else None
        if item is None:
            taken = {p["id"] for p in items}
            n = 1
            while f"k{n}" in taken:
                n += 1
            item = {"id": f"k{n}", "name": f"Harjoituskoe {n}", "scope": "", "types": [], "length": "normal",
                    "created": now_iso()}
            items.append(item)
        if str(fields.get("name") or "").strip():
            item["name"] = str(fields["name"]).strip()[:80]
        if "scope" in fields:
            item["scope"] = re.sub(r"[^a-z0-9]", "", str(fields.get("scope") or "").lower())[:16]
        if isinstance(fields.get("types"), list):
            kinds = [str(t).strip().lower() for t in fields["types"]]
            item["types"] = list(dict.fromkeys(t for t in kinds if re.fullmatch(r"[a-z]+(?::[a-z+]+)?", t)))[:12]
        if fields.get("length") in LENGTH_KEYS:
            item["length"] = fields["length"]
        if "instructions" in fields:
            item["instructions"] = clean_instructions(fields.get("instructions"))
        if "attachments" in fields:
            item["attachments"] = clean_attachments(fields.get("attachments"))
        save_practice(out, key, items)
    return item


def remove_practice(out, key, pid):
    with locked(out, key):
        items = load_practice(out, key)
        keep = [p for p in items if p["id"] != pid]
        if len(keep) == len(items):
            return None
        save_practice(out, key, keep)
    return next(p for p in items if p["id"] == pid)


def mark_practice_built(out, key, pid, page):
    with locked(out, key):
        items = load_practice(out, key)
        for p in items:
            if p["id"] == pid:
                p.update(page=page, built=now_iso())
        save_practice(out, key, items)


def remove_assessment(out, key, aid):
    with locked(out, key):
        items = load_assessments(out, key)
        keep = [a for a in items if a["id"] != aid]
        if len(keep) == len(items):
            return None
        save_assessments(out, key, keep)
    return next(a for a in items if a["id"] == aid)


def mark_built(out, key, aid, page, versions):
    """Remember what a välitentti's page was built from, so a lecture rewritten later shows it is out of date."""
    with locked(out, key):
        items = load_assessments(out, key)
        for a in items:
            if a["id"] == aid:
                a.update(page=page, built=now_iso(), built_from=versions)
        save_assessments(out, key, items)


def parse_range(text, count):
    """ "1-6", "3", "2,4-5" -> sorted 1-based lecture numbers within 1..count. """
    found = set()
    for part in re.split(r"[,\s]+", str(text or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)|(\d+)", part)
        if not m:
            raise ValueError(f"luentoväli '{part}' ei ole muotoa 1-6")
        a, b = (int(m[1]), int(m[2])) if m[1] else (int(m[3]), int(m[3]))
        found.update(range(min(a, b), max(a, b) + 1))
    return sorted(n for n in found if 1 <= n <= count)


def range_label(numbers):
    """[1, 2, 3, 5] -> "1–3, 5" """
    runs = []
    for n in sorted(numbers):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ", ".join(f"{a}–{b}" if a != b else str(a) for a, b in runs)
