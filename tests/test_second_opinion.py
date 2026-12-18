import unittest

from foldin import MergeInput, combine
from tests.fixtures import Ins, P, Raw, docx, text_of
from tests.test_last_review import WHEN


def run(text, struck=False):
    tag = "w:delText" if struck else "w:t"
    return f'<w:r><{tag} xml:space="preserve">{text}</{tag}></w:r>'


def struck(text, who, n):
    return f'<w:del w:id="{950 + n}" w:author="{who}" w:date="2026-11-01T00:00:00Z">{run(text, True)}</w:del>'


def control(inner, n=77):
    return f'<w:sdt><w:sdtPr><w:id w:val="{n}"/></w:sdtPr><w:sdtContent>{inner}</w:sdtContent></w:sdt>'


class Controls(unittest.TestCase):
    def test_a_word_in_a_control_struck_with_the_space_before_it_leaves_the_space_after_it(self):
        head, tail = run("The Fees warrants suspend"), run(" Interest until all sums are paid.")
        base = docx(P(Raw(head + run(" ") + control(run("the")) + tail)), P("Second clause stays as it is."))
        copy = docx(P(Raw(head + struck(" ", "Cy", 1) + control(struck("the", "Cy", 3)) + tail)), P("Second clause stays as it is."))
        for name, current, known in (("copy of the current version", base, {}),
                                     ("copy of an older version", docx(P(Raw(head + run(" ") + control(run("the")) + tail)), P("Second clause, reworded.")), {"old": base})):
            with self.subTest(name):
                result = combine(("now", current), [MergeInput("cy.docx", copy, "Cy")], known, when=WHEN)
                self.assertEqual(result.report["inputs"][0]["status"], "clean")
                self.assertEqual(text_of(result.docx)[0], "The Fees warrants suspend Interest until all sums are paid.")


class NoteNumbers(unittest.TestCase):
    def test_words_typed_after_a_note_number_stay_after_it_when_a_reply_ends_there_too(self):
        from tests.fixtures import C, Comment
        from tests.test_carry import rewrite

        ref = '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>'

        def build(clause, comments):
            raw = docx(P("Heading"), clause, P("Second clause stays as it is."), footnotes=["See the Schedule."], comments=comments)
            raw = rewrite(raw, "word/document.xml", ref + "</w:p>", "</w:p>")  # the number goes in the clause instead
            return rewrite(raw, "word/document.xml", '<w:commentRangeEnd w:id="0"/>', ref + '<w:commentRangeEnd w:id="0"/>')

        asked = [Comment(0, "Olga", "Who?")]
        current = build(P("The ", C(0, "Auditor covenants"), " to disclose the Territory."), asked)
        ben = build(P("The ", C(0, "Auditor covenants"), " thereafter annually to disclose the Territory."), asked)
        anne = build(P("The ", C(0, "Auditor covenants"), " to disclose the Territory."), asked + [Comment(1, "Anne", "The firm.", parent=0)])
        for old, new in (('<w:commentRangeStart w:id="0"/>', '<w:commentRangeStart w:id="0"/><w:commentRangeStart w:id="1"/>'),
                         ('<w:commentRangeEnd w:id="0"/>', '<w:commentRangeEnd w:id="0"/><w:commentRangeEnd w:id="1"/>'),
                         ('<w:commentReference w:id="0"/></w:r>', '<w:commentReference w:id="0"/></w:r><w:r><w:commentReference w:id="1"/></w:r>')):
            anne = rewrite(anne, "word/document.xml", old, new)
        result = combine(("now", current), [MergeInput("anne.docx", anne, "Anne"), MergeInput("ben.docx", ben, "Ben")], {}, when=WHEN)
        self.assertEqual([i["status"] for i in result.report["inputs"]], ["clean", "clean"])
        from tests.test_last_review import W, xml
        clause = list(xml(result.docx).iter(W + "p"))[1]
        order = [n.tag.split("}")[1] for n in clause.iter(W + "footnoteReference", W + "t") if n.tag != W + "t" or "thereafter" in n.text]
        self.assertEqual(order, ["footnoteReference", "t"])


