"""Regression tests for script-specific formatting, comments and repeated text."""

import random
from difflib import SequenceMatcher
from time import perf_counter
from unittest import TestCase

from foldin.reading import read_docx
from tests.fixtures import C, Comment, P, docx, text_of
from tests.test_carry import R, W, merge, notes, part, rewrite, run, words
from tests.test_styles import _with


def formatted(properties):
    return docx(P(run("العربية 中文", properties)))


class ScriptFormattingTests(TestCase):
    def tracked(self, old, new):
        result = merge(formatted(old), ("Anne", formatted(new)))
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        change, = part(result.docx).iter(W + "rPrChange")
        self.assertEqual(change.get(W + "author"), "Anne")
        return change.getparent(), change.find(W + "rPr")

    def test_complex_settings_add_and_remove_independently(self):
        for name, xml in (("bCs", "<w:bCs/>"), ("iCs", "<w:iCs/>"), ("szCs", '<w:szCs w:val="28"/>')):
            with self.subTest(name=name):
                props, old = self.tracked("<w:b/>", "<w:b/>" + xml)
                self.assertIsNotNone(props.find(W + name))
                self.assertIsNone(old.find(W + name))
                props, old = self.tracked("<w:b/>" + xml, "<w:b/>")
                self.assertIsNone(props.find(W + name))
                self.assertIsNotNone(old.find(W + name))
                self.assertIsNotNone(props.find(W + "b"))

    def test_bold_and_twins_written_once(self):
        for names in (["b"], ["b", "bCs"], ["b", "bCs", "i", "iCs", "sz", "szCs"]):
            xml = "".join(f'<w:{n} w:val="24"/>' if n.startswith("sz") else f"<w:{n}/>" for n in names)
            props, _ = self.tracked("", xml)
            self.assertEqual([n.tag for n in props], [W + n for n in names + ["rPrChange"]])

    def test_ordinary_bold_keeps_explicit_off_twin(self):
        props, _ = self.tracked("", '<w:b/><w:bCs w:val="0"/>')
        self.assertEqual(props.find(W + "bCs").get(W + "val"), "0")

    def test_script_fonts_and_themes_with_explicit_fallback(self):
        for attr in ("eastAsia", "cs", "hAnsi", "asciiTheme", "eastAsiaTheme", "cstheme", "hAnsiTheme"):
            with self.subTest(attr=attr):
                fallback = ' w:ascii="Arial"' + (' w:eastAsia="SimSun" w:cs="Arial" w:hAnsi="Arial"' if attr.lower().endswith("theme") else "")
                before, after = ("minorEastAsia", "majorEastAsia") if attr.lower().endswith("theme") else ("SimSun", "KaiTi")
                props, old = self.tracked(*(f'<w:rFonts{fallback} w:{attr}="{font}"/>' for font in (before, after)))
                self.assertEqual(props.find(W + "rFonts").get(W + attr), after)
                self.assertEqual(old.find(W + "rFonts").get(W + attr), before)

    def test_current_script_formatting_survives_other_script_changes(self):
        current = formatted('<w:rFonts w:ascii="Arial"/><w:bCs/>')
        copy = formatted('<w:rFonts w:eastAsia="KaiTi"/><w:b/>')
        result = merge(formatted(""), ("Anne", copy), current=current)
        self.assertEqual(result.report["unplaced"], [])
        props = next(part(result.docx).iter(W + "rPrChange")).getparent()
        self.assertIsNotNone(props.find(W + "bCs"))
        self.assertEqual(dict(props.find(W + "rFonts").attrib), {W + "ascii": "Arial", W + "eastAsia": "KaiTi"})

    def test_conflicting_complex_sizes_and_fonts_are_reported(self):
        for template in ('<w:szCs w:val="{}"/>', '<w:rFonts w:eastAsia="{}"/>'):
            a, b = (formatted(template.format(x)) for x in ("24", "28"))
            result = merge(formatted(""), ("Anne", a), ("Ben", b))
            self.assertEqual([u["authors"] for u in result.report["unplaced"]], [["Anne"], ["Ben"]])
            self.assertEqual(list(part(result.docx).iter(W + "rPrChange")), [])


