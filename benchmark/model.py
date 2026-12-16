"""A small contract model and its Word writer. It shares no code with the merge engine it helps to test."""

from __future__ import annotations

import io
import random
import zipfile
import zlib
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, quoteattr

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:v="urn:schemas-microsoft-com:vml" '
      'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
      'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="w14 w15"')
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
KIND = "application/vnd.openxmlformats-officedocument.wordprocessingml"
DATE = "2026-11-20T10:00:00Z"
STYLES = {"title": ("Title", None), "h1": ("Heading1", 0), "p2": ("Clause2", 1), "p3": ("Clause3", 2), "sch": ("ScheduleHeading", None),
          "plain": ("BodyText", None), "cell": ("TableText", None), "note": ("FootnoteText", None), "header": ("Header", None),
          "box": ("BodyText", None)}


@dataclass
class Piece:
    text: str = ""
    kind: str = "text"  # text | ref | note | link | start | end (comment range)
    data: object = None
    bold: bool = False
    rev: tuple | None = None  # ("ins" | "del", author)
    bold_by: str | None = None


@dataclass
class Block:
    id: str
    kind: str
    pieces: list = field(default_factory=list)
    rows: list = field(default_factory=list)  # tables: [(cells, inserted by or None)]
    rev: tuple | None = None  # whole paragraph: ("ins" | "del" | "moveFrom" | "moveTo", author)
    indent: int = 0
    indent_by: str | None = None
    box: "Block | None" = None

    def text(self, accept=True):
        skip = "del" if accept else "ins"
        return "".join(p.text for p in self.pieces if p.kind in {"text", "link"} and not (p.rev and p.rev[0] == skip))


@dataclass
class Comment:
    id: int
    author: str
    text: str
    parent: int | None = None


@dataclass
class Doc:
    title: str
    header: Block
    blocks: list
    notes: dict = field(default_factory=dict)
    comments: list = field(default_factory=list)
    links: dict = field(default_factory=dict)
    contents: bool = False

    def walk(self):
        """Every paragraph block, with tables opened up."""
        for block in self.blocks:
            if block.kind == "table":
                for cells, _ in block.rows:
                    yield from cells
            else:
                yield block
        yield from self.notes.values()
        yield self.header

    def find(self, block_id):
        return next((b for b in self.walk() if b.id == block_id), None)


