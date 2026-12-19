"""Read a Word document into stories of paragraphs, with tracked changes and comment anchors.

A story is an ordered run of paragraphs that edits can target: the body
(including table cells, in document order), each footnote and endnote, each
header and footer part, and each text box. Every paragraph is read in two views:

- accepted: what the reader sees with every tracked change accepted. This is
  the coordinate space every offset in the merge engine uses;
- original: every tracked change rejected.

Nothing here talks to a model provider.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
import zlib
from bisect import bisect_left
from dataclasses import dataclass, field

from lxml import etree

from foldin.errors import MergeError

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{%s}" % W_NS
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

NOT_WORD = "Only Word documents can be combined."
UNREADABLE = "This file couldn't be opened."
OLD_OR_LOCKED = "This file is password-protected, or saved in the old .doc format."
OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# Uploads are untrusted: limit how far a package may expand, as previews do.
MAX_ENTRIES = 2000
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_RATIO = 200
MAX_PARAGRAPHS = 50_000

# Elements whose contents are never paragraph text: properties, drawings, field codes.
SKIP = {W + "pPr", W + "rPr", W + "sdtPr", W + "instrText", W + "delInstrText", W + "drawing", W + "pict",
        W + "object", MC + "AlternateContent", W + "fldData"}
CHARACTERS = {W + "tab": "\t", W + "br": "\n", W + "cr": "\n", W + "noBreakHyphen": "‑"}
INSERTIONS = {W + "ins", W + "moveTo"}
DELETIONS = {W + "del", W + "moveFrom"}
MARKS = {W + "commentRangeStart", W + "commentRangeEnd", W + "commentReference"}
NOTES = {W + "footnoteReference", W + "endnoteReference"}


@dataclass(frozen=True)
class DeletedSpan:
    offset: int
    text: str
    author: str
    date: str | None


@dataclass(frozen=True)
class NoteRef:
    """Where a paragraph refers to a footnote or endnote."""
    offset: int
    kind: str  # "footnote" | "endnote"
    id: str
    author: str | None  # who inserted it with tracking, if anyone


@dataclass
class Para:
    key: str
    story: str
    index: int
    text: str
    original: str
    inserted_by: list
    deleted: list
    in_revision: list
    numbered: bool
    element_path: tuple
    # Direct (bold, italic, underline, strike) per accepted character.
    formats: list = field(default_factory=list)
    in_table: bool = False
    # Drawings, pictures and embedded objects in the paragraph.
    objects: int = 0
    # Author of a tracked deletion of the paragraph mark, if any.
    mark_deleted_by: str | None = None
    mark_inserted: bool = False  # the paragraph mark was put in with tracking: a new paragraph, not words in an old one
    # Paragraph style and list level, compared to report paragraph formatting changes.
    style: str = ""
    level: str = ""
    # True per accepted character that Word works out itself, such as a cross-reference number.
    automatic: list = field(default_factory=list)
    # The list id Word gave the paragraph, or None.
    list_number: str | None = None
    # The run that holds each accepted character.
    runs: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    # The copy shows, with tracking, that the paragraph was moved here from elsewhere.
    moved_here: bool = False
    # Whose tracked deletion of the paragraph mark joins this paragraph to the next one, when both have words.
    joined_by: str | None = None
    # The paragraph mark is struck out in the file, whoever ``mark_deleted_by`` says the clause was taken out by.
    open_ended: bool = False

    @property
    def struck_out(self):
        """Is the whole paragraph taken out with tracking, its mark included?"""
        return self.mark_deleted_by is not None and not self.text

    def element(self, story):
        return story.elements[self.index]


def control_name(control):
    """What a content control is known by: its id, or else its tag or title (a program may leave the id out)."""
    properties = control.find(W + "sdtPr")
    for name in ("id", "tag", "alias"):
        mark = properties.find(W + name) if properties is not None else None
        if mark is not None and mark.get(W + "val"):
            return mark.get(W + "val") if name == "id" else f"{name}={mark.get(W + 'val')}"
    return None


def path_of(element, places):
    """Where an element is in its part: the position of each ancestor among its siblings.

    ``places`` remembers those positions, since looking one up in a long document means counting from the start.
    """
    out = []
    while (parent := element.getparent()) is not None:
        if parent not in places:
            places[parent] = {child: at for at, child in enumerate(parent)}
        out.append(places[parent][element])
        element = parent
    return tuple(reversed(out))


def find_path(tree, path, children):
    """The element at ``path`` (from ``path_of``) in a parse of the same part. ``children`` remembers lists of children."""
    element = tree.getroot()
    for position in path:
        if element not in children:
            children[element] = list(element)
        element = children[element][position]
    return element


@dataclass
class Story:
    name: str
    part: str
    paras: list
    root: object = None
    elements: list = field(default_factory=list)  # of each paragraph, in the same order
    # For a header or footer: the sections that show it, and on which pages, as (section, type), in document order.
    slots: tuple = ()


@dataclass
class CommentRef:
    id: int
    author: str
    initials: str
    date: str | None
    text: str
    para_key: str | None
    start: int
    end: int
    parent_id: int | None
    para_id: str | None
    element: bytes
    done: bool = False
    links: dict = field(default_factory=dict)
    # A range that ends in a later paragraph: that paragraph and where in it.
    end_key: str | None = None
    end_offset: int = 0


@dataclass
class DocView:
    stories: dict
    comments: list
    # The file itself, for comparing what the paragraphs don't hold (links, images, styles).
    raw: bytes = b""
    cache: dict = field(default_factory=dict)
    unsupported: list = field(default_factory=list)


@dataclass(frozen=True)
class Event:
    """One piece of a paragraph, in document order."""
    kind: str  # "text" | "deleted" | "mark"
    node: object
    text: str
    revision: object  # nearest enclosing w:ins/w:del/w:moveTo/w:moveFrom, or None


def walk(element, revision=None):
    """Yield the text, deleted text and comment marks of a paragraph in document order."""
    for child in element:
        tag = child.tag
        if not isinstance(tag, str) or tag in SKIP:
            continue
        struck = revision is not None and revision.tag in DELETIONS
        if tag in INSERTIONS or tag in DELETIONS:
            yield from walk(child, revision if struck and tag in INSERTIONS else child)
        elif tag == W + "t":
            # Word keeps ordinary text in the old place of words moved with tracking.
            yield Event("deleted" if struck else "text", child, child.text or "", revision)
        elif tag == W + "delText":
            yield Event("deleted", child, child.text or "", revision)
        elif tag in CHARACTERS:
            yield Event("deleted" if struck else "text", child, CHARACTERS[tag], revision)
        elif tag in MARKS or tag in NOTES:
            yield Event("mark", child, "", revision)
        else:
            yield from walk(child, revision)


def is_inserted(event):
    return event.revision is not None and event.revision.tag in INSERTIONS


def story_paragraphs(root):
    """Paragraphs of a story in document order, leaving out fallback content and the text boxes inside it."""
    for paragraph in root.iter(W + "p"):
        for ancestor in paragraph.iterancestors():
            if ancestor is root:
                yield paragraph
                break
            if ancestor.tag in {W + "txbxContent", MC + "Fallback", W + "comment"}:
                break


def text_boxes(root):
    """The content of every text box in a part, in document order. Word repeats each box in a fallback, which is left out."""
    for content in root.iter(W + "txbxContent"):
        if not any(a.tag == MC + "Fallback" for a in content.iterancestors()):
            yield content


def _moves_as_edits(root):
    """Read words moved with tracking as struck out in one place and added in the other. No element changes place."""
    for node in root.iter(W + "moveFrom"):
        for text in node.iter(W + "t", W + "instrText"):
            text.tag = W + ("delText" if text.tag == W + "t" else "delInstrText")
        node.tag = W + "del"
    for node in root.iter(W + "moveTo"):
        node.tag = W + "ins"


# What reading a damaged file can raise.
DAMAGED = (etree.XMLSyntaxError, KeyError, ValueError, TypeError, RuntimeError, zipfile.BadZipFile, zlib.error, EOFError)

AUTOMATIC_FIELDS = {"REF", "PAGEREF", "NOTEREF", "PAGE", "NUMPAGES", "SECTION", "SECTIONPAGES", "TOC", "SEQ", "DATE", "TIME",
                    "SAVEDATE", "PRINTDATE", "FILENAME", "STYLEREF"}


def automatic_nodes(root):
    """Text nodes inside the result of a field Word updates by itself. Fields can span paragraphs."""
    out, stack = set(), []
    for node in root.iter(W + "fldChar", W + "instrText", W + "delInstrText", W + "t", W + "delText", W + "tab", W + "noBreakHyphen"):
        if node.tag == W + "fldChar":
            kind = node.get(W + "fldCharType")
            if kind == "begin":
                stack.append(["", False])
            elif kind == "separate" and stack:
                stack[-1][1] = True
            elif kind == "end" and stack:
                stack.pop()
        elif node.tag in {W + "instrText", W + "delInstrText"}:
            if stack:
                stack[-1][0] += node.text or ""
        elif any(shown and (code.split() or [""])[0].upper() in AUTOMATIC_FIELDS for code, shown in stack):
            out.add(node)
    for simple in root.iter(W + "fldSimple"):
        if (simple.get(W + "instr", "").split() or [""])[0].upper() in AUTOMATIC_FIELDS:
            out.update(simple.iter(W + "t", W + "delText", W + "tab", W + "noBreakHyphen"))
    return out


def _read_paragraph(paragraph, story, index, anchors, automatic=frozenset(), path=()):
    key = f"{story}:{index}"
    text, original, inserted_by, in_revision, deleted, formats, auto, runs, notes = [], [], [], [], [], [], [], [], []
    offset = 0
    for event in walk(paragraph):
        if event.kind == "mark":
            local = etree.QName(event.node).localname
            if event.node.tag in NOTES:
                if event.revision is None or event.revision.tag not in DELETIONS:
                    notes.append(NoteRef(offset, local.removesuffix("Reference"), event.node.get(W + "id"),
                                         event.revision.get(W + "author", "") if event.revision is not None else None))
                continue
            anchors.append((local, int(event.node.get(W + "id")), key, offset))
            continue
        if event.kind == "deleted":
            author = event.revision.get(W + "author", "") if event.revision is not None else ""
            date = event.revision.get(W + "date") if event.revision is not None else None
            if deleted and deleted[-1][0] == offset and deleted[-1][4] is event.revision:
                deleted[-1][1] += event.text
            else:
                deleted.append([offset, event.text, author, date, event.revision])
            original.append(event.text)
            continue
        inserted = is_inserted(event)
        author = event.revision.get(W + "author", "") if inserted else None
        style = run_format(event.node.getparent())
        for character in event.text:
            text.append(character)
            inserted_by.append(author)
            in_revision.append(inserted)
            formats.append(style)
            runs.append(event.node.getparent())
            auto.append(event.node in automatic)
            if not inserted:
                original.append(character)
        offset += len(event.text)
    numbered = paragraph.find(f"{W}pPr/{W}numPr") is not None
    mark = paragraph.find(f"{W}pPr/{W}rPr/{W}del")
    objects = sum(1 for _ in paragraph.iter(W + "drawing", W + "pict", W + "object"))
    in_table = any(a.tag == W + "tc" for a in paragraph.iterancestors())
    return Para(key=key, story=story, index=index, text="".join(text), original="".join(original), inserted_by=inserted_by,
                deleted=[DeletedSpan(o, t, a, d) for o, t, a, d, _ in deleted], in_revision=in_revision, numbered=numbered,
                element_path=path, formats=formats, runs=runs, notes=notes, automatic=auto, in_table=in_table, objects=objects,
                mark_deleted_by=mark.get(W + "author", "") if mark is not None else None,
                mark_inserted=paragraph.find(f"{W}pPr/{W}rPr/{W}ins") is not None,
                style=_value(paragraph.find(W + "pPr"), "pStyle"), level=_value(paragraph.find(f"{W}pPr/{W}numPr"), "ilvl"),
                list_number=_value(paragraph.find(f"{W}pPr/{W}numPr"), "numId") or None)


def _on(properties, name):
    node = properties.find(W + name) if properties is not None else None
    if node is None:
        return False
    return node.get(W + "val", "true") not in {"0", "false", "none"}


def _value(properties, name, attribute="val"):
    node = properties.find(W + name) if properties is not None else None
    return node.get(W + attribute, "") if node is not None else ""


def run_format(run):
    """A run's direct formatting: emphasis, character style, font, size, colour, highlight, position. Styles are not resolved."""
    properties = run.find(W + "rPr") if run is not None and run.tag == W + "r" else None
    return (_on(properties, "b"), _on(properties, "i"), _on(properties, "u"), _on(properties, "strike"),
            _on(properties, "caps"), _on(properties, "smallCaps"), _value(properties, "rStyle"),
            _value(properties, "rFonts", "ascii"), _value(properties, "sz"), _value(properties, "color"),
            _value(properties, "highlight"), _value(properties, "vertAlign"), _value(properties, "u"),
            _on(properties, "dstrike"), _on(properties, "vanish"), _value(properties, "shd", "fill"), _value(properties, "spacing"),
            _value(properties, "position"))


