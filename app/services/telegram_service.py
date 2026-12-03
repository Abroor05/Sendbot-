"""Telethon personal account client wrapper with strict authorization and rate-limit safety."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import (
    ChannelPrivateError,
    ChatWriteForbiddenError,
    FloodWaitError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
    SlowModeWaitError,
    UserBannedInChannelError,
)
from telethon.tl.types import Channel, Chat, User

from app.models import TelegramGroupInfo

logger = logging.getLogger(__name__)


class TelegramRateLimitError(Exception):
    """Raised when Telegram asks the client to wait before sending again."""

    def __init__(self, wait_seconds: int, reason: str) -> None:
        self.wait_seconds = wait_seconds
        super().__init__(reason)


class TelegramGroupPermissionError(Exception):
    """Raised when the personal account is not allowed to post in the target group."""


@dataclass
class IncomingGroupMessage:
    """Normalized incoming group message passed to the auto-reply pipeline."""

    group_id: int
    group_title: str
    message_id: int
    sender_id: int
    sender_name: str
    text: str
    is_direct_mention: bool


IncomingCallback = Callable[[IncomingGroupMessage], Awaitable[None]]


class TelegramService:
    """Manages the Telethon personal user session, group checks, and safe messaging."""

    def __init__(
        self,
        *,
        api_id: int | None,
        api_hash: str,
        session_prefix: Path,
        session_string: str = "",
    ) -> None:
        self.api_id = api_id
        self.api_hash = api_hash.strip()
        self.session_prefix = session_prefix
        self.session_string = session_string.strip()
        self.client: TelegramClient | None = None
        self._me: User | None = None
        self._pending_phone: str | None = None
        self._pending_phone_code_hash: str | None = None
        self._group_contexts: dict[int, deque[dict[str, str]]] = defaultdict(
            lambda: deque(maxlen=15)
        )
        self._incoming_callback: IncomingCallback | None = None
        self._handler_registered = False
        self._send_lock = asyncio.Lock()

    @property
    def is_configured(self) -> bool:
        return bool(self.api_id and self.api_hash)

    @property
    def is_connected(self) -> bool:
        return bool(self.client and self.client.is_connected())

    @property
    def is_authorized(self) -> bool:
        return self._me is not None

    @property
    def owner_user_id(self) -> int | None:
        return int(self._me.id) if self._me else None

    @property
    def account_label(self) -> str:
        if not self._me:
            return ""
        full_name = " ".join(
            part for part in (self._me.first_name, self._me.last_name) if part
        ).strip()
        if self._me.username:
            return f"{full_name} (@{self._me.username})".strip()
        return full_name or f"User #{self._me.id}"

    def set_incoming_callback(self, callback: IncomingCallback) -> None:
        self._incoming_callback = callback

    def get_group_context(self, group_id: int) -> list[dict[str, str]]:
        return list(self._group_contexts.get(group_id, ()))

    async def fetch_recent_group_messages(
        self, group_id: int, limit: int = 10
    ) -> list[dict[str, str]]:
        """Fetch the latest real text messages directly from the Telegram group."""
        if not self.client or not self.is_authorized:
            return self.get_group_context(group_id)[-limit:]

        try:
            entity = await self.client.get_entity(group_id)
            raw_messages = await self.client.get_messages(entity, limit=max(25, limit * 3))
        except Exception as exc:
            logger.warning("Could not fetch recent messages for group %s: %s", group_id, exc)
            return self.get_group_context(group_id)[-limit:]

        collected: list[dict[str, str]] = []
        for msg in raw_messages:
            if getattr(msg, "action", None) is not None:
                continue
            text = (getattr(msg, "raw_text", None) or "").strip()
            if not text:
                continue

            sender_name = "Member"
            try:
                sender = await msg.get_sender()
                if isinstance(sender, User):
                    if sender.bot:
                        continue
                    sender_name = (
                        " ".join(p for p in (sender.first_name, sender.last_name) if p).strip()
                        or sender.username
                        or "Member"
                    )
            except Exception:
                pass

            collected.append({"sender": sender_name, "text": text[:500]})
            if len(collected) >= limit:
                break

        # Return in chronological order (oldest -> newest)
        collected.reverse()
        if collected:
            self._group_contexts[group_id].clear()
            self._group_contexts[group_id].extend(collected)
        return collected

    async def connect(self) -> None:
        """Connect Telethon client without prompting stdin."""
        if not self.is_configured:
            logger.warning(
                "Telegram API credentials not set (TELEGRAM_API_ID / TELEGRAM_API_HASH). "
                "Telegram client stays disconnected."
            )
            return

        assert self.api_id is not None
        self.session_prefix.parent.mkdir(parents=True, exist_ok=True)

        if self.client is None:
            session_obj: str | StringSession = (
                StringSession(self.session_string)
                if self.session_string
                else str(self.session_prefix)
            )
            self.client = TelegramClient(
                session_obj,
                self.api_id,
                self.api_hash,
            )

        if not self.client.is_connected():
            await self.client.connect()

        self._register_event_handlers()

        if await self.client.is_user_authorized():
            me = await self.client.get_me()
            if isinstance(me, User):
                if me.bot:
                    await self.disconnect()
                    raise RuntimeError(
                        "Bot sessions are not permitted. Connect a personal Telegram account."
                    )
                self._me = me
                logger.info("Connected to personal Telegram account: %s", self.account_label)
        else:
            self._me = None
            logger.info(
                "Telegram client connected, awaiting personal account login "
                "(run scripts/telegram_login.py or log in via dashboard)."
            )

    async def disconnect(self) -> None:
        """Cleanly disconnect the Telethon client."""
        if self.client and self.client.is_connected():
            await self.client.disconnect()
        self._me = None

    def _register_event_handlers(self) -> None:
        if self.client is None or self._handler_registered:
            return

        @self.client.on(events.NewMessage(incoming=True))
        async def _on_new_message(event: events.NewMessage.Event) -> None:
            await self._handle_incoming_event(event)

        self._handler_registered = True

    async def _handle_incoming_event(self, event: events.NewMessage.Event) -> None:
        """Filter incoming group messages, buffer context, and invoke callback."""
        if not self._me or not event.is_group:
            return
        if event.out or event.message.action is not None:
            return

        text = (event.raw_text or "").strip()
        if not text:
            return

        sender = await event.get_sender()
        if isinstance(sender, User) and sender.bot:
            return

        if isinstance(sender, User):
            sender_name = (
                " ".join(p for p in (sender.first_name, sender.last_name) if p).strip()
                or sender.username
                or "Member"
            )
            sender_id = sender.id
        else:
            sender_name = "Member"
            sender_id = int(event.sender_id or 0)

        if sender_id == self._me.id:
            return

        chat = await event.get_chat()
        group_title = getattr(chat, "title", None) or f"Group {event.chat_id}"
        group_id = int(event.chat_id)

        self._group_contexts[group_id].append(
            {"sender": sender_name, "text": text[:500]}
        )

        is_direct = bool(event.mentioned)
        if not is_direct and event.is_reply:
            try:
                replied = await event.get_reply_message()
                if replied and replied.sender_id == self._me.id:
                    is_direct = True
            except Exception:
                pass

        if self._incoming_callback is not None:
            incoming = IncomingGroupMessage(
                group_id=group_id,
                group_title=group_title,
                message_id=event.message.id,
                sender_id=sender_id,
                sender_name=sender_name,
                text=text,
                is_direct_mention=is_direct,
            )
            await self._incoming_callback(incoming)

    async def send_login_code(self, phone: str) -> str:
        """Request a Telegram login verification code for the given phone number."""
        if not self.is_configured:
            raise RuntimeError("Configure TELEGRAM_API_ID and TELEGRAM_API_HASH in .env first.")
        await self.connect()
        assert self.client is not None
        cleaned_phone = phone.strip()
        sent = await self.client.send_code_request(cleaned_phone)
        self._pending_phone = cleaned_phone
        self._pending_phone_code_hash = sent.phone_code_hash
        return "Verification code sent to your Telegram app or SMS."

    async def verify_login_code(
        self, phone: str, code: str, password: str | None = None
    ) -> str:
        """Complete personal account sign-in using code and optional 2FA password."""
        if not self.client:
            raise RuntimeError("Telegram client is not initialized.")

        target_phone = phone.strip() or (self._pending_phone or "")
        if not target_phone or not self._pending_phone_code_hash:
            raise RuntimeError("Request a verification code before verifying.")

        try:
            await self.client.sign_in(
                phone=target_phone,
                code=code.strip(),
                phone_code_hash=self._pending_phone_code_hash,
            )
        except SessionPasswordNeededError:
            if not password:
                raise RuntimeError("TWO_FACTOR_REQUIRED")
            await self.client.sign_in(password=password)
        except PhoneCodeInvalidError as exc:
            raise RuntimeError("Invalid verification code.") from exc

        me = await self.client.get_me()
        if not isinstance(me, User) or me.bot:
            await self.disconnect()
            raise RuntimeError("Only personal Telegram accounts are supported.")

        self._me = me
        self._pending_phone = None
        self._pending_phone_code_hash = None
        logger.info("Authenticated Telegram personal account: %s", self.account_label)
        return self.account_label

    async def list_groups(self) -> list[TelegramGroupInfo]:
        """List groups and supergroups the personal account is a member of."""
        if not self.client or not self.is_authorized:
            return []

        groups: list[TelegramGroupInfo] = []
        async for dialog in self.client.iter_dialogs():
            entity = dialog.entity
            is_basic_group = isinstance(entity, Chat) and not getattr(entity, "deactivated", False)
            is_supergroup = isinstance(entity, Channel) and bool(getattr(entity, "megagroup", False))
            if not (is_basic_group or is_supergroup):
                continue

            groups.append(
                TelegramGroupInfo(
                    id=int(dialog.id),
                    title=dialog.name or f"Group {dialog.id}",
                    username=getattr(entity, "username", None),
                    participants_count=getattr(entity, "participants_count", None),
                    is_megagroup=is_supergroup,
                )
            )
        groups.sort(key=lambda g: g.title.lower())
        return groups

    async def verify_group_access(self, group_id: int) -> tuple[bool, str]:
        """Ensure the selected entity is a group/supergroup and the user can post there."""
        if not self.client or not self.is_authorized:
            return False, "Telegram account is not connected or authorized."

        try:
            entity = await self.client.get_entity(group_id)
        except Exception as exc:
            return False, f"Cannot access group {group_id}: {exc}"

        is_basic_group = isinstance(entity, Chat)
        is_supergroup = isinstance(entity, Channel) and bool(getattr(entity, "megagroup", False))
        if not (is_basic_group or is_supergroup):
            return False, "Selected chat is not a Telegram group or supergroup."

        if getattr(entity, "left", False) or getattr(entity, "kicked", False):
            return False, "Your account is no longer a member of this group."

        banned_rights = getattr(entity, "default_banned_rights", None)
        admin_rights = getattr(entity, "admin_rights", None)
        if banned_rights and getattr(banned_rights, "send_messages", False) and not admin_rights:
            return False, "Sending messages is currently restricted in this group."

        title = getattr(entity, "title", None) or str(group_id)
        return True, title

    async def send_group_message(
        self,
        group_id: int,
        text: str,
        reply_to_msg_id: int | None = None,
    ) -> None:
        """Send a message to an authorized group from the personal account with typing delay."""
        if not self.client or not self.is_authorized:
            raise RuntimeError("Telegram personal account is not authorized.")

        async with self._send_lock:
            try:
                entity = await self.client.get_entity(group_id)
                typing_seconds = min(3.2, max(1.0, len(text) * 0.035))
                async with self.client.action(entity, "typing"):
                    await asyncio.sleep(typing_seconds)

                await self.client.send_message(
                    entity,
                    text,
                    reply_to=reply_to_msg_id,
                )
                self._group_contexts[group_id].append(
                    {"sender": self._me.first_name if self._me else "Me", "text": text[:500]}
                )
            except FloodWaitError as exc:
                raise TelegramRateLimitError(
                    int(exc.seconds),
                    f"Telegram FloodWait: must pause for {exc.seconds}s.",
                ) from exc
            except SlowModeWaitError as exc:
                raise TelegramRateLimitError(
                    int(exc.seconds),
                    f"Group slow mode active: must wait {exc.seconds}s.",
                ) from exc
            except (ChatWriteForbiddenError, UserBannedInChannelError, ChannelPrivateError) as exc:
                raise TelegramGroupPermissionError(
                    f"Group write permission denied: {exc}"
                ) from exc
