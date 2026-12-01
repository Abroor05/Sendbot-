"""Tests for the Telegram Control Bot admin authorization and menu builder."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.database import Database
from app.services.control_bot_service import ControlBotService
from app.services.scheduler_service import AssistantScheduler


class FakeTelegram:
    is_authorized = True
    is_connected = True
    account_label = "Test User (@test)"
    owner_user_id = 111222333


class FakeAI:
    is_configured = True
    resolve_provider = lambda self, p: p


@pytest.mark.asyncio
async def test_control_bot_admin_authorization(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        scheduler = AssistantScheduler(db=db, ai=FakeAI(), telegram=FakeTelegram())  # type: ignore[arg-type]
        bot = ControlBotService(
            api_id=12345,
            api_hash="hash",
            bot_token="123:token",
            admin_user_id=999888777,
            db=db,
            ai=FakeAI(),  # type: ignore[arg-type]
            telegram=FakeTelegram(),  # type: ignore[arg-type]
            scheduler=scheduler,
        )
        assert bot.is_authorized_admin(999888777) is True
        assert bot.is_authorized_admin(111222333) is False
        assert bot.is_authorized_admin(None) is False

        # When admin_user_id is omitted, falls back to connected personal account owner
        bot_owner = ControlBotService(
            api_id=12345,
            api_hash="hash",
            bot_token="123:token",
            admin_user_id=None,
            db=db,
            ai=FakeAI(),  # type: ignore[arg-type]
            telegram=FakeTelegram(),  # type: ignore[arg-type]
            scheduler=scheduler,
        )
        assert bot_owner.is_authorized_admin(111222333) is True
        assert bot_owner.is_authorized_admin(555) is False
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_control_bot_builds_menu_with_300_templates(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.set_selected_group(1001, "My Group", authorized=True)
        scheduler = AssistantScheduler(db=db, ai=FakeAI(), telegram=FakeTelegram())  # type: ignore[arg-type]
        bot = ControlBotService(
            api_id=12345,
            api_hash="hash",
            bot_token="123:token",
            admin_user_id=111222333,
            db=db,
            ai=FakeAI(),  # type: ignore[arg-type]
            telegram=FakeTelegram(),  # type: ignore[arg-type]
            scheduler=scheduler,
        )

        text, buttons = await bot._build_main_menu()
        assert "My Group" in text
        assert "Random Namuna (300 ta)" in text
        assert len(buttons) == 3

        settings_text, settings_buttons = await bot._build_settings_menu()
        assert "Sozlamalar" in settings_text
        assert len(settings_buttons) == 5
    finally:
        await db.close()
