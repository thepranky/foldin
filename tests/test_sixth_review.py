"""Cases a final review found: amounts, order, authors and notes that came out wrong in a clean merge."""
import io
import re
import unittest
from zipfile import ZipFile

from foldin.reading import W, read_docx
from tests.fixtures import C, Comment, Del, Ins, P, T, docx
from tests.test_carry import run, settle, words
from tests.test_fifth_review import accepted, first_in_cell, first_row, grid, put, reject
from tests.test_fourth_review import BASE, D, F, H, merge, xml


def paragraph(*parts):
    return docx(P(*parts))


def schedule(special, refund=None):
    return paragraph(" ".join(
        f"{month} fee is GBP {200 if month == special else 100}. "
        f"Refund within {60 if month == refund else 30} days. Cap GBP {210 if month == special else 110}."
        for month in ("January", "February", "March")))


def cell(column, *lines):
    data = docx(H, T([["Net", "Gross"]]))
    root = xml(data)
    target = list(root.iter(W + "tc"))[column]
    for i, line in enumerate(lines):
        target.insert(1 + i if column else len(target), next(xml(paragraph(line)).iter(W + "p")))
    return put(data, D, root)


def noted(side, *, on_new=False):
    data = docx(H, P("Closing."), footnotes=["Pricing"])
    root = xml(data, F)
    list(root.iter(W + "footnote"))[-1].append(next(xml(grid(side)).iter(W + "tbl")))
    if on_new:
        body = xml(data)
        list(body.iter(W + "p"))[-1].append(next(body.iter(W + "footnoteReference")).getparent())
        data = put(data, D, body)
    return put(data, F, root)


def visible_notes(result):
    notes = {n.get(W + "id"): words(n) for n in settle(xml(result.docx, F), True).iter(W + "footnote")}
    return [notes[ref.get(W + "id")] for ref in settle(xml(result.docx), True).iter(W + "footnoteReference")]


def deletions(result):
    return [(m.get(W + "author"), words(m, deleted=True)) for m in xml(result.docx).iter(W + "del")]


def flagged(result):
    return len(result.report["collisions"]) + len(result.report["unplaced"])


DEPOSIT = P("The buyer must deposit the price before release of goods.")
RELEASE = P("The seller must then release the goods to the buyer.")
CLOSE = P("Closing.")


class Amounts(unittest.TestCase):
    def test_a_change_to_one_month_stays_in_that_month(self):
        result = merge(schedule("February"), schedule("February", "February"), current=schedule("January"))
        self.assertEqual(re.findall(r"Refund within (\d+)", accepted(result)[0]), ["30", "60", "30"])

    def test_a_replaced_number_reads_as_the_copy_wrote_it_in_a_clash(self):
        copy = paragraph("Payment within ", Del("30", "Bob"), Ins("60", "Cyd"), " days.")
        result = merge(paragraph("Payment within 30 days."), copy, current=paragraph("Payment within 45 days."))
        wordings = [w["text"] for c in result.report["collisions"] for w in c["wordings"]]
        self.assertNotIn("3060", "".join(w or "" for w in wordings))
        self.assertNotIn("3060", "".join(accepted(result)))


class Cells(unittest.TestCase):
    def test_a_line_added_in_one_cell_is_not_the_same_as_one_in_another(self):
        result = merge(cell(0), cell(0, "Rate", "GBP 125"), current=cell(1, "Rate"))
        grouped = [[words(p) for p in tc.iter(W + "p")] for tc in settle(xml(result.docx), True).iter(W + "tc")]
        self.assertEqual(grouped, [["Net", "Rate", "GBP 125"], ["Rate", "Gross"]])
        self.assertEqual(result.report["collisions"], [])


