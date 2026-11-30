"""Async SQLite database layer for settings, sample templates, and message history."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from app.models import (
    DEFAULT_PERSONALITY,
    AssistantSettingsModel,
    MessageHistoryItem,
    TemplateItem,
)

logger = logging.getLogger(__name__)


DEFAULT_TEMPLATES_FILE = (
    Path(__file__).resolve().parent / "data" / "uzbek_templates_300.txt"
)


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS assistant_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    interval_minutes INTEGER NOT NULL DEFAULT 5,
    messages_per_interval INTEGER NOT NULL DEFAULT 1,
    message_mode TEXT NOT NULL DEFAULT 'templates',
    ai_provider TEXT NOT NULL DEFAULT 'gemini',
    language TEXT NOT NULL DEFAULT 'uz',
    ai_personality TEXT NOT NULL,
    auto_reply_enabled INTEGER NOT NULL DEFAULT 1,
    reply_cooldown_seconds INTEGER NOT NULL DEFAULT 45,
    max_daily_messages INTEGER NOT NULL DEFAULT 60,
    selected_group_id INTEGER NULL,
    selected_group_title TEXT NOT NULL DEFAULT '',
    group_authorized INTEGER NOT NULL DEFAULT 0,
    assistant_running INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    group_title TEXT NOT NULL,
    message_text TEXT NOT NULL,
    message_type TEXT NOT NULL,
    language TEXT NOT NULL,
    reply_to_text TEXT NULL,
    status TEXT NOT NULL DEFAULT 'sent',
    error_message TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_message_history_created_at
    ON message_history (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_message_history_group_status
    ON message_history (group_id, status, created_at DESC);
"""