class Archive(zipfile.ZipFile):
    """A package read in small steps: reading a part at once expands all of it, whatever size it says it is."""

    def read(self, name, pwd=None):
        with self.open(name, "r", pwd) as part:
            return b"".join(iter(lambda: part.read(1 << 16), b""))


def _parse(archive, name):
    try:
        root = etree.fromstring(archive.read(name), parser=etree.XMLParser(resolve_entities=False, huge_tree=True))
    except DAMAGED as error:
        raise MergeError("unreadable", UNREADABLE, 400) from error
    # Word writes no document type. Text behind an entity would silently go missing.
    if root.getroottree().docinfo.internalDTD is not None:
        raise MergeError("unreadable", UNREADABLE, 400)
    return root


def open_package(raw, need_main=True):
    if raw[:8] == OLE_SIGNATURE:
        # Password-protected .docx files and legacy .doc files are OLE containers.
        raise MergeError("unreadable", OLD_OR_LOCKED, 400)
    try:
        archive = Archive(io.BytesIO(raw))
    except zipfile.BadZipFile as error:
        raise MergeError("not_word", NOT_WORD, 400) from error
    if need_main and "word/document.xml" not in archive.namelist():
        raise MergeError("not_word", NOT_WORD, 400)
    entries = archive.infolist()
    # ``Archive`` stops reading at each entry's declared size, so the declared sizes bound memory.
    if len(entries) > MAX_ENTRIES or sum(e.file_size for e in entries) > MAX_EXPANDED_BYTES \
            or any(e.file_size > 1024**2 and e.file_size > MAX_RATIO * max(1, e.compress_size) for e in entries):
        raise MergeError("unreadable", UNREADABLE, 400)
    return archive