class Order(unittest.TestCase):
    def test_a_clause_added_before_one_both_added_keeps_its_place(self):
        result = merge(BASE, docx(H, RELEASE), docx(H, DEPOSIT, RELEASE))
        self.assertEqual(accepted(result)[1:], [DEPOSIT.parts[0], RELEASE.parts[0]])

    def test_clauses_in_the_other_order_from_the_current_version_are_reported(self):
        result = merge(BASE, docx(H, DEPOSIT, RELEASE), current=docx(H, RELEASE, DEPOSIT))
        self.assertEqual(accepted(result)[1:], [RELEASE.parts[0], DEPOSIT.parts[0]])
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Order change by Anne"])

    def test_a_first_row_goes_before_one_the_current_version_already_added(self):
        result = merge(first_row(), first_row(["Item", "Price"], ["A", "30"]), current=first_row(["A", "30"]))
        self.assertEqual(accepted(result)[1:5], ["Item", "Price", "A", "30"])

    def test_a_first_line_goes_before_one_the_current_version_already_added(self):
        result = merge(first_in_cell(), first_in_cell("Check first", "Then pay"), current=first_in_cell("Then pay"))
        self.assertEqual(accepted(result)[1:3], ["Check first", "Then pay"])


class Authors(unittest.TestCase):
    def test_deletions_between_double_spaces_keep_their_own_letters(self):
        prefix, suffix = "We must  ", "inspect the goods before they leave the warehouse."
        copy = paragraph(prefix, Del("carefully ", "Bob"), Del("review and  ", "Cyd"), suffix)
        result = merge(paragraph(prefix + "carefully review and  " + suffix), copy)
        for who in ("Bob", "Cyd"):
            with self.subTest(who):
                self.assertEqual(reject(result.docx, who), reject(copy, who))

    def test_a_deletion_next_to_a_replacement_keeps_its_author(self):
        copy = paragraph("We pay ", Del("all ", "Bob"), Del("disputed ", "Cyd"), Ins("only ", "Bob"), "fees.")
        result = merge(paragraph("We pay all disputed fees."), copy)
        for who in ("Bob", "Cyd"):
            with self.subTest(who):
                self.assertEqual(reject(result.docx, who), reject(copy, who))


class Notes(unittest.TestCase):
    def test_deleting_a_note_another_copy_changed_is_flagged(self):
        result = merge(docx(H, CLOSE, footnotes=["Fee 30"]), docx(CLOSE), docx(H, CLOSE, footnotes=["Fee 60"]))
        self.assertTrue(flagged(result) or visible_notes(result) == ["Fee 60"])

    def test_deleting_a_note_the_current_version_reshaped_is_flagged(self):
        result = merge(noted("After"), docx(CLOSE), current=noted("Before"))
        self.assertTrue(flagged(result) or visible_notes(result))

    def test_the_same_clause_with_notes_of_different_layout_keeps_both_or_reports(self):
        result = merge(BASE, noted("After", on_new=True), noted("Before", on_new=True))
        notes = xml(result.docx, F)
        both = all(notes.find(".//" + W + "grid" + side) is not None for side in ("After", "Before"))
        self.assertTrue(both or flagged(result))

    def test_a_note_the_current_version_already_added_is_not_added_twice(self):
        result = merge(BASE, docx(H, footnotes=["Fee 30"]), current=docx(H, CLOSE, footnotes=["Fee 30"]))
        self.assertEqual(visible_notes(result), ["Fee 30"])

    def test_a_note_added_after_another_at_the_same_place_follows_it(self):
        result = merge(docx(H, footnotes=["Fee 30"]), docx(H, footnotes=["Fee 30", "Cap 50"]))
        self.assertEqual(visible_notes(result), ["Fee 30", "Cap 50"])


class Details(unittest.TestCase):
    def test_a_comment_moved_to_the_same_words_elsewhere_is_reported(self):
        comments = [Comment(1, "Zed", "Check this figure.")]
        base = docx(P("Fee ", C(1, "30"), ", limit 30."), comments=comments)
        copy = docx(P("Fee 30, limit ", C(1, "30"), "."), comments=comments)
        result = merge(base, copy)
        self.assertTrue(read_docx(result.docx).comments[0].start == read_docx(copy).comments[0].start
                        or result.report["unplaced"])

    def test_complex_script_bold_survives_whichever_copy_comes_first(self):
        def fee(props):
            return paragraph(run("Fee رسوم", props))

        single, both = fee("<w:b/>"), fee("<w:b/><w:bCs/>")
        for copies in [(single, both), (both, single)]:
            with self.subTest(first=len(copies[0])):
                result = merge(fee(""), *copies)
                kept = len(list(settle(xml(result.docx), True).iter(W + "bCs")))
                self.assertTrue(kept == 1 or flagged(result))


