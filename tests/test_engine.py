"""Combine markups engine: reading, matching, planning, writing and checking Word copies."""

import io
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _plain(xml):
    import re

    return re.sub(r"<[^>]+>", "", xml)


def _xml(raw, part):
    with ZipFile(io.BytesIO(raw)) as archive:
        return archive.read(part).decode()


class FixtureTests(TestCase):
    def test_fixture_round_trip(self):
        from docx import Document

        from tests.fixtures import C, Comment, Del, Ins, P, T, docx

        raw = docx(
            P("Plain clause."),
            P("The ", Ins("new", "Partner"), Del("old", "Partner"), " term."),
            P("See ", C(1, "this text"), " here."),
            T(rows=[["a", "b"], ["c", "d"]]),
            P("Numbered clause.", num=1),
            comments=[Comment(1, "Associate", "Why?"), Comment(2, "Partner", "Agreed.", parent=1)],
            footnotes=["A footnote."],
            header="Draft header",
        )
        Document(io.BytesIO(raw))
        comments = _xml(raw, "word/comments.xml")
        self.assertEqual(comments.count("<w:comment "), 2)
        self.assertIn("w15:paraIdParent", _xml(raw, "word/commentsExtended.xml"))
        body = _xml(raw, "word/document.xml")
        self.assertIn('<w:ins w:id=', body)
        self.assertIn('w:author="Partner"', body)
        self.assertIn("<w:delText", body)
        self.assertIn("<w:numPr>", body)
        self.assertIn("A footnote.", _plain(_xml(raw, "word/footnotes.xml")))
        self.assertIn("Draft header", _plain(_xml(raw, "word/header1.xml")))


class ReadingTests(TestCase):
    def test_accepted_and_original_views(self):
        from foldin.reading import DeletedSpan, original_text, read_docx
        from tests.fixtures import DATE, Del, Ins, P, docx

        view = read_docx(docx(P("The ", Ins("Buyer", "P"), Del("Seller", "P"), " pays")))
        (para,) = view.stories["body"].paras
        self.assertEqual(para.text, "The Buyer pays")
        self.assertEqual(para.inserted_by[4:9], ["P"] * 5)
        self.assertEqual(para.inserted_by[:4], [None] * 4)
        self.assertEqual(para.deleted, [DeletedSpan(9, "Seller", "P", DATE)])
        self.assertEqual(para.original, "The Seller pays")
        self.assertIn("The Seller pays", original_text(view))

    def test_tables_notes_headers_are_stories(self):
        from foldin.reading import read_docx
        from tests.fixtures import P, T, docx

        view = read_docx(docx(P("Before."), T(rows=[["a1", "b1"], ["a2", "b2"]]), P("After."),
                              footnotes=["Note one."], header="Head"))
        self.assertEqual([p.text for p in view.stories["body"].paras], ["Before.", "a1", "b1", "a2", "b2", "After."])
        self.assertEqual([p.text for p in view.stories["footnote:1"].paras], ["Note one."])
        self.assertEqual([p.text for p in view.stories["header:word/header1.xml"].paras], ["Head"])
        self.assertEqual(view.stories["body"].paras[1].key, "body:1")

    def test_comment_anchor_offsets(self):
        from foldin.reading import read_docx
        from tests.fixtures import C, Comment, P, docx

        view = read_docx(docx(P("See ", C(1, "this text"), " here."),
                              comments=[Comment(1, "Associate", "Why?"), Comment(2, "Partner", "Agreed.", parent=1)]))
        first, reply = view.comments
        para = view.stories["body"].paras[0]
        self.assertEqual(para.text[first.start:first.end], "this text")
        self.assertEqual((first.author, first.text, first.parent_id), ("Associate", "Why?", None))
        self.assertEqual((reply.author, reply.parent_id), ("Partner", 1))

    def test_offsets_survive_nbsp_tabs_and_quotes(self):
        from foldin.reading import read_docx
        from tests.fixtures import P, docx

        text = "Clause\t1: the “Buyer” pays"
        (para,) = read_docx(docx(P(text))).stories["body"].paras
        self.assertEqual(para.text, text)
        self.assertEqual(para.text.index("pays"), len(text) - 4)

    def test_runs_inside_hyperlink_and_sdt_are_read(self):
        from foldin.reading import read_docx
        from tests.fixtures import Link, P, Sdt, docx

        (para,) = read_docx(docx(P("See ", Link("the site"), " and ", Sdt("the field"), "."))).stories["body"].paras
        self.assertEqual(para.text, "See the site and the field.")

    def test_numbered_flag(self):
        from foldin.reading import read_docx
        from tests.fixtures import P, docx

        paras = read_docx(docx(P("Plain."), P("Clause.", num=1))).stories["body"].paras
        self.assertEqual([p.numbered for p in paras], [False, True])

    def test_non_docx_refused(self):
        from foldin.errors import MergeError
        from foldin.reading import read_docx

        empty_zip = io.BytesIO()
        with ZipFile(empty_zip, "w") as archive:
            archive.writestr("readme.txt", "x")
        for raw, code in [(b"%PDF-1.7 ...", "not_word"), (empty_zip.getvalue(), "not_word"),
                          (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64, "unreadable")]:
            with self.assertRaises(MergeError) as caught:
                read_docx(raw)
            self.assertEqual(caught.exception.code, code)


def view(*blocks, **kwargs):
    from foldin.reading import read_docx
    from tests.fixtures import docx

    return read_docx(docx(*blocks, **kwargs))


CLAUSES = [
    "The Seller shall deliver the Goods within 30 days of the order.",
    "The Buyer shall pay the price within 14 days of delivery.",
    "Risk passes to the Buyer on delivery at the agreed premises.",
    "This agreement is governed by the laws of England and Wales.",
]


def clauses(*replacements):
    """The standard four clauses as paragraphs, with {index: text} replacements applied."""
    from tests.fixtures import P

    texts = list(CLAUSES)
    for index, text in replacements:
        texts[index] = text
    return [P(t) for t in texts]


class BaseMatchTests(TestCase):
    def setUp(self):
        from tests.fixtures import P

        self.v2 = view(*clauses())
        self.v3 = view(*clauses(), P("Neither party may assign this agreement without the written consent of the other party."))
        self.versions = [("v2", self.v2), ("v3", self.v3)]

    def test_exact_tracked_copy_matches_its_version(self):
        from foldin.base_match import match_base
        from tests.fixtures import Del, Ins, P

        copy = view(P("The Seller shall deliver the Goods within ", Del("30", "Partner"), Ins("60", "Partner"), " days of the order."),
                    *clauses()[1:])
        result = match_base(copy, self.versions)
        self.assertEqual((result.state, result.version_id), ("match", "v2"))

    def test_clean_copy_of_older_version_matches_it(self):
        from foldin.base_match import match_base

        copy = view(*clauses((0, "The Seller shall deliver the Goods within 60 days of the order.")))
        self.assertEqual(match_base(copy, self.versions).version_id, "v2")

    def test_halfway_copy_is_ambiguous(self):
        from foldin.base_match import match_base
        from tests.fixtures import P

        copy = view(*clauses(), P("Neither party may assign this agreement."))
        result = match_base(copy, self.versions)
        self.assertEqual(result.state, "ambiguous")
        self.assertEqual({c[0] for c in result.candidates}, {"v2", "v3"})

    def test_unrelated_file_refused(self):
        from foldin.base_match import match_base
        from tests.fixtures import P

        copy = view(P("Minutes of the board meeting held on Tuesday."), P("Present: the directors and the secretary."))
        self.assertEqual(match_base(copy, self.versions).state, "unrelated")


