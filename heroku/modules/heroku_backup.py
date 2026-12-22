# ©️ Dan Gazizullin, 2021-2023
# This file is a part of Hikka Userbot
# 🌐 https://github.com/hikariatama/Hikka
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

# ©️ Codrago, 2024-2030
# This file is a part of Heroku Userbot
# 🌐 https://github.com/Heroku-userbot/Heroku
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

import asyncio
import contextlib
import datetime
import io
import logging
import os
import re
import time
import zipfile
import orjson

from pathlib import Path

from herokutl.tl.types import Message

from .. import loader, utils
from ..inline.types import BotInlineCall
from ..utils.design import decode_button_data, rich_button_row

logger = logging.getLogger(__name__)


@loader.tds
class HerokuBackupMod(loader.Module):
    """Handles database and modules backups"""

    strings = {"name": "nexorsBackup"}

    async def _assert_backup_destination(self):
        if not await utils.is_private_asset_channel(
            self._client, self._content_channel_id, allow_participants=True
        ):
            raise PermissionError("Refusing to send backup to an unsafe content channel")

    async def client_ready(self):
        self._content_channel_id = await utils.wait_for_content_channel(self._db)
        period = self.get("period")
        if isinstance(period, (int, float)) and 0 < period < 200:
            # Older databases stored hours here; the rest of the module uses seconds.
            self.set("period", int(period) * 3600)
            self.set("last_backup", round(time.time()))

    def _backup_chat_id(self) -> int:
        return int(f"-100{self._content_channel_id}")

    @staticmethod
    def _backup_filename(kind: str) -> str:
        stamp = datetime.datetime.now().strftime("%Y-%d-%m-%H-%M")
        ext = {"all": "backup", "db": "json", "mods": "zip"}[kind]
        prefixes = {"all": "nexors", "db": "nexors-db", "mods": "mods"}
        return f"{prefixes[kind]}-{stamp}.{ext}"

    def _backup_message_html(self, kind: str) -> str:
        prefix = utils.escape_html(self.get_prefix())
        if kind == "db":
            intro = "Это ваша резервная копия базы."
            command = f"{prefix}restoredb"
        elif kind == "mods":
            intro = "Это ваша резервная копия модулей."
            command = f"{prefix}restoremods"
        else:
            intro = "Это ваша резервная копия базы и модулей."
            command = f"{prefix}restoreall"
        buttons = rich_button_row([("Восстановить", f"bkr:{kind}")])
        return (
            '<tg-document src="tg://document?id=backup"></tg-document>\n'
            f"<blockquote expandable><b>{intro}</b> Не передавайте её никому, она содержит личную информацию. "
            f'Чтобы восстановить её, используйте <pre><code class="language-nexors">{command}</code></pre> в ответ на этот файл.</blockquote>\n'
            f"{buttons}"
        )

    async def _send_backup_document(
        self, kind: str, archive, topic_id: int
    ) -> int:
        chat_id = self._backup_chat_id()
        html = self._backup_message_html(kind)
        archive.seek(0)
        try:
            return await self.inline.bot.send_rich_document(
                chat_id,
                archive,
                html=html,
                file_name=self._backup_filename(kind),
                media_id="backup",
                message_thread_id=topic_id,
                mime_type="application/octet-stream",
            )
        except Exception:
            logger.exception("Rich backup message failed, falling back to document")
            archive.seek(0)
            prefix = utils.escape_html(self.get_prefix())
            if kind == "db":
                caption = self.strings["backup_caption"].format(prefix=prefix)
            elif kind == "mods":
                caption = self.strings["modules_backup"].format(
                    len(self.lookup("LoaderMod").get("loaded_modules", {})), prefix
                )
            else:
                caption = self.strings["backupall_info"].format(prefix=prefix)
            reply_markup = (
                self.inline.generate_markup(
                    [[{"text": self.strings["btn_restore"], "data": f"heroku/backupall/restore/confirm"}]]
                )
                if kind == "all"
                else None
            )
            message = await self.inline.bot.send_document(
                chat_id,
                archive,
                caption=caption,
                reply_markup=reply_markup,
                message_thread_id=topic_id,
            )
            return self._message_id(message)

    async def inline_ready(self):
        if not self.get("period"):
            await self.inline.bot.send_photo(
                self.tg_id,
                photo="https://raw.githubusercontent.com/annreya/nexors/master/assets/nexors-banner.jpg",
                caption=self.strings["period"],
                reply_markup=self.inline.generate_markup(
                    utils.chunks(
                        [
                            {
                                "text": self.strings["btn_period"].format(i),
                                "callback": self._set_backup_period,
                                "args": (i,),
                            }
                            for i in [1, 2, 4, 6, 8, 12, 24, 48, 168]
                        ],
                        3,
                    )
                    + [
                        [
                            {
                                "text": self.strings["btn_never"],
                                "callback": self._set_backup_period,
                                "args": (0,),
                            }
                        ]
                    ]
                ),
            )

    async def _set_backup_period(self, call: BotInlineCall, value: int):
        if not value:
            self.set("period", "disabled")
            await self.inline.bot(
                call.answer(
                    self.strings["never_bot"].format(prefix=self.get_prefix()),
                    show_alert=True,
                )
            )
            await call.delete()
            return

        self.set("period", value * 60 * 60)
        self.set("last_backup", round(time.time()))
        self.handler.start()

        await self.inline.bot(
            call.answer(
                self.strings["saved_bot"].format(
                    prefix=self.get_prefix(), hours=value
                ),
                show_alert=True,
            )
        )
        await call.delete()

    @loader.command()
    async def set_backup_period(self, message: Message):
        """[time] | set your backup bd period"""
        if (
            not (args := utils.get_args_raw(message))
            or not args.isdigit()
            or int(args) not in range(200)
        ):
            await utils.answer(message, self.strings["invalid_args"])
            return

        if not int(args):
            self.set("period", "disabled")
            await utils.answer(
                message,
                self.strings["never"].format(
                    prefix=utils.escape_html(self.get_prefix())
                ),
            )
            return

        period = int(args) * 60 * 60
        self.set("period", period)
        self.set("last_backup", round(time.time()))
        self.handler.start()
        await utils.answer(
            message,
            self.strings["saved"].format(
                prefix=utils.escape_html(self.get_prefix()), hours=int(args)
            ),
        )

    @loader.loop(interval=30, autostart=True)
    async def handler(self):
        try:
            period = self.get("period")
            if period == "disabled":
                raise loader.StopLoop

            if not period:
                return

            if isinstance(period, (int, float)) and 0 < period < 200:
                # Legacy value stored in hours; convert to seconds.
                period = int(period) * 3600
                self.set("period", period)

            try:
                period = float(period)
            except (TypeError, ValueError):
                logger.error("Invalid backup period value: %r", period)
                return

            if period <= 0:
                return

            last_backup = self.get("last_backup")
            now = time.time()
            if not last_backup:
                self.set("last_backup", round(now))
                return

            if now - float(last_backup) < period:
                return

            db = io.BytesIO(
                orjson.dumps(
                    self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS
                )
            )
            db.name = "db.json"

            mods = io.BytesIO()
            with zipfile.ZipFile(mods, "w", zipfile.ZIP_DEFLATED) as zipf:
                for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                    for file in files:
                        if file.endswith(f"{self.tg_id}.py"):
                            with open(os.path.join(root, file), "rb") as f:
                                zipf.writestr(file, f.read())
                zipf.writestr(
                    "db_mods.json",
                    orjson.dumps(
                        self.lookup("LoaderMod").get("loaded_modules", {}),
                        option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
                    ),
                )

            mods.seek(0)
            mods.name = "mods.zip"

            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("db.json", db.getvalue())
                z.writestr("mods.zip", mods.getvalue())

            archive.name = self._backup_filename("all")

            backup_topic_id = await utils.get_topic_id(self._db, "Backups")
            if not backup_topic_id:
                logger.error("Backups topic not found in database")
                self.set("last_backup", round(time.time()))
                return

            await self._assert_backup_destination()
            await self._send_backup_document("all", archive, backup_topic_id)
            self.set("last_backup", round(time.time()))
        except loader.StopLoop:
            raise
        except Exception:
            logger.exception("nexorsBackup failed")
            self.set("last_backup", round(time.time()))

    async def _download_channel_message_bytes(self, call) -> bytes:
        chat_id = getattr(call, "chat_id", None)
        if not chat_id or int(chat_id) > 0:
            chat_id = self._backup_chat_id()
        message_id = getattr(call, "message_id", None) or getattr(
            getattr(call, "message", None), "message_id", None
        )
        messages = await self._client.get_messages(chat_id, ids=[message_id])
        message = messages[0] if messages else None
        if message is None or not getattr(message, "media", None):
            raise RuntimeError("Файл резервной копии не найден")
        data = await message.download_media(bytes)
        if not data:
            raise RuntimeError("Пустой файл резервной копии")
        return data

    async def _restore_from_button(self, call: BotInlineCall, kind: str):
        try:
            raw = await self._download_channel_message_bytes(call)
        except Exception as error:
            logger.exception("Failed to download backup document")
            with contextlib.suppress(Exception):
                await call.answer(f"Не удалось скачать файл: {error}", alert=True)
            return

        try:
            if kind == "db":
                db_data = orjson.loads(raw)
                if not isinstance(db_data, dict):
                    raise RuntimeError("Некорректный файл базы")
                with contextlib.suppress(KeyError):
                    db_data["heroku.inline"].pop("bot_token")
                if not self._db.process_db_autofix(db_data):
                    raise RuntimeError("Повреждённая база данных")
                self._db.clear()
                self._db.update(**db_data)
                self._db.save()
                with contextlib.suppress(Exception):
                    await call.answer("База восстановлена, перезапуск...")
                await self.invoke("restart", "-f", peer=call.chat_id)
                return

            if kind == "mods":
                mods_quantity = 0
                with zipfile.ZipFile(io.BytesIO(raw)) as modzip:
                    if "db_mods.json" in modzip.namelist():
                        with modzip.open("db_mods.json", "r") as modules:
                            db_mods = orjson.loads(modules.read().decode())
                            if isinstance(db_mods, dict):
                                self.lookup("LoaderMod").set(
                                    "loaded_modules", db_mods
                                )
                    for name in modzip.namelist():
                        if name == "db_mods.json" or not Path(name).name.endswith(
                            ".py"
                        ):
                            continue
                        path = loader.LOADED_MODULES_PATH / Path(name).name
                        with modzip.open(name, "r") as module:
                            path.write_bytes(module.read())
                        mods_quantity += 1
                with contextlib.suppress(Exception):
                    await call.answer(
                        f"Модули восстановлены: {mods_quantity}, перезапуск..."
                    )
                await self.invoke("restart", "-f", peer=call.chat_id)
                return

            if kind == "all":
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    with zf.open("db.json") as f:
                        db_data = orjson.loads(f.read().decode())
                    with contextlib.suppress(KeyError):
                        db_data["heroku.inline"].pop("bot_token")
                    if not self._db.process_db_autofix(db_data):
                        raise RuntimeError("Повреждённая база данных")
                    self._db.clear()
                    self._db.update(**db_data)
                    self._db.save()
                    with zf.open("mods.zip") as modzip_bytes:
                        with zipfile.ZipFile(
                            io.BytesIO(modzip_bytes.read())
                        ) as modzip:
                            if "db_mods.json" in modzip.namelist():
                                with modzip.open("db_mods.json", "r") as modules:
                                    db_mods = orjson.loads(modules.read().decode())
                                    if isinstance(db_mods, dict):
                                        self.lookup("LoaderMod").set(
                                            "loaded_modules", db_mods
                                        )
                            for name in modzip.namelist():
                                if (
                                    name == "db_mods.json"
                                    or not Path(name).name.endswith(".py")
                                ):
                                    continue
                                path = loader.LOADED_MODULES_PATH / Path(name).name
                                with modzip.open(name, "r") as module:
                                    path.write_bytes(module.read())
                with contextlib.suppress(Exception):
                    await call.answer("Резервная копия восстановлена, перезапуск...")
                await self.invoke("restart", "-f", peer=call.chat_id)
                return
        except Exception as error:
            logger.exception("Restore from backup button failed (%s)", kind)
            with contextlib.suppress(Exception):
                await call.answer(f"Ошибка восстановления: {error}", alert=True)

    @loader.callback_handler()
    async def restore(self, call: BotInlineCall):
        raw = call.data
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        data = decode_button_data(raw)
        if data.startswith("bkr:"):
            kind = data.split(":", 1)[1].strip()
            if kind not in {"all", "db", "mods"}:
                return
            with contextlib.suppress(Exception):
                await call.answer()
            await self._restore_from_button(call, kind)
            return

        call_data = data
        if not call_data.startswith("heroku/backupall/restore"):
            return

        if call_data == "heroku/backupall/restore/confirm":
            await utils.answer(
                call,
                self.strings["restore_confirm"],
                reply_markup=[
                    {
                        "text": self.strings["btn_restore_yes"],
                        "data": "heroku/backupall/restore",
                    },
                    {
                        "text": self.strings["btn_cancel"],
                        "data": "heroku/backupall/restore/cancel",
                    },
                ],
            )
            return

        if call_data == "heroku/backupall/restore/cancel":
            await utils.answer(
                call,
                self.strings["backupall_info"].format(
                    prefix=utils.escape_html(self.get_prefix())
                ),
                reply_markup={
                    "text": self.strings["btn_restore"],
                    "data": "heroku/backupall/restore/confirm",
                },
            )
            return

        db_restored = False
        try:
            file = await self._download_channel_message_bytes(call)

            zipfile_bytes = io.BytesIO(file)
            with zipfile.ZipFile(zipfile_bytes) as zf:
                with zf.open("db.json") as f:
                    db_data = orjson.loads(f.read().decode())

                with contextlib.suppress(KeyError):
                    db_data["heroku.inline"].pop("bot_token")

                if not self._db.process_db_autofix(db_data):
                    raise RuntimeError("Attempted to restore broken database")

                self._db.clear()
                self._db.update(**db_data)
                self._db.save()
                db_restored = True

                with zf.open("mods.zip") as modzip_bytes:
                    with zipfile.ZipFile(io.BytesIO(modzip_bytes.read())) as modzip:
                        with modzip.open("db_mods.json", "r") as modules:
                            db_mods = orjson.loads(modules.read().decode())
                            if isinstance(db_mods, dict):
                                self.lookup("LoaderMod").set(
                                    "loaded_modules", db_mods
                                )

                        for name in modzip.namelist():
                            if name == "db_mods.json" or not Path(name).name.endswith(
                                ".py"
                            ):
                                continue

                            path = loader.LOADED_MODULES_PATH / Path(name).name
                            with modzip.open(name, "r") as module:
                                path.write_bytes(module.read())

            with contextlib.suppress(Exception):
                await call.answer(
                    self.strings["all_restored_bot"], alert=True
                )
            await self.invoke("restart", "-f", peer=call.chat_id)
        except Exception:
            logger.exception("Restore from backupall failed")
            with contextlib.suppress(Exception):
                await call.answer(
                    self.strings["restore_partial_bot"].format(
                        prefix=self.get_prefix()
                    )
                    if db_restored
                    else self.strings["restore_failed_bot"],
                    alert=True,
                )

    def _convert(self, backup):
        fixed = re.sub(r"(hikka\.)(\S+\":)", lambda m: "heroku." + m.group(2), backup)
        txt = io.BytesIO(fixed.encode())
        txt.name = f"db-converted-{datetime.datetime.now():%d-%m-%Y-%H-%M}.json"
        return txt

    @staticmethod
    def _message_id(message) -> int:
        return getattr(message, "message_id", getattr(message, "id"))

    async def convert(self, call: BotInlineCall, ans, file):
        match ans:
            case "y":
                await utils.answer(call, self.strings["converting_db"])
                backup = self._convert(file)
                await utils.answer_file(
                    call,
                    backup,
                    caption=self.strings["backup_caption"].format(
                        prefix=utils.escape_html(self.get_prefix())
                    ),
                )
            case _:
                await utils.answer(
                    call,
                    self.strings["advice_converting"],
                    reply_markup=[
                        [{"text": self.strings["btn_close"], "action": "close"}]
                    ],
                )

    @loader.command()
    async def backupdb(self, message: Message):
        txt = io.BytesIO(
            orjson.dumps(self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS)
        )
        txt.name = f"db-backup-{datetime.datetime.now():%d-%m-%Y-%H-%M}.json"

        if not getattr(self, "_content_channel_id", None):
            await utils.answer(message, self.strings["waiting_channel"])
            self._content_channel_id = await utils.wait_for_content_channel(self._db)

        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer(
                message,
                self.strings["backup_topic_missing"].format(
                    prefix=utils.escape_html(self.get_prefix())
                ),
            )
            return

        try:
            await self._assert_backup_destination()
        except PermissionError:
            await utils.answer(message, self.strings["unsafe_channel"])
            return

        backup_id = await self._send_backup_document("db", txt, backup_topic_id)

        await utils.answer(
            message,
            self.strings["backup_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{backup_id}"
            ),
        )

    @loader.command()
    async def restoredb(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(
                message,
                self.strings["reply_to_file"],
            )
            return

        file = await reply.download_media(bytes)
        try:

            decoded_text = orjson.loads(file.decode())

        except (UnicodeDecodeError, orjson.JSONDecodeError):
            await utils.answer(
                message,
                self.strings["probably_zip"].format(
                    utils.escape_html(self.get_prefix())
                ),
            )
            return
        if re.search(r'"(hikka\.)(\S+\":)', file.decode()):
            await utils.answer(
                message,
                self.strings["db_warning"],
                reply_markup=[
                    {
                        "text": self.strings["btn_cancel"],
                        "callback": self.convert,
                        "args": (
                            "n",
                            file.decode(),
                        ),
                    },
                    {
                        "text": self.strings["btn_convert"],
                        "callback": self.convert,
                        "args": (
                            "y",
                            file.decode(),
                        ),
                    },
                ],
            )
            return

        with contextlib.suppress(KeyError):
            decoded_text["heroku.inline"].pop("bot_token")

        if not self._db.process_db_autofix(decoded_text):
            raise RuntimeError("Attempted to restore broken database")

        self._db.clear()
        self._db.update(**decoded_text)
        self._db.save()

        await utils.answer(message, self.strings["db_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)

    @loader.command()
    async def backupmods(self, message: Message):
        mods_quantity = len(self.lookup("LoaderMod").get("loaded_modules", {}))

        result = io.BytesIO()
        result.name = "mods.zip"

        db_mods = orjson.dumps(
            self.lookup("LoaderMod").get("loaded_modules", {}),
            option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
        )

        with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                for file in files:
                    if file.endswith(f"{self.tg_id}.py"):
                        with open(os.path.join(root, file), "rb") as f:
                            zipf.writestr(file, f.read())
                            mods_quantity += 1

            zipf.writestr("db_mods.json", db_mods)

        archive = io.BytesIO(result.getvalue())
        archive.name = f"mods-{datetime.datetime.now():%d-%m-%Y-%H-%M}.zip"

        if not getattr(self, "_content_channel_id", None):
            await utils.answer(message, self.strings["waiting_channel"])
            self._content_channel_id = await utils.wait_for_content_channel(self._db)

        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer_file(
                message,
                archive,
                caption=self.strings["modules_backup"].format(
                    mods_quantity,
                    utils.escape_html(self.get_prefix()),
                ),
            )
            return

        try:
            await self._assert_backup_destination()
        except PermissionError:
            await utils.answer(message, self.strings["unsafe_channel"])
            return

        backup_id = await self._send_backup_document(
            "mods", archive, backup_topic_id
        )

        await utils.answer(
            message,
            self.strings["backup_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{backup_id}"
            ),
        )

    @loader.command()
    async def restoremods(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(message, self.strings["reply_to_file"])
            return

        file = await reply.download_media(bytes)
        partial = False
        try:
            decoded_text = orjson.loads(file.decode())
        except Exception:
            try:
                file = io.BytesIO(file)
                file.name = "mods.zip"

                with zipfile.ZipFile(file) as zf:
                    with zf.open("db_mods.json", "r") as modules:
                        db_mods = orjson.loads(modules.read().decode())
                        if isinstance(db_mods, dict) and all(
                            (
                                isinstance(key, str)
                                and isinstance(value, str)
                                and utils.check_url(value)
                            )
                            for key, value in db_mods.items()
                        ):
                            self.lookup("LoaderMod").set("loaded_modules", db_mods)
                        else:
                            partial = True

                    for name in zf.namelist():
                        if name == "db_mods.json" or not Path(name).name.endswith(
                            ".py"
                        ):
                            continue

                        path = loader.LOADED_MODULES_PATH / Path(name).name
                        with zf.open(name, "r") as module:
                            path.write_bytes(module.read())
            except Exception:
                logger.exception("Unable to restore modules")
                await utils.answer(
                    message,
                    self.strings["restore_failed"].format(
                        prefix=utils.escape_html(self.get_prefix())
                    ),
                )
                return
        else:
            if not isinstance(decoded_text, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in decoded_text.items()
            ):
                raise RuntimeError("Invalid backup")

            self.lookup("LoaderMod").set("loaded_modules", decoded_text)

        await utils.answer(
            message,
            self.strings["mods_restored_partial" if partial else "mods_restored"],
        )
        await self.invoke("restart", "-f", peer=message.peer_id)

    @loader.command()
    async def backupall(self, message: Message):
        db = io.BytesIO(
            orjson.dumps(self._db, option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS)
        )
        db.name = "db.json"

        mods = io.BytesIO()
        with zipfile.ZipFile(mods, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(loader.LOADED_MODULES_DIR):
                for file in files:
                    if file.endswith(f"{self.tg_id}.py"):
                        with open(os.path.join(root, file), "rb") as f:
                            zipf.writestr(file, f.read())
            zipf.writestr(
                "db_mods.json",
                orjson.dumps(
                    self.lookup("LoaderMod").get("loaded_modules", {}),
                    option=orjson.OPT_INDENT_2 | orjson.OPT_NON_STR_KEYS,
                ),
            )

        mods.seek(0)
        mods.name = "mods.zip"

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("db.json", db.getvalue())
            z.writestr("mods.zip", mods.getvalue())

        archive.name = f"nexors-{datetime.datetime.now():%d-%m-%Y-%H-%M}.backup"

        if not getattr(self, "_content_channel_id", None):
            await utils.answer(message, self.strings["waiting_channel"])
            self._content_channel_id = await utils.wait_for_content_channel(self._db)

        backup_topic_id = await utils.get_topic_id(self._db, "Backups")
        if not backup_topic_id:
            logger.error("Backups topic not found in database")
            await utils.answer(
                message,
                self.strings["backup_topic_missing"].format(
                    prefix=utils.escape_html(self.get_prefix())
                ),
            )
            return

        try:
            await self._assert_backup_destination()
        except PermissionError:
            await utils.answer(message, self.strings["unsafe_channel"])
            return

        backup_id = await self._send_backup_document("all", archive, backup_topic_id)

        await utils.answer(
            message,
            self.strings["backupall_sent"].format(
                f"https://t.me/c/{self._content_channel_id}/{backup_topic_id}/{backup_id}"
            ),
        )

    @loader.command()
    async def restoreall(self, message: Message):
        if not (reply := await message.get_reply_message()) or not reply.media:
            await utils.answer(message, self.strings["reply_to_file"])
            return

        status_message = await utils.answer(message, self.strings["restoring_backup"])
        file = await reply.download_media(bytes)
        db_restored = False
        try:
            zipfile_bytes = io.BytesIO(file)
            with zipfile.ZipFile(zipfile_bytes) as zf:
                with zf.open("db.json") as f:
                    db_data = orjson.loads(f.read().decode())

                with contextlib.suppress(KeyError):
                    db_data["heroku.inline"].pop("bot_token")

                if not self._db.process_db_autofix(db_data):
                    raise RuntimeError("Attempted to restore broken database")

                self._db.clear()
                self._db.update(**db_data)
                self._db.save()
                db_restored = True

                with zf.open("mods.zip") as modzip_bytes:
                    with zipfile.ZipFile(io.BytesIO(modzip_bytes.read())) as modzip:
                        with modzip.open("db_mods.json", "r") as modules:
                            db_mods = orjson.loads(modules.read().decode())
                            if isinstance(db_mods, dict):
                                self.lookup("LoaderMod").set("loaded_modules", db_mods)

                        for name in modzip.namelist():
                            if name == "db_mods.json" or not Path(name).name.endswith(
                                ".py"
                            ):
                                continue

                            path = loader.LOADED_MODULES_PATH / Path(name).name
                            with modzip.open(name, "r") as module:
                                path.write_bytes(module.read())
        except Exception:
            logger.exception("Restore all failed")
            await utils.answer(
                status_message,
                self.strings[
                    "restore_partial" if db_restored else "restore_failed"
                ].format(prefix=utils.escape_html(self.get_prefix())),
            )
            return

        await utils.answer(status_message, self.strings["all_restored"])
        await self.invoke("restart", "-f", peer=message.peer_id)
