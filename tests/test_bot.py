import asyncio

import pytest_asyncio

from packbot import app as app_module
from packbot import builder as builder_module
from packbot.app import App
from packbot.config import Config

from .fake_telegram import OWNER, FakeTelegram, tgs, zipped


class Running:
    """The real bot, polling the fake server."""

    def __init__(self, server, data_dir, owner=OWNER):
        self.app = App(Config("1:T", owner, server.url, data_dir))
        self.task = asyncio.create_task(self.app.run())

    async def stop(self):
        for build in list(self.app.tasks.values()):
            build.cancel()
        await self.app.dispatcher.stop_polling()
        await self.task
        await self.app.bot.session.close()
        self.app.store.db.close()


@pytest_asyncio.fixture
async def tg(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "PROGRESS_EVERY", 0)
    monkeypatch.setattr(builder_module, "NETWORK_TRIES", 3)
    server = FakeTelegram()
    await server.start()
    server.bot = Running(server, tmp_path)

    async def restart():
        await server.bot.stop()
        server.bot = Running(server, tmp_path)

    server.restart = restart
    yield server
    await server.bot.stop()
    await server.stop()


def many(count: int, start: int = 0) -> dict[str, bytes]:
    return {f"{number}.tgs": tgs(number) for number in range(start, start + count)}


async def open_card(tg, files, name="Cute_Cats.zip"):
    tg.send_file(name, zipped(files))
    return (await tg.until("آیدی: <code>"))[0]


async def test_small_sticker_pack(tg):
    tg.say("/start")
    await tg.until("سلام")
    card = await open_card(tg, {"1.tgs": tgs(1), "2_😂.tgs": tgs(2), "3.tgs": b"bad", "note.txt": b"x"})
    text = tg.messages[card]["text"]
    assert "۲ فایل آماده" in text and "۱ رد شده" in text and "۱ فایل غیر tgs" in text and "Cute Cats" in text
    tg.tap(card, "بساز")
    message, text = await tg.until("آماده‌ست")
    assert message == card, "the flow stays in one message"
    (pack,) = tg.sets.values()
    assert pack["type"] == "regular" and pack["title"] == "Cute Cats"
    assert pack["name"].startswith("cute_cats_") and pack["name"].endswith("_by_MyPackBot")
    assert [sticker["emoji"] for sticker in pack["stickers"]] == [["⭐"], ["😂"]]
    assert f"https://t.me/addstickers/{pack['name']}" in text and "3.tgs" in text
    assert tg.messages[card]["keyboard"][0][0]["url"].endswith(pack["name"])


async def test_everything_on_the_card_can_be_changed(tg):
    card = await open_card(tg, many(3))
    tg.tap(card, "ایموجی")
    await tg.until("نوع: <b>✨ ایموجی")
    tg.tap(card, "اسم پک")
    await tg.until("اسم پک رو بفرست")
    tg.say("پک <گربه> & من")
    await tg.until("پک &lt;گربه&gt; &amp; من")
    tg.tap(card, "آیدی")
    await tg.until("آیدی پک رو بفرست")
    for bad, problem in (("گربه", "حرف انگلیسی شروع"), ("a__b", "پشت سر هم"), ("a" * 60, "⚠️ آیدی حداکثر ۴۶")):
        tg.say(bad)
        await tg.until(problem)
    tg.say("my_cats")
    await tg.until("<code>my_cats_by_MyPackBot</code>")
    tg.tap(card, "🙂 ایموجی")
    await tg.until("ایموجی پیش‌فرض رو بفرست")
    tg.say("سلام")
    await tg.until("ایموجی پیدا نکردم")
    tg.say("😎🔥")
    await tg.until("ایموجی پیش‌فرض: 😎🔥")
    tg.tap(card, "بساز")
    await tg.until("https://t.me/addemoji/my_cats_by_MyPackBot")
    pack = tg.sets["my_cats_by_mypackbot"]
    assert pack["type"] == "custom_emoji" and pack["title"] == "پک <گربه> & من"
    assert pack["stickers"][0]["emoji"] == ["😎", "🔥"]
    assert len(tg.bot_messages()) == 1, "one message, no leftovers"


