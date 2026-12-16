"""What people and agents are told: the report, the command line's answers, and refusals that name the file."""

import contextlib
import io
import json
import tempfile
import tracemalloc
import zipfile
from pathlib import Path
from unittest import TestCase

from foldin import MergeError, MergeInput, combine
from foldin.cli import main
from foldin.reading import read_docx
from tests.fixtures import C, Comment, P, docx
from tests.test_carry import rewrite

WHEN = "2026-12-01T09:00:00Z"
PAY, SHIP = "Payment is due within 30 days.", "The Supplier shall not be liable for delay."


def doc(pay=PAY, ship=SHIP, *more):
    return docx(P(pay), P(ship), *(P(t) for t in more))


def merged(*copies, current=None, base=None, **kwargs):
    base = base or doc()
    inputs = [MergeInput(f"{name}.docx", raw, name, "v1") for name, raw in copies]
    return combine(("v2", current or base), inputs, {"v1": base}, **{"when": WHEN, **kwargs})


class ReportTests(TestCase):
    def clash(self, *args, **kwargs):
        result = merged(*args, **kwargs)
        (row,) = result.report["collisions"]
        (note,) = [c.text for c in read_docx(result.docx).comments if c.author == "Foldin"]
        self.assertEqual(row["note"], note)
        return row

    def test_a_clash_says_where_it_is_and_what_each_person_wrote(self):
        row = self.clash(("Anne", doc(PAY.replace("30", "60"))), ("Ben", doc(PAY.replace("30", "45"))))
        self.assertEqual((row["paragraph"], row["snippet"]), (PAY, "30"))
        self.assertEqual(row["wordings"], [{"author": "Anne", "text": "60"}, {"author": "Ben", "text": "45"}])

    def test_a_deletion_is_a_wording_with_no_text(self):
        row = self.clash(("Anne", docx(P(PAY))), ("Ben", doc(ship=SHIP.replace("delay", "any delay"))))
        self.assertIn({"author": "Anne", "text": None}, row["wordings"])

    def test_a_clash_with_the_current_version_and_one_between_new_clauses(self):
        row = self.clash(("Anne", doc(PAY.replace("30", "60"))), current=doc(PAY.replace("30", "90")))
        self.assertEqual((row["against_current"], row["snippet"], row["wordings"]), (True, "90", [{"author": "Anne", "text": "60"}]))
        row = self.clash(("Anne", doc(PAY, SHIP, "Anne's clause is new.")), ("Ben", doc(PAY, SHIP, "Something else from Ben entirely.")))
        self.assertEqual(row["wordings"], [{"author": "Anne", "text": "Anne's clause is new."}, {"author": "Ben", "text": "Something else from Ben entirely."}])

    def test_changed_spaces_are_counted(self):
        (row,) = merged(("Anne", doc(PAY.replace("within 30", "within  30")))).report["inputs"]
        self.assertEqual(row["spacing"], 1)


