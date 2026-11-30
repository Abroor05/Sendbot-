"""Interactive CLI helper to log in to your personal Telegram account via Telethon."""

import asyncio
import getpass
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.tl.types import User

from app.config import get_settings


async def main() -> None:
    settings = get_settings()
    settings.ensure_directories()

    if not settings.telegram_configured:
        print(
            "Error: TELEGRAM_API_ID and TELEGRAM_API_HASH must be set in .env first.\n"
            "See README.md for instructions on obtaining credentials from my.telegram.org."
        )
        sys.exit(1)

    assert settings.telegram_api_id is not None
    client = TelegramClient(
        str(settings.session_file_prefix),
        settings.telegram_api_id,
        settings.telegram_api_hash,
    )

    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            if isinstance(me, User) and not me.bot:
                print(f"Already signed in as: {me.first_name} (@{me.username})")
                return
            raise RuntimeError("Existing session is not a personal user account.")

        phone = settings.telegram_phone.strip()
        if not phone:
            phone = input("Enter your Telegram phone number (e.g. +998901234567): ").strip()

        await client.send_code_request(phone)
        code = input("Enter the verification code sent to Telegram: ").strip()

        try:
            await client.sign_in(phone=phone, code=code)
        except SessionPasswordNeededError:
            password = getpass.getpass("Enter your Telegram 2FA password: ")
            await client.sign_in(password=password)

        me = await client.get_me()
        if not isinstance(me, User) or me.bot:
            raise RuntimeError("Only personal Telegram accounts are supported.")

        print(f"Successfully logged in as: {me.first_name} (@{me.username})")
        print(f"Session saved securely in: {settings.resolved_session_dir}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
