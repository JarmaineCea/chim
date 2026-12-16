"""Local Windows OCR for payment screenshots posted in open Chim tickets."""
import asyncio
import hashlib
import json
import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import discord
from discord.ext import commands

log = logging.getLogger(__name__)
MAX_BYTES = 8 * 1024 * 1024
SCRIPT = Path(__file__).resolve().parents[1] / "utils" / "receipt_ocr.ps1"
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
DATE = re.compile(
    rf"\b(?:{MONTH}\s+\d{{1,2}}(?:,?\s+20\d\d)?|\d{{1,2}}[ -]{MONTH}[ ,\-]+20\d\d|"
    r"20\d\d[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/](?:20)?\d\d)"
    r"(?:[,\s]+(?:at\s+)?(?:[01]?\d|2[0-3])\s*:\s*[0-5]\d(?::\d\d)?(?:\s*[ap]m)?)?\b", re.I,
)
REF = re.compile(
    r"\b(?:ref(?:erence)?\b\.?\s*(?:n[o0]\.?|number|code|id|#)?|"
    r"(?:transaction|transfer|confirmation|trace|receipt|payment|tracking|txn|trx|invoice)"
    r"\s*(?:id|number|n[o0]\.?|code|#))\s*[:#-]?\s*", re.I,
)
PROVIDER = re.compile(
    r"\b(?:gcash|express send|(?:pay)?maya|paypal|mari\s?bank|sea\s?bank|bpi|bdo|"
    r"unionbank|metrobank|landbank|rcbc|pnb|cimb|gotyme|security bank|"
    r"instapay|pesonet|wise|bank)\b", re.I,
)
TRANSFER = re.compile(
    r"\b(?:you(?:'ve| have)? sent|sent to|money sent|paid to|successfully (?:sent|transferred|paid)|"
    r"(?:transfer|transaction|payment|deposit|remittance)(?: was| is)? "
    r"(?:successful|completed|confirmed|sent|receipt|details|confirmation)|"
    r"(?:funds?|bank|money) transfer|amount (?:sent|paid|transferred)|payment received)\b", re.I,
)
LABEL = re.compile(
    r"(?<!fee )\b(?:total amount sent|amount (?:sent|paid|transferred)|"
    r"(?:transfer|transaction|payment|sent|remittance) amount|you(?:'ve| have)? sent|"
    r"you paid|amount|total paid|total)\b\s*[:=-]?\s*", re.I,
)
UNIT = r"(?:PHP|USD|EUR|GBP|AUD|CAD|SGD|HKD|NZD|JPY|INR|MYR|AED|SAR|THB|IDR|KRW|CNY|US\$|[$\u20b1\u20ac\u00a3\u00a5]|P(?![a-z]))"
MONEY = re.compile(
    rf"(?<![\w.,])(?:(?P<prefix>{UNIT})\s*)?(?P<whole>\d{{1,3}}(?:,\d{{3}})+|\d{{1,10}})"
    rf"(?:[ ]*\.[ ]*(?P<fraction>\d{{2}}))?(?![\d.,:/-])(?:[ ]*(?P<suffix>{UNIT})\b)?(?!\w)", re.I,
)


@dataclass(frozen=True)
class Receipt:
    cents: int | None
    date: str | None
    reference: str | None
    currency: str = "PHP"


def extract_reference(text):
    for label in REF.finditer(text):
        tail = text[label.end():].split("\n", 1)[0]
        match = re.match(r"(?:\d+(?: +\d+)+|[a-z0-9]+(?:-[a-z0-9]+)*)(?![\w.,:/-])", tail, re.I)
        if match:
            code = re.sub(r"[ -]", "", match[0]).upper()
            if 6 <= len(code) <= 40 and re.search(r"\d", code) and not DATE.fullmatch(match[0]):
                return code
    return None


