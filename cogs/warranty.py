"""Ticket-level warranty deadlines. Never store DM contents or monitoring answers."""
import asyncio
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

log = logging.getLogger(__name__)
WINDOW = 12 * 3600
REMINDER = WINDOW - 3600
DEFAULT_URL = "https://discord.com/channels/1021072905259450479/1056131524845654116"
KAZE_ID = 762629790314004480
KAZE_TAG = re.compile(rf"<@!?{KAZE_ID}>")
ALIASES = {
    "valorantpoints": "vp", "mlbb": "ml", "hbiow": "hbo",
    "dia": "dias", "diamond": "dias", "diamonds": "dias",
    "rbx": "robux", "dekor": "decor", "dekors": "decor", "decors": "decor",
    "netpliks": "netflix", "nflix": "netflix", "nitrobooster": "nitro",
}
FILLER = set("""a an the for to my your our i me and of with from sa po ko ng mga si
                ty tyvm tysm thank thanks thankyou you sm kaze amaya legit fast smooth
                transaction service order bought got item purchase received""".split())
MODIFIERS = set("one month months mo m sl shared solo account acc premium prem".split())


def near(word, target):
    """Allow a single typo or adjacent swap, keeping short codes like VP exact."""
    if word == target:
        return True
    if len(target) < 4 or abs(len(word) - len(target)) > 1:
        return False
    if len(word) != len(target):
        short, long = sorted((word, target), key=len)
        i = next((i for i, c in enumerate(short) if c != long[i]), len(short))
        return short[i:] == long[i+1:]
    diffs = [i for i, c in enumerate(word) if c != target[i]]
    if len(diffs) == 1:
        return len(target) > 4 or diffs[0] != 0
    if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
        i = diffs[0]
        return word[i:i+2] == target[i:i+2][::-1]
    return False


def words(text):
    text = re.sub(r"<(?:[@#]|a?:|t:)[^<>]*>|https?://\S+", " ", text)
    text = text.replace("\u3164", " ").replace("\u2800", " ")
    text = unicodedata.normalize("NFKC", text).casefold().replace("\u200b", "")
    text = re.sub(r"\bvalorant\s+points?\b", "vp", text)
    return [ALIASES.get(w, w) for w in re.findall(r"[^\W\d_]+", text) if w not in FILLER]


def is_vouch(word):
    return bool(re.fullmatch(r"v+o+u+c+h+(?:ing|ed|es)?", word)) or (word.startswith("v") and near(word, "vouch"))


def mentions_item(tokens, items):
    labels = [set(words(item)) for item in items if item]
    labels = [label - MODIFIERS or label for label in labels if label]
    # Common shop shorthand omits the game or platform name.
    for label in labels:
        if "dias" in label:
            label.discard("ml")
        if "nitro" in label or "decor" in label:
            label.discard("discord")
        if "vp" in label:
            label.discard("valorant")
    if not labels:
        # Older/manual tickets can lack both a delivery and a queued item.
        return any(len(t) > 1 and t not in MODIFIERS for t in tokens)
    return any(all(any(near(token, part) for token in tokens) for part in label)
               for label in labels)


def vouch_url(guild_id):
    link = os.getenv("VOUCH_CHANNEL_URL") or DEFAULT_URL
    match = re.search(r"^https://(?:\w+\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)", link)
    if match and int(match[1]) == guild_id:
        return f"https://discord.com/channels/{guild_id}/{match[2]}"
    if guild_id == 1021072905259450479:
        return DEFAULT_URL
    return None


def matches(msg, row, queued_item=None):
    when = msg.created_at.timestamp()
    deadline = row["started"] + WINDOW
    if (msg.author.id != row["owner_id"] or msg.author.bot
            or not row["started"] <= when < deadline
            or (msg.edited_at and msg.edited_at.timestamp() >= deadline)):
        return False
    if not KAZE_TAG.search(msg.content) or not any(u.id == KAZE_ID for u in msg.mentions):
        return False
    tokens = set(words(msg.content))
    vouches = {word for word in tokens if is_vouch(word)}
    return bool(vouches) and mentions_item(tokens - vouches, (row["item"], queued_item))


