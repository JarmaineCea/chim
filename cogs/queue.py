"""Order queue: /queue posts an order confirmation in the queue channel and
replies in the current channel with a button that jumps to it."""
from __future__ import annotations

import re

import discord
from utils.spacing import spaced
from discord import app_commands
from discord.ext import commands

import asyncio
import logging
import math
import os

log = logging.getLogger(__name__)
def reactions_from_env() -> list[str]:
    """Load all configured order reaction emojis."""
    raw = os.getenv("ORDER_REACTIONS", "")
    return [emoji for emoji in raw.replace(",", " ").split() if emoji]


def can_queue(member: discord.Member, staff_role_id: int | None) -> bool:
    perms = member.guild_permissions
    if perms.administrator or perms.manage_messages or perms.manage_channels:
        return True
    return staff_role_id is not None and any(r.id == staff_role_id for r in member.roles)


class Queue(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.db = bot.db
        self.status_lock = asyncio.Lock()

    async def staff_role_id(self, guild_id: int) -> int | None:
        row = await self.db.fetchone("SELECT staff_role_id FROM ticket_config WHERE guild_id = ?", (guild_id,))
        return row["staff_role_id"] if row else None

    async def order_channel_id(self, guild_id):
        cfg = await self.db.fetchone("SELECT channel_id FROM queue_config WHERE guild_id=?", (guild_id,))
        return cfg["channel_id"] if cfg else os.getenv("ORDERLIST_CHANNEL_ID")

    async def set_status(self, guild_id, message_id, status, *, message=None, channel_id=None):
        """Keep staff selections and automatic changes in order, including Discord edits."""
        key = (guild_id, message_id)
        async with self.status_lock:
            row = await self.db.fetchone("SELECT status FROM queue_orders WHERE guild_id=? AND message_id=?", key)
            if not row:
                return "Order not found."
            if row["status"] in ("cancelled", "refunded") and status not in ("cancelled", "refunded"):
                return f"Already {row['status']}."
            if row["status"] == "delivered" and status == "processing":
                return "Already delivered."
            await self.db.execute("UPDATE queue_orders SET status=? WHERE guild_id=? AND message_id=?", (status,*key))
            try:
                if message is None:
                    channel_id = channel_id or await self.order_channel_id(guild_id)
                    if not channel_id:
                        return "Queue channel unavailable."
                    channel = self.bot.get_partial_messageable(int(channel_id), guild_id=guild_id)
                    message = await channel.fetch_message(message_id)
                content = re.sub(r"\[(queued|noted|processing|delivered|cancelled|refunded)\]\(", f"[{status}](", message.content, count=1)
                view = None if status in ("cancelled", "refunded") else OrderStatus()
                await message.edit(content=content, view=view, allowed_mentions=discord.AllowedMentions.none())
            except (discord.HTTPException, ValueError, TypeError):
                log.exception("Could not refresh order confirmation %s", message_id)
                return "Status saved. Select the same status on the order post to retry."
        return ""

    async def sync_ticket_status(self, guild_id, ticket_id, status):
        orders = await self.db.fetchall(
            """SELECT message_id, order_channel_id FROM queue_orders
               WHERE guild_id=? AND source_channel_id=? AND status != ?""", (guild_id, ticket_id, status))
        for order in orders:
            warning = await self.set_status(guild_id, order["message_id"], status,
                                            channel_id=order["order_channel_id"])
            if warning:
                log.warning("Ticket %s, order %s: %s", ticket_id, order["message_id"], warning)

    @app_commands.command(name="queuechannel", description="Set the channel where order confirmations are posted")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.default_permissions(manage_guild=True)
    async def queuechannel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await self.db.execute(
            """INSERT INTO queue_config (guild_id, channel_id) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id""",
            (interaction.guild_id, channel.id))
        await interaction.response.send_message(f"Order confirmations will be posted in {channel.mention}.",
                                                ephemeral=True)

    @app_commands.command(
        name="queue",
        description="Add an item to the order queue",
    )
    @app_commands.describe(
        item="Item ordered",
        quantity="Quantity or amount (for example, 2, 1k, or 2 packs)",
        payment="Payment method",
        price="Total price paid in pesos (decimals are allowed)",
        deliver_to="Who will receive the order (defaults to you)",
    )
    @app_commands.choices(
        payment=[
            app_commands.Choice(name="gcash", value="gcash"),
            app_commands.Choice(name="maya", value="maya"),
            app_commands.Choice(name="maribank", value="maribank"),
            app_commands.Choice(name="bank transfer", value="bank transfer"),
            app_commands.Choice(name="paypal", value="paypal"),
        ]
    )
    @app_commands.guild_only()
    async def queue(
        self,
        interaction: discord.Interaction,
        item: app_commands.Range[str, 1, 200],
        quantity: str,
        payment: app_commands.Choice[str],
        price: app_commands.Range[float, 0],
        deliver_to: discord.Member = None,
    ):
        if not can_queue(interaction.user, await self.staff_role_id(interaction.guild_id)):
            return await interaction.response.send_message("Only staff can add orders.", ephemeral=True)
        channel_id = await self.order_channel_id(interaction.guild_id)
        if not channel_id:
            return await interaction.response.send_message(
                "❌ Order list channel isn't configured (`ORDERLIST_CHANNEL_ID`).",
                ephemeral=True,
            )

        try:
            order_list = interaction.guild.get_channel_or_thread(int(channel_id))
        except (ValueError, TypeError):
            order_list = None

        if not isinstance(order_list, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ The configured order list channel wasn't found. "
                "Check `ORDERLIST_CHANNEL_ID`.",
                ephemeral=True,
            )

        command_channel = interaction.channel
        if not isinstance(command_channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ This command must be used in a text channel or thread.",
                ephemeral=True,
            )

        quantity = quantity.strip()
        if not quantity or len(quantity) > 100:
            return await interaction.response.send_message(
                "Quantity must contain between 1 and 100 characters.",
                ephemeral=True,
            )
        if price < 0 or not math.isfinite(price):
            return await interaction.response.send_message(
                "Enter a valid price.", ephemeral=True
            )
        price = float(price)
        price_display = str(price)
        if price_display.endswith(".0"):
            price_display = price_display[:-2]
        # Send an immediate private acknowledgement, then replace it with the result.
        await interaction.response.send_message(
            "Adding your order to the queue...", ephemeral=True
        )
        customer = deliver_to or interaction.user
        payment_method = payment.value.lower()

        try:
            command_channel_url = (
                f"https://discord.com/channels/"
                f"{interaction.guild.id}/{interaction.channel_id}"
            )
            message = (
                "\u2800\n"
                "         **order confirmation** "
                "\n"
                f"  •    **[queued]({command_channel_url}) ；"
                f"{quantity}．{item}**\n"
                f"  •    paid by―  {payment_method}，₱{price_display}\n"
                f"  •    deliver to〝{customer.mention}\n"
                "\u2800"
            )

            # Post the order confirmation only in the configured order channel.
            sent = await order_list.send(
                content=spaced(message),
                view=OrderStatus(),
                allowed_mentions=discord.AllowedMentions(users=[customer], roles=False, everyone=False),
            )
        except discord.HTTPException:
            log.exception("Queue post failed")
            return await interaction.edit_original_response(content="Could not post the order. Check queue channel permissions.")
        try:
            await self.db.execute(
                """INSERT INTO queue_orders (guild_id, source_channel_id, message_id, item, quantity,
                payment, price, deliver_to, added_by, order_channel_id) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (interaction.guild_id, interaction.channel_id, sent.id, item, quantity, payment_method,
                 price_display, customer.mention, interaction.user.id, order_list.id))
        except Exception:
            log.exception("Queue save failed")
            try:
                await sent.delete()
            except discord.HTTPException:
                return await interaction.edit_original_response(content=f"Order posted but not saved. Check {sent.jump_url} before retrying.")
            return await interaction.edit_original_response(content="Order could not be saved. The post was removed.")
        try:
            tickets = self.bot.get_cog("Tickets")
            move_note = ""
            result = await tickets.move_queued_ticket(command_channel, quantity, item) if tickets else None
            if result is not None:
                move_note = result
                warning = await self.set_status(interaction.guild_id, sent.id, "processing", message=sent)
                if warning:
                    move_note += " " + warning
        except Exception:
            log.exception("Could not route queued ticket %s", interaction.channel_id)
            move_note = " Check the ticket category manually."
        try:
            # Move the configured sticky to the bottom after each queued order.
            self.bot.schedule_sticky_refresh(order_list, after_id=sent.id)

            for emoji in reactions_from_env():
                try:
                    await sent.add_reaction(discord.PartialEmoji.from_str(emoji))
                except (discord.HTTPException, ValueError) as err:
                    log.warning("Couldn't add reaction %r: %s", emoji, err)

            # This normal channel message remains visible in channel history.
            view = discord.ui.View()
            view.add_item(
                discord.ui.Button(
                    label="View Order List",
                    style=discord.ButtonStyle.link,
                    url=sent.jump_url,
                )
            )
            await command_channel.send(
                "Order confirmation added to the queue.",
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )

            await interaction.edit_original_response(
                content="Order added to the queue." + move_note
            )

        except discord.HTTPException:
            log.exception("Queue receipt failed")
            await interaction.edit_original_response(content=f"Order saved at {sent.jump_url}. Receipt failed. Do not submit again." + move_note)


class OrderStatus(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def update_status(self, interaction, status):
        bot = interaction.client
        queue = bot.get_cog("Queue")
        if not interaction.guild or not can_queue(interaction.user, await queue.staff_role_id(interaction.guild_id)):
            return await interaction.response.send_message("Staff only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        msg = interaction.message
        warning = await queue.set_status(interaction.guild_id, msg.id, status, message=msg)
        if warning:
            return await interaction.followup.send(warning, ephemeral=True)
        bot.schedule_sticky_refresh(msg.channel)
        await interaction.followup.send(f"Order marked {status}.", ephemeral=True)

    @discord.ui.select(custom_id="order_status", placeholder="Change order status", options=[
        discord.SelectOption(label="Processing", value="processing"),
        discord.SelectOption(label="Delivered", value="delivered"),
    ])
    async def select_status(self, interaction, select):
        if select.values[0] in ("processing", "delivered"):
            await self.update_status(interaction, select.values[0])


class LegacyOrderButtons(discord.ui.View):
    """Handle old posts until their next update replaces the buttons with a select."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Processing", custom_id="order_processing")
    async def processing(self, interaction, button):
        await OrderStatus().update_status(interaction, "processing")

    @discord.ui.button(label="Delivered", custom_id="order_delivered")
    async def delivered(self, interaction, button):
        await OrderStatus().update_status(interaction, "delivered")


async def setup(bot):
    await bot.add_cog(Queue(bot))
    bot.add_view(OrderStatus())
    bot.add_view(LegacyOrderButtons())
