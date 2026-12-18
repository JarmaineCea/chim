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
from discord import app_commands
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
    r"(?:successful|completed|confirmed|sent|receipt|details|confirmation|result)|"
    r"(?:funds?|bank|money) transfer|amount (?:sent|paid|transferred)|payment received|"
    r"transfer (?:success|complete)|sent successfully|transferred to|sent via g\s*cash|"
    r"successful (?:transfer|transaction|payment|deposit)|money sent successfully|"
    r"you paid|paid successfully|received from|sent money (?:to|via)|you transferred|"
    r"cash (?:deposit|in)|(?:card|qr|bill|merchant|online) payment|"
    r"payment made|money received|received payment|payment processed|"
    r"deposited to|credited to|remittance sent|transfer confirmation|"
    r"matagumpay na (?:naipadala|nabayaran|nai-transfer)|nagpadala ka|ipinadala kay)\b", re.I,
)
PARTIES = re.compile(r"\b(?:recipient|beneficiary|payee|merchant|sender|sent by|sent from|"
                     r"transfer to|destination account|receiver|pinadalhan|tatanggap)\b", re.I)
COMPLETE = re.compile(r"\b(?:successful(?:ly)?|completed|confirmed|approved|naipadala|nabayaran)\b"
                      r"|^(?:status\s*[:\-]?\s*)?(?:success|paid|sent|posted|settled)[.! ]*$", re.I | re.M)
INCOMPLETE = re.compile(
    r"\b(?:failed|unsuccessful|pending|cancelled|canceled|declined|rejected|reversed|refunded|"
    r"scheduled|processing(?!\s+(?:fee|charge|time))|in[\s-]*progress|not\s+(?:paid|sent|completed|successful)|awaiting payment|"
    r"unclaimed|denied|on\s+hold|temporary\s+hold|held|returned|voided|expired|"
    r"for\s+(?:authorization|verification|approval)|before\s+submitting|review\s+and\s+confirm|"
    r"confirm\s+your\s+transaction|authorize\s+this\s+transaction|create\s+inquiry|"
    r"please\s+ensure\s+all\s+information\s+is\s+correct|"
    r"request for payment|amount due|payment due|review (?:your )?(?:payment|transfer)|"
    r"confirm (?:your )?(?:transfer|payment)|enter (?:your )?(?:otp|pin)|hindi matagumpay)\b", re.I)
REQUEST = re.compile(r"\bpayment request\b", re.I)
SETTLED_REQUEST = re.compile(
    r"\b(?:payment request (?:was |is )?(?:paid|settled|completed)|"
    r"(?:status|request status)\s*[:\-]?\s*(?:paid|settled|completed))\b", re.I)


def needs_status_check(text):
    return bool(INCOMPLETE.search(text) or
                (REQUEST.search(text) and not SETTLED_REQUEST.search(text)))


