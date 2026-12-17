"""How runs and paragraphs look, what one copy changed about that, and how to write the change with tracking.

A change is kept as the settings that differ, never as the whole list of
settings: carrying one person's bold must not undo somebody else's italics.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

from lxml import etree

from foldin.leftovers import START_END, _own_layout, canonical
from foldin.reading import W

REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
RUN_ORDER = ("rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof snapToGrid vanish webHidden color spacing w "
             "kern position sz szCs highlight u effect bdr shd fitText vertAlign rtl cs em lang eastAsianLayout specVanish oMath").split()
PARAGRAPH_ORDER = ("pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs suppressAutoHyphens kinsoku "
                   "wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd snapToGrid spacing ind contextualSpacing mirrorIndents "
                   "suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange").split()
TOGGLES = {"b": "bold", "bCs": "bold", "i": "italic", "iCs": "italic", "caps": "all capitals", "smallCaps": "small capitals", "strike": "strikethrough", "dstrike": "double strikethrough",
           "vanish": "hidden text", "outline": "outline", "shadow": "shadow", "emboss": "emboss", "imprint": "engrave"}
# Each script's font can change without replacing the others in the same w:rFonts.
FONTS = {"rFonts/" + attr: attr for attr in ("ascii", "asciiTheme", "hAnsi", "hAnsiTheme", "eastAsia", "eastAsiaTheme", "cs", "cstheme", "csTheme")}
VALUES = {"u": "val", "rStyle": "val", **FONTS, "sz": "val", "szCs": "val", "color": "val", "highlight": "val", "vertAlign": "val", "shd": "fill", "spacing": "val",
          "position": "val", "em": "val", "effect": "val", "bdr": "val"}
NAMES = {"u": "underline", "rStyle": "character style", **dict.fromkeys(FONTS, "font"), "sz": "font size", "szCs": "font size", "color": "colour", "highlight": "highlight", "vertAlign": "raised or lowered text",
         "shd": "shading", "spacing": "letter spacing", "position": "text position", "em": "emphasis mark", "effect": "text effect", "bdr": "border"}
# What Word does when a setting is missing.
PLAIN = {"u": "none", "color": "auto", "highlight": "none", "vertAlign": "baseline", "shd": "auto", "spacing": "0", "position": "0", "em": "none", "effect": "none", "bdr": "none"}
OFF = {"0", "false", "off", "none"}
# Hiding words is never carried: the change would be as hard to see as the words.
NOT_CARRIED = {"vanish"}


@dataclass(frozen=True)
class Setting:
    """One setting a person changed. ``old`` and ``new`` are comparable values; ``xml`` is what to write."""
    name: str
    old: str
    new: str
    xml: tuple = ()


def value(properties, name):
    """A run setting as one comparable value; "" when it isn't set."""
    node = properties.find(W + ("rFonts" if name in FONTS else name)) if properties is not None else None
    if node is None:
        return ""
    if name in TOGGLES:
        return "0" if node.get(W + "val", "1") in OFF else "1"
    found = node.get(W + VALUES[name]) or ""
    return "" if found == PLAIN.get(name) else found


def look(run, package, style):
    """Every run setting that shows. Bold switched off counts only where the style switches it on."""
    properties = run.find(W + "rPr") if run is not None and run.tag == W + "r" else None
    out = {name: found for name in (*TOGGLES, *VALUES) if (found := value(properties, name))}
    for name in [n for n in TOGGLES if out.get(n) == "0"]:
        if name not in package.style_toggles(style) | package.style_toggles(out.get("rStyle", "")):
            del out[name]
    return out


def settings_between(old, new, run):
    """The settings that differ between two looks. ``run`` is the run that has the new look."""
    out = []
    properties = run.find(W + "rPr") if run is not None and run.tag == W + "r" else None
    for name in (*TOGGLES, *VALUES):
        if old.get(name, "") == new.get(name, ""):
            continue
        node = properties.find(W + name) if properties is not None and name not in FONTS else None
        xml = (etree.tostring(node, with_tail=False),) if node is not None else ()
        # Word can write an explicit off twin which look() treats as absent.
        # Keep it alongside ordinary bold/italic unless it has its own change.
        if name in ("b", "i") and name + "Cs" not in old and name + "Cs" not in new and properties is not None:
            twin = properties.find(W + name + "Cs")
            if twin is not None:
                xml += (etree.tostring(twin, with_tail=False),)
        out.append(Setting(name, old.get(name, ""), new.get(name, ""), xml))
    return tuple(out)


def describe(settings):
    """The change in a few words, such as "bold, font size"."""
    rows = []
    for s in settings:
        name = TOGGLES.get(s.name) or NAMES.get(s.name) or s.name
        rows.append(f"no {name}" if s.name in TOGGLES and s.new != "1" else name)
    return ", ".join(dict.fromkeys(rows))


def _sort(properties, order):
    rank = {W + name: i for i, name in enumerate(order)}
    children = sorted(properties, key=lambda c: rank.get(c.tag, len(order)))
    last = [c for c in children if isinstance(c.tag, str) and c.tag.endswith("PrChange")]
    for child in [c for c in children if c not in last] + last:
        properties.append(child)


def set_run(properties, settings):
    """Apply ``settings`` to a w:rPr."""
    for s in settings:
        if s.name in FONTS:
            _set_attribute(properties, "rFonts", FONTS[s.name], s.new)
            continue
        for node in properties.findall(W + s.name):
            properties.remove(node)
        for xml in s.xml:
            node = etree.fromstring(xml)
            if properties.find(node.tag) is None:
                properties.append(node)
    _sort(properties, RUN_ORDER)


