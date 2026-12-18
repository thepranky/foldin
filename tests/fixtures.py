"""Synthetic Word documents for the combine markups tests.

Built from raw WordprocessingML so tests control tracked changes, comments,
notes, headers and numbering exactly. Every plain string is split into at
least two runs with distinct rsids, so all tests exercise run fragmentation.
"""

import io
from dataclasses import dataclass, field
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
    'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="w14 w15"'
)
DATE = "2026-11-01T00:00:00Z"


@dataclass(frozen=True)
class Ins:
    text: str
    author: str
    date: str = DATE


@dataclass(frozen=True)
class Del:
    text: str
    author: str
    date: str = DATE


@dataclass(frozen=True)
class B:
    """Bold text."""
    text: str


@dataclass(frozen=True)
class Link:
    text: str


@dataclass(frozen=True)
class Sdt:
    """Text inside an inline content control."""
    text: str


@dataclass(frozen=True)
class Raw:
    """Verbatim run XML, for tests that need direct run properties."""
    xml: str


@dataclass(frozen=True)
class C:
    """Text anchored by comment ``comment_id``."""
    comment_id: int
    text: str


@dataclass(frozen=True)
class P:
    parts: tuple
    num: int | None = None
    style: str | None = None
    level: int = 0

    def __init__(self, *parts, num=None, style=None, level=0):
        object.__setattr__(self, "parts", parts)
        object.__setattr__(self, "num", num)
        object.__setattr__(self, "style", style)
        object.__setattr__(self, "level", level)


@dataclass(frozen=True)
class T:
    rows: list = field(default_factory=list)


@dataclass(frozen=True)
class Comment:
    id: int
    author: str
    text: str
    parent: int | None = None
    date: str = DATE


class _Ids:
    def __init__(self):
        self.revision = 100
        self.rsid = 0x00A00000

    def next_revision(self):
        self.revision += 1
        return self.revision

    def next_rsid(self):
        self.rsid += 1
        return f"{self.rsid:08X}"


def _t(text):
    return f'<w:t xml:space="preserve">{escape(text)}</w:t>'


def _run(text, ids, *, bold=False, deleted=False):
    out = []
    for piece in text.split("\t"):
        if out:
            out.append("<w:tab/>")
        if piece:
            out.append(f'<w:delText xml:space="preserve">{escape(piece)}</w:delText>' if deleted else _t(piece))
    props = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f'<w:r w:rsidR="{ids.next_rsid()}">{props}{"".join(out)}</w:r>'


def _runs(text, ids, **kwargs):
    if len(text) < 2:
        return _run(text, ids, **kwargs) if text else ""
    middle = len(text) // 2
    return _run(text[:middle], ids, **kwargs) + _run(text[middle:], ids, **kwargs)


