import unittest

from foldin import MergeInput, combine
from tests.fixtures import C, Comment, P, T, docx
from tests.test_fifth_review import accepted
from tests.test_last_review import WHEN

A = "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order."
Z = "This agreement is governed by the law of Ruritania."


def clean(result):
    return not result.report["unplaced"] and not result.report["collisions"]


class ColumnsChanged(unittest.TestCase):
    ROWS = [["Item", "Price", "Terms"], ["Bracket", "14.50", "monthly"], ["Flange", "7.25", "quarterly"]]

    def test_a_row_added_in_a_copy_of_an_older_version_is_not_put_under_other_headings_after_a_column_was_added(self):
        v1 = docx(P(A), T(self.ROWS), P(Z))
        v2 = docx(P(A), T([[*row, extra] for row, extra in zip(self.ROWS, ["Code", "B-1", "F-2"])]), P(Z))
        ben = docx(P(A), T([*self.ROWS, ["Spindle", "21.00", "weekly"]]), P(Z))
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertFalse(clean(result), accepted(result))
        self.assertEqual(result.report["unplaced"][0]["authors"], ["Ben"])


class HeadingMovedTwice(unittest.TestCase):
    LINES = ["Definitions", "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order.",
             "Payment", "The Customer shall pay each invoice within thirty days of receiving it.",
             "Risk in the Goods passes to the Customer on delivery and title passes on payment in full.",
             "Either party may end this agreement on ninety days' written notice to the other."]

    def test_a_one_word_heading_moved_by_the_house_and_elsewhere_by_a_copy_of_an_older_version_is_not_there_twice(self):
        x = self.LINES
        v1 = docx(*map(P, x))
        v2 = docx(*map(P, [x[1], x[0], *x[2:]]))
        ben = docx(*map(P, [x[1], x[2], x[3], x[0], *x[4:]]))
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertTrue(not clean(result) or accepted(result).count("Definitions") == 1, accepted(result))


class SplitAndJoined(unittest.TestCase):
    HEAD = "The Customer shall pay each invoice within thirty days of receiving it"
    TAIL = "and shall not withhold any sum."
    WHOLE = f"{HEAD} {TAIL}"
    RISK = "Risk in the Goods passes to the Customer on delivery and title passes on payment in full."

    def test_a_footnote_at_the_end_of_a_clause_split_since_stays_after_its_last_word(self):
        from foldin.reading import read_docx

        v1, v2 = docx(P(self.WHOLE), P(Z)), docx(P(self.HEAD), P(self.TAIL), P(Z))
        ben = docx(P(self.WHOLE), P(Z), footnotes=["Other than tax."])
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        paras = read_docx(result.docx).stories["body"].paras
        self.assertTrue(not clean(result) or [len(p.notes) for p in paras[:2]] == [0, 1], [(p.text, p.notes) for p in paras])

    def test_a_comment_in_the_second_part_of_a_clause_split_since_stays_on_its_word(self):
        v1, v2 = docx(P(self.WHOLE), P(Z)), docx(P(self.HEAD), P(self.TAIL), P(Z))
        ben = docx(P(f"{self.HEAD} and shall not ", C(1, "withhold"), " any sum."), P(Z), comments=[Comment(1, "Ben", "Why?")])
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertTrue(not clean(result) or on(result) == ["withhold"], on(result))

    def test_a_comment_on_a_clause_joined_into_another_since_is_on_its_word(self):
        v1, v2 = docx(P(self.HEAD + "."), P(self.RISK), P(Z)), docx(P(f"{self.HEAD}. {self.RISK}"), P(Z))
        ben = docx(P(self.HEAD + "."), P(C(1, "Risk"), self.RISK[4:]), P(Z), comments=[Comment(1, "Ben", "Why?")])
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertTrue(not clean(result) or on(result) == ["Risk"], on(result))

    def test_a_comment_in_words_another_person_splits_off_in_the_same_merge_is_not_left_on_nothing(self):
        v1 = docx(P(self.WHOLE), P(Z))
        anne = docx(P(self.HEAD), P(self.TAIL), P(Z))
        ben = docx(P(f"{self.HEAD} and shall not ", C(1, "withhold"), " any sum."), P(Z), comments=[Comment(1, "Ben", "Why?")])
        result = combine(("v1", v1), [MergeInput("anne.docx", anne, "Anne"), MergeInput("ben.docx", ben, "Ben")], {}, when=WHEN)
        self.assertTrue(not clean(result) or on(result) == ["withhold"], on(result))


