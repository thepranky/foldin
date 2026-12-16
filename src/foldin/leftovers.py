"""Find every change in a returned copy that the merge doesn't carry, so none is lost silently.

The merge carries words, their formatting and links, paragraph layout, table
rows, footnotes and the words in text boxes. Everything else in a Word file
(images, fields, page setup, styles and so on) is compared here and reported.
The rule is the reverse of a feature list: anything that differs is reported
unless it is known noise that Word writes on its own, such as revision save
ids. Content this module has no name for is reported as "Other change".
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import zipfile
from dataclasses import dataclass, field

from foldin.reading import (
    DELETIONS,
    INSERTIONS,
    MARKS,
    MC,
    W14,
    W,
    story_paragraphs,
    text_boxes,
    walk,
)

R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
V = "{urn:schemas-microsoft-com:vml}"
REVISION_PROPERTIES = {W + t for t in ("pPrChange", "rPrChange", "sectPrChange", "tblPrChange", "tblGridChange", "tcPrChange",
                                      "trPrChange", "tblPrExChange", "numberingChange", "ins", "del", "moveFrom", "moveTo")}
# Attributes Word rewrites on its own: save ids, drawing ids and names.
NOISE_ATTRIBUTES = {"paraId", "textId", "anchorId", "editId", "spid", "id", "name", "gfxdata"}
# Inline content that is compared elsewhere, or that means nothing to a reader.
KNOWN_INLINE = {W + t for t in ("t", "delText", "tab", "cr", "noBreakHyphen", "softHyphen", "footnoteReference", "endnoteReference", "instrText", "delInstrText", "fldChar",
                                "proofErr", "lastRenderedPageBreak", "bookmarkStart", "bookmarkEnd", "annotationRef", "rPr", "pPr",
                                "permStart", "permEnd", "moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart", "moveToRangeEnd",
                                "footnoteRef", "endnoteRef", "separator", "continuationSeparator", "sdtEndPr", "smartTagPr")} | MARKS
CONTAINERS = {W + t for t in ("r", "sdt", "sdtContent", "smartTag", "customXml", "hyperlink", "fldSimple", "dir", "bdo")} | INSERTIONS
OBJECTS = {W + "drawing", W + "pict", W + "object"}
WIDTHS = {W + "tcW", W + "gridCol", W + "tblW", W + "wBefore", W + "wAfter"}
START_END = {"start": "left", "end": "right"}


def _local(name):
    return name.rsplit("}", 1)[-1]


def canonical(element, resolve=None, skip=frozenset()):
    """A comparable form of ``element``: tag, meaningful attributes, text and children."""
    if not isinstance(element.tag, str) or element.tag in REVISION_PROPERTIES or element.tag in skip:
        return None
    attributes = []
    for key, value in element.attrib.items():
        local = _local(key)
        if local.startswith("rsid"):
            continue
        if key.startswith(R):
            attributes.append((local, resolve(value) if resolve else ""))
            continue
        if local in NOISE_ATTRIBUTES and not (element.tag.startswith(W) and local == "name"):
            continue
        if element.tag.startswith(W) and local == "val" and value in {"1", "true", "on"}:
            continue  # <w:keepNext w:val="1"/> means <w:keepNext/>
        attributes.append((START_END.get(local, local), value))
    children = [c for c in (canonical(child, resolve, skip) for child in element) if c is not None]
    tag = START_END.get(_local(element.tag), _local(element.tag))
    return tag, tuple(sorted(attributes)), (element.text or "").strip(), tuple(children)


def _properties(element, resolve=None, skip=frozenset()):
    """Child properties in any order; an empty or missing element is the same as no properties."""
    if element is None:
        return ()
    return tuple(sorted((c for c in (canonical(child, resolve, skip) for child in element) if c is not None), key=repr))


class Package:
    """The parts of a .docx that paragraphs refer to."""

    def __init__(self, raw):
        self.archive = zipfile.ZipFile(io.BytesIO(raw))
        self.names = set(self.archive.namelist())
        self._rels, self._hashes, self._style_layouts, self._toggles = {}, {}, {}, {}
        self.numbering = self._root("word/numbering.xml")
        self.styles = self._root("word/styles.xml")
        self.nums, self.abstracts = {}, {}
        if self.numbering is not None:
            for abstract in self.numbering.iter(W + "abstractNum"):
                self.abstracts[abstract.get(W + "abstractNumId")] = {
                    level.get(W + "ilvl"): level for level in abstract.findall(W + "lvl")}
            for num in self.numbering.iter(W + "num"):
                target = num.find(W + "abstractNumId")
                self.nums[num.get(W + "numId")] = (target.get(W + "val") if target is not None else None, num)

    def _root(self, part):
        if part not in self.names:
            return None
        from foldin.reading import _parse

        return _parse(self.archive, part)

    def relationships(self, part):
        if part not in self._rels:
            folder, name = posixpath.split(part)
            root = self._root(f"{folder}/_rels/{name}.rels")
            self._rels[part] = {} if root is None else {
                rel.get("Id"): (rel.get("Target", ""), rel.get("TargetMode") == "External") for rel in root}
        return self._rels[part]

    def resolver(self, part, depth=0):
        """Turn a relationship id into what it points to: a link address, or a digest of the part's content."""
        def resolve(rel_id):
            target, external = self.relationships(part).get(rel_id, ("missing", True))
            if external:
                return target
            path = posixpath.normpath(posixpath.join(posixpath.dirname(part), target)) if not target.startswith("/") else target[1:]
            return self._digest(path, depth)
        return resolve

    def _digest(self, path, depth):
        if path not in self._hashes:
            if path not in self.names:
                return "missing"
            if path.endswith(".xml") and depth < 3:
                data = repr(canonical(self._root(path), self.resolver(path, depth + 1))).encode()
            else:
                data = self.archive.read(path)
            self._hashes[path] = hashlib.sha256(data).hexdigest()
        return self._hashes[path]

    def has_style(self, style_id):
        return self.styles is not None and any(s.get(W + "styleId") == style_id for s in self.styles.iter(W + "style"))

    def style_toggles(self, style_id):
        """The on/off run settings, such as bold, that a style or the styles behind it switch on."""
        if style_id not in self._toggles:
            rows = {} if self.styles is None else {s.get(W + "styleId"): s for s in self.styles.iter(W + "style")}
            settled, seen, style = {}, set(), rows.get(style_id)
            while style is not None and style not in seen:
                seen.add(style)
                for node in style.iterfind(f"{W}rPr/*"):
                    settled.setdefault(_local(node.tag), node.get(W + "val", "1") not in {"0", "false", "off", "none"})
                parent = style.find(W + "basedOn")
                style = rows.get(parent.get(W + "val")) if parent is not None else None
            self._toggles[style_id] = frozenset(name for name, on in settled.items() if on)
        return self._toggles[style_id]

    def style_layout(self, style_id):
        """The simple layout settings a paragraph gets from the document defaults and its style."""
        if style_id not in self._style_layouts:
            found, styles = {}, {} if self.styles is None else {s.get(W + "styleId"): s for s in self.styles.iter(W + "style") if s.get(W + "type") == "paragraph"}
            chain, current = [], styles.get(style_id)
            if current is None:
                current = next((s for s in styles.values() if s.get(W + "default") in {"1", "true"}), None)
            while current is not None and current not in chain:
                chain.append(current)
                parent = current.find(W + "basedOn")
                current = styles.get(parent.get(W + "val")) if parent is not None else None
            if self.styles is not None:
                found.update(_layout_values(self.styles.find(f"{W}docDefaults/{W}pPrDefault/{W}pPr")))
            for style in reversed(chain):
                found.update(_layout_values(style.find(W + "pPr")))
            self._style_layouts[style_id] = found
        return self._style_layouts[style_id]

    def level_layout(self, num_id, ilvl):
        level = self.abstracts.get(self.nums.get(num_id, (None, None))[0], {}).get(ilvl)
        return level.find(W + "pPr") if level is not None else None

    def level(self, num_id, ilvl):
        """What a list level looks like, whatever ids Word gave the list."""
        abstract, num = self.nums.get(num_id, (None, None))
        level = self.abstracts.get(abstract, {}).get(ilvl)
        override = None
        if num is not None:
            override = next((o for o in num.findall(W + "lvlOverride") if o.get(W + "ilvl") == ilvl), None)
        found = []
        for name in ("numFmt", "lvlText", "start"):
            node = level.find(W + name) if level is not None else None
            found.append(node.get(W + "val") if node is not None else None)
        if override is not None:
            start = override.find(W + "startOverride")
            found.append(start.get(W + "val") if start is not None else None)
            own = override.find(W + "lvl")
            found.append(canonical(own) if own is not None else None)
        else:
            found += [None, None]
        return tuple(found)


