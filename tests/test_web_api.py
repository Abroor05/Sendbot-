"""Integration tests for the FastAPI web dashboard and API endpoints."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_dashboard_and_settings_api(tmp_path: Path) -> None:
    test_settings = Settings(
        TELEGRAM_API_ID="",
        TELEGRAM_API_HASH="",
        OPENAI_API_KEY="",
        DATABASE_PATH=tmp_path / "web_test.db",
        SESSION_DIR=tmp_path / "sessions",
        LOG_DIR=tmp_path / "logs",
    )
    app = create_app(custom_settings=test_settings)

    with TestClient(app) as client:
        home_resp = client.get("/")
        assert home_resp.status_code == 200
        assert "Telegram Personal Chat Assistant" in home_resp.text

        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        status_data = status_resp.json()
        assert status_data["settings"]["language"] == "uz"
        assert status_data["settings"]["interval_minutes"] == 5

        update_resp = client.put(
            "/api/settings",
            json={
                "interval_minutes": 7,
                "messages_per_interval": 2,
                "language": "en",
                "auto_reply_enabled": False,
                "max_daily_messages": 40,
            },
        )
        assert update_resp.status_code == 200
        updated = update_resp.json()["settings"]
        assert updated["interval_minutes"] == 7
        assert updated["messages_per_interval"] == 2
        assert updated["language"] == "en"
        assert updated["auto_reply_enabled"] is False
        assert updated["max_daily_messages"] == 40

        # Starting without authorized group / Telegram must fail cleanly with 400
        start_resp = client.post("/api/assistant/start")
        assert start_resp.status_code == 400

        # Templates API + preview without any AI key
        tpl_resp = client.post(
            "/api/templates",
            json={"raw_text": "Salom hammaga!\nIshlar yaxshimi?", "replace_existing": True},
        )
        assert tpl_resp.status_code == 200
        assert tpl_resp.json()["total"] == 2

        preview_resp = client.post(
            "/api/assistant/preview",
            json={"message_mode": "templates"},
        )
        assert preview_resp.status_code == 200
        assert preview_resp.json()["preview"] in {"Salom hammaga!", "Ishlar yaxshimi?"}

        messages_resp = client.get("/api/messages")
        assert messages_resp.status_code == 200
        assert messages_resp.json()["messages"] == []
