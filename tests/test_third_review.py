"""Faults an independent review found before the first release, each with the smallest document that shows it."""

import random
import re
import time
from itertools import count
from unittest import TestCase

from foldin.reading import read_docx
from tests.fixtures import C, Comment, Del, Ins, P, docx
from tests.test_carry import W, merge, notes, part, settle
from tests.test_second_review import A, L, N, Y, Z, accepted, change, doc, lines, run, table

MORE = "Each party shall keep the other's secrets safe for ever."
IDS = count(5000)


def by(who):
    return f'w:id="{next(IDS)}" w:author="{who}" w:date="2026-11-01T00:00:00Z"'


def new(text, who="Anne"):
    return f"<w:ins {by(who)}>{run(text)}</w:ins>"


def gone(text, who="Anne"):
    return f'<w:del {by(who)}>{run(text, "delText")}</w:del>' if text else ""


def para(*inner, mark="", who="Anne", before=""):
    mark = f"<w:rPr><w:{mark} {by(who)}/></w:rPr>" if mark else ""
    return f'<w:p><w:pPr>{before}{mark}</w:pPr>{"".join(i if i.startswith("<") else run(i) for i in inner if i)}</w:p>'


def struck(text, who="Anne"):
    return para(gone(text, who), mark="del", who=who)


def added(text, who="Anne"):
    return para(new(text, who), mark="ins", who=who)


def move(kind, text, who="Anne"):
    number = next(IDS)
    attributes = f'w:author="{who}" w:date="2026-11-01T00:00:00Z"'
    return (f'<w:p><w:pPr><w:rPr><w:{kind} {by(who)}/></w:rPr></w:pPr><w:{kind}RangeStart w:id="{number}" w:name="move1" {attributes}/>'
            f'<w:{kind} {by(who)}>{run(text)}</w:{kind}><w:{kind}RangeEnd w:id="{number}"/></w:p>')


def control(*blocks):
    return f'<w:sdt><w:sdtContent>{"".join(b if b.startswith("<") else para(b) for b in blocks)}</w:sdtContent></w:sdt>'


def page(*blocks):
    return doc(*[b if b.startswith("<") else para(b) for b in blocks])


def said(result):
    return " / ".join(c["note"] for c in result.report["collisions"])


class Unchanged(TestCase):
    """A copy nobody changed must change nothing, whatever is still open in it."""

    def same(self, raw):
        result = merge(raw, ("Dee", raw))
        (row,) = result.report["inputs"]
        self.assertEqual((row["placed"], row["duplicates"], result.report["collisions"], result.report["unplaced"]), (0, 0, [], []))
        self.assertEqual(accepted(result), lines(settle(part(raw), True)))

    def test_a_struck_clause_is_not_a_blank_line(self):
        self.same(page(A, Z, struck(L), "", Y))
        self.same(page(A, "", struck(L), "", "", struck(""), Y))

    def test_open_moves(self):
        self.same(page(struck(Z), added(MORE, "Ben"), "", added(Z), L, struck(MORE, "Ben"), Y))

    def test_documents_spaced_with_blank_lines(self):
        for seed in range(25):
            r = random.Random(seed)
            texts = [f"The {r.choice(['Buyer', 'Seller'])} shall {r.choice(['pay', 'insure', 'store'])} item {n} within {r.randint(2, 90)} days of order {n}." for n in range(15)]
            out = {r.randrange(15) for _ in range(3)}
            self.same(page(*[b for n, t in enumerate(texts) for b in (struck(t) if n in out else t, "")]))

    def test_the_result_of_a_merge(self):
        base = page(A, "", L, "", Y, "", Z)
        first = merge(base, ("Anne", page(A, "", Y, "", Z, "", N)), ("Ben", page(A, "", L.replace("30", "45"), "", Z, "", Y)))
        self.same(first.docx)

    def test_a_struck_clause_still_open_in_an_older_version(self):
        old, now = page(A, struck(L), "", Y, Z), page(A, struck(L), "", "", Y, Z.replace("post", "email"))
        result = merge(old, ("Dee", page(A, struck(L), "", Y.replace("Wales", "Northern Ireland"), Z)), current=now)
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.assertEqual(accepted(result), [A, "", "", Y.replace("Wales", "Northern Ireland"), Z.replace("post", "email")])


