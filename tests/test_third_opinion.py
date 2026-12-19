import unittest

from foldin import MergeInput, combine
from tests.fixtures import Del, Ins, P, docx, text_of
from tests.test_last_review import WHEN, W, xml


class OpenInsertions(unittest.TestCase):
    HEAD, TAIL = "The Supplier shall deliver the", " to the Premises within ten Business Days."

    def test_a_word_replaced_just_before_an_open_insertion_in_a_copy_of_an_older_version_does_not_repeat_it(self):
        clause = lambda *parts: docx(P(*parts), P("Second clause stays as it is."))  # noqa: E731
        v1 = clause(self.HEAD + " Goods", Ins(" promptly", "Prior"), self.TAIL)
        v2 = docx(P(self.HEAD + " Goods", Ins(" promptly", "Prior"), self.TAIL), P("Second clause, changed since."))
        ben = clause(self.HEAD + " ", Del("Goods", "Ben"), Ins("Products", "Ben"), Ins(" promptly", "Prior"), self.TAIL)
        result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(text_of(result.docx)[0], text_of(ben)[0])
        self.assertNotIn("promptly", "".join("".join(m.itertext()) for m in xml(result.docx).iter(W + "ins") if m.get(W + "author") == "Ben"))


    def test_a_word_cut_short_just_before_an_open_insertion_in_a_copy_of_an_older_version_does_not_repeat_it(self):
        head, tail = "Unless otherwise agreed each", " the Schedule sets out the Fees."
        v1 = docx(P(head + " repayment", Ins(" promptly", "Prior"), tail), P("Second clause stays as it is."))
        v2 = docx(P(head + " repayment", Ins(" promptly", "Prior"), tail), P("Second clause, changed since."))
        for old, new in (("repayment", "payment"), ("repayment", "pay")):
            with self.subTest(new):
                ben = docx(P(head + " ", Del(old, "Ben"), Ins(new, "Ben"), Ins(" promptly", "Prior"), tail), P("Second clause stays as it is."))
                result = combine(("v2", v2), [MergeInput("ben.docx", ben, "Ben", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
                self.assertEqual(text_of(result.docx)[0], text_of(ben)[0])
                self.assertNotIn("promptly", "".join("".join(m.itertext()) for m in xml(result.docx).iter(W + "ins") if m.get(W + "author") == "Ben"))


class RepeatedClauses(unittest.TestCase):
    NOT_USED = "Not used."
    CLAUSES = ["Definitions and interpretation are set out in Schedule 1.", NOT_USED, NOT_USED,
               "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order.", NOT_USED,
               "The Customer shall inspect the Goods within five Business Days of delivery and notify the Supplier of any defect.", NOT_USED,
               "Title to the Goods passes to the Customer on payment in full of the Price.",
               "This agreement is governed by the law of Ruritania."]
    NEW = "Risk in the Goods passes to the Customer on delivery."

    def merge(self, current, anne, at):
        ben = [P(t) for t in current[:at]] + [P(Ins(self.NEW, "Ben"))] + [P(t) for t in current[at:]]
        result = combine(("now", docx(*[P(t) for t in current])),
                         [MergeInput("anne.docx", docx(*[P(t) for t in anne]), "Anne"), MergeInput("ben.docx", docx(*ben), "Ben")], {}, when=WHEN)
        self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean", "clean"])
        self.assertEqual([t.strip() for t in text_of(result.docx)], anne[:at] + [self.NEW] + anne[at:] if len(anne) == len(current) else None)
        return result

    def test_a_clause_added_among_alike_short_clauses_stays_where_it_was_put(self):
        anne = list(self.CLAUSES)
        anne[2] = "Not used (see clause 14)."
        anne[3] = anne[3].replace("ten", "fifteen")
        anne[5] = anne[5].replace("five", "eight")
        anne[7] = anne[7].replace("in full", "in cleared funds")
        result = self.merge(self.CLAUSES, anne, 5)
        self.assertFalse([m for m in xml(result.docx).iter(W + "del") if m.getparent().tag == W + "rPr"])  # no clause taken out whole

    def test_a_clause_added_after_a_blank_line_taken_out_stays_where_it_was_put(self):
        current = ["The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order.", "",
                   "The Customer shall inspect the Goods within five Business Days of delivery and notify the Supplier of any defect.", "",
                   "Title to the Goods passes to the Customer on payment in full of the Price.", "", "This agreement is governed by the law of Ruritania."]
        anne = [current[0], current[2].replace("five", "eight"), "", current[4].replace("in full", "in cleared funds"), "", current[6]]
        ben = [P(t) for t in current[:3]] + [P(Ins(self.NEW, "Ben"))] + [P(t) for t in current[3:]]
        result = combine(("now", docx(*[P(t) for t in current])),
                         [MergeInput("anne.docx", docx(*[P(t) for t in anne]), "Anne"), MergeInput("ben.docx", docx(*ben), "Ben")], {}, when=WHEN)
        self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean", "clean"])
        from tests.test_fifth_review import accepted

        self.assertEqual([t.strip() for t in accepted(result)], anne[:2] + [self.NEW] + anne[2:])


class NoteNumbers(unittest.TestCase):
    def test_letters_typed_straight_after_a_note_number_leave_it_where_it_was(self):
        from tests.fixtures import Raw
        from tests.test_carry import rewrite

        ref = '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>'

        def build(*parts):
            raw = docx(P(*parts), P("Second clause stays as it is."), footnotes=["Indemnity is defined in Schedule 1."])
            return rewrite(raw, "word/document.xml", ref + "</w:p>", "</w:p>")  # only the number put in the clause by hand

        number = Raw('<w:r><w:footnoteReference w:id="1"/></w:r>')
        current = build("The Indemnity", number, " shall survive termination of this agreement.")
        anne = build("The Indemnity", number, Ins("s", "Anne"), " ", Del("shall", "Anne"), Ins("must", "Anne"), " survive termination of this agreement.")
        result = combine(("now", current), [MergeInput("anne.docx", anne, "Anne")], {}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        clause = next(xml(result.docx).iter(W + "p"))
        self.assertFalse([m for m in clause.iter(W + "ins", W + "del") if m.find(f".//{W}footnoteReference") is not None])
        self.assertEqual(len(list(clause.iter(W + "footnoteReference"))), 1)
