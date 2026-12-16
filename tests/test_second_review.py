"""Combine markups: faults a second independent review found, each with the smallest document that shows it."""

import io
import re
from unittest import TestCase
from zipfile import ZipFile

from lxml import etree

from foldin import MergeError
from tests.fixtures import P, docx
from tests.test_carry import W, merge, notes, part, settle, words
from tests.test_clash import NUMBERING

A = "The Supplier shall deliver the Goods to the warehouse on time."
L = "The Supplier shall pay the Customer within 30 days of receipt."
Y = "Any dispute shall go to the courts of England and Wales."
Z = "Notices shall be sent by post to the registered office."
N = "Late payment shall bear interest at four per cent a year."
LIST = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
BY = 'w:author="Anne" w:date="2026-11-01T00:00:00Z"'


def run(text, tag="t"):
    return f'<w:r><w:{tag} xml:space="preserve">{text}</w:{tag}></w:r>'


def para(*inner, mark="", numbered=True):
    mark = f'<w:rPr><w:{mark} w:id="{id(mark) % 9973 + 3000}" {BY}/></w:rPr>' if mark else ""
    return f'<w:p><w:pPr>{LIST if numbered else ""}{mark}</w:pPr>{"".join(i if i.startswith("<") else run(i) for i in inner if i)}</w:p>'


def moved(kind, text, number):
    """Words moved with tracking, as Word writes them: named ranges, and ordinary w:t in the old place."""
    return (f'<w:{kind}RangeStart w:id="{number}" w:name="move1" {BY}/><w:{kind} w:id="{number + 1}" {BY}>{run(text)}</w:{kind}>'
            f'<w:{kind}RangeEnd w:id="{number}"/>')


def change(raw, name, edit):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            target.writestr(info, edit(data.decode()).encode() if info.filename == name else data)
    return out.getvalue()


def doc(*blocks, **parts):
    return change(docx(P("@"), numbering_xml=NUMBERING, **parts), "word/document.xml",
                  lambda xml: re.sub(r"<w:p>.*</w:p>", lambda _: "".join(b if b.startswith("<") else para(b) for b in blocks), xml, count=1, flags=re.S))


def lines(root):
    return [words(p) for p in root.iter(W + "p")]


def accepted(result, yes=True):
    return lines(settle(part(result.docx), yes))


def table(*rows):
    cell = lambda c: f'<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr>{c if c.startswith("<") else para(c, numbered=False)}</w:tc>'  # noqa: E731
    return '<w:tbl><w:tblPr/><w:tblGrid/>' + "".join(f"<w:tr>{''.join(map(cell, r))}</w:tr>" for r in rows) + "</w:tbl>"


class MoveTests(TestCase):
    def test_a_clause_moved_with_tracking_is_in_one_place(self):
        current = doc(A, L, Y, Z)
        copy = doc(A, para(moved("moveFrom", L, 700), mark="moveFrom"), Y, para(moved("moveTo", L, 710), mark="moveTo"), Z)
        result = merge(current, ("Anne", copy))
        self.assertEqual(accepted(result), [A, Y, L, Z])
        self.assertEqual(accepted(result, False), [A, L, Y, Z])
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "ins", W + "del")}, {"Anne"})
        self.assertNotIn(b"moveTo", etree.tostring(part(result.docx)))

    def test_words_moved_within_a_sentence(self):
        old = "The Supplier shall, acting reasonably, deliver the Goods to the Customer."
        copy = doc(A, para("The Supplier shall, ", moved("moveFrom", "acting reasonably, ", 700), "deliver the Goods ",
                           moved("moveTo", "acting reasonably, ", 710), "to the Customer."), Z)
        result = merge(doc(A, old, Z), ("Anne", copy))
        self.assertEqual(accepted(result)[1], "The Supplier shall, deliver the Goods acting reasonably, to the Customer.")
        self.assertEqual(accepted(result, False)[1], old)

    def test_a_move_still_open_in_the_current_version_stays_as_it_is(self):
        open_move = lambda last: doc(A, para(moved("moveFrom", L, 700), mark="moveFrom"), Y, para(moved("moveTo", L, 710), mark="moveTo"), last)  # noqa: E731
        result = merge(open_move(Z), ("Ben", open_move(Z.replace("post", "courier"))))
        xml = etree.tostring(part(result.docx)).decode()
        self.assertEqual([xml.count(f"<w:{k} ") for k in ("moveFromRangeStart", "moveToRangeStart", "moveFromRangeEnd")], [1, 1, 1])
        self.assertEqual(accepted(result)[-1], Z.replace("post", "courier"))


