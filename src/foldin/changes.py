"""What one returned copy changed, relative to the version it was reviewed on.

Offsets are in the base paragraph's accepted text. Typography that Word and
people change without meaning to (non-breaking spaces, tabs, repeated or
trailing spaces, smart quotes) is normalized away before comparing, and
offsets are mapped back to the raw text.
"""

from __future__ import annotations

import heapq
import itertools
import re
from bisect import bisect_left
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field, replace
from difflib import Match, SequenceMatcher
from functools import lru_cache

from lxml import etree

from foldin.reading import NOTES, W, control_name

SIGNED = "Foldin"  # whose name the engine's own notes carry, unless the caller gives another

QUOTES = {"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"',
          "‟": '"', "‑": "-"}
# "99.95" and "1,500" are one word each, so a changed figure is shown whole.
TOKEN = re.compile(r"\d+(?:[.,]\d+)*\w*|\w+|\s+|[^\w\s]")
PAIR_SIMILARITY = 0.5
# Below this, two full sentences are different clauses, not one clause rewritten.
UNRELATED_SIMILARITY = 0.35
SENTENCE_WORDS = 8
# Compare every old paragraph of a changed stretch with every new one up to this many pairs.
EXACT_PAIRS = 2500
CLOSER_AHEAD = 3  # past it, how many clauses on are looked at for a closer match than the first alike enough
EXACT_LETTERS = 1_500_000  # and as many letters compared in all: long clauses take as long as many short ones
# Past that, how many new paragraphs beyond the length difference each old one is compared with.
LOOK_AHEAD = 50


@dataclass(frozen=True)
class Edit:
    input: int
    story: str
    para_key: str
    start: int
    end: int
    text: str
    author: str
    date: str | None
    origin: str  # "tracked" | "untracked"
    # Formatting of the new words, as settings that differ from the words they follow or replace.
    settings: tuple = ()
    # (address, bookmark) of the new words' link, ("", "") when they leave a link, None when nothing changes.
    link: tuple | None = None
    # The words stay the same and only their link changes; ``old_link`` is what it was.
    relink: bool = False
    old_link: tuple | None = None
    # New words that go after a footnote number at the same place, not before it.
    past_note: bool = False
    # Footnotes inside the new words: (how many characters in, the note).
    notes: tuple = ()
    # New words that mix old and new ones: (words, the place in the current version they look like, settings that differ from it).
    parts: tuple = ()
    # Words several people struck out next to each other, left to right: (how many characters, who, when).
    struck: tuple = ()
    # The id of the content control within the line that the new words are in, in the copy.
    control: str | None = None


@dataclass(frozen=True)
class Format:
    """Changed formatting of words that stay."""
    input: int
    story: str
    para_key: str
    start: int
    end: int
    settings: tuple
    author: str
    date: str | None
    wording: str


@dataclass(frozen=True)
class Layout:
    """Changed layout of a paragraph that stays: indents, spacing, style, list level."""
    input: int
    story: str
    para_key: str
    settings: tuple
    author: str
    date: str | None
    wording: str


@dataclass(frozen=True)
class Note:
    """A footnote or endnote as it is in a copy."""
    kind: str
    id: str
    text: str
    xml: bytes
    links: tuple = ()  # (relationship id, address)
    # Who put its number in with tracking, when it is among new words and somebody else did.
    author: str | None = None


@dataclass(frozen=True)
class NoteInsert:
    input: int
    story: str
    para_key: str
    offset: int
    note: Note
    author: str
    date: str | None
    # The note before it at the same place in the copy that was there before, if any (``after_note``),
    # and how many new notes' numbers come between that one, or the words, and it.
    after_note: str | None = None
    past_notes: int = 0
    # How many new notes saying the same come before it at that place: two alike are two notes.
    nth: int = 0


@dataclass(frozen=True)
class NoteDelete:
    """``note_story`` is the story of the note whose reference is removed."""
    input: int
    story: str
    para_key: str | None
    note_story: str
    wording: str
    author: str
    date: str | None


@dataclass(frozen=True)
class ParaInsert:
    input: int
    story: str
    after_key: str | None
    text: str
    author: str
    date: str | None
    source_xml: bytes
    origin: str = "untracked"
    kind: str = "para"  # "para" | "row" | "table"
    # Goes before the paragraph ``after_key`` names, not after it.
    before: bool = False
    # How many tables the new content sits in, and how many content controls within its cell.
    depth: int = 0
    wrapped: int = 0
    # The words of each new paragraph, when there are several.
    texts: tuple = ()
    notes: tuple = ()
    links: tuple = ()
    # One person may add the same line twice: which of the lines that read alike this is.
    nth: int = 0
    # The copy is a combined draft, and its note says two people each added something here.
    noted: bool = False
    # Every copy that adds it marks the same words as the same people's: they stay theirs.
    marks_agree: bool = False
    # Other new wording that the current version has at this place, which this clashes with.
    beside: str = ""
    # A new row or table as it is laid out (``layout``): 100 under Price is not 100 under Limit.
    cells: tuple = ()
    # Where it goes among the other new clauses at its place, as everybody ordered them (planning sets it).
    place: float = field(default=0.0, compare=False)


@dataclass(frozen=True)
class ParaDelete:
    input: int
    story: str
    para_key: str
    author: str
    date: str | None
    origin: str = "untracked"
    # The first paragraph of the table row, when the whole row is deleted.
    row: str | None = None
    # The words the person deleted, when the current version has others.
    was: str = ""
    # Who struck out which part of its words, when several people did: as ``Edit.struck``.
    struck: tuple = ()
    # Who struck out its paragraph mark, when that was someone other than ``author``.
    mark: str | None = None


def para_index(key):
    return int(key.rsplit(":", 1)[1]) if key else -1


# Elements around whole paragraphs: content controls and custom XML.
BLOCK_WRAPPERS = ("sdtContent", "customXml")


def wrappers(element):
    """How many content controls a paragraph or table is in, within its cell, note or body."""
    count, around = 0, element.getparent()
    while around is not None and etree.QName(around).localname in {*BLOCK_WRAPPERS, "sdt"}:
        count += etree.QName(around).localname != "sdt"
        around = around.getparent()
    return count


def lost_in_clash(item):
    """What a clash can't show: each wording goes in without its own links and footnotes, so those are reported."""
    if not isinstance(item, Edit):
        return []
    out = [unplaced_change(item)] if item.link is not None else []
    out += [Unplaced(item.input, item.author, item.story, item.para_key, note.text, f"New {note.kind} by {item.author}") for _, note in item.notes]
    return out


PLAIN = {"link": None, "notes": ()}


@dataclass(frozen=True)
class NewComment:
    input: int
    story: str
    para_key: str
    start: int
    end: int
    ref: object  # reading.CommentRef
    # (author, text) of the comment this one replies to, when it replies to one.
    parent_key: tuple | None = None
    # The words it is on, when they are all new in the copy: they are only there once the edits are written.
    new_words: str = ""
    # What comes just before those words in the copy, to tell them from the same words elsewhere.
    words_after: str = ""
    # On a clause this person took out: it says why, so it stays beside where the clause was.
    on_struck: bool = False
    # Where a range that goes on into a later paragraph ends: (that paragraph, offset).
    ends_in: tuple | None = None
    # A range over several clauses that starts or ends part way through words the copy added: the new words before
    # its start, or before its end, which are only there once the edits are written.
    starts_after: str = ""
    ends_after: str = ""
    # The paragraph id of that comment in the copy: of two alike comments on the same words, which one it is.
    parent_para: str | None = None


@dataclass(frozen=True)
class Unsupported:
    input: int
    story: str
    para_key: str | None
    description: str
    wording: str
    detail: str = ""


@dataclass(frozen=True)
class Collision:
    """Changes from different people (or a copy and the current version) to the same words."""
    story: str
    para_key: str | None
    start: int
    end: int
    members: list
    against_current: bool
    # Everybody in it, when people who agree share a side.
    people: tuple = ()
    # The inputs of everyone in it, those whose same change was planned under another name included.
    inputs: tuple = ()
    # For each side, (its input and author, as collision_sides groups them) -> the inputs of everyone who chose that wording.
    owners: tuple = ()


@dataclass(frozen=True)
class Unplaced:
    input: int
    author: str
    story: str
    para_key: str | None
    wording: str
    reason: str
    detail: str = ""


def unplaced_change(item, text="", reason=None):
    """A formatting, layout, link or footnote change as an unplaced one."""
    from foldin.formatting import describe, describe_layout

    detail = ""
    if isinstance(item, Format):
        reason, text, detail = reason or f"Formatting change by {item.author}", item.wording, describe(item.settings)
    elif isinstance(item, Layout):
        reason, text, detail = reason or f"Paragraph layout change by {item.author}", item.wording, describe_layout(item.settings)
    elif isinstance(item, NoteInsert):
        reason, text = reason or f"New {item.note.kind} by {item.author}", item.note.text
    elif isinstance(item, NoteDelete):
        reason, text = reason or f"Removed {item.note_story.split(':')[0]} by {item.author}", item.wording
    else:
        reason, text, detail = reason or f"Link change by {item.author}", item.text or text, "#".join(x for x in item.link or () if x) or "link removed"
    return Unplaced(item.input, item.author, item.story, item.para_key, text, reason, detail)


def apply_edits(text, edits, offset=0):
    """``text`` (which starts at ``offset`` in its paragraph) with ``edits`` applied."""
    out, cursor = [], 0
    for edit in sorted(edits, key=lambda e: (e.start, e.end)):
        start, end = max(edit.start - offset, cursor), max(edit.end - offset, cursor)
        out.append(text[cursor:start])
        out.append(edit.text)
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def collision_sides(collision):
    """Each person's changes in a clash, in input order."""
    groups = {}
    for member in collision.members:
        # By file and person: a combined draft brings several people's changes in one file.
        groups.setdefault((member.input, member.author), []).append(member)
    return [members for _, members in sorted(groups.items())]


def collision_versions(collision, para_text):
    """(author, that person's wording of the collision span, or None when they deleted it), in input order."""
    span_text = para_text[collision.start:collision.end]
    out = []
    for members in collision_sides(collision):
        if any(isinstance(m, ParaDelete) for m in members):
            out.append((members[0].author, None))
        else:
            out.append((members[0].author, apply_edits(span_text, [m for m in members if isinstance(m, Edit)], collision.start)))
    return out


def collision_owners(collision):
    """The input each row of collision_versions comes from, in the same order."""
    return [input for input, _ in sorted({(m.input, m.author) for m in collision.members})]


def collision_deleter(rows):
    """Who the shared deletion of a collision span is credited to: everybody in the clash.

    Word has room for one name on a deletion. Under one person's name,
    rejecting all of that person's changes to choose a colleague's would bring
    the old words back beside the colleague's.
    """
    return joined_names(author for author, _ in rows)


def joined_names(names):
    """One name for several people. Somebody who is already part of a joined name isn't added again."""
    unique = list(dict.fromkeys(n or "Unknown" for n in names))
    # Only when everybody in the joined name is here too: "Smith and Jones LLP" is one firm, whoever else is called Jones.
    joint = [o for o in unique if sharers(o, [n for n in unique if n != o]) == ""]
    unique = [n for n in unique if n in joint or not any(sharers(o, [n]) is not None for o in joint)]
    return unique[0] if len(unique) == 1 else ", ".join(unique[:-1]) + f" and {unique[-1]}"


def sharers(name, known):
    """The rest of a joined name once the people in ``known`` are taken out, or None if none of them is in it."""
    rest = name or ""
    for who in sorted({w for w in known if w}, key=len, reverse=True):
        rest = re.sub(rf"(^|, | and ){re.escape(who)}(?=$|, | and )", "", rest, count=1)
    return None if rest == (name or "") or name in known else re.sub(r"^(, | and )", "", rest)


@dataclass
class ChangeSet:
    input: int
    edits: list
    comments: list
    unsupported: list
    collisions: list = field(default_factory=list)
    unplaced: list = field(default_factory=list)
    # Differences that need no decision, counted so the report can say what was left alone.
    ignored: dict = field(default_factory=dict)
    # Format, Layout, NoteInsert and NoteDelete.
    others: list = field(default_factory=list)
    # Changes the current version already has.
    duplicates: int = 0
    # Clauses that read alike, beside changes on both sides: which of them this copy kept is a guess.
    unclear: set = field(default_factory=set)


def normalize(raw):
    """Normalized text plus, for each normalized character, its index in ``raw``."""
    chars, index = [], []
    for position, character in enumerate(raw):
        character = QUOTES.get(character, character)
        if character.isspace():
            if not chars or chars[-1] == " ":
                continue
            character = " "
        chars.append(character)
        index.append(position)
    while chars and chars[-1] == " ":
        chars.pop()
        index.pop()
    return "".join(chars), index


def to_raw(index, raw_length, position):
    return index[position] if position < len(index) else raw_length


def to_norm(index, raw_position):
    return bisect_left(index, raw_position)


def tokens(text):
    return TOKEN.findall(text)


class _TokenMatcher(SequenceMatcher):
    """SequenceMatcher without junk, with one character per token for exact substring search."""

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        a, b = self.a, self.b
        if ahi is None:
            ahi = len(a)
        if bhi is None:
            bhi = len(b)
        best = Match(alo, blo, 0)
        absent = set()
        i = alo
        # Visit starts in order. Only a strictly longer match can win, and
        # find gives the earliest such start in b. Retry the same i after
        # extending: a later occurrence in b may be longer still.
        while i + best.size < ahi and best.size < bhi - blo:
            prefix = a[i:i + best.size + 1]
            j = -1 if prefix in absent else b.find(prefix, blo, bhi)
            if j == -1:
                if len(prefix) <= 32:  # cache short misses only, keeping space linear
                    absent.add(prefix)
                i += 1
                continue
            size = len(prefix)
            while i + size < ahi and j + size < bhi and a[i + size] == b[j + size]:
                size += 1
            best = Match(i, j, size)
        return best


def _token_matcher(a, b):
    # Reserve one character for tokens absent from b. For short sequences
    # avoid building the alphabet, and fall back if it would not fit.
    if min(len(a), len(b)) < 64 or len(b) > 0x10FFFF:
        return SequenceMatcher(None, a, b, autojunk=False)
    alphabet = {token: chr(i) for i, token in enumerate(dict.fromkeys(b), 1)}
    left = "".join(alphabet.get(token, "\0") for token in a)
    right = "".join(map(alphabet.__getitem__, b))
    return _TokenMatcher(None, left, right, autojunk=False)


def similarity(a, b):
    return _token_matcher(tokens(a), tokens(b)).ratio()


# A clause taken out in one place and put in elsewhere is a move when the two are at least this much alike.
MOVED_SIMILARITY = 0.75
LIKELY = 5  # how many of the clauses that share the most words are compared in full


@lru_cache(maxsize=20_000)
def _reads(text):
    """(the text as it is compared, the different words in it)."""
    return normalize(text)[0], frozenset(WORD.findall(text.lower()))


def nearest(text, rows):
    """Of ``rows`` (text, anything), the one that says the same as ``text``, or else nearly the same. None for a short line: those repeat."""
    plain, found = _reads(text)
    if len(text.split()) < SENTENCE_WORDS:
        return None
    same = next((row for row in rows if _reads(row[0])[0] == plain), None)
    if same is not None or not rows:
        return same
    likely = heapq.nlargest(LIKELY, rows, key=lambda row: len(found & _reads(row[0])[1]) / (len(found | _reads(row[0])[1]) or 1))
    score, at = max((similarity(text, row[0]), -at) for at, row in enumerate(likely))
    return likely[-at] if score >= MOVED_SIMILARITY else None