class RefusalTests(TestCase):
    def refused(self, *copies, **kwargs):
        with self.assertRaises(MergeError) as caught:
            merged(*copies, **kwargs)
        return caught.exception

    def test_a_refusal_names_the_file(self):
        good = ("Anne", doc(PAY.replace("30", "60")))
        error = self.refused(good, ("Ben", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600))
        self.assertEqual((error.code, error.details["name"]), ("unreadable", "Ben.docx"))
        self.assertIn("Ben.docx", error.message)
        self.assertIn("password", error.message)

    def test_an_unrelated_copy_is_named(self):
        with self.assertRaises(MergeError) as caught:
            combine(("v1", doc()), [MergeInput("odd.docx", docx(P("Minutes of a meeting.")), "Cara")], {}, when=WHEN, title="the SPA")
        self.assertEqual((caught.exception.code, caught.exception.message, caught.exception.details["name"]),
                         ("not_a_copy", "odd.docx isn't a copy of the SPA.", "odd.docx"))

    def test_a_name_or_date_word_cannot_hold_is_refused(self):
        for who in ("B\x01n", "", "  "):
            self.assertEqual(self.refused((who, doc(PAY.replace("30", "60")))).code, "invalid")
        self.assertEqual(self.refused(("Anne", doc(PAY.replace("30", "60"))), signed="").code, "invalid")
        for when in ("yesterday", "2026-13-01T00:00:00Z", "2026-12-01"):
            self.assertEqual(self.refused(("Anne", doc(PAY.replace("30", "60"))), when=when).code, "invalid")

    def test_a_macro_document_is_refused(self):
        raw = rewrite(doc(), "[Content_Types].xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
                      "application/vnd.ms-word.document.macroEnabled.main+xml")
        self.assertEqual(self.refused(("Anne", raw)).code, "not_word")

    def test_damaged_current_files_are_refused_not_crashed_on(self):
        bad_id = rewrite(doc(), "word/document.xml", "<w:p>", '<w:p w14:paraId="nothex">')
        no_types = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(doc())) as source, zipfile.ZipFile(no_types, "w") as target:
            for name in source.namelist():
                if name != "[Content_Types].xml":
                    target.writestr(name, source.read(name))
        for raw in (bad_id, no_types.getvalue()):
            self.assertEqual(self.refused(("Anne", doc(PAY.replace("30", "60"))), current=raw).code, "unreadable")

    def test_a_part_that_lies_about_its_size_does_not_fill_memory(self):
        size = 64 * 1024 * 1024
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(doc())) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            for name in source.namelist():
                target.writestr(name, b" " * size if name == "word/styles.xml" else source.read(name))
        raw = out.getvalue().replace(size.to_bytes(4, "little"), (1000).to_bytes(4, "little"))
        tracemalloc.start()
        try:
            self.assertEqual(self.refused(("Anne", raw)).code, "unreadable")
            self.assertLess(tracemalloc.get_traced_memory()[1], size // 4)
        finally:
            tracemalloc.stop()


class CommandTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.save("current.docx", doc())
        self.save("ben.docx", doc(PAY.replace("30", "45")))

    def save(self, name, raw):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)
        return str(path)

    def at(self, name):
        return str(self.root / name)

    def run_it(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, json.loads(out.getvalue() or err.getvalue())

    def test_an_input_is_never_overwritten(self):
        for name in ("ben.docx", "current.docx", "v1.docx"):
            before = Path(self.save("v1.docx", doc())).read_bytes(), (self.root / "ben.docx").read_bytes()
            code, said = self.run_it("merge", self.at("current.docx"), self.at("ben.docx") + ":Ben", "--version", self.at("v1.docx"), "--out", self.at(name))
            self.assertEqual((code, said["error"]), (2, "invalid"), name)
            self.assertEqual(((self.root / "v1.docx").read_bytes(), (self.root / "ben.docx").read_bytes()), before)

    def test_every_problem_is_json_and_exits_with_2(self):
        out = self.at("out.docx")
        for args in (["merge"], ["nonsense"], ["merge", self.at("current.docx"), self.at("ben.docx") + ":B\x01n", "--out", out],
                     ["merge", self.at("current.docx"), self.at("ben.docx") + ":", "--out", out],
                     ["merge", self.at("current.docx"), self.at("missing.docx"), "--out", out],
                     ["changes", self.at("current.docx"), self.at("missing.docx")]):
            code, said = self.run_it(*args)
            self.assertEqual((code, set(said) >= {"error", "message"}), (2, True), args)

    def test_a_missing_file_is_named_whole_even_with_a_colon_in_it(self):
        for name in (r"C:\x\missing.docx", "Re: draft.docx"):
            self.assertIn(name.rsplit("\\")[-1], self.run_it("merge", self.at("current.docx"), name, "--out", self.at("o.docx"))[1]["message"])

    def test_spaces_around_a_name_are_dropped(self):
        _, said = self.run_it("merge", self.at("current.docx"), self.at("ben.docx") + ": Ben ", "--out", self.at("o.docx"))
        self.assertEqual(said["inputs"][0]["author"], "Ben")

    def test_copies_with_one_file_name_can_have_different_bases(self):
        v1, v2 = self.save("v1.docx", doc()), self.save("v2.docx", doc(PAY.replace("30", "60")))
        current = self.save("v3.docx", doc(PAY.replace("30", "60"), SHIP, "Notices must be in writing."))
        anne = self.save("a/agr.docx", doc(PAY, SHIP.replace("delay", "any delay")))
        ben = self.save("b/agr.docx", doc(PAY.replace("30", "90")))
        args = ["merge", current, anne + ":Anne", ben + ":Ben", "--version", v1, "--version", v2, "--out", self.at("o.docx")]
        code, said = self.run_it(*args, "--base", "agr.docx=v1.docx")
        self.assertEqual((code, said["error"]), (2, "invalid"))
        _, said = self.run_it(*args, "--base", f"{anne}=v1.docx", "--base", f"{ben}=v2.docx")
        self.assertEqual([i["base_version_id"] for i in said["inputs"]], ["v1.docx", "v2.docx"])

    def test_changes_lists_old_and_new_words_and_where(self):
        copy = docx(P(C(1, PAY)), P(SHIP.replace("not ", "")), comments=[Comment(1, "Anne", "Agreed?")])
        base = self.save("base.docx", doc(PAY, SHIP, "This clause goes."))
        code, said = self.run_it("changes", base, self.save("copy.docx", copy), "--author", "Anne")
        self.assertEqual(code, 0)
        rows = {row["kind"]: row for row in said["changes"]}
        self.assertEqual((rows["edit"]["old"].strip(), rows["edit"]["new"], rows["edit"]["paragraph"]), ("not", "", SHIP))
        self.assertEqual((rows["deleted clause"]["old"], rows["deleted clause"]["author"]), ("This clause goes.", "Anne"))
        self.assertEqual((rows["comment"]["new"], rows["comment"]["paragraph"]), ("Agreed?", PAY))

    def test_output_that_is_not_unicode_does_not_stop_it(self):
        import subprocess
        import sys

        args = [sys.executable, "-m", "foldin.cli", "merge", self.at("current.docx"), self.save("z.docx", doc(PAY.replace("30", "天"))) + ":Anne",
                self.at("ben.docx") + ":Ben", "--out", self.at("o.docx")]
        done = subprocess.run(args, capture_output=True, env={**__import__("os").environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual((done.returncode, "天" in done.stdout.decode("utf-8")), (1, True), done.stderr)
