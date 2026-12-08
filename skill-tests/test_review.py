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

    def test_annexes_keep_distinct_locations_and_masking(self):
        main = self.folder / "비공개-본문.txt"
        annex = self.folder / "비공개-별지.txt"
        main.write_text("주식회사 가나다는 별지 1에 따라 검수한다.", encoding="utf-8")
        annex.write_text("주식회사 가나다는 10영업일 안에 검수한다.", encoding="utf-8")
        sections, unread = review.read_contract([main, annex])
        self.assertEqual(unread, [])
        self.assertEqual(list(sections), ["본문 · 줄 1", "첨부 1 · 줄 1"])
        self.assertIn("[회사_1]", sections["본문 · 줄 1"])
        self.assertIn("[회사_1]", sections["첨부 1 · 줄 1"])
        evidence = {"location": "첨부 1 · 줄 1", "quote": "10영업일 안에 검수한다."}
        review.check(sections, [evidence])
        with self.assertRaises(ValueError):
            review.check(sections, [dict(evidence, location="본문 · 줄 1")])

    def test_empty_annex_is_reported(self):
        main = self.folder / "본문.txt"
        annex = self.folder / "별지.txt"
        main.write_text("별지에 검수 조건을 정한다.", encoding="utf-8")
        annex.write_text(" ", encoding="utf-8")
        _, unread = review.read_contract([main, annex])
        self.assertEqual(unread, ["첨부 1 · 추출할 텍스트 없음"])

    def test_masking_preserves_payment_rules(self):
        phrase = "납품 10일 후, 1일당 0.3%, 책임 한도는 계약금액의 100%로 한다."
        self.assertEqual(review.mask(phrase), phrase)

    def test_corrupt_annex_does_not_discard_readable_main(self):
        main = self.folder / "본문.txt"
        annex = self.folder / "별지.docx"
        main.write_text("잔금은 검수 후 지급한다.", encoding="utf-8")
        annex.write_bytes(b"broken")
        sections, unread = review.read_contract([main, annex])
        self.assertEqual(sections, {"본문 · 줄 1": "잔금은 검수 후 지급한다."})
        self.assertEqual(unread, ["첨부 1 · 읽기 실패"])

    def test_oversized_annex_fails_entire_request(self):
        main = self.folder / "본문.txt"
        annex = self.folder / "별지.txt"
        main.write_text("본문", encoding="utf-8")
        with annex.open("wb") as file:
            file.truncate(10 * 1024**2 + 1)
        with self.assertRaisesRegex(ValueError, "10MB"):
            review.read_contract([main, annex])

    def test_pdf_keeps_readable_pages_when_one_page_fails(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from pypdf.errors import PdfReadError

        file = self.folder / "부분손상.pdf"
        file.touch()
        pages = [
            SimpleNamespace(extract_text=lambda: "검수는 10일 이내 진행한다.", images=[]),
            SimpleNamespace(extract_text=Mock(side_effect=PdfReadError("손상 페이지"))),
        ]
        with patch("pypdf.PdfReader", return_value=SimpleNamespace(is_encrypted=False, pages=pages)):
            self.assertEqual(
                review.read_sections(file),
                ({"1쪽": "검수는 10일 이내 진행한다."}, ["2쪽"]),
            )
