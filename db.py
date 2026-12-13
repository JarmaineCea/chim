"""SQLite storage for all bot settings."""
from __future__ import annotations

import aiosqlite

SCHEMA = """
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
        await self.conn.commit()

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
