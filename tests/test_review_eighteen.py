"""Cases the eighteenth full review found."""
import unittest
from copy import deepcopy

from lxml import etree

from foldin import MergeInput, combine
from tests.fixtures import C, Comment, Del, Ins, P, T, docx
from tests.test_closing_review import controls, deposit, headers, sited
from tests.test_fifth_review import put, reject
from tests.test_final_review import paragraph, ranges, timing
from tests.test_fourth_review import D, merge, xml
from tests.test_last_review import W14, W15, WHEN, W, doubled, words


class Credit(unittest.TestCase):
    def test_side_by_side_replacements_stay_each_their_own_beside_a_change_still_open_in_the_base(self):
        base = paragraph("The ", Ins("lead ", "Legal"), "supplier shall pay GBP 500 net on completion.")
        copy = paragraph("The ", Ins("lead ", "Legal"), "supplier shall pay ", Del("GBP 500", "Ben"), Ins("GBP 750", "Ben"), " ",
                         Del("net", "Cara"), Ins("gross", "Cara"), " on completion.")
        result = merge(base, copy)
        self.assertEqual(words(result.docx, "Ben"), "The lead supplier shall pay GBP 500 gross on completion.")
        self.assertEqual(words(result.docx, "Cara"), "The lead supplier shall pay GBP 750 net on completion.")


