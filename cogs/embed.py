"""Named, auto-saved Components V2 cards with a private editing panel."""
from __future__ import annotations

import asyncio
import copy
import json
import sqlite3

import discord
from utils import mentions
from discord import app_commands, ui
from discord.ext import commands

from utils.auto_buttons import NO_PINGS
from utils.cards import URLS, card_payload, compact_layout, compact_payload, link_buttons, render

# Each entry supplies the key, prompt and maximum length for one modal control.
FORMS = {
    "Text": [("intro", "Message above the card", 500), ("title", "Title", 256),
             ("title_url", "Title link", 512), ("body", "Description", 3800)],
    "Author": [("author", "Author", 256), ("author_url", "Author link", 512),
               ("author_icon", "Author icon URL", 512)],
    "Images": [("thumbnail", "Right thumbnail URL", 512), ("image", "Large image URL", 512),
               ("alt", "Large image description", 256)],
    "Footer": [("footer", "Footer text", 500), ("footer_icon", "Footer icon URL", 512)],
    "Color": [("color", "Hex accent e.g. #FEE3FF (blank for none)", 7)],
    "Field": [("name", "Field heading", 200), ("value", "Field text", 2000),
              ("position", "Position, starting from 1", 2)],
    "Link": [("name", "Button label", 80), ("url", "Destination URL", 512),
             ("position", "Position, starting from 1", 1)],
}


def update_data(data, group, index, changes):
    result = copy.deepcopy(data)
    for key in changes:
        if key in URLS or key in ("position", "color"):
            changes[key] = changes[key].strip()
    if group not in ("Field", "Link"):
        result.update(changes)
        return result
    items = result.setdefault(group, [])
    if index is not None:
        items.pop(index)
    if not changes["name"].strip():
        if index is None:
            raise ValueError("Give this entry a name.")
        return result
    if not changes.get("url", changes.get("value", "")).strip():
        raise ValueError("Enter the text or destination URL.")
    pos = changes.pop("position") or str(len(items)+1)
    if not pos.isdecimal() or not 1 <= int(pos) <= len(items)+1:
        raise ValueError(f"Choose a position from 1 to {len(items)+1}.")
    items.insert(int(pos)-1, changes)
    return result


async def error(i, text):
    send = i.followup.send if i.response.is_done() else i.response.send_message
    await send(text, ephemeral=True, allowed_mentions=NO_PINGS)


class EditForm(ui.Modal):
    def __init__(self, panel, group, index=None):
        super().__init__(title=f"Edit {group.lower()}", timeout=600)
        self.panel, self.group, self.index = panel, group, index
        defaults = panel.data
        if group in ("Link", "Field"):
            defaults = {} if index is None else dict(panel.data[group][index], position=str(index+1))
        for key, prompt, limit in FORMS[group]:
            if key == "name" and index is not None:
                prompt += " (clear to remove)"
            box = ui.TextInput(custom_id=key, default=defaults.get(key), max_length=limit,
                               required=False, style=discord.TextStyle.paragraph if key in
                               ("body", "value", "intro", "footer") else discord.TextStyle.short)
            self.add_item(ui.Label(text=prompt, component=box))

    async def on_submit(self, interaction):
        if not await self.panel.interaction_check(interaction):
            return
        values = {label.component.custom_id: label.component.value for label in self.children}
        try:
            updated = update_data(self.panel.data, self.group, self.index, values)
            await self.panel.save(interaction, updated)
        except ValueError as exc:
            await error(interaction, str(exc))


def build_editor(user, guild, row, target=None):
    cls = CompactEditor if compact_layout(json.loads(row["data"])) else Editor
    return cls(user, guild, row, target)