class ChangeSetTests(TestCase):
    def changes(self, base, copy, author="Associate"):
        from foldin.changes import changes_for

        return changes_for(0, base, copy, author=author)

    def test_untracked_and_tracked_edits_attributed(self):
        from tests.fixtures import Del, Ins, P

        base = view(*clauses())
        copy = view(P("The Seller shall deliver the Goods within ", Del("30", "Partner"), Ins("60", "Partner"), " days of the order."),
                    *clauses((1, "The Purchaser shall pay the price within 14 days of delivery."))[1:])
        edits = self.changes(base, copy).edits
        self.assertEqual([(e.para_key, e.text, e.author, e.origin) for e in edits],
                         [("body:0", "60", "Partner", "tracked"), ("body:1", "Purchaser", "Associate", "untracked")])
        first = edits[0]
        self.assertEqual(CLAUSES[0][first.start:first.end], "30")

    def test_word_level_edits_in_one_sentence_are_separate_edits(self):
        base = view(*clauses())
        copy = view(*clauses((0, "The Supplier shall deliver the Goods within 60 days of the order.")))
        edits = self.changes(base, copy).edits
        self.assertEqual([(CLAUSES[0][e.start:e.end], e.text) for e in edits], [("Seller", "Supplier"), ("30", "60")])

    def test_paragraph_insert_and_delete(self):
        from foldin.changes import ParaDelete, ParaInsert
        from tests.fixtures import P

        base = view(*clauses())
        blocks = clauses()
        copy = view(blocks[0], P("Title to the Goods passes on payment in full."), blocks[1], blocks[3])
        edits = self.changes(base, copy).edits
        inserts = [e for e in edits if isinstance(e, ParaInsert)]
        deletes = [e for e in edits if isinstance(e, ParaDelete)]
        self.assertEqual([(e.after_key, e.text) for e in inserts], [("body:0", "Title to the Goods passes on payment in full.")])
        self.assertEqual([e.para_key for e in deletes], ["body:2"])
        from lxml import etree

        self.assertEqual("".join(etree.fromstring(inserts[0].source_xml).itertext()), "Title to the Goods passes on payment in full.")

    def test_numbering_is_not_text(self):
        from foldin.changes import ParaInsert
        from tests.fixtures import P

        base = view(*[P(t, num=1) for t in CLAUSES])
        copy = view(P("Definitions apply throughout.", num=1), *[P(t, num=1) for t in CLAUSES])
        edits = self.changes(base, copy).edits
        self.assertEqual(len(edits), 1)
        self.assertIsInstance(edits[0], ParaInsert)
        self.assertIsNone(edits[0].after_key)

    def test_repeated_paragraphs_align_by_position(self):
        from tests.fixtures import P

        base = view(P("Start."), P("[Blank]"), P("[Blank]"), P("[Blank]"), P("End."))
        copy = view(P("Start."), P("[Blank]"), P("[Blank] page"), P("[Blank]"), P("End."))
        (edit,) = self.changes(base, copy).edits
        self.assertEqual((edit.para_key, edit.text), ("body:2", " page"))

    def test_typography_only_difference_is_no_edit(self):
        from tests.fixtures import P

        base = view(P('The "Buyer" pays  within 14\tdays. '))
        copy = view(P("The “Buyer” pays within 14 days."))
        self.assertEqual(self.changes(base, copy).edits, [])

    def test_base_comments_not_new(self):
        from tests.fixtures import C, Comment, P

        base = view(P("See ", C(1, "this"), " clause."), comments=[Comment(1, "Partner", "Check.")])
        copy = view(P("See ", C(7, "this"), " clause."), comments=[Comment(7, "Partner", "Check.")])
        self.assertEqual(self.changes(base, copy).comments, [])

    def test_new_comment_and_reply_found(self):
        from tests.fixtures import C, Comment, P

        base = view(*clauses())
        blocks = clauses()
        copy = view(P("The Seller shall deliver the ", C(3, "Goods"), " within 30 days of the order."), *blocks[1:],
                    comments=[Comment(3, "Associate", "Define Goods?"), Comment(4, "Partner", "Yes.", parent=3)])
        comments = self.changes(base, copy).comments
        self.assertEqual([(c.ref.author, c.ref.text) for c in comments], [("Associate", "Define Goods?"), ("Partner", "Yes.")])
        self.assertEqual(CLAUSES[0][comments[0].start:comments[0].end], "Goods")
        self.assertEqual(comments[1].ref.parent_id, 3)

    def test_formatting_rows_and_columns(self):
        from tests.fixtures import B, P, T

        base = view(P("Bold me please."), T(rows=[["a", "b"]]))
        copy = view(P("Bold ", B("me"), " please."), T(rows=[["a", "b"], ["c", "d"]]))
        result = self.changes(base, copy)
        self.assertEqual(result.unsupported, [])
        self.assertEqual([(e.kind, e.texts) for e in result.edits], [("row", ("c", "d"))])
        self.assertEqual([(o.wording, [(s.name, s.new) for s in o.settings]) for o in result.others], [("me", [("b", "1")])])
        wider = view(P("Bold me please."), T(rows=[["a", "b", "c"]]))
        self.assertEqual([u.description for u in self.changes(base, wider).unsupported], ["Table change by Associate"])


