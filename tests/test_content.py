import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from academic_factory import content
from academic_factory import __main__ as app
from academic_factory.cycle import cycle
from benchmarks.recovery import scenario
from benchmarks.sample import test_review as fixture
from test_delivery import export


class ContentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job = Path(tmp.name).resolve()
        scenario(self.job)
        self.contract = app.read(self.job / "requirements-check.json")
        self.draft = app.read(self.job / "draft.json")
        self.blocks = self.draft["sections"][1]["blocks"]
        self.statement = "При задержке более 200 мс перезапуск через 50 мс без сброса позиции."
        self.blocks.append(dict(type="paragraph", text=self.statement))
        self.save()
        db = patch.object(app, "MEMORY_DB", self.job / "private/test.db")
        db.start()
        self.addCleanup(db.stop)

    def save(self):
        app.write(self.job / "draft.json", self.draft)

    def check(self):
        return content.inspect(self.job, self.contract, self.draft)

    def test_order_and_gate(self):
        self.assertEqual(set(content.compare({"A": [], "B": []}, {"B": [], "A": []})), {"A","B"})
        self.assertFalse(content.active(self.job, {"content_gate": False}, {}))
        with self.assertRaises(ValueError):
            content.active(self.job, {"content_gate": "false"}, {})

    def test_rules(self):
        self.assertFalse(self.check()["errors"])
        self.blocks[-1]["text"] = self.statement.replace("более", "свыше")
        self.assertFalse(self.check()["errors"])
        for wrong in ["более 1200 мс", "более 0,200 мс", "не менее 200 мс", "не более 200 мс"]:
            self.blocks[-1]["text"] = self.statement.replace("более 200 мс", wrong)
            self.assertTrue(self.check()["errors"])
        self.blocks[-1]["text"] = self.statement
        self.blocks.append(dict(type="paragraph", text="Надо сбросить позицию."))
        self.assertIn("Противоречие", self.check()["errors"][0])

    def test_wrong_section_or_fragments(self):
        statement = self.blocks.pop()
        self.draft["sections"][0]["blocks"].append(statement)
        self.assertTrue(self.check()["errors"])
        for piece in self.statement.split(" через "):
            self.blocks.append(dict(type="paragraph", text="через " + piece))
        self.assertTrue(self.check()["errors"])

    def test_changed_code(self):
        self.assertEqual(self.check()["facts"][1]["lines"], [[2], [2], [4]])
        (self.job / "input/timer.js").write_text("if (delay >= 200) restart(now + 5)")
        self.assertIn("delay > 200", self.check()["errors"][0])

    def test_source_number_boundary(self):
        self.contract["content_checks"]["R2"][0]["source"] = ["delay > 200"]
        (self.job / "input/timer.js").write_text("if (delay > 2000) restart(now + 50)")
        self.assertTrue(self.check()["errors"])

    def test_preflight_without_word(self):
        self.blocks.pop()
        self.save()
        with patch.object(app, "export_pdf") as word:
            code, result = cycle(self.job)
        self.assertEqual((code, result["action"]), (1, "repair"))
        self.assertIn("R2", result["errors"][0])
        word.assert_not_called()

    @patch.object(app, "export_pdf", side_effect=OSError("80070005 E_ACCESSDENIED"))
    def test_word_denied(self, export_mock):
        self.assertEqual(cycle(self.job)[1]["action"], "retry_export")

    def test_invalid_rules(self):
        for invalid in [{}, {"unrelated": []}, {"R1": []}, {"R2": [dict(point="p", section="s", all=[])]},
                        {"R1": [dict(point="p", section="s", all=["a"], sources=["b"])]}]:
            with self.assertRaises(ValueError):
                content.rules(dict(self.contract, content_checks=invalid))

    def test_lock(self):
        self.check()
        del self.contract["content_checks"]["R2"]
        with self.assertRaisesRegex(ValueError, "закреплённые"):
            self.check()
        content.lock(self.job, self.contract, "Обновлено задание")
        self.assertEqual(len(app.read(self.job / "content-lock.json")["history"]), 1)
        self.assertFalse(self.check()["errors"])
        del self.contract["content_checks"]
        app.write(self.job / "requirements-check.json", self.contract)
        self.assertEqual(app.build(self.job), 1)

    @patch.object(app, "export_pdf", export)
    def test_missing_from_pdf(self):
        self.assertEqual(app.build(self.job), 1)
        report, = self.job.glob("output/*/validation.json")
        self.assertIn("не найден в PDF", app.read(report)["errors"][0])
        self.assertFalse((self.job / "content-baseline.json").exists())

    @patch.object(app, "export_pdf", export)
    @patch.object(content, "check_pdf")
    def test_regression(self, check):
        self.assertEqual(app.build(self.job), 0)
        base = app.read(self.job / "content-baseline.json")
        self.blocks.pop()
        self.save()
        self.assertEqual(app.build(self.job), 1)
        self.assertEqual(self.check()["changed_sections"], ["Расчёт"])
        self.assertEqual(app.read(self.job / "content-baseline.json"), base)
        reports = [app.read(p) for p in self.job.glob("output/*/validation.json")]
        self.assertTrue(any(r["errors"] and "R2" in r["errors"][0] for r in reports))
        diff, = self.job.glob("output/*/changes.json")
        self.assertIn(self.statement, diff.read_text(encoding="utf8"))

    @patch.object(app, "export_pdf", export)
    @patch.object(content, "check_pdf")
    def test_handoff_and_revalidation(self, check):
        self.contract.pop("independent_required")
        app.write(self.job / "requirements-check.json", self.contract)
        code, data = cycle(self.job)
        self.assertEqual((code, data["action"]), (0, "review"))
        run = Path(data["run"])
        self.assertTrue((run / "page-001.png").read_bytes().startswith(b"\x89PNG"))
        self.assertFalse((run / "quality-review.json").exists())
        template = app.read(run / "review-template.json")
        self.assertIsNone(template["independent"])
        app.write(run / "quality-review.json", template)
        with self.assertRaises(ValueError):
            cycle(self.job, reviewed=True)
        review = fixture(run)
        review["independent"] = True
        review["requirements"]["R2"] = dict(status="pass", location="стр. 2",
            method="Сверка кода", evidence="Порог строго больше 200 мс.")
        app.write(run / "quality-review.json", dict(review, independent=False))
        with self.assertRaisesRegex(ValueError, "независимой"):
            app.prepare_delivery(run, quiet=True)
        app.write(run / "quality-review.json", review)
        self.assertEqual(cycle(self.job)[1]["run"], str(run))
        check.side_effect = ValueError("Повторная проверка")
        with self.assertRaisesRegex(ValueError, "Повторная проверка"):
            cycle(self.job, reviewed=True)
        check.side_effect = None
        self.assertEqual(cycle(self.job, reviewed=True)[1]["action"], "delivered")
        self.blocks.pop()
        self.save()
        self.assertEqual(cycle(self.job, reviewed=True)[0], 1)
