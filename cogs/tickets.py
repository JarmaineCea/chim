"""Ticket system with claim/close buttons and HTML transcripts."""
from __future__ import annotations

import asyncio

import discord
from discord import app_commands
from discord.ext import commands

from utils.transcript import build_transcript


def is_staff(member: discord.Member, staff_role_id: int | None) -> bool:
    if member.guild_permissions.manage_channels:
        return True
    return staff_role_id is not None and any(r.id == staff_role_id for r in member.roles)


class OpenTicketView(discord.ui.View):
    """Persistent view on the ticket panel."""

    def __init__(self, cog: "Tickets") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Open Ticket", emoji="🎫", style=discord.ButtonStyle.primary,
                       custom_id="ticket:open")
    async def open_ticket(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.cog.open_ticket(interaction)


class TicketControlsView(discord.ui.View):
    """Persistent view inside each ticket channel."""

    def __init__(self, cog: "Tickets") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Claim", emoji="🙋", style=discord.ButtonStyle.success,
                       custom_id="ticket:claim")
    async def claim(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.cog.claim_ticket(interaction)

    @discord.ui.button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger,
                       custom_id="ticket:close")
    async def close(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_message(
            "Are you sure you want to close this ticket?",
            view=ConfirmCloseView(self.cog), ephemeral=True,
        )


class ConfirmCloseView(discord.ui.View):
    def __init__(self, cog: "Tickets") -> None:
        super().__init__(timeout=60)
        self.cog = cog

    @discord.ui.button(label="Yes, close it", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.cog.close_ticket(interaction)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled.", view=None)


@app_commands.guild_only()
class Tickets(commands.GroupCog, group_name="ticket", group_description="Ticket system"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db
        self._lock = asyncio.Lock()

    async def cog_load(self) -> None:
        self.bot.add_view(OpenTicketView(self))
        self.bot.add_view(TicketControlsView(self))

    # ---------- helpers ----------
    async def get_config(self, guild_id: int):
        return await self.db.fetchone("SELECT * FROM ticket_config WHERE guild_id = ?", (guild_id,))

    async def get_ticket(self, channel_id: int):
        return await self.db.fetchone(
            "SELECT * FROM tickets WHERE channel_id = ? AND closed = 0", (channel_id,)
        )

    # ---------- actions ----------
    async def open_ticket(self, interaction: discord.Interaction) -> None:
        guild, user = interaction.guild, interaction.user
        config = await self.get_config(guild.id)
        if not config:
            return await interaction.response.send_message(
                "Tickets aren't set up yet. Ask an admin to run `/ticket setup`.", ephemeral=True)

        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self._lock:  # stops double-clicks creating two tickets
            existing = await self.db.fetchone(
                "SELECT channel_id FROM tickets WHERE guild_id = ? AND owner_id = ? AND closed = 0",
                (guild.id, user.id),
            )
            if existing and guild.get_channel(existing["channel_id"]):
                return await interaction.followup.send(
                    f"You already have an open ticket: <#{existing['channel_id']}>", ephemeral=True)

            await self.db.execute(
                "UPDATE ticket_config SET counter = counter + 1 WHERE guild_id = ?", (guild.id,))
            number = (await self.get_config(guild.id))["counter"]

            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                user: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                  attach_files=True, read_message_history=True),
                guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                      manage_channels=True, read_message_history=True),
            }
            staff_role = guild.get_role(config["staff_role_id"]) if config["staff_role_id"] else None
            if staff_role:
                overwrites[staff_role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, attach_files=True, read_message_history=True)

            category = guild.get_channel(config["category_id"]) if config["category_id"] else None
            try:
                channel = await guild.create_text_channel(
                    name=f"ticket-{number:04d}",
                    category=category if isinstance(category, discord.CategoryChannel) else None,
                    overwrites=overwrites,
                    topic=f"Ticket for {user} ({user.id})",
                    reason=f"Ticket opened by {user}",
                )
            except discord.Forbidden:
                return await interaction.followup.send(
                    "I don't have permission to create channels. Ask an admin to check my role.",
                    ephemeral=True)

            await self.db.execute(
                "INSERT INTO tickets (channel_id, guild_id, owner_id, number) VALUES (?, ?, ?, ?)",
                (channel.id, guild.id, user.id, number),
            )

        embed = discord.Embed(
            title=f"Ticket #{number:04d}",
            description=f"Hi {user.mention}! Describe your issue and a staff member will be with you soon.",
            colour=discord.Colour.blurple(),
        )
        ping = f"{user.mention} {staff_role.mention}" if staff_role else user.mention
        await channel.send(content=ping, embed=embed, view=TicketControlsView(self),
                           allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        await interaction.followup.send(f"Your ticket has been created: {channel.mention}", ephemeral=True)

    async def claim_ticket(self, interaction: discord.Interaction) -> None:
        ticket = await self.get_ticket(interaction.channel_id)
        config = await self.get_config(interaction.guild_id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open ticket.", ephemeral=True)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            return await interaction.response.send_message("Only staff can claim tickets.", ephemeral=True)
        if ticket["claimed_by"]:
            return await interaction.response.send_message(
                f"Already claimed by <@{ticket['claimed_by']}>.", ephemeral=True)
        await self.db.execute("UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
                              (interaction.user.id, interaction.channel_id))
        await interaction.response.send_message(
            embed=discord.Embed(description=f"🙋 {interaction.user.mention} has claimed this ticket.",
                                colour=discord.Colour.green()))

    async def close_ticket(self, interaction: discord.Interaction) -> None:
        channel = interaction.channel
        ticket = await self.get_ticket(channel.id)
        config = await self.get_config(interaction.guild_id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open ticket.", ephemeral=True)
        staff_id = config["staff_role_id"] if config else None
        if interaction.user.id != ticket["owner_id"] and not is_staff(interaction.user, staff_id):
            return await interaction.response.send_message(
                "Only the ticket owner or staff can close this.", ephemeral=True)

        if interaction.response.is_done():
            await interaction.followup.send("Closing ticket and saving transcript…")
        else:
            await interaction.response.send_message("Closing ticket and saving transcript…")
        await self.db.execute("UPDATE tickets SET closed = 1 WHERE channel_id = ?", (channel.id,))

        guild = interaction.guild
        opener = guild.get_member(ticket["owner_id"]) or await self.bot.fetch_user(ticket["owner_id"])
        summary = discord.Embed(title=f"Ticket #{ticket['number']:04d} closed", colour=discord.Colour.red())
        summary.add_field(name="Opened by", value=f"<@{ticket['owner_id']}>")
        summary.add_field(name="Closed by", value=interaction.user.mention)
        summary.add_field(name="Claimed by",
                          value=f"<@{ticket['claimed_by']}>" if ticket["claimed_by"] else "Nobody")

        # Log channel copy
        log_channel = guild.get_channel(config["log_channel_id"]) if config and config["log_channel_id"] else None
        if log_channel:
            file = await build_transcript(channel, opener=opener, closed_by=interaction.user)
            try:
                await log_channel.send(embed=summary, file=file)
            except discord.HTTPException:
                pass

        # DM copy for the opener
        if opener:
            file = await build_transcript(channel, opener=opener, closed_by=interaction.user)
            try:
                await opener.send(content=f"Your ticket in **{guild.name}** was closed. Here's the transcript:",
                                  embed=summary, file=file)
            except (discord.Forbidden, discord.HTTPException):
                pass  # DMs closed

        await asyncio.sleep(5)
        try:
            await channel.delete(reason=f"Ticket closed by {interaction.user}")
        except discord.HTTPException:
            pass

    # ---------- slash commands ----------
    @app_commands.command(name="setup", description="Post a ticket panel and set ticket options")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(
        channel="Where to post the 'Open Ticket' panel",
        staff_role="Role that can see and manage tickets",
        log_channel="Where transcripts get posted",
        category="Category new ticket channels go in (optional)",
        title="Panel title", description="Panel text",
    )
    async def setup(self, interaction: discord.Interaction, channel: discord.TextChannel,
                    staff_role: discord.Role, log_channel: discord.TextChannel,
                    category: discord.CategoryChannel | None = None,
                    title: str = "Support Tickets",
                    description: str = "Need help? Click the button below to open a private ticket."):
        await self.db.execute(
            """INSERT INTO ticket_config (guild_id, category_id, staff_role_id, log_channel_id)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET category_id = excluded.category_id,
                 staff_role_id = excluded.staff_role_id, log_channel_id = excluded.log_channel_id""",
            (interaction.guild_id, category.id if category else None, staff_role.id, log_channel.id),
        )
        embed = discord.Embed(title=title, description=description, colour=discord.Colour.blurple())
        await channel.send(embed=embed, view=OpenTicketView(self))
        await interaction.response.send_message(f"Ticket panel posted in {channel.mention}.", ephemeral=True)

    @app_commands.command(name="close", description="Close the current ticket")
    async def close_cmd(self, interaction: discord.Interaction):
        await self.close_ticket(interaction)

    @app_commands.command(name="add", description="Add a member to this ticket")
    async def add(self, interaction: discord.Interaction, member: discord.Member):
        if not await self._staff_in_ticket(interaction):
            return
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True,
                                                  attach_files=True, read_message_history=True)
        await interaction.response.send_message(f"Added {member.mention} to the ticket.")

    @app_commands.command(name="remove", description="Remove a member from this ticket")
    async def remove(self, interaction: discord.Interaction, member: discord.Member):
        if not await self._staff_in_ticket(interaction):
            return
        await interaction.channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"Removed {member.mention} from the ticket.")

    async def _staff_in_ticket(self, interaction: discord.Interaction) -> bool:
        ticket = await self.get_ticket(interaction.channel_id)
        if not ticket:
            await interaction.response.send_message("Use this inside an open ticket.", ephemeral=True)
            return False
        config = await self.get_config(interaction.guild_id)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            await interaction.response.send_message("Only staff can do that.", ephemeral=True)
            return False
        return True


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Tickets(bot))
