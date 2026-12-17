"""New rows and tables are told apart by their whole layout, wherever they are compared."""
import io
import unittest
from zipfile import ZipFile

from lxml import etree

from foldin.reading import W
from tests.fixtures import C, Comment, Del, P, T, docx
from tests.test_carry import rewrite, run, settle
from tests.test_fourth_review import BASE, D, F, H, merge, rows, xml

TABLE = [["Price", "Limit"]]


def table(*more):
    return docx(H, T([*TABLE, *more]))


def put(data, part, root):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as z, ZipFile(out, "w") as w:
        for name in z.namelist():
            w.writestr(name, etree.tostring(root) if name == part else z.read(name))
    return out.getvalue()


def nested(column):
    """A new row of two cells, each with two empty paragraphs, and a table holding 100 between them in one cell."""
    data = table(["", ""])
    root = xml(data)
    cells = list(root.iter(W + "tc"))[-2:]
    for cell in cells:
        cell.insert(1, etree.Element(W + "p"))
    cells[column].insert(len(cells[column]) - 1, next(xml(docx(T([["100"]]))).iter(W + "tbl")))
    return put(data, D, root)


def grid(side):
    """A new row with one cell holding 100, which leaves out the grid column before or after it."""
    data = table(["100"])
    root = xml(data)
    row = list(root.iter(W + "tr"))[-1]
    properties = etree.Element(W + "trPr")
    etree.SubElement(properties, W + "grid" + side, {W + "val": "1"})
    row.insert(0, properties)
    return put(data, D, root)


def two_paragraphs(second):
    """A new row whose cells hold Fee, 100 and 30: 100 under Fee or above 30."""
    data = table(["Fee", "30"])
    root = xml(data)
    cell = list(root.iter(W + "tc"))[-1 if second else -2]
    p = etree.Element(W + "p")
    etree.SubElement(etree.SubElement(p, W + "r"), W + "t").text = "100"
    cell.insert(1 if second else len(cell), p)
    return put(data, D, root)


def note_table(left, base=BASE):
    data = docx(H, footnotes=["Pricing"])
    root = xml(data, F)
    list(root.iter(W + "footnote"))[-1].append(next(xml(table(["100", ""] if left else ["", "100"])).iter(W + "tbl")))
    return put(data, F, root)


def outer(result, part=D):
    return [[("".join(t.text or "" for t in c.iter(W + "t"))) for c in tr.findall(W + "tc")]
            for tr in settle(xml(result.docx, part), True).iter(W + "tr") if len(list(tr.iterancestors(W + "tbl"))) == 1]


class Layout(unittest.TestCase):
    CASES = {"nested": (nested(0), nested(1)), "grid": (grid("After"), grid("Before")), "paragraphs": (two_paragraphs(False), two_paragraphs(True))}

    def test_rows_that_differ_only_in_layout_are_a_clash_between_copies(self):
        for label, (anne, ben) in self.CASES.items():
            with self.subTest(label):
                self.assertEqual([r[0] for r in rows(merge(table(), anne, ben))], ["collisions", "collisions"])

    def test_rows_that_differ_only_in_layout_are_a_clash_with_the_current_version(self):
        for label, (anne, ben) in self.CASES.items():
            with self.subTest(label):
                self.assertEqual([r[0] for r in rows(merge(table(), anne, current=ben))], ["collisions"])

    def test_the_same_new_row_is_still_one(self):
        for label, (anne, _) in self.CASES.items():
            with self.subTest(label):
                self.assertEqual(rows(merge(table(), anne, anne)), [("clean", 1, 0), ("clean", 0, 1)])

    def test_tables_in_new_notes_are_told_apart(self):
        result = merge(BASE, note_table(True), note_table(False))
        self.assertTrue(result.report["collisions"] or result.report["unplaced"] or len(outer(result, F)) > 2, outer(result, F))

    def test_a_row_clash_says_which_column(self):
        result = merge(table(), table(["100", ""]), table(["", "100"]))
        self.assertEqual([w["text"] for w in result.report["collisions"][0]["wordings"]], ["100 | ", " | 100"])


    def test_a_clash_with_the_current_version_says_which_column(self):
        result = merge(table(), table(["", "60"]), current=table(["45", ""]))
        self.assertIn('Current version: "45 | "', result.report["collisions"][0]["note"])



