"""Text extraction for supported document formats (PDF, DOCX, TXT, CSV, XLSX)."""

from __future__ import annotations

from pathlib import Path

from backend.core.exceptions import ValidationFailure
from backend.rag.chunking import Segment

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".csv", ".xlsx"}
# Container signatures: DOCX and XLSX are zip files.
_MAGIC = {".pdf": b"%PDF-", ".docx": b"PK\x03\x04", ".xlsx": b"PK\x03\x04"}
_MAX_ROWS = 20000


def check_signature(ext: str, content: bytes) -> None:
    """Reject files whose bytes do not match their extension."""
    magic = _MAGIC.get(ext)
    if magic and not content.startswith(magic):
        raise ValidationFailure("File content does not match its extension")
    if ext in {".txt", ".csv"}:
        if b"\x00" in content[:4096]:
            raise ValidationFailure("Text file appears to be binary")
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValidationFailure("Text file must be UTF-8") from exc


def _pdf(path: Path) -> list[Segment]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValidationFailure("Encrypted PDFs are not supported")
    return [Segment(page.extract_text() or "", i) for i, page in enumerate(reader.pages, start=1)]


def _docx(path: Path) -> list[Segment]:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return [Segment("\n\n".join(parts), None)]


def _txt(path: Path) -> list[Segment]:
    return [Segment(path.read_text(encoding="utf-8-sig"), None)]


def _csv(path: Path) -> list[Segment]:
    import pandas as pd

    df = pd.read_csv(path, dtype=str, keep_default_na=False, nrows=_MAX_ROWS)
    return [Segment(_rows_to_text(df), None)]


def _xlsx(path: Path) -> list[Segment]:
    import pandas as pd

    sheets = pd.read_excel(path, sheet_name=None, dtype=str, keep_default_na=False, nrows=_MAX_ROWS)
    return [Segment(f"Sheet: {name}\n\n{_rows_to_text(df)}", i)
            for i, (name, df) in enumerate(sheets.items(), start=1)]


def _rows_to_text(df) -> str:
    """One line per row as ``column: value`` pairs so each row stays self-describing."""
    lines = []
    for _, row in df.iterrows():
        pairs = [f"{col}: {val}" for col, val in row.items() if str(val).strip()]
        if pairs:
            lines.append("; ".join(pairs))
    return "\n\n".join(lines)


_EXTRACTORS = {".pdf": _pdf, ".docx": _docx, ".txt": _txt, ".csv": _csv, ".xlsx": _xlsx}


def extract_segments(path: Path) -> list[Segment]:
    """Extract text segments from a file. Raises ``ValidationFailure`` on bad input."""
    ext = path.suffix.lower()
    extractor = _EXTRACTORS.get(ext)
    if extractor is None:
        raise ValidationFailure(f"Unsupported file type '{ext}'")
    try:
        segments = extractor(path)
    except ValidationFailure:
        raise
    except Exception as exc:
        raise ValidationFailure(f"Could not read document: {type(exc).__name__}") from exc
    if not any(s.text.strip() for s in segments):
        raise ValidationFailure("No extractable text found in document")
    return segments
