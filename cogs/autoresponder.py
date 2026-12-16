"""Automatic messages with reusable button references."""
from __future__ import annotations

import logging
import discord
from utils import mentions
from utils.spacing import spaced
from utils import cards
from discord import app_commands
from discord.ext import commands

from utils.auto_buttons import button_choices, listing, make_view, prepare, split_template

log = logging.getLogger(__name__)
MATCH_CHOICES = [
    app_commands.Choice(name="Contains", value="contains"),
    app_commands.Choice(name="Exact", value="exact"),
    app_commands.Choice(name="Starts with", value="startswith"),
]


def matches(content, trigger, mode):
    content, trigger = content.casefold().strip(), trigger.casefold().strip()
    if mode == "exact":
        return content == trigger
    if mode == "startswith":
        return content.startswith(trigger)
    return trigger in content


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class AutoResponder(commands.GroupCog, group_name="autoresponder", group_description="Automatic replies"):
    def __init__(self, bot):
        self.db = bot.db
        self.cache = {}

    async def cog_load(self):
        await self.reload_cache()

    async def reload_cache(self):
        cache = {}
        for row in await self.db.fetchall("SELECT * FROM responder_rules ORDER BY length(trigger) DESC, id"):
            cache.setdefault(row["guild_id"], []).append(row)
        self.cache = cache

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not message.content or message.webhook_id:
            return
        guild = message.guild.id
        row = next((r for r in self.cache.get(guild, [])
                    if matches(message.content, r["trigger"], r["match"])), None)
        if not row:
            return
        body, names, delete = split_template(row["response"])
        def substitute(text):
            return (text.replace("{user}", discord.utils.escape_mentions(message.author.display_name))
                    .replace("{server}", discord.utils.escape_mentions(message.guild.name))
                    .replace("{mention}", message.author.mention))
        view = await make_view(self.db, guild, names)
        if not body and not view:
            return
        options = {"allowed_mentions": mentions.CHANNEL}
        if view:
            options["view"] = view
        try:
            card = await cards.resolve(self.db, message.guild, message.author, body,
                                       buttons=view, transform=substitute)
            if card:
                card = mentions.public_post(**card)
                if row["as_reply"] and not delete:
                    await message.reply(mention_author=False, **card)
                else:
                    await message.channel.send(**card)
            elif row["as_reply"] and not delete:
                await message.reply(spaced(substitute(body)) or None, mention_author=False, **options)
            else:
                await message.channel.send(spaced(substitute(body)) or None, **options)
            if delete:
                await message.delete()
        except (discord.HTTPException, cards.CardError):
            log.exception("Could not send response or delete trigger for rule %s", row["id"])

    def resolve(self, interaction, selected):
        rows = self.cache.get(interaction.guild_id, [])
        found = [r for r in rows if selected == f"#{r['id']}"]
        if not found:
            found = [r for r in rows if r["trigger"].casefold() == selected.strip().casefold()]
        return found[0] if len(found) == 1 else None

    async def choices(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"#{r['id']} {r['trigger']} ({r['match']})"[:100],
                                    value=f"#{r['id']}") for r in self.cache.get(interaction.guild_id, [])
                if current.casefold() in r["trigger"].casefold()][:25]

    async def save(self, interaction, trigger, response, match, button, old=None):
        guild = interaction.guild_id
        try:
            trigger, response = await prepare(self.db, guild, trigger, response, button)
            await cards.resolve(self.db, interaction.guild, interaction.user, split_template(response)[0])
        except ValueError as exc:
            return await interaction.response.send_message(str(exc), ephemeral=True)
        mode = match.value if match else (old["match"] if old else "contains")
        if any(r["trigger"].casefold() == trigger.casefold() and r["match"] == mode
               and (not old or old["id"] != r["id"]) for r in self.cache.get(guild, [])):
            return await interaction.response.send_message("That trigger already exists. Use edit.", ephemeral=True)
        if old:
            await self.db.execute(
                "UPDATE responder_rules SET trigger=?,response=?,match=? WHERE guild_id=? AND id=?",
                (trigger, response, mode, guild, old["id"]))
        else:
            await self.db.execute(
                "INSERT INTO responder_rules (trigger,response,match,guild_id) VALUES (?,?,?,?)",
                (trigger, response, mode, guild))
        await self.reload_cache()
        await interaction.response.send_message(f"Saved **{trigger}** ({mode}).", ephemeral=True)

    @app_commands.command(name="add", description="Create a message triggered by a word or phrase")
    @app_commands.describe(response="Message with {embed:name}, {delete} or {addbutton:name}",
                           button="Pick a saved button to attach", match="Defaults to contains")
    @app_commands.choices(match=MATCH_CHOICES)
    @app_commands.autocomplete(button=button_choices)
    async def add(self, interaction: discord.Interaction, trigger: str, response: str,
                  button: str | None = None, match: app_commands.Choice[str] | None = None):
        await self.save(interaction, trigger, response, match, button)

    @app_commands.command(name="edit", description="Change an existing autoresponder")
    @app_commands.describe(response="Replacement message including any {delete} and {addbutton:name} tags to keep",
                           button="Attach an additional button or fill {addbutton}")
    @app_commands.choices(match=MATCH_CHOICES)
    @app_commands.autocomplete(trigger=choices, button=button_choices)
    async def edit(self, interaction: discord.Interaction, trigger: str, response: str | None = None,
                   new_trigger: str | None = None, button: str | None = None,
                   match: app_commands.Choice[str] | None = None):
        old = self.resolve(interaction, trigger)
        if not old:
            return await interaction.response.send_message("Choose an existing trigger from the menu.", ephemeral=True)
        await self.save(interaction, new_trigger if new_trigger is not None else old["trigger"],
                        response if response is not None else old["response"], match, button, old)

    @app_commands.command(name="delete", description="Delete an autoresponder and keep its reusable buttons")
    @app_commands.autocomplete(trigger=choices)
    async def delete(self, interaction: discord.Interaction, trigger: str):
        old = self.resolve(interaction, trigger)
        if not old:
            return await interaction.response.send_message("Choose an existing trigger from the menu.", ephemeral=True)
        await self.db.execute("DELETE FROM responder_rules WHERE guild_id=? AND id=?",
                              (interaction.guild_id, old["id"]))
        await self.reload_cache()
        await interaction.response.send_message("Autoresponder deleted.", ephemeral=True)

    @app_commands.command(name="list", description="Browse triggers, messages and attached buttons")
    async def list_rules(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        rows = self.cache.get(interaction.guild_id, [])
        entries = [(f"#{r['id']} {r['trigger']} ({r['match']})", r["response"]) for r in rows]
        await listing(interaction, "Autoresponders", entries, page)


async def setup(bot):
    await bot.add_cog(AutoResponder(bot))
