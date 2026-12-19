"""Write a merge plan into the current version's own Word package.

The current document is edited in place, so its styles, numbering, sections
and everything the plan doesn't touch stay as they were. Each change becomes
standard revision markup (w:ins, w:del, w:rPrChange, w:pPrChange) under its
author's name. Word has no mark for a changed link, so the linked words are
struck through and written again with the new link. Each run
is wrapped on its own, so hyperlinks, content controls and smart tags keep
their structure. The engine's own notes are ordinary Word comments.

Text inside an existing tracked change is never edited: such changes are
listed as unplaced instead.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from copy import deepcopy
from dataclasses import dataclass, replace

from lxml import etree

from foldin.changes import (
    BLOCK_WRAPPERS,
    SIGNED,
    Collision,
    Edit,
    Format,
    Layout,
    NoteDelete,
    NoteInsert,
    ParaDelete,
    ParaInsert,
    Unplaced,
    apply_edits,
    collision_deleter,
    collision_sides,
    collision_versions,
    joined_names,
    normalize,
    para_index,
    sharers,
    styles_on_words,
    unplaced_change,
    wrappers,
)
from foldin.formatting import change_paragraph, change_run, set_run
from foldin.planning import _moved_to
from foldin.reading import (
    AUTOMATIC_FIELDS,
    DELETIONS,
    MC,
    NOTES,
    W14,
    W15,
    W_NS,
    Archive,
    W,
    control_name,
    find_path,
    read_docx,
    walk,
)

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
W14_NS = W14[1:-1]
W15_NS = W15[1:-1]
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
REVISIONS = {W + "ins", W + "del", W + "moveTo", W + "moveFrom"}
# Changes to formatting and tables that a copied paragraph, row, table or note may carry, each numbered.
CHANGE_MARKS = [W + t for t in ("rPrChange", "pPrChange", "sectPrChange", "tblPrChange", "tblPrExChange", "trPrChange", "tcPrChange",
                                "tblGridChange", "numberingChange", "cellIns", "cellDel", "cellMerge")]
# Elements whose children are paragraphs and tables.
CONTAINERS = {W + t for t in ("body", "tc", "footnote", "endnote", "hdr", "ftr", "txbxContent", *BLOCK_WRAPPERS)}
# The marks around words moved with tracking.
MOVE_RANGES = {W + f"move{side}Range{end}" for side in ("From", "To") for end in ("Start", "End")}
COMMENTS_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
EXTENDED_TYPE = "http://schemas.microsoft.com/office/2011/relationships/commentsExtended"
LINK_TYPE = f"{R_NS}/hyperlink"
NOTE_CONTENT = "application/vnd.openxmlformats-officedocument.wordprocessingml.{}s+xml"
COMMENTS_CONTENT = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
EXTENDED_CONTENT = "application/vnd.openxmlformats-officedocument.wordprocessingml.commentsExtended+xml"
NEW_PART_DATE = (2026, 1, 1, 0, 0, 0)
PARSER = etree.XMLParser(resolve_entities=False, huge_tree=True)


def collision_note(authors, versions, *, current_text=None, added=False, deletion=True, people=None):
    """The note on a collision: who collided, what to do, and each person's wording.

    ``added`` is for new clauses, which may both stay. ``deletion`` says
    whether there is a struck-out text to settle as well. ``people`` names
    everyone once, where somebody's name would come up more often.
    """
    people, wordings = joined_names(people or authors), [v for v in versions if v]
    other = "the others" if len(wordings) > 2 else "the other"
    choose = f"accept the wording you want and reject {other}"
    if len(wordings) < 2:
        only = next((a for a, v in zip(authors, versions) if v), None)
        choose = f"accept {only}'s wording, or reject it to leave the text out" if only else "nothing else is needed"
    elif len(wordings) < len(versions):
        choose += ", or reject them all to leave the text out"
    if added:
        one = "the ones" if len(authors) > 2 else "the one"
        first = f"{people} each added something new here. Accept {'them all' if len(authors) > 2 else 'both'} if they work together, or reject {one} you don't want."
    elif current_text is not None and len(versions) == 1:
        both = deletion and wordings
        first = (f"This text has changed since {people} saw it. To keep the current version, reject {'both changes' if both else 'the change'}. "
                 f"To use {people}'s {'wording' if wordings else 'deletion'}, accept {'both' if both else 'it'}.")
    elif current_text is not None:
        first = (f"This text has changed since {people} saw it, and they changed it differently. To keep the current version, reject everything. "
                 f"Otherwise {'accept the deletion, then ' if deletion else ''}{choose}.")
    elif deletion:
        first = f"{people} changed this text differently. Accept the deletion, {'' if len(wordings) == len(versions) else 'then '}{choose}."
    else:
        first = f"{people} each added different words here. {choose[0].upper()}{choose[1:]}."
    lines = [first]
    if current_text is not None:
        lines.append(f'Current version: "{current_text}"')
    for author, version in zip(authors, versions):
        lines.append(f"{author}: deleted it" if not version else f'{author}: "{version}"')
    return lines


# Changes that aren't words: the note names the kind of change, since quoting the text alone would look like nothing changed.
KINDS = ("Formatting", "Paragraph layout", "Numbering", "Image", "Link", "Field", "Equation", "Page setup", "Table layout", "Style", "Paragraph join", "Move", "Comment anchor", "Other")


def unplaced_note(unplaced):
    kind = next((k for k in KINDS if unplaced.reason.startswith(f"{k} change by ")), None)
    if kind is not None:
        where = f' It affects: "{unplaced.wording}"' if unplaced.wording.strip() else ""
        detail = f" ({unplaced.detail})" if unplaced.detail else ""
        return [f"Couldn't place this change from {unplaced.author}: {kind.lower()} change{detail}.{where}"]
    removed = re.match(r"Removed (footnote|endnote) by ", unplaced.reason)
    if removed:
        return [f'Couldn\'t place this change from {unplaced.author}. They removed a {removed[1]}: "{unplaced.wording}"']
    added = re.match(r"New (\w+) by ", unplaced.reason)
    if added:
        return [f'Couldn\'t place this change from {unplaced.author}. They added a {added[1]}: "{unplaced.wording}"']
    if unplaced.reason == "deleted":
        where = f" ({unplaced.detail})" if unplaced.detail else ""
        return [f'Couldn\'t place this change from {unplaced.author}. They deleted{where}: "{unplaced.wording}"']
    return [f'Couldn\'t place this change from {unplaced.author}. Their wording was: "{unplaced.wording}"']


def _climb(element):
    """The outermost revision wrapper around a run, so new content never nests inside one."""
    while element.getparent() is not None and element.getparent().tag in REVISIONS:
        element = element.getparent()
    return element


@dataclass
class _Field:
    """A field with its start and end in one paragraph: the runs it takes up and the text it shows."""
    runs: list
    shown: list
    code: str = ""
    result: bool = False

    @property
    def automatic(self):
        return (self.code.split() or [""])[0].upper() in AUTOMATIC_FIELDS


def _spell_out(simple):
    """Write a w:fldSimple as begin, code and end marks, which can be struck out with tracking."""
    def mark(kind):
        run = etree.Element(W + "r")
        etree.SubElement(run, W + "fldChar").set(W + "fldCharType", kind)
        return run

    code = etree.Element(W + "r")
    node = etree.SubElement(code, W + "instrText")
    node.text = simple.get(W + "instr", "")
    node.set(XML_SPACE, "preserve")
    for element in (mark("begin"), code, mark("separate"), *list(simple), mark("end")):
        simple.addprevious(element)
    simple.getparent().remove(simple)


class _Paragraph:
    """Character-offset surgery on one w:p, in accepted-view offsets."""

    def __init__(self, element):
        self.p = element

    def events(self):
        out, offset = [], 0
        for event in walk(self.p):
            if event.kind != "text":
                continue
            out.append((event, offset, offset + len(event.text)))
            offset += len(event.text)
        return out

    @staticmethod
    def _split_run(run, node, k):
        children = list(run)
        index = children.index(node)
        second = deepcopy(run)
        second_children = list(second)
        text = node.text or ""
        for child in children[index + 1:]:
            run.remove(child)
        if k == 0:
            run.remove(node)
        else:
            node.text = text[:k]
            node.set(XML_SPACE, "preserve")
        for child in second_children[:index]:
            if child.tag != W + "rPr":
                second.remove(child)
        if k:
            second_children[index].text = text[k:]
            second_children[index].set(XML_SPACE, "preserve")
        run.addnext(second)

    def split_at(self, x):
        for event, start, end in self.events():
            run = event.node.getparent()
            if start < x < end:
                self._split_run(run, event.node, x - start)
                return
            if x == end and event.node.tag == W + "t" and any(c.tag != W + "rPr" for c in run[list(run).index(event.node) + 1:]):
                # Something after the words in the same run, such as a footnote number, is not part of them.
                self._split_run(run, event.node, len(event.text))
                second = run.getnext()
                second.remove(next(c for c in second if c.tag == W + "t"))  # the words stay in the first, so this one is empty
                return self.split_at(x)  # words after it may start here too, in the same run
            if start == x:
                before = [c for c in run[:list(run).index(event.node)] if c.tag != W + "rPr"]
                if before:
                    self._split_run(run, event.node, 0)
                return

    def runs_between(self, start, end):
        self.split_at(end)
        self.split_at(start)
        runs = []
        for event, s, e in self.events():
            if start <= s and e <= end and s < e:
                run = event.node.getparent()
                if run not in runs:
                    runs.append(run)
        return runs

    def run_ending_at(self, x):
        found = None
        for event, start, end in self.events():
            if end == x and start < end:
                found = event.node.getparent()
        return found

    def own_runs(self):
        return [r for r in self.p.iter(W + "r") if next(r.iterancestors(W + "p")) is self.p]

    def fields(self):
        """(whole fields, runs of fields that go on into another paragraph)."""
        open_fields, whole, partial = [], [], []
        for run in self.own_runs():
            touched = list(open_fields)
            for node in run:
                kind = node.get(W + "fldCharType") if node.tag == W + "fldChar" else None
                if kind == "begin":
                    open_fields.append(_Field([], []))
                    touched.append(open_fields[-1])
                elif kind == "separate" and open_fields:
                    open_fields[-1].result = True
                elif kind == "end":
                    (whole.append(open_fields.pop()) if open_fields else partial.append(run))
                elif node.tag == W + "instrText" and open_fields:
                    open_fields[-1].code += node.text or ""
                elif node.tag == W + "t" and not any(a.tag in DELETIONS for a in run.iterancestors()):
                    for field in open_fields:
                        field.shown.append(run)
            for field in touched:
                field.runs.append(run)
        return whole, partial + [r for f in open_fields for r in f.runs]

    def with_fields(self, runs):
        """``runs`` and the rest of every field whose whole result is among them. A live field would write its result again."""
        for simple in [a for r in runs for a in r.iterancestors(W + "fldSimple")]:
            if simple.getparent() is not None and all(r in runs for r in simple.iter(W + "r")):
                _spell_out(simple)
        taken = {id(r) for r in runs}
        for field in self.fields()[0]:
            if field.shown and all(id(r) in taken for r in field.shown):
                taken.update(id(r) for r in field.runs)
        return [r for r in self.own_runs() if id(r) in taken]

    def out_of_field(self, anchor):
        """The end of the field that ``anchor`` ends, or ``anchor``. Word writes over new words inside a cross-reference."""
        inside = lambda run: run is anchor or any(a is anchor for a in run.iterancestors())  # noqa: E731
        simple = next((a for a in anchor.iterancestors(W + "fldSimple")), None)
        if simple is not None and inside(list(simple.iter(W + "r"))[-1]):
            return simple
        for field in self.fields()[0]:
            if field.automatic and field.shown and inside(field.shown[-1]) and not inside(field.runs[-1]):
                anchor = _climb(field.runs[-1])
        return anchor

    def run_covering(self, x):
        for event, start, end in self.events():
            if start <= x < end:
                return event.node.getparent()
        return None

    @staticmethod
    def out_of_link(anchor):
        """The place just after ``anchor`` and outside any link. Words after it keep the link."""
        link = next((a for a in anchor.iterancestors() if a.tag in {W + "hyperlink", W + "p"}), None)
        if link is None or link.tag == W + "p":
            return anchor
        while anchor.getparent() is not link:
            anchor = anchor.getparent()
        rest = list(anchor.itersiblings())
        if rest:
            second = etree.Element(link.tag, dict(link.attrib), nsmap=link.nsmap)
            second.extend(rest)
            link.addnext(second)
        return link

    def place_after_offset(self, x, elements, *, outside_link=False, past_note=False, in_revision=False):
        """Put ``elements`` at offset ``x``: after the run that ends there, or before the first run.

        Only markers, such as where a comment starts and ends, may go ``in_revision``: inside the words
        somebody inserted or deleted, rather than after all of them.
        """
        self.split_at(x)
        anchor = self.run_ending_at(x) if x else None
        if anchor is not None:
            anchor = self.out_of_field(anchor if in_revision else _climb(anchor))
            if outside_link:
                anchor = self.out_of_link(anchor)
            following = anchor.getnext()
            skip = past_note if not isinstance(past_note, bool) else len(self.p) if past_note else 0  # how many notes to go past
            while skip and following is not None:
                note = following
                while note is not None and _no_width(note):  # such as where a comment ends, before the number
                    note = note.getnext()
                if note is None or next(note.iter(*NOTES), None) is None:
                    break
                anchor, following, skip = note, note.getnext(), skip - 1
            for element in reversed(elements):
                anchor.addnext(element)
            return
        index = 1 if len(self.p) and self.p[0].tag == W + "pPr" else 0
        for element in reversed(elements):
            self.p.insert(index, element)

BY = "{urn:foldin}by"  # who inserted a run, while a new paragraph is copied


def _remember_inserters(element):
    """Words someone inserted with tracking in the copy stay theirs when the paragraph goes in as new."""
    for mark in element.iter(W + "ins"):
        if mark.get(W + "author"):
            for run in mark.iter(W + "r"):
                run.set(BY, mark.get(W + "author"))


# Marks with no width that can stand between new words and the control they go into.
MARKS_BETWEEN = {W + name for name in ("bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentRangeEnd", "permStart", "permEnd",
                                       "proofErr")}


def _no_width(node):
    """A mark, or a run holding only a comment's reference: nothing a reader sees between words."""
    if node.tag in MARKS_BETWEEN:
        return True
    return node.tag == W + "r" and len(node) > 0 and all(child.tag in {W + "rPr", W + "commentReference"} for child in node)


