"""Entry point for the Discord bot."""
import logging
import os

import discord
from utils import mentions
from utils import cards
from discord.ext import commands
from dotenv import load_dotenv

from db import Database

from pathlib import Path
import asyncio
from fractions import Fraction
import re
from sticky_data import STICKY_NONCE, load_sticky_data, save_sticky_data, sticky_for_refresh
from monitoring import MonitorFormView

# The VS Code and PowerShell launches can keep credentials with the live database.
env_file = Path(__file__).with_name(".env")
if not env_file.is_file():
    env_file = Path.cwd() / ".env"
load_dotenv(env_file, encoding="utf-8-sig")
NUMBER = r"-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
MATH_RE = re.compile(
    rf"chim\s+({NUMBER}(?:\s*[-+*/]\s*{NUMBER})+)",
    re.IGNORECASE | re.ASCII,
)


def math_reply(content: str) -> str | None:
    """Evaluate only signed decimal numbers and the four basic operators."""
    match = MATH_RE.fullmatch(content.strip())
    if not match:
        return None
    expression = "".join(match[1].split())
    if len(expression) > 1500:
        return "Please shorten the calculation."
    tokens = re.split(r"(?<=[0-9])([-+*/])", expression)
    total = Fraction(0)
    term = Fraction(tokens[0])
    # Finish each product or quotient before adding it to the running sum.
    for op, raw in zip(tokens[1::2], tokens[2::2]):
        value = Fraction(raw)
        if op == "*":
            term *= value
        elif op == "/":
            if value == 0:
                return "❌ Can't divide by zero."
            term /= value
        else:
            total += term
            term = value if op == "+" else -value

    # Round once to four decimal places, with ties toward positive infinity.
    scaled = ((total + term) * 10000 + Fraction(1, 2)) // 1
    whole, decimals = divmod(abs(scaled), 10000)
    result = f"{'-' if scaled < 0 else ''}{whole}.{decimals:04d}".rstrip("0").rstrip(".")
    display = " ".join(tokens).replace("*", "×")
    if len(display) + len(result) + 7 > 2000:
        return f"**{result}**"
    return f"**{display} = {result}**"


TOKEN = os.getenv("DISCORD_TOKEN")
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID")  # optional: instant command sync to one server
DB_PATH = os.getenv("DATABASE_PATH", "bot.db")

COGS = [
    "cogs.tickets",
    "cogs.warranty",
    "cogs.receipts",
    "cogs.shop_hours",
    "cogs.welcome",
    "cogs.roles",
    "cogs.autoresponder",
    "cogs.buttons",
    "cogs.messaging",
    "cogs.queue",
    "cogs.sticky",
    "cogs.partnership",
    "cogs.tip",
    "cogs.ban",
    "cogs.kick",
    "cogs.ping",
    "cogs.deliver",
    "cogs.decor",
    "cogs.embed",

]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s: %(message)s",
)
log = logging.getLogger("bot")


