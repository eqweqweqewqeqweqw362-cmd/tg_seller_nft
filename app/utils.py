from __future__ import annotations

import re
import time
from datetime import datetime

TG_HOSTS = r"(?:t\.me|telegram\.me|telegram\.dog)"
MANAGER_AT_RE = re.compile(r"^@([A-Za-z0-9_]{4,32})$")
MANAGER_LINK_RE = re.compile(rf"^(?:https?://)?(?:www\.)?{TG_HOSTS}/([A-Za-z0-9_]{{4,32}})$", re.I)
URL_RE = re.compile(rf"^(?:www\.)?({TG_HOSTS}|fragment\.com)/(\S+)$", re.I)


def now() -> int:
    return int(time.time())


def ts(v) -> int | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return int(v.timestamp())
    return int(v)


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
    if "/" not in path:
        return None
    return "https://t.me/" + path


def parse_manager(tok: str) -> str | None:
    m = MANAGER_AT_RE.match(tok.strip()) or MANAGER_LINK_RE.match(tok.strip())
    return "@" + m.group(1) if m else None


def slug_from_url(url: str) -> str:
    return url.rstrip("/").split("/")[-1].split("?")[0]


def title_from_url(url: str) -> str:
    parts = slug_from_url(url).rsplit("-", 1)
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", parts[0])
    if len(parts) == 2 and parts[1].isdigit():
        return f"{name} #{parts[1]}"
    return name or "Подарок"
