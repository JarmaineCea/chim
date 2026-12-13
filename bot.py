"""Entry point for the Discord bot."""
import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from db import Database

load_dotenv()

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

    async def setup_hook(self) -> None:
        await self.db.connect()
        for cog in COGS:
            await self.load_extension(cog)
            log.info("Loaded %s", cog)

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

    async def close(self) -> None:
        await self.db.close()
        await super().close()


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
