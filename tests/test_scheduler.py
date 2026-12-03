"""Tests for AssistantScheduler safety controls, daily limits, and auto-replies."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.database import Database
from app.services.scheduler_service import AssistantScheduler
from app.services.telegram_service import (
    IncomingGroupMessage,
    TelegramGroupPermissionError,
    TelegramRateLimitError,
)


class FakeAI:
    def __init__(self, configured: bool = True) -> None:
        self.is_configured = configured
        self.resolve_provider = lambda preferred: preferred if configured else None
        self.generate_scheduled_messages = AsyncMock(
            return_value=["Bugun kayfiyatlar qanday?"]
        )
        self.generate_auto_reply = AsyncMock(
            return_value="Rahmat, hammasi zo'r!"
        )


class FakeTelegram:
    def __init__(self) -> None:
        self.is_authorized = True
        self.is_connected = True
        self.account_label = "Test User (@testuser)"
        self.verify_group_access = AsyncMock(return_value=(True, "Test Group"))
        self.send_group_message = AsyncMock(return_value=None)
        self.get_group_context = lambda gid: [{"sender": "Ali", "text": "Salom!"}]
        self.fetch_recent_group_messages = AsyncMock(
            return_value=[{"sender": "Ali", "text": "Salom!"}]
        )


@pytest.mark.asyncio
async def test_scheduler_blocks_start_without_authorized_group(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        scheduler = AssistantScheduler(db=db, ai=FakeAI(), telegram=FakeTelegram())  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="authorize a target Telegram group"):
            await scheduler.start_assistant()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_scheduler_enforces_daily_limit(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.set_selected_group(999, "Test Group", authorized=True)
        await db.update_settings({"max_daily_messages": 1, "message_mode": "ai"})
        await db.set_running(True)

        fake_tg = FakeTelegram()
        fake_ai = FakeAI()
        scheduler = AssistantScheduler(db=db, ai=fake_ai, telegram=fake_tg)  # type: ignore[arg-type]

        first = await scheduler.run_scheduled_cycle(force_manual=False)
        assert first == ["Bugun kayfiyatlar qanday?"]
        assert fake_tg.send_group_message.await_count == 1

        # Second cycle should be blocked by daily limit of 1
        second = await scheduler.run_scheduled_cycle(force_manual=False)
        assert second == []
        assert "Daily message limit reached" in scheduler.last_status
        assert fake_tg.send_group_message.await_count == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_scheduler_handles_flood_wait_and_permission_errors(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.set_selected_group(999, "Test Group", authorized=True)
        await db.update_settings({"message_mode": "ai"})
        await db.set_running(True)

        fake_tg = FakeTelegram()
        fake_tg.send_group_message = AsyncMock(
            side_effect=TelegramRateLimitError(30, "FloodWait 30s")
        )
        scheduler = AssistantScheduler(db=db, ai=FakeAI(), telegram=fake_tg)  # type: ignore[arg-type]

        sent = await scheduler.run_scheduled_cycle(force_manual=False)
        assert sent == []
        assert scheduler.cooldown_until is not None
        assert "Rate-limit cooldown" in scheduler.last_status

        # Clear cooldown and simulate group write permission error
        scheduler._cooldown_until = None
        fake_tg.send_group_message = AsyncMock(
            side_effect=TelegramGroupPermissionError("ChatWriteForbidden")
        )
        await scheduler.run_scheduled_cycle(force_manual=False)
        settings = await db.get_settings()
        assert settings.assistant_running is False
        assert settings.group_authorized is False
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_auto_reply_respects_toggle(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.set_selected_group(999, "Test Group", authorized=True)
        await db.update_settings({"auto_reply_enabled": False})
        await db.set_running(True)

        fake_tg = FakeTelegram()
        fake_ai = FakeAI()
        scheduler = AssistantScheduler(db=db, ai=fake_ai, telegram=fake_tg)  # type: ignore[arg-type]

        incoming = IncomingGroupMessage(
            group_id=999,
            group_title="Test Group",
            message_id=42,
            sender_id=123,
            sender_name="Ali",
            text="Qalaysizlar?",
            is_direct_mention=True,
        )
        await scheduler.handle_incoming_message(incoming)
        assert fake_tg.send_group_message.await_count == 0

        await db.update_settings({"auto_reply_enabled": True})
        await scheduler.handle_incoming_message(incoming)
        assert fake_tg.send_group_message.await_count == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_templates_mode_works_without_ai_key(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.set_selected_group(999, "Test Group", authorized=True)
        await db.update_settings({"message_mode": "templates"})
        await db.add_templates(["Assalomu alaykum!", "Nima gaplar?"], replace_existing=True)

        fake_tg = FakeTelegram()
        fake_ai = FakeAI(configured=False)
        scheduler = AssistantScheduler(db=db, ai=fake_ai, telegram=fake_tg)  # type: ignore[arg-type]

        started = await scheduler.start_assistant()
        assert started.assistant_running is True

        sent = await scheduler.run_scheduled_cycle(force_manual=False)
        assert len(sent) == 1
        assert sent[0] in {"Assalomu alaykum!", "Nima gaplar?"}
        assert fake_tg.send_group_message.await_count == 1
        await scheduler.stop_background_loop()
    finally:
        await db.close()
