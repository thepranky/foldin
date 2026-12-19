import unittest

from foldin import MergeInput, combine
from tests.fixtures import Del, Ins, P, docx
from tests.test_fifth_review import accepted
from tests.test_last_review import WHEN

A = "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order."
Z = "This agreement is governed by the law of Ruritania."
N = "Not used."
NEW = "Risk in the Goods passes to the Customer on delivery."
CY = "Each party shall keep the terms of this agreement confidential."


def merge(current, **copies):
    build = lambda paras: docx(*[p if isinstance(p, P) else P(p) for p in paras])  # noqa: E731
    return combine(("now", build(current)), [MergeInput(f"{n}.docx", build(c), n) for n, c in copies.items()], {}, when=WHEN)


class AlikeClauses(unittest.TestCase):
    def check(self, result, want):
        self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean"] * len(result.report["inputs"]))
        self.assertEqual(accepted(result), want)

    def test_a_new_clause_beside_alike_ones_is_not_read_as_a_rewording_of_one(self):
        ben = [A, N, NEW, N, N, "Not used and of no effect.", Z]
        cy = [A, N, N, "Not used (see clause 14).", N, Z]
        self.check(merge([A, N, N, N, N, Z], Ben=ben, Cy=cy), [A, N, NEW, N, "Not used (see clause 14).", "Not used and of no effect.", Z])

    def test_the_alike_clause_struck_out_with_tracking_is_the_one_taken_out(self):
        ben = [A, P(Ins(NEW, "Ben")), N, P(Del(N, "Ben")), Z]
        self.check(merge([A, N, N, Z], Ben=ben, Cy=[A, N, CY, N, Z]), [A, NEW, N, CY, "", Z])  # its words struck, its mark kept

    def test_an_alike_clause_rewritten_with_tracking_is_the_one_rewritten(self):
        ben = [A, P(Del(N, "Ben"), Ins(NEW, "Ben")), N, N, P(Ins(CY, "Ben")), Z]
        cy = [A, N, "Not used (see clause 14).", N, Z]
        self.check(merge([A, N, N, N, Z], Ben=ben, Cy=cy), [A, NEW, "Not used (see clause 14).", N, CY, Z])


class ShortLetters(unittest.TestCase):
    TERMS = ["This letter sets out the terms on which the Supplier will provide the Services to the Customer.",
             "The Supplier shall start the Services on 1 March 2027 and shall carry them out with reasonable skill and care.",
             "The Customer shall pay the Fee of 12,000 pounds within 30 days of the date of each invoice.",
             "Either party may end this arrangement by giving the other not less than three months' notice in writing.",
             "Each party shall keep the other's confidential information secret and use it only for the Services.",
             "This letter is governed by the law of Ruritania and the courts of Ruritania have exclusive jurisdiction.",
             "Please sign and return the enclosed copy of this letter to confirm your agreement to these terms."]
    EDITS = [("sets out", "records"), ("1 March", "1 April"), ("30 days", "45 days"), ("three months'", "six months'"),
             ("secret", "confidential"), ("exclusive", "non-exclusive"), ("enclosed", "attached")]

    @staticmethod
    def spaced(clauses, between):
        return [line for clause in clauses for line in (clause, between)][:-1]

    def test_a_copy_with_a_word_changed_in_every_paragraph_and_some_added_or_taken_out_is_a_copy(self):
        edited = [t.replace(*e) for t, e in zip(self.TERMS, self.EDITS)]
        added = ["Terms defined in the Framework Agreement have the same meaning in this letter.", "The Customer has asked for the Services to begin early."]
        for between in ("", "Not used."):
            for name, copy in (("two first, one taken out", [added[0], between, added[1], between, *self.spaced(edited[:4] + edited[5:6] + self.TERMS[6:], between)]),
                               ("one first, the last two taken out", [added[0], between, *self.spaced(edited[:-2], between)])):
                with self.subTest(name, between=between):
                    result = merge(self.spaced(self.TERMS, between), Anne=copy)
                    self.assertEqual(result.report["inputs"][0]["status"], "clean")
                    self.assertEqual([t for t in accepted(result) if t.strip()], [t for t in copy if t.strip()])


class BeforeATable(unittest.TestCase):
    def test_the_second_of_two_alike_clauses_taken_out_before_a_table_in_a_copy_of_an_older_version(self):
        from tests.fixtures import T

        same = "Each party shall bear its own costs."
        clauses = ["The Supplier shall pay the Fee for Service 5 within 45 days of the invoice.", same, "Deposit and confidentiality",
                   "The Tribunal must audit the Affiliate without undue delay and may audit the Indemnity at its own cost.", same]
        now = [clauses[0].replace("45", "60"), same.replace("bear", "pay"), clauses[2].replace("Deposit", "Escrow"), clauses[3].replace("must", "may"), same]
        table = lambda: T([["Item", "Charge"], ["Handling", "250"]])  # noqa: E731
        build = lambda texts, *extra: docx(*[P(t) for t in texts], *extra, P("Signed by the parties."))  # noqa: E731
        v1, v2 = build(clauses, table()), build(now, table())
        ben = docx(*[P(t) for t in clauses[:4]], P(Del(same, "Ben")), table(), P("Signed by the parties."))
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.assertEqual([t for t in accepted(result) if t][:4], now[:4])
        self.assertEqual(accepted(result).count(same), 0)


