"""
Business-offer bot
/offer <звёзды> <ссылка на подарок> [@менеджер] [название]
Авторизация только по manager_ids из config.json.
Кастомный @ник — только отображение в конкретном оффере.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import time
from html import escape
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BusinessConnection, CallbackQuery, InlineKeyboardButton,
    InlineKeyboardMarkup, LinkPreviewOptions, Message,
)

BASE = Path(__file__).resolve().parent
CFG = json.loads((BASE / "config.json").read_text("utf-8"))

TOKEN = CFG["bot_token"]
MANAGER_IDS = set(map(int, CFG.get("manager_ids", [])))
MANAGER_NICK = (CFG.get("manager_username") or "@manager").strip()
if not MANAGER_NICK.startswith("@"):
    MANAGER_NICK = "@" + MANAGER_NICK

CODE_TTL = int(CFG.get("code_ttl_minutes", 30)) * 60
OFFER_TTL = int(CFG.get("offer_ttl_hours", 24)) * 3600
TEXTS = CFG["texts"]

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_RE = re.compile(r"^/?(OF-[A-Z0-9]{5})$", re.I)

TG_HOSTS = r"(?:t\.me|telegram\.me|telegram\.dog)"
MANAGER_AT_RE = re.compile(r"^@([A-Za-z0-9_]{4,32})$")
MANAGER_LINK_RE = re.compile(rf"^(?:https?://)?(?:www\.)?{TG_HOSTS}/([A-Za-z0-9_]{{4,32}})$", re.I)
URL_RE = re.compile(rf"^(?:www\.)?({TG_HOSTS}|fragment\.com)/(\S+)$", re.I)

USAGE = (
    "Формат:\n"
    "<code>/offer 1500 t.me/nft/PlushPepe-1234 @manager_nick Plush Pepe #1234</code>\n\n"
    "• 1500 — звёзды (можно 1500⭐ или 1.5k)\n"
    "• ссылка — https можно не писать, t.me/nft/... подойдёт\n"
    "• @manager_nick — необязательно; если не указать, возьму manager_username из config.json\n"
    "• дальше — название подарка (необязательно, иначе возьму из ссылки)\n\n"
    "В ответ придёт код — отправь его в чат с клиентом со своего бизнес-аккаунта."
)

log = logging.getLogger("offers")
router = Router()

db = sqlite3.connect(BASE / "offers.db", check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS offers(
    code TEXT PRIMARY KEY,
    manager_id INTEGER NOT NULL,
    stars INTEGER NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,                -- pending|sent|accepted|declined|cancelled|expired
    created_at INTEGER NOT NULL,
    sent_at INTEGER,
    closed_at INTEGER,
    business_connection_id TEXT,
    chat_id INTEGER,
    message_id INTEGER,
    client_id INTEGER,
    client_name TEXT,
    client_username TEXT
);
CREATE TABLE IF NOT EXISTS connections(
    id TEXT PRIMARY KEY, owner_id INTEGER, user_chat_id INTEGER,
    is_enabled INTEGER, updated_at INTEGER
);
""")


def ensure_columns(table: str, cols: dict[str, str]):
    have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
    for name, decl in cols.items():
        if name not in have:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    db.commit()


# единственная миграция: ник менеджера для конкретного оффера
ensure_columns("offers", {"manager_username": "TEXT"})


# ---------- утилиты ----------
def now() -> int:
    return int(time.time())


def new_code() -> str:
    while True:
        code = "OF-" + "".join(secrets.choice(ALPHABET) for _ in range(5))
        if not db.execute("SELECT 1 FROM offers WHERE code=?", (code,)).fetchone():
            return code


def get_offer(code: str):
    return db.execute("SELECT * FROM offers WHERE code=?", (code,)).fetchone()


def set_status(code: str, status: str):
    db.execute("UPDATE offers SET status=?, closed_at=? WHERE code=?", (status, now(), code))
    db.commit()


def render(key: str, offer) -> str:
    nick = offer["manager_username"] or MANAGER_NICK
    return TEXTS[key].format(
        manager=escape(nick),
        stars=offer["stars"],
        title=escape(offer["title"]),
        url=escape(offer["url"]),
        code=offer["code"],
    )


def offer_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"offer:accept:{code}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"offer:decline:{code}"),
    ]])


def preview(url: str) -> LinkPreviewOptions:
    return LinkPreviewOptions(url=url, prefer_large_media=True, show_above_text=True)


NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def parse_stars(raw: str) -> int | None:
    s = raw.strip().lower().replace(" ", "").replace("⭐", "").replace("_", "")
    mult = 1
    if s.endswith("k"):
        mult, s = 1000, s[:-1]
    try:
        v = float(s.replace(",", ".")) * mult
    except ValueError:
        return None
    if v <= 0 or v != int(v):
        return None
    return int(v)