class Schedules(unittest.TestCase):
    def schedule(self, special, refund=-1):
        months = ["January", "February", "March", "April", "May", "June"]
        return " ".join(f"{m} fee is GBP {200 if k == special else 100}. Refund within {60 if k == refund else 30} days. "
                        f"{m} cap GBP {210 if k == special else 110}." for k, m in enumerate(months))

    def test_a_change_stays_in_its_own_month_when_figures_were_swapped_around_it(self):
        for changed in range(6):
            for swapped in range(6):
                if changed != swapped:
                    with self.subTest(changed=changed, swapped=swapped):
                        result = merge(docx(P(self.schedule(changed))), docx(P(self.schedule(changed, changed))),
                                       current=docx(P(self.schedule(swapped))))
                        text = "".join(t.text or "" for t in settle(xml(result.docx), True).iter(W + "t"))
                        self.assertEqual(text, self.schedule(swapped, changed))

    def test_a_note_added_after_the_last_sentence_keeps_its_space(self):
        result = merge(docx(P("One rule applies. The parties agree in writing.")),
                       docx(P("One rule applies. The parties agree in writing. [Note: check this.]")))
        text = "".join(t.text or "" for t in settle(xml(result.docx), True).iter(W + "t"))
        self.assertEqual(text, "One rule applies. The parties agree in writing. [Note: check this.]")



class Order(unittest.TestCase):
    FIRST = P("The Buyer shall first lodge the deposit with the Bank.")
    SECOND = P("The Seller shall then transfer all shares to the Buyer.")

    def text(self, data, accept):
        """The clauses with everything by the people in ``accept`` accepted and the rest rejected; True accepts all."""
        root = xml(data)
        for mark in root.iter(W + "ins"):
            names = set(mark.get(W + "author", "").replace(" and ", ", ").split(", "))
            mark.tag = W + ("ins" if accept is True or names & accept else "del")
        return ["".join(t.text or "" for t in p.iter(W + "t")) for p in settle(root, True).iter(W + "p")][1:]

    def test_the_same_clauses_in_another_order_are_a_clash_and_each_view_keeps_its_order(self):
        result = merge(BASE, docx(H, self.FIRST, self.SECOND), docx(H, self.SECOND, self.FIRST))
        self.assertEqual(len(result.report["collisions"]), 1)
        first, second = "The Buyer shall first lodge the deposit with the Bank.", "The Seller shall then transfer all shares to the Buyer."
        self.assertEqual(self.text(result.docx, {"Anne"}), [first, second])
        self.assertEqual(self.text(result.docx, {"Ben"}), [second, first])

    def test_the_same_clauses_in_the_same_order_are_one_change(self):
        result = merge(BASE, docx(H, self.FIRST, self.SECOND), docx(H, self.FIRST, self.SECOND))
        self.assertEqual(result.report["collisions"], [])
        self.assertEqual(len(self.text(result.docx, True)), 2)

    def test_one_of_the_clauses_alone_is_shared_without_a_clash(self):
        result = merge(BASE, docx(H, self.FIRST, self.SECOND), docx(H, self.SECOND))
        self.assertEqual(result.report["collisions"], [])
        self.assertEqual(len(self.text(result.docx, True)), 2)



A, B = P("The term is one year."), P("Notices go by email.")


def first_row(*rows):
    return docx(A, T([*rows, ["Fee", "10"]]), B)


def first_in_cell(*lines):
    data = docx(A, T([["Fee", "10"]]), B)
    root = xml(data)
    cell = next(root.iter(W + "tc"))
    for at, line in enumerate(lines, 1):
        cell.insert(at, xml(docx(P(line))).find(f".//{W}p"))
    return put(data, D, root)


def accepted(result):
    return ["".join(t.text or "" for t in p.iter(W + "t")) for p in settle(xml(result.docx), True).iter(W + "p")]


