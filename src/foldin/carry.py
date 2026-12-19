"""Carry a copy's changes from the version it was reviewed on to the current version.

Changes to text that is unchanged since are moved to their new offsets.
Changes to text that has changed since become collisions against the current
version: the current text stays, and the copy's change goes in as a tracked
change with a bubble. Changes to paragraphs removed since are unplaced.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace

from lxml import etree

from foldin.changes import (
    PLAIN,
    WORD,
    ChangeSet,
    Collision,
    Edit,
    Format,
    Layout,
    NewComment,
    NoteDelete,
    NoteInsert,
    Pairing,
    ParaDelete,
    ParaInsert,
    Unplaced,
    Unsupported,
    _details_of,
    _Looks,
    apply_edits,
    char_opcodes,
    layout,
    lost_in_clash,
    near,
    nearest,
    normalize,
    pair_stories,
    para_index,
    piece_of,
    to_raw,
    unplaced_change,
)
from foldin.formatting import describe
from foldin.reading import DELETIONS, W

SENTENCE_END = re.compile(r"[.!?;:]\s+")


def _collides(text, start, end, region_start, region_end):
    """Does an edit touch text that changed since, or sit in the same phrase as a change?"""
    if end <= region_start and near(text, end, region_start) or region_end <= start and near(text, region_end, start):
        return True
    if start == end:
        return region_start < start < region_end or region_start == region_end == start
    if region_start == region_end:
        return start < region_start < end
    return start < region_end and region_start < end


def _paras_of(block):
    return getattr(block, "paras", None) or ([] if hasattr(block, "paras") else [block])


def _before_review(para, index):
    """For a paragraph with tracked changes waiting for review: what a span of its normalized text read before them."""
    if para.text == para.original:
        return None

    def read(start, end):
        raw_start, raw_end = to_raw(index, len(para.text), start), to_raw(index, len(para.text), end)
        out = []
        for at in range(raw_start, raw_end + (raw_end == len(para.text))):
            out += [d.text for d in para.deleted if d.offset == at]
            if at < raw_end and not para.in_revision[at]:
                out.append(para.text[at])
        return " ".join(normalize("".join(out))[0].split())
    return read


def _map(base, current):
    """Old paragraph key -> Pairing (current as base side), and old key -> nearest current key at or before it,
    and old story name -> current story name (Word renumbers notes), and what was added since: (story, key of the paragraph before that both have) -> paragraphs, rows and tables."""
    from foldin.structure import line_up

    pairings, before, names, added = {}, {}, {}, {}
    for current_name, name in pair_stories(current, base, by_section=False):
        if current_name is None or name is None:
            continue
        names[name] = current_name
        current_story, old_story = current.stories[current_name], base.stories[name]
        new, shared = [], set()
        for step in line_up(current_story, old_story):
            now, old = step.base, step.copy
            if step.action in {"delete", "row_delete", "table_delete"}:
                new.append(now)
            if step.action == "pair":
                shared.add(now.index)
                nb, ib = normalize(now.text)
                nc, ic = normalize(old.text)
                pairings[old.key] = Pairing(now, old, nb, ib, nc, ic, char_opcodes(nb, nc, _before_review(now, ib)), step.doubtful)
                before[old.key] = now.key
            elif step.action == "insert":
                before[old.key] = now.key if now is not None else None
            elif step.action in {"row_insert", "table_insert"}:
                before.update({para.key: now.key if now is not None else None for para in old.paras})
        _prefer_struck(current_story, old_story, pairings, before, new, shared)
        for block in sorted((b for b in new if _paras_of(b)), key=lambda b: _paras_of(b)[0].index):
            last = max((i for i in shared if i < _paras_of(block)[0].index), default=None)
            added.setdefault((current_name, current_story.paras[last].key if last is not None else None), []).append(block)
    return pairings, before, names, added


def _prefer_struck(story, old_story, pairings, before, new, shared):
    """With clauses struck out with tracking and put in elsewhere (moves still open), the line-up can pair a clause with
    the copy put in, or with a clause like it, while the paragraph it is pairs with nothing. Pair each such clause with
    the one paragraph nothing else has that reads exactly as it (struck out or untouched); what it leaves is new."""
    if not any(not p.text.strip() and p.original.strip() for p in story.paras):
        return
    mine = {p.key for p in old_story.paras}

    def exact(old):
        words = normalize(old.text)[0].strip()
        same = [p for p in story.paras if p.index not in shared and not p.in_table and words
                and normalize(p.original)[0].strip() == words and (p.text == p.original or not p.text.strip())]
        return same[0] if len(same) == 1 else None

    def pair(old, was, doubtful=False):
        nb, ib = normalize(was.text)
        nc, ic = normalize(old.text)
        pairings[old.key] = Pairing(was, old, nb, ib, nc, ic, char_opcodes(nb, nc, _before_review(was, ib)), doubtful)
        before[old.key] = was.key
        shared.add(was.index)
        new[:] = [b for b in new if b is not was]

    for _ in range(len(old_story.paras)):
        moved = False
        for old in old_story.paras:
            if old.in_table or not old.text.strip():
                continue
            pairing = pairings.get(old.key)
            if pairing is not None and (pairing.copy.key not in mine or normalize(pairing.base.original)[0].strip() == normalize(old.text)[0].strip()):
                continue
            was = exact(old)
            if was is None:
                continue
            if pairing is not None:
                shared.discard(pairing.base.index)
                new.append(pairing.base)
            pair(old, was, pairing.doubtful if pairing is not None else False)
            moved = True
        if not moved:
            return


def _ends_alike(a, b, enough=8):
    """Whether ``a`` and ``b`` end with the same few characters: words that come after the same words."""
    want = min(enough, len(b))
    return a[len(a) - want:] == b[len(b) - want:] if want else not a.strip()[-1:].isalnum()


def _in_struck_row(current, story, key, below=None):
    """Whether the clause is in a table row that the current version deletes with tracking, or in a table in one.

    With ``below``, only rows of tables less deep than that count: a row after the clause's own row is not in it.
    """
    view = current.stories[story]
    para = next((p for p in view.paras if p.key == key), None)
    rows = para.element(view).iterancestors(W + "tr") if para is not None else ()
    return any(row.find(f"{W}trPr/{W}del") is not None and (below is None or len(list(row.iterancestors(W + "tbl"))) < below)
               for row in rows)  # a table in a cell goes out with its row


def _width(row):
    """How many grid columns a table row covers."""
    spans = [c.find(f"{W}tcPr/{W}gridSpan") for c in row if c.tag == W + "tc"]
    grid = sum(int(span.get(W + "val", "1")) if span is not None else 1 for span in spans)
    return grid + sum(int(n.get(W + "val", "0")) for n in row.iterfind(f"{W}trPr/*") if n.tag in (W + "gridBefore", W + "gridAfter"))


def _columns_differ(current, story, key, item):
    """Whether a new row from a copy has another number of columns than the row of the current version it goes beside:
    the current version added or took out a column since, so its cells would stand under other headings."""
    view = current.stories[story]
    para = next((p for p in view.paras if p.key == key), None)
    if para is None:
        return False
    row = next((r for r in para.element(view).iterancestors(W + "tr") if len(list(r.iterancestors(W + "tbl"))) == item.depth), None)
    if row is None:
        return False
    return _width(etree.fromstring(item.source_xml)) != _width(row)


def _pair(now, old):
    nb, ib = normalize(now.text)
    nc, ic = normalize(old.text)
    return Pairing(now, old, nb, ib, nc, ic, char_opcodes(nb, nc, _before_review(now, ib)), False)


def _stands(pairing, start, end):
    """Do the old words at [start, end), or the point ``start``, stand unchanged in the pairing's current paragraph?"""
    for r in _regions(pairing):
        if (r[0] < start < r[1]) if start == end else (start < r[1] and r[0] < end):
            return False
    return True