class Joins(TestCase):
    def test_a_clause_struck_out_from_the_end_of_the_one_before(self):
        result = merge(page(A, L, Y, Z), ("Anne", page(para(A, mark="del"), para(gone(L)), Y, Z)))
        self.assertEqual((accepted(result), result.report["unplaced"]), ([A, Y, Z], []))
        result = merge(page(A, L, Y, Z), ("Anne", page(para(A, mark="del"), struck(L), para(gone(Y)), Z)))
        self.assertEqual(accepted(result), [A, Z])

    def test_two_clauses_joined_into_one_are_reported(self):
        result = merge(page(A, L, Y, Z), ("Anne", page(para(A, mark="del"), L, Y, Z)))
        self.assertEqual([(u["reason"], u["paragraph"]) for u in result.report["unplaced"]], [("Paragraph join change by Anne", A)])
        self.assertIn("Anne", notes(result.docx)[0])

    def test_a_join_still_open_in_the_current_version(self):
        current = page(para(A, mark="del"), para(gone(L)), Y, Z)
        self.assertEqual(merge(current, ("Dee", current)).report["unplaced"], [])
        result = merge(page(A, L, Y, Z), ("Dee", page(A, N, L, Y, Z)), current=current)
        self.assertEqual(accepted(result), [A, N, Y, Z])


class CommentPlace(TestCase):
    NOTE = "Deleted: we never agreed jurisdiction."

    def place(self, base, copy, current=None):
        result = merge(base, ("Anne", copy), current=current)
        view = read_docx(result.docx)
        (found,) = [c for c in view.comments if c.text == self.NOTE]
        return next(p for p in view.stories["body"].paras if p.key == found.para_key)

    def copy(self, *more):
        raw = docx(P(A), P(L), P(C(1, "@")), P(Z), comments=[Comment(1, "Anne", self.NOTE), *more])
        return change(raw, "word/document.xml", lambda xml: re.sub(
            r'<w:p>(?:(?!</w:p>).)*?(<w:commentRangeStart[^>]*/>).*?(<w:commentRangeEnd[^>]*/>)(.*?)</w:p>',
            lambda m: f'<w:p><w:pPr><w:rPr><w:del {by("Anne")}/></w:rPr></w:pPr>{m[1]}{gone(Y)}{m[2]}{m[3]}</w:p>', xml, count=1, flags=16))

    def test_a_comment_on_a_clause_its_author_struck_out(self):
        base = docx(P(A), P(L), P(Y), P(Z))
        self.assertEqual(self.place(base, self.copy()).original, Y)

    def test_when_the_current_version_has_moved_on(self):
        base = docx(P(A), P(L), P(Y), P(Z))
        self.assertEqual(self.place(base, self.copy(), docx(P(A), P(N), P(L), P(Y), P(Z))).original, Y)
        self.assertEqual(self.place(base, self.copy(), docx(P(A), P(L), P(Z))).original, L)

    def test_a_comment_on_a_clause_struck_out_before(self):
        base = docx(P(A), P(L), P("@"), P(Z))
        base = change(base, "word/document.xml", lambda xml: re.sub(r"<w:p>(?:(?!</w:p>).)*@.*?</w:p>", lambda _: struck(Y, "Ben"), xml, count=1, flags=16))
        self.assertEqual(self.place(base, self.copy()).original, Y)