class PlanTests(TestCase):
    def run_plan(self, current, copies, base=None):
        """copies: list of (author, DocView). Each copy is reviewed on ``base`` (default: current)."""
        from foldin.carry import carry
        from foldin.changes import changes_for
        from foldin.planning import InputInfo, plan

        base = base or current
        changesets = [carry(changes_for(i, base, copy, author=author), base, current) for i, (author, copy) in enumerate(copies)]
        inputs = [InputInfo(i, f"copy{i}.docx", author, "base", "v") for i, (author, _) in enumerate(copies)]
        return plan(current, changesets, inputs)

    def test_three_reviewers_different_clauses_all_placed(self):
        current = view(*clauses())
        result = self.run_plan(current, [
            ("Partner", view(*clauses((0, "The Seller shall deliver the Goods within 60 days of the order.")))),
            ("Tax", view(*clauses((1, "The Buyer shall pay the price within 30 days of delivery.")))),
            ("Associate", view(*clauses((3, "This agreement is governed by the laws of Scotland.")))),
        ])
        self.assertEqual([(e.author, e.para_key) for e in result.placed],
                         [("Partner", "body:0"), ("Tax", "body:1"), ("Associate", "body:3")])
        self.assertEqual((result.collisions, result.unplaced), ([], []))

    def test_two_rewrites_of_one_sentence_collide(self):
        current = view(*clauses())
        result = self.run_plan(current, [
            ("Partner", view(*clauses((2, "Risk passes to the Buyer when the Goods are loaded.")))),
            ("Associate", view(*clauses((2, "Risk passes to the Buyer on signature of the delivery note.")))),
        ])
        (collision,) = result.collisions
        self.assertEqual({m.author for m in collision.members}, {"Partner", "Associate"})
        self.assertFalse(collision.against_current)
        self.assertEqual(result.placed, [])

    def test_delete_against_edit_collides(self):
        blocks = clauses()
        current = view(*blocks)
        result = self.run_plan(current, [
            ("Partner", view(blocks[0], blocks[1], blocks[3])),
            ("Associate", view(*clauses((2, "Risk passes to the Buyer on delivery at the Seller's premises.")))),
        ])
        (collision,) = result.collisions
        self.assertEqual(collision.para_key, "body:2")
        self.assertEqual(sorted(type(m).__name__ for m in collision.members), ["Edit", "ParaDelete"])

    def test_same_point_insertions_collide(self):
        current = view(*clauses())
        result = self.run_plan(current, [
            ("Partner", view(*clauses((3, "This agreement is governed by the laws of England and Wales only.")))),
            ("Associate", view(*clauses((3, "This agreement is governed by the laws of England and Wales exclusively.")))),
        ])
        (collision,) = result.collisions
        self.assertEqual(sorted(m.text for m in collision.members), [" exclusively", " only"])

    def test_identical_fix_applied_once(self):
        current = view(*clauses())
        fixed = (0, "The Seller shall deliver the Goods within 60 days of the order.")
        result = self.run_plan(current, [("Partner", view(*clauses(fixed))), ("Associate", view(*clauses(fixed)))])
        self.assertEqual([(e.author, e.text) for e in result.placed], [("Partner and Associate", "60")])
        self.assertEqual(result.collisions, [])
        self.assertEqual(result.inputs[1].duplicates, 1)

    def test_older_copy_edit_on_unchanged_text_carries(self):
        v2 = view(*clauses())
        v3 = view(*clauses((3, "This agreement and any dispute are governed by the laws of England and Wales.")))
        result = self.run_plan(v3, [("Partner", view(*clauses((0, "The Seller shall deliver the Goods within 60 days of the order."))))],
                               base=v2)
        (edit,) = result.placed
        self.assertEqual((edit.para_key, CLAUSES[0][edit.start:edit.end], edit.text), ("body:0", "30", "60"))

    def test_older_copy_edit_on_changed_text_collides_with_current(self):
        v2 = view(*clauses())
        v3 = view(*clauses((0, "The Seller shall deliver the Goods within 45 days of the order.")))
        result = self.run_plan(v3, [("Partner", view(*clauses((0, "The Seller shall deliver the Goods within 60 days of the order."))))],
                               base=v2)
        (collision,) = result.collisions
        self.assertTrue(collision.against_current)
        current_text = v3.stories["body"].paras[0].text
        self.assertEqual(current_text[collision.start:collision.end], "45")
        self.assertEqual(collision.members[0].text, "60")
        self.assertEqual(result.placed, [])

    def test_older_copy_edit_on_removed_paragraph_is_unplaced(self):
        v2 = view(*clauses())
        blocks = clauses()
        v3 = view(blocks[0], blocks[1], blocks[3])
        result = self.run_plan(v3, [("Partner", view(*clauses((2, "Risk passes to the Buyer on loading."))))], base=v2)
        (unplaced,) = result.unplaced
        self.assertEqual((unplaced.author, unplaced.reason), ("Partner", "paragraph removed since"))
        self.assertIn("on loading", unplaced.wording)


WHEN = "2026-11-18T09:00:00Z"


def revisions(raw):
    """(kind, author, text) for every tracked insertion and deletion in the body, in order."""
    from lxml import etree

    root = etree.fromstring(_xml(raw, "word/document.xml").encode())
    out = []
    for node in root.iter(W + "ins", W + "del"):
        if node.getparent().tag == W + "rPr":
            kind = "mark-" + etree.QName(node).localname
            out.append((kind, node.get(W + "author"), ""))
            continue
        text = "".join(t.text or "" for t in node.iter(W + "t", W + "delText"))
        kind = etree.QName(node).localname
        previous = node.getprevious()
        # Each run is wrapped on its own; adjacent wrappers by one author read as one change.
        if out and previous is not None and previous.tag == node.tag and out[-1][:2] == (kind, node.get(W + "author")):
            out[-1] = (kind, out[-1][1], out[-1][2] + text)
        else:
            out.append((kind, node.get(W + "author"), text))
    return out


def comment_texts(raw):
    from foldin.reading import read_docx

    return [(c.author, c.text) for c in read_docx(raw).comments]


