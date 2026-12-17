"""New rows and tables are told apart by their whole layout, wherever they are compared."""
import io
import unittest
from zipfile import ZipFile

from lxml import etree

from foldin.reading import W
from tests.fixtures import P, T, docx
from tests.test_carry import settle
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


if __name__ == "__main__":
    unittest.main()