class Panel:
    compact = False

    def add_row(self, items, number):
        if self.compact:
            for item in items:
                item.row = number
                self.add_item(item)
        else:
            self.add_item(ui.ActionRow(*items))

    def payload(self):
        return dict(view=self, allowed_mentions=NO_PINGS, **self.preview)

    async def refresh(self, i, panel):
        if not self.compact and panel.compact:
            # Discord cannot unset the V2 flag. Replace the private preview.
            await i.response.edit_message(view=ui.LayoutView().add_item(ui.TextDisplay("Compact preview below.")))
            await i.followup.send(ephemeral=True, **panel.payload())
        elif self.compact and not panel.compact:
            await i.response.edit_message(content=None, embed=None, **panel.payload())
        else:
            await i.response.edit_message(**panel.payload())

    def __init__(self, owner, guild, row, target=None):
        super().__init__(timeout=900)
        self.owner_id, self.row, self.target = owner.id, row, target
        self.data = json.loads(row["data"])
        self.preview = {}
        render(ui.LayoutView() if self.compact else self, self.data, owner, guild, preview=True)
        if self.compact:
            self.preview = compact_payload(self.data, owner, guild)
            self.add_row(link_buttons(self.data), 0)
        else:
            self.add_item(ui.Separator())
        heading = f"**{discord.utils.escape_markdown(row['name'])}**  ·  Saved to this server"
        if row["message_id"]:
            url = f"https://discord.com/channels/{guild.id}/{row['channel_id']}/{row['message_id']}"
            heading += f"  ·  [Last post]({url})"
        if not self.compact:
            self.add_item(ui.TextDisplay(
                heading + "\n-# Use {user}, {server_name}, {member_count}, {user_avatar} or {server_icon}."))
        controls = []
        for group in ("Text", "Author", "Images", "Footer", "Color"):
            async def edit(i, key=group):
                await i.response.send_modal(EditForm(self, key))
            controls.append(self.button(group, edit))
        self.add_row(controls, 1)
        options = [discord.SelectOption(
            label="Hide member count" if self.data.get("show_members") else "Show member count",
            description="Include the server total in the footer when posted or updated.",
            value="members")]
        if self.data.get("thumbnail") and not self.data.get("image"):
            options.append(discord.SelectOption(
                label="Use rounded layout" if self.compact else "Fit text and thumbnail", value="layout"))
        for group, maximum in (("Field", 10), ("Link", 5)):
            entries = self.data.get(group, [])
            if len(entries) < maximum:
                options.append(discord.SelectOption(label="Add " + group.lower(), value=group))
            for n, entry in enumerate(entries):
                options.append(discord.SelectOption(
                    label=f"{group} {n+1} · {entry['name']}"[:100], value=f"{group}:{n}"))
        menu = ui.Select(placeholder="Layout, fields and links", options=options)
        async def choose(i):
            group, _, index = menu.values[0].partition(":")
            if group in ("layout", "members"):
                try:
                    change = ({"rounded": self.compact} if group == "layout" else
                              {"show_members": not self.data.get("show_members")})
                    await self.save(i, {**self.data, **change})
                except ValueError as exc:
                    await error(i, str(exc))
                return
            await i.response.send_modal(EditForm(self, group, int(index) if index else None))
        menu.callback = choose
        self.add_row([menu], 2)
        picker = ui.ChannelSelect(channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                                  placeholder="Choose a channel to post in",
                                  default_values=[target] if target else [])
        async def select_channel(i):
            channel = i.guild.get_channel(picker.values[0].id)
            if not channel:
                return await error(i, "Choose an available text channel.")
            await self.refresh(i, build_editor(i.user, i.guild, self.row, channel))
        picker.callback = select_channel
        self.add_row([picker], 3)
        actions = [
            self.button("Timestamp " + ("on" if self.data.get("timestamp") else "off"), self.timestamp),
            self.button("Post", self.post, discord.ButtonStyle.success, disabled=target is None)]
        if row["message_id"]:
            if self.compact:
                actions.append(ui.Button(label="Last post", url=url))
            actions.append(self.button("Update last post", self.update_post, discord.ButtonStyle.primary))
        actions.append(self.button("Close", self.close))
        self.add_row(actions, 4)

    @staticmethod
    def button(label, callback, style=discord.ButtonStyle.secondary, disabled=False):
        button = ui.Button(label=label, style=style, disabled=disabled)
        button.callback = callback
        return button

    async def interaction_check(self, i):
        if (i.user.id != self.owner_id or i.guild_id != self.row["guild_id"]
                or not i.permissions.manage_messages or self.is_finished()):
            await error(i, "Reopen this editor with /embed edit and Manage Messages.")
            return False
        return True

    async def close(self, i):
        await i.response.edit_message(content=None, embed=None, view=ui.LayoutView(timeout=None).add_item(
            ui.TextDisplay("Saved. Reopen with /embed edit.")))
        self.stop()

    async def timestamp(self, i):
        try:
            await self.save(i, dict(self.data, timestamp=not self.data.get("timestamp")))
        except ValueError as exc:
            await error(i, str(exc))

    async def save(self, i, data):
        changed = dict(self.row, data=json.dumps(data), revision=self.row["revision"]+1)
        panel = build_editor(i.user, i.guild, changed, self.target)
        db = i.client.db
        async with db.conn.execute(
            "UPDATE embed_cards SET data=?, revision=revision+1 WHERE id=? AND guild_id=? AND revision=?",
            (changed["data"], self.row["id"], i.guild_id, self.row["revision"])) as cur:
            saved = cur.rowcount
        await db.conn.commit()
        if not saved:
            raise ValueError("This card changed or was deleted. Reopen it with /embed edit.")
        await self.refresh(i, panel)

    async def post(self, i):
        await self.publish(i, False)

    async def update_post(self, i):
        await self.publish(i, True)

    async def publish(self, i, editing):
        channel_id = self.row["channel_id"] if editing else getattr(self.target, "id", None)
        channel = i.guild.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel):
            return await error(i, "Choose an available text channel.")
        member = channel.permissions_for(i.user)
        bot = channel.permissions_for(i.guild.me)
        if not (member.view_channel and member.manage_messages and member.send_messages):
            return await error(i, "You need View Channel, Manage Messages and Send Messages there.")
        if not (bot.view_channel and bot.send_messages and bot.embed_links):
            return await error(i, "Chim needs View Channel, Send Messages and Embed Links there.")
        try:
            payload = card_payload(self.data, i.user, i.guild)
        except ValueError as exc:
            return await error(i, str(exc))
        await i.response.defer()
        db = i.client.db
        async with i.client.get_cog("EmbedCmd").publish_lock:
            current = await db.fetchone("SELECT * FROM embed_cards WHERE guild_id=? AND id=?",
                                        (i.guild_id, self.row["id"]))
            if (not current or current["revision"] != self.row["revision"]
                    or current["message_id"] != self.row["message_id"]):
                return await error(i, "The card changed. Reopen it with /embed edit.")
            try:
                if editing:
                    if bool(current["compact_post"]) != self.compact:
                        return await error(i, "The previous post uses a different layout. Post a new copy or switch back.")
                    msg = await channel.get_partial_message(current["message_id"]).edit(**payload)
                else:
                    msg = await channel.send(**mentions.public_post(**payload))
                    await db.execute("UPDATE embed_cards SET channel_id=?,message_id=?,compact_post=? WHERE id=?",
                                     (channel.id, msg.id, self.compact, current["id"]))
            except discord.NotFound:
                return await error(i, "The last post is gone. Choose a channel and post a new copy.")
            except discord.HTTPException:
                return await error(i, "Discord rejected the card. Check image links and channel permissions.")
        result = ui.LayoutView(timeout=None)
        verb = "Updated" if editing else "Posted"
        result.add_item(ui.TextDisplay(f"[{verb} in #{channel.name}]({msg.jump_url}) · Saved for /embed edit."))
        await i.edit_original_response(content=None, embed=None, view=result, allowed_mentions=NO_PINGS)
        self.stop()


