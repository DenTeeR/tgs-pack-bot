"""Create the sticker packs on Telegram, one resumable job at a time."""

import asyncio
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import BufferedInputFile, InputSticker

from .archive import Rejected, TgsFile
from .digits import fa

log = logging.getLogger(__name__)

REGULAR = "regular"
CUSTOM_EMOJI = "custom_emoji"
LIMITS = {REGULAR: 120, CUSTOM_EMOJI: 200}
FIRST_BATCH = 50  # createNewStickerSet accepts at most this many
MAX_TITLE = 64
MAX_NAME = 64
NUMBER_ROOM = 5  # "_12xy": pack number plus two spare characters
NETWORK_TRIES = 5
STREAK_LIMIT = 5


class Paused(Exception):
    """Building stopped but can continue from the same point."""


class NeedsEdit(Exception):
    """Telegram refused the pack's own details, before anything was created."""


@dataclass
class Pack:
    name: str
    title: str
    count: int
    full: bool = False


@dataclass
class Job:
    source: str
    pending: list[TgsFile]
    rejected: list[Rejected]
    bot_username: str
    title: str
    base: str
    kind: str = REGULAR
    default_emoji: tuple[str, ...] = ("⭐",)
    ignored: int = 0
    chat_id: int = 0
    message_id: int = 0
    status: str = "editing"  # editing → queued → building → paused | done
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    packs: list[Pack] = field(default_factory=list)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    batch_size: int = FIRST_BATCH
    spare: str = ""
    unsure: set[str] = field(default_factory=set)
    streak: list[TgsFile] = field(default_factory=list)
    trust_rejections: bool = False
    total: int = 0

    def __post_init__(self) -> None:
        self.total = len(self.pending)

    @property
    def limit(self) -> int:
        return LIMITS[self.kind]

    @property
    def added(self) -> int:
        return sum(pack.count for pack in self.packs)

    def pack_name(self, number: int) -> str:
        suffix = "" if number == 1 else f"_{number}{self.spare}"
        return f"{self.base}{suffix}_by_{self.bot_username}"

    def pack_title(self, number: int) -> str:
        suffix = "" if number == 1 else f" ({number})"
        return self.title[: MAX_TITLE - len(suffix)] + suffix


def max_base(bot_username: str) -> int:
    return MAX_NAME - len(f"_by_{bot_username}") - NUMBER_ROOM


def suggest_base(source: str, bot_username: str) -> str:
    """Build a pack id from the file name, with a random tail so it is almost surely free."""
    tail = secrets.token_hex(3)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", source).strip("_").lower()
    slug = re.sub(r"^[^a-z]+", "", slug)[: max_base(bot_username) - len(tail) - 1].strip("_")
    return f"{slug or 'pack'}_{tail}"


def base_problem(base: str, bot_username: str) -> str | None:
    longest = max_base(bot_username)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", base):
        return "آیدی باید با حرف انگلیسی شروع بشه و فقط حرف انگلیسی، عدد و _ داشته باشه."
    if "__" in base or base.endswith("_"):
        return "دو تا _ پشت سر هم یا _ آخر آیدی قبول نیست."
    if len(base) > longest:
        return f"آیدی حداکثر {fa(longest)} حرف می‌تونه باشه."
    return None


def _plain(error: TelegramAPIError) -> str:
    return error.message.removeprefix("Bad Request: ")


async def name_taken(bot: Bot, name: str) -> bool:
    try:
        await bot.get_sticker_set(name)
    except TelegramBadRequest:
        return False
    return True


