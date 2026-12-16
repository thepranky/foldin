"""Combine markups: faults an independent review found, each with the smallest document that shows it."""

import io
from unittest import TestCase
from zipfile import ZipFile

from tests.fixtures import B, C, Comment, Del, Ins, Link, P, Raw, T, docx
from tests.test_carry import W, merge, notes, part, rewrite, settle, whole, words
from tests.test_clash import NUMBERING, TEXT, lines, numbered, settled

LATE = "The Supplier shall pay the Customer within 30 days of receipt."
FIRST, LAST = "The Goods are sold as seen and without any warranty.", "English law applies to this agreement and to any dispute."


def field(result, code="REF _Ref1 \\h"):
    char = '<w:r><w:fldChar w:fldCharType="{}"/></w:r>'.format
    return Raw(f'{char("begin")}<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>{char("separate")}<w:r><w:t>{result}</w:t></w:r>{char("end")}')


def simple_field(result):
    return Raw(f'<w:fldSimple w:instr=" REF _Ref1 \\h "><w:r><w:t>{result}</w:t></w:r></w:fldSimple>')


def marked(text, name="_Ref1"):
    return Raw(f'<w:bookmarkStart w:id="1" w:name="{name}"/><w:r><w:t xml:space="preserve">{text}</w:t></w:r><w:bookmarkEnd w:id="1"/>')


def inside_fields(raw):
    """New words that sit inside a live field, where Word's next update wipes them."""
    out, depth = [], 0
    for node in part(raw).iter(W + "fldChar", W + "t"):
        if node.tag == W + "fldChar" and not any(a.tag == W + "del" for a in node.iterancestors()):
            depth += {"begin": 1, "end": -1}.get(node.get(W + "fldCharType"), 0)
        elif node.tag == W + "t" and any(a.tag == W + "ins" for a in node.iterancestors()) and (depth or any(a.tag == W + "fldSimple" for a in node.iterancestors())):
            out.append(node.text)
    return out


def after(raw, accept):
    return settle(part(raw), accept)


def unplaced(result, who=None):
    return [(u["authors"][0], u["reason"], u.get("detail", "")) for u in result.report["unplaced"] if who in (None, u["authors"][0])]


class FieldTests(TestCase):
    def doc(self, *parts):
        return docx(P(*parts), P(FIRST), P(LAST))

    def test_words_after_a_cross_reference_stay_outside_it(self):
        for make in (field, simple_field):
            base = self.doc("Subject to clause ", make("2"), ", the Supplier delivers.")
            result = merge(base, ("Anne", self.doc("Subject to clause ", make("2"), " or Schedule 4", ", the Supplier delivers.")))
            self.assertEqual(inside_fields(result.docx), [])
            self.assertEqual(words(after(result.docx, True).find(f".//{W}p")), "Subject to clause 2 or Schedule 4, the Supplier delivers.")

    def test_replacing_a_cross_reference_takes_the_field_with_it(self):
        for make in (field, simple_field):
            base = self.doc("Subject to clause ", make("2"), " the Supplier delivers.")
            result = merge(base, ("Anne", self.doc("Subject to Schedule Four the Supplier delivers.")))
            self.assertEqual(inside_fields(result.docx), [])
            self.assertEqual(list(after(result.docx, True).iter(W + "instrText", W + "delInstrText", W + "fldSimple", W + "fldChar")), [])
            self.assertEqual(lines(result.docx)[0].count("Schedule Four"), 1)
            kept = after(result.docx, False)
            self.assertEqual(words(kept.find(f".//{W}p")), "Subject to clause 2 the Supplier delivers.")
            self.assertEqual(len(list(kept.iter(W + "instrText"))), 1)

    def test_a_clash_over_a_cross_reference_leaves_no_live_field(self):
        base = self.doc("Subject to clause ", field("2"), " the Supplier delivers.")
        result = merge(base, *((who, self.doc(f"Subject to {new} the Supplier delivers.")) for who, new in (("Anne", "Schedule Four"), ("Ben", "Annex Nine"))))
        self.assertEqual(len(result.report["collisions"]), 1)
        self.assertEqual(inside_fields(result.docx), [])
        self.assertEqual(list(after(result.docx, True).iter(W + "instrText", W + "fldChar")), [])

    def test_a_deleted_clause_takes_its_fields_and_symbols(self):
        symbol = Raw('<w:r><w:sym w:font="Wingdings" w:char="F0FE"/></w:r>')
        hidden = Raw('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> XE "supply" </w:instrText></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')
        result = merge(self.doc("Subject to clause ", field("2"), " the Supplier delivers.", symbol, hidden), ("Anne", docx(P(FIRST), P(LAST))))
        first = part(result.docx).find(f".//{W}p")
        left = [r for r in first.iter(W + "r") if not any(a.tag == W + "del" for a in r.iterancestors())]
        self.assertEqual(left, [])
        self.assertEqual(len(list(after(result.docx, False).iter(W + "instrText"))), 2)


