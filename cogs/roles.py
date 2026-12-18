"""Button role panels: members click a button to toggle a role."""
from __future__ import annotations

from typing import Literal

import discord
from utils import mentions
from utils.spacing import spaced
from utils import cards
from discord import app_commands
from discord.ext import commands

from utils import panels


@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
class Roles(commands.GroupCog, group_name="rolepanel", group_description="Button role panels"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(panels.PanelButton)

    async def _panel_ac(self, interaction: discord.Interaction, current: str):
        return await panels.panel_autocomplete(interaction, current, "role")

    @app_commands.command(name="create", description="Post a new role panel message")
    @app_commands.rename(panel_type="type")
    @app_commands.describe(panel_type="Embed (default) or Plain text",
                           title="Optional heading, shown as the first line in Plain mode",
                           description="Panel message. Use \\n for a new line.")
    async def create(self, interaction: discord.Interaction, channel: discord.TextChannel,
                     panel_type: Literal["Embed", "Plain"] = "Embed",
                     title: str | None = None,
                     description: str = "Click a button to get or remove a role."):
        body = description.replace("\\n", "\n")
        if panel_type == "Plain":
            content = spaced(f"{title}\n{body}" if title else body)
            if cards.TAG.search(content):
                return await interaction.response.send_message(
                    "Choose Embed to use a saved embed, or enter plain text.", ephemeral=True)
            if not content.replace("\u200b", "").strip() or len(content.encode("utf-16-le")) > 4000:
                return await interaction.response.send_message(
                    "Enter 1 to 2,000 characters including the title.", ephemeral=True)
            payload = {"content": content, "suppress_embeds": True}
        else:
            card = await cards.resolve(self.db, interaction.guild, interaction.user, body)
            payload = card or {"embed": discord.Embed(
                title=spaced(title or "Pick your roles", 256), description=spaced(body, 4096),
                colour=discord.Colour.blurple())}
        msg = await channel.send(**mentions.public_post(**payload))
        await self.db.execute("INSERT INTO panels (message_id, channel_id, guild_id, kind) VALUES (?, ?, ?, 'role')",
                              (msg.id, channel.id, interaction.guild_id))
        await interaction.response.send_message(
            f"Role panel created in {channel.mention}. Now add buttons with `/rolepanel addrole`.", ephemeral=True)

    @app_commands.command(name="addrole", description="Add a role button to a panel")
    @app_commands.describe(panel="The role panel", role="Role the button toggles",
                           label="Button text (defaults to the role name)", emoji="Optional emoji")
    @app_commands.autocomplete(panel=_panel_ac)
    @app_commands.choices(style=panels.STYLE_CHOICES)
    async def addrole(self, interaction: discord.Interaction, panel: str, role: discord.Role,
                      label: str | None = None, emoji: str | None = None,
                      style: app_commands.Choice[str] | None = None):
        if role >= interaction.guild.me.top_role or role.managed or role.is_default():
            return await interaction.response.send_message(
                "I can't give that role. Move my role above it in Server Settings → Roles.", ephemeral=True)
        row, message = await panels.fetch_panel(interaction, panel, "role")
        if not row:
            return
        count = await self.db.fetchone("SELECT COUNT(*) AS n FROM panel_buttons WHERE message_id = ?", (row["message_id"],))
        if count["n"] >= panels.MAX_BUTTONS:
            return await interaction.response.send_message("A panel can hold at most 25 buttons.", ephemeral=True)
        new_id = await self.db.execute(
            "INSERT INTO panel_buttons (message_id, label, emoji, style, role_id) VALUES (?, ?, ?, ?, ?)",
            (row["message_id"], label or role.name, emoji, style.value if style else "primary", role.id))
        try:
            await panels.refresh(self.db, message)
        except discord.HTTPException:
            await self.db.execute("DELETE FROM panel_buttons WHERE id = ?", (new_id,))
            return await interaction.response.send_message("That emoji isn't valid. Try again.", ephemeral=True)
        await interaction.response.send_message(f"Added a button for {role.mention}.", ephemeral=True)

    @app_commands.command(name="removebutton", description="Remove a button from a role panel")
    @app_commands.autocomplete(panel=_panel_ac, button=panels.button_autocomplete)
    async def removebutton(self, interaction: discord.Interaction, panel: str, button: str):
        row, message = await panels.fetch_panel(interaction, panel, "role")
        if not row:
            return
        await self.db.execute("DELETE FROM panel_buttons WHERE id = ? AND message_id = ?",
                              (int(button) if button.isdigit() else -1, row["message_id"]))
        await panels.refresh(self.db, message)
        await interaction.response.send_message("Button removed.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Roles(bot))