def on(result):
    """The words each comment is on, in the merged document."""
    from foldin.reading import read_docx

    view = read_docx(result.docx)
    texts = {p.key: p.text for story in view.stories.values() for p in story.paras}
    return [texts.get(c.para_key, "")[c.start:c.end] for c in view.comments]


class SameCopyTwice(unittest.TestCase):
    LINES = [A, "The Customer shall pay each invoice within thirty days of receiving it.",
             "Risk in the Goods passes to the Customer on delivery and title passes on payment in full.", Z]

    def test_a_clause_replaced_whole_is_not_put_in_again_when_the_same_copy_comes_in_again(self):
        x = self.LINES
        v1 = docx(*map(P, x))
        anne = docx(P(x[0]), P("Payment terms are set out in the Order Form and prevail over these terms."), *map(P, x[2:]))
        first = combine(("v1", v1), [MergeInput("anne.docx", anne, "Anne")], {}, when=WHEN)
        again = combine(("m1", first.docx), [MergeInput("anne.docx", anne, "Anne", "v1")], {"v1": v1, "m1": first.docx}, when=WHEN)
        self.assertTrue(not clean(again) or accepted(again) == accepted(first), accepted(again))


class MovedInAnEarlierMerge(unittest.TestCase):
    ROWS = [["Item", "Price"], ["Valve", "12.50"], ["Flange", "7.75"], ["Gasket", "3.10"]]

    def twice(self, v1, first, second):
        m1 = combine(("v1", v1), [MergeInput("first.docx", first, "Ben")], {}, when=WHEN).docx
        return combine(("m1", m1), [MergeInput("second.docx", second, "Anne", "v1")], {"v1": v1, "m1": m1}, when=WHEN)

    CLAUSES = [A, "The Customer shall pay each invoice within thirty days of receiving it, without set-off or deduction.",
               "Risk in the Goods passes to the Customer on delivery and title passes on payment in full.",
               "The Supplier shall insure the Goods against loss or damage until delivery to the Premises.",
               "Each party shall keep the terms of this agreement confidential for five years.",
               "Neither party may assign this agreement without the written consent of the other.", Z,
               "Notices shall be in writing and sent to the address stated at the head of this agreement."]

    def numbered(self, order):
        return docx(*(P(self.CLAUSES[k], num=1) for k in order))

    def test_a_clause_deleted_after_another_person_moved_it_does_not_stand_unseen(self):
        moved, deleted = self.numbered([0, 2, 3, 1, 4, 5, 6, 7]), self.numbered([0, 2, 3, 4, 5, 6, 7])
        result = self.twice(self.numbered(range(8)), moved, deleted)
        self.assertTrue(not clean(result) or self.CLAUSES[1] not in accepted(result), accepted(result))

    def test_a_clause_moved_after_another_person_deleted_it_does_not_stand_unseen(self):
        v1, deleted = self.numbered(range(8)), self.numbered([0, 2, 3, 4, 5, 6, 7])
        m1 = combine(("v1", v1), [MergeInput("anne.docx", deleted, "Anne")], {}, when=WHEN).docx
        ben = self.numbered([0, 2, 3, 1, 4, 5, 6, 7])
        result = combine(("m1", m1), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "m1": m1}, when=WHEN)
        self.assertTrue(not clean(result) or self.CLAUSES[1] not in accepted(result), accepted(result))

    def test_a_row_deleted_after_another_person_moved_it_does_not_stand_unseen(self):
        rows = self.ROWS
        v1 = docx(P(A), T(rows), P(Z))
        result = self.twice(v1, docx(P(A), T([rows[0], rows[2], rows[3], rows[1]]), P(Z)), docx(P(A), T([rows[0], rows[2], rows[3]]), P(Z)))
        self.assertTrue(not clean(result) or "Valve" not in accepted(result), accepted(result))
