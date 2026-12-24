import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app import config
from app.handlers import build_router


async def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot = Bot(config.TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    me = await bot.get_me()
    config.BOT_USERNAME = me.username
    logging.info("запущен @%s", me.username)

    dp = Dispatcher()
    dp.include_router(build_router())
    await dp.start_polling(bot, allowed_updates=[
        "message", "callback_query", "business_connection",
        "business_message", "edited_business_message", "deleted_business_messages",
    ])


if __name__ == "__main__":
    asyncio.run(main())
