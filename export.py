"""A document written from a course (documents.py) as a file to hand in: PDF, Word or Markdown.

    python export.py --course TBM.010 --doc d1 --format pdf

PDF is the finished page (the Valmis view) printed by Edge or Chrome through Playwright, so it looks
the way the page does: the same type, the formulas through KaTeX, the slide pictures. Word is built
here, without python-docx: real Word styles (Title, Heading 2, Normal, Quote, List Bullet, Caption)
so the text can be restyled in Word in one go, and when a Word template (.dotx/.docx) was attached to
the instructions, that template's styles, page size, margins, headers and footers are used instead.

Files are made in lectures/courses/<CODE>/exports/ and made again only when the text has changed.
"""
import argparse
import html
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import documents
import materials

FORMATS = {
    "pdf": ("application/pdf", "PDF"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "Word"),
    "md": ("text/markdown; charset=utf-8", "Markdown"),
}


def exports_dir(out, key):
    return materials.course_dir(out, key) / "exports"


def file_name(content, fmt):
    """What the download is called: the document's title, safe on every system."""
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", content.get("title") or "Teksti").strip(" .")[:80] or "Teksti"
    return f"{title}.{fmt}"


def make(out, key, doc_id, fmt):
    """The document as a file in `fmt`, made now if it's missing or older than the text. Returns its path.
    Raises RuntimeError with a sentence for the page when it can't be made."""
    if fmt not in FORMATS:
        raise RuntimeError(f"tuntematon muoto {fmt}")
    content = documents.load_content(out, key, doc_id)
    if not content:
        raise RuntimeError("tekstiä ei ole vielä kirjoitettu")
    sources = [documents.content_path(out, key, doc_id)]
    if fmt == "pdf":       # printed from the page, which is rebuilt when its look changes
        sources.append(Path(out) / f"{documents.stem_of(key, doc_id)}.html")
    target = exports_dir(out, key) / f"{documents.stem_of(key, doc_id)}.{fmt}"
    if target.is_file() and all(target.stat().st_mtime >= f.stat().st_mtime for f in sources if f.is_file()):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = documents.find(out, key, doc_id) or {}
    if fmt == "pdf":
        data = to_pdf(out, key, content)
    elif fmt == "docx":
        data = to_docx(out, key, content, template_for(out, key, doc))
    else:
        data = to_md(content).encode("utf-8")
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


# ---------- PDF ----------

def to_pdf(out, key, content):
    page = Path(out) / f"{documents.stem_of(key, content['id'])}.html"
    if not page.is_file():
        documents.render(out, key, content)
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        raise RuntimeError("PDF tarvitsee Playwrightin: .venv\\Scripts\\pip install playwright")
    with sync_playwright() as pw:
        browser = launch(pw)
        try:
            tab = browser.new_page()
            tab.emulate_media(media="print", color_scheme="light")
            try:   # KaTeX and the fonts come from the network; without it the page still prints, plainer
                tab.goto(page.resolve().as_uri(), wait_until="networkidle", timeout=30000)
            except Exception:
                pass
            tab.evaluate("document.fonts && document.fonts.ready")
            footer = ('<div style="width:100%;font:9px Georgia,serif;color:#6B6A66;text-align:center">'
                      '<span class="pageNumber"></span> / <span class="totalPages"></span></div>')
            return tab.pdf(format="A4", print_background=True, display_header_footer=True,
                           header_template="<div></div>", footer_template=footer,
                           margin={"top": "22mm", "bottom": "22mm", "left": "24mm", "right": "24mm"})
        finally:
            browser.close()


def launch(pw):
    """Edge comes with Windows 11; then Chrome; then Playwright's own Chromium if it was installed."""
    tried = []
    for channel in ("msedge", "chrome", None):
        try:
            return pw.chromium.launch(channel=channel, headless=True) if channel else pw.chromium.launch(headless=True)
        except Exception as e:
            tried.append(f"{channel or 'chromium'}: {str(e).splitlines()[0][:80]}")
    raise RuntimeError("PDF:n tekemiseen tarvitaan Edge tai Chrome (" + "; ".join(tried) + ")")


# ---------- Markdown ----------

def to_md(content):
    lines = [f"# {content.get('title') or ''}", ""]
    for b in content.get("blocks") or []:
        t = b.get("type")
        if t == "h":
            lines += [f"## {b['text']}", ""]
        elif t == "p":
            lines += [b["text"], ""]
        elif t == "quote":
            lines += ["> " + b["text"].replace("\n", "\n> "), ""]
        elif t == "list":
            lines += [f"- {x}" for x in b["items"]] + [""]
        elif t == "math":
            lines += ["$$", b["tex"], "$$", ""]
        elif t == "picture" and b.get("caption"):
            lines += [f"*Kuva: {b['caption']}*", ""]
    return "\n".join(lines).rstrip() + "\n"