class Repeats(TestCase):
    BLOCK = ["Signed by:", "Name:"]

    def test_a_second_copy_of_the_same_lines_goes_in(self):
        base = page(A, L)
        result = merge(base, ("Anne", page(A, L, *self.BLOCK)), ("Ben", page(A, L, *self.BLOCK, *self.BLOCK)))
        self.assertEqual(accepted(result), [A, L, *self.BLOCK, *self.BLOCK])
        self.assertEqual(result.report["collisions"], [])  # Ben only added more than Anne did
        rows = (("Alpha", "1"),)
        blank = ("TBC", "TBC")
        result = merge(page(A, table(*rows), Z), ("Anne", page(A, table(*rows, blank), Z)), ("Ben", page(A, table(*rows, blank, blank), Z)))
        self.assertEqual(accepted(result).count("TBC"), 4)

    def test_the_note_names_each_person_once(self):
        both = "Audit rights shall last for six years after this agreement ends."
        result = merge(page(A, L), ("Anne", page(A, both, L)), ("Ben", page(A, both, N, L)), ("Cat", page(A, MORE, L)))
        self.assertTrue(said(result).startswith("Anne, Ben and Cat each added something new here."))
        self.assertIn(f'Anne and Ben: "{both}"', said(result))

    def test_the_same_short_line_under_two_headings(self):
        result = merge(page(A, L), ("Anne", page(A, "Data protection", "[Reserved]", L)), ("Ben", page(A, "Audit rights", "[Reserved]", L)))
        self.assertEqual(accepted(result), [A, "Data protection", "[Reserved]", "Audit rights", "[Reserved]", L])

    def test_a_colleagues_lines_in_a_copy_of_their_copy_go_in_once(self):
        theirs = [added("Audit rights"), added("[Reserved]")]
        result = merge(page(A, L), ("Anne", page(A, *theirs, L)), ("Ben", page(A, added("Data protection", "Ben"), theirs[0], added("Costs", "Ben"), theirs[1], L)))
        self.assertEqual(sorted(accepted(result)), sorted([A, "Audit rights", "[Reserved]", "Data protection", "Costs", L]))


class Moves(TestCase):
    BASE = (A, L, Y, Z, MORE)

    def test_deleting_a_clause_that_has_moved_since_is_reported(self):
        result = merge(page(A, L, Y, Z), ("Ben", page(A, Y, Z)), current=page(A, Y, L, Z))
        self.assertEqual([(u["authors"], u["reason"], u["snippet"], u["paragraph"]) for u in result.report["unplaced"]], [(["Ben"], "deleted", L, L)])

    def test_two_people_move_a_clause_to_different_places(self):
        result = merge(page(*self.BASE), ("Anne", page(A, move("moveFrom", L), Y, move("moveTo", L), Z, MORE)),
                       ("Ben", page(A, move("moveFrom", L, "Ben"), Y, Z, move("moveTo", L, "Ben"), MORE)))
        self.assertEqual(said(result).split("\n")[0], "Anne and Ben each moved this clause to a different place, so it is now in more than one. Keep only one.")
        self.assertEqual(accepted(result), [A, Y, L, Z, L, MORE])
        self.assertEqual(accepted(result, False), list(self.BASE))

    def test_one_person_moves_a_clause_and_another_deletes_it(self):
        for moved in (page(A, move("moveFrom", L), Y, move("moveTo", L), Z, MORE), page(A, Y, Z, L, MORE)):
            result = merge(page(*self.BASE), ("Anne", moved), ("Ben", page(A, Y, Z, MORE)))
            self.assertEqual(said(result).split("\n")[0], "Anne moved this clause and Ben deleted it. To keep it, accept it in its new place. To leave it out, reject it there.")
            self.assertEqual(result.report["inputs"][1]["status"], "collisions")

    def test_the_same_move_by_two_people_needs_no_note(self):
        copy = page(A, Y, L, Z, MORE)
        self.assertEqual(merge(page(*self.BASE), ("Anne", copy), ("Ben", copy)).report["collisions"], [])

    def test_a_clause_moved_and_edited_is_still_said_to_be_in_two_places(self):
        moved = para(new(L + " Time is of the essence."), mark="ins")
        result = merge(page(*self.BASE), ("Anne", page(A, struck(L), Y, moved, Z, MORE)), ("Ben", page(A, L.replace("30", "45"), Y, Z, MORE)))
        self.assertIn("Anne moved this clause, so it is also in its new place, with other changes.", said(result))