def story_parts(archive):
    """(story name, part path, root element) for every story, body first."""
    names = archive.namelist()
    out = [("body", "word/document.xml", _parse(archive, "word/document.xml"))]
    for kind in ("footnote", "endnote"):
        part = f"word/{kind}s.xml"
        if part in names:
            root = _parse(archive, part)
            for note in root.iter(W + kind):
                if note.get(W + "type") not in {None, "normal"}:
                    continue  # separators
                out.append((f"{kind}:{note.get(W + 'id')}", part, note))
    linked = _linked_parts(archive)
    for kind in ("header", "footer"):
        found = {n for n in names if re.fullmatch(rf"word/{kind}\d*\.xml", n)} | {p for p, k in linked.items() if k == kind and p in names}
        for part in sorted(found):
            out.append((f"{kind}:{part}", part, _parse(archive, part)))
    for name, part, root in list(out):
        if not name.startswith(("footnote", "endnote")):  # Word has no text boxes in notes
            out.extend((f"box:{part}#{i}", part, content) for i, content in enumerate(text_boxes(root)))
    return out


def _check_ids(root):
    for node in root.iter(W + "p", W + "tr"):
        for name in ("paraId", "textId"):
            int(node.get(W14 + name, "0"), 16)


def _comments(archive):
    names = archive.namelist()
    if "word/comments.xml" not in names:
        return {}
    parents, done = {}, set()
    if "word/commentsExtended.xml" in names:
        for row in _parse(archive, "word/commentsExtended.xml").iter(W15 + "commentEx"):
            if row.get(W15 + "done") in {"1", "true"}:
                done.add(row.get(W15 + "paraId"))
            if row.get(W15 + "paraIdParent"):
                parents[row.get(W15 + "paraId")] = row.get(W15 + "paraIdParent")
    rels = "word/_rels/comments.xml.rels"
    links = {rel.get("Id"): rel.get("Target") for rel in _parse(archive, rels)
             if rel.get("Id") and rel.get("TargetMode") == "External" and rel.get("Type", "").endswith("/hyperlink")} if rels in names else {}
    rows, root = {}, _parse(archive, "word/comments.xml")
    _check_ids(root)
    for comment in root.iter(W + "comment"):
        paragraphs = comment.findall(W + "p")
        para_id = paragraphs[-1].get(W14 + "paraId") if paragraphs else None
        text = "\n".join("".join(e.text for e in walk(p) if e.kind == "text") for p in paragraphs)
        rows[int(comment.get(W + "id"))] = CommentRef(
            id=int(comment.get(W + "id")), author=comment.get(W + "author", ""), initials=comment.get(W + "initials", ""),
            date=comment.get(W + "date"), text=text, para_key=None, start=0, end=0, parent_id=None, para_id=para_id,
            element=etree.tostring(comment), done=para_id in done, links=links)
    by_para = {row.para_id: row.id for row in rows.values() if row.para_id}
    for row in rows.values():
        parent = parents.get(row.para_id)
        row.parent_id = by_para.get(parent) if parent else None
    return rows


