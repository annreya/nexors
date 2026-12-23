# ©️ Dan Gazizullin, 2021-2023
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

# ©️ Codrago, 2024-2030
# This file is a part of Nexors Userbot
# 🌐 https://github.com/annreya/nexors
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

import contextlib
import logging
import os
import random
import re
import string
import time

from herokutl.tl.custom import Message

from .. import loader, main, translations, utils
from ..inline.types import BotInlineCall, BotInlineMessage, InlineCall
from ..utils.design import (
    decode_button_data,
    prepare_html_for_client,
    rich_button_row,
)

logger = logging.getLogger(__name__)


@loader.tds
class InlineStuff(loader.Module):
    """Provides support for inline stuff"""

    strings = {"name": "InlineStuff"}

    def __init__(self):
        self._pending: dict[int, dict] = {}

    @loader.watcher(
        "out",
        "only_inline",
        contains="This message will be deleted automatically",
    )
    async def watcher(self, message: Message):
        if message.via_bot_id == self.inline.bot_id:
            await message.delete()

    @loader.watcher("out", "only_inline", contains="Opening gallery...")
    async def gallery_watcher(self, message: Message):
        if message.via_bot_id != self.inline.bot_id:
            return

        id_ = re.search(r"#id: ([a-zA-Z0-9]+)", message.raw_text)[1]

        await message.delete()

        m = await message.respond("…", reply_to=utils.get_topic(message))

        await self.inline.gallery(
            message=m,
            next_handler=self.inline._custom_map[id_]["handler"],
            caption=self.inline._custom_map[id_].get("caption", ""),
            force_me=self.inline._custom_map[id_].get("force_me", False),
            disable_security=self.inline._custom_map[id_].get(
                "disable_security", False
            ),
            silent=True,
        )

    async def _check_bot(self, username: str) -> bool:
        if await self.inline._check_bot(username):
            return True

        try:
            await self._client.get_entity(username)
            return False
        except Exception:
            return True

    @loader.command()
    async def ch_nexors_bot(self, message: Message):
        args = utils.get_args_raw(message).strip("@")

        if not args:
            uid = utils.rand(7)
            genran = "".join(random.choice(main.LATIN_MOCK))
            args = f"{genran}_{uid}_bot"

        premium_ending = args.lower().endswith(main.PREMIUM_BOT_USERNAME_ENDINGS)
        if (
            not (args.lower().endswith("bot") or premium_ending)
            or (premium_ending and not self._client.nexors_me.premium)
            or len(args) <= 4
            or len(args) > 32
            or any(
                litera not in (string.ascii_letters + string.digits + "_")
                for litera in args
            )
        ):
            await utils.answer(message, self.strings["bot_username_invalid"])
            return

        try:
            await self._client.get_entity(f"@{args}")
        except ValueError:
            pass
        else:
            if not await self._check_bot(args):
                await utils.answer(message, self.strings["bot_username_occupied"])
                return

        self._db.set("nexors.inline", "custom_bot", args)
        self._db.set("nexors.inline", "bot_token", None)
        await utils.answer(
            message,
            self.strings["username_updated"].format(
                args, prefix=utils.escape_html(self.get_prefix())
            ),
        )

    @loader.command()
    async def ch_bot_token(self, message: Message):
        args = utils.get_args_raw(message).strip()
        if not args or not re.fullmatch(r"[0-9]{8,10}:[a-zA-Z0-9_-]{34,36}", args):
            await utils.answer(message, self.strings["token_invalid"])
            return
        self._db.set("nexors.inline", "bot_token", args)
        self._db.set("nexors.inline", "needs_inline_setup", True)
        await utils.answer(
            message,
            self.strings["bot_updated"].format(
                prefix=utils.escape_html(self.get_prefix())
            ),
        )

    # ───────────────────────── bot menu ─────────────────────────

    def _bot_allowed(self, uid) -> bool:
        security = getattr(getattr(self._client, "dispatcher", None), "security", None)
        owners = set(getattr(security, "_owner", []) or []) if security else set()
        return uid == self._client.tg_id or uid in owners

    def _bot_lang(self, uid: int) -> str:
        prefs = self.get("lang_by_user", {}) or {}
        if isinstance(prefs, dict) and prefs.get(str(uid)):
            return "en" if str(prefs[str(uid)]).startswith("en") else "ru"
        global_lang = self._db.get(translations.__name__, "lang", "ru") or "ru"
        return "en" if str(global_lang).lower().startswith("en") else "ru"

    def _set_bot_lang(self, uid: int, code: str):
        prefs = dict(self.get("lang_by_user", {}) or {})
        prefs[str(uid)] = code
        self.set("lang_by_user", prefs)

    def _user_prefix(self, uid: int) -> str:
        try:
            return utils.user_prefixes(
                self._db, main.__name__, uid, self._client.tg_id
            )[0]
        except Exception:
            return "."

    def _allow_long_prefix(self) -> bool:
        settings = self.lookup("CoreMod")
        try:
            return bool(settings.config.get("allow_nonstandart_prefixes"))
        except Exception:
            return False

    def _hub_html(self, uid: int) -> str:
        return utils.bot_settings_root(
            self._user_prefix(uid),
            self._bot_lang(uid),
            show_owners=uid == self._client.tg_id,
            bot_username=self.inline.bot_username or "",
            bot_commands=self._bot_commands_enabled(),
        )

    def _bot_modules(self) -> list[str]:
        modules = self.get("bot_modules", [])
        return [str(name) for name in modules] if isinstance(modules, list) else []

    @staticmethod
    def _bot_module_class_name(module) -> str:
        if isinstance(module, str):
            return module
        return getattr(getattr(module, "__class__", None), "__name__", "")

    def _bot_disabled_modules(self) -> list[str]:
        modules = self.get("bot_disabled", [])
        return [str(name) for name in modules] if isinstance(modules, list) else []

    def _bot_module_enabled(self, module) -> bool:
        name = self._bot_module_class_name(module)
        if not name:
            return False
        if name in self._bot_disabled_modules():
            return False
        if name in self._bot_modules():
            return True
        # Bot mode is active: all loaded modules work through the bot by default.
        return self._bot_commands_enabled()

    def _bot_module_title(self, class_name: str) -> str:
        module = self.lookup(class_name)
        if module:
            try:
                return str(module.strings("name"))
            except Exception:
                try:
                    return str(module.strings["name"])
                except Exception:
                    pass
        return class_name

    def _lookup_bot_module(self, query: str):
        query = (query or "").strip()
        if not query:
            return None
        module = self.lookup(query)
        if module is not None and not isinstance(module, loader.Library):
            return module
        lowered = query.lower()
        for mod in self.allmodules.modules:
            class_name = mod.__class__.__name__
            aliases = {class_name.lower()}
            if class_name.lower().endswith("mod"):
                aliases.add(class_name[:-3].lower())
            aliases.add(self._bot_module_title(class_name).lower())
            if lowered in aliases:
                return mod
        return None

    def _toggle_bot_module(self, module) -> bool:
        name = self._bot_module_class_name(module)
        modules = self._bot_modules()
        disabled = self._bot_disabled_modules()
        if self._bot_module_enabled(module):
            if name in modules:
                modules.remove(name)
            if name not in disabled:
                disabled.append(name)
            enabled = False
        else:
            if name in disabled:
                disabled.remove(name)
            if name not in modules:
                modules.append(name)
            enabled = True
        self.set("bot_modules", modules)
        self.set("bot_disabled", disabled)
        return enabled

    @staticmethod
    def _back_row(label: str = "Назад") -> str:
        return rich_button_row([(label, "nx:menu")])

    def _bot_commands_enabled(self) -> bool:
        return bool(self._bot_modules())

    def _sessions_panel(self, uid: int, notice: str = "") -> str:
        en = self._bot_lang(uid) == "en"
        try:
            files = sorted(
                name
                for name in os.listdir(main.SESSIONS_DIR)
                if name.startswith("nexors-")
                and name.endswith(".session")
                and "-bot-" not in name
            )
        except Exception:
            files = []
        active = []
        for client in getattr(self, "allclients", []) or []:
            cid = getattr(client, "tg_id", None) or getattr(client, "_tg_id", None)
            if cid:
                active.append(str(cid))
        lines = []
        if active:
            lines.append(
                ("Активные аккаунты: " if not en else "Active accounts: ")
                + ", ".join(f"<code>{utils.escape_html(x)}</code>" for x in active)
            )
        if files:
            lines.append(
                ("Файлы сессий: " if not en else "Session files: ")
                + "<br>".join(f"<code>{utils.escape_html(name)}</code>" for name in files)
            )
        body = "<br>".join(lines) if lines else ("Сессии не найдены." if not en else "No sessions found.")
        title = "Sessions" if en else "Сессии"
        hint = (
            "Чтобы добавить новый аккаунт, нажмите «Добавить сессию» — вход по номеру телефона с кодом из Telegram."
            if not en
            else "Press “Add session” to log in to a new account by phone number with a Telegram code."
        )
        parts = [f"<h1>{title}</h1>", f"<blockquote>{body}<br>{hint}</blockquote>"]
        if notice:
            parts.append(f"<blockquote>{utils.escape_html(notice)}</blockquote>")
        if uid == self._client.tg_id:
            parts.append(
                rich_button_row(
                    [("Добавить сессию" if not en else "Add session", "nx:sessions:add")]
                )
            )
        parts.append(self._back_row("Back" if en else "Назад"))
        return "\n".join(parts)

    async def _clear_pending(self, uid: int):
        pending = self._pending.pop(uid, None)
        if isinstance(pending, dict) and pending.get("client") is not None:
            with contextlib.suppress(Exception):
                await pending["client"].disconnect()

    def _new_login_client(self):
        from herokutl.sessions import MemorySession

        from ..tl_cache import CustomTelegramClient
        from ..version import __version__

        return CustomTelegramClient(
            MemorySession(),
            main.nexors.api_token.ID,
            main.nexors.api_token.HASH,
            connection=main.nexors.conn,
            proxy=main.nexors.proxy,
            connection_retries=None,
            device_model=main.get_app_name(),
            system_version="Windows 10",
            app_version=".".join(map(str, __version__)) + " x64",
            lang_code="en",
            system_lang_code="en-US",
        )

    async def _send_bot_rich(self, message, html: str):
        with contextlib.suppress(Exception):
            await self.inline.bot.send_rich_message(
                message.chat_id,
                html=html,
                message_thread_id=getattr(message, "message_thread_id", None),
            )

    async def _finish_session_login(self, message, uid: int, client):
        from herokutl.sessions import SQLiteSession

        en = self._bot_lang(uid) == "en"
        try:
            me = await client.get_me()
            if not me:
                raise RuntimeError("Session is not authorized")
            session = SQLiteSession(os.path.join(main.SESSIONS_DIR, f"nexors-{me.id}"))
            session.set_dc(
                client.session.dc_id,
                client.session.server_address,
                client.session.port,
            )
            session.auth_key = client.session.auth_key
            session.save()
        except Exception as e:
            logger.exception("Failed to save new session")
            with contextlib.suppress(Exception):
                await client.disconnect()
            self._pending.pop(uid, None)
            await self._send_bot_rich(
                message,
                ("<h1>Error</h1>" if en else "<h1>Ошибка</h1>")
                + "<blockquote>"
                + ("Failed to save session: " if en else "Не удалось сохранить сессию: ")
                + utils.escape_html(str(e) or type(e).__name__)
                + "</blockquote>\n"
                + rich_button_row(
                    [("Sessions" if en else "К сессиям", "nx:sessions")]
                ),
            )
            return

        with contextlib.suppress(Exception):
            await client.disconnect()
        self._pending.pop(uid, None)
        name = " ".join(
            part
            for part in (
                getattr(me, "first_name", "") or "",
                getattr(me, "last_name", "") or "",
            )
            if part
        )
        username = getattr(me, "username", "") or ""
        label = (
            f"{name} (@{username})"
            if name and username
            else (f"@{username}" if username else name or str(me.id))
        )
        html = (
            ("<h1>Session added</h1>" if en else "<h1>Сессия добавлена</h1>")
            + "<blockquote>"
            + ("Account: " if en else "Аккаунт: ")
            + f"<code>{me.id}</code> — {utils.escape_html(label)}"
            + "<br>"
            + (
                "Restart the userbot to activate it."
                if en
                else "Перезагрузите юзербот, чтобы новая сессия заработала."
            )
            + "</blockquote>\n"
            + rich_button_row(
                [
                    ("Restart" if en else "Перезагрузить", "upd:restart:0"),
                    ("Later" if en else "Позже", "nx:sessions"),
                ]
            )
        )
        await self._send_bot_rich(message, html)

    async def _handle_session_input(self, message, uid: int, text: str):
        pending = self._pending.get(uid) or {}
        kind = pending.get("kind")
        en = self._bot_lang(uid) == "en"
        raw = (text or "").strip()
        thread = getattr(message, "message_thread_id", None)
        with contextlib.suppress(Exception):
            await message.delete()

        async def reply(html: str):
            with contextlib.suppress(Exception):
                await self.inline.bot.send_rich_message(
                    message.chat_id,
                    html=html,
                    message_thread_id=thread,
                )

        if kind == "session_phone":
            from herokutl.errors import FloodWaitError, PhoneNumberInvalidError
            from herokutl.utils import parse_phone

            from .._internal import register_secret

            try:
                phone = parse_phone(raw.replace(" ", ""))
            except Exception:
                phone = None
            if not phone:
                await reply(
                    (
                        "<h1>Phone number</h1><blockquote>Could not parse the number. "
                        "Send it like <code>+79991234567</code>.</blockquote>"
                        if en
                        else "<h1>Номер телефона</h1><blockquote>Не удалось распознать номер. "
                        "Отправьте его в формате <code>+79991234567</code>.</blockquote>"
                    )
                    + "\n"
                    + rich_button_row([("Sessions" if en else "К сессиям", "nx:sessions")])
                )
                return

            client = self._new_login_client()
            try:
                await client.connect()
                await client.send_code_request(phone)
            except PhoneNumberInvalidError:
                with contextlib.suppress(Exception):
                    await client.disconnect()
                await reply(
                    (
                        "<h1>Phone number</h1><blockquote>Telegram rejected this number. "
                        "Send it again like <code>+79991234567</code>.</blockquote>"
                        if en
                        else "<h1>Номер телефона</h1><blockquote>Telegram отклонил этот номер. "
                        "Отправьте его ещё раз в формате <code>+79991234567</code>.</blockquote>"
                    )
                    + "\n"
                    + rich_button_row([("Sessions" if en else "К сессиям", "nx:sessions")])
                )
                return
            except FloodWaitError as e:
                with contextlib.suppress(Exception):
                    await client.disconnect()
                await reply(
                    f"<h1>FloodWait</h1><blockquote>{utils.escape_html(str(e))}</blockquote>"
                )
                return
            except Exception as e:
                logger.exception("Failed to send login code")
                with contextlib.suppress(Exception):
                    await client.disconnect()
                await reply(
                    ("<h1>Error</h1>" if en else "<h1>Ошибка</h1>")
                    + "<blockquote>"
                    + utils.escape_html(str(e) or type(e).__name__)
                    + "</blockquote>"
                )
                return

            register_secret(phone)
            self._pending[uid] = {
                "kind": "session_code",
                "client": client,
                "phone": phone,
            }
            await reply(
                (
                    "<h1>Code sent</h1><blockquote>Enter the 5-digit code from Telegram.</blockquote>"
                    if en
                    else "<h1>Код отправлен</h1><blockquote>Введите 5-значный код из Telegram.</blockquote>"
                )
            )
            return

        if kind == "session_code":
            from herokutl.errors import (
                FloodWaitError,
                PhoneCodeExpiredError,
                PhoneCodeInvalidError,
                SessionPasswordNeededError,
            )

            from .._internal import register_secret

            code = raw.replace(" ", "").replace("-", "")
            if len(code) != 5 or not code.isdigit():
                await reply(
                    (
                        "<h1>Code</h1><blockquote>The code must contain 5 digits. Enter it again.</blockquote>"
                        if en
                        else "<h1>Код</h1><blockquote>Код должен состоять из 5 цифр. Введите его ещё раз.</blockquote>"
                    )
                )
                return

            register_secret(code)
            client = pending.get("client")
            phone = pending.get("phone")
            if client is None or not phone:
                self._pending.pop(uid, None)
                await reply(
                    (
                        "<h1>Error</h1><blockquote>The login session was lost. Start again.</blockquote>"
                        if en
                        else "<h1>Ошибка</h1><blockquote>Сессия входа потеряна. Начните заново.</blockquote>"
                    )
                    + "\n"
                    + rich_button_row([("Sessions" if en else "К сессиям", "nx:sessions")])
                )
                return

            try:
                await client.sign_in(phone, code=code)
            except SessionPasswordNeededError:
                self._pending[uid] = {
                    "kind": "session_2fa",
                    "client": client,
                    "phone": phone,
                }
                await reply(
                    (
                        "<h1>2FA</h1><blockquote>Two-step verification is enabled. Send your password.</blockquote>"
                        if en
                        else "<h1>2FA</h1><blockquote>Включена двухэтапная аутентификация. Отправьте пароль.</blockquote>"
                    )
                )
                return
            except PhoneCodeInvalidError:
                await reply(
                    (
                        "<h1>Code</h1><blockquote>Invalid code. Enter it again.</blockquote>"
                        if en
                        else "<h1>Код</h1><blockquote>Неверный код. Введите его ещё раз.</blockquote>"
                    )
                )
                return
            except PhoneCodeExpiredError:
                with contextlib.suppress(Exception):
                    await client.send_code_request(phone)
                await reply(
                    (
                        "<h1>Code</h1><blockquote>The code expired, a new one was sent. Enter the new code.</blockquote>"
                        if en
                        else "<h1>Код</h1><blockquote>Код истёк, отправлен новый. Введите новый код.</blockquote>"
                    )
                )
                return
            except FloodWaitError as e:
                await reply(
                    f"<h1>FloodWait</h1><blockquote>{utils.escape_html(str(e))}</blockquote>"
                )
                return
            except Exception as e:
                logger.exception("Failed to sign in with code")
                with contextlib.suppress(Exception):
                    await client.disconnect()
                self._pending.pop(uid, None)
                await reply(
                    ("<h1>Error</h1>" if en else "<h1>Ошибка</h1>")
                    + "<blockquote>"
                    + utils.escape_html(str(e) or type(e).__name__)
                    + "</blockquote>"
                )
                return

            await self._finish_session_login(message, uid, client)
            return

        if kind == "session_2fa":
            from herokutl.errors import FloodWaitError, PasswordHashInvalidError

            from .._internal import register_secret

            if not raw:
                await reply(
                    (
                        "<h1>2FA</h1><blockquote>Send your password.</blockquote>"
                        if en
                        else "<h1>2FA</h1><blockquote>Отправьте пароль.</blockquote>"
                    )
                )
                return

            register_secret(raw)
            client = pending.get("client")
            phone = pending.get("phone")
            if client is None or not phone:
                self._pending.pop(uid, None)
                await reply(
                    (
                        "<h1>Error</h1><blockquote>The login session was lost. Start again.</blockquote>"
                        if en
                        else "<h1>Ошибка</h1><blockquote>Сессия входа потеряна. Начните заново.</blockquote>"
                    )
                    + "\n"
                    + rich_button_row([("Sessions" if en else "К сессиям", "nx:sessions")])
                )
                return

            try:
                await client.sign_in(phone, password=raw)
            except PasswordHashInvalidError:
                await reply(
                    (
                        "<h1>2FA</h1><blockquote>Invalid password. Try again.</blockquote>"
                        if en
                        else "<h1>2FA</h1><blockquote>Неверный пароль. Попробуйте ещё раз.</blockquote>"
                    )
                )
                return
            except FloodWaitError as e:
                await reply(
                    f"<h1>FloodWait</h1><blockquote>{utils.escape_html(str(e))}</blockquote>"
                )
                return
            except Exception as e:
                logger.exception("Failed to sign in with 2FA")
                with contextlib.suppress(Exception):
                    await client.disconnect()
                self._pending.pop(uid, None)
                await reply(
                    ("<h1>Error</h1>" if en else "<h1>Ошибка</h1>")
                    + "<blockquote>"
                    + utils.escape_html(str(e) or type(e).__name__)
                    + "</blockquote>"
                )
                return

            await self._finish_session_login(message, uid, client)
            return

    def _bot_panel(self, uid: int, notice: str = "") -> str:
        en = self._bot_lang(uid) == "en"
        username = self.inline.bot_username or ""
        modules = self._bot_modules()
        listing = ", ".join(
            f"<code>{utils.escape_html(self._bot_module_title(name))}</code>"
            for name in modules
        )
        if en:
            title = "Bot"
            status = (
                f"Bot: <code>@{utils.escape_html(username)}</code>"
                if username
                else "Bot is not connected"
            )
            mode = (
                f"Bot output enabled for modules: {listing}"
                if listing
                else "Bot output is disabled for all modules"
            )
            hint = (
                "Toggle per module: <code>.usebot &lt;module&gt;</code> or the button "
                "in the module card in <code>.help</code>. In chats with the bot, "
                "command output is sent by the bot while processes still run via the "
                "userbot. Private chats always use the userbot."
            )
            back = "Back"
        else:
            title = "Бот"
            status = (
                f"Бот: <code>@{utils.escape_html(username)}</code>"
                if username
                else "Бот не подключён"
            )
            mode = (
                f"Вывод через бота включён для модулей: {listing}"
                if listing
                else "Вывод через бота выключен для всех модулей"
            )
            hint = (
                "Переключение по модулям: <code>.usebot &lt;модуль&gt;</code> или кнопкой "
                "в карточке модуля в <code>.help</code>. В чатах с ботом вывод команд "
                "отправляет бот, а сами процессы идут через юзербот. В личных чатах "
                "команды всегда выполняет юзербот."
            )
            back = "Назад"
        parts = [
            f"<h1>{title}</h1>",
            f"<blockquote>{status}<br>{mode}<br>{hint}</blockquote>",
        ]
        if notice:
            parts.append(f"<blockquote>{utils.escape_html(notice)}</blockquote>")
        parts.append(self._back_row(back))
        return "\n".join(parts)

    async def _execute_bot_command(
        self,
        text: str,
        sender_id: int,
        chat_id: int,
        topic_id: int | None = None,
    ) -> str | None:
        raw = (text or "").strip()
        if not raw:
            return None
        bot_user = (self.inline.bot_username or "").lower()
        if bot_user:
            raw = " ".join(
                part for part in raw.split()
                if part.strip("@,.").lower() != bot_user
            ).strip()
        if not raw:
            return None
        prefixes = utils.user_prefixes(
            self._db, main.__name__, sender_id, self._client.tg_id
        )
        prefix = next(
            (p for p in sorted(prefixes, key=len, reverse=True) if raw.startswith(p)),
            None,
        )
        if not prefix:
            return None
        body = raw[len(prefix):].strip()
        if not body:
            return None
        first = body.split(maxsplit=1)[0]
        cmd = first.split("@", 1)[0].lower()
        if cmd in {"start", "menu", "settings"} and len(body.split()) == 1:
            return None
        txt, handler = self.allmodules.dispatch(cmd)
        if not handler:
            return None
        if not self._bot_module_enabled(getattr(handler, "__self__", None)):
            return None
        rest = body[len(first):]
        capture = _BotCaptureClient(self._client)
        fake = _BotCommandMessage(
            capture,
            text=f"{prefix}{txt}{rest}",
            chat_id=chat_id,
            sender_id=sender_id,
            topic_id=topic_id,
        )
        module = getattr(handler, "__self__", None)
        originals = {}
        if module is not None:
            for attr in ("client", "_client"):
                if hasattr(module, attr):
                    originals[attr] = getattr(module, attr)
                    with contextlib.suppress(Exception):
                        setattr(module, attr, capture)
        try:
            await handler(fake)
        except Exception as e:
            logger.exception("Bot command %s failed", cmd)
            return (
                "<blockquote>Ошибка выполнения команды: "
                + utils.escape_html(str(e) or type(e).__name__)
                + "</blockquote>"
            )
        finally:
            if module is not None:
                for attr, value in originals.items():
                    with contextlib.suppress(Exception):
                        setattr(module, attr, value)
        html = capture.rich_message or capture.plain_message
        if html and not capture.rich_message:
            html = f"<blockquote>{html}</blockquote>"
        return html

    def _onboarding_welcome(self, uid: int) -> str:
        if self._bot_lang(uid) == "en":
            text = (
                "<h1>Nexors</h1>"
                "<p>Welcome to Nexors!<br><br>"
                "The userbot is installed. Here, in this bot, you can configure it: "
                "language, prefix, backups and other modules. "
                "Only the owner and added owners have access.</p>"
            )
            label = "Continue"
        else:
            text = (
                "<h1>Nexors</h1>"
                "<p>Добро пожаловать в Nexors!<br><br>"
                "Юзербот установлен. Здесь, в этом боте, вы настраиваете его под себя: "
                "язык, префикс, резервные копии и остальные модули. "
                "Доступ к боту есть только у владельца и его овнеров.</p>"
            )
            label = "Продолжить"
        return text + "\n" + rich_button_row([(label, "nx:onb:lang")])

    def _done_html(self, uid: int) -> str:
        if self._bot_lang(uid) == "en":
            return (
                "<h1>Done</h1><p>The userbot is configured and ready.</p>\n"
                + rich_button_row([("Settings", "nx:menu")])
            )
        return (
            "<h1>Готово</h1><p>Юзербот настроен и готов к работе.</p>\n"
            + rich_button_row([("Настройки", "nx:menu")])
        )

    def _lang_panel(self, uid: int, onboarding: bool = False) -> str:
        suffix = ":onb" if onboarding else ""
        back_label = "Back" if self._bot_lang(uid) == "en" else "Назад"
        title = "Language" if self._bot_lang(uid) == "en" else "Язык"
        desc = (
            "Choose the interface language:"
            if self._bot_lang(uid) == "en"
            else "Выберите язык интерфейса:"
        )
        rows = [
            [
                ("Русский", f"nx:lang:set:ru{suffix}"),
                ("English", f"nx:lang:set:en{suffix}"),
            ]
        ]
        if onboarding:
            rows.append([(back_label, "nx:onb:welcome")])
        else:
            rows.append([(back_label, "nx:menu")])
        return (
            f"<h1>{title}</h1><p>{desc}</p>\n"
            + "\n".join(rich_button_row(row) for row in rows)
        )

    def _prefix_panel(self, uid: int, notice: str = "") -> str:
        en = self._bot_lang(uid) == "en"
        is_main = uid == self._client.tg_id
        prefix = self._user_prefix(uid)
        title = "Prefix" if en else "Префикс"
        if en:
            current = (
                f"Current prefix: <code>{utils.escape_html(prefix)}</code>"
                + ("" if is_main else " (personal)")
            )
        else:
            current = (
                f"Текущий префикс: <code>{utils.escape_html(prefix)}</code>"
                + ("" if is_main else " (личный)")
            )

        parts = [f"<h1>{title}</h1>", f"<p>{current}</p>"]
        if notice:
            parts.append(f"<blockquote>{utils.escape_html(notice)}</blockquote>")

        rows = []
        quick = [".", "!", "/", ",", "&"]
        rows.append(
            [
                (p, f"nx:prefix:set:{p}")
                for p in quick
            ]
        )
        custom_label = "Custom prefix" if en else "Свой префикс"
        rows.append([(custom_label, "nx:prefix:custom")])
        if not is_main:
            reset_label = "Use global" if en else "Сбросить на общий"
            rows.append([(reset_label, "nx:prefix:reset")])
        rows.append([("Back" if en else "Назад", "nx:menu")])
        parts.append("\n".join(rich_button_row(row) for row in rows))
        return "\n".join(parts)

    def _backup_panel(
        self, uid: int, onboarding: bool = False, notice: str = ""
    ) -> str:
        en = self._bot_lang(uid) == "en"
        hours = self._backup_hours()
        suffix = ":onb" if onboarding else ""
        if en:
            title = "Backups"
            current = (
                "Auto backups are disabled."
                if hours == 0
                else f"Current interval: every {hours} h."
            )
            labels = [
                ("6 h", f"nx:backup:set:6{suffix}"),
                ("12 h", f"nx:backup:set:12{suffix}"),
                ("24 h", f"nx:backup:set:24{suffix}"),
            ]
            week = ("Every week", f"nx:backup:set:168{suffix}")
            off = ("Disable", f"nx:backup:set:0{suffix}")
            back = "Back"
        else:
            title = "Бэкапы"
            current = (
                "Автобэкапы отключены."
                if hours == 0
                else f"Текущая периодичность: каждые {hours} ч."
            )
            labels = [
                ("6 ч", f"nx:backup:set:6{suffix}"),
                ("12 ч", f"nx:backup:set:12{suffix}"),
                ("24 ч", f"nx:backup:set:24{suffix}"),
            ]
            week = ("Раз в неделю", f"nx:backup:set:168{suffix}")
            off = ("Отключить", f"nx:backup:set:0{suffix}")
            back = "Назад"

        parts = [f"<h1>{title}</h1>", f"<p>{current}</p>"]
        if notice:
            parts.append(f"<blockquote>{utils.escape_html(notice)}</blockquote>")
        rows = [labels, [week], [off]]
        if onboarding:
            rows.append([(back, "nx:onb:lang")])
        else:
            rows.append([(back, "nx:menu")])
        parts.append("\n".join(rich_button_row(row) for row in rows))
        return "\n".join(parts)

    def _backup_hours(self) -> int:
        backup = self.lookup("NexorsBackupMod")
        if backup is None:
            return 0
        period = backup.get("period")
        if period in (None, False, "disabled", 0):
            return 0
        try:
            period = float(period)
        except Exception:
            return 0
        seconds = period * 3600 if period < 200 else period
        if seconds <= 0:
            return 0
        return max(1, round(seconds / 3600))

    async def _owners_html(self, uid: int) -> str:
        en = self._bot_lang(uid) == "en"
        security = self._client.dispatcher.security
        owners = list(
            dict.fromkeys(
                [self._client.tg_id]
                + [int(item) for item in (getattr(security, "_owner", []) or [])]
            )
        )
        lines = []
        rows = []
        for owner_id in owners:
            name = str(owner_id)
            with contextlib.suppress(Exception):
                entity = await self._client.get_entity(owner_id)
                first_name = getattr(entity, "first_name", "") or ""
                last_name = getattr(entity, "last_name", "") or ""
                username = getattr(entity, "username", "") or ""
                full = " ".join(part for part in (first_name, last_name) if part).strip()
                name = (
                    f"{full} (@{username})" if username and full else (f"@{username}" if username else full or str(owner_id))
                )
            marker = " (owner)" if en and owner_id == self._client.tg_id else (
                " (владелец)" if not en and owner_id == self._client.tg_id else ""
            )
            lines.append(
                f"<code>{owner_id}</code> — {utils.escape_html(name)}{marker}"
            )
            if owner_id != self._client.tg_id:
                rows.append(
                    [
                        (
                            f"Удалить {owner_id}" if not en else f"Remove {owner_id}",
                            f"nx:owners:rm:{owner_id}",
                        )
                    ]
                )

        add_label = "Add owner" if en else "Добавить овнера"
        rows.append([(add_label, "nx:owners:add")])
        rows.append([("Back" if en else "Назад", "nx:menu")])
        text = (
            "<h1>Owners</h1>" if en else "<h1>Овнеры</h1>"
        )
        desc = (
            "<p>Each owner has a personal prefix and own bot settings; they do not overwrite each other.</p>"
            if en
            else "<p>У каждого овнера свой префикс и свои настройки в боте — они не перезаписывают друг друга.</p>"
        )
        return (
            f"{text}<blockquote>{'<br>'.join(lines)}</blockquote>{desc}\n"
            + "\n".join(rich_button_row(row) for row in rows)
        )

    def _apply_prefix(self, uid: int, value: str) -> tuple[bool, str]:
        value = (value or "").strip()
        if (
            not value
            or value == "s"
            or ":" in value
            or any(char.isspace() for char in value)
            or (len(value) != 1 and not self._allow_long_prefix())
        ):
            return (
                False,
                "Некорректный префикс: один символ без пробелов (длинные префиксы — после включения allow_nonstandart_prefixes)."
                if self._bot_lang(uid) != "en"
                else "Invalid prefix: one character without spaces.",
            )
        if uid == self._client.tg_id:
            self._db.set(main.__name__, "command_prefix", value)
            self._db.set(main.__name__, "command_prefix_aliases", [])
        else:
            personal = dict(self._db.get(main.__name__, "command_prefixes", {}) or {})
            personal[str(uid)] = value
            self._db.set(main.__name__, "command_prefixes", personal)
        return True, ""

    async def _apply_prefix_text(self, message: BotInlineMessage, uid: int, text: str):
        self._pending.pop(uid, None)
        ok, error = self._apply_prefix(uid, text)
        html = (
            self._hub_html(uid)
            if ok
            else self._prefix_panel(uid, notice=error)
        )
        with contextlib.suppress(Exception):
            await self.inline.bot.send_rich_message(
                message.chat_id,
                html=html,
                message_thread_id=getattr(message, "message_thread_id", None),
            )

    async def _apply_owner_add(
        self, message: BotInlineMessage, uid: int, text: str
    ):
        security = self._client.dispatcher.security
        raw = text.strip()
        entity = None
        with contextlib.suppress(Exception):
            target = int(raw) if re.fullmatch(r"-?\d+", raw) else raw.lstrip("@")
            entity = await self._client.get_entity(target)
        if entity is None or not getattr(entity, "id", None):
            with contextlib.suppress(Exception):
                await self.inline.bot.send_message(
                    message.chat_id,
                    "Не удалось найти пользователя. Отправьте ID или @юзернейм ещё раз либо /start для отмены."
                    if self._bot_lang(uid) != "en"
                    else "User not found. Send ID or @username again or /start to cancel.",
                    message_thread_id=getattr(message, "message_thread_id", None),
                )
            return

        owners = getattr(security, "_owner", [])
        if entity.id not in owners:
            owners.append(entity.id)
            security._reload_rights(force=True)
        self._pending.pop(uid, None)
        html = await self._owners_html(uid)
        with contextlib.suppress(Exception):
            await self.inline.bot.send_rich_message(
                message.chat_id,
                html=html,
                message_thread_id=getattr(message, "message_thread_id", None),
            )

    async def _owner_remove(self, call: BotInlineCall, uid: int, target):
        security = self._client.dispatcher.security
        owners = getattr(security, "_owner", [])
        if target == self._client.tg_id or target not in owners:
            with contextlib.suppress(Exception):
                await call.answer("Нельзя удалить этот аккаунт", alert=True)
            return
        with contextlib.suppress(Exception):
            owners.remove(target)
            security._reload_rights(force=True)
        with contextlib.suppress(Exception):
            await call.answer("Овнер удалён")
        with contextlib.suppress(Exception):
            await call.edit(rich_message=await self._owners_html(uid))

    @loader.callback_handler()
    async def bot_menu_callback(self, call: BotInlineCall):
        raw = call.data
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        data = decode_button_data(raw)
        if not data.startswith("nx:"):
            return

        uid = getattr(call, "sender_id", None)
        if not uid:
            uid = getattr(getattr(call, "from_user", None), "id", None)
        if uid is None:
            with contextlib.suppress(Exception):
                uid = call.original_call.sender_id
        if not self._bot_allowed(uid):
            with contextlib.suppress(Exception):
                await call.answer("Доступно только владельцу и овнерам", alert=True)
            return

        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""

        async def answer(text: str | None = None, alert: bool = False):
            with contextlib.suppress(Exception):
                await call.answer(text or "", alert=alert)

        if action == "menu":
            await answer()
            with contextlib.suppress(Exception):
                await call.edit(rich_message=self._hub_html(uid))
            return

        if action == "close":
            await answer()
            with contextlib.suppress(Exception):
                await call.edit(
                    "<p>Меню закрыто. Напишите /start боту, чтобы открыть его снова.</p>"
                )
            return

        if action == "onb":
            sub = parts[2] if len(parts) > 2 else ""
            await answer()
            if sub == "lang":
                html = self._lang_panel(uid, onboarding=True)
            elif sub == "welcome":
                html = self._onboarding_welcome(uid)
            else:
                html = self._onboarding_welcome(uid)
            with contextlib.suppress(Exception):
                await call.edit(rich_message=html)
            return

        if action == "lang":
            if len(parts) >= 4 and parts[2] == "set":
                code = parts[3]
                onboarding = "onb" in parts[4:]
                if code not in {"ru", "en"}:
                    await answer("Недоступный язык", alert=True)
                    return
                self._set_bot_lang(uid, code)
                if uid == self._client.tg_id:
                    self._db.set(translations.__name__, "lang", code)
                    with contextlib.suppress(Exception):
                        await self.allmodules.reload_translations()
                await answer("Сохранено" if code == "ru" else "Saved")
                if onboarding:
                    with contextlib.suppress(Exception):
                        await call.edit(
                            rich_message=self._backup_panel(uid, onboarding=True)
                        )
                else:
                    with contextlib.suppress(Exception):
                        await call.edit(rich_message=self._lang_panel(uid))
                return
            await answer()
            with contextlib.suppress(Exception):
                await call.edit(rich_message=self._lang_panel(uid))
            return

        if action == "prefix":
            sub = parts[2] if len(parts) > 2 else ""
            if sub == "set" and len(parts) >= 4:
                await answer()
                ok, error = self._apply_prefix(uid, parts[3])
                with contextlib.suppress(Exception):
                    await call.edit(
                        rich_message=(
                            self._hub_html(uid)
                            if ok
                            else self._prefix_panel(uid, notice=error)
                        )
                    )
                return
            if sub == "custom":
                self._pending[uid] = {"kind": "prefix"}
                await answer()
                html = (
                    "<h1>Свой префикс</h1><p>Отправьте новый префикс одним сообщением "
                    "(один символ, например <code>.</code>).</p>\n"
                    + self._back_row()
                )
                with contextlib.suppress(Exception):
                    await call.edit(rich_message=html)
                return
            if sub == "reset":
                personal = dict(self._db.get(main.__name__, "command_prefixes", {}) or {})
                personal.pop(str(uid), None)
                self._db.set(main.__name__, "command_prefixes", personal)
                await answer("Сохранено")
                with contextlib.suppress(Exception):
                    await call.edit(rich_message=self._prefix_panel(uid))
                return
            await answer()
            with contextlib.suppress(Exception):
                await call.edit(rich_message=self._prefix_panel(uid))
            return

        if action == "backup":
            sub = parts[2] if len(parts) > 2 else ""
            if sub == "set" and len(parts) >= 4:
                onboarding = "onb" in parts[4:]
                try:
                    hours = max(0, int(parts[3]))
                except ValueError:
                    hours = 0
                backup = self.lookup("NexorsBackupMod")
                if backup is None:
                    await answer("Модуль бэкапов недоступен", alert=True)
                    return
                if hours == 0:
                    backup.set("period", "disabled")
                else:
                    backup.set("period", hours * 3600)
                    backup.set("last_backup", round(time.time()))
                    with contextlib.suppress(Exception):
                        backup.handler.start()
                await answer("Сохранено")
                if onboarding:
                    self.set("onboarded", True)
                    with contextlib.suppress(Exception):
                        await call.edit(rich_message=self._done_html(uid))
                else:
                    with contextlib.suppress(Exception):
                        await call.edit(
                            rich_message=self._backup_panel(uid, notice="Сохранено")
                        )
                return
            await answer()
            with contextlib.suppress(Exception):
                await call.edit(rich_message=self._backup_panel(uid))
            return

        if action == "cfg":
            await answer()
            cfg = self.lookup("NexorsConfigMod")
            if cfg is None:
                await answer("Модуль конфигурации недоступен", alert=True)
                return
            with contextlib.suppress(Exception):
                await cfg.open_bot_config(call)
            return

        if action == "help":
            await answer()
            help_mod = self.lookup("Help")
            if help_mod is None:
                await answer("Модуль помощи недоступен", alert=True)
                return
            with contextlib.suppress(Exception):
                ctx = help_mod._callback_message(call)
                html, _ = await help_mod._build_help_html(
                    ctx, False, False, False, "", bot_back=True
                )
                await call.edit(rich_message=html)
            return

        if action == "owners":
            sub = parts[2] if len(parts) > 2 else ""
            if uid != self._client.tg_id:
                await answer("Управление овнерами доступно только владельцу", alert=True)
                return
            if sub == "add":
                self._pending[uid] = {"kind": "owner_add"}
                await answer()
                html = (
                    "<h1>Добавить овнера</h1><p>Отправьте ID или @юзернейм пользователя одним сообщением.</p>\n"
                    + self._back_row()
                )
                with contextlib.suppress(Exception):
                    await call.edit(rich_message=html)
                return
            if sub == "rm" and len(parts) >= 4:
                try:
                    target = int(parts[3])
                except ValueError:
                    await answer("Некорректный ID", alert=True)
                    return
                await self._owner_remove(call, uid, target)
                return
            await answer()
            with contextlib.suppress(Exception):
                await call.edit(rich_message=await self._owners_html(uid))
            return

        if action == "sessions":
            sub = parts[2] if len(parts) > 2 else ""
            if sub == "add":
                if uid != self._client.tg_id:
                    await answer(
                        "Добавлять сессии может только владелец", alert=True
                    )
                    return
                await answer()
                await self._clear_pending(uid)
                self._pending[uid] = {"kind": "session_phone"}
                html = (
                    "<h1>Добавление сессии</h1>"
                    "<blockquote>Отправьте номер телефона в формате "
                    "<code>+79991234567</code>. Код придёт в Telegram на этот номер.</blockquote>\n"
                    + rich_button_row([("Назад", "nx:sessions")])
                )
                with contextlib.suppress(Exception):
                    await call.edit(rich_message=html)
                return
            await answer()
            await self._clear_pending(uid)
            with contextlib.suppress(Exception):
                await call.edit(rich_message=self._sessions_panel(uid))
            return

        if action == "restart":
            await answer()
            html = (
                "<h1>Перезагрузка</h1><p>Чтобы перезапустить юзербот, отправьте команду "
                "<code>.restart -f</code> в чате с юзерботом.</p>\n"
                + self._back_row()
            )
            with contextlib.suppress(Exception):
                await call.edit(rich_message=html)
            return

        await answer()

    async def bot_watcher(self, message: BotInlineMessage):
        uid = getattr(message, "sender_id", None) or getattr(
            getattr(message, "from_user", None), "id", None
        )
        text = (getattr(message, "text", "") or getattr(message, "raw_text", "") or "").strip()

        if not self._bot_allowed(uid):
            if text.startswith(("/start", "/menu", "/settings")):
                with contextlib.suppress(Exception):
                    await self.inline.bot.send_message(
                        message.chat_id,
                        "Доступ к настройкам юзербота есть только у владельца и его овнеров.",
                        message_thread_id=getattr(message, "message_thread_id", None),
                    )
            return

        is_private_chat = not str(message.chat_id).startswith("-")
        if not is_private_chat:
            if self._bot_modules():
                thread_id = getattr(message, "message_thread_id", None)
                html = await self._execute_bot_command(
                    text, uid, message.chat_id, topic_id=thread_id
                )
                if html:
                    with contextlib.suppress(Exception):
                        await self.inline.bot.send_rich_message(
                            message.chat_id,
                            html=html,
                            message_thread_id=thread_id,
                        )
                    with contextlib.suppress(Exception):
                        await message.delete()
            return

        if text == "/profile":
            if uid != self.client.tg_id:
                return
            await message.answer_photo(
                "https://raw.githubusercontent.com/annreya/nexors/master/assets/nexors-banner.jpg",
                caption=prepare_html_for_client(
                    self._client,
                    self.strings["profile_cmd"].format(
                        prefix=utils.escape_html(self.get_prefix()),
                        ram_usage=utils.get_ram_usage(),
                        cpu_usage=utils.get_cpu_usage(),
                        host=utils.get_named_platform(),
                    ),
                ),
                reply_markup=self.inline.generate_markup(
                    markup_obj=[
                        [
                            {
                                "text": self.strings["btn_restart"],
                                "callback": self.restart,
                                "style": "primary",
                                "args": (message,),
                                "emoji_id": "5873204392429096339",
                            }
                        ],
                        [
                            {
                                "text": self.strings["btn_reset_prefix"],
                                "callback": self.reset_prefix,
                                "style": "primary",
                                "args": (message,),
                                "emoji_id": "5870903672937911120",
                            }
                        ],
                    ]
                ),
            )
            return

        if text.startswith(("/start", "/menu", "/settings")):
            await self._clear_pending(uid)
            cfg_module = self.lookup("NexorsConfigMod")
            if cfg_module is not None and hasattr(cfg_module, "_bot_pending"):
                cfg_module._bot_pending.pop(uid, None)
            with contextlib.suppress(Exception):
                html = (
                    self._hub_html(uid)
                    if self.get("onboarded")
                    else self._onboarding_welcome(uid)
                )
                await self.inline.bot.send_rich_message(message.chat_id, html=html)
            return

        pending = self._pending.get(uid)
        if pending:
            kind = pending.get("kind")
            if kind in {"session_phone", "session_code", "session_2fa"}:
                await self._handle_session_input(message, uid, text)
                return
            if kind == "prefix":
                await self._apply_prefix_text(message, uid, text)
                return
            if kind == "owner_add":
                await self._apply_owner_add(message, uid, text)
                return

        cfg = self.lookup("NexorsConfigMod")
        if cfg is not None and hasattr(cfg, "consume_bot_input"):
            with contextlib.suppress(Exception):
                if await cfg.consume_bot_input(message):
                    return

    async def restart(self, call: InlineCall, message):
        await call.edit(self.strings["restart"])
        await self.invoke("restart", "-f", message=message, peer=self.inline.bot_id)

    async def reset_prefix(self, call: InlineCall, message):
        await message.answer(self.strings["prefix_reset"])
        self.db.set("nexors.main", "command_prefix", ".")
        self.db.set("nexors.main", "command_prefix_aliases", [])