class Again(TestCase):
    """Found when the fixes themselves were reviewed."""
    BASE = (A, L, Y, Z, MORE)

    def test_a_new_table_whose_rows_are_all_struck_out_is_left_out(self):
        cell = lambda text: f"<w:tc><w:tcPr/>{struck(text, 'Ben')}</w:tc>"  # noqa: E731
        dead = f'<w:tbl><w:tblPr/><w:tblGrid/><w:tr><w:trPr><w:ins {by("Anne")}/><w:del {by("Ben")}/></w:trPr>{cell("Fee")}</w:tr></w:tbl>'
        for blank in (para(""), para("", mark="ins")):
            result = merge(page(A, Z), ("Anne", page(A, dead, blank, Z)), ("Cat", page(A, Z.replace("post", "email"))))
            self.assertEqual((accepted(result), result.report["unplaced"]), ([A, "", Z.replace("post", "email")], []))
            self.assertEqual(list(part(result.docx).iter(W + "tbl")), [])

    def test_a_move_the_current_version_already_has(self):
        anne = page(A, struck(L), Y, Z, added(L), MORE)
        result = merge(page(*self.BASE), ("Anne", anne), current=page(A, Y, Z, L, MORE))
        self.assertEqual((result.report["inputs"][0]["status"], notes(result.docx)), ("clean", []))
        # The clause was edited after it was moved. The old copy must not bring the old wording back unseen.
        now = [A, Y, Z, L.replace("30", "45"), MORE]
        result = merge(page(*self.BASE), ("Anne", anne), current=page(*now))
        self.assertEqual((accepted(result), [(u["reason"], u["snippet"]) for u in result.report["unplaced"]]), (now, [("Move change by Anne", L)]))

    def test_a_moved_clause_is_not_lost_to_one_like_it(self):
        buyer = "The Buyer shall keep the Goods insured against fire and theft until title passes."
        seller = "The Seller shall keep the Goods insured against fire and theft until delivery."
        base = page(A, buyer, seller, Y, Z, MORE)
        result = merge(base, ("Anne", page(A, buyer, Y, Z, seller, MORE)), current=page(A, Y, Z, buyer, MORE))
        self.assertEqual((accepted(result).count(seller), result.report["unplaced"]), (1, []))
        # Anne only took one out, and never touched the one that moved.
        result = merge(base, ("Anne", page(A, buyer, Y, Z, MORE)), current=page(A, Y, Z, buyer, MORE))
        self.assertEqual(result.report["unplaced"], [])
        # The one like it is new in the current version. It may be the moved one reworded, so a person has to look.
        result = merge(page(A, seller, Y, Z, MORE), ("Anne", page(A, Y, Z, seller, MORE)), current=page(A, Y, Z, buyer, MORE))
        self.assertTrue(seller in accepted(result) or [u["snippet"] for u in result.report["unplaced"]] == [seller])
        self.assertNotEqual((result.report["inputs"][0]["status"], seller in accepted(result)), ("clean", False))

    def test_a_new_footnote_in_a_clause_both_moved_is_reported(self):
        base = docx(P(A), P(L), P(Y), P(Z), P(MORE))
        mark = re.compile(r'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="1"/></w:r>')
        copy = change(docx(P(A), P(Y), P(Z), P(L), P(MORE), footnotes=["Subject to clause nine."]), "word/document.xml",
                      lambda xml: re.sub(rf"({re.escape(L[-20:])}.*?</w:r>)", lambda m: m[1] + mark.search(xml)[0], mark.sub("", xml), count=1))
        self.assertEqual(len(list(part(copy).iter(W + "footnoteReference"))), 1)
        for now in ([A, Y, Z, L.replace("30", "45"), MORE], [A, Y, Z, MORE, L]):
            result = merge(base, ("Anne", copy), current=docx(*map(P, now)))
            self.assertIn("Subject to clause nine.", [u["snippet"] for u in result.report["unplaced"]])

    def test_a_new_row_that_is_struck_out_stays_out(self):
        rows = (("Alpha goods", "1"), ("Beta goods", "2"))
        dead = (f'<w:tr><w:trPr><w:ins {by("Anne")}/><w:del {by("Ben")}/></w:trPr>'
                f'<w:tc><w:tcPr/>{struck("Old goods", "Ben")}</w:tc><w:tc><w:tcPr/>{struck("9", "Ben")}</w:tc></w:tr>')
        result = merge(page(A, table(*rows), Z), ("Anne", page(A, table(*rows).replace("</w:tbl>", dead + "</w:tbl>"), Z)))
        self.assertEqual((len(list(part(result.docx).iter(W + "tr"))), result.report["inputs"][0]["placed"]), (2, 0))

    def test_a_moved_row_is_not_lost_to_one_like_it(self):
        rows = [("Goods delivered to the main warehouse", "100 pounds each month"), ("Support given by telephone in hours", "200 pounds each month"),
                ("Spares kept ready at the depot", "300 pounds each month")]
        new_row = ("Goods delivered to the second warehouse", "900 pounds each month")
        result = merge(page(A, table(*rows), Z), ("Anne", page(A, table(rows[1], rows[2], rows[0]), Z)), current=page(A, table(rows[1], rows[2], new_row), Z))
        self.assertTrue(rows[0][0] in accepted(result) or any(rows[0][0] in u["snippet"] for u in result.report["unplaced"]))

    def test_neighbours_the_current_version_already_swapped(self):
        for now, theirs in (([A, Y, L, Z], [A, Y, L, Z]), ([A, Y, L, Z], [A, Y, N, L, Z]), ([A, Y, L, Z], [A, N, Y, L, Z])):
            result = merge(page(A, L, Y, Z), ("Ben", page(*theirs)), current=page(*now))
            self.assertEqual(accepted(result), theirs)
            self.assertEqual(result.report["inputs"][0]["placed"], len(theirs) - len(now))

    def test_a_move_to_another_place_than_the_current_version_has_is_reported(self):
        now = [A, Y, Z, L, MORE]
        result = merge(page(*self.BASE), ("Ben", page(A, struck(L, "Ben"), Y, added(L, "Ben"), Z, MORE)), current=page(*now))
        self.assertEqual((accepted(result), [(u["reason"], u["paragraph"]) for u in result.report["unplaced"]]), (now, [("Move change by Ben", L)]))
        self.assertIn("the current version has moved it too", notes(result.docx)[0])

    def test_a_short_label_is_no_moved_clause(self):
        result = merge(page(A, "Name:", L, Y), ("Ben", page(A, L, Y)), current=page(A, L, Y, "Signed for the Customer", "Name:"))
        self.assertEqual(result.report["unplaced"], [])
        result = merge(page(A, "[Reserved]", L, Y, Z), ("Anne", page(A, L, Y, "Data protection", "[Reserved]", Z)), ("Ben", page(A, L, Y, Z)))
        self.assertEqual(result.report["collisions"], [])

    def test_two_people_move_a_clause_to_one_place_with_different_words(self):
        copy = lambda days, who: page(A, struck(L, who), Y, added(L.replace("30", days), who), Z, MORE)  # noqa: E731
        result = merge(page(*self.BASE), ("Anne", copy("60", "Anne")), ("Ben", copy("45", "Ben")))
        self.assertNotIn("different place", said(result))
        self.assertEqual(len(result.report["collisions"]), 1)

    def test_the_note_on_a_split_move_survives_another_merge(self):
        base = page(*self.BASE)
        first = merge(base, ("Anne", page(A, struck(L), Y, added(L), Z, MORE)), ("Ben", page(A, struck(L, "Ben"), Y, Z, added(L, "Ben"), MORE)))
        self.assertEqual(notes(merge(base, ("Combined", first.docx)).docx), notes(first.docx))

    def test_striking_a_line_like_one_that_is_already_struck(self):
        for line in ("[Reserved]", L, ""):
            base = page(A, line, N, struck(line, "Ben"), Z)
            result = merge(base, ("Dee", page(A, struck(line, "Dee"), N, struck(line, "Ben"), Z)))
            self.assertEqual((accepted(result), result.report["inputs"][0]["placed"]), ([A, N, Z], 1))
            names = [n.get(W + "author") for n in part(result.docx).iter(W + "del") if n.getparent().tag == W + "rPr"]
            self.assertEqual(names, ["Dee", "Ben"])

    def test_a_paragraph_mark_is_struck_out_once(self):
        result = merge(page(A, L, Y, Z), ("Dee", page(L, Y, Z)), current=page(para(A, mark="del", who="Ben"), L, Y, Z))
        self.assertEqual([len(p.findall(f"{W}pPr/{W}rPr/{W}del")) for p in part(result.docx).iter(W + "p")], [1, 0, 0, 0])

    def test_a_comment_on_a_struck_row_stays_in_that_row(self):
        row = lambda *cells, mark="": f"<w:tr>{mark}" + "".join(f"<w:tc><w:tcPr/>{c if c.startswith('<') else para(c)}</w:tc>" for c in cells) + "</w:tr>"  # noqa: E731
        grid = lambda *rows: "<w:tbl><w:tblPr/><w:tblGrid/>" + "".join(rows) + "</w:tbl>"  # noqa: E731
        out = row(struck("Support"), struck("30 days").replace("<w:del ", "@<w:del ", 2).replace("@", "", 1).replace(
            "@", '<w:commentRangeStart w:id="1"/>').replace("</w:p>", '<w:commentRangeEnd w:id="1"/><w:r><w:commentReference w:id="1"/></w:r></w:p>'),
            mark=f'<w:trPr><w:del {by("Anne")}/></w:trPr>')
        raw = docx(P(C(1, "@")), comments=[Comment(1, "Anne", "Too long for support.")])
        copy = change(raw, "word/document.xml", lambda xml: re.sub(
            r"<w:p>.*</w:p>", lambda _: para(A) + grid(row("Goods", "30 days"), out, row("Spares", "30 days")) + para(Z), xml, count=1, flags=re.S))
        base = page(A, grid(row("Goods", "30 days"), row("Support", "30 days"), row("Spares", "30 days")), Z)
        (comment,) = read_docx(merge(base, ("Anne", copy)).docx).comments
        self.assertEqual(comment.para_key, "body:4")

    def test_replacing_a_long_schedule_is_quick(self):
        words_ = "supplier customer goods delivery warranty price audit notice term payment liability insurance records data transfer consent".split()
        r = random.Random(5)
        clause = lambda n: f"Clause {n}: " + " ".join(r.choice(words_) for _ in range(28)) + "."  # noqa: E731
        old, new_ones = [clause(n) for n in range(250)], [clause(n + 900) for n in range(200)]
        start = time.monotonic()
        merge(page(*old), ("Anne", page(*old[:50], *new_ones)), ("Ben", page(*old[:50])))
        self.assertLess(time.monotonic() - start, 6)


