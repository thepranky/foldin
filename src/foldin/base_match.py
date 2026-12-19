"""Which version of a document a returned copy was reviewed on.

Copies are compared in their original view (every tracked change rejected),
so a copy with tracked changes matches its version exactly. The comparison
works paragraph by paragraph and only compares words inside paragraphs that
differ, so long documents stay fast.

A close call is never guessed. It is relative: a copy is ambiguous when it is
nearly as far from its closest version as from the next one, measured against
how much those two versions differ from each other.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from lxml import etree

from foldin.changes import normalize, tokens
from foldin.reading import DELETIONS, INSERTIONS, NOTES, W14, W

UNRELATED_BELOW = 0.5
# Ambiguous when the copy's distances to the two closest versions differ by less
# than this share of the distance between those versions.
CLOSE_CALL_SHARE = 0.25
# Above this many token pairs, a changed block is compared by word counts instead.
EXACT_LIMIT = 250_000


@dataclass(frozen=True)
class BaseMatch:
    state: str  # "match" | "ambiguous" | "unrelated"
    version_id: str | None
    candidates: list


def _paragraphs(view, *, accepted=False):
    """The document's paragraphs, with its tracked changes rejected, or ``accepted``."""
    out = []
    # A footnote or endnote whose number was added with tracking is not there with the changes rejected, nor one whose
    # number was struck out with them accepted.
    marks = INSERTIONS if not accepted else DELETIONS
    tracked = {f"{etree.QName(n).localname.removesuffix('Reference')}:{n.get(W + 'id')}" for story in view.stories.values()
               for n in story.root.iter(*NOTES) if any(a.tag in marks for a in n.iterancestors())}
    for name, story in _in_order(view, named=True):
        if name in tracked:
            continue
        before = None
        for p in story.paras:
            # A clause or row added with tracking is not there with the changes rejected; one struck out, with them accepted.
            # Added: a mark put in with it, its own or the one before. Words typed on a blank line leave the blank line.
            added = p.mark_inserted or before is not None and before.mark_inserted or not hasattr(p, "mark_inserted")
            before = p
            if accepted and getattr(p, "struck_out", False) or not accepted and p.text and not p.original and added:
                continue
            # A blank line put in with tracking, or one struck out: no words to say so, but the mark does.
            if not p.text.strip() and not p.original.strip() and (p.mark_inserted if not accepted else p.mark_deleted_by is not None):
                continue
            row = next(p.element(story).iterancestors(W + "tr"), None) if hasattr(story, "elements") else None
            mark = row.find(f"{W}trPr/{W}{'del' if accepted else 'ins'}") if row is not None else None
            if mark is not None:
                continue
            out.append(normalize(p.text if accepted else p.original)[0])
    return out


def _inserted_on(run):
    """The date of the tracked insertion that holds ``run``, or None."""
    return next((a.get(W + "date") for a in run.iterancestors(W + "ins")), None) if run is not None else None


SENTENCE_END = re.compile(r"[.;:!?](?=\s)")  # where the words around an open change stop: its sentence


def _pending(view):
    """{(who, when, words, the rest of their sentence)}: the tracked insertions and deletions still open in the document,
    each as one run of words. The same change made again on another day, or in another clause, is not the same."""
    out = set()
    for story in view.stories.values():
        for p in story.paras:
            if not p.deleted and not any(p.inserted_by):
                continue
            kept = "".join(c for c, a in zip(p.text, p.inserted_by) if a is None)  # the clause as it read before
            at = [0]
            for a in p.inserted_by:
                at.append(at[-1] + (a is None))

            def around(start, end):
                before = kept[:start]
                stops = [m.end() for m in SENTENCE_END.finditer(before)]
                after = kept[end:]
                stop = SENTENCE_END.search(after)
                return (" ".join(before[stops[-1] if stops else 0:].split()), " ".join(after[:stop.end() if stop else len(after)].split()))

            run, who, first = "", None, 0
            dates = [_inserted_on(r) if a is not None else None for a, r in zip(p.inserted_by, p.runs or [None] * len(p.text))]
            for k, (character, author) in enumerate(zip([*p.text, ""], [*p.inserted_by, None])):
                if author != who and run.strip():
                    out.add(("ins", who, dates[k - 1], normalize(run)[0], around(at[first], at[k])))
                if author == who:
                    run += character
                else:
                    run, who, first = character, author, k
            out.update(("del", span.author, span.date, normalize(span.text)[0], around(at[span.offset], at[span.offset]))
                       for span in p.deleted if span.text.strip())
    return {item for item in out if item[1] is not None}