LABEL = re.compile(
    r"(?<!fee )\b(?:total amount sent|total amount|amount (?:sent|paid|transferred)|"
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
    candidates = []
    for label in REF.finditer(text):
        context = text[max(0, label.start()-36):label.start()].casefold().rstrip()
        # A beneficiary's own reference is not a bank transaction identifier.
        if context.endswith(("beneficiary", "customer", "quotation", "policy", "merchant")):
            continue
        tail = text[label.end():].split("\n", 1)[0].lstrip("'‘’“\" ")
        match = re.match(r"(?:\d+(?: +\d+)+|[a-z0-9]+(?:[-_/][a-z0-9]+)*)(?![\w.,:/-])", tail, re.I)
        if match:
            code = re.sub(r"[ _/-]", "", match[0]).upper()
            if 6 <= len(code) <= 40 and re.search(r"\d", code) and not DATE.fullmatch(match[0]):
                priority = 1
                if context.endswith(("instapay", "banking partner", "transaction")):
                    priority = 3
                elif re.match(r"(?:transaction|transfer|txn|trx|payment|rrn|utr|mtcn)", label[0], re.I):
                    priority = 2
                elif label[0].lower().startswith("invoice"):
                    priority = 0
                candidates.append((priority, code))
    if candidates:
        return max(candidates, key=lambda pair: pair[0])[1]
    if re.search(r"\b(?:BPI|BizLink|Pay From Account)\b", text, re.I) and COMPLETE.search(text):
        match = re.search(r"(?im)^\s*(ACA-\d{6}-\d{6}-\d{4})\s*$", text)
        if match:
            return match[1].replace("-", "").upper()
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
    text = re.sub(r"\bmar[i1lj]\s*[b8]ank\b", "MariBank", text, flags=re.I)
    text = re.sub(r"\b(transfer|payment|transaction)\s*(result|successfu[l1i]+|amount|fee)\b",
                  lambda m: m[1] + " " + ("successful" if m[2].lower().startswith("success") else m[2]),
                  text, flags=re.I)
    text = re.sub(r"\bg\s+cash\b", "GCash", text, flags=re.I)
    text = re.sub(r"\bP\s+H\s+P\b", "PHP", text, flags=re.I)
    text = re.sub(r"\b(?:amount|total|payment|transfer|transaction|sent)\b[ \t]*\n[ \t]*"
                  r"(?:sent|received|paid|amount|result|details|successful|via)\b",
                  lambda m: " ".join(m[0].split()), text, flags=re.I)
    # Windows OCR can read the clock separator as a dash.
    return re.sub(r"\b(\d{1,2})[-.](\d{2})(?=\s*[ap]m\b)", r"\1:\2", text, flags=re.I)


def parse_receipt(text: str) -> Receipt | None:
    text = normalize_receipt(text)
    if needs_status_check(text):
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
CLOCK = re.compile(r"^(?:[01]?\d|2[0-3])\s*[:.;]\s*[0-5]\d(?:\s*[ap]m)?(?:\s|$)", re.I)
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
        # Windows can return every left-column label before any of the values.
        # Reassemble rows in visual order, allowing a small baseline offset.
        rows = []
        for line in sorted(self.lines, key=lambda line: line["y"]):
            if not rows or line["y"] - rows[-1][0]["y"] > .006:
                rows.append([])
            rows[-1].append(line)
        return "\n".join(" ".join(cell["text"] for cell in sorted(row, key=lambda cell: cell["x"]))
                         for row in rows)

    def looks_like_receipt(self, filename):
        # Retain recognizable payment cards even when OCR missed the amount or ID.
        text = normalize_receipt(self.text)
        payment = TRANSFER.search(text) or PARTIES.search(text) or REF.search(text)
        issuer = PROVIDER.search(text) or PROVIDER.search(filename.replace("_", " "))
        # Weak signals only trigger manual review, never a payment record.
        money = any(m["prefix"] or m["suffix"] for m in MONEY.finditer(text)) or re.search(r"(?im)^PHP\s*\d", text)
        layout = re.findall(r"\b(?:transfer amount|transfer fee|total amount|reference number|"
                            r"transaction date|transfer result|payment result)\b", text, re.I)
        if len(set(field.lower() for field in layout)) >= 2:
            return True
        if money and (payment or (issuer and LABEL.search(text)) or
                      (1.55 <= self.ratio <= 2.6 and len(text) < 300 and not
                       re.search(r"\b(?:balance|rewards?|limit|price|discount|shop)\b", text, re.I))):
            return True
        return bool(GCASH_CARD.search(text)
                    or (payment and (issuer or DATE.search(text) or LABEL.search(text) or COMPLETE.search(text)))
                    or (needs_status_check(text) and re.search(r"\b(?:payment|transfer|transaction)\b", text, re.I)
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


def receipt_view(receipt: Receipt, duplicate: bool, *, private=False) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    card = discord.ui.Container()
    unit = {"PHP": "\u20b1", "$": "$", "\u00a5": "\u00a5", "": ""}.get(
        receipt.currency, receipt.currency + " ")
    amount = (f"+ {unit}{Decimal(receipt.cents) / 100:,.2f}"
              if receipt.cents is not None else "Unclear")
    # Inline code keeps the reference inside Discord's tap-to-reveal spoiler.
    reference = f"||`{receipt.reference:^28}`||" if receipt.reference else "Unclear"
    card.add_item(discord.ui.TextDisplay(f"**Amount Sent**\n```diff\n{amount}\n```"))
    card.add_item(discord.ui.TextDisplay(f"**Date Sent**\n```\n{receipt.date or 'Unclear'}\n```"))
    card.add_item(discord.ui.TextDisplay(f"**Ref No.**\n{reference}"))
    if duplicate:
        card.add_item(discord.ui.TextDisplay(
            "**Possible duplicate**\nThis reference appeared before. Staff should check the original."))
    card.add_item(discord.ui.Separator())
    note = ("Private scan only. No record added." if private
            else "Staff will review your receipt to confirm its validity.")
    card.add_item(discord.ui.TextDisplay(f"-# {note}"))
    view.add_item(card)
    return view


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

    async def cog_load(self):
        self.check_menu = app_commands.ContextMenu(name="Check receipt", callback=self.check_receipt)
        self.bot.tree.add_command(self.check_menu)
        log.info("Receipt scanner active (%s)", "Windows OCR" if sys.platform == "win32" else "Tesseract")

    async def cog_unload(self):
        self.bot.tree.remove_command(self.check_menu.name, type=self.check_menu.type)

    async def open_ticket(self, message):
        return await self.bot.db.fetchone(
            "SELECT 1 FROM tickets WHERE channel_id=? AND guild_id=? AND closed=0",
            (message.channel.id, message.guild.id),
        )

    async def scan_one(self, attachment, *, manual=False):
        """Return either extracted details, a short prompt, or neither for unrelated images."""
        filename = attachment.filename
        kind = (attachment.content_type or "").split(";")[0].lower().strip()
        ext = Path(filename).suffix.lower()
        if kind == "application/pdf" or ext == ".pdf":
            return None, DOWNLOADED if manual or DOWNLOAD_NAME.search(filename) else None
        if kind in {"image/heic", "image/heif", "image/avif"} or ext in {".heic", ".heif", ".avif"}:
            return None, "Please send a full-screen screenshot as PNG or JPG."
        if kind not in {"image/png", "image/jpeg", "image/webp", "image/jpg"} and ext not in {
                ".png", ".jpg", ".jpeg", ".webp"}:
            return None, None
        if attachment.size > MAX_BYTES:
            return None, "Please send a screenshot under 12 MB."
        try:
            async with self.scanner:
                try:
                    data = await attachment.read()
                except discord.HTTPException:
                    data = await attachment.read(use_cached=True)
                scan = await asyncio.to_thread(read_image, data)
        except discord.HTTPException:
            log.warning("Could not retrieve receipt attachment %s", attachment.id)
            return None, "I couldn't open that image. Please upload the screenshot again."
        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
            log.warning("Receipt OCR failed for attachment %s (%s, exit %s). Check OCR dependencies.",
                        attachment.id, type(exc).__name__, getattr(exc, "returncode", "-"))
            if manual:
                return None, "Scanner unavailable. Check Chim's OCR dependencies and host logs."
            return None, "I couldn't scan this image. Please ask staff to check it."

        text = scan.text
        receipt = parse_receipt(text)
        if receipt is None and not scan.looks_like_receipt(filename):
            log.debug("No receipt match for attachment %s (%d text lines)", attachment.id, len(scan.lines))
            return None, "No readable payment details. Try the original full-size screenshot." if manual else None
        if needs_status_check(normalize_receipt(text)):
            return None, CHECK_STATUS
        reason = scan.resend_reason(filename)
        if reason:
            return None, reason
        if receipt is None or (receipt.cents is None and not receipt.reference and not receipt.date):
            return None, REVIEW
        return receipt, None

    @app_commands.guild_only()
    async def check_receipt(self, interaction: discord.Interaction, message: discord.Message):
        """Private staff diagnostic. Never record another payment or notify the customer."""
        from cogs.tickets import is_staff
        config = await self.bot.db.fetchone("SELECT staff_role_id FROM ticket_config WHERE guild_id=?",
                                            (interaction.guild_id,))
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            return await interaction.response.send_message("Only ticket staff can check receipts.", ephemeral=True)
        if not await self.open_ticket(message):
            return await interaction.response.send_message(
                "Auto-scan is off here. This channel isn't an open Chim ticket.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        for attachment in message.attachments:
            receipt, reason = await self.scan_one(attachment, manual=True)
            if receipt:
                return await interaction.followup.send(
                    view=receipt_view(receipt, False, private=True), ephemeral=True)
            if reason:
                return await interaction.followup.send(reason, ephemeral=True)
        await interaction.followup.send("Select a message with a PNG, JPG or WebP attachment.", ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message):
        if (not message.guild or message.author.bot or message.webhook_id
                or not message.attachments or not await self.open_ticket(message)):
            return
        prompted = False
        options = dict(mention_author=False, allowed_mentions=discord.AllowedMentions.none())
        for attachment in message.attachments:
            try:
                receipt, reason = await self.scan_one(attachment)
                if reason and not prompted:
                    await message.reply(reason, **options)
                    prompted = True
                if receipt:
                    duplicate = await self.record(message, attachment, receipt)
                    try:
                        await message.reply(view=receipt_view(receipt, duplicate), **options)
                    except discord.Forbidden:
                        log.warning("Could not post receipt card in channel %s", message.channel.id)
                        await message.reply("Receipt detected. Please wait for staff review.", **options)
            except discord.HTTPException as exc:
                log.warning("Receipt reply failed in channel %s (HTTP %s)", message.channel.id, exc.status)


async def setup(bot):
    await bot.add_cog(Receipts(bot))
