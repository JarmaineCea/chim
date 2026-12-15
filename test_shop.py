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
                conn.execute("INSERT INTO queue_orders (guild_id,source_channel_id,message_id,item,quantity,deliver_to,added_by) VALUES (1,2,3,'old','1','user',4)")
            conn.close()
            b.db.path=path
            await b.setup_hook()
            assert (await b.db.fetchone('SELECT status FROM queue_orders WHERE message_id=3'))['status']=='noted'
            await b.db.close()
        b.db.path=':memory:'
        await b.db.connect()
        cmds={cmd.qualified_name for cmd in b.tree.walk_commands()}
        print(len(cmds),'commands and groups')
        assert {'ticket rename','ticket move','queue','deliver account','deliver custom','sticky copy','partnership stats','autoresponse add','tip','ban','kick','ping','send','embed'}<=cmds
        for cmd in b.tree.get_commands():cmd.to_dict(b.tree)
        from cogs.tickets import renamed_ticket_channel as rename
        assert rename('1000.vp')==rename('1000','vp')=='1000．vp'
        assert rename('done')=='done' and rename('!!!') is None
        assert len(rename('a'*150,'b'*150))<=100
        from cogs.queue import OrderButtons
        from cogs.deliver import build_view
        assert build_view(True).is_persistent()
        q=b.get_cog('Queue')
        ch=MagicMock(spec=discord.TextChannel,id=44)
        dest=MagicMock(spec=discord.TextChannel,id=55)
        user=MagicMock(spec=discord.Member,id=66,mention='<@66>')
        user.guild_permissions=discord.Permissions(manage_messages=True)
        guild=MagicMock(id=77)
        guild.get_channel_or_thread.return_value=dest
        def interaction():
            return NS(channel=ch,channel_id=44,user=user,client=b,guild=guild,guild_id=77,response=AsyncMock(),followup=AsyncMock(),edit_original_response=AsyncMock())
        i=interaction()
        await b.db.execute('INSERT INTO queue_config VALUES (?,?)',(77,55))
        sent=NS(id=333,channel=dest,add_reaction=AsyncMock(),edit=AsyncMock())
        dest.send=AsyncMock(return_value=sent)
        ch.send=AsyncMock()
        b.schedule_sticky_refresh=MagicMock()
        with patch.dict(os.environ,ORDER_REACTIONS='⏳,✅'):
            await q.queue.callback(q,i,'vp','1000',app_commands.Choice(name='gcash',value='gcash'),275.0)
        sent.content=dest.send.call_args.kwargs['content']
        print(ascii(sent.content))
        assert sent.add_reaction.await_count==2 and '₱275' in sent.content and '<@66>' in sent.content
        assert ch.send.await_count==1 and b.schedule_sticky_refresh.called
        i.message=sent
        for status in ['processing','delivered','processing']:
            await OrderButtons().update_status(i,status)
        assert sent.edit.await_count==2
        assert (await b.db.fetchone("SELECT status FROM queue_orders"))['status']=='delivered'
        user.guild_permissions=discord.Permissions.none()
        user.roles=[]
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
        auto=b.tree.get_command('autoresponse').get_command('add').binding
        await auto.add.callback(auto,interaction(),'hello {delete}','Hi!')
        post.content='HELLO'
        post.delete=AsyncMock()
        await auto.on_message(post)
        post.delete.assert_awaited_once()
        assert ch.send.call_args.args[0]=='Hi!'
        await auto.remove.callback(auto,interaction(),'hello')
        assert not await b.db.fetchone('SELECT * FROM shop_responses')
        await b.on_message(NS(author=user,channel=ch,guild=guild,content='amaya 10/2',reply=AsyncMock()))
        sticky_data.save_sticky_data({'55':{'content':'shop','messageId':'120'}})
        old=NS(delete=AsyncMock())
        dest.fetch_message=AsyncMock(return_value=old)
        await b.refresh_sticky(dest,force=True)
        old.delete.assert_awaited_once()
        assert sticky_data.load_sticky_data()['55']['messageId']=='333'
        print('Partnership, autoresponse, sticky checks passed')
if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,PORT='',DEV_GUILD_ID=''):
        sticky_data.FILE_PATH=Path(d)/'sticky.json'
        asyncio.run(test(),loop_factory=OfflineLoop)
