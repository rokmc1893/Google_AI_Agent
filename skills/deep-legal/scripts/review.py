"""계약서를 로컬에서 읽고 마스킹한 근거와 인용만 다룬다."""
import argparse
import json
import logging
import re
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree as ET


PATTERNS = [
    (r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "이메일"),
    (r"(?<!\d)(?:01[016789]|02|0[3-6]\d)[- .]?\d{3,4}[- .]?\d{4}(?!\d)", "전화"),
    (r"(?<!\d)(?:\d{6}[- ]?\d{7}|\d{3}-\d{2}-\d{5})(?!\d)", "등록번호"),
    (r"(?:담당자|성명|대표자)\s*[:：]\s*[가-힣]{2,5}", "인명"),
    (r"(?:주식회사\s*|\(주\)\s*|㈜\s*)[가-힣A-Za-z0-9]+", "회사"),
    (r"(?:₩\s*|KRW\s*)[\d,]+|[\d,]+(?:\.\d+)?\s*(?:억|만|천만)?\s*원", "금액"),
]


def mask(text, tokens=None):
    if tokens is None:
        tokens = {}
    for pattern, label in PATTERNS:
        def replace(match):
            values = tokens.setdefault(label, {})
            return values.setdefault(match.group(), f"[{label}_{len(values) + 1}]")
        text = re.sub(pattern, replace, text)
    return text


class DocumentLimitError(ValueError):
    pass


def read_sections(path, tokens=None):
    if tokens is None:
        tokens = {}
    if path.stat().st_size > 10 * 1024**2:
        raise DocumentLimitError("10MB 이하의 파일을 지정하세요.")
    ext = path.suffix.lower()
    sections = {}
    unread = []
    if ext == ".txt":
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp949")
        if "\x00" in text:
            raise ValueError("텍스트 형식을 확인하세요.")
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                sections[f"줄 {n}"] = line
    elif ext == ".docx":
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 25 * 1024**2:
                raise DocumentLimitError("압축 해제 크기를 초과했습니다.")
            if "word/document.xml" not in archive.namelist():
                raise ValueError("DOCX 본문이 없습니다.")
            root = ET.fromstring(archive.read("word/document.xml"))
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        for n, para in enumerate(root.iter(ns + "p"), 1):
            parts = []
            for node in para.iter():
                if node.tag == ns + "t":
                    parts.append(node.text or "")
                elif node.tag in (ns + "br", ns + "cr"):
                    parts.append("\n")
                elif node.tag == ns + "tab":
                    parts.append("\t")
            value = "".join(parts)
            if value.strip():
                sections[f"본문 문단 {n}"] = value
            if para.find(".//" + ns + "drawing") is not None:
                unread.append(f"본문 문단 {n} 그림")
    elif ext == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        try:
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise ValueError("암호화되지 않은 PDF를 지정하세요.")
            count = len(reader.pages)
        except PyPdfError as exc:
            raise ValueError("PDF를 읽을 수 없습니다.") from exc
        if count > 50:
            raise DocumentLimitError("50쪽 이하 PDF를 지정하세요.")
        for n in range(1, count + 1):
            try:
                page = reader.pages[n - 1]
                value = page.extract_text() or ""
                has_images = bool(value.strip() and len(page.images))
            except (PyPdfError, ValueError, NotImplementedError):
                unread.append(f"{n}쪽")
                continue
            if value.strip():
                sections[f"{n}쪽"] = value
                if has_images:
                    unread.append(f"{n}쪽 이미지 영역")
            else:
                unread.append(f"{n}쪽")
    else:
        raise ValueError("PDF, DOCX, TXT를 지원합니다.")
    if sum(map(len, sections.values())) > 200_000:
        raise DocumentLimitError("추출한 글자 수가 20만 자를 초과했습니다.")
    return {loc: mask(value, tokens) for loc, value in sections.items()}, unread


def read_contract(paths):
    if len(paths) == 1:
        return read_sections(paths[0])
    if len(paths) > 10:
        raise ValueError("본문과 첨부를 합쳐 최대 10개 파일까지 검토할 수 있습니다.")
    sections = {}
    unread = []
    tokens = {}
    for index, path in enumerate(paths):
        label = "본문" if index == 0 else f"첨부 {index}"
        try:
            document, unread_parts = read_sections(path, tokens)
        except DocumentLimitError:
            raise
        except (ValueError, OSError, BadZipFile, ET.ParseError):
            if index == 0:
                raise
            unread.append(f"{label} · 읽기 실패")
            continue
        sections.update((f"{label} · {location}", text) for location, text in document.items())
        if not document and not unread_parts:
            unread_parts = ["추출할 텍스트 없음"]
        unread.extend(f"{label} · {location}" for location in unread_parts)
    if sum(map(len, sections.values())) > 200_000:
        raise ValueError("본문과 첨부에서 추출한 글자 수가 20만 자를 초과했습니다.")
    return sections, unread


def check(sections, citations):
    if not isinstance(citations, list) or not citations:
        raise ValueError("인용 목록이 비어 있습니다.")
    for item in citations:
        loc, quote = item["location"], item["quote"]
        if loc not in sections or not isinstance(quote, str) or not quote.strip() or quote not in sections[loc]:
            raise ValueError("지정한 위치에서 인용문을 확인할 수 없습니다.")


def main():
    logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["extract", "verify"])
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    sections, unread = read_contract(args.files)
    if args.action == "verify":
        check(sections, json.load(sys.stdin))
        print("인용 위치 확인 완료")
    else:
        print(json.dumps({"sections": sections, "unread": unread}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except ImportError:
        sys.exit("PDF 추출에는 pypdf가 필요합니다.")
    except Exception:
        sys.exit("처리 실패. 파일 형식·크기·읽기 권한 또는 인용 위치를 확인하세요.")
