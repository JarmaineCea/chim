"""Order queue: /queue posts an order confirmation in the queue channel and
replies in the current channel with a button that jumps to it."""
from __future__ import annotations

import re

import discord
from discord import app_commands
from discord.ext import commands

import asyncio
import logging
import math
import os

log = logging.getLogger(__name__)
def reactions_from_env() -> list[str]:
    """Load all configured order reaction emojis."""
    raw = os.getenv("ORDER_REACTIONS", "⏳ ✅")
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
        cfg = await self.db.fetchone("SELECT channel_id FROM queue_config WHERE guild_id=?", (interaction.guild_id,))
        channel_id = cfg["channel_id"] if cfg else os.getenv("ORDERLIST_CHANNEL_ID")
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
                content=message,
                view=OrderButtons(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            log.exception("Queue post failed")
            return await interaction.edit_original_response(content="Could not post the order. Check queue channel permissions.")
        try:
            await self.db.execute(
                """INSERT INTO queue_orders (guild_id, source_channel_id, message_id, item, quantity,
                payment, price, deliver_to, added_by) VALUES (?,?,?,?,?,?,?,?,?)""",
                (interaction.guild_id, interaction.channel_id, sent.id, item, quantity, payment_method,
                 price_display, customer.mention, interaction.user.id))
        except Exception:
            log.exception("Queue save failed")
            try:
                await sent.delete()
            except discord.HTTPException:
                return await interaction.edit_original_response(content=f"Order posted but not saved. Check {sent.jump_url} before retrying.")
            return await interaction.edit_original_response(content="Order could not be saved. The post was removed.")
        try:
            # Move the configured sticky to the bottom after each queued order.
            self.bot.schedule_sticky_refresh(order_list, force=True)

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
                    url=(
                        f"https://discord.com/channels/"
                        f"{interaction.guild.id}/{order_list.id}"
                    ),
                )
            )
            await command_channel.send(
                "Order confirmation added to the queue.",
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )

            await interaction.edit_original_response(
                content="Order added to the queue."
            )

        except discord.HTTPException:
            log.exception("Queue receipt failed")
            await interaction.edit_original_response(content=f"Order saved at {sent.jump_url}. Receipt failed. Do not submit again.")


class OrderButtons(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def update_status(self, interaction, status):
        bot = interaction.client
        queue = bot.get_cog("Queue")
        if not interaction.guild or not can_queue(interaction.user, await queue.staff_role_id(interaction.guild_id)):
            return await interaction.response.send_message("Staff only.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        msg = interaction.message
        key = (interaction.guild_id, msg.id)
        async with queue.status_lock:
            row = await bot.db.fetchone("SELECT status FROM queue_orders WHERE guild_id=? AND message_id=?", key)
            if not row:
                return await interaction.followup.send("Order not found.", ephemeral=True)
            if row["status"] == "delivered" and status != "delivered":
                return await interaction.followup.send("Already delivered.", ephemeral=True)
            content = re.sub(r"\[(queued|processing|delivered)\]\(", f"[{status}](", msg.content, count=1)
            await bot.db.execute("UPDATE queue_orders SET status=? WHERE guild_id=? AND message_id=?", (status,*key))
            try:
                await msg.edit(content=content, view=self, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                return await interaction.followup.send("Status saved. Retry this button to refresh the post.", ephemeral=True)
        bot.schedule_sticky_refresh(msg.channel)
        await interaction.followup.send(f"Order marked {status}.", ephemeral=True)

    @discord.ui.button(label="Processing", emoji="⏳", custom_id="order_processing")
    async def processing(self, interaction, button):
        await self.update_status(interaction, "processing")

    @discord.ui.button(label="Delivered", emoji="✅", custom_id="order_delivered")
    async def delivered(self, interaction, button):
        await self.update_status(interaction, "delivered")


async def setup(bot):
    await bot.add_cog(Queue(bot))
    bot.add_view(OrderButtons())
