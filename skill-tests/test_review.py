import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/deep-legal/scripts"))
import review


class ReviewTest(unittest.TestCase):
    def test_masking_preserves_deadline(self):
        text = review.mask("담당자: 홍길동, test@example.com 010-1234-5678. 30일 이내 지급")
        for secret in ("홍길동", "test@example.com", "010-1234-5678"):
            self.assertNotIn(secret, text)
        self.assertIn("30일", text)

    def test_wrong_location_rejected(self):
        with self.assertRaises(ValueError):
            review.check({"줄 1": "제5조 검수한다."}, [{"location":"줄 2", "quote":"검수한다."}])


class DocumentTest(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_real_line_and_wrong_quote(self):
        file = self.folder / "입력.txt"
        file.write_text("\n제5조 검수한다.\n", encoding="cp949")
        sections, unread = review.read_sections(file)
        self.assertEqual(unread, [])
        review.check(sections, [{"location": "줄 2", "quote": "검수한다."}])
        with self.assertRaises(ValueError):
            review.check(sections, [{"location": "줄 2", "quote": "30일"}])

    def test_docx_table_order(self):
        from docx import Document
        file = self.folder / "가상.docx"
        doc = Document()
        doc.add_paragraph("첫 조항")
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "표 안 기한"
        doc.add_paragraph("마지막 조항")
        doc.save(file)
        sections, _ = review.read_sections(file)
        self.assertEqual(list(sections.values()), ["첫 조항", "표 안 기한", "마지막 조항"])

    def test_partial_pdf(self):
        from reportlab.pdfgen.canvas import Canvas
        file = self.folder / "가상.pdf"
        pdf = Canvas(str(file))
        pdf.drawString(30, 650, "Section 1")
        pdf.showPage()
        pdf.showPage()
        pdf.save()
        sections, unread = review.read_sections(file)
        self.assertIn("Section 1", sections["1쪽"])
        self.assertEqual(unread, ["2쪽"])

    def test_stable_company_identity(self):
        file = self.folder / "회사.txt"
        file.write_text("주식회사 가나다 지급\n주식회사 라마바 수령\n주식회사 가나다 확인")
        sections, _ = review.read_sections(file)
        tokens = [line.split()[0] for line in sections.values()]
        self.assertEqual(tokens[0], tokens[2])
        self.assertNotEqual(tokens[0], tokens[1])

    def test_only_scanned_page(self):
        from pypdf import PdfWriter
        file = self.folder / "빈페이지.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        writer.write(file)
        self.assertEqual(review.read_sections(file), ({}, ["1쪽"]))

    def test_invalid_citations(self):
        sections = {"줄 1": "검수 기한을 정한다."}
        for bad in ([], [{"location":"줄 1","quote":"   "}], [{"location":"줄 1","quote":"60일"}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                review.check(sections, bad)
