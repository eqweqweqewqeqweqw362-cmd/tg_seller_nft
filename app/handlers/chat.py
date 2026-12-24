from __future__ import annotations

import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

from app import config
from app.codes import parse_code
from app.db import get_offer, set_status, update_offer
from app.ui import (auto_kb, deep_link, manual_kb, nick_of, notify_manager,
                    offer_kb, preview, render)
from app.utils import now

log = logging.getLogger("chat")
router = Router(name="chat")


@router.business_message(F.text)
async def on_business_message(message: Message, bot: Bot):
    parsed = parse_code(message.text)
    if not parsed:
        return
    kind, code = parsed
    offer = get_offer(code)
    if not offer or offer["status"] != "pending" or offer["kind"] != kind:
        return
    if message.from_user and message.from_user.id != offer["manager_id"]:
        return
    if now() - offer["created_at"] > config.CODE_TTL:
        return await notify_manager(bot, offer["manager_id"],
                                    f"⌛ Код {code} истёк — создай новый оффер")

    bc = message.business_connection_id
    client = message.chat
    client_name = client.first_name or client.title or str(client.id)
    client_username = f"@{client.username}" if client.username else "—"

    try:
        await bot.delete_business_messages(business_connection_id=bc,
                                           message_ids=[message.message_id])
    except TelegramAPIError as e:
        log.warning("удаление кода: %s", e)
        await notify_manager(bot, offer["manager_id"],
                             "⚠️ Не смог удалить сообщение с кодом — проверь право «Удаление сообщений».")

    tpl = "offer_auto" if kind == "auto" else "offer"
    try:
        sent = await bot.send_message(
            chat_id=client.id, business_connection_id=bc,
            text=render(tpl, offer), reply_markup=offer_kb(code),
            link_preview_options=preview(offer["url"]),
        )
    except TelegramAPIError as e:
        return await notify_manager(bot, offer["manager_id"], f"❌ Оффер не отправлен: {e}")

    update_offer(code, status="sent", business_connection_id=bc, chat_id=client.id,
                 message_id=sent.message_id, client_id=client.id,
                 client_name=client_name, client_username=client.username, sent_at=now())
    await notify_manager(bot, offer["manager_id"],
                         f"📤 Оффер <code>{code}</code> отправлен (менеджер {escape(nick_of(offer))})\n"
                         f'👤 <a href="tg://user?id={client.id}">{escape(client_name)}</a> {client_username}')


@router.callback_query(F.data.startswith("offer:"))
async def on_offer_button(callback: CallbackQuery, bot: Bot):
    _, action, code = callback.data.split(":")
    offer = get_offer(code)
    if not offer:
        return await callback.answer("Оффер не найден", show_alert=True)
    if offer["status"] != "sent":
        return await callback.answer("Сделка уже закрыта", show_alert=True)
    if callback.from_user.id not in {offer["client_id"], offer["manager_id"]}:
        return await callback.answer("Кнопки только для клиента и менеджера", show_alert=True)

    if now() - (offer["sent_at"] or 0) > config.OFFER_TTL:
        status, text, kb = "expired", render("expired", offer), None
    elif action == "accept":
        status = "accepted"
        if offer["kind"] == "auto":
            text, kb = render("accepted_auto", offer), auto_kb(code)
            update_offer(code, auto_state="wait_connect")
            try:
                await callback.answer(url=deep_link(code))
            except TelegramAPIError:
                await callback.answer()
        else:
            text, kb = render("accepted", offer), manual_kb(offer["url"], nick_of(offer))
            await callback.answer()
    else:
        status, text, kb = "declined", render("declined", offer), None
        await callback.answer()

    try:
        await bot.edit_message_text(
            chat_id=offer["chat_id"], message_id=offer["message_id"],
            business_connection_id=offer["business_connection_id"],
            text=text, reply_markup=kb, link_preview_options=preview(offer["url"]),
        )
    except TelegramAPIError as e:
        log.warning("edit оффера: %s", e)

    set_status(code, status)

    who = (f"@{callback.from_user.username}" if callback.from_user.username
           else callback.from_user.full_name)
    if status == "accepted":
        mode = "⚡ автопередача" if offer["kind"] == "auto" else "🅰️ вручную"
        await notify_manager(bot, offer["manager_id"],
                             f"✅ Клиент {escape(who)} принял <code>{code}</code> ({mode})\n"
                             f"🎁 {escape(offer['title'])} за {offer['stars']}⭐")
    elif status == "declined":
        await notify_manager(bot, offer["manager_id"],
                             f"❌ Клиент {escape(who)} отклонил <code>{code}</code>")
    else:
        await notify_manager(bot, offer["manager_id"], f"⌛ Сделка <code>{code}</code> истекла")