class OpenInsertions(unittest.TestCase):
    """Words somebody else inserted with tracking that the current version still has open."""

    END, LATER = P("Second clause stays as it is."), P("Second clause, reworded since.")

    def merged(self, current, copy, who, older=None):
        known = {"old": docx(older, self.END)} if older is not None else {}
        result = combine(("now", docx(current, self.LATER if older is not None else self.END)), [MergeInput("copy.docx", docx(copy, self.END), who)], known, when=WHEN)
        return result

    def check(self, current, copy, who, wanted, older=None):
        from tests.test_fifth_review import reject

        result = self.merged(current, copy, who, older)
        self.assertEqual(result.report["inputs"][0]["status"], "clean", result.report["unplaced"])
        self.assertEqual(text_of(result.docx)[0], wanted)
        self.assertEqual(reject(result.docx, who)[0], text_of(docx(current))[0])  # all but theirs: the current version
        from tests.test_last_review import W, xml
        self.assertEqual(sum(1 for m in xml(result.docx).iter(W + "ins") if m.get(W + "author") == "Prior"), 1)

    def test_a_word_struck_before_an_open_insertion_and_words_typed_after_it_leave_it_once(self):
        self.check(P("The Assignee shall renew the", Ins(" lawful", "Prior"), " Warranty on each quarter day."),
                   P("The Assignee shall renew", Ins(" lawful", "Prior"), " reasonable express Warranty on each quarter day."), "Ben",
                   "The Assignee shall renew lawful reasonable express Warranty on each quarter day.")

    def test_the_same_word_typed_again_after_an_open_insertion_is_the_typists(self):
        current = P("The Premises shall", Ins(" forthwith", "Prior"), " audit the Schedule upon written request.")
        for name, copy in (("tracked", P("The Premises shall", Ins(" forthwith", "Prior"), Ins(" forthwith", "Cy"), " audit the Schedule upon written request.")),
                           ("typed", P("The Premises shall", Ins(" forthwith", "Prior"), " forthwith audit the Schedule upon written request."))):
            for older in (None, current):
                with self.subTest(name, older=older is not None):
                    self.check(current, copy, "Cy", "The Premises shall forthwith forthwith audit the Schedule upon written request.", older)

    def test_another_word_typed_beside_an_open_insertion_is_the_typists(self):
        current = P("The Premises shall", Ins(" forthwith", "Prior"), " audit the Schedule upon written request.")
        for older in (None, current):
            with self.subTest(older=older is not None):
                self.check(current, P("The Premises shall", Ins(" forthwith", "Prior"), Ins(" fully", "Cy"), " audit the Schedule upon written request."), "Cy",
                           "The Premises shall forthwith fully audit the Schedule upon written request.", older)
                self.check(current, P("The Premises shall", Ins(" fully", "Cy"), Ins(" forthwith", "Prior"), " audit the Schedule upon written request."), "Cy",
                           "The Premises shall fully forthwith audit the Schedule upon written request.", older)

    def test_words_typed_inside_an_open_insertion_without_tracking_are_the_typists(self):
        current = P("The Premises shall", Ins(" forthwith", "Prior"), " audit the Schedule upon written request.")
        for older in (None, current):
            with self.subTest(older=older is not None):
                self.check(current, P("The Premises shall", Ins(" forthwith and fully", "Prior"), " audit the Schedule upon written request."), "Cy",
                           "The Premises shall forthwith and fully audit the Schedule upon written request.", older)


