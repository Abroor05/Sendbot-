"""AI (Gemini & OpenAI) message generation and random template selection."""

from __future__ import annotations

import json
import logging
import random
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Sequence

import httpx
from openai import AsyncOpenAI, OpenAIError

from app.models import AIProvider, LanguageCode

logger = logging.getLogger(__name__)


LANGUAGE_PROFILES: dict[LanguageCode, dict[str, object]] = {
    "uz": {
        "name": "Uzbek (Latin script)",
        "instructions": (
            "Write strictly in natural everyday Uzbek (Latin script, like modern Uzbek Telegram users). "
            "Do NOT sound like Google Translate or an official announcement. "
            "Use friendly conversational Uzbek expressions."
        ),
        "examples": [
            "Assalomu alaykum, hammaga! Ishlar yaxshimi?",
            "Nima gaplar, bugun kayfiyatlar qanday?",
            "Guruh jimib ketibdi-ku 😄",
            "Hammaga yaxshi kun tilayman!",
            "Bugun nimalar bilan bandsizlar?",
        ],
    },
    "ru": {
        "name": "Russian",
        "instructions": (
            "Write strictly in natural, warm everyday Russian as used in friendly Telegram group chats. "
            "Avoid stiff or formal phrasing."
        ),
        "examples": [
            "Всем привет! Как проходит день?",
            "Что нового, как настроение у всех?",
            "Что-то в чате тихо стало 😄",
            "Хорошего всем дня и лёгкой работы!",
            "Чем сегодня занимаетесь?",
        ],
    },
    "en": {
        "name": "English",
        "instructions": (
            "Write strictly in natural, warm everyday English like a friendly group member on Telegram. "
            "Keep it casual and concise."
        ),
        "examples": [
            "Hey everyone, how's your day going?",
            "Quiet in here today 😄 how's everyone doing?",
            "Hope everyone's having a great day!",
            "What's everyone up to today?",
            "Any fun plans for today, folks?",
        ],
    },
}

CONVERSATION_ANGLES = [
    "a warm casual greeting and quick check-in",
    "a lighthearted comment about the group being quiet and inviting chat",
    "a friendly everyday question about how people's day or work/studies are going",
    "a positive, genuine wish for a good day or relaxing evening",
    "a curious, casual conversation starter about coffee/tea, weather, mood, or daily plans",
    "a short upbeat message asking what everyone is up to right now",
]