class Warranty(commands.Cog):
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.lock = asyncio.Lock()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.check.is_running():
            self.check.start()

    def cog_unload(self):
        self.check.cancel()

    async def start(self, ticket_id, *, dm=None, seller=None, monitoring=False, recipient=None, item=None):
        async with self.lock:
            ticket = await self.db.fetchone(
                """SELECT t.* FROM tickets t LEFT JOIN ticket_types k
                   ON k.id=t.type_id AND k.guild_id=t.guild_id
                   WHERE t.channel_id=? AND t.closed=0 AND
                   (lower(k.name)='order' OR (k.id IS NULL AND lower(t.panel_name)='order panel'))""",
                (ticket_id,))
            if not ticket or (recipient and recipient != ticket["owner_id"]):
                return "Warranty untracked. Deliver inside the recipient's order ticket."
            url = vouch_url(ticket["guild_id"])
            if not url:
                return "Warranty untracked. Check VOUCH_CHANNEL_URL for this server."
            started = dm.created_at.timestamp() if dm else time.time()
            # Done is a fallback for manually fulfilled orders. A first real delivery
            # supersedes this fallback. Repeated renames never reset the countdown.
            await self.db.execute(
                """INSERT OR IGNORE INTO warranties(channel_id,vouch_channel,started,seller,needs_form)
                   VALUES (?,?,?,?,?)""", (ticket_id, int(url.rsplit("/",1)[1]), started, seller, monitoring))
            row = await self.row(ticket_id)
            if row["outcome"]:
                return "Warranty already finalized. Check this ticket manually."
            if dm:
                if item:
                    await self.db.execute("UPDATE warranties SET item=? WHERE channel_id=?", (item, ticket_id))
                if not row["seller"] or (monitoring and not row["needs_form"]):
                    await self.db.execute(
                        """UPDATE warranties SET started=?, seller=?, needs_form=?, reminded=0
                           WHERE channel_id=?""", (started, seller, monitoring, ticket_id))
                if monitoring:
                    await self.db.execute("INSERT OR IGNORE INTO warranty_forms VALUES (?,?)", (dm.id, ticket_id))
            row = await self.row(ticket_id)
            need = "vouch and monitoring form" if row["needs_form"] else "vouch"
            return f"Warranty requires {need} by <t:{int(row['started']+WINDOW)}:f>."

    async def stop_order(self, ticket_id, status):
        """A cancelled or refunded order no longer needs a vouch or form."""
        async with self.lock:
            await self.db.execute(
                """UPDATE warranties SET outcome=?, renamed=1 WHERE channel_id=?
                   AND (outcome IS NULL OR outcome IN ('Order cancelled', 'Order refunded')
                        OR (renamed=0 AND (outcome LIKE 'Voided%' OR outcome LIKE 'Review vouch%')))""",
                (f"Order {status}", ticket_id))

    async def record_form(self, dm_id, user_id, guild_id, when):
        async with self.lock:
            await self.db.execute(
                """UPDATE warranties SET form_at=? WHERE outcome IS NULL AND needs_form=1
                   AND form_at IS NULL AND started<=? AND ? < started+?
                   AND channel_id IN (SELECT f.channel_id FROM warranty_forms f JOIN tickets t
                   ON t.channel_id=f.channel_id WHERE f.message_id=? AND t.owner_id=?
                   AND t.guild_id=? AND t.closed=0)""", (when, when, when, WINDOW, dm_id, user_id, guild_id))

    async def row(self, channel_id):
        return await self.db.fetchone(
            """SELECT w.*, t.guild_id, t.owner_id, t.opened_ts FROM warranties w JOIN tickets t USING(channel_id)
               WHERE w.channel_id=? AND t.closed=0""", (channel_id,))

    async def find_vouch(self, row, guild):
        # Never discard a confirmed vouch on a later edit, deletion or restart.
        if row["vouch_id"]:
            return row["vouch_id"], None
        channel = guild.get_channel_or_thread(row["vouch_channel"])
        if channel is None:
            raise RuntimeError("Vouch channel unavailable")
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.read_message_history and self.bot.intents.message_content):
            raise RuntimeError("Cannot verify vouch history")
        # Recheck original posts, including ones sent while Chim was offline.
        # A customer can post before staff marks a manual delivery done.
        # Earlier matches are for review only, never automatic approval.
        earliest = max(row["opened_ts"] or row["started"], row["started"] - WINDOW)
        earliest = min(earliest, row["started"])
        start = datetime.fromtimestamp(earliest - 1, timezone.utc)
        end = datetime.fromtimestamp(row["started"] + WINDOW + 1, timezone.utc)
        queued = await self.db.fetchone(
            """SELECT item FROM queue_orders WHERE guild_id=? AND source_channel_id=?
               ORDER BY id DESC LIMIT 1""", (row["guild_id"], row["channel_id"]))
        item = queued["item"] if queued else None
        candidate = None
        async for msg in channel.history(limit=None, after=start, before=end, oldest_first=True):
            when = msg.created_at.timestamp()
            if (msg.author.id != row["owner_id"] or msg.author.bot
                    or not earliest <= when < row["started"] + WINDOW):
                continue
            valid = matches(msg, row, item)
            if not valid:
                tokens = set(words(msg.content))
                tagged = KAZE_TAG.search(msg.content)
                named = mentions_item(tokens, (row["item"], item))
                vouched = any(is_vouch(t) for t in tokens)
                if when < row["started"]:
                    if not (tagged and named and vouched):
                        continue
                elif not ((tagged and named) or (vouched and (tagged or named))):
                    continue
            if await self.db.fetchone(
                    "SELECT 1 FROM warranties WHERE vouch_id=? AND channel_id!=?", (msg.id, row["channel_id"])):
                continue
            if valid:
                return msg.id, None
            candidate = msg.id
        return None, candidate

    async def evaluate(self, channel, *, closing=False):
        """Return a hold message only while the ticket must stay open."""
        async with self.lock:
            row = await self.row(channel.id)
            if not row:
                return ""
            deadline = row["started"] + WINDOW
            now = time.time()
            if not row["outcome"]:
                if not closing and now < deadline and (row["reminded"] or now < deadline-3600):
                    return ""
                vouch, candidate = await self.find_vouch(row, channel.guild)
                missing = []
                if not vouch and not candidate:
                    missing.append("vouch")
                if row["needs_form"] and not row["form_at"]:
                    missing.append("monitoring form")
                await self.db.execute("UPDATE warranties SET vouch_id=? WHERE channel_id=?", (vouch, channel.id))
                if not missing and not candidate:
                    if closing or now >= deadline:
                        await self.db.execute("UPDATE warranties SET outcome='Requirements met' WHERE channel_id=?", (channel.id,))
                    elif now >= deadline-3600:
                        await self.db.execute("UPDATE warranties SET reminded=1 WHERE channel_id=?", (channel.id,))
                    return ""
                reason = " and ".join(missing)
                if now < deadline:
                    if not missing:
                        if now >= deadline-3600:
                            await self.db.execute("UPDATE warranties SET reminded=1 WHERE channel_id=?", (channel.id,))
                        return "Possible vouch found. Keeping this ticket open for corrections until the deadline."
                    if now >= deadline-3600 and not row["reminded"] and time.time() < deadline:
                        reminder = reason.replace("vouch", f"vouch in <#{row['vouch_channel']}>")
                        await channel.send(
                            f"<@{row['owner_id']}> gentle reminder ♡ {reminder} by <t:{int(deadline)}:t> please",
                            allowed_mentions=discord.AllowedMentions(
                                users=[discord.Object(id=row["owner_id"])], roles=False, everyone=False))
                        await self.db.execute("UPDATE warranties SET reminded=1 WHERE channel_id=?", (channel.id,))
                    return f"Ticket kept open until <t:{int(deadline)}:R> or submission of the missing {reason}."
                if missing:
                    outcome = "Voided warranty — missing " + reason
                else:
                    outcome = (f"Review vouch: https://discord.com/channels/{row['guild_id']}/"
                               f"{row['vouch_channel']}/{candidate}")
                await self.db.execute("UPDATE warranties SET outcome=? WHERE channel_id=?", (outcome, channel.id))
                row = await self.row(channel.id)
            if not row["renamed"] and row["outcome"].startswith(("Voided", "Review vouch")):
                name = "voided" if row["outcome"].startswith("Voided") else "vouch-review"
                if channel.name != name:
                    await channel.edit(name=name, reason=row["outcome"])
                await self.db.execute("UPDATE warranties SET renamed=1 WHERE channel_id=?", (channel.id,))
            return ""

    async def hold(self, channel):
        try:
            return await self.evaluate(channel, closing=True)
        except Exception:
            log.exception("Warranty check failed for %s", channel.id)
            return "Ticket kept open. Check Chim's vouch history access and Manage Channels permission."

    @tasks.loop(seconds=60)
    async def check(self):
        if not self.bot.is_ready():
            return
        try:
            now = time.time()
            due = await self.db.fetchall(
                """SELECT w.channel_id,t.guild_id FROM warranties w JOIN tickets t USING(channel_id)
                   WHERE t.closed=0 AND ((outcome IS NULL AND
                   ((reminded=0 AND started<=?) OR started<=?)) OR
                   ((outcome LIKE 'Voided%' OR outcome LIKE 'Review vouch%') AND renamed=0)) ORDER BY started""", (now-REMINDER,now-WINDOW))
            for row in due:
                try:
                    guild = self.bot.get_guild(row["guild_id"])
                    channel = guild and guild.get_channel(row["channel_id"])
                    if channel:
                        await self.evaluate(channel)
                except Exception:
                    log.exception("Retrying warranty for ticket %s next minute", row["channel_id"])
        except Exception:
            log.exception("Warranty scheduler failed, retrying next minute")


async def setup(bot):
    await bot.add_cog(Warranty(bot))