# Parts this program finds by their usual names: a package may call them otherwise, and its links say which they are.
USUAL_PARTS = {kind: f"word/{kind}.xml" for kind in ("comments", "commentsExtended", "commentsIds", "commentsExtensible", "footnotes",
                                                     "endnotes", "people", "numbering", "styles", "settings")}


MAIN_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"


def _usual_main(raw: bytes) -> bytes:
    """The package with its main part, found through the package's own links, at word/document.xml."""
    with open_package(raw, need_main=False) as archive:
        names = archive.namelist()
        if "word/document.xml" in names or "_rels/.rels" not in names:
            return raw
        top = _parse(archive, "_rels/.rels")
        link = next((r for r in top if r.get("Type") == MAIN_TYPE and r.get("TargetMode") != "External"), None)
        part = posixpath.normpath(link.get("Target", "").lstrip("/")) if link is not None else ""
        if part not in names:
            return raw
        link.set("Target", "word/document.xml")
        old_rels, new_rels = f"{posixpath.dirname(part)}/_rels/{posixpath.basename(part)}.rels", "word/_rels/document.xml.rels"
        changed = {"_rels/.rels": etree.tostring(top, xml_declaration=True, encoding="UTF-8", standalone=True)}
        if old_rels in names:
            own = _parse(archive, old_rels)
            for rel in own:  # its own links are relative to its folder: from word/, they say the same
                target = rel.get("Target", "")
                if rel.get("TargetMode") != "External" and target and not target.startswith("/"):
                    rel.set("Target", posixpath.relpath(posixpath.normpath(posixpath.join(posixpath.dirname(part), target)), "word"))
            changed[old_rels] = etree.tostring(own, xml_declaration=True, encoding="UTF-8", standalone=True)
        if "[Content_Types].xml" in names:
            types = _parse(archive, "[Content_Types].xml")
            for node in types:
                if node.get("PartName", "").lstrip("/") == part:
                    node.set("PartName", "/word/document.xml")
            changed["[Content_Types].xml"] = etree.tostring(types, xml_declaration=True, encoding="UTF-8", standalone=True)
        renamed = {part: "word/document.xml", old_rels: new_rels}
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
            for entry in archive.infolist():
                package.writestr(renamed.get(entry.filename, entry.filename), changed.get(entry.filename) or archive.read(entry.filename))
        return out.getvalue()


