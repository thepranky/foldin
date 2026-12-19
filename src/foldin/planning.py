"""Plan a merge: drop identical changes, and group overlapping changes into collisions."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from fractions import Fraction

from lxml import etree

from foldin.changes import (
    PLAIN,
    SENTENCE_WORDS,
    Collision,
    Edit,
    Format,
    Layout,
    NoteDelete,
    NoteInsert,
    ParaDelete,
    ParaInsert,
    Unplaced,
    _reads,
    apply_edits,
    collision_sides,
    collision_versions,
    joined_names,
    lost_in_clash,
    missing_styles,
    near,
    nearest,
    normalize,
    note_layout,
    para_index,
    piece_of,
    unplaced_change,
)
from foldin.formatting import Setting, appearance, describe
from foldin.reading import W


@dataclass
class InputInfo:
    index: int
    name: str
    author: str
    base_version_id: str | None
    base_label: str
    duplicates: int = 0
    ignored: dict = field(default_factory=dict)


@dataclass
class MergePlan:
    placed: list
    collisions: list
    comments: list
    unplaced: list
    inputs: list = field(default_factory=list)
    # New revision id -> inputs it belongs to, filled in by the writer.
    owners: dict = field(default_factory=dict)
    # Identity of a change -> every input that made it, when several did. It is written once, in all their names.
    shared: dict = field(default_factory=dict)
    # id() of a collision -> the lines of its note, filled in by the writer.
    notes: dict = field(default_factory=dict)

    def made_by(self, item):
        return {item.input} | self.shared.get(_identity(item), set())


# A setting Word writes beside another, for other scripts: the same when it says the same as the setting it goes with.
TWINS = {"bCs": "b", "iCs": "i", "szCs": "sz", "rFonts/hAnsi": "rFonts/ascii", "rFonts/hAnsiTheme": "rFonts/asciiTheme"}


def _tracked_words(source_xml):
    """[(who, words)] that a new clause's copy holds as inserted with tracking, in order."""
    root = etree.fromstring(source_xml)
    return [(mark.get(W + "author"), "".join(mark.itertext())) for mark in root.iter(W + "ins") if mark.getparent().tag != W + "rPr"]


def _looks(settings):
    """Formatting as people see it: bold set for both scripts is the same bold as bold set for one."""
    new = {s.name: s.new for s in settings}
    return tuple((name, value) for name, value in new.items() if not (name in TWINS and new.get(TWINS[name], None) == value))


def _identity(item):
    if isinstance(item, Edit) and item.relink:
        return ("link", item.story, item.para_key, item.start, item.end, item.link)
    if isinstance(item, Edit):
        return ("edit", item.story, item.para_key, item.start, item.end, normalize(item.text)[0])
    if isinstance(item, Format):
        return ("format", item.story, item.para_key, item.start, item.end, _looks(item.settings))
    if isinstance(item, Layout):
        return ("layout", item.story, item.para_key, tuple((s.name, s.new) for s in item.settings))
    if isinstance(item, NoteInsert):
        return ("note", item.story, item.para_key, item.offset, item.note.kind, normalize(item.note.text)[0], note_layout(item.note.xml), item.nth)
    if isinstance(item, NoteDelete):
        return ("no note", item.note_story)
    if isinstance(item, ParaDelete):
        return ("delete", item.story, item.para_key)
    return ("insert", item.story, item.after_key, item.kind, item.before, item.depth, item.wrapped, normalize(item.text)[0], item.cells, item.nth)


def _tell_apart(changesets):
    """Number the new lines that read alike, so that only lines that are the same one count as made by several people.

    A long clause is the same one wherever it stands among the new ones, as long
    as the clauses it shares keep their order: the same clauses in another order
    are another proposal. A short line, such as "[Reserved]", is the same one only
    under the same new line, or when it carries the same person's name.
    """
    kept = {}  # what it says and where -> [(number, author, the line above, its place among the gap's lines)]
    places = {}  # gap -> the places its lines have, which order them as everybody put them
    for changes in changesets:
        used, above, reached = set(), {}, {}
        for position, item in enumerate(changes.edits):
            if not isinstance(item, ParaInsert):
                continue
            same = _identity(replace(item, nth=0))
            gap = (item.story, item.after_key, item.before, item.depth)
            over, last = above.get(gap), reached.get(gap, -1)
            rows = kept.setdefault(same, [])
            long = item.kind != "para" or len(item.text.split()) >= SENTENCE_WORDS
            found = next(((n, rank) for n, who, under, rank in rows
                          if (same, n) not in used and (long and rank > last or who == item.author or under == over)), None)
            if found is None:
                # A line only this person has goes after the last line they share and before the next one.
                taken = places.setdefault(gap, [])
                later = min((p for p in taken if p > last), default=None)
                # Exactly: halved some fifty times, a float can no longer tell two places apart.
                place = Fraction(last + later, 2) if later is not None else max(taken, default=last) + 1
                taken.append(place)
                found = (len(rows), place)
                rows.append((found[0], item.author, over, place))
            nth, rank = found
            used.add((same, nth))
            above[gap] = (*same, nth)
            reached[gap] = max(last, rank)
            changes.edits[position] = replace(item, nth=nth, place=rank)