if __name__ == "__main__":
    unittest.main()


def endnotes(data):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as source, ZipFile(out, "w") as target:
        for part in source.namelist():
            raw = source.read(part).replace(b"footnote", b"endnote").replace(b"Footnote", b"Endnote")
            target.writestr(part.replace("footnote", "endnote"), raw)
    return out.getvalue()


def visible_endnotes(result):
    notes = {n.get(W + "id"): words(n) for n in settle(xml(result.docx, "word/endnotes.xml"), True).iter(W + "endnote")}
    return [notes[ref.get(W + "id")] for ref in settle(xml(result.docx), True).iter(W + "endnoteReference")]


def refs(sequence):
    return endnotes(docx(H, footnotes=[{"A": "Fee 30", "B": "Cap 50", "C": "Tax 70"}[x] for x in sequence]))


def months(fees, caps, edit=None):
    return paragraph(" ".join(
        f"{month} fee is GBP {fee}. Cap GBP {cap}. Refund within {60 if month == edit else 30} days. Pay {fee}."
        for month, fee, cap in zip(("January", "February", "March"), fees, caps)) + " End.")


def terms(*parts):
    return paragraph("We allow ", *parts, " from receipt.")


class Variants(unittest.TestCase):
    def test_a_month_keeps_its_change_when_its_neighbour_now_reads_alike(self):
        old, now = [100, 200, 100], [200, 100, 200]
        result = merge(months(old, old), months(old, old, "March"), current=months(now, [100] * 3))
        self.assertEqual(re.findall(r"Refund within (\d+)", accepted(result)[0]), ["30", "30", "60"])

    def test_deletions_after_two_spaces_keep_the_spaces_and_their_authors(self):
        start, end = "We must  ", "inspect the goods before they leave the warehouse."
        copy = paragraph(start, Del("carefully ", "Bob"), Del("review and ", "Cyd"), end)
        result = merge(paragraph(start + "carefully review and " + end), copy)
        self.assertEqual(accepted(result), reject(copy, "Nobody"))
        for who in ("Bob", "Cyd"):
            with self.subTest(who):
                self.assertEqual(reject(result.docx, who), reject(copy, who))

    def test_words_typed_over_a_colleagues_deletion_are_one_wording_in_a_clash(self):
        for current in ("45 days", "90 weeks"):
            with self.subTest(current):
                result = merge(terms("30 days"), terms(Del("30 days", "Bob"), Ins("60 days", "Cyd")), current=terms(current))
                self.assertEqual(accepted(result), ["We allow 60 days from receipt."])

    def test_words_typed_over_a_colleagues_deletion_that_the_current_version_has_are_settled(self):
        result = merge(terms("30 days"), terms(Del("30 days", "Bob"), Ins("60 days", "Cyd")), current=terms("60 days"))
        self.assertEqual(result.report["collisions"], [])
        self.assertEqual(accepted(result), ["We allow 60 days from receipt."])

    def test_first_lines_and_rows_in_the_other_order_from_the_current_version_are_reported(self):
        for build, sign, pay in [(first_in_cell, "Sign", "Pay"), (first_row, ["Sign", "1"], ["Pay", "2"])]:
            with self.subTest(build.__name__):
                result = merge(build(), build(sign, pay), current=build(pay, sign))
                self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Order change by Anne"])

    def test_new_endnotes_between_others_keep_their_order(self):
        for old, now in [("A", None), ("AC", None), ("", "C")]:
            with self.subTest(old=old, now=now):
                result = merge(refs(old), refs("ABC"), current=refs(now) if now else None)
                self.assertEqual(visible_endnotes(result), ["Fee 30", "Cap 50", "Tax 70"])

    def test_striking_out_a_note_of_a_clause_another_copy_deletes_is_reported(self):
        def clause(fee):
            return endnotes(docx(H, CLOSE, footnotes=[fee]))

        result = merge(clause("Fee 30"), docx(CLOSE), clause(run("Fee 30", "<w:strike/>")))
        self.assertTrue(result.report["unplaced"])

    def test_a_struck_note_is_not_the_same_as_a_plain_one(self):
        result = merge(BASE, docx(H, footnotes=[run("Fee 30", "<w:strike/>")]), current=docx(H, CLOSE, footnotes=["Fee 30"]))
        self.assertTrue(list(settle(xml(result.docx, F), True).iter(W + "strike")) or flagged(result))

    def test_a_comment_moved_between_words_that_differ_only_in_spacing_is_reported(self):
        comments = [Comment(1, "Zed", "Check period.")]
        base = docx(P("Pay ", C(1, "30 days"), ", refund 30  days."), comments=comments)
        copy = docx(P("Pay 30 days, refund ", C(1, "30  days"), "."), comments=comments)
        result = merge(base, copy)
        self.assertTrue(read_docx(result.docx).comments[0].start == read_docx(copy).comments[0].start or result.report["unplaced"])

    def test_formatting_for_both_scripts_keeps_everything_either_copy_set(self):
        def formatted(tags):
            props = "".join(f'<w:{tag} w:val="34"/>' if tag.startswith("sz") else f"<w:{tag}/>" for tag in tags)
            return paragraph(run("Fee رسوم", props))

        for first, second in [(("b", "i", "bCs"), ("b", "i", "iCs")), (("b", "i", "iCs"), ("b", "i", "bCs")),
                              (("b", "i", "sz", "bCs"), ("b", "i", "sz", "iCs", "szCs"))]:
            with self.subTest(first=first):
                root = settle(xml(merge(formatted(()), formatted(first), formatted(second)).docx), True)
                kept = {tag for tag in set(first + second) if root.find(".//" + W + tag) is not None}
                self.assertEqual(kept, set(first + second))