async def test_quick_messages_are_handled_in_order(tg):
    card = await open_card(tg, many(1))
    tg.tap(card, "آیدی")
    await tg.until("آیدی پک رو بفرست")
    tg.say("a" * 60)
    tg.say("my_cats")
    await tg.until("آیدی: <code>my_cats_by_MyPackBot</code>")
    await asyncio.sleep(0.2)
    assert "آیدی: <code>my_cats_by_MyPackBot</code>" in tg.messages[card]["text"]


async def test_big_zip_is_split_into_packs(tg):
    card = await open_card(tg, many(130))
    assert "۲ تا پک" in tg.messages[card]["text"]
    tg.tap(card, "بساز")
    await tg.until("آماده‌ست")
    first, second = tg.sets.values()
    assert (len(first["stickers"]), len(second["stickers"])) == (120, 10)
    assert second["title"] == "Cute Cats (2)" and "_2_by_" in second["name"]
    order = [s["data"] for s in first["stickers"] + second["stickers"]]
    assert order == [tgs(number) for number in range(130)]


async def test_emoji_pack_holds_200(tg):
    card = await open_card(tg, many(200))
    tg.tap(card, "✨ ایموجی")
    await tg.until("نوع: <b>✨ ایموجی")
    assert "تا پک می‌سازم" not in tg.messages[card]["text"]
    tg.tap(card, "بساز")
    await tg.until("۲۰۰ تا ✨ ایموجی")
    assert [len(pack["stickers"]) for pack in tg.sets.values()] == [200]


async def test_file_refused_by_telegram_is_skipped(tg):
    tg.refuse[tgs(1)] = "Bad Request: STICKER_TGS_NOTGS"
    tg.refuse[tgs(55)] = "Bad Request: STICKER_TGS_NOTGS"
    card = await open_card(tg, many(60))
    tg.tap(card, "بساز")
    _, text = await tg.until("آماده‌ست")
    (pack,) = tg.sets.values()
    assert len(pack["stickers"]) == 58
    assert "1.tgs" in text and "55.tgs" in text and "STICKER_TGS_NOTGS" in text


async def test_emoji_telegram_does_not_know_falls_back(tg):
    card = await open_card(tg, {"1_🚫.tgs": tgs(1), "2.tgs": tgs(2)})
    tg.tap(card, "بساز")
    await tg.until("آماده‌ست! ۲ تا")
    (pack,) = tg.sets.values()
    assert [sticker["emoji"] for sticker in pack["stickers"]] == [["⭐"], ["⭐"]]


async def test_waits_out_flood_limits(tg):
    tg.flood = [1, 1]
    card = await open_card(tg, many(3))
    tg.tap(card, "بساز")
    await tg.until("صبر کنم")
    await tg.until("آماده‌ست! ۳ تا")


async def test_lost_answers_do_not_duplicate(tg):
    tg.lose_answers = 1
    card = await open_card(tg, many(52))
    tg.tap(card, "بساز")
    await tg.until("آماده‌ست! ۵۲ تا")
    assert [len(pack["stickers"]) for pack in tg.sets.values()] == [52]


async def test_stop_and_continue(tg):
    tg.delay = 0.05
    card = await open_card(tg, many(70))
    tg.tap(card, "بساز")
    await tg.until("۵۳ از ۷۰")
    tg.tap(card, "توقف")
    await tg.until("متوقف شد")
    (pack,) = tg.sets.values()
    assert 53 <= len(pack["stickers"]) < 70
    tg.tap(card, "ادامه")
    await tg.until("آماده‌ست! ۷۰ تا")
    assert len(tg.sets) == 1 and len(pack["stickers"]) == 70