def _moved_to(changes, para):
    """Where a copy puts a clause it took out of ``para``: the new clause that says the same, or nearly, and isn't beside the old place."""
    plain = normalize(para.text)[0]
    rows = [i for i in changes if isinstance(i, ParaInsert) and i.kind == "para" and i.story == para.story]
    if plain and (same := next((i for i in rows if len(i.text) < 2 * len(para.text) + 9 and _reads(i.text)[0] == plain), None)):
        return same
    found = nearest(para.text, [(i.text, i) for i in rows if para_index(i.after_key) not in {para.index, para.index - 1}])
    return found[1] if found else None


def _moved_word_for_word(changes, para):
    """The new clause in a copy that says exactly what ``para`` said, away from where it was: a short clause moved."""
    plain = normalize(para.text)[0]
    return next((i for i in changes if isinstance(i, ParaInsert) and i.kind == "para" and i.story == para.story and
                 plain and _reads(i.text)[0] == plain and para_index(i.after_key) not in {para.index, para.index - 1}), None)


def _row_moved_to(changes, row, text):
    """Where a copy puts a table row it took out: a new row with the same cells, or with the same name in its first
    cell (moved and repriced), or with all but one of three or more cells the same."""
    rows = [(i, normalize(i.text)[0]) for i in changes if isinstance(i, ParaInsert) and i.kind == "row" and i.after_key != row]
    same = next((i for i, words in rows if words == text), None)
    if same is not None:
        return same
    # Or moved with its whole table, or into a new one: its cells in a row of a table put in.
    tables = [i for i in changes if isinstance(i, ParaInsert) and i.kind == "table"]
    inside = next((i for i in tables if f" | {text} | " in f" | {normalize(i.text)[0]} | "), None)
    if inside is not None:
        return inside
    cells = text.split(" | ")

    def alike(words):
        theirs = words.split(" | ")
        if len(theirs) != len(cells) or len(cells) < 2:
            return False
        differ = sum(a != b for a, b in zip(cells, theirs))
        return cells[0].strip() and cells[0] == theirs[0] or len(cells) >= 3 and differ <= 1

    return next((i for i, words in rows if alike(words)), None)


def _moves(item, people, by_input, paras):
    """Whether a clause several people took out was moved, by somebody at least."""
    words = len(paras[item.para_key].text.split())
    if words >= SENTENCE_WORDS:
        return True
    # A one-word label counts as moved only when two people at least put it somewhere: taking it out is no move.
    moved = sum(1 for m in people if _moved_word_for_word(by_input[m.input].edits, paras[m.para_key]))
    return moved >= (1 if words > 1 else 2)


def _split_moves(placed, changesets, shared_by, paras):
    """One clause or row taken out by several people who don't agree where it goes, if anywhere:
    (what is left of ``placed``, the clashes, what to report)."""
    by_input = {c.input: c for c in changesets}
    rest, found, told = [], [], []
    for item in placed:
        if isinstance(item, ParaDelete) and item.row and item.row == item.para_key:
            rest.append(item)
            # A row: the same words in each cell, put back somewhere else or not at all.
            people = shared_by(item)
            if len(people) < 2:
                continue
            keys = [e.para_key for e in by_input[item.input].edits if isinstance(e, ParaDelete) and e.row == item.row]
            text = normalize(" | ".join(paras[k].text for k in keys))[0]
            moved = {m: _row_moved_to(by_input[m.input].edits, item.row, text) for m in people}
            if len({(to.after_key, to.before) if to else None for to in moved.values()}) > 1 and any(moved.values()):
                names = [m.author for m in people]
                for m in people:
                    others = joined_names([n for n in names if n != m.author])
                    told.append(Unplaced(m.input, m.author, m.story, item.row, text, f"Row {'moved' if moved[m] else 'deleted'} by {m.author}",
                                         f"{others} put this row somewhere else or took it out: keep it in one place"))
            continue
        people = shared_by(item) if isinstance(item, ParaDelete) and not item.row else [item]
        # Short lines, such as "[Reserved]", come and go without being moved, unless somebody put the same words back elsewhere.
        moves = len(people) > 1 and _moves(item, people, by_input, paras)
        places = {(to.after_key, to.before, to.depth) if (to := _moved_to(by_input[m.input].edits, paras[m.para_key])) is not None else None for m in people} if moves else {None}
        if len(places) > 1:
            found.append(Collision(item.story, item.para_key, 0, len(paras[item.para_key].text), sorted(people, key=lambda m: m.input), False,
                                   tuple(dict.fromkeys(m.author for m in people))))
        else:
            rest.append(item)
    return rest, found, told


