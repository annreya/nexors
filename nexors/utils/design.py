"""Shared visual helpers for the Nexors interface.

Kept small on purpose: emoji policy, rich message buttons and a few text
utilities that all modules can reuse without importing heavy dependencies.
"""

from __future__ import annotations

import base64
import html as _html
import re

try:
    import emoji as _emoji
except Exception:  # pragma: no cover - emoji is in requirements
    _emoji = None

_CUSTOM_EMOJI = re.compile(
    r"<(?:tg-emoji|emoji)\b[^>]*>(.*?)</(?:tg-emoji|emoji)>",
    re.DOTALL | re.IGNORECASE,
)
_TAG_SPLIT = re.compile(r"(<[^>]+>)")
_EMOJI_FALLBACK = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E0-\U0001F1FF"
    "\U00002B00-\U00002BFF"
    "\U0000FE0F\U0000200D"
    "]+"
)


def is_premium_client(client) -> bool:
    """Returns True when the account behind ``client`` has Telegram Premium."""
    return bool(getattr(getattr(client, "nexors_me", None), "premium", False))


def is_premium_message(message) -> bool:
    client = getattr(message, "client", None)
    if client is None:
        inline_manager = getattr(message, "inline_manager", None)
        client = getattr(inline_manager, "_client", None)
    return is_premium_client(client)


def _strip_plain_emojis(text: str) -> str:
    if _emoji is not None:
        replace = getattr(_emoji, "replace_emoji", None)
        if callable(replace):
            try:
                return replace(text, replace="")
            except Exception:
                pass
        data = getattr(_emoji, "EMOJI_DATA", None)
        if data:
            return "".join(ch for ch in text if ch not in data)
    return _EMOJI_FALLBACK.sub("", text)


def strip_emojis_html(text: str) -> str:
    """Removes standard and custom emojis while keeping the HTML intact."""
    if not text or "<" not in text:
        return _strip_plain_emojis(text or "")

    text = _CUSTOM_EMOJI.sub(lambda match: match.group(1), text)
    parts = _TAG_SPLIT.split(text)
    for index in range(0, len(parts), 2):
        parts[index] = _strip_plain_emojis(parts[index])
    result = "".join(parts)
    result = re.sub(r"[ \t]{2,}", " ", result)
    return result.replace(" \n", "\n").replace("\n ", "\n")


def sanitize_markup(markup):
    """Drops emojis from inline keyboard button labels, recursively."""
    if isinstance(markup, dict):
        cleaned = {}
        for key, value in markup.items():
            if key == "text" and isinstance(value, str):
                cleaned[key] = strip_emojis_html(value)
            elif key in {"emoji_id", "icon"} and "text" in markup:
                continue
            elif isinstance(value, (dict, list, tuple)):
                cleaned[key] = sanitize_markup(value)
            else:
                cleaned[key] = value
        return cleaned
    if isinstance(markup, list):
        return [sanitize_markup(item) for item in markup]
    if isinstance(markup, tuple):
        return tuple(sanitize_markup(item) for item in markup)
    return markup


def prepare_html_for_client(client, text):
    if not isinstance(text, str) or not text:
        return text
    if is_premium_client(client):
        return text
    return strip_emojis_html(text)


def prepare_markup_for_client(client, markup):
    if markup is None or is_premium_client(client):
        return markup
    return sanitize_markup(markup)


def button_data(data: str) -> str:
    """Encodes callback data for Rich HTML ``<tg-button data="...">``."""
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii")


def decode_button_data(data: str) -> str:
    raw = data or ""
    try:
        padded = raw + "=" * (-len(raw) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception:
        return raw


def rich_button(label: str, data: str) -> str:
    return (
        '<tg-button type="callback_data" data="{}">{}</tg-button>'.format(
            _html.escape(button_data(data), quote=True),
            _html.escape(str(label), quote=False),
        )
    )


def rich_button_row(
    buttons: list[tuple[str, str]], align: str | None = None
) -> str:
    align_attr = f' align="{align}"' if align else ""
    return "<tg-button-row{}>{}</tg-button-row>".format(
        align_attr,
        "".join(rich_button(label, data) for label, data in buttons),
    )


def rich_button_box(
    buttons: list[tuple[str, str]], align: str | None = None
) -> str:
    """Rich button row wrapped in a blockquote so buttons look tidy."""
    return "<blockquote>{}</blockquote>".format(
        rich_button_row(buttons, align=align)
    )


def rich_switch_button(label: str, query: str) -> str:
    return (
        '<tg-button type="switch_inline_query_current_chat" query="{}">{}</tg-button>'.format(
            _html.escape(query, quote=True),
            _html.escape(str(label), quote=False),
        )
    )