class FirstPlace(unittest.TestCase):
    """What the current version put first in a table or cell is beside what a copy put first there."""

    def test_a_different_new_first_row_is_a_clash(self):
        self.assertEqual(len(merge(first_row(), first_row(["Cap", "60"]), current=first_row(["Cap", "45"])).report["collisions"]), 1)

    def test_the_same_new_first_row_goes_in_once(self):
        result = merge(first_row(), first_row(["Cap", "60"]), current=first_row(["Cap", "60"]))
        self.assertEqual(accepted(result).count("60"), 1)
        self.assertEqual(rows(result), [("clean", 0, 1)])

    def test_a_different_first_line_in_a_cell_is_a_clash(self):
        self.assertEqual(len(merge(first_in_cell(), first_in_cell("Cap 60"), current=first_in_cell("Cap 45")).report["collisions"]), 1)

    def test_the_same_first_line_in_a_cell_goes_in_once(self):
        result = merge(first_in_cell(), first_in_cell("Cap 60"), current=first_in_cell("Cap 60"))
        self.assertEqual(accepted(result).count("Cap 60"), 1)

    def test_a_new_line_before_the_table_is_not_beside_its_first_row(self):
        result = merge(first_row(), first_row(["Cap", "60"]), current=docx(A, P("Cap 45"), T([["Fee", "10"]]), B))
        self.assertEqual(result.report["collisions"], [])


class Repeated(unittest.TestCase):
    def test_new_wording_that_is_also_found_elsewhere_still_counts_as_new(self):
        reserved = P("[Reserved]")
        result = merge(docx(A, B, reserved), docx(A, P("Payment within 60 days."), B, reserved), current=docx(A, reserved, B, reserved))
        self.assertEqual(len(result.report["collisions"]), 1)

    def test_a_clause_the_current_version_only_moved_here_is_not_new(self):
        moved = P("Payment is due monthly by transfer.")
        result = merge(docx(A, B, moved), docx(A, P("Payment within 60 days."), B, moved), current=docx(A, moved, B))
        self.assertEqual(result.report["collisions"], [])



class Deleters(unittest.TestCase):
    BASE = docx(P("Pay within thirty days of the invoice."))

    def struck(self, *parts):
        result = merge(self.BASE, docx(P(*parts)))
        out = []
        for mark in xml(result.docx).iter(W + "del"):
            text = "".join(t.text or "" for t in mark.iter(W + "delText"))
            if out and out[-1][0] == mark.get(W + "author"):
                out[-1] = (out[-1][0], out[-1][1] + text)
            else:
                out.append((mark.get(W + "author"), text))
        return out

    def test_a_tracked_deletion_with_the_space_after_it_keeps_its_author(self):
        self.assertEqual([a for a, _ in self.struck("Pay within ", Del("thirty days ", "Bob"), "of the invoice.")], ["Bob"])


    def test_two_people_deleting_next_to_each_other_keep_their_own_names(self):
        struck = self.struck("Pay within ", Del("thirty ", "Bob"), Del("days ", "Cyd"), "of the invoice.")
        self.assertEqual([(who, words.strip()) for who, words in struck], [("Bob", "thirty"), ("Cyd", "days")])

    def test_an_agreed_deletion_by_two_people_is_still_already_made(self):
        result = merge(self.BASE, docx(P("Pay within ", Del("thirty ", "Bob"), Del("days ", "Cyd"), "of the invoice.")),
                       current=docx(P("Pay within of the invoice.")))
        self.assertEqual(rows(result), [("clean", 0, 1)])



def reject(data, name):
    """The document with one person's changes rejected and everybody else's accepted."""
    root = xml(data)
    for mark in list(root.iter(W + "ins")):
        if mark.get(W + "author") == name:
            mark.getparent().remove(mark)
    for mark in list(root.iter(W + "del")):
        if mark.get(W + "author") == name and mark.getparent().tag != W + "rPr":
            for text in mark.iter(W + "delText"):
                text.tag = W + "t"
            mark.tag = W + "ins"
    return ["".join(t.text or "" for t in p.iter(W + "t")) for p in settle(root, True).iter(W + "p")]