class Bot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.members = True          # welcome messages, auto-roles, /dmrole
        intents.message_content = True  # auto responders, ticket transcripts
        super().__init__(command_prefix=commands.when_mentioned, intents=intents,
                         allowed_mentions=mentions.CHANNEL)
        self.db = Database(DB_PATH)
        self.sticky_refresh_locks = {}
        self._sticky_pending = {}
        self._sticky_tasks = {}
        self._web_runner = None

    async def setup_hook(self) -> None:
        await self.db.connect()
        for cog in COGS:
            await self.load_extension(cog)
            log.info("Loaded %s", cog)

        self.add_view(MonitorFormView())
        if os.getenv("ENABLE_LEDGER") == "1":
            from dashboard.hosted import start_dashboard
            self._web_runner = await start_dashboard(DB_PATH)
        elif os.getenv("PORT") and os.getenv("ENABLE_HEALTH") == "1":
            from keepalive import start_keepalive
            self._web_runner = await start_keepalive()
        if DEV_GUILD_ID:
            guild = discord.Object(id=int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            try:
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %d commands to dev guild %s", len(synced), DEV_GUILD_ID)
            except discord.Forbidden:
                log.error(
                    "Couldn't add slash commands to server %s (Missing Access). Check that DEV_GUILD_ID is "
                    "the right server ID and that the bot was invited with BOTH the 'bot' and "
                    "'applications.commands' scopes. The bot will keep running without slash commands there.",
                    DEV_GUILD_ID,
                )
        else:
            synced = await self.tree.sync()
            log.info("Synced %d global commands (can take up to an hour to appear)", len(synced))

    async def on_ready(self) -> None:
        log.info("Logged in as %s (ID %s) in %d server(s)", self.user, self.user.id, len(self.guilds))

        try:
            name = os.getenv("ACTIVITY_NAME", "Chim")
            kind = os.getenv("BOT_ACTIVITY", "PLAYING").upper()

            types = {
                "PLAYING": discord.ActivityType.playing,
                "WATCHING": discord.ActivityType.watching,
                "LISTENING": discord.ActivityType.listening,
                "COMPETING": discord.ActivityType.competing,
                "STREAMING": discord.ActivityType.streaming,
            }

            activity_type = types.get(kind, discord.ActivityType.playing)

            await self.change_presence(
                activity=discord.Activity(type=activity_type, name=name),
                status=discord.Status.dnd,
            )
            log.info("✅ Presence set: %s %s | status=dnd", kind, name)
        except Exception:
            log.exception("❌ Failed to set presence")

    async def close(self) -> None:
        tasks = list(self._sticky_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._web_runner:
            await self._web_runner.cleanup()
        await self.db.close()
        await super().close()


    async def on_app_command_completion(self, interaction, command):
        # A deferred slash response may finish as an edit. Its interaction ID
        # lets us skip the fallback if a newer sticky already covers it.
        if command.qualified_name.split()[0] != "sticky" and command.qualified_name != "Check receipt":
            self.schedule_sticky_refresh(interaction.channel, after_id=interaction.id)

    # ---------- sticky ----------
    def sticky_lock(self, channel_id):
        return self.sticky_refresh_locks.setdefault(channel_id, asyncio.Lock())

    def schedule_sticky_refresh(self, channel, *, after_id=None):
        if channel is None or not hasattr(channel, "send") or self.is_closed():
            return
        cid = channel.id
        if not sticky_for_refresh(cid, after_id):
            return
        # None represents an explicit refresh after an edit. Otherwise only
        # the newest message in a burst needs a sticky below it.
        previous = self._sticky_pending.get(cid, 0)
        if previous is not None:
            self._sticky_pending[cid] = max(previous, after_id) if after_id is not None else None
        if cid not in self._sticky_tasks:
            self._sticky_tasks[cid] = asyncio.create_task(self._sticky_worker(channel))

    async def _sticky_worker(self, channel):
        cid = channel.id
        try:
            while cid in self._sticky_pending:
                await asyncio.sleep(0.5)
                after_id = self._sticky_pending.pop(cid)
                await self.refresh_sticky(channel, after_id=after_id)
        except Exception:
            log.exception("Sticky worker failed in channel %s", cid)
        finally:
            self._sticky_tasks.pop(cid, None)
            self._sticky_pending.pop(cid, None)

    async def refresh_sticky(self, channel, *, after_id=None):
        if channel is None or not hasattr(channel, "send"):
            return

        async with self.sticky_lock(channel.id):
            from cogs.sticky import delete_old_sticky, post_sticky
            # A gateway event can arrive before channel.send returns. Check
            # the saved ID again with the same lock as set, copy and remove.
            sticky = sticky_for_refresh(channel.id, after_id)
            if not sticky:
                return

            try:
                new = await post_sticky(channel, sticky, self.db)
                latest = load_sticky_data()
                if latest.get(str(channel.id)) != sticky:
                    await new.delete()
                    return
                latest[str(channel.id)]["messageId"] = str(new.id)
                save_sticky_data(latest)
                await delete_old_sticky(channel, sticky.get("messageId"))
            except Exception:
                log.exception("Sticky refresh failed in channel %s", channel.id)

    # ---------- messages ----------
    async def on_message(self, message: discord.Message):
        if message.guild is None or getattr(getattr(message, "flags", None), "ephemeral", False):
            return
        # Public MESSAGE_CREATE events cover all senders and payloads,
        # including webhooks, files, stickers and Chim's own component cards.
        own_sticky = (
            self.user and message.author.id == self.user.id
            and str(getattr(message, "nonce", "")).startswith(STICKY_NONCE)
        )
        if not own_sticky:
            self.schedule_sticky_refresh(message.channel, after_id=message.id)

        if message.author.bot:
            return
        try:
            reply = math_reply(message.content)
            if reply is not None:
                sent = await message.reply(reply)
                self.schedule_sticky_refresh(message.channel, after_id=sent.id)
        except Exception:
            log.exception("❌ on_message handler crashed")



bot = Bot()


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    if isinstance(error, cards.CardError):
        msg = str(error)
    elif isinstance(error, discord.app_commands.MissingPermissions):
        msg = "You don't have permission to use this command."
    elif isinstance(error, discord.app_commands.CheckFailure):
        msg = str(error) or "You can't use this command here."
    else:
        log.exception("Command error", exc_info=error)
        msg = "Something went wrong running that command."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and fill it in.")
    bot.run(TOKEN, log_handler=None)