class WriterTests(TestCase):
    def merge(self, current_blocks, copies, base_blocks=None, **kwargs):
        """copies: list of (author, blocks, copy_kwargs). Returns (output bytes, plan)."""
        from foldin.carry import carry
        from foldin.changes import changes_for
        from foldin.planning import InputInfo, plan
        from foldin.reading import read_docx
        from foldin.writing import write
        from tests.fixtures import docx

        current_raw = docx(*current_blocks, **kwargs)
        current = read_docx(current_raw)
        base = read_docx(docx(*base_blocks, **kwargs)) if base_blocks else current
        changesets, inputs = [], []
        for i, (author, blocks, copy_kwargs) in enumerate(copies):
            changesets.append(carry(changes_for(i, base, read_docx(docx(*blocks, **copy_kwargs)), author=author), base, current))
            inputs.append(InputInfo(i, f"{author}.docx", author, "base", "v1"))
        merge_plan = plan(current, changesets, inputs)
        return write(current_raw, merge_plan, when=WHEN), merge_plan

    def test_placed_edit_is_tracked_under_author(self):
        from tests.fixtures import text_of

        out, _ = self.merge(clauses(), [("Partner", clauses((0, "The Seller shall deliver the Goods within 60 days of the order.")), {})])
        self.assertEqual(revisions(out), [("del", "Partner", "30"), ("ins", "Partner", "60")])
        self.assertEqual(text_of(out)[0], "The Seller shall deliver the Goods within 60 days of the order.")
        self.assertEqual(text_of(out)[1:], CLAUSES[1:])

    def test_collision_has_both_insertions_and_foldin_note(self):
        out, _ = self.merge(clauses(), [
            ("Partner", clauses((2, "Risk passes to the Buyer when the Goods are loaded.")), {}),
            ("Associate", clauses((2, "Risk passes to the Buyer on signature of the delivery note.")), {}),
        ])
        kinds = [(k, a) for k, a, _ in revisions(out)]
        self.assertEqual(kinds, [("del", "Partner and Associate"), ("ins", "Partner"), ("ins", "Associate")])
        inserted = [t for k, _, t in revisions(out) if k == "ins"]
        ((author, text),) = comment_texts(out)
        self.assertEqual(author, "Foldin")
        self.assertEqual(text.split("\n")[0], "Partner and Associate changed this text differently. Accept the deletion, accept the wording you want and reject the other.")
        self.assertIn('Partner: "', text)
        self.assertIn('Associate: "', text)
        deleted = revisions(out)[0][2]
        self.assertEqual(CLAUSES[2].replace(deleted, inserted[0], 1), "Risk passes to the Buyer when the Goods are loaded.")
        self.assertEqual(CLAUSES[2].replace(deleted, inserted[1], 1), "Risk passes to the Buyer on signature of the delivery note.")

    def test_shared_deletion_names_everyone_in_bubble(self):
        blocks = clauses()
        out, _ = self.merge(blocks, [
            ("Partner", [blocks[0], blocks[1], blocks[3]], {}),
            ("Associate", clauses((2, "Risk passes to the Buyer on delivery.")), {}),
        ])
        deletions = [a for k, a, _ in revisions(out) if k == "del"]
        self.assertEqual(set(deletions), {"Partner and Associate"})
        ((_, text),) = comment_texts(out)
        self.assertIn("Partner: deleted it", text)
        self.assertIn('Associate: "Risk passes to the Buyer on delivery."', text)

    def test_edit_across_fragmented_runs_and_hyperlink(self):
        from lxml import etree

        from tests.fixtures import B, Link, P, text_of

        current = [P("Pay the ", B("full price"), " at ", Link("our website"), " today.")]
        copy = [P("Pay the ", B("full amount"), " via ", Link("our portal"), " today.")]
        out, _ = self.merge(current, [("Partner", copy, {})])
        self.assertEqual(text_of(out), ["Pay the full amount via our portal today."])
        root = etree.fromstring(_xml(out, "word/document.xml").encode())
        self.assertEqual(len(root.findall(f".//{W}hyperlink")), 1)
        bold = [r for r in root.iter(W + "r") if r.find(f"{W}rPr/{W}b") is not None]
        self.assertIn("full", "".join(t.text for r in bold for t in r.iter(W + "t")))

    def test_inserted_numbered_paragraph_keeps_numbering(self):
        from lxml import etree

        from tests.fixtures import P, text_of

        current = [P(t, num=1) for t in CLAUSES]
        copy = [P(CLAUSES[0], num=1), P("Time is of the essence.", num=1), *[P(t, num=1) for t in CLAUSES[1:]]]
        out, _ = self.merge(current, [("Partner", copy, {})])
        self.assertEqual(text_of(out)[1], "Time is of the essence.")
        root = etree.fromstring(_xml(out, "word/document.xml").encode())
        inserted = root.findall(f".//{W}body/{W}p")[1]
        self.assertIsNotNone(inserted.find(f"{W}pPr/{W}numPr"))
        self.assertIsNotNone(inserted.find(f"{W}pPr/{W}rPr/{W}ins"))
        self.assertEqual({a for k, a, _ in revisions(out)}, {"Partner"})

    def test_comment_and_reply_carried(self):
        from tests.fixtures import C, Comment, P

        blocks = clauses()
        copy = [P("The Seller shall deliver the ", C(3, "Goods"), " within 30 days of the order."), *blocks[1:]]
        out, _ = self.merge(blocks, [("Associate", copy, {"comments": [Comment(3, "Associate", "Define Goods?"),
                                                                        Comment(4, "Partner", "Yes.", parent=3)]})])
        from foldin.reading import read_docx

        view_out = read_docx(out)
        first, reply = view_out.comments
        para = view_out.stories["body"].paras[0]
        self.assertEqual((first.author, first.text, para.text[first.start:first.end]), ("Associate", "Define Goods?", "Goods"))
        self.assertEqual((reply.author, reply.parent_id), ("Partner", first.id))

    def test_edit_inside_existing_revision_is_unplaced(self):
        from tests.fixtures import Ins, P

        current = [P("The Seller shall deliver ", Ins("promptly and", "Counsel"), " within 30 days.")]
        copy = [P("The Seller shall deliver promptly or within 30 days.")]
        out, merge_plan = self.merge(current, [("Partner", copy, {})])
        (unplaced,) = merge_plan.unplaced
        self.assertEqual(unplaced.reason, "open tracked change")
        self.assertEqual([(k, a) for k, a, _ in revisions(out)], [("ins", "Counsel")])
        ((author, text),) = comment_texts(out)
        self.assertTrue(text.startswith("Couldn't place this change from Partner. Their wording was: \""))

    def test_existing_comments_survive(self):
        from tests.fixtures import C, Comment, P

        current = [P("See ", C(1, "this"), " clause."), P("Second clause.")]
        out, _ = self.merge(current, [("Partner", [P("See this clause."), P("Second clause, amended.")], {})],
                            comments=[Comment(1, "Counsel", "Check.")])
        self.assertIn(("Counsel", "Check."), comment_texts(out))

    def test_output_is_deterministic(self):
        copies = [("Partner", clauses((0, "The Seller shall deliver the Goods within 60 days of the order.")), {}),
                  ("Associate", clauses((0, "The Seller shall deliver the Goods within 90 days of the order.")), {})]
        first, _ = self.merge(clauses(), copies)
        second, _ = self.merge(clauses(), copies)
        self.assertEqual(first, second)

    def test_output_opens_in_python_docx_and_libreoffice(self):
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path

        from docx import Document

        out, _ = self.merge(clauses(), [
            ("Partner", clauses((2, "Risk passes to the Buyer when the Goods are loaded.")), {}),
            ("Associate", clauses((2, "Risk passes to the Buyer on signature of the delivery note.")), {}),
        ])
        Document(io.BytesIO(out))
        soffice = shutil.which("soffice")
        if not soffice:
            self.skipTest("LibreOffice (soffice) is not installed")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "merged.docx"
            source.write_bytes(out)
            subprocess.run([soffice, "--headless", f"-env:UserInstallation=file://{folder}/profile", "--convert-to", "pdf",
                            "--outdir", folder, str(source)], check=True, capture_output=True, timeout=120)
            self.assertTrue((Path(folder) / "merged.pdf").stat().st_size > 0)


def view_as(raw, author):
    """Accepted text per paragraph of every story when only ``author``'s changes are accepted.

    Deletions inside a collision note are shared: they count as accepted
    for everyone who took part in that collision.
    """
    from lxml import etree

    from foldin.reading import story_paragraphs, story_parts

    with ZipFile(io.BytesIO(raw)) as archive:
        comments = {}
        if "word/comments.xml" in archive.namelist():
            for c in etree.fromstring(archive.read("word/comments.xml")).iter(W + "comment"):
                text = "\n".join("".join(t.text or "" for t in p.iter(W + "t")) for p in c.iter(W + "p"))
                comments[c.get(W + "id")] = (c.get(W + "author"), text)
        out = {}
        for name, _, root in story_parts(archive):
            texts = []
            for paragraph in story_paragraphs(root):
                mark = paragraph.find(f"{W}pPr/{W}rPr/{W}ins")
                if mark is not None and mark.get(W + "author") != author:
                    continue
                open_ranges, chars = set(), []
                for node in paragraph.iter():
                    if node.tag == W + "commentRangeStart":
                        open_ranges.add(node.get(W + "id"))
                    elif node.tag == W + "commentRangeEnd":
                        open_ranges.discard(node.get(W + "id"))
                    elif node.tag in {W + "t", W + "delText", W + "tab"}:
                        revision = next((a for a in node.iterancestors() if a.tag in {W + "ins", W + "del"}), None)
                        text = "\t" if node.tag == W + "tab" else (node.text or "")
                        if revision is None:
                            chars.append(text)
                            continue
                        mine = revision.get(W + "author") == author
                        shared = any(comments.get(i, ("", ""))[0] == "Foldin" and
                                     (f"{author}: " in comments[i][1]) for i in open_ranges)
                        if revision.tag == W + "ins" and mine:
                            chars.append(text)
                        elif revision.tag == W + "del" and not (mine or shared):
                            chars.append(text)
                texts.append("".join(chars))
            out[name] = texts
    return out


def stories_text(raw):
    from foldin.reading import read_docx

    return {name: [p.text for p in story.paras] for name, story in read_docx(raw).stories.items()}


