"""Exercise sticky event routing against temporary settings, without Discord."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from discord import MessageFlags
from sticky_data import load_sticky_data, save_sticky_data


async def check_stickies(bot):
    chim = NS(id=10, bot=True, display_name="Chim", mention="<@10>", display_avatar=NS(url=""))
    guild = NS(id=70, me=chim, name="Shop", icon=None, member_count=5)
    member = NS(id=20, bot=False)
    other = NS(id=30, bot=True)
    channel = NS(id=123, guild=guild, send=AsyncMock())
    deleted = []
    posted = []
    latest = 1000

    def event(author, **kwargs):
        nonlocal latest
        latest += 1
        msg = dict(id=latest, author=author, guild=guild, channel=channel, content="", flags=MessageFlags())
        msg.update(kwargs)
        return NS(**msg)

    def partial_message(message_id):
        return NS(delete=AsyncMock(side_effect=lambda: deleted.append(message_id)))

    async def send(**payload):
        msg = event(chim, nonce=payload["nonce"])
        posted.append(msg.id)
        # Discord can echo our post before the HTTP request completes.
        await bot.on_message(msg)
        return msg

    async def drain():
        task = bot._sticky_tasks[channel.id]
        await asyncio.wait_for(task, timeout=3)
        assert not bot._sticky_tasks and not bot._sticky_pending

    channel.get_partial_message = partial_message
    channel.send.side_effect = send
    data = {"content":"shop  rules", "messageId":"1000", "buttons":[
        {"label":"Read", "url":"https://discord.com/channels/70/10"}]}
    save_sticky_data({str(channel.id):data})
    with patch.object(bot._connection, "user", chim):
        await bot.on_message(event(chim, flags=MessageFlags(ephemeral=True)))
        await bot.on_message(event(member, guild=None))
        await bot.on_message(event(other, channel=NS(id=124, send=AsyncMock())))
        assert not bot._sticky_tasks
        # Each kind must independently bump the sticky, even within 3 seconds.
        for sender, attrs in [
            (member, dict(content="hi")), (member,dict(attachments=[object()])),
            (other,dict(embeds=[object()])), (other,dict(webhook_id=14)),
            (chim,dict(components=[object()])), (chim,dict(content="shop  rules")),
        ]:
            old_count = len(posted)
            msg = event(sender, **attrs)
            await bot.on_message(msg)
            await drain()
            assert len(posted) == old_count + 1 and posted[-1] > msg.id
            assert deleted == [1000] + posted[:-1]
            sent = channel.send.await_args.kwargs
            assert sent["content"] == "shop \u00a0rules"
            assert sent["view"].children[0].label == "Read"
        # A duplicate late event without a nonce must not cause recursion.
        await bot.on_message(event(chim, id=posted[-1]))
        assert not bot._sticky_tasks
        n = len(posted)
        for _ in range(5):
            await bot.on_message(event(member, stickers=[object()]))
        card = event(chim, components=[object()])
        await bot.on_message(card)
        await bot.on_app_command_completion(NS(id=card.id-1,channel=channel),NS(qualified_name="send"))
        await drain()
        assert len(posted) == n + 1 and posted[-1] > card.id
        await bot.on_app_command_completion(NS(id=card.id-1,channel=channel),NS(qualified_name="send"))
        assert not bot._sticky_tasks

        # If Discord omits the nonce, the worker rechecks the ID after saving.
        async def unmarked_echo(**payload):
            msg = event(chim)
            posted.append(msg.id)
            await bot.on_message(msg)
            return msg

        channel.send.side_effect = unmarked_echo
        n = len(posted)
        await bot.on_message(event(other, content="A public bot reply"))
        await drain()
        assert len(posted) == n + 1

        # A later post arriving during the send must still get a trailing refresh.
        async def race(**payload):
            sent = await send(**payload)
            channel.send.side_effect = send
            await bot.on_message(event(chim, embeds=[object()]))
            return sent
        channel.send.side_effect = race
        n = len(posted)
        await bot.on_message(event(member, content="test"))
        await drain()
        assert len(posted) == n + 2
        assert load_sticky_data()["123"]["messageId"] == str(posted[-1])

        # Replacing and removing the sticky while a refresh is pending.
        sticky = bot.tree.get_command("sticky").get_command("remove").binding
        await bot.on_message(event(member))
        await sticky.replace_sticky(channel, {"content":"", "embeds":[{"title":"Pricing"}]})
        last = posted[-1]
        await drain()
        assert posted[-1] == last
        await bot.on_message(event(chim, attachments=[object()]))
        await drain()
        assert channel.send.await_args.kwargs["embeds"][0].title == "Pricing"
        await bot.db.execute("INSERT INTO embed_cards(guild_id,name,data) VALUES (70,'rules',?)",
                             ('{"title":"Shop rules","body":"Read first"}',))
        await sticky.replace_sticky(channel, {"content":"{embed:rules}", "saved_card":True})
        await bot.on_message(event(other))
        await drain()
        assert "Shop rules" in str(channel.send.await_args.kwargs["view"].to_components())
        await bot.on_message(event(member))
        last = posted[-1]
        interaction = NS(channel=channel, response=AsyncMock(), followup=AsyncMock())
        await sticky.remove.callback(sticky, interaction)
        await drain()
        assert posted[-1] == last and deleted[-1] == last and not load_sticky_data()
    print("Sticky senders, bursts, in-flight messages, echo guard, payload and removal checks passed")
