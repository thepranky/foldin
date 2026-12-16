"""Combine markups: formatting, layout, table rows, footnotes, links and text boxes go in as tracked changes."""

import io
from unittest import TestCase
from zipfile import ZipFile

from lxml import etree

from tests.fixtures import W_NS, B, C, Comment, Del, Ins, Link, P, Raw, T, docx

W = "{%s}" % W_NS
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WHEN = "2026-12-01T09:00:00Z"
TEXT = ["The Seller shall deliver the Goods within 30 days of the order.", "The Buyer shall pay the price within 14 days of delivery.",
        "This agreement is governed by the laws of England and Wales."]
ROWS = [["Item", "Charge"], ["Set-up", "100"], ["Support", "200"]]


def run(text, props=""):
    return Raw(f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{text}</w:t></w:r>')


def body(*first, rest=True):
    return [*(first or (P(TEXT[0]),)), *(P(t) for t in (TEXT[1:] if rest else []))]


def part(raw, name="word/document.xml"):
    with ZipFile(io.BytesIO(raw)) as archive:
        return etree.fromstring(archive.read(name))


def rewrite(raw, name, old, new, count=1):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == name:
                assert old.encode() in data, old
                data = data.replace(old.encode(), new.encode(), count)
            target.writestr(info, data)
    return out.getvalue()


def merge(base, *copies, current=None):
    from foldin import MergeInput, combine

    inputs = [MergeInput(f"{name}.docx", raw, name, "v1") for name, raw in copies]
    return combine(("v2", current) if current else ("v1", base), inputs, {"v1": base, **({"v2": current} if current else {})}, when=WHEN)


def words(node, deleted=False):
    return "".join(t.text or "" for t in node.iter(W + ("delText" if deleted else "t")))


def notes(raw):
    from foldin.reading import read_docx

    return [c.text for c in read_docx(raw).comments if c.author == "Foldin"]


def settle(root, accept):
    """Accept or reject every tracked change in a part, the way Word does."""
    gone, kept = ((W + "del", W + "ins") if accept else (W + "ins", W + "del"))
    for row in list(root.iter(W + "tr")):
        mark = row.find(W + "trPr/" + gone)
        if mark is not None:
            row.getparent().remove(row)
    for table in list(root.iter(W + "tbl")):
        if table.find(W + "tr") is None:
            table.getparent().remove(table)
    for paragraph in list(root.iter(W + "p")):
        if paragraph.find(f"{W}pPr/{W}rPr/{gone}") is None:
            continue
        # What is left of it runs on into the next paragraph.
        left = [c for c in paragraph if c.tag != W + "pPr" and not (c.tag == gone)]
        after = paragraph.getnext()
        if after is not None and after.tag == W + "p":
            at = 1 if after.find(W + "pPr") is not None else 0
            for child in reversed(left):
                after.insert(at, child)
            paragraph.getparent().remove(paragraph)
        elif all(any(a.tag == gone for a in n.iterancestors()) for c in left for n in c.iter(W + "t", W + "footnoteReference", W + "drawing")) and (after is not None or len(paragraph.getparent().findall(W + "p")) > 1):
            paragraph.getparent().remove(paragraph)
    for tag in ("rPrChange", "pPrChange"):
        for change in list(root.iter(W + tag)):
            now = change.getparent()
            if accept:
                now.remove(change)
                continue
            keep = [c for c in now if c.tag in {W + "rPr", W + "sectPr"}] if tag == "pPrChange" else []
            for child in list(now):
                now.remove(child)
            for child in [*(change[0] if len(change) else []), *keep]:
                now.append(child)
    for node in list(root.iter(gone)):
        node.getparent().remove(node)
    for node in list(root.iter(kept)):
        parent, at = node.getparent(), node.getparent().index(node)
        for child in reversed(list(node)):
            parent.insert(at, child)
        parent.remove(node)
    for node in root.iter(W + "delText"):
        node.tag = W + "t"
    for node in root.iter(W + "delInstrText"):
        node.tag = W + "instrText"
    for tag in ("rPr", "pPr", "trPr"):
        for node in [n for n in root.iter(W + tag) if not len(n)][::-1]:
            node.getparent().remove(node)
    return root


def shape(root):
    """Everything in a part that a reader could see, ignoring how the text is split into runs."""
    from foldin.leftovers import canonical

    out = []
    for paragraph in root.iter(W + "p"):
        props = paragraph.find(W + "pPr")
        pieces = []
        for node in paragraph.iter(W + "t", W + "tab", W + "footnoteReference"):
            owner = node.getparent()
            look = owner.find(W + "rPr")
            link = next((a.get(R + "id") or a.get(W + "anchor") for a in node.iterancestors() if a.tag == W + "hyperlink"), None)
            look = repr(canonical(look)) if look is not None else ""
            text = node.text or f"<{etree.QName(node).localname} {node.get(W + 'id')}>"
            if pieces and pieces[-1][1:] == (look, link):
                pieces[-1] = (pieces[-1][0] + text, look, link)
            else:
                pieces.append((text, look, link))
        out.append((repr(canonical(props)) if props is not None else "", len(list(paragraph.iterancestors(W + "tr"))), pieces))
    return out


class CarryCase(TestCase):
    def clean(self, result):
        self.assertEqual(result.report["unplaced"], [])
        self.assertEqual({row["status"] for row in result.report["inputs"]}, {"clean"})
        self.assertEqual(notes(result.docx), [])

    def rejects_to(self, result, current):
        with ZipFile(io.BytesIO(current)) as archive:
            names = [n for n in archive.namelist() if n in {"word/document.xml", "word/header1.xml"}]
        for name in names:
            self.assertEqual(shape(settle(part(result.docx, name), False)), shape(settle(part(current, name), False)))


class FormattingTests(CarryCase):
    def test_bold_is_a_tracked_format_change(self):
        base, copy = docx(*body()), docx(*body(P("The Seller ", B("shall deliver"), " the Goods within 30 days of the order.")))
        result = merge(base, ("Anne", copy))
        self.clean(result)
        changed = [r for r in part(result.docx).iter(W + "r") if r.find(f"{W}rPr/{W}rPrChange") is not None]
        self.assertEqual("".join(words(r) for r in changed), "shall deliver")
        self.assertEqual({r.find(f"{W}rPr/{W}rPrChange").get(W + "author") for r in changed}, {"Anne"})
        self.assertTrue(all(r.find(f"{W}rPr/{W}b") is not None for r in changed))
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.rejects_to(result, base)

    def test_the_person_who_tracked_the_format_gets_the_credit(self):
        mark = f'<w:b/><w:rPrChange w:id="900" w:author="Sam" w:date="{WHEN}"><w:rPr/></w:rPrChange>'
        copy = docx(*body(P(run("The Seller "), run("shall deliver", mark), run(" the Goods within 30 days of the order."))))
        result = merge(docx(*body()), ("Anne", copy))
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "rPrChange")}, {"Sam"})

    def test_removed_bold_is_carried_and_other_formatting_kept(self):
        base = docx(*body(P(run("The "), run("Seller", "<w:b/><w:i/>"), run(" shall deliver the Goods within 30 days of the order."))))
        copy = docx(*body(P(run("The "), run("Seller", "<w:i/>"), run(" shall deliver the Goods within 30 days of the order."))))
        result = merge(base, ("Anne", copy))
        self.clean(result)
        (changed,) = [r for r in part(result.docx).iter(W + "r") if r.find(f"{W}rPr/{W}rPrChange") is not None]
        self.assertIsNone(changed.find(f"{W}rPr/{W}b"))
        self.assertIsNotNone(changed.find(f"{W}rPr/{W}i"))
        self.rejects_to(result, base)

    def test_new_words_keep_their_own_formatting(self):
        copy = docx(*body(P("The Seller shall ", B("always"), " deliver the Goods within 30 days of the order.")))
        result = merge(docx(*body()), ("Anne", copy))
        self.clean(result)
        (inserted,) = list(part(result.docx).iter(W + "ins"))
        self.assertEqual(words(inserted).strip(), "always")
        self.assertIsNotNone(inserted.find(f"{W}r/{W}rPr/{W}b"))

    def test_plain_words_that_replace_bold_ones_are_not_bold(self):
        base = docx(*body(P("The ", B("Seller"), " shall deliver the Goods within 30 days of the order.")))
        result = merge(base, ("Anne", docx(*body(P("The Vendor shall deliver the Goods within 30 days of the order.")))))
        (inserted,) = list(part(result.docx).iter(W + "ins"))
        self.assertIsNone(inserted.find(f"{W}r/{W}rPr/{W}b"))

    def test_one_persons_bold_and_anothers_words_both_go_in(self):
        bold = docx(*body(P("The Seller ", B("shall deliver"), " the Goods within 30 days of the order.")))
        edit = docx(*body(P("The Seller must deliver the Goods within 30 days of the order.")))
        result = merge(docx(*body()), ("Anne", bold), ("Ben", edit))
        self.clean(result)
        for node in part(result.docx).iter(W + "ins"):
            self.assertIsNone(node.find(f"{W}r/{W}rPr/{W}b"))  # Ben didn't ask for bold
        self.rejects_to(result, docx(*body()))

    def test_two_people_formatting_the_same_words_differently_is_reported(self):
        red, blue = (docx(*body(P(run("The "), run("Seller", f'<w:color w:val="{c}"/>'), run(TEXT[0][10:])))) for c in ("FF0000", "0000FF"))
        result = merge(docx(*body()), ("Anne", red), ("Ben", blue))
        self.assertEqual({a for u in result.report["unplaced"] for a in u["authors"]}, {"Anne", "Ben"})
        self.assertEqual(list(part(result.docx).iter(W + "rPrChange")), [])

    def test_same_formatting_from_two_people_goes_in_once(self):
        copy = docx(*body(P("The Seller ", B("shall deliver"), " the Goods within 30 days of the order.")))
        result = merge(docx(*body()), ("Anne", copy), ("Ben", copy))
        self.clean(result)
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "rPrChange")}, {"Anne and Ben"})
        self.assertEqual(result.report["inputs"][1]["duplicates"], 1)

    def test_a_change_two_people_made_doesnt_hold_back_the_seconds_other_changes(self):
        anne = docx(*body(P("The Vendor shall deliver the Goods within 30 days of the order.")))
        ben = docx(*body(P("The Vendor shall deliver the Goods within ", B("30 days"), " of the order.")))
        both = docx(*body(P("The Vendor shall deliver the Goods within 45 days of the order.")))
        for second in (ben, both):
            self.clean(merge(docx(*body()), ("Anne", anne), ("Ben", second)))

    def test_formatting_moves_to_the_current_version(self):
        base = docx(*body())
        current = docx(P("A new opening clause that nobody else has seen."), *body(P("The Seller shall deliver all the Goods within 30 days of the order.")))
        copy = docx(*body(P("The Seller shall deliver the Goods within ", B("30 days"), " of the order.")))
        result = merge(base, ("Anne", copy), current=current)
        self.clean(result)
        changed = [r for r in part(result.docx).iter(W + "r") if r.find(f"{W}rPr/{W}rPrChange") is not None]
        self.assertEqual("".join(words(r) for r in changed), "30 days")

    def test_formatting_the_current_version_changed_too_is_reported(self):
        size = lambda n: docx(*body(P(run(TEXT[0], f'<w:sz w:val="{n}"/>'))))  # noqa: E731
        result = merge(size(20), ("Anne", size(30)), current=size(24))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Formatting change by Anne"])
        same = merge(size(20), ("Anne", size(30)), current=size(30))
        self.assertEqual((same.report["unplaced"], list(part(same.docx).iter(W + "rPrChange"))), ([], []))

    def test_two_formats_that_meet_on_changed_words_are_recorded_once_each(self):
        base = docx(*body())
        copy = docx(*body(P(run("The Seller shall "), run("deliver the", "<w:b/>"), run(" Goods within", "<w:i/>"), run(" 30 days of the order."))))
        current = docx(*body(P("The Seller shall deliver promptly within 30 days of the order.")))
        result = merge(base, ("Anne", copy), current=current)
        self.assertEqual([n for n in part(result.docx).iter(W + "rPrChange") if n.find(f"{W}rPr/{W}rPrChange") is not None], [])
        self.rejects_to(result, current)

    def test_unknown_character_style_is_reported(self):
        copy = docx(*body(P(run("The "), run("Seller", '<w:rStyle w:val="Nowhere"/>'), run(TEXT[0][10:]))))
        result = merge(docx(*body()), ("Anne", copy))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Formatting change by Anne"])


