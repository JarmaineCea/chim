"""Local OCR for payment screenshots posted in open Chim tickets."""
import asyncio
import hashlib
import json
import logging
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import discord
from discord.ext import commands

log = logging.getLogger(__name__)
MAX_BYTES = 12 * 1024 * 1024
SCRIPT = Path(__file__).resolve().parents[1] / "utils" / "receipt_ocr.ps1"
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
DATE = re.compile(
    rf"\b(?:{MONTH}\s+\d{{1,2}}(?:,?\s+20\d\d)?|\d{{1,2}}[ -]{MONTH}[ ,\-]+20\d\d|"
    r"20\d\d[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.](?:20)?\d\d)"
    r"(?:[,\s]+(?:at\s+)?(?:[01]?\d|2[0-3])\s*:\s*[0-5]\d(?::\d\d)?(?:\s*[ap]m)?)?\b", re.I,
)
REF = re.compile(
    r"\b(?:ref(?:erence)?(?=\b|no\.?|n0|number|id|code)\.?\s*(?:n[o0]\.?|number|code|id|#)?|"
    r"(?:transaction|transfer|confirmation|trace|receipt|payment|tracking|txn|trx|invoice|"
    r"authorization|approval|retrieval reference|end[- ]to[- ]end|remittance|control|operation|voucher)"
    r"\s*(?:id|number|n[o0]\.?|code|#)|(?:utr|rrn|mtcn|arn|stan)\b(?:\s*(?:no\.?|number|id))?|"
    r"numero ng sanggunian)\s*[:#-]?\s*", re.I,
)
PROVIDER = re.compile(
    r"\b(?:gcash|express send|(?:pay)?maya|paypal|mari\s?bank|sea\s?bank|bpi|bdo|"
    r"union\s*bank|metro\s*bank|land\s*bank|rcbc|pnb|cimb|go\s*tyme|security bank|"
    r"insta\s*pay|peso\s*net|wise|bank|bpi vybe|chinabank|eastwest|psbank|aub|"
    r"tonik|ownbank|uno\s*bank|diskartech|ban[kc]o|pala?wanpay|coins\.ph|grabpay|"
    r"shopeepay|lazada wallet|bayad|dragonpay|cebuana|mlhuillier|western union|"
    r"remitly|worldremit|xoom|revolut|venmo|cash app|zelle|apple pay|google pay|"
    r"stripe|payoneer|alipay|wechat pay|paytm|phonepe|upi|qr\s*ph)\b", re.I,
)
TRANSFER = re.compile(
    r"\b(?:you(?:'ve| have)? sent|sent to|money sent|paid to|successfully (?:sent|transferred|paid)|"
    r"(?:transfer|transaction|payment|deposit|remittance)(?: was| is)? "
    r"(?:successful|completed|confirmed|sent|receipt|details|confirmation)|"
    r"(?:funds?|bank|money) transfer|amount (?:sent|paid|transferred)|payment received|"
    r"transfer (?:success|complete)|sent successfully|transferred to|sent via g\s*cash|"
    r"successful (?:transfer|transaction|payment|deposit)|money sent successfully|"
    r"you paid|paid successfully|received from|sent money to|you transferred|"
    r"cash (?:deposit|in)|(?:card|qr|bill|merchant|online) payment|"
    r"payment made|money received|received payment|payment processed|"
    r"deposited to|credited to|remittance sent|transfer confirmation|"
    r"matagumpay na (?:naipadala|nabayaran|nai-transfer)|nagpadala ka|ipinadala kay)\b", re.I,
)
PARTIES = re.compile(r"\b(?:recipient|beneficiary|payee|merchant|sender|sent by|sent from|"
                     r"transfer to|destination account|receiver|pinadalhan|tatanggap)\b", re.I)
COMPLETE = re.compile(r"\b(?:successful(?:ly)?|completed|confirmed|approved|naipadala|nabayaran)\b"
                      r"|^(?:status\s*[:\-]?\s*)?(?:success|paid|sent|done|posted|settled)[.! ]*$", re.I | re.M)
INCOMPLETE = re.compile(
    r"\b(?:failed|unsuccessful|pending|cancelled|canceled|declined|rejected|reversed|refunded|"
    r"scheduled|processing(?!\s+(?:fee|charge|time))|in progress|not (?:paid|sent|completed|successful)|awaiting payment|"
    r"payment request|request for payment|amount due|payment due|review (?:your )?(?:payment|transfer)|"
    r"confirm (?:your )?(?:transfer|payment)|enter (?:your )?(?:otp|pin)|hindi matagumpay)\b", re.I)
