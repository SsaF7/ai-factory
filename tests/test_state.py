import tomllib
import unittest
from pathlib import Path

from academic_factory.state import checkpoint, status
from academic_factory import __main__ as app
import test_delivery


class State(unittest.TestCase):
    setUp = test_delivery.Delivery.setUp
    assemble = test_delivery.Delivery.assemble

    def test_adapter(self):
        for name in ("report_author", "technical_reviewer", "source_analyst",
                     "layout_reviewer", "calculation_reviewer"):
            role = tomllib.loads((app.ROOT / f".codex/agents/{name}.toml").read_text(encoding="utf8"))
            self.assertEqual(role["developer_instructions"].strip(),
                             (app.ROOT / f"agents/{name}.md").read_text(encoding="utf8").strip())

    def test_handoff(self):
        ready = app.prepare_delivery(self.run_dir)
        checkpoint(self.job, decisions=["Сохранить таблицу"], questions=["Нужна ли схема?"])
        other = self.assemble()
        info = status(self.job)
        self.assertEqual(info["current"], ready.name)
        self.assertEqual(info["build"], other.name)
        self.assertEqual(info["stage"], "Проверка")
        self.assertEqual(info["decisions"], ["Сохранить таблицу"])
        new = app.prepare_delivery(other)
        self.assertTrue(all(row["verified"] for row in status(self.job)["history"]))
        (new / "report.docx").write_bytes(b"changed")
        self.assertIsNone(status(self.job)["current"])
        self.assertTrue(status(self.job)["stale"])

    def test_inputs(self):
        app.prepare_delivery(self.run_dir)
        (self.job / "input/task.txt").write_text("edited")
        self.assertTrue(status(self.job)["stale"])

    def test_changed_journal(self):
        app.prepare_delivery(self.run_dir)
        app.write(self.job / "issues.json", [dict(requirement="R1", location="c.2",
                  severity="blocking", description="Ошибка", fix="Правка",
                  recheck="Новая проверка", checked_build=self.run_dir.name)])
        self.assertTrue(status(self.job)["stale"])

    def test_card_after_restart(self):
        from academic_factory.dashboard import details
        old = app.prepare_delivery(self.run_dir)
        ready = app.prepare_delivery(self.assemble())
        page = details(self.job, status(self.job))
        self.assertEqual(page, details(self.job, status(self.job)))
        self.assertIn(old.name, page)
        self.assertIn(ready.name, page.split("<iframe")[1].split(">")[0])