class LayoutTests(CarryCase):
    STYLES = ('<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>')

    def laid(self, props, text=TEXT[0]):
        return rewrite(docx(*body(P(text))), "word/document.xml", "<w:p>", f"<w:p><w:pPr>{props}</w:pPr>" if props else "<w:p>")

    def test_indent_is_a_tracked_layout_change(self):
        base = self.laid('<w:keepNext/><w:jc w:val="both"/>')
        result = merge(base, ("Anne", self.laid('<w:keepNext/><w:ind w:left="1800"/><w:jc w:val="both"/>')))
        self.clean(result)
        (change,) = list(part(result.docx).iter(W + "pPrChange"))
        self.assertEqual(change.get(W + "author"), "Anne")
        self.assertEqual([etree.QName(c).localname for c in change.getparent()], ["keepNext", "ind", "jc", "pPrChange"])
        self.assertEqual(change.getparent().find(W + "ind").get(W + "left"), "1800")
        self.rejects_to(result, base)

    def test_removed_indent_is_carried(self):
        base = self.laid('<w:ind w:left="1800" w:right="20"/>')
        result = merge(base, ("Anne", self.laid('<w:ind w:right="20"/>')))
        self.clean(result)
        (change,) = list(part(result.docx).iter(W + "pPrChange"))
        self.assertIsNone(change.getparent().find(W + "ind").get(W + "left"))
        self.assertEqual(change.getparent().find(W + "ind").get(W + "right"), "20")

    def test_paragraph_style_is_carried_when_the_document_has_it(self):
        base = docx(*body(), styles_xml=self.STYLES)
        result = merge(base, ("Anne", docx(*body(P(TEXT[0], style="Heading1")), styles_xml=self.STYLES)))
        self.clean(result)
        (change,) = list(part(result.docx).iter(W + "pPrChange"))
        self.assertEqual(change.getparent().find(W + "pStyle").get(W + "val"), "Heading1")
        self.rejects_to(result, base)

    def test_list_level_is_carried(self):
        levels = "".join(f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%{i + 1}."/></w:lvl>' for i in range(2))
        numbering = f'<w:abstractNum w:abstractNumId="0">{levels}</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        make = lambda level: docx(P(TEXT[0], num=1), P(TEXT[1], num=1, level=level), P(TEXT[2]), numbering_xml=numbering)  # noqa: E731
        result = merge(make(0), ("Anne", make(1)))
        self.clean(result)
        (change,) = list(part(result.docx).iter(W + "pPrChange"))
        self.assertEqual(change.getparent().find(f"{W}numPr/{W}ilvl").get(W + "val"), "1")

    def test_two_different_indents_are_reported(self):
        result = merge(docx(*body()), *((who, self.laid(f'<w:ind w:left="{left}"/>')) for who, left in (("Anne", 900), ("Ben", 1800))))
        self.assertEqual({a for u in result.report["unplaced"] for a in u["authors"]}, {"Anne", "Ben"})
        self.assertEqual(list(part(result.docx).iter(W + "pPrChange")), [])


class TableTests(CarryCase):
    def doc(self, rows, *after):
        return docx(*body(), T(rows=rows), P("After the table."), *after)

    def rows(self, raw, mark):
        return [(r.find(f"{W}trPr/{W}{mark}").get(W + "author"), words(r, mark == "del")) for r in part(raw).iter(W + "tr") if r.find(f"{W}trPr/{W}{mark}") is not None]

    def test_new_row_goes_in_where_it_was_added(self):
        base = self.doc(ROWS)
        result = merge(base, ("Anne", self.doc([*ROWS[:2], ["Training", "150"], ROWS[2]])))
        self.clean(result)
        self.assertEqual(self.rows(result.docx, "ins"), [("Anne", "Training150")])
        self.assertEqual([words(r) for r in part(result.docx).iter(W + "tr")], ["ItemCharge", "Set-up100", "Training150", "Support200"])
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.rejects_to(result, base)

    def test_new_first_and_last_rows(self):
        base = self.doc(ROWS)
        result = merge(base, ("Anne", self.doc([["Schedule of", "charges"], *ROWS, ["Travel", "90"]])))
        self.clean(result)
        self.assertEqual([words(r) for r in part(result.docx).iter(W + "tr")], ["Schedule ofcharges", "ItemCharge", "Set-up100", "Support200", "Travel90"])
        self.rejects_to(result, base)

    def test_removed_row_is_a_tracked_deletion(self):
        base = self.doc(ROWS)
        result = merge(base, ("Anne", self.doc([ROWS[0], ROWS[2]])))
        self.clean(result)
        self.assertEqual(self.rows(result.docx, "del"), [("Anne", "Set-up100")])
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.assertEqual([words(r) for r in settle(part(result.docx), True).iter(W + "tr")], ["ItemCharge", "Support200"])
        self.rejects_to(result, base)

    def test_row_the_copy_tracked_as_deleted(self):
        base = self.doc(ROWS)
        head, first, second, rest = ZipFile(io.BytesIO(base)).read("word/document.xml").decode().split("<w:tr>", 3)
        mark = f'<w:trPr><w:del w:id="901" w:author="Sam" w:date="{WHEN}"/></w:trPr>'
        copy = rewrite(base, "word/document.xml", "<w:tr>" + second, f"<w:tr>{mark}" + second)
        result = merge(base, ("Anne", copy))
        self.clean(result)
        self.assertEqual([who for who, _ in self.rows(result.docx, "del")], ["Sam"])

    def test_row_added_and_cell_edited_together(self):
        base = self.doc(ROWS)
        result = merge(base, ("Anne", self.doc([*ROWS, ["Travel", "90"]])), ("Ben", self.doc([ROWS[0], ["Set-up", "125"], ROWS[2]])))
        self.clean(result)
        self.assertEqual([words(r) for r in settle(part(result.docx), True).iter(W + "tr")], ["ItemCharge", "Set-up125", "Support200", "Travel90"])

    def test_row_deleted_by_one_and_edited_by_another_stays(self):
        result = merge(self.doc(ROWS), ("Anne", self.doc([ROWS[0], ROWS[2]])), ("Ben", self.doc([ROWS[0], ["Set-up", "125"], ROWS[2]])))
        self.assertEqual([(u["authors"], u["snippet"]) for u in result.report["unplaced"]], [(["Anne"], "Set-up | 100")])
        self.assertIn("They deleted", notes(result.docx)[0])
        self.assertEqual([words(r) for r in settle(part(result.docx), True).iter(W + "tr")][1], "Set-up125")

    def test_row_goes_into_a_table_that_moved_on(self):
        current = docx(P("A new opening clause that nobody else has seen."), *body(), T(rows=[*ROWS, ["Audit", "75"]]), P("After the table."))
        result = merge(self.doc(ROWS), ("Anne", self.doc([*ROWS[:2], ["Training", "150"], ROWS[2]])), current=current)
        self.clean(result)
        self.assertEqual([words(r) for r in part(result.docx).iter(W + "tr")], ["ItemCharge", "Set-up100", "Training150", "Support200", "Audit75"])

    def test_new_table_and_removed_table(self):
        extra = [["Name", "Role"], ["Jo", "Lead"]]
        small, large = self.doc(ROWS), self.doc(ROWS, T(rows=extra), P("The end."))
        added = merge(self.doc(ROWS, P("The end.")), ("Anne", large))
        self.clean(added)
        self.assertEqual(self.rows(added.docx, "ins"), [("Anne", "NameRole"), ("Anne", "JoLead")])
        removed = merge(large, ("Anne", self.doc(ROWS, P("The end."))))
        self.clean(removed)
        self.assertEqual(self.rows(removed.docx, "del"), [("Anne", "NameRole"), ("Anne", "JoLead")])
        self.rejects_to(removed, large)
        self.assertNotEqual(small, large)

    def test_new_column_is_still_reported(self):
        result = merge(self.doc(ROWS), ("Anne", self.doc([[*r, "New"] for r in ROWS])))
        self.assertEqual({u["reason"] for u in result.report["unplaced"]}, {"Table change by Anne"})

    def test_layout_change_beside_a_new_row_is_reported(self):
        copy = rewrite(self.doc([*ROWS, ["Travel", "90"]]), "word/document.xml", '<w:tcW w:w="2000" w:type="dxa"/>', '<w:tcW w:w="9000" w:type="dxa"/>')
        result = merge(self.doc(ROWS), ("Anne", copy))
        self.assertEqual(self.rows(result.docx, "ins"), [("Anne", "Travel90")])
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Table layout change by Anne"])


NOTE = '<w:r><w:footnoteReference w:id="{}"/></w:r>'


def noted(*blocks, notes=(), order=None):
    """A document whose footnotes are referred to from Raw(NOTE) pieces, not from the first paragraph."""
    raw = docx(*blocks, footnotes=list(notes))
    xml = etree.fromstring(ZipFile(io.BytesIO(raw)).read("word/document.xml"))
    for node in list(xml.iter(W + "footnoteReference")):
        if node.getparent().find(W + "rPr") is not None:
            node.getparent().getparent().remove(node.getparent())
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as source, ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, etree.tostring(xml) if info.filename == "word/document.xml" else source.read(info))
    return out.getvalue()