class Database:
    """Manages SQLite persistence for settings, sample templates, and message history."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        """Open SQLite connection and ensure schema is initialized."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self.initialize()

    async def close(self) -> None:
        """Close the SQLite connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        return self._conn

    async def _ensure_migrations(self) -> None:
        """Add new columns to existing databases safely."""
        cursor = await self.conn.execute("PRAGMA table_info(assistant_settings)")
        columns = {row["name"] for row in await cursor.fetchall()}

        if "message_mode" not in columns:
            await self.conn.execute(
                "ALTER TABLE assistant_settings ADD COLUMN message_mode TEXT NOT NULL DEFAULT 'templates'"
            )
        if "ai_provider" not in columns:
            await self.conn.execute(
                "ALTER TABLE assistant_settings ADD COLUMN ai_provider TEXT NOT NULL DEFAULT 'gemini'"
            )

    async def initialize(self) -> None:
        """Create tables, indexes, and default settings row if missing."""
        await self.conn.executescript(SCHEMA_SQL)
        await self._ensure_migrations()

        now = datetime.now(timezone.utc).isoformat()
        await self.conn.execute(
            """
            INSERT OR IGNORE INTO assistant_settings (
                id, interval_minutes, messages_per_interval, message_mode, ai_provider,
                language, ai_personality, auto_reply_enabled, reply_cooldown_seconds,
                max_daily_messages, selected_group_id, selected_group_title,
                group_authorized, assistant_running, updated_at
            ) VALUES (1, 5, 1, 'templates', 'gemini', 'uz', ?, 1, 45, 60, NULL, '', 0, 0, ?)
            """,
            (DEFAULT_PERSONALITY, now),
        )
        await self.conn.commit()
        await self._seed_default_templates_if_empty()
        logger.info("SQLite database initialized at %s", self.db_path)

    async def _seed_default_templates_if_empty(self) -> None:
        """Load built-in Uzbek templates on first run if message_templates is empty."""
        if await self.get_template_count() > 0:
            return
        if not DEFAULT_TEMPLATES_FILE.exists():
            return
        lines = DEFAULT_TEMPLATES_FILE.read_text(encoding="utf-8").splitlines()
        added, _ = await self.add_templates(lines)
        if added:
            logger.info("Seeded %d default Uzbek sample templates.", added)

    async def get_settings(self) -> AssistantSettingsModel:
        """Fetch current assistant settings."""
        cursor = await self.conn.execute(
            "SELECT * FROM assistant_settings WHERE id = 1"
        )
        row = await cursor.fetchone()
        if row is None:
            await self.initialize()
            return await self.get_settings()

        return AssistantSettingsModel(
            interval_minutes=row["interval_minutes"],
            messages_per_interval=row["messages_per_interval"],
            message_mode=row["message_mode"],
            ai_provider=row["ai_provider"],
            language=row["language"],
            ai_personality=row["ai_personality"],
            auto_reply_enabled=bool(row["auto_reply_enabled"]),
            reply_cooldown_seconds=row["reply_cooldown_seconds"],
            max_daily_messages=row["max_daily_messages"],
            selected_group_id=row["selected_group_id"],
            selected_group_title=row["selected_group_title"],
            group_authorized=bool(row["group_authorized"]),
            assistant_running=bool(row["assistant_running"]),
        )

    async def update_settings(self, updates: dict[str, Any]) -> AssistantSettingsModel:
        """Update allowed setting fields and return refreshed model."""
        allowed_fields = {
            "interval_minutes",
            "messages_per_interval",
            "message_mode",
            "ai_provider",
            "language",
            "ai_personality",
            "auto_reply_enabled",
            "reply_cooldown_seconds",
            "max_daily_messages",
            "selected_group_id",
            "selected_group_title",
            "group_authorized",
            "assistant_running",
        }
        filtered: dict[str, Any] = {}
        for key, value in updates.items():
            if key in allowed_fields and value is not None:
                if isinstance(value, bool):
                    filtered[key] = int(value)
                else:
                    filtered[key] = value

        if not filtered:
            return await self.get_settings()

        filtered["updated_at"] = datetime.now(timezone.utc).isoformat()
        assignments = ", ".join(f"{col} = ?" for col in filtered)
        values = list(filtered.values())

        await self.conn.execute(
            f"UPDATE assistant_settings SET {assignments} WHERE id = 1",
            values,
        )
        await self.conn.commit()
        return await self.get_settings()

    async def set_selected_group(
        self, group_id: int | None, group_title: str, authorized: bool
    ) -> AssistantSettingsModel:
        """Persist selected group and explicit authorization flag."""
        now = datetime.now(timezone.utc).isoformat()
        await self.conn.execute(
            """
            UPDATE assistant_settings
            SET selected_group_id = ?,
                selected_group_title = ?,
                group_authorized = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (group_id, group_title, int(authorized), now),
        )
        await self.conn.commit()
        return await self.get_settings()

    async def set_running(self, running: bool) -> AssistantSettingsModel:
        """Set assistant running state."""
        return await self.update_settings({"assistant_running": running})

    # ------------------------------------------------------------------
    # Sample Templates CRUD (for 300+ random template messages)
    # ------------------------------------------------------------------

    async def add_templates(
        self, lines: list[str], replace_existing: bool = False
    ) -> tuple[int, int]:
        """Insert unique non-empty template lines. Returns (added_count, total_count)."""
        if replace_existing:
            await self.conn.execute("DELETE FROM message_templates")

        now = datetime.now(timezone.utc).isoformat()
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in lines:
            text = raw.strip()
            if text and text not in seen:
                seen.add(text)
                cleaned.append(text)

        before_count = await self.get_template_count()
        await self.conn.executemany(
            "INSERT OR IGNORE INTO message_templates (text, created_at) VALUES (?, ?)",
            [(t, now) for t in cleaned],
        )
        await self.conn.commit()
        after_count = await self.get_template_count()
        return max(0, after_count - before_count), after_count

    async def get_templates(self, limit: int = 500) -> list[TemplateItem]:
        """Return saved sample message templates."""
        safe_limit = max(1, min(limit, 2000))
        cursor = await self.conn.execute(
            "SELECT id, text, created_at FROM message_templates ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        )
        rows = await cursor.fetchall()
        return [
            TemplateItem(id=row["id"], text=row["text"], created_at=row["created_at"])
            for row in rows
        ]

    async def get_all_template_texts(self) -> list[str]:
        """Return all template strings for random selection."""
        cursor = await self.conn.execute("SELECT text FROM message_templates")
        rows = await cursor.fetchall()
        return [str(row["text"]) for row in rows]

    async def get_template_count(self) -> int:
        """Return total number of saved templates."""
        cursor = await self.conn.execute("SELECT COUNT(*) AS cnt FROM message_templates")
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def delete_template(self, template_id: int) -> bool:
        """Delete a single template by ID."""
        cursor = await self.conn.execute(
            "DELETE FROM message_templates WHERE id = ?", (template_id,)
        )
        await self.conn.commit()
        return (cursor.rowcount or 0) > 0

    async def clear_templates(self) -> int:
        """Delete all saved templates."""
        cursor = await self.conn.execute("DELETE FROM message_templates")
        await self.conn.commit()
        return int(cursor.rowcount or 0)

    # ------------------------------------------------------------------
    # Message History CRUD
    # ------------------------------------------------------------------

    async def record_message(
        self,
        *,
        group_id: int,
        group_title: str,
        message_text: str,
        message_type: str,
        language: str,
        status: str = "sent",
        reply_to_text: str | None = None,
        error_message: str | None = None,
    ) -> int:
        """Insert a message history record and return its row ID."""
        now = datetime.now(timezone.utc).isoformat()
        cursor = await self.conn.execute(
            """
            INSERT INTO message_history (
                group_id, group_title, message_text, message_type,
                language, reply_to_text, status, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                group_id,
                group_title,
                message_text,
                message_type,
                language,
                reply_to_text,
                status,
                error_message,
                now,
            ),
        )
        await self.conn.commit()
        return int(cursor.lastrowid or 0)

    async def get_recent_messages(
        self, limit: int = 50, group_id: int | None = None
    ) -> list[MessageHistoryItem]:
        """Return recent message history items ordered newest-first."""
        safe_limit = max(1, min(limit, 500))
        if group_id is not None:
            cursor = await self.conn.execute(
                """
                SELECT * FROM message_history
                WHERE group_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (group_id, safe_limit),
            )
        else:
            cursor = await self.conn.execute(
                """
                SELECT * FROM message_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            )
        rows = await cursor.fetchall()
        return [
            MessageHistoryItem(
                id=row["id"],
                group_id=row["group_id"],
                group_title=row["group_title"],
                message_text=row["message_text"],
                message_type=row["message_type"],
                language=row["language"],
                reply_to_text=row["reply_to_text"],
                status=row["status"],
                error_message=row["error_message"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def get_recent_sent_texts(
        self, limit: int = 50, group_id: int | None = None
    ) -> list[str]:
        """Return text of recently sent messages for deduplication."""
        safe_limit = max(1, min(limit, 200))
        if group_id is not None:
            cursor = await self.conn.execute(
                """
                SELECT message_text FROM message_history
                WHERE status = 'sent' AND group_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (group_id, safe_limit),
            )
        else:
            cursor = await self.conn.execute(
                """
                SELECT message_text FROM message_history
                WHERE status = 'sent'
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            )
        rows = await cursor.fetchall()
        return [str(row["message_text"]) for row in rows]

    async def get_today_sent_count(self) -> int:
        """Count messages successfully sent today in local calendar time."""
        cursor = await self.conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM message_history
            WHERE status = 'sent'
              AND date(created_at, 'localtime') = date('now', 'localtime')
            """
        )
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def clear_history(self) -> int:
        """Delete all message history rows and return deleted row count."""
        cursor = await self.conn.execute("DELETE FROM message_history")
        await self.conn.commit()
        return int(cursor.rowcount or 0)
