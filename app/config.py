import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CFG = json.loads((BASE / "config.json").read_text("utf-8"))

TOKEN: str = CFG["bot_token"]
MANAGER_IDS = set(map(int, CFG.get("manager_ids", [])))
MANAGER_NICK = (CFG.get("manager_username") or "@manager").strip()
if not MANAGER_NICK.startswith("@"):
    MANAGER_NICK = "@" + MANAGER_NICK

CODE_TTL = int(CFG.get("code_ttl_minutes", 30)) * 60
OFFER_TTL = int(CFG.get("offer_ttl_hours", 24)) * 3600
DRAFT_TTL = 600
TEXTS = CFG["texts"]

BOT_USERNAME = ""  # проставляется в bot.py при старте


def is_manager(user_id: int) -> bool:
    return user_id in MANAGER_IDS