class PlaceTests(TestCase):
    def test_a_new_clause_follows_the_reworded_clause_it_was_written_after(self):
        new = "Late payment shall bear interest under the clause above."
        later = LATE.replace("30", "60")
        base = docx(*(P(t) for t in (FIRST, LATE, LAST)))
        gone, both = docx(P(FIRST), P(LAST)), docx(*(P(t) for t in (FIRST, later, new, LAST)))
        self.assertEqual(lines_after(merge(base, ("Anne", both), ("Ben", gone))), [FIRST, later, new, LAST])
        only = docx(*(P(t) for t in (FIRST, later, LAST)))
        carol = docx(*(P(t) for t in (FIRST, LATE, new, LAST)))
        self.assertEqual(lines_after(merge(base, ("Anne", only), ("Ben", gone), ("Carol", carol))), [FIRST, later, new, LAST])

    def test_a_new_clause_stays_on_its_side_of_a_struck_out_one(self):
        new = "The Supplier keeps records of every payment for six years."
        struck, added = P(Del(LATE, "Ben")), P(Ins(new, "Anne"))
        base = docx(P(FIRST), P(LATE), P(LAST))
        for middle, order in (((added, struck), [FIRST, new, LATE, LAST]), ((struck, added), [FIRST, LATE, new, LAST])):
            copy = rewrite(whole(docx(P(FIRST), *middle, P(LAST))), "word/document.xml", '<w:del w:id="904" w:author="Anne"', '<w:del w:id="904" w:author="Ben"')
            result = merge(base, ("Ben", copy))
            self.assertEqual(lines(settled(result.docx, accept=["Anne"], reject=["Ben"])), order)

    def test_a_number_switched_off_stays_off(self):
        styles = '<w:style w:type="paragraph" w:styleId="Clause"><w:name w:val="Clause"/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>'
        doc = lambda *blocks: docx(*blocks, styles_xml=styles, numbering_xml=NUMBERING)  # noqa: E731
        plain = P("This paragraph introduces the clauses that come after it.", style="Clause", num=0)
        clauses = [P(FIRST, style="Clause"), P(LAST, style="Clause")]
        copy = doc(clauses[0], plain, clauses[1])
        result = merge(doc(*clauses), ("Anne", copy))
        self.assertEqual(numbered(settled(result.docx, accept=["Anne"])), numbered(copy))

    def test_a_moved_clause_that_others_refer_to_is_reported(self):
        refers = P("See clause ", field("2"), " for the time of payment in full.")
        base = docx(P(marked(LATE)), P(FIRST), refers, P(LAST))
        result = merge(base, ("Anne", docx(P(FIRST), refers, P(LAST), P(marked(LATE)))))
        self.assertEqual([(who, reason) for who, reason, _ in unplaced(result)], [("Anne", "Field change by Anne")])
        self.assertIn("cross-reference", notes(result.docx)[0])


def lines_after(result):
    return [words(p) for p in after(result.docx, True).iter(W + "p")]


class ReplacedClauseTests(TestCase):
    def test_small_words_do_not_make_two_clauses_one(self):
        old = "Each party shall take reasonable steps to mitigate any loss for which it seeks to recover from the other."
        new = "The Client shall not be required to disclose any advice that is subject to legal privilege in order to comply with this clause."
        result = merge(docx(P(FIRST), P(old), P(LAST)), ("Anne", docx(P(FIRST), P(new), P(LAST))))
        root = part(result.docx)
        self.assertEqual([words(p, True) for p in root.iter(W + "p")], ["", old, "", ""])
        self.assertEqual([words(p) for p in root.iter(W + "p")], [FIRST, "", new, LAST])