def change_run(run, settings, change):
    """Apply ``settings`` to a run and record its old settings in ``change`` (an empty w:rPrChange)."""
    properties = run.find(W + "rPr")
    if properties is None:
        properties = etree.Element(W + "rPr")
        run.insert(0, properties)
    change.append(deepcopy(properties))
    set_run(properties, settings)
    properties.append(change)


def appearance(item):
    """(looks, links, layout, numbering) of a new clause, row or table, to compare two that have the same words."""
    element, addresses = etree.fromstring(item.source_xml), dict(item.links)
    looks, links, layout, numbers = [], [], [], []
    for paragraph in element.iter(W + "p"):
        properties = paragraph.find(W + "pPr")
        numbers.append(list_of(paragraph))
        layout.append([canonical(c) for c in (properties if properties is not None else ())
                       if c.tag not in {W + "numPr", W + "rPr", W + "sectPr", W + "pPrChange"}])
        for node in paragraph.iter(W + "t"):
            run = node.getparent()
            found = run.find(W + "rPr")
            row = tuple((name, shown) for name in (*TOGGLES, *VALUES) if (shown := value(found, name)) and shown != "0")
            holder = next((a for a in run.iterancestors() if a.tag == W + "hyperlink"), None)
            link = "" if holder is None else addresses.get(holder.get(REL_ID), "") or "#" + (holder.get(W + "anchor") or "")
            for character in node.text or "":
                if not character.isspace():
                    looks.append(row)
                    links.append(link)
    return looks, links, layout, numbers


# Paragraph layout ------------------------------------------------------

LAYOUT_NAMES = {"ind": "indent", "jc": "alignment", "spacing": "spacing", "pStyle": "paragraph style", "numPr": "list level", "keepNext": "keep with next",
                "keepLines": "keep lines together", "pageBreakBefore": "page break before", "tabs": "tab stops", "pBdr": "border", "shd": "shading"}


def own_layout(properties, package, level):
    """(setting -> value, nested setting -> comparable form) that a paragraph sets for itself."""
    simple, nested = _own_layout(properties, package, level) or ((), ())
    return {f"{name}/{attribute}": found for (name, attribute), found in simple}, {row[0]: repr(row) for row in nested}


def layout_between(old, new, properties):
    """The layout settings that differ. ``properties`` is the w:pPr that has the new layout."""
    out = [Setting(name, old[0].get(name, ""), new[0].get(name, "")) for name in sorted(old[0].keys() | new[0].keys()) if old[0].get(name) != new[0].get(name)]
    for name in sorted(old[1].keys() | new[1].keys()):
        if old[1].get(name) != new[1].get(name):
            node = properties.find(W + name) if properties is not None and name in new[1] else None
            out.append(Setting(name, old[1].get(name, ""), new[1].get(name, ""), (etree.tostring(node, with_tail=False),) if node is not None else ()))
    return out


def describe_layout(settings):
    return ", ".join(dict.fromkeys(LAYOUT_NAMES.get(s.name.split("/")[0], "layout") for s in settings))


def _set_attribute(properties, name, attribute, found):
    node = properties.find(W + name)
    old_names = [W + k for k, v in {**{attribute: attribute}, **START_END}.items() if v == attribute]
    if node is not None:
        for key in old_names:
            node.attrib.pop(key, None)
    if found:
        if node is None:
            node = etree.SubElement(properties, W + name)
        node.set(W + attribute, found)
    elif node is not None and (not node.attrib or attribute == "val"):
        properties.remove(node)


def change_paragraph(paragraph, settings, change):
    """Apply layout ``settings`` to a w:p and record its old layout in ``change`` (an empty w:pPrChange)."""
    properties = paragraph.find(W + "pPr")
    if properties is None:
        properties = etree.Element(W + "pPr")
        paragraph.insert(0, properties)
    old = deepcopy(properties)
    for child in [c for c in old if c.tag in {W + "rPr", W + "sectPr", W + "pPrChange"}]:
        old.remove(child)
    change.append(old)
    for s in settings:
        name, _, attribute = s.name.partition("/")
        if name == "numPr":
            for node in properties.findall(W + "numPr"):
                properties.remove(node)
            if s.new:
                number, level = s.new.split("/")
                node = etree.SubElement(properties, W + "numPr")
                etree.SubElement(node, W + "ilvl").set(W + "val", level)
                etree.SubElement(node, W + "numId").set(W + "val", number)
        elif attribute:
            _set_attribute(properties, name, attribute, s.new)
        else:
            for node in properties.findall(W + name):
                properties.remove(node)
            properties.extend(etree.fromstring(xml) for xml in s.xml)
    properties.append(change)
    _sort(properties, PARAGRAPH_ORDER)


def list_of(paragraph):
    """A paragraph's own list as "number/level", or ""."""
    row = paragraph.find(f"{W}pPr/{W}numPr")
    if row is None or row.find(W + "numId") is None:
        return ""
    level = row.find(W + "ilvl")
    return f'{row.find(W + "numId").get(W + "val")}/{level.get(W + "val") if level is not None else "0"}'


def paragraph_state(paragraph, package):
    """(simple settings, nested settings) of a paragraph, with its style and list among the simple ones."""
    properties = paragraph.find(W + "pPr")
    number = list_of(paragraph)
    simple, nested = own_layout(properties, package, package.level_layout(*number.split("/")) if number else None)
    style = properties.find(W + "pStyle") if properties is not None else None
    if style is not None:
        simple["pStyle/val"] = style.get(W + "val", "")
    if number:
        simple["numPr"] = number
    return simple, nested