class CommentTests(TestCase):
    def test_moved_comment_is_reported_with_requested_words(self):
        comments = [Comment(1, "Sam", "Check this.")]
        base = docx(P(C(1, "First"), " or second?"), P("Another clause."), comments=comments)
        for copy, target in (
            (docx(P("First or ", C(1, "second"), "?"), P("Another clause."), comments=comments), "second"),
            (docx(P("First or second?"), P("Another ", C(1, "clause"), "."), comments=comments), "clause"),
        ):
            result = merge(base, ("Anne", copy))
            row, = result.report["unplaced"]
            self.assertIn("comment", row["reason"].lower())
            self.assertEqual(row["authors"], ["Anne"])
            self.assertIn(target, row["detail"])
            self.assertIn("Check this.", notes(result.docx)[0])
            original, = [c for c in read_docx(result.docx).comments if c.author == "Sam"]
            self.assertEqual((original.para_key, original.start, original.end), ("body:0", 0, 5))

    def test_renumbered_identical_comments_and_edits_before_them_are_not_moves(self):
        comments = [Comment(i, "Sam", "Check this.") for i in (1, 2)]
        base = docx(P(C(1, "First"), " or ", C(2, "second"), "?"), comments=comments)
        copy = docx(P("Choose ", C(2, "First"), " or ", C(1, "second"), "?"), comments=comments)
        result = merge(base, ("Anne", copy))
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(len(read_docx(result.docx).comments), 2)

    def test_new_comment_links_use_their_own_part_and_fresh_ids(self):
        def linked(label, target):
            raw = docx(P(C(1, "Clause")), comments=[Comment(1, label, label)])
            raw = rewrite(raw, "word/comments.xml", "<w:r>", '<w:hyperlink r:id="rId1"><w:r>')
            raw = rewrite(raw, "word/comments.xml", "</w:r>", "</w:r></w:hyperlink>")
            rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                    f'Target="{target}" TargetMode="External"/></Relationships>')
            return _with(raw, {"word/_rels/comments.xml.rels": rels})

        targets = {"Anne": "https://example.org/one", "Ben": "https://example.org/two"}
        result = merge(docx(P("Clause")), *((name, linked(name, url)) for name, url in targets.items()))
        self.assertEqual(result.report["unplaced"], [])
        links = list(part(result.docx, "word/comments.xml").iter(W + "hyperlink"))
        self.assertEqual(len(links), 2)
        rels = part(result.docx, "word/_rels/comments.xml.rels")
        external = {r.get("Id"): r.get("Target") for r in rels if r.get("TargetMode") == "External" and r.get("Type").endswith("/hyperlink")}
        self.assertEqual({words(link): external[link.get(R + "id")] for link in links}, targets)


class ExactMatchingTests(TestCase):
    def test_repeated_schedule_merge(self):
        old = " ".join("Item costs GBP 100." for _ in range(400))
        new = old.replace("100", "110")
        base, copy = docx(P(old)), docx(P(new))
        start = perf_counter()
        result = merge(base, ("Anne", copy))
        elapsed = perf_counter() - start
        self.assertLess(elapsed, 5)
        self.assertEqual(text_of(result.docx), [new])
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual(result.report["inputs"][0]["placed"], 400)

    def test_exact_opcodes_and_ratio(self):
        from foldin.changes import _token_matcher

        for seed in range(500):
            rng = random.Random(seed)
            vocab = ["x", " ", "100", "月", "z", "1000", "!"][:rng.randrange(1, 8)]
            low, high = (0, 64) if seed % 3 == 0 else (64, 400)
            a = rng.choices([*vocab, "only in a"], k=rng.randrange(low, high))
            b = rng.choices(vocab, k=rng.randrange(low, high))
            with self.subTest(seed=seed):
                expected = SequenceMatcher(None, a, b, autojunk=False)
                actual = _token_matcher(a, b)
                self.assertEqual(actual.get_opcodes(), expected.get_opcodes())
                self.assertEqual(actual.ratio(), expected.ratio())
                bounds = [i for seq in (a, b) for i in sorted(rng.choices(range(len(seq) + 1), k=2))]
                self.assertEqual(actual.find_longest_match(*bounds), expected.find_longest_match(*bounds))