def _part(part, ids, links):
    if isinstance(part, str):
        return _runs(part, ids)
    if isinstance(part, B):
        return _runs(part.text, ids, bold=True)
    if isinstance(part, Ins):
        return f'<w:ins w:id="{ids.next_revision()}" w:author="{escape(part.author)}" w:date="{part.date}">{_runs(part.text, ids)}</w:ins>'
    if isinstance(part, Del):
        return (f'<w:del w:id="{ids.next_revision()}" w:author="{escape(part.author)}" w:date="{part.date}">'
                f'{_runs(part.text, ids, deleted=True)}</w:del>')
    if isinstance(part, Link):
        links.append(f"rIdLink{len(links) + 1}")
        return f'<w:hyperlink r:id="{links[-1]}">{_runs(part.text, ids)}</w:hyperlink>'
    if isinstance(part, Sdt):
        return f"<w:sdt><w:sdtPr/><w:sdtContent>{_runs(part.text, ids)}</w:sdtContent></w:sdt>"
    if isinstance(part, Raw):
        return part.xml
    if isinstance(part, C):
        return (f'<w:commentRangeStart w:id="{part.comment_id}"/>{_runs(part.text, ids)}<w:commentRangeEnd w:id="{part.comment_id}"/>'
                f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:commentReference w:id="{part.comment_id}"/></w:r>')
    raise TypeError(part)


def _paragraph(block, ids, links, extra=""):
    props = []
    if block.style:
        props.append(f'<w:pStyle w:val="{block.style}"/>')
    if block.num is not None:
        props.append(f'<w:numPr><w:ilvl w:val="{block.level}"/><w:numId w:val="{block.num}"/></w:numPr>')
    ppr = f"<w:pPr>{''.join(props)}</w:pPr>" if props else ""
    return f"<w:p>{ppr}{''.join(_part(p, ids, links) for p in block.parts)}{extra}</w:p>"


def _cell(cell, ids, links):
    """A cell's paragraphs: one, from words or a ``P``, or several from a list of them, which may hold tables."""
    return "".join(_table(p, ids, links) if isinstance(p, T) else _paragraph(p if isinstance(p, P) else P(p), ids, links)
                   for p in (cell if isinstance(cell, list) else [cell]))


def _table(block, ids, links):
    rows = "".join(
        "<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr>{_cell(cell, ids, links)}</w:tc>' for cell in row) + "</w:tr>"
        for row in block.rows)
    return f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>{rows}</w:tbl>'


def docx(*blocks, comments=(), footnotes=(), header=None, styles_xml=None, numbering_xml=None):
    ids = _Ids()
    links = []
    body = []
    for position, block in enumerate(blocks):
        if isinstance(block, T):
            body.append(_table(block, ids, links))
            continue
        extra = ""
        if position == 0 and footnotes:
            extra = "".join(f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="{n}"/></w:r>'
                            for n in range(1, len(footnotes) + 1))
        body.append(_paragraph(block, ids, links, extra))
    sect = '<w:sectPr>' + ('<w:headerReference w:type="default" r:id="rIdHeader1"/>' if header else "") + "</w:sectPr>"
    document = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NS}><w:body>{"".join(body)}{sect}</w:body></w:document>'

    rels = ['<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
            '<Relationship Id="rIdNumbering" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>']
    rels += [f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
             f'Target="https://example.com/{n}" TargetMode="External"/>' for n, rid in enumerate(links, 1)]
    types = ['<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>',
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>',
             '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>']
    parts = {}
    if comments:
        para_ids = {c.id: f"{0x10000000 + c.id:08X}" for c in comments}
        parts["word/comments.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:comments {NS}>' + "".join(
            f'<w:comment w:id="{c.id}" w:author="{escape(c.author)}" w:date="{c.date}" w:initials="{escape(c.author[:1])}">'
            f'<w:p w14:paraId="{para_ids[c.id]}"><w:r>{_t(c.text)}</w:r></w:p></w:comment>' for c in comments) + "</w:comments>"
        parts["word/commentsExtended.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w15:commentsEx {NS}>' + "".join(
            f'<w15:commentEx w15:paraId="{para_ids[c.id]}"' + (f' w15:paraIdParent="{para_ids[c.parent]}"' if c.parent else "") + ' w15:done="0"/>'
            for c in comments) + "</w15:commentsEx>"
        rels.append('<Relationship Id="rIdComments" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>')
        rels.append('<Relationship Id="rIdCommentsEx" Type="http://schemas.microsoft.com/office/2011/relationships/commentsExtended" Target="commentsExtended.xml"/>')
        types.append('<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>')
        types.append('<Override PartName="/word/commentsExtended.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.commentsExtended+xml"/>')
    if footnotes:
        notes = ('<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
                 '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>')
        notes += "".join(f'<w:footnote w:id="{n}">{_paragraph(P(text), ids, links)}</w:footnote>' for n, text in enumerate(footnotes, 1))
        parts["word/footnotes.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {NS}>{notes}</w:footnotes>'
        rels.append('<Relationship Id="rIdFootnotes" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>')
        types.append('<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>')
    if header:
        parts["word/header1.xml"] = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {NS}>{_paragraph(P(header), ids, links)}</w:hdr>'
        rels.append('<Relationship Id="rIdHeader1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>')
        types.append('<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>')

    styles = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}>'
              '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style></w:styles>')
    numbering = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering {NS}>'
                 '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
                 '<w:lvlText w:val="%1."/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')
    if styles_xml is not None:
        styles = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {NS}>{styles_xml}</w:styles>'
    if numbering_xml is not None:
        numbering = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering {NS}>{numbering_xml}</w:numbering>'
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>' + "".join(types) + "</Types>")
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                 "</Relationships>")
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(rels) + "</Relationships>")
    out = io.BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        for name, data in [("[Content_Types].xml", content_types), ("_rels/.rels", root_rels), ("word/document.xml", document),
                           ("word/_rels/document.xml.rels", doc_rels), ("word/styles.xml", styles), ("word/numbering.xml", numbering),
                           *sorted(parts.items())]:
            info = __import__("zipfile").ZipInfo(name, date_time=(2026, 11, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, data)
    return out.getvalue()


def text_of(raw):
    """Accepted text of each body paragraph, in order (tracked deletions left out)."""
    with ZipFile(io.BytesIO(raw)) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    w = "{%s}" % W_NS
    out = []
    for paragraph in root.iter(w + "p"):
        if any(a.tag == w + "comment" for a in paragraph.iterancestors()):
            continue
        text = []
        for node in paragraph.iter(w + "t", w + "tab"):
            if any(a.tag == w + "del" for a in node.iterancestors()):
                continue
            text.append("\t" if node.tag == w + "tab" else (node.text or ""))
        out.append("".join(text))
    return out