def usual_names(raw: bytes) -> bytes:
    """The package with its comments, notes, styles and the like under their usual names, found through the document's
    links. Unchanged if they have them already, or if it can't be read: reading it then says why."""
    try:
        raw = _usual_main(raw)
        with open_package(raw) as archive:
            names = archive.namelist()
            rels = "word/_rels/document.xml.rels"
            if rels not in names:
                return raw
            links = _parse(archive, rels)
            moves = {}
            for link in links:
                kind = link.get("Type", "").rsplit("/", 1)[-1]
                target = link.get("Target", "")
                if kind not in USUAL_PARTS or link.get("TargetMode") == "External":
                    continue
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath("word/" + target)
                usual = USUAL_PARTS[kind]
                if part != usual and part in names and usual not in names and usual not in moves.values():
                    moves[part] = usual
                    link.set("Target", usual.removeprefix("word/"))
            if not moves:
                return raw
            types = _parse(archive, "[Content_Types].xml") if "[Content_Types].xml" in names else None
            for node in types if types is not None else ():
                if node.get("PartName", "").lstrip("/") in moves:
                    node.set("PartName", "/" + moves[node.get("PartName").lstrip("/")])
            def rels_of(part):
                return f"{posixpath.dirname(part)}/_rels/{posixpath.basename(part)}.rels"

            renamed = {**moves, **{rels_of(a): rels_of(b) for a, b in moves.items()}}
            # A part's own links are relative to its folder: from another folder, they say the same from the new one.
            relinked = {}
            for a, b in moves.items():
                if rels_of(a) in names and posixpath.dirname(a) != posixpath.dirname(b):
                    own = _parse(archive, rels_of(a))
                    for link in own:
                        target = link.get("Target", "")
                        if link.get("TargetMode") != "External" and target and not target.startswith("/"):
                            whole = posixpath.normpath(posixpath.join(posixpath.dirname(a), target))
                            link.set("Target", posixpath.relpath(whole, posixpath.dirname(b)))
                    relinked[rels_of(a)] = etree.tostring(own, xml_declaration=True, encoding="UTF-8", standalone=True)
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
                for entry in archive.infolist():
                    if entry.filename == rels:
                        data = etree.tostring(links, xml_declaration=True, encoding="UTF-8", standalone=True)
                    elif entry.filename in relinked:
                        data = relinked[entry.filename]
                    elif entry.filename == "[Content_Types].xml" and types is not None:
                        data = etree.tostring(types, xml_declaration=True, encoding="UTF-8", standalone=True)
                    else:
                        data = archive.read(entry.filename)
                    package.writestr(renamed.get(entry.filename, entry.filename), data)
            return out.getvalue()
    except (MergeError, *DAMAGED):
        return raw


