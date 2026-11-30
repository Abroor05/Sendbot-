"""Standalone SQLite database initialization script."""

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings
from app.database import Database


async def main() -> None:
    settings = get_settings()
    settings.ensure_directories()
    db = Database(settings.resolved_database_path)
    await db.connect()
    current = await db.get_settings()
    await db.close()
    print(f"Database initialized at: {settings.resolved_database_path}")
    print(f"Default language: {current.language}, interval: {current.interval_minutes} min")


if __name__ == "__main__":
    asyncio.run(main())
