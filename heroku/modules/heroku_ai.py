# ©️ Codrago, 2024-2030
# This file is a part of nexors Userbot
# 🌐 https://github.com/annreya/nexors
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

import json
import logging
import os

import aiohttp

from herokutl.tl.types import Message

from .. import loader, utils

logger = logging.getLogger(__name__)

AI_SYSTEM_PROMPT = (
    "Ты — умный и точный ИИ-ассистент, встроенный в Telegram-юзбот nexors. "
    "Отвечай по делу и на языке пользователя; если не уверен — честно скажи. "
    "Не выдумывай факты и API. Учитывай предыдущие сообщения диалога в этом чате. "
    "Если в запросе есть блок «Сообщение, на которое отвечает пользователь», "
    "прочитай это сообщение и учти его в ответе; если отдельного вопроса нет — "
    "ответь на это сообщение по существу."
)

REVIEW_SYSTEM_PROMPT = (
    "Ты — эксперт по безопасности Telegram-юзерботов (nexors-совместимые "
    "Python-модули). Проанализируй код модуля на вредоносное поведение: "
    "кража сессий/токенов/паролей/файлов пользователя, отправка данных на "
    "сторонние серверы, обфусцированный код и exec/eval, скачивание и запуск "
    "внешнего кода, массовая рассылка/спам, самораспространение, удаление или "
    "шифрование файлов, майнинг, скрытая слежка, обход разрешений. Не проверяй "
    "синтаксис и не сообщай об ошибках кода — это делает компилятор. Верни "
    "СТРОГО валидный JSON без markdown и без комментариев: "
    '{"malicious": true или false, "reason": "краткая причина на русском", '
    '"errors": ""}. Если вредоносного поведения нет — malicious=false, '
    "reason пустая строка."
)

FIX_SYSTEM_PROMPT = (
    "Ты исправляешь Python-модуль для nexors-совместимого юзербота. Верни "
    "ТОЛЬКО исправленный код модуля без markdown-разметки и без пояснений. "
    "Сохрани класс модуля, декораторы @loader.command, strings, "
    "meta-комментарии и исходную функциональность. Исправь указанную ошибку "
    "и совместимость с loader.Module / utils."
)

MAX_HISTORY_MESSAGES = 12
HISTORY_MESSAGE_CHARS = 2000
REPLY_CHARS = 3500
MAX_SOURCE_CHARS = 120_000

RESET_WORDS = {"сброс", "очистить", "забудь", "reset", "clear"}

API_KEY_ENV = (
    "HETOR_AI_API_KEY",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
)
BASE_URL_ENV = ("HETOR_AI_URL", "OPENAI_BASE_URL")
MODEL_ENV = (
    "HETOR_AI_MODEL",
    "OPENAI_MODEL",
    "DEEPSEEK_MODEL",
    "OPENROUTER_MODEL",
    "GROQ_MODEL",
    "GEMINI_MODEL",
)


def _env(*names: str) -> str:
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _clip_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def _is_local_endpoint(url: str) -> bool:
    url = url.lower()
    return any(
        part in url
        for part in ("127.0.0.1", "localhost", "0.0.0.0", "::1", "192.168.", "10.0.")
    )


