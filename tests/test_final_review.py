"""Cases the final full review found."""
import unittest

from tests.fixtures import Del, Ins, P, docx
from tests.test_fifth_review import accepted, reject
from tests.test_fourth_review import merge


def paragraph(*parts):
    return docx(P(*parts))


class TrackedInCopy(unittest.TestCase):
    def test_a_tracked_character_added_to_a_word_stays_that_persons(self):
        copy = paragraph("Liability is limited to GBP 500", Ins("0", "Ben"), " per claim.")
        result = merge(paragraph("Liability is limited to GBP 500 per claim."), copy)
        self.assertEqual(result.report["unplaced"] + result.report["collisions"], [])
        self.assertEqual(reject(result.docx, "Ben"), ["Liability is limited to GBP 500 per claim."])
        self.assertEqual(reject(result.docx, "Anne"), ["Liability is limited to GBP 5000 per claim."])

    def test_a_tracked_character_struck_from_a_word_stays_that_persons(self):
        copy = paragraph("Liability is limited to GBP 500", Del("0", "Ben"), " per claim.")
        result = merge(paragraph("Liability is limited to GBP 5000 per claim."), copy)
        self.assertEqual(accepted(result), ["Liability is limited to GBP 500 per claim."])
        self.assertEqual(reject(result.docx, "Ben"), ["Liability is limited to GBP 5000 per claim."])
        self.assertEqual(reject(result.docx, "Anne"), ["Liability is limited to GBP 500 per claim."])


class NotACopy(unittest.TestCase):
    def test_a_document_sharing_no_words_is_not_a_copy(self):
        from foldin import MergeError, MergeInput, combine

        invoice = docx(P("Invoice for March services."), P("Please pay within thirty days."))
        minutes = docx(P("Minutes of board meeting."), P("Directors met last Tuesday morning."))
        with self.assertRaises(MergeError) as raised:
            combine(("now", invoice), [MergeInput("minutes.docx", minutes, "Lee")], {}, when="2026-12-01T09:00:00Z")
        self.assertEqual(raised.exception.code, "not_a_copy")


def emptied_header(data):
    import io
    import re
    from zipfile import ZipFile

    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as source, ZipFile(out, "w") as target:
        for name in source.namelist():
            raw = source.read(name)
            if name == "word/header1.xml":
                raw = re.sub(rb"<w:p[ >].*</w:p>", b"", raw, flags=re.S)
            target.writestr(name, raw)
    return out.getvalue()


class Headers(unittest.TestCase):
    def test_a_first_line_in_an_empty_header_is_added(self):
        current = emptied_header(docx(P("Terms."), header="Confidential"))
        result = merge(current, docx(P("Terms."), header="Confidential"))
        from tests.test_fourth_review import xml
        self.assertIn("Confidential", "".join(t.text for t in xml(result.docx, "word/header1.xml").iter() if t.text))

    def test_headers_follow_their_sections_when_a_copy_renames_their_parts(self):
        import io
        import re
        from zipfile import ZipFile

        def two_sections(first, second, swap=False):
            data = docx(P("Terms."), header=first)
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            section = b'<w:p><w:pPr><w:sectPr><w:headerReference w:type="default" r:id="rIdHeader1"/></w:sectPr></w:pPr></w:p>'
            body = parts["word/document.xml"]
            body = body.replace(b"<w:sectPr>", section.replace(b"rIdHeader1", b"rIdA") + b"<w:sectPr>", 1)
            parts["word/document.xml"] = body.replace(b'r:id="rIdHeader1"/></w:sectPr></w:body>', b'r:id="rIdB"/></w:sectPr></w:body>')
            header = parts.pop("word/header1.xml")
            texts = iter([second.encode()])
            other = re.sub(rb"<w:t[^>]*>[^<]*</w:t>", lambda m: b'<w:t xml:space="preserve">' + next(texts, b"") + b"</w:t>", header)
            files = ("header2.xml", "header1.xml") if swap else ("header1.xml", "header2.xml")
            parts["word/" + files[0]], parts["word/" + files[1]] = header, other
            rels = parts["word/_rels/document.xml.rels"]
            rels = rels.replace(b'Id="rIdHeader1"', b'Id="rIdA"').replace(b'Target="header1.xml"', f'Target="{files[0]}"'.encode())
            rels = rels.replace(b"</Relationships>", f'<Relationship Id="rIdB" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="{files[1]}"/></Relationships>'.encode())
            parts["word/_rels/document.xml.rels"] = rels
            parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
                b"</Types>", b'<Override PartName="/word/header2.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        from tests.test_fourth_review import xml
        result = merge(two_sections("Confidential pricing", "Public terms"),
                       two_sections("Strictly confidential pricing", "Public terms", swap=True))
        accepted_text = {part: "".join(t.text or "" for t in xml(result.docx, part).iter("{*}t"))
                         for part in ("word/header1.xml", "word/header2.xml")}
        self.assertEqual(accepted_text, {"word/header1.xml": "Strictly confidential pricing", "word/header2.xml": "Public terms"})