class Places(TestCase):
    def test_a_new_clause_before_a_control_whose_first_clause_is_out(self):
        current = page(A, control(struck(L), Y, Z), MORE)
        result = merge(current, ("Dee", page(A, added(N, "Dee"), control(struck(L), Y, Z), MORE)))
        self.assertEqual(accepted(result), [A, N, Y, Z, MORE])
        result = merge(page(A, control(L, Y, Z), MORE), ("Dee", page(A, N, control(Y, Z), MORE)))
        self.assertEqual(accepted(result), [A, N, Y, Z, MORE])
        result = merge(page(A, control(Y, L), MORE), ("Dee", page(A, control(Y), N, MORE)))
        self.assertEqual(accepted(result), [A, Y, N, MORE])


class OwnNotes(TestCase):
    def test_a_reviewer_who_signs_the_notes_keeps_their_comments(self):
        from foldin import MergeInput, combine

        base = docx(P(A), P(L))
        copy = docx(P(A), P("The Supplier shall pay the Customer within ", Del("30", "Priya"), Ins("60", "Priya"), C(1, " days"), " of receipt."),
                    comments=[Comment(1, "Priya", "Client insists on 60 days.")])
        result = combine(("v1", base), [MergeInput("p.docx", copy, "Priya")], {}, when="2026-12-01T09:00:00Z", signed="Priya")
        self.assertEqual([c.text for c in read_docx(result.docx).comments], ["Client insists on 60 days."])

    def test_a_combined_draft_keeps_the_note_on_two_new_clauses(self):
        base = page(A, L, Y)
        first = merge(base, ("Anne", page(A, N, L, Y)), ("Ben", page(A, MORE, L, Y)))
        again = merge(base, ("Combined", first.docx))
        self.assertEqual(notes(again.docx), notes(first.docx))
        self.assertEqual(again.report["collisions"][0]["authors"], ["Anne", "Ben"])