def piece_of(part, whole):
    """Is ``part`` a piece of ``whole``, perhaps reworded where it was cut off (a new sentence, a word changed)?"""
    if not part:
        return False
    if part in whole:
        return True
    mine, theirs = WORD.findall(part.lower()), set(WORD.findall(whole.lower()))
    return len(mine) >= 4 and sum(w in theirs for w in mine) >= 0.7 * len(mine)


# Two people's changes this many unchanged words apart, or fewer, are changes to one phrase.
NEAR_WORDS = 2
WORD = re.compile(r"\w+")
SENTENCE_BREAK = re.compile(r"[.!?;:]\s")


def near(text, first_end, second_start):
    """Is the text between two changes so short that they rewrite the same phrase?

    "prior written approval" and "express written consent" change different
    words of "prior written consent", but blending them gives wording nobody
    wrote. Such changes are shown as a clash.
    """
    between = text[first_end:second_start]
    return len(WORD.findall(between)) <= NEAR_WORDS and not SENTENCE_BREAK.search(between)


def _joined(opcodes, a):
    """Join changes with only spaces between them, so a rewritten phrase is one change."""
    out = []
    for row in opcodes:
        if len(out) > 1 and row[0] != "equal" and out[-1][0] == "equal" and not a[out[-1][1]:out[-1][2]].strip():
            _, (_, a1, _, b1, _) = out.pop(), out.pop()
            row = ("replace", a1, row[2], b1, row[4])
        out.append(row)
    return out


def layout(element, paras, story):
    """The words of new rows or a new table laid out as they stand: rows, cells, nested tables and skipped grid columns.

    A figure in one column must never match the same figure in another, nor a
    cell's second paragraph the next cell's first.
    """
    return _shape(element, {p.element(story): normalize(p.text)[0] for p in paras})


def note_layout(raw):
    """The same for a footnote or endnote as a copy has it, from its XML."""
    root = etree.fromstring(raw)
    words = {p: normalize("".join(t.text or "" for t in p.iter(W + "t") if next(t.iterancestors(W + "p")) is p))[0] for p in root.iter(W + "p")}
    return _shape(root, words)


def _setting_look(node):
    """One formatting setting with all it says: on written as "1" or "true" or not at all is the same.
    Revision numbers and editing session marks are each file's own bookkeeping, not part of the look."""
    values = {k: v for k, v in node.attrib.items() if k != W + "id" and not etree.QName(k).localname.startswith("rsid")}
    if values.get(W + "val") in {"1", "true", "on"}:
        del values[W + "val"]
    elif values.get(W + "val") in {"false", "off"}:
        values[W + "val"] = "0"
    return etree.QName(node).localname, tuple(sorted(values.items()))


def note_look(raw):
    """How a footnote or endnote's words look, run by run: struck-out words are not the same note as plain ones."""
    out = []
    for r in etree.fromstring(raw).iter(W + "r"):
        text = "".join(t.text or "" for t in r.iter(W + "t"))
        props = r.find(W + "rPr")
        look = tuple(sorted(_setting_look(c) for c in props if isinstance(c.tag, str) and c.tag != W + "rStyle")) if props is not None else ()
        if not text:
            continue
        if out and out[-1][1] == look:
            out[-1] = (out[-1][0] + text, look)
        else:
            out.append((text, look))
    return tuple(out)


def _inside(node, tags):
    """The paragraphs and tables (or ``tags``) that belong to ``node`` itself, not to a cell or table within it."""
    for found in node.iter(*tags):
        if found is not node and next(found.iterancestors(W + "tc", W + "tbl", W + "tr"), node) is node:
            yield found


def _setting(node, properties, name):
    found = node.find(f"{W}{properties}/{W}{name}")
    return found.get(W + "val", "") if found is not None else ""


def _shape(node, words):
    tag = etree.QName(node).localname
    if tag == "p":
        return words.get(node)
    if tag == "tbl":
        return ("table", tuple(s for row in _inside(node, [W + "tr"]) if (s := _shape(row, words)) is not None))
    if tag == "tr":
        cells = tuple(_shape(cell, words) for cell in _inside(node, [W + "tc"]))
        if not any(cell[3] for cell in cells):
            return None  # a row that isn't there: struck out, or never read
        return ("row", _setting(node, "trPr", "gridBefore"), _setting(node, "trPr", "gridAfter"), cells)
    if tag == "tc":
        merged = node.find(f"{W}tcPr/{W}vMerge")
        return ("cell", _setting(node, "tcPr", "gridSpan"), merged.get(W + "val", "continue") if merged is not None else "",
                tuple(s for part in _inside(node, [W + "p", W + "tbl"]) if (s := _shape(part, words)) is not None))
    return ("block", tuple(s for part in _inside(node, [W + "p", W + "tbl"]) if (s := _shape(part, words)) is not None))


SENTENCE_END = {".", ";", "!", "?"}


def _sentences(words):
    """Where each sentence of a token list starts, and the end. A sentence starts at the first word after a full stop."""
    starts, ended = [0], False
    for at, word in enumerate(words):
        if not word.isspace():
            if ended and at:
                starts.append(at)
            ended = word in SENTENCE_END
    return [*starts, len(words)]


FIGURES = re.compile(r"\d+(?:[.,]\d+)*")
LINE_UP = 10_000  # sentences on one side times the other, beyond which the plain comparison lines them up


def _line_up(a, b, was_a=None):
    """Opcodes between two lists of sentences, lined up so that the sentences facing each other are as alike as can be:
    February's fee faces February's, not January's, and its "Pay 200." stays with it even where January now says the same.

    ``was_a``, if given, is what each sentence of ``a`` read before its tracked changes still waiting for review:
    a sentence that read like one of ``b`` is that sentence, changed since, and not a later copy of it elsewhere."""
    # Sentences the same at the start or the end face each other, unless they come more than once: the last
    # "Refund within 21 days." belongs to whichever date it follows, and the dates may have moved on.
    once_a, once_b = Counter(a), Counter(b)

    def fixed(x):
        return once_a[x] == 1 == once_b[x]

    lo = 0
    while lo < min(len(a), len(b)) and a[lo] == b[lo] and fixed(a[lo]):
        lo += 1
    hi = 0
    while hi < min(len(a), len(b)) - lo and a[-1 - hi] == b[-1 - hi] and fixed(a[-1 - hi]):
        hi += 1
    middle_a, middle_b = a[lo:len(a) - hi], b[lo:len(b) - hi]
    n, m = len(middle_a), len(middle_b)
    if n * m > LINE_UP:
        return _token_matcher(a, b).get_opcodes()
    words_a = [frozenset(x.split()) for x in middle_a]
    words_b = [frozenset(y.split()) for y in middle_b]
    figures_a = [FIGURES.sub("#", " ".join(x.split())) for x in middle_a]
    figures_b = [FIGURES.sub("#", " ".join(y.split())) for y in middle_b]
    likeness = {}

    def was(i, j):
        if was_a is None:
            return False
        before = was_a[lo + i]
        return before != " ".join(middle_a[i].split()) and before == " ".join(middle_b[j].split())

    def alike(i, j):
        if was(i, j):
            return 3.0
        # The same sentence with other figures is likely the same one: February's fee of 100 or of 200.
        # Other words make it another sentence, however many words it shares: January's fee is not February's.
        if (i, j) not in likeness:
            total = len(words_a[i]) + len(words_b[j])
            shared = 2 * len(words_a[i] & words_b[j]) / total if total else 0.0
            likeness[i, j] = 0.4 if figures_a[i] == figures_b[j] else 0.1 * shared
        return likeness[i, j]

    # A sentence the same on both sides counts most where each side has it once: "2027-02-01." marks its place,
    # "Refund within 21 days." could be any month's. Alike ones count by how much they share.
    def same(i):
        return 2.0 if fixed(middle_a[i]) else 1.0

    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j + 1] + (same(i) if middle_a[i] == middle_b[j] else alike(i, j)), best[i + 1][j], best[i][j + 1])
    pairs, i, j = [(k, k, "equal") for k in range(lo)], 0, 0
    while i < n and j < m:
        if middle_a[i] == middle_b[j] and best[i][j] == best[i + 1][j + 1] + same(i):
            pairs.append((lo + i, lo + j, "equal"))
            i, j = i + 1, j + 1
        elif middle_a[i] != middle_b[j] and best[i][j] == best[i + 1][j + 1] + alike(i, j):
            if was(i, j):
                pairs.append((lo + i, lo + j, "replace"))  # compared on its own, not with its neighbours
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    pairs += [(len(a) - hi + k, len(b) - hi + k, "equal") for k in range(hi)]
    out, i, j = [], 0, 0
    for x, y, kind in [*pairs, (len(a), len(b), None)]:
        if x > i or y > j:
            out.append(("replace" if x > i and y > j else "delete" if x > i else "insert", i, x, j, y))
        if x < len(a):
            out.append((kind, x, x + 1, y, y + 1))
        i, j = x + 1, y + 1
    return out


def _by_sentence(ta, tb, was_a=None):
    """Token opcodes, lining up whole sentences first.

    Word by word, the same sentence in two places of a schedule can match the
    wrong one when the figures around it have changed: a refund period of one
    month would land in another. A sentence that is the same on both sides
    stays with its own; only the sentences that differ are compared word by word.
    """
    sa, sb = _sentences(ta), _sentences(tb)
    if len(sa) < 3 or len(sb) < 3:
        return _token_matcher(ta, tb).get_opcodes()
    whole_a = ["".join(ta[s:e]) for s, e in zip(sa, sa[1:])]  # exactly: a space more is a change
    whole_b = ["".join(tb[s:e]) for s, e in zip(sb, sb[1:])]  # exactly: a space more is a change
    out = []
    for tag, i1, i2, j1, j2 in _line_up(whole_a, whole_b, was_a and [was_a(s, e) for s, e in zip(sa, sa[1:])]):
        a1, a2, b1, b2 = sa[i1], sa[i2], sb[j1], sb[j2]
        if tag == "equal":
            out.append(("equal", a1, a2, b1, b2))
            continue
        # As many sentences on each side, each the one facing it with other figures: compared one with one, a day rate
        # of 80 and a night rate of 40 that swapped stay two changed rates, not words moved from one to the other.
        facing = [(i1 + k, j1 + k) for k in range(i2 - i1)]
        if i2 - i1 == j2 - j1 > 1 and all(FIGURES.sub("#", whole_a[i]) == FIGURES.sub("#", whole_b[j]) for i, j in facing):
            pieces = [(sa[i], sa[i + 1], sb[j], sb[j + 1]) for i, j in facing]
        else:
            pieces = [(a1, a2, b1, b2)]
        for p1, p2, q1, q2 in pieces:
            out += [(t, x1 + p1, x2 + p1, y1 + q1, y2 + q1) for t, x1, x2, y1, y2 in _token_matcher(ta[p1:p2], tb[q1:q2]).get_opcodes()]
    joined = []
    for tag, a1, a2, b1, b2 in out:
        if a1 == a2 and b1 == b2:
            continue
        if joined and (joined[-1][0] == "equal") == (tag == "equal"):
            _, p1, _, q1, _ = joined.pop()
            a1, b1 = p1, q1
            if tag != "equal":
                tag = "replace" if a1 != a2 and b1 != b2 else "delete" if a1 != a2 else "insert"
        joined.append((tag, a1, a2, b1, b2))
    return joined


def char_opcodes(a, b, was_a=None):
    """Token-level opcodes between normalized strings, as character offsets. ``was_a``, if given, gives what a span of
    ``a`` (character offsets) read before its tracked changes still waiting for review."""
    ta, tb = tokens(a), tokens(b)
    oa, ob = [0], [0]
    for token in ta:
        oa.append(oa[-1] + len(token))
    for token in tb:
        ob.append(ob[-1] + len(token))
    return _joined([(tag, oa[i1], oa[i2], ob[j1], ob[j2])
                    for tag, i1, i2, j1, j2 in _by_sentence(ta, tb, was_a and (lambda s, e: was_a(oa[s], oa[e])))], a)


def _between_notes(b, c, nb, ib, nc, ic, said=None):
    """``char_opcodes`` for two versions of a clause, compared between the notes both have, in the same order: a note
    stays after the words it follows, and the words between two notes are compared with each other only.

    A note is known by what it says (``said``: {(side, kind, id): words}): Word numbers them afresh when one is added."""
    said = said or {}

    def known(side, notes):
        words = [said.get((side, n.kind, n.id)) for n in notes]
        return {(n.kind, w): n.offset for n, w in zip(notes, words) if w and words.count(w) == 1}

    ours, theirs = known(0, getattr(b, "notes", ())), known(1, getattr(c, "notes", ()))
    shared = sorted((to_norm(ib, ours[k]), to_norm(ic, offset)) for k, offset in theirs.items() if k in ours)
    if not shared or [y for _, y in shared] != sorted(y for _, y in shared) or len(shared) < 2:
        return char_opcodes(nb, nc)
    out, i, j = [], 0, 0
    for x, y in [*shared, (len(nb), len(nc))]:
        if x < i or y < j:
            return char_opcodes(nb, nc)
        for tag, a1, a2, b1, b2 in char_opcodes(nb[i:x], nc[j:y]):
            if out and out[-1][0] == tag == "equal":
                out[-1] = ("equal", out[-1][1], a2 + i, out[-1][3], b2 + j)
            else:
                out.append((tag, a1 + i, a2 + i, b1 + j, b2 + j))
        i, j = x, y
    return out


@dataclass
class Pairing:
    """How one copy paragraph lines up with one base paragraph."""
    base: object
    copy: object
    nb: str
    ib: list
    nc: str
    ic: list
    opcodes: list
    # Clauses that read the same lie around one only one side has, so this may be another one of them.
    doubtful: bool = False

    def base_position(self, copy_position, *, end=False):
        """Map a raw copy offset to a raw base offset; offsets inside changed text snap to the change's edge."""
        norm = to_norm(self.ic, copy_position) if copy_position < len(self.copy.text) else len(self.nc)
        for tag, a1, a2, b1, b2 in self.opcodes:
            if b1 <= norm < b2 or (norm == b2 and tag == "equal" and end) or (norm == b1 == b2):
                if tag == "equal":
                    return to_raw(self.ib, len(self.base.text), a1 + norm - b1)
                return to_raw(self.ib, len(self.base.text), a2 if end else a1)
        return len(self.base.text)


LONG_TEXT = 2_000  # words, past which sharing most of them is enough to be related
SAME_WORDS = 0.9  # a share of the words in common, in any order, that is enough at any length


def _unrelated(a, b):
    """Two whole sentences with little in common: one clause was deleted and another written in its place."""
    words_a, words_b = [w.lower() for w in WORD.findall(a)], [w.lower() for w in WORD.findall(b)]
    if min(len(words_a), len(words_b)) < SENTENCE_WORDS:
        return False
    # The words they share, in any order, bound how alike they can be; a whole table compared in order takes long.
    shared = 2 * sum((Counter(words_a) & Counter(words_b)).values()) / (len(words_a) + len(words_b))
    if shared < UNRELATED_SIMILARITY:
        return True
    if len(words_a) + len(words_b) > LONG_TEXT or shared >= SAME_WORDS:
        # Nearly all the same words, such as the day and night rates of a tariff swapped all down it: the same clause,
        # whose words in order a comparison of so many like ones may hardly match.
        return False
    return _token_matcher(words_a, words_b).ratio() < UNRELATED_SIMILARITY


