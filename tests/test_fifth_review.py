"""New rows and tables are told apart by their whole layout, wherever they are compared."""
import io
import unittest
from zipfile import ZipFile

from lxml import etree

from foldin.reading import W
from tests.fixtures import T, docx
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


if __name__ == "__main__":
    unittest.main()
