"""Combine markups: settling a clash in Word leaves the right words, formatting and clause numbers."""

import io
from unittest import TestCase
from zipfile import ZipFile

from lxml import etree

from tests.fixtures import B, P, docx
from tests.test_carry import TEXT, W, merge, notes, part, settle, words

LEVELS = "".join(f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="{text}"/></w:lvl>' for i, text in enumerate(("%1.", "%1.%2")))
NUMBERING = f'<w:abstractNum w:abstractNumId="0">{LEVELS}</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'


def settled(raw, accept=(), reject=()):
    """The file after accepting every change by ``accept`` and rejecting every change by ``reject``, as Word does by reviewer."""
    root = part(raw)
    everyone = {n.get(W + "author") for n in root.iter(W + "ins", W + "del", W + "rPrChange", W + "pPrChange")}
    for who, yes in [*((a, True) for a in accept), *((a, False) for a in reject)]:
        assert who in everyone, (who, everyone)
        # Hide everybody else's changes from ``settle``.
        others = [n for n in root.iter(W + "ins", W + "del", W + "rPrChange", W + "pPrChange") if n.get(W + "author") != who]
        others += [t for n in others for t in n.iter(W + "delText")]
        for node in others:
            node.tag = node.tag.replace("}", "}other-")
        settle(root, yes)
        for node in others:
            node.tag = node.tag.replace("}other-", "}")
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, etree.tostring(root) if info.filename == "word/document.xml" else source.read(info))
    return out.getvalue()


def lines(raw):
    return [words(p) for p in part(raw).iter(W + "p")]


def numbered(raw):
    from foldin.styles import paragraph_formats

    return [(p.number, p.text) for p in paragraph_formats(raw)]


def bold(raw):
    return [words(r) for r in part(raw).iter(W + "r") if r.find(f"{W}rPr/{W}b") is not None and words(r)]


