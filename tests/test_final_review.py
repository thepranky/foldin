"""Cases the final full review found."""
import unittest

from tests.fixtures import Del, Ins, P, docx
from tests.test_fifth_review import accepted, reject
from tests.test_fourth_review import merge


def paragraph(*parts):
    return docx(P(*parts))


class BaseChoice(unittest.TestCase):
    def test_a_copy_is_matched_to_the_version_with_its_currency(self):
        from foldin import MergeInput, combine

        def terms(sign, days):
            return docx(P(f"Fee: {sign}350."), P(f"Pay within {days} days."))

        result = combine(("now", terms("£", 30)), [MergeInput("anne.docx", terms("$", 45), "Anne")], {"old": terms("$", 30)},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")
        self.assertIn("Fee: £350.", accepted(result))

    def test_a_short_schedule_with_new_figures_is_still_a_copy(self):
        for old, new in [("Fee: £500 + £300.", "Fee: £550 + £350."), ("Date: 12/04/2030", "Date: 15/08/2031")]:
            with self.subTest(old):
                self.assertEqual(accepted(several(docx(P(old)), docx(P(new)))), [new])


class TrackedInCopy(unittest.TestCase):
    def test_a_tracked_character_added_to_a_word_stays_that_persons(self):
        copy = paragraph("Liability is limited to GBP 500", Ins("0", "Ben"), " per claim.")
        result = merge(paragraph("Liability is limited to GBP 500 per claim."), copy)
        self.assertEqual(result.report["unplaced"] + result.report["collisions"], [])
        self.assertEqual(reject(result.docx, "Ben"), ["Liability is limited to GBP 500 per claim."])
        self.assertEqual(reject(result.docx, "Anne"), ["Liability is limited to GBP 5000 per claim."])

    def test_a_tracked_character_inside_a_word_stays_that_persons(self):
        copy = paragraph("Liability is limited to GBP 45", Ins("6", "Ben"), "0 per claim.")
        result = merge(paragraph("Liability is limited to GBP 450 per claim."), copy)
        self.assertEqual(reject(result.docx, "Ben"), ["Liability is limited to GBP 450 per claim."])
        self.assertEqual(reject(result.docx, "Anne"), ["Liability is limited to GBP 4560 per claim."])
        copy = paragraph("Liability is limited to GBP 45", Del("6", "Ben"), "0 per claim.")
        result = merge(paragraph("Liability is limited to GBP 4560 per claim."), copy)
        self.assertEqual(reject(result.docx, "Ben"), ["Liability is limited to GBP 4560 per claim."])
        self.assertEqual(reject(result.docx, "Anne"), ["Liability is limited to GBP 450 per claim."])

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

        def two_sections(first, second, swap=False, prefix=""):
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
            rels = rels.replace(b'Id="rIdHeader1"', b'Id="rIdA"').replace(b'Target="header1.xml"', f'Target="{prefix}{files[0]}"'.encode())
            rels = rels.replace(b"</Relationships>", f'<Relationship Id="rIdB" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="{prefix}{files[1]}"/></Relationships>'.encode())
            parts["word/_rels/document.xml.rels"] = rels
            parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
                b"</Types>", b'<Override PartName="/word/header2.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        for prefix in ("", "./"):
            with self.subTest(prefix=prefix):
                self.check_sections(two_sections("Confidential pricing", "Public terms"),
                                    two_sections("Strictly confidential pricing", "Public terms", swap=True, prefix=prefix))

    def check_sections(self, current, copy):
        from tests.test_fourth_review import xml
        result = merge(current, copy)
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


def price_with_note(amount, after=""):
    """A price and its footnote reference in one run, as Word often saves them, with any words after the reference in it too."""
    from lxml import etree

    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    data = docx(P("The fee is GBP " + amount), footnotes=["Subject to sales tax."])
    root = xml(data)
    mark = next(root.iter(W + "footnoteReference"))
    run = mark.getparent()
    last_text_run = [r for r in root.iter(W + "r") if r.find(W + "t") is not None][-1]
    last_text_run.append(mark)
    if after:
        words = etree.SubElement(last_text_run, W + "t")
        words.text = after
        words.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    run.getparent().remove(run)
    return put(data, D, root)


class NoteInRun(unittest.TestCase):
    def test_changing_words_after_a_note_keeps_the_note(self):
        from tests.test_fourth_review import xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        result = merge(price_with_note("750", ". Freight included."), price_with_note("750", ", freight included."))
        live = [m for m in xml(result.docx).iter(W + "footnoteReference") if not any(a.tag == W + "del" for a in m.iterancestors())]
        self.assertEqual((accepted(result), len(live)), (["The fee is GBP 750, freight included."], 1))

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


def fees(*names, audit="GBP 100"):
    from tests.fixtures import T
    return docx(P("Price schedule."), T([[name, audit if name == "Audit" else "GBP 100"] for name in names]), P("End."))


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

    def test_a_row_moved_and_repriced_to_two_places_is_reported(self):
        for second in ("GBP 500", "GBP 700"):
            with self.subTest(second):
                result = several(fees("Audit", *self.rest), fees(*self.rest, "Audit", audit="GBP 500"),
                                 fees("Storage", "Delivery", "Audit", "Travel", "Insurance", audit=second))
                self.assertTrue(result.report["unplaced"] or result.report["collisions"])

    def test_a_short_clause_moved_to_two_places_is_a_clash(self):
        terms = ["Time is of the essence.", "Prices include VAT.", "Title passes on completion.", "Delivery is free."]
        for cap in ("Liability is capped at GBP 500.", "Prepay."):
            with self.subTest(cap):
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
        current = put(schedule(), D, current)
        result = merge(schedule(), schedule("GBP 500"), current=current)
        self.assertTrue(result.report["unplaced"] or result.report["collisions"])
        # A clause added to a cell of that row goes out with it too.
        copy = xml(schedule())
        cell = next(copy.iter(W + "tc")).getnext()
        etree.SubElement(etree.SubElement(etree.SubElement(cell, W + "p"), W + "r"), W + "t").text = "Plus expenses"
        result = merge(schedule(), put(schedule(), D, copy), current=current)
        self.assertEqual([u["snippet"] for u in result.report["unplaced"]], ["Plus expenses"])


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

    def test_a_reply_in_a_third_copy_goes_to_the_question_it_answers(self):
        from foldin import MergeInput, combine
        from foldin.reading import read_docx

        for first in (0, 1):
            with self.subTest(first_copy_on=first):
                copies = [timing(on=first), timing(on=0), timing(on=0, reply=True)]
                result = combine(("now", timing()), [MergeInput(f"{k}.docx", data, name) for k, (name, data) in
                                                     enumerate(zip(("Anne", "Ben", "Cara"), copies))], {}, when="2026-12-01T09:00:00Z")
                view = read_docx(result.docx)
                texts = {p.key: p.text for s in view.stories.values() for p in s.paras}
                by_id = {c.id: c for c in view.comments}
                reply = next(c for c in view.comments if c.parent_id is not None)
                parent = by_id[reply.parent_id]
                self.assertEqual(texts[parent.para_key][parent.start:parent.end], "30")

    def test_a_comment_on_some_of_the_new_words_selects_those(self):
        from foldin import MergeInput, combine
        from tests.fixtures import C, Comment, T

        def deliver(on=None, cell=False):
            words = ["all ", "available ", "blue "]
            parts = ["The seller must deliver ", *(C(1, w) if k == on else w for k, w in enumerate(words) if on is not None), "stock today."]
            comments = [Comment(1, "James", "Define this.")] if on is not None else []
            return docx(P("Terms."), T([[P(*parts)]]) if cell else P(*parts), comments=comments)

        for cell in (False, True):
            with self.subTest(cell=cell):
                self.assertEqual(comment_rows(merge(deliver(cell=cell), deliver(1, cell))), [("Define this.", "available ", False)])
                self.assertEqual(comment_rows(several(deliver(cell=cell), deliver(1, cell), deliver(2, cell))),
                                 [("Define this.", "available ", False), ("Define this.", "blue ", False)])
                again = combine(("now", deliver(1, cell)), [MergeInput("anne.docx", deliver(1, cell), "Anne", "old")], {"old": deliver(cell=cell)},
                                when="2026-12-01T09:00:00Z")
                self.assertEqual(comment_rows(again), [("Define this.", "available ", False)])


class Styles(unittest.TestCase):
    def test_a_new_clause_in_a_style_the_current_version_lacks_is_reported(self):
        from tests.test_carry import run
        from tests.test_fourth_review import xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        copy = docx(P("Terms."), P(run("Additional charges apply.", '<w:rStyle w:val="ProminentTerm"/>')))
        result = merge(docx(P("Terms.")), copy)
        self.assertEqual([s.get(W + "val") for s in xml(result.docx).iter(W + "rStyle")], [])
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Formatting change by Anne"])

    def test_a_missing_paragraph_style_is_reported_once(self):
        copy = docx(P("Terms."), P("Additional charges apply.", style="InvoiceTitle"))
        result = merge(docx(P("Terms.")), copy)
        self.assertEqual([u.get("detail") for u in result.report["unplaced"]], ['the current version has no style "InvoiceTitle"'])


class Report(unittest.TestCase):
    def test_the_report_counts_new_comments(self):
        result = several(timing(), timing(on=0, reply=True))
        self.assertEqual(result.report["inputs"][0]["comments_added"], 2)


class Sheets(unittest.TestCase):
    def test_an_edit_to_a_removed_sheet_is_never_put_on_another(self):
        from foldin import MergeInput, combine

        def sheets(names, edit=None, heading_first=True):
            parts = []
            for name in names:
                branch, fee = "Branch: " + name, "Payment within " + ("60" if edit == name else "30") + " days."
                parts += ["Rate sheet", *([branch, fee] if heading_first else [fee, branch]), "Tax included.", "End of rate sheet."]
            return docx(P("Rates."), *map(P, parts), P("End."))

        for first in (True, False):
            for target in ("York", "Bath", "Leeds"):
                with self.subTest(heading_first=first, edited=target):
                    result = combine(("now", sheets(["York", "Leeds"], heading_first=first)),
                                     [MergeInput("anne.docx", sheets(["York", "Bath", "Leeds"], target, first), "Anne", "old")],
                                     {"old": sheets(["York", "Bath", "Leeds"], heading_first=first)}, when="2026-12-01T09:00:00Z")
                    applied = accepted(result) == accepted(merge(sheets(["York", "Leeds"], heading_first=first),
                                                                 sheets(["York", "Leeds"], target, first)))
                    left = accepted(result) == accepted(merge(sheets(["York", "Leeds"], heading_first=first), sheets(["York", "Leeds"], heading_first=first)))
                    reported = bool(result.report["unplaced"])
                    # Put on the right sheet, or left out and reported: never put on another sheet.
                    self.assertTrue(applied and target != "Bath" or left and reported, (accepted(result), result.report["unplaced"]))


class Speed(unittest.TestCase):
    def test_choosing_the_base_of_a_long_table_is_quick(self):
        import time

        from foldin import MergeInput, combine
        from tests.fixtures import T

        def schedule(word, price):
            return docx(P("Price schedule."), T([[f"{word} {n}", price] for n in range(700)]), P("End."))

        for base, copy in [(schedule("Depot", "GBP 100"), schedule("Store", "GBP 100")), (schedule("Depot", "GBP 100"), schedule("Depot", "GBP 105"))]:
            start = time.monotonic()
            result = combine(("now", base), [MergeInput("anne.docx", copy, "Anne")], {}, when="2026-12-01T09:00:00Z")
            self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(result.report["inputs"][0]["status"], "clean")