async def test_general_error_pauses_without_losing_files(tg):
    tg.refuse_all = "Bad Request: SOMETHING_BROKE"
    card = await open_card(tg, many(20))
    tg.tap(card, "بساز")
    _, text = await tg.until("پشت سر هم رو رد کرد")
    assert "۲۰ فایل آماده" in text and "SOMETHING_BROKE" in text
    tg.refuse_all = None
    tg.tap(card, "بساز")
    await tg.until("آماده‌ست! ۲۰ تا")


async def test_taken_id_goes_back_to_the_card(tg):
    card = await open_card(tg, many(2))
    tg.tap(card, "آیدی")
    await tg.until("آیدی پک رو بفرست")
    tg.say("cats")
    await tg.until("<code>cats_by_MyPackBot</code>")
    tg.sets["cats_by_mypackbot"] = {"name": "cats_by_MyPackBot", "title": "x", "type": "regular", "stickers": [1]}
    tg.tap(card, "بساز")
    await tg.until("قبلاً گرفته شده")
    tg.tap(card, "آیدی")
    await tg.until("آیدی پک رو بفرست")
    tg.say("cats")
    await tg.until("یکی دیگه بفرست")
    tg.say("cats2_by_MyPackBot")
    await tg.until("<code>cats2_by_MyPackBot</code>")
    tg.tap(card, "بساز")
    await tg.until("آماده‌ست")


async def test_double_tap_builds_once_and_second_zip_queues(tg):
    tg.delay = 0.05
    first = await open_card(tg, many(60))
    tg.tap(first, "بساز")
    tg.tap(first, "بساز")
    await tg.until("از ۶۰")
    tg.send_file("two.zip", zipped(many(3, 500)))
    second, _ = await tg.until("two.zip")
    tg.tap(second, "بساز")
    await tg.until("توی صفه")
    tg.tap(second, "توقف")
    await tg.until("خودت متوقفش کردی")
    tg.tap(second, "بساز")
    await tg.until("آماده‌ست! ۶۰ تا")
    await tg.until("آماده‌ست! ۳ تا")
    assert tg.count("createNewStickerSet") == 2


async def test_cancel_and_stale_buttons(tg):
    card = await open_card(tg, many(2))
    keyboard = tg.messages[card]["keyboard"]
    tg.tap(card, "لغو")
    await tg.until("لغو شد")
    tg.messages[card]["keyboard"] = keyboard
    tg.tap(card, "بساز")
    for _ in range(100):
        if tg.alerts():
            break
        await asyncio.sleep(0.02)
    assert "قدیمی" in tg.alerts()[-1] and not tg.sets


async def test_wrong_input_gets_a_clear_answer(tg):
    tg.send_file("a.rar", b"x")
    await tg.until("فقط فایل <b>zip")
    tg.send_file("big.zip", b"x", size=21 * 1024 * 1024)
    await tg.until("بزرگ‌تره")
    tg.send_file("broken.zip", b"x")
    await tg.until("سالمی نیست")
    tg.say("سلام خوبی")
    await tg.until("یه فایل زیپ بفرست")
    tg.send_file("bad.zip", zipped({f"{'<b>&' * 20}{n}.tgs": f"bad{n}".encode() for n in range(300)}))
    await tg.until("هیچ فایل سالمی نبود")
    number, _ = await tg.until("لیست کامل")
    assert tg.messages[number]["document"].decode("utf-8-sig").count("\n") == 299


async def test_strangers_are_kept_out(tg):
    card = await open_card(tg, many(2))
    tg.say("/start", user=999)
    await tg.until("شخصیه")
    tg.send_file("x.zip", zipped(many(2)), user=999)
    tg.tap(card, "بساز", user=999)
    for _ in range(100):
        if tg.alerts():
            break
        await asyncio.sleep(0.02)
    assert "شخصیه" in tg.alerts()[-1] and not tg.sets and tg.count("getFile") == 1


async def test_first_run_without_owner_shows_the_id(tmp_path):
    server = FakeTelegram()
    await server.start()
    bot = Running(server, tmp_path, owner=None)
    server.say("/start", user=4242)
    await server.until("<code>4242</code>")
    await bot.stop()
    await server.stop()
