"""Pydantic domain and API models."""

from typing import Literal
from pydantic import BaseModel, Field


LanguageCode = Literal["uz", "ru", "en"]
MessageType = Literal["scheduled", "auto_reply", "manual_test"]
MessageMode = Literal["templates", "ai"]
AIProvider = Literal["gemini", "openai"]

DEFAULT_PERSONALITY = (
    "Friendly, polite, warm, and sociable young person. "
    "Speaks naturally like a real group member—never robotic, formal, or repetitive. "
    "Uses casual greetings, light humor, occasional emojis (not every message), "
    "and engaging everyday questions."
)


class AssistantSettingsModel(BaseModel):
    """Runtime settings persisted in SQLite."""

    interval_minutes: int = Field(default=5, ge=1, le=1440)
    messages_per_interval: int = Field(default=1, ge=1, le=2)
    message_mode: MessageMode = "templates"
    ai_provider: AIProvider = "gemini"
    language: LanguageCode = "uz"
    ai_personality: str = Field(default=DEFAULT_PERSONALITY, min_length=5, max_length=1000)
    auto_reply_enabled: bool = True
    reply_cooldown_seconds: int = Field(default=45, ge=10, le=3600)
    max_daily_messages: int = Field(default=60, ge=1, le=500)
    selected_group_id: int | None = None
    selected_group_title: str = ""
    group_authorized: bool = False
    assistant_running: bool = False


class SettingsUpdateRequest(BaseModel):
    """Payload for updating assistant configuration from the dashboard."""

    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    messages_per_interval: int | None = Field(default=None, ge=1, le=2)
    message_mode: MessageMode | None = None
    ai_provider: AIProvider | None = None
    language: LanguageCode | None = None
    ai_personality: str | None = Field(default=None, min_length=5, max_length=1000)
    auto_reply_enabled: bool | None = None
    reply_cooldown_seconds: int | None = Field(default=None, ge=10, le=3600)
    max_daily_messages: int | None = Field(default=None, ge=1, le=500)


class GroupSelectionRequest(BaseModel):
    """Explicit group selection and authorization request."""

    group_id: int
    group_title: str = Field(min_length=1, max_length=255)
    authorize: bool = True


class TelegramGroupInfo(BaseModel):
    """Represents a Telegram group/supergroup available to the personal account."""

    id: int
    title: str
    username: str | None = None
    participants_count: int | None = None
    is_megagroup: bool = False


class MessageHistoryItem(BaseModel):
    """Single sent or attempted message record."""

    id: int
    group_id: int
    group_title: str
    message_text: str
    message_type: str
    language: str
    reply_to_text: str | None = None
    status: str
    error_message: str | None = None
    created_at: str


class TemplateItem(BaseModel):
    """Single saved sample message template."""

    id: int
    text: str
    created_at: str


class TemplatesBulkRequest(BaseModel):
    """Bulk import of sample messages (one per line)."""

    raw_text: str = Field(min_length=1, max_length=250_000)
    replace_existing: bool = False


class TelegramAuthStartRequest(BaseModel):
    """Start phone code request for Telegram login."""

    phone: str = Field(min_length=5, max_length=32)


class TelegramAuthVerifyRequest(BaseModel):
    """Verify Telegram login code and optional 2FA password."""

    phone: str = Field(min_length=5, max_length=32)
    code: str = Field(min_length=3, max_length=12)
    password: str | None = None


class PreviewMessageRequest(BaseModel):
    """Request to preview a generated or template message without sending it."""

    message_mode: MessageMode | None = None
    ai_provider: AIProvider | None = None
    language: LanguageCode | None = None
    ai_personality: str | None = None
