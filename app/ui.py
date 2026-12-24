from __future__ import annotations

from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions

from app import config

USAGE = (
    "👋 <b>Бот менеджера</b>\n\n"
    "<code>/offer</code> — выбрать тип оффера кнопкой\n"
    "<code>/offer1</code> — 🅰️ обычный (клиент передаёт сам)\n"
    "<code>/offer2</code> — ⚡ бизнес (автопередача через бота)\n\n"
    "Аргументы одинаковые:\n"
    "<code>/offer1 1500 t.me/nft/PlushPepe-1234 @manager_nick Plush Pepe #1234</code>\n\n"
    "• 1500 — звёзды (можно 1500⭐ или 1.5k)\n"
    "• ссылка — https можно не писать\n"
    "• @manager_nick — необязательно, «-» = ник из config.json\n"
    "• дальше — название подарка\n\n"
    "/cancel OF-XXXXX — отменить\n"
    "/done OF-XXXXX — завершить\n"
    "/offers — последние сделки"
)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def preview(url: str) -> LinkPreviewOptions:
    return LinkPreviewOptions(url=url, prefer_large_media=True, show_above_text=True)


def nick_of(offer) -> str:
    return offer["manager_username"] or config.MANAGER_NICK


def deep_link(code: str) -> str:
    return f"https://t.me/{config.BOT_USERNAME}?start={code}"


def render(key: str, offer, **extra) -> str:
    tpl = config.TEXTS.get(key) or config.TEXTS["offer"]
    ctx = dict(
        manager=escape(nick_of(offer)), stars=offer["stars"],
        title=escape(offer["title"]), url=escape(offer["url"]),
        code=offer["code"], bot=config.BOT_USERNAME, fee=offer["gift_fee"] or 0,
    )
    ctx.update(extra)
    text = tpl.format(**ctx)
    tag = f"<code>{offer['code']}</code>"          # id сделки клиенту не показываем
    return "\n".join(ln for ln in text.split("\n") if tag not in ln).strip()


def kind_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🅰️ Обычный", callback_data="kind:manual"),
        InlineKeyboardButton(text="⚡ Бизнес", callback_data="kind:auto"),
    ]])


def offer_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"offer:accept:{code}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"offer:decline:{code}"),
    ]])


def manual_kb(url: str, nick: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎁 Открыть подарок", url=url),
        InlineKeyboardButton(text="👤 Менеджер", url="https://t.me/" + nick.lstrip("@")),
    ]])


def auto_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎁 Передать подарок", url=deep_link(code)),
    ]])


def connect_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Я подключил — проверить", callback_data=f"biz:check:{code}")],
        [InlineKeyboardButton(text="📤 Передать вручную", callback_data=f"biz:manual:{code}")],
    ])


def consent_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Подтверждаю передачу", callback_data=f"auto:ok:{code}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"auto:no:{code}"),
    ]])


async def notify_manager(bot: Bot, manager_id: int, text: str):
    try:
        await bot.send_message(manager_id, text, link_preview_options=NO_PREVIEW)
    except TelegramAPIError:
        pass
