import io
from unittest import TestCase
from zipfile import ZIP_DEFLATED, ZipFile

from foldin.errors import MergeError
from foldin.reading import read_docx, run_format
from foldin.styles import paragraph_formats
from tests.fixtures import P, Raw, T, docx

STYLES = (
    '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri"/><w:sz w:val="22"/></w:rPr></w:rPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Body"><w:name w:val="Body"/><w:basedOn w:val="Normal"/>'
    '<w:rPr><w:rFonts w:ascii="Georgia"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Clause"><w:name w:val="Clause"/><w:basedOn w:val="Body"/>'
    '<w:rPr><w:sz w:val="24"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Heading1"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Outlined"><w:name w:val="Outlined"/><w:pPr><w:outlineLvl w:val="2"/></w:pPr></w:style>'
    '<w:style w:type="character" w:styleId="Mono"><w:name w:val="Mono"/><w:rPr><w:rFonts w:ascii="Courier New"/></w:rPr></w:style>'
)


def run(text, props=""):
    return Raw(f'<w:r><w:rPr>{props}</w:rPr><w:t>{text}</w:t></w:r>')


def numbering(*levels, overrides=""):
    lvls = "".join(f'<w:lvl w:ilvl="{i}"><w:start w:val="{s}"/><w:numFmt w:val="{f}"/><w:lvlText w:val="{t}"/></w:lvl>'
                   for i, (s, f, t) in enumerate(levels))
    return f'<w:abstractNum w:abstractNumId="0">{lvls}</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>' + overrides


