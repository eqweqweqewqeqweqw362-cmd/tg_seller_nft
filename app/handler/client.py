from __future__ import annotations

from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from app import config
from app.codes import parse_code
from app.db import (find_client_deal, get_client_connection, get_offer,
                    update_offer)
from app.gifts import (check_gift, do_transfer, find_unique_gift, rights_missing)
from app.ui import (NO_PREVIEW, USAGE, connect_kb, consent_kb, nick_of,
                    notify_manager, render)
from app.utils import now, slug_from_url

router = Router(name="client")

CONNECT_TEXT = (
    "🔗 <b>Как подключить передачу</b>\n\n"
    "1. Настройки → <b>Telegram для бизнеса</b> → <b>Чат-боты</b>\n"
    "2. Введи <code>@{bot}</code>\n"
    "3. Выбери доступ к чатам (можно «Все личные чаты»)\n"
    "4. В разрешениях включи:\n"
    "   • просмотр подарков и звёзд\n"
    "   • передача и улучшение подарков\n"
    "   • передача звёзд (если передача платная)\n"
    "5. Вернись сюда и нажми «Я подключил»\n\n"
    "Нужен Telegram Premium. Бот передаст <b>только подарок из этой сделки</b>.\n"
    "После передачи отключи бота в тех же настройках."
)


@router.message(CommandStart(), F.chat.type == "private")
async def cmd_start(message: Message, command: CommandObject):
    if config.is_manager(message.from_user.id):
        return await message.answer(USAGE, link_preview_options=NO_PREVIEW)

    parsed = parse_code(command.args or "")
    if not parsed:
        return await message.answer(
            "Привет! Я бот передачи подарков.\nОткрой меня по кнопке «Передать подарок» из сделки.",
            link_preview_options=NO_PREVIEW)

    _, code = parsed
    deal = get_offer(code)
    if not deal or deal["client_id"] != message.from_user.id:
        return await message.answer("Сделка не найдена или принадлежит другому пользователю.")
    if deal["status"] != "accepted":
        return await message.answer("Сделка ещё не принята или уже закрыта.")
    if deal["kind"] != "auto":
        return await message.answer(
            f"Эта сделка передаётся вручную.\nПередайте подарок менеджеру {escape(nick_of(deal))}\n{deal['url']}",
            link_preview_options=NO_PREVIEW)

    await message.answer(CONNECT_TEXT.format(bot=config.BOT_USERNAME),
                         reply_markup=connect_kb(code), link_preview_options=NO_PREVIEW)


async def try_prepare_transfer(bot: Bot, deal, bc_id: str):
    slug = slug_from_url(deal["url"])
    try:
        g = await find_unique_gift(bot, bc_id, slug)
    except TelegramAPIError as e:
        return await bot.send_message(deal["client_id"], f"⚠️ Не смог получить подарки: {e}")

    chk = check_gift(g, slug)
    if not chk.ok:
        return await bot.send_message(
            deal["client_id"],
            f"❌ {chk.reason}\n\nПередай подарок вручную: {escape(nick_of(deal))}\n{deal['url']}",
            link_preview_options=NO_PREVIEW)

    update_offer(deal["code"], client_bc_id=bc_id, gift_owned_id=chk.owned_gift_id,
                 gift_fee=chk.fee, auto_state="consent")
    fee_line = (f"\n⭐ Комиссия Telegram: <b>{chk.fee}</b> (спишется с твоего баланса)"
                if chk.fee else "\n⭐ Комиссия: бесплатно")
    await bot.send_message(
        deal["client_id"],
        f"🔐 <b>Подтверждение передачи</b>\n\n"
        f"🎁 {escape(chk.title)}\n"
        f"➡️ Получатель: {escape(nick_of(deal))}\n"
        f"💰 Ты получишь: <b>{deal['stars']} ⭐</b>{fee_line}\n\n"
        f"Бот передаст только этот подарок и больше ничего.",
        reply_markup=consent_kb(deal["code"]), link_preview_options=NO_PREVIEW)