# A clause split since is looked for in this many paragraphs each side of the part it pairs with.
SPLIT_PARTS = 3


def _other_part(old, start, end, pairing, pairings, current, paired):
    """A clause split in two since, or joined to the one beside it: the current paragraph the old words at [start, end)
    stand in now, when it is not the one the clause pairs with. A pairing of the old clause with it, or None."""
    # A point stands where the letter before it does.
    at = (max(0, start - 1), start) if start == end else (start, end)
    if not old.text.strip() or not at[0] < at[1] or pairing is not None and _stands(pairing, *at):
        return None
    if pairing is not None:
        # Split: the paragraphs beside the one it pairs with that pair with nothing, the nearest first.
        story = current.stories[pairing.base.story]
        near = []
        for step in (-1, 1):
            i = pairing.base.index + step
            while 0 <= i < len(story.paras) and story.paras[i].key not in paired and abs(i - pairing.base.index) <= SPLIT_PARTS:
                near.append(story.paras[i])
                i += step
    else:
        # Joined: the paragraphs the clauses beside it pair with.
        name, number = old.key.rsplit(":", 1)
        near = [pairings[k].base for k in (f"{name}:{int(number) - 1}", f"{name}:{int(number) + 1}") if k in pairings]
    whole, words = normalize(old.text)[0].strip(), (lambda p: normalize(p.text)[0].strip())
    for now in near:
        # The part is a piece of the clause, or the clause a piece of the paragraph it was joined into.
        if not (piece_of(words(now), whole) if pairing is not None else whole in words(now)):
            continue
        other = _pair(now, old)
        if _stands(other, *at):
            return other
    return None


def _struck_by(current, para):
    """Who struck all the words of a paragraph out with tracking, if somebody did."""
    if para.text.strip() or not para.original.strip():
        return None
    if para.mark_deleted_by:
        return para.mark_deleted_by
    element = para.element(current.stories[para.story])
    mark = next((m for m in element.iter(W + "del", W + "moveFrom") if m.get(W + "author")), None)
    return mark.get(W + "author") if mark is not None else None


def _moved_open(current, para, current_paras, author):
    """(who, where) when somebody other than ``author`` struck ``para`` out with tracking and has it, perhaps reworded, in
    a paragraph they added elsewhere, still open: their move. None otherwise."""
    mover = _struck_by(current, para)
    if mover in (None, author):
        return None
    words = _wording(para.original)
    fresh = [(p.text, p) for p in current_paras.values() if p.key != para.key and p.text.strip() and not p.original.strip()]
    there = next((p for _, p in fresh if words and _wording(p.text) == words), None)
    if there is None and len(words.split()) > 1:
        found = nearest(para.original, fresh)
        there = found[1] if found else None
    return (mover, there) if there is not None else None


def _cells_of(current, first):
    """The words of each cell of the row ``first`` (its first paragraph) is in."""
    story = current.stories[first.story]
    row = next(first.element(story).iterancestors(W + "tr"))
    return [_wording(" ".join(p.text for p in story.paras if p.in_table and next(p.element(story).iterancestors(W + "tr")) is row
                              and next(p.element(story).iterancestors(W + "tc")) is cell)) for cell in row.iter(W + "tc")]


def _rows_alike(mine, theirs):
    """Two rows' cells (lists of words): the same, or one row repriced or renamed: the same first cell, or all but one
    of three or more cells the same."""
    if mine == theirs:
        return True
    if len(mine) != len(theirs) or len(mine) < 2:
        return False
    return bool(mine[0]) and mine[0] == theirs[0] or len(mine) >= 3 and sum(a != b for a, b in zip(mine, theirs)) <= 1


def _current_rows(current):
    """[(words, first paragraph, who struck the row out with tracking or None, who put it in with tracking or None)]"""
    rows = {}
    for story in current.stories.values():
        for para in story.paras:
            if para.in_table:
                row = next(para.element(story).iterancestors(W + "tr"))
                rows.setdefault(row, []).append(para)
    out = []
    for row, paras in rows.items():
        struck, put = row.find(f"{W}trPr/{W}del"), row.find(f"{W}trPr/{W}ins")
        words = _wording(" | ".join((p.original if struck is not None else p.text) for p in paras))
        out.append((words, paras[0], struck.get(W + "author") if struck is not None else None, put.get(W + "author") if put is not None else None))
    return out


def _held_splits(changes, pairings, base, current):
    """A clause this person split in two (words taken out, and put in a new paragraph after it) whose moved words have a
    note or comment since that the old version had not: the split would leave it behind. {id(item)}: the deletion and
    its new paragraph, reported instead."""
    held, out = set(), []
    for e in changes.edits:
        if not isinstance(e, Edit) or e.relink or len(e.text.split()) > 1 or e.start >= e.end or (pairing := pairings.get(e.para_key)) is None:
            continue
        words = normalize(pairing.copy.text[e.start:e.end])[0].strip()
        # Put in a new paragraph, perhaps reworded where it was cut off, or across several (split in three).
        inserts = [i for i in changes.edits if isinstance(i, ParaInsert) and i.kind == "para"]
        new = " ".join(normalize(i.text)[0] for i in inserts)
        split = next((i for i in inserts if words and piece_of(normalize(i.text)[0], words)), None) if words and piece_of(words, new) else None
        if split is None:
            continue
        cs, ce = pairing.base_position(e.start), pairing.base_position(e.end, end=True)
        old_notes = sum(1 for n in pairing.copy.notes if e.start <= n.offset <= e.end)
        new_notes = sum(1 for n in pairing.base.notes if cs <= n.offset <= ce)
        old_said = Counter((c.author, normalize(c.text)[0]) for c in base.comments if c.para_key == e.para_key and e.start <= c.start and c.end <= e.end)
        new_said = Counter((c.author, normalize(c.text)[0]) for c in current.comments if c.para_key == pairing.base.key and cs <= c.start and c.end <= ce)
        if new_notes > old_notes or new_said - old_said:
            held |= {id(e), id(split)}
            out.append(Unplaced(changes.input, e.author, pairing.base.story, pairing.base.key, split.text, f"Change by {e.author}",
                                "the words split off into a new paragraph have a note or comment since"))
    return held, out


def _regions(pairing):
    """Changed regions as (old_start, old_end, current_start, current_end) raw offsets."""
    old_length, current_length = len(pairing.copy.text), len(pairing.base.text)
    return [(to_raw(pairing.ic, old_length, b1), to_raw(pairing.ic, old_length, b2),
             to_raw(pairing.ib, current_length, a1), to_raw(pairing.ib, current_length, a2))
            for tag, a1, a2, b1, b2 in pairing.opcodes if tag != "equal"]


def _parts(pairing, start, end, items):
    """The old text between two places with one person's edits made, as pieces that each look like one place in the current version."""
    out, cursor = [], start

    def kept(until):
        previous = None
        for position in range(cursor, until):
            at = pairing.base_position(position)
            run = pairing.base.runs[at] if at < len(pairing.base.runs) else None
            if out and previous is not None and run is previous[0]:
                out[-1] = (out[-1][0] + pairing.copy.text[position], *out[-1][1:])
            else:
                out.append((pairing.copy.text[position], at, ()))
            previous = (run,)

    for item in sorted(items, key=lambda e: (e.start, e.end)):
        kept(max(item.start, cursor))
        cursor = max(item.end, cursor)
        if item.text:
            out.append((item.text, pairing.base_position(item.start if item.start != item.end else max(0, item.start - 1)), item.settings))
    kept(end)
    return tuple(out)