def _into_control(wrapper, control):
    """New words written just outside the content control the copy has them in go inside it, at that end."""
    def ours(node):
        return node is not None and node.tag == W + "sdt" and control_name(node) == control

    element = wrapper
    while element.getparent() is not None and element.getparent().tag != W + "p":
        if element.getparent().tag == W + "sdtContent":
            other = element.getparent().getparent()
            if ours(other):
                return  # inside it already
            # Written at one end of the control beside it: out of that one, at that end.
            if element.getnext() is None:
                other.addnext(element)
            elif element.getprevious() is None:
                other.addprevious(element)
            else:
                break  # between words of a control around its own: beside it, perhaps
            continue
        element = element.getparent()
    def empty(node):  # a control with no words of the current version in it, such as a blank qualifier, or a mark
        if node is not None and node.tag in MARKS_BETWEEN:
            return True
        return node is not None and node.tag == W + "sdt" and not any(
            t.text for t in node.iter(W + "t") if not any(a.tag == W + "ins" for a in t.iterancestors()))

    # Over empty controls and marks beside it, such as a bookmark's start, which hold no words to come before or after.
    for step, put in ((lambda n: n.getnext(), lambda content: content.insert(0, element)),
                      (lambda n: n.getprevious(), lambda content: content.append(element))):
        node = step(element)
        while empty(node) and not ours(node):
            node = step(node)
        if ours(node) and node.find(W + "sdtContent") is not None:
            put(node.find(W + "sdtContent"))
            return


def _out_of_control(wrapper):
    """New words the copy has outside any content control, written at one end of a control within a line, go just
    outside it at that end."""
    element = wrapper
    while element.getparent() is not None and element.getparent().tag != W + "sdtContent":
        if element.getparent().tag == W + "p":
            return  # not in a control
        element = element.getparent()
    content = element.getparent()
    control = content.getparent() if content is not None else None
    if control is None or control.tag != W + "sdt" or control.getparent() is None or control.getparent().tag == W + "body":
        return
    if element.getnext() is None:
        control.addnext(element)
    elif element.getprevious() is None:
        control.addprevious(element)


def _first_inside(element):
    """The first block inside a content control or custom XML that starts with ``element``, or None."""
    while element is not None and etree.QName(element).localname in {*BLOCK_WRAPPERS, "sdt"}:
        element = next((c for c in element if c.tag not in {W + "sdtPr", W + "sdtEndPr", W + "customXmlPr"}), None)
        if element is not None and element.tag in {W + "p", W + "tbl"}:
            return element
    return None


def _shared_end(a, b):
    """How many characters ``a`` and ``b`` have in common at their ends."""
    n = 0
    while n < min(len(a), len(b)) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def _reach(comment):
    """Where a comment's range ends: (clause, offset)."""
    if getattr(comment, "ends_in", None):
        return comment.ends_in
    if getattr(comment, "end_key", None):
        return comment.end_key, comment.end_offset
    return comment.para_key, comment.end


def _nearness(para_key, start, item, reach=None):
    """How far a comment is from where a reply is: another clause is furthest, then another start, then another end."""
    ends = reach == _reach(item) if reach is not None else True
    return para_key != item.para_key, abs((start or 0) - item.start), not ends