@router.callback_query(F.data.startswith("biz:"))
async def on_biz(callback: CallbackQuery, bot: Bot):
    _, action, code = callback.data.split(":")
    deal = get_offer(code)
    if not deal or callback.from_user.id != deal["client_id"]:
        return await callback.answer("Не твоя сделка", show_alert=True)

    if action == "manual":
        await callback.answer()
        return await callback.message.answer(
            f"📤 Передай подарок вручную менеджеру {escape(nick_of(deal))}\n{deal['url']}",
            link_preview_options=NO_PREVIEW)

    conn = get_client_connection(callback.from_user.id)
    if not conn or not conn["is_enabled"]:
        return await callback.answer("Подключение не найдено. Проверь шаги и попробуй снова.",
                                     show_alert=True)
    try:
        bc = await bot.get_business_connection(conn["bc_id"])
    except TelegramAPIError:
        return await callback.answer("Подключение недоступно — переподключи бота.", show_alert=True)

    missing = rights_missing(bc.rights)
    if missing:
        return await callback.answer("Не хватает прав: " + ", ".join(missing), show_alert=True)

    await callback.answer("Проверяю подарок…")
    await try_prepare_transfer(bot, deal, conn["bc_id"])


@router.callback_query(F.data.startswith("auto:"))
async def on_auto(callback: CallbackQuery, bot: Bot):
    _, action, code = callback.data.split(":")
    deal = get_offer(code)
    if not deal or callback.from_user.id != deal["client_id"]:
        return await callback.answer("Не твоя сделка", show_alert=True)
    if deal["auto_state"] != "consent":
        return await callback.answer("Заявка уже обработана", show_alert=True)

    if action == "no":
        update_offer(code, auto_state="wait_connect")
        await callback.answer()
        return await callback.message.edit_text(
            "🚫 Передача отменена. Можешь передать вручную или начать заново.",
            reply_markup=connect_kb(code))

    await callback.answer("Передаю…")
    conn = get_client_connection(callback.from_user.id)
    if not conn or not conn["is_enabled"]:
        update_offer(code, auto_state="wait_connect")
        return await callback.message.edit_text(
            "⚠️ Бот отключён от аккаунта. Подключи снова.", reply_markup=connect_kb(code))

    slug = slug_from_url(deal["url"])
    try:
        g = await find_unique_gift(bot, conn["bc_id"], slug)
    except TelegramAPIError as e:
        return await callback.message.edit_text(f"⚠️ Не смог получить подарки: {e}")

    chk = check_gift(g, slug)
    if not chk.ok:
        update_offer(code, auto_state="failed")
        return await callback.message.edit_text(f"❌ {chk.reason}")

    ok, err = await do_transfer(bot, conn["bc_id"], chk.owned_gift_id,
                                deal["manager_id"], chk.fee)
    if not ok:
        update_offer(code, auto_state="failed")
        await notify_manager(bot, deal["manager_id"],
                             f"⚠️ Автопередача <code>{code}</code> не удалась: {escape(err)}")
        return await callback.message.edit_text(
            f"❌ {err}\n\nПередай подарок вручную: {escape(nick_of(deal))}")

    update_offer(code, auto_state="done", status="completed", transferred_at=now(),
                 gift_owned_id=chk.owned_gift_id, gift_fee=chk.fee, closed_at=now())
    await callback.message.edit_text(
        "✅ Подарок передан!\n\nОтключи бота: Настройки → Telegram для бизнеса → Чат-боты → удалить бота.")
    try:
        await bot.edit_message_text(
            chat_id=deal["chat_id"], message_id=deal["message_id"],
            business_connection_id=deal["business_connection_id"],
            text=render("completed", deal), reply_markup=None)
    except TelegramAPIError:
        pass
    await notify_manager(bot, deal["manager_id"],
                         f"📥 Получен <b>{escape(deal['title'])}</b> по <code>{code}</code>\n"
                         f"💸 Выплати {deal['stars']}⭐ клиенту {escape(deal['client_name'] or '')}")