class Builder:
    def __init__(self, bot: Bot, job: Job, owner_id: int, progress: Callable[[str | None], Awaitable[None]]):
        self.bot = bot
        self.job = job
        self.owner_id = owner_id
        self.progress = progress

    async def run(self) -> None:
        job = self.job
        while job.pending:
            if job.stop.is_set():
                raise Paused("خودت متوقفش کردی.")
            await self.progress(None)
            if not job.packs or job.packs[-1].full or job.packs[-1].count >= job.limit:
                await self._create()
            else:
                await self._add(job.packs[-1])

    async def _create(self) -> None:
        job = self.job
        number = len(job.packs) + 1
        name, title = job.pack_name(number), job.pack_title(number)
        batch = job.pending[: job.batch_size]
        try:
            await self._call(
                lambda: self.bot.create_new_sticker_set(
                    user_id=self.owner_id,
                    name=name,
                    title=title,
                    stickers=[self._sticker(file) for file in batch],
                    sticker_type=job.kind,
                    request_timeout=180,
                ),
                creating=name,
            )
        except TelegramBadRequest as error:
            text = error.message.lower()
            if "occupied" in text:
                if name in job.unsure:
                    # Our own earlier request went through and only its answer was lost.
                    existing = await self._call(lambda: self.bot.get_sticker_set(name))
                    batch = job.pending[: len(existing.stickers)]
                elif number == 1:
                    raise NeedsEdit("این آیدی قبلاً گرفته شده. یه آیدی دیگه بذار.") from error
                else:
                    job.spare = secrets.token_hex(1)
                    return
            elif "peer_id_invalid" in text or "user not found" in text:
                raise Paused("تلگرام اکانتت رو نشناخت. یه بار /start بزن و ادامه بده.") from error
            elif "title" in text or "set name" in text or "short_name" in text:
                if number == 1:
                    raise NeedsEdit(f"تلگرام اسم یا آیدی پک رو قبول نکرد: {_plain(error)}") from error
                raise Paused(f"پک شماره‌ی {fa(number)} ساخته نشد: {_plain(error)}") from error
            elif len(batch) > 1:
                # One bad file fails the whole batch without saying which, so go one by one.
                log.info("batch create failed (%s), switching to one by one", error.message)
                job.batch_size = 1
                return
            else:
                self._refused(error)
                return
        job.packs.append(Pack(name, title, len(batch)))
        del job.pending[: len(batch)]
        job.streak.clear()

    async def _add(self, pack: Pack) -> None:
        job = self.job
        try:
            await self._call(
                lambda: self.bot.add_sticker_to_set(
                    user_id=self.owner_id, name=pack.name, sticker=self._sticker(job.pending[0])
                )
            )
        except TelegramBadRequest as error:
            text = error.message.lower()
            if "stickerset_invalid" in text:
                raise Paused("پک پیدا نشد؛ انگار وسط کار پاک شده. زیپ رو دوباره بفرست.") from error
            if "too_much" in text:
                pack.full = True  # the rest goes into a new pack
                return
            self._refused(error)
            return
        pack.count += 1
        del job.pending[0]
        job.streak.clear()

    def _sticker(self, file: TgsFile) -> InputSticker:
        return InputSticker(
            sticker=BufferedInputFile(file.data, "sticker.tgs"),
            format="animated",
            emoji_list=list(file.emoji or self.job.default_emoji),
        )

    def _refused(self, error: TelegramBadRequest) -> None:
        """Telegram refused the first pending file: fix it, skip it, or stop if they all fail."""
        job = self.job
        file = job.pending[0]
        if "emoji" in error.message.lower() and file.emoji:
            job.pending[0] = TgsFile(file.name, file.data)
            return
        log.info("%s refused: %s", file.name, error.message)
        del job.pending[0]
        job.rejected.append(Rejected(file.name, f"تلگرام قبولش نکرد: {_plain(error)}"))
        job.streak.append(file)
        if len(job.streak) >= STREAK_LIMIT and not job.trust_rejections:
            # Probably not the files' fault. Put them back so nothing is lost.
            del job.rejected[-len(job.streak):]
            job.pending[:0] = job.streak
            job.streak.clear()
            job.trust_rejections = True
            raise Paused(
                f"تلگرام {fa(STREAK_LIMIT)} تا فایل پشت سر هم رو رد کرد: {_plain(error)}\n"
                "اگه ادامه بدی، هر کدوم رو قبول نکرد رد می‌کنم و می‌رم بعدی."
            )

    async def _call[T](self, request: Callable[[], Awaitable[T]], creating: str | None = None) -> T:
        failures = 0
        while True:
            try:
                return await request()
            except TelegramRetryAfter as error:
                await self.progress(f"تلگرام گفته {fa(error.retry_after)} ثانیه صبر کنم، بعدش خودم ادامه می‌دم.")
                await self._sleep(error.retry_after + 1)
            except (TelegramNetworkError, TelegramServerError) as error:
                failures += 1
                if creating:
                    self.job.unsure.add(creating)
                log.warning("network trouble (%s/%s): %s", failures, NETWORK_TRIES, error)
                if failures >= NETWORK_TRIES:
                    raise Paused("ارتباط با تلگرام قطع شد.") from error
                await self._sleep(2**failures)
            except TelegramBadRequest:
                raise
            except TelegramAPIError as error:
                raise Paused(f"تلگرام خطا داد: {_plain(error)}") from error

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.job.stop.wait(), seconds)
        except TimeoutError:
            return
        raise Paused("خودت متوقفش کردی.")