def normalize_gift_url(raw: str) -> str | None:
    """Понимает ссылки без протокола — так их копирует телефон."""
    s = raw.strip().strip("<>\"'«»")
    s = re.sub(r"^https?://", "", s, flags=re.I)
    s = s.rstrip(".,;:!?)")
    m = URL_RE.match(s)
    if not m:
        return None
    host, path = m.group(1).lower(), m.group(2).strip("/")
    if host == "fragment.com":
        return "https://fragment.com/" + path if path.lower().startswith("gift/") else None
    if "/" not in path:                      # t.me/username — профиль, а не подарок
        return None
    return "https://t.me/" + path


def parse_manager(tok: str) -> str | None:
    m = MANAGER_AT_RE.match(tok.strip()) or MANAGER_LINK_RE.match(tok.strip())
    return "@" + m.group(1) if m else None


def title_from_url(url: str) -> str:
    slug = url.rstrip("/").split("/")[-1].split("?")[0]
    parts = slug.rsplit("-", 1)
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", parts[0])
    if len(parts) == 2 and parts[1].isdigit():
        return f"{name} #{parts[1]}"
    return name or "Подарок"


async def notify_manager(bot: Bot, manager_id: int, text: str):
    try:
        await bot.send_message(manager_id, text, link_preview_options=NO_PREVIEW)
    except TelegramAPIError as e:
        log.warning("не уведомил менеджера %s: %s", manager_id, e)


def is_manager(user_id: int) -> bool:
    return user_id in MANAGER_IDS


# ---------- подключение бизнес-аккаунта ----------
@router.business_connection()
async def on_business_connection(event: BusinessConnection, bot: Bot):
    db.execute(
        "INSERT INTO connections(id, owner_id, user_chat_id, is_enabled, updated_at) "
        "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
        "is_enabled=excluded.is_enabled, updated_at=excluded.updated_at",
        (event.id, event.user.id, event.user_chat_id, int(event.is_enabled), now()),
    )
    db.commit()
    log.info("business_connection %s owner=%s enabled=%s rights=%s",
             event.id, event.user.id, event.is_enabled, getattr(event, "rights", None))
    if event.is_enabled:
        await notify_manager(bot, event.user.id, "🔗 Бизнес-подключение активно.\n\n" + USAGE)


# ---------- личка менеджера ----------
@router.message(CommandStart(), F.chat.type == "private")
async def cmd_start(message: Message):
    if not is_manager(message.from_user.id):
        return await message.answer(
            f"Твой ID: <code>{message.from_user.id}</code>\n"
            "Добавь его в config.json → manager_ids и перезапусти бота."
        )
    await message.answer("👋 Бот менеджера.\n\n" + USAGE +
                         "\n\n/cancel OF-XXXXX — отменить\n/offers — последние сделки")


@router.message(Command("offer"), F.chat.type == "private")
async def cmd_offer(message: Message, command: CommandObject):
    if not is_manager(message.from_user.id):
        return await message.answer("⛔ Ты не в manager_ids.")

    args = (command.args or "").split()
    if len(args) < 2:
        return await message.answer(USAGE)

    stars = parse_stars(args[0])
    if stars is None:
        return await message.answer("Первым аргументом — число звёзд: 1500, 1500⭐ или 1.5k")

    url = normalize_gift_url(args[1])
    if not url:
        return await message.answer(
            "Не вижу ссылку на подарок. Подойдёт и без протокола:\n"
            "<code>t.me/nft/PlushPepe-1234</code>"
        )

    rest = args[2:]
    manager = MANAGER_NICK
    if rest:
        if rest[0].lower() in ("-", "me", "default"):
            rest = rest[1:]
        else:
            parsed = parse_manager(rest[0])
            if parsed:
                manager, rest = parsed, rest[1:]

    title = " ".join(rest) or title_from_url(url)
    code = new_code()
    db.execute(
        "INSERT INTO offers(code, manager_id, manager_username, stars, url, title, status, created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (code, message.from_user.id, manager, stars, url, title, "pending", now()),
    )
    db.commit()

    await message.answer(
        f"✅ Оффер создан\n\n👤 Менеджер: <b>{escape(manager)}</b>\n"
        f"🎁 <b>{escape(title)}</b>\n💫 <b>{stars} ⭐</b>\n🔗 {escape(url)}\n\n"
        f"Код (тап = копировать): <code>{code}</code>\n"
        f"Отправь его в чат с клиентом — удалю сообщение и пришлю оффер.\n"
        f"Код живёт {CODE_TTL // 60} мин. Отмена: /cancel {code}",
        link_preview_options=NO_PREVIEW,
    )


@router.message(Command("cancel"), F.chat.type == "private")
async def cmd_cancel(message: Message, command: CommandObject, bot: Bot):
    if not is_manager(message.from_user.id):
        return
    code = (command.args or "").strip().upper()
    offer = get_offer(code)
    if not offer or offer["manager_id"] != message.from_user.id:
        return await message.answer("Не нашёл твою сделку с таким кодом.")
    if offer["status"] not in ("pending", "sent"):
        return await message.answer(f"Сделка уже закрыта: {offer['status']}")

    if offer["status"] == "sent":
        try:
            await bot.edit_message_text(
                chat_id=offer["chat_id"], message_id=offer["message_id"],
                business_connection_id=offer["business_connection_id"],
                text=render("cancelled", offer), reply_markup=None,
            )
        except TelegramAPIError as e:
            log.warning("не отредактировал при отмене: %s", e)

    set_status(code, "cancelled")
    await message.answer(f"🚫 Сделка {code} отменена.")


