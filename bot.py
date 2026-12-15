"""Entry point for the Discord bot."""
import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from db import Database

from pathlib import Path
import asyncio
import math
import time
import re
from sticky_data import load_sticky_data, save_sticky_data
from monitoring import MonitorFormView
from utils.shop import js_num

load_dotenv(Path(__file__).with_name(".env"))
MATH_RE = re.compile(
    r"^(?:amaya|chim)\s+(-?\d+(?:\.\d+)?)\s*([+\-*/])\s*(-?\d+(?:\.\d+)?)$",
    re.IGNORECASE | re.ASCII,
)

TOKEN = os.getenv("DISCORD_TOKEN")
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID")  # optional: instant command sync to one server
DB_PATH = os.getenv("DATABASE_PATH", "bot.db")

COGS = [
    "cogs.tickets",
    "cogs.welcome",
    "cogs.roles",
    "cogs.autoresponder",
    "cogs.buttons",
    "cogs.messaging",
    "cogs.queue",
    "cogs.sticky",
    "cogs.autoresponse",
    "cogs.partnership",
    "cogs.tip",
    "cogs.ban",
    "cogs.kick",
    "cogs.ping",
    "cogs.deliver",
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
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.db = Database(DB_PATH)
        self.sticky_refresh_locks = {}
        self.sticky_cooldowns = {}
        self._sticky_tasks = set()
        self._web_runner = None

    async def setup_hook(self) -> None:
        await self.db.connect()
        for cog in COGS:
            await self.load_extension(cog)
            log.info("Loaded %s", cog)

        self.add_view(MonitorFormView())
        if os.getenv("PORT") and os.getenv("ENABLE_HEALTH") == "1":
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
        for task in list(self._sticky_tasks):
            task.cancel()
        if self._sticky_tasks:
            await asyncio.gather(*self._sticky_tasks, return_exceptions=True)
        if self._web_runner:
            await self._web_runner.cleanup()
        await self.db.close()
        await super().close()


    async def on_app_command_completion(self, interaction, command):
        # Refresh sticky after any slash command except /sticky itself.
        if command.qualified_name.split()[0] != "sticky":
            self.schedule_sticky_refresh(interaction.channel)

    # ---------- sticky ----------
    def schedule_sticky_refresh(self, channel, delay: float = 1.0, *, force: bool = False):
        async def _later():
            await asyncio.sleep(delay)
            await self.refresh_sticky(channel, force=force)

        task = asyncio.create_task(_later())
        self._sticky_tasks.add(task)
        task.add_done_callback(self._sticky_tasks.discard)

    async def refresh_sticky(self, channel, *, force: bool = False):
        if (
            channel is None
            or not getattr(channel, "id", None)
            or not hasattr(channel, "send")
        ):
            return

        lock = self.sticky_refresh_locks.setdefault(channel.id, asyncio.Lock())
        async with lock:
            from cogs.sticky import post_sticky
            data = load_sticky_data()
            sticky = data.get(str(channel.id))
            if not sticky:
                return

            now = time.time()
            if not force and now - self.sticky_cooldowns.get(channel.id, 0) < 3:
                return
            self.sticky_cooldowns[channel.id] = now

            try:
                from cogs.sticky import delete_old_sticky
                new = await post_sticky(channel, sticky)
                latest = load_sticky_data()
                if latest.get(str(channel.id)) != sticky:
                    await new.delete()
                    return
                latest[str(channel.id)]["messageId"] = str(new.id)
                save_sticky_data(latest)
                await delete_old_sticky(channel, sticky.get("messageId"))
            except Exception:
                log.exception("❌ Sticky refresh error")
    # ---------- messages ----------
    async def on_message(self, message: discord.Message):
        try:
            if message.author.bot or message.guild is None:
                return

            content = message.content

            # ===== MATH FEATURE =====
            match = MATH_RE.match(content.strip())
            if match:
                a = float(match.group(1))
                operator = match.group(2)
                b = float(match.group(3))

                if operator == "+":
                    result = a + b
                elif operator == "-":
                    result = a - b
                elif operator == "*":
                    result = a * b
                else:
                    if b == 0:
                        await message.reply("❌ Can't divide by zero.")
                        return
                    result = a / b

                # Trim floating point noise (JS Math.round semantics: half rounds up).
                if math.isfinite(result):
                    result = math.floor(result * 10000 + 0.5) / 10000

                await message.reply(
                    f" **{js_num(a)} {operator} {js_num(b)} = "
                    f"{js_num(result)}**"
                )
                self.schedule_sticky_refresh(message.channel)
                return

            # ===== STICKY FEATURE =====
            await self.refresh_sticky(message.channel)

        except Exception:
            log.exception("❌ on_message handler crashed")



bot = Bot()


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    if isinstance(error, discord.app_commands.MissingPermissions):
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