def normalize_text(text: str) -> str:
    """Normalize text for similarity and duplicate detection."""
    lowered = text.lower().strip()
    cleaned = re.sub(r"[^\w\s]", "", lowered, flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def is_too_similar(
    candidate: str,
    recent_messages: Sequence[str],
    threshold: float = 0.76,
) -> bool:
    """Return True if candidate is identical or overly similar to any recent message."""
    norm_candidate = normalize_text(candidate)
    if not norm_candidate:
        return True

    for existing in recent_messages:
        norm_existing = normalize_text(existing)
        if not norm_existing:
            continue
        if norm_candidate == norm_existing:
            return True
        if SequenceMatcher(None, norm_candidate, norm_existing).ratio() >= threshold:
            return True
    return False


def pick_random_templates(
    templates: Sequence[str],
    recent_messages: Sequence[str],
    count: int = 1,
) -> list[str]:
    """Randomly select 1 or 2 templates while avoiding recently sent messages."""
    pool = [t.strip() for t in templates if t and t.strip()]
    if not pool:
        return []

    target_count = max(1, min(count, 2))
    recent_norms = {normalize_text(m) for m in recent_messages}

    # Prefer templates not in recent history
    fresh = [t for t in pool if normalize_text(t) not in recent_norms]
    selected: list[str] = []

    for _ in range(target_count):
        candidates = [t for t in fresh if t not in selected]
        if not candidates:
            # If all templates were recently used, cycle cleanly from remaining pool
            candidates = [t for t in pool if t not in selected] or pool
        choice = random.choice(candidates)
        selected.append(choice)

    return selected


def _time_of_day_hint() -> str:
    hour = datetime.now().hour
    if 5 <= hour < 11:
        return "morning (good time for morning greetings or starting the day)"
    if 11 <= hour < 17:
        return "afternoon (midday work/study check-in)"
    if 17 <= hour < 22:
        return "evening (winding down, asking how the day went)"
    return "late evening / night (calm, friendly check-in)"


class AIService:
    """Generates natural human-like messages and replies via Gemini or OpenAI."""

    def __init__(
        self,
        *,
        openai_api_key: str = "",
        openai_model: str = "gpt-4o-mini",
        gemini_api_key: str = "",
        gemini_model: str = "gemini-2.5-flash",
    ) -> None:
        self.openai_api_key = openai_api_key.strip()
        self.openai_model = openai_model
        self.gemini_api_key = gemini_api_key.strip()
        self.gemini_model = gemini_model
        self._openai_client: AsyncOpenAI | None = (
            AsyncOpenAI(api_key=self.openai_api_key) if self.openai_api_key else None
        )

    @property
    def is_openai_configured(self) -> bool:
        return self._openai_client is not None

    @property
    def is_gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def is_configured(self) -> bool:
        return self.is_gemini_configured or self.is_openai_configured

    def is_provider_configured(self, provider: AIProvider) -> bool:
        if provider == "gemini":
            return self.is_gemini_configured
        return self.is_openai_configured

    def resolve_provider(self, preferred: AIProvider) -> AIProvider | None:
        """Return preferred provider if configured, otherwise fallback to any configured one."""
        if self.is_provider_configured(preferred):
            return preferred
        if self.is_gemini_configured:
            return "gemini"
        if self.is_openai_configured:
            return "openai"
        return None

    async def _complete_text(
        self,
        *,
        provider: AIProvider,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool = False,
    ) -> str:
        """Send a completion request to either Gemini or OpenAI."""
        if provider == "gemini":
            return await self._complete_gemini(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )
        return await self._complete_openai(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )

    async def _complete_openai(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> str:
        if not self._openai_client:
            raise RuntimeError("OPENAI_API_KEY is not configured in .env.")
        kwargs: dict[str, object] = {
            "model": self.openai_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = await self._openai_client.chat.completions.create(**kwargs)  # type: ignore[arg-type]
        except OpenAIError as exc:
            logger.error("OpenAI API error: %s", exc)
            raise
        return (response.choices[0].message.content or "").strip()

    async def _complete_gemini(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> str:
        if not self.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured in .env.")

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.gemini_model}:generateContent"
        )
        generation_config: dict[str, object] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if json_mode:
            generation_config["responseMimeType"] = "application/json"

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": generation_config,
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                url,
                params={"key": self.gemini_api_key},
                json=payload,
            )
            if resp.status_code >= 400:
                detail = resp.text[:300]
                logger.error("Gemini API error (%s): %s", resp.status_code, detail)
                raise RuntimeError(f"Gemini API error ({resp.status_code}): {detail}")
            data = resp.json()

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini API returned no candidates.")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        return text

    async def generate_scheduled_messages(
        self,
        *,
        count: int,
        language: LanguageCode,
        personality: str,
        recent_messages: Sequence[str],
        group_title: str = "",
        recent_group_context: Sequence[dict[str, str]] | None = None,
        provider: AIProvider = "gemini",
    ) -> list[str]:
        """Generate 1 or 2 non-repetitive, natural messages using the chosen AI provider."""
        active_provider = self.resolve_provider(provider)
        if active_provider is None:
            raise RuntimeError(
                "No AI API key configured. Set GEMINI_API_KEY or OPENAI_API_KEY in .env, "
                "or switch Message Mode to 'templates'."
            )

        target_count = max(1, min(count, 2))
        profile = LANGUAGE_PROFILES.get(language, LANGUAGE_PROFILES["uz"])
        generated: list[str] = []
        history_pool = list(recent_messages)

        for idx in range(target_count):
            message = await self._generate_single_message(
                provider=active_provider,
                language_name=str(profile["name"]),
                language_instructions=str(profile["instructions"]),
                examples=list(profile["examples"]),  # type: ignore[arg-type]
                personality=personality,
                recent_messages=history_pool,
                group_title=group_title,
                recent_group_context=recent_group_context or [],
                follow_up_to=generated[0] if idx == 1 and generated else None,
            )
            generated.append(message)
            history_pool.insert(0, message)

        return generated

    async def _generate_single_message(
        self,
        *,
        provider: AIProvider,
        language_name: str,
        language_instructions: str,
        examples: list[str],
        personality: str,
        recent_messages: Sequence[str],
        group_title: str,
        recent_group_context: Sequence[dict[str, str]],
        follow_up_to: str | None = None,
    ) -> str:
        recent_block = "\n".join(f"- {m}" for m in recent_messages[:20]) or "(none yet)"
        context_lines = [
            f"{item.get('sender', 'Member')}: {item.get('text', '')}"
            for item in recent_group_context[-10:]
            if item.get("text")
        ]
        context_block = "\n".join(context_lines) or "(no recent group activity)"
        examples_block = "\n".join(f"- {ex}" for ex in examples)
        candidate = ""

        for attempt in range(3):
            angle = random.choice(CONVERSATION_ANGLES)
            temperature = min(1.05, 0.85 + attempt * 0.1)

            if follow_up_to:
                follow_up_instruction = (
                    f'This is the 2nd short message sent right after: "{follow_up_to}". '
                    "Make it a natural, brief companion thought or question (not repeating the first)."
                )
            elif context_lines:
                follow_up_instruction = (
                    "Read the last ~10 messages from the group chat carefully, understand the topic "
                    "and mood of the conversation, and write a natural, relevant comment or reply "
                    "that fits right into what they are discussing."
                )
            else:
                follow_up_instruction = f"Theme/angle to lean toward: {angle}."

            system_prompt = (
                "You are acting as a real human user on their personal Telegram account.\n"
                f"Personality: {personality}\n"
                f"Target language: {language_name}\n"
                f"{language_instructions}\n\n"
                "Style examples for inspiration (do NOT copy verbatim):\n"
                f"{examples_block}\n\n"
                "Rules:\n"
                "- Sound 100% like a real, friendly young person texting in a Telegram group.\n"
                "- Keep it short (1 to 2 short sentences max, ~4 to 20 words).\n"
                "- Never mention being an AI, bot, or assistant.\n"
                "- Never repeat or closely paraphrase any message from the 'Recently sent' list.\n"
                "- Use emojis sparingly and naturally (at most 1 emoji, and many messages should have 0 emojis).\n"
                "- Output ONLY the message text with no quotes or prefixes."
            )

            user_prompt = (
                f"Group name: {group_title or 'Telegram Group'}\n"
                f"Current time of day: {_time_of_day_hint()}\n"
                f"{follow_up_instruction}\n\n"
                f"Recent group chat context:\n{context_block}\n\n"
                f"Recently sent messages (MUST AVOID repeating):\n{recent_block}\n\n"
                "Write one fresh, natural message now:"
            )

            raw = await self._complete_text(
                provider=provider,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=120,
            )
            candidate = raw.strip().strip('"').strip("'")
            if candidate and not is_too_similar(candidate, recent_messages):
                return candidate

            logger.info(
                "Generated message attempt %d was empty or too similar to history; retrying.",
                attempt + 1,
            )

        if candidate:
            return candidate
        raise RuntimeError(f"{provider} returned an empty message.")

    async def generate_auto_reply(
        self,
        *,
        trigger_sender: str,
        trigger_text: str,
        is_direct_mention: bool,
        language: LanguageCode,
        personality: str,
        recent_group_context: Sequence[dict[str, str]],
        recent_sent_messages: Sequence[str],
        group_title: str = "",
        provider: AIProvider = "gemini",
    ) -> str | None:
        """Decide whether to reply to an incoming group message and return reply text or None."""
        active_provider = self.resolve_provider(provider)
        if active_provider is None:
            return None

        profile = LANGUAGE_PROFILES.get(language, LANGUAGE_PROFILES["uz"])
        context_lines = [
            f"{item.get('sender', 'Member')}: {item.get('text', '')}"
            for item in recent_group_context[-10:]
            if item.get("text")
        ]
        context_block = "\n".join(context_lines) or f"{trigger_sender}: {trigger_text}"
        recent_block = "\n".join(f"- {m}" for m in recent_sent_messages[:15]) or "(none)"

        system_prompt = (
            "You are participating in a Telegram group as a real, friendly person.\n"
            f"Personality: {personality}\n"
            f"Primary language: {profile['name']}\n"
            f"{profile['instructions']}\n"
            "If the incoming message is clearly written in Russian or English and addresses you, "
            "you may naturally match or stick to the configured primary language.\n\n"
            "Decide whether a friendly, relevant, natural reply makes sense right now.\n"
            "Skip replying (should_reply: false) if the message is:\n"
            "- A meaningless 1-word filler ('ok', '+', 'hmm', single emoji) not directed at you\n"
            "- Clearly a private exchange between two other members that doesn't invite others\n"
            "- Spam, links, or something you shouldn't chime in on\n"
            "DO reply (should_reply: true) if someone greets the group, asks a general question, "
            "shares something interesting, or directly replies/mentions you.\n\n"
            "Respond strictly in JSON: {\"should_reply\": boolean, \"reply\": string}.\n"
            "Keep 'reply' short (1-2 casual sentences), human-like, and never mention being AI/bot."
        )

        user_prompt = (
            f"Group: {group_title or 'Telegram Group'}\n"
            f"Direct reply/mention to my account: {'YES' if is_direct_mention else 'NO'}\n\n"
            f"Recent conversation:\n{context_block}\n\n"
            f"Latest incoming message from {trigger_sender}:\n{trigger_text}\n\n"
            f"My recently sent messages (avoid repeating):\n{recent_block}"
        )

        raw_content = await self._complete_text(
            provider=active_provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=0.8,
            max_tokens=150,
            json_mode=True,
        )

        try:
            payload = json.loads(raw_content)
        except json.JSONDecodeError:
            logger.warning("Auto-reply JSON parse failed: %s", raw_content)
            return None

        should_reply = bool(payload.get("should_reply", False))
        reply_text = str(payload.get("reply", "")).strip()

        if not should_reply or not reply_text:
            return None

        if is_too_similar(reply_text, recent_sent_messages, threshold=0.80):
            logger.info("Skipping auto-reply because it is too similar to a recent message.")
            return None

        return reply_text
