"""What somebody using Foldin outside its first home needs: their own name on the notes, and a way to answer its question."""

import contextlib
import io
import json
import tempfile
from pathlib import Path
from unittest import TestCase

from foldin import MergeInput, combine
from foldin.cli import main
from foldin.reading import read_docx
from tests.fixtures import P, docx
from tests.test_engine import clauses

WHEN = "2026-12-01T09:00:00Z"
BASE = docx(P("Payment is due within 30 days."), P("The Buyer shall pay."))
ANNE = docx(P("Payment is due within 60 days."), P("The Buyer shall pay."))
BEN = docx(P("Payment is due within 45 days."), P("The Buyer shall pay."))


def merged(current=BASE, copies=(("Anne", ANNE), ("Ben", BEN)), **kwargs):
    return combine(("v1", current), [MergeInput(f"{name}.docx", raw, name, "v1") for name, raw in copies], {"v1": current}, when=WHEN, **kwargs)


def signatures(raw):
    return [c.author for c in read_docx(raw).comments]


class SignedTests(TestCase):
    def test_notes_are_signed_foldin_unless_told_otherwise(self):
        self.assertEqual(signatures(merged().docx), ["Foldin"])
        self.assertEqual(signatures(merged(signed="Acme Legal").docx), ["Acme Legal"])

    def test_a_clash_note_is_recognised_next_time_by_the_same_name(self):
        for name in ("Foldin", "Acme Legal"):
            first = merged(signed=name).docx
            again = merged(copies=(("Cara", first),), signed=name)
            self.assertEqual((signatures(again.docx), len(again.report["collisions"]), again.report["unplaced"]), ([name], 1, []))