class LineUpTests(CarryCase):
    def test_a_tracked_new_clause_is_not_taken_for_its_look_alike_neighbour(self):
        line = "Planned maintenance that affects {} shall be carried out outside normal working hours, on at least {} days' prior notice"
        first, second = P(line.format("recruitment", 3) + "."), line.format("data migration", 7) + "."
        base = docx(P(TEXT[0]), first, P(TEXT[1]))
        copy = docx(P(TEXT[0]), P(Ins(second, "Anne")), P(line.format("recruitment", 3), Ins(", save where the delay is caused by the other party or by anyone acting for it", "Anne"), "."), P(TEXT[1]))
        result = merge(base, ("Anne", copy))
        self.clean(result)
        self.rejects_to(result, base)
        new = [n for n in part(result.docx).iter(W + "p") if words(n) == second]
        self.assertEqual([words(n, deleted=True) for n in new], [""])  # a new clause, not a rewrite of the one after it

    def test_a_clause_moved_without_tracking_is_not_taken_for_its_look_alike_neighbour(self):
        line = "The Client shall provide the information that the Provider {} in order to deliver {} on time.".format
        moved, other = line("reasonably needs", "mobile devices"), line("reasonably needs", "data migration")
        base = docx(P(TEXT[0]), P(other), P(TEXT[1]), P(moved), P(TEXT[2]))
        copy = docx(P(TEXT[0]), P(moved), P(line("asks for from time to time", "data migration")), P(TEXT[1]), P(TEXT[2]))
        result = merge(base, ("Anne", copy))
        self.clean(result)
        self.rejects_to(result, base)
        new = [n for n in part(result.docx).iter(W + "p") if words(n) == moved]
        self.assertEqual([words(n, deleted=True) for n in new], [""])


