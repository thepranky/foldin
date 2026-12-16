"""Score a merged Word file against the planted changes.

The scorer reads the file itself and shares no code with any merge tool. For
each planted change it asks, in this order:

- kept: accept only that person's tracked changes. Is their change there?
- wrong name: is it there, but untracked or under someone else's name?
- reported: if not, does a note in the file or the tool's report tell the reader about it?
- lost: otherwise it is gone and nobody was told.

Clashes are scored once each: every person's wording must be available and the
clash must be pointed out. "Damaged" counts paragraphs of the current version
that no longer read as they did when every new change is rejected. "Faults"
are what the words alone don't show: formatting, clause numbers, fields,
bookmarks and the ids of changes.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections import Counter
from difflib import SequenceMatcher

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
INS, DEL = {W + "ins", W + "moveTo"}, {W + "del", W + "moveFrom"}
AUTOMATIC = {"REF", "PAGEREF", "TOC", "PAGE", "NUMPAGES"}


def clean(text):
    for a, b in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), (" ", " ")):
        text = text.replace(a, b)
    return " ".join(text.split())


def credited(author):
    """Everybody a tracked change is credited to: "Anne and Ben" counts as each person's."""
    return {author, *re.split(r", | and ", author or "")}


class Para:
    def __init__(self, element, story, automatic):
        self.element, self.story, self.events, self.notes, self.comments = element, story, [], [], set()
        mark = element.find(f"{W}pPr/{W}rPr")
        self.mark_ins = next((m.get(W + "author") for m in mark if m.tag in INS), None) if mark is not None else None
        for node in element.iter(W + "t", W + "delText", W + "tab", W + "footnoteReference", W + "commentRangeStart", W + "commentReference"):
            owner = next((a for a in node.iterancestors() if a.tag == W + "p"), None)
            if owner is not element or any(a.tag == W + "tabs" for a in node.iterancestors()):
                continue
            if node.tag in {W + "commentRangeStart", W + "commentReference"}:
                self.comments.add(node.get(W + "id"))
                continue
            ins = next((a for a in node.iterancestors() if a.tag in INS), None)
            gone = next((a for a in node.iterancestors() if a.tag in DEL), None)
            row = (ins.get(W + "author") if ins is not None else None, gone.get(W + "author") if gone is not None else None)
            if node.tag == W + "footnoteReference":
                self.notes.append((node.get(W + "id"), *row))
            elif node not in automatic:
                self.events.append((" " if node.tag == W + "tab" else node.text or "", *row, node))

    def view(self, people=(), everything=False, shared=()):
        """Text with the tracked changes of ``people`` accepted and all others rejected.

        ``shared`` people's deletions also count as accepted: Word gives a
        deletion one author, even when two people deleted the same words. A
        change in joint names ("Anne and Ben") counts as each person's.
        """
        people, shared = set(people), set(shared)
        out = []
        for text, ins, gone, _ in self.events:
            if ins is not None and not (everything or credited(ins) & people):
                continue
            if gone is not None and (everything or credited(gone) & (people | shared)):
                continue
            out.append(text)
        return clean("".join(out))

    def authors(self):
        out = {a for _, ins, gone, _ in self.events for a in (ins, gone) if a}
        out |= {a for _, ins, gone in self.notes for a in (ins, gone) if a}
        out |= {n.get(W + "author") for n in self.element.iter(W + "pPrChange", W + "rPrChange")}
        return {person for author in out for person in credited(author)}


def _automatic(root):
    out, stack = set(), []
    for node in root.iter(W + "fldChar", W + "instrText", W + "delInstrText", W + "t", W + "delText", W + "tab"):
        if node.tag == W + "fldChar":
            kind = node.get(W + "fldCharType")
            if kind == "begin":
                stack.append(["", False])
            elif kind == "separate" and stack:
                stack[-1][1] = True
            elif kind == "end" and stack:
                stack.pop()
        elif node.tag in {W + "instrText", W + "delInstrText"} and stack:
            stack[-1][0] += node.text or ""
        elif any(shown and (code.split() or [""])[0].upper() in AUTOMATIC for code, shown in stack):
            out.add(node)
    return out


