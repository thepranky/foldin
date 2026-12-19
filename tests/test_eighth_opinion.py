import re
import unittest

from foldin import MergeInput, combine
from tests.fixtures import C, Comment, P, T, docx
from tests.test_fifth_review import accepted
from tests.test_last_review import WHEN
from tests.test_seventh_opinion import MovedInAnEarlierMerge, Z, clean, on
from tests.test_third_review import change

CLAUSES = MovedInAnEarlierMerge.CLAUSES


def numbered(order, texts=None):
    texts = texts or {}
    return docx(*(P(texts.get(k, CLAUSES[k]), num=1) for k in order))


def twice(first, second, v1=None):
    v1 = v1 or numbered(range(8))
    m1 = combine(("v1", v1), [MergeInput("anne.docx", first, "Anne")], {}, when=WHEN).docx
    return combine(("m1", m1), [MergeInput("ben.docx", second, "Ben", "v1")], {"v1": v1, "m1": m1}, when=WHEN)


class MovedTwiceAcrossMerges(unittest.TestCase):
    def test_a_clause_two_people_moved_to_different_places_in_two_merges_is_reported(self):
        result = twice(numbered([0, 2, 3, 1, 4, 5, 6, 7]), numbered([0, 2, 3, 4, 5, 6, 7, 1]))
        self.assertTrue(not clean(result) or accepted(result).count(CLAUSES[1]) == 1, accepted(result))

    def test_a_clause_two_people_moved_to_one_place_in_two_merges_stands_once_and_clean(self):
        result = twice(numbered([0, 2, 3, 1, 4, 5, 6, 7]), numbered([0, 2, 3, 1, 4, 5, 6, 7]))
        self.assertEqual((clean(result), accepted(result).count(CLAUSES[1])), (True, 1))

    def test_deleting_a_clause_another_person_reworded_and_moved_earlier_is_reported(self):
        edited = {1: CLAUSES[1].replace("thirty", "forty")}
        result = twice(numbered([0, 2, 3, 1, 4, 5, 6, 7], edited), numbered([0, 2, 3, 4, 5, 6, 7]))
        self.assertTrue(not clean(result) or edited[1] not in accepted(result), accepted(result))


def tracked_tables(xml, who):
    """The first table struck out row by row and the second put in, as Word writes a table moved with tracking."""
    mark = f'w:id="{{}}" w:author="{who}" w:date="{WHEN}"'
    ids = iter(range(900, 2000))
    tables = re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S)

    def tracked(table, kind):
        table = re.sub(r"(<w:tr\b[^>]*>)", lambda m: m[1] + f"<w:trPr><w:{kind} {mark.format(next(ids))}/></w:trPr>", table)
        table = re.sub(r"(<w:r\b.*?</w:r>)", lambda m: f"<w:{kind} {mark.format(next(ids))}>{m[1]}</w:{kind}>", table, flags=re.S)
        return table.replace("<w:t ", "<w:delText ").replace("</w:t>", "</w:delText>") if kind == "del" else table

    return xml.replace(tables[0], tracked(tables[0], "del"), 1).replace(tables[1], tracked(tables[1], "ins"), 1)


class RowsAcrossMerges(unittest.TestCase):
    ROWS = [["Item", "Price", "Delivery"], ["Valve", "12.50", "10 days"], ["Flange", "7.75", "37 days"],
            ["Gasket", "3.10", "8 days"], ["Washer", "0.40", "22 days"]]
    TEXT = CLAUSES

    def page(self, rows, table_last=False):
        clauses = [P(t) for t in self.TEXT]
        return docx(*clauses, T(rows)) if table_last else docx(clauses[0], T(rows), *clauses[1:])

    def test_deleting_a_row_another_person_repriced_and_moved_earlier_is_reported(self):
        r = self.ROWS
        anne = self.page([r[0], r[2], r[3], r[4], ["Valve", "13.90", "10 days"]])
        result = twice(anne, self.page([r[0], r[2], r[3], r[4]]), v1=self.page(r))
        self.assertTrue(not clean(result) or "Valve" not in accepted(result), accepted(result))

    def test_a_table_moved_with_tracking_after_another_person_deleted_a_row_does_not_bring_it_back(self):
        r, v1 = self.ROWS, self.page(self.ROWS)
        both = docx(P(self.TEXT[0]), T(r), *map(P, self.TEXT[1:]), T(r))
        ben = change(both, "word/document.xml", lambda xml: tracked_tables(xml, "Ben"))
        result = twice(self.page([r[0], r[2], r[3], r[4]]), ben, v1=v1)
        self.assertTrue(not clean(result) or "Valve" not in accepted(result), accepted(result))


