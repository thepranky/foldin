import unittest

from foldin import MergeInput, combine
from tests.fixtures import P, T, docx
from tests.test_fifth_review import accepted
from tests.test_last_review import WHEN

FEES = [["Item", "Charge", "Due"], ["Storage", "120", "monthly"], ["Handling", "250", "on demand"], ["Carriage", "75", "on delivery"], ["Insurance", "40", "yearly"], ["Packing", "15", "per crate"]]
SITES = [["Site", "Address", "Hours"], ["North works", "4 Foundry Row", "day"], ["South works", "17 Quay Street", "night"]]
OPEN = "The Supplier shall provide the Services described in the schedules."
SIGNED = "Signed by the parties."


def schedules(fees=FEES, sites_first=False, as_clauses=False):
    fee = [P("Schedule 1: Fees")] + ([P(" - ".join(row)) for row in fees] if as_clauses else [T(fees)]) + [P("Fees are exclusive of tax.")]
    site = [P("Schedule 2: Sites"), T(SITES), P("The Customer may add a site on notice.")]
    return docx(P(OPEN), *(site + fee if sites_first else fee + site), P(SIGNED))


def without(name, rows=FEES):
    return [row for row in rows if row[0] != name]


def outcome(result):
    """Clean with the row gone, or the deletion reported: anything else loses it."""
    clean = not result.report["unplaced"] and not result.report["collisions"]
    return "reported" if not clean else "struck" if not any("Carriage" in line for line in accepted(result)) else "lost"


class RowOfAMovedTable(unittest.TestCase):
    def older(self, current):
        v1 = schedules()
        return combine(("v2", current), [MergeInput("anne.docx", schedules(without("Carriage")), "Anne", "v1")], {"v1": v1, "v2": current}, when=WHEN)

    def test_a_row_deleted_in_a_copy_of_an_older_version_is_not_lost_when_the_schedules_were_swapped_since(self):
        self.assertIn(outcome(self.older(schedules(sites_first=True))), {"reported", "struck"})

    def test_a_row_deleted_in_a_copy_of_an_older_version_is_not_lost_when_the_table_became_clauses(self):
        self.assertIn(outcome(self.older(schedules(as_clauses=True))), {"reported", "struck"})

    def test_a_row_deleted_while_another_person_sorted_the_rows_is_not_lost(self):
        v1 = schedules()
        ben = schedules([FEES[0], *sorted(FEES[1:])])
        result = combine(("v1", v1), [MergeInput("ben.docx", ben, "Ben"), MergeInput("anne.docx", schedules(without("Carriage")), "Anne")], {}, when=WHEN)
        self.assertIn(outcome(result), {"reported", "struck"})


