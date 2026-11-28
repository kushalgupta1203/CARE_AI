"""Document upload / versioning / retrieval API tests (hash embedder, real MongoDB + FAISS)."""

import pytest

from backend.core.config import get_settings
from backend.models.user import Role
from backend.rag.embeddings import HashEmbedder, set_embedder
from backend.rag.retrieval import retrieve

REFUND_V1 = (
    "Refund policy. Customers may request a refund within 30 days of purchase for defective "
    "products. Refunds above 100 dollars require manager approval."
)
REFUND_V2 = (
    "Refund policy version two. Customers may request a refund within 14 days of purchase for "
    "defective products. Refunds above 100 dollars require manager approval."
)
WARRANTY = "Warranty policy. The warranty covers manufacturing defects for 12 months from purchase."


@pytest.fixture(autouse=True, scope="module")
def _embedder():
    settings = get_settings()
    old = settings.rag_min_score
    settings.rag_min_score = 0.2
    set_embedder(HashEmbedder())
    yield
    set_embedder(None)
    settings.rag_min_score = old


@pytest.fixture(scope="module")
def actors(make_user):
    return {r: make_user(r) for r in (Role.ADMIN, Role.SUPPORT_AGENT, Role.CUSTOMER)}


def _upload(client, headers, text, title, doc_type="refund_policy", roles=None, name="p.txt"):
    data = {"title": title, "doc_type": doc_type}
    if roles:
        data["allowed_roles"] = roles
    return client.post("/documents", data=data, files={"file": (name, text.encode(), "text/plain")}, headers=headers)


def test_only_admin_can_upload(api_client, actors):
    r = _upload(api_client, actors[Role.SUPPORT_AGENT]["headers"], REFUND_V1, "X")
    assert r.status_code == 403


def test_upload_indexes_and_retrieves_with_citation(api_client, api_db, actors):
    r = _upload(api_client, actors[Role.ADMIN]["headers"], REFUND_V1, "Refund Policy")
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "active" and r.json()["version"] == 1 and r.json()["chunk_count"] >= 1
    res = retrieve(api_db, "refund within 30 days for defective product")
    assert res.sufficient and res.citations[0].title == "Refund Policy"
    assert "30 days" in res.citations[0].text and res.confidence > 0


def test_no_answer_fallback_for_unrelated_query(api_client, api_db, actors):
    res = retrieve(api_db, "pizza recipe with tomato and basil")
    assert not res.sufficient and res.citations == [] and res.confidence == 0.0


def test_empty_and_whitespace_query(api_db):
    assert not retrieve(api_db, "   ").sufficient


def test_new_version_archives_old_and_changes_retrieval(api_client, api_db, actors):
    h = actors[Role.ADMIN]["headers"]
    r = _upload(api_client, h, REFUND_V2, "Refund Policy")
    assert r.status_code == 201 and r.json()["version"] == 2
    old = api_db.knowledge_documents.find_one({"title": "Refund Policy", "version": 1})
    assert old["status"] == "archived"
    assert api_db.knowledge_chunks.count_documents({"document_id": old["_id"]}) == 0
    res = retrieve(api_db, "refund within 14 days defective")
    assert {c.version for c in res.citations} == {2}


def test_identical_reupload_is_conflict(api_client, actors):
    r = _upload(api_client, actors[Role.ADMIN]["headers"], REFUND_V2, "Refund Policy")
    assert r.status_code == 409


def test_access_control_on_search_and_listing(api_client, api_db, actors):
    h = actors[Role.ADMIN]["headers"]
    assert _upload(api_client, h, WARRANTY, "Warranty", "warranty_policy", roles="admin").status_code == 201
    staff_only = api_client.post("/documents/search", json={"query": "warranty covers defects 12 months"},
                                 headers=actors[Role.CUSTOMER]["headers"])
    assert staff_only.status_code == 200 and not any(
        "Warranty" in c["title"] for c in staff_only.json()["citations"])
    admin_hit = api_client.post("/documents/search", json={"query": "warranty covers defects 12 months"}, headers=h)
    assert any(c["title"] == "Warranty" for c in admin_hit.json()["citations"])
    titles = {d["title"] for d in api_client.get("/documents", headers=actors[Role.SUPPORT_AGENT]["headers"]).json()}
    assert "Warranty" not in titles


def test_doc_type_filter(api_client, api_db):
    res = retrieve(api_db, "warranty covers defects 12 months", doc_types=["refund_policy"])
    assert all(c.doc_type == "refund_policy" for c in res.citations)


def test_validation_errors(api_client, actors):
    h = actors[Role.ADMIN]["headers"]
    bad_ext = api_client.post("/documents", data={"title": "T", "doc_type": "faq"},
                              files={"file": ("a.exe", b"MZ", "application/octet-stream")}, headers=h)
    assert bad_ext.status_code == 422
    fake_pdf = api_client.post("/documents", data={"title": "T", "doc_type": "faq"},
                               files={"file": ("a.pdf", b"not a pdf", "application/pdf")}, headers=h)
    assert fake_pdf.status_code == 422
    bad_role = _upload(api_client, h, "some text here", "T2", roles="wizard")
    assert bad_role.status_code == 422


def test_real_pdf_upload(api_client, actors):
    import fitz

    pdf = fitz.open()
    pdf.new_page().insert_text((72, 72), "Escalation policy: unresolved cases escalate after 48 hours.")
    r = api_client.post("/documents", data={"title": "Escalation", "doc_type": "escalation_policy"},
                        files={"file": ("e.pdf", pdf.tobytes(), "application/pdf")},
                        headers=actors[Role.ADMIN]["headers"])
    assert r.status_code == 201, r.text


def test_reindex_rebuild_and_delete(api_client, api_db, actors):
    h = actors[Role.ADMIN]["headers"]
    doc = api_db.knowledge_documents.find_one({"title": "Refund Policy", "version": 2})
    assert api_client.post(f"/documents/{doc['_id']}/reindex", headers=h).status_code == 200
    total = api_db.knowledge_chunks.count_documents({})
    assert api_client.post("/documents/rebuild-index", headers=h).json() == {"vectors": total}
    assert retrieve(api_db, "refund within 14 days defective").sufficient
    assert api_client.delete(f"/documents/{doc['_id']}", headers=h).status_code == 204
    assert api_db.knowledge_chunks.count_documents({"document_id": doc["_id"]}) == 0
    assert not any(c.title == "Refund Policy" for c in retrieve(api_db, "refund within 14 days defective").citations)
    assert api_client.delete(f"/documents/{doc['_id']}", headers=h).status_code == 404
