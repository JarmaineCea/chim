"""Welcome messages, welcome DMs and auto-roles on join."""
from __future__ import annotations

import logging

import discord
from utils import mentions
from utils.spacing import spaced
from utils import cards
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("welcome")

PLACEHOLDER_HELP = "Use {embed:name} or text with {mention} {user} {server} {count}"


def render(template: str, member: discord.Member) -> str:
    return (template
            .replace("{mention}", member.mention)
            .replace("{user}", discord.utils.escape_mentions(member.display_name))
            .replace("{server}", discord.utils.escape_mentions(member.guild.name))
            .replace("{count}", str(member.guild.member_count)))


class Welcome(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db

    welcome = app_commands.Group(name="welcome", description="Welcome messages", guild_only=True,
                                 default_permissions=discord.Permissions(manage_guild=True))
    autorole = app_commands.Group(name="autorole", description="Roles given automatically on join",
                                  guild_only=True, default_permissions=discord.Permissions(manage_roles=True))

    # ---------- events ----------
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        await self.give_auto_roles(member)
        await self.send_welcome(member)

    async def give_auto_roles(self, member: discord.Member) -> None:
        rows = await self.db.fetchall("SELECT role_id FROM auto_roles WHERE guild_id = ?", (member.guild.id,))
        roles = [r for row in rows if (r := member.guild.get_role(row["role_id"]))]
        if roles:
            try:
                await member.add_roles(*roles, reason="Auto-role on join")
            except discord.HTTPException as e:
                log.warning("Couldn't give auto-roles in %s: %s", member.guild, e)

    async def send_welcome(self, member: discord.Member) -> None:
        cfg = await self.db.fetchone("SELECT * FROM welcome_config WHERE guild_id = ?", (member.guild.id,))
        if not cfg or not cfg["enabled"]:
            return
        channel = member.guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else None
        if channel and cfg["message"]:
            embed = discord.Embed(description=spaced(render(cfg["message"], member), 4096), colour=discord.Colour.blurple())
            embed.set_author(name=f"Welcome to {discord.utils.escape_mentions(member.guild.name)}!", icon_url=member.guild.icon.url if member.guild.icon else None)
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text=f"Member #{member.guild.member_count}")
            try:
                card = await cards.resolve(self.db, member.guild, member, cfg["message"],
                                           transform=lambda text: render(text, member))
                if card:
                    await channel.send(**mentions.public_post(**card))
                else:
                    await channel.send(**mentions.public_post(content=member.mention, embed=embed))
            except (discord.HTTPException, cards.CardError) as e:
                log.warning("Couldn't send welcome in %s: %s", member.guild, e)
        if cfg["dm_message"]:
            try:
                card = await cards.resolve(self.db, member.guild, member, cfg["dm_message"],
                                           transform=lambda text: render(text, member))
                if card:
                    await member.send(**card)
                else:
                    await member.send(spaced(render(cfg["dm_message"], member)))
            except cards.CardError as exc:
                log.warning("Welcome DM skipped: %s", exc)
            except discord.HTTPException:
                pass  # DMs closed

    # ---------- /welcome ----------
    @welcome.command(name="set", description="Set the welcome channel and message")
    @app_commands.describe(channel="Where to post welcomes", message=PLACEHOLDER_HELP)
    async def welcome_set(self, interaction: discord.Interaction, channel: discord.TextChannel,
                          message: str = "Hey {mention}, welcome to **{server}**! You're member #{count}."):
        await cards.resolve(self.db, interaction.guild, interaction.user, message)
        await self.db.execute(
            """INSERT INTO welcome_config (guild_id, channel_id, message, enabled) VALUES (?, ?, ?, 1)
               ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id,
                 message = excluded.message, enabled = 1""",
            (interaction.guild_id, channel.id, message.replace("\\n", "\n")),
        )
        await interaction.response.send_message(f"Welcome messages will go to {channel.mention}.", ephemeral=True)

    @welcome.command(name="dm", description="Set a DM sent to new members (leave empty to turn off)")
    @app_commands.describe(message=PLACEHOLDER_HELP)
    async def welcome_dm(self, interaction: discord.Interaction, message: str | None = None):
        await cards.resolve(self.db, interaction.guild, interaction.user, message)
        await self.db.execute(
            """INSERT INTO welcome_config (guild_id, dm_message) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET dm_message = excluded.dm_message""",
            (interaction.guild_id, message.replace("\\n", "\n") if message else None),
        )
        await interaction.response.send_message(
            "Welcome DM set." if message else "Welcome DM turned off.", ephemeral=True)

    @welcome.command(name="disable", description="Turn welcome messages off")
    async def welcome_disable(self, interaction: discord.Interaction):
        await self.db.execute("UPDATE welcome_config SET enabled = 0 WHERE guild_id = ?", (interaction.guild_id,))
        await interaction.response.send_message("Welcome messages disabled.", ephemeral=True)

    @welcome.command(name="test", description="Preview the welcome message using yourself")
    async def welcome_test(self, interaction: discord.Interaction):
        cfg = await self.db.fetchone("SELECT * FROM welcome_config WHERE guild_id = ?", (interaction.guild_id,))
        if not cfg or not cfg["enabled"]:
            return await interaction.response.send_message("Welcome messages aren't set up.", ephemeral=True)
        await interaction.response.send_message("Sending a test welcome…", ephemeral=True)
        await self.send_welcome(interaction.user)

    # ---------- /autorole ----------
    @autorole.command(name="add", description="Give this role to everyone who joins")
    async def autorole_add(self, interaction: discord.Interaction, role: discord.Role):
        if role >= interaction.guild.me.top_role or role.managed:
            return await interaction.response.send_message(
                "I can't give that role — move my role above it in Server Settings → Roles.", ephemeral=True)
        await self.db.execute("INSERT OR IGNORE INTO auto_roles (guild_id, role_id) VALUES (?, ?)",
                              (interaction.guild_id, role.id))
        await interaction.response.send_message(f"New members will get {role.mention}.", ephemeral=True)

    @autorole.command(name="remove", description="Stop giving this role on join")
    async def autorole_remove(self, interaction: discord.Interaction, role: discord.Role):
        await self.db.execute("DELETE FROM auto_roles WHERE guild_id = ? AND role_id = ?",
                              (interaction.guild_id, role.id))
        await interaction.response.send_message(f"Removed {role.mention} from auto-roles.", ephemeral=True)

    @autorole.command(name="list", description="Show auto-roles")
    async def autorole_list(self, interaction: discord.Interaction):
        rows = await self.db.fetchall("SELECT role_id FROM auto_roles WHERE guild_id = ?", (interaction.guild_id,))
        text = "\n".join(f"• <@&{r['role_id']}>" for r in rows) or "No auto-roles set."
        await interaction.response.send_message(text, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Welcome(bot))