class EngineTests(TestCase):
    def matrix(self):
        from foldin import MergeInput
        from tests.fixtures import C, Comment, Del, Ins, P, T, docx

        table = T(rows=[["a1", "b1"], ["a2", "b2"]])
        current = docx(*clauses(), table, footnotes=["Note one."], header="Head")
        older_clause = (0, "The Seller shall deliver the Goods within thirty (30) business days of receipt of a written order.")
        older = docx(*clauses(older_clause), table, footnotes=["Note one."], header="Old head")
        partner = docx(P("The Seller shall deliver the ", C(5, "Goods"), " within 60 days of the order."), *clauses()[1:2],
                       P("Risk passes to the Buyer when the Goods are loaded."), *clauses()[3:],
                       T(rows=[["A1", "b1"], ["a2", "b2"]]), footnotes=["Note one."], header="Head",
                       comments=[Comment(5, "Partner", "Define Goods?"), Comment(6, "Associate", "Agreed.", parent=5)])
        tax = docx(*clauses()[:1], P("The Buyer shall pay the price within ", Del("14", "Tax"), Ins("30", "Tax"), " days of delivery."),
                   *clauses()[2:], table, footnotes=["Note one, as amended."], header="Head and title")
        associate = docx(*clauses((2, "Risk passes to the Buyer on signature of the delivery note."),
                                  (3, "This agreement is governed by the laws of England and Wales only.")),
                         table, footnotes=["Note one."], header="Head")
        counsel = docx(*clauses((3, "This agreement is governed by the laws of England and Wales exclusively.")),
                       table, footnotes=["Note one."], header="Head")
        old = docx(*clauses(older_clause), T(rows=[["a1", "B1"], ["a2", "b2"]]), footnotes=["Note one."], header="Old head")
        inputs = [MergeInput("partner.docx", partner, "Partner"), MergeInput("tax.docx", tax, "Tax"),
                  MergeInput("associate.docx", associate, "Associate"), MergeInput("counsel.docx", counsel, "Counsel"),
                  MergeInput("old.docx", old, "Old", base_version_id="v1")]
        copies = {"Partner": partner, "Tax": tax, "Associate": associate, "Counsel": counsel, "Old": old}
        return current, older, inputs, copies

    def test_full_fixture_matrix(self):
        from foldin import combine

        current, older, inputs, copies = self.matrix()
        result = combine(("v2", current), inputs, {"v1": older, "v2": current}, when=WHEN)
        statuses = {row["author"]: row["status"] for row in result.report["inputs"]}
        self.assertEqual(statuses, {"Partner": "collisions", "Tax": "clean", "Associate": "collisions",
                                    "Counsel": "collisions", "Old": "clean"})
        self.assertEqual(len(result.report["collisions"]), 2)
        self.assertEqual(result.report["unplaced"], [])
        current_text = stories_text(current)
        for author in ("Tax", "Old"):
            mine = view_as(result.docx, author)
            expected = stories_text(copies[author])
            if author == "Old":
                expected["header:word/header1.xml"] = current_text["header:word/header1.xml"]
                expected["body"][0] = current_text["body"][0]
            self.assertEqual(mine, expected, author)
        for author in ("Partner", "Associate", "Counsel"):
            mine = view_as(result.docx, author)["body"]
            theirs = stories_text(copies[author])["body"]
            for index, text in enumerate(theirs):
                if text != current_text["body"][index]:
                    self.assertEqual(mine[index], text, (author, index))
        self.assertIn(("Partner", "Define Goods?"), comment_texts(result.docx))
        self.assertIn(("Associate", "Agreed."), comment_texts(result.docx))

    def test_check_catches_broken_placement(self):
        from foldin import MergeInput, combine
        from foldin.writing import _Writer
        from tests.fixtures import docx

        current = docx(*clauses())
        copy = docx(*clauses((0, "The Seller shall deliver the Goods within 60 days of the order.")))
        original = _Writer.apply_edit

        def broken(writer, edit):
            if edit.text != "60":
                original(writer, edit)

        _Writer.apply_edit = broken
        try:
            result = combine(("v1", current), [MergeInput("p.docx", copy, "Partner")], {"v1": current}, when=WHEN)
        finally:
            _Writer.apply_edit = original
        (unplaced,) = result.report["unplaced"]
        self.assertEqual(unplaced["reason"], "check failed")
        self.assertEqual(result.report["inputs"][0]["status"], "unplaced")
        self.assertTrue(any(text.startswith("Couldn't place this change from Partner") for _, text in comment_texts(result.docx)))

    def test_ambiguous_and_unrelated_inputs_raise(self):
        from foldin import MergeInput, combine
        from foldin.errors import MergeError
        from tests.fixtures import P, docx

        v2 = docx(*clauses())
        v3 = docx(*clauses(), P("Neither party may assign this agreement without the written consent of the other party."))
        halfway = docx(*clauses(), P("Neither party may assign this agreement."))
        with self.assertRaises(MergeError) as caught:
            combine(("v3", v3), [MergeInput("h.docx", halfway, "Partner")], {"v2": v2, "v3": v3}, when=WHEN)
        self.assertEqual(caught.exception.code, "ambiguous_base")
        self.assertEqual(caught.exception.details["input"], 0)
        self.assertEqual({c["version_id"] for c in caught.exception.details["candidates"]}, {"v2", "v3"})
        unrelated = docx(P("Minutes of the board meeting."), P("Present: the directors."))
        with self.assertRaises(MergeError) as caught:
            combine(("v3", v3), [MergeInput("m.docx", unrelated, "Partner")], {"v2": v2, "v3": v3}, when=WHEN, title="the SPA")
        self.assertEqual((caught.exception.code, caught.exception.message), ("not_a_copy", "m.docx isn't a copy of the SPA."))

    def test_engine_imports_no_provider_code(self):
        import ast
        from pathlib import Path

        import foldin as package

        banned = ("provider", "openai", "anthropic", "llm", "assistant", "embedding", "semantic")
        for path in Path(package.__file__).parent.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for name in names:
                    self.assertFalse(any(word in name.lower() for word in banned), (path.name, name))


def combined(current_blocks, copies, base_blocks=None, **kwargs):
    """Run the engine: copies are (author, blocks), reviewed on base_blocks (default: current)."""
    from foldin import MergeInput, combine
    from tests.fixtures import docx

    current = docx(*current_blocks, **kwargs)
    versions = {"current": current}
    base_id = None
    if base_blocks:
        versions["old"] = docx(*base_blocks, **kwargs)
        base_id = "old"
    inputs = [MergeInput(f"{author}.docx", docx(*blocks, **copy_kwargs), author, base_id or "current")
              for author, blocks, copy_kwargs in copies]
    return combine(("current", current), inputs, versions, when=WHEN)


