"""Cases the last full review found."""
import io
import re
import time
import unittest
from copy import deepcopy
from zipfile import ZipFile

from lxml import etree

from foldin import MergeInput, combine
from tests.fixtures import Del, Ins, P, T, docx
from tests.test_fifth_review import put, reject, settle
from tests.test_final_review import controls_text, in_control, noted, paragraph, reject_marks, three_sections, timing
from tests.test_fourth_review import D, merge, xml

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
WHEN = "2026-12-01T09:00:00Z"


def parts_of(data):
    with ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


def packed(parts):
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        for name, raw in parts.items():
            z.writestr(name, raw)
    return out.getvalue()


def words(data, who="Nobody"):
    return " ".join(" ".join(reject(data, who)).split())


class TrackedByTwo(unittest.TestCase):
    def test_two_peoples_replacements_side_by_side_stay_each_their_own(self):
        base = paragraph("The buyer shall pay GBP 500 per unit on completion.")
        copy = paragraph("The buyer shall pay ", Del("GBP", "Ben"), Ins("EUR", "Ben"), " ", Del("500 per unit", "Cara"), Ins("750 per unit", "Cara"),
                         " on completion.")
        result = merge(base, copy)
        self.assertEqual(words(result.docx, "Ben"), "The buyer shall pay GBP 750 per unit on completion.")
        self.assertEqual(words(result.docx, "Cara"), "The buyer shall pay EUR 500 per unit on completion.")

    def test_a_clause_struck_in_parts_and_struck_whole_by_another_stays_struck_for_each(self):
        clause = "The buyer insures stock. The seller insures equipment."
        base = docx(P("Rates."), P(clause), P("End."))
        joint = docx(P("Rates."), P(Del("The buyer insures stock. ", "Anne"), Del("The seller insures equipment.", "Cara")), P("End."))
        root = xml(joint)
        mark = list(root.iter(W + "p"))[1]
        properties = mark.find(W + "pPr")
        if properties is None:
            properties = etree.Element(W + "pPr")
            mark.insert(0, properties)
        etree.SubElement(etree.SubElement(properties, W + "rPr"), W + "del", {W + "id": "88", W + "author": "Cara"})
        result = merge(base, put(joint, D, root), docx(P("Rates."), P("End.")))
        for who in ("Anne", "Cara"):
            self.assertNotIn("insures", " ".join(reject_marks(result.docx, who)))