LABEL = re.compile(
    r"(?<!fee )\b(?:total amount sent|amount (?:sent|paid|transferred)|"
    r"(?:transfer|transaction|payment|sent|remittance) amount|you(?:'ve| have)? sent|"
    r"you paid|amount received|amount debited|principal amount|received amount|"
    r"amount|total paid|total|halaga|halagang ipinadala|binayaran)\b\s*[:=-]?\s*", re.I,
)
UNIT = r"(?:PHP|USD|EUR|GBP|AUD|CAD|SGD|HKD|NZD|JPY|INR|MYR|AED|SAR|THB|IDR|KRW|CNY|CHF|TWD|VND|BRL|MXN|QAR|ZAR|PKR|BDT|US\$|[$\u20b1\u20ac\u00a3\u00a5\u20b9\u0e3f\u20a9]|P(?![a-z]))"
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
        match = re.match(r"(?:\d+(?: +\d+)+|[a-z0-9]+(?:[-_/][a-z0-9]+)*)(?![\w.,:/-])", tail, re.I)
        if match:
            code = re.sub(r"[ _/-]", "", match[0]).upper()
            if 6 <= len(code) <= 40 and re.search(r"\d", code) and not DATE.fullmatch(match[0]):
                return code
    return None


def extract_amount(text):
    candidates = []
    # Convert decimal commas only where there are exactly two fractional digits.
    text = re.sub(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d{1,10}),(\d{2})(?![\d.,])",
                  lambda m: m[1].replace(".", "") + "." + m[2], text)
    text = re.sub(r"(?<=\d) (?=\d{3}\.\d{2}\b)", "", text)
    for match in MONEY.finditer(text):
        before = text[max(0, match.start()-65):match.start()]
        label = next((m for m in LABEL.finditer(before) if m.end() == len(before)), None)
        if re.search(r"\b(?:fees?|balance|reward[s]?|discount|cashback|charge[s]?|tax|rate|tip|limit|points)"
                     r"(?: amount)?\s*[:=-]?\s*$", before, re.I):
            continue
        unit = (match["suffix"] or match["prefix"] or "").upper()
        if not unit and not match["fraction"] and not label:
            continue
        if not unit and not label and re.search(r"\b(?:USD|EUR|GBP|JPY|PayPal)\b", text, re.I):
            continue
        currency = {"P": "PHP", "\u20b1": "PHP", "\u20ac": "EUR", "\u00a3": "GBP",
                    "US$": "USD", "\u20b9": "INR", "\u0e3f": "THB", "\u20a9": "KRW"}.get(unit, unit)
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


