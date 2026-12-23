"""Offline Discord fixtures for the ticket warranty lifecycle."""
import os
import discord
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from cogs.warranty import WINDOW, REMINDER, Warranty, matches
from utils.transcript import build_transcript


async def check_warranties(bot):
    db = bot.db
    start = 1700000000
    stamp = lambda delta: datetime.fromtimestamp(start + delta, timezone.utc)
    guild = NS(id=123, me=object(), name="Shop", get_member={}.get, get_role={}.get)
    posts = []

    async def history(**kwargs):
        for msg in posts:
            yield msg

    async def empty(**kwargs):
        for msg in []:
            yield msg

    perms = NS(view_channel=True, read_message_history=True)
    vouches = NS(history=history, permissions_for=lambda _: perms)
    guild.get_channel_or_thread = lambda cid: vouches if cid == 321 else None
    rooms = {}
    guild.get_channel = rooms.get
    for cid in (701, 702, 703, 704, 705, 706, 707, 708):
        await db.execute("""INSERT INTO tickets
            (channel_id,guild_id,owner_id,number,panel_name,original_name,current_name,claimed_by)
            VALUES (?,123,?,?, 'Order Panel','order','done',99)""", (cid,cid+10,cid))
        rooms[cid] = NS(id=cid, guild=guild, name="done", send=AsyncMock(), edit=AsyncMock(), history=empty)
    tracker = bot.get_cog("Warranty")
    with (patch.dict(os.environ,VOUCH_CHANNEL_URL="https://discord.com/channels/123/321"),
          patch.object(bot, "is_ready", return_value=True),
          patch.object(bot, "get_guild", return_value=guild),
          patch("cogs.warranty.time", NS(time=lambda:start))):
        monitor = MagicMock(spec=discord.TextChannel)
        guild.default_role = object()
        monitor.permissions_for.side_effect = lambda who: NS(view_channel=who is guild.me, send_messages=True)
        guild.get_channel = lambda cid: monitor if cid == 111 else rooms.get(cid)
        with patch.dict(os.environ, MONITORING_CHANNEL_ID="111", DELIVERY_LOG_CHANNEL_ID=""):
            for cid in rooms:
                cmd = bot.tree.get_command("deliver").get_command("account" if cid in (701,703) else "custom")
                event = NS(channel_id=cid,guild_id=123,guild=guild,user=NS(id=99),
                           response=AsyncMock(), followup=AsyncMock())
                user = NS(id=cid+10,mention=f"<@{cid+10}>",bot=False,
                          send=AsyncMock(return_value=NS(id=cid+20,created_at=stamp(0))))
                args = ("email","password") if cid in (701,703) else ("details",)
                kwargs = {"monitoring":True} if cid in (701,702,705) else {}
                await cmd.callback(cmd.binding,event,user,"dias",*args,**kwargs)
                user.send.assert_awaited_once()
                assert "Warranty requires" in event.followup.send.await_args.args[0]
                assert (await tracker.row(cid))["needs_form"] == bool(kwargs)
        for cid in rooms:
            await tracker.start(cid)  # Done must not reset the requirements.
        row = await tracker.row(701)
        assert row["needs_form"] and row["started"] == start

        kaze = NS(id=762629790314004480)
        tag = f"<@{kaze.id}>"
        def post(uid, **override):
            return NS(**(dict(id=uid+1000, author=NS(id=uid,bot=False), content=f"vouch {tag} for dias, ty!",
                             mentions=[kaze],
                             created_at=stamp(100), edited_at=None,
                             attachments=[]) | override))
        assert matches(post(711),row)
        assert row["item"] == "dias"
        for text in (f"336dias! {tag} +VOUCH", f"vouchhh {tag} diamonds",
                     f"ty po!! **vouhc**\n<@!{kaze.id}> for dais",
                     f"{tag} vouching for 336 dias", f"vouch{tag}dias"):
            assert matches(post(711,content=text,edited_at=stamp(123)),row), text
        assert matches(post(711,content=f"vouch {tag} 1000vp"),row,"VP")
        legacy = dict(row, item=None)
        assert matches(post(711,content=f"<3 VOUCH\u3164{tag} 336dias"),legacy)
        assert not matches(post(711,content=f"vouch {tag} thank you po!"),legacy)
        assert not matches(post(711),legacy,"VP")
        assert matches(post(711,content=f"nflix {tag} vouch!"),legacy,"one m. sl. netpliks")
        for bad in (post(712), post(711,mentions=[]),post(711,edited_at=stamp(WINDOW)),
                    post(711,created_at=stamp(WINDOW)),post(711,created_at=stamp(-1)),
                    post(711,content=f"vouch {tag} robux"),post(711,content=f"{tag} dias"),
                    post(711,content=f"vouch {tag} ty po"),post(711,content="vouch @kaze dias"),
                    post(711,content="vouch <@99> dias",mentions=[NS(id=99)]),
                    post(711,content="vouch <@88> for dias, ty"),post(711,content="thanks")):
            assert not matches(bad,row)
        assert matches(post(711), dict(row, item="336 MLBB dias"))
        assert matches(post(711,content=f"vouch {tag} 1000vp"),dict(row,item="Valorant Points"))
        await db.execute("UPDATE tickets SET opened_ts=? WHERE channel_id=707", (start-300,))
        posts.extend([post(711),post(712),post(713),
                      post(716,content=f"vouch {tag} for mobile legends"),
                      post(717,created_at=stamp(-60)),
                      post(718,content=f"vouch {tag} ty")])
        await tracker.record_form(721,712,123,start+100)
        await tracker.record_form(722,712,123,start+WINDOW)
        from monitoring import MonitorFormButton
        clicked = NS(message=NS(id=721),response=AsyncMock())
        await MonitorFormButton().callback(clicked)
        modal = clicked.response.send_modal.await_args.args[0]
        monitor.guild = guild
        monitor.send = AsyncMock()
        submit = NS(created_at=stamp(300),user=NS(id=711),response=AsyncMock(),followup=AsyncMock(),
                    client=NS(fetch_channel=AsyncMock(return_value=monitor),get_cog=bot.get_cog))
        with patch.dict(os.environ,MONITORING_CHANNEL_ID="111",MONITORING_ADMIN_IDS="",MONITORING_ADMIN_ROLE_IDS=""), \
                patch.object(modal,"submission_layout",return_value=None):
            await modal.on_submit(submit)
        assert (await tracker.row(701))["form_at"] == start+300
        assert not (await tracker.row(702))["form_at"]
        assert "kept open" in await tracker.hold(rooms[704])
        await tracker.check()
        assert not any(ch.send.called for ch in rooms.values())
        with patch("cogs.warranty.time", NS(time=lambda:start+REMINDER)):
            await tracker.check()
            tracker = Warranty(bot)
            await tracker.check()
        assert not rooms[701].send.called and not rooms[703].send.called
        for cid in (706,707,708):
            rooms[cid].send.assert_not_awaited()
        posts[:] = [p for p in posts if p.author.id != 713]
        posts.append(post(718,id=2718,created_at=stamp(WINDOW-20)))
        for cid, missing in ((702,"monitoring form"),(704,"vouch")):
            ch = rooms[cid]
            ch.send.assert_awaited_once()
            reminder = ch.send.await_args.args[0]
            assert missing in reminder and reminder.count("<t:")==1 and len(reminder)<100
            assert ("vouch" in reminder) == (cid==704)
            assert ch.send.await_args.kwargs["allowed_mentions"].to_dict()["users"] == [cid+10]
        posts.append(post(714,created_at=stamp(WINDOW+1)))
        with patch("cogs.warranty.time", NS(time=lambda:start+WINDOW+60)):
            perms.read_message_history = False
            with patch("cogs.warranty.log.exception"):
                await tracker.check()
            assert not (await tracker.row(704))["outcome"]
            perms.read_message_history = True
            await tracker.check()
            await tracker.check()
            for cid in (706,707):
                rooms[cid].edit.assert_awaited_once()
                assert rooms[cid].edit.await_args.kwargs["name"]=="vouch-review"
                assert (await tracker.row(cid))["outcome"].endswith(f"/{cid+1010}")
            for cid in (701,703,708):
                rooms[cid].edit.assert_not_awaited()
                assert (await tracker.row(cid))["outcome"]=="Requirements met"
            for cid, missing in ((702,"monitoring form"),(704,"vouch"),(705,"vouch and monitoring form")):
                rooms[cid].edit.assert_awaited_once()
                assert rooms[cid].edit.await_args.kwargs["name"]=="voided"
                tickets = bot.get_cog("Tickets")
                ticket = await tickets.ticket_details(await tickets.open_ticket_row(cid))
                card = await tickets.closed_layout(ticket)
                html = await build_transcript(rooms[cid],ticket=ticket)
                for text in (card.children[0].children[0].content,html.fp.getvalue().decode()):
                    assert "Voided warranty" in text and "missing "+missing in text
                html.close()
    print("Warranty reminders, forms, history, restart, expiry and transcripts passed")