class ControlTests(TestCase):
    def test_a_new_clause_inside_a_content_control_stays_in_place(self):
        for start, end in (('<w:sdt><w:sdtPr><w:id w:val="7"/></w:sdtPr><w:sdtContent>', "</w:sdtContent></w:sdt>"), ('<w:customXml w:element="x">', "</w:customXml>")):
            wrap = lambda *texts: start + "".join(map(para, texts)) + end  # noqa: B023, E731
            result = merge(doc(wrap(A, L, Y, Z)), ("Anne", doc(wrap(A, N, L, Y, Z))))
            self.assertEqual(accepted(result), [A, N, L, Y, Z])

    def test_a_new_clause_after_a_content_control_stays_outside_it(self):
        wrap = lambda *texts: '<w:sdt><w:sdtContent>' + "".join(map(para, texts)) + "</w:sdtContent></w:sdt>"  # noqa: E731
        result = merge(doc(wrap(A, L), Y, Z), ("Anne", doc(wrap(A, L), N, Y, Z)))
        self.assertEqual(accepted(result), [A, L, N, Y, Z])
        new = next(p for p in part(result.docx).iter(W + "p") if words(p) == N)
        self.assertEqual(new.getparent().tag, W + "body")


class PlaceTests(TestCase):
    def test_a_new_clause_stays_under_its_heading_when_a_later_one_like_it_is_struck_out(self):
        for heading in ("Confidentiality", "[Reserved]", ""):
            gone = para(f'<w:del w:id="801" {BY}>{run(heading, "delText")}</w:del>' if heading else "", mark="del")
            new = para(f'<w:ins w:id="802" {BY}>{run(N)}</w:ins>', mark="ins")
            result = merge(doc(A, para(heading), L, para(heading), Y, Z), ("Anne", doc(A, para(heading), new, L, gone, Y, Z)))
            self.assertEqual(accepted(result), [A, heading, N, L, Y, Z])


class RowTests(TestCase):
    ROWS = (("Alpha goods", "1"), ("Beta goods", "2"), ("Gamma goods", "3"))

    def doc(self, *rows):
        return doc(A, table(*rows), Z)

    def test_a_row_stays_when_somebody_adds_a_paragraph_in_it(self):
        one, two, three = self.ROWS
        both = (para("Beta goods", numbered=False) + para("including spare parts", numbered=False), "2")
        result = merge(self.doc(*self.ROWS), ("Anne", self.doc(one, three)), ("Ben", self.doc(one, both, three)))
        self.assertIn("including spare parts", accepted(result))
        self.assertEqual([(u["authors"], u["reason"]) for u in result.report["unplaced"]], [(["Anne"], "deleted")])

    def test_a_row_stays_when_somebody_edits_a_cell_that_changed_since(self):
        one, two, three = self.ROWS
        result = merge(self.doc(*self.ROWS), ("Anne", self.doc(one, three)), ("Ben", self.doc(one, ("Beta goods", "25"), three)),
                       current=self.doc(one, ("Beta goods", "20"), three))
        self.assertEqual(list(part(result.docx).iterfind(f".//{W}trPr/{W}del")), [])
        self.assertIn("25", accepted(result))
        self.assertEqual([(u["authors"], u["reason"]) for u in result.report["unplaced"]], [(["Anne"], "deleted")])

    def test_a_new_row_or_clause_after_a_deleted_row_does_not_keep_it(self):
        one, two, three = self.ROWS
        result = merge(self.doc(*self.ROWS), ("Anne", self.doc(one, two)), ("Ben", doc(A, table(*self.ROWS), N, Z)))
        self.assertNotIn("Gamma goods", accepted(result))
        self.assertIn(N, accepted(result))
        self.assertEqual(result.report["unplaced"], [])


class AlreadyThereTests(TestCase):
    def test_deleting_a_clause_that_changed_since_leaves_no_empty_number(self):
        later = L.replace("30", "60")
        result = merge(doc(A, L, Y), ("Anne", doc(A, Y)), current=doc(A, later, Y))
        self.assertEqual(accepted(result), [A, Y])
        self.assertEqual(accepted(result, False), [A, later, Y])
        self.assertIn("This text has changed since Anne saw it", notes(result.docx)[0])

    def test_a_clause_the_current_version_already_has_is_not_added_again(self):
        result = merge(doc(A, L, Y), ("Anne", doc(A, N, L, Y)), current=doc(A, N, L, Y))
        self.assertEqual(accepted(result), [A, N, L, Y])
        self.assertEqual(result.report["inputs"][0]["duplicates"], 1)

    def test_a_clause_the_current_version_has_elsewhere_is_still_offered(self):
        result = merge(doc(A, L, Y, Z), ("Anne", doc(A, N, L, Y, Z)), current=doc(A, L, Y, N, Z))
        self.assertEqual(accepted(result), [A, N, L, Y, N, Z])

    def test_an_edit_the_current_version_already_has_is_no_clash(self):
        later = L.replace("30", "60")
        result = merge(doc(A, L, Y), ("Anne", doc(A, later, Y.replace("courts", "tribunals"))), current=doc(A, later, Y))
        self.assertEqual(result.report["collisions"], [])
        self.assertEqual(result.report["inputs"][0]["duplicates"], 1)
        self.assertEqual(accepted(result), [A, later, Y.replace("courts", "tribunals")])


