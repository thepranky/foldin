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

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from foldin.changes import normalize, tokens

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


def _paragraphs(view):
    return [normalize(p.original)[0] for story in view.stories.values() for p in story.paras]


def _matched(a, b):
    if len(a) * len(b) > EXACT_LIMIT:
        return sum((Counter(a) & Counter(b)).values())
    return sum(block.size for block in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())


def _words(text):
    return [t for t in tokens(text) if not t.isspace()]


def distance(a, b):
    """(tokens that differ, total tokens) between two documents given as lists of normalized paragraphs."""
    differ, total = 0, 0
    # In a long document, lines found all over it (a price in every row) only slow the line-up, so they don't lead it.
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b).get_opcodes():
        # Spaces are in every document, so they say nothing about whether this is a copy of it.
        ta, tb = _words(" ".join(a[i1:i2])), _words(" ".join(b[j1:j2]))
        total += len(ta) + len(tb)
        if tag != "equal":
            differ += len(ta) + len(tb) - 2 * _matched(ta, tb)
    return differ, total


def match_base(copy, versions) -> BaseMatch:
    target = _paragraphs(copy)
    rows, same = [], []
    texts = {}
    for version_id, version in versions:
        paragraphs = _paragraphs(version)
        texts[version_id] = paragraphs
        if paragraphs == target:
            same.append((version_id, 1.0))
            continue
        differ, total = distance(target, paragraphs)
        rows.append((version_id, differ, round(1 - differ / total, 4) if total else 0.0))
    if len(same) > 1:  # versions with the same words differ in links or formatting, which words can't tell apart
        return BaseMatch("ambiguous", None, same)
    if same:
        return BaseMatch("match", same[0][0], same)
    rows.sort(key=lambda row: row[1])
    candidates = [(version_id, similarity) for version_id, _, similarity in rows]
    if not rows or rows[0][2] < UNRELATED_BELOW:
        return BaseMatch("unrelated", None, candidates)
    twins = [(v, s) for v, _, s in rows[1:] if texts[v] == texts[rows[0][0]]]
    if twins:  # the closest version has the same words as another
        return BaseMatch("ambiguous", None, [candidates[0], *twins])
    if len(rows) > 1:
        between = distance(texts[rows[0][0]], texts[rows[1][0]])[0]
        if rows[1][1] - rows[0][1] < CLOSE_CALL_SHARE * between:
            return BaseMatch("ambiguous", None, candidates[:2])
    return BaseMatch("match", rows[0][0], candidates)
