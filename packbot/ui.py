"""Every text and button the bot shows."""

from collections.abc import Callable
from html import escape

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .archive import Rejected
from .builder import CUSTOM_EMOJI, FIRST_BATCH, LIMITS, MAX_TITLE, REGULAR, Job, Target, max_base
from .digits import fa
from .store import SavedPack

KIND_LABEL = {REGULAR: "🎭 استیکر", CUSTOM_EMOJI: "✨ ایموجی"}
REJECTED_SHOWN = 10  # the full list is sent as a file when there are more

START = (
    "👋 سلام! زیپ فایل‌های <code>.tgs</code> رو بفرست تا برات پک استیکر یا ایموجی بسازم.\n\n"
    "<blockquote>• حجم زیپ حداکثر ۲۰ مگابایت\n"
    "• هر فایل ۵۱۲×۵۱۲، حداکثر ۳ ثانیه و ۶۴ کیلوبایت\n"
    "• اگه توی اسم فایل ایموجی باشه (مثل <code>01_😂.tgs</code>) همون روی استیکر می‌خوره</blockquote>\n"
    "می‌خوای به پکی که قبلاً ساختی اضافه کنی؟ /packs"
)
READING = "⏳ دارم زیپ رو می‌خونم…"
SEND_ZIP = "📦 یه فایل زیپ بفرست که توش فایل‌های <code>.tgs</code> باشه."
ONLY_ZIP = "❌ فقط فایل <b>zip</b> رو می‌تونم باز کنم. فایل‌های <code>.tgs</code> رو زیپ کن و بفرست."
TOO_BIG = "❌ این زیپ از ۲۰ مگابایت بزرگ‌تره و تلگرام نمی‌ذاره ربات دانلودش کنه. چند تیکه‌ش کن و جدا بفرست."
DOWNLOAD_FAILED = "❌ دانلود زیپ از تلگرام نشد. دوباره بفرستش."
NOT_AIMED = "👌 باشه. زیپ بعدی یه پک جدید می‌شه."
CANCELLED = "❌ لغو شد. هر وقت خواستی یه زیپ دیگه بفرست."
STALE = "این کارت قدیمی شده. زیپ رو دوباره بفرست."
BUSY = "الان مشغول ساخت همین پکم، نمی‌شه عوضش کرد."
PRIVATE = "🔒 این ربات شخصیه."


def not_configured(user_id: int) -> str:
    return (
        f"🔧 آیدی عددی تو: <code>{user_id}</code>\n\n"
        "اگه صاحب رباتی، همینو توی فایل <code>.env</code> جلوی <code>OWNER_ID</code> بذار و ربات رو ری‌استارت کن."
    )


class Tap(CallbackData, prefix="j"):
    job: str
    do: str


class Shelf(CallbackData, prefix="p"):
    """Buttons of /packs, which belong to no job."""

    do: str


def _button(job: Job, text: str, do: str, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=Tap(job=job.id, do=do).pack(), style=style)