def whole(raw):
    """Track the paragraph marks of tracked new and deleted paragraphs too, as Word does."""
    for tag in ("ins", "del"):
        mark = f'<w:p><w:pPr><w:rPr><w:{tag} w:id="90{len(tag + tag[0])}" w:author="Anne" w:date="{WHEN}"/></w:rPr></w:pPr><w:{tag} '
        raw = rewrite(raw, "word/document.xml", f"<w:p><w:{tag} ", mark, -1)
    return raw


class SpecialistRoundTests(CarryCase):
    """One version goes to several specialists, some of whom mark up a colleague's copy."""

    def edited(self, wording):
        return docx(*body(P(TEXT[0].replace("30 days", wording))))

    def test_each_wording_is_quoted_in_full_when_two_people_partly_agree(self):
        wordings = {"Anne": "sixty (60)", "Ben": "ninety (90)", "Cy": "ninety (90) (where practicable)"}
        result = merge(self.edited("thirty (30) days"), *((who, self.edited(f"{w} days")) for who, w in wordings.items()))
        self.assertEqual(len(result.report["collisions"]), 1)
        self.assertEqual(result.report["collisions"][0]["authors"], list(wordings))
        note = "".join(t.text for t in part(result.docx, "word/comments.xml").iter(W + "t"))
        for who, wording in wordings.items():
            self.assertIn(f'{who}: "{wording}"', note)
        self.rejects_to(result, self.edited("thirty (30) days"))

    def test_new_clauses_at_one_spot_clash_even_when_one_person_deleted_the_next_clause(self):
        base = docx(*body())
        ben = docx(P(TEXT[0]), P("Interest runs daily on late sums."), *(P(t) for t in TEXT[1:]))
        for anne in (whole(docx(P(TEXT[0]), P(Ins("Any dispute about interest is decided by an independent expert chosen jointly.", "Anne")), P(Del(TEXT[1], "Anne")), *(P(t) for t in TEXT[2:]))),
                     docx(P(TEXT[0]), P("Any dispute about interest is decided by an independent expert chosen jointly."), *(P(t) for t in TEXT[2:]))):
            for copies in ((("Anne", anne), ("Ben", ben)), (("Ben", ben), ("Anne", anne))):
                result = merge(base, *copies)
                self.assertEqual([sorted(c["authors"]) for c in result.report["collisions"]], [["Anne", "Ben"]])
                self.assertEqual(result.report["unplaced"], [])
                self.rejects_to(result, base)

    def test_a_tracked_new_clause_beside_a_tracked_deletion_is_not_a_rewrite(self):
        old = "Personal data shall not be transferred outside the territory unless the Client has given its prior written consent to the transfer."
        new = "The Provider shall hold any money received under this clause on trust for the Client in a separate and clearly designated account."
        base = docx(P(TEXT[0]), P(old), P(TEXT[1]))
        copy = whole(docx(P(TEXT[0]), P(Del(old, "Anne")), P(Ins(new, "Anne")), P(TEXT[1])))
        result = merge(base, ("Anne", copy))
        self.clean(result)
        self.rejects_to(result, base)
        self.assertEqual([(words(p), words(p, deleted=True)) for p in part(result.docx).iter(W + "p")][1:3], [("", old), (new, "")])

    def test_a_clash_with_the_current_version_is_shown_once_for_a_copy_of_a_copy(self):
        tracked = lambda *rest: docx(P("The Seller shall deliver the Goods within ", Del("30 days", "Anne"), Ins("60 weeks", "Anne"), " of the order."), *rest)  # noqa: E731
        anne = tracked(*(P(t) for t in TEXT[1:]))
        ben = tracked(P(TEXT[1].replace("14", "21")), *(P(t) for t in TEXT[2:]))
        result = merge(docx(*body()), ("Anne", anne), ("Ben", ben), current=self.edited("45 days"))
        self.assertEqual(result.report["collisions"][0]["authors"], ["Anne"])
        self.assertEqual([words(n) for n in part(result.docx).iter(W + "ins") if n.get(W + "author") == "Anne"], ["60 weeks"])

    def test_people_who_agree_completely_are_shown_as_one_wording(self):
        result = merge(docx(*body()), ("Anne", self.edited("60 weeks")), ("Ben", self.edited("20 months")), ("Cy", self.edited("20 months")))
        self.assertEqual(result.report["collisions"][0]["authors"], ["Anne", "Ben", "Cy"])
        self.assertIn('Anne: "60 weeks"\nBen and Cy: "20 months"', notes(result.docx)[0])

    def test_comments_in_a_copy_made_from_another_copy_go_in_once(self):
        first = P(C(1, "The Seller"), " shall deliver the Goods within 30 days of the order.")
        anne = docx(*body(first), comments=[Comment(1, "Anne", "Who is this?"), Comment(2, "Sam", "The parent.", parent=1)])
        ben = docx(*body(first), comments=[Comment(1, "Anne", "Who is this?"), Comment(2, "Sam", "The parent.", parent=1), Comment(3, "Ben", "I agree.", parent=1)])
        for copies in ((("Anne", anne), ("Ben", ben)), (("Ben", ben), ("Anne", anne))):
            result = merge(docx(*body()), *copies)
            self.clean(result)
            comments = part(result.docx, "word/comments.xml").iter(W + "comment")
            self.assertEqual(sorted((c.get(W + "author"), words(c)) for c in comments), [("Anne", "Who is this?"), ("Ben", "I agree."), ("Sam", "The parent.")])

    def test_the_same_comment_twice_in_one_copy_is_kept_twice(self):
        copy = docx(*body(P(C(1, "The Seller"), " shall ", C(2, "deliver"), " the Goods within 30 days of the order.")),
                    comments=[Comment(1, "Anne", "Agreed."), Comment(2, "Anne", "Agreed.")])
        result = merge(docx(*body()), ("Anne", copy), ("Ben", copy))
        self.assertEqual(len(list(part(result.docx, "word/comments.xml").iter(W + "comment"))), 2)

    def test_table_settings_another_program_spells_out_are_not_a_change(self):
        base = docx(P(TEXT[0]), T([["Item", "Price"], ["Desk", "10"]]), P(TEXT[1]))
        said = ('<w:tblPr><w:tblW w:w="0" w:type="auto"/><w:jc w:val="left"/><w:tblInd w:w="103" w:type="dxa"/><w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/>'
                '<w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr>')
        copy = rewrite(base, "word/document.xml", '<w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>', said)
        copy = rewrite(copy, "word/document.xml", '<w:tcW w:w="2000" w:type="dxa"/>', '<w:tcW w:w="2000" w:type="dxa"/><w:tcBorders/>', 4)
        self.clean(merge(base, ("Anne", copy)))
        centred = rewrite(copy, "word/document.xml", '<w:jc w:val="left"/>', '<w:jc w:val="center"/>')
        self.assertEqual([u["reason"] for u in merge(base, ("Anne", centred)).report["unplaced"]], ["Table layout change by Anne"])