class BaseChoice(unittest.TestCase):
    C1 = "The Supplier shall deliver the Goods to the Premises within {} days of each Order."
    C2 = "The Customer shall pay each undisputed Invoice within 14 days of receipt."
    C4 = "This agreement is governed by the law of Ruritania and the courts of Ruritania have exclusive jurisdiction."

    def asked(self, versions, copy):
        """Whether the merge asks which version the copy came from, rather than taking the newer one."""
        from foldin import AmbiguousBase

        try:
            result = combine(("v2", versions["v2"]), [MergeInput("copy.docx", copy, "Ben")], versions, when=WHEN)
        except AmbiguousBase:
            return True
        return result.report["inputs"][0]["base_version_id"] != "v2" and "45 days" in text_of(result.docx)[0]

    def test_a_copy_that_keeps_an_older_versions_words_is_not_read_as_undoing_the_newer_ones(self):
        long = ("The Supplier shall keep in force, with a reputable insurer, public liability cover of not less than five million pounds per claim, "
                "product liability cover of not less than two million pounds per claim, and professional indemnity cover of not less than one million "
                "pounds per claim, and shall produce the policies and the receipts for the premiums whenever the Customer asks to see them.")
        short = "The Supplier shall keep in force public liability cover of not less than five million pounds per claim."
        versions = {"v1": docx(P(self.C1.format(30)), P(self.C2), P(long), P(self.C4)), "v2": docx(P(self.C1.format(45)), P(self.C2), P(short), P(self.C4))}
        self.assertTrue(self.asked(versions, docx(P(self.C1.format(30)), P(self.C2), P(self.C4))))

    def test_a_note_added_to_an_older_version_beside_a_newer_note_is_not_read_as_undoing_the_newer_words(self):
        said = ["See clause 4 of the Framework Agreement dated 1 May 2026."]
        versions = {"v1": docx(P(self.C1.format(30)), P(self.C2), P(self.C4), footnotes=said),
                    "v2": docx(P(self.C1.format(45)), P(self.C2), P(self.C4), footnotes=[*said, "See clause 9 of the Framework Agreement dated 1 May 2026."])}
        self.assertTrue(self.asked(versions, docx(P(self.C1.format(30)), P(self.C2), P(self.C4),
                                                  footnotes=[*said, "See clause 12 of the Framework Agreement dated 1 May 2026."])))


    def test_a_copy_that_cut_the_one_clause_the_versions_differ_in_does_not_say_which_it_came_from(self):
        clauses = [P(f"Clause {n}: the Supplier shall keep record {n} for six years.") for n in range(1, 6)]
        versions = {"v1": docx(*clauses, P("The Software covenants audit the Equipment after reasonable consultation.")),
                    "v2": docx(*clauses, P("The Software covenants Equipment after reasonable consultation."))}
        copy = docx(*clauses[:4], P("Clause 5: the Supplier shall keep record 5 for seven years."))
        self.assertTrue(self.asked(versions, copy))

    def test_a_copy_that_rewrote_the_clause_the_versions_differ_in_still_says_which_it_came_from(self):
        clauses = [P(f"Clause {n}: the Supplier shall keep record {n} for six years.") for n in range(1, 6)]
        versions = {"v1": docx(*clauses, P("The Customer shall pay each Invoice within 30 days of receipt.")),
                    "v2": docx(*clauses, P("The Customer shall pay each Invoice within 45 days of receipt."))}
        copy = docx(*clauses, P("The Customer shall promptly pay each undisputed Invoice within 30 days of receipt."))
        result = combine(("v2", versions["v2"]), [MergeInput("copy.docx", copy, "Ben")], versions, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")

class Splits(unittest.TestCase):
    def test_a_clause_split_just_after_an_open_insertion_is_left_out_whole_not_half_made(self):
        from tests.test_fifth_review import reject

        end = P("Second clause stays as it is.")
        current = docx(P("The Premises", Ins(" annually", "Prior"), " agrees to provide the Licence to the extent permitted."), end)
        copy = docx(P("The Premises", Ins(" annually", "Prior")), P(" agrees to provide the Licence to the extent permitted."), end)
        result = combine(("now", current), [MergeInput("anne.docx", copy, "Anne")], {}, when=WHEN)
        self.assertEqual(reject(result.docx, "Anne"), reject(current, "Anne"))
        self.assertTrue(result.report["unplaced"])

    def test_a_clause_split_just_before_an_open_insertion_is_left_out_whole_not_half_made(self):
        from tests.test_fifth_review import reject

        end = P("Signed by the parties on the date first written above.")
        current = docx(P("The Specification will insure the Defect on each", Ins(" annually", "Prior"), " quarter day."), end)
        copy = docx(P("The Specification will insure the Defect on"), P(" each", Ins(" annually", "Prior"), " quarter day."), end)
        result = combine(("now", current), [MergeInput("ben.docx", copy, "Ben")], {}, when=WHEN)
        self.assertEqual(reject(result.docx, "Ben"), reject(current, "Ben"))
        self.assertTrue(result.report["unplaced"])


    def test_a_split_beside_an_open_insertion_is_left_out_whole_where_a_new_clause_went_in_since(self):
        from tests.test_fifth_review import reject

        first, end = P("The Affiliate covenants reject the Specification in accordance with law."), P("Signed by the parties.")
        rest = " to the extent permitted the Equipment must assign the Specification after reasonable consultation."
        clause = P("The", Ins(" forthwith", "Prior"), " Personnel must indemnify the Invoice" + rest)
        old = docx(first, clause, end)
        current = docx(first, P("The Milestone covenants indemnify the Territory upon written request."), clause, end)
        copy = docx(first, P("The", Ins(" forthwith", "Prior"), " Personnel must indemnify the Invoice"), P(rest), end)
        result = combine(("now", current), [MergeInput("ben.docx", copy, "Ben")], {"old": old}, when=WHEN)
        self.assertEqual(reject(result.docx, "Ben"), reject(current, "Ben"))
        self.assertTrue(result.report["unplaced"])


class Replies(unittest.TestCase):
    def test_a_reply_on_words_that_now_start_with_a_new_word_ends_where_the_copy_ends_it(self):
        from tests.fixtures import Comment
        from tests.test_last_review import W, xml

        ins = f'<w:ins w:id="901" w:author="Anne" w:date="2026-11-01T00:00:00Z">{run(" materially")}</w:ins>'
        tail = run(" notify the Dispute on each quarter day.")

        def clause(ids, changed):
            starts = "".join(f'<w:commentRangeStart w:id="{n}"/>' for n in ids)
            ends = "".join(f'<w:commentRangeEnd w:id="{n}"/><w:r><w:commentReference w:id="{n}"/></w:r>' for n in ids)
            words = (struck("The", "Anne", 1) + ins) if changed else run("The")
            return P(Raw(starts + words + run(" Publicity shall") + ends + tail))

        asked = [Comment(0, "Olga", "Who serves?")]
        current = docx(clause([0], False), P("Second clause stays as it is."), comments=asked)
        copy = docx(clause([0, 1], True), P("Second clause stays as it is."), comments=asked + [Comment(1, "Anne", "The Publicity does.", parent=0)])
        result = combine(("now", current), [MergeInput("anne.docx", copy, "Anne")], {}, when=WHEN)
        replies = [c.get(W + "id") for c in xml(result.docx, "word/comments.xml") if c.get(W + "author") == "Anne"]
        self.assertEqual(len(replies), 1)
        body = xml(result.docx)
        end = next(e for e in body.iter(W + "commentRangeEnd") if e.get(W + "id") == replies[0])
        words = []
        for node in next(body.iter(W + "p")).iter(W + "t", W + "commentRangeEnd"):
            if node is end:
                break
            if node.tag == W + "t":
                words.append(node.text)
        self.assertTrue("".join(words).endswith("Publicity shall"), "".join(words))
