import tempfile
import unittest
from pathlib import Path

from academic_factory import memory


def matrix(*codes):
    return {"requirements": [{"id": str(i), "lesson": code, "requirement": "PRIVATE-MARK"}
                             for i, code in enumerate(codes)]}


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "private" / "factory.db"
        self.row = dict(status="pass", corrected=True, rechecked=True, evidence="PRIVATE-MARK")
        self.review = dict(blocking_issues=[], requirements={"0": self.row, "1": self.row},
                           output_hashes={"report.pdf": "a" * 64})

    def test_match_conflict_and_privacy(self):
        contract = matrix("form_editable")
        self.assertEqual(memory.learn(self.db, self.review, contract), 1)
        self.assertFalse(memory.suggest(self.db, matrix("form_facsimile")))
        self.assertFalse(memory.suggest(self.db, matrix("form_facsimile", "form_editable")))
        self.assertFalse(memory.suggest(self.db, matrix("PRIVATE-MARK")))
        hints = memory.suggest(self.db, matrix("units", "form_editable"))
        self.assertEqual(hints[0]["code"], "form_editable")
        self.assertNotIn("PRIVATE-MARK", str(hints))
        self.assertNotIn(b"PRIVATE-MARK", self.db.read_bytes())

    def test_lifecycle(self):
        contract = matrix("units", "units")
        self.assertEqual(memory.learn(self.db, self.review, contract), 1)
        self.assertEqual(memory.learn(self.db, self.review, contract), 0)
        self.review["output_hashes"]["report.pdf"] = "b" * 64
        self.assertEqual(memory.learn(self.db, self.review, contract), 1)
        row, = memory.search(self.db, "ЕДИНИЦ")
        self.assertTrue(row["test_candidate"])
        self.assertEqual(row["count"], 2)
        self.assertTrue(memory.disable(self.db, row["id"]))
        self.review["output_hashes"]["report.pdf"] = "c" * 64
        self.assertEqual(memory.learn(self.db, self.review, contract), 0)
        self.assertFalse(memory.suggest(self.db, contract))
        self.assertTrue(memory.delete(self.db, row["id"]))
        self.assertFalse(memory.search(self.db))
        self.assertFalse(memory.delete(self.db, row["id"]))

    def test_reject_unconfirmed(self):
        for patch in (dict(status="fail"), dict(corrected=False), dict(rechecked="true"), dict(evidence=".")):
            with self.subTest(patch=patch):
                review = dict(self.review, requirements={"0": self.row | patch})
                self.assertEqual(memory.learn(self.db, review, matrix("units")), 0)
        self.review["blocking_issues"] = ["unresolved"]
        self.assertEqual(memory.learn(self.db, self.review, matrix("units")), 0)
        self.assertFalse(memory.search(self.db))
