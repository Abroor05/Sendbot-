"""Telegram Control Bot (@BotFather) to manage the personal account assistant from Telegram."""

from __future__ import annotations

import io
import logging
import random
from typing import Any

from telethon import Button, TelegramClient, events
from telethon.sessions import MemorySession

from app.database import Database
from app.services.ai_service import AIService
from app.services.scheduler_service import AssistantScheduler
from app.services.telegram_service import TelegramService

logger = logging.getLogger(__name__)


class ControlBotService:
    """Runs an admin-only Telegram bot that controls the personal account assistant."""

    def __init__(
        self,
        *,
        api_id: int | None,
        api_hash: str,
        bot_token: str,
        admin_user_id: int | None,
        db: Database,
        ai: AIService,
        telegram: TelegramService,
        scheduler: AssistantScheduler,
    ) -> None:
        self.api_id = api_id
        self.api_hash = api_hash.strip()
        self.bot_token = bot_token.strip()
        self.admin_user_id = admin_user_id
        self.db = db
        self.ai = ai
        self.telegram = telegram
        self.scheduler = scheduler

        self.bot: TelegramClient | None = None
        self._awaiting_templates: set[int] = set()
        self._bot_username: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.api_id and self.api_hash and self.bot_token)

    @property
    def is_running(self) -> bool:
        return bool(self.bot and self.bot.is_connected())

    @property
    def bot_username(self) -> str:
        return self._bot_username

    def is_authorized_admin(self, sender_id: int | None) -> bool:
        """Allow only the configured admin user ID or connected personal account owner."""
        if sender_id is None:
            return False
        if self.admin_user_id is not None:
            return sender_id == self.admin_user_id
        if self.telegram.owner_user_id is not None:
            return sender_id == self.telegram.owner_user_id
        return False

    async def start(self) -> None:
        """Connect and start the Telegram Control Bot if configured."""
        if not self.is_configured:
            logger.info("TELEGRAM_BOT_TOKEN not set; Telegram Control Bot disabled.")
            return

        assert self.api_id is not None
        self.bot = TelegramClient(
            MemorySession(),
            self.api_id,
            self.api_hash,
        )
        await self.bot.start(bot_token=self.bot_token)
        me = await self.bot.get_me()
        self._bot_username = getattr(me, "username", "") or ""
        self._register_handlers()
        logger.info("Telegram Control Bot started (@%s).", self._bot_username or "bot")

    async def stop(self) -> None:
        """Disconnect the Control Bot cleanly."""
        if self.bot and self.bot.is_connected():
            await self.bot.disconnect()
        self.bot = None

    def _register_handlers(self) -> None:
        if self.bot is None:
            return

        @self.bot.on(events.NewMessage(incoming=True))
        async def _on_message(event: events.NewMessage.Event) -> None:
            if not event.is_private:
                return
            sender_id = event.sender_id
            if not self.is_authorized_admin(sender_id):
                await event.respond(
                    "⛔ Sizga bu botdan foydalanishga ruxsat yo'q.\n"
                    f"Sizning Telegram ID: `{sender_id}`"
                )
                return

            text = (event.raw_text or "").strip()

            # Check if admin is currently sending new templates
            if sender_id in self._awaiting_templates and not text.startswith("/"):
                await self._handle_template_input(event, sender_id)
                return

            if text.startswith("/start") or text.startswith("/menu") or text.startswith("/status"):
                self._awaiting_templates.discard(sender_id)
                msg, buttons = await self._build_main_menu()
                await event.respond(msg, buttons=buttons, parse_mode="md")
            elif text.startswith("/templates"):
                await self._send_templates_file(event)
            elif text.startswith("/help"):
                await event.respond(
                    "🤖 **Shaxsiy Akkaunt Boshqaruv Boti**\n\n"
                    "Bu bot guruhga o'zi yozmaydi — sizning **shaxsiy Telegram akkauntingizni** boshqaradi.\n\n"
                    "Buyruqlar:\n"
                    "• /start — Asosiy boshqaruv menyusi\n"
                    "• /templates — 300 ta namuna faylini yuklab olish\n"
                    "• /status — Joriy holat",
                    parse_mode="md",
                )

        @self.bot.on(events.CallbackQuery())
        async def _on_callback(event: events.CallbackQuery.Event) -> None:
            sender_id = event.sender_id
            if not self.is_authorized_admin(sender_id):
                await event.answer("⛔ Ruxsat yo'q!", alert=True)
                return

            data = (event.data or b"").decode("utf-8", errors="ignore")
            await self._handle_callback(event, sender_id, data)

    async def _build_main_menu(self) -> tuple[str, list[list[Any]]]:
        settings = await self.db.get_settings()
        today_count = await self.db.get_today_sent_count()
        tpl_count = await self.db.get_template_count()

        tg_status = (
            f"✅ Ulangan ({self.telegram.account_label})"
            if self.telegram.is_authorized
            else "❌ Ulanmagan (veb-paneldan kiring)"
        )
        run_status = "🟢 Ishlayapti" if settings.assistant_running else "🔴 To'xtatilgan"
        group_label = (
            settings.selected_group_title
            if settings.selected_group_id and settings.group_authorized
            else "Tanlanmagan"
        )
        mode_label = (
            f"📝 Random Namuna ({tpl_count} ta)"
            if settings.message_mode == "templates"
            else f"🤖 AI ({settings.ai_provider.upper()})"
        )
        reply_label = "✅ Yoqilgan" if settings.auto_reply_enabled else "❌ O'chirilgan"

        text = (
            "🎛 **Shaxsiy Akkaunt Boshqaruv Paneli**\n\n"
            f"👤 **Akkaunt:** {tg_status}\n"
            f"⚡ **Holat:** {run_status}\n"
            f"👥 **Guruh:** {group_label}\n"
            f"🧠 **Rejim:** {mode_label}\n"
            f"⏱ **Interval:** har {settings.interval_minutes} daqiqada ({settings.messages_per_interval} ta)\n"
            f"💬 **Avto-javob:** {reply_label}\n"
            f"📊 **Bugungi limit:** {today_count} / {settings.max_daily_messages}"
        )

        toggle_btn = (
            Button.inline("⏹ To'xtatish", b"cb:stop")
            if settings.assistant_running
            else Button.inline("▶️ Boshlash", b"cb:start")
        )
        buttons = [
            [toggle_btn, Button.inline("📤 Hozir 1 ta yuborish", b"cb:send_now")],
            [Button.inline("👥 Guruh tanlash", b"cb:groups"), Button.inline("⚙️ Sozlamalar", b"cb:settings")],
            [Button.inline(f"📄 Namunalar ({tpl_count})", b"cb:templates"), Button.inline("🔄 Yangilash", b"cb:menu")],
        ]
        return text, buttons

    async def _build_settings_menu(self) -> tuple[str, list[list[Any]]]:
        s = await self.db.get_settings()
        mode_text = "Random Namuna" if s.message_mode == "templates" else "AI Rejim"
        ai_text = "Gemini" if s.ai_provider == "gemini" else "OpenAI"
        reply_text = "YOQILGAN ✅" if s.auto_reply_enabled else "O'CHIRILGAN ❌"

        text = (
            "⚙️ **Sozlamalar**\n\n"
            f"• **Rejim:** {mode_text}\n"
            f"• **AI turi:** {ai_text}\n"
            f"• **Avto-javob:** {reply_text}\n"
            f"• **Interval:** {s.interval_minutes} daqiqa\n"
            f"• **Kunlik limit:** {s.max_daily_messages} ta"
        )
        buttons = [
            [
                Button.inline(f"Rejim: {mode_text}", b"cb:toggle_mode"),
                Button.inline(f"AI: {ai_text}", b"cb:toggle_ai"),
            ],
            [Button.inline(f"Avto-javob: {reply_text}", b"cb:toggle_reply")],
            [
                Button.inline("⏱ 3m", b"cb:int:3"),
                Button.inline("⏱ 5m", b"cb:int:5"),
                Button.inline("⏱ 10m", b"cb:int:10"),
                Button.inline("⏱ 15m", b"cb:int:15"),
            ],
            [
                Button.inline("📊 Limit: 60", b"cb:lim:60"),
                Button.inline("📊 Limit: 150", b"cb:lim:150"),
                Button.inline("📊 Limit: 300", b"cb:lim:300"),
            ],
            [Button.inline("⬅️ Orqaga", b"cb:menu")],
        ]
        return text, buttons

    async def _handle_callback(
        self, event: events.CallbackQuery.Event, sender_id: int, data: str
    ) -> None:
        if data == "cb:menu":
            self._awaiting_templates.discard(sender_id)
            msg, buttons = await self._build_main_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:start":
            try:
                await self.scheduler.start_assistant()
                await event.answer("▶️ Ishga tushirildi!")
            except ValueError as exc:
                await event.answer(f"❌ {exc}", alert=True)
                return
            msg, buttons = await self._build_main_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:stop":
            await self.scheduler.stop_assistant()
            await event.answer("⏹ To'xtatildi.")
            msg, buttons = await self._build_main_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:send_now":
            await event.answer("⏳ Yuborilmoqda...")
            sent = await self.scheduler.run_scheduled_cycle(force_manual=True)
            if sent:
                await event.respond(f"✅ Shaxsiy akkauntdan yuborildi:\n\n`{sent[0]}`", parse_mode="md")
            else:
                reason = self.scheduler.last_error or self.scheduler.last_status
                await event.respond(f"❌ Yuborilmadi: {reason}")
            msg, buttons = await self._build_main_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:groups":
            if not self.telegram.is_authorized:
                await event.answer("❌ Avval shaxsiy akkauntingizni ulang!", alert=True)
                return
            groups = await self.telegram.list_groups()
            if not groups:
                await event.answer("Guruhlar topilmadi.", alert=True)
                return
            buttons = [
                [Button.inline(f"👥 {g.title[:35]}", f"cb:selgrp:{g.id}".encode("utf-8"))]
                for g in groups[:15]
            ]
            buttons.append([Button.inline("⬅️ Orqaga", b"cb:menu")])
            await event.edit("Qaysi guruhga yozilsin? Tanlang:", buttons=buttons)
            return

        if data.startswith("cb:selgrp:"):
            group_id = int(data.split(":", 2)[2])
            ok, title_or_err = await self.telegram.verify_group_access(group_id)
            if not ok:
                await event.answer(f"❌ {title_or_err}", alert=True)
                return
            await self.db.set_selected_group(group_id, title_or_err, authorized=True)
            await event.answer(f"✅ Guruh tanlandi: {title_or_err}")
            msg, buttons = await self._build_main_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:settings":
            msg, buttons = await self._build_settings_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:toggle_mode":
            s = await self.db.get_settings()
            new_mode = "ai" if s.message_mode == "templates" else "templates"
            await self.db.update_settings({"message_mode": new_mode})
            self.scheduler.notify_settings_changed()
            msg, buttons = await self._build_settings_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:toggle_ai":
            s = await self.db.get_settings()
            new_ai = "openai" if s.ai_provider == "gemini" else "gemini"
            await self.db.update_settings({"ai_provider": new_ai})
            msg, buttons = await self._build_settings_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:toggle_reply":
            s = await self.db.get_settings()
            await self.db.update_settings({"auto_reply_enabled": not s.auto_reply_enabled})
            msg, buttons = await self._build_settings_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data.startswith("cb:int:"):
            minutes = int(data.split(":", 2)[2])
            await self.db.update_settings({"interval_minutes": minutes})
            self.scheduler.notify_settings_changed()
            await event.answer(f"⏱ Interval: {minutes} daqiqa")
            msg, buttons = await self._build_settings_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data.startswith("cb:lim:"):
            limit = int(data.split(":", 2)[2])
            await self.db.update_settings({"max_daily_messages": limit})
            await event.answer(f"📊 Kunlik limit: {limit}")
            msg, buttons = await self._build_settings_menu()
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:templates":
            all_tpls = await self.db.get_all_template_texts()
            sample = random.sample(all_tpls, min(5, len(all_tpls))) if all_tpls else []
            preview_lines = "\n".join(f"• {t}" for t in sample) or "(bo'sh)"
            msg = (
                f"📄 **Namuna xabarlar bazasi: {len(all_tpls)} ta**\n\n"
                f"Tasodifiy 5 ta namuna:\n{preview_lines}"
            )
            buttons = [
                [Button.inline("📥 Fayl (.txt) qilib olish", b"cb:send_tpl_file")],
                [Button.inline("➕ Yangi namuna qo'shish", b"cb:add_tpl_prompt")],
                [Button.inline("⬅️ Orqaga", b"cb:menu")],
            ]
            await event.edit(msg, buttons=buttons, parse_mode="md")
            return

        if data == "cb:send_tpl_file":
            await event.answer("📤 Fayl yuborilmoqda...")
            await self._send_templates_file(event)
            return

        if data == "cb:add_tpl_prompt":
            self._awaiting_templates.add(sender_id)
            await event.edit(
                "✍️ **Yangi namuna xabarlarni yuboring** (har bir qatorga 1 tadan xabar yozing yoki `.txt` fayl tashlang).\n\n"
                "Bekor qilish uchun /start bosing.",
                buttons=[[Button.inline("⬅️ Bekor qilish", b"cb:menu")]],
                parse_mode="md",
            )

    async def _send_templates_file(self, event: Any) -> None:
        if self.bot is None:
            return
        all_tpls = await self.db.get_all_template_texts()
        if not all_tpls:
            await event.respond("Namuna xabarlar bazasi bo'sh.")
            return
        buf = io.BytesIO("\n".join(all_tpls).encode("utf-8"))
        buf.name = "uzbek_templates_300.txt"
        await self.bot.send_file(
            event.chat_id,
            buf,
            caption=f"📄 Jami {len(all_tpls)} ta tayyor namuna xabarlar.",
        )

    async def _handle_template_input(
        self, event: events.NewMessage.Event, sender_id: int
    ) -> None:
        raw_text = (event.raw_text or "").strip()
        if event.document and event.document.mime_type == "text/plain":
            raw_bytes = await event.download_media(bytes)
            if isinstance(raw_bytes, (bytes, bytearray)):
                raw_text = raw_bytes.decode("utf-8", errors="ignore")

        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        if not lines:
            await event.respond("❌ Matn topilmadi. Qaytadan yuboring yoki /start bosing.")
            return

        added, total = await self.db.add_templates(lines)
        self._awaiting_templates.discard(sender_id)
        msg, buttons = await self._build_main_menu()
        await event.respond(
            f"✅ **{added} ta** yangi namuna qo'shildi! Jami: **{total} ta**.\n\n" + msg,
            buttons=buttons,
            parse_mode="md",
        )
