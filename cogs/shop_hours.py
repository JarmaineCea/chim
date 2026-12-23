"""Daily shop notices. Ticket availability is independent of announcements."""
import logging
from datetime import datetime, timedelta, timezone

import discord
from utils import mentions
from utils.spacing import spaced
from utils import cards
from discord import app_commands
from discord.ext import commands, tasks

log = logging.getLogger(__name__)
PHT = timezone(timedelta(hours=8), "PHT")
DEFAULT_OPEN = "We're open! \u2661"
DEFAULT_CLOSED = "We're closed for today, but you can still open a ticket. \u2661"
SCHEDULE = ((9, 0, "open_message"), (23, 30, "closed_message"))


class ShopHours(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.check_hours.is_running():
            self.check_hours.start()

    def cog_unload(self):
        self.check_hours.cancel()

    @tasks.loop(seconds=10)
    async def check_hours(self):
        if self.bot.is_ready():
            try:
                await self.dispatch_due(datetime.now(PHT))
            except Exception:
                log.exception("Could not check scheduled shop announcements")

    async def dispatch_due(self, now):
        now = now.astimezone(PHT)
        for hour, minute, field in SCHEDULE:
            due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if not timedelta(0) <= now - due < timedelta(minutes=5):
                continue
            slot = due.isoformat()
            rows = await self.db.fetchall(
                """SELECT * FROM shop_hours WHERE enabled=1 AND enabled_at<=?
                   AND (last_slot IS NULL OR last_slot<?)""", (int(due.timestamp()), slot))
            for row in rows:
                guild = self.bot.get_guild(row["guild_id"])
                channel = guild.get_channel(row["channel_id"]) if guild else None
                if not channel:
                    continue
                # Claim each scheduled post once, even across reconnects or restarts.
                async with self.db.conn.execute(
                    """UPDATE shop_hours SET last_slot=? WHERE guild_id=? AND channel_id=?
                       AND enabled=1 AND (last_slot IS NULL OR last_slot<?)""",
                    (slot, guild.id, channel.id, slot),
                ) as cursor:
                    claimed = cursor.rowcount
                await self.db.conn.commit()
                if not claimed:
                    continue
                try:
                    card = await cards.resolve(self.db, guild, guild.me, row[field])
                    if card:
                        sent = await channel.send(**mentions.public_post(**card))
                    else:
                        sent = await channel.send(spaced(row[field]), allowed_mentions=mentions.CHANNEL)
                except cards.CardError as exc:
                    log.warning("Shop notice skipped in %s: %s", channel.id, exc)
                except (discord.HTTPException, OSError):
                    log.exception("Shop notice failed in channel %s", channel.id)
                    await self.db.execute(
                        "UPDATE shop_hours SET last_slot=? WHERE guild_id=? AND last_slot=?",
                        (row["last_slot"], guild.id, slot))
                else:
                    # Cleanup must never release the slot and resend a successful notice.
                    await self.db.execute(
                        """UPDATE shop_hours SET notice_channel_id=?, notice_message_id=?
                           WHERE guild_id=? AND last_slot=?""",
                        (channel.id, sent.id, guild.id, slot))
                    previous_id = row["notice_message_id"]
                    if previous_id and previous_id != sent.id:
                        previous = guild.get_channel(row["notice_channel_id"])
                        if previous:
                            try:
                                await previous.get_partial_message(previous_id).delete()
                            except discord.NotFound:
                                pass  # Already removed by a moderator.
                            except (discord.HTTPException, OSError):
                                log.exception("Could not delete previous shop notice %s", previous_id)

    @app_commands.command(name="shophours", description="View or update daily shop announcements (Philippine time)")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(
        channel="Where Chim should post both notices. Choose once to start.",
        open_message="Daily 9 AM opening message",
        closed_message="Daily 11:30 PM closing message",
        enabled="Pause or resume announcements without losing your messages",
    )
    async def shophours(self, interaction: discord.Interaction,
                        channel: discord.TextChannel | None = None,
                        open_message: str | None = None, closed_message: str | None = None,
                        enabled: bool | None = None):
        guild = interaction.guild
        old = await self.db.fetchone("SELECT * FROM shop_hours WHERE guild_id=?", (guild.id,))
        if not old and not channel:
            return await interaction.response.send_message(
                "Choose a channel with /shophours to start daily announcements.", ephemeral=True)
        if channel:
            if channel.guild.id != guild.id:
                return await interaction.response.send_message("Choose a channel in this server.", ephemeral=True)
            perms = channel.permissions_for(guild.me)
            if not (perms.view_channel and perms.send_messages):
                return await interaction.response.send_message(
                    "I need View Channel and Send Messages in that channel.", ephemeral=True)
        channel_id = channel.id if channel else old["channel_id"]
        active = enabled if enabled is not None else bool(old["enabled"] if old else True)
        messages = []
        for value, field, default in ((open_message, "open_message", DEFAULT_OPEN),
                                      (closed_message, "closed_message", DEFAULT_CLOSED)):
            text = value.replace("\\n", "\n") if value is not None else (old[field] if old else default)
            if not text.strip() or len(text) > 2000:
                return await interaction.response.send_message("Use 1 to 2,000 characters per notice.", ephemeral=True)
            await cards.resolve(self.db, guild, guild.me, text)
            messages.append(text)
        if any(v is not None for v in (channel, open_message, closed_message, enabled)):
            start = old["enabled_at"] if old and old["enabled"] else int(datetime.now(PHT).timestamp())
            await self.db.execute(
                """INSERT INTO shop_hours (guild_id,channel_id,open_message,closed_message,enabled,enabled_at)
                   VALUES (?,?,?,?,?,?) ON CONFLICT(guild_id) DO UPDATE SET
                   channel_id=excluded.channel_id,open_message=excluded.open_message,
                   closed_message=excluded.closed_message,enabled=excluded.enabled,enabled_at=excluded.enabled_at""",
                (guild.id, channel_id, *messages, active, start))
        status = "Active" if active else "Paused"
        embed = discord.Embed(title=f"Shop hours | {status}", colour=0xFEE3FF,
                              description=f"<#{channel_id}> | Philippine time")
        for label, text in zip(("9:00 AM", "11:30 PM"), messages):
            embed.add_field(name=label, value=spaced(text if len(text)<=1024 else text[:1021]+"...", 1024), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ShopHours(bot))