# What Word does when nothing says otherwise.
LAYOUT_DEFAULTS = {("jc", "val"): "left", ("widowControl", "val"): "1", ("spacing", "before"): "0", ("spacing", "after"): "0", ("spacing", "line"): "240",
                   ("spacing", "lineRule"): "auto", ("ind", "left"): "0", ("ind", "right"): "0", ("ind", "firstLine"): "0", ("ind", "hanging"): "0"}


def _layout_values(properties):
    """(element, attribute) -> value for the simple layout settings of a w:pPr."""
    out = {}
    for child in properties if properties is not None else ():
        if not isinstance(child.tag, str) or len(child) or child.tag in REVISION_PROPERTIES or child.tag in {W + "rPr", W + "sectPr"}:
            continue
        name = START_END.get(_local(child.tag), _local(child.tag))
        if not child.attrib:
            out[name, "val"] = "1"
        for key, value in child.attrib.items():
            attribute = START_END.get(_local(key), _local(key))
            value = START_END.get(value, value) if name == "jc" else value
            out[name, attribute] = "1" if value in {"true", "on"} else "0" if value in {"false", "off"} else value
    return out


def _own_layout(properties, package, level):
    """The layout a paragraph sets for itself, without values that only repeat what it inherits.

    Some programs write every inherited value onto every paragraph when they
    save. The paragraph looks the same, so that is not a change.
    """
    if properties is None:
        return ()
    style = properties.find(W + "pStyle")
    inherited = {**LAYOUT_DEFAULTS, **package.style_layout(style.get(W + "val") if style is not None else None), **_layout_values(level)}
    own = {k: v for k, v in _layout_values(properties).items() if inherited.get(k, "0" if k[1] == "val" else None) != v and k[0] not in {"pStyle", "numPr"}}
    nested = _properties(properties, skip=frozenset({W + "pStyle", W + "numPr", W + "rPr", W + "sectPr", *(c.tag for c in properties if not len(c))}))
    return tuple(sorted(own.items())), nested


