"""Seed demo data: fake users, policy documents and a few grievances (idempotent).

  python -m scripts.seed_demo

Demo accounts all use the password printed at the end. Do not use this on a real deployment.
"""

from __future__ import annotations

from pathlib import Path

from backend.core.config import get_settings
from backend.database.mongodb import get_database
from backend.database.setup import initialise_database
from backend.models.document import DocType
from backend.models.grievance import GrievanceCreate
from backend.models.user import CreateStaffRequest, Role
from backend.services import auth_service, document_service
from backend.services import grievance_service as gs

PASSWORD = "Demo12345"
USERS = [
    ("admin@care.demo", "Alice Admin", Role.ADMIN),
    ("agent1@care.demo", "Sam Support", Role.SUPPORT_AGENT),
    ("agent2@care.demo", "Priya Support", Role.SUPPORT_AGENT),
    ("customer1@care.demo", "Carl Customer", Role.CUSTOMER),
    ("customer2@care.demo", "Dana Customer", Role.CUSTOMER),
    ("customer3@care.demo", "Eli Customer", Role.CUSTOMER),
]
CORPUS = Path(__file__).resolve().parent.parent / "tests" / "agent_evaluation" / "corpus"
DOC_TYPES = {
    "refund_policy": DocType.REFUND_POLICY, "warranty_policy": DocType.WARRANTY_POLICY,
    "replacement_policy": DocType.REPLACEMENT_POLICY, "delivery_sla": DocType.SLA,
    "billing_faq": DocType.FAQ, "escalation_policy": DocType.ESCALATION_POLICY,
}
GRIEVANCES = [
    ("customer1@care.demo", "product_defect", "Phone stopped charging after two weeks",
     "I bought a phone two weeks ago and it stopped charging. I would like a refund.", "ORD-2001"),
    ("customer1@care.demo", "delivery", "Order arrived twelve days late",
     "My order took twelve days instead of the promised seven. I want compensation.", "ORD-2002"),
    ("customer2@care.demo", "billing", "Charged twice for one order",
     "I was charged twice for the same order and need the duplicate refunded.", "ORD-2003"),
    ("customer2@care.demo", "product_defect", "Battery overheated and burned my hand",
     "My phone battery overheated while charging and burned my hand. There was smoke.", "ORD-2004"),
    ("customer3@care.demo", "service_quality", "Support agent was rude",
     "The agent I spoke to yesterday was dismissive and rude when I asked about my account.", None),
]


def main() -> None:
    settings = get_settings()
    db = get_database()
    initialise_database(db)
    system = {"_id": None, "role": "system"}

    accounts: dict[str, dict] = {}
    for email, name, role in USERS:
        existing = db.users.find_one({"email": email})
        accounts[email] = existing or auth_service.create_user_as_admin(
            db, system, CreateStaffRequest(email=email, password=PASSWORD, full_name=name, role=role))
    admin = accounts["admin@care.demo"]

    for path in sorted(CORPUS.glob("*.txt")):
        title = path.read_text(encoding="utf-8").splitlines()[0].strip()
        if db.knowledge_documents.find_one({"title": title}):
            continue  # per-document check keeps a partly seeded database repairable
        document_service.upload_document(
            db, admin, path.name, path.read_bytes(), title,
            DOC_TYPES.get(path.stem, DocType.OTHER), [r.value for r in Role], settings)
        print("Uploaded", title)

    if db.grievances.count_documents({}) == 0:
        for email, category, subject, description, order in GRIEVANCES:
            g = gs.create_grievance(db, accounts[email], GrievanceCreate(
                category=category, subject=subject, description=description, order_reference=order))
            print("Created", g["ticket_id"], subject)

    print(f"\nDemo accounts (password: {PASSWORD})")
    for email, _name, role in USERS:
        print(f"  {role.value:14s} {email}")


if __name__ == "__main__":
    main()
