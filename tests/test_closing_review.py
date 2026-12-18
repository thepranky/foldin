"""Cases the closing full review found."""
import unittest

from lxml import etree

from foldin import MergeInput, combine
from tests.fixtures import C, Comment, Del, Ins, P, T, docx
from tests.test_fifth_review import put, reject
from tests.test_final_review import paragraph, ranges, timing
from tests.test_fourth_review import D, merge, xml
from tests.test_last_review import W15, WHEN, W, doubled, packed, parts_of, words

PAY = "Invoices must be paid within 30 days after receipt."
CURE = "A breach must be remedied within 30 days after notice."
AUDIT = "The lender may inspect all payroll records on request."


def to_45(clause, date):
    """``clause`` with Anne's tracked change of its 30 days to 45, made on ``date``."""
    a, b = clause.split("30")
    return P(a, Del("30", "Anne", date), Ins("45", "Anne", date), b)


def struck_mark(data, para, who):
    """``data`` with the mark of its paragraph number ``para`` struck out by ``who``."""
    root = xml(data)
    mark = list(root.iter(W + "p"))[para]
    properties = mark.find(W + "pPr")
    if properties is None:
        properties = etree.Element(W + "pPr")
        mark.insert(0, properties)
    etree.SubElement(etree.SubElement(properties, W + "rPr"), W + "del", {W + "id": "88", W + "author": who})
    return put(data, D, root)


def struck(data):
    """{who: what they struck out}, a struck paragraph mark adding nothing."""
    out = {}
    for d in xml(data).iter(W + "del"):
        out[d.get(W + "author")] = out.get(d.get(W + "author"), "") + "".join(d.itertext())
    return out


class Credit(unittest.TestCase):
    def test_a_replacement_beginning_with_a_word_it_keeps_stays_with_its_author(self):
        base = paragraph("The supplier shall pay GBP 500 net on completion.")
        copy = paragraph("The supplier shall pay ", Del("GBP 500", "Ben"), Ins("GBP 750", "Ben"), " ", Del("net", "Cara"), Ins("gross", "Cara"),
                         " on completion.")
        result = merge(base, copy)
        self.assertEqual(words(result.docx, "Ben"), "The supplier shall pay GBP 500 gross on completion.")
        self.assertEqual(words(result.docx, "Cara"), "The supplier shall pay GBP 750 net on completion.")

    def test_two_words_struck_by_two_people_across_a_space_stay_each_their_own(self):
        base = paragraph("The supplier shall pay additional annual fees on completion.")
        copy = paragraph("The supplier shall pay ", Del("additional", "Ben"), " ", Del("annual", "Cara"), " fees on completion.")
        result = merge(base, copy)
        self.assertEqual(words(result.docx, "Ben"), "The supplier shall pay additional fees on completion.")
        self.assertEqual(words(result.docx, "Cara"), "The supplier shall pay annual fees on completion.")


    def test_a_clause_whose_words_one_person_struck_and_whose_mark_another_struck_keeps_both(self):
        base = docx(P("Rates."), P("The minimum charge is GBP 750."), P("End."))
        copy = struck_mark(docx(P("Rates."), P(Del("The minimum charge is GBP 750.", "Cara")), P("End.")), 1, "Ben")
        result = merge(base, copy)
        self.assertEqual(struck(result.docx), {"Ben": "", "Cara": "The minimum charge is GBP 750."})