class TrackedMoveTests(CarryCase):
    def test_an_edit_beside_a_tracked_move_stays_an_edit(self):
        base = docx(*(P(t) for t in TEXT))
        copy = whole(docx(P(Ins(TEXT[2], "Anne")), P("The Seller shall deliver ", Del("the", "Anne"), Ins("all", "Anne"), TEXT[0].split("deliver the", 1)[1]),
                          P(Del(TEXT[1], "Anne")), P(Del(TEXT[2], "Anne")), *(P(t) for t in TEXT[3:])))
        result = merge(base, ("Anne", copy))
        self.clean(result)
        self.rejects_to(result, base)
        self.assertEqual("".join(words(n) for n in part(result.docx).iter(W + "ins")), TEXT[2] + "all")


class FootnoteTests(CarryCase):
    def check_refs(self, raw):
        refs = [n.get(W + "id") for n in part(raw).iter(W + "footnoteReference")]
        ids = [n.get(W + "id") for n in part(raw, "word/footnotes.xml").iter(W + "footnote") if not n.get(W + "type")]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual(set(refs), set(ids))
        return refs, {n.get(W + "id"): words(n) for n in part(raw, "word/footnotes.xml").iter(W + "footnote")}

    def test_new_footnote_goes_in_at_its_place(self):
        base = noted(P("The Seller shall deliver", Raw(NOTE.format(1)), TEXT[0][24:]), P(TEXT[1]), notes=["Old note about tax."])
        copy = noted(P("The Seller", Raw(NOTE.format(1)), " shall deliver", Raw(NOTE.format(2)), TEXT[0][24:]), P(TEXT[1]), notes=["Brand new note on price.", "Old note about tax."])
        result = merge(base, ("Anne", copy))
        self.clean(result)
        refs, texts = self.check_refs(result.docx)
        self.assertEqual([texts[r] for r in refs], ["Brand new note on price.", "Old note about tax."])
        (wrapper,) = [n for n in part(result.docx).iter(W + "ins")]
        self.assertEqual((wrapper.get(W + "author"), len(list(wrapper.iter(W + "footnoteReference")))), ("Anne", 1))
        self.rejects_to(result, base)

    def test_first_footnote_in_a_document_without_any(self):
        base = docx(*body())
        result = merge(base, ("Anne", noted(P(TEXT[0], Raw(NOTE.format(1))), *(P(t) for t in TEXT[1:]), notes=["A first note."])))
        self.clean(result)
        refs, texts = self.check_refs(result.docx)
        self.assertEqual([texts[r] for r in refs], ["A first note."])
        with ZipFile(io.BytesIO(result.docx)) as archive:
            self.assertIn(b"/word/footnotes.xml", archive.read("[Content_Types].xml"))
            self.assertIn(b"footnotes.xml", archive.read("word/_rels/document.xml.rels"))
        types = [n.get(W + "type") for n in part(result.docx, "word/footnotes.xml")]
        self.assertEqual(types[:2], ["separator", "continuationSeparator"])

    def test_two_peoples_footnotes_get_their_own_numbers(self):
        base = docx(*body())
        one = noted(P(TEXT[0], Raw(NOTE.format(1))), *(P(t) for t in TEXT[1:]), notes=["From Anne."])
        two = noted(P(TEXT[0]), P(TEXT[1], Raw(NOTE.format(1))), P(TEXT[2]), notes=["From Ben."])
        result = merge(base, ("Anne", one), ("Ben", two))
        self.clean(result)
        refs, texts = self.check_refs(result.docx)
        self.assertEqual([texts[r] for r in refs], ["From Anne.", "From Ben."])

    def test_removed_footnote_is_a_tracked_deletion(self):
        base = noted(P(TEXT[0], Raw(NOTE.format(1))), *(P(t) for t in TEXT[1:]), notes=["Old note about tax."])
        result = merge(base, ("Anne", docx(*body())))
        self.clean(result)
        (gone,) = list(part(result.docx).iter(W + "del"))
        self.assertEqual((gone.get(W + "author"), len(list(gone.iter(W + "footnoteReference")))), ("Anne", 1))
        self.rejects_to(result, base)

    def test_new_clause_keeps_its_footnote(self):
        base = docx(*body())
        copy = noted(P(TEXT[0]), P("A new clause on insurance cover.", Raw(NOTE.format(1))), *(P(t) for t in TEXT[1:]), notes=["See the policy."])
        result = merge(base, ("Anne", copy))
        self.clean(result)
        refs, texts = self.check_refs(result.docx)
        self.assertEqual([texts[r] for r in refs], ["See the policy."])

    def test_deleted_clause_takes_its_footnote_with_it(self):
        base = noted(P(TEXT[0]), P(TEXT[1], Raw(NOTE.format(1))), P(TEXT[2]), notes=["Old note about tax."])
        result = merge(base, ("Anne", docx(P(TEXT[0]), P(TEXT[2]))))
        self.clean(result)
        self.assertEqual([n for n in settle(part(result.docx), True).iter(W + "footnoteReference")], [])
        self.rejects_to(result, base)

    def test_moved_footnote_is_taken_out_and_put_in(self):
        make = lambda *pieces: noted(P(*pieces), *(P(t) for t in TEXT[1:]), notes=["Old note about tax."])  # noqa: E731
        base = make("The Seller", Raw(NOTE.format(1)), " shall deliver the Goods.")
        result = merge(base, ("Anne", make("The Seller shall deliver", Raw(NOTE.format(1)), " the Goods.")))
        self.clean(result)
        root = settle(part(result.docx), True)
        (ref,) = list(root.iter(W + "footnoteReference"))
        self.assertEqual("".join(t.text for t in root.iter(W + "t") if t in set(ref.xpath("preceding::*"))), "The Seller shall deliver")
        self.rejects_to(result, base)

    def test_words_added_after_a_footnote_number_stay_after_it(self):
        make = lambda *pieces: noted(P(*pieces), *(P(t) for t in TEXT[1:]), notes=["Old note about tax."])  # noqa: E731
        base = make("The Seller", Raw(NOTE.format(1)), " shall deliver the Goods.")
        for before, after in ((" and the Agent", ""), ("", " and the Agent")):
            result = merge(base, ("Anne", make(f"The Seller{before}", Raw(NOTE.format(1)), f"{after} shall deliver the Goods.")))
            self.clean(result)
            (ref,) = list(part(result.docx).iter(W + "footnoteReference"))
            read = "".join(t.text for t in ref.xpath("preceding::*") if t.tag == W + "t")
            self.assertEqual(read.strip(), f"The Seller{before}")

    def test_footnote_inside_new_words_keeps_its_place(self):
        base = docx(*body())
        copy = noted(P("The Seller shall, if asked in writing", Raw(NOTE.format(1)), " and paid in full, deliver the Goods within 30 days of the order."), *(P(t) for t in TEXT[1:]), notes=["By email."])
        result = merge(base, ("Anne", copy))
        self.clean(result)
        refs, texts = self.check_refs(result.docx)
        self.assertEqual([texts[r] for r in refs], ["By email."])
        (ref,) = list(part(result.docx).iter(W + "footnoteReference"))
        self.assertTrue("".join(t.text for t in ref.xpath("preceding::*") if t.tag == W + "t").endswith("if asked in writing"))
        rival = docx(*body(P("The Seller shall, when ready, deliver the Goods within 30 days of the order.")))
        clash = merge(base, ("Anne", copy), ("Ben", rival))
        self.assertEqual(len(clash.report["collisions"]), 1)
        self.assertEqual([u["reason"] for u in clash.report["unplaced"]], ["New footnote by Anne"])

    def test_two_new_words_at_the_start_keep_their_own_formatting(self):
        copy = docx(*body(P(run("Always ", "<w:i/>"), run("promptly ", '<w:sz w:val="30"/>'), run(TEXT[0]))))
        result = merge(docx(*body()), ("Anne", copy))
        looks = [[etree.QName(c).localname for c in n.find(f"{W}r/{W}rPr")] for n in part(result.docx).iter(W + "ins")]
        self.assertEqual(looks, [["i"], ["sz"]])

    def test_link_inside_a_new_footnote_still_works(self):
        copy = noted(P(TEXT[0], Raw(NOTE.format(1))), *(P(t) for t in TEXT[1:]), notes=["See the policy."])
        copy = rewrite(copy, "word/footnotes.xml", "</w:p></w:footnote></w:footnotes>", '<w:hyperlink r:id="rIdN"><w:r><w:t>here</w:t></w:r></w:hyperlink></w:p></w:footnote></w:footnotes>')
        out = io.BytesIO(copy)
        with ZipFile(out, "a") as archive:
            archive.writestr("word/_rels/footnotes.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdN" '
                             'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.com/n" TargetMode="External"/></Relationships>')
        result = merge(docx(*body()), ("Anne", out.getvalue()))
        self.clean(result)
        (link,) = list(part(result.docx, "word/footnotes.xml").iter(W + "hyperlink"))
        targets = {r.get("Id"): r.get("Target") for r in part(result.docx, "word/_rels/footnotes.xml.rels")}
        self.assertEqual(targets[link.get(R + "id")], "https://example.com/n")