def _in_order(view, named=False):
    """The stories, headers and footers in the order of the sections that show them: a program may number their files afresh."""
    def place(item):
        at, (name, story) = item
        slots = getattr(story, "slots", ())
        return (0, at) if name == "body" else (1, min(slots), at) if slots else (2, at)
    ordered = [item for _, item in sorted(enumerate(view.stories.items()), key=place)]
    return ordered if named else [story for _, story in ordered]


def _matched(a, b):
    """(words the two have in common, and of those the ones in the same order).

    Too long to compare exactly, the words are counted, and for their order the runs of four neighbouring words: words
    in another order ("day 80 night 40" for "day 40 night 80") are the same words, but not in the same order. Pairs
    would not tell: "GBP 40" is there either way, once for the day and once for the night.
    """
    if len(a) * len(b) > EXACT_LIMIT:
        words = sum((Counter(a) & Counter(b)).values())
        runs = sum((Counter(zip(a, a[1:], a[2:], a[3:])) & Counter(zip(b, b[1:], b[2:], b[3:]))).values())
        return words, min(words, runs + 3)
    same = sum(block.size for block in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return same, same


def _words(text):
    return [t for t in tokens(text) if not t.isspace()]


def _shares_a_word(a, b):
    def words(paragraphs):
        return {t for p in paragraphs for t in tokens(p) if any(c.isalpha() for c in t)}
    mine, theirs = words(a), words(b)
    return bool(mine & theirs) or not mine or not theirs


GROWN_KEEPS = 0.9  # a copy that keeps this share of a version's words, in order, grew from it
EDITED_KEEPS = 0.8  # or this share, when every clause of the version is in the copy, kept or edited
GROWN_FROM = 20  # words: fewer say too little
GROWN_FROM_LINES = 8  # words: a shorter version kept whole is still too little


def _grown_from(version, copy):
    """Does the copy keep nearly all of the version, in order, with a lot added: a schedule appended, say? (Or, the
    other way round, a schedule taken out.)"""
    kept = _words(" ".join(version))
    if len(kept) >= GROWN_FROM:
        return _matched(kept, _words(" ".join(copy)))[1] >= GROWN_KEEPS * len(kept) or _every_clause_kept(version, copy)
    # A short version is grown from only if every line of it stands in the copy, in order, word for word or edited
    # with most of them word for word.
    lines, at = [line for line in version if line.strip()], iter(copy)
    return len(kept) >= GROWN_FROM_LINES and (all(line in at for line in lines) or _every_clause_kept(lines, copy))


def _rearranged(version, copy):
    """Is the copy like the version once its paragraphs are put back in the version's order: a schedule cut and pasted
    to the end, with the usual edits besides? Each paragraph the version has word for word goes to its place there; the
    copy's own go with the one before them."""
    places, left, at = [], {}, -1
    for k, p in enumerate(version):
        left.setdefault(p, []).append(k)
    for p in copy:
        if left.get(p):
            at = left[p].pop(0)
        places.append(at)
    back = [p for _, _, p in sorted((place, k, p) for k, (place, p) in enumerate(zip(places, copy)))]
    if back == copy or sum(len(_words(p)) for p in version) < GROWN_FROM:
        return False
    differ, total = distance(back, version)
    return bool(total) and 1 - differ / total >= UNRELATED_BELOW


SAME_IDS = 3  # paragraphs at least: so few ids alike could be chance


def _paragraph_ids(view):
    """The ids Word gives the body's paragraphs, in order: None for a paragraph without one."""
    story = view.stories.get("body")
    return [p.element(story).get(W14 + "paraId") for p in story.paras] if story is not None else []


def _same_paragraphs(version, copy):
    """Does the copy keep every paragraph of the version, each under the id Word gave it, in order? Word keeps them
    as people edit: a form filled in, with a schedule attached, is still that form."""
    ours, theirs = _paragraph_ids(version) if version is not None else [], [k for k in _paragraph_ids(copy) if k]
    if len(ours) < SAME_IDS or not all(ours) or len(set(ours)) != len(ours):
        return False
    at = iter(theirs)
    return all(k in at for k in ours)


def _every_clause_kept(version, copy):
    """Is every clause of the version in the copy, in order, word for word or as edits of them (as alike as two clauses
    that pair), with only more clauses besides, and most of them whole or most of the words kept: a schedule attached
    and a clause or two revised?"""
    from foldin.changes import PAIR_SIMILARITY, similarity

    whole = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, version, copy, autojunk=False).get_opcodes():
        if tag == "equal":
            whole += i2 - i1
        elif tag in {"delete", "replace"}:
            at = j1
            for clause in version[i1:i2]:  # each in turn, as an edit of one of the copy's clauses there
                at = next((k + 1 for k in range(at, j2) if similarity(clause, copy[k]) >= PAIR_SIMILARITY), None)
                if at is None:
                    return False
    kept = _words(" ".join(version))
    return 2 * whole >= len(version) or _matched(kept, _words(" ".join(copy)))[1] >= EDITED_KEEPS * len(kept)


