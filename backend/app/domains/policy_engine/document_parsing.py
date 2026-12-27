"""PDF/DOCX-only policy document parsing with byte hash and exact source locations (§6.3)."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.config import settings
from app.shared.errors import InvalidInputError
from app.shared.versioning import sha256_bytes

ALLOWED_EXTENSIONS = frozenset({".pdf", ".docx"})
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
MAX_PARSED_TEXT_CHARS = 200_000


@dataclass(frozen=True)
class DocumentSection:
    heading: str
    text: str
    location: str


@dataclass(frozen=True)
class ParsedDocument:
    filename: str
    content_type: str
    content_hash: str
    file_size: int
    page_count: int
    sections: list[DocumentSection] = field(default_factory=list)
    full_text: str = ""

    @property
    def section_count(self) -> int:
        """Return the number of extracted document sections.

        Purpose: Convenience property exposing len(sections) so API serializers can report
                 page/section counts without recomputing parsing.
        Use case: The Policy Documents table shows '3 sections' for an uploaded
                  ORG_BASELINE PDF.
        Tables: none (pure helper)
        """
        return len(self.sections)


def _validate_container(data: bytes, suffix: str) -> None:
    """Verify PDF and DOCX magic bytes and OOXML structure.

    Purpose: Checks %PDF- for PDFs and ZIP signature plus word/document.xml for DOCX so
             renamed arbitrary files are rejected before parsing.
    Use case: Uploading a renamed .txt as policy.pdf fails with 400 'Invalid PDF: missing
              %PDF- header'.
    Tables: none (pure helper)
    """
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise InvalidInputError("Invalid PDF: missing %PDF- header")
        return
    if not data.startswith(b"PK\x03\x04"):
        raise InvalidInputError("Invalid DOCX: missing ZIP signature")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise InvalidInputError("Invalid DOCX: missing word/document.xml")
    except zipfile.BadZipFile as exc:
        raise InvalidInputError("Invalid DOCX: corrupt archive") from exc


def _is_heading(line: str) -> bool:
    """Heuristically recognise document headings.

    Purpose: Treats markdown-style, numbered uppercase-leading or ALL-CAPS short lines as
             section headings so parsed sections get stable heading labels.
    Use case: A line '3.2 Network Security' becomes a section heading instead of body text
              in parsed_sections.
    Tables: none (pure helper)
    """
    stripped = line.strip()
    if not stripped or len(stripped) > 120:
        return False
    if re.match(r"^(#{1,6}\s|\d+(?:\.\d+)*\.?\s+[A-Z])", stripped):
        return True
    return stripped.isupper() and any(ch.isalpha() for ch in stripped)


def _parse_pdf(filename: str, data: bytes) -> tuple[int, list[DocumentSection], str]:
    """Extract page text and sections from a PDF document.

    Purpose: Reads each PDF page with pypdf, rejects encrypted or image-only/scanned
             documents, splits text into heading-delimited sections with page ranges and
             returns page count, sections and full text.
    Use case: An ORG_BASELINE PDF upload yields parsed sections locator 'page 1' and
              page_count in the DRAFT policy document.
    Tables: none (pure helper)
    """
    try:
        reader = PdfReader(io.BytesIO(data))
    except PdfReadError as exc:
        raise InvalidInputError("Invalid PDF: unreadable document") from exc
    if reader.is_encrypted:
        raise InvalidInputError("Encrypted or password-protected PDFs are not supported")
    sections: list[DocumentSection] = []
    all_text: list[str] = []
    for page_no, page in enumerate(reader.pages, 1):
        try:
            page_text = page.extract_text() or ""
        except (PdfReadError, ValueError) as exc:
            raise InvalidInputError(f"Invalid PDF: could not read page {page_no}") from exc
        location = f"{filename}:p{page_no}"
        heading = f"Page {page_no}"
        buf: list[str] = []
        for line in page_text.splitlines():
            if _is_heading(line):
                if buf:
                    section_text = "\n".join(buf).strip()
                    if section_text:
                        sections.append(DocumentSection(heading, section_text, location))
                heading = line.strip()
                buf = []
            else:
                buf.append(line)
        if buf:
            section_text = "\n".join(buf).strip()
            if section_text:
                sections.append(DocumentSection(heading, section_text, location))
        all_text.append(page_text.strip())
    full_text = "\n\n".join(t for t in all_text if t)
    if not full_text.strip():
        raise InvalidInputError("PDF contains no extractable text; upload an OCR'd PDF")
    return len(reader.pages), sections, full_text[:MAX_PARSED_TEXT_CHARS]


def _parse_docx(filename: str, data: bytes) -> tuple[int, list[DocumentSection], str]:
    """Extract paragraphs and tables from a DOCX as sections.

    Purpose: Iterates DOCX paragraphs and tables in document order, groups text under
             detected headings with paragraph locators, and returns page count (1),
             sections and full text.
    Use case: A security standard uploaded as .docx becomes parsed_sections with
              'paragraph 4' locators for human review and AI drafting.
    Tables: none (pure helper)
    """
    from docx import Document as DocxDocument
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = DocxDocument(io.BytesIO(data))
    except (ValueError, KeyError, zipfile.BadZipFile) as exc:
        raise InvalidInputError("Invalid DOCX: unreadable document") from exc
    sections: list[DocumentSection] = []
    all_text: list[str] = []
    heading = "Document"
    buf: list[str] = []
    para_no = 0
    table_no = 0
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para_no += 1
            text = Paragraph(child, doc).text.strip()
            if not text:
                continue
            paragraph = Paragraph(child, doc)
            style = (paragraph.style.name if paragraph.style else "") or ""
            if style.startswith("heading") or _is_heading(text):
                if buf:
                    sections.append(
                        DocumentSection(heading, "\n".join(buf), f"{filename}:paragraph:{para_no}")
                    )
                heading, buf = text, []
            else:
                buf.append(text)
            all_text.append(text)
        elif tag == "tbl":
            table_no += 1
            if buf:
                sections.append(
                    DocumentSection(heading, "\n".join(buf), f"{filename}:paragraph:{para_no}")
                )
                buf = []
            rows = []
            for row in Table(child, doc).rows:
                rows.append(" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells))
            if rows:
                table_text = "\n".join(rows)
                sections.append(
                    DocumentSection(
                        heading or f"Table {table_no}", table_text, f"{filename}:table:{table_no}"
                    )
                )
                all_text.append(table_text)
    if buf:
        sections.append(DocumentSection(heading, "\n".join(buf), f"{filename}:paragraph:{para_no}"))
    full_text = "\n\n".join(all_text)
    if not full_text.strip():
        raise InvalidInputError("DOCX contains no extractable text")
    return 0, sections, full_text[:MAX_PARSED_TEXT_CHARS]


def parse_policy_document(data: bytes, filename: str) -> ParsedDocument:
    """Validate a PDF/DOCX policy document and extract sections with exact locations.

    Purpose: Enforces extension allowlist, non-empty content, the 10 MB size cap and
             container signatures, then dispatches to the PDF or DOCX parser and returns a
             ParsedDocument with full text, sections and page count.
    Use case: The upload endpoint calls this on the raw bytes; a 12 MB PDF is rejected
              with 400 and never stored.
    Tables: none (pure helper)
    """
    clean_name = Path(filename).name
    suffix = Path(clean_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise InvalidInputError("Only .pdf and .docx policy documents are supported")
    if not data:
        raise InvalidInputError("Policy document is empty")
    if len(data) > settings.max_policy_doc_bytes:
        raise InvalidInputError(
            f"Policy document exceeds MAX_POLICY_DOC_BYTES ({settings.max_policy_doc_bytes})"
        )
    _validate_container(data, suffix)
    digest = sha256_bytes(data)
    if suffix == ".pdf":
        page_count, sections, full_text = _parse_pdf(clean_name, data)
    else:
        page_count, sections, full_text = _parse_docx(clean_name, data)
    return ParsedDocument(
        filename=clean_name,
        content_type=CONTENT_TYPES[suffix],
        content_hash=digest,
        file_size=len(data),
        page_count=page_count,
        sections=sections,
        full_text=full_text,
    )


def extract_requirement_ids(text: str) -> list[str]:
    """Find requirement-like identifiers in parsed policy text.

    Purpose: Regex-scans document text for hyphenated uppercase identifiers such as
             ORG-NET-01 to help reviewers spot published requirement IDs.
    Use case: After parsing ORG_BASELINE the document detail can hint which requirement
              IDs the text mentions.
    Tables: none (pure helper)
    """
    return sorted(set(re.findall(r"\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+\b", text)))
