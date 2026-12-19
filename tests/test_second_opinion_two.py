import unittest

from foldin import MergeInput, combine
from tests.fixtures import Del, Ins, P, docx, text_of
from tests.test_last_review import WHEN


def unchanged(test, current, copy, who, known=None):
    """Rejecting ``who`` gives the current version back, with everybody else's open changes as they were."""
    from tests.test_fifth_review import reject

    result = combine(("now", current), [MergeInput("copy.docx", copy, who)], known or {}, when=WHEN)
    test.assertEqual([t for t in reject(result.docx, who) if t], [t for t in reject(current, who) if t])
    return result


class OpenChanges(unittest.TestCase):
    """The current version still has changes by Prior open; a copy edits in or around them."""

    END = P("Last clause stays as it is.")

    def test_words_typed_inside_an_open_insertion_do_not_put_it_in_again(self):
        current = docx(P("The Bank ", Ins("shall pay the Interest promptly on each quarter day", "Prior"), " without set-off."), self.END)
        for name, copy in (("tracked", P("The Bank ", Ins("shall pay the Interest ", "Prior"), Ins("and Fees ", "Ben"),
                                         Ins("promptly on each quarter day", "Prior"), " without set-off.")),
                           ("typed", P("The Bank ", Ins("shall pay the Interest and Fees promptly on each quarter day", "Prior"), " without set-off."))):
            with self.subTest(name):
                unchanged(self, current, docx(copy, self.END), "Ben")

    def test_words_typed_in_a_clause_still_open_do_not_put_it_in_again(self):
        clause = "The Software shall deliver the Default unless otherwise agreed upon written request."
        current = docx(P("First clause stays as it is."), P(Ins(clause, "Prior")), self.END)
        copy = docx(P("First clause stays as it is."), P(Ins(clause.replace("deliver", "promptly deliver"), "Prior")), self.END)
        unchanged(self, current, copy, "Ben")

    def test_a_heading_struck_and_the_next_clause_split_leave_nothing_new_in_the_open_changes_name(self):
        head = P("Committee and Subcontractor", style="Heading1")
        rest = " the Schedule without undue delay and shall provide the Auditor for"
        for name, mark in (("inserted", lambda: Ins(" renew", "Prior")), ("struck", lambda: Del(" renew", "Prior"))):
            with self.subTest(name):
                current = docx(P("First clause stays as it is."), head, P("The Default warrants", mark(), rest + " the avoidance of doubt."), self.END)
                copy = docx(P("First clause stays as it is."), P("The Default warrants", mark(), rest), P("the avoidance of doubt."), self.END)
                result = unchanged(self, current, copy, "Anne")
                from tests.test_last_review import W, xml
                self.assertEqual(sum(1 for m in xml(result.docx).iter(W + "ins", W + "del") if m.get(W + "author") == "Prior"), 1)

    def test_a_clause_split_with_tracking_beside_an_open_insertion_leaves_it_once(self):
        current = docx(P("The Licence", Ins(" promptly", "Prior"), " warrants audit the Committee in accordance with law."), self.END)
        copy = docx(P("The Licence", Ins(" promptly", "Prior"), " warrants audit"), P(" the Committee in accordance with law."), self.END)
        unchanged(self, current, copy, "Cy")


class BaseChoice(unittest.TestCase):
    PAY = "The Customer shall pay each Invoice within {} days of receipt of {} invoice."
    LONG = ("The Supplier shall keep in force, with a reputable insurer, public liability cover of not less than five million pounds per claim, "
            "product liability cover of not less than two million pounds per claim, and professional indemnity cover of not less than one million "
            "pounds per claim, and shall produce the policies and the receipts for the premiums whenever the Customer asks to see them.")
    SHORT = "The Supplier shall keep in force public liability cover of not less than five million pounds per claim."
    LAW = "This agreement is governed by the law of Ruritania."

    def test_a_copy_that_cut_one_changed_clause_and_reworded_another_is_not_read_against_the_wrong_version(self):
        from foldin import AmbiguousBase

        versions = {"v1": docx(P("Deliveries are made weekly."), P(self.PAY.format(30, "the")), P(self.LONG), P(self.LAW)),
                    "v2": docx(P("Deliveries are made weekly."), P(self.PAY.format(45, "a valid")), P(self.SHORT), P(self.LAW))}
        for made_from, pay in (("v1", self.PAY.format(30, "the and undisputed")), ("v2", self.PAY.format(45, "a valid and undisputed"))):
            with self.subTest(made_from):
                copy = docx(P("Deliveries are made weekly."), P(pay), P(self.LAW))
                try:
                    result = combine(("v2", versions["v2"]), [MergeInput("copy.docx", copy, "Ben")], versions, when=WHEN)
                except AmbiguousBase:
                    continue
                self.assertEqual(result.report["inputs"][0]["base_version_id"], made_from)
                self.assertIn("45 days", text_of(result.docx)[1])


