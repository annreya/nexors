# ©️ Dan Gazizullin, 2021-2023
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

# ©️ Codrago, 2024-2030
# This file is a part of Nexors Userbot
# 🌐 https://github.com/annreya/nexors
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

import contextlib
import difflib
import inspect
import logging
import os
import re
from pathlib import Path

from herokutl.tl.custom import Message

from .. import loader, main, utils
from ..inline.types import BotInlineCall, InlineCall
from ..utils.design import decode_button_data, rich_button, rich_button_row

logger = logging.getLogger(__name__)


@loader.tds
class Help(loader.Module):
    """Помощь по модулям и командам"""

    strings = {"name": "Help"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "core_emoji",
                "▪️",
                lambda: "Маркер встроенных модулей",
            ),
            loader.ConfigValue(
                "plain_emoji",
                "▪️",
                lambda: "Маркер обычных модулей",
            ),
            loader.ConfigValue(
                "empty_emoji",
                "▫️",
                lambda: "Маркер модулей без команд",
            ),
            loader.ConfigValue(
                "desc_icon",
                "",
                lambda: "Иконка описания",
            ),
            loader.ConfigValue(
                "command_emoji",
                "",
                lambda: "Иконка команды",
            ),
            loader.ConfigValue(
                "banner_url",
                None,
                lambda: self.strings["_cfg_banner_url"],
                validator=loader.validators.RandomLink(),
            ),
            loader.ConfigValue(
                "media_quote",
                False,
                lambda: self.strings["_cfg_media_quote"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "invert_media",
                False,
                lambda: self.strings["_cfg_invert_media"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "show_preview_in_help",
                True,
                lambda: self.strings["show_preview_in_help"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "rich_mode",
                True,
                lambda: self.strings["_cfg_rich_mode"],
                validator=loader.validators.Boolean(),
            ),
        )

    def _get_banner_url(self, doc: str):
        match = re.search(r"# ?meta banner: ?(.+)", doc or "")
        return match.group(1).strip() if match else None

    def _text(self, key: str, fallback: str = "") -> str:
        try:
            return self.strings[key]
        except Exception:
            return fallback or key

    def _display_name(self, module) -> str:
        try:
            return module.strings("name")
        except Exception:
            return getattr(module, "name", None) or module.__class__.__name__

    def _hidden_modules(self) -> list[str]:
        hidden = self.get("hide", [])
        if not isinstance(hidden, list):
            return []
        return [str(name).strip() for name in hidden if str(name).strip()]

    def _module_hidden_names(self, module) -> set[str]:
        names = {module.__class__.__name__}
        display_name = self._display_name(module)
        if display_name:
            names.add(display_name)
        return names

    def _is_hidden(self, module) -> bool:
        return bool(set(self._hidden_modules()) & self._module_hidden_names(module))

    def _set_hidden(self, module, hidden: bool) -> bool:
        names = self._module_hidden_names(module)
        hidden_modules = [
            name for name in self._hidden_modules() if name not in names
        ]
        if hidden:
            hidden_modules.append(module.__class__.__name__)
        self.set("hide", hidden_modules)
        return hidden

    def _toggle_hidden(self, module) -> bool:
        return self._set_hidden(module, not self._is_hidden(module))

    @staticmethod
    def _command_list(module) -> list[str]:
        names = []
        for command in (getattr(module, "commands", None) or {}).keys():
            if command not in names:
                names.append(command)
        return names

    def _commands_mono(self, commands: list[str]) -> str:
        if not commands:
            return ""
        return " · ".join(
            f"<code>{utils.escape_html(name)}</code>" for name in commands
        )

    async def _module_commands(self, message, module) -> list[str]:
        commands = []
        for name, func in (getattr(module, "commands", None) or {}).items():
            try:
                allowed = await self.allmodules.check_security(message, func)
            except Exception:
                allowed = False
            if allowed:
                commands.append(name)
        return commands

    def _panel_button(self, label: str, action: str, arg: str = "0", filter_: str = "") -> str:
        return rich_button(label, f"nh:{action}:{arg}:{filter_}")

    def _render_table(self, rows: list[tuple[str, list[str], str, str]]) -> str:
        lines = []
        for name, commands, class_name, filter_ in rows:
            button = self._panel_button(name, "mod", class_name, filter_)
            commands_html = self._commands_mono(commands)
            lines.append(
                f"<p>{button}"
                + (f" — {commands_html}" if commands_html else "")
                + "</p>"
            )
        return "\n".join(lines)

    async def _build_help_html(self, message, force: bool, only_core: bool, only_loaded: bool, filter_: str, bot_back: bool = False) -> tuple[str, dict[str, int]]:
        visible = []
        no_commands = []
        hidden_count = 0

        for mod in self.allmodules.modules:
            if not hasattr(mod, "commands"):
                continue

            class_name = mod.__class__.__name__
            if self._is_hidden(mod):
                hidden_count += 1
                if not force:
                    continue

            commands = await self._module_commands(message, mod)
            is_core = mod.__origin__.startswith("<core")
            if only_core and not is_core:
                continue
            if only_loaded and is_core:
                continue

            try:
                placeholders = utils.help_placeholders(class_name, self)
            except Exception:
                placeholders = []

            has_entries = bool(
                commands
                or placeholders
                or getattr(mod, "inline_handlers", None)
            )
            if not has_entries:
                description = (inspect.getdoc(mod) or "").strip().splitlines()
                no_commands.append(
                    (
                        self._display_name(mod),
                        is_core,
                        description[0] if description else "",
                    )
                )
                continue

            visible.append(
                (
                    self._display_name(mod),
                    commands,
                    is_core,
                    class_name,
                )
            )

        core = sorted((row for row in visible if row[2]), key=lambda row: row[0].lower())
        loaded = sorted((row for row in visible if not row[2]), key=lambda row: row[0].lower())

        core_table = self._render_table([(row[0], row[1], row[3], filter_) for row in core])
        loaded_table = self._render_table([(row[0], row[1], row[3], filter_) for row in loaded])

        header_key = "all_header"
        try:
            header = self.strings[header_key].format(len(self.allmodules.modules), 0 if force else hidden_count)
        except Exception:
            header = f"<b>Модулей: {len(self.allmodules.modules)}, скрыто: {0 if force else hidden_count}</b>"

        parts = [
            f"<h1>{self._text('name', 'Help')}</h1>",
            f"<blockquote>{header}</blockquote>",
        ]

        show_core = not only_loaded
        show_loaded = not only_core
        if show_core and core:
            parts.append(
                f"<details><summary><b>{utils.escape_html(self._text('rich_core', 'Встроенные модули'))} ({len(core)})</b></summary>"
                + core_table
                + "</details>"
            )
        if show_loaded and loaded:
            parts.append(
                f"<details><summary><b>{utils.escape_html(self._text('rich_modules', 'Модули'))} ({len(loaded)})</b></summary>"
                + loaded_table
                + "</details>"
            )
        if force and no_commands:
            unique = {}
            for name, _is_core, description in no_commands:
                unique.setdefault(name, description)
            names = sorted(unique, key=str.lower)
            items = "<br>".join(
                f"<b>{utils.escape_html(name)}</b>"
                + (
                    f" — {utils.escape_html(unique[name])}"
                    if unique[name]
                    else ""
                )
                for name in names
            )
            parts.append(
                f"<details><summary><b>{utils.escape_html(self._text('rich_no_commands', 'Без команд'))} ({len(names)})</b></summary>"
                f"<blockquote expandable>{items}</blockquote></details>"
            )
        if not core and not loaded:
            parts.append(f"<p><b>{utils.escape_html(self._text('rich_modules', 'Модули'))}</b></p>")

        partial = self.lookup("LoaderMod")
        if partial is not None and not getattr(partial, "fully_loaded", True):
            parts.append(f"<p>{self._text('partial_load')}</p>")

        if bot_back:
            parts.append(
                rich_button_row([(self._text("ui_back", "Назад"), "nx:menu")])
            )

        return "\n".join(parts), {"visible": len(visible), "hidden": hidden_count}

    async def _build_module_html(self, message, module, exact: bool, filter_: str) -> str:
        name = self._display_name(module)
        version = getattr(module, "__version__", None)
        title = f"{utils.escape_html(name)}"
        if version:
            title += f" <code>(v{'.'.join(map(str, version))})</code>"

        parts = []
        source = getattr(module, "__source__", None)
        banner = self._get_banner_url(source) if self.config["show_preview_in_help"] and source else None
        if banner:
            safe_banner = banner.replace('"', "&quot;")
            parts.append(f'<blockquote><figure><img src="{safe_banner}"/></figure></blockquote>')
        parts.append(f"<h1>{title}</h1>")

        doc = inspect.getdoc(module) or ""
        parts.append(f"<blockquote>{utils.escape_html(doc) if doc else self._text('undoc')}</blockquote>")

        commands = await self._module_commands(message, module)
        prefix = utils.escape_html(self._get_prefix(message))
        command_rows = []
        for cmd in commands:
            func = module.commands.get(cmd)
            if func is None:
                continue
            description = inspect.getdoc(func) or self._text("undoc")
            aliases = self.find_aliases(cmd)
            alias_text = ""
            if aliases:
                alias_text = " (" + ", ".join(
                    f"<code>{prefix}{utils.escape_html(alias)}</code>" for alias in aliases
                ) + ")"
            command_rows.append(
                f"<blockquote><code>{prefix}{utils.escape_html(cmd)}</code>"
                f"{alias_text} — {utils.escape_html(description)}</blockquote>"
            )
        if getattr(module, "inline_handlers", None):
            for handler_name, func in module.inline_handlers.items():
                description = inspect.getdoc(func) or self._text("undoc")
                command_rows.append(
                    f"<blockquote><code>@{utils.escape_html(self.inline.bot_username)} {utils.escape_html(handler_name)}</code> — {utils.escape_html(description)}</blockquote>"
                )

        if command_rows:
            legend = self._text("legend", "")
            parts.append(
                f"<details><summary><b>{self._text('rich_commands', 'Команды')}</b></summary>"
                + "".join(command_rows)
                + (f"<p>{legend}</p>" if legend else "")
                + "</details>"
            )
        else:
            if getattr(module, "commands", None):
                text = self._text("no_permitted_cmds", "Нет доступных команд")
            else:
                text = self._text("undoc", "Нет описания")
            parts.append(f"<blockquote>{text}</blockquote>")

        try:
            placeholders = utils.help_placeholders(module.__class__.__name__, self)
        except Exception:
            placeholders = []
        if placeholders:
            rows = "".join(
                f"<blockquote>{utils.escape_html(str(item))}</blockquote>"
                for item in placeholders
            )
            parts.append(
                f"<details><summary><b>{self._text('rich_placeholders', 'Плейсхолдеры')}</b></summary>{rows}</details>"
            )

        disabled = self._db.get(main.__name__, "disabled_modules", [])
        status = (
            self._text("ui_disabled", "Выключен")
            if module.__class__.__name__ in disabled
            else self._text("ui_enabled", "Включён")
        )
        parts.append(f"<blockquote><b>{self._text('ui_status', 'Статус')}:</b> {utils.escape_html(status)}</blockquote>")

        developer = re.search(r"# ?meta developer: ?(.+)", source or "")
        if developer:
            parts.append(f"<blockquote>{self._text('developer').format(utils.escape_html(developer.group(1).strip()))}</blockquote>")

        if not exact:
            parts.append(f"<p>{self._text('not_exact')}</p>")
        if module.__origin__.startswith("<core"):
            parts.append(f"<p>{self._text('core_notice')}</p>")

        class_name = module.__class__.__name__
        toggle_label = (
            self._text("ui_enable", "Включить")
            if class_name in disabled
            else self._text("ui_disable", "Выключить")
        )
        hide_label = (
            self._text("ui_show", "Показать")
            if self._is_hidden(module)
            else self._text("ui_hide", "Скрыть")
        )
        parts.append(
            rich_button_row(
                [
                    (
                        self._text("ui_file", "Файл"),
                        f"nh:file:{class_name}:{filter_}",
                    ),
                    (toggle_label, f"nh:toggle:{class_name}:{filter_}"),
                ]
            )
        )
        parts.append(
            rich_button_row(
                [
                    (hide_label, f"nh:hide:{class_name}:{filter_}"),
                    (
                        self._text("ui_unload", "Удалить"),
                        f"nh:unload:{class_name}:{filter_}",
                    ),
                ]
            )
        )
        stuff = self.lookup("InlineStuff")
        bot_enabled = False
        if stuff is not None and hasattr(stuff, "_bot_module_enabled"):
            try:
                bot_enabled = bool(stuff._bot_module_enabled(module))
            except Exception:
                bot_enabled = False
        bot_label = (
            self._text("ui_bot_on", "Через бота: включено")
            if bot_enabled
            else self._text("ui_bot_off", "Через бота: выключено")
        )
        parts.append(
            rich_button_row(
                [
                    (
                        bot_label,
                        f"nh:usebot:{class_name}:{filter_}",
                    ),
                ]
            )
        )
        parts.append(
            rich_button_row(
                [
                    (
                        self._text("ui_back", "Назад"),
                        f"nh:home:0:{filter_}",
                    ),
                ]
            )
        )
        return "\n".join(parts)

    def _module_file_path(self, module):
        class_name = module.__class__.__name__
        module_name = getattr(module.__class__, "__module__", "")
        short = module_name.rsplit(".", 1)[-1] if module_name else ""
        if getattr(module, "__origin__", "").startswith("<core"):
            if short:
                path = Path(loader.__file__).parent / "modules" / f"{short}.py"
                if path.is_file():
                    return path
            return None

        candidates = []
        if short:
            candidates.append(Path(loader.LOADED_MODULES_DIR) / f"{short}.py")
        candidates.append(
            Path(loader.LOADED_MODULES_DIR)
            / f"{class_name}_{getattr(self, 'tg_id', None) or self._client.tg_id}.py"
        )
        module_file = getattr(module, "__file__", None)
        if module_file:
            candidates.append(Path(module_file))

        for candidate in candidates:
            if candidate.is_file():
                return candidate

        if short:
            for entry in os.scandir(loader.LOADED_MODULES_DIR):
                if entry.is_file() and entry.name.endswith(".py") and (
                    entry.name == f"{short}.py"
                    or entry.name.startswith(f"{short}_")
                    or entry.name.startswith(f"{class_name}_")
                ):
                    return Path(entry.path)
        return None

    @staticmethod
    def _callback_target(call):
        chat_id = getattr(call, "chat_id", None)
        thread_id = getattr(call, "message_thread_id", None)
        message = getattr(call, "message", None)
        original = getattr(call, "original_call", None)
        if chat_id is None and message is not None:
            chat_id = getattr(message, "chat_id", None) or getattr(message, "peer_id", None)
        if chat_id is None and original is not None:
            chat_id = getattr(original, "chat_id", None)
        if thread_id is None and message is not None:
            thread_id = getattr(message, "message_thread_id", None) or getattr(message, "topic_id", None)
        if thread_id is None and original is not None:
            orig_message = getattr(original, "message", None)
            thread_id = getattr(orig_message, "message_thread_id", None)
        return chat_id, thread_id

    async def _send_module_file(self, call, module):
        path = self._module_file_path(module)
        if path is None:
            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_file_missing", "Файл модуля не найден"),
                    alert=True,
                )
            return

        caption = self._text(
            "ui_file_caption", "Файл модуля <b>{}</b>"
        ).format(utils.escape_html(self._display_name(module)))
        chat_id, thread_id = self._callback_target(call)
        if chat_id is None:
            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_file_failed", "Не удалось отправить файл"),
                    alert=True,
                )
            return
        kwargs = {"caption": caption}
        if thread_id is not None:
            kwargs["message_thread_id"] = thread_id
        try:
            await self.inline.bot.send_document(chat_id, str(path), **kwargs)
            with contextlib.suppress(Exception):
                await call.answer(self._text("toast_file_sent", "Файл отправлен"))
        except Exception:
            logger.exception("Failed to send module file %s", path)
            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_file_failed", "Не удалось отправить файл"),
                    alert=True,
                )

    def _get_prefix(self, message=None) -> str:
        try:
            return self.get_prefix(getattr(message, "sender_id", None))
        except Exception:
            return "."

    def _callback_message(self, call):
        proxy = getattr(call, "message", None)
        if proxy is None:
            return call
        for attr, value in (
            ("is_channel", False),
            ("is_group", False),
            ("is_private", True),
            ("peer_id", getattr(call, "chat_id", None)),
            ("out", False),
        ):
            if not hasattr(proxy, attr):
                try:
                    setattr(proxy, attr, value)
                except Exception:
                    pass
        return proxy

    async def _show_panel(self, target, html: str):
        if isinstance(target, Message):
            return await utils.answer_with_media_fallback(target, rich_message=html)
        try:
            return await target.edit(rich_message=html, reply_markup=[])
        except Exception:
            logger.debug("Failed to edit help panel, sending new one", exc_info=True)
            return await utils.answer(target, rich_message=html)

    @loader.command(
        ru_doc="[args] | Спрячет ваши модули",
        ua_doc="[args] | Сховає ваші модулі",
        de_doc="[args] | Versteckt Ihre Module",
    )
    async def helphide(self, message: Message):
        """[args] | hide your modules"""
        if not (modules := utils.get_args(message)):
            await utils.answer(
                message,
                self.strings["no_mod"].format(
                    prefix=utils.escape_html(self.get_prefix(message.sender_id))
                ),
            )
            return

        hidden, shown = [], []
        not_found = [name for name in modules if not self.lookup(name)]
        for name in modules:
            module = self.lookup(name)
            if module is None:
                continue
            class_name = module.__class__.__name__
            if self._toggle_hidden(module):
                hidden.append(class_name)
            else:
                shown.append(class_name)

        await utils.answer(
            message,
            self.strings["hidden_shown"].format(
                len(hidden),
                len(shown),
                "\n".join(f"<i>{utils.escape_html(m)}</i>" for m in hidden),
                "\n".join(f"<i>{utils.escape_html(m)}</i>" for m in shown),
            )
            + (
                self.strings["mods_not_found"].format(
                    ", ".join(f"<code>{utils.escape_html(m)}</code>" for m in not_found)
                )
                if not_found
                else ""
            ),
        )

    def find_aliases(self, command: str) -> list:
        """Find aliases for command"""
        try:
            _command = self.allmodules.commands[command]
        except Exception:
            return []
        aliases = getattr(_command, "aliases", None)
        if not aliases and (alias := getattr(_command, "alias", None)):
            aliases = [alias]
        aliases = list(aliases or [])
        aliases += [
            alias
            for alias, cmd in self.allmodules.aliases.items()
            if cmd.split()[:1] == [command] and alias not in aliases
        ]
        return aliases

    async def modhelp(self, message: Message, args: str):
        exact = True
        prefix = self.get_prefix(message.sender_id)
        if not (module := self.lookup(args)):
            if method := self.allmodules.dispatch(args.lower().strip(prefix))[1]:
                module = method.__self__
            else:
                best, ratio = max(
                    (
                        (
                            module.strings["name"],
                            difflib.SequenceMatcher(
                                None,
                                args.lower(),
                                module.strings["name"].lower(),
                            ).ratio(),
                        )
                        for module in self.allmodules.modules
                    ),
                    key=lambda x: x[1],
                    default=(None, 0),
                )
                if ratio < 0.6:
                    await utils.answer(
                        message,
                        self.strings["not_found"].format(utils.escape_html(args))
                        + (
                            self.strings["did_you_mean"].format(utils.escape_html(best))
                            if best and ratio >= 0.4
                            else ""
                        ),
                    )
                    return
                module = self.lookup(best)
                exact = False

        if isinstance(module, loader.Library):
            return await utils.answer(message, self.strings["help_lib"].format(utils.escape_html(module.name)))

        html = await self._build_module_html(message, module, exact, "")
        await self._show_panel(message, html)

    @loader.command(
        ru_doc="[модуль|команда] [-f] [-c] [-l] - Показать помощь",
        ua_doc="[модуль|команда] [-f] [-c] [-l] - Показати допомогу",
        de_doc="[modul|befehl] [-f] [-c] [-l] - Hilfe anzeigen",
    )
    async def help(self, message: Message):
        """[module|command] [-f] [-c] [-l] - Show help"""
        args = utils.get_args_raw(message)
        tokens = args.split()
        force = "-f" in tokens
        only_core = "-c" in tokens
        only_loaded = "-l" in tokens
        if only_core or only_loaded:
            force = True
        args = " ".join(t for t in tokens if t not in {"-f", "-c", "-l"})

        if args:
            await self.modhelp(message, args)
            return

        filter_parts = []
        if force:
            filter_parts.append("f")
        if only_core:
            filter_parts.append("c")
        if only_loaded:
            filter_parts.append("l")
        filter_ = "".join(filter_parts)
        html, _stats = await self._build_help_html(
            message,
            force,
            only_core,
            only_loaded,
            filter_,
            bot_back=hasattr(message, "_capture"),
        )
        await self._show_panel(message, html)

    @loader.callback_handler()
    async def help_callback(self, call: InlineCall | BotInlineCall):
        raw = call.data
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        data = decode_button_data(raw)
        if not data.startswith("nh:"):
            return

        parts = data.split(":")
        if len(parts) < 3:
            return
        action = parts[1]
        key = parts[2]
        filter_ = parts[3] if len(parts) >= 4 else ""

        ctx = self._callback_message(call)

        def find_module(key: str):
            module = self.lookup(key)
            if module is None:
                module = next(
                    (
                        m
                        for m in self.allmodules.modules
                        if m.__class__.__name__.lower() == key.lower()
                    ),
                    None,
                )
            return module

        async def rebuild_home():
            force = "f" in filter_
            only_core = "c" in filter_
            only_loaded = "l" in filter_
            html, _ = await self._build_help_html(
                ctx,
                force,
                only_core,
                only_loaded,
                filter_,
                bot_back=isinstance(call, BotInlineCall),
            )
            with contextlib.suppress(Exception):
                await self._show_panel(call, html)

        if action == "home":
            with contextlib.suppress(Exception):
                await call.answer()
            await rebuild_home()
            return

        if action == "mod":
            with contextlib.suppress(Exception):
                await call.answer()
            module = find_module(key)
            if module is None:
                await rebuild_home()
                return
            html = await self._build_module_html(ctx, module, True, filter_)
            with contextlib.suppress(Exception):
                await self._show_panel(call, html)
            return

        module = find_module(key)
        if module is None:
            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_module_missing", "Модуль не найден"),
                    alert=True,
                )
            await rebuild_home()
            return

        is_core = getattr(module, "__origin__", "").startswith("<core")

        if action == "usebot":
            stuff = self.lookup("InlineStuff")
            if stuff is None:
                with contextlib.suppress(Exception):
                    await call.answer(
                        self._text("toast_bot_unavailable", "InlineStuff не найден"),
                        alert=True,
                    )
                return
            enabled = stuff._toggle_bot_module(module)
            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_bot_on", "Через бота: включено")
                    if enabled
                    else self._text("toast_bot_off", "Через бота: выключено")
                )
            html = await self._build_module_html(ctx, module, True, filter_)
            with contextlib.suppress(Exception):
                await self._show_panel(call, html)
            return

        if action == "file":
            await self._send_module_file(call, module)
            return

        if action == "hide":
            hidden = self._toggle_hidden(module)
            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_hidden", "Модуль скрыт")
                    if hidden
                    else self._text("toast_shown", "Модуль показан")
                )
            html = await self._build_module_html(ctx, module, True, filter_)
            with contextlib.suppress(Exception):
                await self._show_panel(call, html)
            return

        if action == "toggle":
            if is_core:
                with contextlib.suppress(Exception):
                    await call.answer(
                        self._text(
                            "toast_core_locked",
                            "Основные модули нельзя выключать",
                        ),
                        alert=True,
                    )
                return

            class_name = module.__class__.__name__
            disabled = self._db.get(main.__name__, "disabled_modules", [])
            if class_name in disabled:
                disabled = [name for name in disabled if name != class_name]
                self._db.set(main.__name__, "disabled_modules", disabled)
                enabled = True
                with contextlib.suppress(Exception):
                    self.allmodules.register_commands(module)
                    self.allmodules.register_watchers(module)
                    self.allmodules.register_raw_handlers(module)
                    self.allmodules.register_inline_stuff(module)
            else:
                disabled = [*disabled, class_name]
                self._db.set(main.__name__, "disabled_modules", disabled)
                enabled = False
                with contextlib.suppress(Exception):
                    self.allmodules.unregister_commands(module, "disable")
                    self.allmodules.unregister_watchers(module, "disable")
                    self.allmodules.unregister_raw_handlers(module, "disable")
                    self.allmodules.unregister_inline_stuff(module, "disable")

            with contextlib.suppress(Exception):
                await call.answer(
                    self._text("toast_enabled", "Модуль включён")
                    if enabled
                    else self._text("toast_disabled", "Модуль выключен")
                )
            html = await self._build_module_html(ctx, module, True, filter_)
            with contextlib.suppress(Exception):
                await self._show_panel(call, html)
            return

        if action == "unload":
            if is_core:
                with contextlib.suppress(Exception):
                    await call.answer(
                        self._text(
                            "toast_core_unload", "Основные модули нельзя удалить"
                        ),
                        alert=True,
                    )
                return

            loader_mod = self.lookup("LoaderMod")
            if loader_mod is None:
                loader_mod = next(
                    (
                        m
                        for m in self.allmodules.modules
                        if m.__class__.__name__ == "LoaderMod"
                    ),
                    None,
                )
            if loader_mod is None:
                with contextlib.suppress(Exception):
                    await call.answer(
                        self._text("toast_unload_failed", "Не удалось удалить модуль"),
                        alert=True,
                    )
                return

            try:
                await loader_mod.unload_module(key)
            except Exception:
                logger.exception("Failed to unload module %s from help", key)
                with contextlib.suppress(Exception):
                    await call.answer(
                        self._text("toast_unload_failed", "Не удалось удалить модуль"),
                        alert=True,
                    )
                return

            with contextlib.suppress(Exception):
                await call.answer(self._text("toast_unloaded", "Модуль удалён"))
            await rebuild_home()
            return

    @loader.command(
        ru_doc="| Ссылка на чат помощи",
        ua_doc="| посилання для чату служби підтримки",
        de_doc="| Link zum Support-Chat",
    )
    async def support(self, message: Message):
        """| link for support chat"""
        await utils.answer(message, self.strings["offchats"])