def _overlap(text, a, b):
    (sa, ea, ta), (sb, eb, tb) = a, b
    same_point = sa == ea == sb == eb  # two insertions at one place: a clash only when they differ
    if not same_point and (ea <= sb and near(text, ea, sb) or eb <= sa and near(text, eb, sa)):
        return True
    if sa == ea and sb == eb:
        return sa == sb and ta != tb
    if sa == ea:
        return sb < sa < eb
    if sb == eb:
        return sa < sb < ea
    return sa < eb and sb < ea


class _Groups:
    def __init__(self, size):
        self.parent = list(range(size))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i, j):
        self.parent[self.find(i)] = self.find(j)


SENTENCE_END = re.compile(r"[.!?;:]\s+")


def _sentences(text, start, end):
    """Indexes of the sentences of ``text`` that [start, end) touches."""
    boundaries = [m.end() for m in SENTENCE_END.finditer(text)]
    first = bisect_right(boundaries, start)
    last = bisect_right(boundaries, max(start, end - 1))
    return set(range(first, last + 1))


def _merge_by_sentence(placed, collisions, paras, span):
    """Join collisions in the same sentence, and absorb other changes inside a collision.

    A rewrite of one sentence by two people often splits into several word-level
    overlaps. Accepting one person's version must leave a clean sentence, so
    those become one collision covering every change between them.
    """
    collisions = list(collisions)
    placed = list(placed)
    changed = True
    while changed:
        changed = False
        for i, a in enumerate(collisions):
            text = paras[a.para_key].text
            for j in range(i + 1, len(collisions)):
                b = collisions[j]
                if (a.story, a.para_key) != (b.story, b.para_key):
                    continue
                if _sentences(text, a.start, a.end) & _sentences(text, b.start, b.end):
                    collisions[i] = Collision(a.story, a.para_key, min(a.start, b.start), max(a.end, b.end),
                                              sorted(a.members + b.members, key=lambda m: m.input),
                                              a.against_current or b.against_current)
                    del collisions[j]
                    changed = True
                    break
            if changed:
                break
        for i, collision in enumerate(collisions):
            inside = [item for item in placed if (item.story, item.para_key) == (collision.story, collision.para_key)
                      and _overlap(paras[collision.para_key].text, span(item)[:2] + (None,), (collision.start, collision.end, None))]
            if inside:
                spans = [span(item) for item in inside]
                collisions[i] = Collision(collision.story, collision.para_key, min([collision.start] + [s[0] for s in spans]),
                                          max([collision.end] + [s[1] for s in spans]),
                                          sorted(collision.members + inside, key=lambda m: m.input), collision.against_current)
                placed = [item for item in placed if item not in inside]
                changed = True
                break
    return placed, collisions


def _without(item, start, end, other):
    """What is left of a formatting change outside [start, end), and inside it the settings ``other`` doesn't make."""
    have = {(s.name, s.new) for s in other.settings}
    inside = tuple(s for s in item.settings if (s.name, s.new) not in have)
    rows = [(item.start, min(item.end, start), item.settings), (max(item.start, start), min(item.end, end), inside), (max(item.start, end), item.end, item.settings)]
    return [replace(item, start=a, end=b, settings=settings) for a, b, settings in rows if a < b and settings]


def _settle_looks(items):
    """(formatting and layout changes to write, those to report instead).

    Word records one formatting change per run and one layout change per
    paragraph, under one name. When two people change the same words or the
    same paragraph, the part they agree on goes in once. If they disagree,
    neither goes in: both are reported. If they change different settings, the
    second is reported, since it can't carry its own name.
    """
    kept, reported = [], []
    for item in items:
        queue, clash = [item], False
        for other in [k for k in kept if type(k) is type(item) and k.para_key == item.para_key]:
            if other.input == item.input:
                # One person's neighbouring changes can meet where the words between them changed since.
                queue = [left for q in queue for left in _without(q, other.start, other.end, q)]
                continue
            wanted = {s.name: s.new for s in other.settings}
            touching = [q for q in queue if isinstance(item, Layout) or q.start < other.end and other.start < q.end]
            if touching and any(wanted.get(s.name, s.new) != s.new for s in item.settings):
                kept.remove(other)
                reported.append(other)
                clash = True
            elif isinstance(item, Layout):
                queue = [replace(q, settings=left) for q in queue if (left := tuple(s for s in q.settings if s.name not in wanted))]
            else:
                queue = [left for q in queue for left in (_without(q, other.start, other.end, other) if q in touching else [q])]
        if clash:
            reported.append(item)
            continue
        for piece in queue:
            taken = any(type(k) is type(piece) and k.para_key == piece.para_key
                        and (isinstance(piece, Layout) or k.start < piece.end and piece.start < k.end) for k in kept)
            (reported if taken else kept).append(piece)
    return kept, reported


