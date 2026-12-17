"""Faults an outside review found before the first release."""
import io
import time
import unittest
from zipfile import ZipFile

from lxml import etree

from foldin import MergeInput, combine
from foldin.reading import W14, W, read_docx
from tests.fixtures import DATE, B, C, Comment, Del, Ins, Link, P, Raw, T, docx, text_of
from tests.test_carry import rewrite, settle

D, F, RELS = "word/document.xml", "word/footnotes.xml", "word/_rels/document.xml.rels"
H = P("Terms of the Agreement")
BASE = docx(H)


def xml(data, part=D):
    with ZipFile(io.BytesIO(data)) as package:
        return etree.fromstring(package.read(part))


def words(node):
    return "".join(t.text or "" for t in node.iter(W + "t"))


def merge(base, *copies, current=None, auto=False, iterator=False):
    version = None if auto else ("v1" if current else "v2")
    inputs = [MergeInput(a, c, a, version) for a, c in zip(["Anne", "Ben", "Cara"], copies)]
    return combine(("v2", current or base), iter(inputs) if iterator else inputs, {"v1": base} if current else {}, when=DATE)


def rows(result):
    return [(x["status"], x["placed"], x["duplicates"]) for x in result.report["inputs"]]


def shown(result):
    """Is anything in the report besides what was placed?"""
    return bool(result.report["collisions"] or result.report["unplaced"])


def ordinary_note(text):
    return rewrite(docx(H, footnotes=[text]), F, '<w:footnote w:id="1">', '<w:footnote w:type="normal" w:id="1">')


class Notes(unittest.TestCase):
    def test_a_change_to_a_note_marked_normal_is_carried(self):
        result = merge(ordinary_note("Limit 30"), ordinary_note("Limit 60"))
        self.assertIn("Limit 60", words(settle(xml(result.docx, F), True)))

    def test_a_new_note_marked_normal_is_added(self):
        result = merge(BASE, ordinary_note("Limit 60"))
        self.assertEqual(len(list(xml(result.docx).iter(W + "footnoteReference"))), 1)

    def test_deleting_a_note_the_current_version_changed_is_a_clash(self):
        result = merge(docx(H, footnotes=["Pay 30 days"]), BASE, current=docx(H, footnotes=["Pay 60 days"]))
        self.assertTrue(shown(result))
        self.assertEqual(len(list(settle(xml(result.docx), True).iter(W + "footnoteReference"))), 1)


class Inputs(unittest.TestCase):
    def test_inputs_may_be_an_iterator(self):
        result = merge(BASE, docx(H, P("Extra clause")), iterator=True)
        self.assertEqual(text_of(result.docx), ["Terms of the Agreement", "Extra clause"])

    def test_a_participant_in_a_clash_is_not_clean(self):
        result = merge(*[docx(P(f"Payment within {days} days.")) for days in [30, 60, 60, 90]])
        self.assertEqual([r[0] for r in rows(result)], ["collisions"] * 3)


class Rows(unittest.TestCase):
    def test_rows_with_the_same_figure_in_different_columns_are_different(self):
        def table(*more):
            return docx(H, T([["Price", "Limit"], *more]))

        result = merge(table(), table(["100", ""]), table(["", "100"]))
        cells = [[words(c) for c in row.iter(W + "tc")] for row in settle(xml(result.docx), True).iter(W + "tr")]
        self.assertTrue(["", "100"] in cells or shown(result), cells)


class Base(unittest.TestCase):
    def test_the_base_is_chosen_by_links_too_when_the_words_are_the_same(self):
        v1 = docx(P("Pay via ", Link("this account"), "."))
        v2 = rewrite(v1, RELS, "example.com/1", "example.com/2")
        result = merge(v1, v1, current=v2, auto=True)
        self.assertEqual((result.report["inputs"][0]["base_version_id"], rows(result)), ("v1", [("clean", 0, 0)]))

    def test_the_base_is_chosen_by_formatting_too_when_the_words_are_the_same(self):
        v1 = docx(P("Pay within 30 days."))
        v2 = docx(P(B("Pay within 30 days.")))
        result = merge(v1, v1, current=v2, auto=True)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")


class Authors(unittest.TestCase):
    def test_a_new_clause_keeps_the_names_of_who_typed_each_part(self):
        result = merge(BASE, docx(H, P(Ins("Pay within ", "Bob"), Ins("60 days.", "Cyd"))))
        people = sorted({n.get(W + "author") for n in xml(result.docx).iter(W + "ins") if words(n)})
        self.assertEqual(people, ["Bob", "Cyd"])

    def test_a_new_clause_two_people_added_stays_in_both_names(self):
        result = merge(BASE, docx(H, P(Ins("Confidentiality", "Anne"))), docx(H, P("Confidentiality")))
        self.assertEqual({n.get(W + "author") for n in xml(result.docx).iter(W + "ins") if words(n)}, {"Anne and Ben"})

    def test_next_door_deletions_keep_their_own_names(self):
        result = merge(docx(P("Buyer shall pay all fees.")), docx(P("Buyer shall ", Del("pay ", "Bob"), Del("all ", "Cyd"), "fees.")))
        struck = [(e.get(W + "author"), "".join(e.itertext())) for e in xml(result.docx).iter(W + "del")]
        self.assertEqual(struck, [("Bob", "pay "), ("Cyd", "all ")])


