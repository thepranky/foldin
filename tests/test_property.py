"""Random documents and random changes of every kind the merge carries.

With one copy of the current version, accepting every change must give the
copy and rejecting every change must give back the current version.
"""

import copy
import io
import random
import zipfile
from unittest import TestCase

from lxml import etree

from tests.fixtures import P, docx
from tests.test_carry import R, W, merge, part, settle, words

VOCABULARY = "seller buyer goods price notice clause term party shall may deliver pay within days agreement law order risk title board audit fee rate".split()
LOOKS = ["<w:b/>", "<w:i/>", '<w:sz w:val="30"/>', '<w:color w:val="FF0000"/>', '<w:u w:val="single"/>', "<w:b/><w:i/>"]
LAYOUTS = ["", '<w:ind w:left="1200"/>', "<w:keepNext/>", '<w:jc w:val="center"/>']


def sentence(r, size=None):
    return " ".join(r.choice(VOCABULARY) for _ in range(size or r.randint(6, 18))).capitalize() + "."


def paragraph(r):
    return ["p", [[word, "", None, None] for word in sentence(r).split(" ")], ""]  # word, look, link, footnote


def table(r, columns=3):
    return ["t", [[sentence(r, r.randint(1, 3)) for _ in range(columns)] for _ in range(r.randint(2, 5))]]


def document(r):
    out = []
    for _ in range(r.randint(4, 9)):
        if r.random() < 0.2 and out and out[-1][0] == "p":
            out.append(table(r))
            continue
        block = paragraph(r)
        pick = lambda words=block[1]: words[r.randrange(len(words))]  # noqa: E731
        if r.random() < 0.3:
            pick()[1] = r.choice(LOOKS)
        if r.random() < 0.2:
            pick()[2] = f"https://example.com/{r.randint(1, 3)}"
        if r.random() < 0.2:
            pick()[3] = sentence(r, 6)
        if r.random() < 0.2:
            block[2] = '<w:ind w:left="400"/>'
        out.append(block)
    return [*out, paragraph(r)]


def changed(r, doc):
    doc = copy.deepcopy(doc)
    for _ in range(r.randint(1, 6)):
        block = r.choice(doc)
        kind = r.random()
        if block[0] == "t":
            rows = block[1]
            if kind < 0.35:
                rows.insert(r.randint(0, len(rows)), [sentence(r, 2) for _ in rows[0]])
            elif kind < 0.6 and len(rows) > 1:
                rows.pop(r.randrange(len(rows)))
            elif kind < 0.7:
                doc.remove(block)
            else:
                rows[r.randrange(len(rows))][0] = sentence(r, 2)
            continue
        line = block[1]
        at = r.randrange(len(line))
        if kind < 0.15:
            line[at][0] = r.choice(VOCABULARY) + "x"
        elif kind < 0.25:
            line.insert(at, [r.choice(VOCABULARY) + "y", r.choice(["", *LOOKS]), r.choice([None, None, "https://example.com/9"]), None])
        elif kind < 0.32 and len(line) > 4:
            line.pop(at)
        elif kind < 0.45:
            look = r.choice(["", *LOOKS])
            for word in line[at:at + r.randint(1, 4)]:
                word[1] = look
        elif kind < 0.55:
            line[at][2] = r.choice([None, "https://example.com/7"])
        elif kind < 0.65:
            line[at][3] = None if line[at][3] else sentence(r, 5)
        elif kind < 0.75:
            block[2] = r.choice(LAYOUTS)
        elif kind < 0.85:
            new = paragraph(r)
            new[1][0][3] = r.choice([None, sentence(r, 4)])
            doc.insert(doc.index(block) + 1, new)
        elif kind < 0.92 and block is not doc[-1] and sum(b[0] == "p" for b in doc) > 2:
            doc.remove(block)
        else:
            doc[doc.index(block) + 1:doc.index(block) + 1] = [table(r, 2), paragraph(r)]
    return doc


