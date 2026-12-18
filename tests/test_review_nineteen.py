import unittest

from foldin import MergeInput, combine
from tests.fixtures import Del, Ins, P, docx
from tests.test_last_review import WHEN


class BaseChoice(unittest.TestCase):
    def test_the_same_change_with_the_same_words_around_it_in_another_clause_does_not_say_which_version_a_copy_came_from(self):
        pay = "The buyer must pay all sums due within 30 days after receipt of the invoice."
        cure = "The operator must refund all sums due within 30 days after receipt of the notice."

        def revised(clause):
            a, b = clause.split("30")
            return P(a, Del("30", "Anne"), Ins("45", "Anne"), b)

        old = docx(P(pay), P(cure))
        now = docx(revised(pay), P(cure), P("The lender may inspect all payroll records on request."))
        result = combine(("now", now), [MergeInput("anne.docx", docx(P(pay), revised(cure)), "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")


class Sections(unittest.TestCase):
    def test_headers_saved_again_under_each_others_part_names_stay_with_the_sections_that_show_them(self):
        import re

        from tests.test_closing_review import headers, sited
        from tests.test_last_review import packed, parts_of

        base = sited(["Lake", "Fen"], kit="Fen", says="{owner}")  # the first section's header says Jo, the second's Kit
        parts = parts_of(base)
        rels = parts["word/_rels/document.xml.rels"].decode()
        # The copy shows Kit first and Jo second, each part now under the other's name.
        parts["word/_rels/document.xml.rels"] = re.sub(r'Target="header([12])\.xml"', lambda m: f'Target="header{3 - int(m[1])}.xml"', rels).encode()
        result = combine(("now", base), [MergeInput("anne.docx", packed(parts), "Anne")], {}, when=WHEN)
        self.assertEqual(headers(result.docx), ["Kit", "Jo"])


class Credit(unittest.TestCase):
    def test_a_new_clause_two_copies_bring_with_the_same_marks_keeps_each_persons_words_in_their_name(self):
        from lxml import etree

        from tests.test_fifth_review import reject
        from tests.test_last_review import D, W, put, xml

        fee = "The fee is GBP 500 per month."

        def forwarded(fee):
            data = docx(P(fee), P(Ins("The supplier must insure ", "Anne"), Ins("all ", "Ben"), Ins("goods in transit.", "Anne")))
            root = xml(data)
            para = list(root.iter(W + "p"))[1]  # its mark added with tracking too: a new clause
            properties = para.find(W + "pPr")
            if properties is None:
                properties = etree.Element(W + "pPr")
                para.insert(0, properties)
            etree.SubElement(etree.SubElement(properties, W + "rPr"), W + "ins",
                             {W + "id": "90", W + "author": "Anne", W + "date": "2026-11-01T00:00:00Z"})
            return put(data, D, root)

        copies = [MergeInput("anne.docx", forwarded(fee), "Anne"), MergeInput("ben.docx", forwarded(fee.replace("500", "700")), "Ben")]
        result = combine(("now", docx(P(fee))), copies, {}, when=WHEN)
        self.assertEqual(reject(result.docx, "Ben")[-1], "The supplier must insure goods in transit.")


class Order(unittest.TestCase):
    def test_lines_one_copy_adds_between_two_new_lines_both_copies_add_stay_between_them_whichever_comes_first(self):
        from copy import deepcopy

        from tests.test_last_review import D, W, put, xml
        from tests.test_second_review import lines

        trustee = "The trustee shall release only the premises in Schedule 3."
        head, close = "Schedule 3. Premises released", "All remaining premises are excluded from the release."
        units = [f"Unit {k} at Sparrow Court is released on completion." for k in range(1, 61)]
        base = docx(P(trustee), P("End."))
        # Anne's outline, still marked, and Ben's copy of it with the units added in her schedule.
        outline = combine(("now", base), [MergeInput("anne.docx", docx(P(trustee), P(head), P(close), P("End.")), "Anne")], {}, when=WHEN).docx
        root = xml(outline)
        end = next(p for p in root.iter(W + "p") if "".join(p.itertext()) == close)
        for p in xml(docx(*map(P, units))).iter(W + "p"):
            end.addprevious(deepcopy(p))
        filled = put(outline, D, root)
        for copies in ((outline, filled), (filled, outline)):
            result = combine(("now", base), [MergeInput(f"{n}.docx", c, who) for n, (c, who) in enumerate(zip(copies, ("Anne", "Ben")))], {},
                             when=WHEN)
            self.assertEqual(lines(xml(result.docx))[1:-1], [head, *units, close])


class Notes(unittest.TestCase):
    def test_a_note_on_a_rate_of_a_depot_taken_out_since_is_not_put_on_a_like_rate_of_another(self):
        from tests.fixtures import T
        from tests.test_last_review import D, W, put, xml

        def tariff(sites, note=False):
            rows = [row for site in sites for row in (["Packing", "GBP 500"], ["Freight", "GBP 500"], ["Insurance", "GBP 500"], ["Depot", site])]
            data = docx(P("Warehouse tariffs"), T(rows), P("End."), footnotes=["The surcharge applies only at Fen."] if note else ())
            if note:  # on Fen's packing rate, above the row that names the depot
                root = xml(data)
                mark = next(root.iter(W + "footnoteReference")).getparent()
                cell = list(root.iter(W + "tr"))[sites.index("Fen") * 4].findall(W + "tc")[1]
                cell.find(W + "p").append(mark)
                data = put(data, D, root)
            return data

        old = tariff(["Lake", "Fen", "Dale"])
        result = combine(("now", tariff(["Lake", "Dale"])), [MergeInput("anne.docx", tariff(["Lake", "Fen", "Dale"], note=True), "Anne")],
                         {"old": old}, when=WHEN)
        self.assertNotIn(b"footnoteReference", xml_part(result.docx), "the note went in")
        self.assertEqual(len(result.report["unplaced"]), 1)

    def test_a_note_added_between_two_others_leaves_each_of_them_where_it_was(self):
        from tests.test_carry import merge

        result = merge(charges("storage", "carriage"), ("Anne", charges("storage", "packing", "carriage")))
        self.assertEqual(noted(result.docx), noted(charges("storage", "packing", "carriage")))

    def test_one_of_two_notes_that_say_the_same_taken_out_is_one_change_on_that_one(self):
        from foldin.changes import changes_for
        from foldin.reading import read_docx
        from tests.test_carry import merge

        base = charges("storage", "carriage", says="Subject to a GBP 500 cap.")
        copy = charges("carriage", says="Subject to a GBP 500 cap.")
        found = changes_for(0, read_docx(base), read_docx(copy), author="Anne")
        self.assertEqual([type(c).__name__ for c in [*found.edits, *found.others]], ["NoteDelete"])
        self.assertEqual(noted(merge(base, ("Anne", copy)).docx), noted(copy))


def charges(*noted, says=None):
    """"The customer pays for storage, packing, carriage and handling." with a note on each item in ``noted``."""
    from lxml import etree

    from tests.test_last_review import D, W, put, xml

    words = {"storage": "Only at approved sites.", "packing": "No pallets.", "carriage": "Domestic routes only."}
    data = docx(P("The customer pays for storage, packing, carriage and handling."), footnotes=[says or words[k] for k in noted])
    root = xml(data)
    clause = next(root.iter(W + "p"))
    marks = [m.getparent() for m in clause.iter(W + "footnoteReference")]
    for run in clause.findall(W + "r"):
        clause.remove(run)
    pieces = ["The customer pays for storage", ", packing", ", carriage", " and handling."]
    for piece in pieces:
        run = etree.SubElement(clause, W + "r")
        etree.SubElement(run, W + "t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = piece
        if piece.split()[-1].strip(",.") in noted:
            clause.append(marks.pop(0))
    return put(data, D, root)

def noted(data):
    """The clause's words, changes accepted, with each note's own words in brackets where its number is."""
    from tests.test_last_review import W, xml

    said = {n.get(W + "id"): "".join(n.itertext()) for n in xml(data, "word/footnotes.xml")}
    out = ""
    for node in next(xml(data).iter(W + "p")).iter(W + "t", W + "footnoteReference"):
        if not any(a.tag == W + "del" for a in node.iterancestors()):
            out += node.text or "" if node.tag == W + "t" else f"[{said[node.get(W + 'id')]}]"
    return out


def xml_part(data):
    import io
    from zipfile import ZipFile

    with ZipFile(io.BytesIO(data)) as z:
        return z.read("word/document.xml")


class Replies(unittest.TestCase):
    def test_the_same_reply_to_another_question_on_the_same_words_is_a_new_reply(self):
        from copy import deepcopy

        from tests.test_final_review import timing
        from tests.test_last_review import W14, W15, D, W, doubled, put, xml

        now = doubled(timing(on=0, reply=True))  # two questions on "30", and Ben's "Confirmed." on the second
        root, comments = xml(now), xml(now, "word/comments.xml")
        for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):  # the reply on its question's words
            node = next(n for n in root.iter(W + tag) if n.get(W + "id") == "7")
            node = node.getparent() if tag == "commentReference" else node
            twin = deepcopy(node)
            next(twin.iter(W + tag)).set(W + "id", "2")
            node.addnext(twin)
        next(next(c for c in comments if c.get(W + "id") == "7").iter(W + "t")).text = "Confirm this includes weekends."
        now = put(put(now, D, root), "word/comments.xml", comments)
        # The copy, from before that answer: Ben's same "Confirmed." answers the first question instead.
        comments, extended = xml(now, "word/comments.xml"), xml(now, "word/commentsExtended.xml")
        next(c for c in comments if c.get(W + "id") == "2").find(W + "p").set(W14 + "paraId", "00000014")
        for row in extended:
            if row.get(W15 + "paraIdParent"):
                row.set(W15 + "paraIdParent", "10000001")
                row.set(W15 + "paraId", "00000014")
        copy = put(put(now, "word/comments.xml", comments), "word/commentsExtended.xml", extended)
        result = combine(("now", now), [MergeInput("ben.docx", copy, "Ben")], {}, when=WHEN)
        parents = [r.get(W15 + "paraIdParent") for r in xml(result.docx, "word/commentsExtended.xml") if r.get(W15 + "paraIdParent")]
        self.assertEqual(sorted(parents), ["00000013", "10000001"])


class Ranges(unittest.TestCase):
    def test_a_comment_ending_part_way_through_new_words_keeps_its_end_when_another_copy_changes_words_it_covers(self):
        from tests.fixtures import C, Comment
        from tests.test_final_review import ranges

        def terms(party, added=False):
            if not added:
                return docx(P(f"The {party} must insure the goods during transit."))
            return docx(P("The ", C(0, f"{party} must insure the goods and tools"), " plus packaging during transit."),
                        comments=[Comment(0, "Anne", "Does this cover hired tools?")])

        base = terms("supplier")
        for copies in ([terms("supplier", True), terms("seller")], [terms("seller"), terms("supplier", True)]):
            inputs = [MergeInput(f"copy{n}.docx", data, "Anne" if n == 0 else "Ben") for n, data in enumerate(copies)]
            result = combine(("now", base), inputs, {}, when=WHEN)
            self.assertEqual(ranges(result.docx), ["seller must insure the goods and tools"])


class Controls(unittest.TestCase):
    def test_words_put_at_the_end_of_a_titled_control_without_an_id_go_inside_it(self):
        from lxml import etree

        from tests.fixtures import Sdt
        from tests.test_carry import merge
        from tests.test_closing_review import controls
        from tests.test_last_review import D, W, put, xml

        def parties(buyer, seller):
            data = docx(P("Terms."), P("The parties are ", Sdt(buyer), " and ", Sdt(seller), "."))
            root = xml(data)
            for control, title in zip(root.iter(W + "sdt"), ("Buyer", "Seller")):
                etree.SubElement(control.find(W + "sdtPr"), W + "alias", {W + "val": title})
            return put(data, D, root)

        result = merge(parties("Cedar", "Amber"), ("Anne", parties("Cedar Ltd", "Amber")))
        self.assertEqual(controls(result.docx), ["Cedar Ltd", "Amber"])

    def test_words_added_in_a_control_inside_another_go_in_once_and_inside_it(self):
        from lxml import etree

        from tests.fixtures import Sdt
        from tests.test_carry import merge
        from tests.test_closing_review import controls
        from tests.test_last_review import D, W, put, xml

        def parties(buyer, seller="Amber"):
            """The two parties' names in a control each, both in one for the parties."""
            data = docx(P("Terms."), P("The parties are ", Sdt(buyer), " and ", Sdt(seller), "."))
            root = xml(data)
            first, last = list(root.iter(W + "sdt"))
            outer = etree.Element(W + "sdt")
            etree.SubElement(etree.SubElement(outer, W + "sdtPr"), W + "id", {W + "val": "305"})
            content = etree.SubElement(outer, W + "sdtContent")
            first.addprevious(outer)
            between = []
            node = first.getnext()
            while node is not last:
                between.append(node)
                node = node.getnext()
            content.extend([first, *between, last])
            for control, number in zip((first, last), ("1", "2")):
                etree.SubElement(control.find(W + "sdtPr"), W + "id", {W + "val": number})
            return put(data, D, root)

        result = merge(parties("Cedar"), ("Anne", parties("Cedar Trading Ltd")))
        self.assertEqual(controls(result.docx), ["Cedar Trading Ltd and Amber", "Cedar Trading Ltd", "Amber"])
        result = merge(parties("Cedar"), ("Anne", parties("Cedar", "North Amber")))
        self.assertEqual(controls(result.docx), ["Cedar and North Amber", "Cedar", "North Amber"])


class Forms(unittest.TestCase):
    def test_a_short_form_filled_in_with_a_rate_sheet_attached_is_a_copy_when_its_paragraphs_keep_their_ids(self):
        from tests.fixtures import T
        from tests.test_last_review import W14, D, W, put, xml

        lines = ["Meridian storage order", "Supplier", "[insert supplier name]", "Payment is due within 30 days.", "Schedule A. Storage rates"]

        def numbered(data):
            root = xml(data)
            for k, para in enumerate(p for p in root.iter(W + "p") if not any(a.tag == W + "tbl" for a in p.iterancestors())):
                para.set(W14 + "paraId", f"{k + 60:08X}")
            return put(data, D, root)

        form = numbered(docx(*map(P, lines)))
        filled = [*lines[:2], "Green Valley Warehousing Limited", *lines[3:]]
        sheet = T([[f"Zone {n}", f"GBP {20 + n} per pallet"] for n in range(1, 13)])
        result = combine(("now", form), [MergeInput("anne.docx", numbered(docx(*map(P, filled), sheet)), "Anne")], {}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")


class Speed(unittest.TestCase):
    def test_many_controlled_amounts_on_lines_of_one_paragraph_take_about_as_long_as_without_controls(self):
        import time

        from lxml import etree

        from tests.fixtures import Raw, Sdt
        from tests.test_last_review import D, W, put, xml

        def tariff(raise_by, controls):
            parts = []
            for k in range(60):
                if k:
                    parts.append(Raw("<w:r><w:br/></w:r>"))
                amount = str(1000 + k + raise_by)
                parts += [f"Depot {k + 1:03} standard collection fee GBP ", Sdt(amount) if controls else amount, " per shipment."]
            data = docx(P("The following charges apply to each shipment collected on a working day."), P(*parts), P("End."))
            root = xml(data)
            for n, control in enumerate(root.iter(W + "sdt"), 1):
                etree.SubElement(control.find(W + "sdtPr"), W + "id", {W + "val": str(n)})
            return put(data, D, root)

        took = {}
        for controls in (False, True):
            start = time.perf_counter()
            combine(("now", tariff(0, controls)), [MergeInput("anne.docx", tariff(200, controls), "Anne")], {}, when=WHEN)
            took[controls] = time.perf_counter() - start
        self.assertLess(took[True], 4 * took[False] + 0.5, took)
