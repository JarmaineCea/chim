import os,sys,asyncio,time,selectors, tempfile
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock
from types import SimpleNamespace as NS
from unittest.mock import patch
import discord
from discord import app_commands
import bot,sticky_data

class OfflineLoop(asyncio.SelectorEventLoop):
    # No network I/O. Poll for callbacks from the SQLite worker.
    def _make_self_pipe(self): pass
    def _close_self_pipe(self): pass
    def _write_to_self(self): pass
    def __init__(self):
        super().__init__()
        self._selector.select=lambda timeout: time.sleep(min(0.001,timeout or 0.001)) or []

async def check_order_renames(bot):
    tickets = bot.get_cog("Tickets")
    queue = bot.get_cog("Queue")
    warranty = bot.get_cog("Warranty")
    category = NS(name="Cancelled", id=8851)
    guild = NS(id=8850, categories=[category])
    ch = MagicMock(spec=discord.TextChannel)
    ch.id, ch.guild, ch.category_id, ch.name = 8852, guild, 8853, "1000．vp"
    ch.permissions_for.return_value.manage_channels = True
    await bot.db.execute("""INSERT INTO tickets (channel_id,guild_id,owner_id,number)
                            VALUES (8852,8850,8854,1)""")
    await bot.db.execute("INSERT INTO warranties(channel_id,vouch_channel,started) VALUES (8852,8855,1)")
    posts = {}
    for mid, ticket, status in [(8860,8852,"queued"), (8861,8852,"processing"), (8862,8858,"queued")]:
        await bot.db.execute("""INSERT INTO queue_orders
            (guild_id,source_channel_id,message_id,item,quantity,deliver_to,added_by,order_channel_id,status)
            VALUES (8850,?,?,'vp','1000','customer',8856,8857,?)""", (ticket,mid,status))
        posts[mid] = NS(content=f"[{status}](ticket) 1000．vp <@8854>", edit=AsyncMock())
    target = NS(fetch_message=AsyncMock(side_effect=posts.__getitem__))
    with patch.object(bot, "get_partial_messageable", return_value=target):
        event = NS(channel=ch, guild_id=guild.id, user="staff", response=AsyncMock(), followup=AsyncMock())
        await tickets.rename.callback(tickets, event, "cancelled")
        assert ch.edit.await_args.kwargs["category"] is category
        assert ch.edit.await_args.kwargs["sync_permissions"] is False
        ch.edit.reset_mock()
        for name, status in (("cancelled","cancelled"), ("refund．vp","refunded"), ("refunded","refunded")):
            before = NS(name=ch.name)
            ch.name = name
            await tickets.on_guild_channel_update(before, ch)
            for mid in (8860,8861):
                update = posts[mid].edit.await_args.kwargs
                assert update["content"] == f"[{status}](ticket) 1000．vp <@8854>"
                assert update["view"] is None and not update["allowed_mentions"].users
                posts[mid].content = update["content"]
            assert (await warranty.row(ch.id))["outcome"] == "Order " + status
            assert not await warranty.hold(ch)
            ch.category_id = category.id
        assert target.fetch_message.await_count == 4
        assert await queue.set_status(guild.id, 8860, "processing", message=posts[8860])
        assert (await bot.db.fetchone("SELECT status FROM queue_orders WHERE message_id=8860"))["status"] == "refunded"
        posts[8862].edit.assert_not_awaited()
        ch.send.assert_not_awaited()
        ch.edit.assert_awaited_once()
        assert ch.edit.await_args.kwargs["category"] is category
        assert not ch.edit.await_args.kwargs["sync_permissions"]
    print("Cancelled and refunded ticket renames passed")


