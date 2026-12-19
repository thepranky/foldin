"""Line up two versions of a story: paragraphs, and tables row by row.

Cells hold short words that repeat ("month", "£100"), so tables are paired
first, then their rows, then the cells of each row. A new row is found as a
row, never as a few stray paragraphs.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace

from foldin.reading import DELETIONS, INSERTIONS, W, story_paragraphs


@dataclass(eq=False)
class Row:
    element: object
    cells: list  # one list of paragraphs and tables per cell
    paras: list
    text: str
    deleted_by: str | None = None
    inserted_by: str | None = None


@dataclass(eq=False)
class Table:
    element: object
    rows: list
    paras: list
    text: str


@dataclass(eq=False)
class Step:
    """One step of a line-up, in document order."""
    # "pair" | "delete" | "insert" (paragraphs), "row_delete" | "row_insert", "table_delete" | "table_insert",
    # "table" (two versions of one table), "column" (cells only one side has)
    action: str
    base: object = None  # the base paragraph, row or table; for an insertion, the base paragraph it goes after
    copy: object = None
    before: bool = False  # the insertion goes before ``base``, not after it
    in_cell: bool = False
    author: str | None = None
    skip: list = field(default_factory=list)  # for "table": rows only one side has
    doubtful: bool = False  # a "pair" among lines that read alike, beside lines only one side has: it may be another of them


def _mark(row, tags):
    return next((m.get(W + "author", "") for m in row.iterfind(f"{W}trPr/*") if m.tag in tags), None)


def _nearest(element, tag):
    return next(element.iterancestors(tag), None)


def _blocks(container, paras):
    out = []
    for child in container:
        if child.tag == W + "p":
            if child in paras:
                out.append(paras[child])
        elif child.tag == W + "tbl":
            rows = []
            for element in child.iter(W + "tr"):
                if _nearest(element, W + "tbl") is not child:
                    continue
                cells = [_blocks(cell, paras) for cell in element.iter(W + "tc") if _nearest(cell, W + "tr") is element]
                flat = [p for cell in cells for p in _flat(cell)]
                gone = _mark(element, DELETIONS)
                # A row deleted with tracking reads as empty; its old words show which row it is.
                text = " | ".join(p.text if gone is None else p.original for p in flat)
                rows.append(Row(element, cells, flat, text, gone, _mark(element, INSERTIONS)))
            flat = [p for row in rows for p in row.paras]
            out.append(Table(child, rows, flat, "\n".join(row.text for row in rows)))
        elif isinstance(child.tag, str) and len(child):
            out.extend(_blocks(child, paras))
    return out


def _flat(blocks):
    return [p for block in blocks for p in (block.paras if isinstance(block, Table) else [block])]


def blocks(story, skip=()):
    """The paragraphs and tables of a story, without the paragraphs whose keys are in ``skip``."""
    paras = {}
    for element, para in zip(story_paragraphs(story.root), story.paras):
        # The paragraphs of a row deleted with tracking stay, so the row can be recognised.
        if para.key not in skip or any(_mark(row, DELETIONS) is not None for row in element.iterancestors(W + "tr")):
            paras[element] = para
    return _blocks(story.root, paras)


def _paragraph_steps(base, copy, previous, in_cell, following=None):
    """Line up two runs of blocks that share no table. ``previous`` is the base paragraph before them."""
    from foldin.changes import align

    # First in a cell that begins with a table: before that table, whose first line is the nearest to go by.
    first = next(iter(_flat(base)), None) or following

    def insertion(action, after, item):
        if after is None:
            after = previous
        if after is None and in_cell:
            return Step(action, first, item, before=True, in_cell=True)
        return Step(action, after, item, in_cell=in_cell)

    steps, at, doubtful = [], {}, set()
    for action, b, c in align([p for p in base if not isinstance(p, Table)], [p for p in copy if not isinstance(p, Table)], doubtful):
        step = insertion(action, b, c) if action == "insert" else Step(action, b, c, in_cell=in_cell, doubtful=id(c) in doubtful)
        if c is not None:
            at[id(c)] = step
        steps.append(step)
    last = None
    for block in copy:
        if isinstance(block, Table):
            step = insertion("table_insert", last.base if last is not None and not last.before else None, block)
            steps.insert(steps.index(last) + 1 if last is not None else 0, step)
            last = step
        else:
            last = at[id(block)]
    steps.extend(Step("table_delete", block) for block in base if isinstance(block, Table))
    return steps


def _label(row):
    from foldin.changes import normalize

    return normalize(" ".join(p.text for p in _flat(row.cells[0])))[0].strip() if row.cells else ""


def _in_order(pairs):
    """The longest run of ``pairs`` (i, j) whose j go up as the i do; of equally long ones, the first."""
    best = []  # best[k]: the run of length k + 1 that ends lowest
    for pair in pairs:
        k = next((k for k, run in enumerate(best) if run[-1][1] >= pair[1]), len(best))
        run = (best[k - 1] if k else []) + [pair]
        if k == len(best):
            best.append(run)
        elif run[-1][1] < best[k][-1][1]:
            best[k] = run
    return best[-1] if best else []


def _aligned_by_name(base_items, copy_items, name_of, doubtful=None, body_of=None):
    """``align``, keeping items named alike together: rows by their first cell ("Lake", "Fen"), tables by the line
    before them ("Storage schedule for Lake"). When one is added at the top and another taken out at the bottom, and
    all have been changed since, items paired in order would each face the one before."""
    from foldin.changes import align

    found = list(align(base_items, copy_items, doubtful))
    names = [[name_of(x) for x in items] for items in (base_items, copy_items)]
    unique = [{x for x in side if x and side.count(x) == 1} for side in names]
    named = unique[0] & unique[1]
    if body_of is not None:
        # A table word for word the same on both sides, and on neither twice, is the same table, whatever the line
        # before it says: a look-alike put in above it under that line is another one.
        bodies = [[body_of(x) for x in items] for items in (base_items, copy_items)]
        same = [(i, bodies[1].index(x)) for i, x in enumerate(bodies[0]) if x and bodies[0].count(x) == 1 and bodies[1].count(x) == 1]
        if any(a == "pair" and body_of(b) != body_of(c) and (base_items.index(b), copy_items.index(c)) not in same
               and any(i == base_items.index(b) or j == copy_items.index(c) for i, j in same) for a, b, c in found):
            if [j for _, j in same] == sorted(j for _, j in same):
                return _anchored(base_items, copy_items, same, doubtful)
    if not any(a == "pair" and name_of(b) != name_of(c) and (name_of(b) in named or name_of(c) in named) for a, b, c in found):
        return found
    anchors = [(i, names[1].index(x)) for i, x in enumerate(names[0]) if x in named]
    if body_of is not None:
        # A name that is only the line before (a table's), moved since: it no longer names the same item.
        from foldin.changes import WORD, similarity

        facing = {id(b): c for a, b, c in found if a == "pair"}
        anchors = [(i, j) for i, j in anchors if (other := facing.get(id(base_items[i]))) is None or other is copy_items[j]
                   or similarity(body_of(base_items[i]), body_of(copy_items[j])) >= similarity(body_of(base_items[i]), body_of(other))]
        # Nor when another one's body is more like it: a new table put in under the same heading, above the old one.
        bags = [[Counter(WORD.findall(body_of(x).lower())) for x in items] for items in (base_items, copy_items)]

        def alike(x, y):
            return 2 * sum((x & y).values()) / max(1, sum(x.values()) + sum(y.values()))

        anchors = [(i, j) for i, j in anchors
                   if alike(bags[0][i], bags[1][j]) >= max(max(alike(x, bags[1][j]) for x in bags[0]), max(alike(bags[0][i], y) for y in bags[1]))]
    if [j for _, j in anchors] != sorted(j for _, j in anchors):
        if body_of is not None:
            return found  # tables reordered: the moves are another matter
        # Rows reordered (sorted, or one moved): the most that are still in order stay paired, the others are moved.
        anchors = _in_order(anchors)
    return _anchored(base_items, copy_items, anchors, doubtful)


def _anchored(base_items, copy_items, anchors, doubtful):
    """``align`` between ``anchors``, pairs (i, j) in order that are taken as the same item."""
    from foldin.changes import align

    out, i, j, previous = [], 0, 0, None
    for ai, aj in [*anchors, (len(base_items), len(copy_items))]:
        for action, b, c in align(base_items[i:ai], copy_items[j:aj], doubtful):
            out.append((action, previous if action == "insert" and b is None else b, c))
            if action != "insert":
                previous = b
        if ai < len(base_items):
            out.append(("pair", base_items[ai], copy_items[aj]))
            previous = base_items[ai]
        i, j = ai + 1, aj + 1
    return out


def _table_steps(base, copy):
    from foldin.changes import align

    steps, skip, doubtful = [], [], set()
    for action, b, c in _aligned_by_name(base.rows, copy.rows, _label, doubtful):
        if action == "delete" or action == "pair" and c.deleted_by is not None and b.deleted_by is None:
            skip += [b.element] + ([c.element] if c is not None else [])
            steps.append(Step("row_delete", b, c, author=c.deleted_by if c is not None else None))
        elif action == "insert":
            skip.append(c.element)
            if b is not None and b.paras:
                steps.append(Step("row_insert", b.paras[-1], c))
            else:
                steps.append(Step("row_insert", base.paras[0] if base.paras else None, c, before=True))
        elif len(b.cells) == len(c.cells):
            if b.deleted_by is not None and c.deleted_by is None:
                steps.append(Step("row_restore", b, c))  # the base takes it out with tracking; the copy keeps it
            for ours, theirs in zip(b.cells, c.cells):
                # A row among rows that read alike, beside rows only one side has: its clauses may be another row's.
                steps.extend(dataclass_replace(step, doubtful=True) if id(c) in doubtful and step.action == "pair" else step
                             for step in _steps(ours, theirs, None, True))
        else:
            whole = [[Row(None, [cell], _flat(cell), " ".join(p.text for p in _flat(cell))) for cell in row.cells] for row in (b, c)]
            for kind, ours, theirs in align(*whole):
                if kind == "pair":
                    steps.extend(_steps(ours.cells[0], theirs.cells[0], None, True))
                else:
                    steps.append(Step("column", ours, theirs))
    steps.append(Step("table", base, copy, skip=skip))
    return steps


@dataclass(eq=False)
class _Labelled:
    """A table, read with the line before it: like tables under "Schedule for York" and "Schedule for Leeds" differ."""
    table: Table
    text: str
    label: str = ""


def _labelled(blocks, struck=(), names=None):
    out, label = [], ""
    for block in blocks:
        if isinstance(block, Table):
            label = names.pop(0) if names else label
            out.append(_Labelled(block, f"{label}\n{block.text}" if label else block.text, label))
        else:
            # A table is still named by the line before it when that line is struck out.
            label = getattr(block, "original", block.text) if block.key in struck else block.text
    return out


def _steps(base, copy, previous, in_cell, names=None):
    ours, theirs = _labelled(base), _labelled(copy, names=list(names) if names else None)
    out, i, j = [], 0, 0
    pairs = [(b.table, c.table) for action, b, c in _aligned_by_name(ours, theirs, lambda x: x.label, body_of=lambda x: x.table.text)
             if action == "pair"]
    for b, c in [*pairs, (None, None)]:
        end_i = next((k for k, x in enumerate(base) if x is b), len(base))
        end_j = next((k for k, x in enumerate(copy) if x is c), len(copy))
        out.extend(_paragraph_steps(base[i:end_i], copy[j:end_j], previous, in_cell, b.paras[0] if b is not None and b.paras else None))
        if b is not None:
            out.extend(_table_steps(b, c))
            previous = b.paras[-1] if b.paras else previous
        i, j = end_i + 1, end_j + 1
    return out


def newly_struck(base_story, copy_story):
    """Keys of the copy's paragraphs that are struck out with tracking and weren't already in ``base_story``."""
    from collections import Counter
    from difflib import SequenceMatcher

    from foldin.changes import normalize

    def says(para):
        return normalize(para.original)[0]

    was, now = ([p for p in story.paras if p.struck_out] for story in (base_story, copy_story))
    before, after = Counter(map(says, was)), Counter(map(says, now))
    if all(after[text] <= before[text] or not before[text] for text in after):
        return {p.key for p in now if not before[says(p)]}
    # A line like one that was struck out before is struck out too: what stands around them tells which is which.
    read = [[(p.struck_out, says(p) if p.struck_out else normalize(p.text)[0]) for p in story.paras] for story in (base_story, copy_story)]
    for match in SequenceMatcher(None, *read, autojunk=False).get_matching_blocks():
        for k in range(match.size):
            para = base_story.paras[match.a + k]
            if para.struck_out:
                was.remove(para)
                now.remove(copy_story.paras[match.b + k])
    for same_person in (True, False):
        for para in was[:]:
            found = next((p for p in now if says(p) == says(para) and (not same_person or p.mark_deleted_by == para.mark_deleted_by)), None)
            if found is not None:
                was.remove(para)
                now.remove(found)
    return {p.key for p in now}


def line_up(base_story, copy_story, skip=()):
    """Steps that turn ``base_story`` into ``copy_story``, leaving out the copy's paragraphs in ``skip``."""
    kept = {p.key for p in _flat(blocks(copy_story, skip))}
    said = Counter(" ".join(p.text.split()) for p in _flat(blocks(base_story)))
    every = blocks(copy_story)
    struck = [" ".join(getattr(p, "original", p.text).split()) for p in _flat(every) if p.key not in kept]
    in_rows = any(p.key not in kept for p in _flat(b for b in every if isinstance(b, Table)))
    if in_rows or not any(said[line] > 1 for line in struck):
        theirs = blocks(copy_story, skip)
        names = [x.label for x in _labelled(every, skip)]
        tables = sum(isinstance(block, Table) for block in theirs)
        return _steps(blocks(base_story), theirs, None, False, names if len(names) == tables else None)
    # Among clauses that read alike, the struck-out paragraphs stay in the line-up, at their places, so that the one
    # struck out is the one that faces it; then they come out again.
    out = []
    for step in _steps(blocks(base_story), every, None, False, [x.label for x in _labelled(every, skip)]):
        if step.copy is None or getattr(step.copy, "key", None) in kept or step.action not in {"pair", "insert"}:
            out.append(step)
        elif step.action == "pair":
            out.append(Step("delete", step.base, in_cell=step.in_cell))
    return out