class LinkTests(CarryCase):
    def links(self, raw, accept=True):
        targets = {r.get("Id"): r.get("Target") for r in part(raw, "word/_rels/document.xml.rels")}
        return [(words(n), targets.get(n.get(R + "id"))) for n in settle(part(raw), accept).iter(W + "hyperlink") if words(n)]

    def doc(self, *pieces):
        return docx(*body(), P(*pieces))

    def test_changed_address_is_a_tracked_replacement(self):
        base = self.doc("See ", Link("the policy"), " online.")
        copy = rewrite(base, "word/_rels/document.xml.rels", "https://example.com/1", "https://example.com/new")
        result = merge(base, ("Anne", copy))
        self.clean(result)
        self.assertEqual(self.links(result.docx), [("the policy", "https://example.com/new")])
        self.assertEqual(self.links(result.docx, accept=False), [("the policy", "https://example.com/1")])
        self.assertEqual({n.get(W + "author") for n in part(result.docx).iter(W + "ins", W + "del")}, {"Anne"})

    def test_link_added_to_words_and_removed_from_words(self):
        plain, linked = self.doc("See the policy online."), self.doc("See ", Link("the policy"), " online.")
        added = merge(plain, ("Anne", linked))
        self.clean(added)
        self.assertEqual((self.links(added.docx), self.links(added.docx, accept=False)), ([("the policy", "https://example.com/1")], []))
        removed = merge(linked, ("Anne", plain))
        self.clean(removed)
        self.assertEqual((self.links(removed.docx), self.links(removed.docx, accept=False)), ([], [("the policy", "https://example.com/1")]))

    def test_new_words_and_new_clauses_keep_their_links(self):
        result = merge(self.doc("See page two."), ("Anne", self.doc("See page two and ", Link("the new policy"), ".")))
        self.clean(result)
        self.assertEqual(self.links(result.docx), [("the new policy", "https://example.com/1")])
        result = merge(docx(*body()), ("Anne", self.doc("New clause, see ", Link("policy"), ".")))
        self.clean(result)
        self.assertEqual(self.links(result.docx), [("policy", "https://example.com/1")])

    def test_changed_link_whose_words_someone_else_changed_is_reported(self):
        base = self.doc("See ", Link("the policy"), " online.")
        link = rewrite(base, "word/_rels/document.xml.rels", "https://example.com/1", "https://example.com/new")
        result = merge(base, ("Anne", link), ("Ben", self.doc("See ", Link("the handbook"), " online.")))
        self.assertIn("Link change by Anne", [u["reason"] for u in result.report["unplaced"]])
        self.assertTrue(any("https://example.com/new" in n for n in notes(result.docx)), notes(result.docx))
        self.assertIn(("the handbook", "https://example.com/1"), self.links(result.docx))

    def test_plain_words_replacing_the_start_of_a_link_stay_plain(self):
        base = self.doc("Read the old ", Link("policy page online"), " now.")
        result = merge(base, ("Anne", self.doc("Read my handbook ", Link("online"), " now.")))
        self.clean(result)
        self.assertEqual(self.links(result.docx), [("online", "https://example.com/1")])

    def test_link_the_current_version_changed_too_is_reported(self):
        base = self.doc("See ", Link("the policy"), " online.")
        at = lambda url: rewrite(base, "word/_rels/document.xml.rels", "https://example.com/1", url)  # noqa: E731
        result = merge(base, ("Anne", at("https://example.com/a")), current=at("https://example.com/b"))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Link change by Anne"])