class SecondLook(unittest.TestCase):
    """What a second reviewer found in these changes."""

    CLAUSES = [f"The {w} party shall give notice of any claim within the agreed period." for w in ("first", "second", "third")]

    def test_one_more_clause_among_shared_ones_in_the_same_order_is_no_clash(self):
        x, y, z = (P(c) for c in self.CLAUSES)
        for anne, ben in [((x,), (z, x)), ((y, z), (x, y, z)), ((x, y), (x, z, y)), ((z, x), (x,))]:
            with self.subTest(anne=len(anne), ben=len(ben)):
                result = merge(docx(H, A, B), docx(H, A, *anne, B), docx(H, A, *ben, B))
                self.assertEqual(result.report["collisions"], [])

    def test_rejecting_one_deleter_leaves_the_words_spaced(self):
        result = merge(docx(H, P("The Seller shall promptly and fully deliver the Goods.")),
                       docx(H, P("The Seller shall ", Del("promptly ", "Dan"), Del("and fully ", "Eve"), "deliver the Goods.")))
        self.assertEqual(reject(result.docx, "Eve")[1], "The Seller shall and fully deliver the Goods.")
        self.assertEqual(reject(result.docx, "Dan")[1], "The Seller shall promptly deliver the Goods.")

    def test_a_deletion_another_person_also_made_is_in_both_names(self):
        result = merge(docx(H, P("The Seller shall deliver the Goods promptly and fully.")),
                       docx(H, P("The Seller shall deliver the Goods", Del(" promptly", "Dan"), Del(" and fully", "Eve"), ".")),
                       docx(H, P("The Seller shall deliver the Goods.")))
        self.assertTrue(all("Ben" in mark.get(W + "author") for mark in xml(result.docx).iter(W + "del")))

    def test_an_untracked_deletion_beside_a_tracked_one_is_not_in_the_tracked_name(self):
        result = merge(docx(H, P("The Seller shall promptly and fully deliver the Goods.")),
                       docx(H, P("The Seller shall ", Del("and fully ", "Dan"), "deliver the Goods.")))
        self.assertNotIn("Dan", {mark.get(W + "author") for mark in xml(result.docx).iter(W + "del")})

    def test_a_struck_out_row_does_not_make_a_shared_new_table_a_different_one(self):
        clause = P("The Seller shall deliver the Goods within thirty days of the order.")
        plain = docx(H, clause, T([["Item", "Fee"], ["Set-up", "100"]]))
        struck = docx(H, clause, T([["Item", "Fee"], ["Set-up", "100"], [Del("Extra", "Ben"), Del("50", "Ben")]]))
        struck = rewrite(struck, D, '<w:tr><w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr><w:p><w:del',
                         '<w:tr><w:trPr><w:del w:id="990" w:author="Ben" w:date="2026-11-01T00:00:00Z"/></w:trPr>'
                         '<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr><w:p><w:del')
        result = merge(docx(H, clause), plain, struck)
        self.assertEqual(result.report["collisions"], [])
        self.assertEqual(accepted(result).count("Set-up"), 1)

    def test_the_same_bold_written_for_one_script_or_both_is_one_change(self):
        def bold(props):
            return docx(H, P("The price is ", run("one hundred pounds", props), " payable now."))

        for first, second in [("<w:b/><w:bCs/>", "<w:b/>"), ("<w:b/>", "<w:b/><w:bCs/>")]:
            with self.subTest(first=first):
                result = merge(bold(""), bold(first), bold(second))
                self.assertEqual(rows(result), [("clean", 1, 0), ("clean", 0, 1)])

    def test_a_comment_on_the_same_words_in_a_rewritten_clause_has_not_moved(self):
        note = [Comment(1, "Zed", "Check this figure.")]
        result = merge(docx(H, P("The Buyer shall pay the price within ", C(1, "thirty days"), " of delivery of the Goods to the Buyer."), comments=note),
                       docx(H, P("Payment is due ", C(1, "thirty days"), " after the Goods arrive."), comments=note))
        self.assertEqual(result.report["unplaced"], [])

    def test_two_new_first_rows_the_current_version_has_too_go_in_once(self):
        result = merge(first_row(), first_row(["Item", "Charge"], ["Note", "0"]), current=first_row(["Item", "Charge"], ["Note", "0"]))
        self.assertEqual(rows(result), [("clean", 0, 2)])
        self.assertEqual(accepted(result).count("Note"), 1)


if __name__ == "__main__":
    unittest.main()
