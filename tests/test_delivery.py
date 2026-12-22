import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from pypdf import PdfWriter
from benchmarks.sample import create, test_review as fixture
from academic_factory import __main__ as app


def export(docx, path):
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    writer.write(path)


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job = Path(tmp.name).resolve()
        db = patch.object(app, "MEMORY_DB", self.job / "private/factory.db")
        db.start()
        self.addCleanup(db.stop)
        create(self.job)
        mock = patch.object(app, "export_pdf", export)
        mock.start()
        self.addCleanup(mock.stop)
        self.run_dir = self.assemble()

    def assemble(self):
        before = set(self.job.glob("output/build-*"))
        self.assertEqual(app.build(self.job), 0)
        run, = set(self.job.glob("output/build-*")) - before
        app.write(run / "quality-review.json", fixture(run))
        return run

    def test_reject(self):
        run = self.run_dir
        for change in [dict(reviewer=" "), dict(independent=None), dict(build="old"),
                       dict(blocking_issues=["error"]), dict(output_hashes={}), dict(visual_pages=[])]:
            app.write(run / "quality-review.json", fixture(run) | change)
            with self.assertRaises(ValueError):
                app.prepare_delivery(run)
        review = fixture(run)
        review["requirements"]["R1"]["evidence"] = "."
        app.write(run / "quality-review.json", review)
        with self.assertRaises(ValueError):
            app.prepare_delivery(run)
        app.write(run / "quality-review.json", fixture(run))
        (run / "report.pdf").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "изменился"):
            app.prepare_delivery(run)

    def test_zip_and_carry(self):
        with patch.object(ZipFile, "testzip", return_value="report.pdf"):
            with self.assertRaisesRegex(ValueError, "архива"):
                app.prepare_delivery(self.run_dir)
        self.assertFalse(list(self.job.glob("delivery/*")))
        ready = app.prepare_delivery(self.run_dir)
        with ZipFile(ready / "analytical-materials.zip") as z:
            self.assertEqual(z.read("report.pdf"), (ready / "report.pdf").read_bytes())
        other = self.assemble()
        app.write(other / "quality-review.json", fixture(other) | {
            "carry": dict(build=self.run_dir.name, pages=[1])})
        app.prepare_delivery(other)
        (self.run_dir / "quality-review.json").write_text("{}")
        with self.assertRaises(ValueError):
            app.prepare_delivery(other)

    def test_journal(self):
        row = dict(requirement="R1", location="стр. 2", severity="blocking", description="Ошибка единиц")
        for build in (None, "build-old", self.run_dir.name):
            if build:
                row.update(checked_build=build, fix="Исправлены единицы", recheck="Сверено с СИ")
            app.write(self.job / "issues.json", [row])
            app.write(self.run_dir / "quality-review.json", fixture(self.run_dir) | dict(issues=[row]))
            if build == self.run_dir.name:
                app.prepare_delivery(self.run_dir)
                from academic_factory.memory import suggest
                self.assertEqual(suggest(app.MEMORY_DB, app.check_requirements(self.job))[0]["code"], "units")
            else:
                with self.assertRaisesRegex(ValueError, "перепроверки"):
                    app.prepare_delivery(self.run_dir)

    def test_legacy(self):
        job = app.read(self.job / "job.json")
        del job["quality_gate"]
        app.write(self.job / "job.json", job)
        self.assertEqual(app.build(self.job, legacy=True), 1)
        (self.job / "requirements-check.json").unlink()
        self.assertEqual(app.build(self.job), 1)
        self.assertEqual(app.build(self.job, legacy=True), 0)
        run, = [r for r in self.job.glob("output/build-*/report.docx") if r.parent != self.run_dir]
        with self.assertRaises(ValueError):
            app.prepare_delivery(run.parent)
        self.assertTrue(app.prepare_delivery(run.parent, legacy=True).is_dir())