# ---------- Word ----------

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
}
DOC_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
TEMPLATE_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml"
IMAGE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
EMU_PER_TWIP = 635


def template_for(out, key, doc):
    """The first Word file attached to the document's instructions, if any: its styles are the teacher's."""
    for meta in materials.attachment_info(out, key, doc.get("attachments")):
        if Path(meta.get("name") or "").suffix.lower() in (".dotx", ".docx", ".dotm", ".docm"):
            for f in materials.attach_dir(out, key).glob(meta["id"] + ".*"):
                if f.suffix.lower() in (".dotx", ".docx", ".dotm", ".docm") and zipfile.is_zipfile(f):
                    return f
    return None


def esc(text):
    return html.escape(text or "", quote=False)


def runs(text, rpr=""):
    """Text with $...$ in it as Word runs: the formulas in Cambria Math, line breaks as breaks."""
    out = []
    for part in re.split(r"(\$[^$]+\$)", text or ""):
        if not part:
            continue
        if re.fullmatch(r"\$[^$]+\$", part):
            out.append(f'<w:r><w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/><w:i/>{rpr}</w:rPr>'
                       f'<w:t xml:space="preserve">{esc(part[1:-1])}</w:t></w:r>')
            continue
        lines = part.split("\n")
        for i, line in enumerate(lines):
            if i:
                out.append("<w:r><w:br/></w:r>")
            if line:
                out.append(f'<w:r>{f"<w:rPr>{rpr}</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{esc(line)}</w:t></w:r>')
    return "".join(out)


def para(body, style=None, ppr=""):
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + ppr
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{body}</w:p>"


def style_ids(styles_xml):
    """{lower-case style name: styleId}: a Finnish Word calls Heading 2 "Otsikko2" in its ids, so styles are
    found by their built-in names instead."""
    found = {}
    for m in re.finditer(r'<w:style\b[^>]*w:styleId="([^"]+)"[^>]*>(.*?)</w:style>', styles_xml, re.S):
        name = re.search(r'<w:name w:val="([^"]+)"', m[2])
        if name:
            found.setdefault(name[1].lower(), m[1])
    return found


def page_width_emu(sect):
    """The text's width on the page, from a section's size and margins, for sizing pictures."""
    w = re.search(r'<w:pgSz\b[^>]*w:w="(\d+)"', sect or "")
    left = re.search(r'<w:pgMar\b[^>]*w:left="(\d+)"', sect or "")
    right = re.search(r'<w:pgMar\b[^>]*w:right="(\d+)"', sect or "")
    if w and left and right:
        return max(2 * 914400, (int(w[1]) - int(left[1]) - int(right[1])) * EMU_PER_TWIP)
    return 6 * 914400


def picture_png(out, key, src):
    item_id, _, page = (src or "").partition(":")
    path = documents.page_image(out, key, item_id, int(page)) if page.isdigit() else None
    if not path:
        return None
    from PIL import Image

    with Image.open(path) as im:
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "PNG", optimize=True)
        return buf.getvalue(), im.size


def picture_run(rid, n, size, width_emu, caption):
    w_px, h_px = size
    cx = min(width_emu, int(w_px * 9525))            # 96 dpi, never wider than the text
    cy = int(cx * h_px / max(1, w_px))
    return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{n}" name="Kuva {n}" descr="{html.escape(caption or "")}"/>'
            f'<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            f'<a:graphic><a:graphicData uri="{NS["pic"]}"><pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="kuva{n}.png"/>'
            f'<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch>'
            f'</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            f'</wp:inline></w:drawing></w:r>')


