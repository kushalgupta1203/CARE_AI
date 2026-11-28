"""Grievance lifecycle API tests."""

import re

import pytest

from backend.models.user import Role

GRIEVANCE = {
    "category": "refund",
    "subject": "Refund not received",
    "description": "I returned my order two weeks ago and have not received the refund.",
}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture(scope="module")
def actors(make_user):
    return {
        "alice": make_user(Role.CUSTOMER),
        "bob": make_user(Role.CUSTOMER),
        "agent": make_user(Role.SUPPORT_AGENT),
        "admin": make_user(Role.ADMIN),
    }


def _submit(client, actor, **overrides):
    r = client.post("/grievances", json={**GRIEVANCE, **overrides}, headers=actor["headers"])
    assert r.status_code == 201, r.text
    return r.json()


def test_ticket_id_format_and_initial_state(api_client, actors):
    g = _submit(api_client, actors["alice"])
    assert re.fullmatch(r"CARE-\d{8}-[A-Z0-9]{6}", g["ticket_id"])
    assert g["status"] == "submitted" and g["priority"] == "medium"
    assert g["status_history"][0]["status"] == "submitted"
    assert g["sla_due_at"] is not None


def test_only_customers_submit(api_client, actors):
    r = api_client.post("/grievances", json=GRIEVANCE, headers=actors["agent"]["headers"])
    assert r.status_code == 403


def test_customer_isolation(api_client, actors):
    g = _submit(api_client, actors["alice"])
    assert api_client.get(f"/grievances/{g['ticket_id']}", headers=actors["bob"]["headers"]).status_code == 404
    mine = api_client.get("/grievances", headers=actors["bob"]["headers"]).json()
    assert g["ticket_id"] not in {x["ticket_id"] for x in mine}
    assert api_client.get(f"/grievances/{g['ticket_id']}", headers=actors["agent"]["headers"]).status_code == 200


def test_staff_filters(api_client, actors):
    _submit(api_client, actors["alice"], category="billing")
    r = api_client.get("/grievances?category=billing", headers=actors["agent"]["headers"])
    assert r.status_code == 200 and r.json() and all(x["category"] == "billing" for x in r.json())


def test_internal_notes_hidden_from_customer(api_client, actors):
    g = _submit(api_client, actors["alice"])
    t = g["ticket_id"]
    denied = api_client.post(
        f"/grievances/{t}/messages",
        json={"body": "sneaky", "message_type": "internal_note"},
        headers=actors["alice"]["headers"],
    )
    assert denied.status_code == 403
    api_client.post(
        f"/grievances/{t}/messages",
        json={"body": "SECRET staff note", "message_type": "internal_note"},
        headers=actors["agent"]["headers"],
    )
    api_client.post(
        f"/grievances/{t}/messages", json={"body": "Hello customer"}, headers=actors["agent"]["headers"]
    )
    cust = api_client.get(f"/grievances/{t}/messages", headers=actors["alice"]["headers"]).json()
    assert [m["body"] for m in cust] == ["Hello customer"]
    cust_tl = api_client.get(f"/grievances/{t}/timeline", headers=actors["alice"]["headers"]).json()
    assert "SECRET" not in str(cust_tl)
    staff = api_client.get(f"/grievances/{t}/messages", headers=actors["agent"]["headers"]).json()
    assert len(staff) == 2