class FileTests(TestCase):
    def test_damaged_parts_are_refused_in_words(self):
        good, half = doc(A, L), lambda xml: xml[:len(xml) // 2]
        no_body = lambda xml: re.sub(r"<w:body>.*</w:body>", "", xml, flags=re.S)  # noqa: E731
        for name, edit in (("[Content_Types].xml", half), ("word/_rels/document.xml.rels", half), ("word/numbering.xml", half), ("word/document.xml", no_body)):
            bad = change(good, name, edit)
            for base, copy in ((bad, good), (good, bad)):
                with self.subTest(name), self.assertRaises(MergeError):
                    merge(base, ("Anne", copy))

    def test_a_bad_paragraph_id_in_a_comment_is_refused_in_words(self):
        from tests.fixtures import C, Comment

        good = docx(P(C(1, A)), P(L), comments=[Comment(1, "Sam", "Please check")])
        bad = change(good, "word/comments.xml", lambda xml: re.sub(r'paraId="[^"]*"', 'paraId="XYZ"', xml))
        with self.assertRaises(MergeError):
            merge(bad, ("Anne", good))


class NoteTests(TestCase):
    def test_a_footnote_added_to_a_clause_a_colleague_deletes_is_reported(self):
        ref = '<w:r><w:footnoteReference w:id="1"/></w:r>'
        result = merge(doc(A, L, Y), ("Anne", doc(A, Y)), ("Ben", doc(A, para(L, ref), Y, footnotes=("Ben's new note.",))))
        self.assertEqual([(u["authors"], u["reason"], u["snippet"]) for u in result.report["unplaced"]], [(["Ben"], "New footnote by Ben", "Ben's new note.")])
        self.assertEqual(list(settle(part(result.docx), True).iter(W + "footnoteReference")), [])


BOLD = "<w:r><w:rPr><w:b/></w:rPr><w:t>{}</w:t></w:r>"
MORE = "Records shall be kept for six years after the term ends."


def reasons(result):
    return [(u["authors"], u["reason"]) for u in result.report["unplaced"]]


class GapTests(TestCase):
    """A gap between two clauses where the current version already has some of what a copy adds."""

    def test_new_clauses_keep_their_order_around_one_the_current_version_has(self):
        for theirs, ours, expected in (([N, MORE], [N], [N, MORE]), ([N, MORE], [MORE], [N, MORE]), (["Data protection", "", MORE], ["Data protection", ""], ["Data protection", "", MORE]),
                                       ([N, MORE, Z], [N, Z], [N, MORE, Z])):
            with self.subTest(ours=ours):
                result = merge(doc(A, L, Y), ("Anne", doc(A, *theirs, L, Y)), current=doc(A, *ours, L, Y))
                self.assertEqual(accepted(result), [A, *expected, L, Y])
                self.assertEqual(accepted(result, False), [A, *ours, L, Y])
                self.assertEqual(result.report["inputs"][0]["duplicates"], len(ours))

    def test_a_row_the_current_version_already_has_is_not_added_again(self):
        one, two, three = RowTests.ROWS
        grid = lambda *rows: doc(A, table(*rows), Z)  # noqa: E731
        result = merge(grid(one), ("Anne", grid(one, two, three)), current=grid(one, two))
        self.assertEqual(accepted(result), [A, *one, *two, *three, Z])
        self.assertEqual(result.report["inputs"][0]["duplicates"], 1)

    def test_formatting_the_current_version_has_too_is_not_reported(self):
        start, end = L.split("30")
        edited = lambda look: doc(A, para(start, look.format("60"), end), Y)  # noqa: E731
        plain = "<w:r><w:t>{}</w:t></w:r>"
        for current, expected in ((BOLD, []), (plain, [(["Anne"], "Formatting change by Anne")])):
            result = merge(doc(A, L, Y), ("Anne", edited(BOLD)), current=edited(current))
            self.assertEqual(reasons(result), expected)


class StruckTests(TestCase):
    """The current version holds a clause that is struck out but not yet settled."""
    CURRENT = (A, para(f'<w:del w:id="801" {BY}>{run(L, "delText")}</w:del>', mark="del"), Y, Z)

    def test_a_clause_put_back_is_reported_and_not_joined_to_the_next(self):
        result = merge(doc(*self.CURRENT), ("Ben", doc(A, L, Y, Z)))
        self.assertEqual(accepted(result), [A, Y, Z])
        self.assertEqual([(u["authors"], u["snippet"]) for u in result.report["unplaced"]], [(["Ben"], L)])

    def test_an_edit_made_before_it_was_struck_out_is_reported(self):
        result = merge(doc(A, L, Y, Z), ("Ben", doc(A, L.replace("30", "60"), Y, Z)), current=doc(*self.CURRENT))
        self.assertEqual(accepted(result), [A, Y, Z])
        self.assertEqual([(u["authors"], u["snippet"]) for u in result.report["unplaced"]], [(["Ben"], L.replace("30", "60"))])

    def test_an_unchanged_copy_or_the_same_deletion_gives_no_note(self):
        for base, copy in ((self.CURRENT, self.CURRENT), (self.CURRENT, (A, Y, Z)), ((A, L, Y, Z), (A, Y, Z))):
            result = merge(doc(*base), ("Ben", doc(*copy)), current=doc(*self.CURRENT))
            self.assertEqual((reasons(result), result.report["collisions"], notes(result.docx)), ([], [], []))


class NestedRowTests(TestCase):
    INNER = (("Alpha goods", "1"), ("Beta goods", "2"), ("Gamma goods", "3"))

    def doc(self, inner, outer=True):
        rows = [(para("Outer", numbered=False), table(*inner) + para("", numbered=False))] if outer else []
        return doc(A, table(*rows, ("Row two", "value")), Z)

    def test_the_outer_row_stays_when_somebody_adds_a_row_inside_it(self):
        result = merge(self.doc(self.INNER), ("Anne", self.doc(self.INNER, False)), ("Ben", self.doc((*self.INNER, ("Delta goods", "4")))))
        self.assertIn("Delta goods", accepted(result))
        self.assertEqual(reasons(result), [(["Anne"], "deleted")])

    def test_a_row_deleted_inside_a_deleted_row_does_not_stop_the_merge(self):
        result = merge(self.doc(self.INNER), ("Anne", self.doc(self.INNER, False)), ("Ben", self.doc(self.INNER[:2])))
        self.assertEqual(accepted(result), [A, "Row two", "value", Z])
        self.assertEqual(reasons(result), [(["Ben"], "deleted")])


class MovedSinceTests(TestCase):
    def test_the_note_says_that_a_moved_clause_has_its_earlier_wording(self):
        result = merge(doc(A, L, Y, Z, MORE), ("Anne", doc(A, Y, Z, L, MORE)), current=doc(A, L.replace("30", "60"), Y, Z, MORE))
        self.assertIn("Anne moved this clause, so it is also in its new place, with its earlier wording.", notes(result.docx)[0])


class EdgeTests(TestCase):
    def test_new_clauses_inside_and_just_after_a_control_each_go_where_they_were_written(self):
        wrap = lambda *texts: "<w:sdt><w:sdtContent>" + "".join(map(para, texts)) + "</w:sdtContent></w:sdt>"  # noqa: E731
        inside, outside = ("Ben", doc(wrap(A, L, MORE), Y, Z)), ("Anne", doc(wrap(A, L), N, Y, Z))
        for copies in ((inside, outside), (outside, inside)):
            result = merge(doc(wrap(A, L), Y, Z), *copies)
            self.assertEqual(accepted(result), [A, L, MORE, N, Y, Z])
            holder = {words(p): p.getparent().tag for p in part(result.docx).iter(W + "p")}
            self.assertEqual((holder[MORE], holder[N]), (W + "sdtContent", W + "body"))


class ReplyTests(TestCase):
    def test_a_reply_joins_the_comment_on_its_own_clause(self):
        from foldin.reading import read_docx
        from tests.fixtures import C, Comment

        same = [Comment(1, "Sam", "We usually see a cap here."), Comment(2, "Sam", "We usually see a cap here.")]
        build = lambda *more: docx(P(C(1, A)), P(C(2, L)), P(Y), comments=[*same, *more])  # noqa: E731
        result = merge(build(), ("Anne", build(Comment(3, "Anne", "Agreed.", parent=2))))
        comments = read_docx(result.docx).comments
        reply = next(c for c in comments if c.text == "Agreed.")
        parent = next(c for c in comments if c.id == reply.parent_id)
        self.assertEqual(parent.para_key, "body:1")

    def test_a_reply_numbered_before_its_comment_stays_a_reply(self):
        from foldin.reading import read_docx
        from tests.fixtures import C, Comment

        copy = docx(P(A), P(C(8, L)), comments=[Comment(7, "Anne", "Agreed.", parent=8), Comment(8, "Sam", "Is this right?")])
        ids = {c.text: c for c in read_docx(merge(docx(P(A), P(L)), ("Anne", copy)).docx).comments}
        self.assertEqual(ids["Agreed."].parent_id, ids["Is this right?"].id)