def _all_new(para):
    """Was every word of the paragraph added with tracking?"""
    return bool(para.text) and getattr(para, "original", None) == ""


@lru_cache(maxsize=50_000)
def _token_counts(text):
    found = tokens(text)
    return Counter(found), len(found)


def _alike(a, b):
    # The tokens two lines share bound how alike they can be: lines with too few in common aren't compared in full.
    (count_a, size_a), (count_b, size_b) = _token_counts(a), _token_counts(b)
    if size_a + size_b and 2 * sum((count_a & count_b).values()) < PAIR_SIMILARITY * (size_a + size_b):
        return 0.0
    # Letters alone mislead: two unrelated sentences share many.
    return 0.0 if _unrelated(a, b) else similarity(a, b)


def _word_share(a, b):
    """The share of their tokens two texts have in common, in any order."""
    (ca, size_a), (cb, size_b) = _token_counts(a), _token_counts(b)
    return 2 * sum((ca & cb).values()) / (size_a + size_b) if size_a + size_b else 1.0


def _between(found, low, high):
    """The numbers in sorted ``found`` from ``low`` up to, not including, ``high``."""
    return found[bisect_left(found, low):bisect_left(found, high)]


def _best_pairs(old, new, last=(), never=()):
    """Old index -> new index, in order, choosing the pairs that are most alike overall.

    Contracts repeat themselves: the first clause that is similar enough is
    often the neighbour of the right one. New paragraphs in ``last`` are taken
    only when no other one fits, and those in ``never`` not at all.
    """
    letters = len(new) * sum(map(len, old)) + len(old) * sum(map(len, new))
    if len(old) * len(new) > EXACT_PAIRS or letters > EXACT_LETTERS:
        # Each old one is looked for a little way ahead only: as far as the two sides differ in length, and some.
        out, j, reach = {}, 0, LOOK_AHEAD + abs(len(new) - len(old))
        # Only lines that share a token with this one can be alike enough: where each token is, in order.
        holding = {}
        for k, line in enumerate(new):
            for token in set(tokens(line)) or {""}:
                holding.setdefault(token, []).append(k)
        for i, text in enumerate(old):
            end = min(len(new), j + reach)
            near = sorted({k for token in set(tokens(text)) or {""} for k in _between(holding.get(token, ()), j, end)})
            found = next(((k, score) for k in near if k not in never and (score := _alike(text, new[k])) >= PAIR_SIMILARITY), None)
            if found is None:
                continue
            # Clauses alike but for a number: the first one alike enough may be the neighbour of a new one, so a closer
            # one a little further on wins.
            match, best = found
            for k in range(match + 1, min(end, match + 1 + CLOSER_AHEAD)):
                if best < 1 and k not in never and (score := _alike(text, new[k])) > best:
                    match, best = k, score
            # And the other way: a clause on this side, new here, that reads like the next one is left unpaired.
            if best < 1 and any(_alike(old[i + d], new[match]) > best for d in range(1, CLOSER_AHEAD + 1) if i + d < len(old)):
                continue
            out[i], j = match, match + 1
        return out
    score = [[0.0 if j in never else _alike(a, b) for j, b in enumerate(new)] for a in old]
    worth = [[value * (0.1 if j in last else 1) for j, value in enumerate(row)] for row in score]
    best = [[0.0] * (len(new) + 1) for _ in range(len(old) + 1)]
    for i in range(len(old) - 1, -1, -1):
        for j in range(len(new) - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1])
            if score[i][j] >= PAIR_SIMILARITY:
                best[i][j] = max(best[i][j], worth[i][j] + best[i + 1][j + 1])
    out, i, j = {}, 0, 0
    while i < len(old) and j < len(new):
        if score[i][j] >= PAIR_SIMILARITY and best[i][j] == worth[i][j] + best[i + 1][j + 1]:
            out[i] = j
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def _slid(opcodes, a, b, doubtful=None):
    """Paragraphs only one side has, moved along the same lines on either side of them so that they start where the
    other side has nothing like them: an appendix taken out goes from its own heading, not from the last fee line of
    the appendix before it, which reads the same."""
    ops = [list(op) for op in opcodes]
    others = (set(b), set(a))
    for k in range(1, len(ops) - 1):
        tag, i1, i2, j1, j2 = ops[k]
        if tag not in {"delete", "insert"} or ops[k - 1][0] != "equal" or ops[k + 1][0] != "equal":
            continue
        side, lo, hi, other = (a, i1, i2, others[0]) if tag == "delete" else (b, j1, j2, others[1])
        before = ops[k - 1][2] - ops[k - 1][1]  # how far it can go back, and forward, along equal lines
        after = ops[k + 1][2] - ops[k + 1][1]
        shifts = []
        shift = 0
        while -shift < before and side[lo + shift - 1] == side[hi + shift - 1]:
            shift -= 1
            shifts.append(shift)
        shift = 0
        while shift < after and side[lo + shift] == side[hi + shift]:
            shift += 1
            shifts.append(shift)
        if shifts and doubtful is not None:
            # Lines that read the same on either side of it: which of them face each other is anybody's guess.
            low, high = min(0, *shifts), max(0, *shifts)
            at = j1 if tag == "delete" else i1  # where it is, on the other side
            mine, theirs = (doubtful[0], doubtful[1]) if tag == "delete" else (doubtful[1], doubtful[0])
            mine.update(range(lo + low, hi + high))
            theirs.update(range(at + low, at + high))
        if side[lo] not in other:
            continue
        good = sorted((abs(n), n) for n in shifts if side[lo + n] not in other)
        if not good:
            continue
        shift = good[0][1]
        for at in (1, 2, 3, 4):
            ops[k][at] += shift
        ops[k - 1][2] += shift
        ops[k - 1][4] += shift
        ops[k + 1][1] += shift
        ops[k + 1][3] += shift
    return [tuple(op) for op in ops if op[1] != op[2] or op[3] != op[4]]


def _unclear_runs(ops, a, b, unsure):
    """A run of lines that read alike between changes, where some of the alike lines beside it were changed but not
    line for line: any of the alike lines might be the ones kept ("Not used." four times, a clause put in above and two of
    them rewritten as one new clause)."""
    for k in range(1, len(ops) - 1):
        tag, i1, i2, j1, j2 = ops[k]
        line = a[i1] if tag == "equal" else None
        if line is None or any(x != line for x in a[i1:i2]) or ops[k - 1][0] == "equal" or ops[k + 1][0] == "equal":
            continue

        def loose(op, order, other):
            """The alike lines beside the run that this op takes out or changes, not line for line (or line for line,
            when the run's other side only puts in or takes out lines with words of the alike line, so that it could slide
            that way)."""
            t, x1, x2, y1, y2 = op
            o, p1, p2, q1, q2 = other
            if t == "replace" and x2 - x1 == y2 - y1 and (o == "replace" or not any(said & {w.lower() for w in WORD.findall(x)} for x in a[p1:p2] + b[q1:q2])):
                return []
            return list(itertools.takewhile(lambda i: a[i] == line, order))

        before, after = ops[k - 1], ops[k + 1]
        said = {w.lower() for w in WORD.findall(line)}
        low, high = loose(before, range(before[2] - 1, before[1] - 1, -1), after), loose(after, range(after[1], after[2]), before)
        if low and after[4] > after[3] or high and before[4] > before[3]:
            unsure[0].update(range(min(low, default=i1), max(high, default=i2 - 1) + 1))
            unsure[1].update(range(j1, j2))


REALIGN_CELLS = 2500  # the most line pairs one stretch is scored over
REALIGN_REWORDED = 0.7  # as alike as this, a line counts as another reworded when lining up a stretch


def _best_line_up(a, b, score):
    """(total, [(i, j)]) of the pairs of lines, in order, with the highest total score; ``score`` of 0 cannot pair."""
    n, m = len(a), len(b)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            s = score(a[i], b[j])
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + s if s else 0)
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        s = score(a[i], b[j])
        if s and best[i][j] == best[i + 1][j + 1] + s:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return best[0][0], pairs


def _realigned(opcodes, a, b):
    """Where lines that read alike stand several times, every line between them reworded can pull the line-up out of
    step: one of the alike lines then faces another further on, and the lines between read as taken out and put in.
    Over such a stretch, the line-up that pairs the most lines with themselves or their rewordings wins."""
    count_a, count_b = Counter(a), Counter(b)
    known = {}

    def score(x, y):
        if x == y:
            return 2
        if (x, y) not in known:
            alike = similarity(x, y) if x.strip() and y.strip() else 0
            known[x, y] = 1 if alike >= REALIGN_REWORDED else 0.5 if alike >= PAIR_SIMILARITY else 0
        return known[x, y]

    ops, out, k = list(opcodes), [], 0
    while k < len(ops):
        if ops[k][0] == "equal":
            out.append(ops[k])
            k += 1
            continue
        end = k  # on across lines the same on both sides that stand more than once, to the last change after them
        n = k + 1
        while n < len(ops) and (ops[n][0] != "equal" or all(count_a[line] > 1 or count_b[line] > 1 for line in a[ops[n][1]:ops[n][2]])):
            if ops[n][0] != "equal":
                end = n
            n += 1
        i1, i2, j1, j2 = ops[k][1], ops[end][2], ops[k][3], ops[end][4]
        stretch = ops[k:end + 1]
        repeated = any(count_a[line] > 1 for line in a[i1:i2]) or any(count_b[line] > 1 for line in b[j1:j2])
        if not repeated or len(stretch) < 2 or (i2 - i1) * (j2 - j1) > REALIGN_CELLS:
            out.extend(stretch)
            k = end + 1
            continue
        now = sum(2 * (op[2] - op[1]) if op[0] == "equal" else _best_line_up(a[op[1]:op[2]], b[op[3]:op[4]], score)[0]
                  for op in stretch if op[0] in {"equal", "replace"})
        total, pairs = _best_line_up(a[i1:i2], b[j1:j2], score)
        if total <= now:
            out.extend(stretch)
            k = end + 1
            continue
        i, j = i1, j1
        for pi, pj in [*((i1 + x, j1 + y) for x, y in pairs), (i2, j2)]:
            if i < pi or j < pj:
                out.append(("replace" if i < pi and j < pj else "delete" if i < pi else "insert", i, pi, j, pj))
            if pi < i2:
                out.append(("equal" if a[pi] == b[pj] else "replace", pi, pi + 1, pj, pj + 1))
            i, j = pi + 1, pj + 1
        k = end + 1
    merged = []
    for op in out:
        if merged and merged[-1][0] == op[0] and op[0] == "equal" and merged[-1][2] == op[1] and merged[-1][4] == op[3]:
            merged[-1] = ("equal", merged[-1][1], op[2], merged[-1][3], op[4])
        else:
            merged.append(tuple(op))
    return merged


TWIN_REWORDED = 0.6  # as alike as this to one of the alike lines, a line is that line reworded


def _faced(opcodes, a, b, rows=False):
    """Lines put in, lines that read alike, and one of them taken out (or the other way about): the comparison faced
    the first of the alike lines with the copy's, but the lines put in face the ones taken out. Before an ordinary
    line the comparison does this itself; before a table, at the end, or before a line changed too, it cannot."""
    ops = [list(op) for op in opcodes]
    for k in range(1, len(ops) - 1):
        (t1, i1, i2, j1, j2), (t2, e1, e2, f1, f2), (t3, k1, k2, l1, l2) = ops[k - 1], ops[k], ops[k + 1]
        if t2 != "equal":
            continue
        if t1 == "insert" and t3 in {"delete", "replace"}:
            # Only lines taken out: where the copy has a rewording of them beyond, they still face it.
            m = next((m for m in range(min(j2 - j1, k2 - k1), 0, -1) if a[e1:e2] == a[e1 + m:e2 + m]), 0)
            m = m if all(similarity(a[e1], line) < TWIN_REWORDED for line in b[l1:l2]) else 0
            # Where another line stands in for the one taken out, only a rewording of them put in (or a blank row filled
            # in) faces them: a new clause beside alike ones is a new clause.
            m = m if t3 != "replace" or rows and not WORD.search(a[e1]) or any(similarity(a[e1], line) >= TWIN_REWORDED for line in b[j1:j2]) else 0
            if m:  # the base's alike lines move along by m: the first m face what was put in
                ops[k - 1:k + 2] = [["replace", e1, e1 + m, j1, j2], ["equal", e1 + m, e2 + m, f1, f2], [t3, e2 + m, k2, l1, l2]]
        elif t1 == "delete" and t3 in {"insert", "replace"}:
            m = next((m for m in range(min(i2 - i1, l2 - l1), 0, -1) if b[f1:f2] == b[f1 + m:f2 + m]), 0)
            m = m if all(similarity(line, b[f1]) < TWIN_REWORDED for line in a[k1:k2]) else 0
            m = m if t3 != "replace" or rows and not WORD.search(b[f1]) or any(similarity(line, b[f1]) >= TWIN_REWORDED for line in a[i1:i2]) else 0
            if m:
                ops[k - 1:k + 2] = [["replace", i1, i2, f1, f1 + m], ["equal", e1, e2, f1 + m, f2 + m], [t3, k1, k2, f2 + m, l2]]
    out = []
    for tag, i1, i2, j1, j2 in ops:
        if i1 != i2 or j1 != j2:
            out.append((tag if tag != "replace" or (i1 != i2 and j1 != j2) else "delete" if i1 != i2 else "insert", i1, i2, j1, j2))
    return out


def _in_step(a, b, count_a, count_b):
    """Opcodes for two lists that keep their shared lines in step, or None.

    The lines on both sides pair in order; the rest, each found on one side only, fall in the gaps between them.
    When every line that is not where the other side has it is on one side only, that is the best line-up there is,
    found without comparing each of many repeated lines, such as a "Handling" row under each site, with all the
    others. The gaps are paired up afterwards like any other.
    """
    ops, i, j = [], 0, 0
    gap = None  # (i, j) where the current gap starts

    def close():
        if gap is not None and (gap[0] < i or gap[1] < j):
            ops.append(("replace" if gap[0] < i and gap[1] < j else "delete" if gap[0] < i else "insert", gap[0], i, gap[1], j))

    while i < len(a) or j < len(b):
        if i < len(a) and j < len(b) and a[i] == b[j]:
            close()
            gap = None
            if ops and ops[-1][0] == "equal":
                ops[-1] = ("equal", ops[-1][1], i + 1, ops[-1][3], j + 1)
            else:
                ops.append(("equal", i, i + 1, j, j + 1))
            i, j = i + 1, j + 1
            continue
        gap = gap or (i, j)
        if i < len(a) and (a[i] not in count_b or j == len(b)):  # once one side has run out, the rest is the other's own
            i += 1
        elif j < len(b) and (b[j] not in count_a or i == len(a)):
            j += 1
        else:
            return None  # a line on both sides is out of step
    close()
    return ops