def _carry_paragraph(out, pairing, rows, current, owner):
    """Place one person's edits to one paragraph on the current version.

    Edits to unchanged text move to their new offsets. Edits that touch text
    changed since, and any of the same person's edits between them, become one
    collision member whose wording is the old text with all of those edits
    applied, so the person's version reads exactly as they wrote it. A
    colleague's deletion that ``owner`` typed over is part of their wording.
    """
    now = pairing.base
    groups = []  # [old_start, old_end, current_start, current_end, [edits]]
    for item, hit in rows:
        if not hit:
            continue
        start = pairing.base_position(item.start)
        end = max(start, pairing.base_position(item.end, end=True)) if item.end != item.start else start
        group = [min([item.start] + [r[0] for r in hit]), max([item.end] + [r[1] for r in hit]),
                 min([start] + [r[2] for r in hit]), max([end] + [r[3] for r in hit]), [item]]
        for other in [g for g in groups if g[0] <= group[1] and group[0] <= g[1]]:
            groups.remove(other)
            group = [min(group[0], other[0]), max(group[1], other[1]), min(group[2], other[2]), max(group[3], other[3]),
                     other[4] + group[4]]
        groups.append(group)
    # The current version may already say what this person wants to say.
    done = [g for g in groups if apply_edits(pairing.copy.text[g[0]:g[1]], g[4], g[0]) == now.text[g[2]:g[3]]]
    groups = [g for g in groups if g not in done]
    settled = {id(item) for g in done for item in g[4]}
    looks = _Looks(current, current.stories[now.story], now)
    for group, item in [(g, item) for g in done for item in g[4]]:
        out.duplicates += 1
        out.unplaced.extend(lost_in_clash(replace(item, story=now.story, para_key=now.key)))
        before = [e for e in group[4] if e is not item and (e.start, e.end) <= (item.start, item.end)]
        at = group[2] + len(apply_edits(pairing.copy.text[group[0]:item.start], before, group[0]))
        if any(_settled(item.settings, looks.at(k)[1]) != () for k in range(at, at + len(item.text))):
            out.unplaced.append(Unplaced(item.input, item.author, now.story, now.key, item.text, f"Formatting change by {item.author}", describe(item.settings)))
    rows = [(item, hit) for item, hit in rows if id(item) not in settled]
    if len(groups) > 1:
        # One member per person per paragraph: two members from one person would be applied on top of each other.
        groups = [[min(g[0] for g in groups), max(g[1] for g in groups), min(g[2] for g in groups), max(g[3] for g in groups),
                   [item for g in groups for item in g[4]]]]
    for group in groups:
        old_text = pairing.copy.text
        order = sorted(group[4], key=lambda e: (e.start, e.end))
        if all(near(old_text, a.end, b.start) for a, b in zip(order, order[1:])):
            continue
        # Clashing edits in different places: widen to whole sentences, which read clearly where fragments would not.
        ends = [m.end() for m in SENTENCE_END.finditer(old_text)]
        sentence_start = max([0] + [b for b in ends if b <= group[0]])
        sentence_end = min([b for b in ends if b >= group[1] and b > group[0]] + [len(old_text)])
        group[2] = min(group[2], pairing.base_position(sentence_start))
        group[3] = max(group[3], pairing.base_position(sentence_end, end=True) if sentence_end < len(old_text) else len(now.text))
        group[0], group[1] = sentence_start, sentence_end
    grouped = set()
    for group in groups:
        for item, hit in rows:
            if not hit and item not in group[4] and group[0] <= item.start and item.end <= group[1]:
                group[4].append(item)
        grouped.update(id(item) for item in group[4])
        old_start, old_end, span_start, span_end, items = group
        wording = apply_edits(pairing.copy.text[old_start:old_end], sorted(items, key=lambda e: (e.start, e.end)), old_start)
        first = sorted([i for i in items if i.author == owner] or items, key=lambda e: (e.start, e.end))[0]
        for item in items:
            out.unplaced.extend(lost_in_clash(replace(item, story=now.story, para_key=now.key)))
        member = replace(first, para_key=now.key, start=span_start, end=span_end, text=wording, settings=(),
                         parts=_parts(pairing, old_start, old_end, items), **PLAIN)
        out.collisions.append(Collision(first.story, now.key, span_start, span_end, [member], True))
    for item, hit in rows:
        if id(item) in grouped:
            continue
        start = pairing.base_position(item.start)
        end = max(start, pairing.base_position(item.end, end=True)) if item.end != item.start else start
        out.edits.append(replace(item, para_key=now.key, start=start, end=end))


def _out_of_order(out, input, item, key, after, current):
    """The current version added the same clauses in another order: say so rather than pick one."""
    earlier = next(p for p in current.stories[item.story].paras if p.key == after)
    out.unplaced.append(Unplaced(input, item.author, item.story, key, item.text, f"Order change by {item.author}", f'after "{earlier.text[:60]}"'))


def _leading(item, after, added, new, current):
    """For a clause put first in a table, cell or document: the gap the current version's new blocks before the same
    paragraph are filed under, and those of them that sit right before it, in the same table or cell."""
    target = next(p for p in current.stories[item.story].paras if p.key == after)
    story = current.stories[item.story]
    at = target.index - 1
    while at >= 0 and story.paras[at].key in new:
        at -= 1
    gap = (item.story, story.paras[at].key if at >= 0 else None)
    element = target.element(story)
    if item.kind == "row":
        element = next(element.iterancestors(W + "tr"), element)
    leading = []
    for block in added.get(gap, []):
        paras = _paras_of(block)
        top = paras[0].element(story) if block is paras[0] else block.element
        if top.getparent() is element.getparent() and paras[-1].index < target.index:
            leading.append(block)
    return gap, leading


def _already_there(item, rows, current, earlier):
    """What the current version has at this place that says the same as a new clause, row or table."""
    wanted = [normalize(t)[0] for t in item.texts or (item.text,)]
    for block in rows:
        paras = _paras_of(block)
        story = current.stories[paras[0].story]
        element = paras[0].element(story) if block is paras[0] else block.element
        kind = {"p": "para", "tr": "row", "tbl": "table"}[etree.QName(element).localname]
        if kind != item.kind or [normalize(p.text)[0] for p in paras] != wanted or len(list(element.iterancestors(W + "tbl"))) != item.depth:
            continue
        if kind != "para" and layout(element, paras, story) != item.cells:
            continue  # the same words in other cells
        if kind != "row" and not _same_cell(item, element, story):
            continue  # the same words in the next cell along
        # Blank lines are all alike: only the very next one is the same one.
        if any(wanted) or paras[0].index == (para_index(earlier) + 1 if earlier else 0):
            return block
    return None


def _cell(element, depth):
    """The cell of a table ``depth`` tables deep that holds ``element``."""
    return next((a for a in element.iterancestors(W + "tc") if len(list(a.iterancestors(W + "tbl"))) == depth), None)


def _same_cell(item, element, story):
    """Is ``element`` in the cell that a new line or table in a cell goes in, next to the paragraph it follows or precedes?"""
    anchor = next((p for p in story.paras if p.key == item.after_key), None) if item.depth else None
    return anchor is None or _cell(element, item.depth) is _cell(anchor.element(story), item.depth)


