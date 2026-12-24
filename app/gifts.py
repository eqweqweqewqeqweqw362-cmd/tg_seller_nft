from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import OwnedGiftUnique

from app.utils import slug_from_url, ts

log = logging.getLogger("gifts")

RIGHTS = {
    "can_view_gifts_and_stars": "просмотр подарков и звёзд",
    "can_transfer_and_upgrade_gifts": "передача и улучшение подарков",
    "can_transfer_stars": "передача звёзд",
}


def rights_missing(rights, need_stars: bool = False) -> list[str]:
    need = ["can_view_gifts_and_stars", "can_transfer_and_upgrade_gifts"]
    if need_stars:
        need.append("can_transfer_stars")
    if rights is None:
        return [RIGHTS[k] for k in need]
    return [RIGHTS[k] for k in need if not getattr(rights, k, False)]


@dataclass
class GiftCheck:
    ok: bool
    reason: str = ""
    fee: int = 0
    owned_gift_id: str = ""
    title: str = ""


async def find_unique_gift(bot: Bot, bc_id: str, slug: str) -> OwnedGiftUnique | None:
    """Ищем ровно один подарок: UniqueGift.name == slug из t.me/nft/<slug>."""
    offset = ""
    for _ in range(20):
        res = await bot.get_business_account_gifts(
            business_connection_id=bc_id, exclude_unlimited=True, limit=100, offset=offset,
        )
        for g in res.gifts:
            if isinstance(g, OwnedGiftUnique) and g.gift.name.lower() == slug.lower():
                return g
        if not res.next_offset:
            return None
        offset = res.next_offset
    return None


def check_gift(g: OwnedGiftUnique | None, slug: str) -> GiftCheck:
    if g is None:
        return GiftCheck(False, f"Подарок {slug} не найден на твоём аккаунте")
    if not g.owned_gift_id:
        return GiftCheck(False, "У подарка нет owned_gift_id — передать нельзя")
    if g.gift.is_from_blockchain:
        return GiftCheck(False, "Подарок из TON-блокчейна — передача в Telegram недоступна")
    if not g.can_be_transferred:
        return GiftCheck(False, "Подарок сейчас нельзя передавать")
    nt = ts(g.next_transfer_date)
    if nt and nt > time.time():
        days = max(1, int((nt - time.time()) // 86400) + 1)
        return GiftCheck(False, f"Передача откроется примерно через {days} дн. (кулдаун Telegram)")
    return GiftCheck(True, fee=int(g.transfer_star_count or 0),
                     owned_gift_id=g.owned_gift_id,
                     title=f"{g.gift.base_name} #{g.gift.number}")


ERRORS = {
    "not enough rights": "Не выданы права на передачу подарков/звёзд",
    "business connection not found": "Бот отключён от аккаунта",
    "gift_not_found": "Подарок не найден на аккаунте",
    "gift_transfer_not_allowed": "Telegram запретил передачу этого подарка",
    "user_not_active": "Менеджер не был активен последние 24 часа — пусть напишет боту",
    "user_not_found": "Получатель не найден",
    "not enough stars": "На твоём балансе не хватает звёзд на комиссию",
}


async def do_transfer(bot: Bot, bc_id: str, owned_gift_id: str,
                      to_chat_id: int, fee: int) -> tuple[bool, str]:
    try:
        await bot.transfer_gift(
            business_connection_id=bc_id, owned_gift_id=owned_gift_id,
            new_owner_chat_id=to_chat_id, star_count=fee,
        )
        return True, ""
    except TelegramBadRequest as e:
        msg = str(e)
        for key, human in ERRORS.items():
            if key in msg.lower():
                return False, human
        log.warning("transferGift: %s", msg)
        return False, "Ошибка Telegram при передаче"
    except TelegramAPIError as e:
        log.warning("transferGift API: %s", e)
        return False, "Сеть/API недоступны, попробуй позже"
