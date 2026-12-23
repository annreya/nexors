# ©️ Dan Gazizullin, 2021-2023
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

# ©️ Codrago, 2024-2030
# This file is a part of Nexors Userbot
# 🌐 https://github.com/annreya/nexors
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

import ast
import contextlib
import copy
import difflib
import functools
import html as _html_stdlib
import inspect
import logging
import typing
from math import ceil

from herokutl.tl.custom import Message
from herokutl.extensions import html

from .. import loader, translations, utils
from ..inline.types import BotInlineCall, InlineCall
from ..types import NexorsReplyMarkup
from ..utils.design import (
    decode_button_data,
    rich_button,
    rich_button_row,
    rich_switch_button,
)

logger = logging.getLogger(__name__)

# Everywhere in this module, we use the following naming convention:
# `obj_type` of non-core module = False
# `obj_type` of core module = True
# `obj_type` of library = "library"


ROW_SIZE = 3
NUM_ROWS = 5


class _InlineFormDraft:
    inline_message_id = None

    def __init__(self):
        self.text: str | None = None
        self.reply_markup: NexorsReplyMarkup | None = None
        self.kwargs: dict[str, typing.Any] = {}

    async def edit(
        self,
        text: str | None = None,
        reply_markup: NexorsReplyMarkup | None = None,
        *args: typing.Any,
        **kwargs: typing.Any,
    ) -> None:
        if text is None:
            text = kwargs.pop("text", None)

        if reply_markup is None and args:
            reply_markup = args[0]

        self.text = text
        self.reply_markup = reply_markup
        self.kwargs = kwargs


class _RichCall:
    """Proxy that renders config edits as rich messages in the same chat."""

    def __init__(self, config_mod: "NexorsConfigMod", call):
        object.__setattr__(self, "_config_mod", config_mod)
        object.__setattr__(self, "_call", call)

    def __getattr__(self, name):
        return getattr(self._call, name)

    async def answer(self, *args, **kwargs):
        return await self._call.answer(*args, **kwargs)

    async def delete(self, *args, **kwargs):
        return await self._call.delete(*args, **kwargs)

    async def edit(self, text=None, reply_markup=None, *args, **kwargs):
        config_mod = self._config_mod
        call = self._call
        rich_message = kwargs.pop("rich_message", None)
        if rich_message is not None:
            return await call.edit(
                rich_message=rich_message,
                reply_markup=kwargs.pop("reply_markup", None) or [],
                **kwargs,
            )
        if text is None:
            text = kwargs.pop("text", "")
        if reply_markup is None and args:
            reply_markup = args[0]
        elif reply_markup is None:
            reply_markup = kwargs.pop("reply_markup", None)
        return await config_mod._edit_rich_target(
            call,
            config_mod._rich_render(text or "", reply_markup),
        )

    async def unload(self, *args, **kwargs):
        return await self._call.unload(*args, **kwargs)


