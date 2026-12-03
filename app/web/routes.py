"""FastAPI routes for the Telegram AI Assistant web dashboard and JSON API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.models import (
    GroupSelectionRequest,
    PreviewMessageRequest,
    SettingsUpdateRequest,
    TelegramAuthStartRequest,
    TelegramAuthVerifyRequest,
    TemplatesBulkRequest,
)
from app.services.ai_service import pick_random_templates

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter()


def _services(request: Request) -> tuple[Any, Any, Any, Any, Any]:
    state = request.app.state
    return (
        state.app_settings,
        state.db,
        state.ai,
        state.telegram,
        state.scheduler,
    )


@router.get("/", response_class=HTMLResponse)
async def dashboard_home(request: Request) -> HTMLResponse:
    """Render the main web dashboard."""
    return templates.TemplateResponse(request, "index.html")


@router.get("/api/status")
async def get_status(request: Request) -> dict[str, Any]:
    """Return live connection, quota, templates, settings, and scheduler status."""
    app_settings, db, ai, telegram, scheduler = _services(request)
    settings = await db.get_settings()
    today_count = await db.get_today_sent_count()
    templates_count = await db.get_template_count()

    control_bot = getattr(request.app.state, "control_bot", None)
    return {
        "telegram": {
            "configured": app_settings.telegram_configured,
            "connected": telegram.is_connected,
            "authorized": telegram.is_authorized,
            "account_label": telegram.account_label,
            "default_phone": app_settings.telegram_phone,
        },
        "control_bot": {
            "configured": bool(control_bot and control_bot.is_configured),
            "running": bool(control_bot and control_bot.is_running),
            "username": control_bot.bot_username if control_bot else "",
        },
        "ai": {
            "any_configured": ai.is_configured,
            "gemini": {
                "configured": ai.is_gemini_configured,
                "model": ai.gemini_model,
            },
            "openai": {
                "configured": ai.is_openai_configured,
                "model": ai.openai_model,
            },
        },
        "templates_count": templates_count,
        "assistant": {
            "running": settings.assistant_running,
            "status_text": scheduler.last_status,
            "last_error": scheduler.last_error,
            "next_send_at": scheduler.next_send_at,
            "cooldown_until": scheduler.cooldown_until,
            "today_sent_count": today_count,
            "max_daily_messages": settings.max_daily_messages,
        },
        "settings": settings.model_dump(),
    }


@router.put("/api/settings")
async def update_settings(
    request: Request, payload: SettingsUpdateRequest
) -> dict[str, Any]:
    """Update configurable assistant settings."""
    _, db, _, _, scheduler = _services(request)
    updates = payload.model_dump(exclude_none=True)
    updated = await db.update_settings(updates)
    scheduler.notify_settings_changed()
    return {"settings": updated.model_dump()}


@router.get("/api/groups")
async def list_groups(request: Request) -> dict[str, Any]:
    """List Telegram groups available on the connected personal account."""
    _, _, _, telegram, _ = _services(request)
    if not telegram.is_authorized:
        raise HTTPException(
            status_code=400,
            detail="Personal Telegram account is not authorized yet.",
        )
    groups = await telegram.list_groups()
    return {"groups": [g.model_dump() for g in groups]}


@router.post("/api/groups/select")
async def select_group(
    request: Request, payload: GroupSelectionRequest
) -> dict[str, Any]:
    """Select and explicitly authorize a Telegram group for assistant operation."""
    _, db, _, telegram, _ = _services(request)
    if not telegram.is_authorized:
        raise HTTPException(
            status_code=400,
            detail="Personal Telegram account must be connected before selecting a group.",
        )

    ok, reason_or_title = await telegram.verify_group_access(payload.group_id)
    if not ok:
        raise HTTPException(status_code=403, detail=reason_or_title)

    updated = await db.set_selected_group(
        group_id=payload.group_id,
        group_title=reason_or_title or payload.group_title,
        authorized=payload.authorize,
    )
    return {"settings": updated.model_dump()}


@router.post("/api/assistant/start")
async def start_assistant(request: Request) -> dict[str, Any]:
    """Start periodic messaging and auto-replies."""
    _, _, _, _, scheduler = _services(request)
    try:
        updated = await scheduler.start_assistant()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"settings": updated.model_dump(), "status": "running"}


@router.post("/api/assistant/stop")
async def stop_assistant(request: Request) -> dict[str, Any]:
    """Stop periodic messaging and auto-replies."""
    _, _, _, _, scheduler = _services(request)
    updated = await scheduler.stop_assistant()
    return {"settings": updated.model_dump(), "status": "stopped"}


@router.post("/api/assistant/send-now")
async def send_now(request: Request) -> dict[str, Any]:
    """Trigger one immediate scheduled generation/selection and send to the authorized group."""
    _, db, ai, telegram, scheduler = _services(request)
    settings = await db.get_settings()
    if not settings.selected_group_id or not settings.group_authorized:
        raise HTTPException(
            status_code=400, detail="Select and authorize a group first."
        )
    if not telegram.is_authorized:
        raise HTTPException(
            status_code=400, detail="Personal Telegram account is not authorized."
        )
    if settings.message_mode == "templates":
        if await db.get_template_count() == 0:
            raise HTTPException(
                status_code=400,
                detail="Add sample message templates first.",
            )
    elif ai.resolve_provider(settings.ai_provider) is None:
        raise HTTPException(
            status_code=400,
            detail="Configure GEMINI_API_KEY or OPENAI_API_KEY in .env.",
        )

    sent = await scheduler.run_scheduled_cycle(force_manual=True)
    if not sent:
        raise HTTPException(
            status_code=400,
            detail=scheduler.last_error or scheduler.last_status,
        )
    return {"sent_messages": sent}


@router.post("/api/assistant/preview")
async def preview_message(
    request: Request, payload: PreviewMessageRequest
) -> dict[str, Any]:
    """Preview a random template or AI-generated message without sending it."""
    _, db, ai, telegram, _ = _services(request)
    settings = await db.get_settings()
    mode = payload.message_mode or settings.message_mode
    recent_texts = await db.get_recent_sent_texts(
        limit=50, group_id=settings.selected_group_id
    )

    if mode == "templates":
        all_templates = await db.get_all_template_texts()
        if not all_templates:
            raise HTTPException(
                status_code=400,
                detail="No sample templates saved yet. Paste your templates first.",
            )
        picked = pick_random_templates(all_templates, recent_texts, count=1)
        return {"preview": picked[0], "mode": "templates"}

    provider = payload.ai_provider or settings.ai_provider
    if ai.resolve_provider(provider) is None:
        raise HTTPException(
            status_code=400,
            detail="Neither GEMINI_API_KEY nor OPENAI_API_KEY is configured in .env.",
        )

    group_context = (
        await telegram.fetch_recent_group_messages(settings.selected_group_id, limit=10)
        if settings.selected_group_id
        else []
    )
    try:
        generated = await ai.generate_scheduled_messages(
            count=1,
            language=payload.language or settings.language,
            personality=payload.ai_personality or settings.ai_personality,
            recent_messages=recent_texts,
            group_title=settings.selected_group_title,
            recent_group_context=group_context,
            provider=provider,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {"preview": generated[0], "mode": "ai"}


# ------------------------------------------------------------------
# Sample Templates Endpoints
# ------------------------------------------------------------------

@router.get("/api/templates")
async def list_templates(request: Request, limit: int = 500) -> dict[str, Any]:
    """Return saved sample templates and total count."""
    _, db, _, _, _ = _services(request)
    items = await db.get_templates(limit=limit)
    total = await db.get_template_count()
    return {
        "total": total,
        "templates": [item.model_dump() for item in items],
    }


@router.post("/api/templates")
async def import_templates(
    request: Request, payload: TemplatesBulkRequest
) -> dict[str, Any]:
    """Bulk-import sample templates (one message per line)."""
    _, db, _, _, _ = _services(request)
    lines = payload.raw_text.splitlines()
    added, total = await db.add_templates(
        lines, replace_existing=payload.replace_existing
    )
    if total == 0:
        raise HTTPException(
            status_code=400, detail="No valid non-empty lines found to import."
        )
    return {"added": added, "total": total}


@router.delete("/api/templates/{template_id}")
async def delete_template(request: Request, template_id: int) -> dict[str, Any]:
    """Delete a single saved template."""
    _, db, _, _, _ = _services(request)
    deleted = await db.delete_template(template_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Template not found.")
    return {"deleted": True, "total": await db.get_template_count()}


@router.delete("/api/templates")
async def clear_templates(request: Request) -> dict[str, Any]:
    """Delete all saved sample templates."""
    _, db, _, _, _ = _services(request)
    deleted = await db.clear_templates()
    return {"deleted": deleted, "total": 0}


# ------------------------------------------------------------------
# Message History & Telegram Auth Endpoints
# ------------------------------------------------------------------

@router.get("/api/messages")
async def get_messages(request: Request, limit: int = 50) -> dict[str, Any]:
    """Return recent generated and sent messages from SQLite."""
    _, db, _, _, _ = _services(request)
    items = await db.get_recent_messages(limit=limit)
    return {"messages": [item.model_dump() for item in items]}


@router.delete("/api/messages")
async def clear_messages(request: Request) -> dict[str, Any]:
    """Clear stored message history."""
    _, db, _, _, _ = _services(request)
    deleted = await db.clear_history()
    return {"deleted": deleted}


@router.post("/api/telegram/auth/send-code")
async def telegram_send_code(
    request: Request, payload: TelegramAuthStartRequest
) -> dict[str, Any]:
    """Send Telegram verification code for personal account login."""
    _, _, _, telegram, _ = _services(request)
    try:
        message = await telegram.send_login_code(payload.phone)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": message}


@router.post("/api/telegram/auth/verify")
async def telegram_verify_code(
    request: Request, payload: TelegramAuthVerifyRequest
) -> dict[str, Any]:
    """Verify Telegram login code (and optional 2FA password)."""
    _, _, _, telegram, _ = _services(request)
    try:
        account = await telegram.verify_login_code(
            phone=payload.phone,
            code=payload.code,
            password=payload.password,
        )
    except RuntimeError as exc:
        if str(exc) == "TWO_FACTOR_REQUIRED":
            raise HTTPException(
                status_code=401,
                detail="TWO_FACTOR_REQUIRED",
            ) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"account_label": account}