def test_assignment_admin_only_and_validates_assignee(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    body = {"assignee_id": str(actors["agent"]["user"]["_id"])}
    assert api_client.post(f"/grievances/{t}/assign", json=body, headers=actors["agent"]["headers"]).status_code == 403
    bad = {"assignee_id": str(actors["bob"]["user"]["_id"])}
    assert api_client.post(f"/grievances/{t}/assign", json=bad, headers=actors["admin"]["headers"]).status_code == 422
    r = api_client.post(f"/grievances/{t}/assign", json=body, headers=actors["admin"]["headers"])
    assert r.status_code == 200
    assert r.json()["assigned_to"] == body["assignee_id"] and r.json()["status"] == "under_review"


def test_invalid_transition_rejected_and_history_kept(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    h = actors["agent"]["headers"]
    bad = api_client.patch(f"/grievances/{t}/status", json={"status": "closed"}, headers=h)
    assert bad.status_code == 422
    ok = api_client.patch(f"/grievances/{t}/status", json={"status": "under_review", "reason": "taking"}, headers=h)
    assert ok.status_code == 200
    assert [x["status"] for x in ok.json()["status_history"]] == ["submitted", "under_review"]


def test_customer_reply_returns_case_to_review(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    h = actors["agent"]["headers"]
    api_client.patch(f"/grievances/{t}/status", json={"status": "under_review"}, headers=h)
    api_client.patch(f"/grievances/{t}/status", json={"status": "awaiting_customer"}, headers=h)
    r = api_client.post(f"/grievances/{t}/messages", json={"body": "Here is my order id 123"}, headers=actors["alice"]["headers"])
    assert r.status_code == 201
    assert api_client.get(f"/grievances/{t}", headers=h).json()["status"] == "under_review"


def test_priority_updates_sla(api_client, actors):
    g = _submit(api_client, actors["alice"])
    r = api_client.patch(
        f"/grievances/{g['ticket_id']}/priority",
        json={"priority": "critical", "severity": "major"},
        headers=actors["agent"]["headers"],
    )
    assert r.status_code == 200 and r.json()["priority"] == "critical"
    assert r.json()["sla_due_at"] != g["sla_due_at"]


def test_resolution_proposal_approval_flow(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    h = actors["agent"]["headers"]
    prop = {"action": "refund", "summary": "Refund order", "refund_amount": 40}
    r = api_client.post(f"/grievances/{t}/resolution/propose", json=prop, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"
    assert r.json()["actual_resolution"] is None  # a proposal is not an executed action
    cust = api_client.get(f"/grievances/{t}", headers=actors["alice"]["headers"]).json()
    assert cust["proposed_resolution"] is None  # customers never see unapproved proposals
    done = api_client.post(f"/grievances/{t}/resolution/decision", json={"approve": True}, headers=h)
    assert done.status_code == 200 and done.json()["status"] == "resolved"
    assert done.json()["actual_resolution"]["refund_amount"] == 40


def test_refund_above_limit_needs_admin(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    prop = {"action": "refund", "summary": "Big refund", "refund_amount": 5000}
    api_client.post(f"/grievances/{t}/resolution/propose", json=prop, headers=actors["agent"]["headers"])
    decision = {"approve": True}
    assert api_client.post(f"/grievances/{t}/resolution/decision", json=decision, headers=actors["agent"]["headers"]).status_code == 403
    assert api_client.post(f"/grievances/{t}/resolution/decision", json=decision, headers=actors["admin"]["headers"]).status_code == 200


def test_rejected_proposal_returns_to_review(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    h = actors["agent"]["headers"]
    api_client.post(f"/grievances/{t}/resolution/propose", json={"action": "replace", "summary": "x"}, headers=h)
    r = api_client.post(f"/grievances/{t}/resolution/decision", json={"approve": False, "comment": "no"}, headers=h)
    assert r.json()["status"] == "under_review" and r.json()["proposed_resolution"] is None


def test_customer_cannot_decide(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    r = api_client.post(f"/grievances/{t}/resolution/decision", json={"approve": True}, headers=actors["alice"]["headers"])
    assert r.status_code == 403


def test_reopen_feedback_and_limits(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    a, s = actors["alice"]["headers"], actors["agent"]["headers"]
    assert api_client.post(f"/grievances/{t}/reopen", json={"reason": "not fixed"}, headers=a).status_code == 422
    assert api_client.post(f"/grievances/{t}/feedback", json={"rating": 5}, headers=a).status_code == 422
    api_client.post(f"/grievances/{t}/resolution/manual", json={"action": "info", "summary": "Done"}, headers=s)
    assert api_client.post(f"/grievances/{t}/feedback", json={"rating": 4, "comment": "ok"}, headers=a).status_code == 201
    assert api_client.post(f"/grievances/{t}/feedback", json={"rating": 5}, headers=a).status_code == 409
    assert api_client.post(f"/grievances/{t}/messages", json={"body": "hello?"}, headers=a).status_code == 422
    r = api_client.post(f"/grievances/{t}/reopen", json={"reason": "not fixed"}, headers=a)
    assert r.status_code == 200 and r.json()["status"] == "reopened" and r.json()["reopen_count"] == 1


def test_other_customer_cannot_reopen_or_review(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    r = api_client.post(f"/grievances/{t}/feedback", json={"rating": 3}, headers=actors["bob"]["headers"])
    assert r.status_code == 404


def test_attachment_upload_validation_and_download(api_client, actors):
    t = _submit(api_client, actors["alice"])["ticket_id"]
    a = actors["alice"]["headers"]
    ok = api_client.post(f"/grievances/{t}/attachments", files={"file": ("../../evil name.png", PNG, "image/png")}, headers=a)
    assert ok.status_code == 201 and ok.json()["filename"] == "evil name.png"
    fake = api_client.post(f"/grievances/{t}/attachments", files={"file": ("x.png", b"not a png", "image/png")}, headers=a)
    assert fake.status_code == 422
    exe = api_client.post(f"/grievances/{t}/attachments", files={"file": ("run.exe", b"MZ", "application/octet-stream")}, headers=a)
    assert exe.status_code == 422
    dl = api_client.get(f"/grievances/{t}/attachments/{ok.json()['id']}", headers=a)
    assert dl.status_code == 200 and dl.content == PNG
    assert api_client.get(f"/grievances/{t}/attachments/{ok.json()['id']}", headers=actors["bob"]["headers"]).status_code == 404


def test_staff_can_view_customer_history(api_client, actors):
    cid = str(actors["alice"]["user"]["_id"])
    r = api_client.get(f"/customers/{cid}/grievances", headers=actors["agent"]["headers"])
    assert r.status_code == 200 and len(r.json()) >= 3
    assert api_client.get(f"/customers/{cid}/grievances", headers=actors["bob"]["headers"]).status_code == 403