class File:
    def __init__(self, raw):
        self.paras, self.comments, self.boxes = [], {}, []
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            parts = ["word/document.xml", *(n for n in ("word/footnotes.xml",) if n in names), *sorted(n for n in names if re.fullmatch(r"word/header\d*\.xml", n))]
            for part in parts:
                root = etree.fromstring(archive.read(part))
                automatic = _automatic(root)
                for p in root.iter(W + "p"):
                    ancestors = {a.tag for a in p.iterancestors()}
                    if any(a.tag.endswith("}Fallback") for a in p.iterancestors() if isinstance(a.tag, str)):
                        continue
                    (self.boxes if W + "txbxContent" in ancestors else self.paras).append(Para(p, part.split("/")[1].split(".")[0].rstrip("0123456789"), automatic))
            rels = "word/_rels/document.xml.rels"
            self.links = {r.get("Id"): r.get("Target") for r in etree.fromstring(archive.read(rels))} if rels in names else {}
            parents = {}
            if "word/commentsExtended.xml" in names:
                parents = {r.get(W15 + "paraId"): r.get(W15 + "paraIdParent") for r in etree.fromstring(archive.read("word/commentsExtended.xml"))}
            if "word/comments.xml" in names:
                rows = {}
                for node in etree.fromstring(archive.read("word/comments.xml")).iter(W + "comment"):
                    last = (node.findall(W + "p") or [None])[-1]
                    text = " ".join("".join(t.text or "" for t in p.iter(W + "t")) for p in node.iter(W + "p"))
                    rows[node.get(W + "id")] = [node.get(W + "author", ""), clean(text), last.get(W14 + "paraId") if last is not None else None]
                by_para = {row[2]: row for row in rows.values() if row[2]}
                self.comments = {k: (a, t, by_para.get(parents.get(p), [None, None])[1]) for k, (a, t, p) in rows.items()}


LOOKS = ("b", "i", "u", "strike", "caps", "smallCaps", "sz", "color", "highlight", "rFonts", "rStyle", "vertAlign")


def _look(run, undo=lambda author: False):
    """A run's own formatting. Changes of formatting by people ``undo`` picks are rejected first."""
    properties = run.find(W + "rPr")
    change = properties.find(W + "rPrChange") if properties is not None else None
    if change is not None and undo(change.get(W + "author")):
        properties = change.find(W + "rPr")
    found = []
    for name in LOOKS:
        node = properties.find(W + name) if properties is not None else None
        if node is not None:
            shown = node.get(W + "val") or node.get(W + "ascii") or node.get(W + "asciiTheme") or "on"
            if shown not in {"0", "false", "none", "auto"}:
                found.append((name, "on" if shown in {"1", "true"} else shown))
    return tuple(found)


def _layout(element, undo=lambda author: False):
    """A paragraph's own style and list level."""
    properties = element.find(W + "pPr")
    change = properties.find(W + "pPrChange") if properties is not None else None
    if change is not None and undo(change.get(W + "author")):
        properties = change.find(W + "pPr")
    rows = [properties.find(W + name) if properties is not None else None for name in ("pStyle", "numPr/" + W + "ilvl", "numPr/" + W + "numId")]
    style, level, number = (row.get(W + "val") if row is not None else None for row in rows)
    return style, (level or "0") if number is not None else None, number not in {None, "0"}


def _report_rows(report):
    """Every entry of a tool's report as one lower-case string."""
    out = []

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if any(isinstance(v, (list, dict)) and v and isinstance(v[0] if isinstance(v, list) else v, dict) for v in value.values()):
                for item in value.values():
                    visit(item)
            else:
                out.append(clean(json.dumps(value, ensure_ascii=False)).lower())
        elif isinstance(value, str):
            out.append(clean(value).lower())

    visit(report)
    return out


KIND_WORDS = {"bold": ("bold", "format"), "indent": ("indent", "layout", "format"), "row": ("row", "table"), "box": ("box",), "link": ("link",),
              "note": ("footnote",), "move": ("move",), "header": ("header",)}


