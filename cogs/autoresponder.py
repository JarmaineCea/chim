"""Auto responders: reply automatically when a message matches a trigger."""
from __future__ import annotations

from collections import defaultdict

import discord
from discord import app_commands
from discord.ext import commands

MATCH_CHOICES = [
    app_commands.Choice(name="Message contains the trigger", value="contains"),
    app_commands.Choice(name="Message is exactly the trigger", value="exact"),
    app_commands.Choice(name="Message starts with the trigger", value="startswith"),
]


def matches(content: str, trigger: str, mode: str) -> bool:
    content, trigger = content.lower().strip(), trigger.lower().strip()
    if mode == "exact":
        return content == trigger
    if mode == "startswith":
        return content.startswith(trigger)
    return trigger in content


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class AutoResponder(commands.GroupCog, group_name="autoresponder", group_description="Automatic replies"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db
        self.cache: dict[int, list] = defaultdict(list)  # guild_id -> rows

    async def cog_load(self) -> None:
        await self.reload_cache()

    async def reload_cache(self) -> None:
        self.cache.clear()
        for row in await self.db.fetchall("SELECT * FROM autoresponders ORDER BY id"):
            self.cache[row["guild_id"]].append(row)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not message.guild or not message.content:
            return
        for row in self.cache.get(message.guild.id, []):
            if matches(message.content, row["trigger"], row["match"]):
                response = (row["response"]
                            .replace("{mention}", message.author.mention)
                            .replace("{user}", message.author.display_name)
                            .replace("{server}", message.guild.name))
                try:
                    await message.reply(response, mention_author=False)
                except discord.HTTPException:
                    pass
                break  # one reply per message

    @app_commands.command(name="add", description="Add an auto response")
    @app_commands.describe(trigger="Word or phrase to look for", response="Reply (supports {mention} {user} {server}, \\n)",
                           match="How the trigger should match")
    @app_commands.choices(match=MATCH_CHOICES)
    async def add(self, interaction: discord.Interaction, trigger: str, response: str,
                  match: app_commands.Choice[str] | None = None):
        mode = match.value if match else "contains"
        await self.db.execute(
            "INSERT INTO autoresponders (guild_id, trigger, response, match) VALUES (?, ?, ?, ?)",
            (interaction.guild_id, trigger, response.replace("\\n", "\n"), mode))
        await self.reload_cache()
        await interaction.response.send_message(f"Added: when a message {mode} **{trigger}**, I'll reply.", ephemeral=True)

    @app_commands.command(name="remove", description="Remove an auto response")
    async def remove(self, interaction: discord.Interaction, trigger: str):
        await self.db.execute("DELETE FROM autoresponders WHERE guild_id = ? AND id = ?",
                              (interaction.guild_id, int(trigger) if trigger.isdigit() else -1))
        await self.reload_cache()
        await interaction.response.send_message("Removed.", ephemeral=True)

    @remove.autocomplete("trigger")
    async def remove_ac(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{r['trigger']} ({r['match']})"[:100], value=str(r["id"]))
                for r in self.cache.get(interaction.guild_id, [])
                if current.lower() in r["trigger"].lower()][:25]

    @app_commands.command(name="list", description="List auto responses")
    async def list(self, interaction: discord.Interaction):
        rows = self.cache.get(interaction.guild_id, [])
        if not rows:
            return await interaction.response.send_message("No auto responses yet.", ephemeral=True)
        embed = discord.Embed(title="Auto responses", colour=discord.Colour.blurple())
        for r in rows[:25]:
            embed.add_field(name=f"{r['trigger']} · {r['match']}", value=r["response"][:1024], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AutoResponder(bot))