def _unlike(item, block, current):
    """How a new clause, row or table differs from the same words that the current version already has."""
    from foldin.changes import _links_in, _note
    from foldin.planning import differences

    paras = _paras_of(block)
    story = current.stories[paras[0].story]
    element = paras[0].element(story) if block is paras[0] else block.element
    package = _details_of(current)[0]
    links, _ = _links_in(element, package, story.part)
    notes = tuple(n for para in paras for ref in para.notes if (n := _note(current, package, ref.kind, ref.id)) is not None)
    theirs = replace(item, source_xml=etree.tostring(element, with_tail=False), links=links, notes=notes)
    return [replace(u, para_key=paras[0].key) for u in differences(theirs, item)]


def _settled(settings, now):
    """The settings still to change, given what the current version has, or None when it was changed to something else since."""
    out = []
    for s in settings:
        found = now.get(s.name, "")
        if found == s.new:
            continue
        if found != s.old:
            return None
        out.append(s)
    return tuple(out)


def _carry_format(out, item, pairing, current):
    """Place a formatting or link change on the words that are still there."""
    package = _details_of(current)[0]
    looks = _Looks(current, current.stories[pairing.base.story], pairing.base)
    start, end = pairing.base_position(item.start), pairing.base_position(item.end, end=True)
    moved = replace(item, story=pairing.base.story, para_key=pairing.base.key, start=start, end=max(start, end))
    if start >= end:
        out.unplaced.append(unplaced_change(replace(moved, para_key=pairing.base.key)))
        return
    if any(s.name == "rStyle" and s.new and not package.has_style(s.new) for s in item.settings):
        out.unplaced.append(unplaced_change(moved))
        return
    if isinstance(item, Edit):
        links = {looks.at(k)[2] for k in range(start, end)}
        text = pairing.base.text[start:end]
        if links == {item.link}:
            out.duplicates += 1
        elif links == {item.old_link}:
            out.edits.append(replace(moved, text=text))
        else:
            out.unplaced.append(unplaced_change(replace(moved, text=text)))
        return
    rows = []
    for position in range(start, end):
        settings = _settled(item.settings, looks.at(position)[1])
        if settings is None:
            out.unplaced.append(unplaced_change(moved))
            return
        if rows and rows[-1][2] == settings:
            rows[-1][1] = position + 1
        else:
            rows.append([position, position + 1, settings])
    rows = [row for row in rows if row[2]]
    out.duplicates += not rows
    out.others.extend(replace(moved, start=a, end=b, settings=settings) for a, b, settings in rows)


def _carry_layout(out, item, pairing, base, current):
    from foldin.formatting import paragraph_state

    now, (package, _), (old_package, _) = pairing.base, _details_of(current), _details_of(base)
    simple, nested = paragraph_state(now.element(current.stories[now.story]), package)
    settings = _settled(item.settings, {**simple, **nested})
    moved = replace(item, story=now.story, para_key=now.key)
    wanted = {s.name: s.new for s in item.settings if s.new}
    missing = "pStyle/val" in wanted and not package.has_style(wanted["pStyle/val"])
    if "numPr" in wanted:
        number = wanted["numPr"].split("/")
        missing = missing or package.level(*number) != old_package.level(*number)
    if settings is None or missing:
        out.unplaced.append(unplaced_change(moved))
    elif settings:
        out.others.append(replace(moved, settings=settings))
    else:
        out.duplicates += 1


def _carry_others(out, changes, pairings, names, base, current):
    used = set()
    paired = {pg.base.key for pg in pairings.values()}
    current_paras = {p.key: p for story in current.stories.values() for p in story.paras}
    for item in changes.others:
        pairing = pairings.get(item.para_key)
        if isinstance(item, (NoteInsert, Format)) and item.story in base.stories:
            # In a part of the clause that is a paragraph of its own now, split off or joined to another.
            at = (item.offset, item.offset) if isinstance(item, NoteInsert) else (item.start, item.end)
            pairing = _other_part(_old_para(base, item.para_key), *at, pairing, pairings, current, paired) or pairing
        if isinstance(item, NoteDelete) and item.note_story not in names:
            # Gone from the current version too, unless it is there rewritten: as many notes as before in the clause.
            if pairing is None or len(pairing.base.notes) < len(_old_para(base, item.para_key).notes):
                continue
        if pairing is None:
            out.unplaced.append(replace(unplaced_change(item), story=names.get(item.story, item.story), para_key=None))
        elif pairing.doubtful:
            # The clause reads like others around a part only one version has: it can't be told which of them it is now.
            out.unplaced.append(replace(unplaced_change(item), story=pairing.base.story, para_key=None,
                                        detail="the clause reads like others nearby, so where it is now is unclear"))
        elif isinstance(item, NoteInsert) and (moved := _moved_open(current, pairing.base, current_paras, item.author)):
            # Somebody struck the clause out and put it elsewhere, still open: the note would stay at the old place.
            out.unplaced.append(replace(unplaced_change(item), story=pairing.base.story, para_key=moved[1].key,
                                        detail=f"{moved[0]} has moved this clause"))
        elif isinstance(item, NoteInsert) and (who := _struck_by(current, pairing.base)):
            # All its words are struck out with tracking: the note would stand on nothing.
            out.unplaced.append(replace(unplaced_change(item), story=pairing.base.story, para_key=pairing.base.key,
                                        detail=f"{who} has struck this clause out"))
        elif isinstance(item, (Format, NoteInsert)) and _in_struck_row(current, pairing.base.story, pairing.base.key):
            # The current version takes the whole row out with tracking: what is added to it would go out with it.
            out.unplaced.append(replace(unplaced_change(item), story=pairing.base.story, para_key=pairing.base.key,
                                        detail="the current version deletes this row with tracking"))
        elif isinstance(item, Format):
            _carry_format(out, item, pairing, current)
        elif isinstance(item, Layout):
            _carry_layout(out, item, pairing, base, current)
        elif isinstance(item, NoteInsert):
            offset = pairing.base_position(item.offset, end=True)
            there = _note_there(item, pairing.base, offset, set(names.values()), current, used)
            if there is not None:
                out.duplicates += 1  # the current version added the same note at the same place
                if there:
                    out.unplaced.append(replace(unplaced_change(item, reason=f"Formatting change by {item.author}"), story=pairing.base.story,
                                                para_key=pairing.base.key, detail=f"the current version has this {item.note.kind} formatted otherwise"))
                continue
            out.others.append(replace(item, story=pairing.base.story, para_key=pairing.base.key, offset=offset,
                                      after_note=names.get(item.after_note) if item.after_note else None))
        elif _note_changed(base, current, item.para_key, pairing.base, item.note_story):
            out.unplaced.append(replace(unplaced_change(item), story=pairing.base.story, para_key=pairing.base.key,
                                        detail="the current version has changed this note since"))
        else:
            out.others.append(replace(item, story=pairing.base.story, para_key=pairing.base.key, note_story=names.get(item.note_story) or _same_note(base, item, pairing.base)))


def _note_there(item, now, offset, old, current, used):
    """None, or the current version's new note at ``offset`` of ``now`` that says the same as ``item``'s, laid out alike:
    whether it looks otherwise."""
    from foldin.changes import _note, note_layout, note_look

    for ref in now.notes:
        story = f"{ref.kind}:{ref.id}"
        if ref.offset != offset or ref.kind != item.note.kind or story in old or story in used:
            continue
        note = _note(current, _details_of(current)[0], ref.kind, ref.id)
        if note is not None and normalize(note.text)[0] == normalize(item.note.text)[0] and note_layout(note.xml) == note_layout(item.note.xml):
            used.add(story)
            return note_look(note.xml) != note_look(item.note.xml)
    return None


