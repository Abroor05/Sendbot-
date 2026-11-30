"""Tests for the SQLite Database layer."""

from pathlib import Path

import pytest

from app.database import Database


@pytest.mark.asyncio
async def test_database_initialization_and_defaults(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        settings = await db.get_settings()
        assert settings.interval_minutes == 5
        assert settings.messages_per_interval == 1
        assert settings.message_mode == "templates"
        assert settings.ai_provider == "gemini"
        assert settings.language == "uz"
        assert settings.auto_reply_enabled is True
        assert settings.max_daily_messages == 60
        assert settings.group_authorized is False
        assert settings.assistant_running is False
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_settings_update_and_group_authorization(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        updated = await db.update_settings(
            {
                "interval_minutes": 10,
                "messages_per_interval": 2,
                "language": "ru",
                "auto_reply_enabled": False,
                "max_daily_messages": 25,
            }
        )
        assert updated.interval_minutes == 10
        assert updated.messages_per_interval == 2
        assert updated.language == "ru"
        assert updated.auto_reply_enabled is False
        assert updated.max_daily_messages == 25

        grouped = await db.set_selected_group(123456789, "Uzbek Devs", authorized=True)
        assert grouped.selected_group_id == 123456789
        assert grouped.selected_group_title == "Uzbek Devs"
        assert grouped.group_authorized is True
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_message_history_and_daily_count(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.record_message(
            group_id=100,
            group_title="Test Group",
            message_text="Assalomu alaykum, hammaga!",
            message_type="scheduled",
            language="uz",
            status="sent",
        )
        await db.record_message(
            group_id=100,
            group_title="Test Group",
            message_text="Failed attempt",
            message_type="scheduled",
            language="uz",
            status="failed",
            error_message="FloodWait",
        )

        assert await db.get_today_sent_count() == 1
        sent_texts = await db.get_recent_sent_texts(limit=10, group_id=100)
        assert sent_texts == ["Assalomu alaykum, hammaga!"]

        history = await db.get_recent_messages(limit=10)
        assert len(history) == 2
        assert history[0].status == "failed"
        assert history[1].message_text == "Assalomu alaykum, hammaga!"

        deleted = await db.clear_history()
        assert deleted == 2
        assert await db.get_today_sent_count() == 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_templates_crud(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        # Built-in 300 Uzbek templates are seeded automatically on first init
        assert await db.get_template_count() == 300

        lines = [f"Salom #{i}" for i in range(1, 301)] + ["Salom #1", "   "]
        added, total = await db.add_templates(lines, replace_existing=True)
        assert added == 300
        assert total == 300

        items = await db.get_templates(limit=10)
        assert len(items) == 10

        assert await db.delete_template(items[0].id) is True
        assert await db.get_template_count() == 299

        cleared = await db.clear_templates()
        assert cleared == 299
        assert await db.get_template_count() == 0
    finally:
        await db.close()