class _Writer:
    def __init__(self, raw, plan, when, signed=SIGNED):
        self.raw = raw
        self.plan = plan
        self.when = when
        self.signed = signed
        self.created = []
        self.new_clauses = None  # (item, who made it), once somebody asks
        self.replacements = {}  # a clause struck out whole -> the last wording written after it
        # Which inputs each new revision belongs to; the merge check accepts one input's revisions at a time.
        self.owners, self.owning = {}, set()
        self.view = read_docx(raw)
        self.archive = Archive(io.BytesIO(raw))
        self.names = self.archive.namelist()
        self.trees = {}
        self.paras, self.elements, self.stories = {}, {}, {}
        children = {}
        plan.notes = {}
        for name, story in self.view.stories.items():
            tree = self._tree(story.part)
            self.stories[name] = story
            for para in story.paras:
                self.paras[para.key] = para
                self.elements[para.key] = find_path(tree, para.element_path, children)
        self.comments = self._tree("word/comments.xml", create="comments")
        self.extended = self._tree("word/commentsExtended.xml", create="extended")
        ids = [int(v) for tree in self.trees.values() for v in tree.xpath("//@w:id", namespaces={"w": W_NS}) if v.lstrip("-").isdigit()]
        self.next_revision = max(ids, default=0) + 1
        comment_ids = [int(c.get(W + "id")) for c in self.comments.getroot().iter(W + "comment")]
        self.next_comment = max(comment_ids, default=-1) + 1
        # Keep comment paragraph ids first: replies refer to them in commentsExtended.
        self.para_ids = set()
        for name in ("paraId", "textId"):
            for tree in sorted(self.trees.values(), key=lambda t: t is not self.comments):
                for value in tree.xpath(f"//@w14:{name}", namespaces={"w14": W14_NS}):
                    number = int(value, 16)
                    if number in self.para_ids:
                        del value.getparent().attrib[W14 + name]
                    self.para_ids.add(number)
        self.next_para_id = 0x00A00001
        self.new_comment_ids = {}  # (input, copy comment id) -> (new id, para id)
        self.relationships = {}  # part -> its relationships, once something is added

    # Package plumbing -------------------------------------------------

    def _tree(self, part, create=None):
        if part in self.trees:
            return self.trees[part]
        if part in self.names:
            tree = etree.fromstring(self.archive.read(part), parser=PARSER).getroottree()
        elif create == "comments":
            root = etree.Element(W + "comments", nsmap={"w": W_NS, "w14": W14_NS, "mc": MC_NS})
            root.set(f"{{{MC_NS}}}Ignorable", "w14")
            tree = root.getroottree()
            self.created.append(("word/comments.xml", COMMENTS_TYPE, "comments.xml", COMMENTS_CONTENT))
        elif create == "extended":
            root = etree.Element(W15 + "commentsEx", nsmap={"w15": W15_NS, "mc": MC_NS})
            root.set(f"{{{MC_NS}}}Ignorable", "w15")
            tree = root.getroottree()
            self.created.append(("word/commentsExtended.xml", EXTENDED_TYPE, "commentsExtended.xml", EXTENDED_CONTENT))
        else:
            raise KeyError(part)
        self.trees[part] = tree
        return tree

    def _relationships(self, part):
        if part not in self.relationships:
            folder, name = posixpath.split(part)
            path = f"{folder}/_rels/{name}.rels"
            root = etree.fromstring(self.archive.read(path), parser=PARSER) if path in self.names else etree.Element(f"{{{PKG_NS}}}Relationships", nsmap={None: PKG_NS})
            self.relationships[part] = (path, root)
        return self.relationships[part][1]

    def _relate(self, part, kind, target, *, external=False):
        """The id of the relationship from ``part`` to ``target``, added if there is none."""
        root = self._relationships(part)
        for row in root:
            if (row.get("Type"), row.get("Target"), row.get("TargetMode") == "External") == (kind, target, external):
                return row.get("Id")
        numbers = [int(row.get("Id")[3:]) for row in root if row.get("Id", "").startswith("rId") and row.get("Id")[3:].isdigit()]
        row = etree.SubElement(root, f"{{{PKG_NS}}}Relationship", {"Id": f"rId{max(numbers, default=0) + 1}", "Type": kind, "Target": target})
        if external:
            row.set("TargetMode", "External")
        return row.get("Id")

    def _link(self, part, link):
        """An empty w:hyperlink to (address, bookmark), or None when there is no link."""
        address, bookmark = link
        if not address and not bookmark:
            return None
        element = etree.Element(W + "hyperlink", nsmap={"r": R_NS})
        if address:
            element.set(f"{{{R_NS}}}id", self._relate(part, LINK_TYPE, address, external=True))
        if bookmark:
            element.set(W + "anchor", bookmark)
        element.set(W + "history", "1")
        return element

    def _has_style(self, style_id):
        if "word/styles.xml" not in self.names:
            return False
        return any(s.get(W + "styleId") == style_id for s in self._tree("word/styles.xml").getroot().iter(W + "style"))

    def _revision(self, tag, author, date=None):
        element = etree.Element(W + tag)
        self.owners[str(self.next_revision)] = set(self.owning)
        element.set(W + "id", str(self.next_revision))
        element.set(W + "author", author or "Unknown")
        element.set(W + "date", date or self.when)
        self.next_revision += 1
        return element

    def _para_id(self):
        while self.next_para_id in self.para_ids:
            self.next_para_id += 1
        value = f"{self.next_para_id:08X}"
        self.next_para_id += 1
        return value

    def _uses_para_ids(self):
        return self.comments.getroot().nsmap.get("w14") == W14_NS

    def _add_comment(self, element, *, parent_para_id=None, done=False):
        """Append a w:comment, give it a fresh id and paragraph ids, and record it in commentsExtended."""
        comment_id = self.next_comment
        self.next_comment += 1
        element.set(W + "id", str(comment_id))
        if element.find(W + "p") is None:
            etree.SubElement(element, W + "p")  # Word needs one
        last = None
        if self._uses_para_ids():
            for paragraph in element.iter(W + "p"):
                last = self._para_id()
                paragraph.set(W14 + "paraId", last)
                paragraph.set(W14 + "textId", self._para_id())
            entry = etree.SubElement(self.extended.getroot(), W15 + "commentEx")
            entry.set(W15 + "paraId", last)
            if parent_para_id:
                entry.set(W15 + "paraIdParent", parent_para_id)
            entry.set(W15 + "done", "1" if done else "0")  # a thread that came in resolved stays so
        self.comments.getroot().append(element)
        return comment_id, last

    def _signed_comment(self, lines):
        element = etree.Element(W + "comment")
        element.set(W + "author", self.signed)
        element.set(W + "initials", self.signed[:1])
        element.set(W + "date", self.when)
        for line in lines:
            paragraph = etree.SubElement(element, W + "p")
            run = etree.SubElement(paragraph, W + "r")
            text = etree.SubElement(run, W + "t")
            text.text = line
            text.set(XML_SPACE, "preserve")
        return self._add_comment(element)[0]

    @staticmethod
    def _markers(comment_id):
        start = etree.Element(W + "commentRangeStart")
        start.set(W + "id", str(comment_id))
        end = etree.Element(W + "commentRangeEnd")
        end.set(W + "id", str(comment_id))
        reference = etree.Element(W + "r")
        etree.SubElement(reference, W + "commentReference").set(W + "id", str(comment_id))
        return start, end, reference

    def _beside(self, story, para_key=None):
        """The body paragraph that carries notes about ``story``, and words saying where the change is.

        Word has no comments in headers and footers, and a file with a comment
        there, or in a footnote, may not open. Such notes go in the body: at
        the footnote's reference, or at the first paragraph.
        """
        body = self.stories["body"].paras
        if story == "body" or story not in self.stories:
            key = para_key if para_key in self.paras else (body[0].key if body else None)
            return (self.elements[key] if key else None), ""
        kind, _, name = story.partition(":")
        if kind in {"footnote", "endnote"}:
            for para in body:
                if any(n.get(W + "id") == name for n in self.elements[para.key].iter(W + f"{kind}Reference")):
                    return self.elements[para.key], f"In the {kind} here: "
        if kind == "box" and self.stories[story].paras and self.stories[story].part == "word/document.xml":
            holder = [a for a in self.elements[self.stories[story].paras[0].key].iterancestors(W + "p")][-1:]
            if holder:
                return holder[0], "In the text box here: "
        return (self.elements[body[0].key] if body else None), "In a text box: " if kind == "box" else f"In a {kind}: "

    def _note_beside(self, lines, story, para_key=None):
        """A note of ours at the end of a body paragraph, after any field that ends it."""
        element, where = self._beside(story, para_key)
        lines = [where + lines[0], *lines[1:]]
        if element is not None:
            element.extend(self._markers(self._signed_comment(lines)))
        return lines

    # Screening --------------------------------------------------------

    def _touches_revision(self, key, start, end):
        para = self.paras.get(key)
        if para is None:
            return True
        if para.struck_out or any(para.in_revision[start:end]):
            return True
        if any(start < span.offset < end for span in para.deleted):
            return True
        if start == end and 0 < start < len(para.text) and para.in_revision[start - 1] and para.in_revision[start]:
            return True
        return False

    def _blocked(self, item):
        """Formatting, layout and footnotes can't change where a tracked change of the same kind is still open."""
        para = self.paras.get(item.para_key)
        if para is None:
            return True
        element = self.elements[para.key]
        if isinstance(item, Format):
            return any(run.find(f"{W}rPr/{W}rPrChange") is not None for run in para.runs[item.start:item.end])
        if isinstance(item, Layout):
            return element.find(f"{W}pPr/{W}pPrChange") is not None
        if isinstance(item, NoteDelete):
            return self._note_mark(item) is None or _climb(self._note_mark(item).getparent()) is not self._note_mark(item).getparent()
        return False

    def _unplaced_for(self, item, reason):
        if isinstance(item, (Format, Layout, NoteInsert, NoteDelete)) or isinstance(item, Edit) and item.relink:
            return unplaced_change(item)
        para = self.paras.get(item.para_key)
        if isinstance(item, ParaDelete):
            return Unplaced(item.input, item.author, item.story, item.para_key, para.text if para else "", "deleted")
        wording = apply_edits(para.text, [item]) if para else item.text
        return Unplaced(item.input, item.author, item.story, item.para_key, wording, reason)

    def screen(self):
        placed, collisions, unplaced = [], [], list(self.plan.unplaced)
        # A clause already struck out in the current version needs no second deletion.
        done = lambda item: isinstance(item, ParaDelete) and self.paras[item.para_key].struck_out  # noqa: E731
        for item in self.plan.placed:
            if done(item):
                continue
            if isinstance(item, ParaInsert):
                placed.append(item)
                continue
            if isinstance(item, (Format, Layout, NoteInsert, NoteDelete)):
                blocked = self._blocked(item)
            elif isinstance(item, ParaDelete):
                para = self.paras[item.para_key]
                blocked = any(para.in_revision) or bool(para.deleted)
            else:
                blocked = self._touches_revision(item.para_key, item.start, item.end)
            if blocked:
                unplaced.append(self._unplaced_for(item, "open tracked change"))
            else:
                placed.append(item)
        # New words in the name of somebody whose same words are open in the current version are those words read in
        # the wrong place: whoever's copy it is, their changes to that clause are left out, not half made.
        # Whoever has changes still open in the current version, inserted or struck out, words or note numbers.
        open_people = {mark.get(W + "author") for element in self.elements.values() if element is not None
                       for mark in element.iter(W + "ins", W + "del")} - {None, ""}

        def copied(item):
            if not isinstance(item, (Edit, NoteInsert)):
                return False
            owner = self.plan.inputs[item.input].author if item.input < len(self.plan.inputs) else None
            names = {item.author, *(getattr(n, "author", None) for _, n in getattr(item, "notes", ()))}
            return any(name in open_people and name != owner for name in names)

        def brought(item):  # a new clause with somebody's open words in it, such as half of a clause split in two
            if not isinstance(item, ParaInsert):
                return False
            owner = self.plan.inputs[item.input].author if item.input < len(self.plan.inputs) else None
            marks = etree.fromstring(item.source_xml, parser=PARSER) if item.source_xml else None
            names = {m.get(W + "author") for m in marks.iter(W + "ins", W + "del")} if marks is not None else set()
            return any(name in open_people and name != owner for name in names)

        for item in [i for i in placed if brought(i)]:
            unplaced.append(Unplaced(item.input, item.author, item.story, item.after_key, item.text, "open tracked change"))
            placed = [i for i in placed if i is not item]
        misread = {(i.input, i.para_key) for i in placed if copied(i)}
        if misread:
            gone = [i for i in placed if isinstance(i, (Edit, NoteInsert)) and (i.input, i.para_key) in misread]
            unplaced.extend(self._unplaced_for(i, "open tracked change") for i in gone)
            placed = [i for i in placed if all(i is not g for g in gone)]
        # The rest of the same change goes with it: words put in where words left out for an open change were to go
        # would be the new words without the old ones taken out.
        refused = [(i.input, i.para_key, i.start, i.end) for i in self.plan.placed
                   if isinstance(i, Edit) and id(i) not in set(map(id, placed)) and not done(i)]
        while refused:
            beside = [i for i in placed if isinstance(i, Edit) and any(
                (n, key) == (i.input, i.para_key) and i.start <= b and i.end >= a for n, key, a, b in refused)]
            if not beside:
                break
            unplaced.extend(self._unplaced_for(i, "open tracked change") for i in beside)
            placed = [i for i in placed if all(i is not b for b in beside)]
            refused = [(i.input, i.para_key, i.start, i.end) for i in beside]
        for collision in self.plan.collisions:
            if collision.members and isinstance(collision.members[0], ParaInsert):
                collisions.append(collision)
            elif self._touches_revision(collision.para_key, collision.start, collision.end):
                unplaced.extend(self._unplaced_for(m, "open tracked change") for m in collision.members if not done(m))
            else:
                collisions.append(collision)
        # So too in a clash of new clauses, which goes on with the members left, if any.
        unplaced += [Unplaced(m.input, m.author, m.story, m.after_key, m.text, "open tracked change")
                     for c in collisions for m in c.members if brought(m)]
        collisions = [c if not any(brought(m) for m in c.members) else replace(c, members=[m for m in c.members if not brought(m)])
                      for c in collisions]
        collisions = [c for c in collisions if c.members]
        # A clause split in two: its first part goes in as a new clause and is cut from the old one. Left out of the old
        # one for an open change there, it is left out as a new clause too, not put in twice.
        cut, kept = {}, set(map(id, placed))
        for item in self.plan.placed:
            if isinstance(item, Edit) and id(item) not in kept and item.start < item.end and not item.text:
                para = self.paras.get(item.para_key)
                if para is not None:
                    cut.setdefault(item.input, []).append((item.para_key, normalize(para.text[item.start:item.end])[0]))

        def half(item):
            return isinstance(item, ParaInsert) and any(
                normalize(item.text)[0] == words and words.strip()
                and item.story == key.rsplit(":", 1)[0] and abs(para_index(key) - para_index(item.after_key) - (0 if item.before else 0.5)) <= 2  # near it: clauses may be added between
                for key, words in cut.get(item.input, ()))

        unplaced += [Unplaced(i.input, i.author, i.story, i.after_key, i.text, "open tracked change") for i in placed if half(i)]
        placed = [i for i in placed if not half(i)]
        # Also when it clashes with a clause the current version has new there.
        unplaced += [Unplaced(m.input, m.author, m.story, m.after_key, m.text, "open tracked change")
                     for c in collisions if c.members and all(half(m) for m in c.members) for m in c.members]
        collisions = [c for c in collisions if not (c.members and all(half(m) for m in c.members))]
        self.plan.placed, self.plan.collisions, self.plan.unplaced = placed, collisions, unplaced

    # Text changes -----------------------------------------------------

    def _make_run(self, text, source, settings=()):
        run = etree.Element(W + "r")
        properties = source.find(W + "rPr") if source is not None else None
        if properties is None and settings:
            properties = etree.Element(W + "rPr")
        if properties is not None:
            properties = deepcopy(properties)
            for child in list(properties):
                if child.tag in REVISIONS or child.tag == W + "rPrChange":
                    properties.remove(child)
            set_run(properties, settings)
            run.append(properties)
        for index, line in enumerate(text.split("\n")):
            if index:
                etree.SubElement(run, W + "br")
            for position, piece in enumerate(line.split("\t")):
                if position:
                    etree.SubElement(run, W + "tab")
                if piece:
                    node = etree.SubElement(run, W + "t")
                    node.text = piece
                    node.set(XML_SPACE, "preserve")
        return run

    def _delete(self, runs, author, date):
        wrappers = []
        if runs:
            runs = _Paragraph(next(runs[0].iterancestors(W + "p"))).with_fields(runs)
        for run in runs:
            for node in run.findall(W + "t"):
                node.tag = W + "delText"
            for node in run.findall(W + "instrText"):
                node.tag = W + "delInstrText"
            wrapper = self._revision("del", author, date)
            run.addprevious(wrapper)
            wrapper.append(run)
            wrappers.append(wrapper)
        return wrappers

    def _source(self, para_key, start, end):
        """The run new words look like: the first one they replace, or the one before them.

        It comes from the current version as it was, so new words never take on
        formatting or words that somebody else is only proposing.
        """
        runs = self.paras[para_key].runs
        at = start if start != end else max(0, start - 1)
        return runs[at] if at < len(runs) else None

    def _insert(self, paragraph, x, text, author, date, source, *, after=None, settings=(), link=None, part=None, past_note=False):
        wrapper = self._revision("ins", author, date)
        wrapper.append(self._make_run(text, source, settings))
        element = wrapper
        if link is not None:
            holder = self._link(part, link)
            if holder is not None:
                holder.append(wrapper)
                element = holder
        if after is not None:
            (paragraph.out_of_link(after) if link is not None else after).addnext(element)
        else:
            paragraph.place_after_offset(x, [element], outside_link=link is not None, past_note=past_note)
        return wrapper

    def apply_edit(self, edit):
        paragraph, after = _Paragraph(self.elements[edit.para_key]), None
        if edit.start != edit.end:
            # Several people struck out these words, each their own part, as long as nothing else changed them since.
            # Not when others made the same deletion: then it is in all their names.
            alone = len(self.plan.made_by(edit)) == 1
            pieces = edit.struck if alone and sum(n for n, _, _ in edit.struck) == edit.end - edit.start else ((edit.end - edit.start, edit.author, edit.date),)
            ends, at = [], edit.end
            for size, who, when in reversed(pieces):
                ends.append(self._delete(paragraph.runs_between(at - size, at), who, when))  # right to left, so places stay put
                at -= size
            wrappers = [w for found in reversed(ends) for w in found]
            after = wrappers[-1] if wrappers else None
        if edit.text:
            wrapper = self._insert(paragraph, edit.start, edit.text, edit.author, edit.date, self._source(edit.para_key, edit.start, edit.end), after=after,
                                   settings=edit.settings, link=edit.link, part=self.stories[edit.story].part, past_note=edit.past_note)
            if edit.control is not None:
                _into_control(wrapper, edit.control)
            elif edit.start == edit.end:
                _out_of_control(wrapper)
            for offset, note in reversed(edit.notes):
                self._note_within(wrapper, offset, note, edit)

    def _note_within(self, wrapper, offset, note, edit):
        """Put a footnote number inside words that were just written."""
        position = 0
        for node in [n for n in wrapper.iter() if n.tag == W + "t" or n.tag in {W + "tab", W + "br"}]:
            length = len(node.text or "") if node.tag == W + "t" else 1
            if position < offset < position + length:
                _Paragraph._split_run(node.getparent(), node, offset - position)
                break
            position += length
            if position == offset:
                following = node.getnext()
                if following is not None:
                    _Paragraph._split_run(node.getparent(), following, 0)
                break
        run, mark = self._note_run(note)
        (node.getparent().addnext(run) if offset else next(wrapper.iter(W + "r")).addprevious(run))
        who = note.author or edit.author
        if who != edit.author and wrapper.tag == W + "ins" and run.getparent() is wrapper:
            # Somebody else put the number in: the new words go on either side of it, and it is theirs.
            rest = self._revision("ins", edit.author, edit.date)
            for following in list(run.itersiblings()):
                rest.append(following)
            own = self._revision("ins", who, edit.date)
            wrapper.addnext(own)
            own.append(run)
            if len(rest):
                own.addnext(rest)
        self.add_note(note, who, mark)

    def apply_format(self, item):
        for run in _Paragraph(self.elements[item.para_key]).runs_between(item.start, item.end):
            change_run(run, item.settings, self._revision("rPrChange", item.author, item.date))

    def apply_layout(self, item):
        change_paragraph(self.elements[item.para_key], item.settings, self._revision("pPrChange", item.author, item.date))

    # Footnotes and endnotes ---------------------------------------------

    def _note_mark(self, item):
        """The reference to the note that ``item`` removes."""
        kind, _, note_id = item.note_story.partition(":")
        return next((n for n in self.elements[item.para_key].iter(W + f"{kind}Reference") if n.get(W + "id") == note_id), None)

    def delete_notes(self, marks, author, date):
        """Strike through note references. Each is moved to a run of its own first."""
        for mark in marks:
            run = mark.getparent()
            if _climb(run) is not run:
                continue
            if any(c is not mark and c.tag != W + "rPr" for c in run):
                if any(c.tag != W + "rPr" for c in mark.itersiblings(preceding=True)):
                    _Paragraph._split_run(run, mark, 0)
                    run = run.getnext()
                rest = [c for c in run if c is not mark and c.tag != W + "rPr"]  # another note's number too
                if rest:
                    _Paragraph._split_run(run, rest[0], 0)
            wrapper = self._revision("del", author, date)
            run.addprevious(wrapper)
            wrapper.append(run)

    def _notes_root(self, kind):
        part = f"word/{kind}s.xml"
        if part in self.trees or part in self.names:
            return self._tree(part).getroot()
        root = etree.Element(W + f"{kind}s", nsmap={"w": W_NS, "r": R_NS})
        for note_id, name in (("-1", "separator"), ("0", "continuationSeparator")):
            note = etree.SubElement(root, W + kind, {W + "type": name, W + "id": note_id})
            etree.SubElement(etree.SubElement(etree.SubElement(note, W + "p"), W + "r"), W + name)
        self.trees[part] = root.getroottree()
        self.created.append((part, f"{R_NS}/{kind}s", f"{kind}s.xml", NOTE_CONTENT.format(kind)))
        return root

    def add_note(self, note, author, mark):
        """Add ``note`` to this file for the reference ``mark``, which is already in place, and number it."""
        root = self._notes_root(note.kind)
        rows = {n.get(W + "id"): n for n in root.iter(W + note.kind)}
        number = str(max(int(i) for i in rows) + 1 if rows else 1)
        mark.set(W + "id", number)
        element = etree.fromstring(note.xml, parser=PARSER)
        element.set(W + "id", number)
        _remember_inserters(element)
        self._plain(element)
        self._fresh_ids(element)
        self._import_links(element, dict(note.links), f"word/{note.kind}s.xml")
        for style in list(element.iter(W + "pStyle", W + "rStyle")):
            if not self._has_style(style.get(W + "val")):
                style.getparent().remove(style)
        self._track_runs(element, author, note_ref=W + f"{note.kind}Ref")
        # Notes are kept in the order the text refers to them, as Word writes them.
        previous = None
        for other in self.trees["word/document.xml"].getroot().iter(W + f"{note.kind}Reference"):
            if other is mark:
                break
            previous = rows.get(other.get(W + "id"), previous)
        if previous is None:
            previous = next((n for n in reversed(list(rows.values())) if n.get(W + "type")), None)
        (previous.addnext(element) if previous is not None else root.insert(0, element))

    def _note_run(self, note):
        """(a run that refers to ``note``, the reference inside it)."""
        run = etree.Element(W + "r")
        properties = etree.SubElement(run, W + "rPr")
        style = f"{note.kind.capitalize()}Reference"
        if self._has_style(style):
            etree.SubElement(properties, W + "rStyle").set(W + "val", style)
        else:
            etree.SubElement(properties, W + "vertAlign").set(W + "val", "superscript")
        return run, etree.SubElement(run, W + f"{note.kind}Reference")

    def apply_note(self, item):
        run, note_mark = self._note_run(item.note)
        wrapper = self._revision("ins", item.author, item.date)
        wrapper.append(run)
        paragraph = _Paragraph(self.elements[item.para_key])
        kind, _, number = (item.after_note or "").partition(":")
        mark = next((m for m in paragraph.p.iter(W + kind + "Reference") if m.get(W + "id") == number), None) if item.after_note else None
        if mark is not None:
            # Right after the note it follows in the copy, past any new ones put there before it.
            anchor = paragraph.out_of_link(paragraph.out_of_field(_climb(next(mark.iterancestors(W + "r")))))
            following = anchor.getnext()
            for _ in range(item.past_notes):
                if following is None or next(following.iter(*NOTES), None) is None:
                    break
                anchor, following = following, following.getnext()
            anchor.addnext(wrapper)
        else:
            paragraph.place_after_offset(item.offset, [wrapper], outside_link=True, past_note=item.past_notes)
        self.add_note(item.note, item.author, note_mark)

    def _mark_paragraph(self, element, tag, author):
        properties = element.find(W + "pPr")
        if properties is None:
            properties = etree.Element(W + "pPr")
            element.insert(0, properties)
        marks = properties.find(W + "rPr")
        if marks is None:
            marks = etree.Element(W + "rPr")
            later = [c for c in properties if c.tag in {W + "sectPr", W + "pPrChange"}]
            if later:
                later[0].addprevious(marks)
            else:
                properties.append(marks)
        if tag == "del" and marks.find(W + "del") is not None:
            return  # struck out already, by whoever joined it to the next paragraph
        # The schema wants these before every setting, an insertion before a deletion.
        at = sum(1 for c in marks if c.tag == W + "ins") if tag == "del" else 0
        marks.insert(at, self._revision(tag, author))

    def apply_delete(self, item):
        element = self.elements[item.para_key]
        paragraph = _Paragraph(element)
        length = len(self.paras[item.para_key].text)
        if item.struck and sum(n for n, _, _ in item.struck) == length:
            at = length  # each part under whoever struck it out, right to left so that places stay put
            for size, who, when in reversed(item.struck):
                self._delete(paragraph.runs_between(at - size, at), who, when)
                at -= size
        else:
            self._delete_all(paragraph, length, item.author, item.date)
        self.delete_notes(list(element.iter(*NOTES)), item.author, item.date)
        self._mark_paragraph(element, "del", item.mark or item.author)

    def _delete_all(self, paragraph, length, author, date):
        """Strike out a whole clause, with its fields and symbols. Pictures, notes and comments have their own rules."""
        runs = paragraph.runs_between(0, length)
        partial = {id(r) for r in paragraph.fields()[1]}
        kept = {W + name for name in ("commentReference", "drawing", "pict", "object")} | {*NOTES, MC + "AlternateContent"}
        more = [r for r in paragraph.own_runs() if r not in runs and id(r) not in partial and _climb(r) is r
                and any(c.tag != W + "rPr" for c in r) and not any(c.tag in kept for c in r)]
        self._delete([r for r in paragraph.own_runs() if r in runs or r in more], author, date)

    def _side_owners(self, collision, sides):
        """A shared wording has one representative. Someone with a different wording may share just one edit."""
        chose = dict(collision.owners)
        if chose and all((side[0].input, side[0].author) in chose for side in sides):
            return [set(chose[side[0].input, side[0].author]) for side in sides]
        owners = [{side[0].input} for side in sides]
        if len(sides) == 1:
            owners[0].update(collision.inputs)
            return owners
        for index in set(collision.inputs).difference(*owners):
            matches = [i for i, side in enumerate(sides) if all(index in self.plan.made_by(m) for m in side)]
            if len(matches) != 1:
                # A clash carried from an older version may have only a joined name, with no entry in plan.shared.
                # Tracked names can differ from the names on the files.
                matches = [i for i, side in enumerate(sides) if side[0].input < index and side[0].author not in collision.people]
            if len(matches) > 1:
                name = self.plan.inputs[index].author
                matches = [i for i in matches if sharers(sides[i][0].author, [name]) is not None]
            if len(matches) == 1:
                owners[matches[0]].add(index)
        return owners

    def apply_collision(self, collision):
        para = self.paras[collision.para_key]
        span_text = para.text[collision.start:collision.end]
        rows = collision_versions(collision, para.text)
        authors, versions = [r[0] for r in rows], [r[1] for r in rows]
        sides = collision_sides(collision)
        owners = self._side_owners(collision, sides)
        element = self.elements[collision.para_key]
        paragraph = _Paragraph(element)
        # Made before anything is struck out.
        wordings = [self._reworded(para, element, side) if version else None for side, version in zip(sides, versions)]
        whole_clause = self._can_stand_apart(collision, element, versions)
        self.owning = set(collision.inputs) or set().union(*owners)
        placed, new = [], []
        # Nobody wants the clause: no empty line or number should be left.
        unwanted = all(isinstance(m, ParaDelete) for m in collision.members)
        if whole_clause or unwanted:
            self._delete_all(paragraph, len(para.text), collision_deleter(rows), collision.members[0].date)
            if unwanted:
                self.delete_notes(list(element.iter(*NOTES)), collision_deleter(rows), collision.members[0].date)
            self._mark_paragraph(element, "del", collision_deleter(rows))
        elif collision.start != collision.end:
            placed = self._delete(paragraph.runs_between(collision.start, collision.end), collision_deleter(rows), collision.members[0].date)
        for people, author, version, wording in zip(owners, authors, versions, wordings):
            if not version:
                continue
            self.owning = people
            if whole_clause:
                (new[-1] if new else element).addnext(wording)
                new.append(self._as_inserted(wording, author))
                self.replacements[element] = new[-1]
                continue
            wrapper = self._revision("ins", author)
            wrapper.extend(self._words_only(_Paragraph(wording).runs_between(collision.start, collision.start + len(version))))
            if placed:
                placed[-1].addnext(wrapper)
            else:
                paragraph.place_after_offset(collision.start, [wrapper], outside_link=True)
            placed.append(wrapper)
        # In any other case a deleted paragraph's mark stays, so that the other person's wording has a paragraph to be in.
        rest = para.text[collision.end:collision.end + 1]
        # Two people's "60)" and "90)" share the bracket, so it isn't part of the clash. Quote it all the same.
        whole = lambda t: t + rest if t and rest == ")" and t.count("(") > t.count(")") else t  # noqa: E731
        lines = collision_note(authors, [whole(v) for v in versions], current_text=whole(span_text) if collision.against_current else None,
                               deletion=collision.start != collision.end)
        split = not any(versions) and not collision.against_current and self._split_move(collision, para.text)
        if split:
            lines = split
        if collision.story != "body":
            self.plan.notes[id(collision)] = self._note_beside(lines, collision.story)
            return
        if not whole_clause and not para.in_table and None in versions and any(versions) and any(isinstance(m, ParaDelete) for m in collision.members):
            lines[0] += " If you leave it out, delete the empty line too."
        for author, how in self._movers(collision) if not split else ():
            lines[0] += f" {author} moved this clause, so it is also in its new place{how}. Keep only one of the two."
        self.plan.notes[id(collision)] = lines
        comment_id = self._signed_comment(lines)
        start, end, reference = self._markers(comment_id)
        if new:
            new[0].insert(1, start)  # after its properties
            new[0].extend([end, reference])
        elif placed:
            placed[0].addprevious(start)
            placed[-1].addnext(end)
            end.addnext(reference)
        else:
            paragraph.place_after_offset(collision.start, [start, end, reference])

    def _movers(self, collision):
        """(the people who took the clause out here and put it in elsewhere, how the words there differ)."""
        if self.new_clauses is None:
            self.new_clauses = [(i, self.plan.made_by(i)) for i in [*self.plan.placed, *(m for c in self.plan.collisions for m in c.members)] if isinstance(i, ParaInsert)]
        out = []
        for member in [m for m in collision.members if isinstance(m, ParaDelete)]:
            para = self.paras[collision.para_key]
            to = _moved_to([i for i, people in self.new_clauses if member.input in people], replace(para, text=member.was or para.text))
            if to is not None:
                same = normalize(to.text)[0] == normalize(member.was or para.text)[0]
                out.append((member.author, (", with its earlier wording" if member.was else "") if same else ", with other changes"))
        return list(dict.fromkeys(out))

    def _split_move(self, collision, text):
        """The note for a clause that people took out of here but don't agree where to put."""
        movers = [author for author, _ in self._movers(collision)]
        others = [m.author for m in collision.members if m.author not in movers]
        if not movers:
            return None
        if others:
            first = (f"{joined_names(movers)} moved this clause and {joined_names(others)} deleted it. "
                     "To keep it, accept it in its new place. To leave it out, reject it there.")
        else:
            first = f"{joined_names(movers)} each moved this clause to a different place, so it is now in more than one. Keep only one."
        return [first, *(f"{m.author}: {'moved' if m.author in movers else 'deleted'} it" for m in collision.members)]

    def _reworded(self, para, element, side):
        """A copy of a paragraph with one person's changes made. Words that stay keep their formatting, and new ones have that person's."""
        element = deepcopy(element)
        paragraph = _Paragraph(element)
        # Last first, as in ``run``.
        for item in sorted(reversed([m for m in side if isinstance(m, Edit)]), key=lambda e: (-e.start, -e.end)):
            look = lambda at: para.runs[at] if at is not None and at < len(para.runs) else para.runs[-1] if para.runs else None  # noqa: E731
            runs = [self._make_run(text, look(at), settings) for text, at, settings in item.parts] if item.parts else \
                [self._make_run(item.text, self._source(item.para_key, item.start, item.end), item.settings)] if item.text else []
            old = paragraph.with_fields(paragraph.runs_between(item.start, item.end)) if item.start != item.end else []
            if old:
                for run in runs:
                    old[0].addprevious(run)
                for run in old:
                    run.getparent().remove(run)
            elif runs:
                paragraph.place_after_offset(item.start, runs)
        return element

    def _words_only(self, runs):
        """Runs that hold only words and their formatting: no pictures, notes or field codes.

        Formatting that somebody else proposes here stays a change of theirs.
        """
        for run in runs:
            for node in [c for c in run if c.tag not in {W + name for name in ("rPr", "t", "tab", "br", "cr", "noBreakHyphen", "softHyphen", "sym")}]:
                run.remove(node)
            for node in run.findall(f"{W}rPr/*"):
                if node.tag in REVISIONS or node.tag == W + "rPrChange" and node.get(W + "id") not in self.owners:
                    node.getparent().remove(node)
        return runs

    def _can_stand_apart(self, collision, element, versions):
        """Can a clause that one person deleted and another edited be struck out whole, with the edited one added after it?

        Then no empty, numbered paragraph is left whichever is chosen. Not where
        a footnote or comment would go with the old clause, or where a
        paragraph has to stay (table cells, a section's last paragraph).
        """
        deleted = [m for m in collision.members if isinstance(m, ParaDelete)]
        kept = {W + "sectPr", W + "commentRangeStart", W + "commentReference", W + "drawing", W + "pict", W + "object", *NOTES}
        following = element.getnext()
        outside = element.getparent()
        while etree.QName(outside).localname in {*BLOCK_WRAPPERS, "sdt"}:
            outside = outside.getparent()
        return bool(deleted) and any(versions) and outside.tag == W + "body" and following is not None and following.tag == W + "p" \
            and not any(n.tag in kept for n in element.iter())

    def _as_inserted(self, element, author):
        """Mark a copied paragraph as new, with everything in it. Words someone inserted with tracking in the copy stay theirs."""
        _remember_inserters(element)
        self._plain(element, self.owners)
        if element.find(W + "pPr") is None:
            element.insert(0, etree.Element(W + "pPr"))
        self._track_runs(element, author)
        self._mark_paragraph(element, "ins", author)
        etree.strip_attributes(element, W14 + "paraId", W14 + "textId")
        return element

    def _track_runs(self, element, author, *, note_ref=None, agree=False):
        for run in list(element.iter(W + "r")):
            who = run.attrib.pop(BY, None)
            if run.getparent().tag in REVISIONS or note_ref and run.find(note_ref) is not None:
                continue
            # A clause several people added is in all their names: rejecting one of them must not take out what the others
            # wrote. Unless each copy says the same about whose words are whose.
            wrapper = self._revision("ins", who if who and (agree or len(self.owning) == 1 and sharers(author, [who]) is None) else author)
            run.addprevious(wrapper)
            wrapper.append(run)

    # Paragraph insertions --------------------------------------------

    @staticmethod
    def _without_relationships(element, kept=()):
        """Links become plain text, except those in ``kept``, and anything else pointing into the copy's relationships is dropped."""
        for link in list(element.iter(W + "hyperlink")):
            if link not in kept and link.get(f"{{{R_NS}}}id"):
                parent = link.getparent()
                index = parent.index(link)
                for child in reversed(list(link)):
                    parent.insert(index, child)
                parent.remove(link)
        for node in [n for n in element.iter() if n not in kept and any(k.startswith(f"{{{R_NS}}}") for k in n.attrib)]:
            target = next((a for a in node.iterancestors() if a.tag == W + "r"), node)
            if target.getparent() is not None:
                target.getparent().remove(target)
        return element

    def _import_links(self, element, links, part):
        """Point a copied element's links at this file. Anything else that needs the copy's own parts is dropped."""
        kept = [link for link in element.iter(W + "hyperlink") if links.get(link.get(f"{{{R_NS}}}id"))]
        for link in kept:
            link.set(f"{{{R_NS}}}id", self._relate(part, LINK_TYPE, links[link.get(f"{{{R_NS}}}id")], external=True))
        return self._without_relationships(element, kept)

    @staticmethod
    def _plain(element, kept=(), targets=()):
        """A copied element with its own tracked changes accepted and its comments and bookmarks removed.

        Changes of formatting with an id in ``kept`` stay, and so do the bookmarks in ``targets``.
        """
        for row in [r for r in element.iter(W + "tr") if r is not element and r.find(f"{W}trPr/{W}del") is not None]:
            row.getparent().remove(row)
        for node in list(element.iter(*DELETIONS)):
            if node.getparent() is not None:
                node.getparent().remove(node)
        for node in list(element.iter(W + "ins", W + "moveTo")):
            parent = node.getparent()
            if parent.tag in {W + "rPr", W + "trPr"}:
                parent.remove(node)
                continue
            index = parent.index(node)
            for child in reversed(list(node)):
                parent.insert(index, child)
            parent.remove(node)
        drop = {W + "commentRangeStart", W + "commentRangeEnd", W + "bookmarkStart", W + "bookmarkEnd", W + "rPrChange", W + "pPrChange", W + "trPrChange", W + "tcPrChange", *MOVE_RANGES}
        for node in [n for n in element.iter(*drop) if n not in targets and not (n.tag in {W + "rPrChange", W + "pPrChange"} and n.get(W + "id") in kept)]:
            node.getparent().remove(node)
        for run in list(element.iter(W + "r")):
            if run.find(W + "commentReference") is not None:
                run.getparent().remove(run)

    def _targets(self, element):
        """The bookmarks in a new clause that nothing in this file has yet, renumbered: cross-references may point to them."""
        names = {n.get(W + "name") for tree in self.trees.values() for n in tree.getroot().iter(W + "bookmarkStart")}
        out = []
        for start in element.iter(W + "bookmarkStart"):
            end = next((n for n in element.iter(W + "bookmarkEnd") if n.get(W + "id") == start.get(W + "id") and n not in out), None)
            if end is None or start.get(W + "name") in {*names, "_GoBack"}:
                continue
            out += [start, end]
        for start, end in zip(out[::2], out[1::2]):
            for node in (start, end):
                node.set(W + "id", str(self.next_revision))
            self.next_revision += 1
        return out

    def _fresh_ids(self, element, *, fallback=False):
        """What comes in from a copy brings the copy's numbers, which this file or another copy may use too."""
        etree.strip_attributes(element, W14 + "paraId", W14 + "textId")
        for node in element.iter(*CHANGE_MARKS, *REVISIONS):
            self._renumber(node, keep_owners=fallback)

    def _renumber(self, node, *, keep_owners):
        number = node.get(W + "id")
        if keep_owners and number in self.owners:
            self.owners[str(self.next_revision)] = self.owners[number]
        node.set(W + "id", str(self.next_revision))
        self.next_revision += 1

    def _clean_inserted(self, element, item):
        """A copy's paragraph, row or table, ready to insert: its own revisions accepted, its links and footnotes brought along."""
        _remember_inserters(element)
        self._plain(element, targets=self._targets(element))
        self._fresh_ids(element)
        self._import_links(element, dict(item.links), self.stories[item.story].part)
        for style in list(styles_on_words(element)):
            if not self._has_style(style.get(W + "val")):
                style.getparent().remove(style)  # reported: the current version doesn't have it
        known = {(n.kind, n.id) for n in item.notes}
        for mark in list(element.iter(*NOTES)):
            if (etree.QName(mark).localname.removesuffix("Reference"), mark.get(W + "id")) not in known:
                mark.getparent().getparent().remove(mark.getparent())
        for paragraph in [element] if element.tag == W + "p" else list(element.iter(W + "p")):
            numbering = paragraph.find(f"{W}pPr/{W}numPr/{W}numId")
            if numbering is not None and not self._has_numbering(numbering.get(W + "val")):
                properties = paragraph.find(W + "pPr")
                properties.remove(properties.find(W + "numPr"))
            self._track_runs(paragraph, item.author, agree=item.marks_agree)
            self._mark_paragraph(paragraph, "ins", item.author)
        for row in [element] if element.tag == W + "tr" else list(element.iter(W + "tr")):
            self._mark_row(row, "ins", item.author)
        return element

    def _mark_row(self, row, tag, author, date=None):
        properties = row.find(W + "trPr")
        if properties is None:
            properties = etree.Element(W + "trPr")
            before = [c for c in row if c.tag == W + "tblPrEx"]
            (before[0].addnext(properties) if before else row.insert(0, properties))
        recorded = properties.find(W + "trPrChange")  # the schema wants this last, and an insertion before a deletion
        later = [c for c in properties if c is recorded or tag == "ins" and c.tag == W + "del"]
        mark = self._revision(tag, author, date)
        (later[0].addprevious(mark) if later else properties.append(mark))

    def mark_deleted_rows(self):
        """Mark a table row as deleted once every paragraph in it is."""
        by_element = {self.elements[i.para_key]: (i, self.plan.made_by(i))
                      for i in self.plan.placed if isinstance(i, ParaDelete) and i.row}
        by_element.update({self.elements[m.para_key]: (m, set(c.inputs) or self.plan.made_by(m))
                           for c in self.plan.collisions for m in c.members if isinstance(m, ParaDelete) and m.row})
        ours = set(self.elements.values())
        for element, (item, owners) in by_element.items():
            rows = [r for r in element.iterancestors(W + "tr") if all(p in by_element for p in r.iter(W + "p") if p in ours)]
            if rows and rows[-1].find(f"{W}trPr/{W}del") is None:
                self.owning = owners
                self._mark_row(rows[-1], "del", item.author, item.date)

    def _has_numbering(self, num_id):
        if "word/numbering.xml" not in self.names:
            return False
        tree = self._tree("word/numbering.xml")
        return num_id == "0" or bool(tree.xpath("//w:num[@w:numId=$n]", namespaces={"w": W_NS}, n=num_id))

    def _insert_anchor(self, story, item):
        """(the block of ``story`` the new content goes beside, "before" | "after")."""
        paras = self.stories[story].paras
        key = item.after_key or (paras[0].key if paras else None)
        if key is None:
            return None, "append"
        element = self.elements[key]
        if item.kind == "row":
            while element.tag != W + "tr" or len(list(element.iterancestors(W + "tbl"))) != item.depth:
                element = element.getparent()
        else:
            if item.after_key and not item.before and self.paras[key].open_ended:
                # Its mark is struck out, so a paragraph right after it would run on from it. Go after the one that ends it.
                while element.getnext() is not None and element.getnext().tag == W + "p" and element.find(f"{W}pPr/{W}rPr/{W}del") is not None:
                    element = element.getnext()
            # Climb to a block at the right depth: out of the table the paragraph before is in, when the new one follows the table.
            # The same goes for a content control that the new one is outside of.
            while element.getparent().tag not in CONTAINERS or len(list(element.iterancestors(W + "tbl"))) > item.depth or wrappers(element) > item.wrapped:
                element = element.getparent()
            if item.after_key and not item.before and wrappers(element) < item.wrapped:
                # First in a content control that comes next: it goes in at the start of the control.
                inside = _first_inside(element.getnext())
                if inside is not None and wrappers(inside) == item.wrapped:
                    return inside, "before"
        return element, "before" if item.before or item.after_key is None else "after"

    def apply_inserts(self, story, items, *, collision=None):
        inserted, last = [], {}
        for item in items:
            anchor, where = self._insert_anchor(story, item)  # one may be inside a content control and the next just after it
            self.owning = self.plan.made_by(item)
            element = self._clean_inserted(etree.fromstring(item.source_xml, parser=PARSER), item)
            if where == "before":
                anchor.addprevious(element)
            elif where == "after":
                last.get(anchor, self.replacements.get(anchor, anchor)).addnext(element)
            else:
                root = self.trees[self.stories[story].part].getroot()
                body = root.find(W + "body") if root.find(W + "body") is not None else root  # a header or note holds its lines itself
                sect = body.find(W + "sectPr")
                (sect.addprevious(element) if sect is not None else body.append(element))
            last[anchor] = element
            inserted.append(element)
            notes = {(n.kind, n.id): n for n in item.notes}
            for mark in list(element.iter(*NOTES)):
                self.add_note(notes[etree.QName(mark).localname.removesuffix("Reference"), mark.get(W + "id")], item.author, mark)
        if collision and inserted:
            if len(last) > 1:
                position = {node: at for at, node in enumerate(inserted[0].getroottree().iter())}
                inserted.sort(key=position.get)
            said = [i for i in items if i.text.strip()]
            names = {i.author for i in said}
            people = [a for a in collision.people if a in names or any(sharers(n, [a]) is not None for n in names)]
            beside = next((i.beside for i in said if i.beside), "")
            lines = collision_note([i.author for i in said], [i.text for i in said], added=True, people=people, current_text=beside or None)
            if beside:
                many = len(said) > 1
                lines[0] = (f"The current version added other wording here since {joined_names(people)} saw it. "
                            + ("Accept the new wording that works with it and reject the rest." if many else "Accept the new wording if it works with it, or reject it."))
            self.plan.notes[id(collision)] = lines
            if story != "body":
                self.plan.notes[id(collision)] = self._note_beside(lines, story)
                return
            comment_id = self._signed_comment(lines)
            start, end, reference = self._markers(comment_id)
            # A comment on a row or table sits in its first cell.
            first = inserted[0] if inserted[0].tag == W + "p" else next(inserted[0].iter(W + "p"))
            last = inserted[-1] if inserted[-1].tag == W + "p" else first
            first_content = next((c for c in first if c.tag != W + "pPr"), None)
            (first_content.addprevious(start) if first_content is not None else first.append(start))
            last.append(end)
            last.append(reference)

    # Comments ---------------------------------------------------------

    def _parent_para_id(self, item):
        """The comment a reply belongs to, in the file already or written in this merge. Two places may hold the same
        comment, so the one where the reply is comes first."""
        there = [(c.para_key, c.start, c, _reach(c)) for c in self.view.comments if (c.author, normalize(c.text)[0]) == item.parent_key]
        # The same comment twice on the same words: the one with the paragraph id the copy gives is the one.
        same_id = getattr(item, "parent_para", None)
        found = sorted([*self.written.get(item.parent_key, []), *there],
                       key=lambda row: (not (same_id and getattr(row[2], "para_id", None) == same_id), _nearness(row[0], row[1], item, row[3])))
        if not found:
            return None
        found = found[0][2]
        if found is not None and not self._uses_para_ids():
            self._allow_para_ids()  # an older comments part: a reply is linked by paragraph ids, so it takes them from now on
        return found if isinstance(found, str) or found is None else self._own_para_id(found)

    def _allow_para_ids(self):
        old = self.comments.getroot()
        root = etree.Element(old.tag, attrib=dict(old.attrib), nsmap={**old.nsmap, "w14": W14_NS, "mc": MC_NS})
        ignorable = f"{{{MC_NS}}}Ignorable"
        root.set(ignorable, " ".join(dict.fromkeys([*(old.get(ignorable) or "").split(), "w14"])))
        root.text = old.text
        root.extend(list(old))
        self.comments = root.getroottree()
        self.trees["word/comments.xml"] = self.comments

    def _own_para_id(self, comment):
        """The paragraph id of a comment in the file: one written by an older program has none, and a reply needs it."""
        if comment.para_id or not self._uses_para_ids():
            return comment.para_id
        element = next((c for c in self.comments.getroot().iter(W + "comment") if c.get(W + "id") == str(comment.id)), None)
        paragraphs = element.findall(W + "p") if element is not None else []
        if not paragraphs:
            return None
        para_id = self._para_id()
        paragraphs[-1].set(W14 + "paraId", para_id)
        paragraphs[-1].set(W14 + "textId", self._para_id())
        entry = etree.SubElement(self.extended.getroot(), W15 + "commentEx")
        entry.set(W15 + "paraId", para_id)
        entry.set(W15 + "done", "0")
        comment.para_id = para_id
        return para_id

    def add_comments(self, point_ops):
        self.written = {}  # (author, words) -> [(clause, start, paraId, end)] of the comments this merge adds
        self.on_new_words = []  # comments on words that are only there once the edits are written
        self.among_new_words = []  # (clause, offset, the new words before, markers): ends of ranges among them
        if any(item.ref.parent_id is not None for item in self.plan.comments) and not self._uses_para_ids():
            self._allow_para_ids()  # an older comments part: replies are linked by paragraph ids, so it takes them
        for item in sorted(self.plan.comments, key=lambda c: (c.input, c.ref.parent_id is not None, c.ref.id)):
            element = self._import_links(etree.fromstring(item.ref.element, parser=PARSER), item.ref.links, "word/comments.xml")
            self._fresh_ids(element)
            parent = None
            if item.ref.parent_id is not None:
                # Its comment may have come in another copy, written here a moment ago, or be in the file already.
                parent = self.new_comment_ids.get((item.input, item.ref.parent_id), (None, None))[1] or self._parent_para_id(item)
            comment_id, para_id = self._add_comment(element, parent_para_id=parent, done=item.ref.done)
            self.written.setdefault((item.ref.author, normalize(item.ref.text)[0]), []).append((item.para_key, item.start, para_id, _reach(item)))
            self.new_comment_ids[(item.input, item.ref.id)] = (comment_id, para_id)
            start, end, reference = self._markers(comment_id)
            if not item.para_key.startswith("body:"):
                element, _ = self._beside(item.para_key.rpartition(":")[0])
                if element is not None:
                    element.extend([start, end, reference])
                continue
            if item.new_words:
                self.on_new_words.append((item, start, end, reference))
                continue
            last, at = item.ends_in or (item.para_key, item.end)
            if item.ends_after:  # part way through new words: once they are written
                self.among_new_words.append((last, at, item.ends_after, [end, reference]))
            else:
                point_ops.setdefault(last, []).append((at, 1, [end], True))
                point_ops[last].append((at, 2, [reference], False))
            if item.starts_after:
                self.among_new_words.append((item.para_key, item.start, item.starts_after, [start]))
            else:
                point_ops.setdefault(item.para_key, []).append((item.start, 0, [start], True))

    def mark_new_words(self, text_ops):
        """Comments on new words, around those words now that they are written."""
        for item, start, end, reference in self.on_new_words:
            paragraph = _Paragraph(self.elements[item.para_key])
            text = "".join(event.text for event, _, _ in paragraph.events())
            # Where the comment's place is now: moved on by the changes written before it.
            moved = sum(len(op.text) - (op.end - op.start) for op in text_ops.get(item.para_key, [])
                        if isinstance(op, Edit) and op.end <= item.start and (op.start, op.end) != (item.start, item.end))
            words = item.new_words
            found = [k for k in range(len(text)) if text.startswith(words, k)]
            if not found and words.strip() != words:  # a space at either end may have been left out, at the start of a clause
                words = words.strip()
                found = [k for k in range(len(text)) if words and text.startswith(words, k)]
            if not found:
                # The words didn't go in: the comment stays on the ones they would have replaced.
                paragraph.split_at(item.end + moved)
                paragraph.place_after_offset(item.end + moved, [end, reference])
                paragraph.split_at(item.start + moved)
                paragraph.place_after_offset(item.start + moved, [start])
                continue
            # The same words may be there more than once: the ones with what the copy has before them, then the nearest.
            at = min(found, key=lambda k: (-_shared_end(text[:k], item.words_after), abs(k - item.start - moved)))
            # The comment may be on some of the new words only: its ends go among them, and its mark after them all.
            paragraph.place_after_offset(at + len(words), [reference])
            paragraph.place_after_offset(at + len(words), [end], in_revision=True)
            paragraph.place_after_offset(at, [start], in_revision=True)

    def mark_among_new_words(self, text_ops):
        """The ends of ranges that fall part way through new words, after the new words before them."""
        for key, offset, before, markers in self.among_new_words:
            paragraph = _Paragraph(self.elements[key])
            text = "".join(event.text for event, _, _ in paragraph.events())
            moved = sum(len(op.text) - (op.end - op.start) for op in text_ops.get(key, []) if isinstance(op, Edit) and op.end < offset)
            found = [k for k in range(len(text)) if text.startswith(before, k)]
            at = min(found, key=lambda k: abs(k - offset - moved)) + len(before) if found else offset + moved
            paragraph.split_at(at)
            paragraph.place_after_offset(at, markers, in_revision=True)

    def add_unplaced(self):
        for item in self.plan.unplaced:
            # A new footnote is named after its place in the copy, which is another footnote here.
            self._note_beside(unplaced_note(item), item.story if item.para_key else "body", item.para_key)

    # Driver -----------------------------------------------------------

    def run(self):
        self.screen()
        # Formatting first: it goes by the text as it was, and splitting runs moves nothing.
        for item in self.plan.placed:
            self.owning = self.plan.made_by(item)
            if isinstance(item, Format):
                self.apply_format(item)
            elif isinstance(item, Layout):
                self.apply_layout(item)
            elif isinstance(item, NoteDelete):
                self.delete_notes([self._note_mark(item)], item.author, item.date)
            elif isinstance(item, NoteInsert):
                self.apply_note(item)
        point_ops = {}
        self.add_comments(point_ops)
        self.add_unplaced()
        for key, ops in point_ops.items():
            paragraph = _Paragraph(self.elements[key])
            # The ends of a range go among the words it is on, even where those are somebody's insertion.
            for offset, _, elements, among in sorted(ops, key=lambda o: (-o[0], -o[1])):
                paragraph.split_at(offset)
                paragraph.place_after_offset(offset, elements, in_revision=among)
        text_ops = {}
        for item in self.plan.placed:
            if isinstance(item, (Edit, ParaDelete)):
                text_ops.setdefault(item.para_key, []).append(item)
        for collision in self.plan.collisions:
            if not (collision.members and isinstance(collision.members[0], ParaInsert)):
                text_ops.setdefault(collision.para_key, []).append(collision)
        for key, ops in text_ops.items():
            # Last first. Changes at one place go in backwards too: each lands before the one written just before it.
            for op in sorted(reversed(ops), key=lambda o: (-(o.start if not isinstance(o, ParaDelete) else 0),
                                                           -(o.end if not isinstance(o, ParaDelete) else 0))):
                self.owning = self.plan.made_by(op) if not isinstance(op, Collision) else set()
                if isinstance(op, Collision):
                    self.apply_collision(op)
                elif isinstance(op, ParaDelete):
                    self.apply_delete(op)
                else:
                    self.apply_edit(op)
        self.mark_new_words(text_ops)
        self.mark_among_new_words(text_ops)
        inserts = {}
        for item in self.plan.placed:
            if isinstance(item, ParaInsert):
                inserts.setdefault((item.story, item.after_key, item.kind == "row", item.before, item.depth), []).append(item)
        for (story, *_), items in inserts.items():
            self.apply_inserts(story, items)
        for collision in self.plan.collisions:
            if collision.members and isinstance(collision.members[0], ParaInsert):
                self.apply_inserts(collision.story, collision.members, collision=collision)
        self.mark_deleted_rows()
        self.copy_to_fallbacks()
        self.renumber_split_changes()
        return self.save()

    def copy_to_fallbacks(self):
        """Word keeps a second copy of each text box for old programs. Keep the two the same."""
        changed = {getattr(i, "story", "") for i in [*self.plan.placed, *self.plan.collisions]}
        for story in sorted(s for s in changed if s.startswith("box:") and self.stories[s].paras):
            content = next(self.elements[self.stories[story].paras[0].key].iterancestors(W + "txbxContent"))
            choice = next((a for a in content.iterancestors() if a.tag == MC + "Choice"), None)
            fallback = choice.getparent().find(MC + "Fallback") if choice is not None else None
            if fallback is None:
                continue
            position = list(choice.iter(W + "txbxContent")).index(content)
            twins = list(fallback.iter(W + "txbxContent"))
            if position < len(twins):
                twins[position][:] = [deepcopy(c) for c in content]
                self._fresh_ids(twins[position], fallback=True)

    def renumber_split_changes(self):
        """Splitting a run copies its formatting change, whoever made it. Give each copy its own number."""
        seen = set()
        for tree in self.trees.values():
            for node in tree.getroot().iter(W + "rPrChange", W + "pPrChange"):
                number = node.get(W + "id")
                if number in seen:
                    self._renumber(node, keep_owners=True)
                seen.add(number)

    def save(self):
        self.plan.owners = {key: sorted(value) for key, value in self.owners.items()}
        changed = {part: etree.tostring(tree, xml_declaration=True, encoding="UTF-8", standalone=True)
                   for part, tree in self.trees.items()}
        used_comments = len(self.comments.getroot()) > 0
        unused = {"word/comments.xml", "word/commentsExtended.xml"} if not used_comments else \
            {"word/commentsExtended.xml"} if not self._uses_para_ids() else set()
        new_parts = [row for row in self.created if row[0] not in unused]
        for part in unused - set(self.names):
            changed.pop(part, None)
        for _, kind, target, _ in new_parts:
            self._relate("word/document.xml", kind, target)
        fresh = [row[0] for row in new_parts]
        for path, root in self.relationships.values():
            if len(root):
                changed[path] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
                fresh += [path] if path not in self.names else []
        if new_parts:
            changed["[Content_Types].xml"] = self._with_content_types(new_parts)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            for info in self.archive.infolist():
                data = changed.pop(info.filename, None)
                target.writestr(info, data if data is not None else self.archive.read(info))
            for part in fresh:
                if part in changed:
                    info = zipfile.ZipInfo(part, date_time=NEW_PART_DATE)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    target.writestr(info, changed.pop(part))
        return out.getvalue()

    def _with_content_types(self, new_parts):
        root = etree.fromstring(self.archive.read("[Content_Types].xml"), parser=PARSER)
        namespace = etree.QName(root).namespace
        existing = {node.get("PartName") for node in root}
        for part, _, _, content in new_parts:
            if "/" + part not in existing:
                etree.SubElement(root, f"{{{namespace}}}Override", {"PartName": "/" + part, "ContentType": content})
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def write(current_raw: bytes, plan, *, when: str, signed: str = SIGNED) -> bytes:
    """Write ``plan`` into ``current_raw``. Changes that touch existing tracked changes move to ``plan.unplaced``."""
    return _Writer(current_raw, plan, when, signed).run()
