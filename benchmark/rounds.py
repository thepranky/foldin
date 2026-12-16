"""One version of an agreement goes out to several specialists, and everything that comes back is worked in.

This is the usual way a contract is reviewed. Each specialist keeps mostly to
their own clauses, comments more than they edit, and answers the questions the
sender left. They meet on the clauses everybody cares about. Some only comment,
some send back nothing, and some mark up a colleague's copy instead of a clean one.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

from benchmark.build import FULL, MID, PEOPLE, Builder
from benchmark.model import Piece

SENDER = PEOPLE[0]
# name -> (area, the clauses they were asked to look at)
SPECIALISTS = {
    "Nadia Rahman": ("Tax", ["Price and payment", "Expenses", "Consequences of termination"]),
    "Owen Griffiths": ("Employment", ["Staff", "Governance", "Termination"]),
    "Sofia Lindqvist": ("Data protection", ["Data protection", "Security", "Records and audit"]),
    "Daniel Mbeki": ("IP", ["Intellectual property", "Third-party claims", "Confidential information"]),
    "Grace Tan": ("Insurance", ["Insurance", "Limitation of liability", "Warranties"]),
    "Yusuf Demir": ("Finance", ["Price and payment", "Financial undertakings", "Change procedure"]),
    "Elena Petrova": ("Disputes", ["Disputes", "Governing law", "Notices", "General"]),
    "Hannah Weiss": ("Regulatory", ["Compliance", "Business continuity", "Events outside a party’s control", "Conditions"]),
    "Callum Reid": ("Commercial", ["Scope", "Commencement and term", "Assignment and subcontracting"]),
}
TEAM = list(SPECIALISTS)
TAX, EMPLOYMENT, DATA, IP, INSURANCE, FINANCE, DISPUTES, REGULATORY, COMMERCIAL = range(len(TEAM))
SHARED = {"Limitation of liability", "Termination", "Price and payment", "Warranties", "Confidential information", "General"}  # everybody has a view on these
STEPS = ["comment", "edit", "comment", "proviso", "layout", "comment", "insert", "edit", "comment", "delete", "edit", "layout", "comment", "move"]
QUESTION = "{area} team: please confirm you are happy with this."
ANSWERS = ["Confirmed, no {area} concerns.", "We would prefer a narrower version. See our mark-up.", "Fine from a {area} point of view, subject to the client’s instructions.",
           "Not yet. We are waiting for figures from the client."]
COMMENTS = ["{area}: this needs the client’s instructions.", "{area}: we usually see a cap here.", "{area}: please keep this wording, it was negotiated last time.",
            "{area}: is this consistent with the schedule?", "{area}: this goes further than the law requires.", "{area}: no objection, but flag it to the client.",
            "{area}: the other side will push back on this.", "{area}: we need a defined term here.", "{area}: please delete if the point has been dropped."]
NOTES = ["[{area} note: figure to be confirmed.]", "[{area} note: subject to client instructions.]", "[{area} note: align with the side letter.]"]

# How a copy comes back: (specialist, "tracked" | "clean" | "mixed" | "comments" only | "nothing", re-saved elsewhere, marked up on top of this person's copy)
T, C, M, ONLY, NIL = "tracked", "clean", "mixed", "comments", "nothing"
# name, subject, {A}, {B}, clauses, schedules, saved versions, the version that went out, the copies
ROUNDS = [
    ("11-services-agreement", "the support services", "Wren Support Limited", "Copperfield Foods plc", [*MID[:6], "Insurance", "Staff", *MID[7:]], 0, 1, 1,
     [(TAX, T), (EMPLOYMENT, T), (DATA, ONLY), (INSURANCE, T), (DISPUTES, C)]),
    ("12-distribution-agreement", "the products", "Halden Instruments Limited", "Marlow Trading GmbH", [*MID, "Insurance", "Compliance", "Title and risk"], 2, 1, 1,
     [(TAX, T), (IP, T), (INSURANCE, ONLY), (REGULATORY, M), (COMMERCIAL, T)]),
    ("13-data-processing-agreement", "the processing services", "Bluebell Cloud Limited", "Thornbury Credit Union", [*MID, "Security", "Records and audit", "Business continuity"], 1, 2, 2,
     [(DATA, T), (IP, NIL), (INSURANCE, T), (REGULATORY, T), (DISPUTES, ONLY), (FINANCE, C)]),
    ("14-employment-services-agreement", "the staffing services", "Pennant People Limited", "Ravensworth Hotels plc", [*MID, "Staff", "Expenses", "Insurance", "Governance"], 4, 2, 2,
     [(EMPLOYMENT, T), (TAX, T), (DATA, T), (INSURANCE, ONLY), (FINANCE, T), (DISPUTES, NIL)]),
    ("15-technology-licence", "the platform", "Kestrel Labs Limited", "Ottery Insurance plc", FULL, 5, 2, 2,
     [(IP, T), (DATA, T), (TAX, ONLY), (INSURANCE, T), (REGULATORY, T, False, IP), (COMMERCIAL, M)]),
    ("16-manufacturing-agreement", "the components", "Tarn Castings Limited", "Velden Motors AG", [*FULL, "Title and risk", "Inspection and acceptance"], 7, 3, 2,  # the sender kept drafting
     [(TAX, T), (IP, T), (INSURANCE, C), (REGULATORY, ONLY), (FINANCE, T), (COMMERCIAL, T)]),
    ("17-business-transfer-agreement", "the business", "Severn Retail Group plc", "Ashlar Stores Limited", ["Conditions", "Title and risk", *FULL], 10, 3, 3,
     [(TAX, T), (EMPLOYMENT, T), (DATA, T), (IP, C), (INSURANCE, T, False, TAX), (DISPUTES, ONLY), (FINANCE, T)]),
    ("18-framework-agreement", "the framework services", "Orrin Consulting LLP", "Dunmore Borough Council", FULL, 14, 2, 2,
     [(TAX, T), (EMPLOYMENT, M), (DATA, T), (IP, T), (INSURANCE, ONLY), (REGULATORY, T), (DISPUTES, T), (COMMERCIAL, NIL)]),
    ("19-project-agreement", "the project", "Greywell Infrastructure Limited", "Penrose Water plc", ["Conditions", "Financial undertakings", *FULL], 20, 4, 3,  # the sender kept drafting
     [(TAX, T), (EMPLOYMENT, T), (DATA, ONLY), (INSURANCE, T), (FINANCE, T, False, TAX), (REGULATORY, T), (DISPUTES, C), (COMMERCIAL, T)]),
    ("20-global-services-agreement", "the global services", "Aldermoor Systems plc", "Castlegate Pharma plc", ["Conditions", "Financial undertakings", *FULL, "Inspection and acceptance"], 30, 3, 3,
     [(TAX, T), (EMPLOYMENT, T), (DATA, T), (IP, T), (INSURANCE, M), (FINANCE, ONLY), (DISPUTES, T), (REGULATORY, T, False, EMPLOYMENT), (COMMERCIAL, T, True)]),
]


class RoundBuilder(Builder):
    people, steps = TEAM, STEPS

    def __init__(self, case, seed):
        *rest, sent, team = case
        rows = [(*row, *(False, None)[len(row) - 2:]) for row in team]
        super().__init__((*rest, [(who, sent, how, resaved) for who, how, resaved, _ in rows]), seed)
        self.on_top_of = {i: next(k for k, other in enumerate(rows) if other[0] == row[3]) for i, row in enumerate(rows) if row[3] is not None}
        self.made, self.areas, self.asked, self.busy, self.focus = {}, {}, {}, [], None

    # The version that goes out ------------------------------------------

    def first_version(self):
        doc = super().first_version()
        topic = None
        for block in doc.blocks:
            topic = block.text() if block.kind in {"h1", "sch"} else topic
            self.areas.setdefault(topic, set()).add(block.id)
        # A question for each specialist in their own clauses, and one for everybody.
        for who, *_ in self.copies:
            area, _ = SPECIALISTS[TEAM[who]]
            self.focus = self.clauses(who)
            self.ask(doc, [TEAM[who]], QUESTION.format(area=area))
        self.focus = self.shared()
        self.ask(doc, [TEAM[who] for who, *_ in self.copies], "All: any concerns with this clause?")
        self.focus = None
        return doc

    def ask(self, doc, people, text):
        block = self.pick([doc])
        if block:
            phrase = " ".join(block.text().split(" ")[1:4])
            self.claims(block.id).append(("*", SENDER))
            self.add_comment(doc, block, phrase, SENDER, text)
            for person in people:
                self.asked.setdefault(person, []).append((block.id, text))

    def clauses(self, who):
        return set().union(*(self.areas.get(t, set()) for t in SPECIALISTS[TEAM[who]][1]))

    def shared(self):
        return set().union(*(self.areas.get(t, set()) for t in SHARED))

    def pick(self, docs, **options):
        if self.focus and self.random.random() < 0.75:
            found = super().pick([replace(docs[0], blocks=[b for b in docs[0].blocks if b.id in self.focus]), *docs[1:]], **options)
            if found:
                return found
        return super().pick(docs, **options)

    # The copies that come back ------------------------------------------

    def plan_clashes(self, docs, copies):
        r, planned = self.random, {i: [] for i in range(len(copies))}
        editors = [i for i, c in enumerate(copies) if c[2] not in {ONLY, NIL}]
        bases = [docs[copies[0][1] - 1], docs[-1]]

        def group(size):
            """People who worked apart: nobody clashes with the colleague whose copy they started from."""
            while True:
                found = sorted(r.sample(editors, size))
                if not any(self.on_top_of.get(i) in found for i in found):
                    return found

        self.focus = self.shared()
        kinds = [("rewrite", 2), ("rewrite", 3), ("same place", 2), ("delete", 2), ("rewrite", 2), ("delete", 3), ("same place", 3)]
        for number in range(3 + len(docs[-1].blocks) // 45):
            (kind, size), name = kinds[number % len(kinds)], f"clash-{number + 1}"
            block = self.pick(bases, want_swap=kind != "same place")
            if block is None:
                continue
            who = group(min(size, len(editors) - 1))
            self.claims(block.id).append(("*", name))
            if kind == "same place":
                self.used_anchor.add(block.id)
                said = set()
                for i in who:
                    wording = next(w for w in iter(self.new_wording, None) if w not in said)
                    said.add(wording)
                    planned[i].append(("insert", block.id, wording, name))
                continue
            old, new, rival = self.find_swap(block, "")
            for i, wording in zip(who, [new, rival, f"{rival} (where practicable)"]):
                planned[i].append(("edit", block.id, old, wording, name))
            if kind == "delete":
                planned[who[-1]][-1] = ("delete", block.id, name)
        for number in range(1 + len(docs[-1].blocks) // 100):
            # Several people make the same change.
            block = self.pick(bases, want_swap=True)
            if block:
                self.claims(block.id).append(("*", "same"))
                old, new, _ = self.find_swap(block, "")
                for i in group(2 + number % 2 if len(editors) > 3 else 2):
                    planned[i].append(("edit", block.id, old, new, None, f"same-{number + 1}"))
            # Several people work on one paragraph without touching the same words: one edits, others comment or leave a note at the end.
            block = self.pick(bases, want_swap=True)
            if block and block.pieces[-1].kind == "text" and block.pieces[-1].rev is None:
                self.claims(block.id).append(("*", "busy"))
                old, new, _ = self.find_swap(block, "")
                editor, *others = group(min(3, len(editors) - 1))
                planned[editor].append(("edit", block.id, old, new, None))
                talkers = [i for i, c in enumerate(copies) if i != editor and c[2] != NIL and self.on_top_of.get(i) != editor and self.on_top_of.get(editor) != i]
                self.busy.append((block.id, old, r.sample(talkers, min(3, len(talkers))), others[0]))
        self.focus = None
        return planned

    def sent_to(self, index, base):
        self.index = index
        self.focus = self.clauses(self.copies[index][0])
        return deepcopy(self.made[self.on_top_of[index]] if index in self.on_top_of else base)

    def make_copy(self, docs, index, planned):
        mode = self.copies[index][2]
        self.steps = ["comment"] if mode == ONLY else STEPS
        doc = docs[self.copies[index][1] - 1]
        if mode != NIL:
            doc = super().make_copy(docs if mode != ONLY else docs[:self.copies[index][1]], index, planned)
        self.made[index], self.focus = doc, None
        return doc

    def size(self, index, doc):
        return 5 + len(doc.blocks) // 30

    def comments(self, person):
        return [c.format(area=SPECIALISTS[person][0]) for c in COMMENTS]

    def extras(self, doc, index, person, tracked):
        r, area = self.random, SPECIALISTS[person][0]
        for block_id, question in self.asked.get(person, []):
            block = doc.find(block_id)
            parent = next((c.id for c in doc.comments if c.text == question), None)
            if block is None or parent is None or r.random() < 0.2:
                continue  # some questions go unanswered
            text = r.choice(ANSWERS).format(area=area)
            self.add_reply(doc, block, parent, person, text)
            self.op("reply", person, block, new=text, parent=question)
        for block_id, phrase, talkers, noter in self.busy:
            block = doc.find(block_id)
            if block is None:
                continue
            if index in talkers:
                text = r.choice(self.comments(person))
                self.add_comment(doc, block, phrase, person, text)
                self.op("comment", person, block, new=text)
            if index == noter:
                note, text = f" {r.choice(NOTES).format(area=area)}", block.text()
                parts = text.split(" ")
                # The last few words, or more if those appear twice: the score looks for them.
                tail = next((t for n in range(4, len(parts)) if text.count(t := " ".join(parts[-n:])) == 1), text)
                block.pieces.append(Piece(note, rev=("ins", person) if tracked() else None))
                self.op("edit", person, block, old=tail, new=tail + note)

    def after_edit(self, doc, block, new, who):
        """People often explain an edit in a comment on their own new words."""
        if new.strip() and block.kind in {"p2", "p3", "plain"} and self.random.random() < 0.3:
            area = SPECIALISTS.get(who, SPECIALISTS[TEAM[self.copies[self.index][0]]])[0]
            text = f"{area}: changed to match the client’s standard terms, point {len(self.ops)}."
            self.add_comment(doc, block, new, who, text)
            self.op("comment", who, block, new=text)