class ClashTests(TestCase):
    def edited(self, new, old="30 days"):
        return docx(*(P(t.replace(old, new)) for t in TEXT))

    def test_choosing_one_person_never_brings_the_old_words_back(self):
        result = merge(docx(*(P(t) for t in TEXT)), ("Anne", self.edited("60 weeks")), ("Ben", self.edited("90 hours")))
        deleters = {n.get(W + "author") for n in part(result.docx).iter(W + "del")}
        self.assertEqual(deleters, {"Anne and Ben"})
        for winner, loser, wording in (("Anne", "Ben", "60 weeks"), ("Ben", "Anne", "90 hours")):
            chosen = settled(result.docx, accept=[winner], reject=[loser])
            self.assertEqual(lines(chosen)[0], TEXT[0].replace("30 days", wording))
            self.assertEqual(lines(settled(chosen, accept=["Anne and Ben"])), [TEXT[0].replace("30 days", wording), *TEXT[1:]])
        self.assertEqual(notes(result.docx)[0].split("\n")[0],
                         'Anne and Ben changed this text differently. Accept the deletion, accept the wording you want and reject the other.')

    def test_the_same_edit_by_two_people_survives_rejecting_one_of_them(self):
        base = docx(*(P(t) for t in TEXT))
        both = lambda own: docx(P(TEXT[0].replace("30 days", "60 days")), P(TEXT[1].replace("14", own)), P(TEXT[2]))  # noqa: E731
        result = merge(base, ("Anne", both("14")), ("Ben", both("21")))
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "ins")}, {"Anne and Ben", "Ben"})
        self.assertEqual([i["placed"] + i["duplicates"] for i in result.report["inputs"]], [1, 2])

    def test_people_who_want_the_same_wording_are_named_together(self):
        result = merge(docx(*(P(t) for t in TEXT)), *((who, self.edited(new)) for who, new in (("Anne", "60 weeks"), ("Ben", "90 hours"), ("Cy", "60 weeks"))))
        self.assertIn('\nAnne and Cy: "60 weeks"\nBen: "90 hours"', notes(result.docx)[0])
        self.assertEqual(sorted(result.report["collisions"][0]["authors"]), ["Anne", "Ben", "Cy"])
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "ins")}, {"Anne and Cy", "Ben"})

    def test_the_same_new_clause_from_two_people_clashes_with_a_third(self):
        new = {"Anne": "Any dispute about interest is decided by an expert.", "Ben": "The Seller keeps records for six years."}
        new["Cy"] = new["Anne"]
        result = merge(docx(*(P(t) for t in TEXT)), *((who, docx(P(TEXT[0]), P(text), *(P(t) for t in TEXT[1:]))) for who, text in new.items()))
        self.assertIn(f'\nAnne and Cy: "{new["Anne"]}"\nBen: "{new["Ben"]}"', notes(result.docx)[0])
        self.assertEqual(sorted(result.report["collisions"][0]["authors"]), ["Anne", "Ben", "Cy"])

    def test_three_people_share_the_deletion(self):
        result = merge(docx(*(P(t) for t in TEXT)), *((who, self.edited(new)) for who, new in (("Anne", "60 weeks"), ("Ben", "90 hours"), ("Cy", "2 years"))))
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "del")}, {"Anne, Ben and Cy"})
        self.assertIn("accept the wording you want and reject the others.", notes(result.docx)[0])

    def test_added_words_that_differ_need_no_deletion(self):
        base = docx(*(P(t) for t in TEXT))
        result = merge(base, ("Anne", self.edited("the order in full.", "the order.")), ("Ben", self.edited("the order by noon.", "the order.")))
        self.assertEqual(list(part(result.docx).iter(W + "del")), [])
        self.assertEqual(notes(result.docx)[0].split("\n")[0], "Anne and Ben each added different words here. Accept the wording you want and reject the other.")

    def test_two_new_clauses_may_both_stay(self):
        new = "Any dispute about interest is decided by an expert.", "The Seller keeps records for six years."
        result = merge(docx(*(P(t) for t in TEXT)), *((who, docx(P(TEXT[0]), P(text), *(P(t) for t in TEXT[1:]))) for who, text in zip(("Anne", "Ben"), new)))
        self.assertEqual(notes(result.docx)[0].split("\n")[0], "Anne and Ben each added something new here. Accept both if they work together, or reject the one you don't want.")

    def test_only_the_words_that_differ_clash_with_the_current_version(self):
        text = "The Client shall pay each invoice within thirty (30) days of receipt, without set-off or deduction."
        doc = lambda new: docx(P(text.replace("thirty (30)", new)), *(P(t) for t in TEXT))  # noqa: E731
        result = merge(doc("thirty (30)"), ("Tom", doc("fourteen (14)")), current=doc("forty-five (45)"))
        root = part(result.docx)
        self.assertEqual([words(n, n.tag == W + "del") for n in root.iter(W + "del", W + "ins")][-1], "fourteen (14")
        self.assertEqual("".join(words(n, True) for n in root.iter(W + "del")), "forty-five (45")
        self.assertEqual(notes(result.docx), ['This text has changed since Tom saw it. To keep the current version, reject both changes. To use Tom\'s wording, accept both.\n'
                                              'Current version: "forty-five (45)"\nTom: "fourteen (14)"'])
        self.assertEqual(lines(settled(result.docx, accept=["Tom"]))[0], text.replace("thirty (30)", "fourteen (14)"))

    def test_each_wording_keeps_its_formatting(self):
        doc = lambda *parts: docx(P(*parts), *(P(t) for t in TEXT))  # noqa: E731
        base = doc(B("Fees"), " means the sums in the Schedule and any interest.")
        anne = doc(B("Charges"), " means the sums in the Schedule and any interest.")
        ben = doc(B("Fees"), " or ", B("Costs"), " means the sums in the Schedule and any interest.")
        result = merge(base, ("Anne", anne), ("Ben", ben))
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(len(result.report["collisions"]), 1)
        everyone = {n.get(W + "author") for n in part(result.docx).iter(W + "del")}
        for winner, loser, copy in (("Anne", "Ben", anne), ("Ben", "Anne", ben)):
            chosen = settled(result.docx, accept=[winner, *everyone], reject=[loser])
            self.assertEqual(lines(chosen), lines(copy))
            self.assertEqual("".join(bold(chosen)), "".join(bold(copy)))

    def test_formatting_is_kept_when_the_current_version_moved_on(self):
        doc = lambda *parts: docx(P(*parts), *(P(t) for t in TEXT))  # noqa: E731
        base = doc(B("Fees"), " are due within 30 days and bear interest.")
        tom = doc(B("Fees"), " are due within ", B("14 hours"), " and bear interest.")
        result = merge(base, ("Tom", tom), current=doc(B("Fees"), " are due within 45 days and bear interest."))
        self.assertEqual(result.report["unplaced"], [])
        chosen = settled(result.docx, accept=["Tom"])
        self.assertEqual(lines(chosen), lines(tom))
        self.assertEqual("".join(bold(chosen)), "".join(bold(tom)))