class Score:
    def __init__(self, truth, current_raw, merged_raw, report, copies=None):
        self.roots = [_document(raw) for raw in (current_raw, merged_raw)]
        self.copies = {name: File(raw) for name, raw in (copies or {}).items()}
        self.truth, self.current, self.out = truth, File(current_raw), File(merged_raw)
        self.report = _report_rows(report or {})
        self.pending = truth["pending_author"]
        self.people = {o["person"] for o in truth["ops"]} | {c["person"] for c in truth["copies"]} | {self.pending}
        self.before = {(a, t) for a, t, _ in self.current.comments.values()}  # comments that were there already
        self.rows, self.clash_rows = [], []
        self.match()

    # Lining the result up with the current version ------------------------

    def match(self):
        # What was already pending in the current version stays pending, so compare with it accepted.
        ours = [p for p in self.current.paras if p.view({self.pending})]
        theirs = [p for p in self.out.paras if p.view({self.pending})]
        a, b = [p.view({self.pending}) for p in ours], [p.view({self.pending}) for p in theirs]
        self.pair, self.damaged = {}, []
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if tag == "equal" or i2 - i1 == j2 - j1:
                self.pair.update({id(x): y for x, y in zip(ours[i1:i2], theirs[j1:j2])})
            if tag in {"replace", "delete"}:
                self.damaged += a[i1:i2]
                for x in range(i1, i2):
                    best = max(range(j1, j2), key=lambda y: SequenceMatcher(None, a[x], b[y]).ratio(), default=None)
                    if best is not None and id(ours[x]) not in self.pair and SequenceMatcher(None, a[x], b[best]).ratio() > 0.6:
                        self.pair[id(ours[x])] = theirs[best]
            if tag in {"replace", "insert"} and i2 - i1 != j2 - j1:
                self.damaged += [t for t in b[j1:j2] if t not in a][:max(0, (j2 - j1) - (i2 - i1))]  # new text that can't be rejected
        # Block id -> the paragraph of the current version: same order, matched by its words.
        self.blocks, position = {}, 0
        views = [p.view({self.pending}) for p in self.current.paras]
        for block_id, text in self.truth["texts"].items():
            wanted = clean(text)
            for start in (position, 0):
                found = next((i for i in range(start, len(views)) if wanted and views[i] == wanted), None)
                if found is None:
                    found = next((i for i in range(start, len(views)) if wanted and views[i].startswith(wanted[:60]) and SequenceMatcher(None, views[i], wanted).ratio() > 0.9), None)
                if found is not None:
                    break
            if found is not None:
                self.blocks[block_id] = self.current.paras[found]
                position = found + 1 if self.current.paras[found].story == "document" else position

    def target(self, block_id):
        now = self.blocks.get(block_id)
        return now, self.pair.get(id(now)) if now is not None else None

    def notes_on(self, para):
        """Comments on a paragraph that no reviewer wrote: the tool's own notes."""
        if para is None:
            return []
        return [self.out.comments[c][1] for c in para.comments
                if c in self.out.comments and self.out.comments[c][0] not in self.people and self.out.comments[c][:2] not in self.before]

    def told(self, op, para, *phrases):
        """Is the reader told about a change that isn't in the document?"""
        wanted = [clean(p).lower() for p in phrases if p and clean(p)]
        person = op["person"].lower()
        place = para.view({self.pending}).lower()[:40] if para is not None else None
        kind = KIND_WORDS.get("header" if para is not None and para.story == "header" else op["type"], ())
        for note in (n.lower() for n in self.notes_on(para)):
            if person in note and (any(w in note for w in wanted) or any(k in note for k in kind)):
                return True
        everywhere = [t.lower() for a, t, _ in self.out.comments.values() if a not in self.people]
        for row in [*self.report, *everywhere]:
            if person in row and ((any(w in row for w in wanted) or (place and place in row and any(k in row for k in kind)))):
                return True
            if person in row and kind and any(k in row for k in kind) and op["type"] in {"link", "box", "header"}:
                return True
        return False

    # One planted change ---------------------------------------------------

    def holds(self, op, person, everything=False, shared=()):
        """Does the document hold this change, reading it as ``person`` (or with every change accepted)?"""
        now, para = self.target(op["block"])
        people = {person, self.pending}
        kind = op["type"]
        see = lambda p: p.view(people, everything, shared)  # noqa: E731
        if kind == "edit":
            if now is None or para is None:
                return False
            text, old, new = now.view({self.pending}), clean(op.get("against_current") or op["old"]), clean(op["new"])
            at = text.find(old)
            if at < 0:
                return False
            before, after = text[max(0, at - 12):at], text[at + len(old):at + len(old) + 12]
            return clean(before + new + after) in see(para) or (everything and new in see(para) and old not in see(para).replace(new, ""))
        if kind == "delete":
            return now is not None and (para is None or not see(para)) and not (everything and para is None)
        if kind in {"insert", "row", "move"}:
            text = clean(op["new"]) if kind != "move" else clean(self.truth["texts"].get(op["block"], ""))
            rows = [i for i, p in enumerate(self.out.paras) if p.view({self.pending}) != see(p) and see(p) == text]
            if kind == "row":
                return bool(rows)
            if kind == "move" and self.follows(clean(self.truth["texts"].get(op["after"], "")), text, people, everything, shared):
                return True
            if kind == "move" and (para is None or see(para)):
                return False
            if rows and kind == "insert" and self.follows(clean(self.truth["texts"].get(op["block"], "")), text, people, everything, shared):
                return True  # the clause it follows may have been moved by the same person
            anchor = self.target(op["after"] if kind == "move" else op["block"])[1]
            if anchor is None:
                return bool(rows)
            place = next(i for i, p in enumerate(self.out.paras) if p is anchor)
            # Only other new clauses, and ones this person struck out, may come between.
            near = []
            for i in range(place + 1, len(self.out.paras)):
                near.append(i)
                if self.out.paras[i].view({self.pending}) and see(self.out.paras[i]):
                    break
            return any(i in near for i in rows)
        if kind == "bold":
            if para is None:
                return False
            bold = clean("".join(t for t, _, _, n in para.events if n.getparent().find(f"{W}rPr/{W}b") is not None))
            marked = any(person in credited(n.get(W + "author")) for n in para.element.iter(W + "rPrChange")) or person in para.authors()
            return clean(op["new"]) in bold and (marked or everything)
        if kind == "indent":
            found = para is not None and para.element.find(f"{W}pPr/{W}ind") is not None
            return found and (everything or any(person in credited(n.get(W + "author")) for n in para.element.iter(W + "pPrChange")))
        if kind == "link":
            return op["new"] in self.out.links.values() and (everything or (para is not None and person in para.authors()))
        if kind == "box":
            return any(clean(op["new"]) in p.view(people, everything) for p in self.out.boxes)
        if kind == "note":
            notes = [p for p in self.out.paras if p.story == "footnotes" and clean(op["new"]) in p.view(everything=True)]
            referred = para is not None and any(person in credited(ins) or everything for _, ins, _ in para.notes)
            return bool(notes) and referred
        raise ValueError(kind)

    def follows(self, first, second, people, everything, shared):
        """Does the moved paragraph end up right after its new neighbour?

        Moving A below B and moving B above A are the same move, so judge the
        order it leaves, not which of the two paragraphs is marked.
        """
        order = [t for t in (p.view(people, everything, shared) for p in self.out.paras if p.story == "document") if t]
        # A clause that is also still in its old place was copied, not moved.
        return bool(first and second) and order.count(second) == 1 and any(order[i:i + 2] == [first, second] for i in range(len(order) - 1))

    def comment(self, op):
        _, para = self.target(op["block"])
        wanted = (op["person"], clean(op["new"]))
        rows = [c for c, (a, t, _) in self.out.comments.items() if (a, t) == wanted]
        # The clause may have been deleted since: then the comment has to sit somewhere else.
        here = [c for c in rows if op["block"] in self.truth["base_texts"] or para is not None and c in para.comments]
        if op["type"] == "reply":
            here = [c for c in here if self.out.comments[c][2] == clean(op["parent"])]
        if here:
            return "kept"
        return "wrong name" if [c for c in rows if para is not None and c in para.comments] else "reported" if self.told(op, para, op["new"]) else "lost"

    def single(self, op):
        _, para = self.target(op["block"])
        if op["type"] in {"comment", "reply"}:
            return self.comment(op)
        if self.holds(op, op["person"]):
            return "kept"
        if any(op["person"].lower() in note.lower() for note in self.notes_on(para)) and self.holds(op, op["person"], shared=self.people):
            return "kept"  # shown as one side of a clash the tool pointed out
        if op.get("same") and any(self.holds(op, o["person"]) for o in self.truth["ops"] if o.get("same") == op["same"]):
            return "kept"  # two people made the same change: one tracked change is right
        if self.holds(op, op["person"], everything=True):
            return "wrong name"
        gone = self.truth["base_texts"].get(op["block"])
        text = gone or self.truth["texts"].get(op["block"], "")
        phrases = [clean(text).replace(clean(op["old"]), clean(op["new"]))[:80]] if op["type"] == "edit" and op.get("old") else []
        return "reported" if self.told(op, para, op.get("new") if op["type"] not in {"bold", "indent"} else None, *phrases,
                                       text if op["type"] in {"delete", "move"} else None) else "lost"

    def clash(self, members):
        _, para = self.target(members[0]["block"])
        available = []
        for op in members:
            note = " ".join(self.notes_on(para)).lower()
            rivals = [o["person"] for o in members if o is not op]
            there = self.holds(op, op["person"]) or self.holds(op, op["person"], shared=rivals) or (op.get("new") and op["type"] == "insert" and any(
                p.view({op["person"], self.pending}) == clean(op["new"]) and p.view({self.pending}) != clean(op["new"]) for p in self.out.paras))
            if not there and op["type"] == "delete":
                there = op["person"].lower() in note and "delet" in note
            if not there and op.get("new"):
                there = re.sub(r"^(a|an|the) ", "", clean(op["new"]).lower()) in note or self.told(op, para, op["new"])
            available.append(bool(there))
        names = [op["person"].lower() for op in members]
        spots = [para]
        if members[0]["type"] == "insert":
            spots += [p for p in self.out.paras if any(p.view(everything=True) == clean(op["new"]) for op in members)]
        flagged = any(all(n in note.lower() for n in names) for spot in spots for note in self.notes_on(spot))
        texts = [clean(op["new"]).lower() for op in members if op.get("new")]
        flagged = flagged or any(all(n in row for n in names) and (any(t[:60] in row for t in texts) or (para is not None and para.view({self.pending}).lower()[:40] in row))
                                 for row in self.report)
        return "lost" if not all(available) else "shown" if flagged else "not pointed out"

    def needless(self):
        """The tool's own notes on paragraphs nobody changed: each one costs a person time."""
        touched = {id(self.target(b)[1]) for o in self.truth["ops"] for b in (o["block"], o.get("after")) if b}
        first = next((p for p in self.out.paras if p.story == "document"), None)  # notes about the whole file go here
        rows = any(o["type"] == "row" for o in self.truth["ops"])  # a note about a new row sits on the row above it
        return sum(len(self.notes_on(p)) for p in self.out.paras if id(p) not in touched and p is not first
                   and p.view({self.pending})  # a new paragraph, so somebody did change it
                   and not (rows and any(e.tag == W + "tbl" for e in p.element.iterancestors()) and not any("layout" in n for n in self.notes_on(p))))

    def doubled(self):
        """Comments and new paragraphs that are there more than once, as when two copies both hold them."""
        wanted = Counter((o["person"], clean(o["new"])) for o in self.truth["ops"] if o["type"] in {"comment", "reply"})
        wanted.update((a, t) for a, t, _ in self.current.comments.values())
        found = Counter((a, t) for a, t, _ in self.out.comments.values() if a in self.people)
        new = {clean(o["new"]) for o in self.truth["ops"] if o["type"] == "insert"}
        planted = Counter(clean(o["new"]) for o in self.truth["ops"] if o["type"] == "insert")
        paras = Counter(t for t in (p.view(everything=True) for p in self.out.paras) if t in new)
        return sum((found - wanted).values()) + sum((paras - planted).values())

    # What the words don't show ---------------------------------------------

    def faults(self):
        ours = lambda author: author != self.pending  # noqa: E731
        before, after = self.roots
        known = {n.get(W + "id") for n in before.iter(W + "ins", W + "del")}
        ids = Counter(n.get(W + "id") for n in after.iter(W + "ins", W + "del", W + "rPrChange", W + "pPrChange") if n.get(W + "id") not in known)
        names = [{n.get(W + "name") for n in root.iter(W + "bookmarkStart")} for root in (before, after)]
        return {"restyled": sum(self.shape(p, ours) != self.shape(q, ours) for p in self.current.paras if (q := self.pair.get(id(p))) is not None),
                "unlike the copy": self.unlike(), "inside a field": self.inside_fields(after) - self.inside_fields(before),
                "same id": sum(n - 1 for n in ids.values()), "bookmarks gone": len(names[0] - names[1])}

    def shape(self, para, undo):
        """Each character as it is with the new changes rejected, with its formatting, and the paragraph's style and list."""
        seen = [(c, _look(node.getparent(), undo)) for text, ins, _, node in para.events if ins in {None, self.pending} for c in text if not c.isspace()]
        return _layout(para.element, undo), seen

    def unlike(self):
        """New clauses and edited paragraphs that read as in the person's copy but look different."""
        found = set()
        for op, result in self.rows:
            copy = next((c for c in self.truth["copies"] if c["person"] == op["person"] and c["file"] in self.copies), None)
            if op["type"] not in {"insert", "edit"} or result != "kept" or copy is None or copy["resaved"]:
                continue
            people, others = {op["person"], self.pending}, lambda author: op["person"] not in credited(author) and author != self.pending  # noqa: B023
            theirs = {p.view(everything=True): p for p in self.copies[copy["file"]].paras}
            rows = [p for p in self.out.paras if clean(op["new"]) in p.view(people) and p.view(people) in theirs]
            for para in rows:
                wanted = theirs[para.view(people)]
                # A copy made from a colleague's copy has the colleague's formatting too.
                kept = [[(c, _look(n.getparent(), undo)) for t, ins, gone, n in para.events
                         if (ins is None or credited(ins) & people) and not (gone and credited(gone) & people) for c in t if not c.isspace()]
                        for undo in (others, lambda author: False)]
                want = [(c, _look(n.getparent())) for t, _, gone, n in wanted.events if not gone for c in t if not c.isspace()]
                if want not in kept or _layout(wanted.element) not in (_layout(para.element, others), _layout(para.element)):
                    found.add(id(para))
        return len(found)

    @staticmethod
    def inside_fields(root):
        """New words inside the result of a field Word fills in itself: its next update wipes them."""
        automatic, stack, found = _automatic(root), [], 0
        tags = lambda node: {a.tag for a in node.iterancestors()}  # noqa: E731
        for node in root.iter(W + "fldChar", W + "t"):
            if node.tag == W + "t":
                # A whole field that is itself new is fine.
                found += node in automatic and bool(tags(node) & INS) and not (stack and stack[-1])
            elif node.get(W + "fldCharType") == "begin":
                stack.append(bool(tags(node) & INS))
            elif node.get(W + "fldCharType") == "end" and stack:
                stack.pop()
        return found

    def run(self):
        clashes = {}
        for op in self.truth["ops"]:
            if op.get("clash"):
                clashes.setdefault(op["clash"], []).append(op)
            else:
                self.rows.append((op, self.single(op)))
        for name, members in clashes.items():
            self.clash_rows.append((name, members, self.clash(members)))
        touched = {id(self.target(op["block"])[1]) for op in self.truth["ops"]} | {id(self.target(op.get("after"))[1]) for op in self.truth["ops"]}
        extra = [p for p in self.out.paras if p.authors() - {self.pending} and p.view({self.pending}) and id(p) not in touched]
        return {"changes": dict(Counter(r for _, r in self.rows)), "clashes": dict(Counter(r for *_, r in self.clash_rows)),
                "damaged": len(self.damaged), "invented": len(extra), "needless": self.needless(), "doubled": self.doubled(), "faults": self.faults(),
                "problems": [{"id": o["id"], "type": o["type"], "person": o["person"], "result": r, "new": o.get("new"), "block": o["block"]} for o, r in self.rows
                             if r in {"lost", "wrong name"}]
                + [{"clash": n, "result": r, "types": [m["type"] for m in ms], "block": ms[0]["block"]} for n, ms, r in self.clash_rows if r != "shown"],
                "damaged_text": self.damaged[:20], "invented_text": [p.view({self.pending})[:120] for p in extra[:20]]}


def _document(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return etree.fromstring(archive.read("word/document.xml"))


def score(truth, current_raw, merged_raw, report=None, copies=None):
    """``copies`` (file name -> bytes) lets the score compare how new words look in the merged file and in the person's own."""
    return Score(truth, current_raw, merged_raw, report, copies).run()
