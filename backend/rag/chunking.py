"""Text cleaning and chunking with page metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Segment:
    """A block of extracted text with its origin (page / sheet number, 1-based)."""

    text: str
    page: int | None = None


@dataclass(frozen=True)
class Chunk:
    text: str
    chunk_index: int
    page: int | None


_WS = re.compile(r"[ \t\u00a0]+")
_BLANKS = re.compile(r"\n{3,}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def clean_text(text: str) -> str:
    """Normalise whitespace and strip control characters."""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = _WS.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


def _split_units(text: str, size: int) -> list[str]:
    """Split into paragraph/sentence units no longer than ``size``."""
    units: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= size:
            units.append(para)
            continue
        for sentence in _SENTENCE_END.split(para):
            while len(sentence) > size:  # hard split very long runs
                units.append(sentence[:size])
                sentence = sentence[size:]
            if sentence.strip():
                units.append(sentence.strip())
    return units


def chunk_segments(segments: list[Segment], size: int = 800, overlap: int = 120) -> list[Chunk]:
    """Greedy chunking that respects paragraph/sentence boundaries.

    Chunks never span pages, so every citation has one page number. ``overlap``
    characters from the end of a chunk are repeated at the start of the next.
    """
    if size < 50:
        raise ValueError("chunk size must be at least 50")
    if not 0 <= overlap < size:
        raise ValueError("overlap must be >= 0 and smaller than chunk size")

    chunks: list[Chunk] = []
    for seg in segments:
        text = clean_text(seg.text)
        if not text:
            continue
        current = ""
        for unit in _split_units(text, size):
            if current and len(current) + 1 + len(unit) > size:
                chunks.append(Chunk(current, len(chunks), seg.page))
                tail = current[-overlap:] if overlap else ""
                # Start the overlap at a word boundary.
                tail = tail[tail.find(" ") + 1 :] if " " in tail else ""
                current = f"{tail} {unit}".strip() if tail else unit
                if len(current) > size:
                    current = unit
            else:
                current = f"{current}\n{unit}".strip() if current else unit
        if current.strip():
            chunks.append(Chunk(current, len(chunks), seg.page))
    return chunks
