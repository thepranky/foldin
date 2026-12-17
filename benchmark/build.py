"""Build the benchmark: twenty fictional agreements, their saved versions, and the marked-up copies people sent back.

This file writes ten agreements whose copies mostly come from different versions.
``rounds.py`` writes ten where one version went out to several specialists.

Every change is planted, so ``truth.json`` says exactly what a correct merge must hold.

    python -m benchmark.build OUT [--seed 1]
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path

from benchmark import text as words
from benchmark.model import Block, Comment, Doc, Piece, Writer

OTHER_SIDE = "Opposing Counsel"  # their tracked changes are still open in some current versions
PEOPLE = ["Priya Nair", "Tom Reyes", "Ingrid Vale", "Marcus Oduya", "Helen Cho"]
STEPS = ["edit", "comment", "proviso", "layout", "insert", "edit", "delete", "layout", "edit", "move", "layout"]
JUNIOR = "Sam Whitlock"  # marks up inside someone else's copy

CORE = ["Scope", "Price and payment", "Confidential information", "Limitation of liability", "Termination", "Notices", "General", "Governing law"]
MID = ["Commencement and term", *CORE[:3], "Data protection", "Intellectual property", "Warranties", *CORE[3:5], "Consequences of termination",
       "Events outside a party’s control", "Assignment and subcontracting", "Disputes", *CORE[5:]]
FULL = [t for t in words.TOPICS if t not in {"Conditions", "Reserved matters", "Transfer of interests", "Repair and alterations", "Drawdown and repayment",
                                             "Financial undertakings", "Title and risk", "Inspection and acceptance"}]
# name, subject, {A}, {B}, clauses, schedules, saved versions, copies: (person, version it was made from, how it was marked, re-saved elsewhere)
CASES = [
    ("01-confidentiality-agreement", "the exchange of information", "Larkspur Analytics Limited", "Fenwick Harbour plc",
     ["Commencement and term", "Confidential information", "Data protection", "Assignment and subcontracting", "Termination", "Disputes", "Notices", "General", "Governing law"], 0, 1,
     [(0, 1, "tracked", False), (1, 1, "clean", False)]),
    ("02-consultancy-agreement", "the consultancy services", "Juniper Advisory LLP", "Orchard Mills Limited", [*CORE[:2], "Expenses", "Staff", "Intellectual property", *CORE[2:]], 0, 2,
     [(0, 2, "tracked", False), (2, 1, "clean", False)]),
    ("03-supply-agreement", "the goods", "Corbel Components Limited", "Tidewater Engineering plc", [*CORE[:2], "Inspection and acceptance", "Title and risk", "Warranties", "Insurance", "Compliance", *CORE[2:]], 2, 2,
     [(0, 2, "tracked", False), (1, 2, "clean", False), (3, 1, "mixed", False)]),
    ("04-commercial-lease", "the premises", "Stonegate Estates Limited", "Mill Lane Bakers Limited", ["Commencement and term", "Price and payment", "Repair and alterations", "Insurance", "Assignment and subcontracting", "Compliance", "Termination", "Consequences of termination", "Disputes", "Notices", "General", "Governing law"], 6, 3,
     [(0, 3, "tracked", False), (2, 2, "mixed", False), (4, 1, "clean", False)]),
    ("05-software-licence", "the hosted software", "Quillon Systems Limited", "Bramley Health Trust", [*MID, "Security", "Business continuity"], 6, 3,
     [(0, 3, "mixed", False), (1, 2, "tracked", True), (3, 3, "clean", False)]),
    ("06-facility-agreement", "the facility", "Harrow & Finch Bank plc", "Calder Wind Limited", ["Conditions", "Drawdown and repayment", "Financial undertakings", *MID, "Insurance", "Compliance", "Records and audit"], 9, 3,
     [(0, 3, "tracked", False), (1, 2, "clean", False), (2, 2, "tracked", False), (4, 1, "mixed", False)]),
    ("07-joint-venture-agreement", "the venture", "Alder Point Holdings Limited", "Sable Ridge Partners LP", ["Conditions", "Reserved matters", "Transfer of interests", "Governance", *MID, "Compliance", "Staff", "Insurance"], 13, 4,
     [(0, 4, "mixed", False), (2, 3, "clean", True), (3, 1, "tracked", False)]),
    ("08-shareholders-agreement", "the business", "Northlight Founders LLP", "Verity Growth Fund II LP", ["Reserved matters", "Transfer of interests", "Conditions", *FULL], 17, 4,
     [(0, 4, "tracked", False), (1, 3, "mixed", False), (2, 4, "clean", False), (4, 2, "tracked", False)]),
    ("09-share-purchase-agreement", "the shares", "Peregrine Vendors Limited", "Castellan Acquisitions plc", ["Conditions", "Title and risk", "Financial undertakings", *FULL], 26, 4,
     [(0, 4, "tracked", False), (1, 4, "clean", False), (2, 3, "mixed", False), (3, 2, "tracked", False), (4, 1, "clean", False)]),
    ("10-outsourcing-agreement", "the outsourced services", "Meridian Operations Limited", "Ashdown County Council", [*FULL, "Inspection and acceptance", "Conditions"], 36, 5,
     [(0, 5, "tracked", False), (1, 4, "mixed", False), (2, 5, "clean", True), (3, 3, "tracked", False), (4, 1, "mixed", False)]),
]


class Builder:
    people, steps = PEOPLE, STEPS

    def __init__(self, case, seed):
        self.name, self.subject, self.a, self.b, self.topics, self.schedules, self.versions, self.copies = case
        self.random = random.Random(f"{self.name}-{seed}")
        self.seed, self.count, self.ops = seed, 0, []
        self.used_new, self.claimed = [], {}  # block id -> [(words, who)]: so clashes only happen where planted

    # Writing the first version -----------------------------------------

    def new_id(self):
        self.count += 1
        return f"b{self.count}"

    def fill(self, sentence, **extra):
        r = self.random
        number = lambda options: r.choice(options)  # noqa: E731
        return sentence.format(**{
            "A": "the Provider" if self.schedules else self.a.split()[0], "B": "the Client" if self.schedules else self.b.split()[0], "S": self.subject,
            "n1": number(["fourteen (14)", "twenty-one (21)", "thirty (30)", "28"]), "n2": number(["forty-five (45)", "sixty (60)", "ninety (90)"]),
            "n3": number(["five (5)", "seven (7)", "ten (10)", "3"]), "m1": number(["twelve (12)", "twenty-four (24)", "thirty-six (36)"]),
            "m2": number(["six (6)", "nine (9)", "twelve (12)"]), "m3": number(["three (3)", "five (5)"]), "m4": number(["four (4)", "six (6)"]),
            "p1": number(["2", "3.5", "4"]), "p2": number(["100", "125", "150"]), "p3": number(["51", "66", "75"]), "p9": number(["99.5", "99.9", "98"]),
            "h1": number(["two (2)", "four (4)"]), "h2": number(["four (4)", "eight (8)"]), "w1": number(["two (2)", "three (3)"]), **extra})

    def para(self, kind, text):
        return Block(self.new_id(), kind, [Piece(text)])

    def first_version(self):
        r = self.random
        title = " ".join(self.name.split("-")[1:]).title()
        doc = Doc(title, self.para("header", f"{title} – confidential draft"), [])
        add = doc.blocks.append
        add(self.para("title", title))
        add(self.para("plain", f"This agreement is made between {self.a} (the “Provider”) and {self.b} (the “Client”), each a “party”, in relation to {self.subject}."))
        add(self.para("plain", "The parties have agreed to the terms set out below, which they intend to be legally binding on the Effective Date."))
        heads = []
        for topic in self.topics:
            heads.append(self.para("h1", topic))
            add(heads[-1])
            sentences = [self.fill(s) for s in words.TOPICS[topic]]
            while sentences:
                take = 2 if len(sentences) > 1 and r.random() < 0.35 else 1
                kind = "p3" if r.random() < 0.15 and doc.blocks[-1].kind != "h1" else "p2"
                add(self.para(kind, " ".join(sentences[:take])))
                sentences = sentences[take:]
        items = r.sample(words.ITEMS, self.schedules)
        for number, item in enumerate(items, 1):
            add(self.para("sch", f"Schedule {number}: {item.capitalize()}"))
            for sentence in r.sample(words.SCHEDULE_SENTENCES, 9 + number % 4):
                add(self.para("plain", self.fill(sentence, item=item)))
            rows = [["Description", "Unit", "Charge"]] + [[f"{item.capitalize()}: {what}", unit, f"£{r.randrange(200, 9000)}"]
                                                         for what, unit in r.sample([("set-up", "once"), ("standard service", "month"), ("out-of-hours cover", "hour"),
                                                                                    ("additional user", "user"), ("site visit", "visit"), ("annual review", "year")], 4)]
            add(Block(self.new_id(), "table", rows=[([self.para("cell", t) for t in row], None) for row in rows]))
        # Cross-references, links, notes, a text box and defined terms in bold.
        clauses = [b for b in doc.blocks if b.kind in {"p2", "plain"} and len(b.text()) > 80][2:]
        picks = iter(r.sample(clauses, min(len(clauses), 10 + len(clauses) // 6)))
        for _ in range(3 + len(clauses) // 20):
            block = next(picks)
            block.pieces += [Piece(" This is subject to clause "), Piece(kind="ref", data=r.choice(heads).id), Piece(" of this agreement.")]
        for number in range(1 + len(clauses) // 60):
            block = next(picks)
            doc.links[number + 1] = f"https://policies.example/{self.name}/{number + 1}"
            block.pieces += [Piece(" The current policy is published "), Piece("online", "link", number + 1), Piece(".")]
        if self.versions > 1:
            for note in words.NEW_FOOTNOTES[:2 + (self.schedules > 8)]:
                block, key = next(picks), self.new_id()
                doc.notes[key] = Block(key, "note", [Piece(f" See the note on {self.random.choice(self.topics).lower()}: {note[0].lower()}{note[1:]}")])
                block.pieces.append(Piece(kind="note", data=key))
            for number in range(2):
                block = next(picks)
                self.add_comment(doc, block, block.text().split(" ")[2], PEOPLE[number], words.COMMENTS[number])
            next(picks).box = self.para("box", f"Summary for the board: the total budget for {self.subject} is £{r.randrange(50, 900)},000.")
        if self.versions >= 4:
            for _ in range(3):
                block = next(picks)
                swap = self.find_swap(block, self.name)
                if swap:
                    self.replace(block, swap[0], swap[1], OTHER_SIDE, True)
                    self.claimed[block.id] = [("*", "pending")]
        doc.contents = self.schedules >= 9
        return doc

    # Edits --------------------------------------------------------------

    def replace(self, block, old, new, author, tracked):
        for index, piece in enumerate(block.pieces):
            if piece.kind == "text" and piece.rev is None and old in piece.text:
                before, after = piece.text.split(old, 1)
                made = [Piece(old, bold=piece.bold, rev=("del", author)), Piece(new, bold=piece.bold, rev=("ins", author))] if tracked else [Piece(new, bold=piece.bold)]
                made = [p for p in made if p.text]
                block.pieces[index:index + 1] = [p for p in (Piece(before, bold=piece.bold), *made, Piece(after, bold=piece.bold)) if p.text]
                if not tracked:
                    self.join(block)
                return True
        return False

    @staticmethod
    def join(block):
        out = []
        for piece in block.pieces:
            if out and piece.kind == out[-1].kind == "text" and piece.rev is None and out[-1].rev is None and piece.bold == out[-1].bold:
                out[-1] = Piece(out[-1].text + piece.text, bold=piece.bold)
            else:
                out.append(piece)
        block.pieces = out

    def add_comment(self, doc, block, phrase, author, text, parent=None):
        number = max([c.id for c in doc.comments], default=0) + 1
        doc.comments.append(Comment(number, author, text, parent))
        for index, piece in enumerate(block.pieces):
            if piece.kind == "text" and phrase in piece.text and not (piece.rev and piece.rev[0] == "del"):
                before, after = piece.text.split(phrase, 1)
                make = lambda t: Piece(t, bold=piece.bold, rev=piece.rev)  # noqa: E731
                block.pieces[index:index + 1] = [p for p in (make(before), Piece(kind="start", data=number), make(phrase), Piece(kind="end", data=number), make(after))
                                                 if p.text or p.kind != "text"]
                return number
        block.pieces = [Piece(kind="start", data=number), *block.pieces, Piece(kind="end", data=number)]
        return number

    @staticmethod
    def add_reply(doc, block, parent, author, text):
        number = max(c.id for c in doc.comments) + 1
        doc.comments.append(Comment(number, author, text, parent))
        for kind, after in (("start", 1), ("end", 0)):
            at = next(i for i, p in enumerate(block.pieces) if p.kind == kind and p.data == parent)
            block.pieces.insert(at + after, Piece(kind=kind, data=number))

    def find_swap(self, block, who, taken=()):
        """(old, new, a rival's new) for wording in the block that nobody else has touched."""
        options = []
        for old, new, rival in words.SWAPS:
            if any(p.kind == "text" and p.rev is None and p.text.count(old) == 1 for p in block.pieces) and block.text().count(old) == 1:
                options.append((old, new, rival))
        for number, others in {"fourteen (14)": ("ten (10)", "twenty-eight (28)"), "twenty-one (21)": ("thirty (30)", "seven (7)"), "thirty (30)": ("sixty (60)", "twenty (20)"),
                               "forty-five (45)": ("thirty (30)", "ninety (90)"), "sixty (60)": ("forty-five (45)", "ninety (90)"), "ninety (90)": ("sixty (60)", "one hundred and twenty (120)"),
                               "twelve (12)": ("eighteen (18)", "six (6)"), "thirty-six (36)": ("twenty-four (24)", "sixty (60)"), "five (5)": ("two (2)", "ten (10)"),
                               "ten (10)": ("five (5)", "fifteen (15)"), "seven (7)": ("three (3)", "fourteen (14)"), " 28 ": (" 21 ", " 35 "), "99.9": ("99.5", "99.95")}.items():
            if any(p.kind == "text" and p.rev is None and p.text.count(number) == 1 for p in block.pieces) and block.text().count(number) == 1:
                options.append((number, *others))
        options = [o for o in options if not any(o[0] in t or t in o[0] for t in taken)]
        return self.random.choice(options) if options else None

    def claims(self, block_id):
        return self.claimed.setdefault(block_id, [])

    def pick(self, docs, kinds=("p2", "p3", "plain"), want_swap=False, free=True):
        """A block that is in every one of ``docs`` and (when ``free``) that nobody has changed."""
        rows = [b for b in docs[0].blocks if b.kind in kinds and b.id not in self.used_anchor and len(b.text()) > 60]
        self.random.shuffle(rows)
        for block in rows:
            if free and self.claims(block.id):
                continue
            others = [d.find(block.id) for d in docs[1:]]
            if any(o is None for o in others) or (free and any(o.text() != block.text() for o in others)):
                continue
            if want_swap and not self.find_swap(block, ""):
                continue
            return block
        return None

    def new_wording(self):
        fresh = [c for c in words.NEW_CLAUSES if c not in self.used_new] or words.NEW_CLAUSES
        clause = self.random.choice(fresh)
        self.used_new.append(clause)
        return self.fill(clause) if fresh is not words.NEW_CLAUSES else self.fill(clause).replace("this clause", f"paragraph {self.count} of this clause")

    # Saved versions -----------------------------------------------------

    def next_version(self, doc):
        doc = deepcopy(doc)
        size = 3 + len(doc.blocks) // 45
        for _ in range(size):
            block = self.pick([doc], want_swap=True)
            old, new, rival = self.find_swap(block, "")
            self.replace(block, old, new, "", False)
            self.claims(block.id).append((old, "version"))
            self.moved_on.append((block.id, old, new, rival))
        anchor = self.pick([doc])
        position = doc.blocks.index(anchor) + 1
        doc.blocks.insert(position, self.para(anchor.kind, self.new_wording()))
        self.used_anchor.add(anchor.id)
        gone = self.pick([doc], want_swap=True)
        if not any(p.kind != "text" for p in gone.pieces) and not gone.box:
            doc.blocks.remove(gone)
            self.claims(gone.id).append(("*", "version"))
            self.removed.append(deepcopy(gone))
        if len(doc.blocks) > 60:
            # A whole new clause, so every later number and cross-reference shifts.
            heads = [i for i, b in enumerate(doc.blocks) if b.kind == "h1"]
            at = self.random.choice(heads[2:])
            doc.blocks[at:at] = [self.para("h1", self.random.choice(["Sustainability", "Use of artificial intelligence", "Public statements", "Step-in rights", "Benchmarking"])),
                                 self.para("p2", self.new_wording()), self.para("p2", self.new_wording())]
            key, block = self.new_id(), self.pick([doc])
            doc.notes = {key: Block(key, "note", [Piece(f" Added in this draft as note {self.count}. {self.random.choice(words.NEW_FOOTNOTES)}")]), **doc.notes}
            block.pieces.append(Piece(kind="note", data=key))
            self.used_anchor.add(block.id)
        return doc

    # Returned copies ----------------------------------------------------

    def op(self, kind, person, block, **more):
        row = {"id": f"{self.name[:2]}-{len(self.ops) + 1}", "type": kind, "person": person, "block": block.id, **more}
        self.ops.append(row)
        return row

    def plan_clashes(self, docs, copies):
        """Plant clashes between people before anything else, so their wording is certain."""
        r, planned = self.random, {i: [] for i in range(len(copies))}
        pairs = [(i, j) for i in range(len(copies)) for j in range(i + 1, len(copies))]
        for number in range(2 + len(docs[-1].blocks) // 60):
            i, j = pairs[number % len(pairs)]
            bases = [docs[copies[i][1] - 1], docs[copies[j][1] - 1], docs[-1]]
            name = f"clash-{number + 1}"
            kind = ["rewrite", "rewrite", "delete", "same place"][number % 4]
            block = self.pick(bases, want_swap=kind != "same place")
            if block is None:
                continue
            if kind == "same place":
                self.used_anchor.add(block.id)
                planned[i].append(("insert", block.id, self.new_wording(), name))
                other = self.new_wording()
                while other == planned[i][-1][2]:
                    other = self.new_wording()
                planned[j].append(("insert", block.id, other, name))
            else:
                old, new, rival = self.find_swap(block, "")
                planned[i].append(("edit", block.id, old, new, name))
                planned[j].append(("delete", block.id, name) if kind == "delete" else ("edit", block.id, old, rival, name))
            self.claims(block.id).append(("*", name))
        for number in range(1 + len(docs[-1].blocks) // 120):
            i, j = r.choice(pairs)
            bases = [docs[copies[i][1] - 1], docs[copies[j][1] - 1], docs[-1]]
            block = self.pick(bases, want_swap=True)
            old, new, _ = self.find_swap(block, "")
            self.claims(block.id).append(("*", "same"))
            for who in (i, j):
                planned[who].append(("edit", block.id, old, new, None, f"same-{number + 1}"))
            # And two people editing different words of one paragraph.
            rows = [b for b in bases[0].blocks if b.kind in {"p2", "plain"} and not self.claims(b.id) and all(d.find(b.id) is not None and d.find(b.id).text() == b.text() for d in bases)]
            r.shuffle(rows)
            for block in rows:
                first = self.find_swap(block, "")
                second = first and self.find_swap(block, "", taken=[first[0]])
                if second:
                    self.claims(block.id).append(("*", "shared"))
                    planned[i].append(("edit", block.id, first[0], first[1], None))
                    planned[j].append(("edit", block.id, second[0], second[1], None))
                    break
        return planned

    # What ``rounds.py`` does differently.
    def sent_to(self, index, base):
        return deepcopy(base)

    def size(self, index, doc):
        return 5 + len(doc.blocks) // 22

    def comments(self, person):
        return words.COMMENTS

    def extras(self, doc, index, person, tracked):
        pass

    def after_edit(self, doc, block, new, who):
        pass

    def make_copy(self, docs, index, planned):
        person_index, version, mode, resaved = self.copies[index]
        person, base, current = self.people[person_index], docs[version - 1], docs[-1]
        doc, r = self.sent_to(index, base), self.random
        size = self.size(index, doc)
        tracked = lambda: mode == "tracked" or (mode == "mixed" and r.random() < 0.5)  # noqa: E731
        junior = lambda t: JUNIOR if t and mode == "tracked" and r.random() < 0.15 else person  # noqa: E731
        both = [doc, base, current]

        def edit(block, old, new, **more):
            t = tracked()
            who = junior(t) if not more.get("clash") else person
            if self.replace(block, old, new, who, t):
                self.op("edit", who, block, old=old, new=new, **more)
                self.after_edit(doc, block, new, who)

        def insert(anchor, text, **more):
            t = tracked()
            who = junior(t) if not more.get("clash") else person
            made = self.para(anchor.kind, text)
            made.rev = ("ins", who) if t else None
            doc.blocks.insert(doc.blocks.index(anchor) + 1, made)
            self.op("insert", who, anchor, new=text, **more)

        def delete(block, **more):
            t = tracked()
            if t:
                block.rev = ("del", person)
            else:
                doc.blocks.remove(block)
            self.op("delete", person, block, **more)

        for row in planned:
            block = doc.find(row[1])
            more = {"clash": row[-1]} if row[0] != "edit" else {"clash": row[4]}
            if len(row) == 6:
                more["same"] = row[5]
            more = {k: v for k, v in more.items() if v}
            {"edit": lambda: edit(block, row[2], row[3], **more), "insert": lambda: insert(block, row[2], **more), "delete": lambda: delete(block, **more)}[row[0]]()

        self.extras(doc, index, person, tracked)
        for number in range(size):
            step = self.steps[number % len(self.steps)]
            if step == "edit":
                block = self.pick(both, want_swap=True)
                if block:
                    old, new, _ = self.find_swap(block, "")
                    self.claims(block.id).append((old, person))
                    edit(block, old, new)
            elif step == "proviso":
                block = self.pick(both)
                if block and block.pieces[-1].kind == "text" and block.pieces[-1].text.endswith("."):
                    self.claims(block.id).append(("*", person))
                    tail = " ".join(block.pieces[-1].text.split(" ")[-2:])
                    edit(block, tail, tail[:-1] + r.choice(words.PROVISOS) + ".")
            elif step == "insert":
                block = self.pick(both)
                if block:
                    self.used_anchor.add(block.id)
                    self.claims(block.id).append(("*", person))
                    insert(block, self.new_wording())
            elif step == "delete":
                block = self.pick(both)
                if block and all(p.kind == "text" for p in block.pieces) and not block.box:
                    self.claims(block.id).append(("*", person))
                    delete(block)
            elif step == "comment":
                block = self.pick(both)
                if block:
                    phrase = " ".join(block.text().split(" ")[1:4])
                    if any(p.kind == "text" and phrase in p.text for p in block.pieces):
                        text = r.choice(self.comments(person))
                        made = self.add_comment(doc, block, phrase, person, text)
                        self.claims(block.id).append((phrase, person))
                        self.op("comment", person, block, new=text)
                        if r.random() < 0.5:
                            reply = r.choice(words.REPLIES)
                            self.add_reply(doc, block, made, JUNIOR, reply)
                            self.op("reply", JUNIOR, block, new=reply, parent=text)
            elif step == "layout":
                self.layout_change(doc, base, current, person, tracked(), both)
            elif step == "move":
                block = self.pick(both)
                if block and block.pieces[0].kind == "text" and len(block.pieces) == 1 and not block.box:
                    target = self.pick(both)
                    if target and target.id != block.id:
                        for b in (block, target):
                            self.claims(b.id).append(("*", person))
                            self.used_anchor.add(b.id)
                        t, made = tracked(), deepcopy(block)
                        made.id = self.new_id()
                        if t:
                            block.rev, made.rev = ("moveFrom", person), ("moveTo", person)
                        else:
                            doc.blocks.remove(block)
                        doc.blocks.insert(doc.blocks.index(target) + 1, made)
                        self.op("move", person, block, after=target.id)

        if version < self.versions:
            # The document moved on after this copy was sent out.
            since = [m for m in self.moved_on if base.find(m[0]) is not None and current.find(m[0]) is not None and m[1] in base.find(m[0]).text()
                     and m[2] not in base.find(m[0]).text()
                     and m[2] in current.find(m[0]).text() and (m[0], "late") not in self.late]
            for block_id, old, new, rival in since[:1 + len(since) // 4]:
                self.late.add((block_id, "late"))
                edit(doc.find(block_id), old, rival, clash=f"current-{block_id}", against_current=new)
            for block_id, old, new, _ in since[1 + len(since) // 4:][:3]:
                block = doc.find(block_id)
                other = self.find_swap(block, "", taken=[old, new])
                if other:
                    self.late.add((block_id, "late"))
                    edit(block, other[0], other[1])
            for gone in self.removed:
                block = doc.find(gone.id)
                if block is not None and (gone.id, "late") not in self.late:
                    self.late.add((gone.id, "late"))
                    swap = self.find_swap(block, "")
                    if swap:
                        edit(block, swap[0], swap[1], gone=True)
                    break
        return doc

    def layout_change(self, doc, base, current, person, tracked, both):
        """Things other than words: bold, indents, table rows and cells, notes, links, the header, the text box."""
        kind = self.layout_kinds.pop(0)
        self.layout_kinds.append(kind)
        if kind == "bold":
            block = self.pick(both)
            phrase = " ".join(block.text().split(" ")[1:4]) if block else ""
            for index, piece in enumerate(block.pieces if block else []):
                if piece.kind == "text" and phrase in piece.text:
                    before, after = piece.text.split(phrase, 1)
                    block.pieces[index:index + 1] = [p for p in (Piece(before), Piece(phrase, bold=True, bold_by=person if tracked else None), Piece(after)) if p.text]
                    self.claims(block.id).append(("*", person))
                    self.op("bold", person, block, new=phrase)
                    break
        elif kind == "indent":
            block = self.pick(both, kinds=("plain", "p2"))
            if block:
                block.indent, block.indent_by = 1800, person if tracked else None
                self.claims(block.id).append(("*", person))
                self.op("indent", person, block, new="1800")
        elif kind in {"cell", "row"}:
            tables = [b for b in doc.blocks if b.kind == "table" and not self.claims(b.id) and current.find(b.rows[0][0][0].id) is not None]
            if not tables:
                return
            table = self.random.choice(tables)
            self.claims(table.id).append(("*", person))
            if kind == "cell":
                cell = table.rows[self.random.randrange(1, len(table.rows))][0][2]
                old, new = cell.text(), f"£{self.random.randrange(9100, 9900)}"
                self.replace(cell, old, new, person, tracked)
                self.op("edit", person, cell, old=old, new=new)
            else:
                texts = [f"Extra item {len(self.ops)}", "month", f"£{self.random.randrange(9100, 9900)}"]
                cells = [self.para("cell", t) for t in texts]
                for cell in cells:
                    if tracked:
                        cell.rev = ("ins", person)
                table.rows.append((cells, person if tracked else None))
                self.op("row", person, table.rows[-2][0][0], new=texts[0])
        elif kind == "new note":
            block = self.pick(both)
            if block:
                key, note = self.new_id(), f" {self.random.choice(words.NEW_FOOTNOTES)} Raised by {person} as point {len(self.ops)}."
                doc.notes[key] = Block(key, "note", [Piece(note)])
                block.pieces.append(Piece(kind="note", data=key, rev=("ins", person) if tracked else None))
                self.claims(block.id).append(("*", person))
                self.op("note", person, block, new=note.strip())
        elif kind == "note edit" and base.notes:
            # The clause that holds the note may have been deleted in this copy.
            held = {p.data for b in doc.blocks if not (b.rev and b.rev[0] == "del") for p in b.pieces if p.kind == "note"}
            key = next((k for k in base.notes if not self.claims(k) and k in current.notes and k in held), None)
            if key:
                self.claims(key).append(("*", person))
                old = doc.notes[key].text().split(" ")[-1]
                self.replace(doc.notes[key], old, "signature, and no later than Friday.", person, tracked)
                self.op("edit", person, doc.notes[key], old=old, new="signature, and no later than Friday.")
        elif kind == "link" and doc.links and not self.claims("link1"):
            block = next((b for b in doc.walk() if any(p.kind == "link" and p.data == 1 for p in b.pieces)), None)
            if block is None:
                return  # its clause was deleted in this copy
            self.claims("link1").append(("*", person))
            doc.links[1] += "-updated"
            self.op("link", person, block, new=doc.links[1])
        elif kind == "header" and not self.claims("header"):
            self.claims("header").append(("*", person))
            self.replace(doc.header, "confidential draft", "subject to contract", person, tracked)
            self.op("edit", person, doc.header, old="confidential draft", new="subject to contract")
        elif kind == "box":
            block = next((b for b in doc.blocks if b.box and not self.claims(b.box.id)), None)
            if block is not None:
                self.claims(block.box.id).append(("*", person))
                old = block.box.text().split("£")[1]
                self.replace(block.box, old, "777,000.", person, tracked)
                self.op("box", person, block, old=old, new="777,000.")

    def build(self, folder):
        self.moved_on, self.removed, self.late, self.used_anchor = [], [], set(), set()
        self.layout_kinds = ["bold", "cell", "header", "new note", "row", "box", "link", "indent", "note edit"]
        docs = [self.first_version()]
        for _ in range(self.versions - 1):
            docs.append(self.next_version(docs[-1]))
        folder.mkdir(parents=True, exist_ok=True)
        for number, doc in enumerate(docs, 1):
            (folder / f"v{number}.docx").write_bytes(Writer(doc, f"{self.name}{number}").save())
        planned, copies = self.plan_clashes(docs, self.copies), []
        for index, (person, version, mode, resaved) in enumerate(self.copies):
            doc = self.make_copy(docs, index, planned[index])
            name = f"copy-{self.people[person].split()[0].lower()}.docx"
            (folder / name).write_bytes(Writer(doc, f"{self.name}{name}").save())
            if resaved:
                resave(folder / name)
            copies.append({"file": name, "person": self.people[person], "base": f"v{version}", "marked": mode, "resaved": resaved})
        kind = "one version" if len({c["base"] for c in copies}) == 1 else "several versions"
        return {"name": self.name, "round": kind, "current": f"v{self.versions}.docx", "versions": [f"v{n}.docx" for n in range(1, self.versions + 1)],
                "copies": copies, "pending_author": OTHER_SIDE, "ops": self.ops, "blocks": [b.id for b in docs[-1].walk()],
                "texts": {b.id: b.text() for b in docs[-1].walk()}, "base_texts": {b.id: b.text() for d in docs for b in d.walk() if docs[-1].find(b.id) is None}}


def resave(path):
    """Open and save the copy in LibreOffice, as happens when a reviewer doesn't use Word."""
    soffice = shutil.which("soffice")
    if not soffice:
        raise SystemExit("LibreOffice (soffice) is needed to build the re-saved copies.")
    with tempfile.TemporaryDirectory() as scratch:
        subprocess.run([soffice, "--headless", f"-env:UserInstallation=file://{scratch}/profile", "--convert-to", "docx:MS Word 2007 XML",
                        "--outdir", f"{scratch}/out", str(path)], check=True, capture_output=True, timeout=180)
        shutil.copy(Path(scratch) / "out" / path.name, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", default="1")
    args = parser.parse_args()
    from benchmark.rounds import ROUNDS, RoundBuilder

    for case, builder in [*((c, Builder) for c in CASES), *((c, RoundBuilder) for c in ROUNDS)]:
        truth = builder(case, args.seed).build(args.out / "inputs" / case[0])
        target = args.out / "truth" / f"{case[0]}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(truth, indent=1, ensure_ascii=False), encoding="utf-8")
        print(case[0], f"{len(truth['versions'])} versions, {len(truth['copies'])} copies, {len(truth['ops'])} planted changes")


if __name__ == "__main__":
    main()