class SignatureBlocks(unittest.TestCase):
    def test_a_line_filled_in_the_first_of_two_alike_signature_blocks_stays_in_it(self):
        block = ["Name:", "Title:", "Date:"]
        v1 = ["Signed for the Supplier", *block, "Signed for the Customer", *block]
        v2 = ["Signed for the Supplier", "Name: Ada Byron", "Title:", "Date:", *block]
        anne = ["Signed for the Supplier", "Name:", "Title: Director", "Date:", "Signed for the Customer", *block]
        build = lambda lines: docx(*[P(t) for t in lines])  # noqa: E731
        result = combine(("v2", build(v2)), [MergeInput("anne.docx", build(anne), "Anne", "v1")], {"v1": build(v1), "v2": build(v2)}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(accepted(result), ["Signed for the Supplier", "Name: Ada Byron", "Title: Director", "Date:", *block])


class MovedComments(unittest.TestCase):
    def test_a_commented_clause_moved_by_typing_reports_its_comment(self):
        from tests.fixtures import C, Comment

        note = [Comment(1, "Olga", "Is five days enough?")]
        first = "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order."
        rest = ["Title to the Goods passes to the Customer on payment in full of the Price.",
                "The Supplier warrants that the Goods will be free from defects for twelve months.",
                "This agreement is governed by the law of Ruritania."]
        commented = P("The Customer ", C(1, "shall inspect"), " the Goods within five Business Days of delivery.")
        current = docx(P(first), commented, *[P(t) for t in rest], comments=note)
        moved = P("The Customer ", C(1, "shall inspect"), " the Goods within five Business Days of delivery.")
        anne = docx(P(first), *[P(t) for t in rest], moved, comments=note)
        result = combine(("now", current), [MergeInput("anne.docx", anne, "Anne")], {}, when=WHEN)
        self.assertIn("Comment anchor change", [u["reason"].split(" by ")[0] for u in result.report["unplaced"]])


class StruckBeforeATable(unittest.TestCase):
    def test_a_table_under_a_clause_struck_out_with_tracking_is_still_the_same_table(self):
        from foldin.reading import read_docx
        from foldin.structure import line_up, newly_struck
        from tests.test_second_review import BY, doc, para, run, table

        above = "Neither Party shall assign its rights to any Affiliate or third person without prior written consent from the other."
        lead = "Fees may rise yearly by inflation, capped at five percent, starting when this contract renews unless both sides agree otherwise below."
        later = table(("Item", "Charge"), ("Handling", "250"), ("Storage", "100"), ("Insurance", "40"), ("Carriage", "75"))
        build = lambda before, charge: doc(above, before, table(("Item", "Charge"), ("Handling", charge), ("Storage", "100")),  # noqa: E731
                                           "The second schedule follows.", later)
        current = build(lead, "250")
        anne = build(para(f'<w:del w:id="801" {BY}>{run(lead, "delText")}</w:del>', mark="del"), "300")
        base, copy = read_docx(current).stories["body"], read_docx(anne).stories["body"]
        self.assertEqual([step.action for step in line_up(base, copy, newly_struck(base, copy)) if step.action.startswith("table")], ["table", "table"])
        result = combine(("now", current), [MergeInput("anne.docx", anne, "Anne")], {}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        got = accepted(result)
        self.assertNotIn(lead, got)
        self.assertEqual(got.count("Handling"), 2)
        self.assertEqual(got[:got.index("The second schedule follows.")].count("300"), 1)


class BlankRows(unittest.TestCase):
    def test_a_blank_row_filled_in_while_another_takes_out_the_last_is_filled_in_place(self):
        from tests.fixtures import T

        first, last = "First clause stays as it is.", "Last clause stays as it is."
        rows = [["Item", "Price"], ["Bracket", "14.50"], ["", ""], ["", ""], ["", ""]]
        build = lambda table: docx(P(first), T(table), P(last))  # noqa: E731
        anne = build([rows[0], rows[1], ["Valve", "31.40"], ["", ""], ["", ""]])
        ben = build(rows[:4])
        result = combine(("v1", build(rows)), [MergeInput("anne.docx", anne, "Anne"), MergeInput("ben.docx", ben, "Ben")], {}, when=WHEN)
        self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean", "clean"])
        self.assertEqual(accepted(result), [first, "Item", "Price", "Bracket", "14.50", "Valve", "31.40", "", "", last])
