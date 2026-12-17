"""Numbers and authors of revisions copied into the merged package."""
import unittest
from unittest.mock import patch

from foldin import checking
from foldin.reading import W14, W
from tests import test_carry
from tests.fixtures import C, Comment, Del, Ins, P, Raw, T, docx
from tests.test_clash import lines, settled
from tests.test_fifth_review import put, table
from tests.test_fourth_review import BASE, D, F, H, merge, words, xml


def numbered_table(amount, in_note=False):
    data = table(["Fee", amount])
    root = xml(data)
    row = list(root.iter(W + "tr"))[-1]
    for node, prefix in [(row, "1234"), (next(row.iter(W + "p")), "5566")]:
        node.set(W14 + "paraId", prefix + "ABCD")
        node.set(W14 + "textId", prefix + "ABCE")
    if not in_note:
        return put(data, D, root)
    data = docx(H, footnotes=["Fee schedule"])
    note = xml(data, F)
    list(note.iter(W + "footnote"))[-1].append(next(root.iter(W + "tbl")))
    return put(data, F, note)


def noted_row(amount, cell):
    data = docx(H, T([["Price", "Limit"], ["Fee", "30"]]), footnotes=[f"Pay in {amount} days"])
    root = xml(data)
    row = list(root.iter(W + "tr"))[-1]
    list(row.iter(W + "p"))[cell].append(next(root.iter(W + "footnoteReference")).getparent())
    return put(data, D, root)