def _settle_links(links, placed, collisions, span):
    """(link changes to write, those to report): a link's new address can't share its words with anyone else's change."""
    kept, reported = [], []
    for item in links:
        here = [span(o)[:2] for o in [*placed, *collisions] if not isinstance(o, ParaInsert) and o.para_key == item.para_key]
        rivals = [o for o in links if o is not item and o.para_key == item.para_key and o.start < item.end and item.start < o.end]
        blocked = rivals or any(a < item.end and item.start < b or a == b and item.start < a < item.end for a, b in here)
        (reported if blocked else kept).append(item)
    return kept, reported


def _drop_looks_in_clashes(collisions):
    """Clashing words go in without their links and footnotes. Report the ones that go missing."""
    out, lost = [], []
    for collision in collisions:
        members = []
        for m in collision.members:
            lost.extend(lost_in_clash(m))
            members.append(replace(m, **PLAIN) if isinstance(m, Edit) else m)
        out.append(replace(collision, members=members))
    return out, lost


def differences(first, second):
    """What ``second`` has that ``first`` lacks, where both make the same change to the words: looks, links, notes and numbering."""
    def say(kind, detail=""):
        out.append(Unplaced(second.input, second.author, second.story, getattr(second, "para_key", None) or getattr(second, "after_key", None),
                            second.text, f"{kind} by {second.author}", detail))

    out = []
    if isinstance(first, Edit) and not first.relink:
        a, b = ({s.name: s.new for s in item.settings} for item in (first, second))
        changed = [Setting(n, a.get(n, ""), b.get(n, "")) for n in sorted(a.keys() | b.keys()) if a.get(n, "") != b.get(n, "")]
        if changed:
            say("Formatting change", describe(changed))
        if first.link != second.link:
            say("Link change", "#".join(x for x in second.link or () if x) or "link removed")
    elif isinstance(first, ParaInsert):
        (looks, links, layout, numbers), (others, linked, laid, numbered) = appearance(first), appearance(second)
        changed = {n: Setting(n, dict(a).get(n, ""), dict(b).get(n, "")) for a, b in zip(looks, others) if a != b
                   for n, _ in sorted(set(a) ^ set(b))}
        if changed:
            say("Formatting change", describe(changed.values()))
        if links != linked and (len(links) == len(linked) or {*links} != {*linked}):  # letter by letter only for the same words
            say("Link change", ", ".join(dict.fromkeys(x for x in linked if x)) or "link removed")
        if numbers != numbered:
            say("Numbering change")
        if layout != laid:
            say("Paragraph layout change")
    else:
        return out
    def seen(note):
        note = note[1] if isinstance(note, tuple) else note
        return note, normalize(note.text)[0], note_layout(note.xml) if getattr(note, "xml", None) else None

    mine = [seen(n)[1:] for n in first.notes]
    places = _note_places(first) if isinstance(first, ParaInsert) else None
    theirs = _note_places(second) if places is not None else None
    if places is not None:  # where each note is in the first copy, by its words: notes may have swapped places
        where_first = {}
        for k, (_, words, _) in enumerate(map(seen, first.notes)):
            if k < len(places):
                where_first.setdefault(words, []).append(places[k])
    for k, (note, words, shape) in enumerate(map(seen, second.notes)):
        how, detail = None, ""
        if (words, shape) not in mine:
            # The same words in a table laid out otherwise is another note too: 100 under Price is not 100 under Limit.
            how = f"New {note.kind}" if words not in [w for w, _ in mine] else f"{note.kind.capitalize()} layout change"
        elif theirs is not None and k < len(theirs) and theirs[k] not in where_first.get(words, places):
            # The same note on other words of the same clause.
            how, detail = f"{note.kind.capitalize()} place change", f'after "{theirs[k][-40:]}"'
        if how:
            out.append(Unplaced(second.input, second.author, second.story, getattr(second, "para_key", None) or getattr(second, "after_key", None),
                                note.text, f"{how} by {second.author}", detail))
    if isinstance(first, Edit) and not first.relink:
        # The same new words with their notes elsewhere in them, or of another kind: say which.
        def where(item):
            return [(at, note.kind, normalize(note.text)[0]) for at, note in item.notes if not isinstance(note, str)]
        ours, others = where(first), where(second)
        for (at, kind, words), (_, note) in zip(others, second.notes):
            if (at, kind, words) in ours:
                ours.remove((at, kind, words))
            elif any(w == words for _, _, w in ours):
                out.append(Unplaced(second.input, second.author, second.story, second.para_key, note.text, f"Note change by {second.author}",
                                    f'a {kind} after "{second.text[:at][-40:]}"'))
        for at, kind, words in ours:
            if not any(w == words for _, _, w in others):
                out.append(Unplaced(second.input, second.author, second.story, second.para_key, words,
                                    f"{kind.capitalize()} left out by {second.author}", "the same new words came in another copy with this note"))
    if isinstance(first, ParaInsert):
        # A note the other copy of the clause has and this one doesn't: whoever left it out has a say too.
        theirs = [seen(n)[1:] for n in second.notes]
        for note, words, shape in map(seen, first.notes):
            if (words, shape) in theirs:
                theirs.remove((words, shape))
            elif words not in [w for w, _ in theirs]:
                out.append(Unplaced(second.input, second.author, second.story, getattr(second, "para_key", None) or getattr(second, "after_key", None),
                                    note.text, f"{note.kind.capitalize()} left out by {second.author}",
                                    "the same new clause came in another copy with this note"))
    return out


