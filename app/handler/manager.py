from __future__ import annotations

from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from app import config
from app.codes import KIND_LABEL, new_code
from app.db import create_offer, get_offer, manager_deals, set_status, update_offer
from app.ui import NO_PREVIEW, USAGE, nick_of, preview, render
from app.utils import normalize_gift_url, now, parse_manager, parse_stars, title_from_url

router = Router(name="manager")
DRAFTS: dict[int, tuple[int, dict]] = {}


def parse_args(raw: str | None):
    args = (raw or "").split()
    if len(args) < 2:
        return None, USAGE
    stars = parse_stars(args[0])
    if stars is None:
        return None, "Первым аргументом — число звёзд: 1500, 1500⭐ или 1.5k"
    url = normalize_gift_url(args[1])
    if not url:
        return None, "Не вижу ссылку на подарок. Подойдёт и без протокола: <code>t.me/nft/PlushPepe-1234</code>"

    rest, manager = args[2:], config.MANAGER_NICK
    if rest:
        if rest[0].lower() in ("-", "me", "default"):
            rest = rest[1:]
        else:
            parsed = parse_manager(rest[0])
            if parsed:
                manager, rest = parsed, rest[1:]
    return {"stars": stars, "url": url, "manager": manager,
            "title": " ".join(rest) or title_from_url(url)}, ""


async def create(message: Message, user_id: int, kind: str, data: dict):
    code = new_code(kind)
    create_offer(code, kind, user_id, data["manager"], data["stars"], data["url"], data["title"])
    await message.answer(
        f"✅ Оффер создан — {KIND_LABEL[kind]}\n\n"
        f"👤 Менеджер: <b>{escape(data['manager'])}</b>\n"
        f"🎁 <b>{escape(data['title'])}</b>\n💫 <b>{data['stars']} ⭐</b>\n🔗 {escape(data['url'])}\n\n"
        f"Код (тап = копировать): <code>{code}</code>\n"
        f"Отправь его в чат с клиентом — удалю сообщение и пришлю оффер.\n"
        f"Код живёт {config.CODE_TTL // 60} мин. Отмена: /cancel {code}",
        link_preview_options=NO_PREVIEW,
    )


@router.message(Command("offer"), F.chat.type == "private")
async def cmd_offer(message: Message, command: CommandObject):
    if not config.is_manager(message.from_user.id):
        return await message.answer("⛔ Ты не в manager_ids.")
    data, err = parse_args(command.args)
    if err:
        return await message.answer(err, link_preview_options=NO_PREVIEW)
    DRAFTS[message.from_user.id] = (now(), data)
    from app.ui import kind_kb
    await message.answer(
        f"🎁 <b>{escape(data['title'])}</b> — {data['stars']}⭐\nКакой оффер сгенерировать?",
        reply_markup=kind_kb(), link_preview_options=NO_PREVIEW,
    )


@router.message(Command("offer1"), F.chat.type == "private")
async def cmd_offer1(message: Message, command: CommandObject):
    if not config.is_manager(message.from_user.id):
        return await message.answer("⛔ Ты не в manager_ids.")
    data, err = parse_args(command.args)
    if err:
        return await message.answer(err, link_preview_options=NO_PREVIEW)
    await create(message, message.from_user.id, "manual", data)


@router.message(Command("offer2"), F.chat.type == "private")
async def cmd_offer2(message: Message, command: CommandObject):
    if not config.is_manager(message.from_user.id):
        return await message.answer("⛔ Ты не в manager_ids.")
    data, err = parse_args(command.args)
    if err:
        return await message.answer(err, link_preview_options=NO_PREVIEW)
    await create(message, message.from_user.id, "auto", data)


@router.callback_query(F.data.startswith("kind:"))
async def on_kind(callback: CallbackQuery):
    if not config.is_manager(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    draft = DRAFTS.get(callback.from_user.id)
    if not draft or now() - draft[0] > config.DRAFT_TTL:
        return await callback.answer("Черновик устарел — повтори /offer", show_alert=True)
    kind = callback.data.split(":")[1]
    DRAFTS.pop(callback.from_user.id, None)
    await callback.answer()
    await callback.message.edit_text("Создаю…")
    await create(callback.message, callback.from_user.id, kind, draft[1])


@router.message(Command("cancel"), F.chat.type == "private")
async def cmd_cancel(message: Message, command: CommandObject, bot: Bot):
    if not config.is_manager(message.from_user.id):
        return
    code = (command.args or "").strip().upper()
    offer = get_offer(code)
    if not offer or offer["manager_id"] != message.from_user.id:
        return await message.answer("Не нашёл твою сделку с таким кодом.")
    if offer["status"] not in ("pending", "sent", "accepted"):
        return await message.answer(f"Сделка уже закрыта: {offer['status']}")
    if offer["chat_id"]:
        try:
            await bot.edit_message_text(
                chat_id=offer["chat_id"], message_id=offer["message_id"],
                business_connection_id=offer["business_connection_id"],
                text=render("cancelled", offer), reply_markup=None,
            )
        except TelegramAPIError:
            pass
    set_status(code, "cancelled")
    update_offer(code, auto_state=None)
    await message.answer(f"🚫 Сделка {code} отменена.")


@router.message(Command("done"), F.chat.type == "private")
async def cmd_done(message: Message, command: CommandObject, bot: Bot):
    if not config.is_manager(message.from_user.id):
        return
    code = (command.args or "").strip().upper()
    offer = get_offer(code)
    if not offer or offer["manager_id"] != message.from_user.id:
        return await message.answer("Не нашёл твою сделку с таким кодом.")
    if offer["chat_id"]:
        try:
            await bot.edit_message_text(
                chat_id=offer["chat_id"], message_id=offer["message_id"],
                business_connection_id=offer["business_connection_id"],
                text=render("completed", offer), reply_markup=None,
                link_preview_options=preview(offer["url"]),
            )
        except TelegramAPIError:
            pass
    set_status(code, "completed")
    await message.answer(f"🤝 Сделка {code} завершена.")


@router.message(Command("offers"), F.chat.type == "private")
async def cmd_offers(message: Message):
    if not config.is_manager(message.from_user.id):
        return
    rows = manager_deals(message.from_user.id)
    if not rows:
        return await message.answer("Пока пусто.")
    await message.answer("\n".join(
        f"<code>{r['code']}</code> — {r['stars']}⭐ — {escape(r['title'])} — "
        f"{escape(nick_of(r))} — {r['status']}" for r in rows
    ), link_preview_options=NO_PREVIEW)