def body_xml(out, key, content, ids, width_emu):
    """The document's paragraphs, and the pictures they need: (xml, [(rid, png bytes)])."""
    def sid(*names):
        return next((ids[n] for n in names if n in ids), None)

    title_style = sid("title", "heading 1")
    h_style = sid("heading 2", "heading 1")
    quote_style = sid("quote", "intense quote")
    bullet_style = sid("list bullet")
    list_style = bullet_style or sid("list paragraph")
    caption_style = sid("caption")
    math_style = sid("normal")
    parts, media = [para(runs(content.get("title") or ""), title_style)], []
    for b in content.get("blocks") or []:
        t = b.get("type")
        if t == "h":
            parts.append(para(runs(b["text"]), h_style, "<w:keepNext/>"))
        elif t == "p":
            parts.append(para(runs(b["text"])))
        elif t == "quote":
            parts.append(para(runs(b["text"]), quote_style,
                              "" if quote_style else '<w:ind w:left="567"/>'))
        elif t == "list":
            for x in b["items"]:
                lead = "" if bullet_style else "• "
                parts.append(para(runs(lead + x), list_style,
                                  "" if bullet_style else '<w:ind w:left="567" w:hanging="283"/>'))
        elif t == "math":
            parts.append(para(runs("$" + b["tex"] + "$"), math_style, '<w:jc w:val="center"/>'))
        elif t == "picture":
            got = picture_png(out, key, b.get("src"))
            if not got:
                continue
            png, size = got
            n = len(media) + 1
            rid = f"rIdLuennotKuva{n}"
            media.append((rid, png))
            parts.append(para(picture_run(rid, n, size, width_emu, b.get("caption")), None,
                              '<w:keepNext/><w:spacing w:before="120" w:after="60"/>'))
            if b.get("caption"):
                parts.append(para(runs(b["caption"]), caption_style) if caption_style
                             else para(runs(b["caption"], '<w:i/><w:sz w:val="18"/>')))
    return "".join(parts), media


def to_docx(out, key, content, template=None):
    if template:
        try:
            return docx_from_template(out, key, content, template)
        except (KeyError, zipfile.BadZipFile, ValueError):
            pass                     # an odd template: the plain document is better than none
    ids = style_ids(STYLES)
    xml, media = body_xml(out, key, content, ids, page_width_emu(DEFAULT_SECT))
    files = {
        "[Content_Types].xml": CONTENT_TYPES,
        "_rels/.rels": ROOT_RELS,
        "docProps/core.xml": core_xml(content),
        "word/styles.xml": STYLES,
        "word/numbering.xml": NUMBERING,
        "word/settings.xml": SETTINGS,
        "word/_rels/document.xml.rels": document_rels(BASE_RELS, media),
        "word/document.xml": DOC_START + "<w:body>" + xml + DEFAULT_SECT + "</w:body></w:document>",
    }
    return pack(files, media)


def docx_from_template(out, key, content, template):
    with zipfile.ZipFile(template) as z:
        files = {n: z.read(n) for n in z.namelist()}
    doc = files["word/document.xml"].decode("utf-8")
    styles = files.get("word/styles.xml", b"").decode("utf-8")
    start = re.search(r"<w:document\b[^>]*>", doc)
    if not start:
        raise ValueError("no document element")
    root = start[0]
    for prefix, uri in NS.items():
        if f"xmlns:{prefix}=" not in root:
            root = root[:-1] + f' xmlns:{prefix}="{uri}">'
    sects = re.findall(r"<w:sectPr\b.*?</w:sectPr>", doc, re.S)
    sect = sects[-1] if sects else DEFAULT_SECT
    xml, media = body_xml(out, key, content, style_ids(styles), page_width_emu(sect))
    head = doc[:start.start()] or '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    files["word/document.xml"] = head + root + "<w:body>" + xml + sect + "</w:body></w:document>"
    rels = files.get("word/_rels/document.xml.rels", BASE_RELS.encode()).decode("utf-8")
    files["word/_rels/document.xml.rels"] = document_rels(rels, media)
    types = files["[Content_Types].xml"].decode("utf-8").replace(TEMPLATE_MAIN, DOC_MAIN) \
        .replace("application/vnd.ms-word.template.macroEnabledTemplate.main+xml", DOC_MAIN)
    files["[Content_Types].xml"] = types
    files["docProps/core.xml"] = core_xml(content)
    if "docProps/core.xml" not in types:
        files["[Content_Types].xml"] = types.replace(
            "</Types>", '<Override PartName="/docProps/core.xml" '
                        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    files.pop("word/vbaProject.bin", None)
    return pack(files, media)


def document_rels(rels, media):
    extra = "".join(f'<Relationship Id="{rid}" Type="{IMAGE_REL}" Target="media/luennot-{i}.png"/>'
                    for i, (rid, _) in enumerate(media, 1))
    return rels.replace("</Relationships>", extra + "</Relationships>")


def pack(files, media):
    types = files["[Content_Types].xml"]
    types = types.decode("utf-8") if isinstance(types, bytes) else types
    if media and 'Extension="png"' not in types:
        types = types.replace("<Default ", '<Default Extension="png" ContentType="image/png"/><Default ', 1)
    files["[Content_Types].xml"] = types
    for i, (_, png) in enumerate(media, 1):
        files[f"word/media/luennot-{i}.png"] = png
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", files.pop("[Content_Types].xml"))
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def core_xml(content):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{esc(content.get("title"))}</dc:title>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{stamp}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{stamp}</dcterms:modified>'
            '</cp:coreProperties>')


