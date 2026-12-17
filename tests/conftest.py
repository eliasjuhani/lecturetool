"""Every test runs against a throwaway data folder: the app, notes.py and publish.py read
LUENNOT_HOME, so queue.db, runs/ and lectures/ here never touch the real ones."""
import json, os, sys, tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["LUENNOT_HOME"] = tempfile.mkdtemp(prefix="luennot-test-")
HOME = Path(os.environ["LUENNOT_HOME"])


@pytest.fixture
def home():
    """The data folder, emptied of lectures and runs before each test."""
    import shutil
    for sub in ("lectures", "runs"):
        shutil.rmtree(HOME / sub, ignore_errors=True)
        (HOME / sub).mkdir(parents=True, exist_ok=True)   # a thread from a test before may have just made it
    return HOME


def write_page(out, stem, title="Luento", rid="rec-1", **extra):
    """A minimal lecture page json, the shape notes.py writes."""
    page = {"title": title, "id": rid, "language": "fi", "ui": {},
            "steps": [{"kind": "intro", "paragraphs": ["x"]},
                      {"kind": "lesson", "section": "Osa", "title": "Askel", "blocks": [{"type": "p", "text": "t"}]},
                      {"kind": "done"}],
            "recap": []}
    page.update(extra)
    (Path(out) / f"{stem}.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    return page


def write_run(home, rid, **info):
    """runs/<id>/info.json and a transcript folder with an empty transcript, as transcribe.py leaves them."""
    run = Path(home) / "runs" / rid
    (run / "full").mkdir(parents=True, exist_ok=True)
    (run / "info.json").write_text(json.dumps({"id": rid, **info}, ensure_ascii=False), encoding="utf-8")
    (run / "full" / "batched.json").write_text(json.dumps({"text": "", "segments": []}), encoding="utf-8")
    return run / "full"


def make_pdf(pages):
    """A small real PDF with a text layer: one page per list of lines. Enough for pypdf to read back."""
    objs = []
    def add(body):
        objs.append(body)
        return len(objs)
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    kids = []
    pages_id = len(objs) + 1 + 2 * len(pages)          # the /Pages object comes after every page
    for lines in pages:
        stream = b"BT /F1 12 Tf 50 780 Td 14 TL " + b" ".join(
            b"(" + line.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(")
            .replace(b")", b"\\)") + b") '" for line in lines) + b" ET"
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
                        b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (pages_id, content, font)))
    assert add(b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)) == pages_id
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, xref)
    return bytes(out)