@dataclass
class Details:
    """Everything about one paragraph except its words and their direct formatting."""
    layout: tuple = ()
    numbering: tuple = ()
    list_id: str | None = None
    links: tuple = ()
    fields: tuple = ()
    objects: tuple = ()
    boxes: tuple = ()
    equations: tuple = ()
    other: tuple = ()


def _box_texts(element):
    """The words of each text box in ``element``."""
    return [" ".join("".join(e.text for e in walk(p) if e.kind == "text") for p in content.iter(W + "p")) for content in text_boxes(element)]


def _inline(element, resolve, out, instructions):
    for child in element:
        tag = child.tag
        if not isinstance(tag, str) or tag in DELETIONS:
            continue
        if tag == W + "instrText":
            instructions.append(child.text or "")
        elif tag == W + "fldChar":
            if child.get(W + "fldCharType") == "begin":
                instructions.append("\0")
        elif tag in KNOWN_INLINE:
            continue
        elif tag in OBJECTS or tag == MC + "AlternateContent":
            if tag == MC + "AlternateContent":
                child = next((c for c in child if c.tag == MC + "Choice"), child)
            out.boxes.extend(_box_texts(child))
            out.objects.append(canonical(child, resolve, skip=frozenset({W + "txbxContent", MC + "Fallback"})))
        elif tag in {M + "oMath", M + "oMathPara"}:
            out.equations.append(canonical(child, resolve))
        elif tag in CONTAINERS:
            if tag == W + "hyperlink":
                target = child.get(R + "id")
                out.links.append((resolve(target) if target else "", child.get(W + "anchor") or ""))
            elif tag == W + "fldSimple":
                instructions.append("\0" + child.get(W + "instr", ""))
            elif tag == W + "sdt":
                box = child.find(f"{W}sdtPr/{W14}checkbox/{W14}checked")
                if box is not None:
                    out.other.append(("checkbox", box.get(W14 + "val")))
            _inline(child, resolve, out, instructions)
        elif tag == W + "br":
            if child.get(W + "type") not in {None, "textWrapping"}:
                out.other.append(("break", child.get(W + "type")))
        else:
            out.other.append(canonical(child, resolve))


