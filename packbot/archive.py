"""Read .tgs files out of a zip and check them against Telegram's published rules.

https://core.telegram.org/stickers#animation-requirements
Only rules that can be checked with certainty are enforced here. Everything else
(for example forbidden After Effects features) is left for Telegram to judge.
"""

import gzip
import hashlib
import io
import json
import lzma
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from functools import cached_property

import emoji

from .digits import fa

MAX_TGS_BYTES = 64 * 1024
MAX_JSON_BYTES = 16 * 1024 * 1024  # stops a tiny gzip from unpacking into gigabytes
MAX_FILES = 1000
CANVAS = 512
MAX_SECONDS = 3
MAX_EMOJI = 20  # per sticker, set by the Bot API


class ArchiveError(Exception):
    """The zip as a whole is unusable. The message is shown to the user."""


@dataclass(frozen=True)
class TgsFile:
    name: str
    data: bytes
    emoji: tuple[str, ...] = ()

    @cached_property
    def digest(self) -> str:
        return hashlib.sha256(self.data).hexdigest()[:32]


@dataclass(frozen=True)
class Rejected:
    name: str
    reason: str


@dataclass
class Archive:
    files: list[TgsFile] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)
    ignored: int = 0


def find_emoji(text: str) -> tuple[str, ...]:
    found = dict.fromkeys(item["emoji"] for item in emoji.emoji_list(text))
    return tuple(found)[:MAX_EMOJI]


def check_tgs(data: bytes) -> str | None:
    """Return why the file is not a valid animated sticker, or None if it is fine."""
    if len(data) > MAX_TGS_BYTES:
        return "بزرگ‌تر از ۶۴ کیلوبایته"
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            raw = stream.read(MAX_JSON_BYTES + 1)
    except (OSError, EOFError, zlib.error):
        return "خرابه یا tgs واقعی نیست"
    if len(raw) > MAX_JSON_BYTES:
        return "محتوای داخلش غیرعادی بزرگه"
    try:
        animation = json.loads(raw)
    except (ValueError, RecursionError):
        return "خرابه یا tgs واقعی نیست"
    if not isinstance(animation, dict):
        return "خرابه یا tgs واقعی نیست"

    values = [animation.get(key) for key in ("w", "h", "fr", "ip", "op")]
    if not all(type(value) in (int, float) for value in values):
        return "اطلاعات انیمیشنش ناقصه"
    width, height, fps, first, last = values
    if (width, height) != (CANVAS, CANVAS):
        return fa(f"اندازه‌ش {width:g}×{height:g} هست، باید 512×512 باشه")
    if not fps > 0 or not last > first:
        return "اطلاعات انیمیشنش ناقصه"
    # Exporters disagree on whether the last frame counts, so allow one extra.
    if last - first > MAX_SECONDS * fps + 1:
        return fa(f"{(last - first) / fps:.1f} ثانیه‌ست، باید حداکثر 3 ثانیه باشه")
    return None


def _entry_name(info: zipfile.ZipInfo) -> str:
    """Undo the cp437 guess zipfile makes for UTF-8 names written without the UTF-8 flag."""
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("utf-8")
        except UnicodeError:
            pass
    return name.replace("\\", "/")


def _natural(name: str) -> list:
    return [int(part) if part.isdecimal() else part.casefold() for part in re.split(r"(\d+)", name)]


def read_archive(blob: bytes) -> Archive:
    try:
        bundle = zipfile.ZipFile(io.BytesIO(blob))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise ArchiveError("این فایل زیپ سالمی نیست. دوباره زیپش کن و بفرست.") from None

    result = Archive()
    seen: set[bytes] = set()
    with bundle:
        entries = []
        for info in bundle.infolist():
            path = _entry_name(info)
            base = path.rsplit("/", 1)[-1]
            if info.is_dir() or path.startswith("__MACOSX/") or base.startswith("."):
                continue
            if base.lower().endswith(".tgs"):
                entries.append((path, base, info))
            else:
                result.ignored += 1

        if not entries:
            raise ArchiveError("توی این زیپ هیچ فایل <code>.tgs</code> پیدا نکردم.")
        if len(entries) > MAX_FILES:
            raise ArchiveError(fa(f"این زیپ {len(entries)} تا tgs داره. بیشتر از {MAX_FILES} تا رو یک‌جا نمی‌گیرم."))
        if any(info.flag_bits & 0x1 for _, _, info in entries):
            raise ArchiveError("این زیپ رمز داره. بدون رمز زیپش کن و بفرست.")

        for _, base, info in sorted(entries, key=lambda entry: _natural(entry[0])):
            try:
                with bundle.open(info) as stream:
                    data = stream.read(MAX_TGS_BYTES + 1)
            except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError, RuntimeError,
                    zlib.error, lzma.LZMAError):
                result.rejected.append(Rejected(base, "از داخل زیپ باز نشد"))
                continue
            if reason := check_tgs(data):
                result.rejected.append(Rejected(base, reason))
            elif data in seen:
                result.rejected.append(Rejected(base, "تکراریه"))
            else:
                seen.add(data)
                result.files.append(TgsFile(base, data, find_emoji(base)))
    return result