def _anchored(a, b):
    """Opcodes that turn ``a`` into ``b``, keeping lines found exactly once on each side in place first.

    A line such as "Branch: Leeds" names the part it is in: when a like part is taken out before it and another
    added after, it lines up with itself, not with the line of the part before it.
    """
    count_a, count_b = Counter(a), Counter(b)
    quick = _in_step(a, b, count_a, count_b)
    if quick is not None:
        return quick
    plain = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    at_b = {line: j for j, line in enumerate(b) if count_b[line] == 1}
    pairs = [(i, at_b[line]) for i, line in enumerate(a) if count_a[line] == 1 and line in at_b]
    # Only a line that the plain line-up pairs one for one with another line, rewritten, on both sides needs it: one
    # moved is left to the moves.
    lined = [op for op in plain if op[0] == "replace" and op[2] - op[1] == op[4] - op[3]]
    in_a = {i for _, i1, i2, _, _ in lined for i in range(i1, i2)}
    in_b = {j for _, _, _, j1, j2 in lined for j in range(j1, j2)}
    if not any(i in in_a and j in in_b for i, j in pairs):  # on both sides, each paired with another line
        return plain
    # The longest run of them in the same order on both sides.
    tails, links, back = [], [], [None] * len(pairs)
    for n, (_, j) in enumerate(pairs):
        k = bisect_left(tails, j)
        back[n] = links[k - 1] if k else None
        if k == len(tails):
            tails.append(j)
            links.append(n)
        else:
            tails[k], links[k] = j, n
    anchors, n = [], links[-1] if links else None
    while n is not None:
        anchors.append(pairs[n])
        n = back[n]
    ops, i, j = [], 0, 0
    for ai, bj in [*reversed(anchors), (len(a), len(b))]:
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, a[i:ai], b[j:bj], autojunk=False).get_opcodes():
            ops.append([tag, i + i1, i + i2, j + j1, j + j2])
        if ai < len(a):
            ops.append(["equal", ai, ai + 1, bj, bj + 1])
        i, j = ai + 1, bj + 1
    merged = []
    for op in ops:
        if op[1] == op[2] and op[3] == op[4]:
            continue
        if merged and merged[-1][0] == op[0] == "equal":
            merged[-1][2], merged[-1][4] = op[2], op[4]
        else:
            merged.append(op)
    return [tuple(op) for op in merged]


def align(base_paras, copy_paras, doubtful=None):
    """Yield ("pair", b, c) / ("delete", b, None) / ("insert", after_base_or_None, c) in document order."""
    nb = [normalize(p.text)[0] for p in base_paras]
    nc = [normalize(p.text)[0] for p in copy_paras]
    previous = None
    # A clause that is already struck out has no words left, but it is no blank line.
    out = lambda p, text: f"\1{normalize(p.original)[0]}" if getattr(p, "struck_out", False) else text  # noqa: E731
    olds = [out(p, text) for p, text in zip(base_paras, nb)]
    # A moved clause still reads like the old one, but its old place is the one that was struck out.
    places = [f"\0{position}" if getattr(p, "moved_here", False) else out(p, text) for position, (p, text) in enumerate(zip(copy_paras, nc))]
    # A clause whose words were all changed with tracking still says, under them, which clause it was.
    had = set(olds)
    for k, p in enumerate(copy_paras):
        before = normalize(getattr(p, "original", p.text))[0]
        blank_filled = not before.strip() and not getattr(p, "mark_inserted", True)
        if getattr(p, "in_table", False):  # rows are lined up by their cells, as they read now
            continue
        if (before.strip() or blank_filled) and places[k] not in had and before != places[k] and before in had and not getattr(p, "struck_out", False):
            places[k] = before
    unsure = (set(), set())
    rows = any(type(p).__name__ == "Row" for p in base_paras[:1])
    ops = _faced(_slid(_realigned(_anchored(olds, places), olds, places), olds, places, unsure), olds, places, rows)
    _unclear_runs(ops, olds, places, unsure)
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            for offset in range(i2 - i1):
                if doubtful is not None and (i1 + offset in unsure[0] or j1 + offset in unsure[1]):
                    doubtful.add(id(copy_paras[j1 + offset]))
                yield "pair", base_paras[i1 + offset], copy_paras[j1 + offset]
            previous = base_paras[i2 - 1]
            continue
        if i2 - i1 == j2 - j1 and not any(_unrelated(nb[i1 + k], nc[j1 + k]) and not getattr(base_paras[i1 + k], "in_table", False)
                                          or _all_new(copy_paras[j1 + k]) and not _all_new(base_paras[i1 + k]) for k in range(i2 - i1)):
            # As many paragraphs on each side: pair them in order (a rewritten cell or heading stays one paragraph).
            for offset in range(i2 - i1):
                yield "pair", base_paras[i1 + offset], copy_paras[j1 + offset]
            previous = base_paras[i2 - 1]
            continue
        # A clause the copy marks as new is not an old clause rewritten, unless the old version already had it as new.
        added = set() if any(_all_new(p) for p in base_paras[i1:i2]) else {k for k in range(j2 - j1) if _all_new(copy_paras[j1 + k])}
        # Nor is one that stood word for word somewhere else: it was moved or copied here.
        elsewhere = {*nb[:i1], *nb[i2:]}
        moved = {k for k in range(j2 - j1) if nc[j1 + k] in elsewhere and len(nc[j1 + k].split()) >= SENTENCE_WORDS}
        partner = _best_pairs(nb[i1:i2], nc[j1:j2], moved, added)
        j = j1
        for i in range(i1, i2):
            match = partner.get(i - i1)
            if match is None:
                yield "delete", base_paras[i], None
            else:
                for k in range(j, j1 + match):
                    yield "insert", previous, copy_paras[k]
                yield "pair", base_paras[i], copy_paras[j1 + match]
                j = j1 + match + 1
            previous = base_paras[i]
        for k in range(j, j2):
            yield "insert", previous, copy_paras[k]


@dataclass
class _Whole:
    name: str
    text: str


def _section_words(view):
    body = view.stories.get("body")
    if body is None:
        return []
    out, lines = [], []
    for paragraph in body.root.iter(W + "p"):
        lines.append("".join(t.text or "" for t in paragraph.iter(W + "t")))
        if paragraph.find(f"{W}pPr/{W}sectPr") is not None:
            out.append(normalize(" ".join(lines))[0].strip())
            lines = []
    out.append(normalize(" ".join(lines))[0].strip())
    return out


def _sections_facing(base, copy):
    """{base section: copy section}, each found by its words, or else by the words most like its own, or else in order
    among those not found; or None."""
    ours, theirs = _section_words(base), _section_words(copy)
    if len(ours) < 2 or len(theirs) < 2:
        return None
    if len(ours) != len(theirs):
        # A section added or taken out: the others line up by their words, like paragraphs.
        found = {a.name: b.name for action, a, b in align([_Whole(k, t) for k, t in enumerate(ours)], [_Whole(k, t) for k, t in enumerate(theirs)])
                 if action == "pair"}
        return found if found else None
    counts = Counter(ours), Counter(theirs)
    out = {k: theirs.index(text) for k, text in enumerate(ours) if counts[0][text] == 1 and counts[1][text] == 1}
    # Reworded throughout since ("upon collection" now "upon release"): each faces the one most like it, if that one
    # is most like it in turn.
    left = [k for k in range(len(ours)) if k not in out]
    free = [k for k in range(len(theirs)) if k not in out.values()]
    alike = {(i, j): _word_share(ours[i], theirs[j]) for i in left for j in free}  # by the words they share: quick for many
    for i in left:
        j = max(free, key=lambda j: alike[i, j], default=None)
        if (j is not None and alike[i, j] >= PAIR_SIMILARITY and max(alike[k, j] for k in left) == alike[i, j]
                and sum(alike[i, x] == alike[i, j] for x in free) == 1 and sum(alike[k, j] == alike[i, j] for k in left) == 1):
            out[i] = j
    rest = [k for k in range(len(theirs)) if k not in out.values()]
    out.update(zip([k for k in range(len(ours)) if k not in out], rest))
    return out


AROUND = 3  # words before a note's number that tell it from another note that says the same


def pair_stories(base, copy, by_section=True):
    """[(base story name, copy story name)], with None for a story only one side has.

    A reviewer edits what each section shows: with ``by_section``, a header saved again under another part's name
    is still its section's. Without it, as for the current version, a part is the one with its words.

    Word renumbers footnotes when one is added, and may rename header parts, so
    notes are lined up by their words and order and never by id alone.
    """
    out = []
    kinds = list(dict.fromkeys(name.split(":")[0] for name in [*base.stories, *copy.stories]))
    for kind in kinds:
        ours = [n for n in base.stories if n.split(":")[0] == kind]
        theirs = [n for n in copy.stories if n.split(":")[0] == kind]
        if kind in {"header", "footer"}:
            # Sections moved since: each section's header faces the same section's, found by its words.
            facing = _sections_facing(base, copy)
            if facing is not None and (any(k != v for k, v in facing.items()) or len(ours) != len(theirs)):
                where = {frozenset(copy.stories[n].slots): n for n in theirs}
                found = {n: where.get(frozenset((facing.get(s), k, t) for s, k, t in base.stories[n].slots)) for n in ours}
                got = [v for v in found.values() if v is not None]
                # Every header faces its section's, or is in a section only one side has.
                if got and len(set(got)) == len(got) and all(
                        v is not None or any(s not in facing for s, _, _ in base.stories[n].slots) for n, v in found.items()):
                    out.extend(found.items())
                    out.extend((None, n) for n in theirs if n not in got)
                    continue
            # Sections in place, each part shown where it was: the same part is the same header, whatever it says now.
            if ours == theirs and all(base.stories[n].slots == copy.stories[n].slots for n in ours):
                out.extend(zip(ours, theirs))
                continue
            # Sections in place, the parts saved again under other names: each section's is the one it shows.
            slots = [{view.stories[n].slots: n for n in names} for view, names in ((base, ours), (copy, theirs))]
            if by_section and all(len(found) == len(names) and () not in found for found, names in zip(slots, (ours, theirs))) and slots[0].keys() == slots[1].keys():
                out.extend((name, slots[1][key]) for key, name in slots[0].items())
                continue
            # The sections show other parts now: one that reads word for word like one other only is that one.
            texts = [{n: "\n".join(p.text for p in view.stories[n].paras) for n in names} for view, names in ((base, ours), (copy, theirs))]
            counts = [Counter(t.values()) for t in texts]
            by_text = {t: n for n, t in texts[1].items()}
            same = {n: by_text[t] for n, t in texts[0].items() if t.strip() and counts[0][t] == 1 and counts[1][t] == 1}
            out.extend(same.items())
            ours, theirs = [n for n in ours if n not in same], [n for n in theirs if n not in same.values()]
            slots = [{view.stories[n].slots: n for n in names} for view, names in ((base, ours), (copy, theirs))]
            if all(len(found) == len(names) and () not in found for found, names in zip(slots, (ours, theirs))) and slots[0].keys() == slots[1].keys():
                out.extend((name, slots[1][key]) for key, name in slots[0].items())
                continue
        if kind not in {"footnote", "endnote"} and ours == theirs:
            out.extend(zip(ours, theirs))
            continue
        rows = [[_Whole(n, "\n".join(p.text for p in view.stories[n].paras)) for n in names]
                for view, names in ((base, ours), (copy, theirs))]
        if kind in {"footnote", "endnote"}:
            # Notes that say the same are told apart by the words their number follows.
            repeated = {t for side in rows for t, n in Counter(w.text for w in side).items() if n > 1}
            for view, side in zip((base, copy), rows):
                holders = _note_holders(view)
                for k, whole in enumerate(side):
                    if whole.text in repeated and whole.name in holders:
                        para, ref = holders[whole.name]
                        side[k] = _Whole(whole.name, f"{whole.text}\n{' '.join(para.text[:ref.offset].split()[-AROUND:])}")
        for action, a, b in align(*rows):
            out.append((a.name if action != "insert" else None, b.name if b is not None else None))
    return out


def _filled(authors, text):
    """Give a space beside someone's tracked words to that person: which of two spaces is the new one is arbitrary."""
    out = list(authors)
    for k, character in enumerate(text):
        if out[k] is None and character.isspace():
            out[k] = (authors[k - 1] if k else None) or (authors[k + 1] if k + 1 < len(authors) else None)
    return out


def _segments(authors, default):
    """Split a run of per-character authors into (start, end, author, tracked) segments."""
    out = []
    for position, author in enumerate(authors):
        tracked = author is not None
        name = author if tracked else default
        if out and out[-1][2] == name and out[-1][3] == tracked:
            out[-1][1] = position + 1
        else:
            out.append([position, position + 1, name, tracked])
    return out


class _Looks:
    """The formatting and link of each character of a paragraph, worked out once per run."""

    def __init__(self, view, story, para):
        self.package, self.para, self.cache = _details_of(view)[0], para, {}
        self.resolve = self.package.resolver(story.part)

    def at(self, position):
        """(run, look, link) of a character, or of the nearest one when the position is outside the text."""
        from foldin.formatting import look

        if not self.para.runs:
            return None, {}, ("", "")
        run = self.para.runs[max(0, min(position, len(self.para.runs) - 1))]
        if run not in self.cache:
            holder = next((a for a in run.iterancestors() if a.tag == W + "hyperlink"), None)
            link = ("", "")
            if holder is not None:
                target = holder.get(REL_ID)
                link = (self.resolve(target) if target else "", holder.get(W + "anchor") or "")
            self.cache[run] = run, look(run, self.package, self.para.style), link
        return self.cache[run]


def _format_author(run, author):
    """(who changed the formatting, when): the person Word recorded, if it was tracked."""
    change = run.find(f"{W}rPr/{W}rPrChange") if run is not None else None
    return (change.get(W + "author", ""), change.get(W + "date")) if change is not None else (author, None)


REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _look_changes(index, pairing, before, after, author):
    """Formatting and link changes on words that stay."""
    from foldin.formatting import settings_between

    base, rows = pairing.base, []
    for tag, a1, a2, b1, _ in pairing.opcodes:
        if tag != "equal":
            continue
        previous, change = None, None
        for offset in range(a2 - a1):
            at, there = pairing.ib[a1 + offset], pairing.ic[b1 + offset]
            (run, old, old_link), (new_run, new, link) = before.at(at), after.at(there)
            if (run, new_run) != previous:
                previous = run, new_run
                settings = settings_between(old, new, new_run)
                change = (settings, link if link != old_link else None, old_link, *_format_author(new_run, author)) if settings or link != old_link else None
            if change is None or base.automatic[at] and not change[0]:
                continue  # Word rewrites the links in a table of contents
            change = (change[0], None, *change[2:]) if base.automatic[at] else change
            if rows and rows[-1][2] == change and rows[-1][3] == (tag, a1) and rows[-1][4] == offset - 1:
                rows[-1][1], rows[-1][4] = at + 1, offset
            else:
                rows.append([at, at + 1, change, (tag, a1), offset])
    out = []
    for start, end, (settings, link, old_link, who, date), _, _ in rows:
        words = base.text[start:end]
        if link is not None:
            out.append(Edit(index, base.story, base.key, start, end, words, who, date, "untracked", settings, link, True, old_link))
        elif words.strip() or {"u", "highlight", "strike"} & {s.name for s in settings}:  # bold on a space shows nothing
            out.append(Format(index, base.story, base.key, start, end, settings, who, date, words))
    return out