@dataclass
class _Found:
    links: list = field(default_factory=list)
    objects: list = field(default_factory=list)
    boxes: list = field(default_factory=list)
    equations: list = field(default_factory=list)
    other: list = field(default_factory=list)


def _details(paragraph, package, part):
    resolve = package.resolver(part)
    found, instructions = _Found(), []
    _inline(paragraph, resolve, found, instructions)
    properties = paragraph.find(W + "pPr")
    numbering, list_id, level_layout = (), None, None
    if properties is not None:
        row = properties.find(W + "numPr")
        if row is not None and row.find(W + "numId") is not None:
            number = row.find(W + "numId").get(W + "val")
            level = row.find(W + "ilvl")
            numbering = package.level(number, level.get(W + "val") if level is not None else "0")
            level_layout = package.level_layout(number, level.get(W + "val") if level is not None else "0")
            # Word shares counters between lists of one abstract list, so that is the list's identity.
            list_id = package.nums.get(number, (None, None))[0]
    fields = tuple(" ".join(dict.fromkeys(code.split())) for code in "".join(instructions).split("\0") if code.strip())
    return Details(
        layout=_own_layout(properties, package, level_layout) or ((), ()),
        numbering=numbering, list_id=list_id, links=tuple(found.links), fields=fields, objects=tuple(found.objects),
        boxes=tuple(found.boxes), equations=tuple(found.equations), other=tuple(found.other))


def details(view, package):
    """Paragraph key -> Details for every paragraph of ``view``."""
    return {f"{story.name}:{index}": _details(paragraph, package, story.part)
            for story in view.stories.values() for index, paragraph in enumerate(story_paragraphs(story.root))}


def paragraph_changes(before, after):
    """Names of the kinds of change between two paragraphs that the merge doesn't carry."""
    out = []
    if len(before.boxes) != len(after.boxes):
        out.append("Text box change")  # words in a box both sides have are carried
    elif before.objects != after.objects:
        out.append("Image change")
    if before.fields != after.fields:
        out.append("Field change")
    if before.equations != after.equations:
        out.append("Equation change")
    if before.other != after.other:
        out.append("Other change")
    return out


# Document-wide parts ---------------------------------------------------


def _sections(story):
    return [_properties(node, lambda _: "", frozenset({W + "headerReference", W + "footerReference"}))
            for node in story.root.iter(W + "sectPr")]


def _close(a, b):
    """Word nudges table widths on every save; only a visible difference counts."""
    return len(a) == len(b) and all(abs(x - y) <= max(30, 0.05 * max(abs(x), abs(y))) for x, y in zip(a, b))


