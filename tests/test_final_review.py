"""Cases the final full review found."""
import unittest

from tests.fixtures import Del, Ins, P, docx
from tests.test_fifth_review import accepted, reject
from tests.test_fourth_review import merge

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def paragraph(*parts):
    return docx(P(*parts))


class BaseChoice(unittest.TestCase):
    def test_day_and_night_rates_swapped_since_tell_a_long_tariff_apart(self):
        from foldin import MergeInput, combine

        def tariff(day, night, notice):
            line = " ".join(f"Station {n}. Day shift GBP {day} per hour. Night shift GBP {night} per hour." for n in range(1, 36))
            return docx(P("Schedule 1. Guard charges"), P(line), P(f"Give {notice} days of notice."))

        result = combine(("now", tariff(80, 40, 30)), [MergeInput("anne.docx", tariff(40, 80, 45), "Anne")], {"old": tariff(40, 80, 30)},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_copy_is_matched_to_the_version_with_its_currency(self):
        from foldin import MergeInput, combine

        def terms(sign, days):
            return docx(P(f"Fee: {sign}350."), P(f"Pay within {days} days."))

        result = combine(("now", terms("£", 30)), [MergeInput("anne.docx", terms("$", 45), "Anne")], {"old": terms("$", 30)},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")
        self.assertIn("Fee: £350.", accepted(result))

    def test_a_long_tariff_is_matched_to_the_version_with_its_rates_in_order(self):
        from foldin import MergeInput, combine

        def tariff(split, swap, days):
            day, night = (80, 40) if swap else (40, 80)
            parts = [f"Day rate {day}", f"Night rate {night}", "No tax."] * 70 if split else \
                [" ".join(f"Depot {i} day {day} night {night}." for i in range(75))]
            return docx(*map(P, [*parts, f"Give {days} days of notice."]))

        for split in (False, True):
            with self.subTest(split=split):
                result = combine(("now", tariff(split, True, 30)), [MergeInput("anne.docx", tariff(split, False, 45), "Anne")],
                                 {"old": tariff(split, False, 30)}, when="2026-12-01T09:00:00Z")
                self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_many_lines_each_with_rates_in_another_order_are_told_apart(self):
        from foldin import MergeInput, combine

        def rates(day, night, days):
            return docx(*(P(f"Site {i}. Day rate GBP {day} per hour. Night rate GBP {night} per hour.") for i in range(1, 41)),
                        P("Service of notices"), P(f"Notice must be given within {days} days."))

        result = combine(("now", rates(80, 40, 30)), [MergeInput("anne.docx", rates(40, 80, 45), "Anne")], {"old": rates(40, 80, 30)},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_copy_of_a_version_with_its_changes_accepted_is_matched_to_it(self):
        from foldin import MergeInput, combine
        from tests.fixtures import Ins

        schedules = [f"Schedule {n}. The contractor shall retain payroll records for site {n} until expiry." for n in range(1, 9)]
        sent = docx(P("The buyer shall pay each invoice within 30 days."), *(P(Ins(t, "Lee")) for t in schedules))
        returned = docx(P("The buyer shall pay each invoice within 45 days."), *map(P, schedules))
        result = combine(("v1", sent), [MergeInput("anne.docx", returned, "Anne")], {}, when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")

    def test_a_copy_that_only_adds_a_long_schedule_is_a_copy(self):
        from foldin import MergeInput, combine
        from tests.fixtures import T

        terms = [P("Annual premiums are payable on the first business day of each quarter."), P("The insurance schedule forms part of this agreement."),
                 P("Supply agreement between Cedar Works and Amber Trading.")]
        schedule = T([[f"Depot {i}", "Flood cover", f"GBP {5000 + 100 * i}"] for i in range(20)])
        result = combine(("v1", docx(*terms)), [MergeInput("anne.docx", docx(*terms, P("Schedule A. Insurance"), schedule), "Anne")], {},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")

    def test_versions_whose_header_files_are_numbered_afresh_are_told_apart(self):
        from foldin import MergeInput, combine

        def sections(refs, days=30, swap=False):
            import io
            from zipfile import ZipFile

            data = three_sections(refs)
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            parts["word/document.xml"] = parts["word/document.xml"].replace(b"Ter", b"Notice is due in " + str(days).encode() + b" days. Ter")
            if swap:  # the same headers, in each other's files
                parts["word/header1.xml"], parts["word/header2.xml"] = parts["word/header2.xml"], parts["word/header1.xml"]
                rels = parts["word/_rels/document.xml.rels"]
                parts["word/_rels/document.xml.rels"] = rels.replace(b'Target="header1.xml"', b"@").replace(b'Target="header2.xml"', b'Target="header1.xml"').replace(b"@", b'Target="header2.xml"')
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        old, now = sections(["A", "B", None]), sections(["B", "A", None])
        result = combine(("now", now), [MergeInput("anne.docx", sections(["A", "B", None], 45, swap=True), "Anne")], {"old": old},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_copy_that_takes_out_a_long_schedule_is_a_copy(self):
        from foldin import MergeInput, combine
        from tests.fixtures import T

        terms = [P("Annual premiums are payable on the first business day of each quarter."), P("The insurance schedule forms part of this agreement."),
                 P("Supply agreement between Cedar Works and Amber Trading.")]
        schedule = T([[f"Depot {i}", "Flood cover", f"GBP {5000 + 100 * i}"] for i in range(20)])
        result = combine(("v1", docx(*terms, P("Schedule A. Insurance"), schedule)), [MergeInput("anne.docx", docx(*terms), "Anne")], {},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")

    def test_a_clause_split_in_two_since_tells_the_versions_apart(self):
        from foldin import MergeInput, combine

        clause, notice = "Seller shall pay the premium. Buyer shall insure the premises.", "Notice must be given within {} days."
        old, now = docx(P(clause), P(notice.format(30))), docx(*(P(c) for c in clause.replace(". ", ".|").split("|")), P(notice.format(30)))
        result = combine(("now", now), [MergeInput("anne.docx", docx(P(clause), P(notice.format(45))), "Anne")], {"old": old},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_row_added_with_tracking_is_left_out_of_the_match(self):
        from lxml import etree

        from foldin import MergeInput, combine
        from tests.fixtures import T
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        def fees(rows, tracked=None):
            data = docx(P("Fees."), T([[name, fee] for name, fee in rows]), P("End."))
            if tracked is None:
                return data
            root = xml(data)
            row = list(root.iter(W + "tr"))[tracked]
            properties = etree.Element(W + "trPr")
            row.insert(0, properties)
            etree.SubElement(properties, W + "ins", {W + "id": "18", W + "author": "Ben", W + "date": "2026-11-01T00:00:00Z"})
            return put(data, D, root)

        names = ["Audit", "Fuel surcharge for Sunday collections", "Storage", "Handling", "Shipping", "Insurance"]
        old = fees([(n, "GBP 100") for n in names if n != names[1]])
        now = fees([(n, "GBP 750" if n == "Insurance" else "GBP 100") for n in names])
        copy = fees([(n, "GBP 100") for n in names], tracked=1)
        result = combine(("now", now), [MergeInput("ben.docx", copy, "Ben")], {"old": old}, when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_note_the_copy_added_with_tracking_is_left_out_of_the_match(self):
        from foldin import MergeInput, combine

        duty = "All applicable {} duties are excluded from the quoted warehouse charges."
        old = docx(P("Warehouse charges fall due within 30 days."))
        now = noted(P("Warehouse charges", " fall due within 60 days."), notes=[duty.format("export")], after="Warehouse charges")
        copy = noted(P("Warehouse charges", " fall due within 30 days."), notes=[duty.format("import")], after="Warehouse charges")
        copy = tracked_note(copy, "Anne")
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_short_version_kept_whole_with_rows_added_is_a_copy(self):
        from foldin import MergeInput, combine
        from tests.fixtures import T

        terms = [P("Schedule C. Storage rates"), P("Each warehouse shall invoice the supplier monthly in arrears.")]
        copy = docx(*terms, T([[f"Depot {i}", f"GBP {500 + 25 * i}"] for i in range(12)]))
        result = combine(("v1", docx(*terms)), [MergeInput("anne.docx", copy, "Anne")], {}, when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")

    def test_a_short_note_sharing_only_punctuation_is_no_copy(self):
        from foldin import MergeError
        with self.assertRaises(MergeError) as caught:
            several(docx(P("Owner: Cedar.")), docx(P("Deadline: Tuesday.")))
        self.assertEqual(caught.exception.code, "not_a_copy")

    def test_a_short_schedule_with_new_figures_is_still_a_copy(self):
        for old, new in [("Fee: £500 + £300.", "Fee: £550 + £350."), ("Date: 12/04/2030", "Date: 15/08/2031"), ("Limit: €750 + €450.", "Limit: €800 + €550.")]:
            with self.subTest(old):
                self.assertEqual(accepted(several(docx(P(old)), docx(P(new)))), [new])


class TrackedInCopy(unittest.TestCase):
    def test_two_people_striking_out_one_sentence_each_of_a_clause_are_each_credited(self):
        from tests.fixtures import Del

        base = docx(P("Rates."), P("The buyer insures stock. The seller insures equipment."), P("End."))
        from lxml import etree

        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        copy = docx(P("Rates."), P(Del("The buyer insures stock. ", "Ben"), Del("The seller insures equipment.", "Cara")), P("End."))
        root = xml(copy)
        clause = list(root.iter(W + "p"))[1]
        properties = clause.find(W + "pPr")
        if properties is None:
            properties = etree.Element(W + "pPr")
            clause.insert(0, properties)
        etree.SubElement(etree.SubElement(properties, W + "rPr"), W + "del", {W + "id": "88", W + "author": "Cara"})  # its mark too
        result = merge(base, put(copy, D, root))
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(" ".join(reject_marks(result.docx, "Cara")).split(), "Rates. The seller insures equipment. End.".split())
        self.assertEqual(" ".join(reject(result.docx, "Ben")).split(), "Rates. The buyer insures stock. End.".split())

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

    def test_several_peoples_tracked_characters_in_one_figure_stay_theirs(self):
        cases = [  # (pieces: text, or (kind, text, who)), what rejecting each person gives
            (["5", ("del", "0", "Ben"), ("ins", "6", "Ben"), "0"], {"Ben": "500", "Cara": "560"}),
            ([("ins", "1", "Ben"), "500", ("ins", "0", "Cara")], {"Ben": "5000", "Cara": "1500"}),
            (["50", ("del", "0", "Ben"), ("ins", "5", "Cara")], {"Ben": "5005", "Cara": "50"}),
            ([("del", "5", "Ben"), ("ins", "8", "Ben"), ("del", "00", "Cara"), ("ins", "25", "Cara")], {"Ben": "525", "Cara": "800"}),
            ([("del", "GBP ", "Ben"), ("ins", "EUR ", "Ben"), ("del", "500", "Cara"), ("ins", "900", "Cara")], {"Ben": "GBP 900", "Cara": "EUR 500"}),
        ]
        for pieces, rejected in cases:
            parts = [p if isinstance(p, str) else (Ins if p[0] == "ins" else Del)(p[1], p[2]) for p in pieces]
            old = "".join(p if isinstance(p, str) else p[1] for p in pieces if isinstance(p, str) or p[0] == "del")
            new = "".join(p if isinstance(p, str) else p[1] for p in pieces if isinstance(p, str) or p[0] == "ins")
            with self.subTest(new):
                lead = "The cap is " if old.startswith("GBP") else "The cap is GBP "
                result = merge(paragraph(f"{lead}{old} per contract."), paragraph(lead, *parts, " per contract."))
                self.assertEqual(reject(result.docx, "Anne"), [f"{lead}{new} per contract."])
                for who, figure in rejected.items():
                    self.assertEqual(reject(result.docx, who), [f"{lead}{figure} per contract."])

    def test_a_deletion_beside_an_insertion_the_base_has_pending_is_the_copys(self):
        current = paragraph("The policy covers ", Ins("accidental ", "Ben"), "flood damage.")
        copy = paragraph("The policy covers ", Ins("accidental ", "Ben"), "damage.")
        result = merge(current, copy)
        self.assertEqual(reject(result.docx, "Anne"), ["The policy covers accidental flood damage."])
        self.assertEqual(reject(result.docx, "Ben"), ["The policy covers damage."])

    def test_a_deletion_beside_a_deletion_the_base_has_pending_is_the_copys(self):
        current = paragraph("The policy covers ", Del("accidental ", "Ben"), "flood damage.")
        for tail, kept in (("damage.", "accidental damage."), ("storm damage.", "accidental storm damage.")):
            with self.subTest(tail):
                result = merge(current, paragraph("The policy covers ", Del("accidental ", "Ben"), tail))
                self.assertEqual(reject(result.docx, "Ben"), [f"The policy covers {kept}"])
                self.assertEqual(reject(result.docx, "Anne"), ["The policy covers flood damage."])

    def test_a_figure_the_copy_rewrote_untracked_beside_a_tracked_digit_is_the_copys(self):
        left, right = "The supplier's aggregate liability is GBP ", " per claim."
        result = merge(paragraph(left + "500" + right), paragraph(left + "600", Ins("0", "Ben"), right))
        self.assertEqual(reject(result.docx, "Ben"), [left + "600" + right])
        self.assertEqual(reject(result.docx, "Anne"), [left + "5000" + right])

    def test_a_clause_one_person_struck_and_another_closed_up_reads_as_the_copy_without_either(self):
        from tests.test_third_review import gone, para

        lines = ["Schedule for Lake", "The minimum charge is GBP 750.", "Lake invoices."]
        from lxml import etree

        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        base = docx(*map(P, lines))
        root = xml(base)
        old = list(root.iter(W + "p"))[1]
        new = etree.fromstring(f'<w:body xmlns:w="{W[1:-1]}">{para(gone(lines[1], "Cara"), mark="del", who="Ben")}</w:body>')[0]
        old.getparent().replace(old, new)
        copy = put(base, D, root)
        result = merge(base, copy)
        for who in ("Cara", "Ben"):  # the words are Cara's to take out, and the paragraph mark Ben's
            self.assertEqual(reject_marks(result.docx, who), reject_marks(copy, who))

    def test_words_three_people_added_at_one_point_keep_their_order(self):
        from foldin import MergeInput, combine

        clause = "The supplier shall maintain insurance throughout the term."
        copy = paragraph("The supplier shall maintain ", Ins("adequate ", "Ben"), Ins("worldwide ", "Cara"), Ins("product ", "Ben"),
                         "insurance throughout the term.")
        for now, older in ((paragraph(clause), {}), (docx(P(clause), P("No subcontractor may collect data.")), {"old": paragraph(clause)})):
            with self.subTest(older=bool(older)):
                result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], older, when="2026-12-01T09:00:00Z")
                self.assertEqual(reject(result.docx, "Nobody")[0], "The supplier shall maintain adequate worldwide product insurance throughout the term.")
                self.assertEqual(reject(result.docx, "Ben")[0], "The supplier shall maintain worldwide insurance throughout the term.")

    def test_alike_clauses_struck_by_two_people_stay_each_ones(self):
        import io
        import re
        from zipfile import ZipFile

        from tests.test_third_review import struck

        lines = ["Schedule for Lake", "The minimum charge is GBP 750.", "Lake invoices.", "Schedule for Fen", "The minimum charge is GBP 750.", "Fen invoices."]
        base = docx(*map(P, lines))
        with ZipFile(io.BytesIO(base)) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        body = parts["word/document.xml"].decode()
        paras = re.findall(r"<w:p>.*?</w:p>", body, flags=re.S)
        for at, who in ((1, "Ben"), (4, "Cara")):
            head, _, tail = body.partition(paras[at]) if at == 1 else body.rpartition(paras[at])
            body = head + struck(lines[at], who) + tail
        parts["word/document.xml"] = body.encode()
        out = io.BytesIO()
        with ZipFile(out, "w") as z:
            for name, raw in parts.items():
                z.writestr(name, raw)
        result = merge(base, out.getvalue())

        self.assertEqual(reject_marks(result.docx, "Ben"), [line for n, line in enumerate(lines) if n != 4])
        self.assertEqual(reject_marks(result.docx, "Cara"), [line for n, line in enumerate(lines) if n != 1])

    def test_tracked_characters_go_where_the_tracking_puts_them(self):
        for before, added, after in [("", "pre", "paid"), ("45", "5", "0"), ("7", "78", "75")]:
            with self.subTest(before + "[" + added + "]" + after):
                without, both = f"Amount {before}{after} due.", f"Amount {before}{added}{after} due."
                result = merge(paragraph(without), paragraph(f"Amount {before}", Ins(added, "Ben"), f"{after} due."))
                self.assertEqual((reject(result.docx, "Ben"), reject(result.docx, "Anne")), ([without], [both]))
                result = merge(paragraph(both), paragraph(f"Amount {before}", Del(added, "Ben"), f"{after} due."))
                self.assertEqual((reject(result.docx, "Ben"), reject(result.docx, "Anne")), ([both], [without]))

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


def three_sections(refs):
    """Three sections, each showing the header in ``refs`` ("A", "B" or None for the one before)."""
    import io
    from zipfile import ZipFile

    data = docx(P("Terms."), P("Schedule A."), P("Schedule B."), header="Private draft")
    with ZipFile(io.BytesIO(data)) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    import re

    texts = iter([b"Public extract"])  # the fixture splits words into runs: the first holds the words, the rest none
    parts["word/header2.xml"] = re.sub(rb"(<w:t[^>]*>)[^<]*(</w:t>)", lambda m: m[1] + next(texts, b"") + m[2], parts["word/header1.xml"])
    parts["word/_rels/document.xml.rels"] = parts["word/_rels/document.xml.rels"].replace(b"</Relationships>",
        b'<Relationship Id="rIdHeader2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header2.xml"/></Relationships>')
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
        b"</Types>", b'<Override PartName="/word/header2.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')

    def section(ref):
        own = f'<w:headerReference w:type="default" r:id="rIdHeader{1 if ref == "A" else 2}"/>' if ref else ""
        return f"<w:sectPr>{own}</w:sectPr>".encode()

    body = parts["word/document.xml"]
    body = body.replace(b'<w:sectPr><w:headerReference w:type="default" r:id="rIdHeader1"/></w:sectPr>', section(refs[2]))
    pieces = body.split(b"<w:p>")  # the three paragraphs follow the first piece
    for n, ref in ((1, refs[0]), (2, refs[1])):
        pieces[n] = b"<w:pPr>" + section(ref) + b"</w:pPr>" + pieces[n]
    body = b"<w:p>".join(pieces)
    parts["word/document.xml"] = body
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        for name, raw in parts.items():
            z.writestr(name, raw)
    return out.getvalue()


def rewritten(data, part, old, new):
    """The document with ``old`` words in ``part`` read ``new``."""
    import io
    from zipfile import ZipFile

    with ZipFile(io.BytesIO(data)) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    assert old.encode() in parts[part]
    parts[part] = parts[part].replace(old.encode(), new.encode())
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        for name, raw in parts.items():
            z.writestr(name, raw)
    return out.getvalue()


class Sections(unittest.TestCase):
    def test_a_header_follows_its_section_where_the_sections_were_swapped(self):
        import io
        from zipfile import ZipFile

        from foldin import MergeInput, combine

        old, now = three_sections(("A", "B", None)), three_sections(("B", "A", None))  # the two sections' headers swapped since
        copy = rewritten(old, "word/header2.xml", "Public extract", "Public summary")
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne", "old")], {"old": old}, when="2026-12-01T09:00:00Z")
        with ZipFile(io.BytesIO(result.docx)) as z:
            self.assertIn(b"summary", z.read("word/header2.xml"))
            self.assertNotIn(b"summary", z.read("word/header1.xml"))

    def test_comments_and_notes_in_parts_named_otherwise_are_merged(self):
        import io
        from zipfile import ZipFile

        from tests.fixtures import C, Comment

        def renamed(data, part, name):
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            parts[f"word/{name}"] = parts.pop(f"word/{part}")
            for links in ("word/_rels/document.xml.rels", "[Content_Types].xml"):
                parts[links] = parts[links].replace(part.encode(), name.encode())
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for key, raw in parts.items():
                    z.writestr(key, raw)
            return out.getvalue()

        base = docx(P("Terms."), P("Allow 30 days."))
        commented = renamed(docx(P("Terms."), P("Allow ", C(1, "30"), " days."), comments=[Comment(1, "Lee", "Confirm timing.")]),
                            "comments.xml", "comments1.xml")
        self.assertEqual(merge(base, commented).report["inputs"][0]["comments_added"], 1)
        noted_copy = renamed(noted(P("Terms."), P("Allow 30 days."), notes=["VAT is additional."]), "footnotes.xml", "footnotes1.xml")
        self.assertEqual(merge(base, noted_copy).report["inputs"][0]["placed"], 1)

    def test_comments_and_notes_in_a_folder_or_named_from_the_package_root_are_merged(self):
        import io
        from zipfile import ZipFile

        from tests.fixtures import C, Comment

        def moved(data, part, where, target):
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            parts[where] = parts.pop(f"word/{part}")
            links = "word/_rels/document.xml.rels"
            parts[links] = parts[links].replace(f'Target="{part}"'.encode(), f'Target="{target}"'.encode())
            parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(f"/word/{part}".encode(), f"/{where}".encode())
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for key, raw in parts.items():
                    z.writestr(key, raw)
            return out.getvalue()

        base = docx(P("Terms."), P("Allow 30 days."))
        commented = docx(P("Terms."), P("Allow ", C(1, "30"), " days."), comments=[Comment(1, "Lee", "Confirm timing.")])
        noted_copy = noted(P("Terms."), P("Allow 30 days."), notes=["VAT is additional."])
        for where, target in (("word/annotations/{}", "annotations/{}"), ("word/x{}", "/word/x{}")):
            with self.subTest(target):
                copy = moved(commented, "comments.xml", where.format("comments.xml"), target.format("comments.xml"))
                self.assertEqual(merge(base, copy).report["inputs"][0]["comments_added"], 1)
                copy = moved(noted_copy, "footnotes.xml", where.format("footnotes.xml"), target.format("footnotes.xml"))
                self.assertEqual(merge(base, copy).report["inputs"][0]["placed"], 1)

    def test_a_header_in_a_part_named_otherwise_is_merged(self):
        import io
        from zipfile import ZipFile

        def named(data):
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            parts["word/headerPrivate.xml"] = parts.pop("word/header1.xml")
            for name in ("word/_rels/document.xml.rels", "[Content_Types].xml"):
                parts[name] = parts[name].replace(b"header1.xml", b"headerPrivate.xml")
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        base, copy = (named(docx(P("Terms."), header=words)) for words in ("Private schedule", "Confidential schedule"))
        result = merge(base, copy)
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        with ZipFile(io.BytesIO(result.docx)) as z:
            self.assertIn(b"Confidential", z.read("word/headerPrivate.xml"))

    def test_a_section_showing_another_header_is_reported(self):
        result = merge(three_sections(["A", "B", None]), three_sections(["A", None, "B"]))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Header or footer change by Anne"])

    def test_the_same_headers_are_no_change(self):
        result = merge(three_sections(["A", "B", None]), three_sections(["A", "B", None]))
        self.assertEqual(result.report["unplaced"], [])

    def test_a_new_first_clause_in_a_content_control_goes_inside_it(self):
        import io
        import re
        from zipfile import ZipFile

        def controlled(*lines):
            data = docx(P("Terms."), P("Optional guarantee"), *map(P, lines), P("End."))
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            body = parts["word/document.xml"].decode()
            paras = re.findall(r"<w:p>.*?</w:p>", body, flags=re.S)
            inside = "".join(paras[2:-1])
            body = body.replace(inside, f'<w:sdt><w:sdtPr><w:alias w:val="Optional guarantee"/><w:id w:val="303"/></w:sdtPr><w:sdtContent>{inside}</w:sdtContent></w:sdt>')
            parts["word/document.xml"] = body.encode()
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        result = merge(controlled("The guarantor pays on demand."), controlled("The guarantor must deposit security.", "The guarantor pays on demand."))
        from tests.test_fourth_review import xml
        control = next(xml(result.docx).iter("{*}sdtContent"))
        self.assertEqual("".join(t.text or "" for t in control.iter("{*}t")), "The guarantor must deposit security.The guarantor pays on demand.")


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


def noted(*paras, notes=(), after=None):
    """A document with ``notes`` at the end of its first paragraph, or after the words ``after`` there."""
    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    data = docx(*paras, footnotes=notes)
    if after is None:
        return data
    root = xml(data)
    first = next(root.iter(W + "p"))
    marks = [m.getparent() for m in first.iter(W + "footnoteReference")]
    text = ""
    for run in first.findall(W + "r"):
        text += "".join(t.text or "" for t in run.iter(W + "t"))
        if text == after:
            for mark in reversed(marks):
                run.addnext(mark)
            break
    return put(data, D, root)


def properties(element, name):
    """The element's own properties (``rPr``, ``trPr``), made first if it has none."""
    from lxml import etree

    found = element.find(W + name)
    if found is None:
        found = etree.Element(W + name)
        element.insert(0, found)
    return found


def reject_marks(data, who):
    """``reject``, with the person's struck paragraph marks put back too, which ``reject`` leaves."""
    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    root = xml(data)
    for mark in [m for m in root.iter(W + "del") if m.get(W + "author") == who and m.getparent().tag == W + "rPr"]:
        mark.getparent().remove(mark)
    return reject(put(data, D, root), who)


def tracked_note(data, who):
    """The document with its first footnote number added with tracking by ``who``."""
    from lxml import etree

    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    root = xml(data)
    run = next(root.iter(W + "footnoteReference")).getparent()
    mark = etree.Element(W + "ins", {W + "id": "912", W + "author": who})
    run.addprevious(mark)
    mark.append(run)
    return put(data, D, root)


class RepeatedNotes(unittest.TestCase):
    def test_a_note_put_in_among_someone_elses_new_words_is_its_own_persons(self):
        from lxml import etree

        from tests.fixtures import Ins
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        base = docx(P("The buyer pays charges."))
        copy = docx(P("The buyer pays ", Ins("storage and transit ", "Anne"), "charges."), footnotes=["Plus local taxes."])
        root = xml(copy)
        mark = next(root.iter(W + "footnoteReference")).getparent()
        inserted = next(root.iter(W + "ins"))
        words = next(inserted.iter(W + "t"))
        rest = etree.SubElement(inserted, W + "r")
        etree.SubElement(rest, W + "t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = words.text[len("storage"):]
        words.text = "storage"
        ben = etree.Element(W + "ins", {W + "id": "913", W + "author": "Ben"})
        inserted.addnext(ben)
        ben.append(mark)
        later = etree.Element(W + "ins", {W + "id": "914", W + "author": "Anne"})
        ben.addnext(later)
        later.append(rest)
        result = merge(base, put(copy, D, root))
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        owners = [m.getparent().getparent().get(W + "author") for m in xml(result.docx).iter(W + "footnoteReference")]
        self.assertEqual(owners, ["Ben"])

    def test_the_same_new_clause_with_its_two_notes_swapped_is_reported(self):
        from tests.fixtures import Ins
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        def proposed(first, second):
            data = docx(P("Terms."), P(Ins("Storage and transit are charged separately.", "X")), footnotes=[first, second])
            root = xml(data)
            clause = list(root.iter(W + "p"))[1]
            marks = [m.getparent() for m in root.iter(W + "footnoteReference")]
            for mark in marks:
                mark.getparent().remove(mark)
            inserted = next(clause.iter(W + "ins"))
            text = next(inserted.iter(W + "t"))
            from copy import deepcopy

            pieces = []
            for words in ("Storage", " and transit", " are charged separately."):
                run = deepcopy(text.getparent())
                next(run.iter(W + "t")).text = words
                pieces.append(run)
            inserted.remove(text.getparent())
            for run, mark in zip(pieces, [*marks, None]):
                inserted.append(run)
                if mark is not None:
                    inserted.append(mark)
            return put(data, D, root)

        base = docx(P("Terms."))
        tax, cap = "Plus local taxes.", "Limited to GBP 900."
        result = merge(base, proposed(tax, cap), proposed(cap, tax))
        self.assertEqual(result.report["inputs"][1]["status"], "unplaced")
        self.assertIn("place change", " ".join(u["reason"] for u in result.report["unplaced"]))

    def test_two_alike_notes_at_one_place_are_two(self):
        from tests.test_fourth_review import xml

        def count(data):
            return len(list(xml(data).iter(W + "footnoteReference")))

        base = docx(P("The seller pays costs."))
        one, two = (noted(P("The seller pays costs."), notes=["Local taxes only."] * n) for n in (1, 2))
        for first, second, kept in ((one, two, {"Anne": 2, "Ben": 1}), (two, one, {"Anne": 1, "Ben": 2})):
            with self.subTest(kept):
                result = merge(base, first, second)
                self.assertEqual(count(result.docx), 2)
                self.assertEqual({who: count(docx_rejecting(result.docx, who)) for who in ("Anne", "Ben")}, kept)

    def test_the_same_new_clause_with_its_note_on_other_words_is_reported(self):
        clause = P("Storage", " and delivery", " are charged separately.")
        base = docx(P("Payment in advance."))
        anne, ben = (noted(clause, P("Payment in advance."), notes=["Subject to the cap."], after=words) for words in ("Storage", "Storage and delivery"))
        result = merge(base, anne, ben)
        self.assertEqual([(u["reason"], u["detail"]) for u in result.report["unplaced"]], [("Footnote place change by Ben", 'after "Storage and delivery"')])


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
    return docx(P("Price schedule."), T([[name, audit if name in ("Audit", "IT") else "GBP 100"] for name in names]), P("End."))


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

    def test_three_people_two_moving_a_label_and_one_deleting_it_clash(self):
        from foldin import MergeInput, combine

        label, rest = "Deposit", ["Storage", "Delivery", "Travel", "Insurance", "Service"]
        copies = [docx(*map(P, [*rest[:2], label, *rest[2:]])), docx(*map(P, [*rest, label])), docx(*map(P, rest))]
        result = combine(("now", docx(*map(P, [label, *rest]))), [MergeInput(f"{n}.docx", c, n) for n, c in zip(("Anne", "Ben", "Cara"), copies)],
                         {}, when="2026-12-01T09:00:00Z")
        self.assertEqual(len(result.report["collisions"]), 1)

    def test_a_short_named_row_moved_and_repriced_to_two_places_is_reported(self):
        result = several(fees("IT", *self.rest), fees(*self.rest, "IT", audit="GBP 2,345.67"),
                         fees("Storage", "Delivery", "IT", "Travel", "Insurance", audit="GBP 3,456.78"))
        self.assertTrue(result.report["unplaced"] or result.report["collisions"])

    def test_one_row_deleted_by_both_and_new_rows_added_is_no_move(self):
        result = several(fees("Audit", *self.rest), fees(*self.rest, "Rent"), fees("Storage", "Delivery", "Fuel", "Travel", "Insurance"))
        self.assertEqual((result.report["unplaced"], result.report["collisions"]), ([], []))

    def test_a_short_clause_moved_to_two_places_is_a_clash(self):
        terms = ["Time is of the essence.", "Prices include VAT.", "Title passes on completion.", "Delivery is free."]
        for cap in ("Liability is capped at GBP 500.", "Prepay."):
            with self.subTest(cap):
                result = several(docx(*map(P, [cap, *terms])), docx(*map(P, [*terms, cap])), docx(*map(P, [*terms[:2], cap, *terms[2:]])))
                self.assertEqual(len(result.report["collisions"]), 1)


class PendingRowDeletion(unittest.TestCase):
    def test_a_row_the_current_version_deletes_kept_in_the_copy_is_reported(self):
        from lxml import etree

        from foldin import MergeInput, combine
        from tests.fixtures import T
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        def schedule(audit="GBP 100", struck=False):
            data = docx(P("Rates."), T([["Audit", audit], ["Storage", "GBP 100"]]), P("End."))
            if not struck:
                return data
            root = xml(data)
            properties = etree.Element(W + "trPr")
            next(root.iter(W + "tr")).insert(0, properties)
            etree.SubElement(properties, W + "del", {W + "id": "42", W + "author": "Legal", W + "date": "2026-11-01T00:00:00Z"})
            return put(data, D, root)

        for copy in (schedule(), schedule("GBP 750")):
            result = combine(("now", schedule(struck=True)), [MergeInput("anne.docx", copy, "Anne")], {}, when="2026-12-01T09:00:00Z")
            self.assertEqual(result.report["inputs"][0]["status"], "unplaced")
            self.assertIn("Row deletion undone by Anne", [u["reason"] for u in result.report["unplaced"]])

    def test_a_note_added_to_a_row_the_current_version_deletes_is_reported(self):
        from lxml import etree

        from foldin import MergeInput, combine
        from tests.fixtures import T
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

        def schedule(note=False, struck=False):
            data = docx(P("Rates."), T([["Audit", "GBP 100"], ["Storage", "GBP 100"]]), P("End."), footnotes=["Audit only."] if note else ())
            root = xml(data)
            row = next(root.iter(W + "tr"))
            if note:
                mark = next(root.iter(W + "footnoteReference")).getparent()
                list(row.iter(W + "p"))[1].append(mark)
            if struck:
                properties = etree.Element(W + "trPr")
                row.insert(0, properties)
                etree.SubElement(properties, W + "del", {W + "id": "42", W + "author": "Legal", W + "date": "2026-11-01T00:00:00Z"})
            return put(data, D, root)

        result = combine(("now", schedule(struck=True)), [MergeInput("anne.docx", schedule(note=True), "Anne", "old")], {"old": schedule()},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["status"], "unplaced")
        self.assertEqual([u["detail"] for u in result.report["unplaced"]], ["the current version deletes this row with tracking"])

    def test_a_clause_added_in_a_table_in_a_deleted_row_is_reported(self):
        from lxml import etree

        from tests.fixtures import T
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

        def schedule():
            data = docx(P("Price schedule."), T([["Transport", "Daily fee"], ["Storage", "Monthly fee"]]), P("End."))
            root = xml(data)
            cell = list(next(root.iter(W + "tr")).iter(W + "tc"))[1]
            inner = etree.fromstring(etree.tostring(next(root.iter(W + "tbl"))))
            for row in list(inner.findall(W + "tr"))[1:]:
                inner.remove(row)
            for c in list(inner.iter(W + "tc"))[1:]:
                c.getparent().remove(c)
            next(inner.iter(W + "t")).text = "Daily fee"
            old = cell.find(W + "p")
            old.addprevious(inner)
            next(old.iter(W + "t")).text = ""
            return root

        current = schedule()
        row = next(current.iter(W + "tr"))
        properties = etree.Element(W + "trPr")
        row.insert(0, properties)
        etree.SubElement(properties, W + "del", {W + "id": "42", W + "author": "Legal", W + "date": "2026-11-01T00:00:00Z"})
        copy = schedule()
        inner_cell = list(next(copy.iter(W + "tr")).iter(W + "tc"))[2]
        new = etree.SubElement(etree.SubElement(etree.SubElement(inner_cell, W + "p"), W + "r"), W + "t")
        new.text = "Plus duties"
        base = docx(P("Price schedule."), T([["Transport", "Daily fee"], ["Storage", "Monthly fee"]]), P("End."))
        result = merge(put(base, D, schedule()), put(base, D, copy), current=put(base, D, current))
        self.assertEqual([u["snippet"] for u in result.report["unplaced"]], ["Plus duties"])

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


def ranges(data):
    """Each comment's words, read from where its range starts to where it ends, across paragraphs."""
    from tests.test_fourth_review import xml

    out, open_ = {}, set()
    for node in xml(data).iter():
        name = node.tag.rpartition("}")[2]
        if name == "commentRangeStart":
            open_.add(node.get(W + "id"))
            out.setdefault(node.get(W + "id"), "")
        elif name == "commentRangeEnd":
            open_.discard(node.get(W + "id"))
        elif name == "t":
            for at in open_:
                out[at] += node.text or ""
    return sorted(out.values())


def cross_paragraph(data):
    """Make comment 1 run on to where comment 9 ends, in the next paragraph."""
    import io
    import re
    from zipfile import ZipFile

    with ZipFile(io.BytesIO(data)) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    body = parts["word/document.xml"].decode()
    body = re.sub(r'<w:commentRangeEnd w:id="1"/><w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:commentReference w:id="1"/></w:r>', "", body)
    body = body.replace('<w:commentRangeStart w:id="9"/>', "").replace('w:id="9"', 'w:id="1"')
    parts["word/document.xml"] = body.encode()
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        for name, raw in parts.items():
            z.writestr(name, raw)
    return out.getvalue()


class CommentRanges(unittest.TestCase):
    def test_a_range_across_two_clauses_keeps_both(self):
        from tests.fixtures import C, Comment

        base = docx(P("The tenant shall pay costs on demand."), P("Payment excludes VAT and duties."))
        copy = cross_paragraph(docx(P("The tenant shall pay ", C(1, "costs on demand.")), P(C(9, "Payment excludes VAT"), " and duties."),
                                    comments=[Comment(1, "Anne", "Check scope.")]))
        self.assertEqual(ranges(merge(base, copy).docx), ["costs on demand.Payment excludes VAT"])

    def test_a_comment_on_some_of_the_new_words_is_on_those(self):
        from tests.fixtures import C, Comment

        base = docx(P("The tenant shall pay reasonable costs on demand."))
        for on, words in (("expenses", ["The tenant shall pay documented ", C(1, "expenses"), " on demand."]),
                          ("documented expenses", ["The tenant shall pay ", C(1, "documented expenses"), " on demand."])):
            with self.subTest(on):
                copy = docx(P(*words), comments=[Comment(1, "Anne", "Check scope.")])
                self.assertEqual(ranges(merge(base, copy).docx), [on])

    def test_a_comment_on_words_still_pending_insertion_is_on_them(self):
        from tests.fixtures import C, Comment

        current = docx(P("The tenant shall pay ", Ins("reasonable costs", "Legal"), " on demand."))
        copy = docx(P("The tenant shall pay reasonable ", C(1, "costs"), " on demand."), comments=[Comment(1, "Anne", "Check scope.")])
        self.assertEqual(ranges(merge(current, copy).docx), ["costs"])


def clauses(end=None, extra=False):
    """Three clauses, a fourth new one with ``extra``, and Lee's comment from the first to clause ``end``."""
    from tests.fixtures import C, Comment

    words = ["Seller shall insure all stock.", "Provide annual certificates.", "Buyer bears deductibles.", *(["Notify the insurer."] if extra else [])]
    if end is None:
        return docx(*map(P, words))
    parts = [P(C(1, words[0])), *(P(C(9, w)) if n == end - 1 else P(w) for n, w in enumerate(words[1:], 1))]
    return cross_paragraph(docx(*parts, comments=[Comment(1, "Lee", "Confirm scope.")]))


class LongRanges(unittest.TestCase):
    def test_a_range_whose_last_clause_has_gone_since_ends_at_the_clause_before_it(self):
        from foldin import MergeInput, combine

        old, now = clauses(), docx(P("Seller shall insure all stock."), P("Provide annual certificates."))
        result = combine(("now", now), [MergeInput("anne.docx", clauses(3), "Anne", "old")], {"old": old}, when="2026-12-01T09:00:00Z")
        self.assertIn("Seller shall insure all stock.Provide annual certificates.", ranges(result.docx))
        self.assertIn("Comment range change by Lee", [u["reason"] for u in result.report["unplaced"]])

    def test_ranges_from_one_place_to_different_clauses_are_two_comments(self):
        self.assertEqual(ranges(merge(clauses(), clauses(2), clauses(3)).docx),
                         ["Seller shall insure all stock.Provide annual certificates.",
                          "Seller shall insure all stock.Provide annual certificates.Buyer bears deductibles."])

    def test_a_range_running_on_to_another_clause_is_reported(self):
        result = merge(clauses(2), clauses(3))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Comment anchor change by Anne"])

    def test_a_range_running_into_a_new_clause_is_reported(self):
        result = merge(clauses(), clauses(4, extra=True))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Comment range change by Anne"])
        self.assertIn("Seller shall insure all stock.Provide annual certificates.Buyer bears deductibles.", ranges(result.docx))


class RangesAmongNewWords(unittest.TestCase):
    def test_a_range_starting_and_ending_part_way_through_new_words_keeps_its_ends(self):
        from tests.fixtures import C, Comment

        base = docx(P("Seller shall insure stock."), P("Cover must be continuous."), P("Buyer must retain the policy."))
        copy = cross_paragraph(docx(P("Seller shall insure all leased ", C(1, "vehicles.")), P("Cover must be continuous."),
                                    P(C(9, "Each"), " party must retain the policy."), comments=[Comment(1, "Anne", "Confirm scope.")]))
        self.assertEqual(ranges(copy), ["vehicles.Cover must be continuous.Each"])
        self.assertEqual(ranges(merge(base, copy).docx), ["vehicles.Cover must be continuous.Each"])

    def test_a_comment_follows_its_clause_where_the_current_version_moved_it(self):
        from foldin import MergeInput, combine
        from tests.fixtures import C, Comment

        clauses = ["All charges are payable in pounds sterling.", "Each guarantor must maintain product liability insurance.",
                   "The supplier will issue monthly invoices.", "Interest accrues daily on outstanding balances."]
        old = docx(*map(P, clauses))
        now = docx(*(P(c) for c in [clauses[0], clauses[2], clauses[3], clauses[1]]))
        copy = docx(P(clauses[0]), P(C(1, clauses[1])), *(P(c) for c in clauses[2:]), comments=[Comment(1, "Anne", "Specify minimum cover.")])
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when="2026-12-01T09:00:00Z")
        self.assertEqual(ranges(result.docx), [clauses[1]])


class Comments(unittest.TestCase):
    def test_a_reply_to_a_comment_in_an_older_comments_part_is_in_its_thread(self):
        import io
        import re
        from zipfile import ZipFile

        def older(data):  # comments as a program before Word 2010 writes them: no paragraph ids, no extended part
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist() if n != "word/commentsExtended.xml"}
            parts["word/comments.xml"] = re.sub(rb' (xmlns:w1[45]|xmlns:mc|mc:Ignorable|w14:paraId)="[^"]*"', b"", parts["word/comments.xml"])
            for name in ("word/_rels/document.xml.rels", "[Content_Types].xml"):
                parts[name] = re.sub(rb"<[^<]*commentsExtended[^>]*/>", b"", parts[name])
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        result = merge(older(timing(on=0)), timing(on=0, reply=True))
        self.assertEqual(result.report["inputs"][0]["comments_added"], 1)
        with ZipFile(io.BytesIO(result.docx)) as z:
            self.assertIn(b"paraIdParent", z.read("word/commentsExtended.xml"))

    def test_a_new_thread_resolved_in_the_copy_stays_resolved(self):
        import io
        from zipfile import ZipFile

        with ZipFile(io.BytesIO(timing(on=0, reply=True))) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        parts["word/commentsExtended.xml"] = parts["word/commentsExtended.xml"].replace(b'w15:done="0"', b'w15:done="1"')
        out = io.BytesIO()
        with ZipFile(out, "w") as z:
            for name, raw in parts.items():
                z.writestr(name, raw)
        result = merge(timing(), out.getvalue())
        with ZipFile(io.BytesIO(result.docx)) as z:
            self.assertNotIn(b'w15:done="0"', z.read("word/commentsExtended.xml"))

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

    def test_the_same_comment_on_the_same_word_in_two_places_stays_on_both(self):
        from foldin import MergeInput, combine
        from tests.fixtures import C, Comment

        def terms(on=None):
            first = C(1, "signed ") if on == 0 else "signed "
            second = [C(1, "signed ") if on == 1 else "signed "] if on != "old" else []
            comments = [Comment(1, "Pat", "Required?")] if on in (0, 1) else []
            return docx(P("Terms."), P("Send ", first, "receipts and return ", *second, "orders today."), comments=comments)

        result = combine(("now", terms(0)), [MergeInput("anne.docx", terms(1), "Anne", "old")], {"old": terms("old")}, when="2026-12-01T09:00:00Z")
        self.assertEqual(comment_rows(result), [("Required?", "signed ", False)] * 2)

    def test_a_comment_on_a_word_new_twice_stays_on_the_one_chosen(self):
        from tests.fixtures import C, Comment

        def provide(on=None):
            words = ["signed", " forms and ", "signed", " paper "] if on is not None else []
            parts = [C(1, w) if k == on else w for k, w in enumerate(words)]
            return docx(P("Terms."), P("Provide ", *parts, "receipts today."), comments=[Comment(1, "Lee", "Required?")] if on is not None else [])

        from foldin.reading import read_docx
        for copies in [(provide(2),), (provide(0), provide(2))]:
            with self.subTest(len(copies)):
                view = read_docx(several(provide(), *copies).docx)
                self.assertEqual(sorted((c.start, c.end) for c in view.comments), [(8, 14), (25, 31)][2 - len(copies):])

    def test_a_reply_to_a_comment_from_an_older_program_is_a_reply(self):
        import io
        import re
        from zipfile import ZipFile

        from foldin.reading import read_docx

        with ZipFile(io.BytesIO(timing(on=0))) as z:
            parts = {n: z.read(n) for n in z.namelist() if n != "word/commentsExtended.xml"}
        parts["word/comments.xml"] = re.sub(rb' w14:paraId="[^"]*"', b"", parts["word/comments.xml"])
        parts["word/_rels/document.xml.rels"] = re.sub(rb"<Relationship [^>]*commentsExtended[^>]*/>", b"", parts["word/_rels/document.xml.rels"])
        parts["[Content_Types].xml"] = re.sub(rb"<Override [^>]*commentsExtended[^>]*/>", b"", parts["[Content_Types].xml"])
        out = io.BytesIO()
        with ZipFile(out, "w") as z:
            for name, raw in parts.items():
                z.writestr(name, raw)
        view = read_docx(merge(out.getvalue(), timing(on=0, reply=True)).docx)
        by_id = {c.id: c for c in view.comments}
        self.assertEqual([by_id[c.parent_id].text for c in view.comments if c.parent_id is not None], ["Confirm timing."])

    def test_a_reply_stays_under_the_one_of_two_alike_questions_it_answers(self):
        import io
        from zipfile import ZipFile

        from tests.fixtures import C, Comment

        def asked(reply_to=None):
            """Lee asks the same twice from "30": once on it, once on to "90". With ``reply_to``, Ben answers one."""
            comments = [Comment(1, "Lee", "Confirm timing."), Comment(3, "Lee", "Confirm timing.")]
            data = docx(P("Terms."), P("Allow ", C(1, "30"), " days for approval and ", C(3, "90"), " days."),
                        comments=comments + ([Comment(5, "Ben", "Confirmed.", parent=reply_to)] if reply_to else []))
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            body = parts["word/document.xml"].replace(b'<w:commentRangeStart w:id="3"/>', b"")
            parts["word/document.xml"] = body.replace(b'<w:commentRangeStart w:id="1"/>', b'<w:commentRangeStart w:id="3"/><w:commentRangeStart w:id="1"/>')
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        def answered(data):  # the words of the question Ben's reply is under
            from foldin import _read

            view = _read(data, "x")
            reply = next(c for c in view.comments if c.author == "Ben")
            parent = next(c for c in view.comments if c.id == reply.parent_id)
            para = next(p for p in view.stories["body"].paras if p.key == parent.para_key)
            return para.text[parent.start:parent.end]

        for question, words in ((3, "30 days for approval and 90"), (1, "30")):
            with self.subTest(words):
                copy = asked(question)
                self.assertEqual(answered(copy), words)
                self.assertEqual(answered(merge(asked(), copy).docx), words)

    def test_a_reply_to_a_question_removed_since_is_reported(self):
        from foldin import MergeInput, combine
        from tests.fixtures import C, Comment

        def asked(on=(1, 3), reply=False):
            comments = [Comment(n, "Lee", "Confirm timing.") for n in on] + ([Comment(5, "Ben", "Confirmed.", parent=1)] if reply else [])
            return docx(P("Terms."), P("Allow ", C(1, "30") if 1 in on else "30", " days for approval and ", C(3, "90") if 3 in on else "90", " days."),
                        comments=comments)

        result = combine(("now", asked((3,), False)), [MergeInput("ben.docx", asked((1, 3), True), "Ben", "old")], {"old": asked((1, 3), False)},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual([(u["reason"], u["detail"]) for u in result.report["unplaced"]], [("Reply by Ben", "the comment it answers was removed since")])

    def test_the_same_reply_to_two_questions_is_two_replies(self):
        from foldin import MergeInput, combine
        from foldin.reading import read_docx
        from tests.fixtures import C, Comment

        def asked(answered=()):
            comments = [Comment(1, "Lee", "Confirm timing."), Comment(3, "Lee", "Confirm calendar days.")]
            comments += [Comment(10 + q, "Ben", "Confirmed.", parent=q) for q in answered]
            import io
            from zipfile import ZipFile

            data = docx(P("Terms."), P("Allow ", C(1, "30"), " days for approval."), comments=comments)
            with ZipFile(io.BytesIO(data)) as z:
                parts = {n: z.read(n) for n in z.namelist()}
            body = parts["word/document.xml"]  # both questions on the same words, and a reply on its question's, as Word does
            for n in [3, *(10 + q for q in answered)]:
                body = body.replace(b'<w:commentRangeStart w:id="1"/>', f'<w:commentRangeStart w:id="1"/><w:commentRangeStart w:id="{n}"/>'.encode())
                body = body.replace(b'<w:commentRangeEnd w:id="1"/>', f'<w:commentRangeEnd w:id="1"/><w:commentRangeEnd w:id="{n}"/><w:r><w:commentReference w:id="{n}"/></w:r>'.encode())
            parts["word/document.xml"] = body
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                for name, raw in parts.items():
                    z.writestr(name, raw)
            return out.getvalue()

        result = combine(("now", asked([1])), [MergeInput("ben.docx", asked([3]), "Ben", "old")], {"old": asked()}, when="2026-12-01T09:00:00Z")
        view = read_docx(result.docx)
        by_id = {c.id: c for c in view.comments}
        self.assertEqual(sorted(by_id[c.parent_id].text for c in view.comments if c.parent_id is not None), ["Confirm calendar days.", "Confirm timing."])

    def test_a_reply_goes_to_the_question_the_current_version_has_where_it_is(self):
        from foldin import MergeInput, combine
        from foldin.reading import read_docx

        copies = [timing(on=1), timing(on=0), timing(on=0, reply=True)]
        result = combine(("now", timing(on=0)), [MergeInput(f"{k}.docx", data, name, "old") for k, (name, data) in
                                                  enumerate(zip(("Anne", "Ben", "Cara"), copies))], {"old": timing()}, when="2026-12-01T09:00:00Z")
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
    def test_a_removed_schedule_table_keeps_its_changes_off_a_like_one(self):
        from foldin import MergeInput, combine
        from tests.fixtures import C, Comment, T

        def schedules(names, change=None):
            parts = []
            for name in names:
                fee = "GBP 750" if name == "Bath" and change == "rate" else "GBP 500"
                parts += [P(f"Schedule for {name}"), T([["Service", "Fee"], ["Storage", C(1, fee) if name == "Bath" and change == "comment" else fee]])]
            return docx(P("Rates."), *parts, P("End."), comments=[Comment(1, "Lee", "Check the Bath tariff.")] if change == "comment" else [])

        three, two = ["York", "Bath", "Leeds"], ["York", "Leeds"]
        for change in ("rate", "comment"):
            with self.subTest(change):
                result = combine(("now", schedules(two)), [MergeInput("anne.docx", schedules(three, change), "Anne", "old")],
                                 {"old": schedules(three)}, when="2026-12-01T09:00:00Z")
                self.assertEqual(accepted(result), accepted(merge(schedules(two), schedules(two))))
                self.assertEqual(comment_rows(result)[1:], [])
                self.assertTrue(result.report["unplaced"])

    def test_a_removed_sheet_keeps_its_edit_and_comment_off_the_others(self):
        from foldin import MergeInput, combine
        from tests.fixtures import C, Comment

        def sheets(names, change=None):
            parts = []
            for name in names:
                term = "60" if name == "Bath" and change == "edit" else "30"
                payment = P("Payment within ", C(1, term) if name == "Bath" and change == "comment" else term, " days.")
                parts += [P("Rate sheet"), payment, P("Branch: " + name), P("Tax included."), P("End of rate sheet.")]
            comments = [Comment(1, "James", "Confirm Bath terms.")] if change == "comment" else []
            return docx(P("Rates."), *parts, P("End."), comments=comments)

        three = ["York", "Bath", "Leeds"]
        for now in (["York", "Leeds"], ["York", "Leeds", "Dover"]):
            for change in ("edit", "comment"):
                with self.subTest(now=now, change=change):
                    result = combine(("now", sheets(now)), [MergeInput("anne.docx", sheets(three, change), "Anne", "old")],
                                     {"old": sheets(three)}, when="2026-12-01T09:00:00Z")
                    self.assertEqual(accepted(result), accepted(merge(sheets(now), sheets(now))))
                    self.assertEqual(len(result.report["unplaced"]), 1)
                    self.assertEqual(comment_rows(result)[1:], [])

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
    def test_long_clauses_renamed_with_one_more_take_about_as_long_as_without_it(self):
        import time

        from foldin import MergeInput, combine

        def covenants(n, who):
            clause = (f"The {who} must record the units held at each site in District {{}} every Friday and deliver a signed inventory "
                      "to the Authority by noon on the following Monday. " * 6)
            return docx(P("Schedule B. Operating covenants."), *(P(clause.replace("{}", str(i))) for i in range(1, n + 1)), P("End."))

        took = []
        for extra in (0, 1):  # timed against the same change without the extra clause: machines differ in speed
            began = time.perf_counter()
            result = combine(("now", covenants(49, "Contractor")), [MergeInput("anne.docx", covenants(49 + extra, "Operator"), "Anne")], {},
                             when="2026-12-01T09:00:00Z")
            took.append(time.perf_counter() - began)
            self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertLess(took[1], 4 * took[0] + 0.5)

    def test_a_long_list_of_serial_numbers_renumbered_with_one_more_is_quick(self):
        import time

        from foldin import MergeInput, combine
        from tests.fixtures import T

        def assets(prefix, extra=0):
            rows = [["Generator serial numbers"], *([f"{prefix}{314159 + i:07}"] for i in range(1600 + extra)), ["Compressor serial numbers"],
                    *([f"CM{314159 + i:07}"] for i in range(1600))]
            return docx(P("Schedule 2. Equipment."), T(rows), P("End."))

        took = []
        for extra in (0, 1):  # timed against the same change without the extra row: machines differ in speed
            began = time.perf_counter()
            result = combine(("now", assets("GEN")), [MergeInput("anne.docx", assets("GN", extra), "Anne")], {}, when="2026-12-01T09:00:00Z")
            took.append(time.perf_counter() - began)
            self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertLess(took[1], 4 * took[0] + 0.5)

    def test_a_long_table_with_one_label_on_every_other_row_is_quick(self):
        import time

        from foldin import MergeInput, combine
        from tests.fixtures import T

        def charges(fee, added=None):
            rows = [row for i in range(800) for row in ([f"Site {i} storage", f"GBP {fee}"], ["Handling", "GBP 50"])]
            if added is not None:
                rows.insert(added, ["Annual review", "GBP 50"])
            return docx(P("Charges."), T(rows), P("End."))

        for added in (None, 800, 1600):
            with self.subTest(added=added):
                began = time.perf_counter()
                result = combine(("now", charges(100)), [MergeInput("anne.docx", charges(105, added), "Anne")], {}, when="2026-12-01T09:00:00Z")
                self.assertEqual(result.report["inputs"][0]["status"], "clean")
                self.assertLess(time.perf_counter() - began, 5)

    def test_a_long_table_of_one_fee_repriced_is_still_a_copy(self):
        from foldin import MergeInput, combine
        from tests.fixtures import T

        def fees(amount):
            return docx(P("Fees."), T([[f"GBP {amount} monthly"] for _ in range(650)]), P("End."))

        result = combine(("now", fees(100)), [MergeInput("anne.docx", fees(105), "Anne")], {}, when="2026-12-01T09:00:00Z")
        self.assertEqual(result.report["inputs"][0]["status"], "clean")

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


def rebates(intro=False, sealing=False, struck=False):
    """A schedule whose second cell begins with a table of services, with a line after it."""
    from lxml import etree

    from tests.fixtures import T
    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    data = docx(P("Rebates."), T([["Warehouse", "No Sunday service."], ["Transit", "GBP 50 per day"]]), P("End."))
    services = xml(docx(T([["Packing", "GBP 90"], *([["Sealing", "GBP 25"]] if sealing else [])])))
    root = xml(data)
    row = next(root.iter(W + "tr"))
    cell = list(row.iter(W + "tc"))[1]
    last = cell.find(W + "p")
    last.addprevious(next(services.iter(W + "tbl")))
    if intro:
        line = next(xml(docx(P("Warehouse rebates are capped at GBP 500."))).iter(W + "p"))
        cell.find(W + "tbl").addprevious(line)
    if struck:
        properties = etree.Element(W + "trPr")
        row.insert(0, properties)
        etree.SubElement(properties, W + "del", {W + "id": "42", W + "author": "Legal", W + "date": "2026-11-01T00:00:00Z"})
    return put(data, D, root)


class NestedTables(unittest.TestCase):
    def test_an_edit_in_a_group_of_alike_rows_taken_out_since_is_reported(self):
        from foldin import MergeInput, combine
        from tests.fixtures import T

        def tariff(skip=None, fen_packing="GBP 500"):
            rows = []
            for site in ("Lake", "Fen", "Dale"):
                if site != skip:
                    rows += [["Packing", fen_packing if site == "Fen" else "GBP 500"], ["Freight", "GBP 500"], ["Insurance", "GBP 500"], ["Depot", site]]
            return docx(P("Schedule A. Warehouse tariffs"), T(rows), P("End."))

        result = combine(("now", tariff("Fen")), [MergeInput("anne.docx", tariff(fen_packing="GBP 750"), "Anne", "old")], {"old": tariff()},
                         when="2026-12-01T09:00:00Z")
        self.assertNotIn("GBP 750", reject(result.docx, "Nobody"))
        self.assertEqual(result.report["inputs"][0]["status"], "unplaced")

    def test_a_table_added_in_a_row_the_current_version_takes_out_is_reported(self):
        from foldin import MergeInput, combine
        from tests.fixtures import T

        def fees(nested=False):
            first = [T([["First visit", "GBP 70"], ["Repeat visit", "GBP 30"]]), P("Excludes VAT.")] if nested else [P("Excludes VAT.")]
            return docx(P("Fees."), T([["Audit", [P("GBP 100"), *first]], ["Storage", "GBP 100"]]), P("End."))

        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        root = xml(fees())
        row = next(root.iter(W + "tr"))
        from lxml import etree

        etree.SubElement(properties(row, "trPr"), W + "del", {W + "id": "77", W + "author": "Legal"})
        for t in row.iter(W + "t"):
            t.tag = W + "delText"
        now = put(fees(), D, root)
        result = combine(("now", now), [MergeInput("anne.docx", fees(True), "Anne", "old")], {"old": fees()}, when="2026-12-01T09:00:00Z")
        self.assertEqual([u["detail"] for u in result.report["unplaced"]], ["the current version deletes this row with tracking"])

    def test_the_same_line_in_the_last_cell_and_below_the_table_is_two_lines(self):
        from tests.fixtures import T

        def fees(cell=False, below=False):
            rows = [["Packing", "GBP 100"], ["Storage", "GBP 100"], ["Shipping", [P("GBP 100"), *([P("VAT excluded.")] if cell else [])]]]
            return docx(P("Fees."), T(rows), *([P("VAT excluded.")] if below else []), P("End."))

        for anne, ben in ((fees(cell=True), fees(below=True)), (fees(below=True), fees(cell=True))):
            result = merge(fees(), anne, ben)
            self.assertEqual(reject(result.docx, "Anne").count("VAT excluded."), 1)
            self.assertEqual(reject(result.docx, "Ben").count("VAT excluded."), 1)
            self.assertEqual(reject(result.docx, "Nobody").count("VAT excluded."), 2)

    def test_a_new_line_before_a_table_at_the_start_of_a_cell_stays_in_the_cell(self):
        from tests.test_fourth_review import xml

        result = merge(rebates(), rebates(intro=True))
        lines = ["".join(t.text or "" for t in p.iter(W + "t")) for p in xml(result.docx).iter(W + "p")]
        self.assertEqual(lines, ["".join(t.text or "" for t in p.iter(W + "t")) for p in xml(rebates(intro=True)).iter(W + "p")])

    def test_a_row_added_to_a_table_in_a_row_the_current_version_deletes_is_reported(self):
        from foldin import MergeInput, combine

        result = combine(("now", rebates(struck=True)), [MergeInput("anne.docx", rebates(sealing=True), "Anne", "old")], {"old": rebates()},
                         when="2026-12-01T09:00:00Z")
        self.assertEqual([u["detail"] for u in result.report["unplaced"]], ["the current version deletes this row with tracking"])


def insured(scope, after=""):
    """A clause whose insured risks are in a content control within the line, and ``after`` them outside it."""
    from lxml import etree

    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    data = docx(P("The insurer shall cover ", scope, after + " at all sites."))
    body = xml(data)
    paragraph = next(body.iter(W + "p"))
    runs, text, inside = paragraph.findall(W + "r"), "", []
    for run in runs:
        start = len(text)
        text += "".join(t.text or "" for t in run.iter(W + "t"))
        if start >= len("The insurer shall cover ") and len(text) <= len("The insurer shall cover ") + len(scope):
            inside.append(run)
    control = etree.Element(W + "sdt")
    etree.SubElement(etree.SubElement(control, W + "sdtPr"), W + "id", {W + "val": "305"})
    content = etree.SubElement(control, W + "sdtContent")
    inside[0].addprevious(control)
    for run in inside:
        content.append(run)
    return put(data, D, body)


def in_control(data, words, control_id, block=False):
    """The document with the runs reading ``words`` (or, with ``block``, the paragraphs) in a content control."""
    from lxml import etree

    from tests.test_fifth_review import put
    from tests.test_fourth_review import D, xml

    root = xml(data)
    if block:
        found = [p for p in root.iter(W + "p") if "".join(t.text or "" for t in p.iter(W + "t")) in words]
    else:
        paragraph = next(p for p in root.iter(W + "p") if words in "".join(t.text or "" for t in p.iter(W + "t")))
        text, found = "", []
        line = "".join(t.text or "" for t in paragraph.iter(W + "t"))
        start = line.index(words)
        for run in paragraph.iter(W + "r"):  # counting the words of runs in a control already, taking only free ones
            at = len(text)
            text += "".join(t.text or "" for t in run.iter(W + "t"))
            if at >= start and len(text) <= start + len(words) and run.getparent() is paragraph:
                found.append(run)
    control = etree.Element(W + "sdt")
    etree.SubElement(etree.SubElement(control, W + "sdtPr"), W + "id", {W + "val": str(control_id)})
    content = etree.SubElement(control, W + "sdtContent")
    found[0].addprevious(control)
    for element in found:
        content.append(element)
    return put(data, D, root)


def controls_text(data):
    from tests.test_fourth_review import xml

    return ["".join(t.text or "" for t in c.iter(W + "t")) for c in xml(data).iter(W + "sdtContent")]


class InlineControls(unittest.TestCase):
    def test_two_controls_side_by_side_edited_together_keep_their_own_words(self):
        def cap(currency, amount):
            return in_control(in_control(paragraph("The cap is ", currency + " ", amount, " per month."), currency + " ", 1), amount, 2)

        from tests.test_fifth_review import settle
        from tests.test_fourth_review import xml

        result = merge(cap("GBP", "500"), cap("EUR", "750"))
        shown = ["".join(t.text or "" for t in c.iter(W + "t")) for c in settle(xml(result.docx), True).iter(W + "sdtContent")]
        self.assertEqual(shown, ["EUR ", "750"])

    def test_words_added_between_two_controls_go_into_the_one_the_copy_has_them_in(self):
        def cap(amount):
            return in_control(in_control(paragraph("The cap is ", "GBP ", amount, " per month."), "GBP ", 1), amount, 2)

        self.assertEqual(controls_text(merge(cap("500"), cap("up to 500")).docx), ["GBP ", "up to 500"])

    def test_the_same_new_clause_in_and_out_of_a_block_control_is_two_clauses(self):
        guarantee, proviso = "The guarantor's liability is limited to GBP 500.", "The cap shall apply in aggregate."

        def terms(where=None):
            data = docx(P("Terms."), P(guarantee), *([P(proviso)] if where else []), P("Schedule A."))
            return in_control(data, [guarantee, proviso] if where == "inside" else [guarantee], 222, block=True)

        result = merge(terms(), terms("inside"), terms("outside"))
        self.assertEqual(reject(result.docx, "Nobody").count(proviso), 2)
        self.assertEqual(reject(result.docx, "Anne").count(proviso), 1)

    def test_words_added_at_either_end_of_a_control_go_inside_it(self):
        from tests.test_fourth_review import xml

        for scope in ("flood damage", "damage and theft"):
            with self.subTest(scope):
                result = merge(insured("damage"), insured(scope))
                inside = next(xml(result.docx).iter(W + "sdtContent"))
                self.assertEqual("".join(t.text or "" for t in inside.iter(W + "t")), scope)

    def test_words_added_just_after_a_control_outside_it_stay_outside(self):
        from tests.test_fourth_review import xml

        for after in (", including returns,", ". Cover is required"):
            with self.subTest(after):
                result = merge(insured("the stock"), insured("the stock", after))
                inside = next(xml(result.docx).iter(W + "sdtContent"))
                self.assertEqual("".join(t.text or "" for t in inside.iter(W + "t")), "the stock")


class SharedNotes(unittest.TestCase):
    def test_a_new_note_between_new_words_in_two_formats_stays_between_them(self):
        from tests.test_fourth_review import xml

        def where(data):  # the words before the note number
            text = ""
            for node in next(xml(data).iter(W + "p")).iter(W + "t", W + "footnoteReference"):
                if node.tag == W + "footnoteReference":
                    return text
                text += node.text or ""

        copy = noted(P("Pay all shipping", "/handling charges."), notes=["Applies in the first year only."], after="Pay all shipping")
        root = xml(copy)
        from lxml import etree

        from tests.test_fifth_review import put
        from tests.test_fourth_review import D

        runs = next(root.iter(W + "p")).findall(W + "r")
        after = next(n for n, r in enumerate(runs) if r.find(W + "footnoteReference") is not None)
        for run in runs[after + 1:]:  # the words after the note in bold
            etree.SubElement(properties(run, "rPr"), W + "b")
        self.assertEqual(where(merge(docx(P("Pay all charges.")), put(copy, D, root)).docx), "Pay all shipping")

    def test_words_added_just_before_a_note_go_before_it(self):
        from tests.test_fourth_review import xml

        def where(data):  # the words before the note number
            first = next(xml(data).iter(W + "p"))
            text = ""
            for node in first.iter(W + "t", W + "footnoteReference"):
                if node.tag == W + "footnoteReference":
                    return text
                if not any(a.tag == W + "del" for a in node.iterancestors()):
                    text += node.text or ""

        base = noted(P("The fee is GBP 500", " per day."), notes=["Excludes renewals."], after="The fee is GBP 500")
        copy = noted(P("The fee is GBP 500 net", " per day."), notes=["Excludes renewals."], after="The fee is GBP 500 net")
        self.assertEqual(where(merge(base, copy).docx), "The fee is GBP 500 net")

    def test_the_same_new_words_with_a_note_in_one_copy_only_are_reported(self):
        base = docx(P("The seller shall pay charges."))
        anne = noted(P("The seller shall pay ", "storage", " and transit", " charges."), notes=["Subject to the cap."], after="The seller shall pay storage")
        ben = docx(P("The seller shall pay ", "storage", " and transit", " charges."))
        result = merge(base, anne, ben)
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Footnote left out by Ben"])

    def test_removing_one_of_two_note_numbers_in_one_run_keeps_the_other(self):
        from tests.test_fifth_review import put
        from tests.test_fourth_review import D, xml

        both = docx(P("The fee schedule applies."), P("Rates include tax."), footnotes=["Excludes local tax.", "Includes import duty."])
        root = xml(both)
        first, second = root.iter(W + "footnoteReference")
        holder = second.getparent()
        first.getparent().append(second)
        holder.getparent().remove(holder)
        both = put(both, D, root)
        root = xml(both)
        removed = next(root.iter(W + "footnoteReference")).getparent()
        removed.remove(next(removed.iter(W + "footnoteReference")))
        result = merge(both, put(both, D, root))
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(len([m for m in xml(docx_rejecting(result.docx, "nobody")).iter(W + "footnoteReference")
                              if not any(a.tag == W + "del" for a in m.iterancestors())]), 1)