class CommandLineTests(TestCase):
    """A copy halfway between two versions: the command line asks, and can be answered."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.save("v2.docx", *clauses())
        self.save("v3.docx", *clauses(), P("Neither party may assign this agreement without the written consent of the other party."))
        self.save("copy.docx", *clauses(), P("Neither party may assign this agreement."))

    def save(self, name, *blocks):
        (self.root / name).write_bytes(docx(*blocks))

    def run_it(self, *more):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["merge", str(self.root / "v3.docx"), f"{self.root / 'copy.docx'}:Anne", "--version", str(self.root / "v2.docx"),
                         "--out", str(self.root / "out.docx"), "--when", WHEN, *more])
        return code, out.getvalue(), err.getvalue()

    def test_it_asks_which_version_and_takes_the_answer(self):
        code, _, err = self.run_it()
        self.assertEqual((code, json.loads(err)["error"]), (2, "ambiguous_base"))
        self.assertFalse((self.root / "out.docx").exists())
        code, out, _ = self.run_it("--base", "copy.docx=v2.docx")
        self.assertNotEqual(code, 2)
        self.assertEqual(json.loads(out)["inputs"][0]["base_version_id"], "v2.docx")

    def test_an_answer_takes_a_version_with_an_equals_sign_in_its_name(self):
        (self.root / "v2.docx").rename(self.root / "draft=2.docx")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["merge", "v3.docx", "copy.docx:Anne", "--version", "draft=2.docx", "--out", "out.docx", "--when", WHEN,
                         "--base", "copy.docx=draft=2.docx"])
        self.assertNotEqual(code, 2, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["inputs"][0]["base_version_id"], "draft=2.docx")

    def test_an_answer_takes_the_paths_as_typed(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["merge", "./v3.docx", "./copy.docx:Anne", "--version", "./v2.docx", "--out", "out.docx", "--when", WHEN,
                         "--base", "./copy.docx=./v2.docx"])
        self.assertNotEqual(code, 2, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["inputs"][0]["base_version_id"], "v2.docx")

    def test_changes_say_a_new_clause_has_a_style_the_base_lacks(self):
        from tests.fixtures import P, docx

        (self.root / "terms.docx").write_bytes(docx(P("Supply terms.")))
        (self.root / "anne.docx").write_bytes(docx(P("Supply terms."), P("Local delivery", style="DeliveryTitle")))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        (row,) = json.loads(out.getvalue())["changes"]
        self.assertIn('"DeliveryTitle"', row.get("detail", ""))

    def test_changes_say_which_new_words_a_comment_is_on(self):
        from tests.fixtures import C, Comment, P, docx

        (self.root / "terms.docx").write_bytes(docx(P("The seller shall provide accounts on request.")))
        (self.root / "lee.docx").write_bytes(docx(P("The seller shall provide certified ", C(1, "annual"), " accounts on request."),
                                                  comments=[Comment(1, "Lee", "Confirm frequency.")]))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "lee.docx"])
        (row,) = [r for r in json.loads(out.getvalue())["changes"] if r["kind"] == "comment"]
        self.assertEqual(row["on"], "annual")

    def test_changes_say_a_new_first_clause_goes_before_the_first(self):
        from tests.fixtures import P, docx

        (self.root / "terms.docx").write_bytes(docx(P("Supply terms."), P("Payment in advance.")))
        (self.root / "anne.docx").write_bytes(docx(P("Draft for discussion."), P("Supply terms."), P("Payment in advance.")))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        (row,) = json.loads(out.getvalue())["changes"]
        self.assertEqual((row["place"], row["paragraph"]), ("before paragraph", "Supply terms."))

    def test_changes_quote_every_clause_a_comment_runs_over(self):
        from tests.fixtures import C, Comment, P, docx
        from tests.test_final_review import cross_paragraph

        (self.root / "terms.docx").write_bytes(docx(P("Seller shall insure all stock."), P("Buyer bears deductibles.")))
        copy = cross_paragraph(docx(P(C(1, "Seller shall insure all stock.")), P(C(9, "Buyer bears"), " deductibles."),
                                    comments=[Comment(1, "Lee", "Confirm scope.")]))
        (self.root / "lee.docx").write_bytes(copy)
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "lee.docx"])
        (row,) = [r for r in json.loads(out.getvalue())["changes"] if r["kind"] == "comment"]
        self.assertEqual(row["on"], "Seller shall insure all stock.\nBuyer bears")

    def test_changes_quote_the_copys_words_under_a_comment(self):
        from tests.fixtures import C, Comment, P, docx
        from tests.test_final_review import cross_paragraph

        (self.root / "terms.docx").write_bytes(docx(P("Seller shall insure all stock."), P("Buyer bears deductibles.")))
        copy = cross_paragraph(docx(P(C(1, "Seller shall insure all goods.")), P(C(9, "Purchaser bears"), " deductibles."),
                                    comments=[Comment(1, "Lee", "Confirm scope.")]))
        (self.root / "lee.docx").write_bytes(copy)
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "lee.docx"])
        (row,) = [r for r in json.loads(out.getvalue())["changes"] if r["kind"] == "comment"]
        self.assertEqual(row["on"], "Seller shall insure all goods.\nPurchaser bears")

    def test_changes_count_new_quotation_marks_alone(self):
        from tests.fixtures import P, docx

        (self.root / "terms.docx").write_bytes(docx(P('The term "Loss" excludes tax.'), P("Delivery requires pre-approval.")))
        (self.root / "anne.docx").write_bytes(docx(P("The term \u201cLoss\u201d excludes tax."), P("Delivery requires pre\u2011approval.")))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        self.assertEqual(json.loads(out.getvalue())["ignored"]["typography"], 2)

    def test_changes_give_a_deleted_row_as_one_change(self):
        from tests.fixtures import P, T, docx

        def fees(*names):
            return docx(P("Fees."), T([[name, "GBP 100"] for name in names]), P("End."))

        (self.root / "terms.docx").write_bytes(fees("Audit", "Storage", "Delivery"))
        (self.root / "anne.docx").write_bytes(fees("Audit", "Delivery"))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        self.assertEqual([(r["kind"], r["old"]) for r in json.loads(out.getvalue())["changes"]], [("deleted table row", "Storage | GBP 100")])

    def test_changes_list_the_note_in_new_words(self):
        from tests.fixtures import P, docx
        from tests.test_final_review import noted

        (self.root / "terms.docx").write_bytes(docx(P("The buyer shall pay charges.")))
        (self.root / "anne.docx").write_bytes(noted(P("The buyer shall pay storage", " and transit charges."), notes=["Only for bonded goods."],
                                                    after="The buyer shall pay storage"))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        (row,) = json.loads(out.getvalue())["changes"]
        self.assertEqual(row["notes"], [{"kind": "footnote", "text": "Only for bonded goods.", "after": "storage"}])

    def test_changes_list_the_note_in_a_new_clause(self):
        from tests.fixtures import P, docx
        from tests.test_final_review import noted

        (self.root / "terms.docx").write_bytes(docx(P("Payment in advance.")))
        (self.root / "anne.docx").write_bytes(noted(P("Storage", " and delivery are charged separately."), P("Payment in advance."),
                                                    notes=["Subject to the annual cap."], after="Storage"))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        (row,) = json.loads(out.getvalue())["changes"]
        self.assertEqual(row["notes"], [{"kind": "footnote", "text": "Subject to the annual cap.", "after": "Storage"}])

    def test_changes_say_which_words_a_new_note_follows(self):
        from tests.fixtures import P, docx
        from tests.test_final_review import noted

        clause = ("The buyer pays storage", " and transit charges.")
        (self.root / "terms.docx").write_bytes(docx(P("".join(clause))))
        (self.root / "anne.docx").write_bytes(noted(P(*clause), notes=["Excluding local taxes."], after=clause[0]))
        out = io.StringIO()
        with contextlib.chdir(self.root), contextlib.redirect_stdout(out):
            main(["changes", "terms.docx", "anne.docx"])
        (row,) = json.loads(out.getvalue())["changes"]
        self.assertEqual((row["kind"], row["after"]), ("new footnote", "The buyer pays storage"))

    def test_an_answer_about_an_unknown_file_is_refused(self):
        for answer in ("other.docx=v2.docx", "copy.docx=v9.docx", "copy.docx"):
            code, _, err = self.run_it("--base", answer)
            self.assertEqual((code, json.loads(err)["error"]), (2, "invalid"), answer)

    def test_the_name_on_the_notes_can_be_set(self):
        for name, raw in (("base.docx", BASE), ("anne.docx", ANNE), ("ben.docx", BEN)):
            (self.root / name).write_bytes(raw)
        out = self.root / "named.docx"
        with contextlib.redirect_stdout(io.StringIO()):
            code = main(["merge", *(str(self.root / f"{name}.docx") for name in ("base", "anne", "ben")), "--out", str(out), "--signed", "Acme Legal"])
        self.assertEqual((code, signatures(out.read_bytes())), (1, ["Acme Legal"]))