class BaseChoice(unittest.TestCase):
    def test_rates_swapped_all_down_a_long_tariff_are_further_off_than_one_rate_raised(self):
        def tariff(day, night, day_at=None, night_at=None):
            line = " ".join(f"Station {n}. Day shift GBP {80 if n == day_at else day} per hour. Night shift GBP {80 if n == night_at else night} per hour."
                            for n in range(1, 36))
            return docx(P("Charges."), P(line), P("Give 30 days of notice."), P("End."))

        # Since, the current version swapped the day and night rates and raised the night rate at the last station.
        result = combine(("now", tariff(80, 40, night_at=35)), [MergeInput("anne.docx", tariff(40, 80, day_at=1), "Anne")], {"old": tariff(40, 80)},
                         when=WHEN)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_redline_with_some_of_its_changes_left_open_comes_from_the_version_that_has_them(self):
        pay, late, audit = "Payment falls due within 30 days.", "Late payments attract interest.", "The buyer may audit every warehouse."
        old = combine(("draft", docx(P(pay))), [MergeInput("legal.docx", docx(P(pay), P(late), P(audit)), "Legal")], {}, when=WHEN).docx
        root = xml(old)
        clause = next(p for p in root.iter(W + "p") if late in "".join(p.itertext()))
        for mark in list(clause.iter(W + "ins")):  # the reviewer accepts the interest clause only
            if mark.getparent().tag == W + "rPr":
                mark.getparent().remove(mark)
            else:
                for child in list(mark):
                    mark.addprevious(child)
                mark.getparent().remove(mark)
        copy = put(old, D, root)
        result = combine(("now", docx(P(pay), P(late))), [MergeInput("anne.docx", copy, "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")
        self.assertNotIn("audit", words(result.docx))

    def test_a_short_agreement_with_a_schedule_attached_and_a_clause_revised_is_a_copy(self):
        clauses = ["Distribution agreement.", "Annual premiums are payable on the first business day of each quarter.",
                   "The insurance schedule forms part of this agreement.", "This agreement is governed by the laws of the North District."]
        base = docx(*map(P, clauses))
        revised = [clauses[0], "Annual premiums are payable within ten days of the renewal date.", *clauses[2:]]
        copy = docx(*map(P, revised[:3]), T([[f"Depot {i}", "Flood cover", f"GBP {5000 + 100 * i}"] for i in range(20)]), P(revised[3]))
        result = combine(("now", base), [MergeInput("anne.docx", copy, "Anne")], {}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")


class AlikeClauses(unittest.TestCase):
    def test_a_deadline_in_a_long_schedule_with_a_new_first_clause_stays_with_its_district(self):
        def version(now, amended):
            role = "Operator" if now else "Contractor"
            return docx(P("Schedule B."), *(P(f"The {role} shall provide a copy of the permit for District {n:03d} to the local authority within "
                                              f"{15 if n == 20 and amended else 30} days of renewal.") for n in range(0 if now else 1, 61)), P("End."))

        result = combine(("now", version(True, False)), [MergeInput("anne.docx", version(False, True), "Anne")], {"old": version(False, False)},
                         when=WHEN)
        self.assertEqual([line for line in reject(result.docx, "Nobody") if "15 days" in line],
                         ["The Operator shall provide a copy of the permit for District 020 to the local authority within 15 days of renewal."])


class Headers(unittest.TestCase):
    def test_labels_swapped_between_two_sections_stay_with_their_sections(self):
        base = copy = three_sections(("A", "B", None))
        for name, label in (("word/header1.xml", "Public extract"), ("word/header2.xml", "Private draft")):
            root = xml(copy, name)
            texts = list(root.iter(W + "t"))
            texts[0].text = label
            for text in texts[1:]:
                text.text = ""
            copy = put(copy, name, root)
        result = merge(base, copy)
        accepted = {name: "".join(t.text or "" for t in settle(xml(result.docx, name), True).iter(W + "t")) for name in ("word/header1.xml", "word/header2.xml")}
        self.assertEqual(accepted, {"word/header1.xml": "Public extract", "word/header2.xml": "Private draft"})


class Controls(unittest.TestCase):
    def test_a_price_and_the_words_after_it_rewritten_together_keep_each_control_its_own(self):
        def cap(currency, amount, tail):
            return in_control(in_control(paragraph("The cap is ", currency, amount, tail), currency, 1), amount, 2)

        result = merge(cap("GBP ", "500", " per month."), cap("EUR ", "750", " annually."))
        shown = ["".join(t.text or "" for t in c.iter(W + "t")) for c in settle(xml(result.docx), True).iter(W + "sdtContent")]
        self.assertEqual(shown, ["EUR ", "750"])
        self.assertEqual(controls_text(result.docx)[0].count("EUR"), 1)


class Notes(unittest.TestCase):
    def test_a_note_the_clause_had_stays_after_the_words_the_copy_has_it_after(self):
        note = ["Excluding local taxes."]
        base = noted(P("The buyer pays storage", " and transit charges."), notes=note, after="The buyer pays storage")
        copy = noted(P("The buyer pays warehousing", " plus handling and transit charges."), notes=note, after="The buyer pays warehousing")
        result = merge(base, copy)
        first = next(p for p in settle(xml(result.docx), True).iter(W + "p") if p.find(f".//{W}footnoteReference") is not None)
        before = ""
        for node in first.iter(W + "t", W + "footnoteReference"):
            if node.tag == W + "footnoteReference":
                break
            before += node.text or ""
        self.assertEqual(before, "The buyer pays warehousing")


def older(data):
    """Comments as a program before Word 2010 writes them: no paragraph ids, no extended part."""
    parts = {n: raw for n, raw in parts_of(data).items() if n != "word/commentsExtended.xml"}
    parts["word/comments.xml"] = re.sub(rb' (xmlns:w1[45]|xmlns:mc|mc:Ignorable|w14:paraId)="[^"]*"', b"", parts["word/comments.xml"])
    for name in ("word/_rels/document.xml.rels", "[Content_Types].xml"):
        parts[name] = re.sub(rb"<[^<]*commentsExtended[^>]*/>", b"", parts[name])
    return packed(parts)


class Threads(unittest.TestCase):
    def test_a_new_thread_in_an_older_comments_part_stays_a_thread(self):
        current = parts_of(older(timing(on=1)))  # another comment, on other words, from before
        current["word/comments.xml"] = current["word/comments.xml"].replace(b"Confirm timing.", b"Check the delivery deadline.")
        result = merge(packed(current), timing(on=0, reply=True))
        self.assertIn(b"paraIdParent", parts_of(result.docx)["word/commentsExtended.xml"])

    def test_a_reply_to_one_of_two_alike_comments_on_the_same_words_stays_with_that_one(self):
        def doubled(data):
            root, comments, extended = xml(data), xml(data, "word/comments.xml"), xml(data, "word/commentsExtended.xml")
            question = deepcopy(comments[0])
            question.set(W + "id", "7")
            question.find(W + "p").set(W14 + "paraId", "00000013")
            comments.append(question)
            row = deepcopy(extended[0])
            row.set(W15 + "paraId", "00000013")
            row.attrib.pop(W15 + "paraIdParent", None)
            extended.append(row)
            for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
                node = next(root.iter(W + tag))
                node = node.getparent() if tag == "commentReference" else node
                twin = deepcopy(node)
                next(twin.iter(W + tag)).set(W + "id", "7")
                node.addnext(twin)
            for row in extended:
                if row.get(W15 + "paraIdParent"):
                    row.set(W15 + "paraIdParent", "00000013")
            return put(put(put(data, D, root), "word/comments.xml", comments), "word/commentsExtended.xml", extended)

        base, copy = doubled(timing(on=0)), doubled(timing(on=0, reply=True))
        ids = {c.find(W + "p").get(W14 + "paraId") for c in xml(base, "word/comments.xml")}
        self.assertIn("00000013", ids)
        result = merge(base, copy)
        parents = [r.get(W15 + "paraIdParent") for r in xml(result.docx, "word/commentsExtended.xml") if r.get(W15 + "paraIdParent")]
        self.assertEqual(parents, ["00000013"])


class Packages(unittest.TestCase):
    def test_a_copy_with_its_main_part_under_another_name_is_read(self):
        parts = parts_of(paragraph("Payment is due within 45 days."))
        renamed = {n.replace("document.xml", "agreement.xml"): raw for n, raw in parts.items()}
        for name in ("_rels/.rels", "[Content_Types].xml"):
            renamed[name] = renamed[name].replace(b"word/document.xml", b"word/agreement.xml")
        result = merge(paragraph("Payment is due within 30 days."), packed(renamed))
        self.assertEqual(result.report["inputs"][0]["placed"], 1)


class Speed(unittest.TestCase):
    def test_one_more_site_with_its_handling_row_takes_about_as_long_as_without_it(self):
        def charges(n, fee, handling=True):
            rows = [row for i in range(n) for row in ([f"Site {i} storage", f"GBP {fee}"], ["Handling", "GBP 50"])]
            return docx(P("Charges."), T(rows if handling else rows[:-1]), P("End."))

        took = []
        for handling in (False, True):  # timed against the same change without the extra row: machines differ in speed
            began = time.perf_counter()
            result = combine(("now", charges(800, 100)), [MergeInput("anne.docx", charges(801, 105, handling), "Anne")], {}, when=WHEN)
            took.append(time.perf_counter() - began)
            self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertLess(took[1], 4 * took[0] + 0.5)