class BaseChoice(unittest.TestCase):
    def test_the_same_word_struck_in_another_clause_does_not_say_which_version_a_copy_came_from(self):
        pay, cure = "Invoices must be paid within 30 calendar days after receipt.", "A breach must be remedied within 30 calendar days after notice."
        audit = "The lender may inspect all payroll records on request."

        def struck(clause):
            a, b = clause.split("calendar ")
            return P(a, Del("calendar ", "Anne"), b)

        old = docx(P(pay), P(cure))
        now = docx(struck(pay), P(cure), P(audit))
        result = combine(("now", now), [MergeInput("anne.docx", docx(P(pay), struck(cure)), "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "old")

    def test_a_very_short_order_with_a_term_amended_and_a_rate_sheet_attached_is_a_copy(self):
        terms = ["Cedar Wharf storage order", "Minimum volume is 800 pallets.", "Payment within 30 days.", "Schedule A. Rates"]
        amended = [*terms[:2], "Payment within 45 days.", terms[3]]
        sheet = T([[f"Zone {n}", "Overnight storage", f"GBP {n + 10} per pallet"] for n in range(1, 13)])
        result = combine(("now", docx(*map(P, terms))), [MergeInput("anne.docx", docx(*map(P, amended), sheet), "Anne")], {}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")


def schedules(sites, amount, faster=None):
    """A heading and a table of services for each depot, ``faster``'s inspection within 12 hours."""
    blocks = [P("The following rates apply separately at each depot.")]
    for site in sites:
        blocks += [P(f"Storage schedule for {site}"),
                   T([[service, f"GBP {amount}", "12 hours" if (site, service) == (faster, "Inspection") else "24 hours"]
                      for service in ("Collection", "Inspection", "Delivery")])]
    return docx(*blocks, P("End."))


class Tables(unittest.TestCase):
    def test_a_change_in_one_of_several_alike_tables_since_repriced_with_a_depot_added_and_one_retired_stays_with_its_depot(self):
        old, now = schedules(["Lake", "Fen", "Dale"], 500), schedules(["Ridge", "Lake", "Fen"], 600)
        result = combine(("now", now), [MergeInput("anne.docx", schedules(["Lake", "Fen", "Dale"], 500, "Fen"), "Anne")], {"old": old}, when=WHEN)
        self.assertEqual(reject(result.docx, "Nobody"), reject(schedules(["Ridge", "Lake", "Fen"], 600, "Fen"), "Nobody"))

    def test_a_table_whose_line_before_was_moved_in_front_of_another_table_is_not_paired_by_that_line(self):
        from types import SimpleNamespace

        from foldin.structure import _aligned_by_name, _Labelled

        def tables(*pairs):
            return [_Labelled(SimpleNamespace(text=rows), f"{label}\n{rows}", label) for label, rows in pairs]

        lake, fen = "Deliver order. Clause audit. Clause. Party. Deliver term buyer. Warranty.", "Warranty. Liability risk premises. May. Breach order."
        base = tables(("Rates at Lake apply each month.", lake), ("Rates at Fen apply each quarter.", fen))
        copy = tables(("Rates at Fen apply each quarter.", lake.rsplit(" Deliver", 1)[0]), ("Further rates apply on request.", fen))
        found = _aligned_by_name(base, copy, lambda x: x.label, body_of=lambda x: x.table.text)
        self.assertEqual([(a, b and b.table.text, c and c.table.text) for a, b, c in found if a == "pair"],
                         [("pair", base[0].table.text, copy[0].table.text), ("pair", base[1].table.text, copy[1].table.text)])


class Sections(unittest.TestCase):
    def test_a_header_changed_in_one_of_several_alike_sections_stays_with_its_section_when_a_section_was_added_before_it(self):
        says = "Serve notices on {owner} at the East office."
        old = sited(["Lake", "Fen", "Dale"], says=says)
        now = sited(["Lake", "Ridge", "Fen", "Dale"], says=says)
        result = combine(("now", now), [MergeInput("anne.docx", sited(["Lake", "Fen", "Dale"], kit="Fen", says=says), "Anne")], {"old": old},
                         when=WHEN)
        self.assertEqual(headers(result.docx), headers(sited(["Lake", "Ridge", "Fen", "Dale"], kit="Fen", says=says)))


def two_notes(first, second, rest=""):
    """"The insurer covers" ``first``, the first footnote, ``second``, the second, and the rest of the clause."""
    data = docx(P("The insurer covers ", first, second, rest + " risks for the policy period."),
                footnotes=["Subject to the premises limit.", "Excluding international carriage."])
    root = xml(data)
    clause = next(root.iter(W + "p"))
    marks = [m.getparent() for m in clause.iter(W + "footnoteReference")]
    text, wanted = "", ["The insurer covers " + first, "The insurer covers " + first + second]
    for run in clause.findall(W + "r"):
        if run in marks:
            continue
        text += "".join(t.text or "" for t in run.iter(W + "t"))
        while wanted and text == wanted[0]:
            run.addnext(marks.pop(0))
            wanted.pop(0)
            run = run.getnext()
    return put(data, D, root)


def noted_words(data):
    """The first clause, changes accepted, with [n] for each footnote number."""
    from tests.test_carry import settle

    clause = next(settle(xml(data), True).iter(W + "p"))
    out = ""
    for node in clause.iter(W + "t", W + "footnoteReference"):
        out += node.text or "" if node.tag == W + "t" else f"[{node.get(W + 'id')}]"
    return out


class Notes(unittest.TestCase):
    def test_two_notes_of_a_rewritten_clause_stay_after_the_words_the_copy_has_them_after(self):
        base, copy = two_notes("storage", " and transit"), two_notes("warehousing", " plus haulage", " and unloading")
        self.assertEqual(noted_words(copy), "The insurer covers warehousing[1] plus haulage[2] and unloading risks for the policy period.")
        self.assertEqual(noted_words(merge(base, copy).docx), noted_words(copy))


class Controls(unittest.TestCase):
    def test_words_put_at_the_start_of_a_bookmarked_control_go_inside_both(self):
        def cap(amount):
            root = xml(deposit("GBP ", amount))
            held = list(root.iter(W + "sdt"))[1]
            held.addprevious(etree.Element(W + "bookmarkStart", {W + "id": "9", W + "name": "Amount"}))
            held.addnext(etree.Element(W + "bookmarkEnd", {W + "id": "9"}))
            return put(paragraph("x"), D, root)

        self.assertEqual(controls(merge(cap("500"), cap("1,500")).docx), ["GBP ", "1,500"])


class Comments(unittest.TestCase):
    def test_a_comment_starting_part_way_through_new_words_keeps_its_start_when_another_copy_changes_words_it_covers(self):
        def terms(days, added=""):
            if not added:
                return docx(P(f"The tenant must pay rent to the landlord within {days} days of demand."))
            return docx(P("The tenant must pay all outstanding ", C(0, f"service charges and rent to the landlord within {days}"), " days of demand."),
                        comments=[Comment(0, "Anne", "Is this the deadline for service charges?")])

        base = terms(30)
        for copies in ([terms(30, True), terms(45)], [terms(45), terms(30, True)]):
            inputs = [MergeInput(f"copy{n}.docx", data, "Anne" if n == 0 else "Ben") for n, data in enumerate(copies)]
            result = combine(("now", base), inputs, {}, when=WHEN)
            self.assertEqual(ranges(result.docx), ["service charges and rent to the landlord within 45"])

    def test_a_reply_to_one_of_two_alike_comments_is_not_the_reply_the_current_version_has_under_the_other(self):
        base, now = doubled(timing(on=0)), doubled(timing(on=0, reply=True))  # the current version answers the second
        root = xml(now)
        for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):  # on the words its question is on
            node = next(n for n in root.iter(W + tag) if n.get(W + "id") == "7")
            node = node.getparent() if tag == "commentReference" else node
            twin = deepcopy(node)
            next(twin.iter(W + tag)).set(W + "id", "2")
            node.addnext(twin)
        now = put(now, D, root)
        root, comments, extended = xml(now), xml(now, "word/comments.xml"), xml(now, "word/commentsExtended.xml")
        for node in root.iter(W + "commentRangeStart", W + "commentRangeEnd", W + "commentReference"):
            if node.get(W + "id") == "2":
                node.set(W + "id", "4")  # the copy's own reply, numbered afresh
        reply = next(c for c in comments if c.get(W + "id") == "2")
        reply.set(W + "id", "4")
        reply.find(W + "p").set(W14 + "paraId", "00000014")
        for row in extended:
            if row.get(W15 + "paraIdParent"):
                row.set(W15 + "paraIdParent", "10000001")  # answering the first question
                row.set(W15 + "paraId", "00000014")
        copy = put(put(put(now, D, root), "word/comments.xml", comments), "word/commentsExtended.xml", extended)
        root = xml(now)
        last = [t for t in root.iter(W + "t") if t.text and t.text.strip()][-1]
        last.text += " Further terms apply."  # the current version has moved on
        now = put(now, D, root)
        result = combine(("now", now), [MergeInput("anne.docx", copy, "Anne")], {"old": base}, when=WHEN)
        parents = [r.get(W15 + "paraIdParent") for r in xml(result.docx, "word/commentsExtended.xml") if r.get(W15 + "paraIdParent")]
        self.assertEqual(sorted(parents), ["00000013", "10000001"])


class Counts(unittest.TestCase):
    def test_an_ordinary_comment_by_whoever_signs_the_merge_taken_out_is_counted(self):
        base = docx(P("Terms."), P("Allow ", C(0, "30"), " days."), comments=[Comment(0, "Lee", "Confirm timing.")])
        result = combine(("now", base), [MergeInput("anne.docx", docx(P("Terms."), P("Allow 30 days.")), "Anne")], {}, when=WHEN, signed="Lee")
        self.assertEqual(result.report["inputs"][0]["comments_removed"], 1)


class Speed(unittest.TestCase):
    def test_a_word_changed_in_every_one_of_many_sections_takes_about_as_long_as_across_pages(self):
        import time

        def schedules(word, sections):
            blocks = []
            clauses = ["The log must include the vehicle registration, identity of the driver and the time of each gate check.",
                       "The gate must be staffed during opening hours. Drivers must be issued with photo identification before entry.",
                       "If any consignment is damaged, the manager shall record its condition and notify the owner within one working day.",
                       "Night access is permitted only with prior written approval. The security desk must keep a copy of that approval.",
                       "Unless the parties agree otherwise in writing, each party must bear its own costs of complying with this schedule."]
            for n in range(1, 97):
                blocks += [P(f"Schedule {n}. Services at depot {n:03d}"),
                           P(f"The {word} shall keep a daily log of arrivals and departures at depot {n:03d}."),
                           P(f"The charge for an inspection outside opening hours is GBP {100 + n} per visit, exclusive of tax."), *map(P, clauses)]
            root = xml(docx(*blocks, header="Private"))
            size = 3 + len(clauses)
            for k, para in enumerate(root.iter(W + "p")):
                if k % size == size - 1 and k < size * 96 - 1:
                    properties = etree.SubElement(para, W + "pPr")
                    para.insert(0, properties)
                    etree.SubElement(properties, W + "sectPr" if sections else W + "pageBreakBefore")
            return put(docx(*blocks, header="Private"), D, root)

        took = {}
        for sections in (False, True):
            base, copy = schedules("Contractor", sections), schedules("Operator", sections)
            start = time.perf_counter()
            combine(("now", base), [MergeInput("anne.docx", copy, "Anne")], {}, when=WHEN)
            took[sections] = time.perf_counter() - start
        self.assertLess(took[True], 4 * took[False] + 0.5, took)