def _note_places(item):
    """The words before each footnote or endnote mark of a new clause, in order."""
    from lxml import etree

    try:
        element = etree.fromstring(item.source_xml)
    except (TypeError, ValueError, etree.XMLSyntaxError):
        return []
    out, text = [], ""
    for node in element.iter(W + "t", W + "tab", W + "footnoteReference", W + "endnoteReference"):
        if node.tag == W + "t":
            text += node.text or ""
        elif node.tag == W + "tab":
            text += "\t"
        else:
            out.append(normalize(text)[0])
    return out


def _with_shared(collision, twins, text):
    """A clash with everything each person in it changed.

    An edit two people made is planned once, under the first person's name. If
    the second person's wording differs elsewhere in the clash, their version
    needs that edit too, or it would be quoted wrongly. People who want the
    same wording are shown as one side, in both names.
    """
    members = collision.members + [t for m in collision.members for t in twins.get(_identity(m), []) if t is not m]
    sides, lost = {}, []  # wording -> (whose it is, the changes that make it, the inputs that chose it)
    for theirs in collision_sides(replace(collision, members=members)):
        ((author, wording),) = collision_versions(replace(collision, members=theirs), text)
        people, shown, inputs = sides.setdefault(wording, ([], theirs, set()))
        people.append(author)
        inputs.add(theirs[0].input)
        for item in theirs if shown is not theirs else ():
            same = next((m for m in shown if _identity(m) == _identity(item)), None)
            lost.extend(differences(same, item) if same is not None else ())
    out = [replace(m, author=joined_names(people)) for people, theirs, _ in sides.values() for m in theirs]
    names = [who for people, _, _ in sides.values() for who in people]
    owners = tuple(((theirs[0].input, joined_names(people)), tuple(sorted(inputs))) for people, theirs, inputs in sides.values())
    return replace(collision, members=sorted(out, key=lambda m: m.input), people=tuple(dict.fromkeys(names)),
                   inputs=tuple(sorted({m.input for m in members})), owners=owners), lost


def _keep_rows(changesets, depth_of):
    """One person deletes a table row and another changes or adds to a cell in it: the row stays, and its deletion is reported.

    Word takes a row out whole, so a deletion beside the new cell would take the new words with it.
    Where both delete, and one row holds the other, the inner deletion is reported.
    """
    def works_in(item, cells):
        if isinstance(item, Edit):
            return item.para_key in cells
        if not isinstance(item, ParaInsert) or item.after_key not in cells:
            return False
        # How many tables the row itself is in: its cells may hold more.
        return item.depth - (item.kind == "row") >= min(map(depth_of, cells))

    everything = lambda changes: [*changes.edits, *(m for c in changes.collisions for m in c.members)]  # noqa: E731

    def rows_of(changes):
        rows = {}
        for item in everything(changes):
            if isinstance(item, ParaDelete) and item.row:
                rows.setdefault(item.row, []).append(item)
        return rows.values()

    def worked_in(cells, others):
        return any(works_in(e, cells) for other in others for e in everything(other))

    def inside(cells, others):
        return any(cells < {i.para_key for i in items} for other in others for items in rows_of(other))

    for stays in (worked_in, inside):
        for changes in changesets:
            others = [other for other in changesets if other is not changes]
            for items in rows_of(changes):
                if stays({i.para_key for i in items}, others):
                    changes.edits[:] = [e for e in changes.edits if e not in items]
                    changes.collisions[:] = [c for c in changes.collisions if not any(m in items for m in c.members)]
                    yield sorted(items, key=lambda i: para_index(i.para_key))