def read_docx(raw: bytes) -> DocView:
    try:
        return _read_docx(usual_names(raw))
    except DAMAGED as error:
        raise MergeError("unreadable", UNREADABLE, 400) from error


def _read_docx(raw):
    with open_package(raw) as archive:
        stories, anchors = {}, []
        if any("macroEnabled" in (node.get("ContentType") or "") for node in _parse(archive, "[Content_Types].xml")):
            raise MergeError("not_word", "Documents with macros can't be combined. Save this one as .docx first.", 400)
        for name in archive.namelist():
            if name in {"[Content_Types].xml", "word/styles.xml", "word/numbering.xml"} or re.fullmatch(r"word/_rels/[^/]+\.rels", name):
                _parse(archive, name)  # these are copied or added to later, so find out now if they are damaged
        places, count = {}, 0
        for name, part, root in story_parts(archive):
            if name == "body" and root.tag != W + "document":
                raise MergeError("unreadable", UNREADABLE, 400)  # such as Strict Open XML, which names everything differently
            if name == "body" and root.find(W + "body") is None:
                raise MergeError("unreadable", UNREADABLE, 400)
            _check_ids(root)
            _moves_as_edits(root)
            automatic = automatic_nodes(root)
            elements = list(story_paragraphs(root))
            count += len(elements)
            if count > MAX_PARAGRAPHS:
                raise MergeError("too_long", f"This document has more than {MAX_PARAGRAPHS:,} paragraphs.", 400)
            first = len(anchors)
            paras = [_read_paragraph(p, name, i, anchors, automatic, path_of(p, places)) for i, p in enumerate(elements)]
            _loose_ranges(root, elements, paras, anchors, first)
            _settle_joins(paras, elements)
            stories[name] = Story(name=name, part=part, paras=paras, root=root, elements=elements)
        _slots(archive, stories)
        comments = _comments(archive)
    lengths = {p.key: len(p.text) for story in stories.values() for p in story.paras}
    starts = {}
    for local, comment_id, key, offset in anchors:
        row = comments.get(comment_id)
        if row is None:
            continue
        if local == "commentRangeStart":
            starts[comment_id] = (key, offset)
            row.para_key, row.start, row.end = key, offset, offset
        elif local == "commentRangeEnd" and comment_id in starts:
            start_key, _ = starts[comment_id]
            # A range that ends in a later paragraph covers the rest of its first paragraph, and goes on there.
            row.end = offset if key == start_key else lengths[start_key]
            if key != start_key:
                row.end_key, row.end_offset = key, offset
        elif local == "commentReference" and row.para_key is None:
            row.para_key, row.start, row.end = key, offset, offset
    return DocView(stories=stories, comments=sorted(comments.values(), key=lambda c: c.id), raw=raw)