class HeadingOfAMovedBlock(unittest.TestCase):
    LINES = ["Definitions", "In this agreement the following words have the meanings set out beside them.",
             "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order.",
             "The Customer shall pay each invoice within thirty days of receiving it, without set-off or deduction.",
             "Risk in the Goods passes to the Customer on delivery and title passes on payment in full.",
             "Confidentiality and publicity", "Each party shall keep the terms of this agreement confidential for five years.",
             "Neither party may assign this agreement without the written consent of the other.",
             "A notice under this agreement must be in writing and sent to the address of the party.",
             "General", "This agreement is governed by the law of Ruritania.", "The courts of Ruritania have exclusive jurisdiction over any dispute."]

    def test_a_heading_deleted_in_a_copy_of_an_older_version_is_not_lost_when_its_block_moved_since(self):
        lines = self.LINES
        heads = {"Definitions", "Confidentiality and publicity", "General"}
        build = lambda order: docx(*(P(x, style="Heading1") if x in heads else P(x, num=1) for x in order))  # noqa: E731
        v1, v2, anne = build(lines), build(lines[:5] + lines[8:] + lines[5:8]), build(lines[:5] + lines[6:])
        result = combine(("v2", v2), [MergeInput("anne.docx", anne, "Anne", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        clean = not result.report["unplaced"] and not result.report["collisions"]
        self.assertTrue(not clean or "Confidentiality and publicity" not in accepted(result), accepted(result))


class LookAlikeTableAbove(unittest.TestCase):
    OLD = [["Item", "Charge", "Due"], ["Storage", "120", "monthly"], ["Handling", "250", "on demand"], ["Carriage", "75", "on delivery"]]
    NEW = [["Item", "Charge", "Due"], ["Storage", "130", "monthly"], ["Handling", "260", "on demand"], ["Carriage", "85", "on delivery"]]
    INTRO = "The Supplier shall charge the following fees."

    def test_a_row_added_in_a_copy_of_an_older_version_stays_in_its_table_when_a_look_alike_was_put_in_above(self):
        v1 = docx(P(self.INTRO), T(self.OLD), P(SIGNED))
        v2 = docx(P(self.INTRO), T(self.NEW), P("The fees below apply until then."), T(self.OLD), P(SIGNED))
        anne = docx(P(self.INTRO), T([*self.OLD, ["Extra", "55", "once"]]), P(SIGNED))
        result = combine(("v2", v2), [MergeInput("anne.docx", anne, "Anne", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        clean = not result.report["unplaced"] and not result.report["collisions"]
        lines = accepted(result)
        self.assertTrue(not clean or lines.index("Extra") > lines.index("The fees below apply until then."), lines)


class ThreeVersions(unittest.TestCase):
    CLAUSES = [f"Clause {k}: the {w} shall act in good faith and give notice in writing within {k + 3} days." for k, w in
               enumerate(["Supplier", "Customer", "Agent", "Guarantor", "Lender", "Borrower", "Trustee", "Landlord", "Tenant", "Broker", "Insurer", "Carrier"])]
    ADDED = "The Supplier shall hold product liability insurance of two million crowns for each claim."

    def test_a_copy_of_the_newest_version_that_cut_its_new_clause_is_not_put_on_the_one_before(self):
        c = self.CLAUSES
        house = lambda lines: [x.replace("Clause 2: the Agent", "Clause 2: the Sub-agent").replace("within 10", "within ten") for x in lines]  # noqa: E731
        v0 = docx(*map(P, [c[0].replace("good faith", "utmost good faith"), *c[1:]]))
        v1 = docx(*map(P, c))
        v2 = docx(*map(P, house(c[:4] + [self.ADDED] + c[4:])))
        cy = docx(*map(P, [x.replace("within 14", "within fourteen") for x in house(c)]))
        try:
            result = combine(("v2", v2), [MergeInput("cy.docx", cy, "Cy")], {"v0": v0, "v1": v1, "v2": v2}, when=WHEN)
        except Exception as error:  # asked which version: fine
            self.assertEqual(getattr(error, "code", None), "ambiguous_base")
            return
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v2")


class TypedOnABlankLine(unittest.TestCase):
    A = "The Supplier shall deliver the Goods to the Premises within ten Business Days of each Order."
    B = "The Customer shall pay each invoice within thirty days of receiving it, without set-off or deduction."
    C = "Risk in the Goods passes to the Customer on delivery and title passes on payment in full."
    E = "This agreement is governed by the law of Ruritania."
    NEW = "The Supplier shall insure the Goods until delivery."

    def test_a_late_copy_of_the_version_before_a_merge_that_typed_on_a_blank_line_is_matched_to_that_version(self):
        build = lambda lines: docx(*map(P, lines))  # noqa: E731
        last = "Each party shall keep the terms of this agreement confidential for five years."
        lines = [self.A, "", self.B, "", self.C, "", self.E, last]
        v1 = build(lines)
        ben = [self.A, self.NEW, *lines[2:], "This agreement may be signed in counterparts."]  # typed on the first blank line
        merged = combine(("v1", v1), [MergeInput("ben.docx", build(ben), "Ben")], {}, when=WHEN).docx
        cy = build([self.A, self.B, "", self.C, "", self.E.replace("law", "laws"), last])  # the first blank line taken out
        try:
            result = combine(("m1", merged), [MergeInput("cy.docx", cy, "Cy")], {"v1": v1, "m1": merged}, when=WHEN)
        except Exception as error:  # asked which version: fine
            self.assertEqual(getattr(error, "code", None), "ambiguous_base")
            return
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")


class ScheduleCutAndPasted(unittest.TestCase):
    SUBJECTS = ["Supplier", "Customer", "Carrier", "Insurer", "Auditor", "Agent", "Licensor", "Tenant", "Lender", "Guarantor", "Manager", "Trustee"]
    ACTS = ["deliver the Goods to the Premises", "pay each invoice in full", "keep proper records of each Order", "insure the Goods against loss",
            "inspect the Premises on notice", "give notice of any claim", "maintain the Equipment in repair", "return the Deposit on expiry",
            "repay the Loan on demand", "answer for the Debt as principal", "report to the Committee each quarter", "hold the Fund on trust"]
    WHEN_ = ["within ten Business Days", "without set-off or deduction", "for six years", "until delivery", "at reasonable times", "as soon as it can",
             "at its own cost", "within a month", "with interest", "on first demand", "in writing", "for the Beneficiaries"]

    def clause(self, k):
        return f"The {self.SUBJECTS[k]} shall {self.ACTS[k]} {self.WHEN_[k]} (clause {k + 1})."

    def test_a_copy_that_moved_a_schedule_to_the_end_is_still_a_copy(self):
        items = ["Storage", "Handling", "Carriage", "Insurance", "Packing", "Weighing", "Inspection", "Customs clearance"]
        schedule = [P("Schedule of fees"), T([["Item", "Charge", "Due"], *[[x, str(100 + 15 * k), ["monthly", "on demand"][k % 2]] for k, x in enumerate(items)]])]
        before, after = [P(self.clause(k)) for k in range(4)], [P(self.clause(4 + k)) for k in range(8)]
        v1 = docx(*before, *schedule, *after, P(SIGNED))
        ben = docx(P(self.clause(0).replace("ten Business Days", "twelve Business Days")), *before[1:], *after, *schedule, P(SIGNED))
        result = combine(("v1", v1), [MergeInput("ben.docx", ben, "Ben")], {"v1": v1}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["base_version_id"], "v1")
