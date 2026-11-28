"""Create the CARE AI MongoDB database, collections (with validators) and indexes.

Usage (from the project root, venv active):
    python -m scripts.init_db            # create / update everything
    python -m scripts.init_db --drop     # drop the care_ai database first (asks to confirm)

Safe to re-run: existing collections get their validator refreshed and indexes
are only created if missing. Only the database named by DB_NAME is touched.
"""

from __future__ import annotations

import argparse
import sys

from backend.core.config import get_settings
from backend.database import mongodb
from backend.database.setup import initialise_database
from backend.observability.logging import configure_logging, get_logger


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--drop", action="store_true", help="drop the database first")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    logger = get_logger("init_db")

    mongodb.ping()
    db = mongodb.get_database(settings)

    if args.drop:
        answer = input(f"Type the database name '{settings.db_name}' to confirm DROP: ")
        if answer.strip() != settings.db_name:
            logger.error("drop_aborted")
            return 1
        mongodb.get_client().drop_database(settings.db_name)
        logger.warning("database_dropped", db=settings.db_name)

    summary = initialise_database(db)
    logger.info(
        "database_ready",
        db=settings.db_name,
        collections=len(summary["collections"]),
        transactions_supported=mongodb.supports_transactions(),
    )
    mongodb.close_client()
    return 0


if __name__ == "__main__":
    sys.exit(main())
