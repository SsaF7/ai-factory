import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from academic_factory.linux_pdf import export_pdf_linux


class LinuxPdfTests(unittest.TestCase):
    @patch("academic_factory.linux_pdf.shutil.which", return_value=None)
    def test_missing_office(self, _):
        with self.assertRaisesRegex(ValueError, "LibreOffice"):
            export_pdf_linux("a.docx", "a.pdf")

    @patch("academic_factory.linux_pdf.shutil.which", return_value="/usr/bin/libreoffice")
    @patch("academic_factory.linux_pdf.subprocess.run")
    def test_export(self, run, _):
        def convert(args, **kwargs):
            self.assertTrue(args[1].startswith("-env:UserInstallation=file:"))
            self.assertEqual(kwargs["timeout"], 90)
            output = Path(args[args.index("--outdir") + 1])
            (output / (Path(args[-1]).stem + ".pdf")).write_bytes(b"%PDF-1.7\n")
            return subprocess.CompletedProcess(args, 0)
        run.side_effect = convert
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "Отчёт.docx"
            pdf = doc.with_suffix(".pdf")
            export_pdf_linux(doc, pdf)
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
            profile = run.call_args.args[0][1].split("=", 1)[1]
            self.assertTrue(profile.startswith("file:"))

    @patch("academic_factory.linux_pdf.shutil.which", return_value="soffice")
    @patch("academic_factory.linux_pdf.subprocess.run")
    def test_failed_export(self, run, _):
        run.return_value = subprocess.CompletedProcess([], 1, b"", b"error")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "a.pdf"
            with self.assertRaisesRegex(ValueError, "error"):
                export_pdf_linux(Path(tmp) / "a.docx", pdf)
            self.assertFalse(pdf.exists())
