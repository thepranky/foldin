"""Read resolved paragraph formatting from a Word document: fonts, sizes, heading levels and list numbers.

A sibling of the merge reader, used by formatting checks. Fonts and sizes resolve
the way Word does: direct run formatting, then the run's character style chain,
then the paragraph style chain, then the document defaults. Theme fonts
(``w:asciiTheme``) resolve to the Latin typeface in ``word/theme/theme1.xml``;
if that part is missing or unreadable the theme name is returned. Only the
ascii/hAnsi fonts are read, not east Asian or complex-script fonts. List
counters are shared by every ``w:num`` of one abstract list, as in Word, and
parent ``%n`` placeholders in a label render as decimal numbers.
Nothing here talks to a model provider.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from foldin.errors import MergeError
from foldin.reading import W, _parse, open_package, run_format, story_paragraphs, walk

MAX_CHAIN = 50  # style inheritance deeper than this is treated as a cycle


@dataclass(frozen=True)
class ParaFormat:
    key: str
    index: int
    text: str
    style: str
    heading_level: int | None
    font: str
    size: str
    num_id: str | None
    num_level: int | None
    number: str | None
    direct: tuple
    in_table: bool = False
    abstract_id: str | None = None


def _attr(node, name="val"):
    return node.get(W + name, "") if node is not None else ""


A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
DIGITS = re.compile("[0-9]+")


def _theme_fonts(root):
    fonts = {}
    if root is not None:
        for kind in ("major", "minor"):
            latin = root.find(f".//{A_NS}{kind}Font/{A_NS}latin")
            if latin is not None and latin.get("typeface"):
                fonts[kind] = latin.get("typeface")
    return fonts


def _font(rpr, theme=None):
    fonts = rpr.find(W + "rFonts") if rpr is not None else None
    if fonts is None:
        return ""
    # The theme attribute wins over the literal name in Word.
    for name in ("asciiTheme", "hAnsiTheme"):
        value = fonts.get(W + name)
        if value:
            kind = "major" if value.startswith("major") else "minor"
            return (theme or {}).get(kind, value)
    return fonts.get(W + "ascii") or fonts.get(W + "hAnsi") or ""


def _size(rpr):
    return _attr(rpr.find(W + "sz")) if rpr is not None else ""


class _Styles:
    def __init__(self, root, theme=None):
        self.theme = theme or {}
        self.styles = {}
        self.default_font = self.default_size = ""
        if root is None:
            return
        defaults = root.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr")
        self.default_font, self.default_size = _font(defaults, self.theme), _size(defaults)
        for style in root.iter(W + "style"):
            self.styles[style.get(W + "styleId", "")] = style
        self.default_paragraph = next((i for i, s in self.styles.items()
                                       if s.get(W + "type") == "paragraph" and s.get(W + "default") in {"1", "true"}), "")

    default_paragraph = ""

    def chain(self, style_id):
        seen = []
        while style_id and style_id in self.styles and style_id not in seen and len(seen) < MAX_CHAIN:
            seen.append(style_id)
            style_id = _attr(self.styles[style_id].find(W + "basedOn"))
        return [self.styles[i] for i in seen]

    def first(self, chain, finder):
        for style in chain:
            value = finder(style)
            if value:
                return value
        return ""

    def heading_level(self, chain):
        for style in chain:
            outline = _attr(style.find(f"{W}pPr/{W}outlineLvl"))
            if DIGITS.fullmatch(outline):
                return int(outline) + 1 if int(outline) < 9 else None
            match = re.fullmatch(r"heading ([1-9])", _attr(style.find(W + "name")).lower())
            if match:
                return int(match.group(1))
        return None


def _numbering(root):
    """({numId: (abstractNumId, {level: start override})}, {abstractNumId: {level: (start, fmt, text)}})."""
    nums, abstracts = {}, {}
    if root is None:
        return nums, abstracts
    for abstract in root.iter(W + "abstractNum"):
        levels = {}
        for lvl in abstract.findall(W + "lvl"):
            levels[_attr(lvl, "ilvl")] = (_attr(lvl.find(W + "start")) or "1", _attr(lvl.find(W + "numFmt")), _attr(lvl.find(W + "lvlText")))
        abstracts[_attr(abstract, "abstractNumId")] = levels
    for num in root.iter(W + "num"):
        overrides = {_attr(o, "ilvl"): _attr(o.find(W + "startOverride")) for o in num.findall(W + "lvlOverride")
                     if o.find(W + "startOverride") is not None}
        nums[_attr(num, "numId")] = (_attr(num.find(W + "abstractNumId")), overrides)
    return nums, abstracts


def _int(value, default=0):
    return int(value) if DIGITS.fullmatch(value or "") else default


class _Counter:
    def __init__(self, root):
        self.nums, self.abstracts = _numbering(root)
        self.counts = {}
        self.used = set()

    def label(self, num_id, level):
        """Advance the counters and return the rendered label ('3', '3.1'), or None unless the level is decimal."""
        abstract, overrides = self.nums.get(num_id, (None, {}))
        levels = self.abstracts.get(abstract)
        if levels is None or str(level) not in levels:
            return None

        def start(i):
            return _int(levels.get(str(i), ("1",))[0], 1)

        # Word shares counters between every num of one abstract list.
        counts = self.counts.setdefault(abstract, {})
        if (num_id, level) not in self.used and str(level) in overrides:
            for deeper in [i for i in counts if i >= level]:
                del counts[deeper]
            counts[level] = _int(overrides[str(level)], 1) - 1
        self.used.add((num_id, level))
        counts[level] = counts[level] + 1 if level in counts else start(level)
        for deeper in [i for i in counts if i > level]:
            del counts[deeper]
        fmt, text = levels[str(level)][1:]
        if fmt != "decimal":
            return None
        text = text or "".join(f"%{i + 1}." for i in range(level + 1))
        rendered = re.sub(r"%([1-9])", lambda m: str(counts.get(int(m.group(1)) - 1, start(int(m.group(1)) - 1))), text)
        return rendered.strip().strip("()[]").rstrip(".:)] ") or None


def paragraph_formats(raw: bytes) -> list[ParaFormat]:
    """Formatting of every body paragraph, in document order. Missing styles or numbering parts resolve to defaults."""
    with open_package(raw) as archive:
        names = set(archive.namelist())
        body = _parse(archive, "word/document.xml")
        try:
            theme = _theme_fonts(_parse(archive, "word/theme/theme1.xml")) if "word/theme/theme1.xml" in names else {}
        except MergeError:
            theme = {}
        styles = _Styles(_parse(archive, "word/styles.xml") if "word/styles.xml" in names else None, theme)
        counter = _Counter(_parse(archive, "word/numbering.xml") if "word/numbering.xml" in names else None)
    rows = []
    for index, paragraph in enumerate(story_paragraphs(body)):
        ppr = paragraph.find(W + "pPr")
        style_id = _attr(ppr.find(W + "pStyle")) if ppr is not None else ""
        chain = styles.chain(style_id or styles.default_paragraph)
        base_font = styles.first(chain, lambda s: _font(s.find(W + "rPr"), styles.theme)) or styles.default_font
        base_size = styles.first(chain, lambda s: _size(s.find(W + "rPr"))) or styles.default_size

        fonts, sizes, first_run = {}, {}, None
        for event in walk(paragraph):
            if event.kind != "text" or not event.text:
                continue
            run = event.node.getparent()
            first_run = run if first_run is None else first_run
            rpr = run.find(W + "rPr")
            char_chain = styles.chain(_attr(rpr.find(W + "rStyle")) if rpr is not None else "")
            font = _font(rpr, styles.theme) or styles.first(char_chain, lambda s: _font(s.find(W + "rPr"), styles.theme)) or base_font
            size = _size(rpr) or styles.first(char_chain, lambda s: _size(s.find(W + "rPr"))) or base_size
            fonts[font] = fonts.get(font, 0) + len(event.text)
            sizes[size] = sizes.get(size, 0) + len(event.text)
        font = max(fonts, key=fonts.get) if fonts else base_font
        size = max(sizes, key=sizes.get) if sizes else base_size

        outline = _attr(ppr.find(W + "outlineLvl")) if ppr is not None else ""
        if DIGITS.fullmatch(outline):
            heading = int(outline) + 1 if int(outline) < 9 else None
        else:
            heading = styles.heading_level(chain)

        num_pr = ppr.find(W + "numPr") if ppr is not None else None
        num_id = _attr(num_pr.find(W + "numId")) if num_pr is not None else ""
        level = _attr(num_pr.find(W + "ilvl")) if num_pr is not None else ""
        if not num_id:  # numbering can come from the paragraph style
            for style in chain:
                inherited = style.find(f"{W}pPr/{W}numPr")
                if inherited is not None and inherited.find(W + "numId") is not None:
                    num_id = _attr(inherited.find(W + "numId"))
                    level = level or _attr(inherited.find(W + "ilvl"))
                    break
        if num_id in {"", "0"}:
            num_id, num_level, number, abstract_id = None, None, None, None
        else:
            num_level = _int(level)
            number = counter.label(num_id, num_level)
            abstract_id = counter.nums.get(num_id, (None,))[0] or None
        text = "".join(e.text for e in walk(paragraph) if e.kind == "text")
        rows.append(ParaFormat(key=f"body:{index}", index=index, text=text, style=style_id, heading_level=heading,
                               font=font, size=size, num_id=num_id, num_level=num_level, number=number,
                               direct=run_format(first_run),
                               in_table=any(a.tag == W + "tc" for a in paragraph.iterancestors()), abstract_id=abstract_id))
    return rows