def _pair_edits(index, pairing, author, before, after):
    base, copy = pairing.base, pairing.copy
    edits, automatic = [], 0
    if (tracked := _tracked_paragraph(base, copy)) is not None:
        for start, end, cs, ce, spans in tracked:
            _add_edits(edits, index, pairing, author, before, after, start, end, cs, ce, spans)
        return edits, automatic
    for tag, a1, a2, b1, b2 in pairing.opcodes:
        if tag == "equal":
            continue
        if all(base.automatic[k] for k in pairing.ib[a1:a2]) and all(copy.automatic[k] for k in pairing.ic[b1:b2]):
            automatic += 1  # Word refreshed a page or clause number; nobody typed this
            continue
        start, end = to_raw(pairing.ib, len(base.text), a1), to_raw(pairing.ib, len(base.text), a2)
        cs, ce = to_raw(pairing.ic, len(copy.text), b1), to_raw(pairing.ic, len(copy.text), b2)
        # Not a deletion the base has pending already: it is no part of what the copy changed here.
        pending = {(s.text, s.author) for s in getattr(base, "deleted", ())}
        spans = [s for s in copy.deleted if cs <= s.offset <= ce and (s.text, s.author) not in pending] \
            or _whole([s for s in _struck_beside(copy, cs, ce) if (s.text, s.author) not in pending], start, end)
        if not spans and cs == ce and (near := _struck_beside(copy, cs, ce)):
            # Struck out across a run of spaces, which the comparison reads as one: as long as they fit exactly there.
            moved = _where_struck(base.text, copy.text, start, end, cs, ce, near)
            if base.text[moved[0]:moved[1]] == "".join(s.text for s in near):
                spans = near
        others = [(to_raw(pairing.ib, len(base.text), o[1]), to_raw(pairing.ib, len(base.text), o[2])) for o in pairing.opcodes if o[0] != "equal"]
        theirs_too = [(to_raw(pairing.ic, len(copy.text), o[3]), to_raw(pairing.ic, len(copy.text), o[4])) for o in pairing.opcodes if o[0] != "equal"]
        around, opened = _around_open(base, copy, start, end, cs, ce)
        first = len(edits)
        pieces = [part for side in around for piece in _by_control(base, copy, *side, others, theirs_too) for part in _at_kept_notes(base, copy, *piece)]
        if len(around) > 1:
            spans = [s for s in copy.deleted if any(c1 <= s.offset <= c2 for _, _, c1, c2 in around) and (s.text, s.author) not in pending]
        for piece, inside in zip(pieces, _spans_of(base.text, pieces, spans)):
            for start2, end2, cs2, ce2, spans2 in _tracked_pieces(base.text, copy, *piece, inside):
                _add_edits(edits, index, pairing, author, before, after, start2, end2, cs2, ce2, spans2)
        if opened is not None and opened != author:
            # Words typed beside or among words somebody else put in and nobody has accepted yet are the copy's own,
            # whoever Word says inserted them: that person's words are those the current version has open already.
            edits[first:] = [replace(e, author=author, date=None, origin="untracked") if e.author == opened and e.text and e.origin == "tracked" else e
                             for e in edits[first:]]
    return edits, automatic


def _at_kept_notes(base, copy, start, end, cs, ce):
    """A change with a note number the clause had already among its new words, in two: the words before the number go
    before it, and the rest after it, as in the copy."""
    had = {(n.kind, n.id): n.offset for n in getattr(base, "notes", ())}
    for note in getattr(copy, "notes", ()):
        at = had.get((note.kind, note.id))
        if at is not None and cs < note.offset < ce and start <= at <= end:
            return [*_trimmed(base, copy, start, at, cs, note.offset), *_at_kept_notes(base, copy, at, end, note.offset, ce)]
    return [(start, end, cs, ce)]


def _trimmed(base, copy, start, end, cs, ce):
    """A part of a change, without what reads the same at either end: [] when it all does."""
    while start < end and cs < ce and base.text[start] == copy.text[cs]:
        start, cs = start + 1, cs + 1
    while start < end and cs < ce and base.text[end - 1] == copy.text[ce - 1]:
        end, ce = end - 1, ce - 1
    return [(start, end, cs, ce)] if start < end or cs < ce else []


def _control_spans(para):
    """[(content control id, start, end)] for the inline controls of a paragraph, empty ones included (at their place).
    Of controls inside others, the innermost: the one around them holds its own words only between them."""
    runs = para.runs
    first = next((r for r in runs if r is not None), None)
    element = next(first.iterancestors(W + "p"), None) if first is not None else None
    if element is None or next(element.iter(W + "sdt"), None) is None:  # most paragraphs have none: no need to read on
        return []
    order = {node: k for k, node in enumerate(element.iter())}
    # Once over the letters: the controls around each one's run, and where each run stands.
    reach, around, places = {}, {}, []
    for k, run in enumerate(runs):
        if run is None:
            continue
        if run not in around:
            around[run] = tuple(run.iterancestors(W + "sdt"))
        for control in around[run]:
            reach.setdefault(control, [k, k])[1] = k
        places.append(order.get(run, -1))
    out = []
    for control in element.iter(W + "sdt"):
        name = control_name(control)
        if (name is None or next(control.iterancestors(W + "p"), None) is not element or control.find(f"{W}sdtContent/{W}p") is not None
                or control.find(f".//{W}sdtContent//{W}sdt") is not None):
            continue
        if control in reach:
            out.append((name, reach[control][0], reach[control][1] + 1))
        else:
            at = bisect_left(places, order[control])  # the letters before it
            out.append((name, at, at))
    return out


def _around_open(base, copy, start, end, cs, ce):
    """A change beside or around words somebody inserted with tracking that the current version still has open, and the
    copy still has the same: the comparison may read them as taken out and put in again. They stay where they are, and
    the change is what is on either side of them."""
    def runs(view, a, b):  # [(start, end, who)] of each run of tracked words that touches a to b, its spaces left out
        by, text = view.inserted_by, view.text
        lo, hi = a, b  # past the spaces on either side, and one more
        while lo > 0 and text[lo - 1].isspace():
            lo -= 1
        while hi < len(text) and text[hi].isspace():
            hi += 1
        lo, hi = max(0, lo - 1), min(len(by), hi + 1)
        while lo > 0 and by[lo - 1] is not None and by[lo - 1] == by[lo]:
            lo -= 1
        while 0 < hi < len(by) and by[hi] is not None and by[hi] == by[hi - 1]:
            hi += 1
        out = []
        for s, e, who in _runs_by(by[lo:hi], text[lo:hi]):
            words = text[lo + s:lo + e]
            if words.strip():
                first = lo + s + len(words) - len(words.lstrip())
                out.append((first, first + len(words.strip()), who))
        return out

    if not runs(base, start, end):
        return [(start, end, cs, ce)], None
    # As far as the open words beside the change reach, where the copy reads the same there.
    for s, e, _ in runs(base, start, end):
        if s < start <= cs and base.text[s:start] == copy.text[cs - (start - s):cs]:
            cs, start = cs - (start - s), s
        if e > end and base.text[end:e] == copy.text[ce:ce + (e - end)]:
            ce, end = ce + (e - end), e
    # The same open words in the copy, perhaps with more typed among them: those are the copy's own.
    found = [(s, e, c1 + at, c1 + at + e - s, who) for s, e, who in runs(base, start, end) if start <= s and e <= end
             for c1, c2, who2 in runs(copy, cs, ce) if who2 == who and cs <= c1 and c2 <= ce
             and copy.text[c1:c2].count(base.text[s:e]) == 1 and (at := copy.text[c1:c2].find(base.text[s:e])) >= 0]
    if len(found) != 1:
        return [(start, end, cs, ce)], None
    s, e, c1, c2, who = found[0]
    out = []
    for a1, a2, b1, b2 in ((start, s, cs, c1), (e, end, c2, ce)):
        while a1 < a2 and b1 < b2 and base.text[a1] == copy.text[b1]:  # what is the same at either end stays
            a1, b1 = a1 + 1, b1 + 1
        while a1 < a2 and b1 < b2 and base.text[a2 - 1] == copy.text[b2 - 1]:
            a2, b2 = a2 - 1, b2 - 1
        by = base.inserted_by
        if b1 == b2:  # taken out: by the same words a step along, clear of the open words, if they are among them
            while 0 < a1 and any(by[a1:a2]) and by[a1 - 1] is None and base.text[a1 - 1] == base.text[a2 - 1] and by[a2 - 1] is not None:
                a1, a2, b1, b2 = a1 - 1, a2 - 1, b1 - 1, b2 - 1
        if a1 == a2:  # put in among the open words: the same words a step back, before them
            while 0 < a1 < len(by) and by[a1 - 1] is not None and by[a1] == by[a1 - 1] and b1 > 0 and copy.text[b1 - 1] == copy.text[b2 - 1]:
                a1, a2, b1, b2 = a1 - 1, a2 - 1, b1 - 1, b2 - 1
        if a1 < a2 or b1 < b2:
            out.append((a1, a2, b1, b2))
    return out, who


def _spans_of(old, pieces, spans):
    """The struck-out spans of each piece of a change. Struck words all sit at one place in the copy, so the place alone
    does not say which piece they belong to: in order, each piece takes the spans that spell its own words."""
    if len(pieces) == 1:
        return [spans]
    near = [[s for s in spans if piece[2] <= s.offset <= piece[3]] for piece in pieces]
    out, k = [], 0
    for (a1, a2, _, _), inside in zip(pieces, near):
        took, j = [], k
        while j < len(spans) and len("".join(s.text for s in took)) < a2 - a1:
            took.append(spans[j])
            j += 1
        if took and "".join(s.text for s in took) == old[a1:a2] and all(s in inside for s in took):
            out.append(took)
            k = j
        else:
            out.append(inside)
    return out


def _by_control(base, copy, start, end, cs, ce, others=(), theirs_too=()):
    """A change across the edges of content controls, such as a currency, an amount and the words after them rewritten
    together, one piece in each control and one in the words between them: each control's new words replace its old
    ones, and no others. ``others``: the base's other changed places, which the pieces must stay clear of."""
    whole = [(start, end, cs, ce)]
    ours, theirs = _control_spans(base), _control_spans(copy)
    names = [n for n, _, _ in ours]
    if not ours or names != [n for n, _, _ in theirs] or len(set(names)) != len(names):
        return whole

    def touched(spans, a, b):
        return [k for k, (_, s, e) in enumerate(spans) if s <= b and e >= a and (s < e or a <= s <= b)]

    hit = sorted(set(touched(ours, start, end)) | set(touched(theirs, cs, ce)))
    inside_one = len(hit) == 1 and ours[hit[0]][1] <= start and end <= ours[hit[0]][2] and theirs[hit[0]][1] <= cs and ce <= theirs[hit[0]][2]
    if not hit or inside_one:
        return whole
    # To the edges of each control it touches, on both sides: then the words of each are compared with its own.
    lo, hi = min(start, ours[hit[0]][1]), max(end, ours[hit[-1]][2])
    clo, chi = min(cs, theirs[hit[0]][1]), max(ce, theirs[hit[-1]][2])
    if 0 <= cs - (start - lo) and ce + (hi - end) <= len(copy.text) and base.text[lo:start] == copy.text[cs - (start - lo):cs] \
            and base.text[end:hi] == copy.text[ce:ce + hi - end]:
        # The words taken in on the base's side are the same in the copy: its side takes in as many.
        clo, chi = min(cs - (start - lo), clo), max(ce + (hi - end), chi)
    if any(lo <= a < hi or lo < b <= hi for a, b in others if (a, b) != (start, end)):
        return whole
    if any(clo <= a < chi or clo < b <= chi for a, b in theirs_too if (a, b) != (cs, ce)):  # nor the copy's
        return whole

    def cut(spans, a, b):  # (name, start, end) for each control and each stretch between them
        out, at = [], a
        for k in hit:
            name, s, e = spans[k]
            out.append((None, at, s))
            out.append((name, s, e))
            at = e
        out.append((None, at, b))
        return out

    pieces = []
    for (_, a1, a2), (_, b1, b2) in zip(cut(ours, lo, hi), cut(theirs, clo, chi)):
        while a1 < a2 and b1 < b2 and base.text[a1] == copy.text[b1]:  # what is the same at either end stays
            a1, b1 = a1 + 1, b1 + 1
        while a1 < a2 and b1 < b2 and base.text[a2 - 1] == copy.text[b2 - 1]:
            a2, b2 = a2 - 1, b2 - 1
        if a1 < a2 or b1 < b2:
            pieces.append((a1, a2, b1, b2))
    return pieces or whole


def _add_edits(edits, index, pairing, author, before, after, start, end, cs, ce, spans):
    """The edits that turn base.text[start:end] into copy.text[cs:ce]."""
    from foldin.formatting import settings_between

    base, copy = pairing.base, pairing.copy
    start, end, cs, ce = _where_struck(base.text, copy.text, start, end, cs, ce, spans)
    if start == end and cs < ce and not spans:
        start, end, cs, ce = _into_its_control(copy, start, cs, ce, base)
    # A retyped phrase keeps some of its words, so the deletion may sit a few words away from the word that differs.
    # Text next to the gap that someone inserted with tracking shows who made the change.
    # Not an insertion the base has pending already: that person didn't touch these words now.
    known = set(base.inserted_by[max(0, start - 1):end + 1])
    beside = [a for a in copy.inserted_by[max(0, cs - 1):ce + 1] if a is not None and a not in known]
    if any(a is None and not ch.isspace() for a, ch in zip(copy.inserted_by[cs:ce], copy.text[cs:ce])):
        beside = []  # the copy's own untracked words replace these: the deletion is the copy's too
    deleter = (spans[0].author, spans[0].date, "tracked") if spans else (beside[0], None, "tracked") if beside else (author, None, "untracked")
    segments = _segments(_filled(copy.inserted_by[cs:ce], copy.text[cs:ce]), author)
    if not segments:
        edits.append(Edit(index, base.story, base.key, start, end, "", deleter[0], deleter[1], deleter[2], struck=_struck_by(base.text, start, end, spans)))
        return
    # A footnote number at this place: do the new words follow it in the copy?
    past_note = start == end and any(cs - 1 <= n.offset <= cs for n in copy.notes)
    first = segments[0]
    if start != end and first[2] != deleter[0]:
        edits.append(Edit(index, base.story, base.key, start, end, "", deleter[0], deleter[1], deleter[2], struck=_struck_by(base.text, start, end, spans)))
        start = end
    for s, e, name, tracked in segments:
        for s2, e2 in _same_look(copy, after, cs + s, cs + e):
            # New words look like the first word they replace, or the word before them, unless the copy says otherwise.
            _, old, old_link = before.at(start if start != end else start - 1)
            run, new, link = after.at(next((k for k in range(s2, e2) if not copy.text[k].isspace()), s2))
            # The new words are written after the last word they replace, which may be in another link than the first.
            same_link = link == old_link and (start == end or before.at(end - 1)[2] == link)
            edits.append(Edit(index, base.story, base.key, start, end, copy.text[s2:e2], name, None, "tracked" if tracked else "untracked",
                              settings_between(old, new, run), None if same_link else link, past_note=past_note,
                              control=_inline_control(copy, s2, e2),
                              notes=tuple((n.offset - s2, f"{n.kind}:{n.id}") for n in copy.notes
                                            # between two pieces of the new words: after the first
                                            if s2 < n.offset < e2 or n.offset == s2 == cs and start != end or n.offset == e2 < ce),
                              struck=_struck_by(base.text, start, end, spans) if start != end else ()))
            start = end


