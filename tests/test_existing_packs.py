"""Adding to packs that already exist."""

import asyncio

from .fake_telegram import tgs, zipped
from .test_bot import many, open_card, tg  # noqa: F401  (tg is a fixture)


async def build(tg, files, name="Cats.zip", kind=None):
    """Make a new pack and return it."""
    before = set(tg.sets)
    card = await open_card(tg, files, name)
    if kind:
        tg.tap(card, kind)
        await tg.until(f"نوع: <b>{kind}")
    tg.tap(card, "🚀 بساز")
    await tg.until(f"آماده‌ست! {len(files)}".translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")))
    tg.messages.clear()
    (new,) = set(tg.sets) - before
    return tg.sets[new]


def datas(pack):
    return [sticker["data"] for sticker in pack["stickers"]]


async def test_pick_from_the_list_and_skip_what_is_already_there(tg):
    pack = await build(tg, many(5), kind="✨ ایموجی")
    card = await open_card(tg, many(8), "more.zip")
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "✨ Cats")
    _, text = await tg.until("اضافه می‌شه به: <b>Cats</b>")
    assert "✨ ایموجی · الان ۵ از ۲۰۰" in text and "۳ فایل آماده" in text and "۵ فایل از قبل" in text
    assert "نمی‌شناسم" not in text
    tg.tap(card, "اضافه کن")
    message, text = await tg.until("آماده‌ست! ۳ تا ✨ ایموجی")
    assert message == card and "(جمعاً ۸ تا)" in text and f"t.me/addemoji/{pack['name']}" in text
    assert len(tg.sets) == 1 and datas(pack) == [tgs(number) for number in range(8)]


async def test_overflow_goes_to_the_next_numbered_pack(tg):
    first = await build(tg, many(118))
    card = await open_card(tg, many(5, 500), "more.zip")
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "Cats")
    _, text = await tg.until("اضافه می‌شه به")
    assert "فقط ۲ تا جا مونده" in text and "۳ تای بقیه" in text and "«Cats (2)»" in text
    tg.tap(card, "اضافه کن")
    await tg.until("آماده‌ست! ۵ تا")
    second = next(pack for pack in tg.sets.values() if pack is not first)
    assert len(first["stickers"]) == 120 and second["title"] == "Cats (2)"
    assert datas(second) == [tgs(number) for number in (502, 503, 504)]
    tg.messages.clear()

    # A full pack still works, and numbering goes on from the pack that was picked.
    card = await open_card(tg, many(118, 600), "third.zip")
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "Cats (2)")
    await tg.until("«Cats (3)»")
    tg.tap(card, "اضافه کن")
    await tg.until("آماده‌ست! ۱۱۸ تا")
    third = next(pack for pack in tg.sets.values() if pack["title"] == "Cats (3)")
    assert third["name"] == first["name"].replace("_by_", "_3_by_") and len(third["stickers"]) == 1


async def test_packs_command_survives_a_restart(tg):
    pack = await build(tg, many(2))
    await tg.restart()
    tg.say("/packs")
    shelf, _ = await tg.until("کدوم پک؟")
    tg.tap(shelf, "Cats")
    _, text = await tg.until("حالا زیپ رو بفرست")
    assert "۲ از ۱۲۰" in text and pack["name"] in text
    tg.send_file("new.zip", zipped(many(3, 10)))
    card, _ = await tg.until("اضافه می‌شه به: <b>Cats</b>")
    tg.tap(card, "اضافه کن")
    await tg.until("آماده‌ست! ۳ تا")
    assert len(tg.sets) == 1 and len(pack["stickers"]) == 5
    tg.messages.clear()
    await open_card(tg, many(1, 50), "next.zip")  # the choice was for one zip only


async def test_packs_command_can_be_called_off(tg):
    await build(tg, many(2))
    tg.say("/packs")
    shelf, _ = await tg.until("کدوم پک؟")
    tg.tap(shelf, "Cats")
    await tg.until("حالا زیپ رو بفرست")
    tg.tap(shelf, "بی‌خیال")
    await tg.until("یه پک جدید می‌شه")
    await open_card(tg, many(1, 50))


