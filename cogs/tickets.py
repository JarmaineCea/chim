"""Ticket system.

- A panel of buttons (one per ticket type, e.g. order / report / other).
- Each button can open a form (up to 5 questions) before the ticket is made.
- Each type sends its channels to its own category.
- Closing posts a summary + HTML transcript to the transcript channel (with an
  Edit Reason button) and DMs a copy to the person who opened it.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

import discord
from discord import app_commands
from discord.ext import commands

from utils.spacer import widen
from utils.transcript import build_transcript

log = logging.getLogger("tickets")
TICKET_SUFFIX_RE = re.compile(r"[.．]([^.]*)$")


def _clean_channel_part(value: str) -> str:
    value = re.sub(r"[^a-z0-9-]+", "-", value.casefold()).strip("-")
    return re.sub(r"-{2,}", "-", value)


def renamed_ticket_channel(before_dot: str, after_dot: str | None = None) -> str | None:
    """Build a ticket name as either one label or two dot-separated labels."""
    before_dot = before_dot.strip()
    after_dot = after_dot.strip() if after_dot else ""

    # Keep the two-field format (for example, 1000．vp), while also allowing
    # a complete dotted name to be pasted into the first field.
    if not after_dot:
        separator = re.search(r"[.．]", before_dot)
        if separator:
            before_dot, after_dot = before_dot[:separator.start()], before_dot[separator.end():]

    before = _clean_channel_part(before_dot)
    if not after_dot:
        return before[:100] or None

    after = _clean_channel_part(after_dot)
    if not before or not after:
        return None

    # Discord channel names have a 100-character maximum.
    available = 99  # one character is reserved for the fullwidth dot
    if len(before) + len(after) > available:
        before = before[: max(1, available - len(after))]
        after = after[: available - len(before)]
    return f"{before}．{after}"



MAX_TYPES = 25
OPEN_COLOUR = 0xFEE3FF          # accent colour of the "ticket opened" card
NAME_SEP = "\uff0e"            # fullwidth dot: channels look like order．0001
MAX_QUESTIONS = 5

# The preset that matches the order / report / other panel
PRESET = {
    "order": [
        ("discord username", "ex. jinchurikaze", True, False),
        ("item name", "ex. 1000 valorant points", True, False),
        ("quantity", "ex. 5", True, False),
        ("mode of payment", "ex. gcash", True, False),
        ("game username", "ex. milo #rah", False, False),
    ],
    "other": [
        ("discord username", "ex. jinchurikaze", True, False),
        ("concerns", "ex. partnership", True, True),
    ],
    "report": [
        ("discord username", "ex. jinchurikaze", True, False),
        ("item name", "ex. nboost", True, False),
        ("issue", "ex. revoked nboost", True, True),
        ("did you vouch us?", "no vouch = no replacement or refund", True, False),
    ],
}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:20] or "ticket"


def is_staff(member: discord.Member, staff_role_id: int | None) -> bool:
    perms = member.guild_permissions
    if perms.administrator or perms.manage_channels:
        return True
    return staff_role_id is not None and any(r.id == staff_role_id for r in member.roles)


def tickets_cog(interaction: discord.Interaction) -> "Tickets":
    return interaction.client.get_cog("Tickets")


# ---------------------------------------------------------------- buttons --
class OpenTicketButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:open:(?P<id>\d+)"):
    def __init__(self, type_id: int, label: str = "ticket", emoji: str | None = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary) -> None:
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style,
                                           custom_id=f"ticket:open:{type_id}"))
        self.type_id = type_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await tickets_cog(interaction).start_open(interaction, self.type_id)


class EditReasonButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:reason:(?P<id>\d+)"):
    def __init__(self, channel_id: int) -> None:
        super().__init__(discord.ui.Button(label="Edit Reason", style=discord.ButtonStyle.secondary,
                                           custom_id=f"ticket:reason:{channel_id}"))
        self.channel_id = channel_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = tickets_cog(interaction)
        config = await cog.get_config(interaction.guild_id)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            return await interaction.response.send_message("Only staff can edit the reason.", ephemeral=True)
        row = await cog.db.fetchone("SELECT * FROM tickets WHERE channel_id = ?", (self.channel_id,))
        if not row:
            return await interaction.response.send_message("I can't find that ticket anymore.", ephemeral=True)
        await interaction.response.send_modal(EditReasonModal(cog, self.channel_id, row["reason"]))


class ClaimButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:claim"):
    def __init__(self) -> None:
        super().__init__(discord.ui.Button(label="Claim", style=discord.ButtonStyle.secondary,
                                           custom_id="ticket:claim"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await tickets_cog(interaction).claim_ticket(interaction)


class CloseButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:close"):
    def __init__(self) -> None:
        super().__init__(discord.ui.Button(label="Close", style=discord.ButtonStyle.secondary,
                                           custom_id="ticket:close"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        config = await tickets_cog(interaction).get_config(interaction.guild_id)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            return await interaction.response.send_message("Only staff and admins can close tickets.", ephemeral=True)
        await interaction.response.send_message("Close this ticket?", view=ConfirmCloseView(), ephemeral=True)


class ConfirmCloseView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=60)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.secondary)
    async def confirm(self, interaction: discord.Interaction, _):
        await tickets_cog(interaction).close_ticket(interaction, None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _):
        await interaction.response.edit_message(content="Cancelled.", view=None)


class BulkCloseView(discord.ui.View):
    """Ephemeral picker for /ticket bulkclose."""

    def __init__(self, cog: "Tickets", staff: discord.Member, tickets, reason: str | None, config) -> None:
        super().__init__(timeout=300)
        self.cog, self.staff, self.tickets, self.reason, self.config = cog, staff, tickets, reason, config
        options = []
        for row, channel in tickets[:25]:
            owner = channel.guild.get_member(row["owner_id"])
            options.append(discord.SelectOption(label=channel.name[:100], value=str(channel.id),
                                                description=f"opened by {owner.display_name if owner else row['owner_id']}"[:100]))
        self.picker = discord.ui.Select(placeholder="Select tickets to close", min_values=1,
                                        max_values=len(options), options=options)
        self.picker.callback = self._picked
        self.add_item(self.picker)
        self.close_selected.label = "Close selected"
        self.close_all.label = f"Close all {len(tickets)}"

    async def _picked(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

    @discord.ui.button(label="Close selected", style=discord.ButtonStyle.secondary, row=1)
    async def close_selected(self, interaction: discord.Interaction, _):
        ids = {int(v) for v in self.picker.values}
        if not ids:
            return await interaction.response.send_message("Pick at least one ticket first.", ephemeral=True)
        await self._run(interaction, [ch for _, ch in self.tickets if ch.id in ids])

    @discord.ui.button(label="Close all", style=discord.ButtonStyle.secondary, row=1)
    async def close_all(self, interaction: discord.Interaction, _):
        await self._run(interaction, [ch for _, ch in self.tickets])

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=1)
    async def cancel(self, interaction: discord.Interaction, _):
        self.stop()
        await interaction.response.edit_message(content="Cancelled.", view=None)

    async def _run(self, interaction: discord.Interaction, channels: list[discord.TextChannel]) -> None:
        self.stop()
        await interaction.response.edit_message(content=f"Closing {len(channels)} ticket(s)…", view=None)
        done = 0
        for ch in channels:
            if not await self.cog.open_ticket_row(ch.id):
                continue  # already closed by someone else
            try:
                await ch.send("closing ticket and saving the transcript…")
            except discord.HTTPException:
                pass
            await self.cog.finish_close(ch, self.staff, self.reason, self.config, delay=1)
            done += 1
        await interaction.edit_original_response(content=f"Closed {done} ticket(s). Transcripts are in the transcript channel.")


# ----------------------------------------------------------------- modals --
class TicketFormModal(discord.ui.Modal):
    def __init__(self, cog: "Tickets", ttype, questions) -> None:
        super().__init__(title=ttype["label"][:45], timeout=900)
        self.cog, self.ttype = cog, ttype
        self.fields: list[tuple[str, discord.ui.TextInput]] = []
        for q in questions[:MAX_QUESTIONS]:
            ti = discord.ui.TextInput(
                label=q["label"][:45],
                placeholder=(q["placeholder"] or "")[:100] or None,
                required=bool(q["required"]),
                style=discord.TextStyle.paragraph if q["long"] else discord.TextStyle.short,
                max_length=1000 if q["long"] else 200,
            )
            self.add_item(ti)
            self.fields.append((q["label"], ti))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        answers = [(label, ti.value.strip()) for label, ti in self.fields]
        await self.cog.create_ticket(interaction, self.ttype, answers)


class EditReasonModal(discord.ui.Modal, title="Edit reason"):
    def __init__(self, cog: "Tickets", channel_id: int, current: str | None) -> None:
        super().__init__()
        self.cog, self.channel_id = cog, channel_id
        self.reason = discord.ui.TextInput(label="Reason", default=current, max_length=500,
                                           style=discord.TextStyle.paragraph)
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.db.execute("UPDATE tickets SET reason = ? WHERE channel_id = ?",
                                  (self.reason.value.strip(), self.channel_id))
        row = await self.cog.db.fetchone("SELECT * FROM tickets WHERE channel_id = ?", (self.channel_id,))
        filename = interaction.message.attachments[0].filename if interaction.message.attachments else None
        await interaction.response.edit_message(
            view=await self.cog.closed_layout(row, filename=filename, edit_button=True))


# -------------------------------------------------------------------- cog --
@app_commands.guild_only()
class Tickets(commands.GroupCog, group_name="ticket", group_description="Ticket system"):
    type_group = app_commands.Group(name="type", description="Ticket types (the panel buttons)",
                                    default_permissions=discord.Permissions(manage_guild=True))
    question_group = app_commands.Group(name="question", description="Form questions for a ticket type",
                                        default_permissions=discord.Permissions(manage_guild=True))

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db
        self._lock = asyncio.Lock()

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(OpenTicketButton, EditReasonButton, ClaimButton, CloseButton)

    # ---------- data helpers ----------
    async def get_config(self, guild_id: int):
        return await self.db.fetchone("SELECT * FROM ticket_config WHERE guild_id = ?", (guild_id,))

    async def get_type(self, guild_id: int, name: str):
        return await self.db.fetchone("SELECT * FROM ticket_types WHERE guild_id = ? AND name = ?",
                                      (guild_id, name.lower().strip()))

    async def get_types(self, guild_id: int):
        return await self.db.fetchall("SELECT * FROM ticket_types WHERE guild_id = ? ORDER BY id", (guild_id,))

    async def get_questions(self, type_id: int):
        return await self.db.fetchall("SELECT * FROM ticket_questions WHERE type_id = ? ORDER BY id", (type_id,))

    async def open_ticket_row(self, channel_id: int):
        return await self.db.fetchone("SELECT * FROM tickets WHERE channel_id = ? AND closed = 0", (channel_id,))

    async def build_panel_view(self, guild_id: int) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        for t in await self.get_types(guild_id):
            view.add_item(OpenTicketButton(t["id"], t["label"], t["emoji"], discord.ButtonStyle.secondary))
        return view

    async def refresh_panels(self, guild: discord.Guild) -> int:
        """Update every posted panel after types change. Returns how many were updated."""
        view = await self.build_panel_view(guild.id)
        updated = 0
        for p in await self.db.fetchall("SELECT * FROM ticket_panels WHERE guild_id = ?", (guild.id,)):
            channel = guild.get_channel(p["channel_id"])
            try:
                msg = await channel.fetch_message(p["message_id"])
                await msg.edit(view=view)
                updated += 1
            except (AttributeError, discord.NotFound):
                await self.db.execute("DELETE FROM ticket_panels WHERE message_id = ?", (p["message_id"],))
            except discord.Forbidden:
                pass  # can't see that channel anymore
        return updated

    async def closed_layout(self, t, *, filename: str | None = None,
                            edit_button: bool = False) -> discord.ui.LayoutView:
        """The 'ticket closed' card used in the transcript channel and the DM."""
        ttype = await self.db.fetchone("SELECT label FROM ticket_types WHERE id = ?", (t["type_id"],)) if t["type_id"] else None
        lines = [
            "### ticket closed",
            f"• **ticket id:** {t['number']:04d}",
            f"• **type:** {ttype['label'] if ttype else 'unknown'}",
            f"• **opened by:** <@{t['owner_id']}>",
            f"• **closed by:** " + (f"<@{t['closed_by']}>" if t["closed_by"] else "unknown"),
            f"• **claimed by:** " + (f"<@{t['claimed_by']}>" if t["claimed_by"] else "not claimed"),
            f"• **opened:** " + (f"<t:{t['opened_ts']}:f>" if t["opened_ts"] else "unknown"),
            f"• **closed:** " + (f"<t:{t['closed_ts']}:f>" if t["closed_ts"] else "unknown"),
            f"• **reason:** {t['reason'] or 'no reason specified'}",
        ]
        container = discord.ui.Container(discord.ui.TextDisplay("\n".join(lines)))
        if filename:
            container.add_item(discord.ui.File(f"attachment://{filename}"))
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(container)
        if edit_button:
            view.add_item(discord.ui.ActionRow(EditReasonButton(t["channel_id"])))
        return view

    # ---------- opening ----------
    async def start_open(self, interaction: discord.Interaction, type_id: int) -> None:
        config = await self.get_config(interaction.guild_id)
        ttype = await self.db.fetchone("SELECT * FROM ticket_types WHERE id = ? AND guild_id = ?",
                                       (type_id, interaction.guild_id))
        if not config or not ttype:
            return await interaction.response.send_message(
                "This ticket button isn't set up. Please tell a staff member.", ephemeral=True)

        questions = await self.get_questions(type_id)
        if questions:
            await interaction.response.send_modal(TicketFormModal(self, ttype, questions))
        else:
            await self.create_ticket(interaction, ttype, [])

    async def create_ticket(self, interaction: discord.Interaction, ttype, answers: list[tuple[str, str]]) -> None:
        guild, user = interaction.guild, interaction.user
        await interaction.response.defer(ephemeral=True, thinking=True)
        config = await self.get_config(guild.id)

        async with self._lock:  # keeps ticket numbers unique
            await self.db.execute("UPDATE ticket_config SET counter = counter + 1 WHERE guild_id = ?", (guild.id,))
            number = (await self.get_config(guild.id))["counter"]

            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                user: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                  attach_files=True, read_message_history=True),
                guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True,
                                                      read_message_history=True, embed_links=True, attach_files=True),
            }
            staff_role = guild.get_role(config["staff_role_id"]) if config["staff_role_id"] else None
            if staff_role:
                overwrites[staff_role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, attach_files=True, read_message_history=True)

            category = guild.get_channel(ttype["category_id"] or config["category_id"] or 0)
            if not isinstance(category, discord.CategoryChannel):
                category = None
            try:
                channel = await guild.create_text_channel(
                    name=f"{slug(ttype['name'])}{NAME_SEP}{number:04d}", category=category, overwrites=overwrites,
                    topic=f"{ttype['label']} ticket for {user} ({user.id})", reason=f"Ticket opened by {user}")
            except discord.Forbidden:
                return await interaction.followup.send(
                    "I don't have permission to create the ticket channel. Please tell a staff member.", ephemeral=True)
            except discord.HTTPException:
                # usually: the category is full (50 channels max) — fall back to no category
                channel = await guild.create_text_channel(
                    name=f"{slug(ttype['name'])}{NAME_SEP}{number:04d}", overwrites=overwrites,
                    topic=f"{ttype['label']} ticket for {user} ({user.id})", reason=f"Ticket opened by {user}")

            await self.db.execute(
                "INSERT INTO tickets (channel_id, guild_id, owner_id, number, type_id, opened_ts) VALUES (?, ?, ?, ?, ?, ?)",
                (channel.id, guild.id, user.id, number, ttype["id"], int(time.time())))

        embed = discord.Embed(colour=OPEN_COLOUR)
        for label, value in answers:
            embed.add_field(name=label, value=value or "N/A", inline=False)
        if not answers:
            embed.description = "a staff member will be with you soon."
        ping = f"{user.mention} {staff_role.mention}" if staff_role else user.mention
        view = discord.ui.View(timeout=None)
        view.add_item(ClaimButton())
        view.add_item(CloseButton())
        await channel.send(content=ping, embed=embed, view=view, file=widen(embed),
                           allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        await interaction.followup.send(f"Your ticket has been created: {channel.mention}", ephemeral=True)

    # ---------- claim / close ----------
    async def claim_ticket(self, interaction: discord.Interaction) -> None:
        ticket = await self.open_ticket_row(interaction.channel_id)
        config = await self.get_config(interaction.guild_id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open ticket.", ephemeral=True)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            return await interaction.response.send_message("Only staff can claim tickets.", ephemeral=True)
        if ticket["claimed_by"]:
            return await interaction.response.send_message(f"Already claimed by <@{ticket['claimed_by']}>.", ephemeral=True)
        await self.db.execute("UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
                              (interaction.user.id, interaction.channel_id))
        view = discord.ui.LayoutView()
        view.add_item(discord.ui.Container(discord.ui.TextDisplay(
            f"{interaction.user.mention} has claimed this ticket.")))
        await interaction.response.send_message(view=view, allowed_mentions=discord.AllowedMentions.none())

    async def close_ticket(self, interaction: discord.Interaction, reason: str | None) -> None:
        channel = interaction.channel
        ticket = await self.open_ticket_row(channel.id)
        config = await self.get_config(interaction.guild_id)
        if not ticket:
            return await interaction.response.send_message("This isn't an open ticket.", ephemeral=True)
        staff_id = config["staff_role_id"] if config else None
        if not is_staff(interaction.user, staff_id):
            return await interaction.response.send_message("Only staff and admins can close tickets.", ephemeral=True)

        if interaction.message is not None and interaction.message.flags.ephemeral:
            # pressed "Close" on the confirm prompt
            await interaction.response.edit_message(content="Closing…", view=None)
            await channel.send("closing ticket and saving the transcript…")
        else:
            await interaction.response.send_message("closing ticket and saving the transcript…")
        await self.finish_close(channel, interaction.user, reason, config, delay=5)

    async def finish_close(self, channel: discord.TextChannel, closer: discord.Member, reason: str | None,
                           config, *, delay: float) -> None:
        """Mark closed, post transcript + DM, then delete the channel."""
        await self.db.execute(
            "UPDATE tickets SET closed = 1, closed_by = ?, closed_ts = ?, reason = ? WHERE channel_id = ?",
            (closer.id, int(time.time()), reason, channel.id))
        ticket = await self.db.fetchone("SELECT * FROM tickets WHERE channel_id = ?", (channel.id,))
        guild = channel.guild
        opener = guild.get_member(ticket["owner_id"])
        if opener is None:
            try:
                opener = await self.bot.fetch_user(ticket["owner_id"])
            except discord.HTTPException:
                opener = None
        filename = f"transcript-{ticket['number']:04d}.html"

        # Transcript channel: summary card + file + Edit Reason button
        log_channel = guild.get_channel(config["log_channel_id"]) if config and config["log_channel_id"] else None
        if log_channel:
            try:
                file = await build_transcript(channel, opener=opener, closed_by=closer, filename=filename)
                view = await self.closed_layout(ticket, filename=filename, edit_button=True)
                msg = await log_channel.send(view=view, file=file, allowed_mentions=discord.AllowedMentions.none())
                await self.db.execute(
                    "UPDATE tickets SET transcript_channel_id = ?, transcript_message_id = ? WHERE channel_id = ?",
                    (log_channel.id, msg.id, channel.id))
            except discord.HTTPException as e:
                log.warning("Couldn't post transcript: %s", e)

        # DM copy for the opener
        if opener:
            try:
                file = await build_transcript(channel, opener=opener, closed_by=closer, filename=filename)
                view = await self.closed_layout(ticket, filename=filename)
                view.children[0].add_item(discord.ui.TextDisplay(f"-# from {guild.name}"))
                await opener.send(view=view, file=file)
            except discord.HTTPException:
                pass  # DMs closed

        await asyncio.sleep(delay)
        try:
            await channel.delete(reason=f"Ticket closed by {closer}")
        except discord.HTTPException:
            pass

    # ================================================== slash commands ====
    async def _type_ac(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{t['label']} ({t['name']})"[:100], value=t["name"])
                for t in await self.get_types(interaction.guild_id)
                if current.lower() in t["name"] or current.lower() in t["label"].lower()][:25]

    @app_commands.command(name="setup", description="Set the staff role, transcript channel and default category")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(staff_role="Role that can see, claim and close tickets",
                           transcript_channel="Where closed-ticket logs and transcripts are posted",
                           default_category="Category for ticket types that don't have their own")
    async def setup_cmd(self, interaction: discord.Interaction, staff_role: discord.Role,
                        transcript_channel: discord.TextChannel,
                        default_category: discord.CategoryChannel | None = None):
        await self.db.execute(
            """INSERT INTO ticket_config (guild_id, category_id, staff_role_id, log_channel_id) VALUES (?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET category_id = excluded.category_id,
                 staff_role_id = excluded.staff_role_id, log_channel_id = excluded.log_channel_id""",
            (interaction.guild_id, default_category.id if default_category else None, staff_role.id, transcript_channel.id))
        types = await self.get_types(interaction.guild_id)
        next_step = ("Next: `/ticket preset` to add order / report / other, or `/ticket type add`."
                     if not types else "Post the panel with `/ticket panel`.")
        await interaction.response.send_message(
            f"✅ Saved. Staff: {staff_role.mention} · Transcripts: {transcript_channel.mention}\n{next_step}",
            ephemeral=True)

    @app_commands.command(name="preset", description="Create the order / report / other ticket types with their forms")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(order_category="Category for order tickets", report_category="Category for report tickets",
                           other_category="Category for other tickets")
    async def preset(self, interaction: discord.Interaction,
                     order_category: discord.CategoryChannel | None = None,
                     report_category: discord.CategoryChannel | None = None,
                     other_category: discord.CategoryChannel | None = None):
        cats = {"order": order_category, "report": report_category, "other": other_category}
        made, skipped = [], []
        for name, questions in PRESET.items():
            if await self.get_type(interaction.guild_id, name):
                skipped.append(name)
                continue
            type_id = await self.db.execute(
                "INSERT INTO ticket_types (guild_id, name, label, style, category_id) VALUES (?, ?, ?, 'secondary', ?)",
                (interaction.guild_id, name, name, cats[name].id if cats[name] else None))
            for label, placeholder, required, long in questions:
                await self.db.execute(
                    "INSERT INTO ticket_questions (type_id, label, placeholder, required, long) VALUES (?, ?, ?, ?, ?)",
                    (type_id, label, placeholder, int(required), int(long)))
            made.append(name)
        await self.refresh_panels(interaction.guild)
        msg = f"Created: {', '.join(made) or 'nothing'}."
        if skipped:
            msg += f" Already existed (left unchanged): {', '.join(skipped)}."
        await interaction.response.send_message(msg + " Post the buttons with `/ticket panel`.", ephemeral=True)

    @app_commands.command(name="panel", description="Post the ticket buttons in a channel")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(channel="Where to post the buttons",
                           message="Optional text above the buttons (use \\n for new lines). Leave empty for buttons only.",
                           title="Optional embed title (only used with a message)")
    async def panel(self, interaction: discord.Interaction, channel: discord.TextChannel,
                    message: str | None = None, title: str | None = None):
        if not await self.get_config(interaction.guild_id):
            return await interaction.response.send_message("Run `/ticket setup` first.", ephemeral=True)
        if not await self.get_types(interaction.guild_id):
            return await interaction.response.send_message(
                "There are no ticket types yet. Run `/ticket preset` or `/ticket type add` first.", ephemeral=True)
        view = await self.build_panel_view(interaction.guild_id)
        text = message.replace("\\n", "\n") if message else None
        if text and title:
            text = f"**{title}**\n{text}"
        try:
            msg = await channel.send(content=text, view=view) if text else await channel.send(view=view)
        except discord.Forbidden:
            return await interaction.response.send_message(f"I can't post in {channel.mention}.", ephemeral=True)
        except discord.HTTPException:
            return await interaction.response.send_message(
                "Discord rejected a button. One of the ticket types probably has an invalid emoji: "
                "fix it with `/ticket type edit`.", ephemeral=True)
        await self.db.execute("INSERT INTO ticket_panels (message_id, channel_id, guild_id) VALUES (?, ?, ?)",
                              (msg.id, channel.id, interaction.guild_id))
        await interaction.response.send_message(f"Panel posted in {channel.mention}.", ephemeral=True)

    @app_commands.command(name="refresh", description="Update all posted panels with the current buttons")
    @app_commands.default_permissions(manage_guild=True)
    async def refresh(self, interaction: discord.Interaction):
        n = await self.refresh_panels(interaction.guild)
        await interaction.response.send_message(f"Updated {n} panel(s).", ephemeral=True)

    @app_commands.command(name="settings", description="Show the ticket settings")
    @app_commands.default_permissions(manage_guild=True)
    async def settings(self, interaction: discord.Interaction):
        await self.send_settings(interaction)

    async def send_settings(self, interaction: discord.Interaction):
        config = await self.get_config(interaction.guild_id)
        if not config:
            return await interaction.response.send_message("Run `/ticket setup` first.", ephemeral=True)
        e = discord.Embed(title="Ticket settings", colour=discord.Colour.blurple())
        e.add_field(name="Staff role", value=f"<@&{config['staff_role_id']}>" if config["staff_role_id"] else "None")
        e.add_field(name="Transcript channel", value=f"<#{config['log_channel_id']}>" if config["log_channel_id"] else "None")
        e.add_field(name="Default category", value=f"<#{config['category_id']}>" if config["category_id"] else "None")
        for t in await self.get_types(interaction.guild_id):
            qs = await self.get_questions(t["id"])
            cat = f"<#{t['category_id']}>" if t["category_id"] else "default category"
            q_text = "\n".join(f"{i}. {q['label']}{'' if q['required'] else ' (optional)'}"
                               for i, q in enumerate(qs, 1)) or "No form"
            e.add_field(name=f"{t['emoji'] or ''} {t['label']} · `{t['name']}`".strip(),
                        value=f"→ {cat}\n{q_text}"[:1024], inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="close", description="Close the current ticket")
    async def close_cmd(self, interaction: discord.Interaction, reason: str | None = None):
        await self.close_ticket(interaction, reason)

    @app_commands.command(name="bulkclose", description="Close several open tickets at once")
    @app_commands.default_permissions(manage_channels=True)
    async def bulkclose(self, interaction: discord.Interaction):
        config = await self.get_config(interaction.guild_id)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            return await interaction.response.send_message("Only staff and admins can close tickets.", ephemeral=True)
        rows = await self.db.fetchall("SELECT * FROM tickets WHERE guild_id = ? AND closed = 0 ORDER BY number",
                                      (interaction.guild_id,))
        tickets = [(r, ch) for r in rows if isinstance(ch := interaction.guild.get_channel(r["channel_id"]), discord.TextChannel)]
        # forget tickets whose channel was deleted by hand
        for r in rows:
            if not interaction.guild.get_channel(r["channel_id"]):
                await self.db.execute("UPDATE tickets SET closed = 1 WHERE channel_id = ?", (r["channel_id"],))
        if not tickets:
            return await interaction.response.send_message("There are no open tickets.", ephemeral=True)
        view = BulkCloseView(self, interaction.user, tickets, None, config)
        await interaction.response.send_message(
            f"**{len(tickets)}** open ticket(s) found. Pick which to close, or close them all.",
            view=view, ephemeral=True)

    @app_commands.guild_only()
    @app_commands.command(name="rename", description="Rename the current ticket channel")
    @app_commands.describe(
        before_dot="Ticket name, or text before the dot (for example, done or 1000)",
        after_dot="Optional text after the dot (for example, vp)",
    )
    async def rename(
        self,
        interaction: discord.Interaction,
        before_dot: str,
        after_dot: str | None = None,
    ):
        # Acknowledge first so permission checks and Discord's channel edit cannot
        # leave the command showing “The application did not respond”.
        await interaction.response.defer(ephemeral=True)

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return await interaction.followup.send(
                "Use this command inside a ticket text channel.", ephemeral=True
            )

        member = interaction.user
        if not await self._shop_ticket_access(interaction):
            return
        clean_name = renamed_ticket_channel(before_dot, after_dot)
        if not clean_name:
            return await interaction.followup.send(
                "Enter a ticket name, or provide text on both sides of the dot.",
                ephemeral=True,
            )

        try:
            await asyncio.wait_for(channel.edit(name=clean_name, reason=f"Ticket renamed by {member}"), timeout=15)
        except asyncio.TimeoutError:
            return await interaction.followup.send("Check the channel before retrying. Rename timed out.", ephemeral=True)
        except discord.Forbidden:
            return await interaction.followup.send(
                "The bot needs Manage Channels permission to rename this ticket.",
                ephemeral=True,
            )
        except discord.HTTPException:
            log.exception("Discord rejected ticket rename for channel %s", channel.id)
            return await interaction.followup.send(
                "Discord couldn't rename this ticket. Please try again.",
                ephemeral=True,
            )
        except Exception:
            log.exception("Unexpected ticket rename failure for channel %s", channel.id)
            return await interaction.followup.send(
                "Something went wrong while renaming the ticket.", ephemeral=True
            )

        await interaction.followup.send(
            f" Ticket renamed to **{clean_name}**.", ephemeral=True
        )


    @app_commands.guild_only()
    @app_commands.command(name="move", description="Move this ticket to another category")
    @app_commands.describe(
        category="The category to move this ticket into",
        sync_permissions="Use the destination category's permissions instead of preserving current access",
    )
    async def move(
        self,
        interaction: discord.Interaction,
        category: discord.CategoryChannel,
        sync_permissions: bool = False,
    ):
        await interaction.response.defer(ephemeral=True)

        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or guild is None:
            return await interaction.followup.send(
                "Use this command inside a ticket text channel.", ephemeral=True
            )

        if category.guild.id != guild.id:
            return await interaction.followup.send(
                "Choose a category from this server.", ephemeral=True
            )

        member = interaction.user
        if (
            not isinstance(member, discord.Member)
            or not channel.permissions_for(member).manage_channels
        ):
            return await interaction.followup.send(
                "You need Manage Channels permission to move this ticket.",
                ephemeral=True,
            )


        if not await self._shop_ticket_access(interaction):
            return
        bot_member = guild.me
        if bot_member is None or not channel.permissions_for(bot_member).manage_channels:
            return await interaction.followup.send(
                "The bot needs Manage Channels permission to move this ticket.",
                ephemeral=True,
            )

        try:
            await channel.edit(
                category=category,
                sync_permissions=sync_permissions,
                reason=f"Ticket moved by {member}",
            )
        except discord.Forbidden:
            return await interaction.followup.send(
                "The bot needs Manage Channels permission to move this ticket.",
                ephemeral=True,
            )
        except discord.HTTPException:
            log.exception("Discord rejected ticket move for channel %s", channel.id)
            return await interaction.followup.send(
                "Discord couldn't move this ticket. Please try again.",
                ephemeral=True,
            )

        permission_note = (
            " Destination category permissions applied."
            if sync_permissions
            else " Existing ticket access permissions were preserved."
        )
        await interaction.followup.send(
            f"Ticket moved to **{category.name}**.{permission_note}",
            ephemeral=True,
        )

    async def _shop_ticket_access(self, interaction):
        channel = interaction.channel
        member = interaction.user
        manager = channel.permissions_for(member).manage_channels
        if await self.open_ticket_row(channel.id):
            config = await self.get_config(interaction.guild_id)
            if manager or is_staff(member, config["staff_role_id"] if config else None):
                return True
        elif manager and ("ticket" in channel.name.casefold()
                          or "ticket" in getattr(channel.category, "name", "").casefold()
                          or TICKET_SUFFIX_RE.search(channel.name)):
            return True
        await interaction.followup.send("Use this in a ticket you manage.", ephemeral=True)
        return False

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
        if not await self.open_ticket_row(interaction.channel_id):
            await interaction.response.send_message("Use this inside an open ticket.", ephemeral=True)
            return False
        config = await self.get_config(interaction.guild_id)
        if not is_staff(interaction.user, config["staff_role_id"] if config else None):
            await interaction.response.send_message("Only staff can do that.", ephemeral=True)
            return False
        return True

    # ---------- /ticket type ----------
    @type_group.command(name="add", description="Add a ticket type (a new button on the panel)")
    @app_commands.describe(name="Short id, e.g. order", category="Category its ticket channels go in",
                           label="Button text (defaults to the name)", emoji="Optional button emoji")
    async def type_add(self, interaction: discord.Interaction, name: str,
                       category: discord.CategoryChannel | None = None, label: str | None = None,
                       emoji: str | None = None):
        name = slug(name)
        if await self.get_type(interaction.guild_id, name):
            return await interaction.response.send_message(f"`{name}` already exists. Use `/ticket type edit`.", ephemeral=True)
        if len(await self.get_types(interaction.guild_id)) >= MAX_TYPES:
            return await interaction.response.send_message("You can have at most 25 ticket types.", ephemeral=True)
        await self.db.execute(
            "INSERT INTO ticket_types (guild_id, name, label, emoji, style, category_id) VALUES (?, ?, ?, ?, ?, ?)",
            (interaction.guild_id, name, (label or name)[:80], emoji, "secondary",
             category.id if category else None))
        if not await self._safe_refresh(interaction):
            await self.db.execute("DELETE FROM ticket_types WHERE guild_id = ? AND name = ?", (interaction.guild_id, name))
            return
        await interaction.response.send_message(
            f"Added **{label or name}**. Add form questions with `/ticket question add type:{name}`.", ephemeral=True)

    @type_group.command(name="edit", description="Change a ticket type's category, button text or emoji")
    @app_commands.autocomplete(type=_type_ac)
    @app_commands.describe(category="New category for its ticket channels", remove_emoji="Remove the emoji")
    async def type_edit(self, interaction: discord.Interaction, type: str,
                        category: discord.CategoryChannel | None = None, label: str | None = None,
                        emoji: str | None = None, remove_emoji: bool = False):
        t = await self.get_type(interaction.guild_id, type)
        if not t:
            return await interaction.response.send_message("No ticket type with that name.", ephemeral=True)
        new = {
            "category_id": category.id if category else t["category_id"],
            "label": (label or t["label"])[:80],
            "emoji": None if remove_emoji else (emoji or t["emoji"]),
            "style": "secondary",
        }
        await self.db.execute("UPDATE ticket_types SET category_id = ?, label = ?, emoji = ?, style = ? WHERE id = ?",
                              (new["category_id"], new["label"], new["emoji"], new["style"], t["id"]))
        if not await self._safe_refresh(interaction):
            await self.db.execute("UPDATE ticket_types SET category_id = ?, label = ?, emoji = ?, style = ? WHERE id = ?",
                                  (t["category_id"], t["label"], t["emoji"], t["style"], t["id"]))
            return
        cat = f"<#{new['category_id']}>" if new["category_id"] else "the default category"
        await interaction.response.send_message(
            f"Updated **{new['label']}**. New tickets go to {cat}. Panels refreshed.", ephemeral=True)

    @type_group.command(name="remove", description="Delete a ticket type and its button")
    @app_commands.autocomplete(type=_type_ac)
    async def type_remove(self, interaction: discord.Interaction, type: str):
        t = await self.get_type(interaction.guild_id, type)
        if not t:
            return await interaction.response.send_message("No ticket type with that name.", ephemeral=True)
        await self.db.execute("DELETE FROM ticket_types WHERE id = ?", (t["id"],))
        await self.refresh_panels(interaction.guild)
        await interaction.response.send_message(f"Removed **{t['label']}** and refreshed panels.", ephemeral=True)

    @type_group.command(name="list", description="List ticket types and their forms")
    async def type_list(self, interaction: discord.Interaction):
        await self.send_settings(interaction)

    async def _safe_refresh(self, interaction: discord.Interaction) -> bool:
        try:
            await self.build_panel_view(interaction.guild_id)
            await self.refresh_panels(interaction.guild)
            return True
        except (discord.HTTPException, ValueError, TypeError):
            await interaction.response.send_message("That emoji isn't valid. Nothing was changed.", ephemeral=True)
            await self.refresh_panels(interaction.guild)
            return False

    # ---------- /ticket question ----------
    @question_group.command(name="add", description="Add a form question to a ticket type (max 5)")
    @app_commands.autocomplete(type=_type_ac)
    @app_commands.describe(label="The question (max 45 characters)", placeholder="Grey example text, e.g. ex. gcash",
                           required="Must they answer it?", long="Use a big multi-line box")
    async def question_add(self, interaction: discord.Interaction, type: str,
                           label: app_commands.Range[str, 1, 45], placeholder: app_commands.Range[str, 0, 100] | None = None,
                           required: bool = True, long: bool = False):
        t = await self.get_type(interaction.guild_id, type)
        if not t:
            return await interaction.response.send_message("No ticket type with that name.", ephemeral=True)
        if len(await self.get_questions(t["id"])) >= MAX_QUESTIONS:
            return await interaction.response.send_message("Discord forms can have at most 5 questions.", ephemeral=True)
        await self.db.execute(
            "INSERT INTO ticket_questions (type_id, label, placeholder, required, long) VALUES (?, ?, ?, ?, ?)",
            (t["id"], label, placeholder, int(required), int(long)))
        await interaction.response.send_message(f"Added “{label}” to **{t['label']}**.", ephemeral=True)

    @question_group.command(name="remove", description="Remove a form question")
    @app_commands.autocomplete(type=_type_ac)
    async def question_remove(self, interaction: discord.Interaction, type: str, question: str):
        t = await self.get_type(interaction.guild_id, type)
        if not t:
            return await interaction.response.send_message("No ticket type with that name.", ephemeral=True)
        await self.db.execute("DELETE FROM ticket_questions WHERE id = ? AND type_id = ?",
                              (int(question) if question.isdigit() else -1, t["id"]))
        await interaction.response.send_message("Question removed.", ephemeral=True)

    @question_remove.autocomplete("question")
    async def question_ac(self, interaction: discord.Interaction, current: str):
        t = await self.get_type(interaction.guild_id, getattr(interaction.namespace, "type", "") or "")
        if not t:
            return []
        return [app_commands.Choice(name=q["label"][:100], value=str(q["id"]))
                for q in await self.get_questions(t["id"]) if current.lower() in q["label"].lower()][:25]

    @question_group.command(name="clear", description="Remove all form questions from a ticket type")
    @app_commands.autocomplete(type=_type_ac)
    async def question_clear(self, interaction: discord.Interaction, type: str):
        t = await self.get_type(interaction.guild_id, type)
        if not t:
            return await interaction.response.send_message("No ticket type with that name.", ephemeral=True)
        await self.db.execute("DELETE FROM ticket_questions WHERE type_id = ?", (t["id"],))
        await interaction.response.send_message(f"Cleared the form for **{t['label']}**.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Tickets(bot))