def _new_before(pairing, offset):
    """The copy's new words before ``offset``, when it is part way through words the copy added or rewrote."""
    norm = to_norm(pairing.ic, offset) if offset < len(pairing.copy.text) else len(pairing.nc)
    for tag, _, _, b1, b2 in pairing.opcodes:
        if tag != "equal" and b1 < norm < b2:
            return pairing.copy.text[to_raw(pairing.ic, len(pairing.copy.text), b1):offset]
    return ""


def _struck_words_by(para):
    """Who took a struck-out clause out: whoever struck its words, if one person did, or else its paragraph mark."""
    authors = {span.author for span in para.deleted if span.text.strip()}
    return next(iter(authors)) if len(authors) == 1 else para.mark_deleted_by


def _into_its_control(copy, start, cs, ce, base=None):
    """New words with a space at one end may be read a character either way, " flood" or "flood ": the way that has no
    note number among them, starts and ends on characters somebody tracked, or has them all in a content control of
    the copy, is where they belong."""
    text, by = copy.text, copy.inserted_by

    def tracked_ends(a, b):  # tracked words start and end on tracked characters
        return by[a] is not None and by[b - 1] is not None

    # A note number the paragraph had already is before the new words or after them, not among them; a new one may be.
    kept = {(n.kind, n.id) for n in getattr(base, "notes", ())}

    def clear_of_notes(a, b):
        return not any(a < n.offset < b for n in copy.notes if (n.kind, n.id) in kept)

    wants = [lambda a, b: _inline_control(copy, a, b) is not None]
    if any(by[k] is not None for k in range(cs, ce)):
        wants.insert(0, tracked_ends)
    if not clear_of_notes(cs, ce):
        wants.insert(0, clear_of_notes)
    for want in wants:
        if want(cs, ce):
            break
        for d in (1, -1, 2, -2):
            fits = text[cs:cs + d] == text[ce:ce + d] if d > 0 else text[cs + d:cs] == text[ce + d:ce]
            if 0 <= cs + d and ce + d <= len(text) and fits and want(cs + d, ce + d):
                return start + d, start + d, cs + d, ce + d
    return start, start, cs, ce


def _inline_control(para, start, end):
    """The id of the content control within the line that all of ``para.text[start:end]`` is in, or None."""
    found = set()
    for run in para.runs[start:end]:
        holder = next((a for a in run.iterancestors(W + "sdt", W + "p") if a.tag == W + "sdt"), None) if run is not None else None
        found.add(control_name(holder) if holder is not None else None)
    return found.pop() if len(found) == 1 else None


def _tracked_pieces(old_text, copy, start, end, cs, ce, spans):
    """A change the comparison sees as one, split into what each person did with tracking.

    "500" to "560" may be Ben striking out a "0" and putting in a "6", inside a word nobody else touched: when the
    copy, its tracked changes undone, reads as the base here, each tracked insertion and deletion is a change of its
    own, by whoever made it.
    """
    whole = [(start, end, cs, ce, spans)]
    if not spans and all(a is None for a in copy.inserted_by[cs:ce]):
        return whole

    def undone(spans, cs, ce):
        return _undone(copy, spans, cs, ce)

    at, before = undone(spans, cs, ce)
    if before != old_text[start:end] and before.startswith(old_text[start:end]) and end > start:
        # The comparison may stop part way through somebody's tracked change, "500 per unit" for "750 per unit" read as
        # "500" for "750": to its end, the change may read true.
        far = ce
        # To the end of that person's words, not into another's.
        who = copy.inserted_by[ce - 1] if ce > cs else copy.inserted_by[ce] if ce < len(copy.text) else None
        while far < len(copy.text) and copy.inserted_by[far] is not None and who in (None, copy.inserted_by[far]):
            far += 1
        wider = [s for s in copy.deleted if cs <= s.offset <= far]
        at, before = undone(wider, cs, far)
        people = {s.author for s in wider} | set(copy.inserted_by[cs:far])
        if far == ce or old_text[start:start + len(before)] != before or len(people - {None}) < 2:  # only to tell people apart
            return whole
        end, ce, spans = start + len(before), far, wider
    elif before != old_text[start:end]:
        return whole
    return _split_tracked(copy, at, start, cs, ce) or whole


def _undone(copy, spans, cs, ce, by=None):
    """Where each of ``spans`` is struck out, and copy.text[cs:ce] as it read before its tracked changes. ``by``: who
    inserted each character, when not all of copy.inserted_by is to be undone."""
    by = copy.inserted_by if by is None else by
    at = {}
    for span in spans:
        at.setdefault(span.offset, []).append(span)
    before = "".join(["".join(s.text for s in at.get(k, ())) + ("" if by[k] else copy.text[k]) for k in range(cs, ce)])
    return at, before + "".join(s.text for s in at.get(ce, ()))


def _runs_by(by, text):
    """[(start, end, who)] for each run of characters one person inserted."""
    out, k = [], 0
    while k < len(by):
        if by[k] is None:
            k += 1
            continue
        end = k
        while end < len(by) and by[end] == by[k]:
            end += 1
        out.append((k, end, by[k]))
        k = end
    return out


def _split_tracked(copy, at, start, cs, ce, by=None):
    """copy.text[cs:ce], which reads as the base from ``start`` with its tracked changes undone, in one change for each
    run of tracked changes: (base start, base end, copy start, copy end, struck-out spans)."""
    # Tracked changes side by side are one change, whoever made them: what each person did is told apart within it.
    # Characters nobody touched between them make them separate changes.
    pieces, b, k = [], start, cs
    by = copy.inserted_by if by is None else by

    def add(b1, b2, k1, k2, struck):
        last = pieces[-1] if pieces else None
        # A deletion after an insertion starts another change: Ben's "5" to "8" then Cara's "00" to "25" are two.
        if last is not None and last[1] == b1 and last[3] == k1 and not (struck and last[3] > last[2]):
            last[1], last[3], last[4] = b2, k2, last[4] + struck
        else:
            pieces.append([b1, b2, k1, k2, struck])

    while k <= ce:
        for span in at.get(k, ()):
            add(b, b + len(span.text), k, k, [span])
            b += len(span.text)
        if k == ce:
            break
        if by[k] is None:
            b, k = b + 1, k + 1
            continue
        add(b, b, k, k + 1, [])
        k += 1
    return [tuple(p) for p in pieces]


def _tracked_paragraph(base, copy):
    """The changes to a paragraph that differs from the base only by tracked changes two or more people made, each
    run of them on its own, or None. The comparison alone may join one person's change to the next."""
    # The base's own changes still open are in the copy too: they are no part of what the copy changed.
    open_ins = {(who, base.text[s:e]) for s, e, who in _runs_by(base.inserted_by, base.text)}
    open_del = {(span.text, span.author) for span in getattr(base, "deleted", ())}
    by = list(copy.inserted_by)
    for s, e, who in _runs_by(copy.inserted_by, copy.text):
        if (who, copy.text[s:e]) in open_ins:
            by[s:e] = [None] * (e - s)
    spans = [span for span in copy.deleted if (span.text, span.author) not in open_del]
    if len(({s.author for s in spans} | set(by)) - {None}) < 2:
        return None
    at, before = _undone(copy, spans, 0, len(copy.text), by)
    if before != base.text:
        return None
    return _split_tracked(copy, at, 0, 0, len(copy.text), by)


def _struck_beside(copy, start, end):
    """Tracked deletions just across a space from where the comparison put a deletion.

    Word takes out a word with the space after it; the comparison may take the space before it instead.
    """
    while start > 0 and copy.text[start - 1].isspace():
        start -= 1
    while end < len(copy.text) and copy.text[end].isspace():
        end += 1
    return [s for s in copy.deleted if start <= s.offset <= end]


def _whole(spans, start, end):
    """Tracked deletions that make up all of base[start:end], so their names can stand for all of it."""
    return spans if len("".join(s.text for s in spans)) == end - start else []


# How far the comparison may have shifted a deletion from what people struck out: the spaces at either end.
SHIFT = 8


def _struck_by(text, start, end, spans):
    """Who struck out which part of text[start:end], when several people did and their struck-out words are
    exactly this deletion: (how many characters, who, when), left to right. The deletion itself stays one change."""
    if len({s.author for s in spans}) < 2 or text[start:end] != "".join(s.text for s in spans):
        return ()
    return tuple((len(s.text), s.author, s.date) for s in spans)


def _spaces_before(text, at):
    return text[:at][len(text[:at].rstrip()):]


def _spaces_after(text, at):
    return text[at:][:len(text[at:]) - len(text[at:].lstrip())]


def _where_struck(old, new, start, end, cs, ce, spans):
    """Where several people's struck-out words really are, when the comparison put the deletion a few spaces off.

    The same words a few places along leave the same text; new words can take in the spaces on either side.
    """
    joined = "".join(s.text for s in spans)
    if not spans or old[start:end] == joined:
        return start, end, cs, ce
    if cs == ce and len({s.offset for s in spans}) == 1 and old[start:end].split() == joined.split():
        # Where the copy says they were: the comparison may take a space more or less where spaces were run together.
        # The spaces on either side must be those the copy has there.
        there, size = spans[0].offset, len(joined)
        for at in sorted(range(max(0, start - SHIFT), min(len(old) - size, start + SHIFT) + 1), key=lambda a: abs(a - start)):
            if (old[at:at + size] == joined and _spaces_before(old, at) == _spaces_before(new, there)
                    and _spaces_after(old, at + size) == _spaces_after(new, there)):
                return at, at + size, there, there
    if len({s.author for s in spans}) < 2:
        return start, end, cs, ce
    if cs == ce:
        left = old[:start] + old[end:]
        for at in range(max(0, start - SHIFT), min(len(old) - len(joined), start + SHIFT) + 1):
            if old[at:at + len(joined)] == joined and old[:at] + old[at + len(joined):] == left:
                return at, at + len(joined), cs + at - start, cs + at - start
        return start, end, cs, ce
    for before in range(min(SHIFT, start, cs) + 1):
        for after in range(SHIFT + 1):
            s, e = start - before, end + after
            if (old[s:e] == joined and not old[s:start].strip() and not old[end:e].strip()
                    and new[cs - before:cs] == old[s:start] and new[ce:ce + after] == old[end:e]):
                return s, e, cs - before, ce + after
    return start, end, cs, ce


def _same_look(copy, looks, start, end):
    """Split new text where its formatting or link changes. Spaces go with the words before them."""
    out = []
    for position in range(start, end):
        _, look, link = looks.at(position)
        if out and (out[-1][2] == (look, link) or copy.text[position].isspace()):
            out[-1][1] = position + 1
        elif out and not copy.text[out[-1][0]:out[-1][1]].strip():
            out[-1][1:] = [position + 1, (look, link)]
        else:
            out.append([position, position + 1, (look, link)])
    return [(s, e) for s, e, _ in out]


def _comment_key(comment, view_paras):
    # The anchored text is left out: a reviewer editing commented text must not duplicate the comment.
    return comment.author, normalize(comment.text)[0]


def _alternatives(found):
    """Inside a clash Foldin wrote, each person's insertion replaces the clashing text.

    Foldin writes a clash as one deletion in everybody's name, followed by each
    person's insertion. Read back, they seem to add to text that somebody else
    deleted; this restores each person's own replacement.
    """
    out = []
    for item in found:
        if isinstance(item, Edit) and item.start == item.end and item.text:
            owner = next((o for o in found if isinstance(o, Edit) and o is not item and o.author != item.author
                          and o.start < o.end == item.start), None)
            if owner is not None:
                item = replace(item, start=owner.start)
        out.append(item)
    people = {i.author for i in found if isinstance(i, Edit) and i.text}
    for item in [i for i in out if isinstance(i, Edit) and not i.text]:
        rest = sharers(item.author, people)
        if rest is not None:  # what is left of the name is whoever only deleted the text
            out[out.index(item):out.index(item) + 1] = [replace(item, author=rest)] if rest else []
    return out


def _rejoined(steps, removed):
    """Steps in which a clause Foldin wrote as deleted by everybody, then added again as one person has it, is that person's edit."""
    steps, out = list(steps), []
    while steps:
        step = steps.pop(0)
        if step.action not in {"delete", "insert"}:
            out.append(step)
            continue
        run = [step]
        while steps and steps[0].action in {"delete", "insert"}:
            run.append(steps.pop(0))
        for gone in [s for s in run if s.action == "delete"]:
            joint = removed.get(normalize(gone.base.text)[0])
            added = [s for s in run if s.action == "insert" and len(set(s.copy.inserted_by)) == 1 and sharers(joint, s.copy.inserted_by[:1]) is not None]
            if not joint or not added:
                continue
            rest = sharers(joint, {s.copy.inserted_by[0] for s in added})
            at = run.index(gone)
            run = [s for s in run if s is not gone and s not in added]
            run[at:at] = [*([replace(gone, author=rest)] if rest else []), *(replace(s, action="pair", base=gone.base) for s in added)]
        out += run
    return out


def _all_automatic(para):
    return bool(para.text.strip()) and all(a for a, c in zip(para.automatic, para.text) if not c.isspace())


def styles_on_words(element):
    """The paragraph styles in ``element``, and the character styles of runs with words: a comment or footnote mark's own style
    is one Word knows anyway."""
    for style in element.iter(W + "pStyle", W + "rStyle"):
        run = style.getparent().getparent()
        if style.tag == W + "pStyle" or run.find(W + "t") is not None:
            yield style


def _section_layout(view):
    """Which sections share a header or footer, kind by kind: Word lets a section show the one before it or its own.

    None when the sections can't be compared (no body, or no headers and footers at all).
    """
    body = view.stories.get("body")
    if body is None:
        return None
    count = sum(1 for _ in body.root.iter(W + "sectPr"))
    slots = {}
    for name, story in view.stories.items():
        for section, kind, kind_type in getattr(story, "slots", ()):
            slots[section, kind, kind_type] = name
    if not slots:
        return None
    out = []
    for kind in sorted({(k, t) for _, k, t in slots}):
        shown, groups, last = [], {}, None
        for section in range(count):
            last = slots.get((section, *kind), last)  # a section without its own shows the one before it
            shown.append(groups.setdefault(last, len(groups)))
        out.append((kind, tuple(shown)))
    return tuple(out)


def missing_styles(item, view):
    """The styles a new clause is in that ``view`` doesn't have."""
    package = _details_of(view)[0]
    styles = [s.get(W + "val") for s in styles_on_words(etree.fromstring(item.source_xml))]
    return list(dict.fromkeys(s for s in styles if not package.has_style(s)))


def _details_of(view):
    """The package and paragraph details of a view, read once."""
    from foldin.leftovers import Package, details

    if "details" not in view.cache:
        package = Package(view.raw)
        view.cache["details"] = (package, details(view, package))
    return view.cache["details"]


def _links_in(element, package, part):
    """((relationship id, address) of every outside link in ``element``, whether it also needs parts of the copy's file)."""
    links, inside = {}, False
    for node in element.iter():
        for key, rel_id in node.attrib.items() if isinstance(node.tag, str) else ():
            if key.startswith(REL_ID[:-2]):
                target, external = package.relationships(part).get(rel_id, ("", False))
                if external and node.tag == W + "hyperlink":
                    links[rel_id] = target
                else:
                    inside = True
    return tuple(sorted(links.items())), inside


def _note(view, package, kind, note_id):
    story = view.stories.get(f"{kind}:{note_id}")
    if story is None:
        return None
    return Note(kind, note_id, " ".join(p.text for p in story.paras), etree.tostring(story.root, with_tail=False),
                _links_in(story.root, package, story.part)[0])


