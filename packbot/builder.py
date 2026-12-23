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
from .store import Store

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


class PickError(Exception):
    """This existing pack cannot be used. The message is shown to the user."""


@dataclass(frozen=True)
class Target:
    """A pack that already exists on Telegram."""

    name: str
    title: str
    kind: str
    count: int
    digests: frozenset[str] = frozenset()  # files known to be in it


@dataclass
class Pack:
    name: str
    title: str
    count: int
    new: int = 0  # how many of them this job added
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
    target: Target | None = None
    present: list[TgsFile] = field(default_factory=list)  # already in the target pack
    first_number: int = 1

    def __post_init__(self) -> None:
        self.total = len(self.pending)
        self.order = {file.digest: index for index, file in enumerate(self.pending)}
        self.fresh = (self.title, self.base, self.kind)

    def aim(self, target: Target | None) -> None:
        """Send the files to an existing pack, or to a new one when target is None."""
        files = sorted(self.pending + self.present, key=lambda file: self.order[file.digest])
        known = target.digests if target else frozenset()
        if target and all(file.digest in known for file in files):
            raise PickError(f"همه‌ی این فایل‌ها از قبل توی «{target.title}» هستن.")
        if self.target is None:
            self.fresh = (self.title, self.base, self.kind)
        if target:
            self.title, self.base, self.first_number = split_number(target, self.bot_username)
            self.kind = target.kind
            self.packs = [Pack(target.name, target.title, target.count)]
        else:
            self.title, self.base, self.kind = self.fresh
            self.first_number = 1
            self.packs = []
        self.target = target
        self.present = [file for file in files if file.digest in known]
        self.pending = [file for file in files if file.digest not in known]
        self.total = len(self.pending)

    @property
    def limit(self) -> int:
        return LIMITS[self.kind]

    @property
    def added(self) -> int:
        return sum(pack.new for pack in self.packs)

    @property
    def next_number(self) -> int:
        return self.first_number + len(self.packs)

    def pack_name(self, number: int) -> str:
        suffix = "" if number == 1 else f"_{number}{self.spare}"
        return f"{self.base}{suffix}_by_{self.bot_username}"

    def pack_title(self, number: int) -> str:
        suffix = "" if number == 1 else f" ({number})"
        return self.title[: MAX_TITLE - len(suffix)] + suffix


def max_base(bot_username: str) -> int:
    return MAX_NAME - len(f"_by_{bot_username}") - NUMBER_ROOM


def split_number(target: Target, bot_username: str) -> tuple[str, str, int]:
    """Split "Cats (2)" into its title, base id and number, so a further pack becomes "Cats (3)"."""
    title, number = target.title, 1
    base = target.name[: -len(f"_by_{bot_username}")]
    if match := re.search(r" \((\d{1,2})\)$", title):
        title, number = title[: match.start()], int(match[1])
        base = re.sub(rf"_{number}([0-9a-f]{{2}})?$", "", base)
    return title, base[: max_base(bot_username)].rstrip("_"), number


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


async def find_pack(bot: Bot, store: Store, name: str, bot_username: str) -> Target:
    """Look up a pack this bot made and bring the saved record up to date."""
    if not name.lower().endswith(f"_by_{bot_username.lower()}"):
        raise PickError("این پک رو من نساختم و تلگرام نمی‌ذاره بهش چیزی اضافه کنم.")
    try:
        found = await bot.get_sticker_set(name)
    except TelegramAPIError as error:
        if "stickerset_invalid" in error.message.lower():
            store.forget_pack(name)
            raise PickError("این پک روی تلگرام نیست؛ شاید پاکش کردی.") from error
        log.warning("could not look up %s: %s", name, error)
        raise PickError("الان نتونستم پک رو از تلگرام بگیرم. دوباره امتحان کن.") from error
    if found.sticker_type not in LIMITS:
        raise PickError("به این نوع پک نمی‌تونم چیزی اضافه کنم.")
    store.save_pack(found.name, found.title, found.sticker_type)
    count = len(found.stickers)
    if count < len(store.digests(found.name)):
        # Some were deleted in the app and there is no telling which, so the list is useless.
        store.forget_stickers(found.name)
    return Target(found.name, found.title, found.sticker_type, count, store.digests(found.name))


class Builder:
    def __init__(
        self,
        bot: Bot,
        store: Store,
        job: Job,
        owner_id: int,
        progress: Callable[[str | None], Awaitable[None]],
    ):
        self.bot = bot
        self.store = store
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
        number = job.next_number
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
                elif not job.packs:
                    raise NeedsEdit("این آیدی قبلاً گرفته شده. یه آیدی دیگه بذار.") from error
                else:
                    job.spare = secrets.token_hex(1)
                    return
            elif "peer_id_invalid" in text or "user not found" in text:
                raise Paused("تلگرام اکانتت رو نشناخت. یه بار /start بزن و ادامه بده.") from error
            elif "title" in text or "set name" in text or "short_name" in text:
                if not job.packs:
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
        job.packs.append(Pack(name, title, len(batch), new=len(batch)))
        self.store.save_pack(name, title, job.kind)
        self.store.add_stickers(name, [file.digest for file in batch])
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
        pack.new += 1
        self.store.add_stickers(pack.name, [job.pending[0].digest])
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