def _same_spot(changesets, paras):
    """Move new clauses to where a colleague added theirs, when only clauses their own author deleted lie between.

    Somebody who writes a clause and deletes the next one has put it after the
    clause before, or after the deleted one: the two can't be told apart.
    """
    order = list(paras.values())
    previous = {b.key: a.key for a, b in zip(order, order[1:]) if a.story == b.story and not a.in_table and not b.in_table}
    plain = lambda e: isinstance(e, ParaInsert) and e.kind != "row" and not e.before and not e.depth and e.after_key  # noqa: E731
    for changes in changesets:
        gone = {e.para_key for e in changes.edits if isinstance(e, ParaDelete) and not e.row}
        spots = {e.after_key for other in changesets if other is not changes for e in other.edits if plain(e)}
        for position, item in enumerate(changes.edits):
            if not plain(item) or item.after_key in spots:
                continue
            key = item.after_key
            while key in gone and key not in spots and key in previous:
                key = previous[key]
            if key in spots:
                changes.edits[position] = replace(item, after_key=key)


def _once(comments, inputs, current=None):
    """A copy made from a colleague's copy holds their comments too: keep each comment once. Replies to two comments
    alike in the current version, by the same person and saying the same, are told apart by which of them they answer."""
    alike = Counter((c.author, normalize(c.text)[0]) for c in getattr(current, "comments", ()))
    out, kept = [], {}
    for index in dict.fromkeys(c.input for c in comments):
        here = {}
        for comment in [c for c in comments if c.input == index]:
            key = (comment.story, comment.para_key, comment.start, comment.end, comment.ends_in, comment.new_words, comment.words_after, comment.ref.author,
                   normalize(comment.ref.text)[0],
                   comment.parent_key, comment.parent_para if alike[comment.parent_key] > 1 else None)
            here[key] = here.get(key, 0) + 1
            if here[key] > kept.get(key, 0):
                kept[key] = here[key]
                out.append(comment)
            else:
                inputs[index].duplicates += 1
    return out


