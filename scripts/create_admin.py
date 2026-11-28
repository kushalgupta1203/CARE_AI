"""Create the first admin account (public registration only creates customers).

Usage:
    python -m scripts.create_admin --email admin@example.com --name "Admin"
The password is read from a hidden prompt, never from the command line.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from pydantic import ValidationError

from backend.core.exceptions import ConflictError
from backend.database import mongodb
from backend.models.user import CreateStaffRequest, Role
from backend.observability.logging import configure_logging
from backend.services import auth_service


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an admin user")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Confirm password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1

    try:
        req = CreateStaffRequest(
            email=args.email, password=password, full_name=args.name, role=Role.ADMIN
        )
    except ValidationError as exc:
        print(f"Invalid input: {exc.errors()[0]['msg']}", file=sys.stderr)
        return 1

    configure_logging()
    mongodb.ping()
    db = mongodb.get_database()
    system_actor = {"_id": None, "role": "system"}
    try:
        user = auth_service.create_user_as_admin(db, system_actor, req)
    except ConflictError:
        print("That email is already registered.", file=sys.stderr)
        return 1
    print(f"Admin created: {user['email']} ({user['_id']})")
    mongodb.close_client()
    return 0


if __name__ == "__main__":
    sys.exit(main())