def rolling(months_named, changed=None):
    return paragraph(" ".join(f"{m} fee is GBP 100. Refund within {60 if m == changed else 30} days." for m in months_named) + " End.")


def notes_in(order):
    return docx(H, footnotes=[{"A": "Fee 30", "B": "Cap 50", "C": "Tax 70"}[n] for n in order])


def fee_note(props):
    return docx(H, footnotes=[run("Fee 30", props)])


class Recheck(unittest.TestCase):
    def test_a_month_keeps_its_change_when_the_schedule_rolls_on(self):
        old = ["January", "February", "March"]
        result = merge(rolling(old), rolling(old, "February"), current=rolling(["February", "March", "April"]))
        self.assertEqual(re.findall(r"Refund within (\d+)", accepted(result)[0]), ["60", "30", "30"])

    def test_an_untracked_deletion_beside_a_tracked_one_is_kept(self):
        copy = paragraph(Del("extra ", "Bob"), "VAT is due on invoices issued in May.")
        result = merge(paragraph("No extra VAT is due on invoices issued in May."), copy,
                       current=paragraph("No extra VAT is due on invoices issued in June."))
        self.assertEqual(accepted(result), ["VAT is due on invoices issued in June."])

    def test_deletions_after_two_spaces_keep_their_authors_beside_another_edit(self):
        copy = paragraph(Del("They", "Dee"), Ins("We", "Dee"), " must  ", Del("carefully ", "Bob"), Del("review and ", "Cyd"), "inspect it.")
        result = merge(paragraph("They must  carefully review and inspect it."), copy)
        for who in ("Bob", "Cyd", "Dee"):
            with self.subTest(who):
                self.assertEqual(reject(result.docx, who), reject(copy, who))

    def test_two_people_typing_over_one_deletion_are_one_wording(self):
        copy = terms(Del("30 days", "Bob"), Ins("60 ", "Cyd"), Ins("weeks", "Dee"))
        settled = merge(terms("30 days"), copy, current=terms("60 weeks"))
        self.assertEqual((settled.report["collisions"], accepted(settled)), ([], ["We allow 60 weeks from receipt."]))
        clash = merge(terms("30 days"), copy, current=terms("45 months"))
        self.assertEqual(accepted(clash), ["We allow 60 weeks from receipt."])

    def test_a_new_note_follows_the_note_it_follows_in_the_copy(self):
        for make, read in [(lambda s: endnotes(notes_in(s)), visible_endnotes), (notes_in, visible_notes)]:
            with self.subTest(read.__name__):
                result = merge(make("B"), make("BC"), current=make("AB"))
                self.assertEqual(read(result), ["Fee 30", "Cap 50", "Tax 70"])

    def test_a_note_shaded_otherwise_is_reported(self):
        result = merge(BASE, fee_note('<w:shd w:val="clear" w:fill="FF0000"/>'), current=fee_note('<w:shd w:val="clear" w:fill="00FF00"/>'))
        self.assertTrue(result.report["unplaced"])

    def test_the_same_strike_written_two_ways_is_one_note(self):
        for props in ['<w:strike w:val="1"/>', '<!-- kept --><w:strike/>']:
            with self.subTest(props):
                result = merge(BASE, fee_note(props), current=fee_note("<w:strike/>"))
                self.assertEqual((result.report["unplaced"], visible_notes(result)), ([], ["Fee 30"]))