@loader.tds
class NexorsConfigMod(loader.Module):
    """Interactive configurator for Nexors Userbot"""

    strings = {"name": "nexorsConfig"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "cfg_emoji",
                "🪐",
                lambda: self.strings["_cfg_emoji"],
                validator=loader.validators.String(),
            ),
        )
        self._bot_pending: dict[int, dict[str, typing.Any]] = {}
        self._bot_tokens: dict[str, tuple[str, str, typing.Any]] = {}

    @staticmethod
    def _clone_markup_structure(value):
        if isinstance(value, list):
            return [NexorsConfigMod._clone_markup_structure(item) for item in value]
        if isinstance(value, dict):
            return {
                key: NexorsConfigMod._clone_markup_structure(item)
                for key, item in value.items()
            }
        if isinstance(value, tuple):
            return tuple(
                NexorsConfigMod._clone_markup_structure(item) for item in value
            )
        return value

    def _rich_markup_html(self, markup) -> str:
        if not markup:
            return ""
        rows = self._clone_markup_structure(
            self.inline._normalize_markup(markup)
        )
        for row in rows:
            for button in row:
                if not isinstance(button, dict):
                    continue
                if "callback" in button:
                    original = button["callback"]
                    if not getattr(original, "__nexors_rich_wrapped__", False):
                        async def wrapped(call, *args, __orig=original, **kwargs):
                            return await __orig(
                                _RichCall(self, call), *args, **kwargs
                            )

                        wrapped.__nexors_rich_wrapped__ = True
                        button["callback"] = wrapped
                if "handler" in button:
                    original = button["handler"]
                    async def wrapped_handler(call, *args, __orig=original, **kwargs):
                        return await __orig(
                            _RichCall(self, call), *args, **kwargs
                        )

                    button["handler"] = wrapped_handler

        if not self.inline.generate_markup(rows):
            return ""

        html_rows = []
        for row in rows:
            parts = []
            for button in row:
                if not isinstance(button, dict):
                    continue
                label = str(button.get("text", ""))
                if button.get("_callback_data"):
                    parts.append(rich_button(label, button["_callback_data"]))
                elif "url" in button and utils.check_url(str(button["url"])):
                    url = _html_stdlib.escape(str(button["url"]), quote=True)
                    parts.append(
                        f'<tg-button type="url" url="{url}">'
                        f'{utils.escape_html(label)}</tg-button>'
                    )
                elif "input" in button and button.get("_switch_query"):
                    switch_query = button["_switch_query"]
                    args = button.get("args", ())
                    self.inline._switch_map[switch_query] = {
                        "handler": button.get("handler"),
                        "args": tuple(args)
                        if isinstance(args, (list, tuple))
                        else (),
                        "kwargs": dict(button.get("kwargs", {}) or {}),
                        "always_allow": list(button.get("always_allow", []) or []),
                    }
                    parts.append(rich_switch_button(label, f"{switch_query} "))
                elif "switch_inline_query_current_chat" in button:
                    parts.append(
                        rich_switch_button(
                            label, button["switch_inline_query_current_chat"]
                        )
                    )
                elif "data" in button:
                    parts.append(rich_button(label, str(button["data"])))
            if parts:
                html_rows.append("<tg-button-row>" + "".join(parts) + "</tg-button-row>")
        return "\n".join(html_rows)

    def _rich_render(self, text: str | None, markup) -> str:
        body = (text or "").strip()
        buttons = self._rich_markup_html(markup)
        if body and buttons:
            return f"{body}\n{buttons}"
        return body or buttons

    async def _edit_rich_target(self, call, html: str):
        target = call._call if isinstance(call, _RichCall) else call
        if isinstance(target, (InlineCall, BotInlineCall)):
            try:
                return await target.edit(rich_message=html, reply_markup=[])
            except Exception:
                logger.debug("Rich config edit failed", exc_info=True)
        if isinstance(target, Message):
            return await utils.answer_with_media_fallback(
                target, rich_message=html, send_rich_new=True
            )
        if hasattr(target, "edit"):
            return await target.edit(rich_message=html, reply_markup=[])
        return None

    async def _close_rich_target(self, call):
        target = call._call if isinstance(call, _RichCall) else call
        if isinstance(target, BotInlineCall):
            with contextlib.suppress(Exception):
                await self.inline.bot.delete_message(
                    target.chat_id, target.message_id
                )
                return
        with contextlib.suppress(Exception):
            deleted = await target.delete()
            if deleted:
                return
        with contextlib.suppress(Exception):
            if getattr(target, "inline_message_id", None):
                await target.edit(
                    rich_message="<p>Меню закрыто.</p>", reply_markup=[]
                )

    @staticmethod
    def prep_value(value: typing.Any) -> typing.Any:
        if isinstance(value, str):
            return f"<b><code>{utils.escape_html(value.strip())}</code></b>"

        if isinstance(value, list) and value:
            return (
                "<b><code>[</code></b>\n    "
                + "\n    ".join(
                    [
                        f"<b><code>{utils.escape_html(str(item))}</code></b>"
                        for item in value
                    ]
                )
                + "\n<b><code>]</code></b>"
            )

        return f"<b><code>{utils.escape_html(value)}</code></b>"

    def hide_value(self, value: typing.Any) -> str:
        if isinstance(value, list) and value:
            return self.prep_value(["*" * len(str(i)) for i in value])

        return self.prep_value("*" * len(str(value)))

    def _get_value(self, mod: str, option: str) -> str:
        return (
            self.prep_value(self.lookup(mod).config[option])
            if (
                not self.lookup(mod).config._config[option].validator
                or self.lookup(mod).config._config[option].validator.internal_id
                != "Hidden"
            )
            else self.hide_value(self.lookup(mod).config[option])
        )

    def _get_inline_value(self, mod: str, option: str, limit: int = 2500) -> str:
        value = self._get_value(mod, option)
        if len(value) <= limit:
            return value

        plain = utils.remove_html(value)
        suffix = self.strings["value_truncated"]
        plain_limit = max(0, limit - len(suffix) - len("<b><code></code></b>"))
        return f"<b><code>{utils.escape_html(plain[:plain_limit])}</code></b>{suffix}"

    @staticmethod
    def _paginate_text_markup(
        text: str,
        page: int,
        callback: typing.Any,
    ) -> tuple[str, list[list[dict[str, typing.Any]]]]:
        parsed_text, parsed_entities = html.parse(text)
        pages = list(
            utils.smart_split(parsed_text, typing.cast(typing.Any, parsed_entities))
        )

        if len(pages) <= 1:
            return text, []

        page = min(max(page, 0), len(pages) - 1)

        row = []
        if page > 0:
            row.append({"text": "◀️", "callback": callback, "args": (page - 1,)})

        row.append(
            {"text": f"{page + 1}/{len(pages)}", "callback": callback, "args": (page,)}
        )

        if page < len(pages) - 1:
            row.append({"text": "▶️", "callback": callback, "args": (page + 1,)})

        return pages[page], [row]

    @staticmethod
    def _put_pagination_before_nav(
        reply_markup: list[list[dict[str, typing.Any]]],
        pagination: list[list[dict[str, typing.Any]]],
    ) -> list[list[dict[str, typing.Any]]]:
        if not pagination:
            return reply_markup

        return reply_markup[:-1] + pagination + reply_markup[-1:]

    def _guess_back_to_page(
        self,
        mod: str,
        option: str,
        obj_type: bool | str = False,
    ) -> dict:
        kwargs = {"obj_type": obj_type}
        cat = self.lookup(mod).config.get_category(option)
        if cat is not None:
            kwargs["category"] = cat.name
        return kwargs

    @staticmethod
    def _config_categories(instance: typing.Any) -> dict[str, list[str]]:
        return {
            category: options
            for category, options in instance.config.grouped_options().items()
            if category is not None
        }

    @staticmethod
    def _get_category_doc(instance: typing.Any, category: str) -> str:
        cat_obj = getattr(instance.config, "_categories", {}).get(category)
        return cat_obj.getdoc() if cat_obj else ""

    @staticmethod
    def _drop_empty_doc(text: str) -> str:
        return text.replace("\n<i>ℹ️ </i>", "")

    def _validation_error_text(self, error: Exception) -> str:
        text = error.args[0] if error.args else ""
        if texts := getattr(text, "translations", None):
            text = next(
                (
                    texts[lang]
                    for original_lang in self._db.get(
                        translations.__name__, "lang", "en"
                    ).split(" ")
                    for lang in translations.iter_language_codes(original_lang)
                    if lang in texts
                ),
                text,
            )

        return self.strings["validation_error"].format(utils.escape_html(str(text)))

    async def inline__set_config(
        self,
        call: InlineCall,
        query: str,
        mod: str,
        option: str,
        inline_message_id: str | None = None,
        obj_type: bool | str = False,
    ):
        try:
            self.lookup(mod).config[option] = query
        except loader.validators.ValidationError as e:
            await call.edit(
                self._validation_error_text(e),
                reply_markup={
                    "text": self.strings["try_again"],
                    "callback": self.inline__configure_option,
                    "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": option},
                },
            )
            return

        await call.edit(
            self.strings[
                "option_saved" if isinstance(obj_type, bool) else "option_saved_lib"
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                self._get_inline_value(mod, option),
            ),
            reply_markup=[
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "style": "primary",
                        "kwargs": self._guess_back_to_page(mod, option, obj_type),
                    },
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    },
                ]
            ],
            inline_message_id=inline_message_id or call.inline_message_id,
        )

    async def inline__reset_default(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        obj_type: bool | str = False,
    ):
        mod_instance = self.lookup(mod)
        mod_instance.config[option] = mod_instance.config.getdef(option)

        await call.edit(
            self.strings[
                "option_reset" if isinstance(obj_type, bool) else "option_reset_lib"
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                self._get_inline_value(mod, option),
            ),
            reply_markup=[
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "style": "primary",
                        "kwargs": self._guess_back_to_page(mod, option, obj_type),
                    },
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    },
                ]
            ],
        )

    async def inline__set_bool(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        value: bool,
        obj_type: bool | str = False,
    ):
        try:
            self.lookup(mod).config[option] = value
        except loader.validators.ValidationError as e:
            await call.edit(
                self._validation_error_text(e),
                reply_markup={
                    "text": self.strings["try_again"],
                    "callback": self.inline__configure_option,
                    "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": option},
                },
            )
            return

        validator = self.lookup(mod).config._config[option].validator
        doc = utils.escape_html(
            next(
                (
                    validator.doc[lang]
                    for original_lang in self._db.get(
                        translations.__name__, "lang", "en"
                    ).split(" ")
                    for lang in translations.iter_language_codes(original_lang)
                    if lang in validator.doc
                ),
                validator.doc["en"],
            )
        )

        await call.edit(
            self.strings[
                (
                    "configuring_option"
                    if isinstance(obj_type, bool)
                    else "configuring_option_lib"
                )
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                utils.escape_html(self.lookup(mod).config.getdoc(option)),
                self.prep_value(self.lookup(mod).config.getdef(option)),
                (
                    self.prep_value(self.lookup(mod).config[option])
                    if not validator or validator.internal_id != "Hidden"
                    else self.hide_value(self.lookup(mod).config[option])
                ),
                (
                    self.strings["typehint"].format(
                        doc,
                        eng_art="n" if doc.lower().startswith(tuple("euioay")) else "",
                    )
                    if doc
                    else ""
                ),
            ),
            reply_markup=self._generate_bool_markup(mod, option, obj_type),
        )

        await call.answer("✅")

    def _generate_bool_markup(
        self,
        mod: str,
        option: str,
        obj_type: bool | str = False,
    ) -> list:
        return [
            [
                *(
                    [
                        {
                            "text": f"❌ {self.strings['set']} False",
                            "callback": self.inline__set_bool,
                            "args": (mod, option, False),
                            "kwargs": {"obj_type": obj_type},
                        }
                    ]
                    if self.lookup(mod).config[option]
                    else [
                        {
                            "text": f"✅ {self.strings['set']} True",
                            "callback": self.inline__set_bool,
                            "args": (mod, option, True),
                            "kwargs": {"obj_type": obj_type},
                        }
                    ]
                )
            ],
            [
                *(
                    [
                        {
                            "text": self.strings["set_default_btn"],
                            "callback": self.inline__reset_default,
                            "args": (mod, option),
                            "kwargs": {"obj_type": obj_type},
                        }
                    ]
                    if self.lookup(mod).config[option]
                    != self.lookup(mod).config.getdef(option)
                    else []
                )
            ],
            [
                {
                    "text": self.strings["back_btn"],
                    "callback": self.inline__configure,
                    "args": (mod,),
                    "style": "primary",
                    "kwargs": self._guess_back_to_page(mod, option, obj_type),
                },
                {
                    "text": self.strings["close_btn"],
                    "action": "close",
                    "style": "danger",
                },
            ],
        ]

    async def inline__add_item(
        self,
        call: InlineCall,
        query: str,
        mod: str,
        option: str,
        inline_message_id: str | None = None,
        obj_type: bool | str = False,
    ):
        try:
            with contextlib.suppress(Exception):
                query = ast.literal_eval(query)

            if isinstance(query, (set, tuple)):
                query = list(query)

            if not isinstance(query, list):
                query = [query]

            self.lookup(mod).config[option] = self.lookup(mod).config[option] + query
        except loader.validators.ValidationError as e:
            await call.edit(
                self._validation_error_text(e),
                reply_markup={
                    "text": self.strings["try_again"],
                    "callback": self.inline__configure_option,
                    "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": option},
                },
            )
            return

        await call.edit(
            self.strings[
                "option_saved" if isinstance(obj_type, bool) else "option_saved_lib"
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                self._get_inline_value(mod, option),
            ),
            reply_markup=[
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "style": "primary",
                        "kwargs": self._guess_back_to_page(mod, option, obj_type),
                    },
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    },
                ]
            ],
            inline_message_id=inline_message_id or call.inline_message_id,
        )

    async def inline__remove_item(
        self,
        call: InlineCall,
        query: str,
        mod: str,
        option: str,
        inline_message_id: str | None = None,
        obj_type: bool | str = False,
    ):
        try:
            with contextlib.suppress(Exception):
                query = ast.literal_eval(query)

            if isinstance(query, (set, tuple)):
                query = list(query)

            if not isinstance(query, list):
                query = [query]

            query = list(map(str, query))

            old_config_len = len(self.lookup(mod).config[option])

            self.lookup(mod).config[option] = [
                i for i in self.lookup(mod).config[option] if str(i) not in query
            ]

            if old_config_len == len(self.lookup(mod).config[option]):
                raise loader.validators.ValidationError(
                    self.strings["remove_not_found"].format(", ".join(query))
                )
        except loader.validators.ValidationError as e:
            await call.edit(
                self._validation_error_text(e),
                reply_markup={
                    "text": self.strings["try_again"],
                    "callback": self.inline__configure_option,
                    "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": option},
                },
            )
            return

        await call.edit(
            self.strings[
                "option_saved" if isinstance(obj_type, bool) else "option_saved_lib"
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                self._get_inline_value(mod, option),
            ),
            reply_markup=[
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "style": "primary",
                        "kwargs": self._guess_back_to_page(mod, option, obj_type),
                    },
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    },
                ]
            ],
            inline_message_id=inline_message_id or call.inline_message_id,
        )

    def _generate_series_markup(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        obj_type: bool | str = False,
    ) -> list:
        return [
            [
                {
                    "text": self.strings["enter_value_btn"],
                    "input": self.strings["enter_value_desc"],
                    "handler": self.inline__set_config,
                    "args": (mod, option, call.inline_message_id),
                    "kwargs": {"obj_type": obj_type},
                }
            ],
            [
                *(
                    [
                        {
                            "text": self.strings["remove_item_btn"],
                            "input": self.strings["remove_item_desc"],
                            "handler": self.inline__remove_item,
                            "args": (mod, option, call.inline_message_id),
                            "kwargs": {"obj_type": obj_type},
                        },
                    ]
                    if self.lookup(mod).config[option]
                    else []
                ),
                {
                    "text": self.strings["add_item_btn"],
                    "input": self.strings["add_item_desc"],
                    "handler": self.inline__add_item,
                    "args": (mod, option, call.inline_message_id),
                    "kwargs": {"obj_type": obj_type},
                },
            ],
            [
                *(
                    [
                        {
                            "text": self.strings["set_default_btn"],
                            "callback": self.inline__reset_default,
                            "args": (mod, option),
                            "kwargs": {"obj_type": obj_type},
                        }
                    ]
                    if self.lookup(mod).config[option]
                    != self.lookup(mod).config.getdef(option)
                    else []
                )
            ],
            [
                {
                    "text": self.strings["back_btn"],
                    "callback": self.inline__configure,
                    "args": (mod,),
                    "style": "primary",
                    "kwargs": self._guess_back_to_page(mod, option, obj_type),
                },
                {
                    "text": self.strings["close_btn"],
                    "action": "close",
                    "style": "danger",
                },
            ],
        ]

    async def _choice_set_value(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        value: bool,
        obj_type: bool | str = False,
    ):
        try:
            self.lookup(mod).config[option] = value
        except loader.validators.ValidationError as e:
            await call.edit(
                self._validation_error_text(e),
                reply_markup={
                    "text": self.strings["try_again"],
                    "callback": self.inline__configure_option,
                    "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": option},
                },
            )
            return

        await call.edit(
            self.strings[
                "option_saved" if isinstance(obj_type, bool) else "option_saved_lib"
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                self._get_inline_value(mod, option),
            ),
            reply_markup=[
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "style": "primary",
                        "kwargs": self._guess_back_to_page(mod, option, obj_type),
                    },
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    },
                ]
            ],
        )

        await call.answer("✅")

    async def _multi_choice_set_value(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        value: bool,
        obj_type: bool | str = False,
    ):
        try:
            if value in self.lookup(mod).config._config[option].value:
                self.lookup(mod).config._config[option].value.remove(value)
            else:
                self.lookup(mod).config._config[option].value += [value]

            self.lookup(mod).config.reload()
        except loader.validators.ValidationError as e:
            await call.edit(
                self._validation_error_text(e),
                reply_markup={
                    "text": self.strings["try_again"],
                    "callback": self.inline__configure_option,
                    "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": option},
                },
            )
            return

        await self.inline__configure_option(
            call, mod=mod, config_opt=option, force_hidden=False, obj_type=obj_type
        )
        await call.answer("✅")

    def _generate_choice_markup(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        obj_type: bool | str = False,
    ) -> list:
        possible_values = list(
            self.lookup(mod)
            .config._config[option]
            .validator.validate.keywords["possible_values"]
        )
        return [
            [
                {
                    "text": self.strings["enter_value_btn"],
                    "input": self.strings["enter_value_desc"],
                    "handler": self.inline__set_config,
                    "args": (mod, option, call.inline_message_id),
                    "kwargs": {"obj_type": obj_type},
                }
            ],
            *utils.chunks(
                [
                    {
                        "text": (
                            f"{'☑️' if self.lookup(mod).config[option] == value else '⚪️'} "
                            f"{value if len(str(value)) < 20 else str(value)[:20] + '…'}"
                        ),
                        "callback": self._choice_set_value,
                        "args": (mod, option, value, obj_type),
                    }
                    for value in possible_values
                ],
                2,
            )[
                : (
                    6
                    if self.lookup(mod).config[option]
                    != self.lookup(mod).config.getdef(option)
                    else 7
                )
            ],
            [
                *(
                    [
                        {
                            "text": self.strings["set_default_btn"],
                            "callback": self.inline__reset_default,
                            "args": (mod, option),
                            "kwargs": {"obj_type": obj_type},
                        }
                    ]
                    if self.lookup(mod).config[option]
                    != self.lookup(mod).config.getdef(option)
                    else []
                )
            ],
            [
                {
                    "text": self.strings["back_btn"],
                    "callback": self.inline__configure,
                    "args": (mod,),
                    "style": "primary",
                    "kwargs": self._guess_back_to_page(mod, option, obj_type),
                },
                {
                    "text": self.strings["close_btn"],
                    "action": "close",
                    "style": "danger",
                },
            ],
        ]

    def _generate_multi_choice_markup(
        self,
        call: InlineCall,
        mod: str,
        option: str,
        obj_type: bool | str = False,
    ) -> list:
        possible_values = list(
            self.lookup(mod)
            .config._config[option]
            .validator.validate.keywords["possible_values"]
        )
        return [
            [
                {
                    "text": self.strings["enter_value_btn"],
                    "input": self.strings["enter_value_desc"],
                    "handler": self.inline__set_config,
                    "args": (mod, option, call.inline_message_id),
                    "kwargs": {"obj_type": obj_type},
                }
            ],
            *utils.chunks(
                [
                    {
                        "text": (
                            f"{'☑️' if value in self.lookup(mod).config[option] else '◻️'} "
                            f"{value if len(str(value)) < 20 else str(value)[:20] + '…'}"
                        ),
                        "callback": self._multi_choice_set_value,
                        "args": (mod, option, value, obj_type),
                    }
                    for value in possible_values
                ],
                2,
            )[
                : (
                    6
                    if self.lookup(mod).config[option]
                    != self.lookup(mod).config.getdef(option)
                    else 7
                )
            ],
            [
                *(
                    [
                        {
                            "text": self.strings["set_default_btn"],
                            "callback": self.inline__reset_default,
                            "args": (mod, option),
                            "kwargs": {"obj_type": obj_type},
                        }
                    ]
                    if self.lookup(mod).config[option]
                    != self.lookup(mod).config.getdef(option)
                    else []
                )
            ],
            [
                {
                    "text": self.strings["back_btn"],
                    "callback": self.inline__configure,
                    "args": (mod,),
                    "style": "primary",
                    "kwargs": self._guess_back_to_page(mod, option, obj_type),
                },
                {
                    "text": self.strings["close_btn"],
                    "action": "close",
                    "style": "danger",
                },
            ],
        ]

    async def inline__configure_option(
        self,
        call: InlineCall,
        page: int = 0,
        mod: str = "",
        config_opt: str = "",
        force_hidden: bool = False,
        obj_type: bool | str = False,
    ):
        module = self.lookup(mod)
        args = [
            utils.escape_html(config_opt),
            utils.escape_html(mod),
            utils.escape_non_html(module.config.getdoc(config_opt)),
            self.prep_value(module.config.getdef(config_opt)),
            (
                self.prep_value(module.config[config_opt])
                if not module.config._config[config_opt].validator
                or module.config._config[config_opt].validator.internal_id != "Hidden"
                or force_hidden
                else self.hide_value(module.config[config_opt])
            ),
        ]

        if (
            module.config._config[config_opt].validator
            and module.config._config[config_opt].validator.internal_id == "Hidden"
        ):
            additonal_button_row = (
                [
                    [
                        {
                            "text": self.strings["hide_value"],
                            "callback": self.inline__configure_option,
                            "kwargs": {
                                "obj_type": obj_type,
                                "mod": mod,
                                "config_opt": config_opt,
                                "force_hidden": False,
                            },
                        }
                    ]
                ]
                if force_hidden
                else [
                    [
                        {
                            "text": self.strings["show_hidden"],
                            "callback": self.inline__configure_option,
                            "kwargs": {
                                "obj_type": obj_type,
                                "mod": mod,
                                "config_opt": config_opt,
                                "force_hidden": True,
                            },
                        }
                    ]
                ]
            )
        else:
            additonal_button_row = []

        try:
            validator = module.config._config[config_opt].validator
            doc = utils.escape_html(
                next(
                    (
                        validator.doc[lang]
                        for original_lang in self._db.get(
                            translations.__name__, "lang", "en"
                        ).split(" ")
                        for lang in translations.iter_language_codes(original_lang)
                        if lang in validator.doc
                    ),
                    validator.doc["en"],
                )
            )
        except Exception:
            doc = None
            validator = None
            args += [""]
        else:
            args += [
                self.strings["typehint"].format(
                    doc,
                    eng_art="n" if doc.lower().startswith(tuple("euioay")) else "",
                )
            ]
            text = self._drop_empty_doc(
                self.strings[
                    (
                        "configuring_option"
                        if isinstance(obj_type, bool)
                        else "configuring_option_lib"
                    )
                ].format(*args)
            )
            text, pagination = self._paginate_text_markup(
                text,
                page,
                functools.partial(
                    self.inline__configure_option,
                    mod=mod,
                    config_opt=config_opt,
                    force_hidden=force_hidden,
                    obj_type=obj_type,
                ),
            )
            match validator.internal_id:
                case "Boolean":
                    await call.edit(
                        text,
                        reply_markup=additonal_button_row
                        + self._put_pagination_before_nav(
                            self._generate_bool_markup(mod, config_opt, obj_type),
                            pagination,
                        ),
                    )
                    return
                case "Series":
                    await call.edit(
                        text,
                        reply_markup=additonal_button_row
                        + self._put_pagination_before_nav(
                            self._generate_series_markup(
                                call, mod, config_opt, obj_type
                            ),
                            pagination,
                        ),
                    )
                    return
                case "Choice":
                    await call.edit(
                        text,
                        reply_markup=additonal_button_row
                        + self._put_pagination_before_nav(
                            self._generate_choice_markup(
                                call, mod, config_opt, obj_type
                            ),
                            pagination,
                        ),
                    )
                    return
                case "MultiChoice":
                    await call.edit(
                        text,
                        reply_markup=additonal_button_row
                        + self._put_pagination_before_nav(
                            self._generate_multi_choice_markup(
                                call, mod, config_opt, obj_type
                            ),
                            pagination,
                        ),
                    )
                    return

        text = self._drop_empty_doc(
            self.strings[
                (
                    "configuring_option"
                    if isinstance(obj_type, bool)
                    else "configuring_option_lib"
                )
            ].format(*args)
        )

        text, pagination = self._paginate_text_markup(
            text,
            page,
            functools.partial(
                self.inline__configure_option,
                mod=mod,
                config_opt=config_opt,
                force_hidden=force_hidden,
                obj_type=obj_type,
            ),
        )

        await call.edit(
            text,
            reply_markup=additonal_button_row
            + [
                [
                    {
                        "text": self.strings["enter_value_btn"],
                        "input": self.strings["enter_value_desc"],
                        "handler": self.inline__set_config,
                        "args": (mod, config_opt, call.inline_message_id),
                        "kwargs": {"obj_type": obj_type},
                    }
                ],
                [
                    {
                        "text": self.strings["set_default_btn"],
                        "callback": self.inline__reset_default,
                        "args": (mod, config_opt),
                        "kwargs": {"obj_type": obj_type},
                    }
                ],
                *pagination,
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "style": "primary",
                        "kwargs": self._guess_back_to_page(mod, config_opt, obj_type),
                    },
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    },
                ],
            ],
        )

    async def inline__configure_page(
        self,
        call: InlineCall,
        page: int = 0,
        mod: str = "",
        obj_type: bool | str = False,
        folder: str | None = None,
        category: str | None = None,
    ):
        await self.inline__configure(
            call,
            mod,
            page=page,
            obj_type=obj_type,
            folder=folder,
            category=category,
        )

    async def inline__configure(
        self,
        call: InlineCall,
        mod: str,
        page: int = 0,
        obj_type: bool | str = False,
        folder: str | None = None,
        category: str | None = None,
    ):

        module = self.lookup(mod)
        grouped = module.config.grouped_options()

        def fmt_value(option: str) -> str:
            value = self._get_inline_value(mod, option)
            if len(value) >= 200:
                value = list(utils.smart_split(*html.parse(value), 200))[0] + "..."
            return value

        close_btn = {
            "text": self.strings["close_btn"],
            "action": "close",
            "style": "danger",
        }

        if category is not None:
            params = list(grouped.get(category, []))
            option_lines = [
                f"<tg-emoji emoji-id=5253713110111365241>▫️</tg-emoji> <code>{utils.escape_html(p)}</code>: {fmt_value(p)}"
                for p in params
            ]
            options_text = (
                "\n".join(option_lines) if option_lines else self.strings["no_options"]
            )

            cat_doc = self._get_category_doc(module, category)

            cat_text = self._drop_empty_doc(
                self.strings[
                    (
                        "configuring_category"
                        if isinstance(obj_type, bool)
                        else "configuring_category_lib"
                    )
                ].format(
                    utils.escape_html(mod),
                    utils.escape_html(category),
                    utils.escape_html(cat_doc),
                    options_text,
                )
            )
            cat_text, pagination = self._paginate_text_markup(
                cat_text,
                page,
                functools.partial(
                    self.inline__configure_page,
                    mod=mod,
                    obj_type=obj_type,
                    category=category,
                ),
            )

            return await call.edit(
                cat_text,
                reply_markup=list(
                    utils.chunks(
                        [
                            {
                                "text": opt,
                                "callback": self.inline__configure_option,
                                "kwargs": {
                                    "obj_type": obj_type,
                                    "mod": mod,
                                    "config_opt": opt,
                                },
                            }
                            for opt in params
                        ],
                        2,
                    )
                )
                + pagination
                + [
                    [
                        {
                            "text": self.strings["back_btn"],
                            "callback": self.inline__configure,
                            "args": (mod,),
                            "style": "primary",
                            "kwargs": {"obj_type": obj_type},
                        },
                        close_btn,
                    ]
                ],
            )

        elif folder is not None:
            params = list(module.config)
            option_lines = [
                f"<tg-emoji emoji-id=5253713110111365241>▫️</tg-emoji> <code>{utils.escape_html(p)}</code>: {fmt_value(p)}"
                for p in params
            ]
            text = (
                "\n".join(option_lines) if option_lines else self.strings["no_options"]
            )
            text = self.strings[
                ("configuring_mod" if isinstance(obj_type, bool) else "configuring_lib")
            ].format(utils.escape_html(mod), text)
            text, pagination = self._paginate_text_markup(
                text,
                page,
                functools.partial(
                    self.inline__configure_page,
                    mod=mod,
                    obj_type=obj_type,
                    folder=folder,
                ),
            )

            return await call.edit(
                text,
                reply_markup=list(
                    utils.chunks(
                        [
                            {
                                "text": opt,
                                "callback": self.inline__configure_option,
                                "kwargs": {
                                    "obj_type": obj_type,
                                    "mod": mod,
                                    "config_opt": opt,
                                },
                            }
                            for opt in params
                        ],
                        2,
                    )
                )
                + pagination
                + [
                    [
                        {
                            "text": self.strings["back_btn"],
                            "callback": self.inline__global_config,
                            "style": "primary",
                            "kwargs": {"obj_type": obj_type},
                        },
                        close_btn,
                    ]
                ],
            )

        sections = []
        btns = []
        for section_name, section_params in grouped.items():
            if section_name is None:
                visible = [
                    p
                    for p in section_params
                    if not getattr(module.config._config.get(p), "folder", None)
                ]
                if not visible:
                    continue
                sections.append(
                    "\n".join(
                        "<tg-emoji emoji-id=5253713110111365241>▫️</tg-emoji> <code>{}</code>: {}".format(
                            utils.escape_html(p), fmt_value(p)
                        )
                        for p in visible
                    )
                )
                btns += [
                    {
                        "text": opt,
                        "callback": self.inline__configure_option,
                        "kwargs": {"obj_type": obj_type, "mod": mod, "config_opt": opt},
                    }
                    for opt in visible
                ]
            else:
                cat_lines = [
                    "∟ <tg-emoji emoji-id=5253713110111365241>▫️</tg-emoji> <code>{}</code>: {}".format(
                        utils.escape_html(p), fmt_value(p)
                    )
                    for p in section_params
                ]
                cat_text = [
                    self.strings["category_header"].format(
                        utils.escape_html(section_name)
                    ),
                    "<blockquote expandable>" + "\n".join(cat_lines),
                    "</blockquote>",
                ]
                sections.append("\n".join(cat_text))
                btns.append(
                    {
                        "text": f"📂 {section_name}",
                        "callback": self.inline__configure,
                        "args": (mod,),
                        "kwargs": {"obj_type": obj_type, "category": section_name},
                    }
                )

        text = (
            "\n".join(sections).lstrip("\n") if sections else self.strings["no_options"]
        )
        text = self.strings[
            "configuring_mod" if isinstance(obj_type, bool) else "configuring_lib"
        ].format(utils.escape_html(mod), text)
        text, pagination = self._paginate_text_markup(
            text,
            page,
            functools.partial(self.inline__configure_page, mod=mod, obj_type=obj_type),
        )

        await call.edit(
            text,
            reply_markup=list(utils.chunks(btns, 2))
            + pagination
            + [
                [
                    {
                        "text": self.strings["back_btn"],
                        "callback": self.inline__global_config,
                        "style": "primary",
                        "kwargs": {"obj_type": obj_type},
                    },
                    close_btn,
                ]
            ],
        )

    def _fuzzy_lookup_configurable(self, query: str) -> tuple[str | None, float]:
        query_lower = query.lower()
        best_score = -1.0
        best_name: str | None = None

        for mod in self.allmodules.modules:
            if not hasattr(mod, "config") or not mod.config:
                continue
            try:
                mod_name = (
                    mod.strings("name")
                    if callable(mod.strings)
                    else mod.__class__.__name__
                )
            except Exception:
                mod_name = mod.__class__.__name__

            cls_name = mod.__class__.__name__
            names = {mod_name, cls_name}
            if cls_name.endswith("Mod"):
                names.add(cls_name[:-3])

            for name in names:
                if name.lower() == query_lower:
                    return mod_name, 1.0
                score = difflib.SequenceMatcher(None, query_lower, name.lower()).ratio()
                if score > best_score:
                    best_score = score
                    best_name = mod_name

        for lib in self.allmodules.libraries:
            if not hasattr(lib, "config") or not lib.config:
                continue
            lib_name = getattr(lib, "name", lib.__class__.__name__)
            if lib_name.lower() == query_lower:
                return lib_name, 1.0
            score = difflib.SequenceMatcher(None, query_lower, lib_name.lower()).ratio()
            if score > best_score:
                best_score = score
                best_name = lib_name

        return best_name, best_score

    def _get_all_folders(self) -> dict:
        folders = {}
        for mod in self.allmodules.modules:
            if not hasattr(mod, "config") or not mod.config:
                continue
            mod_name = (
                mod.strings("name") if callable(mod.strings) else mod.__class__.__name__
            )
            module_folders = set()
            for param in mod.config:
                config_value = mod.config._config.get(param)
                if (
                    config_value
                    and hasattr(config_value, "folder")
                    and config_value.folder
                ):
                    module_folders.add(config_value.folder)

            for folder_name in module_folders:
                if folder_name not in folders:
                    folders[folder_name] = {}
                folders[folder_name][mod_name] = [p for p in mod.config]
        try:
            preset_folders = self.db.get("presets", "folders")
        except Exception:
            preset_folders = {}

        if preset_folders:
            for folder_name, mod_list in preset_folders.items():
                if folder_name not in folders:
                    folders[folder_name] = {}
                for raw_mod in mod_list:
                    for mod in self.allmodules.modules:
                        try:
                            if mod.__class__.__name__.lower() == raw_mod.lower():
                                mod_name = (
                                    mod.strings("name")
                                    if callable(mod.strings)
                                    else mod.__class__.__name__
                                )
                                if mod_name not in folders[folder_name]:
                                    folders[folder_name][mod_name] = [
                                        p for p in mod.config
                                    ]
                                break
                        except Exception:
                            continue

        return folders

    def _rich_buttons_html(self, rows: list[list[dict]]) -> str:
        if not self.inline.generate_markup(rows):
            return ""

        html_rows = []
        for row in rows:
            buttons = "".join(
                rich_button(button["text"], button["_callback_data"])
                for button in row
                if button.get("_callback_data")
            )
            if buttons:
                html_rows.append(f"<tg-button-row>{buttons}</tg-button-row>")
        return "".join(html_rows)

    def _render_choose_category_rich(self) -> str:
        rows = [
            [
                {
                    "text": self.strings["builtin"],
                    "callback": self._cfg_rich_action,
                    "args": ("core",),
                },
                {
                    "text": self.strings["external"],
                    "callback": self._cfg_rich_action,
                    "args": ("external",),
                },
            ]
        ]
        if self.allmodules.libraries and any(
            hasattr(lib, "config") for lib in self.allmodules.libraries
        ):
            rows.append(
                [
                    {
                        "text": self.strings["libraries"],
                        "callback": self._cfg_rich_action,
                        "args": ("library",),
                    }
                ]
            )

        folder_buttons = [
            {
                "text": f"📁 {folder_name}",
                "callback": self._cfg_rich_action,
                "args": ("folder", folder_name),
            }
            for folder_name in sorted(self._get_all_folders().keys())
        ]
        rows.extend(utils.chunks(folder_buttons, 2))
        rows.append(
            [
                {
                    "text": self.strings["close_btn"],
                    "callback": self._cfg_rich_action,
                    "args": ("close",),
                }
            ]
        )

        return (
            f"<p>{self.strings['choose_core']}</p>\n"
            f"{self._rich_markup_html(rows) or self._rich_buttons_html(rows)}"
        )

    def _bot_display_name(self, obj):
        try:
            if hasattr(obj, "strings") and callable(obj.strings):
                return obj.strings("name")
            return getattr(obj, "name", None) or obj.__class__.__name__
        except Exception:
            return obj.__class__.__name__

    def _bot_obj_key(self, obj):
        if isinstance(obj, loader.Library):
            return getattr(obj, "name", obj.__class__.__name__)
        return obj.__class__.__name__

    def _bot_kind_of(self, obj):
        if isinstance(obj, loader.Library):
            return "lib"
        return (
            "core"
            if getattr(obj, "__origin__", "").startswith("<core")
            else "ext"
        )

    def _bot_lookup(self, key: str):
        obj = self.lookup(key)
        if obj:
            return obj
        return next(
            (
                mod
                for mod in self.allmodules.modules
                if mod.__class__.__name__.lower() == key.lower()
            ),
            None,
        )

    def _bot_config_objects(self, kind: str):
        if kind == "lib":
            return [
                lib
                for lib in self.allmodules.libraries
                if hasattr(lib, "config") and lib.config
            ]

        items = []
        for mod in self.allmodules.modules:
            if not hasattr(mod, "config") or not mod.config:
                continue
            is_core = getattr(mod, "__origin__", "").startswith("<core")
            if kind == "core" and not is_core:
                continue
            if kind == "ext" and is_core:
                continue
            items.append(mod)
        items.sort(key=lambda m: self._bot_display_name(m).lower())
        return items

    def _bot_value_text(self, module, option: str, limit: int = 60) -> str:
        try:
            value = module.config[option]
            text = utils.escape_html(str(value))
        except Exception:
            text = "?"
        if len(text) > limit:
            text = text[:limit] + "…"
        return text

    @staticmethod
    def _bot_validator(module, option: str):
        try:
            return module.config._config[option].validator
        except Exception:
            return None

    @staticmethod
    def _bot_possible_values(module, option: str):
        validator = NexorsConfigMod._bot_validator(module, option)
        if not validator:
            return []
        try:
            return list(validator.validate.keywords["possible_values"])
        except Exception:
            pass
        for attr in ("possible_values", "values"):
            try:
                values = getattr(validator, attr, None)
                if values is not None:
                    return list(values)
            except Exception:
                continue
        return []

    def _bot_option_doc(self, module, option: str) -> str:
        try:
            return module.config.getdoc(option) or ""
        except Exception:
            return ""

    def _bot_set_value(self, module, option: str, value):
        try:
            module.config[option] = value
            return True, ""
        except Exception as error:
            return False, self._validation_error_text(error)

    def bot_root_html(self) -> str:
        rows = [[("Встроенные", "bc:list:core:0"), ("Внешние", "bc:list:ext:0")]]
        if any(
            hasattr(lib, "config") and lib.config
            for lib in self.allmodules.libraries
        ):
            rows.append([("Библиотеки", "bc:list:lib:0")])
        rows.append([("Назад", "nx:menu")])
        return (
            "<h1>Конфигурация</h1>"
            f"<p>{self.strings['choose_core']}</p>\n"
            + "\n".join(rich_button_row(row) for row in rows)
        )

    def bot_list_html(self, kind: str) -> str:
        objects = self._bot_config_objects(kind)
        parts = [
            f"<h1>{ {'core': 'Встроенные модули', 'ext': 'Внешние модули', 'lib': 'Библиотеки'}.get(kind, 'Модули') }</h1>"
        ]
        if not objects:
            parts.append("<p>В этом разделе нет модулей с настройками.</p>")
        else:
            buttons = [
                (
                    self._bot_display_name(obj),
                    f"bc:mod:{kind}:{self._bot_obj_key(obj)}:0",
                )
                for obj in objects
            ]
            parts.append(
                "\n".join(
                    rich_button_row(buttons[i : i + 2])
                    for i in range(0, len(buttons), 2)
                )
            )
        parts.append(rich_button_row([("Назад", "bc:root")]))
        return "\n".join(parts)

    def bot_module_html(
        self, kind: str, key: str, page: int = 0, notice: str = ""
    ) -> str | None:
        module = self._bot_lookup(key)
        if module is None or not hasattr(module, "config"):
            return None

        try:
            options = list(module.config.keys())
        except Exception:
            options = []

        per_page = 8
        pages = max(1, (len(options) + per_page - 1) // per_page)
        page = min(max(int(page or 0), 0), pages - 1)
        chunk = options[page * per_page : (page + 1) * per_page]

        rows = [
            [
                (
                    f"{option}: {self._bot_value_text(module, option, 40)}",
                    f"bc:opt:{kind}:{key}:{option}:{page}",
                )
            ]
            for option in chunk
        ]

        nav = []
        if page > 0:
            nav.append(("‹ Назад", f"bc:mod:{kind}:{key}:{page - 1}"))
        if page < pages - 1:
            nav.append(("Далее ›", f"bc:mod:{kind}:{key}:{page + 1}"))
        nav.append(("Назад", f"bc:list:{kind}"))
        rows.append(nav)

        doc = inspect.getdoc(module) or ""
        parts = [f"<h1>{utils.escape_html(self._bot_display_name(module))}</h1>"]
        if doc:
            parts.append(f"<blockquote>{utils.escape_html(doc)}</blockquote>")
        if notice:
            parts.append(f"<blockquote>{utils.escape_html(notice)}</blockquote>")
        parts.append("<p>Выберите параметр:</p>")
        parts.append("\n".join(rich_button_row(row) for row in rows))
        return "\n".join(parts)

    def bot_option_html(
        self,
        kind: str,
        key: str,
        option: str,
        page: int = 0,
        notice: str = "",
    ) -> str | None:
        module = self._bot_lookup(key)
        if module is None:
            return None
        try:
            if option not in module.config:
                return None
            current = module.config[option]
            default = module.config.getdef(option)
        except Exception:
            return None

        validator = self._bot_validator(module, option)
        internal_id = getattr(validator, "internal_id", None)
        doc = self._bot_option_doc(module, option)

        parts = [
            f"<h1>{utils.escape_html(option)}</h1>",
            f"<p>Модуль: <b>{utils.escape_html(self._bot_display_name(module))}</b></p>",
            "<blockquote>Текущее значение: "
            f"<code>{utils.escape_html(str(current))}</code>\n"
            "По умолчанию: "
            f"<code>{utils.escape_html(str(default))}</code></blockquote>",
        ]
        if doc:
            parts.append(f"<blockquote>{utils.escape_html(doc)}</blockquote>")
        if notice:
            parts.append(f"<blockquote>{utils.escape_html(notice)}</blockquote>")

        rows = []
        if internal_id == "Boolean":
            new_value = not bool(current)
            rows.append(
                [
                    (
                        "Выключить" if current else "Включить",
                        f"bc:setbool:{kind}:{key}:{option}:{page}:{1 if new_value else 0}",
                    )
                ]
            )
        elif internal_id in {"Choice", "MultiChoice"}:
            possible = self._bot_possible_values(module, option)
            buttons = []
            for value in possible[:20]:
                token = utils.rand(16)
                self._bot_tokens[token] = (kind, key, option, value)
                if internal_id == "MultiChoice":
                    selected = isinstance(current, list) and value in current
                    label = ("[x] " if selected else "[ ] ") + str(value)
                else:
                    label = ("• " if current == value else "  ") + str(value)
                buttons.append((label[:60], f"bc:setchoice:{token}:{page}"))
            for index in range(0, len(buttons), 2):
                rows.append(buttons[index : index + 2])

        if internal_id != "Boolean":
            rows.append([("Изменить", f"bc:input:{kind}:{key}:{option}:{page}")])
        if current != default:
            rows.append([("Сбросить", f"bc:reset:{kind}:{key}:{option}:{page}")])
        rows.append([("Назад", f"bc:mod:{kind}:{key}:{page}")])
        parts.append("\n".join(rich_button_row(row) for row in rows))
        return "\n".join(parts)

    async def open_bot_config(self, call):
        await call.edit(rich_message=self.bot_root_html())

    @loader.callback_handler()
    async def bot_config_callback(self, call: BotInlineCall):
        raw = call.data
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        data = decode_button_data(raw)
        if not data.startswith("bc:"):
            return

        uid = getattr(call, "sender_id", None)
        if not uid:
            uid = getattr(getattr(call, "from_user", None), "id", None)
        if uid is None:
            with contextlib.suppress(Exception):
                uid = call.original_call.sender_id
        security = self._client.dispatcher.security
        allowed = set(getattr(security, "_owner", []) or []) | {
            self._client.tg_id
        }
        if uid not in allowed:
            with contextlib.suppress(Exception):
                await call.answer(
                    "Доступно только владельцу и овнерам", alert=True
                )
            return

        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""

        def as_int(value: str, default: int = 0) -> int:
            return int(value) if value.isdigit() else default

        with contextlib.suppress(Exception):
            await call.answer()

        html = None
        if action == "root":
            html = self.bot_root_html()
        elif action == "list" and len(parts) >= 3:
            html = self.bot_list_html(parts[2])
        elif action == "mod" and len(parts) >= 5:
            html = self.bot_module_html(parts[2], parts[3], as_int(parts[4]))
        elif action == "opt" and len(parts) >= 6:
            html = self.bot_option_html(
                parts[2], parts[3], parts[4], as_int(parts[5])
            )
        elif action == "setbool" and len(parts) >= 7:
            kind, key, option, page = (
                parts[2],
                parts[3],
                parts[4],
                as_int(parts[5]),
            )
            module = self._bot_lookup(key)
            if module is not None:
                ok, error = self._bot_set_value(module, option, bool(int(parts[6])))
                html = self.bot_option_html(
                    kind, key, option, page, "" if ok else error
                )
        elif action == "setchoice" and len(parts) >= 4:
            token, page = parts[2], as_int(parts[3])
            item = self._bot_tokens.get(token)
            if item:
                kind, key, option, value = item
                module = self._bot_lookup(key)
                if module is not None:
                    validator = self._bot_validator(module, option)
                    if getattr(validator, "internal_id", None) == "MultiChoice":
                        current = module.config[option]
                        selected = list(current) if isinstance(current, list) else []
                        if value in selected:
                            selected.remove(value)
                        else:
                            selected.append(value)
                        value = selected
                    ok, error = self._bot_set_value(module, option, value)
                    html = self.bot_option_html(
                        kind, key, option, page, "" if ok else error
                    )
        elif action == "reset" and len(parts) >= 6:
            kind, key, option, page = (
                parts[2],
                parts[3],
                parts[4],
                as_int(parts[5]),
            )
            module = self._bot_lookup(key)
            if module is not None:
                try:
                    module.config[option] = module.config.getdef(option)
                    html = self.bot_option_html(
                        kind,
                        key,
                        option,
                        page,
                        "Сброшено к значению по умолчанию",
                    )
                except Exception as error:
                    html = self.bot_option_html(
                        kind,
                        key,
                        option,
                        page,
                        self._validation_error_text(error),
                    )
        elif action == "input" and len(parts) >= 6:
            kind, key, option, page = (
                parts[2],
                parts[3],
                parts[4],
                as_int(parts[5]),
            )
            self._bot_pending[uid] = {
                "kind": kind,
                "key": key,
                "option": option,
                "page": page,
            }
            html = self.bot_option_html(
                kind,
                key,
                option,
                page,
                "Отправьте новое значение одним сообщением в этот чат.",
            )
        elif action == "cancel":
            self._bot_pending.pop(uid, None)
            with contextlib.suppress(Exception):
                await call.edit(
                    rich_message="<p>Ввод отменён. Напишите /start боту, чтобы открыть меню.</p>\n"
                    + rich_button_row([("Назад", "nx:menu")])
                )
            return

        if html:
            with contextlib.suppress(Exception):
                await call.edit(rich_message=html)

    async def consume_bot_input(self, message) -> bool:
        uid = getattr(message, "sender_id", None)
        pending = self._bot_pending.get(uid)
        if not pending:
            return False

        text = (getattr(message, "text", "") or "").strip()
        if not text:
            return False

        module = self._bot_lookup(pending["key"])
        if module is None:
            self._bot_pending.pop(uid, None)
            return False

        ok, error = self._bot_set_value(module, pending["option"], text)
        if ok:
            self._bot_pending.pop(uid, None)
            html = self.bot_option_html(
                pending["kind"],
                pending["key"],
                pending["option"],
                pending.get("page", 0),
                "Сохранено",
            )
        else:
            html = self.bot_option_html(
                pending["kind"],
                pending["key"],
                pending["option"],
                pending.get("page", 0),
                f"Ошибка: {error}. Отправьте значение ещё раз или /start.",
            )

        if html:
            with contextlib.suppress(Exception):
                await self.inline.bot.send_rich_message(
                    message.chat_id, html=html
                )
        return True

    async def _open_standard_form(self, call, text: str, markup):
        await self._edit_rich_target(call, self._rich_render(text, markup))

    async def _cfg_rich_action(
        self, call: InlineCall, kind: str, value: str | None = None
    ):
        with contextlib.suppress(Exception):
            await call.answer()

        if kind == "close":
            await self._close_rich_target(call)
            return

        if kind == "core":
            text, markup = self._global_config_view(True, 0)
        elif kind == "external":
            text, markup = self._global_config_view(False, 0)
        elif kind == "library":
            text, markup = self._global_config_view("library", 0)
        elif kind == "folder" and value:
            text, markup = self._folder_view(value)
        else:
            return

        await self._edit_rich_target(call, self._rich_render(text, markup))

    async def inline__choose_category(self, call: Message | InlineCall):
        target = call._call if isinstance(call, _RichCall) else call
        try:
            html = self._render_choose_category_rich()
            if isinstance(target, Message):
                sent = await self.inline.form(
                    "nexors",
                    message=target,
                    rich_message=html,
                    reply_markup=[],
                    silent=True,
                    ttl=600,
                )
                if sent:
                    return sent
            elif isinstance(target, (InlineCall, BotInlineCall)):
                await self._edit_rich_target(target, html)
                return
        except Exception:
            logger.debug("Rich config root failed, using inline form", exc_info=True)
        call = target

        all_folders = self._get_all_folders()

        folder_btns = [
            {
                "text": f"📁 {folder_name}",
                "callback": self.inline__global_folder,
                "kwargs": {"folder": folder_name},
            }
            for folder_name in sorted(all_folders.keys())
        ]

        await utils.answer(
            call,
            self.strings["choose_core"],
            reply_markup=[
                [
                    {
                        "text": self.strings["builtin"],
                        "callback": self.inline__global_config,
                        "kwargs": {"obj_type": True},
                    },
                    {
                        "text": self.strings["external"],
                        "callback": self.inline__global_config,
                    },
                ],
                *(
                    [
                        [
                            {
                                "text": self.strings["libraries"],
                                "callback": self.inline__global_config,
                                "kwargs": {"obj_type": "library"},
                            }
                        ]
                    ]
                    if self.allmodules.libraries
                    and any(hasattr(lib, "config") for lib in self.allmodules.libraries)
                    else []
                ),
                *list(utils.chunks(folder_btns, 2)),
                [
                    {
                        "text": self.strings["close_btn"],
                        "action": "close",
                        "style": "danger",
                    }
                ],
            ],
        )

    async def _send_initial_config_form(
        self,
        message: Message,
        handler: typing.Callable[..., typing.Awaitable[typing.Any]],
        *args: typing.Any,
        **kwargs: typing.Any,
    ) -> None:
        draft = _InlineFormDraft()
        await handler(draft, *args, **kwargs)

        if draft.text is None:
            return

        html = self._rich_render(draft.text, draft.reply_markup)
        if not html:
            return

        await self.inline.form(
            "nexors",
            message=message,
            rich_message=html,
            reply_markup=[],
            silent=True,
            ttl=600,
        )

    def _folder_view(self, folder: str) -> tuple[str, NexorsReplyMarkup]:
        all_folders = self._get_all_folders()
        folder_options = all_folders.get(folder, {})

        btns = [
            {
                "text": f"{mod_name}",
                "callback": self.inline__configure,
                "kwargs": {"obj_type": False, "mod": mod_name, "folder": folder},
            }
            for mod_name in sorted(folder_options.keys())
        ]

        text_parts = []
        for mod_name, params in folder_options.items():
            try:
                raw_parts = []
                for param in params:
                    try:
                        raw_value = str(self.lookup(mod_name).config[param])
                        if len(raw_value) > 100:
                            raw_value = raw_value[:100] + "..."
                        raw_parts.append(
                            f"<code>{utils.escape_html(param)}</code>: <code>{utils.escape_html(raw_value)}</code>"
                        )
                    except Exception:
                        raw_parts.append(f"<code>{utils.escape_html(param)}</code>")
                text_parts.append(
                    f"<tg-emoji emoji-id=5253713110111365241>▫️</tg-emoji> <b>{utils.escape_html(mod_name)}</b>"
                )
            except Exception:
                text_parts.append(
                    f"<tg-emoji emoji-id=5253713110111365241>▫️</tg-emoji> <b>{utils.escape_html(mod_name)}</b>"
                )

        text = self.strings["configuring_folder"].format(
            utils.escape_html(folder),
            "\n".join(text_parts) if text_parts else self.strings["no_options"],
        )
        markup = list(utils.chunks(btns, 1)) + [
            [
                {
                    "text": self.strings["back_btn"],
                    "callback": self.inline__choose_category,
                    "style": "primary",
                },
                {
                    "text": self.strings["close_btn"],
                    "action": "close",
                    "style": "danger",
                },
            ]
        ]
        return text, markup

    async def inline__global_folder(
        self,
        call: InlineCall,
        folder: str,
    ):
        text, markup = self._folder_view(folder)
        await self._edit_rich_target(call, self._rich_render(text, markup))

    def _global_config_view(
        self, obj_type: bool | str, page: int = 0
    ) -> tuple[str, NexorsReplyMarkup]:
        if isinstance(obj_type, bool):
            to_config = [
                mod.strings("name")
                for mod in self.allmodules.modules
                if hasattr(mod, "config")
                and callable(mod.strings)
                and (mod.__origin__.startswith("<core") or not obj_type)
                and (not mod.__origin__.startswith("<core") or obj_type)
            ]
        else:
            to_config = [
                lib.name for lib in self.allmodules.libraries if hasattr(lib, "config")
            ]

        to_config.sort()

        kb = []
        for mod_row in utils.chunks(
            to_config[page * NUM_ROWS * ROW_SIZE : (page + 1) * NUM_ROWS * ROW_SIZE],
            3,
        ):
            kb.append(
                [
                    {
                        "text": btn,
                        "callback": self.inline__configure,
                        "args": (btn,),
                        "kwargs": {"obj_type": obj_type},
                    }
                    for btn in mod_row
                ]
            )

        if len(to_config) > NUM_ROWS * ROW_SIZE:
            kb += self.inline.build_pagination(
                callback=functools.partial(
                    self.inline__global_config, obj_type=obj_type
                ),
                total_pages=ceil(len(to_config) / (NUM_ROWS * ROW_SIZE)),
                current_page=page + 1,
            )

        kb.append(
            [
                {
                    "text": self.strings["back_btn"],
                    "callback": self.inline__choose_category,
                    "style": "primary",
                },
                {
                    "text": self.strings["close_btn"],
                    "action": "close",
                    "style": "danger",
                },
            ]
        )

        text = self.strings[
            "configure" if isinstance(obj_type, bool) else "configure_lib"
        ]
        return text, kb

    async def inline__global_config(
        self,
        call: InlineCall,
        page: int = 0,
        obj_type: bool | str = False,
    ):
        text, markup = self._global_config_view(obj_type, page)
        await self._edit_rich_target(call, self._rich_render(text, markup))

    @staticmethod
    def _get_config_obj_type(instance: typing.Any) -> bool | str:
        if isinstance(instance, loader.Library):
            return "library"

        return instance.__origin__.startswith("<core")

    def _resolve_configurable(
        self,
        query: str,
    ) -> tuple[str | None, typing.Any, bool | str | None]:
        if (instance := self.lookup(query)) and hasattr(instance, "config"):
            return query, instance, self._get_config_obj_type(instance)

        fuzzy_name, score = self._fuzzy_lookup_configurable(query)
        if score < 0.6:
            return None, None, None

        if fuzzy_name and (instance := self.lookup(fuzzy_name)):
            if hasattr(instance, "config") and instance.config:
                return fuzzy_name, instance, self._get_config_obj_type(instance)

        return None, None, None

    @staticmethod
    def _category_option(
        instance: typing.Any,
        category: str,
        option: str,
    ) -> str | None:
        if option in NexorsConfigMod._config_categories(instance).get(category, []):
            return option

        return None

    def _parse_config_update(
        self,
        instance: typing.Any,
        raw: str,
        reply_text: str | None = None,
        first_part: bool = False,
    ) -> tuple[str, str] | None:
        if first_part:
            split = raw.split(maxsplit=3)
            if len(split) >= 4:
                _, category, option, value = split
                if config_opt := self._category_option(instance, category, option):
                    return config_opt, value

            split = raw.split(maxsplit=2)
            if len(split) >= 3 and split[1] in instance.config:
                return split[1], split[2]

            if len(split) == 2 and reply_text and split[1] in instance.config:
                return split[1], reply_text

            if (
                len(split) == 3
                and reply_text
                and (config_opt := self._category_option(instance, split[1], split[2]))
            ):
                return config_opt, reply_text

            return None

        split = raw.split(maxsplit=2)
        if len(split) >= 3:
            category, option, value = split
            if config_opt := self._category_option(instance, category, option):
                return config_opt, value

        split = raw.split(maxsplit=1)
        if len(split) >= 2:
            return split[0], split[1]

        return None

    def _no_option_text(self, mod: str, instance: typing.Any, option: str) -> str:
        return self.strings["no_option"].format(
            mod=utils.escape_html(mod),
            opt=utils.escape_html(option),
            options=", ".join(
                f"<code>{utils.escape_html(key)}</code>"
                for key in instance.config.keys()
            ),
        )

    async def _apply_config_updates(
        self,
        message: Message,
        mod: str,
        instance: typing.Any,
        first_update: tuple[str, str],
        parts: list[str],
    ) -> None:
        lines = []

        def saved_and(error: str) -> str:
            # Show what was already saved before the failed part of `&&` chain
            return "\n\n".join(["\n".join(lines), error]) if lines else error

        def save_line(option: str) -> str:
            return self.strings[
                (
                    "option_saved"
                    if isinstance(instance, loader.Module)
                    else "option_saved_lib"
                )
            ].format(
                utils.escape_html(option),
                utils.escape_html(mod),
                self._get_value(mod, option),
            )

        for option, value in [first_update]:
            if option not in instance.config:
                await utils.answer(message, self._no_option_text(mod, instance, option))
                return

            try:
                instance.config[option] = value
            except loader.validators.ValidationError as e:
                await utils.answer(message, self._validation_error_text(e))
                return

            lines.append(save_line(option))

        for part in parts:
            update = self._parse_config_update(instance, part)
            if update is None:
                await utils.answer(
                    message,
                    saved_and(self.strings["args"].format(utils.escape_html(part))),
                )
                return

            option, value = update
            if option not in instance.config:
                await utils.answer(
                    message, saved_and(self._no_option_text(mod, instance, option))
                )
                return

            try:
                instance.config[option] = value
            except loader.validators.ValidationError as e:
                await utils.answer(message, saved_and(self._validation_error_text(e)))
                return

            lines.append(save_line(option))

        await utils.answer(message, "\n".join(lines))

    async def _configcmd_impl(self, message: Message):
        raw = utils.get_args_raw(message).strip()
        args_s = raw.split()

        if not args_s:
            await self.inline__choose_category(message)
            return

        mod_name, instance, obj_type = self._resolve_configurable(args_s[0])
        if not mod_name or not instance or obj_type is None:
            fuzzy_name, _ = self._fuzzy_lookup_configurable(args_s[0])
            if not fuzzy_name:
                await self.inline__choose_category(message)
                return

            await utils.answer(
                message,
                self.strings["no_mod"].format(
                    utils.escape_html(args_s[0]),
                    utils.escape_html(fuzzy_name),
                ),
            )
            return

        parts = [part.strip() for part in raw.split("&&") if part.strip()]
        reply = await message.get_reply_message()
        reply_text = reply.raw_text if reply and reply.raw_text else None
        first_update = self._parse_config_update(
            instance,
            parts[0],
            reply_text=reply_text,
            first_part=True,
        )

        if first_update is not None:
            await self._apply_config_updates(
                message,
                mod_name,
                instance,
                first_update,
                parts[1:],
            )
            return

        if len(args_s) == 1:
            await self._send_initial_config_form(
                message,
                self.inline__configure,
                mod_name,
                obj_type=obj_type,
            )
            return

        if args_s[1] in instance.config.keys():
            await self._send_initial_config_form(
                message,
                self.inline__configure_option,
                mod=mod_name,
                config_opt=args_s[1],
                obj_type=obj_type,
            )
            return

        if args_s[1] in self._config_categories(instance):
            if len(args_s) >= 3 and (
                config_opt := self._category_option(instance, args_s[1], args_s[2])
            ):
                await self._send_initial_config_form(
                    message,
                    self.inline__configure_option,
                    mod=mod_name,
                    config_opt=config_opt,
                    obj_type=obj_type,
                )
                return

            if len(args_s) >= 3:
                await utils.answer(
                    message,
                    self.strings["no_cat_option"].format(
                        utils.escape_html(args_s[1]),
                        utils.escape_html(args_s[2]),
                    ),
                )
                return

            await self._send_initial_config_form(
                message,
                self.inline__configure,
                mod_name,
                obj_type=obj_type,
                category=args_s[1],
            )
            return

        await utils.answer(message, self._no_option_text(mod_name, instance, args_s[1]))

    @loader.command(aliases=["cfg", "fcfg"])
    async def configcmd(self, message: Message):
        await self._configcmd_impl(message)
