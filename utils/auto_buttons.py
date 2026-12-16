"""Reusable server-scoped buttons and automatic reply templates."""
import io
import re
from urllib.parse import urlsplit

import discord
from utils.spacing import spaced
from discord import app_commands

DELETE = re.compile(r"\{delete\}", re.I)
BUTTON = re.compile(r"\{addbutton(?:\s*[: ]\s*([a-z0-9_-]{1,40}))?\}", re.I)
CONTROL = rf"(?:{DELETE.pattern}|{BUTTON.pattern})"
TAG_LINE = re.compile(rf"^[ \t]*{CONTROL}[ \t]*\n", re.I | re.M)
INLINE_TAG = re.compile(rf"^{CONTROL}[ \t]?|(?:[ \t]|\n)?{CONTROL}", re.I)
NO_PINGS = discord.AllowedMentions.none()


def split_template(text):
    names = [m[1].lower() for m in BUTTON.finditer(text) if m[1]]
    # Consume one separator belonging to a tag, never strip the message.
    body = INLINE_TAG.sub("", TAG_LINE.sub("", text))
    if not body.strip():
        body = ""
    return body, names, bool(DELETE.search(text))


async def prepare(db, guild, trigger, response, button):
    tags = re.findall(r"\{(?:delete|addbutton[^}]*)\}", trigger, re.I)
    trigger = " ".join(BUTTON.sub("", DELETE.sub("", trigger)).split())
    if not trigger or len(trigger) > 100 or "{addbutton" in trigger.lower():
        raise ValueError("Enter a trigger of 1 to 100 characters, excluding tags.")
    text = " ".join([response.replace("\\n", "\n"), *tags])
    if button:
        button = button.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", button):
            raise ValueError("Choose an existing button name.")
        tag = "{addbutton:" + button + "}"
        if re.search(r"\{addbutton\}", text, re.I):
            text = re.sub(r"\{addbutton\}", tag, text, flags=re.I)
        else:
            text += " " + tag
    body, names, _ = split_template(text)
    if "{addbutton" in body.lower() or re.search(r"\{addbutton\}", text, re.I):
        raise ValueError("Choose a button in the button option or use {addbutton:name}.")
    if len(names) > 5 or len(set(names)) != len(names):
        raise ValueError("Use up to five different buttons.")
    if not (body or names) or len(body) > 2000:
        raise ValueError("Provide a message of up to 2,000 characters or a button.")
    for name in names:
        if not await db.fetchone("SELECT 1 FROM responder_buttons WHERE guild_id=? AND name=?", (guild, name)):
            raise ValueError(f"Create {name} with /buttonresponder add first.")
    return trigger, text


def check_url(url):
    try:
        parts = urlsplit(url)
        valid = (parts.scheme in ("http", "https") and parts.hostname
                 and parts.username is None and parts.port != 0)
    except ValueError:
        valid = False
    if not valid or len(url) > 512 or any(c.isspace() or c == "\\" for c in url):
        raise ValueError("Use a valid HTTP or HTTPS link up to 512 characters.")


async def button_choices(interaction, current):
    rows = await interaction.client.db.fetchall(
        """SELECT name, label FROM responder_buttons WHERE guild_id=?
           AND instr(lower(name || ' ' || label), ?) ORDER BY name LIMIT 25""",
        (interaction.guild_id, current.lower()))
    return [app_commands.Choice(name=f"{r['name']} ({r['label']})"[:100], value=r["name"]) for r in rows]


async def listing(interaction, title, entries, page):
    pages = max(1, (len(entries) + 7) // 8)
    if not entries or page > pages:
        return await interaction.response.send_message(
            "No responders saved yet." if not entries else f"Choose a page from 1 to {pages}.", ephemeral=True)
    embed = discord.Embed(title=title, colour=0xFEE3FF)
    for name, detail in entries[(page-1)*8:page*8]:
        embed.add_field(name=name[:250], value=detail[:600] or "-", inline=False)
    embed.set_footer(text=f"Page {page} of {pages} | {len(entries)} saved")
    await interaction.response.send_message(embed=embed, ephemeral=True)


class PrivateReply(discord.ui.DynamicItem[discord.ui.Button], template=r"auto:(?P<key>[0-9a-f]{32})"):
    def __init__(self, key, label):
        self.key = key
        super().__init__(discord.ui.Button(label=label, custom_id=f"auto:{key}",
                                           style=discord.ButtonStyle.secondary))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["key"], item.label)

    async def callback(self, interaction):
        row = await interaction.client.db.fetchone(
            "SELECT * FROM responder_buttons WHERE guild_id=? AND button_key=?",
            (interaction.guild_id, self.key))
        if not row or row["url"]:
            return await interaction.response.send_message("This button is no longer active.", ephemeral=True)
        options = {}
        if row["image"]:
            options["file"] = discord.File(io.BytesIO(row["image"]), filename=row["filename"])
        if row["reply"] and "{embed" in row["reply"].lower():
            from utils import cards
            try:
                payload = await cards.resolve(interaction.client.db, interaction.guild, interaction.user,
                                              row["reply"], file=options.get("file"))
            except cards.CardError:
                return await interaction.response.send_message("This card is unavailable.", ephemeral=True)
            return await interaction.response.send_message(**payload, **options, ephemeral=True)
        await interaction.response.send_message(spaced(row["reply"]), ephemeral=True,
                                                allowed_mentions=NO_PINGS, **options)


async def make_view(db, guild, names):
    if not names:
        return None
    view = discord.ui.View(timeout=None)
    for name in names:
        row = await db.fetchone(
            "SELECT label, url, button_key FROM responder_buttons WHERE guild_id=? AND name=?", (guild, name))
        if not row:
            continue
        if row["url"]:
            view.add_item(discord.ui.Button(label=spaced(row["label"], 80), url=row["url"]))
        else:
            view.add_item(PrivateReply(row["button_key"], spaced(row["label"], 80)))
    return view if view.children else None