class TextBoxTests(CarryCase):
    BOX = ('<w:r><mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"><mc:Choice Requires="wps"><w:drawing><wps:txbx '
           'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"><w:txbxContent>{0}</w:txbxContent></wps:txbx></w:drawing></mc:Choice>'
           "<mc:Fallback><w:pict><w:txbxContent>{0}</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>")

    def doc(self, *texts):
        inner = "".join(f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>' for t in texts)
        return docx(*body(), P("Here: ", Raw(self.BOX.format(inner))))

    def test_words_in_a_text_box_are_tracked(self):
        base = self.doc("The budget is 10 pounds.", "Ask Jo.")
        result = merge(base, ("Anne", self.doc("The budget is 99 pounds.", "Ask Jo.")))
        self.clean(result)
        for content in part(result.docx).iter(W + "txbxContent"):  # both the drawing and its fallback
            self.assertEqual([(etree.QName(n).localname, n.get(W + "author"), words(n, n.tag == W + "del")) for n in content.iter(W + "del", W + "ins")],
                             [("del", "Anne", "10"), ("ins", "Anne", "99")])
        self.assertEqual(result.report["inputs"][0]["placed"], 1)
        self.rejects_to(result, base)

    def test_clash_in_a_text_box_is_noted_in_the_body(self):
        result = merge(self.doc("The budget is 10 pounds."), ("Anne", self.doc("The budget is 20 pounds.")), ("Ben", self.doc("The budget is 30 pounds.")))
        self.assertEqual((len(result.report["collisions"]), result.report["unplaced"]), (1, []))
        (note,) = notes(result.docx)
        self.assertTrue(note.startswith("In the text box here: "), note)
        self.assertEqual([n for c in part(result.docx).iter(W + "txbxContent") for n in c.iter(W + "commentRangeStart", W + "commentReference")], [])

    def test_new_text_box_is_reported(self):
        result = merge(docx(*body(), P("Here: ")), ("Anne", self.doc("The budget is 10 pounds.")))
        self.assertEqual([u["reason"] for u in result.report["unplaced"]], ["Text box change by Anne"])