def _markup(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def _short(name: str) -> str:
    return escape(name if len(name) <= 40 else name[:37] + "…")


def rejected_block(rejected: list[Rejected]) -> str:
    if not rejected:
        return ""
    lines = [f"• <code>{_short(item.name)}</code>: {escape(item.reason[:90])}" for item in rejected[:REJECTED_SHOWN]]
    if len(rejected) > REJECTED_SHOWN:
        lines.append(f"و {fa(len(rejected) - REJECTED_SHOWN)} تای دیگه")
    return "\n<blockquote expandable>❌ رد شده‌ها:\n" + "\n".join(lines) + "</blockquote>"


def rejected_report(rejected: list[Rejected]) -> bytes:
    return "\n".join(f"{item.name}\t{item.reason}" for item in rejected).encode("utf-8-sig")


def nothing_valid(source: str, rejected: list[Rejected]) -> str:
    return f"❌ توی <b>{_short(source)}</b> هیچ فایل سالمی نبود.\n" + rejected_block(rejected)


def card(job: Job, error: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    own = sum(1 for file in job.pending if file.emoji)
    count = f"✅ {fa(len(job.pending))} فایل آماده"
    if job.rejected:
        count += f" · ❌ {fa(len(job.rejected))} رد شده"
    if job.ignored:
        count += f" · {fa(job.ignored)} فایل غیر tgs"
    lines = [f"📦 <b>{_short(job.source)}</b>", count, ""]
    if error:
        lines += [f"⚠️ {escape(error)}", ""]
    if job.target:
        lines += [
            f"➕ اضافه می‌شه به: <b>{escape(job.target.title)}</b>",
            f"{KIND_LABEL[job.kind]} · الان {fa(job.target.count)} از {fa(job.limit)} تا پره",
        ]
    else:
        lines += [
            f"نوع: <b>{KIND_LABEL[job.kind]}</b>",
            f"اسم پک: <b>{escape(job.title)}</b>",
            f"آیدی: <code>{job.pack_name(1)}</code>",
        ]
    lines.append(f"ایموجی پیش‌فرض: {''.join(job.default_emoji)}")
    if own:
        lines.append(f"<i>{fa(own)} فایل ایموجی خودش رو از اسمش می‌گیره.</i>")
    if job.present:
        lines.append(f"<i>{fa(len(job.present))} فایل از قبل توی این پکه و دوباره اضافه نمی‌شه.</i>")
    if job.target:
        if job.target.count > len(job.target.digests):
            lines.append("<i>همه‌ی محتوای این پک رو نمی‌شناسم؛ اگه فایل تکراری بفرستی شاید دوباره اضافه بشه.</i>")
        room = max(job.limit - job.target.count, 0)
        if len(job.pending) > room:
            lines.append(
                f"\n<blockquote>فقط {fa(room)} تا جا مونده، پس {fa(len(job.pending) - room)} تای بقیه "
                f"می‌ره توی پک جدید «{escape(job.pack_title(job.next_number))}».</blockquote>"
            )
    else:
        packs = -(-len(job.pending) // job.limit)
        if packs > 1:
            lines.append(
                f"\n<blockquote>هر پک {KIND_LABEL[job.kind]} حداکثر {fa(job.limit)} تا جا داره، "
                f"پس {fa(packs)} تا پک می‌سازم.</blockquote>"
            )
    text = "\n".join(lines) + rejected_block(job.rejected)

    if job.target:
        return text, _markup(
            [_button(job, "📚 یه پک دیگه", "packs"), _button(job, "🙂 ایموجی", "emoji")],
            [_button(job, "🆕 پک جدید بساز", "fresh")],
            [_button(job, "🚀 اضافه کن", "build", "success")],
            [_button(job, "❌ لغو", "cancel", "danger")],
        )
    kinds = [
        _button(job, ("✅ " if job.kind == kind else "") + KIND_LABEL[kind], kind)
        for kind in (REGULAR, CUSTOM_EMOJI)
    ]
    return text, _markup(
        kinds,
        [_button(job, "✏️ اسم پک", "title"), _button(job, "🔗 آیدی", "base"), _button(job, "🙂 ایموجی", "emoji")],
        [_button(job, "➕ اضافه به پک قبلی", "packs")],
        [_button(job, "🚀 بساز", "build", "success")],
        [_button(job, "❌ لغو", "cancel", "danger")],
    )


def ask(job: Job, field: str, error: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    prompts = {
        "title": f"✏️ اسم پک رو بفرست (حداکثر {fa(MAX_TITLE)} حرف، فارسی هم می‌شه).\n\nالان: <b>{escape(job.title)}</b>",
        "base": (
            f"🔗 آیدی پک رو بفرست: فقط حرف انگلیسی، عدد و <code>_</code>، حداکثر {fa(max_base(job.bot_username))} حرف.\n"
            f"<blockquote>آخرش خودکار <code>_by_{job.bot_username}</code> اضافه می‌شه؛ قانون تلگرامه.</blockquote>\n"
            f"الان: <code>{job.base}</code>"
        ),
        "emoji": (
            "🙂 ایموجی پیش‌فرض رو بفرست (یکی یا چند تا، حداکثر ۲۰).\n"
            "<blockquote>روی استیکرهایی می‌خوره که توی اسم فایلشون ایموجی نیست.</blockquote>\n"
            f"الان: {''.join(job.default_emoji)}"
        ),
    }
    text = prompts[field]
    if error:
        text = f"⚠️ {escape(error)}\n\n{text}"
    return text, _markup([_button(job, "🔙 بازگشت", "card")])


def _pack_rows(
    packs: list[SavedPack], page: int, pages: int, button: Callable[[str, str], InlineKeyboardButton]
) -> list[list[InlineKeyboardButton]]:
    rows = [[button(f"{KIND_LABEL[pack.kind].split()[0]} {pack.title}", f"to-{pack.id}")] for pack in packs]
    turns = []
    if page > 0:
        turns.append(button("➡️ جدیدترها", f"page-{page - 1}"))
    if page + 1 < pages:
        turns.append(button("قدیمی‌ترها ⬅️", f"page-{page + 1}"))
    return rows + [turns] if turns else rows


def _packs_text(packs: list[SavedPack], error: str | None) -> str:
    text = "📚 <b>کدوم پک؟</b>" if packs else "📚 هنوز پکی توی لیستم نیست."
    if error:
        text = f"⚠️ {escape(error)}\n\n{text}"
    return text + "\n\n<blockquote>پکی که ساختم و توی لیست نیست؟ لینکش رو همین‌جا بفرست.</blockquote>"


def choose(
    job: Job, packs: list[SavedPack], page: int, pages: int, error: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    rows = _pack_rows(packs, page, pages, lambda text, do: _button(job, text, do))
    return _packs_text(packs, error), _markup(*rows, [_button(job, "🔙 بازگشت", "card")])


def shelf(
    packs: list[SavedPack], page: int, pages: int, error: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    rows = _pack_rows(
        packs, page, pages, lambda text, do: InlineKeyboardButton(text=text, callback_data=Shelf(do=do).pack())
    )
    return _packs_text(packs, error), _markup(*rows)


def aimed(target: Target) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        f"🎯 <b>{escape(target.title)}</b>\n"
        f"{KIND_LABEL[target.kind]} · {fa(target.count)} از {fa(LIMITS[target.kind])} تا پره\n"
        f"{pack_url(target.kind, target.name)}\n\n"
        "حالا زیپ رو بفرست تا به همین پک اضافه‌ش کنم."
    )
    back = InlineKeyboardButton(text="🔙 لیست پک‌ها", callback_data=Shelf(do="page-0").pack())
    off = InlineKeyboardButton(text="❌ بی‌خیال", callback_data=Shelf(do="off").pack())
    return text, _markup([back, off])


def _links(job: Job) -> str:
    lines = []
    for pack in job.packs:
        if pack.new:
            whole = f" (جمعاً {fa(pack.count)} تا)" if pack.count != pack.new else ""
            lines.append(f"• <b>{escape(pack.title)}</b>: {fa(pack.new)} تا{whole}\n{pack_url(job.kind, pack.name)}")
    return "\n".join(lines)


def pack_url(kind: str, name: str) -> str:
    return f"https://t.me/{'addemoji' if kind == CUSTOM_EMOJI else 'addstickers'}/{name}"


def building(job: Job, note: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    name = escape(job.target.title if job.target else job.title)
    handled = job.total - len(job.pending)
    filled = round(handled / job.total * 10)
    text = (
        f"🚀 دارم {f'به <b>{name}</b> اضافه می‌کنم' if job.target else f'<b>{name}</b> رو می‌سازم'}\n\n"
        f"{'🟩' * filled}{'⬜' * (10 - filled)}  {fa(handled)} از {fa(job.total)}"
    )
    if job.status == "queued":
        text = f"🕓 <b>{name}</b> توی صفه؛ پک قبلی که تموم بشه شروعش می‌کنم."
    elif note:
        text += f"\n\n⏳ {escape(note)}"
    elif not handled and job.total > 1 and not job.target:
        text += f"\n\nتا {fa(FIRST_BATCH)} تای اول یک‌جا آپلود می‌شن."
    return text, _markup([_button(job, "⏹ توقف", "stop", "danger")])


def paused(job: Job, reason: str) -> tuple[str, InlineKeyboardMarkup]:
    text = f"⏸ کار <b>{escape(job.target.title if job.target else job.title)}</b> متوقف شد.\n{escape(reason)}\n\n"
    if job.added:
        text += f"تا اینجا {fa(job.added)} تا اضافه شده و {fa(len(job.pending))} تا مونده:\n{_links(job)}"
    else:
        text += "هنوز چیزی اضافه نشده."
    return text, _markup(
        [_button(job, "▶️ ادامه بده", "build", "success")],
        [_button(job, "❌ همین‌جا تمومش کن", "cancel", "danger")],
    )


def done(job: Job) -> tuple[str, InlineKeyboardMarkup | None]:
    if not job.added:
        return "❌ تلگرام هیچ‌کدوم از فایل‌ها رو قبول نکرد.\n" + rejected_block(job.rejected), None
    text = f"✅ آماده‌ست! {fa(job.added)} تا {KIND_LABEL[job.kind]} اضافه شد.\n\n{_links(job)}"
    if job.kind == CUSTOM_EMOJI:
        text += "\n\n<i>برای فرستادن ایموجی متحرک توی چت‌ها، اکانت پرمیوم لازمه.</i>"
    text += rejected_block(job.rejected)
    rows = [
        [InlineKeyboardButton(text=f"👀 {pack.title}", url=pack_url(job.kind, pack.name), style="primary")]
        for pack in job.packs
        if pack.new
    ]
    return text, _markup(*rows)