class BaseChoice(unittest.TestCase):
    def based(self, now, copy, old):
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when=WHEN)
        return result.report["inputs"][0]["base_version_id"]

    def test_a_change_made_again_on_another_day_does_not_say_which_version_a_copy_came_from(self):
        old = docx(P(PAY), P(CURE))
        now = docx(to_45(PAY, "2026-11-25T09:00:00Z"), P(CURE), P(AUDIT))
        self.assertEqual(self.based(now, docx(to_45(PAY, "2026-12-02T11:00:00Z"), P(CURE)), old), "old")
        self.assertEqual(self.based(now, docx(P(PAY), to_45(CURE, "2026-12-02T11:00:00Z")), old), "old")

    def test_the_same_words_tracked_in_another_clause_do_not_say_which_version_a_copy_came_from(self):
        old = docx(to_45(PAY, "2026-11-25T09:00:00Z"), P(CURE))
        now = docx(P(PAY.replace("30", "45")), P(CURE), P(AUDIT))
        copy = docx(P(PAY.replace("30", "45")), to_45(CURE, "2026-12-02T11:00:00Z"), P(AUDIT))
        self.assertEqual(self.based(now, copy, old), "now")


    def test_a_short_order_with_most_terms_amended_and_a_rate_sheet_attached_is_a_copy(self):
        terms = ["Cedar depot services order", "Minimum monthly volume is 800 pallets.", "The handling fee is GBP 150 per load.",
                 "Invoices fall due within 30 days.", "The rates in Schedule A apply to additional services."]
        amended = [terms[0], "Minimum monthly volume is 900 pallets.", "The handling fee is EUR 165 per load.",
                   "Invoices fall due within 6 weeks.", terms[4], "Schedule A. Additional services"]
        sheet = T([[f"Zone {i + 1}", "Overnight storage", f"GBP {10 + i} per pallet"] for i in range(18)])
        result = combine(("now", docx(*map(P, terms))), [MergeInput("anne.docx", docx(*map(P, amended), sheet), "Anne")], {}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")


def depots(rows, price, fen="24 hours"):
    return docx(P("Response times."), T([[name, price, fen if name == "Fen" else "24 hours"] for name in rows]), P("End."))


class Rows(unittest.TestCase):
    def test_a_row_changed_in_a_table_since_repriced_with_a_depot_added_and_one_retired_stays_with_its_depot(self):
        old, now = depots(["Lake", "Fen", "Dale"], "GBP 500"), depots(["Ridge", "Lake", "Fen"], "GBP 600")
        copy = depots(["Lake", "Fen", "Dale"], "GBP 500", fen="12 hours")
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(reject(result.docx, "Nobody"), reject(depots(["Ridge", "Lake", "Fen"], "GBP 600", fen="12 hours"), "Nobody"))


HEADER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"


def sited(order, kit=None, passes="collection", says="{site} depot. Route all notices about hazardous goods to {owner}."):
    """A schedule for each depot in ``order``, each in its own section with its own header naming whom notices go to:
    Kit for ``kit``, Jo for the others."""
    lines = [P(f"Schedule for {site}") if k % 2 == 0 else P(f"Title passes upon {passes} of the goods from {site} depot.")
             for site in order for k in range(2)]
    parts = parts_of(docx(*lines, header="Notices."))
    template = parts["word/header1.xml"].decode()
    head, tail = template.split("<w:p>")[0], template.split("</w:p>")[-1]
    rels, types = parts["word/_rels/document.xml.rels"].decode(), parts["[Content_Types].xml"].decode()
    for n, site in enumerate(order, 1):
        words = says.format(site=site, owner="Kit" if site == kit else "Jo")
        parts[f"word/header{n}.xml"] = f'{head}<w:p><w:r><w:t xml:space="preserve">{words}</w:t></w:r></w:p>{tail}'.encode()
        if n > 1:
            rels = rels.replace("</Relationships>", f'<Relationship Id="rIdHeader{n}" Type="{HEADER}" Target="header{n}.xml"/></Relationships>')
            types = types.replace("</Types>", f'<Override PartName="/word/header{n}.xml" '
                                  'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')
    parts["word/_rels/document.xml.rels"], parts["[Content_Types].xml"] = rels.encode(), types.encode()
    root = xml(packed(parts))
    paras = list(root.iter(W + "p"))
    for n in range(1, len(order)):  # each section ends after its schedule's second line
        properties = etree.Element(W + "pPr")
        etree.SubElement(etree.SubElement(properties, W + "sectPr"), W + "headerReference",
                         {W + "type": "default", "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id": f"rIdHeader{n}"})
        paras[2 * n - 1].insert(0, properties)
    root.find(f"{W}body/{W}sectPr/{W}headerReference").set("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id",
                                                            f"rIdHeader{len(order)}")
    return put(packed(parts), D, root)


def headers(data):
    """The words of each header part, in the order of the sections, changes accepted."""
    from tests.test_carry import settle

    parts = parts_of(data)
    return ["".join(t.text or "" for t in settle(xml(data, name), True).iter(W + "t"))
            for name in sorted(n for n in parts if n.startswith("word/header"))]


class Sections(unittest.TestCase):
    def test_a_header_changed_in_a_section_since_moved_and_reworded_stays_with_its_section(self):
        old, copy = sited(["Lake", "Fen", "Dale"]), sited(["Lake", "Fen", "Dale"], kit="Fen")
        now = sited(["Lake", "Dale", "Fen"], passes="release")
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(headers(result.docx), headers(sited(["Lake", "Dale", "Fen"], kit="Fen")))


def struck_note(data, who):
    """The document with its first footnote number struck out with tracking by ``who``."""
    root = xml(data)
    run = next(root.iter(W + "footnoteReference")).getparent()
    mark = etree.Element(W + "del", {W + "id": "913", W + "author": who})
    run.addprevious(mark)
    mark.append(run)
    return put(data, D, root)


class Notes(unittest.TestCase):
    def test_a_note_reworded_in_a_copy_whose_number_the_current_version_strikes_out_is_left_for_the_reader(self):
        cap = "The maximum recovery is GBP {} per claim."
        old = docx(P("The fee schedule applies."), footnotes=[cap.format(500)])
        now = struck_note(docx(P("The fee schedule applies."), P("Rates include tax and delivery."), footnotes=[cap.format(500)]), "Legal")
        copy = docx(P("The fee schedule applies."), footnotes=[cap.format(800)])
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["placed"], 0)
        self.assertIn("800", " ".join(u["snippet"] for u in result.report.get("unplaced", [])))