def distance(a, b, *, ordered=False):
    """(tokens that differ, total tokens) between two documents given as lists of normalized paragraphs; ``ordered``
    counts words out of order as differing too."""
    differ, total = 0, 0
    # In a long document, lines found all over it (a price in every row) only slow the line-up, so they don't lead it.
    from foldin.changes import _realigned

    # Lines said many times ("Not used.", blank lines) pull a plain line-up out of step: the one the merge uses.
    for tag, i1, i2, j1, j2 in _realigned(SequenceMatcher(None, a, b).get_opcodes(), a, b):
        # Spaces are in every document, so they say nothing about whether this is a copy of it.
        ta, tb = _words(" ".join(a[i1:i2])), _words(" ".join(b[j1:j2]))
        if tag == "replace" and i2 - i1 != j2 - j1:
            # Paragraphs joined or split: their breaks differ too.
            ta, tb = ta + ["\n"] * (i2 - i1), tb + ["\n"] * (j2 - j1)
        total += len(ta) + len(tb)
        if tag == "replace" and i2 - i1 == j2 - j1:
            # As many paragraphs on each side: each is most likely a rewrite of the other, compared exactly.
            differ += len(ta) + len(tb) - 2 * sum(_matched(_words(x), _words(y))[ordered] for x, y in zip(a[i1:i2], b[j1:j2]))
        elif tag != "equal":
            differ += len(ta) + len(tb) - 2 * _matched(ta, tb)[ordered]
    return differ, total


def _paragraphs_apart(a, b):
    """How many paragraphs, blank ones too, one list has that the other has not, in order."""
    return len(a) + len(b) - 2 * sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())


def _kept_from(a, b, copy):
    """(places where versions ``a`` and ``b`` differ and the copy has a's paragraph word for word, and b's).

    A copy is one version with its reviewer's changes on top. Where the two versions read differently, a paragraph the
    copy has exactly as one of them has it came from that one; the reviewer's own rewrites match neither.
    """
    have, in_a, in_b = Counter(copy), Counter(a), Counter(b)
    rewritten = [p for p in dict.fromkeys(copy) if p not in in_a and p not in in_b]  # the copy's own wordings
    ours = theirs = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        # More times in the copy than the other version has it: a heading said in every section is no sign.
        mine = sum(1 for p in set(a[i1:i2]) - set(b[j1:j2]) if p.strip() and have[p] > in_b[p])
        other = sum(1 for p in set(b[j1:j2]) - set(a[i1:i2]) if p.strip() and have[p] > in_a[p])
        if not mine and not other and tag == "replace" and i2 - i1 == j2 - j1:
            # Reworded by the reviewer too: their wording is nearer the one they started from.
            for x, y in zip(a[i1:i2], b[j1:j2]):
                vote = _nearer(x, y, rewritten)
                mine, other = mine + (vote < 0), other + (vote > 0)
        ours, theirs = ours + mine, theirs + other
    return ours, theirs


def _nearer(x, y, rewritten):
    """-1 if the copy's rewording of a paragraph that reads ``x`` in one version and ``y`` in the other is nearer x,
    1 if nearer y, 0 if neither or it has none."""
    wx, wy = _words(x), _words(y)
    found = None
    for p in rewritten:
        wp = _words(p)
        share = max(_matched(wp, wx)[1] / max(len(wx), 1), _matched(wp, wy)[1] / max(len(wy), 1))
        if share >= TRACE_SHARE and (found is None or share > found[0]):
            found = (share, wp)
    if found is None:
        return 0
    wp = found[1]
    off_x = len(wp) + len(wx) - 2 * _matched(wp, wx)[1]
    off_y = len(wp) + len(wy) - 2 * _matched(wp, wy)[1]
    return (off_x > off_y) - (off_x < off_y)


TRACE_SHARE = 0.5  # of a clause's words that a clause of the copy must have to be what is left of it


def _no_trace(a, b, copy):
    """Whether the copy has nothing left of any paragraph where versions ``a`` and ``b`` reword each other: cut, every
    one. Then which of them it came from rests on nothing but how long their wordings were. A clause only one of them
    has is a sign either way, there or not."""
    either = set(a) | set(b)
    kept = [Counter(_words(p)) for p in copy if p not in either]  # what is left of one is a paragraph the copy changed
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag != "replace":
            return False
        for p in a[i1:i2] + b[j1:j2]:
            words = Counter(_words(p))
            size = sum(words.values())
            if size and any(sum((words & q).values()) >= TRACE_SHARE * size for q in kept):
                return False
    return True