def dated(months, changed=None):
    lines = " ".join(f"2027-{m:02}-01. Refund within {75 if m == changed else 21} days." for m in months)
    return docx(T([[lines + " End."]]))


def note_revision(number):
    return fee_note(f'<w:strike/><w:rPrChange w:id="{number}" w:author="Ed" w:date="2026-11-01T00:00:00Z"><w:rPr/></w:rPrChange>')


class LastRecheck(unittest.TestCase):
    def test_a_dated_line_keeps_its_change_when_the_dates_roll_on(self):
        for old, now, changed, expected in [((1, 2, 3), (2, 3, 4), 2, ["75", "21", "21"]), ((1, 2), (2, 3), 2, ["75", "21"]),
                                            ((1, 2, 3), (2, 3, 4), 3, ["21", "75", "21"])]:
            with self.subTest(old=old, changed=changed):
                result = merge(dated(old), dated(old, changed), current=dated(now))
                self.assertEqual(re.findall(r"within (\d+)", accepted(result)[0]), expected)

    def test_notes_added_on_both_sides_of_one_keep_the_copy_order(self):
        for make, read in [(lambda s: endnotes(notes_in(s)), visible_endnotes), (notes_in, visible_notes)]:
            for current in (None, "B"):
                with self.subTest(read.__name__, current=current):
                    result = merge(make("B"), make("ABC"), current=make(current) if current else None)
                    self.assertEqual(read(result), ["Fee 30", "Cap 50", "Tax 70"])

    def test_interleaved_typists_keep_the_copy_order(self):
        copy = terms(Del("500", "Bob"), Ins("1", "Cyd"), Ins("2", "Dee"), Ins("3", "Cyd"), " days")
        same = merge(terms("500 days"), copy, current=terms("123 days"))
        self.assertEqual((same.report["collisions"], accepted(same)), ([], ["We allow 123 days from receipt."]))
        other = merge(terms("500 days"), copy, current=terms("132 days"))
        self.assertEqual([[w["text"] for w in c["wordings"]] for c in other.report["collisions"]], [["123"]])

    def test_the_first_typist_at_a_deletion_owns_the_wording(self):
        copy = paragraph("Pay ", Ins("early ", "Dee"), "today. We allow ", Del("30 days", "Bob"),
                         Ins("60 ", "Cyd"), Ins("weeks", "Dee"), " from receipt.")
        result = merge(paragraph("Pay today. We allow 30 days from receipt."), copy,
                       current=paragraph("Pay today. We allow 45 months from receipt."))
        self.assertEqual([[(w["author"], w["text"].strip()) for w in c["wordings"]] for c in result.report["collisions"]],
                         [[("Cyd", "60 weeks")]])

    def test_a_note_differing_only_in_revision_id_is_the_same_note(self):
        result = merge(BASE, note_revision(22), current=note_revision(23))
        self.assertEqual(result.report["unplaced"], [])

    def test_an_edit_follows_the_sentence_with_pending_changes_not_a_later_copy_of_it(self):
        north, action, south, last = ("North depot accepts shipments. ", "Inspect all inbound crates before departure. ",
                                      "South depot accepts crates sealed with red tape. ", "Record the shipment.")
        copy = paragraph(north, action.replace("before", "after"), south, last)
        current = paragraph(north, Del("Inspect", "Zed"), Ins("Weigh", "Zed"), action[7:], south.replace("red", "blue"), action, last)
        result = merge(paragraph(north, action, south, last), copy, current=current)
        self.assertEqual(reject(result.docx, "Zed"), [north + action.replace("before", "after") + south.replace("red", "blue") + action + last])