class ReviewFixTests(TestCase):
    """Findings from the whole-branch review, each pinned by a test."""

    def test_two_edits_on_text_changed_since_make_one_clean_version(self):
        from tests.fixtures import P

        old = [P("The Seller shall deliver the Goods within 30 days.")]
        current = [P("Supplier must ship products in one month.")]
        copy = [P("The Vendor shall deliver the Goods within 60 days.")]
        result = combined(current, [("Partner", copy, {})], base_blocks=old)
        mine = view_as(result.docx, "Partner")["body"][0]
        self.assertEqual(mine, "The Vendor shall deliver the Goods within 60 days.")
        ((_, note),) = comment_texts(result.docx)
        self.assertIn('Partner: "The Vendor shall deliver the Goods within 60 days."', note)

    def test_shared_deletion_is_credited_to_everybody_in_the_clash(self):
        from tests.fixtures import P

        current = [P("Payment is due on demand and without set-off.")]
        result = combined(current, [("Ben", [P("Payment is due without set-off.")], {}),
                                    ("Ava", [P("Payment is due on demand promptly and without set-off.")], {})])
        deleters = {a for k, a, _ in revisions(result.docx) if k == "del"}
        self.assertEqual(deleters, {"Ben and Ava"})
        ((_, note),) = comment_texts(result.docx)
        self.assertIn("Ben: deleted it", note)

    def test_editing_commented_text_does_not_duplicate_the_comment(self):
        from tests.fixtures import C, Comment, P

        current = [P("See the ", C(1, "notice period of 30 days"), ".")]
        copy = [P("See the ", C(1, "notice period of 60 days"), ".")]
        result = combined(current, [("Partner", copy, {"comments": [Comment(1, "Counsel", "Check period.")]})],
                          comments=[Comment(1, "Counsel", "Check period.")])
        self.assertEqual(comment_texts(result.docx).count(("Counsel", "Check period.")), 1)
        self.assertEqual(result.report["unplaced"], [])

    def test_insertion_at_paragraph_start_beside_another_edit_is_placed(self):
        from tests.fixtures import P

        result = combined([P("Seller pays the price in full on Monday.")], [("Ava", [P("Seller pays the price in full on Friday.")], {}),
                                                                            ("Ben", [P("The Seller pays the price in full on Monday.")], {})])
        self.assertEqual(result.report["unplaced"], [])
        self.assertIn(("ins", "Ben", "The "), revisions(result.docx))
        self.assertEqual(view_as(result.docx, "Ben")["body"][0], "The Seller pays the price in full on Monday.")

    def test_long_clean_copy_matches_quickly_and_is_not_ambiguous(self):
        import time

        from foldin.base_match import match_base
        from foldin.reading import read_docx
        from tests.fixtures import P, docx

        texts = [f"Clause {n}. The parties agree that obligation number {n} applies to the Goods and the Services "
                 f"described in schedule {n % 7} until completion." for n in range(400)]
        v2 = read_docx(docx(*[P(t) for t in texts]))
        v3 = read_docx(docx(*[P(t) for t in texts], P("Neither party may assign this agreement without consent.")))
        edited = list(texts)
        edited[10] = edited[10].replace("Goods", "Products")
        copy = read_docx(docx(*[P(t) for t in edited]))
        started = time.monotonic()
        result = match_base(copy, [("v2", v2), ("v3", v3)])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((result.state, result.version_id), ("match", "v2"))

    def test_a_style_the_document_lacks_is_reported(self):
        from tests.fixtures import B, P

        base = view(P("Heading text."), P("Plain words here."))
        copy = view(P("Heading text.", style="Heading1"), P("Plain ", B("new"), " words here."))
        from foldin.changes import changes_for

        result = changes_for(0, base, copy, author="Associate")
        self.assertEqual([u.description for u in result.unsupported], ["Formatting change by Associate"])
        self.assertEqual([s.name for s in result.edits[0].settings], ["b"])

    def test_check_catches_a_misplaced_edit(self):
        from foldin import changes as change_module
        from foldin.changes import Edit

        original = change_module.changes_for

        def shifted(*args, **kwargs):
            result = original(*args, **kwargs)
            result.edits = [Edit(e.input, e.story, e.para_key, e.start + 4, e.end + 4, e.text, e.author, e.date, e.origin)
                            if isinstance(e, Edit) else e for e in result.edits]
            return result

        change_module.changes_for = shifted
        try:
            result = combined(clauses(), [("Partner", clauses(SIXTY_CLAUSE), {})])
        finally:
            change_module.changes_for = original
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["check failed"])
        self.assertEqual(result.report["inputs"][0]["status"], "unplaced")


SIXTY_CLAUSE = (0, "The Seller shall deliver the Goods within 60 days of the order.")


def _rewrite(raw, name, change):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == name:
                data = change(data.decode()).encode()
            target.writestr(info, data)
    return out.getvalue()