class SameWordsTests(TestCase):
    """Two people make the same change to the words, but not to how they look."""
    def both(self, anne, ben):
        base = docx(P(LATE), P(LAST), numbering_xml=NUMBERING)
        return [merge(base, *pair) for pair in ((("Anne", anne), ("Ben", ben)), (("Ben", ben), ("Anne", anne)))]

    def test_a_difference_in_looks_is_reported(self):
        doc = lambda *parts: docx(P("The Supplier shall pay the Customer within ", *parts, " days of receipt."), P(LAST), numbering_xml=NUMBERING)  # noqa: E731
        for result in self.both(doc("60"), doc(B("60"))):
            self.assertIn("Formatting change", unplaced(result)[0][1])
            self.assertIn("bold", unplaced(result)[0][2])
            self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "ins")} - {"Anne and Ben", "Ben and Anne"}, set())
        for result in self.both(doc("60"), doc("60")):
            self.assertEqual(unplaced(result), [])

    def test_a_difference_in_a_new_clause_is_reported(self):
        text = "The Supplier keeps records of every payment for six years."
        doc = lambda block: docx(P(LATE), block, P(LAST), numbering_xml=NUMBERING)  # noqa: E731
        for block, kind in ((P(B(text)), "Formatting"), (P(Link(text)), "Link"), (P(text, num=1), "Numbering")):
            for result in self.both(doc(P(text)), doc(block)):
                self.assertEqual([r.split(" change")[0] for _, r, _ in unplaced(result)], [kind])
        for result in self.both(doc(P(B(text), num=1)), doc(P(B(text[:9]), B(text[9:]), num=1))):
            self.assertEqual(unplaced(result), [])

    def test_the_same_wording_in_a_clash_reports_a_difference_in_looks(self):
        doc = lambda *parts: docx(P("The Supplier shall pay the Customer within ", *parts, " of receipt."), P(LAST))  # noqa: E731
        result = merge(doc("30 days"), ("Anne", doc("60 weeks")), ("Ben", doc(B("60 weeks"))), ("Cy", doc("90 hours")))
        self.assertEqual([(who, reason) for who, reason, _ in unplaced(result)], [("Ben", "Formatting change by Ben")])


class ClashTests(TestCase):
    def test_a_row_one_deletes_and_another_edits_stays(self):
        table = lambda *rows: docx(P(FIRST), T([["Item", "Price"], *rows]), P(LAST))  # noqa: E731
        base = table(["Widgets", "100"], ["Gadgets", "200"])
        for copies in ((("Anne", table(["Widgets", "100"])), ("Ben", table(["Widgets", "100"], ["Gadgets", "250"]))),):
            for pair in (copies, copies[::-1]):
                result = merge(base, *pair)
                self.assertIn("250", lines_after(result))
                self.assertIn("Gadgets", lines_after(result))
                self.assertEqual([(who, reason) for who, reason, _ in unplaced(result)], [("Anne", "deleted")])

    def test_somebody_elses_formatting_can_still_be_rejected(self):
        base = docx(P(LATE), P(FIRST), P(LAST))
        copy = lambda text: docx(P(text), P(FIRST), P(LAST))  # noqa: E731
        carol = docx(P(B(LATE)), P(FIRST), P(LAST))
        for ben in (copy(LATE.replace("30 days", "90 hours")), docx(P(FIRST), P(LAST))):
            result = merge(base, ("Anne", copy(LATE.replace("30 days", "60 weeks"))), ("Ben", ben), ("Carol", carol))
            chosen = part(settled(result.docx, accept=["Anne"], reject=["Carol"]))
            self.assertEqual([words(r) for r in chosen.iter(W + "r") if r.find(f"{W}rPr/{W}b") is not None and words(r)], [])

    def test_formatting_of_words_that_somebody_replaced_is_reported(self):
        doc = lambda *parts: docx(P("The Supplier shall pay within ", *parts, " of receipt."), P(FIRST), P(LAST))  # noqa: E731
        result = merge(doc("30 days"), ("Anne", doc("two months")), ("Carol", doc(B("30 days"))))
        self.assertEqual([(who, reason) for who, reason, _ in unplaced(result)], [("Carol", "Formatting change by Carol")])

    def test_a_name_inside_another_name_is_still_named(self):
        doc = lambda n: docx(P(LATE.replace("30", n)), P(LAST))  # noqa: E731
        for names in (("Smith and Jones LLP", "Jones LLP"), ("Anne and Ben", "Ben")):
            result = merge(doc("30"), (names[0], doc("60")), (names[1], doc("90")))
            chosen = settled(result.docx, accept=[names[1]], reject=[names[0]])
            self.assertEqual(lines(chosen)[0], LATE.replace("30", "90"))
            self.assertTrue(all(name in notes(result.docx)[0] for name in names))

    def test_a_clause_one_moves_and_another_edits(self):
        base = docx(*(P(t) for t in (LATE, FIRST, LAST, *TEXT)))
        result = merge(base, ("Anne", docx(*(P(t) for t in (FIRST, LAST, *TEXT, LATE)))), ("Ben", docx(*(P(t) for t in (LATE.replace("30", "90"), FIRST, LAST, *TEXT)))))
        self.assertIn("Anne moved this clause, so it is also in its new place. Keep only one of the two.", notes(result.docx)[0])

    def test_blank_lines_beside_new_clauses_are_no_deletion(self):
        doc = lambda *new: docx(P(FIRST), *(P(t) for t in new), P(LAST))  # noqa: E731
        result = merge(doc(), ("Anne", doc("", "The Supplier keeps records for six years.")), ("Ben", doc("", "Any dispute goes to an expert first.")))
        self.assertNotIn("deleted it", notes(result.docx)[0])
        self.assertEqual(merge(doc(), ("Anne", doc("")), ("Ben", doc("Any dispute goes to an expert first."))).report["collisions"], [])


