import asyncio
import io
import logging
import re
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from . import ui
from .archive import ArchiveError, find_emoji, read_archive
from .builder import (
    CUSTOM_EMOJI,
    MAX_TITLE,
    REGULAR,
    Builder,
    Job,
    NeedsEdit,
    Paused,
    PickError,
    Target,
    base_problem,
    find_pack,
    name_taken,
    suggest_base,
)
from .config import Config
from .digits import fa
from .store import Store

log = logging.getLogger(__name__)

MAX_ZIP_BYTES = 20 * 1024 * 1024  # the most a bot can download from Telegram
PROGRESS_EVERY = 3  # seconds between progress edits, to stay clear of flood limits
KEEP_JOBS = 10
PACKS_PER_PAGE = 8
PACK_LINK = re.compile(r"(?:t|telegram)\.me/(?:addstickers|addemoji)/([A-Za-z0-9_]+)", re.IGNORECASE)
ACTIVE = ("queued", "building")


def _number(action: str) -> int:
    """The number at the end of a button's action, like "page-2"."""
    return int(action.rpartition("-")[2]) if "-" in action else 0


class App:
    def __init__(self, config: Config):
        session = AiohttpSession(api=TelegramAPIServer.from_base(config.api_url)) if config.api_url else None
        self.bot = Bot(
            config.token,
            session=session,
            default=DefaultBotProperties(
                parse_mode="HTML", link_preview=LinkPreviewOptions(is_disabled=True)
            ),
        )
        self.owner_id = config.owner_id
        self.store = Store(config.data_dir)
        self.username = ""
        self.jobs: dict[str, Job] = {}
        self.waiting: tuple[str, str] | None = None  # (job id, field) the next text message fills
        self.next_target: str | None = None  # pack chosen in /packs for the next zip
        self.input = asyncio.Lock()  # texts and taps are handled in the order they arrive
        self.turn = asyncio.Lock()  # one pack is built at a time
        self.tasks: dict[str, asyncio.Task] = {}

        router = Router()
        router.message.filter(F.chat.type == ChatType.PRIVATE)
        router.message.register(self.on_stranger, F.from_user.id != self.owner_id)
        router.callback_query.register(self.on_strange_tap, F.from_user.id != self.owner_id)
        router.message.register(self.on_start, CommandStart())
        router.message.register(self.on_packs, Command("packs"))
        router.message.register(self.on_document, F.document)
        router.message.register(self.on_text, F.text)
        router.message.register(self.on_other)
        router.callback_query.register(self.on_tap, ui.Tap.filter())
        router.callback_query.register(self.on_shelf_tap, ui.Shelf.filter())
        router.callback_query.register(self.on_stale_tap)
        self.dispatcher = Dispatcher()
        self.dispatcher.include_router(router)

    async def run(self) -> None:
        me = await self.bot.me()
        self.username = me.username
        await self.bot.set_my_commands([
            BotCommand(command="start", description="شروع و راهنما"),
            BotCommand(command="packs", description="پک‌های من و اضافه کردن بهشون"),
        ])
        log.info("running as @%s, owner: %s", me.username, self.owner_id or "not set yet")
        await self.dispatcher.start_polling(self.bot, allowed_updates=["message", "callback_query"])

    # --- access -----------------------------------------------------------------------------

    async def on_stranger(self, message: Message) -> None:
        await message.answer(ui.PRIVATE if self.owner_id else ui.not_configured(message.from_user.id))

    async def on_strange_tap(self, query: CallbackQuery) -> None:
        await query.answer(ui.PRIVATE, show_alert=True)

    # --- messages ---------------------------------------------------------------------------

    async def on_start(self, message: Message) -> None:
        self.waiting = None
        self.next_target = None
        await message.answer(ui.START)

    async def on_packs(self, message: Message) -> None:
        self.waiting = None
        text, markup = ui.shelf(*self._page(0))
        await message.answer(text, reply_markup=markup)

    async def on_other(self, message: Message) -> None:
        await message.answer(ui.SEND_ZIP)

    async def on_document(self, message: Message) -> None:
        document = message.document
        name = document.file_name or "pack.zip"
        if not name.lower().endswith(".zip"):
            await message.answer(ui.ONLY_ZIP)
            return
        if (document.file_size or 0) > MAX_ZIP_BYTES:
            await message.answer(ui.TOO_BIG)
            return

        reply = await message.answer(ui.READING)
        buffer = io.BytesIO()
        try:
            await self.bot.download(document, buffer, timeout=180)
        except (TelegramAPIError, OSError, TimeoutError) as error:
            log.warning("download failed: %s", error)
            await reply.edit_text(ui.DOWNLOAD_FAILED)
            return
        try:
            archive = await asyncio.to_thread(read_archive, buffer.getvalue())
        except ArchiveError as error:
            await reply.edit_text(f"❌ {error}")
            return
        if not archive.files:
            await reply.edit_text(ui.nothing_valid(name, archive.rejected))
            await self._send_report(message.chat.id, archive.rejected)
            return

        stem = name[:-4]
        job = Job(
            source=name,
            pending=archive.files,
            rejected=archive.rejected,
            ignored=archive.ignored,
            bot_username=self.username,
            title=" ".join(stem.replace("_", " ").split())[:MAX_TITLE] or "پک من",
            base=suggest_base(stem, self.username),
            chat_id=message.chat.id,
            message_id=reply.message_id,
        )
        self._remember(job)
        error = None
        if self.next_target:
            chosen, self.next_target = self.next_target, None
            try:
                job.aim(await self._find(chosen))
            except PickError as problem:
                error = str(problem)
        await self._show(job, *ui.card(job, error))

    async def on_text(self, message: Message) -> None:
        async with self.input:
            await self._fill_field(message)

    async def _fill_field(self, message: Message) -> None:
        job = self.jobs.get(self.waiting[0]) if self.waiting else None
        if job is None or job.status != "editing":
            self.waiting = None
            if link := PACK_LINK.search(message.text):
                await self._take_link(message, link[1])
            else:
                await message.answer(ui.SEND_ZIP)
            return
        field = self.waiting[1]
        text = " ".join(message.text.split())
        await self._delete(message)

        if field == "pack":
            link = PACK_LINK.search(text)
            try:
                job.aim(await self._find(link[1] if link else text))
            except PickError as problem:
                await self._show(job, *ui.choose(job, *self._page(0), str(problem)))
                return
            self.waiting = None
            await self._show(job, *ui.card(job))
            return

        error = None
        if field == "title":
            if len(text) > MAX_TITLE:
                error = fa(f"این اسم {len(text)} حرفه؛ حداکثر {MAX_TITLE} حرف می‌شه.")
            else:
                job.title = text
        elif field == "emoji":
            if found := find_emoji(text):
                job.default_emoji = found
            else:
                error = "توی پیامت ایموجی پیدا نکردم."
        else:
            base = text.removesuffix(f"_by_{self.username}")
            error = base_problem(base, self.username)
            try:
                if not error and await name_taken(self.bot, f"{base}_by_{self.username}"):
                    error = "این آیدی قبلاً گرفته شده. یکی دیگه بفرست."
            except TelegramAPIError as problem:
                log.warning("could not check the pack id: %s", problem)
                error = "الان نتونستم از تلگرام بپرسم این آیدی آزاده یا نه. دوباره بفرستش."
            if not error:
                job.base = base
        if error:
            await self._show(job, *ui.ask(job, field, error))
            return
        self.waiting = None
        await self._show(job, *ui.card(job))

    # --- buttons ----------------------------------------------------------------------------

    async def on_stale_tap(self, query: CallbackQuery) -> None:
        await query.answer(ui.STALE, show_alert=True)

    async def on_tap(self, query: CallbackQuery, callback_data: ui.Tap) -> None:
        async with self.input:
            await self._press(query, callback_data)

    async def _press(self, query: CallbackQuery, callback_data: ui.Tap) -> None:
        job = self.jobs.get(callback_data.job)
        if job is None:
            await query.answer(ui.STALE, show_alert=True)
            return
        action = callback_data.do
        if action == "stop":
            if job.status == "queued":
                self.tasks[job.id].cancel()
                await self._halt(job, "خودت متوقفش کردی.")
            elif job.status == "building":
                job.stop.set()
            await query.answer("⏹ متوقف می‌شه…")
            return
        if job.status in ACTIVE:
            await query.answer(ui.BUSY, show_alert=True)
            return
        if action == "build":
            self._start(job)
            await query.answer()
            return
        await query.answer()

        if self.waiting and self.waiting[0] == job.id:
            self.waiting = None
        if action == "cancel":
            del self.jobs[job.id]
            await self._show(job, *(ui.done(job) if job.added else (ui.CANCELLED, None)))
        elif job.status != "editing":
            return
        elif action in (REGULAR, CUSTOM_EMOJI):
            if job.kind != action and not job.target:
                job.kind = action
                await self._show(job, *ui.card(job))
        elif action in ("title", "base", "emoji"):
            self.waiting = (job.id, action)
            await self._show(job, *ui.ask(job, action))
        elif action == "card":
            await self._show(job, *ui.card(job))
        elif action == "fresh":
            job.aim(None)
            await self._show(job, *ui.card(job))
        elif action == "packs" or action.startswith("page-"):
            self.waiting = (job.id, "pack")
            await self._show(job, *ui.choose(job, *self._page(_number(action))))
        elif action.startswith("to-"):
            try:
                job.aim(await self._find(self.store.name_of(_number(action))))
            except PickError as problem:
                self.waiting = (job.id, "pack")
                await self._show(job, *ui.choose(job, *self._page(0), str(problem)))
            else:
                await self._show(job, *ui.card(job))

    # --- picking an existing pack -----------------------------------------------------------

    async def on_shelf_tap(self, query: CallbackQuery, callback_data: ui.Shelf) -> None:
        async with self.input:
            await query.answer()
            action = callback_data.do
            if action.startswith("to-"):
                try:
                    target = await self._find(self.store.name_of(_number(action)))
                except PickError as problem:
                    text, markup = ui.shelf(*self._page(0), str(problem))
                else:
                    self.next_target = target.name
                    text, markup = ui.aimed(target)
            else:
                self.next_target = None
                text, markup = (ui.NOT_AIMED, None) if action == "off" else ui.shelf(*self._page(_number(action)))
            try:
                await query.message.edit_text(text, reply_markup=markup)
            except TelegramBadRequest as error:
                if "not modified" not in error.message:
                    raise

    async def _take_link(self, message: Message, name: str) -> None:
        try:
            target = await self._find(name)
        except PickError as problem:
            text, markup = ui.shelf(*self._page(0), str(problem))
        else:
            self.next_target = target.name
            text, markup = ui.aimed(target)
        await message.answer(text, reply_markup=markup)

    async def _find(self, name: str | None) -> Target:
        if name is None:
            raise PickError("این پک دیگه توی لیست نیست.")
        return await find_pack(self.bot, self.store, name, self.username)

    def _page(self, page: int) -> tuple[list, int, int]:
        pages = max(1, -(-self.store.count() // PACKS_PER_PAGE))
        page = min(page, pages - 1)
        return self.store.recent(PACKS_PER_PAGE, page * PACKS_PER_PAGE), page, pages

    # --- building ---------------------------------------------------------------------------

    def _start(self, job: Job) -> None:
        if self.waiting and self.waiting[0] == job.id:
            self.waiting = None
        job.status = "queued"
        job.stop.clear()
        task = asyncio.create_task(self._build(job))
        self.tasks[job.id] = task
        task.add_done_callback(lambda finished: self._forget_task(job.id, finished))

    def _forget_task(self, job_id: str, task: asyncio.Task) -> None:
        if self.tasks.get(job_id) is task:
            del self.tasks[job_id]

    async def _build(self, job: Job) -> None:
        last_edit = 0.0

        async def progress(note: str | None) -> None:
            nonlocal last_edit
            if note is None and time.monotonic() - last_edit < PROGRESS_EVERY:
                return
            last_edit = time.monotonic()
            await self._show(job, *ui.building(job, note), must=False)

        try:
            if self.turn.locked():
                await self._show(job, *ui.building(job), must=False)
            async with self.turn:
                job.status = "building"
                await Builder(self.bot, self.store, job, self.owner_id, progress).run()
        except NeedsEdit as problem:
            job.status = "editing"
            await self._show(job, *ui.card(job, str(problem)))
        except Paused as pause:
            await self._halt(job, str(pause))
        except Exception:
            log.exception("build failed")
            await self._halt(job, "یه خطای پیش‌بینی‌نشده پیش اومد؛ جزئیاتش توی لاگ رباته.")
        else:
            job.status = "done"
            self.jobs.pop(job.id, None)
            await self._show(job, *ui.done(job))
            await self._send_report(job.chat_id, job.rejected)

    async def _halt(self, job: Job, reason: str) -> None:
        """Offer to continue, or go back to the settings card if nothing exists on Telegram yet."""
        if job.added or job.unsure:
            job.status = "paused"
            await self._show(job, *ui.paused(job, reason))
        else:
            job.status = "editing"
            await self._show(job, *ui.card(job, reason))

    # --- helpers ----------------------------------------------------------------------------

    def _remember(self, job: Job) -> None:
        """Keep the newest jobs only, so forgotten cards do not hold their files forever."""
        self.jobs[job.id] = job
        idle = [key for key, item in self.jobs.items() if item.status not in ACTIVE]
        for key in idle[:-KEEP_JOBS]:
            del self.jobs[key]

    async def _show(self, job: Job, text: str, markup: InlineKeyboardMarkup | None, must: bool = True) -> None:
        """Edit the job's message. With must=False a failed edit is skipped (progress updates)."""
        for _ in range(20):
            try:
                await self.bot.edit_message_text(
                    text, chat_id=job.chat_id, message_id=job.message_id, reply_markup=markup
                )
                return
            except TelegramRetryAfter as error:
                if not must:
                    return
                await asyncio.sleep(error.retry_after + 1)
            except TelegramBadRequest as error:
                if "not modified" in error.message:
                    return
                log.warning("edit failed: %s", error.message)
                if must:
                    sent = await self.bot.send_message(job.chat_id, text, reply_markup=markup)
                    job.message_id = sent.message_id
                return
            except TelegramAPIError as error:
                log.warning("edit failed: %s", error)
                if not must:
                    return
                await asyncio.sleep(5)

    async def _delete(self, message: Message) -> None:
        try:
            await message.delete()
        except TelegramAPIError as error:
            log.info("could not delete a message: %s", error)

    async def _send_report(self, chat_id: int, rejected: list) -> None:
        if len(rejected) > ui.REJECTED_SHOWN:
            await self.bot.send_document(
                chat_id,
                BufferedInputFile(ui.rejected_report(rejected), "rejected.txt"),
                caption="📄 لیست کامل فایل‌های رد شده",
            )
