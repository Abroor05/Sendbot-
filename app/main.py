"""FastAPI application entrypoint managing Telethon, SQLite, AI, and Scheduler lifecycles."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.database import Database
from app.logging_config import setup_logging
from app.services.ai_service import AIService
from app.services.control_bot_service import ControlBotService
from app.services.scheduler_service import AssistantScheduler
from app.services.telegram_service import TelegramService
from app.web.routes import router as web_router

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "web" / "static"


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application with managed async services."""
    app_settings = custom_settings or get_settings()
    app_settings.ensure_directories()
    setup_logging(app_settings.resolved_log_dir, app_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(app_settings.resolved_database_path)
        await db.connect()

        ai = AIService(
            openai_api_key=app_settings.openai_api_key,
            openai_model=app_settings.openai_model,
            gemini_api_key=app_settings.gemini_api_key,
            gemini_model=app_settings.gemini_model,
        )
        telegram = TelegramService(
            api_id=app_settings.telegram_api_id,
            api_hash=app_settings.telegram_api_hash,
            session_prefix=app_settings.session_file_prefix,
            session_string=app_settings.telegram_session_string,
        )
        scheduler = AssistantScheduler(db=db, ai=ai, telegram=telegram)
        telegram.set_incoming_callback(scheduler.handle_incoming_message)
        control_bot = ControlBotService(
            api_id=app_settings.telegram_api_id,
            api_hash=app_settings.telegram_api_hash,
            bot_token=app_settings.telegram_bot_token,
            admin_user_id=app_settings.bot_admin_user_id,
            db=db,
            ai=ai,
            telegram=telegram,
            scheduler=scheduler,
        )

        app.state.app_settings = app_settings
        app.state.db = db
        app.state.ai = ai
        app.state.telegram = telegram
        app.state.scheduler = scheduler
        app.state.control_bot = control_bot

        try:
            await telegram.connect()
        except Exception as exc:
            logger.error("Initial Telegram connection failed: %s", exc)

        try:
            await control_bot.start()
        except Exception as exc:
            logger.error("Control Bot startup failed: %s", exc)

        # Ensure safe state on startup if prerequisites are missing
        current = await db.get_settings()
        has_source = (
            (await db.get_template_count()) > 0
            if current.message_mode == "templates"
            else ai.resolve_provider(current.ai_provider) is not None
        )
        if current.assistant_running and (
            not telegram.is_authorized
            or not has_source
            or not current.selected_group_id
            or not current.group_authorized
        ):
            logger.warning(
                "Persisted assistant_running=True, but prerequisites are incomplete. Pausing."
            )
            await db.set_running(False)

        scheduler.start_background_loop()
        logger.info(
            "Web dashboard ready at http://%s:%s",
            app_settings.web_host,
            app_settings.web_port,
        )

        try:
            yield
        finally:
            await scheduler.stop_background_loop()
            await control_bot.stop()
            await telegram.disconnect()
            await db.close()
            logger.info("Application shut down cleanly.")

    application = FastAPI(
        title="Telegram AI Auto Chat Assistant",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.mount(
        "/static",
        StaticFiles(directory=str(STATIC_DIR)),
        name="static",
    )
    application.include_router(web_router)
    return application


app = create_app()


def main() -> None:
    """Run the Uvicorn server (respects Render's PORT env var if set)."""
    settings = get_settings()
    port_env = os.environ.get("PORT")
    port = int(port_env) if port_env and port_env.isdigit() else settings.web_port
    host = "0.0.0.0" if port_env else settings.web_host
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=False,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