class _BotCaptureClient:
    def __init__(self, owner_client):
        self._owner = owner_client
        self.rich_message = None
        self.plain_message = None
        self.parse_mode = "HTML"
        self.loader = getattr(owner_client, "loader", None)
        self.nexors_me = getattr(owner_client, "nexors_me", None)
        self.tg_id = getattr(owner_client, "tg_id", None)
        self.dispatcher = getattr(owner_client, "dispatcher", None)

    def __getattr__(self, name):
        return getattr(self._owner, name)

    def capture_plain(self, text):
        if text is None or self.rich_message or self.plain_message is not None:
            return
        text = str(text)
        if "<" in text and ">" in text:
            self.plain_message = text
        else:
            self.plain_message = utils.escape_html(text).replace("\n", "<br>")

    def capture_rich(self, html):
        if html:
            self.rich_message = html

    async def edit_rich_message(self, entity, message, html=None, **kwargs):
        self.capture_rich(html)
        return message

    async def send_rich_message(self, entity, html=None, **kwargs):
        self.capture_rich(html)
        return None

    async def edit_message(self, entity, message_id=None, text=None, **kwargs):
        self.capture_plain(text)
        return None

    async def send_message(self, entity, text=None, **kwargs):
        self.capture_plain(text)
        chat_id = (
            entity
            if isinstance(entity, int)
            else (
                getattr(entity, "chat_id", None)
                or getattr(entity, "id", None)
                or entity
            )
        )
        return _BotCommandMessage(
            self,
            text="" if text is None else str(text),
            chat_id=chat_id,
            sender_id=getattr(self, "tg_id", None),
        )

    async def send_file(self, entity, file=None, caption=None, **kwargs):
        self.capture_plain(caption)
        chat_id = (
            entity
            if isinstance(entity, int)
            else (
                getattr(entity, "chat_id", None)
                or getattr(entity, "id", None)
                or entity
            )
        )
        return _BotCommandMessage(
            self,
            text="" if caption is None else str(caption),
            chat_id=chat_id,
            sender_id=getattr(self, "tg_id", None),
        )

    async def delete_messages(self, *args, **kwargs):
        return True


