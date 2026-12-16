import logging
import os

import discord
from utils.spacing import spaced

log = logging.getLogger("amaya.monitoring")

FORM_BUTTON_ID = "monitor_form"
MODAL_ID = "monitor_form_modal"


def admin_mentions(channel):
    """Restrict notifications to configured recipients in the destination server."""
    guild = channel.guild
    users, roles = [], []
    for key, lookup, targets in (
        ("MONITORING_ADMIN_IDS", guild.get_member, users),
        ("MONITORING_ADMIN_ROLE_IDS", guild.get_role, roles),
    ):
        for raw in dict.fromkeys(os.getenv(key, "").replace(",", " ").split()):
            target = lookup(int(raw)) if raw.isdecimal() else None
            if not target or target.id == guild.id or not channel.permissions_for(target).view_channel:
                log.warning("Skipped unavailable monitoring recipient in %s", key)
                continue
            if targets is roles and not (target.mentionable or channel.permissions_for(guild.me).mention_everyone):
                log.warning("Monitoring role is not mentionable")
                continue
            targets.append(target)
    content = " ".join(t.mention for t in roles + users)
    allowed = discord.AllowedMentions(everyone=False, roles=roles or False,
                                      users=users or False, replied_user=False)
    return content or None, allowed


class MonitoringModal(discord.ui.Modal, title="Monitoring Form"):
    def __init__(self, delivery_id=None):
        super().__init__(custom_id=f"{MODAL_ID}:{delivery_id}" if delivery_id else MODAL_ID)
        self.delivery_id = delivery_id
        for title in ("Item Name", "Item's Email/Number", "Solo or Shared",
                      "Device Type and Brand", "Username"):
            self.add_item(discord.ui.Label(text=title, component=discord.ui.TextInput(max_length=100)))

    def submission_layout(self, user, mentions):
        view = discord.ui.LayoutView(timeout=None)
        if mentions:
            view.add_item(discord.ui.TextDisplay(mentions))
        lines = ["### New Monitoring Form"]
        for field in self.children:
            answer = spaced(discord.utils.escape_markdown(field.component.value))
            lines.extend((f"**{field.text}**", discord.utils.escape_mentions(answer)))
        lines.extend(("**Submitted by**", f"**{user.mention}**"))
        timestamp = discord.utils.format_dt(discord.utils.utcnow(), style="f")
        view.add_item(discord.ui.Container(
            discord.ui.TextDisplay("\n".join(lines)),
            discord.ui.TextDisplay(f"-# User ID: {user.id} • {timestamp}"),
        ))
        return view

    async def on_submit(self, interaction: discord.Interaction):
        channel_id = os.getenv("MONITORING_CHANNEL_ID", "")
        if not channel_id.isdecimal():
            return await interaction.response.send_message(
                "Monitoring isn't set up yet. Please open a ticket.", ephemeral=True)

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            channel = await interaction.client.fetch_channel(int(channel_id))
            if (not isinstance(channel, discord.TextChannel)
                    or channel.permissions_for(channel.guild.default_role).view_channel):
                raise ValueError("Monitoring requires a private staff channel")
            content, allowed = admin_mentions(channel)
            await channel.send(view=self.submission_layout(interaction.user, content),
                               allowed_mentions=allowed)
        except (discord.HTTPException, ValueError):
            log.exception("Monitoring form send failed")
            return await interaction.followup.send(
                "Couldn't submit your form. Please open a ticket.", ephemeral=True)
        if self.delivery_id:
            await interaction.client.get_cog("Warranty").record_form(
                self.delivery_id, interaction.user.id, channel.guild.id, interaction.created_at.timestamp())
        await interaction.followup.send("Monitoring form submitted. Thank you.", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.error("❌ Monitoring modal error: %s", error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "❌ Couldn't submit your form. Please open a ticket."
            )


class MonitorFormButton(discord.ui.Button):
    def __init__(self, emoji: str = "📝"):
        super().__init__(
            label="submit monitoring form",
            emoji=emoji,
            style=discord.ButtonStyle.secondary,
            custom_id=FORM_BUTTON_ID,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(MonitoringModal(interaction.message.id))


class MonitorFormView(discord.ui.View):
    """Registered once at startup so the button keeps working in old DMs."""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(MonitorFormButton())