async def test():
    b=bot.Bot()
    b.db.path=":memory:"
    b.tree.sync=AsyncMock(return_value=[])
    async with b:
        import sqlite3
        from db import SCHEMA
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/'old.db')
            with sqlite3.connect(path) as conn:
                conn.executescript(SCHEMA)
                for table in ("shop_responses", "autoresponders"):
                    for column in ("button_label", "button_url", "button_reply", "button_key"):
                        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
                conn.execute("INSERT INTO queue_orders (guild_id,source_channel_id,message_id,item,quantity,deliver_to,added_by) VALUES (1,2,3,'old','1','user',4)")
                conn.execute("INSERT INTO shop_responses VALUES (12,'legacy','Legacy','Hello',1)")
                conn.execute("INSERT INTO autoresponders (guild_id,trigger,response) VALUES (12,'old','Old')")
            conn.close()
            b.db.path=path
            await b.setup_hook()
            assert (await b.db.fetchone('SELECT status FROM queue_orders WHERE message_id=3'))['status']=='noted'
            await b.db.execute("UPDATE autoresponders SET button_label='View', button_key=?, button_reply='Saved'", ("a"*32,))
            await b.db.execute("DELETE FROM responder_migrations")
            await b.db.execute("DELETE FROM responder_rules")
            await b.db._import_responders()
            await b.db._import_responders()
            assert (await b.db.fetchone("SELECT button_key FROM responder_buttons"))[0]=="a"*32
            migrated = await b.db.fetchall("SELECT * FROM responder_rules")
            assert len(migrated)==2 and migrated[0]["response"]=="Hello {delete}"
            await b.db.close()
        b.db.path=':memory:'
        await b.db.connect()
        cmds={cmd.qualified_name for cmd in b.tree.walk_commands()}
        print(len(cmds),'commands and groups')
        assert {'ticket rename','ticket move','queue','deliver account','deliver custom','sticky copy','partnership stats','autoresponder add','buttonresponder add','buttonresponder panel create','tip','ban','kick','ping','send','embed'}<=cmds
        for cmd in b.tree.get_commands():cmd.to_dict(b.tree)
        from utils.spacing import spaced
        from utils import panels as role_panels
        create = b.tree.get_command("rolepanel").get_command("create")
        option = next(p for p in create.parameters if p.display_name == "type")
        assert [c.value for c in option.choices] == ["Embed", "Plain"]
        ctx = NS(guild_id=77, guild=NS(id=77), user=NS(id=55), response=AsyncMock())
        msg = NS(id=871, flags=discord.MessageFlags(), components=[], edit=AsyncMock())
        target = NS(id=870, mention="<#870>", send=AsyncMock(return_value=msg))
        await create.callback(create.binding, ctx, target, panel_type="Plain", description="hello  there\\nverify")
        post = target.send.await_args.kwargs
        assert post["content"] == spaced("hello  there\nverify") and post["suppress_embeds"]
        assert "embed" not in post and "view" not in post
        assert (await b.db.fetchone("SELECT kind FROM panels WHERE message_id=871"))[0] == "role"
        await b.db.execute("INSERT INTO panel_buttons (message_id,label,style,role_id) VALUES (871,'Verify','primary',99)")
        for count in (1, 0):
            await role_panels.refresh(b.db, msg)
            edit = msg.edit.await_args.kwargs
            assert set(edit) == {"view", "allowed_mentions"} and len(edit["view"].children) == count
            await b.db.execute("DELETE FROM panel_buttons WHERE message_id=871")
        for invalid in ("x"*2001, "   ", "{embed:welcome}"):
            await create.callback(create.binding, ctx, target, panel_type="Plain", description=invalid)
            assert ctx.response.send_message.await_args.kwargs["ephemeral"]
        assert target.send.await_count == 1
        target.send.return_value = NS(id=872)
        await create.callback(create.binding, ctx, target)
        assert target.send.await_args.kwargs["embed"].title == "Pick your roles"
        await b.db.execute("DELETE FROM panels WHERE message_id IN (871,872)")
        from utils.auto_buttons import prepare, split_template
        original = "  hello,  {user}!   \u3164\n\n\u2800   line  two  \n"
        protected = spaced(original)
        assert protected.replace("\u00a0"," ").replace("\u200b","") == original
        assert spaced(protected) == protected
        assert spaced("hello  there") == "hello \u00a0there"
        assert spaced("a\n\nb") == "a\n\u200b\nb"
        assert spaced("##  Hi   <@12>") == "## \u00a0Hi \u00a0\u00a0<@12>"
        code = "\x60one  two\x60\n\x60\x60\x60\n  a  b\n\n\x60\x60\x60"
        assert spaced(code) == code
        assert spaced("x"*1999+" ") == "x"*1999+" "
        _, raw = await prepare(b.db, 491, ".hello {delete}", original, None)
        assert split_template(raw) == (original, [], True)
        assert split_template("{delete}\n  hi  there  \n{addbutton:shop}") == ("  hi  there  ",["shop"],True)
        from cogs.embed import Editor, EditForm, update_data, render
        editor_cog=b.get_cog("EmbedCmd")
        room=MagicMock(spec=discord.TextChannel,id=490)
        room.name="welcome"
        room.permissions_for.return_value=discord.Permissions.all()
        sent_card=NS(id=493,jump_url="https://discord.com/channels/491/490/493")
        room.send=AsyncMock(return_value=sent_card)
        server=NS(id=491, name="Amaya", member_count=1577, icon=None, me=NS(),
                  get_channel={490:room}.get)
        staff=NS(id=492, display_name="Kaze", mention="<@492>", display_avatar=NS(url="https://example.org/avatar.png"))
        def editor_event():
            return NS(user=staff,guild=server,guild_id=491,client=b,permissions=discord.Permissions.all(),
                      response=AsyncMock(is_done=MagicMock(return_value=False)),
                      followup=AsyncMock(),edit_original_response=AsyncMock())
        e=editor_event()
        await editor_cog.create.callback(editor_cog,e,"Welcome")
        panel=e.response.send_message.await_args.kwargs["view"]
        assert e.response.send_message.await_args.kwargs["ephemeral"]
        assert panel.to_components()[0]["type"]==17
        await panel.children[3].children[0].callback(e)
        form=e.response.send_modal.await_args.args[0]
        assert isinstance(form,EditForm)
        for label,value in zip(form.children,["hi {user}!","Welcome","", "  [daily mail](https://example.org)"]):
            label.component._value=value
        await form.on_submit(e)
        new=e.response.edit_message.await_args.kwargs["view"]
        assert new.data["body"].startswith("  ")
        data=dict(new.data,thumbnail="{user_avatar}",footer="Member: {member_count}",timestamp=True,
                  author="Staff",author_icon="{user_avatar}", image="https://example.org/banner.jpg",
                  footer_icon="{user_avatar}",color="#FFCCDD")
        data=update_data(data,"Field",None,dict(name="Rules",value="Be kind",position=""))
        data=update_data(data,"Link",None,dict(name="FAQ",url="https://example.org",position=""))
        await new.save(e,data)
        await editor_cog.edit.callback(editor_cog,e,"welcome")
        saved=e.response.send_message.await_args.kwargs["view"]
        assert saved.data==data
        assert not await editor_cog.names(NS(guild_id=999),"")
        another=editor_event()
        another.user=NS(id=123)
        assert not await saved.interaction_check(another)
        ready=Editor(staff,server,saved.row,room)
        assert ready.total_children_count <= 40
        room.permissions_for.return_value=discord.Permissions.none()
        await ready.post(e)
        room.send.assert_not_awaited()
        room.permissions_for.return_value=discord.Permissions.all()
        await ready.post(e)
        room.send.assert_awaited_once()
        public=room.send.await_args.kwargs["view"].to_components()
        assert len(public)==2 and public[0]["content"]=="hi <@492>!"
        assert public[1]["accent_color"]==0xffccdd and "Member: 1577" in str(public)
        assert "daily mail" in str(public) and "Saved privately" not in str(public)
        assert not room.send.await_args.kwargs["allowed_mentions"].everyone
        await editor_cog.edit.callback(editor_cog,e,"welcome")
        posted=e.response.send_message.await_args.kwargs["view"]
        room.get_partial_message.return_value=NS(edit=AsyncMock(return_value=sent_card))
        await posted.update_post(e)
        room.get_partial_message.assert_called_once_with(493)
        await editor_cog.list_cards.callback(editor_cog,e)
        from cogs.embed import build_editor, CompactEditor
        compact_data = dict(data, image="", author="", author_icon="", footer_icon="")
        await posted.save(e,compact_data)
        small = e.followup.send.await_args.kwargs["view"]
        assert isinstance(small, CompactEditor)
        assert small.preview["content"] == "hi <@492>!"
        assert small.preview["embed"].thumbnail.url == staff.display_avatar.url
        assert small.preview["embed"].footer.text == "Member: 1577"
        from cogs.embed import compact_payload
        counted = dict(compact_data, show_members=True, footer="Amaya")
        assert compact_payload(counted,staff,server)["embed"].footer.text == "Amaya • Members: 1577"
        assert compact_payload(dict(compact_data,show_members=True),staff,server)["embed"].footer.text == "Member: 1577"
        counted_view = discord.ui.LayoutView()
        render(counted_view,counted,staff,server)
        assert "Amaya • Members: 1577 • <t:" in str(counted_view.to_components())
        assert small.preview["embed"].description.startswith("\u200b \u00a0[daily mail]")
        assert len(small.to_components()) == 5
        await small.update_post(e)
        room.get_partial_message.assert_called_once_with(493)
        picked = build_editor(staff,server,small.row,room)
        await picked.post(e)
        compact_post = room.send.await_args.kwargs
        assert compact_post["embed"].title=="Welcome"
        assert len(compact_post["view"].children)==1
        assert compact_post["view"].children[0].label=="FAQ"
        await editor_cog.edit.callback(editor_cog,e,"Welcome")
        reopened=e.response.send_message.await_args.kwargs["view"]
        await reopened.update_post(e)
        assert room.get_partial_message.return_value.edit.await_args.kwargs["embed"].title=="Welcome"
        from utils import cards
        from utils.auto_buttons import PrivateReply
        server.me=staff
        staff.guild=server
        staff.send=AsyncMock()
        template="{embed:[Welcome]}"
        padded = await cards.resolve(b.db,server,staff,"  top  line\n\n"+template+"\n\n  end  ")
        parts = padded["view"].to_components()
        assert parts[0]["content"] == spaced("  top  line\n")
        assert parts[-1]["content"] == spaced("\n  end  ")
        assert spaced("  [daily mail]") in parts[2]["components"][0]["components"][0]["content"]
        from utils.mentions import public_post
        example = discord.Embed(description="<@&82> <@81> <@&82> `<@83>` @everyone")
        visible = public_post(content="<@81>",embed=example)
        assert visible["content"] == "<@81>\n<@&82>"
        assert not visible["allowed_mentions"].everyone
        normal=await cards.resolve(b.db,server,staff,"{embed:welcome}")
        assert normal["embed"].footer.text=="Member: 1577"
        assert normal["content"]=="hi <@492>!"
        assert normal["view"].children[0].label=="FAQ"
        try:
            await cards.resolve(b.db,NS(id=999),staff,template)
        except cards.CardError:
            pass
        else:
            raise AssertionError("Cross-server card access")
        await reopened.save(e,dict(compact_data,rounded=True))
        custom=discord.ui.View(timeout=None)
        custom.add_item(PrivateReply("b"*32,"Click"))
        mixed=await cards.resolve(b.db,server,staff,"Hello\n"+template+"\nBye",buttons=custom)
        blocks=mixed["view"].to_components()
        assert blocks[0]["content"]=="Hello" and blocks[-2]["content"]=="Bye"
        assert blocks[-1]["components"][0]["label"]=="Click" and "FAQ" in str(blocks)
        from utils.transcript import component_text
        assert "daily mail" in component_text([discord.components._component_factory(c) for c in blocks])
        panel_msg=NS(flags=NS(components_v2=True),edit=AsyncMock(),
                     components=[discord.components._component_factory(c) for c in blocks])
        await cards.refresh_panel(panel_msg,discord.ui.View())
        updated=panel_msg.edit.await_args.kwargs["view"].to_components()
        assert "Click" not in str(updated) and "FAQ" in str(updated)
        await b.db.execute("INSERT INTO welcome_config (guild_id,channel_id,message,dm_message,enabled) VALUES (?,?,?,?,1)",
                           (491,490,template,template))
        await b.get_cog("Welcome").send_welcome(staff)
        assert "hi <@492>!" in str(staff.send.await_args.kwargs["view"].to_components())
        assert room.send.await_args.kwargs["allowed_mentions"].users is True
        from cogs.sticky import post_sticky
        room.guild=server
        await post_sticky(room,dict(content=template,saved_card=True,buttons=[]),b.db)
        assert "Welcome" in str(room.send.await_args.kwargs["view"].to_components())
        await b.tree.get_command("send").callback(b.get_cog("Messaging"),e,template,room)
        assert "Member: 1577" in str(room.send.await_args.kwargs["view"].to_components())
        await b.tree.get_command("dm").callback(b.get_cog("Messaging"),e,staff,template)
        assert "Welcome" in str(staff.send.await_args.kwargs["view"].to_components())
        await b.db.execute("INSERT INTO responder_buttons (guild_id,name,label,button_key,reply) VALUES (?,?,?,?,?)",
                           (491,"testcard","Click","b"*32,template))
        await custom.children[0].callback(e)
        assert e.response.send_message.await_args.kwargs["ephemeral"]
        assert "Welcome" in str(e.response.send_message.await_args.kwargs["view"].to_components())
        rule=b.tree.get_command("autoresponder").get_command("add").binding
        await rule.add.callback(rule,e,".show","{delete} {embed:Welcome} {addbutton:testcard}")
        staff.bot=False
        trigger=NS(guild=server,author=staff,webhook_id=None,channel=room,content=".show",delete=AsyncMock())
        await rule.on_message(trigger)
        trigger.delete.assert_awaited_once()
        output=str(room.send.await_args.kwargs["view"].to_components())
        assert "Click" in output and "FAQ" in output and "{embed:" not in output
        await rule.delete.callback(rule,e,".show")
        await b.db.execute("DELETE FROM responder_buttons WHERE guild_id=491")
        await editor_cog.list_cards.callback(editor_cog,e)
        assert "{embed:Welcome}" in str(e.response.send_message.await_args.kwargs["view"].to_components())
        from cogs.shop_hours import PHT
        from datetime import datetime, timedelta
        schedule = b.get_cog("ShopHours")
        await b.db.execute("INSERT INTO shop_hours (guild_id,channel_id,open_message,closed_message,enabled,enabled_at) VALUES (491,490,?,?,1,0)",(template,template))
        with patch.object(b,"get_guild",return_value=server):
            await schedule.dispatch_due(datetime.now(PHT).replace(hour=9,minute=0,second=0))
        assert "Member: 1577" in str(room.send.await_args.kwargs["view"].to_components())
        await b.db.execute("DELETE FROM shop_hours WHERE guild_id=491")
        await b.db.execute("INSERT INTO ticket_config (guild_id) VALUES (491)")
        await b.db.execute("INSERT INTO ticket_types (guild_id,name,label) VALUES (491,'order','Order')")
        ticket_admin=b.tree.get_command("ticket").get_command("panel").binding
        await ticket_admin.panel.callback(ticket_admin,e,room,template)
        posted_panel=room.send.await_args.kwargs["view"].to_components()
        assert "Order" in str(posted_panel) and "FAQ" in str(posted_panel)
        print("Shared cards, placeholders, panel refresh, server scope and responder actions passed")

        await editor_cog.delete.callback(editor_cog,e,"Welcome",True)
        assert not await editor_cog.names(e,"")
        try:
            await saved.save(e,data)
        except ValueError:
            pass
        else:
            raise AssertionError("Deleted draft restored")
        print("Card editor, private preview, save, post, permissions and update checks passed")
        from cogs.shop_hours import DEFAULT_OPEN, DEFAULT_CLOSED, PHT
        from datetime import datetime, timezone, timedelta
        hours=b.get_cog("ShopHours")
        command=b.tree.get_command("shophours")
        assert command.default_permissions.administrator and command.guild_only
        notices = {mid: NS(id=mid, delete=AsyncMock()) for mid in range(810, 814)}
        notice=NS(id=801, send=AsyncMock(side_effect=list(notices.values())),
                  get_partial_message=notices.__getitem__, permissions_for=lambda _:discord.Permissions.all())
        shop=NS(id=802, me=NS(),get_channel=lambda cid: notice if cid==801 else None)
        notice.guild=shop
        admin=NS(guild=shop, response=AsyncMock(), permissions=discord.Permissions.none())
        try:
            await command._check_can_run(admin)
        except app_commands.MissingPermissions:
            pass
        else:
            raise AssertionError("Non-admin could edit shop hours")
        admin.permissions=discord.Permissions.all()
        assert await command._check_can_run(admin)
        await command.callback(hours,admin,channel=notice)
        morning=(datetime.now(PHT)+timedelta(days=1)).replace(hour=9,minute=0,second=0,microsecond=0)
        evening=morning.replace(hour=23,minute=30)
        with patch.object(b,"get_guild",return_value=shop):
            await hours.dispatch_due(morning-timedelta(seconds=1))
            notice.send.assert_not_awaited()
            await hours.dispatch_due(morning.astimezone(timezone.utc))
            assert notice.send.await_args.args==(DEFAULT_OPEN,)
            await hours.dispatch_due(morning+timedelta(seconds=20))
            notice.send.assert_awaited_once()
            await hours.dispatch_due(evening)
            assert notice.send.await_args.args==(DEFAULT_CLOSED,)
            await command.callback(hours,admin,open_message="Open now!")
            await command.callback(hours,admin,closed_message="Closed. Tickets welcome.")
            await hours.dispatch_due(evening+timedelta(seconds=30))
            assert notice.send.await_count==2
            notices[810].delete.assert_awaited_once()
            notices[811].delete.assert_not_awaited()
            await hours.dispatch_due(morning+timedelta(days=1))
            notices[811].delete.assert_awaited_once()
            notices[812].delete.assert_not_awaited()
            assert notice.send.await_args.args==("Open now!",)
            await hours.dispatch_due(evening+timedelta(days=1))
            assert notice.send.await_args.args==("Closed. Tickets welcome.",)
            await command.callback(hours,admin,enabled=False)
            await hours.dispatch_due(morning+timedelta(days=2))
            await command.callback(hours,admin,enabled=True)
            await hours.dispatch_due(morning+timedelta(days=2,minutes=5))
            assert notice.send.await_count==4
            notices[812].delete.assert_awaited_once()
            notices[813].delete.assert_not_awaited()
        print("Shop hours, Philippine time, admin access, edits, pause and duplicate checks passed")
        from cogs.tickets import renamed_ticket_channel as rename
        assert rename('1000.vp')==rename('1000','vp')=='1000．vp'
        assert rename('done')=='done' and rename('!!!') is None
        assert len(rename('a'*150,'b'*150))<=100
        from cogs.queue import OrderStatus, reactions_from_env
        with patch.dict(os.environ,clear=True):
            assert reactions_from_env()==[]
        menu, = OrderStatus().children
        assert isinstance(menu, discord.ui.Select)
        assert [opt.value for opt in menu.options] == ["processing", "delivered"]
        assert OrderStatus().is_persistent()
        from cogs.deliver import build_view, build_account_message, build_custom_message
        account = build_account_message("one m. nflix shared", "email", "pass", "profile", True)
        custom = build_custom_message("name of item", "item details", "plain", "note")
        assert account.splitlines()[:8] == custom.splitlines()[:8]
        assert account.startswith("\u3164\n_ _ ⠀⠀**delivery from [ 猫 amaya ♡](<https://discord.com/invite/EsWBG4kA76>)**  <:040:1498665961354694767>  \n")
        assert "vouch within  12 hrs for warranty\n\n" in account
        assert "*one m. nflix shared*\n_ _ 💌    : `email`\n_ _ 🗝️    : `pass`\n_ _ 🎫    : `profile`" in account
        assert account.endswith("kindly submit your monitoring form.")
        assert "monitoring form" not in build_account_message("item", "email", "pass", "profile", False)
        assert custom.endswith("*name of item*\n_ _ 💌    :  item details\n_ _ 🎫    :  note")
        assert build_custom_message("item", "details", "code", None).endswith("💌    :  `details`")
        assert build_view(True).is_persistent()
        from monitoring import MonitoringModal
        modal = MonitoringModal()
        assert [f.text for f in modal.children] == [
            "Item Name", "Item's Email/Number", "Solo or Shared", "Device Type and Brand", "Username"]
        for field, value in zip(modal.children, ("Sample", "test@example.org", "shared", "Apple phone", "@everyone")):
            field.component._value = value
        admin_user = NS(id=81, mention="<@81>")
        role = NS(id=82, mention="<@&82>", mentionable=True)
        staff_room = MagicMock(spec=discord.TextChannel)
        staff_room.guild = NS(id=80, default_role=NS(id=80), get_member={81:admin_user}.get,
                              get_role={82:role}.get)
        staff_room.permissions_for.side_effect = lambda target: NS(view_channel=target.id != 80)
        staff_room.send = AsyncMock()
        submission = NS(user=NS(id=83, mention="<@83>"), response=AsyncMock(), followup=AsyncMock(),
                        client=NS(fetch_channel=AsyncMock(return_value=staff_room)))
        with patch.dict(os.environ, MONITORING_CHANNEL_ID="84", MONITORING_ADMIN_IDS="",
                        MONITORING_ADMIN_ROLE_IDS=""):
            await modal.on_submit(submission)
            payload = staff_room.send.await_args.kwargs
            assert "content" not in payload and "embed" not in payload and not payload["allowed_mentions"].everyone
            card, = payload["view"].to_components()
            assert card["type"] == 17 and card.get("accent_color") is None
            body, footer = card["components"]
            assert body["content"].splitlines() == [
                "### New Monitoring Form", "**Item Name**", "Sample", "**Item's Email/Number**",
                "test@example.org", "**Solo or Shared**", "shared", "**Device Type and Brand**",
                "Apple phone", "**Username**", "@\u200beveryone", "**Submitted by**", "**<@83>**",
            ]
            assert footer["content"].startswith("-# User ID: 83 • <t:")
            os.environ.update(MONITORING_ADMIN_IDS="81,81", MONITORING_ADMIN_ROLE_IDS="82")
            await modal.on_submit(submission)
            payload = staff_room.send.await_args.kwargs
            ping, card = payload["view"].to_components()
            assert ping["content"] == "<@&82> <@81>" and card["type"] == 17
            assert payload["allowed_mentions"].to_dict() == {"parse": [], "users": [81], "roles": [82]}
            staff_room.permissions_for.side_effect = lambda target: NS(view_channel=True)
            with patch("monitoring.log.exception"):
                await modal.on_submit(submission)
            assert staff_room.send.await_count == 2
        print("Monitoring form fields, formatting, private channel and admin mentions passed")
        from cogs.tickets import opening_message, ORDER_GREETING, SHOP_FOOTER
        from utils.transcript import component_text
        fields = [("discord username", "jinchurikaze"), ("item name", "122 vp"),
                  ("quantity", "4"), ("mode of payment", "gcash"), ("game username", "<test>")]
        opening = opening_message("<@31> <@&32>", "order", fields)["view"]
        payload = opening.to_components()
        assert [item["type"] for item in payload] == [10, 17, 17, 1]
        assert payload[1]["components"][0]["content"] == ORDER_GREETING
        blocks = [part["content"] for part in payload[2]["components"]]
        expected = [f"**{label}**\n{value}" for label, value in fields]
        expected[-1] += "\n-# 猫 amaya ♡"
        assert blocks == expected
        assert [x["custom_id"] for x in payload[-1]["components"]] == ["ticket:claim", "ticket:close"]
        html = component_text([discord.components._component_factory(x) for x in payload])
        assert html.index("yahalloo") < html.index("122 vp") < html.index(SHOP_FOOTER)
        assert "&lt;test&gt;" in html and "<test>" not in html
        for kind in ("report", "other"):
            assert ORDER_GREETING not in str(opening_message("<@31>", kind, [])["view"].to_components())
        large = opening_message("<@31>", "order", [("field", "x"*1000)] * 5)
        assert len(large["embeds"][-1].fields) == 5
        large["file"].close()
        print("Order greeting, subtext, buttons and HTML checks passed")
        from cogs.tickets import panel_name
        tickets = b.tree.get_command("ticket").get_command("rename").binding
        await b.db.execute("INSERT INTO ticket_config (guild_id) VALUES (888)")
        test_guild = MagicMock(id=888)
        noted = NS(id=555, name="Noted")
        test_guild.categories = [noted]
        opener = MagicMock(id=900, mention="<@900>")
        for cid, kind in ((901, "Order"), (902, "report")):
            room = NS(id=cid, name=kind, mention=f"<#{cid}>", send=AsyncMock())
            test_guild.create_text_channel = AsyncMock(return_value=room)
            event = NS(guild=test_guild, user=opener, response=AsyncMock(), followup=AsyncMock())
            await tickets.create_ticket(event, dict(id=cid, name=kind, label=kind, category_id=None), fields)
            assert test_guild.create_text_channel.await_args.kwargs["category"] is (noted if kind == "Order" else None)
            assert room.send.await_count == (2 if kind == "Order" else 1)
            if kind == "Order":
                assert set(room.send.await_args.kwargs) == {"allowed_mentions"}
                assert room.send.await_args.args == ("\u3164\nhello, <@900>! <:014:1498665053623156889> type ` .pay ` for the payment method.\n\u3164",)
                assert room.send.await_args.kwargs["allowed_mentions"].users == [opener]
        assert panel_name("order") == panel_name("Order Panel") == "Order Panel"
        await b.db.execute("""INSERT INTO tickets
            (channel_id,guild_id,owner_id,number,claimed_by,original_name,panel_name,opened_ts)
            VALUES (101,22,31,29768,32,'jinchurikaze-29768','Order Panel',1700000000)""")
        done = NS(id=501, name="DONE")
        ch = MagicMock(spec=discord.TextChannel)
        ch.id, ch.name, ch.category_id = 101, "order-101", 500
        ch.guild = NS(id=1021072905259450479, categories=[done])
        ch.permissions_for.return_value.manage_channels = True
        i = NS(channel=ch, guild_id=22, user="staff", response=AsyncMock(), followup=AsyncMock())
        await tickets.rename.callback(tickets, i, "done")
        assert ch.edit.await_args.kwargs == dict(name="done", category=done,
            sync_permissions=False, reason="Ticket renamed by staff")
        ch.edit.reset_mock()
        before = NS(name=ch.name, category=None)
        ch.name = "done\u3002336\u3002dias"
        await tickets.on_guild_channel_update(before, ch)
        ch.edit.assert_awaited_once_with(category=done, sync_permissions=False,
                                        reason="Ticket renamed to done")
        ch.send.assert_awaited_once()
        notice = ch.send.await_args.args[0]
        assert "yahallo <@31>! <:007:1498664891014316032>\n" in notice and len(notice.splitlines()) == 7
        assert "your  order  is now completed" in notice.replace("\u00a0", " ")
        assert "**pls [vouch](https://discord.com/channels/1021072905259450479/1056131524845654116) within 12 hrs for warranty**" in notice
        assert ch.send.await_args.kwargs["allowed_mentions"].to_dict()["users"] == [31]
        assert ch.send.await_args.kwargs["suppress_embeds"]
        ch.edit.reset_mock()
        ch.category_id = done.id
        await tickets.on_guild_channel_update(before, ch)
        ch.category_id = 500
        await tickets.on_guild_channel_update(NS(name=ch.name), ch)
        for ch.name in ("undone", "donee", "not-done"):
            await tickets.on_guild_channel_update(before, ch)
        ch.id, ch.name = 999, "done"
        await tickets.on_guild_channel_update(NS(name="general", category=None), ch)
        ch.edit.assert_not_awaited()
        ch.send.assert_awaited_once()
        # Slash rename can put a ticket in Done in the very same update.
        ch.id, ch.category_id = 901, done.id
        await tickets.on_guild_channel_update(before, ch)
        assert ch.send.await_count == 2 and "yahallo <@900>!" in ch.send.await_args.args[0]
        ch.edit.assert_not_awaited()
        ch.id, ch.category_id, ch.guild.categories = 902, 500, []
        await tickets.on_guild_channel_update(before, ch)
        assert ch.send.await_count == 3
        ch.id = 101
        for ch.guild.categories in ([], [done, NS(id=502, name="Done")]):
            await tickets.rename.callback(tickets, i, "done", "vp")
            assert "category" not in ch.edit.await_args.kwargs
            assert "Move skipped" in i.followup.send.await_args.args[0]
        print("Done category checks passed")
        from cogs.receipts import parse_receipt, Receipt
        sample = "Sent via GCash\nTotal Amount Sent\nPHP 1,055.00\nRef No. 1234 567 890123\nDec 15, 2026 1:44 PM"
        assert parse_receipt(sample) == Receipt(105500, "Dec 15, 2026 1:44 PM", "1234567890123")
        assert parse_receipt("GCash\nRef No. unreadable") == Receipt(None, None, None)
        assert parse_receipt("order 55.00 payment via GCash") is None
        assert parse_receipt(sample + "\nRewards PHP 0.50").cents == 105500
        assert parse_receipt("GCash\nTotal Amount Sent\nRef No. 1234567890123\n55.00\nPHP 56.00").cents == 5600
        assert parse_receipt("GCash\nRef No. 1234567890123\nPHP 55.00\nPHP 1.00").cents is None
        from cogs.receipts import receipt_view
        examples = [
            ("Maya\nMoney sent\nAmount PHP 350\nService fee PHP 5.00\nTotal PHP 355.00\nReference ID: AB-123456\n15 Dec 2026 09:35",
             Receipt(35000, "15 Dec 2026 09:35", "AB123456")),
            ("PayPal\nYou've sent $18.50 USD to Pat\nTransaction ID\n1AB23456CD789012E\nDecember 15, 2026 at 1:44 PM",
             Receipt(1850, "December 15, 2026 at 1:44 PM", "1AB23456CD789012E", "USD")),
            ("MariBank\nTransfer Successful\n\u20b12,300.00\nBalance PHP 7,000.00\nTransaction No. 009882123\n2026-12-15 17:02:34",
             Receipt(230000, "2026-12-15 17:02:34", "009882123")),
            ("BPI\nFunds Transfer\nTransfer Amount: PHP 550.00\nReference Number: TXN012345\n12/15/2026",
             Receipt(55000, "12/15/2026", "TXN012345")),
            ("Payment successful\nAmount paid: EUR 42.50\nConfirmation code: XYZ-9918\n15/12/2026",
             Receipt(4250, "15/12/2026", "XYZ9918", "EUR")),
            ("BDO\nInstaPay\nAmount Sent P 500.00\nFee PHP 10.00\nRef # 192837465",
             Receipt(50000, None, "192837465")),
        ]
        for raw, expected in examples:
            assert parse_receipt(raw) == expected, (expected, parse_receipt(raw))
        assert "USD 18.50" in receipt_view(examples[1][1], False).children[0].children[0].content
        assert parse_receipt("PayPal\nAvailable balance $18.00") is None
        assert parse_receipt("Maya\nSend money\nPHP 350.00") is None
        from test_receipts import check_receipt_formats
        check_receipt_formats()
        tracker = b.get_cog("Receipts")
        from cogs.receipts import Scan, DOWNLOADED, UNCERTAIN, REVIEW
        def line(text, y):
            return dict(text=text, y=y, x=.08)
        export = Scan([line(sample, .28), line("13:45", .4)], 2.1)
        screen = Scan([line("21:44", .02), line(sample, .28)], 2.1)
        assert export.resend_reason("Receipt-2026.png") == DOWNLOADED
        assert export.resend_reason("Screenshot_2026.jpg") == UNCERTAIN
        assert screen.resend_reason("IMG_0009.png") is None
        assert Scan([line("Download",.89), line("Share",.89)], 2).resend_reason("image.png") is None
        photo = NS(id=401, filename="receipt.png", size=900, content_type="image/png",
                   read=AsyncMock(return_value=b"test"))
        msg = NS(id=301, author=NS(bot=False), webhook_id=None, guild=NS(id=22),
                 channel=NS(id=999), attachments=[photo], reply=AsyncMock())
        with patch("cogs.receipts.sys.platform", "win32"), patch("cogs.receipts.read_image", return_value=export) as ocr:
            await tracker.on_message(msg)
            photo.read.assert_not_awaited()
            msg.channel.id = 101
            await tracker.on_message(msg)
            assert msg.reply.await_args.args[0] == DOWNLOADED
            photo.filename = "image.png"
            await tracker.on_message(msg)
            assert msg.reply.await_args.args[0] == DOWNLOADED
            msg.reply.reset_mock()
            ocr.return_value = Scan([line("unrelated photo", .1)], 2)
            await tracker.on_message(msg)
            msg.reply.assert_not_awaited()
            msg.attachments = [NS(filename="bank_receipt.pdf", content_type="application/pdf")]*2
            await tracker.on_message(msg)
            msg.reply.assert_awaited_once()
            assert msg.reply.await_args.args[0] == DOWNLOADED
            assert not await b.db.fetchone("SELECT 1 FROM receipts")
            msg.attachments = [photo]
            ocr.return_value = screen
            await tracker.on_message(msg)
            assert not msg.reply.await_args.args and "embed" not in msg.reply.await_args.kwargs
            card = msg.reply.await_args.kwargs["view"].to_components()[0]
            assert card["type"] == 17 and card.get("accent_color") is None
            fields = card["components"]
            assert len(fields) == 5 and fields[0]["content"] == "**Amount Sent**\n```diff\n+ \u20b11,055.00\n```"
            assert fields[1]["content"] == "**Date Sent**\n```\nDec 15, 2026 1:44 PM\n```"
            assert fields[2]["content"].startswith("**Ref No.**\n||`") and fields[2]["content"].endswith("`||")
            assert fields[3]["type"] == 14 and fields[4]["content"].startswith("-# Staff will review")
            row = await b.db.fetchone("SELECT * FROM receipts WHERE attachment_id=401")
            assert row["cents"] == 105500 and len(row["ref_hash"]) == 64
            photo.id = 402
            await tracker.on_message(msg)
            assert "Possible duplicate" in msg.reply.await_args.kwargs["view"].children[0].children[3].content
            msg.guild.id = 23
            assert not await tracker.record(msg, NS(id=403), parse_receipt(sample))
        msg.guild.id = 22
        photo.id = 405
        photo.content_type = None
        with patch("cogs.receipts.sys.platform", "linux"), patch("cogs.receipts.read_image") as ocr:
            ocr.return_value = Scan([line("Sent via GCash",.19), line("Total Amount Sent",.35),
                                     line("Ref No. unclear",.44)], 2.56)
            await tracker.on_message(msg)
            assert msg.reply.await_args.args[0] == DOWNLOADED
            assert not await b.db.fetchone("SELECT 1 FROM receipts WHERE attachment_id=405")
            ocr.return_value = Scan([dict(text="11:25",x=.73,y=.018),
                                     line("MariBank",.12), line("Transaction Details",.22),
                                     line("InstaPay",.31)], 2.12)
            await tracker.on_message(msg)
            assert msg.reply.await_args.args[0] == REVIEW
            assert not await b.db.fetchone("SELECT 1 FROM receipts WHERE attachment_id=405")
            ocr.return_value = Scan([dict(text="11:25",x=.73,y=.018),
                                     line("Mar1Bank",.12), line("Transfer to",.22),
                                     line("PHP 165.00",.31), line("Dec 17, 2026",.44)], 2.12)
            await tracker.on_message(msg)
            assert "165.00" in msg.reply.await_args.kwargs["view"].children[0].children[0].content
            assert (await b.db.fetchone("SELECT cents FROM receipts WHERE attachment_id=405"))["cents"] == 16500
            photo.id = 406
            ocr.return_value = Scan([line("PHP 50M", .15)], 2.16)
            await tracker.on_message(msg)
            assert msg.reply.await_args.args[0] == UNCERTAIN
            ocr.return_value = Scan([line("Transfer Result", .08), line("Transfer Successful!", .2),
                                     line("Transfer Amount", .55), line("Transfer Fee", .61),
                                     line("Total Amount", .67), line("Reference Number", .73),
                                     line("Transaction Date & Time", .8), line("Share", .87), line("Done", .94),
                                     dict(text="PHP 50.00", x=.78, y=.548),
                                     dict(text="PHP 5.00", x=.78, y=.612),
                                     dict(text="PHP 55.00", x=.78, y=.67),
                                     dict(text="BC12345678901", x=.56, y=.731),
                                     dict(text="17 Dec 2026, 18:30", x=.58, y=.801)], 2.16)
            check = NS(guild_id=22, user=NS(guild_permissions=discord.Permissions.none(),roles=[]),
                       response=AsyncMock(), followup=AsyncMock())
            assert b.tree.get_command("Check receipt", type=discord.AppCommandType.message)
            await tracker.check_receipt(check, msg)
            check.response.defer.assert_not_awaited()
            check.user.guild_permissions = discord.Permissions.all()
            await tracker.check_receipt(check, msg)
            private = check.followup.send.await_args.kwargs
            assert private["ephemeral"] and "BC12345678901" in private["view"].children[0].children[2].content
            assert "No record added" in private["view"].children[0].children[-1].content
            assert not await b.db.fetchone("SELECT 1 FROM receipts WHERE attachment_id=406")
            await tracker.on_message(msg)
            assert "50.00" in msg.reply.await_args.kwargs["view"].children[0].children[0].content
            assert (await b.db.fetchone("SELECT cents FROM receipts WHERE attachment_id=406"))["cents"] == 5000
            ocr.side_effect = OSError()
            await tracker.on_message(msg)
            assert "couldn't scan" in msg.reply.await_args.args[0]
        print("Screenshot checks, receipt parsing, ticket scope, display and duplicate checks passed")
        owner = NS(id=31, display_name="kaze", send=AsyncMock())
        moderator = NS(id=32, display_name="kons")
        closer = NS(id=33, display_name="staff")
        log = NS(id=99, send=AsyncMock(return_value=NS(id=100)))
        server = NS(name="Test & Shop", get_member={31:owner,32:moderator}.get, get_channel=lambda _: log)
        async def history(**kwargs):
            for msg in []:
                yield msg
        channel = NS(id=101, name="done。336。dias", guild=server, history=history, delete=AsyncMock())
        await tickets.finish_close(channel, closer, "Complete", {"log_channel_id":99}, delay=0)
        for recipient in (log,owner):
            sent_data = recipient.send.call_args.kwargs
            card = sent_data["view"].children[0].children[0].content
            assert all(card.splitlines())
            assert card.splitlines()[:11] == [
                "### Ticket Closed", "**Ticket Owner**", "**<@31>**",
                "**Ticket Name**", "Current: `done。336。dias` Original: `jinchurikaze-29768`",
                "**Panel Name**", "Order Panel", "**Count**", "29768",
                "**Moderator**", "**<@32>**",
            ]
            assert "**Opened:**" in card and "**Closed:**" in card and "**Reason:** Complete" in card
            doc = sent_data["file"].fp.getvalue().decode()
            for text in ("Ticket Owner","Ticket Name","Panel Name","Order Panel","Count","29768",
                         "Moderator","done。336。dias","jinchurikaze-29768"):
                assert text in card and text in doc, text
            assert "**<@31>**" in card and "**<@32>**" in card
            assert "@kaze" in doc and "@kons" in doc and "Test &amp; Shop" in doc
        saved = dict(await b.db.fetchone("SELECT * FROM tickets WHERE channel_id=101"))
        assert saved["current_name"] == channel.name
        saved["claimed_by"] = None
        assert (await tickets.ticket_details(saved))["moderator_id"] == 33
        print("Transcript card, DM, HTML and unclaimed ticket checks passed")
        q=b.get_cog('Queue')
        ch=MagicMock(spec=discord.TextChannel,id=44)
        dest=MagicMock(spec=discord.TextChannel,id=55)
        user=MagicMock(spec=discord.Member,id=66,mention='<@66>')
        user.guild_permissions=discord.Permissions(manage_messages=True)
        guild=MagicMock(id=77)
        guild.get_channel_or_thread.return_value=dest
        processing = NS(id=88, name="PROCESSING")
        guild.categories = [processing]
        ch.guild, ch.name, ch.category, ch.category_id = guild, "order-44", None, None
        ch.edit = AsyncMock()
        route = b.get_cog("Tickets").move_queued_ticket
        assert await route(ch, "336", "Dias") is None
        ch.edit.assert_not_awaited()
        await b.db.execute("INSERT INTO tickets (channel_id,guild_id,owner_id,number) VALUES (44,77,66,1)")
        for categories in ([], [processing, NS(id=89, name="Processing")]):
            guild.categories = categories
            assert "exactly one" in await route(ch, "336", "Dias")
            ch.edit.assert_awaited_once_with(name="336．dias", reason="Ticket order queued")
            ch.edit.reset_mock()
        guild.categories = [processing]
        ch.category_id = processing.id
        await route(ch, "2", "Nitro Basic")
        ch.edit.assert_awaited_once_with(name="2．nitro-basic", reason="Ticket order queued")
        ch.edit.reset_mock()
        ch.name = "2．nitro-basic"
        assert await route(ch, "2", "Nitro Basic") == ""
        assert "skipped" in await route(ch, "done", "Dias")
        ch.category_id, ch.name = None, "done-44"
        assert await route(ch, "336", "Dias") is None
        ch.name = "order-44"
        ch.edit.assert_not_awaited()
        ch.edit.side_effect = discord.Forbidden(NS(status=403,reason="Forbidden"),"Denied")
        assert "Manage Channels" in await route(ch, "336", "Dias")
        ch.edit = AsyncMock()
        def interaction():
            return NS(channel=ch,channel_id=44,user=user,client=b,guild=guild,guild_id=77,response=AsyncMock(is_done=MagicMock(return_value=False)),followup=AsyncMock(),edit_original_response=AsyncMock())
        i=interaction()
        await b.db.execute('INSERT INTO queue_config VALUES (?,?)',(77,55))
        sent=NS(id=333,jump_url="https://discord.com/channels/77/55/333",channel=dest,add_reaction=AsyncMock(),edit=AsyncMock())
        async def post_order(**kw):
            sent.content = kw["content"]
            return sent
        dest.send=AsyncMock(side_effect=post_order)
        ch.send=AsyncMock()
        b.schedule_sticky_refresh=MagicMock()
        with patch.dict(os.environ,ORDER_REACTIONS='⏳,✅'):
            await q.queue.callback(q,i,'vp','1000',app_commands.Choice(name='gcash',value='gcash'),275.0)
        assert "[queued](" in sent.content
        assert "[processing](" in sent.edit.await_args.kwargs["content"]
        assert isinstance(sent.edit.await_args.kwargs["view"].children[0], discord.ui.Select)
        assert (await b.db.fetchone("SELECT status FROM queue_orders WHERE message_id=333"))["status"]=="processing"
        ch.edit.assert_awaited_once_with(name="1000．vp", category=processing, sync_permissions=False, reason="Ticket order queued")
        assert "moved to Processing" in i.edit_original_response.call_args.kwargs["content"]
        print(ascii(sent.content))
        assert sent.add_reaction.await_count==2 and '₱275' in sent.content and '<@66>' in sent.content
        assert ch.send.await_count==1 and b.schedule_sticky_refresh.called
        link=ch.send.call_args.kwargs["view"].children[0]
        assert link.label=="View Order List" and link.url==sent.jump_url
        i.message=sent
        with patch.object(discord.ui.Select, "values", ["processing"]):
            await menu.callback(i)
        for mid, source in [(334,44),(335,45)]:
            await b.db.execute("""INSERT INTO queue_orders (guild_id,source_channel_id,message_id,item,quantity,deliver_to,added_by)
                                  VALUES (77,?,?,'item','1','customer',66)""",(source,mid))
        ch.name = "done-44"
        guild.categories = [processing,done]
        post2 = NS(content=sent.content,edit=AsyncMock())
        target = NS(fetch_message=AsyncMock(side_effect=lambda mid: {333:sent,334:post2}[mid]))
        with patch.object(b, "get_partial_messageable", return_value=target):
            await tickets.on_guild_channel_update(NS(name="order-44"),ch)
            await tickets.on_guild_channel_update(NS(name="order-44"),ch)
        assert target.fetch_message.await_count == 2
        for post in (sent,post2):
            assert "[delivered](" in post.edit.await_args.kwargs["content"]
            assert isinstance(post.edit.await_args.kwargs["view"],OrderStatus)
        await OrderStatus().update_status(i,'processing')
        assert sent.edit.await_count==3
        assert [r["status"] for r in await b.db.fetchall("SELECT status FROM queue_orders ORDER BY message_id")]==['delivered','delivered','noted']
        user.guild_permissions=discord.Permissions.none()
        user.roles=[]
        denied = interaction()
        denied.message = sent
        with patch.object(discord.ui.Select, "values", ["delivered"]):
            await menu.callback(denied)
        denied.response.send_message.assert_awaited_once_with("Staff only.", ephemeral=True)
        await q.queue.callback(q,interaction(),'vp','1',None,1)
        assert dest.send.await_count==1
        print('Queue, status, permissions and rename checks passed')
        from datetime import datetime,timezone
        from cogs.partnership import record_partnership_message
        user.roles=[NS(id=12)]
        rep=MagicMock(spec=discord.Member,id=78,guild=guild,bot=False)
        user.bot=False
        post=NS(id=2,channel=ch,guild=guild,author=user,mentions=[rep],created_at=datetime.now(timezone.utc),content='https://discord.gg/Test',embeds=[])
        for n in (1,0):
            assert await record_partnership_message(post,12,b.db)==n
        partners=b.tree.get_command('partnership').get_command('stats').binding
        assert [p['invite_url'] async for p in partners.records(77,66)]==['https://discord.gg/Test']
        assert not b.tree.get_command("autoresponse") and not b.tree.get_command("buttonpanel")
        auto=b.tree.get_command("autoresponder").get_command("add").binding
        buttons=b.tree.get_command("buttonresponder").get_command("add").binding
        post.webhook_id=None
        post.content="HELLO"
        post.author.display_name="Kaze"
        post.guild.name="Shop"
        post.delete=AsyncMock()
        pic=NS(content_type="image/png", size=4, read=AsyncMock(return_value=b"test"))
        upload=interaction()
        upload.response.is_done=MagicMock(return_value=True)
        await buttons.add.callback(buttons,upload,"details","Details",reply="Info",image=pic)
        upload.followup.send.assert_awaited_once()
        await buttons.add.callback(buttons,interaction(),"shop",url="https://example.com")
        await buttons.add.callback(buttons,interaction(),"rules",channel=NS(guild=guild,jump_url="https://discord.com/channels/77/44"))
        await buttons.add.callback(buttons,interaction(),"invalid",url="javascript:test")
        assert len(await b.db.fetchall("SELECT name FROM responder_buttons")) == 3
        await auto.add.callback(auto,interaction(),"bad","{addbutton:missing}")
        assert not await b.db.fetchone("SELECT * FROM responder_rules")
        await auto.add.callback(auto,interaction(),"hello {delete}","Hi {user}! {addbutton} {addbutton:shop} {addbutton:rules}",button="details")
        await auto.on_message(post)
        post.delete.assert_awaited_once()
        assert ch.send.call_args.args[0]=="Hi Kaze!"
        policy = ch.send.call_args.kwargs["allowed_mentions"]
        assert policy.users and policy.roles and not policy.everyone and not policy.replied_user
        private,link,jump=ch.send.call_args.kwargs["view"].children
        assert link.url=="https://example.com" and jump.url.endswith("/77/44")
        click=interaction()
        await private.callback(click)
        answer=click.response.send_message.call_args
        assert answer.args[0]=="Info" and answer.kwargs["file"].fp.read()==b"test" and answer.kwargs["ephemeral"]
        click.guild_id=999
        await private.callback(click)
        assert "no longer active" in click.response.send_message.call_args.args[0]
        await buttons.edit.callback(buttons,interaction(),"details",reply="Changed")
        click.guild_id=77
        await private.callback(click)
        assert click.response.send_message.call_args.args[0]=="Changed"
        await buttons.delete.callback(buttons,interaction(),"details")
        assert await b.db.fetchone("SELECT 1 FROM responder_buttons WHERE name='details'")
        await buttons.list_buttons.callback(buttons,interaction())
        await auto.list_rules.callback(auto,interaction())
        choice=(await auto.choices(interaction(),"hell"))[0]
        await auto.edit.callback(auto,interaction(),choice.value,response="Plain <@&123456789012345678> <@123456789012345679>")
        await auto.on_message(post)
        assert set(ch.send.call_args.kwargs["allowed_mentions"].to_dict()["parse"]) == {"roles","users"}
        assert ch.send.call_args.args[0]=="Plain <@&123456789012345678> <@123456789012345679>" and "view" not in ch.send.call_args.kwargs
        post.delete.assert_awaited_once()
        await buttons.delete.callback(buttons,interaction(),"details")
        await private.callback(click)
        assert "no longer active" in click.response.send_message.call_args.args[0]
        await auto.delete.callback(auto,interaction(),"hello")
        assert not await b.db.fetchone("SELECT * FROM responder_rules")
        print("Responder migration, tags, actions, server isolation and management passed")
        for expression, expected in [
            ("chim 35*3*2", "**35 × 3 × 2 = 210**"),
            ("chim 10/2", "**10 / 2 = 5**"),
            ("CHIM 1 + 2 + 3 + 4", "**1 + 2 + 3 + 4 = 10**"),
            ("chim 10+2*3-8/4", "**10 + 2 × 3 - 8 / 4 = 14**"),
            ("chim 20/2/5", "**20 / 2 / 5 = 2**"),
            ("chim -2*-3--4", "**-2 × -3 - -4 = 10**"),
            ("chim 1/3*3", "**1 / 3 × 3 = 1**"),
            ("chim 0.1+.2+0.3", "**0.1 + .2 + 0.3 = 0.6**"),
            ("chim 35*3/0", "❌ Can't divide by zero."),
        ]:
            reply = AsyncMock()
            await b.on_message(NS(id=800, author=user, channel=ch, guild=guild, content=expression, reply=reply))
            reply.assert_awaited_once_with(expected)
        for invalid in ("amaya 35*3*2", "AMAYA 1+2", "chim 2**3", "chim hello", "chim 2+", "chim 5*2abc", "35*3*2"):
            assert bot.math_reply(invalid) is None
        print("Chained math and precedence checks passed")
        sticky_data.save_sticky_data({'55':{'content':'shop','messageId':'120'}})
        old=NS(delete=AsyncMock())
        dest.get_partial_message=MagicMock(return_value=old)
        await b.refresh_sticky(dest)
        old.delete.assert_awaited_once()
        assert sticky_data.load_sticky_data()['55']['messageId']=='333'
        print('Partnership, autoresponse, sticky checks passed')
        from test_warranty import check_warranties
        await check_warranties(b)
        await check_order_renames(b)
        from test_decor import check_decor
        await check_decor(b)
        del b.schedule_sticky_refresh
        from test_sticky import check_stickies
        await check_stickies(b)
if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,PORT='',DEV_GUILD_ID=''):
        sticky_data.FILE_PATH=Path(d)/'sticky.json'
        asyncio.run(test(),loop_factory=OfflineLoop)