class Notes(unittest.TestCase):
    def test_two_people_deleting_one_note_each_keep_their_own(self):
        from lxml import etree

        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml
        from tests.test_sixth_review import notes_in

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        base = notes_in("AB")
        root = xml(base)
        for mark, who in zip(root.iter(W + "footnoteReference"), ("Ben", "Cara")):
            run = mark.getparent()
            struck = etree.Element(W + "del", {W + "id": str(90 + len(who)), W + "author": who, W + "date": "2026-11-01T00:00:00Z"})
            run.addprevious(struck)
            struck.append(run)
        result = merge(base, put(base, D, root))
        kept = {who: len(list(xml(docx_rejecting(result.docx, who)).iter(W + "footnoteReference"))) for who in ("Ben", "Cara")}
        self.assertEqual(kept, {"Ben": 1, "Cara": 1})


def docx_rejecting(data, who):
    """The file with one person's tracked changes rejected: their deletions kept, their insertions dropped."""
    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = xml(data)
    for node in list(root.iter(W + "del", W + "ins")):
        if (node.tag == W + "ins") == (node.get(W + "author") == who):
            node.getparent().remove(node)
    return put(data, D, root)


def price_with_note(amount):
    """A price and its footnote reference in one run, as Word often saves them."""
    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    data = docx(P("The fee is GBP " + amount), footnotes=["Subject to sales tax."])
    root = xml(data)
    mark = next(root.iter(W + "footnoteReference"))
    run = mark.getparent()
    last_text_run = [r for r in root.iter(W + "r") if r.find(W + "t") is not None][-1]
    last_text_run.append(mark)
    run.getparent().remove(run)
    return put(data, D, root)


class NoteInRun(unittest.TestCase):
    def test_changing_a_price_keeps_the_note_in_its_run(self):
        from tests.test_fourth_review import xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        result = merge(price_with_note("500"), price_with_note("600"))
        root = xml(result.docx)
        live = [m for m in root.iter(W + "footnoteReference") if not any(a.tag == W + "del" for a in m.iterancestors())]
        self.assertEqual((accepted(result), len(live)), (["The fee is GBP 600"], 1))

    def test_notes_put_in_another_order_are_reported(self):
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml
        from tests.test_sixth_review import endnotes, notes_in

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

        def swapped(data):
            root = xml(data)
            first, second = [m.getparent() for m in root.iter(W + "footnoteReference", W + "endnoteReference")]
            first.addprevious(second)
            return put(data, D, root)

        for make in (notes_in, lambda s: endnotes(notes_in(s))):
            base = make("AB")
            result = merge(base, swapped(base))
            self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Note order change by Anne"])


class Repeated(unittest.TestCase):
    def test_an_edit_to_a_removed_appendix_does_not_land_on_another(self):
        fee, notice = "The fee is due within thirty days.", "Please send notices by recorded delivery."

        def appendices(*places, sixty=None):
            lines = []
            for place in places:
                lines += [P(f"Appendix for {place}"), P(fee.replace("thirty", "sixty") if place == sixty else fee), P(notice)]
            return docx(P("Distribution agreement."), *lines, P("Governing law."))

        from foldin import MergeInput, combine
        result = combine(("now", appendices("Bristol", "London")),
                         [MergeInput("anne.docx", appendices("Bristol", "Oxford", "London", sixty="Oxford"), "Anne", "old")],
                         {"old": appendices("Bristol", "Oxford", "London")}, when="2026-12-01T09:00:00Z")
        self.assertNotIn("sixty", " ".join(accepted(result)))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["paragraph removed since"])


def fees(*names):
    from tests.fixtures import T
    return docx(P("Price schedule."), T([[name, "GBP 100"] for name in names]), P("End."))


def several(current, *copies):
    from foldin import MergeInput, combine
    return combine(("now", current), [MergeInput(f"{who}.docx", data, who) for who, data in zip(("Anne", "Ben"), copies)], {},
                   when="2026-12-01T09:00:00Z")