DOC_START = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document '
             + " ".join(f'xmlns:{p}="{u}"' for p, u in NS.items()) + ">")
# A4, 2.5 cm margins
DEFAULT_SECT = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1418" w:right="1418" w:bottom="1418" '
                'w:left="1418" w:header="709" w:footer="709" w:gutter="0"/></w:sectPr>')
CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                 '<Default Extension="xml" ContentType="application/xml"/>'
                 f'<Override PartName="/word/document.xml" ContentType="{DOC_MAIN}"/>'
                 '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                 '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
                 '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
                 '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                 '</Types>')
ROOT_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
             '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
             '</Relationships>')
BASE_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
             '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
             '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
             '</Relationships>')
SETTINGS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:defaultTabStop w:val="709"/><w:characterSpacingControl w:val="doNotCompress"/></w:settings>')
NUMBERING = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
             '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/>'
             '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/>'
             '<w:pPr><w:ind w:left="567" w:hanging="283"/></w:pPr></w:lvl></w:abstractNum>'
             '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')


def _style(sid, name, ppr="", rpr="", kind="paragraph", based="Normal", extra=""):
    return (f'<w:style w:type="{kind}" w:styleId="{sid}"><w:name w:val="{name}"/>'
            + (f'<w:basedOn w:val="{based}"/>' if based else "") + extra
            + (f"<w:pPr>{ppr}</w:pPr>" if ppr else "") + (f"<w:rPr>{rpr}</w:rPr>" if rpr else "") + "</w:style>")


INK, MUTED = "1A1A19", "5A5955"
SERIF = '<w:rFonts w:ascii="Georgia" w:hAnsi="Georgia" w:cs="Georgia"/>'
# The finished page's look, in Word: a serif text face, dark ink, quiet grey for captions and quotes.
STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
          f'<w:docDefaults><w:rPrDefault><w:rPr>{SERIF}<w:color w:val="{INK}"/><w:sz w:val="23"/><w:szCs w:val="23"/>'
          '<w:lang w:val="fi-FI"/></w:rPr></w:rPrDefault>'
          '<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="324" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
          + _style("Normal", "Normal", based="", extra="<w:qFormat/>")
          + _style("Title", "Title", '<w:spacing w:after="320"/>', f'<w:b/><w:sz w:val="44"/><w:szCs w:val="44"/>',
                   extra='<w:next w:val="Normal"/><w:qFormat/>')
          + _style("Heading1", "heading 1", '<w:keepNext/><w:spacing w:before="360" w:after="120"/><w:outlineLvl w:val="0"/>',
                   '<w:b/><w:sz w:val="32"/><w:szCs w:val="32"/>', extra='<w:next w:val="Normal"/><w:qFormat/>')
          + _style("Heading2", "heading 2", '<w:keepNext/><w:spacing w:before="320" w:after="100"/><w:outlineLvl w:val="1"/>',
                   '<w:b/><w:sz w:val="28"/><w:szCs w:val="28"/>', extra='<w:next w:val="Normal"/><w:qFormat/>')
          + _style("Quote", "Quote", '<w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="D6D4CE"/></w:pBdr>'
                   '<w:ind w:left="340"/>', f'<w:color w:val="{MUTED}"/>', extra="<w:qFormat/>")
          + _style("ListBullet", "List Bullet", '<w:numPr><w:numId w:val="1"/></w:numPr><w:spacing w:after="80"/>'
                   '<w:ind w:left="567" w:hanging="283"/>')
          + _style("Caption", "caption", '<w:spacing w:before="40" w:after="240"/>',
                   f'<w:i/><w:color w:val="{MUTED}"/><w:sz w:val="18"/><w:szCs w:val="18"/>', extra="<w:qFormat/>")
          + "</w:styles>")


def main():
    p = argparse.ArgumentParser(description="Save a course document as PDF, Word or Markdown.")
    p.add_argument("--course", required=True)
    p.add_argument("--doc", required=True)
    p.add_argument("--format", choices=sorted(FORMATS), default="pdf")
    p.add_argument("--out", default="lectures")
    args = p.parse_args()
    try:
        print(make(Path(args.out), args.course, args.doc, args.format))
    except RuntimeError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
