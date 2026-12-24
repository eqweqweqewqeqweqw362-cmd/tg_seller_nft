from __future__ import annotations

import logging

from aiogram import Bot, Router
from aiogram.types import BusinessConnection

from app import config
from app.db import find_client_deal, save_client_connection, save_manager_connection
from app.gifts import rights_missing
from app.handlers.client import try_prepare_transfer
from app.ui import NO_PREVIEW, notify_manager

log = logging.getLogger("connection")
router = Router(name="connection")


@router.business_connection()
async def on_business_connection(event: BusinessConnection, bot: Bot):
    log.info("connection %s owner=%s enabled=%s", event.id, event.user.id, event.is_enabled)

    if config.is_manager(event.user.id):
        save_manager_connection(event)
        if event.is_enabled:
            await notify_manager(bot, event.user.id, "🔗 Бизнес-подключение менеджера активно.")
        return

    save_client_connection(event)
    if not event.is_enabled:
        return

    deal = find_client_deal(event.user.id)
    if not deal:
        return await bot.send_message(
            event.user.id,
            "🔗 Подключение есть, но активной сделки не нашёл.\nОткрой бота по кнопке из сделки.",
            link_preview_options=NO_PREVIEW)

    missing = rights_missing(event.rights)
    if missing:
        return await bot.send_message(
            event.user.id, "⚠️ Не хватает разрешений: " + ", ".join(missing),
            link_preview_options=NO_PREVIEW)

    await try_prepare_transfer(bot, deal, event.id)