class Clashes(unittest.TestCase):
    def test_a_different_new_clause_where_the_current_version_added_one_is_a_clash(self):
        result = merge(docx(P("Introduction."), P("Closing.")),
                       docx(P("Introduction."), P("Payment within 60 days."), P("Closing.")),
                       current=docx(P("Introduction."), P("Payment within 45 days."), P("Closing.")))
        self.assertEqual((rows(result), [c["against_current"] for c in result.report["collisions"]]), ([("collisions", 0, 0)], [True]))
        self.assertEqual(sorted(text_of(result.docx)), sorted(["Introduction.", "Payment within 45 days.", "Payment within 60 days.", "Closing."]))
        note = result.report["collisions"][0]["note"]
        self.assertIn("The current version added other wording here since Anne saw it.", note)
        self.assertIn('Current version: "Payment within 45 days."', note)


    def test_the_footnote_of_a_clashing_new_clause_is_reported_with_it(self):
        clause = docx(P("Introduction."), P("Payment within 60 days."), P("Closing."), footnotes=["Unless agreed otherwise."])
        clause = rewrite(rewrite(clause, D, '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>', ""),
                         D, "60 days.</w:t></w:r>", '60 days.</w:t></w:r><w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>')
        self.assertEqual(len(list(xml(clause).iter(W + "footnoteReference"))), 1)
        result = merge(docx(P("Introduction."), P("Closing.")), clause,
                       current=docx(P("Introduction."), P("Payment within 45 days."), P("Closing.")))
        self.assertIn("Unless agreed otherwise.", words(xml(result.docx, F)))
        self.assertEqual(len(list(xml(result.docx).iter(W + "footnoteReference"))), 1)

    def test_two_copies_and_the_current_version_adding_here_are_one_clash(self):
        base = docx(P("Introduction."), P("Closing."))
        result = merge(base, docx(P("Introduction."), P("Payment within 60 days."), P("Closing.")),
                       docx(P("Introduction."), P("Interest at 4 per cent."), P("Closing.")),
                       current=docx(P("Introduction."), P("Payment within 45 days."), P("Closing.")))
        self.assertEqual([c["authors"] for c in result.report["collisions"]], [["Anne", "Ben"]])
        self.assertEqual(len(text_of(result.docx)), 5)


class Fields(unittest.TestCase):
    def test_a_repeated_term_in_a_field_counts(self):
        def formula(expression):
            return docx(P("Price ", Raw(f'<w:fldSimple w:instr=" = {expression} "><w:r><w:t>200</w:t></w:r></w:fldSimple>')))

        result = merge(formula("100 + 100"), formula("100 + 100 + 100"))
        self.assertTrue(shown(result) or "100 + 100 + 100" in next(xml(result.docx).iter(W + "fldSimple")).get(W + "instr"))


class Ids(unittest.TestCase):
    def test_paragraph_ids_stay_unique(self):
        def with_id(text):
            return rewrite(docx(H, P(text)), D, "</w:p><w:p>", '</w:p><w:p w14:paraId="1234ABCD">')

        result = merge(BASE, with_id("Anne clause"), with_id("Ben clause"))
        ids = [p.get(W14 + "paraId") for p in xml(result.docx).iter(W + "p") if p.get(W14 + "paraId")]
        self.assertEqual(len(ids), len(set(ids)))

    def test_revision_ids_stay_unique(self):
        old = Raw('<w:r><w:rPr><w:b/><w:rPrChange w:id="42" w:author="Bob"><w:rPr/></w:rPrChange></w:rPr><w:t>Price 40 payable</w:t></w:r>')
        result = merge(docx(P(old)), docx(P(B("Price 60 payable"))))
        marks = [e.get(W + "id") for e in xml(result.docx).iter() if e.get(W + "id") is not None
                 and etree.QName(e).localname in {"ins", "del", "rPrChange", "pPrChange", "moveFrom", "moveTo"}]
        self.assertEqual(len(marks), len(set(marks)), marks)


class Packages(unittest.TestCase):
    def test_a_prefixed_content_types_part_is_read(self):
        part, data = "[Content_Types].xml", BASE
        for tag in ("Types", "Override", "Default"):
            data = rewrite(data, part, "<" + tag, "<ct:" + tag, -1)
        data = rewrite(rewrite(data, part, "</Types>", "</ct:Types>"), part, "xmlns=", "xmlns:ct=")
        result = merge(data, docx(P(C(1, "Terms of the Agreement")), comments=[Comment(1, "Anne", "Question")]))
        self.assertEqual(len(read_docx(result.docx).comments), 1)


class Speed(unittest.TestCase):
    def test_a_long_repetitive_schedule_is_quick(self):
        schedule = " ".join(f"Item {i} costs GBP 100." for i in range(400))
        start = time.perf_counter()
        result = merge(docx(P(schedule)), docx(P(schedule.replace("100.", "110."))))
        self.assertLess(time.perf_counter() - start, 5)
        self.assertEqual(settle(xml(result.docx), True).xpath("string(.)").count("110."), 400)


if __name__ == "__main__":
    unittest.main()