class WriterIds(unittest.TestCase):
    def checked(self, base, *copies, current=None):
        """Read the real owner map and require the checker to pass without a second write."""
        with patch.object(checking, "failures", wraps=checking.failures) as check:
            result = merge(base, *copies, current=current)
        check.assert_called_once()
        self.assertEqual(result.report["unplaced"], [])
        return result.docx, check.call_args.args[1].owners

    def unique_ids(self, raw, *parts):
        ids = [value for part in parts for node in xml(raw, part).iter()
               for name in ("paraId", "textId") if (value := node.get(W14 + name))]
        self.assertEqual(len(ids), len(set(ids)), ids)

    def test_rows_in_body_and_in_new_or_existing_notes(self):
        for part, base in [(D, table()), (F, BASE), (F, docx(H, footnotes=["Fee schedule"]))]:
            with self.subTest(part=part, new=base == BASE):
                raw, _ = self.checked(base, numbered_table("60", part == F), numbered_table("90", part == F))
                for amount in ("60", "90"):
                    self.assertIn(amount, words(xml(raw, part)))
                self.unique_ids(raw, part)

    def test_clash_comment_ids_are_unique(self):
        raw, _ = self.checked(table(), numbered_table("60"), numbered_table("90"))
        self.unique_ids(raw, "word/comments.xml")

    def test_rows_in_copied_comments(self):
        part = "word/comments.xml"

        def commented(name):
            data = docx(P(C(1, "Terms of the Agreement")), comments=[Comment(1, name, "Check the fee.")])
            root = xml(data, part)
            root[0].insert(0, next(xml(numbered_table("60")).iter(W + "tbl")))
            return put(data, part, root)

        raw, _ = self.checked(BASE, commented("Anne"), commented("Ben"))
        self.assertEqual(len(list(xml(raw, part).iter(W + "tbl"))), 2)
        self.unique_ids(raw, part)

    def test_repeated_text_ids_already_in_the_current_version(self):
        root = xml(table())
        for node in root.iter(W + "p"):
            node.set(W14 + "textId", "77777777")
        raw, _ = self.checked(put(table(), D, root), numbered_table("60"), numbered_table("90"))
        self.unique_ids(raw, D, "word/comments.xml")

    def test_box_and_fallback_have_separate_revisions_with_the_same_owners(self):
        def box(text):
            data = test_carry.TextBoxTests().doc(text)
            root = xml(data)
            for i, content in enumerate(root.iter(W + "txbxContent")):
                content.find(W + "p").set(W14 + "paraId", f"1234ABC{i}")
            return put(data, D, root)

        raw, owners = self.checked(box("The budget is 10 pounds."), box("The budget is 99 pounds."))
        marks = [n.get(W + "id") for n in xml(raw).iter(W + "del", W + "ins")]
        self.assertEqual(len(marks), 4)
        self.assertEqual(len(set(marks)), 4)
        self.assertEqual([owners[i] for i in marks], [[0]] * 4)
        self.unique_ids(raw, D)

    def test_inserters_in_a_new_note_and_in_a_shared_note(self):
        note = Raw('<w:r><w:footnoteRef/></w:r>'
                   '<w:ins w:id="101" w:author="Bob"><w:r><w:t xml:space="preserve">Pay </w:t></w:r></w:ins>'
                   '<w:ins w:id="102" w:author="Cyd"><w:r><w:t>now</w:t></w:r></w:ins>')
        copy = docx(H, footnotes=[note])
        for copies, authors in [([copy], ["Bob", "Cyd"]), ([copy, copy], ["Anne and Ben"] * 2)]:
            with self.subTest(authors=authors):
                raw, owners = self.checked(BASE, *copies)
                marks = list(xml(raw, F).iter(W + "ins"))
                self.assertEqual([(n.get(W + "author"), words(n)) for n in marks], list(zip(authors, ["Pay ", "now"])))
                self.assertEqual([owners[n.get(W + "id")] for n in marks], [list(range(len(copies)))] * 2)

    def test_each_input_sees_its_own_side_of_a_clash(self):
        def payment(days):
            return docx(P(f"Payment within {days} days."))

        for current in (None, payment(45)):
            with self.subTest(against_current=current is not None):
                raw, owners = self.checked(payment(30), payment(60), payment(60), payment(90), current=current)
                output = checking._Output(raw, set(), "Foldin")
                self.assertEqual([output.view_for("body:0", i, owners) for i in range(3)],
                                 [f"Payment within {n} days." for n in (60, 60, 90)])
                self.assertEqual(lines(settled(raw, reject=["Cara"])), ["Payment within 60 days."])
                self.assertEqual(lines(settled(raw, reject=["Anne and Ben"])), ["Payment within 90 days."])

    def test_sharing_one_edit_does_not_mean_sharing_the_whole_wording(self):
        texts = [f"Payment within {d} days costs {n} pounds." for d, n in [(30, 10), (60, 10), (60, 20), (90, 30)]]
        raw, owners = self.checked(*(docx(P(t)) for t in texts))
        output = checking._Output(raw, set(), "Foldin")
        self.assertEqual([output.view_for("body:0", i, owners) for i in range(3)], texts[1:])

    def test_rejecting_an_individual_leaves_the_shared_words(self):
        def copy(days, fee):
            return docx(P(f"Payment within {days} days."), P(f"The fee is {fee} pounds."))

        raw, _ = self.checked(copy(30, 10), copy(60, 20), copy(60, 10), copy(90, 10))
        self.assertEqual(lines(settled(raw, reject=["Anne", "Cara"])), ["Payment within 60 days.", "The fee is 10 pounds."])

    def test_shared_side_from_an_older_version_with_tracked_names(self):
        def tracked(days, name):
            return docx(P("Payment within ", Del("30", name), Ins(days, name), " days."))

        raw, owners = self.checked(docx(P("Payment within 30 days.")), tracked("60", "Bob"), tracked("60", "Cyd"),
                                   tracked("90", "Jo"), current=docx(P("Payment within 45 days.")))
        output = checking._Output(raw, set(), "Foldin")
        self.assertEqual(output.view_for("body:0", 1, owners), "Payment within 60 days.")

    def test_four_older_copies_with_two_wordings_each_keep_their_own(self):
        """Tracked names that match no file name: who chose which wording comes from the clash, not from the names."""
        from foldin import MergeInput, combine
        from tests.test_fourth_review import DATE

        def tracked(days, name):
            return docx(P("Payment within ", Del("30", name), Ins(days, name), " days."))

        for order in (("Bob", "Jo", "Cyd", "Sam"), ("Bob", "Jo", "Sam", "Cyd")):
            with self.subTest(order=order):
                copies = [tracked(days, name) for days, name in zip(("60", "90", "60", "90"), order)]
                inputs = [MergeInput(a, c, a, "v1") for a, c in zip(["Anne", "Ben", "Cara", "Dan"], copies)]
                with patch.object(checking, "failures", wraps=checking.failures) as check:
                    result = combine(("v2", docx(P("Payment within 45 days."))), inputs, {"v1": docx(P("Payment within 30 days."))}, when=DATE)
                owners = check.call_args.args[1].owners
                output = checking._Output(result.docx, set(), "Foldin")
                self.assertEqual([output.view_for("body:0", i, owners) for i in range(4)],
                                 [f"Payment within {n} days." for n in (60, 90, 60, 90)])

    def test_shared_row_deletion_including_a_clash_over_a_changed_note(self):
        for cell in (0, 1):
            with self.subTest(cell=cell):
                raw, owners = self.checked(noted_row(30, cell), table(), table(), current=noted_row(60, cell))
                root = xml(raw)
                self.assertIsNotNone(root.find(f".//{W}trPr/{W}del"))
                self.assertIsNotNone(root.find(f".//{W}del/{W}r/{W}footnoteReference"))
                for mark in root.iter(W + "del"):
                    self.assertEqual((mark.get(W + "author"), owners[mark.get(W + "id")]), ("Anne and Ben", [0, 1]))


if __name__ == "__main__":
    unittest.main()