class ClauseNumberTests(TestCase):
    """Whatever somebody chooses, the clauses are numbered as they would be in that person's copy."""
    CLAUSES = [("Payment", 0), ("The Buyer pays within 30 days.", 1), ("The Seller may subcontract with prior written consent.", 1), ("Interest runs daily.", 1), ("Law", 0), ("English law applies.", 1)]

    def doc(self, *clauses):
        return docx(*(P(t, num=1, level=level) for t, level in clauses), numbering_xml=NUMBERING)

    def test_one_deletes_the_clause_and_another_edits_it(self):
        base, gone = self.doc(*self.CLAUSES), self.doc(*self.CLAUSES[:2], *self.CLAUSES[3:])
        kept = self.doc(*self.CLAUSES[:2], ("The Seller may subcontract with prior written consent, not to be unreasonably withheld.", 1), *self.CLAUSES[3:])
        for copies in ((("Anne", gone), ("Ben", kept)), (("Ben", kept), ("Anne", gone))):
            result = merge(base, *copies)
            names = " and ".join(who for who, _ in copies)
            self.assertEqual([c["authors"] for c in result.report["collisions"]], [[who for who, _ in copies]])
            self.assertEqual(numbered(settled(result.docx, reject=["Ben", names])), numbered(base))
            self.assertEqual(numbered(settled(result.docx, accept=[names], reject=["Ben"])), numbered(gone))
            self.assertEqual(numbered(settled(result.docx, accept=[names, "Ben"])), numbered(kept))
            (note,) = notes(result.docx)
            self.assertIn("Anne: deleted it", note)
            self.assertIn('Ben: "The Seller may subcontract with prior written consent, not to be unreasonably withheld."', note)

    def test_a_commented_clause_stays_in_place_and_the_note_mentions_the_empty_line(self):
        from tests.fixtures import C, Comment

        clause = lambda new="": P(C(1, "The Seller"), f" may subcontract with prior written consent{new}.", num=1, level=1)  # noqa: E731
        doc = lambda *middle: docx(P("Payment", num=1), *middle, P("Interest runs daily.", num=1, level=1), numbering_xml=NUMBERING,  # noqa: E731
                                   comments=[Comment(1, "Cy", "Is this usual?")] if middle else ())
        base = doc(clause())
        result = merge(base, ("Anne", doc()), ("Ben", doc(clause(", not to be withheld"))))
        self.assertEqual(numbered(settled(result.docx, reject=["Ben", "Anne and Ben"])), numbered(base))
        self.assertEqual(numbered(settled(result.docx, accept=["Ben", "Anne and Ben"])), numbered(doc(clause(", not to be withheld"))))
        self.assertTrue(notes(result.docx)[0].split("\n")[0].endswith("or reject it to leave the text out. If you leave it out, delete the empty line too."))

    def test_clashing_new_clauses_are_numbered(self):
        base = self.doc(*self.CLAUSES)
        new = [("The Buyer pays in sterling.", 1), ("Nobody may assign this agreement.", 1)]
        copies = [self.doc(*self.CLAUSES[:2], clause, *self.CLAUSES[2:]) for clause in new]
        result = merge(base, ("Anne", copies[0]), ("Ben", copies[1]))
        self.assertEqual(numbered(settled(result.docx, accept=["Anne"], reject=["Ben"])), numbered(copies[0]))
        self.assertEqual(numbered(settled(result.docx, accept=["Ben"], reject=["Anne"])), numbered(copies[1]))
        self.assertEqual([n for n, _ in numbered(settled(result.docx, accept=["Anne", "Ben"]))], ["1", "1.1", "1.2", "1.3", "1.4", "1.5", "2", "2.1"])

    def test_a_new_clause_joins_the_right_list_when_the_copy_renumbered_its_lists(self):
        other = LEVELS.replace('"%1."', '"(%1)"').replace('"%1.%2"', '"(%2)"')
        two = lambda first, second: "".join(f'<w:abstractNum w:abstractNumId="{i}">{x}</w:abstractNum>' for i, x in enumerate((LEVELS, other)))\
            + "".join(f'<w:num w:numId="{i}"><w:abstractNumId w:val="{a}"/></w:num>' for i, a in ((first, 0), (second, 1)))  # noqa: E731
        make = lambda clauses, num: docx(*(P(t, num=num, level=level) for t, level in clauses), numbering_xml=two(num, 3 - num))  # noqa: E731
        base = make(self.CLAUSES, 1)
        copy = make([*self.CLAUSES[:2], ("The Buyer pays in sterling.", 1), *self.CLAUSES[2:]], 2)
        result = merge(base, ("Anne", copy))
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(numbered(settled(result.docx, accept=["Anne"])), numbered(copy))


class CombineAgainTests(TestCase):
    """A combined draft can be one of the copies in the next merge."""

    def test_a_shared_deletion_belongs_to_both_people_again(self):
        base = docx(*(P(t) for t in TEXT))
        first = merge(base, *((who, docx(*(P(t.replace("30 days", new)) for t in TEXT))) for who, new in (("Anne", "60 weeks"), ("Ben", "90 hours"))))
        again = merge(base, ("Draft", first.docx))
        self.assertEqual([c["authors"] for c in again.report["collisions"]], [["Anne", "Ben"]])
        self.assertEqual(notes(again.docx), notes(first.docx))
        self.assertEqual(lines(again.docx), lines(first.docx))

    def test_a_deleted_and_edited_clause_clashes_again(self):
        base = docx(*(P(t) for t in TEXT))
        gone, kept = docx(P(TEXT[0]), P(TEXT[2])), docx(P(TEXT[0]), P(TEXT[1].replace("14 days", "21 working days")), P(TEXT[2]))
        first = merge(base, ("Anne", gone), ("Ben", kept))
        again = merge(base, ("Draft", first.docx))
        self.assertEqual([c["authors"] for c in again.report["collisions"]], [["Anne", "Ben"]])
        self.assertEqual(notes(again.docx), notes(first.docx))
        self.assertEqual(lines(again.docx), lines(first.docx))
