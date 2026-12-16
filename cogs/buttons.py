"""Button responders: clicking a button sends a preset private reply,
optionally with a button that takes the member to another channel."""
from __future__ import annotations

import re
from uuid import uuid4

import discord
from utils import mentions
from utils.spacing import spaced
from utils import cards
from discord import app_commands
from discord.ext import commands

from utils import panels
from utils.auto_buttons import PrivateReply, button_choices, check_url, listing, split_template


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Buttons(commands.GroupCog, group_name="buttonresponder", group_description="Button responders"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db

    panel = app_commands.Group(name="panel", description="Manage standalone button panels")

    async def cog_load(self):
        self.bot.add_dynamic_items(PrivateReply)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(PrivateReply)

    async def save_button(self, interaction, name, label, reply, image, channel, url, *, editing):
        name = name.strip().lower()
        guild = interaction.guild_id
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", name):
            raise ValueError("Use 1-40 letters, digits, underscores or hyphens for the button name.")
        old = await self.db.fetchone(
            "SELECT * FROM responder_buttons WHERE guild_id=? AND name=?", (guild, name))
        if editing and not old:
            raise ValueError("Choose an existing button.")
        if old and not editing:
            raise ValueError("Name already used. Use /buttonresponder edit.")
        label = (label if label is not None else (old["label"] if old else name))
        if not label.strip() or len(label) > 80:
            raise ValueError("Use a label of 1 to 80 characters.")
        if sum((channel is not None, url is not None, reply is not None or image is not None)) > 1:
            raise ValueError("Choose a channel, a URL, or a private text/image reply.")
        data = filename = None
        if channel:
            if channel.guild.id != guild:
                raise ValueError("Choose a channel in this server.")
            url = channel.jump_url
        elif url is not None:
            url = url.strip()
            check_url(url)
        elif reply is not None or image:
            reply = (reply or "").replace("\\n", "\n") or None
            if (not image and not (reply or "").strip()) or len(reply or "") > 2000:
                raise ValueError("Enter a private reply up to 2,000 characters or attach an image.")
            await cards.resolve(self.db, interaction.guild, interaction.user, reply)
            if image:
                ext = {"image/png":"png", "image/jpeg":"jpg", "image/webp":"webp",
                       "image/gif":"gif"}.get(image.content_type)
                if not ext or image.size > 8 * 1024 * 1024:
                    raise ValueError("Use a PNG, JPEG, GIF or WebP image up to 8 MiB.")
                await interaction.response.defer(ephemeral=True)
                try:
                    data = await image.read()
                except discord.HTTPException:
                    raise ValueError("Could not read this image. Upload it again.")
                filename = f"{name}.{ext}"
        elif old:
            reply, url, data, filename = (old[k] for k in ("reply", "url", "image", "filename"))
        else:
            raise ValueError("Add a text reply, image, channel or link.")
        if old:
            await self.db.execute(
                """UPDATE responder_buttons SET label=?, reply=?, url=?, image=?, filename=?
                   WHERE guild_id=? AND button_key=?""",
                (label, reply, url, data, filename, guild, old["button_key"]))
        else:
            await self.db.execute(
                """INSERT INTO responder_buttons (guild_id,name,label,button_key,reply,url,image,filename)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (guild, name, label, uuid4().hex, reply, url, data, filename))
        return "Saved. Use {addbutton:" + name + "} in an autoresponder."

    async def configure(self, interaction, *args, editing):
        try:
            result = await self.save_button(interaction, *args, editing=editing)
        except (ValueError, cards.CardError) as exc:
            result = str(exc)
        sender = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await sender(result, ephemeral=True)

    @app_commands.command(name="add", description="Create a reusable private reply or link button")
    @app_commands.describe(name="Short name for {addbutton:name}", label="Visible text, defaults to name",
                           reply="Private text, optionally with an image", image="Private image attachment",
                           channel="Jump to a channel", url="Open a web page or message link")
    async def add(self, interaction: discord.Interaction, name: str, label: str | None = None,
                  reply: str | None = None, image: discord.Attachment | None = None,
                  channel: discord.TextChannel | None = None, url: str | None = None):
        await self.configure(interaction, name, label, reply, image, channel, url, editing=False)

    @app_commands.command(name="edit", description="Change a label or replace the action with a new reply or link")
    @app_commands.autocomplete(name=button_choices)
    @app_commands.describe(reply="New private text. Reattach any image to keep it.",
                           image="New image. Include any text you want to keep.")
    async def edit(self, interaction: discord.Interaction, name: str, label: str | None = None,
                   reply: str | None = None, image: discord.Attachment | None = None,
                   channel: discord.TextChannel | None = None, url: str | None = None):
        await self.configure(interaction, name, label, reply, image, channel, url, editing=True)

    @app_commands.command(name="delete", description="Delete an unused button")
    @app_commands.autocomplete(name=button_choices)
    async def delete(self, interaction: discord.Interaction, name: str):
        name = name.strip().lower()
        guild = interaction.guild_id
        for row in await self.db.fetchall("SELECT trigger,response FROM responder_rules WHERE guild_id=?", (guild,)):
            if name in split_template(row["response"])[1]:
                return await interaction.response.send_message(
                    f"Remove this button from the {row['trigger'][:100]} autoresponder first.", ephemeral=True)
        async with self.db.conn.execute("DELETE FROM responder_buttons WHERE guild_id=? AND name=?",
                                        (guild, name)) as cursor:
            found = cursor.rowcount
        await self.db.conn.commit()
        await interaction.response.send_message("Button deleted." if found else "Button not found.", ephemeral=True)

    @app_commands.command(name="list", description="Browse saved buttons and their actions")
    async def list_buttons(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        rows = await self.db.fetchall(
            """SELECT name,label,url,reply,filename FROM responder_buttons
               WHERE guild_id=? ORDER BY name""", (interaction.guild_id,))
        entries = [(f"{r['name']} | {r['label']}", r["url"] or
                    "\n".join(filter(None, (r["filename"],r["reply"])))) for r in rows]
        await listing(interaction, "Button responders", entries, page)

    async def _panel_ac(self, interaction: discord.Interaction, current: str):
        return await panels.panel_autocomplete(interaction, current, "responder")

    @panel.command(name="create", description="Post a new message that will hold responder buttons")
    async def create(self, interaction: discord.Interaction, channel: discord.TextChannel,
                     title: str = "Information", description: str = "Click a button below."):
        embed = discord.Embed(title=spaced(title, 256), description=spaced(description.replace("\\n", "\n"), 4096),
                              colour=discord.Colour.blurple())
        card = await cards.resolve(self.db, interaction.guild, interaction.user,
                                   description.replace("\\n", "\n"))
        msg = await channel.send(**mentions.public_post(**(card or {"embed": embed})))
        await self.db.execute(
            "INSERT INTO panels (message_id, channel_id, guild_id, kind) VALUES (?, ?, ?, 'responder')",
            (msg.id, channel.id, interaction.guild_id))
        await interaction.response.send_message(
            f"Panel created in {channel.mention}. Add buttons with `/buttonresponder panel addbutton`.", ephemeral=True)

    @panel.command(name="addbutton", description="Add a button that replies with a message")
    @app_commands.describe(panel="The button panel", label="Button text",
                           response="What the bot replies (only the clicker sees it). Use \\n for new lines.",
                           redirect_channel="Optional: adds a 'Go to #channel' button to the reply",
                           emoji="Optional emoji")
    @app_commands.autocomplete(panel=_panel_ac)
    @app_commands.choices(style=panels.STYLE_CHOICES)
    async def addbutton(self, interaction: discord.Interaction, panel: str, label: str, response: str,
                        redirect_channel: discord.abc.GuildChannel | None = None, emoji: str | None = None,
                        style: app_commands.Choice[str] | None = None):
        await cards.resolve(self.db, interaction.guild, interaction.user, response)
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

    @panel.command(name="removebutton", description="Remove a button from a panel")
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
