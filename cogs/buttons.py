"""Button responders: clicking a button sends a preset private reply,
optionally with a button that takes the member to another channel."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import panels


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Buttons(commands.GroupCog, group_name="buttonpanel", group_description="Button responders"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db

    async def _panel_ac(self, interaction: discord.Interaction, current: str):
        return await panels.panel_autocomplete(interaction, current, "responder")

    @app_commands.command(name="create", description="Post a new message that will hold responder buttons")
    async def create(self, interaction: discord.Interaction, channel: discord.TextChannel,
                     title: str = "Information", description: str = "Click a button below."):
        embed = discord.Embed(title=title, description=description.replace("\\n", "\n"),
                              colour=discord.Colour.blurple())
        msg = await channel.send(embed=embed)
        await self.db.execute(
            "INSERT INTO panels (message_id, channel_id, guild_id, kind) VALUES (?, ?, ?, 'responder')",
            (msg.id, channel.id, interaction.guild_id))
        await interaction.response.send_message(
            f"Panel created in {channel.mention}. Add buttons with `/buttonpanel addbutton`.", ephemeral=True)

    @app_commands.command(name="addbutton", description="Add a button that replies with a message")
    @app_commands.describe(panel="The button panel", label="Button text",
                           response="What the bot replies (only the clicker sees it). Use \\n for new lines.",
                           redirect_channel="Optional: adds a 'Go to #channel' button to the reply",
                           emoji="Optional emoji")
    @app_commands.autocomplete(panel=_panel_ac)
    @app_commands.choices(style=panels.STYLE_CHOICES)
    async def addbutton(self, interaction: discord.Interaction, panel: str, label: str, response: str,
                        redirect_channel: discord.abc.GuildChannel | None = None, emoji: str | None = None,
                        style: app_commands.Choice[str] | None = None):
        row, message = await panels.fetch_panel(interaction, panel, "responder")
        if not row:
            return
        count = await self.db.fetchone("SELECT COUNT(*) AS n FROM panel_buttons WHERE message_id = ?", (row["message_id"],))
        if count["n"] >= panels.MAX_BUTTONS:
            return await interaction.response.send_message("A panel can hold at most 25 buttons.", ephemeral=True)
        new_id = await self.db.execute(
            """INSERT INTO panel_buttons (message_id, label, emoji, style, response, redirect_channel_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (row["message_id"], label, emoji, style.value if style else "primary",
             response.replace("\\n", "\n"), redirect_channel.id if redirect_channel else None))
        try:
            await panels.refresh(self.db, message)
        except discord.HTTPException:
            await self.db.execute("DELETE FROM panel_buttons WHERE id = ?", (new_id,))
            return await interaction.response.send_message("That emoji isn't valid. Try again.", ephemeral=True)
        await interaction.response.send_message(f"Added the **{label}** button.", ephemeral=True)

    @app_commands.command(name="removebutton", description="Remove a button from a panel")
    @app_commands.autocomplete(panel=_panel_ac, button=panels.button_autocomplete)
    async def removebutton(self, interaction: discord.Interaction, panel: str, button: str):
        row, message = await panels.fetch_panel(interaction, panel, "responder")
        if not row:
            return
        await self.db.execute("DELETE FROM panel_buttons WHERE id = ? AND message_id = ?",
                              (int(button) if button.isdigit() else -1, row["message_id"]))
        await panels.refresh(self.db, message)
        await interaction.response.send_message("Button removed.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Buttons(bot))