def plan(current, changesets, inputs) -> MergePlan:
    order = {name: position for position, name in enumerate(current.stories)}
    paras = {p.key: p for story in current.stories.values() for p in story.paras}
    _same_spot(changesets, paras)
    _tell_apart(sorted(changesets, key=lambda c: c.input))
    depth_of = lambda key: sum(1 for a in paras[key].element(current.stories[paras[key].story]).iterancestors() if a.tag == W + "tbl")  # noqa: E731
    kept_rows = list(_keep_rows(changesets, depth_of))
    edits, collisions, comments, unplaced, others, links, seen, shared, twins, kept = [], [], [], [], [], [], {}, {}, {}, {}
    unclear = {key: changes.input for changes in changesets for key in changes.unclear}
    for changes in sorted(changesets, key=lambda c: c.input):
        author = inputs[changes.input].author
        inputs[changes.input].duplicates += changes.duplicates
        for item in [*changes.edits, *changes.others]:
            if isinstance(item, (Edit, ParaDelete)) and unclear.get(item.para_key, changes.input) != changes.input:
                # Another copy changed clauses that read like this one beside it, and which of them it changed is a guess.
                unplaced.append(Unplaced(changes.input, author, item.story, item.para_key, item.text if isinstance(item, Edit) else paras[item.para_key].text,
                                         f"Change by {author}", "the clause reads like others nearby, so where it is now is unclear"))
                continue
            identity = _identity(item)
            if identity in seen and seen[identity] != changes.input:
                inputs[changes.input].duplicates += 1
                shared.setdefault(identity, set()).add(changes.input)
                first = kept[identity]
                more = tuple(x for x in item.settings if x.name not in {y.name for y in first.settings}) if isinstance(item, Format) else ()
                if more:
                    # Word may write bold for both scripts or for one: keep all that either says, whoever came first.
                    others[next(n for n, o in enumerate(others) if o is first)] = kept[identity] = replace(first, settings=first.settings + more)
                twins.setdefault(identity, []).append(item)
                continue
            seen[identity], kept[identity] = changes.input, item
            (others if not isinstance(item, (Edit, ParaInsert, ParaDelete)) else links if isinstance(item, Edit) and item.relink else edits).append(item)
        collisions.extend(changes.collisions)
        comments.extend(changes.comments)
        unplaced.extend(changes.unplaced)
        unplaced.extend(Unplaced(u.input, author, u.story, u.para_key, u.wording, u.description, u.detail) for u in changes.unsupported)

    # A new clause in a style the current version doesn't have goes in without it, and says so.
    for item in edits:
        if isinstance(item, ParaInsert):
            for name in missing_styles(item, current):
                unplaced.append(Unplaced(item.input, item.author, item.story, item.after_key, item.text, f"Formatting change by {item.author}",
                                         f'the current version has no style "{name}"'))
    for items in kept_rows:
        first = items[0]
        unplaced.append(Unplaced(first.input, first.author, first.story, first.row, " | ".join(paras[i.para_key].text for i in items), "deleted"))

    def together(item):
        """A change several people made, in all their names: rejecting one person's changes must not take out a colleague's."""
        twin_items = twins.get(_identity(item), [])
        others = [t.author for t in twin_items]
        out = replace(item, author=joined_names([item.author, *others]))
        if isinstance(item, ParaInsert) and twin_items and all(_tracked_words(t.source_xml) == _tracked_words(item.source_xml) for t in twin_items):
            out = replace(out, marks_agree=bool(_tracked_words(item.source_xml)))
        if others and getattr(item, "struck", ()):  # each part that one person struck out, in the others' names too
            out = replace(out, struck=tuple((size, joined_names([who, *others]), when) for size, who, when in item.struck))
        return out

    # Nodes: plain edits and paragraph deletions, plus collisions already found against the current version.
    # A copy that is itself a combined draft holds both sides of a clash.
    def rivals(a, b):
        return isinstance(a, (Edit, ParaDelete)) and isinstance(b, (Edit, ParaDelete)) and a.author != b.author and span(a)[0] < span(b)[1] and span(b)[0] < span(a)[1]

    nodes = [item for item in edits if not isinstance(item, ParaInsert)] + collisions

    def span(node):
        if isinstance(node, Collision):
            return node.start, node.end, None
        if isinstance(node, ParaDelete):
            return 0, len(paras[node.para_key].text), None
        return node.start, node.end, node.text

    def inputs_of(node):
        return {m.input for m in node.members} if isinstance(node, Collision) else {node.input}

    groups = _Groups(len(nodes))
    by_para = {}
    for position, node in enumerate(nodes):
        by_para.setdefault((node.story, node.para_key), []).append(position)
    for members in by_para.values():
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                na, nb = nodes[a], nodes[b]
                linked = isinstance(na, Collision) or isinstance(nb, Collision) or inputs_of(na) != inputs_of(nb) or rivals(na, nb)
                if linked and _overlap(paras[na.para_key].text, span(na), span(nb)):
                    groups.join(a, b)
    grouped = {}
    for position in range(len(nodes)):
        grouped.setdefault(groups.find(position), []).append(nodes[position])
    placed, found = [], []
    for members in grouped.values():
        if len(members) == 1 and not isinstance(members[0], Collision):
            placed.append(members[0])
            continue
        flat = []
        for node in members:
            flat.extend(node.members if isinstance(node, Collision) else [node])
        spans = [span(node) for node in members]
        found.append(Collision(members[0].story, members[0].para_key, min(s[0] for s in spans), max(s[1] for s in spans),
                               sorted(flat, key=lambda m: m.input),
                               any(isinstance(n, Collision) and n.against_current for n in members)))

    placed, found = _merge_by_sentence(placed, found, paras, span)
    shown = [_with_shared(c, twins, paras[c.para_key].text) for c in found]
    found = [c for c, _ in shown]
    unplaced.extend(u for _, rows in shown for u in rows)

    inserts = {}
    for item in edits:
        if isinstance(item, ParaInsert):
            inserts.setdefault((item.story, item.after_key, item.kind == "row", item.before, item.depth), []).append(item)
    for (story, after, *_), items in inserts.items():
        said = [i for i in items if i.text.strip()]  # a blank line clashes with nothing
        whose = {i: frozenset([i.input, *(t.input for t in twins.get(_identity(i), []))]) for i in said}
        # A line that everybody here added competes with nothing either.
        apart = [who for who in whose.values() if who != frozenset().union(*whose.values())]
        beside = any(i.beside for i in said)  # the current version added other wording here
        if len(frozenset().union(*apart)) > 1 or any(i.noted for i in said) and len({i.author for i in said}) > 1 or beside:
            people = tuple(dict.fromkeys(who for i in items if i.text.strip() for who in [i.author, *(t.author for t in twins.get(_identity(i), []))]))
            found.append(Collision(story, after, 0, 0, sorted(map(together, items), key=lambda m: m.input), beside, people))
        else:
            placed.extend(items)
        unplaced.extend(u for i in items for t in twins.get(_identity(i), []) for u in differences(i, t))
    unplaced.extend(u for i in placed if isinstance(i, Edit) for t in twins.get(_identity(i), []) for u in differences(i, t))

    found, lost = _drop_looks_in_clashes(found)
    unplaced.extend(lost)
    links, reported = _settle_links(links, placed, found, span)
    placed.extend(links)
    looks, unsettled = _settle_looks([item for item in others if isinstance(item, (Format, Layout))])
    # Formatting on words that somebody replaced would go out with them.
    replaced = [e for e in [*placed, *(m for c in found for m in c.members)] if isinstance(e, Edit) and not e.relink and e.start < e.end]
    gone = [k for k in looks if isinstance(k, Format) and any(
        e.para_key == k.para_key and e.input != k.input and e.start <= k.start and k.end <= e.end for e in replaced)]
    unsettled = [*unsettled, *gone]
    placed.extend(k for k in looks if k not in gone)
    touched = {(i.story, i.input) for i in placed if i.story.startswith(("footnote", "endnote"))}
    touched |= {(c.story, m.input) for c in found for m in c.members if c.story.startswith(("footnote", "endnote"))}
    dropped = [e for e in [*placed, *(m for c in found for m in c.members)] if isinstance(e, ParaDelete)]
    # A clause taken out takes its notes with it, so somebody else's change inside one of them needs a person.
    holder = {f"{r.kind}:{r.id}": p.key for p in paras.values() for r in p.notes}
    takers = {}
    for e in dropped:
        takers.setdefault(e.para_key, set()).update({e.input, *shared.get(_identity(e), ())})
    for e in [e for e in placed if isinstance(e, (Edit, ParaInsert, Format, Layout)) and not getattr(e, "relink", False)]:
        whose = takers.get(holder.get(e.story))
        if whose and e.input not in whose:
            placed.remove(e)
            key = getattr(e, "para_key", None) or e.after_key
            wording = (e.wording if isinstance(e, (Format, Layout)) else e.text if isinstance(e, ParaInsert)
                       else apply_edits(paras[key].text, [e]) if key in paras else e.text)
            kind = e.story.split(":")[0]
            unplaced.append(Unplaced(e.input, e.author, e.story, key, wording, f"Change to a {kind} by {e.author}",
                                     f"the clause with this {kind} was deleted"))
    # A clause another person split in two, or joined to the next: the words they take out of it stand in a paragraph
    # they put in. What is anchored in those words has no place yet: their new paragraph is only there once written.
    def moved_out(key, start, end, who):
        for e in placed:
            if not isinstance(e, Edit) or e.relink or len(e.text.split()) > 1 or e.para_key != key or e.input == who or key not in paras:
                continue
            # A point at the very end, after the last words taken out, is in them too.
            if (e.start < start < e.end or start == e.end == len(paras[key].text)) if start == end else (e.start <= start and end <= e.end):
                words = normalize(paras[key].text[e.start:e.end])[0].strip()
                # The words cut off, perhaps reworded where the clause was cut, in the new paragraphs of the same person.
                new = " ".join(normalize(i.text)[0] for i in placed if isinstance(i, ParaInsert) and i.input == e.input)
                if words and new and piece_of(words, new):
                    return e.author
        # Or the whole clause taken out, and its words typed into the one beside it.
        words = normalize(paras[key].text)[0].strip() if key in paras else ""
        for e in placed:
            if isinstance(e, ParaDelete) and e.para_key == key and e.input != who and words and any(
                    isinstance(i, Edit) and i.input == e.input and i.para_key != key and words in normalize(i.text)[0] for i in placed):
                return e.author
        return None

    for comment in list(comments):
        if comment.start < comment.end and (by := moved_out(comment.para_key, comment.start, comment.end, comment.input)):
            comments.remove(comment)
            unplaced.append(Unplaced(comment.input, comment.ref.author, comment.story, comment.para_key, comment.ref.text,
                                     f"Comment by {comment.ref.author}", f"{by} moved the words it is on to a new paragraph"))
    for item in others:
        if isinstance(item, NoteInsert) and (by := moved_out(item.para_key, item.offset, item.offset, item.input)):
            reported.append(item)
        elif isinstance(item, NoteInsert):
            # A footnote can't go in a clause that somebody else takes out.
            (reported if any(e.para_key == item.para_key and e.input != item.input for e in dropped) else placed).append(item)
        elif isinstance(item, NoteDelete):
            # Somebody else changed the note's words, so taking it out needs a person.
            (reported if any(story == item.note_story and who != item.input for story, who in touched) else placed).append(item)
    unplaced.extend(unplaced_change(item) for item in [*reported, *unsettled])
    # Two copies that both hold somebody's change report it once.
    told = {}
    for u in unplaced:
        told.setdefault((u.author, u.story, u.para_key, u.wording, u.reason, u.detail), u.input)
    unplaced = [u for u in unplaced if told[u.author, u.story, u.para_key, u.wording, u.reason, u.detail] == u.input]

    def place_key(item):
        if isinstance(item, ParaInsert):
            return (order.get(item.story, 99), para_index(item.after_key) + 0.5, item.place, item.input)
        start = getattr(item, "start", getattr(item, "offset", 0))
        return (order.get(item.story, 99), para_index(item.para_key), start, item.input)

    placed, split, moves = _split_moves(placed, changesets, lambda item: [item, *twins.get(_identity(item), [])], paras)
    found.extend(split)
    unplaced.extend(moves)
    placed = [together(item) for item in placed]
    placed.sort(key=place_key)
    found.sort(key=lambda c: (order.get(c.story, 99), para_index(c.para_key), c.start))
    return MergePlan(placed=placed, collisions=found, comments=_once(comments, inputs, current), unplaced=unplaced, inputs=inputs, shared=shared)