def extract_amount(text):
    candidates = []
    for match in MONEY.finditer(text):
        before = text[max(0, match.start()-65):match.start()]
        label = next((m for m in LABEL.finditer(before) if m.end() == len(before)), None)
        if re.search(r"\b(?:fee|balance|reward[s]?|discount|cashback|charge[s]?|tax|rate|tip)"
                     r"(?: amount)?\s*[:=-]?\s*$", before, re.I):
            continue
        unit = (match["suffix"] or match["prefix"] or "").upper()
        if not unit and not match["fraction"] and not label:
            continue
        if not unit and not label and re.search(r"\b(?:USD|EUR|GBP|JPY|PayPal)\b", text, re.I):
            continue
        currency = {"P": "PHP", "\u20b1": "PHP", "\u20ac": "EUR", "\u00a3": "GBP",
                    "US$": "USD"}.get(unit, unit)
        if not currency:
            currency = "PHP" if re.search(r"\b(?:gcash|express send|maya|paymaya)\b", text, re.I) else ""
        cents = int(match["whole"].replace(",", "")) * 100 + int(match["fraction"] or 0)
        if label:
            key = label[0].strip(" :=-\n").casefold()
            rank = 3 if key == "amount" else 2 if key in {"total", "total amount"} else 4
        else:
            rank = int(bool(unit))
        candidates.append((rank, cents, currency))
    if candidates:
        best = max(candidates)[0]
        choices = {(n, c) for rank, n, c in candidates if rank == best}
        if len(choices) == 1:
            return choices.pop()
    return None, "PHP" if re.search(r"\bgcash\b", text, re.I) else ""


def parse_receipt(text: str) -> Receipt | None:
    text = re.sub(r"[ \t]+", " ", text.replace("\r", "").replace("\u2019", "'"))
    # Windows OCR can read the clock separator as a dash.
    text = re.sub(r"\b(\d{1,2})-(\d{2})(?=\s*[ap]m\b)", r"\1:\2", text, flags=re.I)
    provider = PROVIDER.search(text)
    transfer = TRANSFER.search(text)
    ref = REF.search(text)
    if not (transfer or ref):
        return None
    date = DATE.search(text)
    reference = extract_reference(text)
    cents, currency = extract_amount(text)
    # Unknown issuers can qualify through transaction details alone.
    recognized = provider and (ref or (transfer and cents is not None))
    details = cents is not None and (
        (transfer and (date or ref)) or (reference and (date or LABEL.search(text)))
    )
    if not (recognized or details):
        return None
    return Receipt(cents, " ".join(date[0].split()) if date else None, reference, currency)


DOWNLOAD_NAME = re.compile(
    r"receipt|transaction|transfer|payment|remittance|instapay|pesonet|download|export|"
    r"gcash|paymaya|maribank|paypal|(?:^|[_ -])maya(?:[_. -]|$)", re.I)
SCREEN_NAME = re.compile(r"screen[ _-]?(?:shot|capture)|snipping[ _-]?tool", re.I)
CLOCK = re.compile(r"^(?:[01]?\d|2[0-3])\s*[:.]\s*[0-5]\d(?:\s*[ap]m)?(?:\s|$)", re.I)
ACTION = re.compile(r"\b(download|share|save|done|close|finish|back to home|send another|view details)\b", re.I)
RESEND = "Please send a full-screen screenshot from your payment app."
DOWNLOADED = "This receipt looks downloaded. " + RESEND
UNCERTAIN = RESEND


@dataclass(frozen=True)
class Scan:
    lines: list[dict]
    ratio: float

    @property
    def text(self):
        return "\n".join(line["text"] for line in self.lines)

    def resend_reason(self, filename):
        """Screen cues are estimates only. Never authenticate a payment from them."""
        named_screen = SCREEN_NAME.search(filename)
        exported = DOWNLOAD_NAME.search(filename) and not named_screen
        clock = False
        controls = set()
        for line in self.lines:
            text = line["text"].strip()
            if (line["y"] < 0.06 and line["x"] < 0.55 and CLOCK.match(text)
                    and not DATE.search(text) and not re.search(r"\b(?:sent|paid|date|time)\b", text, re.I)):
                clock = True
            if line["y"] >= 0.55 and len(text) <= 40:
                controls.update(m.lower() for m in ACTION.findall(text))
        phone = 1.55 <= self.ratio <= 2.6
        if (clock and (phone or named_screen or controls)) or len(controls) >= 2:
            return None
        if named_screen and controls:
            return None
        return DOWNLOADED if exported else UNCERTAIN


