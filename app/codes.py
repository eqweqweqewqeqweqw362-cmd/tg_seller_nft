from __future__ import annotations

import re
import secrets

from app.db import get_offer

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # без O/0/I/1
PREFIX = {"manual": "OF", "auto": "BZ"}
KIND_BY_PREFIX = {v: k for k, v in PREFIX.items()}
KIND_LABEL = {"manual": "🅰️ обычный (вручную)", "auto": "⚡ бизнес (автопередача)"}
CODE_RE = re.compile(r"^/?(OF|BZ)-([A-Z0-9]{5})$", re.I)


def new_code(kind: str) -> str:
    prefix = PREFIX[kind]
    while True:
        code = prefix + "-" + "".join(secrets.choice(ALPHABET) for _ in range(5))
        if not get_offer(code):
            return code


def parse_code(text: str) -> tuple[str, str] | None:
    """-> (kind, code) либо None"""
    m = CODE_RE.match(text.strip())
    if not m:
        return None
    prefix = m.group(1).upper()
    return KIND_BY_PREFIX[prefix], f"{prefix}-{m.group(2).upper()}"