def _numbers(package):
    """Abstract list -> the list ids that use it."""
    out = {}
    for number, (abstract, _) in package.nums.items():
        out.setdefault(abstract, []).append(number)
    return out


def changes_for(input: int, base, copy, *, author: str, signed: str = SIGNED) -> ChangeSet:
    from foldin.formatting import NOT_CARRIED, describe, layout_between, paragraph_state
    from foldin.leftovers import document_changes, paragraph_changes, table_layout_changed
    from foldin.structure import line_up, newly_struck

    edits, others, unsupported, pairings, insert_anchor, struck_at, unclear = [], [], [], {}, {}, {}, set()
    both_new = {c.para_key for c in copy.comments if ours(c, signed) and NEW_HERE in c.text}
    clashes = {c.para_key for c in copy.comments if ours(c, signed)}
    (base_package, before), (copy_package, after_details) = _details_of(base), _details_of(copy)
    base_lists, paired, waiting = Counter(), [], []
    automatic = spacing = typography = 0
    holders = [_note_holders(view) for view in (base, copy)]
    said = {(side, *name.split(":", 1)): normalize(" ".join(p.text for p in story.paras))[0]
            for side, view in enumerate((base, copy)) for name, story in view.stories.items() if name.startswith(("footnote:", "endnote:"))}
    # A note whose reference was deleted with tracking is still in the file, but it is gone from the page.
    paired_stories = pair_stories(base, copy)
    as_copy = {a: b for a, b in paired_stories if a is not None and b is not None}
    stories = [(a, None) if a in holders[0] and b is not None and b.startswith(("footnote", "endnote")) and b not in holders[1] else (a, b)
               for a, b in paired_stories]
    bookmarks = {n.get(W + "name") for story in base.stories.values() for n in story.root.iter(W + "bookmarkStart")}
    removed_notes, new_notes = [], []

    def report(story, key, kind, wording, detail=""):
        unsupported.append(Unsupported(input, story, key, f"{kind} by {author}", wording, detail))

    sections = _section_layout(base), _section_layout(copy)
    if None not in sections and sections[0] != sections[1]:
        report("body", None, "Header or footer change", "", "which header or footer a section shows")

    def carried(settings):
        """Can the formatting be carried, or does it hide words or need a style the document doesn't have?"""
        return not any(s.name in NOT_CARRIED or s.name == "rStyle" and s.new and not base_package.has_style(s.new) for s in settings)

    def linkable(link):
        return not link or link[0] or not link[1] or link[1] in bookmarks

    def keep(found, text):
        """Put a paragraph's changes on the list, reporting formatting and links that can't be carried."""
        for item in found:
            if isinstance(item, Format):
                if carried(item.settings):
                    others.append(item)
                else:
                    report(item.story, item.para_key, "Formatting change", text, describe(item.settings))
                continue
            if not carried(item.settings):
                report(item.story, item.para_key, "Formatting change", text, describe(item.settings))
                item = replace(item, settings=())
            if not linkable(item.link):
                report(item.story, item.para_key, "Link change", text, "#" + item.link[1])
                if item.relink:
                    continue
                item = replace(item, link=None)
            edits.append(item)

    def insertion(story, copy_story, step, kind, element, paras, tracked):
        """New paragraphs, a new row or a new table, with the footnotes and links it needs."""
        after = step.base.key if step.base is not None else None
        numbers, lists = _numbers(base_package), {}
        for para in paras:
            insert_anchor[para.key] = after
        words = " | ".join(p.text for p in paras if p.text.strip() or kind != "para")  # empty cells keep their place
        if kind == "para" and _all_automatic(paras[0]):
            return 1
        links, inside = _links_in(element, copy_package, copy_story.part)
        if inside or any(p.objects for p in paras):
            report(story, after, "Image change", words)
            return 0
        for para in paras:
            new = after_details[para.key]
            if new.list_id:
                level = para.level or "0"
                options = sorted(numbers.get(known.get(new.list_id, new.list_id), []), key=lambda n: n != para.list_number)
                lists[para.list_number] = next((n for n in options if base_package.level(n, level) == new.numbering), None)
                if lists[para.list_number] is None:
                    report(story, after, "Numbering change", para.text)
            elif para.list_number == "0":
                lists["0"] = "0"  # the style's number is switched off here
        source = deepcopy(element)
        for properties in [n for n in source.iter(W + "pPr") if n.find(f"{W}numPr/{W}numId") is not None]:
            number = properties.find(f"{W}numPr/{W}numId")
            if lists.get(number.get(W + "val"), ""):
                number.set(W + "val", lists[number.get(W + "val")])
            elif number.get(W + "val") in lists:  # better no number than a place in somebody else's list
                properties.remove(properties.find(W + "numPr"))
        notes = tuple(n for p in paras for ref in p.notes if (n := _note(copy, copy_package, ref.kind, ref.id)) is not None)
        edits.append(ParaInsert(input, story, after, words if kind != "para" else paras[0].text, tracked or author, None,
                                etree.tostring(source, with_tail=False), "tracked" if tracked else "untracked", kind, step.before,
                                len(list(element.iterancestors(W + "tbl"))), wrappers(element), tuple(p.text for p in paras), notes, links,
                                noted=any(p.key in both_new for p in paras), cells=layout(element, paras, copy_story) if kind != "para" else ()))
        return 0

    def left_behind():
        """A moved clause leaves its bookmark in the old place, and the cross-references to it with it."""
        added = {normalize(e.text)[0] for e in edits if isinstance(e, ParaInsert) and e.text.strip()}
        named = {}
        for story in base.stories.values():
            for node in story.root.iter(W + "instrText"):
                for word in (node.text or "").split():
                    named[word] = True
            for node in story.root.iter(W + "fldSimple"):
                named.update(dict.fromkeys(node.get(W + "instr", "").split(), True))
        for item in [e for e in edits if isinstance(e, ParaDelete)]:
            para = next(p for p in base.stories[item.story].paras if p.key == item.para_key)
            if normalize(para.text)[0] in added and any(n.get(W + "name") in named for n in para.element(base.stories[item.story]).iter(W + "bookmarkStart")):
                report(item.story, item.para_key, "Field change", para.text, "the cross-references to this clause still point to its old place")

    def deletion(story, para, who, row=None, spans=(), mark=None):
        old = before[para.key]
        if old.objects or old.boxes or old.equations:
            # Only words are struck through; the picture would be left behind without a mark.
            report(story, para.key, "Image change", para.text)
        edits.append(ParaDelete(input, story, para.key, who or author, None, "tracked" if who else "untracked", row,
                                struck=_struck_by(para.text, 0, len(para.text), spans), mark=mark if who and mark != who else None))

    for name, copy_name in stories:
        kind = (name or copy_name).split(":")[0]
        if kind in {"footnote", "endnote"} and name and copy_name and _note_moved(holders[0].get(name), holders[1].get(copy_name), pairings):
            removed_notes.append(name)  # taken out in one place and put in at another
            new_notes.append(copy_name)
            continue
        if copy_name is None:
            if kind in {"footnote", "endnote"}:
                removed_notes.append(name)
            elif kind != "box":  # a box is reported with the paragraph that holds it
                text = " ".join(p.text for p in base.stories[name].paras)
                if text.strip():
                    report(name, None, f"Removed {kind}", text)
            continue
        copy_story = copy.stories[copy_name]
        if name is None:
            if kind in {"footnote", "endnote"}:
                new_notes.append(copy_name)
            elif kind != "box":
                text = " ".join(p.text for p in copy_story.paras)
                if text.strip():
                    report(copy_name, None, f"New {kind}", text)
            continue
        base_story = base.stories[name]
        gone = newly_struck(base_story, copy_story)
        removed = {normalize(p.original)[0]: _struck_words_by(p) for p in copy_story.paras if p.key in gone}
        for para in copy_story.paras:
            para.moved_here = _all_new(para) and normalize(para.text)[0] in removed
        steps, columns, struck = list(_rejoined(line_up(base_story, copy_story, gone), removed)), set(), {}
        deleted = {s.base.key for s in steps if s.action == "delete"}
        unclear |= {s.base.key for s in steps if s.action == "pair" and s.doubtful}
        left = [(normalize(p.original)[0], p.index) for p in copy_story.paras if p.key in gone]
        for para in [s.base for s in steps if s.action == "delete"]:  # in order, since headings and blank lines repeat
            at = next((k for k, (text, _) in enumerate(left) if text == normalize(para.text)[0]), None)
            if at is not None:
                struck[para.key] = left.pop(at)[1]
                struck_at[copy_story.paras[struck[para.key]].key] = para.key
        # Struck out and written again beside it, or a row: the old one is the next that says the same.
        known_at = {s.copy.index: s.base.index for s in steps if s.action == "pair"}
        known_at.update({para_index(key): para_index(old) for key, old in struck_at.items() if key.startswith(f"{copy_name}:") and old.startswith(f"{name}:")})
        free, used = {}, set(struck_at.values())
        for para in base_story.paras if any(text for text, _ in left) else ():
            if para.key not in used:
                free.setdefault(normalize(para.text)[0], []).append(para)
        after, earlier = -1, sorted(known_at.items(), reverse=True)
        for text, at in left:  # in document order
            while earlier and earlier[-1][0] < at:
                after = max(after, earlier.pop()[1])
            same = free.get(text) if text else None
            if same:
                para = next((p for p in same if p.index > after), same[-1])
                same.remove(para)
                struck_at[copy_story.paras[at].key] = para.key
                after = max(after, para.index)

        def placed(step):
            """The copy shows which side of a struck-out clause a new one is on."""
            depth = wrappers(step.copy.element(copy_story))
            while step.base is not None and not step.before and not step.in_cell and step.base.index and not base_story.paras[step.base.index - 1].in_table \
                    and (struck.get(step.base.key, -1) > step.copy.index > 0
                         # Nor does it go after a whole content control because it replaces the first clause inside.
                         or step.base.key in deleted and step.base.key not in struck and wrappers(step.base.element(base_story)) > depth):
                step = replace(step, base=base_story.paras[step.base.index - 1])
            return step

        for step in steps:
            b, c = step.base, step.copy
            if step.action == "pair":
                nb, ib = normalize(b.text)
                nc, ic = normalize(c.text)
                pairing = Pairing(b, c, nb, ib, nc, ic, _between_notes(b, c, nb, ib, nc, ic, said))
                pairings[c.key] = pairing
                looks = _Looks(base, base_story, b), _Looks(copy, copy_story, c)
                found, skipped = _pair_edits(input, pairing, author, *looks)
                automatic += skipped
                spacing += nb == nc and len({"".join(QUOTES.get(ch, ch) for ch in text) for text in (b.text, c.text)}) > 1
                # Curly quotes for straight ones, or a hyphen that does not break: read as the same words.
                typography += nb == nc and len({" ".join(text.split()) for text in (b.text, c.text)}) > 1
                if c.key in clashes:
                    found = _alternatives(found)
                keep(found + _look_changes(input, pairing, *looks, author), c.text)
                old, new = before[b.key], after_details[c.key]
                for change in paragraph_changes(old, new):
                    report(name, b.key, change, " ".join(new.boxes or old.boxes) if change == "Text box change" else c.text)
                if c.joined_by is not None and b.joined_by is None:
                    unsupported.append(Unsupported(input, name, b.key, f"Paragraph join change by {c.joined_by or author}", c.text, "joined to the next paragraph"))
                paired.append((name, b, c))
                if old.list_id and new.list_id and old.numbering == new.numbering:
                    base_lists[old.list_id, new.list_id] += 1
            elif step.action == "delete":
                if _all_automatic(b):
                    automatic += 1
                else:
                    # Struck out in the copy: by whoever struck that one out, not another that says the same.
                    gone_para = copy_story.paras[struck[b.key]] if b.key in struck else None
                    who = _struck_words_by(gone_para) if gone_para is not None else removed.get(normalize(b.text)[0])
                    deletion(name, b, step.author or who, spans=gone_para.deleted if gone_para is not None else (),
                             mark=gone_para.mark_deleted_by if gone_para is not None and not step.author else None)
            elif step.action == "row_restore":
                report(name, b.paras[0].key if b.paras else None, "Row deletion undone", " | ".join(p.original or p.text for p in b.paras),
                       "the base takes this row out with tracking, and the copy keeps it")
            elif step.action == "row_delete":
                for para in b.paras:
                    deletion(name, para, step.author, b.paras[0].key)
            elif step.action == "table_delete":
                for row in b.rows:
                    for para in row.paras:
                        deletion(name, para, None, row.paras[0].key)
            elif step.action == "insert":
                people = set(c.inserted_by)
                waiting.append((len(edits), name, copy_story, placed(step), "para", c.element(copy_story), [c], people.pop() if len(people) == 1 else None))
            elif step.action == "row_insert" and c.deleted_by is None:  # else put in and struck out again
                waiting.append((len(edits), name, copy_story, step, "row", c.element, c.paras, c.inserted_by))
            elif step.action == "table_insert":
                people = {row.inserted_by for row in c.rows}
                kept = [p for row in c.rows if row.deleted_by is None for p in row.paras]
                if c.rows and all(row.deleted_by is not None for row in c.rows):
                    continue  # put in and struck out again
                waiting.append((len(edits), name, copy_story, step, "table", c.element, kept, people.pop() if len(people) == 1 else None))
            elif step.action == "column":
                cell = b or c
                columns.add(next((cell.paras[0].element(base_story if b else copy_story)).iterancestors(W + "tbl")) if cell.paras else None)
                if b is None:
                    insert_anchor.update({p.key: None for p in cell.paras})
                unsupported.append(Unsupported(input, name, cell.paras[0].key if b and b.paras else None, f"Table change by {author}", cell.text))
            elif step.action == "table" and b.element not in columns and c.element not in columns:
                if table_layout_changed(b.element, c.element, set(step.skip)):
                    report(name, b.paras[0].key if b.paras else None, "Table layout change", b.paras[0].text if b.paras else "")
    # Lists get new ids when a program saves the file, so line them up by the paragraphs that share them.
    usual, known = {}, {}
    for (old, new), _ in base_lists.most_common():
        usual.setdefault(old, new)
        known.setdefault(new, old)
    # New content waits until the lists are lined up. It goes back in document order.
    in_order = edits[:]
    for at, *row in reversed(waiting):
        del edits[:]
        automatic += insertion(*row)
        in_order[at:at] = edits
    edits[:] = in_order
    left_behind()
    numbers = _numbers(base_package)
    for name, b, c in paired:
        (old_element, new_element) = b.element(base.stories[name]), c.element(_story_of(copy, c))
        old, new = paragraph_state(old_element, base_package), paragraph_state(new_element, copy_package)
        before_list, after_list = before[b.key], after_details[c.key]
        same_list = before_list.numbering == after_list.numbering and (b.level or "0") == (c.level or "0") and (
            not (before_list.list_id and after_list.list_id) or usual.get(before_list.list_id, after_list.list_id) == after_list.list_id)
        wanted = old[0].get("numPr")
        if not same_list:
            wanted = None
            if "numPr" in new[0]:
                number, level = new[0]["numPr"].split("/")
                options = numbers.get(known.get(after_list.list_id, after_list.list_id), [])
                options = sorted(options, key=lambda n: (n != (b.list_number or number), n != number))
                match = next((n for n in options if base_package.level(n, level) == after_list.numbering), None)
                if match is None:
                    report(name, b.key, "Numbering change", c.text or b.text)
                    wanted = old[0].get("numPr")
                else:
                    wanted = f"{match}/{level}"
        new[0].pop("numPr", None)
        if wanted:
            new[0]["numPr"] = wanted
        if new[0].get("pStyle/val") and not base_package.has_style(new[0]["pStyle/val"]) and b.style != c.style:
            report(name, b.key, "Formatting change", c.text)
            new[0].pop("pStyle/val")
            if b.style:
                new[0]["pStyle/val"] = b.style
        settings = layout_between(old, new, new_element.find(W + "pPr"))
        if settings:
            change = new_element.find(f"{W}pPr/{W}pPrChange")
            who, date = (change.get(W + "author", ""), change.get(W + "date")) if change is not None else (author, None)
            others.append(Layout(input, name, b.key, tuple(settings), who, date, c.text))
    _note_changes(input, base, copy, copy_package, pairings, holders, removed_notes, new_notes, edits, others, report, author,
                  {b: a for a, b in stories if a is not None and b is not None}, as_copy)
    both = [(a, b) for a, b in stories if a is not None and b is not None]
    for name, key, change, wording in document_changes(base, copy, base_package, copy_package, both):
        report(name, key, change, wording)
    comments, removed_comments, resolved = _new_comments(input, base, copy, pairings, insert_anchor, struck_at, signed, report)
    return ChangeSet(input=input, edits=edits, comments=comments, unsupported=unsupported, others=others, unclear=unclear,
                     ignored={"automatic_updates": automatic, "comments_removed": removed_comments, "comments_resolved": resolved, "spacing": spacing,
                              "typography": typography})


