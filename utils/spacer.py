"""A tiny transparent image. Adding it to an embed makes Discord draw the embed
at its full width, so the card looks bigger without changing the text."""
from __future__ import annotations

import io
import struct
import zlib

import discord

WIDTH, HEIGHT = 230, 1  # card width in pixels: raise or lower to resize


def _png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x00\x00\x00\x00" * width for _ in range(height))  # RGBA, fully transparent
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


_BYTES = _png(WIDTH, HEIGHT)
FILENAME = "spacer.png"


def widen(embed: discord.Embed) -> discord.File:
    """Set the spacer as the embed image and return the file to send with it."""
    embed.set_image(url=f"attachment://{FILENAME}")
    return discord.File(io.BytesIO(_BYTES), filename=FILENAME)
