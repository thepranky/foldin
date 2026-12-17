"""The merge benchmark must reward a good merge and punish a bad one."""

import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest import TestCase

from benchmark.build import CASES, Builder
from benchmark.rounds import ROUNDS, RoundBuilder
from benchmark.run import foldin
from benchmark.score import score
from foldin.reading import read_docx


def part_text(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return archive.read("word/document.xml").decode()


class MergeBenchmarkTests(TestCase):
    def test_smallest_agreement(self):
        self.smallest(Builder, CASES[0])

    def test_smallest_specialist_round(self):
        truth = self.smallest(RoundBuilder, ROUNDS[0])
        self.assertEqual((truth["round"], len(truth["copies"]) > 4), ("one version", True))
        self.assertGreater(sum(op["type"] in {"comment", "reply"} for op in truth["ops"]), len(truth["ops"]) / 3)
        self.assertTrue(any(len({o["person"] for o in truth["ops"] if o.get("clash") == op.get("clash")}) == 3 for op in truth["ops"] if op.get("clash")))

    def test_a_copy_of_a_copy_must_not_double_anything(self):
        case = next(c for c in ROUNDS if c[0].startswith("15"))  # one specialist marks up a colleague's copy
        self.assertEqual(self.smallest(RoundBuilder, case)["round"], "one version")

    def smallest(self, builder, case):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            folder = work / "inputs"
            truth = builder(case, "1").build(folder)
            current = (folder / truth["current"]).read_bytes()
            info = foldin(folder, truth, work, None)
            good = score(truth, current, (work / "merged.docx").read_bytes(), json.loads((work / "report.json").read_text(encoding="utf-8")),
                         {c["file"]: (folder / c["file"]).read_bytes() for c in truth["copies"]})
            nothing = score(truth, current, current)
        self.assertEqual(info, {"bases_right": len(truth["copies"]), "asked": 0})
        self.assertEqual((good["problems"], good["damaged"], good["invented"], good["doubled"], good["needless"], sum(good["faults"].values())), ([], 0, 0, 0, 0, 0))
        self.assertGreater(good["changes"]["kept"], 10)
        self.assertEqual((set(nothing["changes"]), set(nothing["clashes"])), ({"lost"}, {"lost"}))
        return truth

    def test_the_score_sees_damage_that_leaves_the_words_alone(self):
        from lxml import etree

        from tests.test_carry import W, part, rewrite

        def removed(root, *tags):
            for node in [n for n in root.iter(*(W + t for t in tags))]:
                node.getparent().remove(node)

        def unnumbered(root):
            for p in [p for p in root.iter(W + "p") if p.find(f"{W}pPr/{W}rPr/{W}ins") is not None]:
                removed(p, "numPr", "pStyle")

        def slanted(root):
            for node in list(root.iter(W + "ins")):
                for run in node.iter(W + "r"):
                    removed(run, "rPr")
                    run.insert(0, etree.fromstring(f'<w:rPr xmlns:w="{W[1:-1]}"><w:i/></w:rPr>'))

        def big(root):
            for run in root.iter(W + "r"):
                if run.getparent().tag == W + "p" and run.find(W + "t") is not None:
                    removed(run, "rPr")
                    run.insert(0, etree.fromstring(f'<w:rPr xmlns:w="{W[1:-1]}"><w:i/><w:sz w:val="60"/></w:rPr>'))

        def same_id(root):
            for node in root.iter(W + "ins", W + "del"):
                node.set(W + "id", "7")

        def in_field(root):
            end = next(n for n in root.iter(W + "fldChar") if n.get(W + "fldCharType") == "end" and n.getparent().getparent().tag == W + "p")
            end.getparent().addprevious(etree.fromstring(f'<w:ins xmlns:w="{W[1:-1]}" w:id="99999" w:author="X"><w:r><w:t>new</w:t></w:r></w:ins>'))

        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            folder = work / "inputs"
            truth = RoundBuilder(ROUNDS[0], "1").build(folder)
            read = lambda name: (folder / name).read_bytes()  # noqa: E731
            foldin(folder, truth, work, None)
            merged, copies = (work / "merged.docx").read_bytes(), {c["file"]: read(c["file"]) for c in truth["copies"]}
            faults = lambda raw: score(truth, read(truth["current"]), raw, None, copies)["faults"]  # noqa: E731
            self.assertEqual(set(faults(merged).values()), {0})
            for kind, damage in (("unlike the copy", unnumbered), ("unlike the copy", slanted), ("restyled", big), ("same id", same_id), ("inside a field", in_field),
                                 ("bookmarks gone", lambda root: removed(root, "bookmarkStart"))):
                root = part(merged)
                damage(root)
                xml = etree.tostring(root).decode()
                raw = rewrite(merged, "word/document.xml", part_text(merged), xml)
                with self.subTest(damage):
                    self.assertGreater(faults(raw)[kind], 0)

    def test_a_report_without_the_persons_name_tells_nobody(self):
        truth = {"pending_author": "Sam", "copies": [], "versions": [], "texts": {"b1": "The Buyer pays within 30 days."}, "base_texts": {},
                 "ops": [{"id": "1", "type": "edit", "person": "Anne", "block": "b1", "old": "30 days", "new": "a period of sixty days"}]}
        from tests.fixtures import P, docx

        raw = docx(P("The Buyer pays within 30 days."), P("English law applies."))
        for who, result in ((["Anne"], "reported"), ([], "lost")):
            rows = {"unplaced": [{"authors": who, "snippet": "The Buyer pays within a period of sixty days."}]}
            self.assertEqual(score(truth, raw, raw, rows)["changes"], {result: 1})

    def test_a_moved_clause_left_in_its_old_place_is_not_a_good_merge(self):
        from tests.fixtures import Del, Ins, P, docx

        one, two, three = "The Buyer pays within 30 days.", "English law applies.", "Notices go by post."
        truth = {"pending_author": "Sam", "copies": [], "versions": [], "texts": {"b1": one, "b2": two, "b3": three}, "base_texts": {"b1": one},
                 "ops": [{"id": "1", "type": "move", "person": "Anne", "block": "b1", "after": "b2"}]}
        for first, good in ((P(Del(one, "Anne")), True), (P(one), False)):
            new = docx(first, P(two), P(Ins(one, "Anne")), P(three))
            self.assertEqual(score(truth, docx(P(one), P(two), P(three)), new)["changes"].get("kept", 0), int(good))

    def test_a_drafting_note_is_planted_at_words_that_appear_once(self):
        case = next(c for c in ROUNDS if c[0].startswith("15"))
        with tempfile.TemporaryDirectory() as temp:
            truth = RoundBuilder(case, "302").build(Path(temp))  # a clause that says "of this agreement." twice
        notes = [op for op in truth["ops"] if op["type"] == "edit" and op["new"].endswith(".]")]
        self.assertTrue(notes)
        for op in notes:
            self.assertEqual(truth["texts"].get(op["block"], op["old"]).count(op["old"]), 1, op)

    def test_nobody_is_said_to_edit_a_footnote_they_deleted(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            truth = Builder(CASES[8], "73").build(folder)  # one person deletes the clause that holds a note
            files = {c["person"]: folder / c["file"] for c in truth["copies"]}
            for op in truth["ops"]:
                if "no later than Friday" in op.get("new", "") and op["person"] in files:
                    notes = [p.text for story in read_docx(files[op["person"]].read_bytes()).stories.values() for p in story.paras]
                    self.assertTrue(any("no later than Friday" in text for text in notes), op)

    def test_a_link_in_a_deleted_clause_is_left_alone(self):
        *case, copies = CASES[4]
        with tempfile.TemporaryDirectory() as temp:
            truth = Builder((*case, [(*copy[:3], False) for copy in copies]), "223").build(Path(temp))
        self.assertGreater(len(truth["ops"]), 40)
