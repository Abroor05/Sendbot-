"""Tests for AI message generation (OpenAI & Gemini), templates, and anti-repetition."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai_service import (
    AIService,
    is_too_similar,
    normalize_text,
    pick_random_templates,
)


def _mock_completion(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


def test_similarity_detection() -> None:
    recent = ["Assalomu alaykum, hammaga! Ishlar yaxshimi?"]
    assert normalize_text("Salom!  ") == "salom"
    assert is_too_similar("Assalomu alaykum hammaga ishlar yaxshimi", recent) is True
    assert is_too_similar("Bugun havo juda zo'r-a!", recent) is False


def test_pick_random_templates_avoids_recent() -> None:
    templates = [f"Namuna xabar #{i}" for i in range(1, 305)]
    recent = [f"Namuna xabar #{i}" for i in range(1, 303)]
    picked = pick_random_templates(templates, recent, count=2)
    assert len(picked) == 2
    assert set(picked) == {"Namuna xabar #303", "Namuna xabar #304"}


@pytest.mark.asyncio
async def test_generate_scheduled_messages_openai_avoids_duplicates() -> None:
    ai = AIService(openai_api_key="sk-test-fake-key-1234567890", openai_model="gpt-4o-mini")
    mock_create = AsyncMock(
        side_effect=[
            _mock_completion("Assalomu alaykum, hammaga! Ishlar yaxshimi?"),
            _mock_completion("Guruh jimib ketibdi-ku 😄 Nimalar bilan bandsizlar?"),
            _mock_completion("Hammaga yaxshi kayfiyat tilayman!"),
        ]
    )
    ai._openai_client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )

    messages = await ai.generate_scheduled_messages(
        count=2,
        language="uz",
        personality="Friendly young person",
        recent_messages=["Assalomu alaykum, hammaga! Ishlar yaxshimi?"],
        group_title="Do'stlar",
        provider="openai",
    )

    assert len(messages) == 2
    assert messages[0] == "Guruh jimib ketibdi-ku 😄 Nimalar bilan bandsizlar?"
    assert messages[1] == "Hammaga yaxshi kayfiyat tilayman!"
    assert mock_create.await_count == 3


@pytest.mark.asyncio
async def test_generate_scheduled_messages_gemini() -> None:
    ai = AIService(gemini_api_key="AIzaFakeGeminiKey", gemini_model="gemini-2.5-flash")

    class FakeResp:
        status_code = 200
        text = ""

        def json(self) -> dict[str, object]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "Assalomu alaykum, bugun kayfiyatlar zo'rmi?"}]
                        }
                    }
                ]
            }

    with patch("app.services.ai_service.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=FakeResp())
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        messages = await ai.generate_scheduled_messages(
            count=1,
            language="uz",
            personality="Friendly young person",
            recent_messages=[],
            provider="gemini",
        )

    assert messages == ["Assalomu alaykum, bugun kayfiyatlar zo'rmi?"]
    assert mock_client.post.await_count == 1


@pytest.mark.asyncio
async def test_generate_auto_reply_json_parsing() -> None:
    ai = AIService(openai_api_key="sk-test-fake-key-1234567890", openai_model="gpt-4o-mini")
    ai._openai_client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=AsyncMock(
                    return_value=_mock_completion(
                        '{"should_reply": true, "reply": "Va alaykum assalom! Hammasi zo\'r, rahmat!"}'
                    )
                )
            )
        )
    )

    reply = await ai.generate_auto_reply(
        trigger_sender="Ali",
        trigger_text="Assalomu alaykum hammaga!",
        is_direct_mention=False,
        language="uz",
        personality="Friendly young person",
        recent_group_context=[{"sender": "Ali", "text": "Assalomu alaykum hammaga!"}],
        recent_sent_messages=[],
        provider="openai",
    )
    assert reply == "Va alaykum assalom! Hammasi zo'r, rahmat!"
