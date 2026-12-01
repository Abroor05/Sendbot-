"""Application configuration loaded securely from environment variables."""

from functools import lru_cache
from pathlib import Path
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Typed application settings loaded from `.env` and environment variables."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram API settings
    telegram_api_id: int | None = Field(default=None, alias="TELEGRAM_API_ID")
    telegram_api_hash: str = Field(default="", alias="TELEGRAM_API_HASH")
    telegram_phone: str = Field(default="", alias="TELEGRAM_PHONE")
    telegram_session_name: str = Field(
        default="personal_assistant", alias="TELEGRAM_SESSION_NAME"
    )
    telegram_session_string: str = Field(default="", alias="TELEGRAM_SESSION_STRING")

    # Telegram Control Bot settings (controls your personal account via @BotFather bot)
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    bot_admin_user_id: int | None = Field(default=None, alias="BOT_ADMIN_USER_ID")

    # Google Gemini API settings
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")

    # OpenAI API settings
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")

    # Web dashboard settings
    web_host: str = Field(default="127.0.0.1", alias="WEB_HOST")
    web_port: int = Field(default=8000, alias="WEB_PORT")

    # Storage & logging
    database_path: Path = Field(default=Path("data/assistant.db"), alias="DATABASE_PATH")
    session_dir: Path = Field(default=Path("sessions"), alias="SESSION_DIR")
    log_dir: Path = Field(default=Path("logs"), alias="LOG_DIR")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @field_validator("telegram_api_id", "bot_admin_user_id", mode="before")
    @classmethod
    def _empty_int_to_none(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value

    def resolve_path(self, path: Path) -> Path:
        """Resolve relative paths against the project root directory."""
        if path.is_absolute():
            return path
        return BASE_DIR / path

    @property
    def resolved_database_path(self) -> Path:
        return self.resolve_path(self.database_path)

    @property
    def resolved_session_dir(self) -> Path:
        return self.resolve_path(self.session_dir)

    @property
    def resolved_log_dir(self) -> Path:
        return self.resolve_path(self.log_dir)

    @property
    def session_file_prefix(self) -> Path:
        safe_name = "".join(
            ch for ch in self.telegram_session_name if ch.isalnum() or ch in ("-", "_")
        ) or "personal_assistant"
        return self.resolved_session_dir / safe_name

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_api_id and self.telegram_api_hash.strip())

    @property
    def bot_configured(self) -> bool:
        return bool(self.telegram_configured and self.telegram_bot_token.strip())

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key.strip())

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.strip())

    def ensure_directories(self) -> None:
        """Create required runtime directories if they do not exist."""
        self.resolved_database_path.parent.mkdir(parents=True, exist_ok=True)
        self.resolved_session_dir.mkdir(parents=True, exist_ok=True)
        self.resolved_log_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
