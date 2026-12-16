"""Send messages to channels and deliver messages through DMs."""
from __future__ import annotations

import asyncio

import discord
from utils import mentions
from utils.spacing import spaced
from utils import cards
from discord import app_commands
from discord.ext import commands


def parse_colour(value: str | None) -> discord.Colour:
    if not value:
        return discord.Colour.blurple()
    try:
        return discord.Colour.from_str(value if value.startswith("#") else f"#{value}")
    except ValueError:
        return discord.Colour.blurple()


def make_embed(message: str, title: str | None, colour: str | None, guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(title=spaced(title, 256), description=spaced(message, 4096), colour=parse_colour(colour))
    embed.set_footer(text=discord.utils.escape_mentions(guild.name), icon_url=guild.icon.url if guild.icon else None)
    return embed


class Messaging(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._dmrole_running: set[int] = set()

    @app_commands.command(name="send", description="Send a message to a channel as the bot")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(channel="Where to send it", message="Text to send (use \\n for new lines)",
                           embed="Send as an embed?", title="Embed title (embed only)",
                           colour="Embed colour as hex, e.g. #ff0000 (embed only)")
    async def send(self, interaction: discord.Interaction, message: str, channel: discord.TextChannel | None = None,
                   embed: bool = False, title: str | None = None, colour: str | None = None):
        channel = channel or interaction.channel
        text = message.replace("\\n", "\n")
        try:
            card = await cards.resolve(self.bot.db, interaction.guild, interaction.user, text)
            if card:
                perms = channel.permissions_for(interaction.user)
                if not (perms.view_channel and perms.manage_messages and perms.send_messages):
                    return await interaction.response.send_message("Check your destination permissions.", ephemeral=True)
                await channel.send(**mentions.public_post(**card))
            elif embed:
                await channel.send(**mentions.public_post(embed=make_embed(text, title, colour, interaction.guild)))
            else:
                await channel.send(spaced(text), allowed_mentions=mentions.CHANNEL)
        except discord.Forbidden:
            return await interaction.response.send_message(f"I can't send messages in {channel.mention}.", ephemeral=True)
        await interaction.response.send_message(f"Sent to {channel.mention}.", ephemeral=True)

    @app_commands.command(name="dm", description="Send a DM to a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(member="Who to DM", message="Text to send (use \\n for new lines)",
                           embed="Send as an embed?", title="Embed title (embed only)")
    async def dm(self, interaction: discord.Interaction, member: discord.Member, message: str,
                 embed: bool = True, title: str | None = None):
        text = message.replace("\\n", "\n")
        try:
            card = await cards.resolve(self.bot.db, interaction.guild, member, text)
            if card:
                await member.send(**card)
            elif embed:
                await member.send(embed=make_embed(text, title or f"Message from {interaction.guild.name}",
                                                   None, interaction.guild))
            else:
                await member.send(spaced(text))
        except discord.Forbidden:
            return await interaction.response.send_message(
                f"I couldn't DM {member.mention} — they probably have DMs turned off.", ephemeral=True)
        await interaction.response.send_message(f"DM sent to {member.mention}.", ephemeral=True)

    @app_commands.command(name="dmrole", description="DM every member who has a role")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(role="Members with this role get the DM", message="Text to send (use \\n for new lines)",
                           title="Embed title")
    async def dmrole(self, interaction: discord.Interaction, role: discord.Role, message: str,
                     title: str | None = None):
        if interaction.guild_id in self._dmrole_running:
            return await interaction.response.send_message("A /dmrole is already running here.", ephemeral=True)
        members = [m for m in role.members if not m.bot]
        if not members:
            return await interaction.response.send_message("Nobody (non-bot) has that role.", ephemeral=True)

        text = message.replace("\\n", "\n")
        await cards.resolve(self.bot.db, interaction.guild, members[0], text)
        await interaction.response.send_message(
            f"Sending to {len(members)} member(s). This takes about {len(members) * 1.5:.0f}s…", ephemeral=True)
        embed = make_embed(message.replace("\\n", "\n"), title or f"Message from {interaction.guild.name}",
                           None, interaction.guild)
        sent = failed = 0
        self._dmrole_running.add(interaction.guild_id)
        try:
            for m in members:
                try:
                    card = await cards.resolve(self.bot.db, interaction.guild, m, text)
                    if card:
                        await m.send(**card)
                    else:
                        await m.send(embed=embed)
                    sent += 1
                except discord.HTTPException:
                    failed += 1
                await asyncio.sleep(1.5)  # stay well under Discord's rate limits
        finally:
            self._dmrole_running.discard(interaction.guild_id)
        await interaction.followup.send(f"Done. Sent: {sent}, couldn't deliver: {failed}.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Messaging(bot))
