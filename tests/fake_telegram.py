"""A small stand-in for the Telegram Bot API, enforcing the documented sticker rules."""

import asyncio
import gzip
import io
import itertools
import json
import re
import zipfile

from aiohttp import web

BOT = "MyPackBot"
OWNER = 111


def tgs(tag: object = 0, **changes: object) -> bytes:
    animation = {"tgs": 1, "v": "5.5.2", "fr": 60, "ip": 0, "op": 120, "w": 512, "h": 512, "layers": [], "nm": str(tag)}
    animation.update(changes)
    return gzip.compress(json.dumps(animation).encode(), mtime=0)


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    return buffer.getvalue()


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.updates: asyncio.Queue = asyncio.Queue()
        self.files: dict[str, bytes] = {}
        self.sets: dict[str, dict] = {}
        self.messages: dict[int, dict] = {}
        self.refuse: dict[bytes, str] = {}  # sticker bytes → error text
        self.refuse_all: str | None = None
        self.flood: list[int] = []  # retry_after values for the next sticker calls
        self.lose_answers = 0  # process this many sticker calls but drop the connection
        self.delay = 0.0
        self.ids = itertools.count(1)
        self.url = ""

    async def start(self) -> None:
        app = web.Application(client_max_size=100 * 1024 * 1024)
        app.router.add_route("*", "/bot{token}/{method}", self._handle)
        app.router.add_get("/file/bot{token}/{path}", self._file)
        # Drop a request when its bot goes away, or a stopped bot would swallow the next update.
        self.runner = web.AppRunner(app, shutdown_timeout=0.1, handler_cancellation=True)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    async def stop(self) -> None:
        await self.runner.cleanup()

    # --- what the user does -----------------------------------------------------------------

    def _user(self, user: int) -> dict:
        return {"id": user, "is_bot": False, "first_name": "U"}

    def _push(self, user: int, **content: object) -> int:
        number = next(self.ids)
        message = {"message_id": number, "date": 1, "chat": {"id": user, "type": "private"},
                   "from": self._user(user), **content}
        self.messages[number] = {"user": True}
        self.updates.put_nowait({"message": message})
        return number

    def say(self, text: str, user: int = OWNER) -> int:
        extra = {"entities": [{"type": "bot_command", "offset": 0, "length": len(text)}]} if text[0] == "/" else {}
        return self._push(user, text=text, **extra)

    def send_file(self, name: str, data: bytes, size: int | None = None, user: int = OWNER) -> int:
        key = f"file{next(self.ids)}"
        self.files[key] = data
        return self._push(user, document={"file_id": key, "file_unique_id": key, "file_name": name,
                                          "file_size": size or len(data)})

    def tap(self, message_id: int, label: str, user: int = OWNER) -> None:
        button = next(b for row in self.messages[message_id]["keyboard"] for b in row if label in b["text"])
        self.updates.put_nowait({"callback_query": {
            "id": str(next(self.ids)), "from": self._user(user), "chat_instance": "1", "data": button["callback_data"],
            "message": {"message_id": message_id, "date": 1, "chat": {"id": user, "type": "private"}, "text": "x"}}})

    # --- what the test looks at -------------------------------------------------------------

    def bot_messages(self) -> list[tuple[int, dict]]:
        return [(number, item) for number, item in self.messages.items() if not item.get("user")]

    async def until(self, text: str, seconds: float = 15) -> tuple[int, str]:
        for _ in range(int(seconds / 0.02)):
            for number, item in reversed(self.bot_messages()):
                if text in item["text"]:
                    return number, item["text"]
            await asyncio.sleep(0.02)
        raise AssertionError(f"never saw {text!r}; last: {self.bot_messages()[-1:]}")

    def count(self, method: str) -> int:
        return sum(1 for name, _ in self.calls if name == method)

    def alerts(self) -> list[str]:
        return [data["text"] for name, data in self.calls if name == "answerCallbackQuery" and data.get("text")]

    # --- the API ----------------------------------------------------------------------------

    async def _file(self, request: web.Request) -> web.Response:
        return web.Response(body=self.files[request.match_info["path"]])

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        method = request.match_info["method"]
        data = {}
        for key, value in (await request.post()).items():
            data[key] = value.file.read() if isinstance(value, web.FileField) else value
        if method != "getUpdates":
            self.calls.append((method, data))
        try:
            result = await getattr(self, f"do_{method}")(data)
        except Refused as error:
            body = {"ok": False, "error_code": error.code, "description": error.text}
            if error.retry_after:
                body["parameters"] = {"retry_after": error.retry_after}
            return web.json_response(body, status=error.code)
        if method in ("createNewStickerSet", "addStickerToSet") and self.lose_answers:
            self.lose_answers -= 1
            request.transport.close()
        return web.json_response({"ok": True, "result": result})

    async def do_getMe(self, data: dict) -> dict:
        flags = ("can_join_groups", "can_read_all_group_messages", "supports_guest_queries", "supports_inline_queries",
                 "needs_inline_query_location", "can_connect_to_business", "has_main_web_app", "has_topics_enabled",
                 "allows_users_to_create_topics", "has_topic_sidebar", "can_manage_bots",
                 "supports_join_request_queries")
        return {"id": 1, "is_bot": True, "first_name": "B", "username": BOT, **dict.fromkeys(flags, False)}

    async def do_getUpdates(self, data: dict) -> list:
        try:
            update = await asyncio.wait_for(self.updates.get(), 0.5)
        except TimeoutError:
            return []
        return [{"update_id": next(self.ids), **update}]

    async def do_setMyCommands(self, data: dict) -> bool:
        return True

    async def do_answerCallbackQuery(self, data: dict) -> bool:
        return True

    async def do_deleteMessage(self, data: dict) -> bool:
        self.messages.pop(int(data["message_id"]))
        return True

    async def do_getFile(self, data: dict) -> dict:
        return {"file_id": data["file_id"], "file_unique_id": "u", "file_path": data["file_id"]}

    def _store(self, number: int, data: dict) -> dict:
        text = data.get("text") or data.get("caption", "")
        plain = check_html(text)
        if len(plain) > 4096:
            raise Refused("Bad Request: MESSAGE_TOO_LONG")
        keyboard = json.loads(data["reply_markup"])["inline_keyboard"] if data.get("reply_markup") else []
        for button in itertools.chain(*keyboard):
            if len(button.get("callback_data", "").encode()) > 64:
                raise Refused("Bad Request: BUTTON_DATA_INVALID")
        self.messages[number] = {"text": text, "keyboard": keyboard, "document": data.get("document")}
        return {"message_id": number, "date": 1, "chat": {"id": int(data["chat_id"]), "type": "private"}, "text": plain}

    async def do_sendMessage(self, data: dict) -> dict:
        return self._store(next(self.ids), data)

    async def do_sendDocument(self, data: dict) -> dict:
        attached = data["document"].removeprefix("attach://")
        return self._store(next(self.ids), {**data, "document": data[attached]})

    async def do_editMessageText(self, data: dict) -> dict:
        number = int(data["message_id"])
        old = self.messages.get(number)
        if old is None:
            raise Refused("Bad Request: message to edit not found")
        keyboard = json.loads(data["reply_markup"])["inline_keyboard"] if data.get("reply_markup") else []
        if old["text"] == data["text"] and old["keyboard"] == keyboard:
            raise Refused("Bad Request: message is not modified: specified new message content is the same")
        return self._store(number, data)

    async def do_getStickerSet(self, data: dict) -> dict:
        found = self.sets.get(data["name"].lower())
        if not found:
            raise Refused("Bad Request: STICKERSET_INVALID")
        sticker = {"file_id": "s", "file_unique_id": "s", "type": found["type"], "width": 512, "height": 512,
                   "is_animated": True, "is_video": False}
        return {"name": found["name"], "title": found["title"], "sticker_type": found["type"],
                "stickers": [sticker] * len(found["stickers"])}

    async def _sticker_call(self) -> None:
        await asyncio.sleep(self.delay)
        if self.flood:
            seconds = self.flood.pop(0)
            raise Refused(f"Too Many Requests: retry after {seconds}", 429, seconds)
        if self.refuse_all:
            raise Refused(self.refuse_all)

    def _sticker(self, item: dict, data: dict) -> dict:
        assert item["format"] == "animated"
        blob = data[item["sticker"].removeprefix("attach://")]
        if blob in self.refuse:
            raise Refused(self.refuse[blob])
        if not 1 <= len(item["emoji_list"]) <= 20 or "🚫" in item["emoji_list"]:
            raise Refused("Bad Request: invalid sticker emojis")
        return {"data": blob, "emoji": item["emoji_list"]}

    async def do_createNewStickerSet(self, data: dict) -> bool:
        await self._sticker_call()
        name = data["name"]
        assert int(data["user_id"]) == OWNER
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or "__" in name or len(name) > 64 \
                or not name.lower().endswith(f"_by_{BOT.lower()}"):
            raise Refused("Bad Request: invalid sticker set name is specified")
        if name.lower() in self.sets:
            raise Refused("Bad Request: sticker set name is already occupied")
        if not 1 <= len(data["title"]) <= 64:
            raise Refused("Bad Request: invalid sticker set title is specified")
        items = json.loads(data["stickers"])
        if not 1 <= len(items) <= 50:
            raise Refused("Bad Request: wrong number of stickers")
        stickers = [self._sticker(item, data) for item in items]
        self.sets[name.lower()] = {"name": name, "title": data["title"], "type": data["sticker_type"],
                                   "stickers": stickers}
        return True

    async def do_addStickerToSet(self, data: dict) -> bool:
        await self._sticker_call()
        found = self.sets.get(data["name"].lower())
        if not found:
            raise Refused("Bad Request: STICKERSET_INVALID")
        sticker = self._sticker(json.loads(data["sticker"]), data)
        if any(old["data"] == sticker["data"] for old in found["stickers"]):
            return True
        if len(found["stickers"]) >= {"regular": 120, "custom_emoji": 200}[found["type"]]:
            raise Refused("Bad Request: STICKERS_TOO_MUCH")
        found["stickers"].append(sticker)
        return True


class Refused(Exception):
    def __init__(self, text: str, code: int = 400, retry_after: int = 0):
        self.text, self.code, self.retry_after = text, code, retry_after


def check_html(text: str) -> str:
    """Fail like Telegram does on broken HTML, and return the visible text."""
    open_tags = []
    for closing, tag in re.findall(r"<(/?)(\w+)[^>]*>", text):
        if tag not in ("b", "i", "code", "blockquote"):
            raise Refused(f"Bad Request: can't parse entities: unsupported tag {tag}")
        if not closing:
            open_tags.append(tag)
        elif not open_tags or open_tags.pop() != tag:
            raise Refused("Bad Request: can't parse entities: tags do not match")
    if open_tags:
        raise Refused("Bad Request: can't parse entities: unclosed tag")
    return re.sub(r"<[^>]+>", "", text)