@router.message(Command("offers"), F.chat.type == "private")
async def cmd_offers(message: Message):
    if not is_manager(message.from_user.id):
        return
    rows = db.execute(
        "SELECT code, stars, title, status, manager_username FROM offers WHERE manager_id=? "
        "ORDER BY created_at DESC LIMIT 10", (message.from_user.id,)
    ).fetchall()
    if not rows:
        return await message.answer("Пока пусто.")
    await message.answer("\n".join(
        f"<code>{r['code']}</code> — {r['stars']}⭐ — {escape(r['title'])} — "
        f"{escape(r['manager_username'] or MANAGER_NICK)} — {r['status']}" for r in rows
    ), link_preview_options=NO_PREVIEW)


# ---------- код в чате с клиентом ----------
@router.business_message(F.text)
async def on_business_message(message: Message, bot: Bot):
    match = CODE_RE.match(message.text.strip())
    if not match:
        return
    code = match.group(1).upper()
    offer = get_offer(code)
    if not offer or offer["status"] != "pending":
        return
    if message.from_user and message.from_user.id != offer["manager_id"]:
        return
    if now() - offer["created_at"] > CODE_TTL:
        return await notify_manager(bot, offer["manager_id"],
                                    f"⌛ Код {code} истёк — создай новый /offer")

    bc = message.business_connection_id
    client = message.chat                            # chat = чат с клиентом
    client_name = client.first_name or client.title or str(client.id)
    client_username = f"@{client.username}" if client.username else "—"

    try:
        await bot.delete_business_messages(business_connection_id=bc,
                                           message_ids=[message.message_id])
    except TelegramAPIError as e:
        log.warning("удаление кода не удалось: %s", e)
        await notify_manager(bot, offer["manager_id"],
                             "⚠️ Не смог удалить сообщение с кодом — проверь право "
                             "«Удаление сообщений» у бота в настройках Telegram Business.")

    try:
        sent = await bot.send_message(
            chat_id=client.id, business_connection_id=bc,
            text=render("offer", offer), reply_markup=offer_kb(code),
            link_preview_options=preview(offer["url"]),
        )
    except TelegramAPIError as e:
        return await notify_manager(bot, offer["manager_id"], f"❌ Оффер не отправлен: {e}")

    db.execute(
        "UPDATE offers SET status='sent', business_connection_id=?, chat_id=?, message_id=?, "
        "client_id=?, client_name=?, client_username=?, sent_at=? WHERE code=?",
        (bc, client.id, sent.message_id, client.id, client_name, client.username, now(), code),
    )
    db.commit()
    await notify_manager(bot, offer["manager_id"],
                         f"📤 Оффер <code>{code}</code> отправлен "
                         f"(менеджер {escape(offer['manager_username'] or MANAGER_NICK)})\n"
                         f'👤 <a href="tg://user?id={client.id}">{escape(client_name)}</a> {client_username}')


# ---------- кнопки ----------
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
    await callback.answer()

    expired = now() - (offer["sent_at"] or 0) > OFFER_TTL
    status = "expired" if expired else ("accepted" if action == "accept" else "declined")

    try:
        await bot.edit_message_text(
            chat_id=offer["chat_id"], message_id=offer["message_id"],
            business_connection_id=offer["business_connection_id"],
            text=render(status, offer), reply_markup=None,
            link_preview_options=preview(offer["url"]),
        )
    except TelegramAPIError as e:
        log.warning("не отредактировал оффер: %s", e)

    set_status(code, status)

    who = (f"@{callback.from_user.username}" if callback.from_user.username
           else callback.from_user.full_name)
    nick = escape(offer["manager_username"] or MANAGER_NICK)
    if status == "accepted":
        await notify_manager(bot, offer["manager_id"],
                             f"✅ Клиент {escape(who)} принял <code>{code}</code>\n"
                             f"🎁 {escape(offer['title'])} за {offer['stars']}⭐\n"
                             f"Ждём подарок на {nick}.")
    elif status == "declined":
        await notify_manager(bot, offer["manager_id"],
                             f"❌ Клиент {escape(who)} отклонил <code>{code}</code>")
    else:
        await notify_manager(bot, offer["manager_id"], f"⌛ Сделка <code>{code}</code> истекла")


async def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    me = await bot.get_me()
    log.info("запущен @%s", me.username)
    await dp.start_polling(bot, allowed_updates=[
        "message", "callback_query", "business_connection",
        "business_message", "edited_business_message", "deleted_business_messages",
    ])


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
