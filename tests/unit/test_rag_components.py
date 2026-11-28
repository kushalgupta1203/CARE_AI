"""Unit tests for chunking, extraction and the FAISS store (no MongoDB needed)."""

import io

import numpy as np
import pytest

from backend.core.exceptions import ValidationFailure
from backend.rag.chunking import Segment, chunk_segments, clean_text
from backend.rag.embeddings import HashEmbedder
from backend.rag.ingestion import check_signature, extract_segments
from backend.rag.vector_store import FaissStore


def test_clean_text_normalises_whitespace_and_controls():
    assert clean_text("a \t b\r\n\r\n\r\n\r\nc\x00") == "a b\n\nc"


def test_chunks_respect_size_and_keep_page():
    text = " ".join(f"Sentence number {i} is here." for i in range(200))
    chunks = chunk_segments([Segment(text, 3)], size=300, overlap=50)
    assert len(chunks) > 3
    assert all(len(c.text) <= 300 and c.page == 3 for c in chunks)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_chunks_do_not_span_pages():
    chunks = chunk_segments([Segment("Alpha text here.", 1), Segment("Beta text here.", 2)], 200, 20)
    assert [c.page for c in chunks] == [1, 2]


def test_chunk_overlap_repeats_context():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 20 for i in range(6))
    chunks = chunk_segments([Segment(text)], size=200, overlap=60)
    assert len(chunks) >= 2
    assert chunks[1].text.split()[0] in chunks[0].text


def test_invalid_chunk_params():
    with pytest.raises(ValueError):
        chunk_segments([Segment("x")], size=10)
    with pytest.raises(ValueError):
        chunk_segments([Segment("x" * 100)], size=100, overlap=100)


def test_signature_checks():
    check_signature(".pdf", b"%PDF-1.7 ...")
    with pytest.raises(ValidationFailure):
        check_signature(".pdf", b"hello")
    with pytest.raises(ValidationFailure):
        check_signature(".docx", b"hello")
    with pytest.raises(ValidationFailure):
        check_signature(".txt", b"\xff\xfe\x00\x00bad")


def test_extract_csv_and_txt_and_xlsx(tmp_path):
    (tmp_path / "a.txt").write_text("Refund policy text", encoding="utf-8")
    (tmp_path / "b.csv").write_text("product,warranty\nPhone,12 months\n", encoding="utf-8")
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["item", "limit"])
    wb.active.append(["refund", "100"])
    wb.save(tmp_path / "c.xlsx")
    assert "Refund policy" in extract_segments(tmp_path / "a.txt")[0].text
    assert "warranty: 12 months" in extract_segments(tmp_path / "b.csv")[0].text
    assert "limit: 100" in extract_segments(tmp_path / "c.xlsx")[0].text


def test_extract_empty_or_unsupported_fails(tmp_path):
    (tmp_path / "e.txt").write_text("   \n  ", encoding="utf-8")
    with pytest.raises(ValidationFailure):
        extract_segments(tmp_path / "e.txt")
    (tmp_path / "x.exe").write_bytes(b"MZ")
    with pytest.raises(ValidationFailure):
        extract_segments(tmp_path / "x.exe")


def test_hash_embedder_similarity_and_norm():
    e = HashEmbedder()
    v = e.embed(["refund for defective phone", "refund defective phone policy", "pizza tomato basil"])
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-5)
    assert v[0] @ v[1] > v[0] @ v[2]


def test_faiss_store_add_search_remove_persist(tmp_path):
    e = HashEmbedder(64)
    texts = ["refund policy thirty days", "warranty covers defects", "shipping takes five days"]
    store = FaissStore(tmp_path, 64)
    store.add([11, 22, 33], e.embed(texts))
    best = store.search(e.embed(["refund policy"])[0], 2)
    assert best[0][0] == 11 and best[0][1] > best[1][1]

    reloaded = FaissStore(tmp_path, 64)  # persisted to disk
    assert reloaded.count == 3
    assert reloaded.remove([11]) == 1
    assert 11 not in [i for i, _ in reloaded.search(e.embed(["refund policy"])[0], 5)]
    reloaded.reset()
    assert reloaded.count == 0 and reloaded.search(e.embed(["x"])[0], 3) == []


def test_faiss_store_dimension_change_starts_empty(tmp_path):
    e = HashEmbedder(32)
    FaissStore(tmp_path, 32).add([1], e.embed(["hello"]))
    assert FaissStore(tmp_path, 64).count == 0


def test_in_memory_docx_roundtrip(tmp_path):
    from docx import Document

    d = Document()
    d.add_paragraph("Warranty lasts twelve months.")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Item", "Phone"
    buf = io.BytesIO()
    d.save(buf)
    p = tmp_path / "w.docx"
    p.write_bytes(buf.getvalue())
    text = extract_segments(p)[0].text
    assert "twelve months" in text and "Item | Phone" in text