class Controls(unittest.TestCase):
    HEAD, TAIL = "The Tax undertakes to disclose the Services for the avoidance ", " doubt."
    CONTROL = '<w:sdt><w:sdtPr><w:id w:val="148"/></w:sdtPr><w:sdtContent>{}</w:sdtContent></w:sdt>'

    def test_a_word_in_a_control_struck_and_typed_again_after_it_with_more_keeps_the_copys_words(self):
        from tests.fixtures import Raw

        word = Raw(self.CONTROL.format('<w:r><w:t>of</w:t></w:r>'))
        struck = Raw(self.CONTROL.format('<w:del w:id="701" w:author="Ben" w:date="2026-11-01T00:00:00Z"><w:r><w:delText>of</w:delText></w:r></w:del>'))
        head = self.HEAD.rstrip()
        copies = {"quoted, next word replaced": P(self.HEAD, struck, Ins("“of”", "Ben"), Del(" doubt.", "Ben"), Ins(" cavil.", "Ben")),
                  "words before struck too": P(head[:-len(" the avoidance")], Del(" the", "Ben"), Del(" avoidance", "Ben"), Del(" ", "Ben"), struck,
                                               Ins(" (of)", "Ben"), self.TAIL)}
        for name, clause in copies.items():
            for older in (False, True):
                with self.subTest(name, older=older):
                    old = docx(P("First clause."), P(self.HEAD, word, self.TAIL), P("Last clause."))
                    now = docx(P("First clause."), P(self.HEAD, word, self.TAIL), P("Last clause, changed since.")) if older else old
                    copy = docx(P("First clause."), clause, P("Last clause."))
                    result = combine(("now", now), [MergeInput("ben.docx", copy, "Ben")], {"old": old} if older else {}, when=WHEN)
                    self.assertEqual(result.report["inputs"][0]["status"], "clean")
                    self.assertEqual(text_of(result.docx)[1], text_of(copy)[1])


class Twins(unittest.TestCase):
    def test_the_first_of_two_alike_clauses_reworded_before_a_table_or_at_the_end_stays_a_rewording(self):
        from tests.fixtures import T

        same = "Each party shall bear its own costs."
        edited = P(Del("Each party", "Cy"), " shall bear", Ins(" annually", "Cy"), " its own costs.", Ins(" promptly", "Cy"))
        for where, after in (("before a table", [T([["Item", "Charge"], ["Bolt", "12"]]), P("Last clause.")]), ("at the end", [])):
            with self.subTest(where):
                current = docx(P("First clause."), P(same), P(same), *after)
                cy = docx(P("First clause."), edited, P(same), *after)
                ben = docx(P("First clause."), P(same), *after)
                result = combine(("now", current), [MergeInput("cy.docx", cy, "Cy"), MergeInput("ben.docx", ben, "Ben")], {}, when=WHEN)
                self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean", "clean"])
                self.assertEqual(text_of(result.docx)[:2], text_of(cy)[:2])
                self.assertNotIn(same, text_of(result.docx))

    def test_a_typo_and_a_new_clause_among_three_alike_clauses_before_a_table_keep_all_three(self):
        from tests.fixtures import T

        same = "The parties agree as follows."
        current = docx(P("Schedule 1"), P(same), P(same), P(same), T([["Item", "Charge"]]), P("Last clause."))
        cy = docx(P("Schedule 1"), P("The partiess agree as follows."), P("The Remedy covenants reject the Personnel."), P(same), P(same),
                  T([["Item", "Charge"]]), P("Last clause."))
        result = combine(("now", current), [MergeInput("cy.docx", cy, "Cy")], {}, when=WHEN)
        self.assertEqual(text_of(result.docx), text_of(cy))
        from tests.test_last_review import W, xml
        self.assertFalse(any(m.tag == W + "del" and "".join(m.itertext()).strip() == same for m in xml(result.docx).iter(W + "del")))

    def test_the_first_of_two_alike_clauses_reworded_before_a_changed_clause_keeps_its_comment(self):
        from tests.fixtures import C, Comment

        same = "The Deposit must disclose the Equipment subject to clause nine."
        current = docx(P("Venue and Supplier"), P(same), P(same), P("The Warranty warrants reject the Data."))
        cy = docx(P("Venue and Supplier"), P("The Deposit must disclose the Equipment subject to ", C(1, "clause"), " nine;"),
                  P(same), P("The Warranty warrants reject the Data upon notice."), comments=[Comment(1, "Cy", "Which one?")])
        result = combine(("now", current), [MergeInput("cy.docx", cy, "Cy")], {}, when=WHEN)
        self.assertEqual(text_of(result.docx), text_of(cy))
        from tests.test_last_review import W, xml
        self.assertEqual(sum(1 for _ in xml(result.docx).iter(W + "ins")), 2)  # ";" and "upon notice", no clause put in again

    def test_a_new_row_above_two_alike_rows_and_the_second_reworded_keep_the_first_as_it_was(self):
        from tests.fixtures import T

        head, same, last = ["Item", "Charge", "Due"], ["Interest", "267", "quarterly"], ["Annex", "959", "yearly"]
        current = docx(P("Charges"), T([head, same, same, last]), P("Last clause."))
        cy = docx(P("Charges"), T([head, ["Publicity", "7815", "upfront"], same, ["Interest", "1931", "quarterly"], last]), P("Last clause."))
        result = combine(("now", current), [MergeInput("cy.docx", cy, "Cy")], {}, when=WHEN)
        self.assertEqual(text_of(result.docx), text_of(cy))
        from tests.test_last_review import W, xml
        self.assertEqual("".join("".join(m.itertext()) for m in xml(result.docx).iter(W + "del")), "267")