def _notes_of(view, para):
    """Each footnote or endnote of ``para``, as its words, formatting and layout, so that any change to one shows."""
    from foldin.changes import note_layout

    out = []
    for ref in para.notes:
        story = view.stories.get(f"{ref.kind}:{ref.id}")
        note = next(story.paras[0].element(story).iterancestors(W + ref.kind), None) if story and story.paras else None
        shape = note_layout(etree.tostring(note)) if note is not None else None
        out.append((tuple((normalize(p.text)[0], tuple(map(tuple, p.formats))) for p in story.paras), shape) if story else None)
    return out


def _same_note(base, item, now):
    """The current paragraph's note in the place of the one ``item`` takes out."""
    at = next(n for n, ref in enumerate(_old_para(base, item.para_key).notes) if f"{ref.kind}:{ref.id}" == item.note_story)
    return f"{now.notes[at].kind}:{now.notes[at].id}"


def _old_para(base, key):
    return next(p for p in base.stories[key.rpartition(":")[0]].paras if p.key == key)


def _note_changed(base, current, key, now, note_story=None):
    """Has the current version changed the notes of the paragraph ``key`` (all of them, or the one in ``note_story``) since?"""
    old = _old_para(base, key)
    before, after = _notes_of(base, old), _notes_of(current, now)
    if note_story is None or len(before) != len(after):
        return before != after
    at = next((n for n, ref in enumerate(old.notes) if f"{ref.kind}:{ref.id}" == note_story), None)
    return at is None or before[at] != after[at]


def _rival_clauses(out, fresh, added, base_paras, pairings, current):
    """New wording where the current version put other new wording: a clash, as it would be between two copies.

    Wording that only moved here from elsewhere is not new: a clause the current version no longer has in its old place.
    """
    old = {normalize(p.text)[0] for key, p in base_paras.items() if key not in pairings}
    waiting = {id(i) for i in out.edits}
    for item, gap, leading in fresh:
        if not item.text.strip() or id(item) not in waiting:
            continue  # a blank line clashes with nothing, and a moved clause is settled already
        for block in added.get(gap, []):
            if leading is not None and block not in leading:
                continue
            paras = _paras_of(block)
            element = paras[0].element(current.stories[paras[0].story]) if block is paras[0] else block.element
            kind = {"p": "para", "tr": "row", "tbl": "table"}[etree.QName(element).localname]
            if kind != "row" and not _same_cell(item, element, current.stories[paras[0].story]):
                continue  # new wording in the next cell along is no rival
            if kind == item.kind and any(p.text.strip() for p in paras) and not all(normalize(p.text)[0] in old for p in paras):
                beside = " | ".join(p.text for p in paras if p.text.strip() or kind != "para")  # empty cells keep their place
                out.edits[:] = [replace(i, beside=beside) if i is item else i for i in out.edits]
                break


def _rows_and_paras(view, paras):
    """[(words, first paragraph)] of each table row and each paragraph outside tables, in ``view``."""
    rows, out = {}, []
    for para in paras:
        if para.in_table:
            rows.setdefault(next(para.element(view.stories[para.story]).iterancestors(W + "tr")), []).append(para)
        else:
            out.append((_wording(para.text), para))
    return out + [(_wording(" | ".join(p.text for p in cells)), cells[0]) for cells in rows.values()]


def _wording(text):
    """The words of ``text``, apart from how they are set out: a row reads the same as a clause with its cells' words."""
    return " ".join(w.lower() for w in WORD.findall(normalize(text)[0]))


def _still_there(gone, row_of, base, base_paras, pairings, current, own=()):
    """Deletions of words the current version still has, more times than the clauses or rows paired with them: it
    has them somewhere else, moved, sorted or split since. {id(item): the current paragraph they begin}"""
    now = _rows_and_paras(current, [p for story in current.stories.values() for p in story.paras])
    was = _rows_and_paras(base, list(base_paras.values()))
    kept = Counter(words for words, para in was if para.key in pairings)
    left = {}
    for words, para in now:
        left.setdefault(words, []).append(para)
    out = {}
    for item in gone:
        words = _wording(" | ".join(row_of[item.row]) if item.row else base_paras[item.para_key].text)
        # A one-word label ("Name:") comes and goes without being moved: taking it out is no move, unless this person
        # put it back somewhere too.
        if (len(words.split()) > 1 or words in own) and len(left.get(words, ())) > kept[words]:
            out[id(item)] = left[words][-1]
    return out


def _carry_moved(out, gone, changes, base, base_paras, added, current, pairings=None):
    """Clauses and rows this person took out that the current version has somewhere else.

    If they moved it too, the current version's place and wording stand, and
    what this person wanted is reported unless it comes to the same. A clause
    that is only like it may be another one, so that is never taken for granted.
    """
    if not gone:
        return
    row_of = {}
    for item in changes.edits:
        if isinstance(item, ParaDelete) and item.row:
            row_of.setdefault(item.row, []).append(base_paras[item.para_key].text)
    blocks = [(" | ".join(p.text for p in _paras_of(b)), b, gap) for gap, rows in added.items() for b in rows]
    old, table_rows = {normalize(p.text)[0] for p in base_paras.values()}, {}
    for para in base_paras.values():
        if para.in_table:
            table_rows.setdefault(next(para.element(base.stories[para.story]).iterancestors(W + "tr")), []).append(para.text)
    old |= {normalize(" | ".join(cells))[0] for cells in table_rows.values()}
    own = {_wording(i.text) for i in changes.edits if isinstance(i, ParaInsert)}
    elsewhere = _still_there(gone, row_of, base, base_paras, pairings or {}, current, own)
    reported = set()
    likely = {}  # (the block, its words, did the old version have them, is it a row or table)
    for row in blocks:
        plain, paras = normalize(row[0])[0], _paras_of(row[1])
        likely[id(row)] = (row, plain, plain in old, len(paras) > 1 or paras[0].in_table)
    for item in gone:
        text = " | ".join(row_of[item.row]) if item.row else base_paras[item.para_key].text
        # What stood in the old version word for word is another clause, however alike.
        wanted = normalize(text)[0]
        kinds = [row for row, plain, stood, cells in likely.values() if cells == bool(item.row) and (not stood or plain == wanted)]
        moved = nearest(text, kinds)
        if moved is None:
            now = elsewhere.get(id(item))
            if now is not None and _wording(text) in own and not item.row:
                # This person moved it too, and the current version has it somewhere else already: theirs would be a second.
                mine = next((i for i in out.edits if isinstance(i, ParaInsert) and i.kind == "para" and _wording(i.text) == _wording(text)), None)
                if mine is not None:
                    out.edits[:] = [i for i in out.edits if i is not mine]
                    story = current.stories[now.story]
                    if (mine.after_key, mine.before) != (story.paras[now.index - 1].key if now.index else None, False):
                        out.unplaced.append(Unplaced(item.input, item.author, now.story, now.key, text, f"Move change by {item.author}",
                                                     "the current version has moved it too"))
                    else:
                        out.duplicates += 1
                continue
            if now is not None and (not item.row or item.row not in reported) and _wording(text) not in own:
                # Not among what was added since, but there: moved with its table, sorted, or split off. Not to be lost.
                reported.add(item.row)
                out.unplaced.append(Unplaced(item.input, item.author, now.story, now.key, text, "deleted", "the current version has it somewhere else"))
            continue
        del likely[id(moved)]
        wording, block, gap = moved
        now = _paras_of(block)[0]
        mine = nearest(text, [(i.text, i) for i in out.edits if isinstance(i, ParaInsert) and (i.kind == "row") == bool(item.row) and i.kind != "table"])
        same = normalize(wording)[0] == normalize(text)[0]
        if mine is None:
            out.unplaced.append(Unplaced(item.input, item.author, now.story, now.key, wording if same else text, "deleted",
                                         "the current version has moved it" if same else "the current version now has this wording, which is like it"))
            continue
        out.edits[:] = [i for i in out.edits if i is not mine[1]]
        place = (mine[1].story, mine[1].after_key)
        if place == gap and normalize(mine[0])[0] == normalize(wording)[0]:
            out.duplicates += 1
        else:
            out.unplaced.append(Unplaced(item.input, item.author, now.story, now.key, mine[0], f"Move change by {item.author}", "the current version has moved it too" if same else "the current version has wording like it here"))
        out.unplaced.extend(_unlike(mine[1], block, current))  # its footnotes and formatting too