class PullRequestReviewTests(TestCase):
    """Findings from the independent review of the pull request, each pinned by a test."""

    def test_highly_compressed_file_is_refused_before_it_is_expanded(self):
        import zipfile

        from foldin.errors import MergeError
        from foldin.reading import read_docx

        namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        paragraph = f"<w:p><w:r><w:t>{'a' * 1000}</w:t></w:r></w:p>"
        xml = f'<w:document xmlns:w="{namespace}"><w:body>' + paragraph * 20000 + "</w:body></w:document>"
        out = io.BytesIO()
        with ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", xml)
        with self.assertRaises(MergeError) as caught:
            read_docx(out.getvalue())
        self.assertEqual(caught.exception.code, "unreadable")

    def test_failed_paragraph_does_not_drop_another_persons_paragraph_at_the_same_place(self):
        from foldin.writing import _Writer
        from tests.fixtures import P

        original = _Writer._clean_inserted

        def broken(writer, element, item):
            made = original(writer, element, item)
            if item.author == "Anne":
                next(made.iter(W + "t")).text = "Wrong words"
            return made

        current = [P("Alpha clause one is here."), P("Beta clause two is here.")]
        anne = [P("Alpha clause one is here."), P("Gamma brand new paragraph from A."), P("Beta clause two is here.")]
        bob = [P("Alpha clause one is here."), P("Delta entirely different paragraph from B."), P("Beta clause two is here.")]
        with patch.object(_Writer, "_clean_inserted", broken):
            result = combined(current, [("Anne", anne, {}), ("Bob", bob, {})])
        self.assertIn("Delta entirely different paragraph from B.", stories_text(result.docx)["body"])
        self.assertEqual(result.report["inputs"][1]["status"], "clean")

    def test_update_to_latest_keeps_each_persons_version_of_a_clash(self):
        from foldin import MergeInput, combine
        from tests.fixtures import P, docx

        v1 = docx(P("The price is 10 dollars. Delivery is in May."), P("Second paragraph stays."))
        anne = docx(P("The price is 20 dollars. Delivery is in May."), P("Second paragraph stays."))
        bob = docx(P("The price is 30 dollars. Delivery is in May."), P("Second paragraph stays."))
        draft = combine(("v1", v1), [MergeInput("a.docx", anne, "Anne"), MergeInput("b.docx", bob, "Bob")],
                        {"v1": v1}, when=WHEN).docx
        v2 = docx(P("The price is 15 dollars. Delivery is in May."), P("Second paragraph stays."))
        result = combine(("v2", v2), [MergeInput("draft.docx", draft, "Me", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertIn("The price is 20 dollars.", view_as(result.docx, "Anne")["body"][0])
        self.assertIn("The price is 30 dollars.", view_as(result.docx, "Bob")["body"][0])
        self.assertNotIn("2030", view_as(result.docx, "Anne")["body"][0])
        notes = [text for author, text in comment_texts(result.docx) if author == "Foldin"]
        self.assertEqual(len(notes), 1)
        self.assertIn("Bob", notes[0])

    def test_comment_links_from_a_copy_do_not_dangle(self):
        from tests.fixtures import C, Comment, P, docx

        current = docx(P("Alpha clause one is here."), P("Beta clause two is here."))
        copy = docx(P(C(1, "Alpha"), " clause one is here."), P("Beta clause two is here."),
                    comments=[Comment(1, "Anne", "See ")])
        copy = _rewrite(copy, "word/comments.xml", lambda s: s.replace(
            "See </w:t></w:r>", 'See </w:t></w:r><w:hyperlink r:id="rIdC1"><w:r><w:t>link</w:t></w:r></w:hyperlink>'))
        from foldin import MergeInput, combine

        result = combine(("v1", current), [MergeInput("a.docx", copy, "Anne")], {"v1": current}, when=WHEN)
        comments = _xml(result.docx, "word/comments.xml")
        self.assertNotIn("r:id=", comments)
        self.assertIn(("Anne", "See link"), comment_texts(result.docx))


def _with_image(raw, data):
    """``raw`` with a one-pixel-style image part behind relationship rIdImg."""
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w") as target:
        for info in source.infolist():
            content = source.read(info)
            if info.filename == "word/_rels/document.xml.rels":
                content = content.replace(b"</Relationships>", b'<Relationship Id="rIdImg" Type="http://schemas.openxmlformats.org/'
                                          b'officeDocument/2006/relationships/image" Target="media/image1.png"/></Relationships>')
            target.writestr(info, content)
        target.writestr("word/media/image1.png", data)
    return out.getvalue()


class NothingLostTests(TestCase):
    """Every kind of change a copy can hold is carried or reported. None may come back as clean."""

    def merge(self, base, copy):
        from foldin import MergeInput, combine

        return combine(("v1", base), [MergeInput("a.docx", copy, "Anne", "v1")], {"v1": base}, when=WHEN)

    def assert_reported(self, base, copy, reason):
        result = self.merge(base, copy)
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], [f"{reason} by Anne"])
        self.assertEqual(result.report["inputs"][0]["status"], "unplaced")
        notes = [text for author, text in comment_texts(result.docx) if author == "Foldin"]
        self.assertTrue(any(note.startswith("Couldn't place this change from Anne") for note in notes), notes)
        return result

    def test_part_changes_are_reported(self):
        from tests.fixtures import Link, P, T, docx

        base = docx(*clauses(), P("First item.", num=1), P("See ", Link("the policy"), "."), T(rows=[["a", "b"]]))
        document = "word/document.xml"
        for reason, part, old, new in [
            ("Page setup change", document, "<w:sectPr>", '<w:sectPr><w:pgSz w:w="20000" w:h="10000" w:orient="landscape"/>'),
            ("Table layout change", document, '<w:tcW w:w="2000" w:type="dxa"/>', '<w:tcW w:w="9000" w:type="dxa"/>'),
            ("Style change", "word/styles.xml", '<w:name w:val="Normal"/>', '<w:name w:val="Normal"/><w:rPr><w:strike/></w:rPr>'),
            ("Numbering change", "word/numbering.xml", "decimal", "lowerRoman"),
        ]:
            with self.subTest(reason):
                copy = _rewrite(base, part, lambda s: s.replace(old, new, 1))
                self.assertNotEqual(copy, base)
                self.assert_reported(base, copy, reason)

    def test_inline_content_changes_are_reported(self):
        from tests.fixtures import P, Raw, docx

        math = '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:r><m:t>%s</m:t></m:r></m:oMath>'
        symbol = '<w:r><w:sym w:font="Wingdings" w:char="%s"/></w:r>'
        hidden = "<w:r>%s<w:t>secret</w:t></w:r>"
        for reason, xml, old, new in [
            ("Equation change", math, "2x", "9x"),
            ("Other change", symbol, "F0FE", "F0A8"), ("Formatting change", hidden, "", "<w:rPr><w:vanish/></w:rPr>"),
        ]:
            with self.subTest(reason):
                self.assert_reported(docx(*clauses(), P("Here: ", Raw(xml % old))), docx(*clauses(), P("Here: ", Raw(xml % new))), reason)

    def test_swapped_image_is_reported(self):
        from tests.fixtures import P, Raw, docx

        drawing = '<w:r><w:drawing><a:blip xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" r:embed="rIdImg"/></w:drawing></w:r>'
        raw = docx(*clauses(), P("Plan: ", Raw(drawing)))
        self.assert_reported(_with_image(raw, b"one"), _with_image(raw, b"two"), "Image change")
        self.assertEqual(self.merge(_with_image(raw, b"one"), _with_image(raw, b"one")).report["inputs"][0]["status"], "clean")

    def test_word_save_noise_is_not_a_change(self):
        from tests.fixtures import P, T, docx

        base = docx(*clauses(), P("First item.", num=1), T(rows=[["a", "b"]]))
        noisy = _rewrite(base, "word/document.xml", lambda s: s.replace("<w:p>", '<w:p w:rsidR="00FF00FF" w14:paraId="1234ABCD"><w:proofErr w:type="spellStart"/>')
                         .replace('w:w="2000"', 'w:w="2010"'))
        noisy = _rewrite(noisy, "word/numbering.xml", lambda s: s.replace('NumId w:val="0"', 'NumId w:val="7"').replace('abstractNumId="0"', 'abstractNumId="7"'))
        result = self.merge(base, noisy)
        self.assertEqual((result.report["inputs"][0]["status"], result.report["unplaced"]), ("clean", []))

    def test_updated_cross_reference_is_not_an_edit(self):
        from tests.fixtures import P, Raw, docx

        def clause(number, words):
            return P("Subject to clause ", Raw('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> REF _a \\r </w:instrText></w:r>'
                                               f'<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>{number}</w:t></w:r>'
                                               '<w:r><w:fldChar w:fldCharType="end"/></w:r>'), words)

        result = self.merge(docx(*clauses(), clause("4.1", ", the Seller may stop.")), docx(*clauses(), clause("4.2", ", the Seller must stop.")))
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual((result.report["inputs"][0]["placed"], result.report["inputs"][0]["automatic_updates"]), (1, 1))
        self.assertEqual(view_as(result.docx, "Anne")["body"][-1], "Subject to clause 4.1, the Seller must stop.")

    def test_inserted_footnote_does_not_overwrite_the_next_one(self):
        from tests.fixtures import docx

        base = docx(*clauses(), footnotes=["Old note about tax."])
        copy = docx(*clauses(), footnotes=["Brand new note on price.", "Old note about tax."])
        result = self.merge(base, copy)
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(stories_text(result.docx)["footnote:1"], ["Old note about tax."])
        self.assertEqual(stories_text(result.docx)["footnote:2"], ["Brand new note on price."])

    def test_edit_to_a_renumbered_footnote_reaches_the_right_note(self):
        from tests.fixtures import docx

        v1 = docx(*clauses(), footnotes=["The rate is five per cent."])
        v2 = docx(*clauses(), footnotes=["Added later on.", "The rate is five per cent."])
        copy = docx(*clauses(), footnotes=["The rate is six per cent."])
        from foldin import MergeInput, combine

        result = combine(("v2", v2), [MergeInput("a.docx", copy, "Anne", "v1")], {"v1": v1, "v2": v2}, when=WHEN)
        self.assertEqual(result.report["inputs"][0]["status"], "clean")
        self.assertEqual(stories_text(result.docx)["footnote:2"], ["The rate is six per cent."])
        self.assertEqual(stories_text(result.docx)["footnote:1"], ["Added later on."])

    def test_the_same_comment_twice_is_two_comments(self):
        from tests.fixtures import C, Comment, P, docx

        base = docx(P(C(1, "The Seller"), " shall deliver."), P("The Buyer shall pay."), comments=[Comment(1, "Anne", "Agreed.")])
        copy = docx(P(C(1, "The Seller"), " shall deliver."), P(C(2, "The Buyer"), " shall pay."),
                    comments=[Comment(1, "Anne", "Agreed."), Comment(2, "Anne", "Agreed.")])
        self.assertEqual(comment_texts(self.merge(base, copy).docx).count(("Anne", "Agreed.")), 2)


class StandaloneTests(TestCase):
    def test_engine_needs_only_lxml(self):
        import subprocess
        import sys

        code = ("import sys, foldin, foldin.cli, foldin.leftovers, foldin.styles\n"
                "print(sorted({m.split('.')[0] for m in sys.modules} & {'django', 'docx', 'requests', 'httpx'}))")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), "[]")

    def test_command_line_merges_a_copy_of_an_older_version(self):
        import contextlib
        import json
        import tempfile
        from pathlib import Path

        from foldin.cli import main
        from tests.fixtures import P, docx

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "v1.docx").write_bytes(docx(*clauses()))
            (root / "v2.docx").write_bytes(docx(*clauses(), P("Notices must be in writing.")))
            (root / "copy.docx").write_bytes(docx(*clauses(SIXTY_CLAUSE)))
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                code = main(["merge", str(root / "v2.docx"), f"{root / 'copy.docx'}:Anne", "--version", str(root / "v1.docx"),
                             "--out", str(root / "out.docx"), "--when", WHEN])
            report = json.loads(printed.getvalue())
            self.assertEqual((code, report["inputs"][0]["author"], report["inputs"][0]["base_version_id"]), (0, "Anne", "v1.docx"))
            body = stories_text((root / "out.docx").read_bytes())["body"]
            self.assertIn("60 days", body[0])
            self.assertEqual(body[-1], "Notices must be in writing.")