class Parts(TestCase):
    def test_a_cross_reference_to_a_new_clause_keeps_its_target(self):
        target = para('<w:bookmarkStart w:id="9" w:name="_Ref77"/>' + run(N) + '<w:bookmarkEnd w:id="9"/>')
        refers = para("Interest runs under clause ", '<w:fldSimple w:instr=" REF _Ref77 \\h ">' + run("4") + "</w:fldSimple>", " only, and at no other rate at all.")
        root = part(merge(page(A, L, Y), ("Anne", page(A, target, L, refers, Y))).docx)
        starts = [n for n in root.iter(W + "bookmarkStart") if n.get(W + "name") == "_Ref77"]
        self.assertEqual((len(starts), [n.get(W + "id") for n in root.iter(W + "bookmarkEnd")]), (1, [starts[0].get(W + "id")]))

    def test_a_row_deletion_goes_before_a_recorded_row_change(self):
        rows = [("Alpha goods", "1"), ("Beta goods", "2"), ("Gamma goods", "3")]
        recorded = f'<w:trPr><w:cantSplit/><w:trPrChange {by("Zed")}><w:trPr/></w:trPrChange></w:trPr>'
        base = change(page(A, table(*rows), Z), "word/document.xml", lambda xml: recorded.join(xml.split("<w:tr>")).replace(recorded, "<w:tr>" + recorded))
        result = merge(base, ("Anne", change(page(A, table(rows[0], rows[2]), Z), "word/document.xml", lambda xml: recorded.join(xml.split("<w:tr>")).replace(recorded, "<w:tr>" + recorded))))
        orders = [[c.tag.split("}")[1] for c in n] for n in part(result.docx).iter(W + "trPr") if n.find(W + "del") is not None]
        self.assertEqual(orders, [["cantSplit", "del", "trPrChange"]])

    def test_a_struck_row_in_a_new_table_stays_out(self):
        cell = lambda text: f"<w:tc><w:tcPr/>{text}</w:tc>"  # noqa: E731
        new_table = (f'<w:tbl><w:tblPr/><w:tblGrid/><w:tr><w:trPr><w:ins {by("Anne")}/></w:trPr>{cell(added("Fee"))}</w:tr>'
                     f'<w:tr><w:trPr><w:ins {by("Anne")}/><w:del {by("Anne")}/></w:trPr>{cell(struck("Old"))}</w:tr></w:tbl>')
        result = merge(page(A, Z), ("Anne", page(A, new_table, para("", mark="ins"), Z)))
        self.assertEqual((len(list(part(result.docx).iter(W + "tr"))), result.report["unplaced"]), (1, []))

    def test_a_row_that_cannot_go_is_reported_as_a_deletion(self):
        rows = (("Alpha goods", "1"), ("Beta goods", "2"), ("Gamma goods", "3"))
        wider = table(rows[0], (rows[1][0], para("2") + para("Plus delivery at cost")), rows[2])
        result = merge(page(A, table(*rows), Z), ("Anne", page(A, table(rows[0], rows[2]), Z)), current=page(A, wider, Z))
        self.assertEqual({u["reason"] for u in result.report["unplaced"]}, {"deleted"})
        self.assertIn("They deleted", notes(result.docx)[0])