def _note_struck(view, story):
    """Is ``story`` a note whose number the document only has struck out with tracking?"""
    kind, _, number = story.partition(":")
    if kind not in {"footnote", "endnote"}:
        return False
    refs = [ref for name, s in view.stories.items() if name.split(":")[0] not in {"footnote", "endnote"} and s.root is not None
            for ref in s.root.iter(f"{W}{kind}Reference") if ref.get(W + "id") == number]
    return bool(refs) and all(any(a.tag in DELETIONS for a in ref.iterancestors()) for ref in refs)


def _drop_returns(out, paras, current):
    """Leave a clause alone that would be struck out and put back on the same spot: the current version has it there already."""
    def gap(key):
        return [i for i in out.edits if isinstance(i, ParaInsert) and not i.before and i.after_key == key and i.kind == "para"]

    places = {i.after_key for i in out.edits if isinstance(i, ParaInsert)}
    for item in [i for i in out.edits if isinstance(i, ParaDelete) and not i.row]:
        para = paras[item.para_key]
        above = f"{item.para_key.rpartition(':')[0]}:{para.index - 1}" if para.index else None
        for key, other in ((above, item.para_key), (item.para_key, above)):
            rows = gap(key) if key in places and para.text.strip() else []
            at = next((k for k, i in enumerate(rows) if i.story == item.story and normalize(i.text)[0] == normalize(para.text)[0]), None)
            if at is None:
                continue
            # New clauses on the far side of it now go on the other side of the one that stays.
            moving = rows[at + 1:] if key == above else rows[:at]
            out.edits[:] = [replace(i, after_key=other) if any(i is m for m in moving) else i for i in out.edits if i is not rows[at] and i is not item]
            places.add(other)
            out.duplicates += 1
            out.unplaced.extend(_unlike(rows[at], para, current))
            break


