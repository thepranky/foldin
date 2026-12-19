import unittest

from foldin import MergeInput, combine
from tests.fixtures import P, T, docx
from tests.test_fifth_review import accepted
from tests.test_last_review import WHEN

N = "[Reserved]"
TABLE = [["Item", "Charge"], ["Storage", "250"]]
AFTER = "Site B: the Customer shall give access between 9 am and 5 pm on each Business Day."


def build(lines):
    return docx(*[T(x) if isinstance(x, list) else P(x) for x in lines])


class AlikeBeforeATable(unittest.TestCase):
    def test_a_rewording_of_one_alike_clause_before_a_table_stays_on_it_in_a_copy_of_an_older_version(self):
        v1 = [N, N, N, TABLE, AFTER]
        v2 = ["Definitions", N, N, TABLE, AFTER]
        anne = [N, "[Reserved] for the Guarantor", N, TABLE, AFTER]
        result = combine(("v2", build(v2)), [MergeInput("anne.docx", build(anne), "Anne", "v1")], {"v1": build(v1), "v2": build(v2)}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(accepted(result)[:3], ["Definitions", "[Reserved] for the Guarantor", N])


class AlikeRun(unittest.TestCase):
    def test_a_rewording_among_alike_clauses_another_copy_rewrote_around_is_not_put_on_a_guess(self):
        n = "Not used."
        v1 = [AFTER, n, n, n, n, "Signed for the Customer"]
        ben = [AFTER, "The Arbitrator will suspend the Invoice.", "Deleted.", n, n, "Deleted.", "Signed for the Customer"]
        anne = [AFTER, n, "Not used at present.", n, n, "Signed for the Customer"]
        result = combine(("v1", build(v1)), [MergeInput("anne.docx", build(anne), "Anne"), MergeInput("ben.docx", build(ben), "Ben")], {}, when=WHEN)
        right = [AFTER, "The Arbitrator will suspend the Invoice.", "Deleted.", "Not used at present.", n, "Deleted.", "Signed for the Customer"]
        clean = not result.report["unplaced"] and not result.report["collisions"]
        self.assertTrue(not clean or accepted(result) == right, accepted(result))
        self.assertFalse(clean)  # which of the four Ben kept is a guess
        self.assertEqual([u["authors"] for u in result.report["unplaced"]], [["Anne"]])

    def test_alike_clauses_rewritten_line_for_line_stay_clean(self):
        n = "[Reserved]"
        v1 = [AFTER, n, n, n, n, "Signed for the Customer"]
        ben = [AFTER, "The Arbitrator will suspend the Invoice.", "[Reserved for the Supplier]", n, n, "[Reserved for the Customer]", "Signed for the Customer"]
        anne = [AFTER, n, "[Reserved for the Guarantor]", n, n, "Signed for the Customer"]
        result = combine(("v1", build(v1)), [MergeInput("anne.docx", build(anne), "Anne"), MergeInput("ben.docx", build(ben), "Ben")], {}, when=WHEN)
        self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean", "clean"])
        self.assertEqual(accepted(result), [AFTER, "The Arbitrator will suspend the Invoice.", "[Reserved for the Supplier]", "[Reserved for the Guarantor]", n,
                                            "[Reserved for the Customer]", "Signed for the Customer"])


class NewTableAbove(unittest.TestCase):
    def test_a_row_taken_out_of_a_table_that_now_has_a_new_table_above_it_is_taken_out(self):
        rows = [["Item", "Charge"], ["Licence", "370"], ["Fees", "120"], ["Storage", "932"]]
        new = [["Party", "623.00"], ["Agent", "40.00"]]
        v1 = ["Schedule 2", rows, AFTER]
        v2 = ["Schedule 2", new, "The Subcontractor must destroy the Patent in the agreed form.", rows, AFTER]
        cy = ["Schedule 2", rows[:-1], AFTER]
        result = combine(("v2", build(v2)), [MergeInput("cy.docx", build(cy), "Cy", "v1")], {"v1": build(v1), "v2": build(v2)}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.assertNotIn("932", accepted(result))
        self.assertIn("623.00", accepted(result))


class BlankLineVersions(unittest.TestCase):
    CLAUSES = ["The Supplier shall deliver the Goods within ten Business Days.", "The Customer shall pay within thirty days."]

    def test_a_copy_is_matched_to_the_version_with_its_blank_line(self):
        from foldin.base_match import match_base
        from foldin.reading import read_docx

        v1 = build([self.CLAUSES[0], "", self.CLAUSES[1]])
        v2 = build(self.CLAUSES)
        copy = build([self.CLAUSES[0], "", self.CLAUSES[1], "Each party shall bear its own costs."])
        found = match_base(read_docx(copy), [("v1", read_docx(v1)), ("v2", read_docx(v2))])
        self.assertEqual((found.state, found.version_id), ("match", "v1"))
        found = match_base(read_docx(build(self.CLAUSES + ["Each party shall bear its own costs."])), [("v1", read_docx(v1)), ("v2", read_docx(v2))])
        self.assertEqual((found.state, found.version_id), ("match", "v2"))

    def test_a_blank_line_put_in_with_tracking_is_not_in_the_version_before_it(self):
        from foldin.base_match import match_base
        from foldin.reading import read_docx
        from tests.test_second_review import doc, para

        a, z = self.CLAUSES
        v1 = doc(a, z)
        now = doc(a, para(mark="ins"), z)
        copy = doc(a, z, "Each party shall bear its own costs.")
        found = match_base(read_docx(copy), [("now", read_docx(now)), ("v1", read_docx(v1))])
        self.assertIn((found.state, found.version_id), {("match", "v1"), ("ambiguous", None)})  # it reads as v1 with the line rejected
