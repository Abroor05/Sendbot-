"""Structured logging configuration with secret redaction."""

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path


class SecretRedactingFilter(logging.Filter):
    """Mask accidental API key or token substrings in log messages."""

    _PATTERNS = (
        re.compile(r"(sk-[A-Za-z0-9_-]{12,})"),
        re.compile(r"(api_hash=)[^\s,;]+", re.IGNORECASE),
        re.compile(r"(api_key=)[^\s,;]+", re.IGNORECASE),
    )

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        redacted = msg
        for pattern in self._PATTERNS:
            if pattern.groups == 1 and "api_" not in pattern.pattern:
                redacted = pattern.sub("sk-***REDACTED***", redacted)
            else:
                redacted = pattern.sub(r"\1***REDACTED***", redacted)
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True


def setup_logging(log_dir: Path, log_level: str = "INFO") -> None:
    """Configure root console and rotating file logging."""
    log_dir.mkdir(parents=True, exist_ok=True)
    level = getattr(logging, log_level.upper(), logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = SecretRedactingFilter()

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.handlers.clear()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redactor)

    file_handler = RotatingFileHandler(
        filename=log_dir / "assistant.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)

    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    # Reduce noisy third-party debug chatter
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)