class SplitAndReworded(unittest.TestCase):
    HEAD = "The Customer shall pay each invoice within thirty days of receiving it"
    TAIL = "and shall not withhold any sum for any reason."
    WHOLE = f"{HEAD} {TAIL}"
    REWORDED = "The Customer shall not withhold any sum for any reason."

    def ben(self):
        return docx(P(f"{self.HEAD} and shall not ", C(1, "withhold"), " any sum for any reason."), P(Z), comments=[Comment(1, "Ben", "Why?")])

    def test_a_comment_in_the_reworded_part_of_a_clause_the_house_split_stays_on_its_word(self):
        v1, v2 = docx(P(self.WHOLE), P(Z)), docx(P(self.HEAD + "."), P(self.REWORDED), P(Z))
        result = combine(("v2", v2), [MergeInput("ben.docx", self.ben(), "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertTrue(not clean(result) or on(result) == ["withhold"], on(result))

    def test_a_comment_in_words_another_person_splits_off_and_rewords_in_the_same_merge_is_not_left_on_nothing(self):
        v1 = docx(P(self.WHOLE), P(Z))
        anne = docx(P(self.HEAD + "."), P(self.REWORDED), P(Z))
        result = combine(("v1", v1), [MergeInput("anne.docx", anne, "Anne"), MergeInput("ben.docx", self.ben(), "Ben")], {}, when=WHEN)
        self.assertTrue(not clean(result) or on(result) == ["withhold"], on(result))

    def test_a_comment_in_words_split_three_ways_after_it_was_merged_is_not_left_on_nothing(self):
        v1 = docx(P(self.WHOLE), P(Z))
        anne = docx(P("The Customer shall pay each invoice"), P("within thirty days of receiving it"), P(self.TAIL), P(Z))
        ben = docx(P("The Customer shall pay each invoice within ", C(1, "thirty"), f" days of receiving it {self.TAIL}"), P(Z),
                   comments=[Comment(1, "Ben", "Why?")])
        m1 = combine(("v1", v1), [MergeInput("ben.docx", ben, "Ben")], {}, when=WHEN).docx
        result = combine(("m1", m1), [MergeInput("anne.docx", anne, "Anne", "v1")], {"v1": v1, "m1": m1}, when=WHEN)
        self.assertTrue(not clean(result) or on(result) == ["thirty"], on(result))


class TwoMovesGivenTwice(unittest.TestCase):
    def test_a_copy_that_moves_two_clauses_adds_nothing_when_it_comes_in_again(self):
        for order in ([1, 4, 0, 2, 3, 5, 6, 7], [2, 0, 4, 1, 3, 5, 6, 7]):
            with self.subTest(order=order):
                v1, copy = numbered(range(8)), numbered(order)
                first = combine(("v1", v1), [MergeInput("anne.docx", copy, "Anne")], {}, when=WHEN)
                again = combine(("m1", first.docx), [MergeInput("anne.docx", copy, "Anne", "v1")], {"v1": v1, "m1": first.docx}, when=WHEN)
                self.assertTrue(not clean(again) or accepted(again) == accepted(first), accepted(again))


class NoteInAClauseMovedEarlier(unittest.TestCase):
    def test_a_footnote_on_a_clause_another_person_moved_in_an_earlier_merge_is_not_left_at_the_old_place(self):
        from foldin.reading import read_docx

        ben = docx(*(P(t, num=1) for t in CLAUSES), footnotes=["Other than tax."])
        result = twice(numbered([1, 2, 0, 3, 4, 5, 6, 7]), ben)
        noted = [p.text for p in read_docx(result.docx).stories["body"].paras if p.notes]
        self.assertTrue(not clean(result) or noted == [CLAUSES[0]], noted)
