from __future__ import annotations

import sqlite3

from app.config import BASE
from app.utils import now

db = sqlite3.connect(BASE / "offers.db", check_same_thread=False)
db.row_factory = sqlite3.Row

db.executescript("""
CREATE TABLE IF NOT EXISTS offers(
    code TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'manual',      -- manual | auto
    manager_id INTEGER NOT NULL,
    manager_username TEXT,
    stars INTEGER NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,                     -- pending|sent|accepted|declined|cancelled|expired|completed
    created_at INTEGER NOT NULL,
    sent_at INTEGER,
    closed_at INTEGER,
    business_connection_id TEXT,
    chat_id INTEGER,
    message_id INTEGER,
    client_id INTEGER,
    client_name TEXT,
    client_username TEXT,
    client_bc_id TEXT,
    auto_state TEXT,                          -- wait_connect|consent|done|failed
    gift_owned_id TEXT,
    gift_fee INTEGER,
    transferred_at INTEGER
);
CREATE TABLE IF NOT EXISTS connections(
    id TEXT PRIMARY KEY, owner_id INTEGER, user_chat_id INTEGER,
    is_enabled INTEGER, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS client_connections(
    user_id INTEGER PRIMARY KEY, bc_id TEXT NOT NULL,
    is_enabled INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
""")

OFFER_COLS = {
    "kind", "manager_id", "manager_username", "stars", "url", "title", "status",
    "created_at", "sent_at", "closed_at", "business_connection_id", "chat_id",
    "message_id", "client_id", "client_name", "client_username", "client_bc_id",
    "auto_state", "gift_owned_id", "gift_fee", "transferred_at",
}


def _migrate():
    have = {r["name"] for r in db.execute("PRAGMA table_info(offers)")}
    decl = {
        "kind": "TEXT NOT NULL DEFAULT 'manual'",
        "manager_username": "TEXT", "client_bc_id": "TEXT", "auto_state": "TEXT",
        "gift_owned_id": "TEXT", "gift_fee": "INTEGER", "transferred_at": "INTEGER",
    }
    for col, d in decl.items():
        if col not in have:
            db.execute(f"ALTER TABLE offers ADD COLUMN {col} {d}")
    db.commit()


_migrate()


def create_offer(code, kind, manager_id, manager_username, stars, url, title):
    db.execute(
        "INSERT INTO offers(code,kind,manager_id,manager_username,stars,url,title,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,'pending',?)",
        (code, kind, manager_id, manager_username, stars, url, title, now()),
    )
    db.commit()


def get_offer(code: str):
    return db.execute("SELECT * FROM offers WHERE code=?", (code,)).fetchone()


def update_offer(code: str, **fields):
    fields = {k: v for k, v in fields.items() if k in OFFER_COLS}
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    db.execute(f"UPDATE offers SET {sets} WHERE code=?", (*fields.values(), code))
    db.commit()


def set_status(code: str, status: str):
    update_offer(code, status=status, closed_at=now())


def manager_deals(manager_id: int, limit: int = 10):
    return db.execute(
        "SELECT * FROM offers WHERE manager_id=? ORDER BY created_at DESC LIMIT ?",
        (manager_id, limit),
    ).fetchall()


def save_manager_connection(event):
    db.execute(
        "INSERT INTO connections(id,owner_id,user_chat_id,is_enabled,updated_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET is_enabled=excluded.is_enabled, updated_at=excluded.updated_at",
        (event.id, event.user.id, event.user_chat_id, int(event.is_enabled), now()),
    )
    db.commit()


def save_client_connection(event):
    db.execute(
        "INSERT INTO client_connections(user_id,bc_id,is_enabled,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET bc_id=excluded.bc_id, "
        "is_enabled=excluded.is_enabled, updated_at=excluded.updated_at",
        (event.user.id, event.id, int(event.is_enabled), now()),
    )
    db.commit()


def get_client_connection(user_id: int):
    return db.execute("SELECT * FROM client_connections WHERE user_id=?", (user_id,)).fetchone()


def find_client_deal(user_id: int):
    return db.execute(
        "SELECT * FROM offers WHERE client_id=? AND kind='auto' AND status='accepted' "
        "AND COALESCE(auto_state,'wait_connect') IN ('wait_connect','consent') "
        "ORDER BY sent_at DESC LIMIT 1", (user_id,),
    ).fetchone()