class Editor(Panel, ui.LayoutView):
    pass


class CompactEditor(Panel, ui.View):
    compact = True


@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
class EmbedCmd(commands.GroupCog, group_name="embed", group_description="Create and manage rounded message cards"):
    def __init__(self, bot):
        self.db = bot.db
        self.publish_lock = asyncio.Lock()

    async def interaction_check(self, interaction):
        return interaction.permissions.manage_messages

    async def names(self, interaction: discord.Interaction, current: str):
        rows = await self.db.fetchall(
            "SELECT name FROM embed_cards WHERE guild_id=? AND instr(lower(name), ?) ORDER BY name LIMIT 25",
            (interaction.guild_id, current.lower()))
        return [app_commands.Choice(name=r["name"], value=r["name"]) for r in rows]

    async def open_editor(self, i, name):
        row = await self.db.fetchone("SELECT * FROM embed_cards WHERE guild_id=? AND name=?",
                                     (i.guild_id, name.strip()))
        if not row:
            return await error(i, "No saved card by that name. Try /embed list.")
        panel = build_editor(i.user, i.guild, row)
        await i.response.send_message(ephemeral=True, **panel.payload())

    @app_commands.command(name="create", description="Start a new card in the private editor")
    async def create(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 48]):
        name = name.strip()
        if not name or not name.isprintable() or any(c in name for c in "{}`"):
            return await error(interaction, "Choose a short name such as welcome or prices.")
        try:
            await self.db.execute("INSERT INTO embed_cards (guild_id,name) VALUES (?,?)",
                                  (interaction.guild_id, name))
        except sqlite3.IntegrityError:
            return await error(interaction, "That name is taken. Use /embed edit.")
        await self.open_editor(interaction, name)

    @app_commands.command(name="edit", description="Preview, edit or post a saved card")
    @app_commands.autocomplete(name=names)
    async def edit(self, interaction: discord.Interaction, name: str):
        await self.open_editor(interaction, name)

    @app_commands.command(name="list", description="Show saved cards and their latest posts")
    async def list_cards(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        rows = await self.db.fetchall(
            "SELECT name,channel_id,message_id FROM embed_cards WHERE guild_id=? ORDER BY name LIMIT 16 OFFSET ?",
            (interaction.guild_id, (page-1)*15))
        lines = ["### Saved cards"]
        for r in rows[:15]:
            label = "`{embed:" + r["name"] + "}`"
            if r["message_id"]:
                url = f"https://discord.com/channels/{interaction.guild_id}/{r['channel_id']}/{r['message_id']}"
                label += f" · [Last post]({url})"
            lines.append(label)
        if not rows:
            lines.append("No cards on this page. Use /embed create to start.")
        if len(rows)>15:
            lines.append(f"-# More on page {page+1}")
        view = ui.LayoutView(timeout=None)
        view.add_item(ui.Container(ui.TextDisplay("\n".join(lines))))
        await interaction.response.send_message(view=view, ephemeral=True, allowed_mentions=NO_PINGS)

    @app_commands.command(name="delete", description="Delete a saved card. Existing posts stay in their channels.")
    @app_commands.autocomplete(name=names)
    async def delete(self, interaction: discord.Interaction, name: str, confirm: bool):
        if not confirm:
            return await error(interaction, "Nothing deleted. Choose confirm to remove the saved card.")
        async with self.db.conn.execute("DELETE FROM embed_cards WHERE guild_id=? AND name=?",
                                        (interaction.guild_id, name.strip())) as cur:
            removed = cur.rowcount
        await self.db.conn.commit()
        await interaction.response.send_message("Saved card deleted." if removed else "Card not found.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(EmbedCmd(bot))
