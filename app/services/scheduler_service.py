"""Scheduler and auto-reply orchestration with daily limits, templates, and rate-limit protection."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from app.database import Database
from app.models import AssistantSettingsModel
from app.services.ai_service import AIService, pick_random_templates
from app.services.telegram_service import (
    IncomingGroupMessage,
    TelegramGroupPermissionError,
    TelegramRateLimitError,
    TelegramService,
)

logger = logging.getLogger(__name__)


class AssistantScheduler:
    """Coordinates periodic group messages (random templates or AI) and contextual auto-replies."""

    def __init__(
        self,
        *,
        db: Database,
        ai: AIService,
        telegram: TelegramService,
    ) -> None:
        self.db = db
        self.ai = ai
        self.telegram = telegram

        self._loop_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._send_cycle_lock = asyncio.Lock()

        self._last_scheduled_monotonic: float = 0.0
        self._last_reply_monotonic: float = 0.0
        self._next_send_at: datetime | None = None
        self._cooldown_until: datetime | None = None
        self._last_error: str | None = None
        self._last_status: str = "Idle"

    @property
    def next_send_at(self) -> str | None:
        return self._next_send_at.isoformat() if self._next_send_at else None

    @property
    def cooldown_until(self) -> str | None:
        return self._cooldown_until.isoformat() if self._cooldown_until else None

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def last_status(self) -> str:
        return self._last_status

    def start_background_loop(self) -> None:
        """Start the background scheduler loop if not already running."""
        if self._loop_task and not self._loop_task.done():
            return
        self._stop_event.clear()
        self._loop_task = asyncio.create_task(
            self._run_loop(), name="assistant-scheduler-loop"
        )
        logger.info("Assistant background scheduler loop started.")

    async def stop_background_loop(self) -> None:
        """Stop the background scheduler loop gracefully."""
        self._stop_event.set()
        self._wake_event.set()
        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        self._loop_task = None
        self._next_send_at = None

    async def start_assistant(self) -> AssistantSettingsModel:
        """Validate prerequisites and enable the assistant."""
        settings = await self.db.get_settings()
        if not settings.selected_group_id or not settings.group_authorized:
            raise ValueError(
                "Please select and authorize a target Telegram group before starting."
            )
        if not self.telegram.is_authorized:
            raise ValueError(
                "Personal Telegram account is not connected/authorized yet."
            )

        if settings.message_mode == "templates":
            if await self.db.get_template_count() == 0:
                raise ValueError(
                    "Please add at least 1 sample message template before starting in Random Templates mode."
                )
        else:
            if self.ai.resolve_provider(settings.ai_provider) is None:
                raise ValueError(
                    "Configure GEMINI_API_KEY or OPENAI_API_KEY in .env, or switch to Random Templates mode."
                )

        ok, info = await self.telegram.verify_group_access(settings.selected_group_id)
        if not ok:
            raise ValueError(info)

        self._last_error = None
        self._last_status = "Running"
        self._last_scheduled_monotonic = (
            time.monotonic() - (settings.interval_minutes * 60) + 5
        )
        self._next_send_at = datetime.now(timezone.utc) + timedelta(seconds=5)

        updated = await self.db.set_running(True)
        self.start_background_loop()
        self._wake_event.set()
        logger.info(
            "Assistant started (%s mode) for group '%s' (%s).",
            settings.message_mode,
            settings.selected_group_title,
            settings.selected_group_id,
        )
        return updated

    async def stop_assistant(self) -> AssistantSettingsModel:
        """Disable scheduled messages and auto-replies."""
        updated = await self.db.set_running(False)
        self._next_send_at = None
        self._last_status = "Stopped"
        self._wake_event.set()
        logger.info("Assistant stopped.")
        return updated

    def notify_settings_changed(self) -> None:
        """Wake the loop so updated interval settings take effect immediately."""
        self._wake_event.set()

    async def _run_loop(self) -> None:
        """Main periodic loop checking whether a scheduled send is due."""
        while not self._stop_event.is_set():
            try:
                settings = await self.db.get_settings()
                if not settings.assistant_running:
                    self._next_send_at = None
                    self._wake_event.clear()
                    await self._wait_or_stop(timeout=3.0)
                    continue

                now_mono = time.monotonic()
                interval_seconds = max(60, settings.interval_minutes * 60)
                if self._last_scheduled_monotonic == 0.0:
                    self._last_scheduled_monotonic = now_mono

                elapsed = now_mono - self._last_scheduled_monotonic
                remaining = interval_seconds - elapsed

                if remaining <= 0:
                    await self.run_scheduled_cycle(force_manual=False)
                    self._last_scheduled_monotonic = time.monotonic()
                    self._next_send_at = datetime.now(timezone.utc) + timedelta(
                        seconds=interval_seconds
                    )
                else:
                    self._next_send_at = datetime.now(timezone.utc) + timedelta(
                        seconds=remaining
                    )
                    self._wake_event.clear()
                    await self._wait_or_stop(timeout=min(remaining, 5.0))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Unexpected error in scheduler loop: %s", exc)
                self._last_error = str(exc)
                await self._wait_or_stop(timeout=10.0)

    async def _wait_or_stop(self, timeout: float) -> None:
        try:
            await asyncio.wait_for(self._wake_event.wait(), timeout=max(0.2, timeout))
        except asyncio.TimeoutError:
            pass

    def _is_in_cooldown(self) -> bool:
        if self._cooldown_until is None:
            return False
        if datetime.now(timezone.utc) >= self._cooldown_until:
            self._cooldown_until = None
            return False
        return True

    async def run_scheduled_cycle(self, *, force_manual: bool = False) -> list[str]:
        """Pick random templates or generate AI messages and send 1 or 2 to the authorized group."""
        async with self._send_cycle_lock:
            settings = await self.db.get_settings()
            if not force_manual and not settings.assistant_running:
                return []

            if not settings.selected_group_id or not settings.group_authorized:
                self._last_status = "Waiting for authorized group"
                return []

            if not self.telegram.is_authorized:
                self._last_status = "Telegram account disconnected"
                return []

            if self._is_in_cooldown():
                self._last_status = "Paused for Telegram rate-limit cooldown"
                return []

            today_count = await self.db.get_today_sent_count()
            if today_count >= settings.max_daily_messages:
                self._last_status = (
                    f"Daily message limit reached ({today_count}/{settings.max_daily_messages})"
                )
                logger.warning(self._last_status)
                return []

            ok, reason_or_title = await self.telegram.verify_group_access(
                settings.selected_group_id
            )
            if not ok:
                self._last_error = reason_or_title
                self._last_status = "Group access denied; assistant paused"
                await self.db.set_running(False)
                return []

            remaining_quota = settings.max_daily_messages - today_count
            count_to_send = min(settings.messages_per_interval, remaining_quota)
            recent_texts = await self.db.get_recent_sent_texts(
                limit=100, group_id=settings.selected_group_id
            )

            if settings.message_mode == "templates":
                all_templates = await self.db.get_all_template_texts()
                if not all_templates:
                    self._last_error = "No sample message templates loaded."
                    self._last_status = "No templates available"
                    return []
                messages = pick_random_templates(
                    all_templates, recent_texts, count=count_to_send
                )
            else:
                if self.ai.resolve_provider(settings.ai_provider) is None:
                    self._last_error = "No AI API key configured in .env."
                    self._last_status = "AI API key missing"
                    return []
                group_context = await self.telegram.fetch_recent_group_messages(
                    settings.selected_group_id, limit=10
                )
                try:
                    messages = await self.ai.generate_scheduled_messages(
                        count=count_to_send,
                        language=settings.language,
                        personality=settings.ai_personality,
                        recent_messages=recent_texts,
                        group_title=settings.selected_group_title or reason_or_title,
                        recent_group_context=group_context,
                        provider=settings.ai_provider,
                    )
                except Exception as exc:
                    self._last_error = f"AI generation error: {exc}"
                    self._last_status = "AI generation failed"
                    return []

            sent_messages: list[str] = []
            msg_type = "manual_test" if force_manual else "scheduled"

            for idx, text in enumerate(messages):
                if idx > 0:
                    await asyncio.sleep(3.0)

                try:
                    await self.telegram.send_group_message(
                        settings.selected_group_id, text
                    )
                    await self.db.record_message(
                        group_id=settings.selected_group_id,
                        group_title=settings.selected_group_title or reason_or_title,
                        message_text=text,
                        message_type=msg_type,
                        language=settings.language,
                        status="sent",
                    )
                    sent_messages.append(text)
                    self._last_error = None
                    self._last_status = "Running"
                    logger.info(
                        "Sent %s message (%s) to '%s': %s",
                        msg_type,
                        settings.message_mode,
                        settings.selected_group_title,
                        text,
                    )
                except TelegramRateLimitError as exc:
                    self._cooldown_until = datetime.now(timezone.utc) + timedelta(
                        seconds=exc.wait_seconds + 5
                    )
                    self._last_error = str(exc)
                    self._last_status = f"Rate-limit cooldown ({exc.wait_seconds}s)"
                    await self.db.record_message(
                        group_id=settings.selected_group_id,
                        group_title=settings.selected_group_title,
                        message_text=text,
                        message_type=msg_type,
                        language=settings.language,
                        status="failed",
                        error_message=str(exc),
                    )
                    logger.warning("Rate limit encountered: %s", exc)
                    break
                except TelegramGroupPermissionError as exc:
                    self._last_error = str(exc)
                    self._last_status = "Stopped: group write permission error"
                    await self.db.record_message(
                        group_id=settings.selected_group_id,
                        group_title=settings.selected_group_title,
                        message_text=text,
                        message_type=msg_type,
                        language=settings.language,
                        status="failed",
                        error_message=str(exc),
                    )
                    await self.db.set_running(False)
                    await self.db.set_selected_group(
                        settings.selected_group_id,
                        settings.selected_group_title,
                        authorized=False,
                    )
                    logger.error("Group permission revoked; assistant stopped: %s", exc)
                    break
                except Exception as exc:
                    self._last_error = str(exc)
                    self._last_status = "Send failed"
                    await self.db.record_message(
                        group_id=settings.selected_group_id,
                        group_title=settings.selected_group_title,
                        message_text=text,
                        message_type=msg_type,
                        language=settings.language,
                        status="failed",
                        error_message=str(exc),
                    )
                    logger.exception("Failed sending message: %s", exc)

            return sent_messages

    async def handle_incoming_message(self, incoming: IncomingGroupMessage) -> None:
        """Process incoming group messages and send an AI reply when enabled & AI key exists."""
        settings = await self.db.get_settings()
        if not settings.assistant_running or not settings.auto_reply_enabled:
            return
        if not settings.group_authorized or settings.selected_group_id != incoming.group_id:
            return
        if self._is_in_cooldown():
            return
        if self.ai.resolve_provider(settings.ai_provider) is None:
            return

        now_mono = time.monotonic()
        min_cooldown = 12 if incoming.is_direct_mention else settings.reply_cooldown_seconds
        if (now_mono - self._last_reply_monotonic) < min_cooldown:
            return

        async with self._send_cycle_lock:
            settings = await self.db.get_settings()
            if not settings.assistant_running or not settings.auto_reply_enabled:
                return
            if self._is_in_cooldown():
                return

            today_count = await self.db.get_today_sent_count()
            if today_count >= settings.max_daily_messages:
                self._last_status = (
                    f"Daily message limit reached ({today_count}/{settings.max_daily_messages})"
                )
                return

            recent_sent = await self.db.get_recent_sent_texts(
                limit=30, group_id=incoming.group_id
            )
            group_context = self.telegram.get_group_context(incoming.group_id)
            if len(group_context) < 5:
                group_context = await self.telegram.fetch_recent_group_messages(
                    incoming.group_id, limit=10
                )

            try:
                reply_text = await self.ai.generate_auto_reply(
                    trigger_sender=incoming.sender_name,
                    trigger_text=incoming.text,
                    is_direct_mention=incoming.is_direct_mention,
                    language=settings.language,
                    personality=settings.ai_personality,
                    recent_group_context=group_context,
                    recent_sent_messages=recent_sent,
                    group_title=incoming.group_title,
                    provider=settings.ai_provider,
                )
            except Exception as exc:
                logger.error("Auto-reply AI error: %s", exc)
                self._last_error = f"Auto-reply AI error: {exc}"
                return

            if not reply_text:
                return

            await asyncio.sleep(1.5)

            latest_settings = await self.db.get_settings()
            if not latest_settings.assistant_running or not latest_settings.auto_reply_enabled:
                return

            try:
                await self.telegram.send_group_message(
                    incoming.group_id,
                    reply_text,
                    reply_to_msg_id=incoming.message_id,
                )
                self._last_reply_monotonic = time.monotonic()
                await self.db.record_message(
                    group_id=incoming.group_id,
                    group_title=incoming.group_title,
                    message_text=reply_text,
                    message_type="auto_reply",
                    language=latest_settings.language,
                    reply_to_text=f"{incoming.sender_name}: {incoming.text[:220]}",
                    status="sent",
                )
                self._last_error = None
                logger.info(
                    "Sent auto-reply in '%s' to %s: %s",
                    incoming.group_title,
                    incoming.sender_name,
                    reply_text,
                )
            except TelegramRateLimitError as exc:
                self._cooldown_until = datetime.now(timezone.utc) + timedelta(
                    seconds=exc.wait_seconds + 5
                )
                self._last_error = str(exc)
                logger.warning("Auto-reply hit Telegram rate limit: %s", exc)
            except TelegramGroupPermissionError as exc:
                self._last_error = str(exc)
                await self.db.set_running(False)
                await self.db.set_selected_group(
                    incoming.group_id, incoming.group_title, authorized=False
                )
                logger.error("Group write permission denied during auto-reply: %s", exc)
            except Exception as exc:
                self._last_error = str(exc)
                await self.db.record_message(
                    group_id=incoming.group_id,
                    group_title=incoming.group_title,
                    message_text=reply_text,
                    message_type="auto_reply",
                    language=latest_settings.language,
                    reply_to_text=f"{incoming.sender_name}: {incoming.text[:220]}",
                    status="failed",
                    error_message=str(exc),
                )
                logger.exception("Auto-reply send failed: %s", exc)