def read_image(data: bytes) -> Scan:
    # Never interpolate user data into the command or save payment images to disk.
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         SCRIPT.read_text(encoding="utf8")],
        input=data, capture_output=True, timeout=20, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return Scan(**json.loads(result.stdout.decode("utf-8-sig")))


def receipt_embed(receipt: Receipt, duplicate: bool) -> discord.Embed:
    card = discord.Embed(colour=0xFEE3FF)
    unit = {"PHP": "\u20b1", "$": "$", "\u00a5": "\u00a5", "": ""}.get(
        receipt.currency, receipt.currency + " ")
    amount = (f"+ {unit}{Decimal(receipt.cents) / 100:,.2f}"
              if receipt.cents is not None else "Unclear")
    card.add_field(name="Amount Sent", value=f"```diff\n{amount}\n```", inline=False)
    card.add_field(name="Date Sent", value=f"```\n{receipt.date or 'Unclear'}\n```", inline=False)
    reference = f"||`{receipt.reference}`||" if receipt.reference else "Unclear"
    card.add_field(name="Ref No.", value=reference, inline=False)
    if duplicate:
        card.add_field(name="Possible duplicate", inline=False,
                       value="This reference appeared before. Staff should check the original.")
    card.set_footer(text="Staff will review your receipt to confirm its validity.")
    return card


class Receipts(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.scanner = asyncio.Semaphore(1)

    async def record(self, message, attachment, receipt):
        guild = message.guild.id
        digest = (hashlib.sha256(f"{guild}:{receipt.reference}".encode()).hexdigest()
                  if receipt.reference else None)
        db = self.bot.db
        await db.execute(
            """INSERT OR IGNORE INTO receipts
               (attachment_id, guild_id, channel_id, message_id, cents, sent_date, ref_hash, currency)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (attachment.id, guild, message.channel.id, message.id,
             receipt.cents, receipt.date, digest, receipt.currency),
        )
        return bool(digest and await db.fetchone(
            "SELECT 1 FROM receipts WHERE guild_id=? AND ref_hash=? AND attachment_id<>? LIMIT 1",
            (guild, digest, attachment.id),
        ))

    @commands.Cog.listener()
    async def on_message(self, message):
        if (not message.guild or message.author.bot or message.webhook_id
                or not message.attachments or sys.platform != "win32"):
            return
        if not await self.bot.db.fetchone(
            "SELECT 1 FROM tickets WHERE channel_id=? AND guild_id=? AND closed=0",
            (message.channel.id, message.guild.id),
        ):
            return
        prompted = False
        for attachment in message.attachments:
            filename = attachment.filename
            kind = (attachment.content_type or "").split(";")[0].lower()
            try:
                if kind == "application/pdf" or filename.lower().endswith(".pdf"):
                    if not DOWNLOAD_NAME.search(filename):
                        continue
                    reason = DOWNLOADED
                elif kind in {"image/png", "image/jpeg", "image/webp"} and attachment.size <= MAX_BYTES:
                    async with self.scanner:
                        scan = await asyncio.to_thread(read_image, await attachment.read())
                        receipt = parse_receipt(scan.text)
                        if receipt is None:
                            continue
                        reason = scan.resend_reason(filename)
                        if not reason:
                            duplicate = await self.record(message, attachment, receipt)
                else:
                    continue
                if reason:
                    if not prompted:
                        await message.reply(reason, mention_author=False,
                                            allowed_mentions=discord.AllowedMentions.none())
                        prompted = True
                    continue
                await message.reply("You've sent a receipt!", embed=receipt_embed(receipt, duplicate),
                                    mention_author=False, allowed_mentions=discord.AllowedMentions.none())
            except (OSError, subprocess.SubprocessError, discord.HTTPException, ValueError) as exc:
                log.warning("Receipt processing failed for attachment %s (%s)",
                            attachment.id, type(exc).__name__)


async def setup(bot):
    await bot.add_cog(Receipts(bot))