async def test_unlisted_pack_by_link(tg):
    tg.sets["old_by_mypackbot"] = {"name": "old_by_MyPackBot", "title": "Old", "type": "custom_emoji",
                                   "stickers": [{"data": b"?", "emoji": ["⭐"]}] * 4}
    tg.sets["other_by_someone"] = {"name": "other_by_Someone", "title": "x", "type": "regular", "stickers": [{"data": b""}]}
    card = await open_card(tg, many(2))
    tg.tap(card, "پک قبلی")
    await tg.until("هنوز پکی توی لیستم نیست")
    tg.say("https://t.me/addstickers/other_by_Someone")
    await tg.until("من نساختم")
    tg.say("https://t.me/addemoji/gone_by_MyPackBot")
    await tg.until("روی تلگرام نیست")
    tg.say("https://t.me/addemoji/old_by_MyPackBot")
    _, text = await tg.until("اضافه می‌شه به: <b>Old</b>")
    assert "الان ۴ از ۲۰۰" in text and "نمی‌شناسم" in text
    tg.tap(card, "اضافه کن")
    await tg.until("آماده‌ست! ۲ تا ✨ ایموجی")
    assert len(tg.sets["old_by_mypackbot"]["stickers"]) == 6
    tg.messages.clear()
    tg.say("https://t.me/addemoji/old_by_MyPackBot")  # a link on its own works like /packs
    await tg.until("حالا زیپ رو بفرست")


async def test_back_to_a_new_pack_restores_the_card(tg):
    await build(tg, many(3), kind="✨ ایموجی")
    card = await open_card(tg, many(5), "Dogs.zip")
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "Cats")
    await tg.until("۲ فایل آماده")
    tg.tap(card, "پک جدید")
    _, text = await tg.until("آیدی: <code>dogs_")
    assert "۵ فایل آماده" in text and "🎭 استیکر" in text and "اسم پک: <b>Dogs</b>" in text
    tg.tap(card, "🚀 بساز")
    await tg.until("آماده‌ست! ۵ تا 🎭")
    dogs = next(pack for pack in tg.sets.values() if pack["title"] == "Dogs")
    assert datas(dogs) == [tgs(number) for number in range(5)]


async def test_nothing_new_and_deleted_pack(tg):
    pack = await build(tg, many(3))
    card = await open_card(tg, many(3))
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "Cats")
    await tg.until("از قبل توی «Cats» هستن")
    tg.sets.clear()
    tg.tap(card, "Cats")
    await tg.until("روی تلگرام نیست")
    await tg.until("هنوز پکی توی لیستم نیست")
    assert pack["name"].lower() not in tg.sets


async def test_sticker_deleted_in_the_app_can_be_added_again(tg):
    pack = await build(tg, many(3))
    del pack["stickers"][1]
    card = await open_card(tg, {"1.tgs": tgs(1)})
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "Cats")
    await tg.until("نمی‌شناسم")
    tg.tap(card, "اضافه کن")
    await tg.until("آماده‌ست! ۱ تا")
    assert datas(pack) == [tgs(0), tgs(2), tgs(1)]


async def test_pack_cut_off_by_a_restart_can_be_finished(tg):
    tg.delay = 0.05
    card = await open_card(tg, many(70))
    tg.tap(card, "🚀 بساز")
    await tg.until("۵۵ از ۷۰")
    await tg.restart()
    tg.delay = 0
    tg.messages.clear()
    (pack,) = tg.sets.values()
    assert 55 <= len(pack["stickers"]) < 70
    card = await open_card(tg, many(70))
    tg.tap(card, "پک قبلی")
    await tg.until("کدوم پک؟")
    tg.tap(card, "Cute Cats")
    await tg.until("فایل از قبل")
    tg.tap(card, "اضافه کن")
    await tg.until("آماده‌ست")
    assert sorted(datas(pack)) == sorted(tgs(number) for number in range(70))


async def test_long_list_has_pages(tg):
    for number in range(10):
        tg.bot.app.store.save_pack(f"p{number}_by_MyPackBot", f"Pack {number}", "regular")
    tg.say("/packs")
    shelf, _ = await tg.until("کدوم پک؟")

    def titles():
        return [button["text"] for row in tg.messages[shelf]["keyboard"] for button in row]

    assert titles() == [f"🎭 Pack {number}" for number in range(9, 1, -1)] + ["قدیمی‌ترها ⬅️"]
    tg.tap(shelf, "قدیمی‌ترها")
    for _ in range(100):
        if "🎭 Pack 0" in titles():
            break
        await asyncio.sleep(0.02)
    assert titles() == ["🎭 Pack 1", "🎭 Pack 0", "➡️ جدیدترها"]