def _spelled_out(node):
    """Is this table setting Word's own default? Other programs write the defaults out."""
    name = _local(node.tag)
    if name == "jc":
        return node.get(W + "val") in {"left", "start"}
    if name == "tblLayout":
        return True  # a changed width is found by the widths
    if name == "tblInd":
        return node.get(W + "type", "dxa") == "dxa" and node.get(W + "w", "0") in {str(n) for n in range(-10, 121)}
    if name == "tblCellMar":
        usual = {"top": "0", "bottom": "0", "left": "108", "start": "108", "right": "108", "end": "108"}
        return all(usual.get(_local(side.tag)) == side.get(W + "w") for side in node)
    return name == "tcBorders" and not len(node)


def _table(table, skip):
    widths, shape = [], []
    for node in table.iter(W + "tblPr", W + "tblGrid", W + "trPr", W + "tcPr", W + "tblPrEx"):
        if next(node.iterancestors(W + "tbl")) is not table or any(a in skip for a in node.iterancestors(W + "tr")):
            continue
        said = [child for child in node if isinstance(child.tag, str) and not _spelled_out(child)]
        shape.append((_local(node.tag), _properties(said, skip=frozenset(WIDTHS | {W + "tblLook", W + "cnfStyle"}))))
        for width in node.iter(*WIDTHS):
            value = width.get(W + "w", "0")
            widths.append(int(value) if value.lstrip("-").isdigit() else 0)
    return [row for row in shape if row[1]], widths


def table_layout_changed(before, after, skip):
    """Do two versions of a table look different, leaving out the rows in ``skip`` that only one of them has?"""
    (shape_a, widths_a), (shape_b, widths_b) = _table(before, skip), _table(after, skip)
    return shape_a != shape_b or not _close(widths_a, widths_b)


def _styles(view, package):
    """Definitions of the styles the document uses, with list ids replaced by what the list looks like."""
    if package.styles is None:
        return {}
    rows = {s.get(W + "styleId"): s for s in package.styles.iter(W + "style")}
    pending = {s.get(W + "styleId") for s in rows.values() if s.get(W + "default") in {"1", "true"} and s.get(W + "type") == "paragraph"}
    for story in view.stories.values():
        pending |= {n.get(W + "val") for n in story.root.iter(W + "pStyle", W + "rStyle", W + "tblStyle")}
    out = {"document defaults": _properties(package.styles.find(W + "docDefaults"), skip=frozenset({W + "lang"}))}
    while pending:
        style_id = pending.pop()
        style = rows.get(style_id)
        if style is None or style_id in out:
            continue
        based = style.find(W + "basedOn")
        if based is not None:
            pending.add(based.get(W + "val"))
        number = style.find(f"{W}pPr/{W}numPr/{W}numId")
        level = style.find(f"{W}pPr/{W}numPr/{W}ilvl")
        out[style_id] = (
            based.get(W + "val") if based is not None else None,
            *(_properties(style.find(W + name), skip=frozenset({W + "lang", W + "numPr"})) for name in ("pPr", "rPr", "tblPr", "tcPr", "trPr")),
            tuple(canonical(n) for n in style.findall(W + "tblStylePr")),
            package.level(number.get(W + "val"), level.get(W + "val") if level is not None else "0") if number is not None else None)
    return out


def document_changes(base, copy, base_package, copy_package, stories):
    """(story, paragraph key or None, kind, wording) for changes that belong to a section or style."""
    out = []
    for base_name, copy_name in stories:
        before, after = base.stories[base_name], copy.stories[copy_name]
        if _sections(before) != _sections(after):
            out.append((base_name, None, "Page setup change", ""))
    old, new = _styles(base, base_package), _styles(copy, copy_package)
    changed = sorted(name for name in old.keys() & new.keys() if old[name] != new[name])
    if changed:
        out.append(("body", None, "Style change", ", ".join(changed)))
    return out