def deposit(*values):
    """"The deposit is", then a control for each of ``values``, empty ones too, then "per consignment"."""
    def run(text):
        return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'

    held = "".join(f'<w:sdt><w:sdtPr><w:id w:val="{k}"/></w:sdtPr><w:sdtContent>{run(v)}</w:sdtContent></w:sdt>' for k, v in enumerate(values, 1))
    root = xml(paragraph("x"))
    old = next(root.iter(W + "p"))
    old.getparent().replace(old, etree.fromstring(f'<w:p xmlns:w="{W[1:-1]}">{run("The deposit is ")}{held}{run(" per consignment.")}</w:p>'))
    return put(paragraph("x"), D, root)


def controls(data):
    from tests.test_carry import settle

    return ["".join(t.text or "" for t in c.iter(W + "t")) for c in settle(xml(data), True).iter(W + "sdtContent")]


class Controls(unittest.TestCase):
    def test_words_filling_two_empty_controls_before_an_amount_go_into_each_control(self):
        result = merge(deposit("", "", "500"), deposit("at least ", "EUR ", "750"))
        self.assertEqual(controls(result.docx), ["at least ", "EUR ", "750"])


class Comments(unittest.TestCase):
    def test_a_comment_whose_range_starts_just_before_its_paragraph_keeps_its_words(self):
        base = docx(P("Terms."), P("Allow 30 days for approval."))
        copy = docx(P("Terms."), P(C(0, "Allow 30"), " days for approval."), comments=[Comment(0, "Lee", "Confirm timing.")])
        root = xml(copy)
        start = next(root.iter(W + "commentRangeStart"))
        start.getparent().addprevious(start)  # between the two paragraphs
        result = merge(base, put(copy, D, root))
        self.assertEqual(ranges(result.docx), ["Allow 30"])

    def test_the_same_reply_to_each_of_two_alike_comments_in_two_copies_is_kept_for_each(self):
        base, second = doubled(timing(on=0)), doubled(timing(on=0, reply=True))  # the reply answers the second question
        extended = xml(second, "word/commentsExtended.xml")
        for row in extended:
            if row.get(W15 + "paraIdParent"):
                row.set(W15 + "paraIdParent", "10000001")  # and here the first
        first = put(second, "word/commentsExtended.xml", extended)
        result = combine(("now", base), [MergeInput("anne.docx", first, "Anne"), MergeInput("ben.docx", second, "Anne")], {}, when=WHEN)
        parents = [r.get(W15 + "paraIdParent") for r in xml(result.docx, "word/commentsExtended.xml") if r.get(W15 + "paraIdParent")]
        self.assertEqual(sorted(parents), ["00000013", "10000001"])


def stations(day, night, raised=None, at=None):
    """A guard tariff of twelve stations, the ``raised`` rate ("day" or "night") at station ``at`` raised to GBP 80."""
    line = " ".join(f"Station {n}. Day shift GBP {80 if (n, 'day') == (at, raised) else day} per hour. "
                    f"Night shift GBP {80 if (n, 'night') == (at, raised) else night} per hour." for n in range(1, 13))
    return docx(P("Guard charges."), P(line), P("Give 30 days of notice."), P("End."))


class Tariff(unittest.TestCase):
    def test_a_rate_raised_in_a_copy_that_the_current_version_raised_too_is_already_there(self):
        old, copy = stations(40, 80), stations(40, 80, "day", 10)
        now = stations(80, 40, "night", 12)  # since, day and night swapped all down, and the last night rate raised
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne", "old")], {"old": old}, when=WHEN)
        self.assertEqual((result.report["inputs"][0]["status"], result.report["inputs"][0]["duplicates"]), ("clean", 1))
        self.assertEqual(words(result.docx), words(now))