def normalize_receipt(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\r", "\n").replace("\u2019", "'")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\bmar[i1l]\s*bank\b", "MariBank", text, flags=re.I)
    text = re.sub(r"\bg\s+cash\b", "GCash", text, flags=re.I)
    text = re.sub(r"\bP\s+H\s+P\b", "PHP", text, flags=re.I)
    # Windows OCR can read the clock separator as a dash.
    return re.sub(r"\b(\d{1,2})[-.](\d{2})(?=\s*[ap]m\b)", r"\1:\2", text, flags=re.I)


def parse_receipt(text: str) -> Receipt | None:
    text = normalize_receipt(text)
    if INCOMPLETE.search(text):
        return None
    provider = PROVIDER.search(text)
    transfer = TRANSFER.search(text)
    ref = REF.search(text)
    date = DATE.search(text)
    party = PARTIES.search(text)
    complete = COMPLETE.search(text)
    if not (transfer or ref or party or complete):
        return None
    reference = extract_reference(text)
    cents, currency = extract_amount(text)
    # A bank logo is optional. Require corroborating payment details for generic screens.
    evidence = (
        (transfer and (provider or date or ref or party or complete))
        or (reference and (date or LABEL.search(text) or party or complete))
        or (party and (date or complete))
        or (complete and (provider or (date and LABEL.search(text))))
    )
    if not ((cents is not None and evidence) or (provider and ref)
            or (reference and date and (transfer or complete))):
        return None
    return Receipt(cents, " ".join(date[0].split()) if date else None, reference, currency)


DOWNLOAD_NAME = re.compile(
    r"receipt|transaction|transfer|payment|remittance|instapay|pesonet|download|export|"
    r"gcash|paymaya|maribank|paypal|(?:^|[_ -])maya(?:[_. -]|$)", re.I)
SCREEN_NAME = re.compile(r"screen[ _-]?(?:shot|capture)|snipping[ _-]?tool", re.I)
CLOCK = re.compile(r"^(?:[01]?\d|2[0-3])\s*[:.]\s*[0-5]\d(?:\s*[ap]m)?(?:\s|$)", re.I)
COMPACT_CLOCK = re.compile(r"(?:[01]?\d|2[0-3])\s*[0-5]\d(?:\s*[ap]m)?", re.I)
ACTION = re.compile(r"\b(download|share|save|done|close|finish|back to home|send another|view details|"
                    r"make another transfer|transfer again|add to favorites|return to home)\b", re.I)
GCASH_CARD = re.compile(r"\b(?:total\s*amount\s*sent|sent\s*via\s*g\s*cash|express\s*send)\b", re.I)
REVIEW = "I couldn't read this receipt clearly. Please ask staff to check it."
CHECK_STATUS = "Please check the payment status and send a completed transaction screenshot."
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

    def looks_like_receipt(self, filename):
        # Retain recognizable payment cards even when OCR missed the amount or ID.
        text = normalize_receipt(self.text)
        payment = TRANSFER.search(text) or PARTIES.search(text) or REF.search(text)
        issuer = PROVIDER.search(text) or PROVIDER.search(filename.replace("_", " "))
        return bool(GCASH_CARD.search(text)
                    or (payment and (issuer or DATE.search(text) or LABEL.search(text) or COMPLETE.search(text)))
                    or (INCOMPLETE.search(text) and re.search(r"\b(?:payment|transfer|transaction)\b", text, re.I)
                        and (issuer or REF.search(text) or LABEL.search(text))))

    def resend_reason(self, filename):
        """Screen cues are estimates only. Never authenticate a payment from them."""
        named_screen = SCREEN_NAME.search(filename)
        exported = DOWNLOAD_NAME.search(filename) and not named_screen
        clock = False
        status = False
        controls = set()
        phone = 1.55 <= self.ratio <= 2.6
        for line in self.lines:
            text = line["text"].strip()
            # OCR can drop the colon. Only accept isolated clock-shaped digits
            # in a phone's upper corner, never in an explicitly exported file.
            if (phone and not exported and line["y"] < .035
                    and (line["x"] < .22 or line["x"] > .68) and COMPACT_CLOCK.fullmatch(text)):
                clock = True
            if line["y"] < 0.055 and re.search(r"\b(?:[45]G|LTE)\b|\b\d{1,3}\s*%", text, re.I):
                status = True
            if (line["y"] < 0.075 and CLOCK.match(text)
                    and not DATE.search(text) and not re.search(r"\b(?:sent|paid|date|time)\b", text, re.I)):
                clock = True
            if line["y"] >= 0.55 and len(text) <= 40:
                controls.update(m.lower() for m in ACTION.findall(text))
        if (clock and (phone or named_screen or controls)) or len(controls) >= 2:
            return None
        if named_screen and controls:
            return None
        if phone and status and (named_screen or controls) and not exported:
            return None
        if exported or (not named_screen and not (clock or controls or status) and GCASH_CARD.search(self.text)):
            return DOWNLOADED
        return UNCERTAIN


def read_image(data: bytes) -> Scan:
    # Never interpolate user data into the command or save payment images to disk.
    if sys.platform == "win32":
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                   SCRIPT.read_text(encoding="utf8")]
    else:
        command = [sys.executable, "-B", str(SCRIPT.with_suffix(".py"))]
    result = subprocess.run(command, input=data, capture_output=True, timeout=20, check=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
                or not message.attachments):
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
                elif (kind in {"image/png", "image/jpeg", "image/webp", "image/jpg"}
                      or (kind in {"", "application/octet-stream"} and
                          filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")))):
                    if attachment.size > MAX_BYTES:
                        if not prompted:
                            await message.reply("Please send a screenshot under 12 MB.", mention_author=False)
                            prompted = True
                        continue
                    async with self.scanner:
                        data = await attachment.read()
                        try:
                            scan = await asyncio.to_thread(read_image, data)
                        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
                            log.warning("Receipt OCR unavailable for attachment %s (%s). Check OCR dependencies.",
                                        attachment.id, type(exc).__name__)
                            if not prompted:
                                await message.reply("I couldn't scan this image. Please ask staff to check it.",
                                                    mention_author=False)
                                prompted = True
                            continue
                        receipt = parse_receipt(scan.text)
                        if receipt is None and not scan.looks_like_receipt(filename):
                            continue
                        reason = scan.resend_reason(filename)
                        if not reason and receipt is None and INCOMPLETE.search(normalize_receipt(scan.text)):
                            reason = CHECK_STATUS
                        if not reason and (receipt is None or
                                           (receipt.cents is None and not receipt.reference and not receipt.date)):
                            reason = REVIEW
                        if not reason:
                            duplicate = await self.record(message, attachment, receipt)
                elif kind in {"image/heic", "image/heif"} or filename.lower().endswith((".heic", ".heif")):
                    reason = "Please send a full-screen screenshot as PNG or JPG."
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
