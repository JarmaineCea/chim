"""Shared logic for messages that carry admin-made buttons.

Every button's custom_id is `panel:<button_id>`, so buttons keep working after a
restart: discord.py's DynamicItem matches the id and we look the button up in the DB.
"""
from __future__ import annotations

import re

import discord
from utils.spacing import spaced
from utils import cards

STYLES = {
    "primary": discord.ButtonStyle.primary,      # blurple
    "secondary": discord.ButtonStyle.secondary,  # grey
    "success": discord.ButtonStyle.success,      # green
    "danger": discord.ButtonStyle.danger,        # red
}
STYLE_CHOICES = [discord.app_commands.Choice(name=n.title(), value=n) for n in STYLES]
MAX_BUTTONS = 25


class PanelButton(discord.ui.DynamicItem[discord.ui.Button], template=r"panel:(?P<id>\d+)"):
    def __init__(self, button_id: int, label: str = "Button", emoji: str | None = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.primary) -> None:
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style,
                                           custom_id=f"panel:{button_id}"))
        self.button_id = button_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        db = interaction.client.db
        row = await db.fetchone("SELECT * FROM panel_buttons WHERE id = ?", (self.button_id,))
        if not row:
            return await interaction.response.send_message("This button no longer does anything.", ephemeral=True)
        if row["role_id"]:
            await handle_role_button(interaction, row)
        else:
            await handle_responder_button(interaction, row)


async def handle_role_button(interaction: discord.Interaction, row) -> None:
    role = interaction.guild.get_role(row["role_id"])
    member = interaction.user
    if role is None:
        return await interaction.response.send_message("That role no longer exists.", ephemeral=True)
    try:
        if role in member.roles:
            await member.remove_roles(role, reason="Role button")
            msg = f"Removed {role.mention}."
        else:
            await member.add_roles(role, reason="Role button")
            msg = f"Gave you {role.mention}."
    except discord.Forbidden:
        msg = "I can't manage that role — an admin needs to move my role above it."
    await interaction.response.send_message(msg, ephemeral=True)


async def handle_responder_button(interaction: discord.Interaction, row) -> None:
    view = discord.utils.MISSING
    if row["redirect_channel_id"]:
        channel = interaction.guild.get_channel(row["redirect_channel_id"])
        if channel:
            view = discord.ui.View()
            view.add_item(discord.ui.Button(label=f"Go to #{channel.name}", url=channel.jump_url, emoji="➡️"))
    try:
        card = await cards.resolve(interaction.client.db, interaction.guild, interaction.user,
                                   row["response"], buttons=None if view is discord.utils.MISSING else view)
    except cards.CardError:
        return await interaction.response.send_message("This card is unavailable.", ephemeral=True)
    if card:
        return await interaction.response.send_message(**card, ephemeral=True)
    await interaction.response.send_message(spaced(row["response"]), view=view, ephemeral=True)


async def build_view(db, message_id: int) -> discord.ui.View:
    rows = await db.fetchall("SELECT * FROM panel_buttons WHERE message_id = ? ORDER BY id", (message_id,))
    view = discord.ui.View(timeout=None)
    for r in rows:
        view.add_item(PanelButton(r["id"], r["label"], r["emoji"], STYLES.get(r["style"], discord.ButtonStyle.primary)))
    return view


async def fetch_panel(interaction: discord.Interaction, message_id: str, kind: str):
    """Return (panel_row, message) or send an error and return (None, None)."""
    if not message_id.isdigit():
        await interaction.response.send_message("That's not a valid message ID.", ephemeral=True)
        return None, None
    panel = await interaction.client.db.fetchone(
        "SELECT * FROM panels WHERE message_id = ? AND guild_id = ? AND kind = ?",
        (int(message_id), interaction.guild_id, kind))
    if not panel:
        await interaction.response.send_message(
            f"No {kind} panel with that message ID. Create one first.", ephemeral=True)
        return None, None
    channel = interaction.guild.get_channel(panel["channel_id"])
    try:
        message = await channel.fetch_message(panel["message_id"])
    except (AttributeError, discord.HTTPException):
        await interaction.response.send_message("I couldn't find that panel message anymore.", ephemeral=True)
        return None, None
    return panel, message


async def refresh(db, message: discord.Message) -> None:
    await cards.refresh_panel(message, await build_view(db, message.id))


async def panel_autocomplete(interaction: discord.Interaction, current: str, kind: str):
    rows = await interaction.client.db.fetchall(
        "SELECT message_id, channel_id FROM panels WHERE guild_id = ? AND kind = ? ORDER BY message_id DESC",
        (interaction.guild_id, kind))
    out = []
    for r in rows:
        ch = interaction.guild.get_channel(r["channel_id"])
        name = f"#{ch.name if ch else 'deleted'} – {r['message_id']}"
        if current in name:
            out.append(discord.app_commands.Choice(name=name, value=str(r["message_id"])))
    return out[:25]


async def button_autocomplete(interaction: discord.Interaction, current: str):
    panel_id = getattr(interaction.namespace, "panel", None)
    if not panel_id or not str(panel_id).isdigit():
        return []
    rows = await interaction.client.db.fetchall(
        "SELECT id, label FROM panel_buttons WHERE message_id = ?", (int(panel_id),))
    return [discord.app_commands.Choice(name=r["label"], value=str(r["id"]))
            for r in rows if current.lower() in r["label"].lower()][:25]