def _parse_review(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        try:
            data = json.loads(text[start : end + 1])
        except Exception:
            data = None

        if isinstance(data, dict):
            malicious = data.get("malicious")
            if isinstance(malicious, str):
                malicious = malicious.strip().lower() in {"true", "yes", "да"}
            errors = data.get("errors")
            if isinstance(errors, list):
                errors = "; ".join(str(item) for item in errors if item)
            return {
                "malicious": bool(malicious),
                "reason": str(data.get("reason") or "").strip(),
                "errors": str(errors or "").strip(),
            }

    lower = text.lower()
    return {
        "malicious": '"malicious": true' in lower or '"malicious":true' in lower,
        "reason": text[:300],
        "errors": "",
    }


def _extract_code(response: str) -> str:
    text = (response or "").strip()
    if "```" not in text:
        return text

    after = text.split("```", 1)[1]
    newline = after.find("\n")
    body = after[newline + 1 :] if newline >= 0 else after
    if "```" in body:
        body = body.rsplit("```", 1)[0]
    return body.strip()


@loader.tds
class HerokuAiMod(loader.Module):
    """Встроенный ИИ-помощник nexors"""

    strings = {"name": "AI"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "enabled",
                True,
                lambda: self.strings["_cfg_enabled"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "base_url",
                "",
                lambda: self.strings["_cfg_base_url"],
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "api_key",
                "",
                lambda: self.strings["_cfg_api_key"],
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "model",
                "",
                lambda: self.strings["_cfg_model"],
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "memory",
                True,
                lambda: self.strings["_cfg_memory"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "check_malicious",
                False,
                lambda: self.strings["_cfg_check_malicious"],
                validator=loader.validators.Boolean(),
            ),
            loader.ConfigValue(
                "fix_errors",
                False,
                lambda: self.strings["_cfg_fix_errors"],
                validator=loader.validators.Boolean(),
            ),
        )

    def _resolve_ai(self) -> dict | None:
        if not self.config["enabled"]:
            return None

        api_key = (self.config["api_key"] or "").strip() or _env(*API_KEY_ENV)
        explicit_base = (self.config["base_url"] or "").strip() or _env(*BASE_URL_ENV)
        if not explicit_base:
            if (os.environ.get("OPENROUTER_API_KEY") or "").strip():
                explicit_base = "https://openrouter.ai/api/v1"
            elif (os.environ.get("GROQ_API_KEY") or "").strip():
                explicit_base = "https://api.groq.com/openai/v1"
            elif (os.environ.get("GEMINI_API_KEY") or "").strip():
                explicit_base = (
                    "https://generativelanguage.googleapis.com/v1beta/openai"
                )

        if explicit_base:
            base = explicit_base
        elif not api_key:
            base = "http://127.0.0.1:11434/v1"
        elif (os.environ.get("DEEPSEEK_API_KEY") or "").strip() and not (
            os.environ.get("OPENAI_API_KEY") or ""
        ).strip():
            base = "https://api.deepseek.com/v1"
        else:
            base = "https://api.openai.com/v1"

        base = base.strip().rstrip("/")
        if _is_local_endpoint(base) and not api_key:
            api_key = "local"
        if not api_key:
            return None

        endpoint = (
            base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        )
        model = (self.config["model"] or "").strip() or _env(*MODEL_ENV)
        if not model:
            if _is_local_endpoint(base):
                model = "qwen2.5-1.5b-instruct"
            elif "deepseek.com" in endpoint:
                model = "deepseek-chat"
            elif "openrouter.ai" in endpoint:
                model = "deepseek/deepseek-chat-v3-0324:free"
            elif "groq.com" in endpoint:
                model = "llama-3.3-70b-versatile"
            elif "generativelanguage.googleapis.com" in endpoint:
                model = "gemini-2.0-flash"
            else:
                model = "gpt-4o-mini"

        return {"endpoint": endpoint, "api_key": api_key, "model": model}

    async def _request_messages(
        self,
        messages: list[dict],
        max_tokens: int = 1400,
        temperature: float = 0.4,
    ) -> str:
        settings = self._resolve_ai()
        if settings is None:
            raise RuntimeError("ИИ не настроен")

        headers = {"Content-Type": "application/json"}
        if settings["api_key"] not in ("", "local"):
            headers["Authorization"] = f"Bearer {settings['api_key']}"

        body = {
            "model": settings["model"],
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }

        timeout = aiohttp.ClientTimeout(total=90)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    settings["endpoint"], json=body, headers=headers
                ) as response:
                    status = response.status
                    raw = await response.text()
        except Exception as exc:
            raise RuntimeError(f"сетевая ошибка: {exc}") from exc

        if status >= 400:
            detail = raw[:300]
            try:
                payload = json.loads(raw)
                detail = (
                    (payload.get("error") or {}).get("message")
                    if isinstance(payload, dict)
                    else None
                ) or detail
            except Exception:
                pass
            raise RuntimeError(f"HTTP {status}: {detail}")

        try:
            payload = json.loads(raw)
        except Exception as exc:
            raise RuntimeError(f"некорректный ответ ИИ: {exc}") from exc

        content = ""
        if isinstance(payload, dict):
            try:
                content = payload["choices"][0]["message"]["content"] or ""
            except Exception:
                content = ""
            if not content:
                content = payload.get("output_text") or payload.get("response") or ""

        if not str(content).strip():
            raise RuntimeError("ИИ вернул пустой ответ")
        return str(content)

    def is_configured(self) -> bool:
        return self._resolve_ai() is not None

    def malicious_check_enabled(self) -> bool:
        return bool(self.config["check_malicious"]) and self.is_configured()

    def fix_errors_enabled(self) -> bool:
        return bool(self.config["fix_errors"]) and self.is_configured()

    async def review_code(self, source: str, file_name: str) -> dict | None:
        if not self.malicious_check_enabled():
            return None

        source = (source or "")[:MAX_SOURCE_CHARS]
        messages = [
            {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Файл: {file_name}\n\n```python\n{source}\n```",
            },
        ]
        try:
            response = await self._request_messages(messages, 700, 0.05)
        except Exception:
            logger.debug("AI module review failed", exc_info=True)
            return None

        return _parse_review(response)

    async def fix_code(self, source: str, error: str) -> str | None:
        if not self.fix_errors_enabled():
            return None

        source = (source or "")[:MAX_SOURCE_CHARS]
        messages = [
            {"role": "system", "content": FIX_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Ошибка:\n{error}\n\nКод модуля:\n```python\n{source}\n```",
            },
        ]
        try:
            response = await self._request_messages(messages, 8192, 0.05)
        except Exception:
            logger.debug("AI module fix failed", exc_info=True)
            return None

        return _extract_code(response) or None

    def _history_key(self, chat_id: int) -> str:
        return str(chat_id)

    def _history(self) -> dict:
        history = self.get("history", {})
        return history if isinstance(history, dict) else {}

    def _load_history(self, chat_id: int) -> list[dict]:
        items = self._history().get(self._history_key(chat_id), [])
        return [
            item
            for item in items
            if isinstance(item, dict)
            and item.get("role") in {"user", "assistant"}
            and str(item.get("content") or "").strip()
        ]

    def _save_history(self, chat_id: int, items: list[dict]):
        history = self._history()
        history[self._history_key(chat_id)] = items[-MAX_HISTORY_MESSAGES:]
        if len(history) > 100:
            for key in list(history.keys())[:-100]:
                history.pop(key, None)
        self.set("history", history)

    def _clear_history(self, chat_id: int):
        history = self._history()
        history.pop(self._history_key(chat_id), None)
        self.set("history", history)

    @staticmethod
    def _build_user_content(reply: str | None, prompt: str) -> str:
        content = ""
        reply = (reply or "").strip()
        if reply:
            content += (
                "Сообщение, на которое отвечает пользователь:\n"
                + _clip_text(reply, REPLY_CHARS)
                + "\n\n"
            )
        prompt = (prompt or "").strip()
        if not prompt and reply:
            content += "Запрос пользователя: ответь на это сообщение по существу."
        elif prompt:
            content += "Запрос пользователя:\n" + prompt
        return content

    async def _fetch_reply_context(self, message: Message) -> str | None:
        if not getattr(message, "reply_to_msg_id", None):
            return None
        try:
            reply = await message.get_reply_message()
        except Exception:
            reply = None
        if reply is None:
            return None

        text = (
            getattr(reply, "message", None)
            or getattr(reply, "raw_text", None)
            or ""
        )
        body = (
            text.strip()
            or "[сообщение без текста — возможно, медиа, стикер или файл]"
        )
        body = _clip_text(body, REPLY_CHARS)

        sender_name = None
        try:
            sender = await reply.get_sender()
            if sender is not None:
                first = getattr(sender, "first_name", "") or ""
                username = getattr(sender, "username", None)
                if username:
                    sender_name = f"{first} (@{username})".strip()
                elif first:
                    sender_name = first
        except Exception:
            sender_name = None

        return f"От: {sender_name}\n{body}" if sender_name else body

    async def _send_answer(self, message: Message, html: str):
        await utils.answer_with_media_fallback(message, rich_message=html)

    @loader.command(
        aliases=["ask", "gpt"],
        ru_doc="<запрос> - Спросить встроенный ИИ (ответ на сообщение тоже понимает)",
        ua_doc="<запит> - Запитати вбудований ШІ",
        de_doc="<Anfrage> - Die eingebaute KI fragen",
    )
    async def aicmd(self, message: Message):
        """<query> - Ask the built-in AI assistant"""
        prompt = utils.get_args_raw(message).strip()
        chat_id = utils.get_chat_id(message)

        if prompt.lower() in RESET_WORDS:
            self._clear_history(chat_id)
            await self._send_answer(
                message,
                f"<b>{utils.escape_html(self.strings['cleared'])}</b>",
            )
            return

        reply_context = await self._fetch_reply_context(message)

        if not prompt and not reply_context:
            try:
                usage = self.strings["usage"].format(
                    prefix=utils.escape_html(self.get_prefix(message.sender_id))
                )
            except Exception:
                usage = self.strings["usage"]
            await self._send_answer(
                message,
                usage.replace("\r\n", "<br>").replace("\n", "<br>"),
            )
            return

        if self._resolve_ai() is None:
            await self._send_answer(
                message,
                f"<b>{utils.escape_html(self.strings['disabled'])}</b>\n"
                f"{utils.escape_html(self.strings['disabled_hint'])}",
            )
            return

        user_content = self._build_user_content(reply_context, prompt)
        memory = bool(self.config["memory"])
        history = self._load_history(chat_id) if memory else []

        messages = [{"role": "system", "content": AI_SYSTEM_PROMPT}]
        if memory:
            messages.extend(
                {"role": item["role"], "content": item["content"]}
                for item in history
            )
        messages.append({"role": "user", "content": user_content})

        try:
            answer = await self._request_messages(messages, 1400, 0.4)
        except Exception as exc:
            logger.debug("AI request failed", exc_info=True)
            await self._send_answer(
                message,
                f"<b>{utils.escape_html(self.strings['request_failed'])}</b> "
                f"<code>{utils.escape_html(str(exc))}</code>\n\n"
                f"{utils.escape_html(self.strings['request_failed_hint'])}",
            )
            return

        if memory:
            history.append(
                {
                    "role": "user",
                    "content": _clip_text(user_content, HISTORY_MESSAGE_CHARS),
                }
            )
            history.append(
                {
                    "role": "assistant",
                    "content": _clip_text(answer, HISTORY_MESSAGE_CHARS),
                }
            )
            history = history[-MAX_HISTORY_MESSAGES:]
            while history and history[0]["role"] == "assistant":
                history.pop(0)
            self._save_history(chat_id, history)

        safe = utils.escape_html(answer.strip()).replace("\n", "<br>")
        await self._send_answer(
            message,
            f"<blockquote expandable>{safe}</blockquote>",
        )