class WordStylesTests(TestCase):
    def test_font_resolves_from_style_chain_and_defaults(self):
        rows = paragraph_formats(docx(P("plain"), P("body text", style="Body"), P("clause text", style="Clause"), styles_xml=STYLES))
        self.assertEqual((rows[0].font, rows[0].size), ("Calibri", "22"))
        self.assertEqual((rows[1].font, rows[1].size, rows[1].style), ("Georgia", "22", "Body"))
        self.assertEqual((rows[2].font, rows[2].size), ("Georgia", "24"))

    def test_direct_formatting_wins(self):
        rows = paragraph_formats(docx(
            P(run("direct", '<w:rFonts w:ascii="Arial"/><w:sz w:val="30"/>'), style="Body"),
            P(run("mono", '<w:rStyle w:val="Mono"/>'), style="Body"),
            P(run("a", '<w:rFonts w:ascii="Arial"/>'), run("bbb"), style="Body"),
            styles_xml=STYLES))
        self.assertEqual((rows[0].font, rows[0].size), ("Arial", "30"))
        self.assertEqual(rows[1].font, "Courier New")
        self.assertEqual(rows[2].font, "Georgia")  # dominant by characters
        self.assertEqual(rows[0].direct, run_format(_first_run(docx(P(run("direct", '<w:rFonts w:ascii="Arial"/><w:sz w:val="30"/>'))))))

    def test_numbering_counts_and_resets(self):
        xml = numbering((1, "decimal", "%1."), (1, "decimal", "%1.%2"))
        raw = docx(P("a", num=1), P("b", num=1), P("b1", num=1, level=1), P("c", num=1), numbering_xml=xml)
        self.assertEqual([r.number for r in paragraph_formats(raw)], ["1", "2", "2.1", "3"])
        self.assertEqual([r.num_level for r in paragraph_formats(raw)], [0, 0, 1, 0])

    def test_start_override_restarts(self):
        xml = numbering((1, "decimal", "%1."), overrides=(
            '<w:num w:numId="2"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="5"/></w:lvlOverride></w:num>'))
        rows = paragraph_formats(docx(P("a", num=1), P("b", num=2), P("c", num=2), numbering_xml=xml))
        self.assertEqual([r.number for r in rows], ["1", "5", "6"])

    def test_counters_shared_across_nums_of_one_abstract_list(self):
        xml = numbering((1, "decimal", "%1.")) + '<w:num w:numId="2"><w:abstractNumId w:val="0"/></w:num>'
        rows = paragraph_formats(docx(P("a", num=1), P("b", num=2), P("c", num=1), numbering_xml=xml))
        self.assertEqual([r.number for r in rows], ["1", "2", "3"])

    def test_start_override_applies_on_first_use_only(self):
        xml = numbering((1, "decimal", "%1."), overrides=(
            '<w:num w:numId="2"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'))
        rows = paragraph_formats(docx(P("a", num=1), P("b", num=1), P("c", num=2), P("d", num=2), numbering_xml=xml))
        self.assertEqual([r.number for r in rows], ["1", "2", "1", "2"])

    def test_theme_fonts_resolve_from_theme_part(self):
        theme = ('<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:themeElements><a:fontScheme name="x">'
                 '<a:majorFont><a:latin typeface="Cambria"/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/></a:minorFont>'
                 '</a:fontScheme></a:themeElements></a:theme>')
        themed = ('<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:ascii="Other"/></w:rPr></w:rPrDefault></w:docDefaults>'
                  '<w:style w:type="paragraph" w:styleId="Head"><w:name w:val="Head"/><w:rPr><w:rFonts w:asciiTheme="majorHAnsi"/></w:rPr></w:style>')
        raw = _with(docx(P("a"), P("b", style="Head"), styles_xml=themed), {"word/theme/theme1.xml": theme})
        rows = paragraph_formats(raw)
        self.assertEqual((rows[0].font, rows[1].font), ("Calibri", "Cambria"))
        direct = paragraph_formats(docx(P(run("a", '<w:rFonts w:ascii="Calibri"/>'))))
        self.assertEqual(rows[0].font, direct[0].font)
        self.assertEqual(paragraph_formats(docx(P("a"), styles_xml=themed))[0].font, "minorHAnsi")  # no theme part

    def test_superscript_digits_do_not_raise(self):
        styles = ('<w:style w:type="paragraph" w:styleId="X"><w:name w:val="X"/><w:pPr><w:outlineLvl w:val="²"/></w:pPr></w:style>')
        rows = paragraph_formats(docx(P("a", style="X"), P("b", num=1), styles_xml=styles,
                                      numbering_xml=numbering((1, "decimal", "%1.")).replace('w:val="1"/><w:numFmt', 'w:val="²"/><w:numFmt')))
        self.assertIsNone(rows[0].heading_level)
        self.assertEqual(rows[1].number, "1")

    def test_bullets_and_missing_parts_give_none(self):
        xml = numbering((1, "bullet", "o"))
        self.assertEqual(paragraph_formats(docx(P("a", num=1), numbering_xml=xml))[0].number, None)
        self.assertEqual(paragraph_formats(_without(docx(P("a", num=1)), "word/numbering.xml", "word/styles.xml"))[0].font, "")

    def test_heading_level_from_style(self):
        rows = paragraph_formats(docx(P("h1", style="Heading1"), P("h2", style="Heading2"), P("o", style="Outlined"), P("x"),
                                      styles_xml=STYLES))
        self.assertEqual([r.heading_level for r in rows], [1, 2, 3, None])

    def test_abstract_id_and_table_flag(self):
        xml = ('<w:abstractNum w:abstractNumId="7"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
               '<w:lvlText w:val="%1."/></w:lvl></w:abstractNum><w:num w:numId="3"><w:abstractNumId w:val="7"/></w:num>')
        rows = paragraph_formats(docx(P("a", num=3), P("b"), T([["cell"]]), numbering_xml=xml))
        self.assertEqual([r.abstract_id for r in rows], ["7", None, None])
        self.assertEqual([r.in_table for r in rows], [False, False, True])

    def test_key_matches_read_docx(self):
        raw = docx(P("one"), P("two", style="Body"), styles_xml=STYLES)
        self.assertEqual([r.key for r in paragraph_formats(raw)], [p.key for p in read_docx(raw).stories["body"].paras])

    def test_not_word_raises_domain_error(self):
        with self.assertRaises(MergeError) as caught:
            paragraph_formats(b"plain text")
        self.assertEqual(caught.exception.code, "not_word")

    def test_zip_bomb_refused(self):
        out = io.BytesIO()
        with ZipFile(out, "w", ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "<w:document/>")
            archive.writestr("word/styles.xml", b"0" * (20 * 1024**2))
        with self.assertRaises(MergeError):
            paragraph_formats(out.getvalue())


def _first_run(raw):
    from foldin.reading import W, open_package, story_parts
    with open_package(raw) as archive:
        return next(story_parts(archive)[0][2].iter(W + "r"))


def _without(raw, *names):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w", ZIP_DEFLATED) as archive:
        for item in source.infolist():
            if item.filename not in names:
                archive.writestr(item, source.read(item.filename))
    return out.getvalue()


def _with(raw, extra):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w", ZIP_DEFLATED) as archive:
        for item in source.infolist():
            archive.writestr(item, source.read(item.filename))
        for name, data in extra.items():
            archive.writestr(name, data)
    return out.getvalue()
