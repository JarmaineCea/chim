"""SQLite storage for all bot settings."""
from __future__ import annotations

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS decor_tiers (
    guild_id INTEGER NOT NULL,
    sku TEXT NOT NULL,
    nb_php INTEGER NOT NULL,
    PRIMARY KEY (guild_id, sku)
);
CREATE TABLE IF NOT EXISTS decor_catalog (
    id INTEGER PRIMARY KEY CHECK (id=1),
    etag TEXT,
    fetched INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS embed_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL COLLATE NOCASE,
    compact_post INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 0,
    channel_id INTEGER,
    message_id INTEGER,
    UNIQUE (guild_id, name)
);
CREATE TABLE IF NOT EXISTS shop_hours (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    open_message TEXT NOT NULL,
    closed_message TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    enabled_at INTEGER NOT NULL,
    last_slot TEXT,
    notice_channel_id INTEGER,
    notice_message_id INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    attachment_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    cents INTEGER,
    currency TEXT DEFAULT 'PHP',
    sent_date TEXT,
    ref_hash TEXT
);
CREATE INDEX IF NOT EXISTS receipts_reference ON receipts(guild_id, ref_hash);
CREATE TABLE IF NOT EXISTS responder_buttons (
    guild_id INTEGER NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL,
    button_key TEXT NOT NULL UNIQUE, reply TEXT, url TEXT, image BLOB, filename TEXT,
    PRIMARY KEY (guild_id, name)
);
CREATE TABLE IF NOT EXISTS responder_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
    trigger TEXT NOT NULL, response TEXT NOT NULL, match TEXT NOT NULL,
    as_reply INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS responder_migrations (version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS shop_responses (
 guild_id INTEGER, trigger_key TEXT, trigger TEXT, response TEXT, delete_trigger INTEGER,
    button_label TEXT, button_url TEXT, button_reply TEXT, button_key TEXT,
 PRIMARY KEY (guild_id, trigger_key)
);
CREATE TABLE IF NOT EXISTS partnership_posts (
 guild_id INTEGER, manager_id INTEGER, invite_code TEXT, channel_id INTEGER,
 message_id INTEGER, member_ids TEXT, created_at TEXT,
 PRIMARY KEY (guild_id, manager_id, invite_code)
);

CREATE TABLE IF NOT EXISTS ticket_config (
    guild_id        INTEGER PRIMARY KEY,
    category_id     INTEGER,
    staff_role_id   INTEGER,
    log_channel_id  INTEGER,
    counter         INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tickets (
    channel_id  INTEGER PRIMARY KEY,
    guild_id    INTEGER NOT NULL,
    owner_id    INTEGER NOT NULL,
    number      INTEGER NOT NULL,
    claimed_by  INTEGER,
    opened_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    closed      INTEGER NOT NULL DEFAULT 0
);
-- Ticket types = the buttons on the panel (e.g. order / report / other)
CREATE TABLE IF NOT EXISTS ticket_types (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    name         TEXT NOT NULL,
    label        TEXT NOT NULL,
    emoji        TEXT,
    style        TEXT NOT NULL DEFAULT 'secondary',
    category_id  INTEGER,
    UNIQUE (guild_id, name)
);
-- Form questions shown when a member presses a ticket button (max 5 per type)
CREATE TABLE IF NOT EXISTS ticket_questions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    type_id      INTEGER NOT NULL REFERENCES ticket_types(id) ON DELETE CASCADE,
    label        TEXT NOT NULL,
    placeholder  TEXT,
    required     INTEGER NOT NULL DEFAULT 1,
    long         INTEGER NOT NULL DEFAULT 0
);
-- Messages that carry ticket buttons, so they can be refreshed when types change
CREATE TABLE IF NOT EXISTS ticket_panels (
    message_id  INTEGER PRIMARY KEY,
    channel_id  INTEGER NOT NULL,
    guild_id    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS queue_config (
    guild_id    INTEGER PRIMARY KEY,
    channel_id  INTEGER
);
CREATE TABLE IF NOT EXISTS warranties (
    channel_id INTEGER PRIMARY KEY REFERENCES tickets(channel_id),
    vouch_channel INTEGER NOT NULL,
    started REAL NOT NULL,
    seller INTEGER,
    item TEXT,
    needs_form INTEGER NOT NULL DEFAULT 0,
    form_at REAL,
    vouch_id INTEGER UNIQUE,
    reminded INTEGER NOT NULL DEFAULT 0,
    outcome TEXT,
    renamed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS warranty_forms (
    message_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL REFERENCES warranties(channel_id)
);
CREATE TABLE IF NOT EXISTS queue_orders (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id           INTEGER NOT NULL,
    source_channel_id  INTEGER NOT NULL,
    message_id         INTEGER NOT NULL,
    item               TEXT NOT NULL,
    quantity           TEXT NOT NULL,
    payment            TEXT,
    price              TEXT,
    deliver_to         TEXT NOT NULL,
    added_by           INTEGER NOT NULL,
    created_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS welcome_config (
    guild_id    INTEGER PRIMARY KEY,
    channel_id  INTEGER,
    message     TEXT,
    dm_message  TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS auto_roles (
    guild_id  INTEGER NOT NULL,
    role_id   INTEGER NOT NULL,
    PRIMARY KEY (guild_id, role_id)
);
CREATE TABLE IF NOT EXISTS autoresponders (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id  INTEGER NOT NULL,
    trigger   TEXT NOT NULL,
    response  TEXT NOT NULL,
    button_label TEXT, button_url TEXT, button_reply TEXT, button_key TEXT,
    match     TEXT NOT NULL DEFAULT 'contains'
);
-- Messages that carry buttons (role panels and button-responder panels)
CREATE TABLE IF NOT EXISTS panels (
    message_id  INTEGER PRIMARY KEY,
    channel_id  INTEGER NOT NULL,
    guild_id    INTEGER NOT NULL,
    kind        TEXT NOT NULL            -- 'role' or 'responder'
);
CREATE TABLE IF NOT EXISTS panel_buttons (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id           INTEGER NOT NULL REFERENCES panels(message_id) ON DELETE CASCADE,
    label                TEXT NOT NULL,
    emoji                TEXT,
    style                TEXT NOT NULL DEFAULT 'primary',
    role_id              INTEGER,        -- role panels
    response             TEXT,           -- responder panels
    redirect_channel_id  INTEGER         -- responder panels (optional)
);
"""


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA foreign_keys = ON")
        await self.conn.executescript(SCHEMA)
        await self._migrate()
        await self.conn.commit()

    async def _migrate(self) -> None:
        """Add columns introduced after the first release to existing databases."""
        buttons = dict.fromkeys(("button_label", "button_url", "button_reply", "button_key"), "TEXT")
        new_columns = {
            "shop_hours": {"notice_channel_id": "INTEGER", "notice_message_id": "INTEGER"},
            "warranties": {"item": "TEXT"},
            "decor_tiers": {"piece_count": "INTEGER", "bundle_nb": "INTEGER", "bundle_regular": "INTEGER"},
            "embed_cards": {"compact_post": "INTEGER NOT NULL DEFAULT 0"},
            "autoresponders": buttons,
            "shop_responses": buttons,
            "receipts": {"currency": "TEXT DEFAULT 'PHP'"},
            "queue_orders": {"status": "TEXT NOT NULL DEFAULT 'noted'", "order_channel_id": "INTEGER"},
            "tickets": {
                "completion_sent": "INTEGER NOT NULL DEFAULT 0",
                "original_name": "TEXT",
                "current_name": "TEXT",
                "panel_name": "TEXT",
                "type_id": "INTEGER",
                "opened_ts": "INTEGER",
                "closed_ts": "INTEGER",
                "closed_by": "INTEGER",
                "reason": "TEXT",
                "transcript_channel_id": "INTEGER",
                "transcript_message_id": "INTEGER",
            },
        }
        for table, cols in new_columns.items():
            async with self.conn.execute(f"PRAGMA table_info({table})") as cur:
                existing = {row[1] for row in await cur.fetchall()}
            for name, kind in cols.items():
                if name not in existing:
                    await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

        await self._import_responders()

    async def _import_responders(self):
        """Copy both legacy formats once. Preserve keys for already posted buttons."""
        from uuid import uuid4
        async with self.conn.execute(
            "INSERT OR IGNORE INTO responder_migrations VALUES (1)"
        ) as change:
            if not change.rowcount:
                return
        for table in ("shop_responses", "autoresponders"):
            for row in await self.fetchall(f"SELECT * FROM {table}"):
                shop = table == "shop_responses"
                body = row["response"]
                if shop and row["delete_trigger"]:
                    body += " {delete}"
                if row["button_label"]:
                    key = row["button_key"] or uuid4().hex
                    name = "saved-" + key[:16]
                    await self.conn.execute(
                        """INSERT INTO responder_buttons
                           (guild_id, name, label, button_key, reply, url) VALUES (?,?,?,?,?,?)""",
                        (row["guild_id"], name, row["button_label"], key,
                         row["button_reply"], row["button_url"]))
                    body += " {addbutton:" + name + "}"
                await self.conn.execute(
                    """INSERT INTO responder_rules (guild_id, trigger, response, match, as_reply)
                       VALUES (?,?,?,?,?)""",
                    (row["guild_id"], row["trigger"], body,
                     "contains" if shop else row["match"], int(not shop)))

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    async def execute(self, sql: str, params: tuple = ()) -> int:
        """Run a write query and return lastrowid."""
        cur = await self.conn.execute(sql, params)
        await self.conn.commit()
        return cur.lastrowid

    async def fetchone(self, sql: str, params: tuple = ()):
        async with self.conn.execute(sql, params) as cur:
            return await cur.fetchone()

    async def fetchall(self, sql: str, params: tuple = ()):
        async with self.conn.execute(sql, params) as cur:
            return await cur.fetchall()