class Writer:
    def __init__(self, doc, seed):
        self.doc, self.random, self.revision = doc, random.Random(seed), 1000
        self.numbers, count = {}, 0
        for block in doc.blocks:
            if block.kind == "h1" and not (block.rev and block.rev[0] in {"del", "moveFrom"}):
                count += 1
                self.numbers[block.id] = str(count)
        self.note_numbers = {}
        for block in doc.walk():
            for piece in block.pieces:
                if piece.kind == "note":
                    self.note_numbers.setdefault(piece.data, len(self.note_numbers) + 1)

    def mark(self, tag, author, inner="", close=True):
        self.revision += 1
        head = f'<w:{tag} w:id="{self.revision}" w:author={quoteattr(author)} w:date="{DATE}"'
        return f"{head}>{inner}</w:{tag}>" if close else head + "/>"

    def run(self, text, *, bold=False, bold_by=None, deleted=False, props=""):
        """One piece of text as several runs, as Word leaves it after a few rounds of typing."""
        rpr = ("<w:b/>" if bold else "") + props
        if bold_by:
            rpr += self.mark("rPrChange", bold_by, "<w:rPr/>")
        rpr = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
        cuts = sorted({0, len(text), *(self.random.randrange(len(text) + 1) for _ in range(self.random.choice([0, 0, 1, 2])))})
        tag = "delText" if deleted else "t"
        return "".join(f'<w:r w:rsidR="{self.random.randrange(16 ** 8):08X}">{rpr}<w:{tag} xml:space="preserve">{escape(text[a:b])}</w:{tag}></w:r>'
                       for a, b in zip(cuts, cuts[1:]))

    def field(self, code, shown, tag="t"):
        return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>' f'<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
                '<w:r><w:fldChar w:fldCharType="separate"/></w:r>' f"<w:r><w:{tag}>{escape(shown)}</w:{tag}></w:r>" '<w:r><w:fldChar w:fldCharType="end"/></w:r>')

    def piece(self, piece, whole):
        rev = piece.rev or whole
        deleted = bool(rev and rev[0] == "del")  # Word keeps ordinary text in the old place of a moved clause
        if piece.kind == "start":
            return f'<w:commentRangeStart w:id="{piece.data}"/>'
        if piece.kind == "end":
            return (f'<w:commentRangeEnd w:id="{piece.data}"/><w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
                    f'<w:commentReference w:id="{piece.data}"/></w:r>')
        if piece.kind == "ref":
            xml = self.field(f"REF _Ref{piece.data} \\r \\h", self.numbers.get(piece.data, "0"), "delText" if deleted else "t")
        elif piece.kind == "note":
            xml = f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="{self.note_numbers[piece.data]}"/></w:r>'
        else:
            xml = self.run(piece.text, bold=piece.bold, bold_by=piece.bold_by, deleted=deleted,
                           props='<w:rStyle w:val="Hyperlink"/>' if piece.kind == "link" else "")
        if rev and xml:
            xml = self.mark(rev[0], rev[1], xml)
        return f'<w:hyperlink r:id="rIdLink{piece.data}">{xml}</w:hyperlink>' if piece.kind == "link" else xml

    def paragraph(self, block, extra="", section=""):
        style, level = STYLES[block.kind]
        props = f'<w:pStyle w:val="{style}"/>'
        if level is not None:
            props += f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="1"/></w:numPr>'
        if block.indent:
            props += f'<w:ind w:left="{block.indent}"/>'
        if block.rev:
            props += f"<w:rPr>{self.mark(*block.rev, close=False)}</w:rPr>"
        props += section
        if block.indent_by:
            props += self.mark("pPrChange", block.indent_by, f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>')
        inner = "".join(self.piece(p, block.rev) for p in block.pieces)
        if block.kind == "h1":
            inner = f'<w:bookmarkStart w:id="{zlib.crc32(block.id.encode()) % 99999}" w:name="_Ref{block.id}"/>{inner}<w:bookmarkEnd w:id="{zlib.crc32(block.id.encode()) % 99999}"/>'
        if block.box:
            inner += ('<w:r><w:pict><v:shape style="width:220pt;height:40pt"><v:textbox><w:txbxContent>' + self.paragraph(block.box)
                      + "</w:txbxContent></v:textbox></v:shape></w:pict></w:r>")
        after = ""
        if block.rev and block.rev[0].startswith("move"):
            # As Word writes a move: a named range that ends after the paragraph.
            start = self.mark(block.rev[0] + "RangeStart", block.rev[1], close=False)
            name = zlib.crc32("".join(str(p.text) for p in block.pieces).encode()) % 99999  # the same at both ends of a move
            inner = start.replace("/>", f' w:name="move{name}"/>') + inner
            after = f'<w:{block.rev[0]}RangeEnd w:id="{self.revision}"/>'
        return f'<w:p w:rsidR="{self.random.randrange(16 ** 8):08X}"><w:pPr>{props}</w:pPr>{extra}{inner}</w:p>{after}'

    def table(self, block):
        out = ['<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="9000" w:type="dxa"/></w:tblPr><w:tblGrid>'
               + '<w:gridCol w:w="3000"/>' * len(block.rows[0][0]) + "</w:tblGrid>"]
        for cells, author in block.rows:
            mark = f"<w:trPr>{self.mark('ins', author, close=False)}</w:trPr>" if author else ""
            out.append(f"<w:tr>{mark}" + "".join(
                f'<w:tc><w:tcPr><w:tcW w:w="3000" w:type="dxa"/></w:tcPr>{self.paragraph(c)}</w:tc>' for c in cells) + "</w:tr>")
        return "".join(out) + "</w:tbl>"

    def contents(self):
        heads = [b for b in self.doc.blocks if b.kind in {"h1", "sch"}]
        rows = []
        for i, block in enumerate(heads):
            number = self.numbers.get(block.id, "")
            start = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> TOC \\o "1-1" \\h </w:instrText></w:r>'
                     '<w:r><w:fldChar w:fldCharType="separate"/></w:r>') if i == 0 else ""
            end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>' if i == len(heads) - 1 else ""
            page = 2 + self.doc.blocks.index(block) // 12
            rows.append(f'<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr>{start}<w:r><w:t xml:space="preserve">{number} {escape(block.text())}</w:t></w:r>'
                        f"<w:r><w:tab/></w:r><w:r><w:t>{page}</w:t></w:r>{end}</w:p>")
        return "".join(rows)

    def save(self):
        doc = self.doc
        body, contents = [], doc.contents
        for block in doc.blocks:
            if contents and block.kind == "h1":
                body.append(self.contents())
                contents = False
            body.append(self.table(block) if block.kind == "table" else self.paragraph(block))
        section = ('<w:sectPr><w:headerReference w:type="default" r:id="rIdHeader"/><w:footerReference w:type="default" r:id="rIdFooter"/>'
                   '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>')
        parts = {
            "word/document.xml": f"<w:document {NS}><w:body>{''.join(body)}{section}</w:body></w:document>",
            "word/styles.xml": STYLES_XML, "word/numbering.xml": NUMBERING_XML,
            "word/header1.xml": f"<w:hdr {NS}>{self.paragraph(doc.header)}</w:hdr>",
            "word/footer1.xml": f'<w:ftr {NS}><w:p><w:r><w:t xml:space="preserve">Page </w:t></w:r>{self.field("PAGE", "1")}</w:p></w:ftr>'}
        rels = [("rIdStyles", "styles", "styles.xml"), ("rIdNumbering", "numbering", "numbering.xml"), ("rIdHeader", "header", "header1.xml"),
                ("rIdFooter", "footer", "footer1.xml")]
        types = {"styles": "styles", "numbering": "numbering", "header1": "header", "footer1": "footer", "document": "document.main"}
        if self.note_numbers:
            notes = ('<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
                     '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>')
            for key, number in self.note_numbers.items():
                notes += f'<w:footnote w:id="{number}">{self.paragraph(doc.notes[key], extra=NOTE_MARK)}</w:footnote>'
            parts["word/footnotes.xml"] = f"<w:footnotes {NS}>{notes}</w:footnotes>"
            rels.append(("rIdNotes", "footnotes", "footnotes.xml"))
            types["footnotes"] = "footnotes"
        extended = ""
        if doc.comments:
            ids = {c.id: f"{0x20000000 + c.id:08X}" for c in doc.comments}
            parts["word/comments.xml"] = f"<w:comments {NS}>" + "".join(
                f'<w:comment w:id="{c.id}" w:author={quoteattr(c.author)} w:date="{DATE}" w:initials="{escape(c.author[:1])}"><w:p w14:paraId="{ids[c.id]}">'
                f'<w:pPr><w:pStyle w:val="CommentText"/></w:pPr><w:r><w:t xml:space="preserve">{escape(c.text)}</w:t></w:r></w:p></w:comment>' for c in doc.comments) + "</w:comments>"
            parts["word/commentsExtended.xml"] = f"<w15:commentsEx {NS}>" + "".join(
                f'<w15:commentEx w15:paraId="{ids[c.id]}"' + (f' w15:paraIdParent="{ids[c.parent]}"' if c.parent is not None else "") + ' w15:done="0"/>'
                for c in doc.comments) + "</w15:commentsEx>"
            rels.append(("rIdComments", "comments", "comments.xml"))
            types["comments"] = "comments"
            types["commentsExtended"] = "commentsExtended"
            extended = '<Relationship Id="rIdCommentsEx" Type="http://schemas.microsoft.com/office/2011/relationships/commentsExtended" Target="commentsExtended.xml"/>'
        parts["word/_rels/document.xml.rels"] = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
            f'<Relationship Id="{i}" Type="{OFFICE}/{kind}" Target="{target}"/>' for i, kind, target in rels) + extended + "".join(
            f'<Relationship Id="rIdLink{i}" Type="{OFFICE}/hyperlink" Target={quoteattr(url)} TargetMode="External"/>' for i, url in doc.links.items()) + "</Relationships>")
        parts["_rels/.rels"] = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                f'<Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="word/document.xml"/></Relationships>')
        content = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" '
                   'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   + "".join(f'<Override PartName="/word/{part}.xml" ContentType="{KIND}.{kind}+xml"/>' for part, kind in types.items()) + "</Types>")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in [("[Content_Types].xml", content), *parts.items()]:
                info = zipfile.ZipInfo(name, date_time=(2026, 11, 20, 10, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, HEAD + data)
        return out.getvalue()


NOTE_MARK = '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>'


def _style(style_id, name, ppr="", rpr="", based="Normal", kind="paragraph", default=False):
    return (f'<w:style w:type="{kind}"{" w:default=" + chr(34) + "1" + chr(34) if default else ""} w:styleId="{style_id}"><w:name w:val="{name}"/>'
            + (f'<w:basedOn w:val="{based}"/>' if based and not default else "") + (f"<w:pPr>{ppr}</w:pPr>" if ppr else "")
            + (f"<w:rPr>{rpr}</w:rPr>" if rpr else "") + "</w:style>")


STYLES_XML = (f'<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>'
              '<w:pPrDefault><w:pPr><w:spacing w:after="200" w:line="345" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
              + _style("Normal", "Normal", default=True)
              + _style("Title", "Title", '<w:jc w:val="center"/><w:spacing w:before="600" w:after="600"/>', '<w:b/><w:sz w:val="36"/>')
              + _style("Heading1", "heading 1", '<w:keepNext/><w:spacing w:before="320"/><w:outlineLvl w:val="0"/>', "<w:b/>")
              + _style("ScheduleHeading", "Schedule Heading", '<w:keepNext/><w:pageBreakBefore/><w:jc w:val="center"/>', '<w:b/><w:sz w:val="24"/>')
              + _style("Clause2", "Clause 2", '<w:jc w:val="both"/>') + _style("Clause3", "Clause 3", '<w:jc w:val="both"/>')
              + _style("BodyText", "Body Text", '<w:jc w:val="both"/>') + _style("TableText", "Table Text", '<w:spacing w:after="60"/>', '<w:sz w:val="20"/>')
              + _style("Header", "header", '<w:jc w:val="right"/>', '<w:sz w:val="16"/>') + _style("TOC1", "toc 1", '<w:tabs><w:tab w:val="right" w:pos="9000"/></w:tabs>')
              + _style("FootnoteText", "footnote text", "", '<w:sz w:val="18"/>') + _style("CommentText", "annotation text", "", '<w:sz w:val="20"/>')
              + _style("FootnoteReference", "footnote reference", "", '<w:vertAlign w:val="superscript"/>', None, "character")
              + _style("CommentReference", "annotation reference", "", '<w:sz w:val="16"/>', None, "character")
              + _style("Hyperlink", "Hyperlink", "", '<w:color w:val="0563C1"/><w:u w:val="single"/>', None, "character")
              + '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders>'
              + "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>' for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
              + "</w:tblBorders></w:tblPr></w:style></w:styles>")
NUMBERING_XML = (f'<w:numbering {NS}><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="multilevel"/>' + "".join(
    f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{left}" w:hanging="720"/></w:pPr></w:lvl>'
    for i, (fmt, text, left) in enumerate([("decimal", "%1", 720), ("decimal", "%1.%2", 720), ("lowerLetter", "(%3)", 1440)]))
    + '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')