class PhraseTests(TestCase):
    """Found by the merge benchmark: changes to one phrase must not blend into wording nobody wrote."""

    TEXT = "No party may assign its rights without prior written consent, which may be refused."

    def test_two_rewrites_of_one_phrase_clash_even_on_different_words(self):
        from tests.fixtures import P

        result = combined([P(self.TEXT)], [("Ava", [P(self.TEXT.replace("consent", "approval"))], {}),
                                           ("Ben", [P(self.TEXT.replace("prior", "express"))], {})])
        (clash,) = result.report["collisions"]
        self.assertEqual((clash["snippet"], clash["authors"]), ("prior written consent", ["Ava", "Ben"]))
        (note,) = [text for author, text in comment_texts(result.docx) if author == "Foldin"]
        self.assertIn('Ava: "prior written approval"', note)
        self.assertIn('Ben: "express written consent"', note)

    def test_rewrite_of_a_phrase_that_moved_on_clashes_with_the_current_version(self):
        from tests.fixtures import P

        result = combined([P(self.TEXT.replace("consent", "approval"))], [("Ben", [P(self.TEXT.replace("prior", "express"))], {})],
                          base_blocks=[P(self.TEXT)])
        (clash,) = result.report["collisions"]
        self.assertTrue(clash["against_current"])
        (note,) = [text for author, text in comment_texts(result.docx) if author == "Foldin"]
        self.assertIn('Current version: "prior written approval"', note)
        self.assertIn('Ben: "express written consent"', note)

    def test_changes_further_apart_in_a_sentence_still_combine(self):
        from tests.fixtures import P

        result = combined([P(self.TEXT)], [("Ava", [P(self.TEXT.replace("No party", "Neither party"))], {}),
                                           ("Ben", [P(self.TEXT.replace("refused", "withheld"))], {})])
        self.assertEqual((result.report["collisions"], result.report["unplaced"]), ([], []))

    def test_retyped_phrase_is_credited_to_the_person_who_tracked_it(self):
        from tests.fixtures import Del, Ins, P

        before, after = self.TEXT.split("prior written consent")
        copy = P(before, Del("prior written consent", "Junior"), Ins("prior signed consent", "Junior"), after)
        result = combined([P(self.TEXT)], [("Partner", [copy], {})])
        self.assertEqual(sorted(revisions(result.docx)), [("del", "Junior", "written"), ("ins", "Junior", "signed")])

    def test_space_beside_a_tracked_word_keeps_its_place_and_its_author(self):
        from tests.fixtures import Del, Ins, P

        old = "Work is done outside normal hours."
        copy = P("Work is done ", Del("outside normal", "Junior"), Ins("entirely outside normal", "Junior"), " hours.")
        result = combined([P(old + " Costs are agreed first.")], [("Partner", [copy], {})], base_blocks=[P(old)])
        self.assertEqual(view_as(result.docx, "Junior")["body"][0], "Work is done entirely outside normal hours. Costs are agreed first.")
        self.assertEqual({author for _, author, _ in revisions(result.docx)}, {"Junior"})

    def test_a_changed_figure_is_shown_whole(self):
        from tests.fixtures import P

        text = "The target is 99.9 per cent."
        result = combined([P(text)], [("Ava", [P(text.replace("99.9", "99.5"))], {}), ("Ben", [P(text.replace("99.9", "99.95"))], {})])
        (note,) = [t for author, t in comment_texts(result.docx) if author == "Foldin"]
        self.assertIn('Ava: "99.5"', note)
        self.assertIn('Ben: "99.95"', note)

    def test_a_clause_deleted_beside_a_new_one_is_not_a_rewrite(self):
        from tests.fixtures import P

        gone = "The Supplier shall hand over all current records within thirty days of the end of the term."
        new = "A dispute about this clause is decided by an expert, whose decision is final unless plainly wrong."
        result = combined([*clauses(), P(gone)], [("Ava", [*clauses(), P(new)], {})])
        self.assertIn(("ins", "Ava", new), [(k, a, t) for k, a, t in revisions(result.docx)])
        self.assertEqual(view_as(result.docx, "Ava")["body"][-2:], ["", new])


class NotePlaceTests(TestCase):
    """A comment inside a header or footnote can stop the file from opening, so notes about them go in the body."""

    def outside_body(self, raw):
        import io
        import zipfile

        names = zipfile.ZipFile(io.BytesIO(raw)).namelist()
        return [n for n in names if n.startswith(("word/header", "word/footer", "word/footnotes")) and "comment" in _xml(raw, n)]

    def test_notes_about_headers_and_footnotes_sit_in_the_body(self):
        from foldin import MergeInput, combine
        from tests.fixtures import docx

        base = docx(*clauses(), footnotes=["The rate is five per cent."], header="Draft one")
        ava = docx(*clauses(), footnotes=["The rate is six per cent."], header="Draft two")
        ben = docx(*clauses(), footnotes=["The rate is nine per cent."], header="Draft three")
        result = combine(("v1", base), [MergeInput("a", ava, "Ava"), MergeInput("b", ben, "Ben")], {"v1": base}, when="2026-11-20T10:00:00Z")
        self.assertEqual(len(result.report["collisions"]), 2)
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(self.outside_body(result.docx), [])
        notes = [text for author, text in comment_texts(result.docx) if author == "Foldin"]
        self.assertTrue(any(n.startswith("In a header: ") and 'Ava: "two"' in n and 'Ben: "three"' in n for n in notes), notes)
        self.assertTrue(any("footnote" in n.split(":")[0] and 'Ava: "six"' in n and 'Ben: "nine"' in n for n in notes), notes)

    def test_layout_that_only_repeats_the_style_is_not_a_change(self):
        from lxml import etree

        from foldin.leftovers import Package, _own_layout
        from foldin.reading import W
        from tests.fixtures import P, docx

        package = Package(docx(P("Text.")))
        ns = W[1:-1]
        package.styles = etree.fromstring(f'''<w:styles xmlns:w="{ns}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:pPr>
            <w:spacing w:after="60" w:line="346"/></w:pPr></w:style><w:style w:type="paragraph" w:styleId="Clause"><w:basedOn w:val="Normal"/>
            <w:pPr><w:jc w:val="both"/></w:pPr></w:style></w:styles>''')
        read = lambda inner: _own_layout(etree.fromstring(f'<w:pPr xmlns:w="{ns}"><w:pStyle w:val="Clause"/>{inner}</w:pPr>'), package, None)  # noqa: E731
        plain = read("")
        self.assertEqual(read('<w:widowControl/><w:spacing w:before="0" w:after="60" w:line="346" w:lineRule="auto"/><w:jc w:val="both"/><w:rPr/>'), plain)
        for changed in ('<w:jc w:val="left"/>', '<w:spacing w:after="0"/>', '<w:ind w:left="720"/>', '<w:keepNext/>', '<w:widowControl w:val="0"/>'):
            self.assertNotEqual(read(changed), plain, changed)
