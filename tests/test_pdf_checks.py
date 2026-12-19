import tempfile
import unittest
from pathlib import Path

from academic_factory.pdf_checks import check_pdf_file, check_pdf_text


class PdfChecksTests(unittest.TestCase):
    def setUp(self):
        self.pages = [
            "СОДЕРЖАНИЕ\nВведение ........ 2",
            "Введение\nТекст [1, 2].",
            "Основная часть\nТекст [2–3].",
            "Источники\n1. Первый\n2. Второй\n3. Третий",
            "Приложение А\nМатериалы",
        ]
        self.spec = {
            "start_page": 2,
            "ordered_headings": ["Введение", "Основная часть", "Источники", "Приложение А"],
            "bibliography": {
                "heading": "Источники",
                "body_start_heading": "Введение",
                "end_heading": "Приложение А",
            },
        }

    def test_valid_document(self):
        check_pdf_text(self.pages, self.spec)

    def test_wrong_order_rejected(self):
        pages = self.pages.copy()
        pages[1], pages[2] = pages[2], pages[1]
        with self.assertRaisesRegex(ValueError, "порядок"):
            check_pdf_text(pages, self.spec)

    def test_missing_and_duplicate_headings_rejected(self):
        for replacement in ("Другой раздел", "Основная часть\nОсновная часть"):
            pages = self.pages.copy()
            pages[2] = replacement
            with self.assertRaisesRegex(ValueError, "Заголовок"):
                check_pdf_text(pages, self.spec)

    def test_uncited_source_rejected(self):
        pages = self.pages.copy()
        pages[2] = "Основная часть\nТекст [2]."
        with self.assertRaisesRegex(ValueError, "без ссылок"):
            check_pdf_text(pages, self.spec)

    def test_unknown_reference_rejected(self):
        pages = self.pages.copy()
        pages[2] += "\nТекст [4]."
        with self.assertRaisesRegex(ValueError, "без записи"):
            check_pdf_text(pages, self.spec)

    def test_bibliography_numbering_rejected(self):
        pages = self.pages.copy()
        pages[3] = "Источники\n1. Первый\n3. Третий"
        with self.assertRaisesRegex(ValueError, "нумерацию"):
            check_pdf_text(pages, self.spec)

    def test_wrapped_heading(self):
        pages = self.pages.copy()
        pages[2] = pages[2].replace("Основная часть", "Основная\nчасть")
        check_pdf_text(pages, self.spec)

    def test_empty_extraction_rejected(self):
        with self.assertRaisesRegex(ValueError, "извлекаемого текста"):
            check_pdf_text(["", ""], {"ordered_headings": ["Введение"]})

    def test_real_pdf_extraction(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.pdf"
            writer = PdfWriter()
            page = writer.add_blank_page(width=595, height=842)
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
            })
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf 14 TL 50 780 Td (Introduction) Tj T* (Text [1].) Tj T* (References) Tj T* (1. Source) Tj ET")
            page[NameObject("/Contents")] = writer._add_object(stream)
            writer.write(path)
            check_pdf_file(path, {
                "ordered_headings": ["Introduction", "References"],
                "bibliography": {"heading": "References", "body_start_heading": "Introduction"},
            })


if __name__ == "__main__":
    unittest.main()