class _BotPeer:
    def __init__(self, peer_id):
        self.id = peer_id
        self.peer_id = peer_id
        self.chat_id = peer_id
        self.title = ""
        self.username = None
        self.first_name = ""
        self.is_private = not str(peer_id).startswith("-")
        self.is_group = str(peer_id).startswith("-")
        self.is_channel = False


class _BotCommandMessage:
    def __init__(self, capture, *, text, chat_id, sender_id, topic_id=None):
        self.client = capture
        self._capture = capture
        self._bot_command_message = True
        self.peer_id = chat_id
        self.chat_id = chat_id
        self.sender_id = sender_id
        self.from_id = sender_id
        self.topic_id = topic_id
        self.id = 0
        self.message = text
        self.raw_text = text
        self.text = text
        self.out = True
        self.via_bot_id = None
        self.fwd_from = None
        self.media = None
        self.reply_to = None
        self.reply_to_msg_id = topic_id
        self.is_reply = False
        self.entities = []
        self.chat = _BotPeer(chat_id)
        self.input_chat = self.chat
        self.sender = _BotPeer(sender_id)
        self.is_private = not str(chat_id).startswith("-")
        self.is_group = str(chat_id).startswith("-")
        self.is_channel = False
        self.mentioned = True
        self.message_thread_id = topic_id

    async def edit(self, *args, **kwargs):
        rich = kwargs.get("rich_message")
        if rich:
            self._capture.capture_rich(rich)
        if args:
            self._capture.capture_plain(args[0])
        elif kwargs.get("text") is not None:
            self._capture.capture_plain(kwargs["text"])
        return self

    async def respond(self, text=None, **kwargs):
        self._capture.capture_plain(text)
        return self

    async def reply(self, text=None, **kwargs):
        return await self.respond(text, **kwargs)

    async def answer(self, text=None, **kwargs):
        return await self.respond(text, **kwargs)

    async def edit_text(self, text=None, **kwargs):
        return await self.edit(text, **kwargs)

    async def delete(self, *args, **kwargs):
        return True

    async def get_chat(self):
        return self.chat

    async def get_sender(self):
        return self.sender

    async def get_reply_message(self):
        return None