def _story_of(view, para):
    return view.stories[para.story]


def _note_holders(view):
    """Note story -> (the paragraph that refers to it, the reference)."""
    return {f"{ref.kind}:{ref.id}": (para, ref) for story in view.stories.values() for para in story.paras for ref in para.notes}


def _note_moved(before, after, pairings):
    """Does the reference to a note sit somewhere else in the copy?"""
    if before is None or after is None:
        return False
    (para, ref), (copied, new) = before, after
    pairing = pairings.get(copied.key)
    if pairing is None or pairing.base is not para:
        return True
    at = pairing.base_position(new.offset, end=True)
    if not para.text[min(at, ref.offset):max(at, ref.offset)].strip():
        return False
    # Inside a change, "Indemnity[1] shall" to "Indemnity[1]s must": where the words just before it read the same.
    lead = min(NOTE_LEAD, ref.offset, new.offset)
    inside = pairing.base_position(new.offset) <= ref.offset <= at
    return not (inside and lead and para.text[ref.offset - lead:ref.offset] == copied.text[new.offset - lead:new.offset])


NOTE_LEAD = 12  # characters before a note number that place it, when it sits inside a change


def _note_changes(input, base, copy, package, pairings, holders, removed, new, edits, others, report, author, as_base, as_copy):
    """Footnotes added to, or taken out of, paragraphs that stay. Notes in new or deleted paragraphs go with them."""
    kept = {p.base.key for p in pairings.values()}
    for name in removed:
        kind = name.split(":")[0]
        para, _ = holders[0].get(name, (None, None))
        text = " ".join(p.text for p in base.stories[name].paras)
        if para is not None and para.key in kept:
            copied = next(p.copy for p in pairings.values() if p.base is para)
            element = copied.element(_story_of(copy, copied))
            # Whoever struck out this note's own reference: others in the paragraph may have struck out theirs.
            _, _, copy_id = as_copy.get(name, "").partition(":")
            references = [n for n in element.iter(W + kind + "Reference") if n.get(W + "id") == copy_id] or list(element.iter(*NOTES))
            mark = next((a for n in references for a in n.iterancestors() if a.tag == W + "del"), None)
            who, date = (mark.get(W + "author", ""), mark.get(W + "date")) if mark is not None else (author, None)
            others.append(NoteDelete(input, para.story, para.key, name, text, who, date))
        elif para is None and text.strip():
            report(name, None, f"Removed {kind}", text)
    for pairing in pairings.values():
        # The same notes, put in another order: say so, rather than leave the old order as if nothing had changed.
        old_order = [f"{r.kind}:{r.id}" for r in pairing.base.notes]
        new_order = [as_base.get(f"{r.kind}:{r.id}") for r in pairing.copy.notes]
        shared = set(old_order) & set(new_order)
        if [n for n in old_order if n in shared] != [n for n in new_order if n in shared]:
            report(pairing.base.story, pairing.base.key, "Note order change", pairing.copy.text)
    inside = {}
    for name in new:
        kind, _, note_id = name.partition(":")
        para, ref = holders[1].get(name, (None, None))
        note = _note(copy, package, kind, note_id)
        if para is None:
            if note.text.strip():
                report(name, None, f"New {kind}", note.text)
        elif any(found == name for edit in edits if isinstance(edit, Edit) and edit.para_key == getattr(pairings.get(para.key), "base", para).key for _, found in edit.notes):
            inside[name] = replace(note, author=ref.author) if ref is not None and ref.author else note
        elif para.key in pairings:
            pairing = pairings[para.key]
            earlier = [r for r in para.notes[:next(n for n, r in enumerate(para.notes) if r is ref)] if r.offset == ref.offset]
            old = [n for n, r in enumerate(earlier) if f"{r.kind}:{r.id}" not in new]
            # Named as in the base version: Word numbers notes afresh in each copy.
            follows = as_base.get(f"{earlier[old[-1]].kind}:{earlier[old[-1]].id}") if old else None
            says = normalize(note.text)[0]
            alike = sum(1 for r in earlier if f"{r.kind}:{r.id}" in new and (n := _note(copy, package, r.kind, r.id)) is not None
                        and normalize(n.text)[0] == says)
            others.append(NoteInsert(input, pairing.base.story, pairing.base.key, pairing.base_position(ref.offset, end=True), note, ref.author or author, None,
                                     after_note=follows, past_notes=len(earlier) - (old[-1] + 1 if old else 0), nth=alike))
    edits[:] = [replace(e, notes=tuple((at, inside[found]) for at, found in e.notes if found in inside)) if isinstance(e, Edit) and e.notes else e for e in edits]


# How our notes on clashes begin, when the next merge finds the clash again. A clause moved to two places
# is not found again, so that note stays. Somebody may sign them with their own name, and their own comments must stay.
OUR_NOTE = re.compile(r"(?:In (?:a|the) [\w ]+: )?(?:This text has changed since .+ saw it|.+ changed this text differently\.|.+ each added (?:something new|different words) here\.)")
NEW_HERE = "each added something new here."


def ours(comment, signed):
    return comment.author == signed and OUR_NOTE.match(comment.text) is not None


def _marks_a_clash(comment, para):
    """A note of ours around tracked changes marks a clash; the next merge finds the clash again and writes a fresh note."""
    if para is None:
        return False
    inserted = any(para.inserted_by[comment.start:comment.end])
    deleted = any(comment.start <= span.offset <= comment.end for span in para.deleted)
    return inserted or deleted


def _same_anchor(old, new, pairing, pairings=None):
    """Map both ends back through edits so changes to the commented words aren't moves."""
    if pairing is None:
        return old.para_key is None and new.para_key is None
    if old.para_key != pairing.base.key:
        return False
    if old.end_key or new.end_key:
        # A range that goes on into later clauses ends in the same clause, at the same words.
        last = (pairings or {}).get(new.end_key)
        if last is None or last.base.key != old.end_key:
            return False
        at = last.base_position(new.end_offset, end=True)
        if last.base.text[min(at, old.end_offset):max(at, old.end_offset)].strip():
            return False
    start = pairing.base_position(new.start)
    end = pairing.base_position(new.end, end=True)
    text = pairing.base.text
    if not (text[min(start, old.start):max(start, old.start)].strip() or text[min(end, old.end):max(end, old.end)].strip()):
        return True
    # The same words, in a clause rewritten around them, as long as they are there only once: "30" may be a fee or a limit.
    was, now = text[old.start:old.end], pairing.copy.text[new.start:new.end]
    words = normalize(was)[0]
    return (bool(was.strip()) and words == normalize(now)[0]
            and normalize(text)[0].count(words) == 1 and normalize(pairing.copy.text)[0].count(words) == 1)


def _stayed(old, new, base_paras, copy_paras, pairings):
    """On the same words, in a clause so rewritten that it no longer pairs with another: the comment didn't move."""
    was, now = base_paras.get(old.para_key), copy_paras.get(new.para_key)
    if was is None or now is None or new.para_key in pairings:
        return False
    words = normalize(was.text[old.start:old.end])[0]
    if not (words.strip() and words == normalize(now.text[new.start:new.end])[0] and old.para_key not in {p.base.key for p in pairings.values()}):
        return False
    # In the same place, after the same clause: a clause moved elsewhere is struck out here, comment and all.
    same_story = [p for p in pairings.values() if p.base.story == was.story and p.copy.story == now.story]
    before_now = max((p.base.index for p in same_story if p.copy.index < now.index), default=-1)
    before_was = max((p.base.index for p in same_story if p.base.index < was.index), default=-1)
    return before_now == before_was


def _existing_comments(base, copy, pairings):
    """Match existing comments, counting resolutions and identifying moved anchors.

    People write "Agreed." many times, so each base comment accounts for one
    comment in the copy. Prefer the same range, then the same paragraph, then any.
    """
    def keyed(view):
        """A reply is the same only under the same question."""
        by_id = {c.id: c for c in view.comments}
        return lambda c: (*_comment_key(c, None), _comment_key(by_id[c.parent_id], None) if c.parent_id in by_id else None)

    key_of = [keyed(base), keyed(copy)]
    left = {}
    for comment in base.comments:
        left.setdefault(key_of[0](comment), []).append(comment)
    found, moved, resolved = set(), {}, 0
    for scope in ("range", "paragraph", "any"):
        for comment in copy.comments:
            rows = left.get(key_of[1](comment), [])
            if comment.id in found:
                continue
            pairing = pairings.get(comment.para_key)
            key = pairing.base.key if pairing is not None else None
            if scope == "range":
                match = next((c for c in rows if _same_anchor(c, comment, pairing, pairings)), None)
            else:
                match = next((c for c in rows if scope == "any" or c.para_key == key), None)
            if match is not None:
                rows.remove(match)
                found.add(comment.id)
                resolved += comment.done and not match.done
                if scope != "range":
                    moved[comment.id] = match
    return found, moved, resolved


def _new_comments(input, base, copy, pairings, insert_anchor, struck_at, signed, report):
    """(new comments and replies, how many were removed, how many were resolved).

    Our own notes on clashes are left out: each merge writes its own.
    """
    base_paras = {p.key: p for story in base.stories.values() for p in story.paras}
    copy_paras = {p.key: p for story in copy.stories.values() for p in story.paras}
    existing, moved, resolved = _existing_comments(base, copy, pairings)
    by_id = {c.id: c for c in copy.comments}
    out = []
    for comment in copy.comments:
        if comment.id in existing:
            # Word cannot track a change of anchor. Keep the original thread
            # intact and show the requested destination in the review note.
            if comment.id in moved and not ours(comment, signed) and not _stayed(moved[comment.id], comment, base_paras, copy_paras, pairings):
                old = base_paras.get(moved[comment.id].para_key)
                new = copy_paras.get(comment.para_key)
                detail = "anchor removed"
                if new:
                    target = new.text[comment.start:comment.end]
                    detail = f'moved to "{target}" in paragraph {new.index + 1} at offset {comment.start}'
                    if comment.end_key:
                        detail += f", running on to paragraph {para_index(comment.end_key) + 1}"
                report(old.story if old else "body", old.key if old else None, "Comment anchor change", comment.text, detail)
            continue
        if ours(comment, signed) and _marks_a_clash(comment, copy_paras.get(comment.para_key)):
            continue
        parent = by_id.get(comment.parent_id)
        parent_key = (parent.author, normalize(parent.text)[0]) if parent else None
        parent_para = parent.para_id if parent else None
        if parent and comment.para_key is None:  # some programs leave out where a reply is: it's where the comment is
            comment = replace(comment, para_key=parent.para_key, start=parent.start, end=parent.end)
        pairing = pairings.get(comment.para_key)
        if pairing is not None:
            start = pairing.base_position(comment.start)
            end = max(start, pairing.base_position(comment.end, end=True))
            text = copy_paras[comment.para_key].text
            # On words the copy changed: on those words, once they are written, not on the ones they replace.
            changed = normalize(pairing.base.text[start:end])[0] != normalize(text[comment.start:comment.end])[0]
            words = text[comment.start:comment.end] if (start == end or changed) and comment.start < comment.end and not comment.end_key else ""
            # Starting or ending part way through new words, with old ones between: that end goes after the new words
            # before it, once they are written, and the old words stay its own, which another copy may change.
            part_new = words and start != end and (_new_before(pairing, comment.start) or _new_before(pairing, comment.end))
            if part_new:
                words = ""
            last = pairings.get(comment.end_key)
            ends_in = (last.base.key, last.base_position(comment.end_offset, end=True)) if last is not None and last.base.story == pairing.base.story else None
            if comment.end_key and last is None:
                # It runs on into a new clause: as far as the last clause the base has, and somebody looks at the rest.
                key = comment.end_key
                while key != comment.para_key and key not in pairings and para_index(key) > 0:
                    key = f"{key.rsplit(':', 1)[0]}:{para_index(key) - 1}"
                if key != comment.para_key and key in pairings and pairings[key].base.story == pairing.base.story:
                    ends_in = (pairings[key].base.key, len(pairings[key].base.text))
                report(pairing.base.story, pairing.base.key, "Comment range change", comment.text,
                       f"it runs on into a new clause, paragraph {para_index(comment.end_key) + 1}, and ends before it here")
            starts_after = _new_before(pairing, comment.start) if comment.end_key or part_new else ""
            ends_after = (_new_before(last, comment.end_offset) if comment.end_key and last is not None and ends_in
                          else _new_before(pairing, comment.end) if part_new else "")
            out.append(NewComment(input, pairing.base.story, pairing.base.key, start, end, comment, parent_key, words,
                                  text[max(0, comment.start - 40):comment.start] if words else "", ends_in=ends_in,
                                  starts_after=starts_after, ends_after=ends_after, parent_para=parent_para))
            continue
        if comment.para_key in struck_at:  # on a clause this person took out: people say why
            para = base_paras[struck_at[comment.para_key]]
            out.append(NewComment(input, para.story, para.key, 0, len(para.text), comment, parent_key, parent_para=parent_para, on_struck=True))
            continue
        # A comment on a new paragraph, or with no anchor, sits at the end of the paragraph before it.
        key = comment.para_key
        while key is not None and key not in insert_anchor and para_index(key) > 0:
            key = f"{key.rsplit(':', 1)[0]}:{para_index(key) - 1}"
            if key in pairings or key in struck_at:
                insert_anchor = {**insert_anchor, key: pairings[key].base.key if key in pairings else struck_at[key]}
        after = insert_anchor.get(key)
        para = base_paras.get(after) if after else next(iter(base_paras.values()), None)
        if para is None:
            continue
        offset = len(para.text) if after else 0
        out.append(NewComment(input, para.story, para.key, offset, offset, comment, parent_key, parent_para=parent_para))
    removed = sum(1 for c in base.comments if not ours(c, signed)) - sum(1 for c in copy.comments if c.id in existing and not ours(c, signed))
    return out, max(0, removed), resolved