def build(doc):
    notes, links, body = [], [], ""

    def run(text, look=""):
        return f'<w:r>{f"<w:rPr>{look}</w:rPr>" if look else ""}<w:t xml:space="preserve">{text}</w:t></w:r>'

    for block in doc:
        if block[0] == "t":
            body += "<w:tbl><w:tblPr/>" + "".join("<w:tr>" + "".join(f"<w:tc><w:p>{run(cell)}</w:p></w:tc>" for cell in row) + "</w:tr>" for row in block[1]) + "</w:tbl>"
            continue
        inner = ""
        for position, (text, look, link, note) in enumerate(block[1]):
            piece = run(text, look)
            if link:
                links.append(link)
                piece = f'<w:hyperlink r:id="rIdQ{len(links)}">{piece}</w:hyperlink>'
            if note:
                notes.append(note)
                piece += f'<w:r><w:footnoteReference w:id="{len(notes)}"/></w:r>'
            inner += piece + (run(" ") if position < len(block[1]) - 1 else "")
        body += f'<w:p>{f"<w:pPr>{block[2]}</w:pPr>" if block[2] else ""}{inner}</w:p>'
    rows = "".join(f'<Relationship Id="rIdQ{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="{url}" TargetMode="External"/>'
                   for i, url in enumerate(links, 1))
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docx(P("X"), footnotes=notes))) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info).decode()
            if info.filename == "word/document.xml":
                data = data[:data.index("<w:body>") + 8] + body + data[data.index("<w:sectPr>"):]
            if info.filename == "word/_rels/document.xml.rels":
                data = data.replace("</Relationships>", rows + "</Relationships>")
            target.writestr(info, data)
    return out.getvalue()


def reading(raw, accept):
    """What a person sees: each paragraph's layout, row width, and every character with its look, link or footnote."""
    from foldin.formatting import look
    from foldin.leftovers import Package

    root, package = settle(part(raw), accept), Package(raw)
    addresses = {k: v[0] for k, v in package.relationships("word/document.xml").items()}
    notes = {}
    if "word/footnotes.xml" in package.names:
        notes = {n.get(W + "id"): words(settle(etree.fromstring(etree.tostring(n)), accept)) for n in part(raw, "word/footnotes.xml").iter(W + "footnote")}
    out = []
    for element in root.iter(W + "p"):
        seen = []
        for node in element.iter(W + "t", W + "footnoteReference"):
            if node.tag == W + "footnoteReference":
                seen.append(("note", notes[node.get(W + "id")]))
                continue
            link = next((addresses.get(a.get(R + "id")) for a in node.iterancestors(W + "hyperlink")), None)
            style = tuple(sorted(look(node.getparent(), package, "").items()))
            for character in node.text or "":
                if character != " ":
                    seen.append((character, style, link))
                elif seen and seen[-1] != (" ",):
                    seen.append((" ",))
        while seen and seen[-1] == (" ",):
            seen.pop()
        properties = element.find(W + "pPr")
        layout = sorted((c.tag, tuple(sorted((k, v) for k, v in c.attrib.items() if v != "1"))) for c in properties if c.tag != W + "rPr") if properties is not None else []
        row = next(element.iterancestors(W + "tr"), None)
        out.append((layout, len(row) if row is not None else None, seen))
    return out


class RandomMergeTests(TestCase):
    def test_one_copy(self):
        for seed in range(150):
            r = random.Random(seed)
            doc = document(r)
            base, theirs = build(doc), build(changed(r, doc))
            result = merge(base, ("Anne", theirs))
            with self.subTest(seed):
                self.assertEqual(reading(result.docx, False), reading(base, True))
                if not result.report["unplaced"]:  # a table that gained a column is reported
                    self.assertEqual(reading(result.docx, True), reading(theirs, True))

    def test_several_copies_of_a_document_that_moved_on(self):
        for seed in range(100):
            r = random.Random(seed)
            doc = document(r)
            current = build(changed(r, doc))
            result = merge(build(doc), *((who, build(changed(r, doc))) for who in ("Anne", "Ben", "Cy")), current=current)
            with self.subTest(seed):
                self.assertEqual(reading(result.docx, False), reading(current, True))
                self.assertNotIn("check failed", {u["reason"] for u in result.report["unplaced"]})
                ids = [n.get(W + "id") for n in part(result.docx).iter(W + "ins", W + "del", W + "rPrChange", W + "pPrChange")]
                self.assertEqual(len(ids), len(set(ids)))