def carry(changes: ChangeSet, base, current) -> ChangeSet:
    if base is current:
        return changes
    pairings, before, names, added = _map(base, current)
    base_paras = {p.key: p for story in base.stories.values() for p in story.paras}
    current_paras = {p.key: p for story in current.stories.values() for p in story.paras}
    out = ChangeSet(changes.input, [], [], [], list(changes.collisions), list(changes.unplaced),
                    changes.ignored)
    _carry_others(out, changes, pairings, names, base, current)
    lost, by_para, reached, gone, fresh, waiting, led = {}, {}, {}, [], [], {}, {}
    held, told = _held_splits(changes, pairings, base, current)
    # Clauses this person took out, by their words: one put in again elsewhere is moved.
    moved_from = {_wording(base_paras[e.para_key].text): e for e in changes.edits
                  if isinstance(e, ParaDelete) and not e.row and e.para_key in base_paras and len(_wording(base_paras[e.para_key].text).split()) > 1}
    skipped = set()
    put_back = {_wording(t) for e in changes.edits if isinstance(e, ParaInsert) for t in (e.texts or (e.text,))}
    current_rows = _current_rows(current)
    row_words = {}  # the rows this person took out: their words
    for e in changes.edits:
        if isinstance(e, ParaDelete) and e.row and e.para_key in base_paras:
            row_words.setdefault(e.row, []).append(base_paras[e.para_key].text)
    row_cells = {k: [_wording(t) for t in v] for k, v in row_words.items()}
    row_words = {k: _wording(" | ".join(v)) for k, v in row_words.items()}
    out.unplaced.extend(told)
    paired = {pg.base.key for pg in pairings.values()}
    sequence = {}
    new_keys = {p.key for rows in added.values() for b in rows for p in _paras_of(b)}  # all the current version added, before any is matched
    for item in changes.edits:
        if id(item) in held or id(item) in skipped:
            continue
        if isinstance(item, ParaInsert) and item.story not in names:
            out.unplaced.append(Unplaced(changes.input, item.author, item.story, None, item.text, "paragraph removed since"))
            continue
        item = replace(item, story=names.get(item.story, item.story))
        if isinstance(item, ParaInsert):
            pairing = pairings.get(item.after_key)
            if pairing is None and (item.kind == "row" or item.depth):
                out.unplaced.append(Unplaced(changes.input, item.author, item.story, before.get(item.after_key), item.text, "paragraph removed since"))
                continue
            after = before.get(item.after_key) if item.after_key else None
            if item.kind == "table" and (struck := next((who for words, _, who, _ in current_rows if who not in (None, item.author)
                                                         and words and f" {words} " in f" {_wording(item.text)} "), None)):
                # A table this person put in has a row somebody struck out since, still open: it would come back.
                out.unplaced.append(Unplaced(changes.input, item.author, item.story, after, item.text, f"Change by {item.author}",
                                             f"{struck} has deleted or moved a row of this table since"))
                continue
            if item.kind == "row" and (struck := next((who for words, _, who, _ in current_rows if who not in (None, item.author) and words == _wording(item.text)), None)) \
                    and _wording(item.text) in row_words.values():
                # This person moved the row; since, somebody struck it out.
                out.unplaced.append(Unplaced(changes.input, item.author, item.story, after, item.text, f"Move change by {item.author}", f"{struck} deleted this row"))
                continue
            if item.kind == "para" and (from_ := moved_from.get(_wording(item.text))) is not None \
                    and (gone_now := pairings.get(from_.para_key)) is not None \
                    and (moved := _moved_open(current, gone_now.base, current_paras, item.author)):
                mover, there = moved
                if not any(p.key == there.key for b in added.get((item.story, after), []) for p in _paras_of(b)):
                    out.unplaced.append(Unplaced(changes.input, item.author, item.story, after, item.text, f"Move change by {item.author}",
                                                 f"{mover} has moved it too, elsewhere"))
                    continue
            if item.kind == "para" and (from_ := moved_from.get(_wording(item.text))) is not None:
                gone_now = pairings.get(from_.para_key)
                struck = gone_now is not None and getattr(gone_now.base, "struck_out", False) and gone_now.base.mark_deleted_by not in (None, item.author) \
                    and not any(p.text and not p.original and _wording(p.text) == _wording(item.text) for p in current_paras.values())
                # Taken out: nothing like it is left anywhere, moved or reworded (that is another matter, reported as such).
                if struck or gone_now is None and nearest(item.text, [(p.text, p) for p in current_paras.values() if p.text.strip()]) is None:
                    # This person moved it; since, somebody struck it out, or the current version took it out.
                    who = f"{gone_now.base.mark_deleted_by} deleted this clause" if struck else "the current version has taken this clause out"
                    out.unplaced.append(Unplaced(changes.input, item.author, item.story, after, item.text, f"Move change by {item.author}", who))
                    skipped.add(id(from_))
                    continue
            if item.depth and after is not None and (item.kind in ("para", "table") and _in_struck_row(current, item.story, after)
                                                     or item.kind == "row" and _in_struck_row(current, item.story, after, item.depth)):
                # The current version takes the whole row out with tracking: the new clause would go out with it.
                out.unplaced.append(Unplaced(changes.input, item.author, item.story, after, item.text, f"Change by {item.author}",
                                             "the current version deletes this row with tracking"))
                continue
            if item.kind == "row" and after is not None and _columns_differ(current, item.story, after, item):
                out.unplaced.append(Unplaced(changes.input, item.author, item.story, after, item.text, f"Change by {item.author}",
                                             "the current version has other columns in this table"))
                continue
            gap = (item.story, after)
            if gap not in added and after in new_keys:
                # After a clause the current version added itself: the same gap as that clause, where this may be already.
                gap = next((g for g, blocks in added.items() for b in blocks if any(p.key == after for p in _paras_of(b))), gap)
            leading = None
            if item.before and after is not None:
                # First in a table, a cell or the document: what the current version put first there is beside it.
                gap, leading = _leading(item, after, added, new_keys, current)
            # What this person wrote after a clause that the current version has too stays after it.
            item = replace(item, after_key=after if item.before else reached.get(gap, after))
            same = _already_there(item, added.get(gap, []) if leading is None else leading, current, gap[1] if item.before else item.after_key)
            if same is None:
                if item.before:
                    waiting.setdefault((item.story, item.after_key), []).append((len(out.edits), len(fresh)))
                out.edits.append(item)
                fresh.append((item, gap, leading))
                continue
            added[gap].remove(same)
            if item.before:
                # What this person put before a clause the current version added too goes before that clause.
                first = _paras_of(same)[0].key
                last = led.get((item.story, item.after_key))
                if last is not None and para_index(first) < para_index(last):
                    _out_of_order(out, changes.input, item, first, last, current)
                led[item.story, item.after_key] = first
                for e, f in waiting.pop((item.story, item.after_key), []):
                    out.edits[e] = replace(out.edits[e], after_key=first)
                    fresh[f] = (out.edits[e], *fresh[f][1:])
            if not item.before:
                if gap in reached and para_index(_paras_of(same)[0].key) < para_index(reached[gap]):
                    _out_of_order(out, changes.input, item, _paras_of(same)[0].key, reached[gap], current)
                reached[gap] = max(item.after_key or "", _paras_of(same)[-1].key, key=para_index)
            out.duplicates += 1
            out.unplaced.extend(_unlike(item, same, current))
            continue
        pairing = pairings.get(item.para_key)
        part = None
        if isinstance(item, Edit) and not item.relink and item.para_key in base_paras:
            # In a part of the clause that is a paragraph of its own now, split off or joined to another.
            part = _other_part(base_paras[item.para_key], item.start, item.end, pairing, pairings, current, paired)
            pairing = part or pairing
        if pairing is None:
            if isinstance(item, Edit) and item.relink:
                out.unplaced.append(replace(unplaced_change(item), para_key=None))
            elif isinstance(item, Edit):
                lost.setdefault(item.para_key, []).append(item)
            elif isinstance(item, ParaDelete) and item.row in {None, item.para_key}:
                gone.append(item)  # removed since, so there is nothing to do, unless it only moved
            continue
        if isinstance(item, Edit) and item.relink:
            _carry_format(out, item, pairing, current)
            continue
        now = pairing.base
        if pairing.doubtful and isinstance(item, (Edit, ParaDelete)):
            # The clause reads like others around a part only one version has: it can't be told which of them it is now.
            out.unplaced.append(Unplaced(changes.input, item.author, now.story, None, apply_edits(pairing.copy.text, [item]) if isinstance(item, Edit) else pairing.copy.text,
                                         f"Change by {item.author}", "the clause reads like others nearby, so where it is now is unclear"))
            continue
        if isinstance(item, (Edit, ParaDelete)) and _note_struck(current, now.story):
            # The current version takes the note's number out with tracking: the change would go out with it.
            out.unplaced.append(Unplaced(changes.input, item.author, now.story, None, apply_edits(pairing.copy.text, [item]) if isinstance(item, Edit) else pairing.copy.text,
                                         f"Change by {item.author}", "the current version deletes this note's number with tracking"))
            continue
        regions = _regions(pairing)
        if isinstance(item, ParaDelete) and item.row == item.para_key and item.row in row_words and row_words[item.row] not in put_back:
            mine = row_words[item.row]
            struck = next((who for words, first, who, _ in current_rows if first.key == now.key and who not in (None, item.author)), None)
            cells = row_cells.get(item.row, [])
            there = next((first for words, first, who, put in current_rows if who is None and first.key != now.key
                          and (words == mine or put == struck and _rows_alike(cells, _cells_of(current, first)))), None)
            if struck and there is not None:
                out.unplaced.append(Unplaced(changes.input, item.author, there.story, there.key, mine, "deleted",
                                             f"{struck} moved this row, so it is also in its new place"))
                continue
        if isinstance(item, ParaDelete) and not item.row and (moved := _moved_open(current, now, current_paras, item.author)):
            if _wording(pairing.copy.text) in put_back:
                continue  # this person moved it too: where they put it decides
            # Somebody struck it out with tracking and has it somewhere else, still open: they moved it. Taking it out
            # here leaves it there.
            mover, there = moved
            out.unplaced.append(Unplaced(changes.input, item.author, there.story, there.key, pairing.copy.text, "deleted",
                                         f"{mover} moved this clause, so it is also in its new place"))
            continue
        if isinstance(item, ParaDelete):
            placed = replace(item, para_key=now.key, row=(before.get(item.row) or now.key) if item.row else None)
            # A footnote of the clause has changed since: taking the clause out would take that change with it.
            if regions or _note_changed(base, current, item.para_key, now):
                out.collisions.append(Collision(item.story, now.key, 0, len(now.text), [replace(placed, was=pairing.copy.text)], True))
            else:
                out.edits.append(placed)
            continue
        if isinstance(item, Edit) and _in_struck_row(current, now.story, now.key):
            # The current version takes the whole row out with tracking: the change would go out with it.
            out.unplaced.append(Unplaced(changes.input, item.author, now.story, now.key, apply_edits(pairing.copy.text, [item]),
                                         f"Change by {item.author}", "the current version deletes this row with tracking"))
            continue
        hit = [r for r in regions if _collides(pairing.copy.text, item.start, item.end, r[0], r[1])]
        # One person at a time: a combined draft holds several people's changes, and each keeps their own version.
        row = (item, hit)
        sequence[id(row)] = len(sequence)  # where it is in the copy, for wordings that gather several people's rows
        by_para.setdefault((item.para_key if part is None else f"{item.para_key}>{now.key}", item.author), (pairing, []))[1].append(row)
    _carry_moved(out, gone, changes, base, base_paras, added, current, pairings)
    _rival_clauses(out, fresh, added, base_paras, pairings, current)
    _drop_returns(out, current_paras, current)
    # A colleague's deletion that somebody typed over in the same copy goes with their new words: the two are one replacement.
    for (key, author), (_, rows) in list(by_para.items()):
        for row in [r for r in rows if isinstance(r[0], Edit) and not r[0].text and r[0].start != r[0].end]:
            if row not in rows:
                continue
            typed = lambda r: isinstance(r[0], Edit) and r[0].text and row[0].start <= r[0].start <= row[0].end  # noqa: E731
            typists = sorted((min(sequence[id(r)] for r in more if typed(r)), a) for (k, a), (_, more) in by_para.items()
                             if k == key and a != author and any(map(typed, more)))
            typists = [a for _, a in typists]
            if typists:
                # Several people may have typed the new words: they are all one wording, under the first of them,
                # in the order the copy has them.
                rows.remove(row)
                into = by_para[key, typists[0]][1]
                into.append(row)
                for other in typists[1:]:
                    more = by_para[key, other][1]
                    for typed_row in [r for r in more if typed(r)]:
                        more.remove(typed_row)
                        into.append(typed_row)
                into.sort(key=lambda r: sequence[id(r)])
    # New words several people put at one point are one wording too, in the order the copy has them.
    def point(r):
        return r[0].start if isinstance(r[0], Edit) and r[0].start == r[0].end and r[0].text else None

    for (key, author), (_, rows) in list(by_para.items()):
        for at in {point(r) for r in rows} - {None}:
            others = [(k, a) for (k, a), (_, more) in by_para.items() if k == key and a != author and any(point(r) == at for r in more)]
            if not others or not any(point(r) == at for r in rows):
                continue
            into = rows
            for other in others:
                more = by_para[other][1]
                for r in [r for r in more if point(r) == at]:
                    more.remove(r)
                    into.append(r)
            into.sort(key=lambda r: sequence[id(r)])
    for (key, author), (pairing, rows) in by_para.items():
        if rows:
            _carry_paragraph(out, pairing, rows, current, author)
    for key, edits in lost.items():
        para = base_paras[key]
        first = edits[0]
        out.unplaced.append(Unplaced(changes.input, first.author, para.story, None, apply_edits(para.text, edits),
                                     "paragraph removed since"))
    # A reply is the same only under the same comment: of two alike, the one with the same paragraph id.
    by_id = {c.id: c for c in current.comments}
    alike = Counter((c.author, normalize(c.text)[0]) for c in current.comments)

    def which(key, para_id):
        return (*key, para_id if alike[key] > 1 else None) if key else None

    def under(c):
        parent = by_id.get(c.parent_id)
        return which((parent.author, normalize(parent.text)[0]), parent.para_id) if parent else None

    def reach(c):
        return (c.end_key, c.end_offset) if c.end_key else None

    there = {(c.para_key, c.start, c.end, c.author, normalize(c.text)[0], under(c), reach(c)) for c in current.comments}
    new_ids = {c.ref.id for c in changes.comments}
    # A comment on words the current version has added too: it is there if it is on those words.
    on_words = {}
    for c in current.comments:
        if c.para_key in current_paras and c.start < c.end:
            on_words.setdefault((c.para_key, current_paras[c.para_key].text[c.start:c.end], c.author, normalize(c.text)[0]), []).append(c)
    for comment in changes.comments:
        pairing = pairings.get(comment.para_key)
        part = None
        if comment.para_key in base_paras and not comment.ends_in and not comment.on_struck:
            part = _other_part(base_paras[comment.para_key], comment.start, comment.end, pairing, pairings, current, paired)
            pairing = part or pairing
        if pairing is not None and pairing.doubtful:
            out.unplaced.append(Unplaced(changes.input, comment.ref.author, pairing.base.story, None, comment.ref.text,
                                         f"Comment by {comment.ref.author}", "the clause reads like others nearby, so where it is now is unclear"))
            continue
        if pairing is not None:
            # In a clause joined into another since, words of the other one may come first: it starts after them.
            # On old words: after any words the current version has put in just before them.
            start = pairing.base_position(comment.start, end=part is not None or comment.start < comment.end)
            end = max(start, pairing.base_position(comment.end, end=True))
            said = (comment.ref.author, normalize(comment.ref.text)[0])
            # The current version's comment on those words, where they go in: not the same words elsewhere.
            same_words = on_words.get((pairing.base.key, comment.new_words, *said), []) if comment.new_words else []
            text = current_paras[pairing.base.key].text if same_words else ""
            same_words = [c for c in same_words if _ends_alike(text[:c.start], comment.words_after)]
            parent = which(comment.parent_key, comment.parent_para)
            same_words = [c for c in same_words if under(c) == parent]
            ends_in = None
            if comment.ends_in and (last := pairings.get(comment.ends_in[0])) is not None and not last.doubtful:
                ends_in = (last.base.key, last.base_position(comment.ends_in[1], end=True))
            elif comment.ends_in and comment.ends_in[0] != comment.para_key:
                # The clause it ended in has gone since: as far as the last of its clauses that is still here, and say so.
                key = comment.ends_in[0]
                while key != comment.para_key and (key not in pairings or pairings[key].doubtful) and para_index(key) > 0:
                    key = f"{key.rsplit(':', 1)[0]}:{para_index(key) - 1}"
                if key != comment.para_key and key in pairings and pairings[key].base.story == pairing.base.story:
                    ends_in = (pairings[key].base.key, len(pairings[key].base.text))
                out.unplaced.append(Unplaced(changes.input, comment.ref.author, pairing.base.story, pairing.base.key, comment.ref.text,
                                             f"Comment range change by {comment.ref.author}", "the last clause it was on has gone since"))
            if (pairing.base.key, start, end, *said, parent, ends_in) in there or same_words:
                out.duplicates += 1  # the current version already has this comment here
                continue
            if comment.parent_key and comment.ref.parent_id not in new_ids and not any(
                    (c.author, normalize(c.text)[0]) == comment.parent_key and c.para_key == pairing.base.key and c.start <= end and start <= c.end
                    for c in current.comments):
                # It answers a comment that was there before and has gone since: a question with the same words elsewhere is another one.
                out.unplaced.append(Unplaced(changes.input, comment.ref.author, pairing.base.story, pairing.base.key, comment.ref.text,
                                             f"Reply by {comment.ref.author}", "the comment it answers was removed since"))
                continue
            out.comments.append(replace(comment, para_key=pairing.base.key, start=start, end=end, ends_in=ends_in))
            continue
        anchor = current_paras.get(before.get(comment.para_key))
        was = base_paras.get(comment.para_key)
        # A clause moved since: the one place where the current version has it word for word, that nothing else pairs with.
        if was is not None and not comment.ends_in and normalize(was.text)[0]:
            paired = {pg.base.key for pg in pairings.values()}
            moved = [p for p in current_paras.values() if p.key not in paired and normalize(p.text)[0] == normalize(was.text)[0]]
            if len(moved) == 1 and was.text == moved[0].text:
                out.comments.append(replace(comment, story=moved[0].story, para_key=moved[0].key))
                continue
        # A clause removed since keeps its comment beside where it was, at the end of the clause before it; not a
        # table cell, where the one before may be in another table that reads alike.
        if comment.on_struck or (was is not None and not was.in_table and anchor is not None and not anchor.in_table):
            anchor = anchor or next(iter(current_paras.values()), None)
            if anchor is not None:
                out.comments.append(NewComment(comment.input, anchor.story, anchor.key, len(anchor.text), len(anchor.text), comment.ref,
                                               comment.parent_key))
            continue
        # Its clause is gone from the current version: say so, with the comment's words.
        out.unplaced.append(Unplaced(changes.input, comment.ref.author, anchor.story if anchor else "body", anchor.key if anchor else None,
                                     comment.ref.text, f"Comment by {comment.ref.author}", "paragraph removed since"))
    # Which of the clauses that read alike the copy kept is a guess, so which they are now is too.
    out.unclear = {pairings[key].base.key for key in changes.unclear if key in pairings and not pairings[key].doubtful}
    for item in changes.unsupported:
        key = item.para_key
        mapped = pairings[key].base.key if key in pairings else None
        out.unsupported.append(Unsupported(item.input, names.get(item.story, item.story), mapped, item.description, item.wording, item.detail))
    return out