class FileTests(TestCase):
    def test_a_changed_line_break_or_tab_is_counted(self):
        line = Raw("<w:r><w:br/></w:r>")
        base = docx(P("Signed by the Supplier", " and the Customer"), P(LAST))
        result = merge(base, ("Anne", docx(P("Signed by the Supplier", line, "and the Customer"), P(LAST))))
        self.assertEqual(result.report["inputs"][0]["spacing"], 1)
        self.assertEqual(merge(base, ("Anne", base)).report["inputs"][0]["spacing"], 0)

    def test_files_it_cannot_read_are_refused_in_words(self):
        from foldin import MergeError

        good = docx(P(LATE), P(LAST))
        bad = {
            "strict": rewrite(good, "word/document.xml", "http://schemas.openxmlformats.org/wordprocessingml/2006/main", "http://purl.oclc.org/ooxml/wordprocessingml/main", 99),
            "entity": rewrite(good, "word/document.xml", "<w:document", '<!DOCTYPE x [<!ENTITY a "b">]><w:document'),
            "comment": rewrite(good, "word/document.xml", "<w:body><w:p>", '<w:body><w:p><w:commentRangeStart w:id="x"/>'),
            "id": rewrite(good, "word/document.xml", "<w:p>", '<w:p w14:paraId="nope">'),
        }
        at = good.index(b"word/document.xml") + 60
        bad["zip"] = good[:at] + bytes(b ^ 255 for b in good[at:at + 40]) + good[at + 40:]
        for name, raw in bad.items():
            with self.subTest(name):
                for base, copy in ((good, raw), (raw, good)):
                    with self.assertRaises(MergeError):
                        merge(base, ("Anne", copy))

    def test_a_comment_without_a_paragraph_goes_in(self):
        copy = docx(P(C(1, LATE)), P(LAST), comments=[Comment(1, "Anne", "x")])
        with ZipFile(io.BytesIO(copy)) as archive:
            text = archive.read("word/comments.xml").decode()
        start, end = text.index("<w:p"), text.index("</w:comment>")
        copy = rewrite(copy, "word/comments.xml", text[start:end], "")
        result = merge(docx(P(LATE), P(LAST), comments=[Comment(0, "Sam", "Hello")]), ("Anne", copy))
        self.assertEqual(len(part(result.docx, "word/comments.xml")), 2)

    def test_marks_come_first_in_a_paragraph_marks_properties(self):
        bold = lambda text: docx(P(text), P(LAST))  # noqa: E731
        base = rewrite(bold(LATE), "word/document.xml", "<w:p>", "<w:p><w:pPr><w:rPr><w:b/><w:sz w:val=\"20\"/></w:rPr></w:pPr>")
        result = merge(base, ("Anne", docx(P(LAST))))
        self.assertEqual([c.tag for c in part(result.docx).find(f".//{W}pPr/{W}rPr")], [W + "del", W + "b", W + "sz"])