def match_base(copy, versions) -> BaseMatch:
    versions = list(versions)
    # Changes the copy still has open that one version only also has open came with it: a redline sent out, with
    # some of its changes accepted by the reviewer and the rest left, has been decided since in the current version.
    open_here = _pending(copy)
    if open_here and len(versions) > 1:
        shared = [(len(open_here & _pending(version)), version_id) for version_id, version in versions]
        most = max(n for n, _ in shared)
        if most and sum(n == most for n, _ in shared) == 1:
            chosen = next(v for n, v in shared if n == most)
            return BaseMatch("match", chosen, [(chosen, 1.0)])
    target = _paragraphs(copy)
    rows, same = [], []
    texts = {}
    for version_id, version in versions:
        # A version sent out with changes pending may come back with them accepted: it is the nearer reading of the two.
        readings = [_paragraphs(version)]
        accepted = _paragraphs(version, accepted=True)
        if accepted != readings[0]:
            readings.append(accepted)
        if target in readings:
            texts[version_id] = target
            same.append((version_id, 1.0))
            continue
        (differ, total), paragraphs = min(((distance(target, r), r) for r in readings), key=lambda found: found[0][0])
        texts[version_id] = paragraphs
        if not _shares_a_word(target, paragraphs):
            differ = total  # punctuation in common is no likeness
        rows.append((version_id, differ, round(1 - differ / total, 4) if total else 0.0, None))
    if len(same) > 1:  # versions with the same words differ in links or formatting, which words can't tell apart
        return BaseMatch("ambiguous", None, same)
    if same:
        return BaseMatch("match", same[0][0], same)
    # The words in the same order come first: a version with the same words in another order ("day 80, night 40" for
    # "day 40, night 80" all down a long tariff) is further off than one with a word or two changed.
    rows = [(v, d, s, distance(target, texts[v], ordered=True)[0] if len(rows) > 1 else 0) for v, d, s, _ in rows]
    rows.sort(key=lambda row: (row[3], row[1]))
    tied = [row for row in rows if row[1] == rows[0][1] and row[3] == rows[0][3] and not distance(texts[rows[0][0]], texts[row[0]])[0]]
    if len(tied) > 1:
        # The same words: versions that differ only in a blank line or two. Then the paragraphs tell them apart, or nothing.
        apart = sorted((_paragraphs_apart(target, texts[row[0]]), n) for n, row in enumerate(tied))
        if apart[0][0] == apart[1][0]:
            return BaseMatch("ambiguous", None, [(row[0], row[2]) for row in tied])
        rows.insert(0, rows.pop(rows.index(tied[apart[0][1]])))
    candidates = [(version_id, similarity) for version_id, _, similarity, _ in rows]
    closest = dict(versions).get(rows[0][0]) if rows else None
    if not rows or rows[0][2] < UNRELATED_BELOW and not _grown_from(texts[rows[0][0]], target) and not _grown_from(target, texts[rows[0][0]]) \
            and not _same_paragraphs(closest, copy) and not _rearranged(texts[rows[0][0]], target):
        return BaseMatch("unrelated", None, candidates)
    twins = [(v, s) for v, _, s, _ in rows[1:] if texts[v] == texts[rows[0][0]]]
    if twins:  # the closest version has the same words as another
        return BaseMatch("ambiguous", None, [candidates[0], *twins])
    if len(rows) > 1:
        ours, theirs = _kept_from(texts[rows[0][0]], texts[rows[1][0]], target)
        if theirs and not ours or not ours and not theirs and _no_trace(texts[rows[0][0]], texts[rows[1][0]], target):
            # The nearer version by count, but where the two differ the copy keeps only the other one's words: a
            # reviewer who rewrote or cut a lot of the other one, or who undid this one's changes. Or the copy has
            # cut all of what tells them apart. Not to be guessed.
            return BaseMatch("ambiguous", None, candidates[:2])
        for k, row in enumerate(rows[2:], 2):
            # Any later version too: the next nearest by count may be an older one, and the one the copy keeps the
            # words of a newer one that added a clause the reviewer then cut.
            ours, theirs = _kept_from(texts[rows[0][0]], texts[row[0]], target)
            if theirs and not ours:
                return BaseMatch("ambiguous", None, [candidates[0], candidates[k]])
        between = distance(texts[rows[0][0]], texts[rows[1][0]])[0]
        if rows[1][3] - rows[0][3] < CLOSE_CALL_SHARE * between and abs(rows[1][1] - rows[0][1]) < CLOSE_CALL_SHARE * between:
            return BaseMatch("ambiguous", None, candidates[:2])
    return BaseMatch("match", rows[0][0], candidates)
