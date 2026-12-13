"""Order queue: /queue posts an order confirmation in the queue channel and
replies in the current channel with a button that jumps to it."""
from __future__ import annotations

import re

import discord
from discord import app_commands
from discord.ext import commands

PAYMENT_METHODS = ["gcash", "maya", "maribank", "bank transfer", "paypal"]
BLANK = "⠀"  # braille blank: keeps the empty first/last lines and leading spaces
MENTION_RE = re.compile(r"<@!?(\d+)>")


def can_queue(member: discord.Member, staff_role_id: int | None) -> bool:
    perms = member.guild_permissions
    if perms.administrator or perms.manage_messages or perms.manage_channels:
        return True
    return staff_role_id is not None and any(r.id == staff_role_id for r in member.roles)


def format_price(price: str) -> str:
    price = price.strip()
    return f"₱{price}" if re.fullmatch(r"[\d,.]+", price) else price


def build_confirmation(source: discord.abc.GuildChannel, item: str, quantity: str,
                       payment: str | None, price: str | None, deliver_to: str) -> str:
    lines = [
        BLANK,
        "         **order confirmation** ",
        f"  •    **[queued]({source.jump_url}) ；{quantity}．{item}**",
    ]
    paid = "，".join(p for p in (payment, format_price(price) if price else None) if p)
    if paid:
        lines.append(f"  •    paid by―  {paid}")
    lines.append(f"  •    deliver to〝{deliver_to}")
    lines.append(BLANK)
    return "\n".join(lines)


class Queue(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db

    async def staff_role_id(self, guild_id: int) -> int | None:
        row = await self.db.fetchone("SELECT staff_role_id FROM ticket_config WHERE guild_id = ?", (guild_id,))
        return row["staff_role_id"] if row else None

    @app_commands.command(name="queuechannel", description="Set the channel where order confirmations are posted")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def queuechannel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await self.db.execute(
            """INSERT INTO queue_config (guild_id, channel_id) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id""",
            (interaction.guild_id, channel.id))
        await interaction.response.send_message(f"Order confirmations will be posted in {channel.mention}.",
                                                ephemeral=True)

    @app_commands.command(name="queue", description="Add an item to the order queue")
    @app_commands.guild_only()
    @app_commands.describe(item="Item name, e.g. dekor", quantity="Quantity — numbers or text, e.g. 4 or 1 month",
                           payment="Payment method", price="Price, e.g. 766 (₱ is added automatically)",
                           deliver_to="Who to deliver to — type @ to mention one or more people")
    async def queue(self, interaction: discord.Interaction, item: app_commands.Range[str, 1, 200],
                    quantity: app_commands.Range[str, 1, 100], deliver_to: app_commands.Range[str, 1, 500],
                    payment: app_commands.Range[str, 1, 100] | None = None,
                    price: app_commands.Range[str, 1, 50] | None = None):
        if not can_queue(interaction.user, await self.staff_role_id(interaction.guild_id)):
            return await interaction.response.send_message("Only staff can add orders to the queue.", ephemeral=True)
        cfg = await self.db.fetchone("SELECT channel_id FROM queue_config WHERE guild_id = ?", (interaction.guild_id,))
        queue_channel = interaction.guild.get_channel(cfg["channel_id"]) if cfg else None
        if not isinstance(queue_channel, discord.TextChannel):
            return await interaction.response.send_message(
                "The queue channel isn't set. An admin can set it with `/queuechannel`.", ephemeral=True)

        content = build_confirmation(interaction.channel, item, quantity, payment, price, deliver_to)
        pinged = [discord.Object(id=int(i)) for i in MENTION_RE.findall(deliver_to)]
        try:
            msg = await queue_channel.send(content, allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=pinged or False))
        except discord.Forbidden:
            return await interaction.response.send_message(
                f"I can't post in {queue_channel.mention}. Check my permissions there.", ephemeral=True)

        await self.db.execute(
            """INSERT INTO queue_orders (guild_id, source_channel_id, message_id, item, quantity, payment, price,
               deliver_to, added_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (interaction.guild_id, interaction.channel_id, msg.id, item, quantity, payment, price, deliver_to,
             interaction.user.id))

        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="View Order List", url=msg.jump_url))
        await interaction.response.send_message("Order confirmation added to the queue.", view=view)

    @queue.autocomplete("payment")
    async def payment_ac(self, interaction: discord.Interaction, current: str):
        options = [m for m in PAYMENT_METHODS if current.lower() in m]
        if current and current.lower() not in PAYMENT_METHODS:
            options.append(current)  # allow typing something else
        return [app_commands.Choice(name=m, value=m) for m in options][:25]


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Queue(bot))