class Moves(unittest.TestCase):
    rest = ["Storage", "Delivery", "Travel", "Insurance"]

    def test_a_row_moved_to_two_places_is_reported(self):
        result = several(fees("Audit", *self.rest), fees(*self.rest, "Audit"), fees("Storage", "Delivery", "Audit", "Travel", "Insurance"))
        self.assertTrue(result.report["unplaced"] or result.report["collisions"])

    def test_a_row_moved_by_one_and_deleted_by_another_is_reported(self):
        result = several(fees("Audit", *self.rest), fees(*self.rest, "Audit"), fees(*self.rest))
        self.assertTrue(result.report["unplaced"] or result.report["collisions"])

    def test_a_row_both_move_to_the_same_place_is_one_row(self):
        result = several(fees("Audit", *self.rest), fees(*self.rest, "Audit"), fees(*self.rest, "Audit"))
        self.assertEqual((result.report["unplaced"], result.report["collisions"]), ([], []))

    def test_a_short_clause_moved_to_two_places_is_a_clash(self):
        cap = "Liability is capped at GBP 500."
        terms = ["Time is of the essence.", "Prices include VAT.", "Title passes on completion.", "Delivery is free."]
        result = several(docx(*map(P, [cap, *terms])), docx(*map(P, [*terms, cap])), docx(*map(P, [*terms[:2], cap, *terms[2:]])))
        self.assertEqual(len(result.report["collisions"]), 1)


class PendingRowDeletion(unittest.TestCase):
    def test_an_edit_to_a_row_the_current_version_deletes_is_reported(self):
        from lxml import etree

        from tests.fixtures import T
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

        def schedule(audit="GBP 100"):
            return docx(P("Price schedule."), T([["Audit", audit], ["Storage", "GBP 100"]]), P("End."))

        current = xml(schedule())
        row = next(current.iter(W + "tr"))
        properties = etree.Element(W + "trPr")
        row.insert(0, properties)
        etree.SubElement(properties, W + "del", {W + "id": "42", W + "author": "Legal", W + "date": "2026-11-01T00:00:00Z"})
        result = merge(schedule(), schedule("GBP 500"), current=put(schedule(), D, current))
        self.assertTrue(result.report["unplaced"] or result.report["collisions"])


def timing(*, on=None, reply=False, first="30"):
    from tests.fixtures import C, Comment

    parts = ["Allow ", C(1, first) if on == 0 else first, " days for approval and ", C(1, "90") if on == 1 else "90", " days for delivery."]
    comments = [Comment(1, "Lee", "Confirm timing.")] if on is not None else []
    if reply:
        comments.append(Comment(2, "Ben", "Confirmed.", parent=1))
    return docx(P("Terms."), P(*parts), comments=comments)


def comment_rows(result):
    from foldin.reading import read_docx
    view = read_docx(result.docx)
    texts = {p.key: p.text for s in view.stories.values() for p in s.paras}
    return sorted((c.text, texts[c.para_key][c.start:c.end], c.parent_id is not None) for c in view.comments)


class Comments(unittest.TestCase):
    def test_the_same_comment_on_two_places_is_kept_on_both(self):
        result = several(timing(), timing(on=0), timing(on=1))
        self.assertEqual(comment_rows(result), [("Confirm timing.", "30", False), ("Confirm timing.", "90", False)])

    def test_a_comment_the_current_version_has_is_not_added_again(self):
        from foldin import MergeInput, combine
        result = combine(("now", timing(on=0)), [MergeInput("anne.docx", timing(on=0), "Anne", "old")], {"old": timing()},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(comment_rows(result), [("Confirm timing.", "30", False)])

    def test_a_reply_stays_with_its_comment_when_the_comment_comes_twice(self):
        from tests.test_fourth_review import xml

        W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
        for copies in [(timing(on=0, reply=True),), (timing(on=0), timing(on=0, reply=True))]:
            with self.subTest(len(copies)):
                result = several(timing(), *copies)
                rows = [(r.get(W15 + "paraId"), r.get(W15 + "paraIdParent")) for r in xml(result.docx, "word/commentsExtended.xml")]
                self.assertEqual(len(comment_rows(result)), 2)
                self.assertEqual([parent for _, parent in rows], [None, rows[0][0]])

    def test_a_comment_on_new_words_selects_them(self):
        from tests.fixtures import C, Comment

        copy = docx(P("Terms."), P("The seller must deliver ", C(1, "all available "), "stock on demand."),
                    comments=[Comment(1, "James", "Define this.")])
        result = merge(docx(P("Terms."), P("The seller must deliver stock on demand.")), copy)
        self.assertEqual(comment_rows(result), [("Define this.", "all available ", False)])


class Styles(unittest.TestCase):
    def test_a_new_clause_in_a_style_the_current_version_lacks_is_reported(self):
        from tests.test_carry import run
        from tests.test_fourth_review import xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        copy = docx(P("Terms."), P(run("Additional charges apply.", '<w:rStyle w:val="ProminentTerm"/>')))
        result = merge(docx(P("Terms.")), copy)
        self.assertEqual([s.get(W + "val") for s in xml(result.docx).iter(W + "rStyle")], [])
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Formatting change by Anne"])


class Report(unittest.TestCase):
    def test_the_report_counts_new_comments(self):
        result = several(timing(), timing(on=0, reply=True))
        self.assertEqual(result.report["inputs"][0]["comments_added"], 2)