def _loose_ranges(root, elements, paras, anchors, first):
    """A comment range that starts between paragraphs starts at the beginning of the next, and one that ends between
    them ends at the end of the one before."""
    loose = [n for n in root.iter(W + "commentRangeStart", W + "commentRangeEnd") if next(n.iterancestors(W + "p"), None) is None]
    if not loose or not paras:
        return
    order = {node: k for k, node in enumerate(root.iter())}
    places = [order[e] for e in elements]
    for node in loose:
        before = bisect_left(places, order[node])  # paragraphs before it
        comment_id = int(node.get(W + "id"))
        if node.tag == W + "commentRangeStart" and before < len(paras):
            anchors.insert(first, ("commentRangeStart", comment_id, paras[before].key, 0))
            first += 1
        elif node.tag == W + "commentRangeEnd" and before:
            anchors.append(("commentRangeEnd", comment_id, paras[before - 1].key, len(paras[before - 1].text)))


def _linked_parts(archive):
    """The header and footer parts the document links to, whatever they are called: {part: "header" | "footer"}."""
    rels = "word/_rels/document.xml.rels"
    if rels not in archive.namelist():
        return {}
    out = {}
    for rel in _parse(archive, rels):
        kind = rel.get("Type", "").rsplit("/", 1)[-1]
        target = rel.get("Target", "")
        if kind in ("header", "footer") and rel.get("TargetMode") != "External":
            out[posixpath.normpath(target.lstrip("/") if target.startswith("/") else "word/" + target)] = kind
    return out


def _slots(archive, stories):
    """Which section shows each header and footer: Word may number the parts afresh, but a section keeps its own."""
    rels = "word/_rels/document.xml.rels"
    if rels not in archive.namelist():
        return
    targets = {rel.get("Id"): rel.get("Target", "") for rel in _parse(archive, rels)}
    parts = {}
    for section, properties in enumerate(stories["body"].root.iter(W + "sectPr")):
        for reference in properties.iter(W + "headerReference", W + "footerReference"):
            target = targets.get(reference.get(R + "id"), "")
            part = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "word/" + target)
            parts.setdefault(part, []).append((section, etree.QName(reference).localname, reference.get(W + "type", "default")))
    for name, story in stories.items():
        if name.startswith(("header:", "footer:")):
            story.slots = tuple(parts.get(story.part, ()))


def _settle_joins(paras, elements):
    """Somebody who selects from the end of one clause to the end of the next and deletes has taken out the next one.

    Word strikes out the first clause's mark and leaves the last one's. Read it
    as it looks: the first clause stays whole, and the last is struck out. A
    struck mark between two clauses that both have words joins them.
    """
    for at, para in enumerate(paras):
        para.open_ended = para.mark_deleted_by is not None and bool(para.text)
    for at, para in enumerate(paras):
        if not para.open_ended:
            continue
        who, para.mark_deleted_by = para.mark_deleted_by, None
        last = at + 1
        while last < len(paras) and paras[last].struck_out:
            last += 1
        together = last < len(paras) and elements[last].getparent() is elements[at].getparent()
        if together and not paras[last].text and not paras[last].objects and paras[last].mark_deleted_by is None:
            paras[last].mark_deleted_by = who
        else:
            para.joined_by = who


def original_text(view: DocView) -> str:
    return "\n".join(p.original for story in view.stories.values() for p in story.paras)


def accepted_text(view: DocView) -> str:
    return "\n".join(p.text for story in view.stories.values() for p in story.paras)


def other_tracked_changes(view: DocView) -> int:
    """How many tracked changes are not words: formatting, layout, table rows and footnotes."""
    found = set()
    for story in view.stories.values():
        found.update(story.root.iter(W + "rPrChange", W + "pPrChange"))
        found.update(row for row in story.root.iterfind(f".//{W}trPr/*") if row.tag in INSERTIONS | DELETIONS)
        found.update(note for note in story.root.iter(*NOTES) if any(a.tag in INSERTIONS | DELETIONS for a in note.iterancestors()))
    return len(found)
