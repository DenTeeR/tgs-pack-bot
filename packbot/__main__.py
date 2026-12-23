import asyncio
import logging
import sys

from aiogram.exceptions import TelegramNetworkError, TelegramNotFound, TelegramUnauthorizedError
from aiogram.utils.token import TokenValidationError

from .app import App
from .config import load


async def main() -> None:
    try:
        app = App(load())
    except TokenValidationError:
        sys.exit("BOT_TOKEN شکل درستی نداره. دوباره از @BotFather کپیش کن.")
    try:
        await app.run()
    except (TelegramUnauthorizedError, TelegramNotFound):
        sys.exit("تلگرام این BOT_TOKEN رو قبول نکرد. دوباره از @BotFather کپیش کن.")
    except TelegramNetworkError as error:
        sys.exit(f"به تلگرام وصل نشدم. اینترنت سرور رو چک کن: {error.message}")
    finally:
        await app.bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(main())
