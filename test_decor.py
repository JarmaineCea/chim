"""Offline search, price picker, permission and catalog regression checks."""
import asyncio
import json
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from cogs.decor import Catalog, EXAMPLE, PricePicker, TIERS, quote, search, parse_catalog, estimate_nb, bundle_info


async def check_decor(bot):
    expected = [
        (209,250,100,80,90), (250,339,120,90,140), (295,380,135,95,165),
        (339,425,155,135,225), (359,425,165,145,250), (380,440,180,165,260),
        (425,475,210,220,290), (459,539,225,255,350),
    ]
    for nb, regular, gift, login_nb, login_regular in expected:
        t = TIERS[nb]
        assert (t.regular,t.gift,t.login_nb,t.login_regular) == (regular,gift,login_nb,login_regular)
        assert "$" not in quote(nb)
        assert [line.split("**")[1] for line in quote(nb).splitlines() if line] == [
            "Original DC price", "Shop prices", "Gift link", "Log-in"]
        assert f"**Gift link**  ₱{gift}" in quote(nb).splitlines()
        assert f"**Gift link**  ₱{gift * 3}" in quote(nb, 3).splitlines()
    for price, nb in ((5.99,209),(7.99,250),(8.99,295),(9.99,339),(10.99,380),(12.99,425),(15.99,459)):
        assert estimate_nb("Avatar Decoration", dict(currency="USD",amount=price)) == nb
    assert estimate_nb("Bundle", dict(currency="USD",amount=15.99)) is None
    assert estimate_nb("Avatar Decoration", dict(currency="Orbs",amount=3500)) is None
    assert estimate_nb("Avatar Decoration", dict(currency="USD",amount=None)) is None
    for tier, size in ((295,3),(425,2),(None,None)):
        assert bundle_info("x",dict(currency="USD",amount=23.99),[],tier)[1] == size
    # Count entries, even if they have the same cosmetic type.
    assert bundle_info("x",{},[{"type":"Nameplate"}]*3,209)==(209,3,False)
    assert bundle_info("x",{},[{"type":"Nameplate","quantity":4}],209)==(209,4,False)
    assert "₱495" in quote(359,3) and "₱435" in quote(359,3)
    for nb_price, regular_price, expected in (
        (None, None, "View in Shop"),
        (700, None, "₱700 with NB  ·  View in Shop without NB"),
        (None, 900, "View in Shop with NB  ·  ₱900 without NB"),
        (700, 900, "₱700 with NB  ·  ₱900 without NB"),
    ):
        result = quote(295,3,dc_nb=nb_price,dc_regular=regular_price)
        assert result.splitlines()[0] == "**Original DC price**  " + expected
        assert "Per item" not in result and "bought separately" not in result
        assert all(p in result for p in ("₱405","₱285","₱495"))
    row = dict(id=EXAMPLE.sku, name=EXAMPLE.name, type="Bundle", price=dict(currency="USD",amount=28.99))
    other = dict(row, id="1234567890123456789",name="Chococat",type="Avatar Decoration")
    snow = dict(other, id="1574561354172338366", name="Hello Kitty Snowfall")
    angry = dict(other, id="1144308439720394944", name="Angry", price=dict(currency="Orbs",amount=4100))
    woods = dict(row,id="1447609132822560808",name="Woodsprites Bundle",price=dict(currency="USD",amount=23.99))
    payload = dict(data=dict(game="discord", sections=[
        dict(title="Avatar",items=[woods]),
        dict(title="Anime",items=[angry,dict(angry,name="Angry Bundle",id="1234567890123456788",type="Bundle",
                                             price=dict(currency="Orbs",amount=7600))]),
        dict(title="Winter Hello Kitty And Friends",items=[snow]),
        dict(title="Hello Kitty and Friends",items=[row,other,row,dict(other,soldOut=True,id="3333333333333333333")]),
        dict(title="Later",upcoming=True,items=[dict(row,id="4444444444444444444")])]))
    items, source, stale = parse_catalog(payload)
    assert len(items)==6 and not stale and source.startswith("https://itemshop.gg/")
    assert search(items, "CHOCocat   bUnDLE")[0].sku == EXAMPLE.sku
    assert search(items, "avatar chococat")[0].sku == other["id"]
    assert search(items, "!!!") == []
    cog = bot.get_cog("Decor")
    offline = Catalog(bot.db)
    with patch.object(offline,"refresh",AsyncMock(side_effect=asyncio.TimeoutError)), patch("cogs.decor.log.warning"):
        saved, attribution, unavailable = await offline.get()
        assert unavailable and attribution == source
        assert search(saved, "angry")[0].sku == angry["id"]
        assert search(saved, "hello kitty snowfall")
        assert search(saved, "woodsprites bundle")[0].piece_count == 3
        avengers, _, _ = await offline.lookup("avengers doomsday")
        assert len(avengers) == 20 and sum(item.is_bundle for item in avengers) == 4
        assert search(saved, "marvel") == avengers
        assert search(saved, "dr doom bundle")[0].sku == "1579650400896946267"
        latest, _, _ = await offline.lookup("latest")
        assert {i.sku for i in latest[:20]} == {i.sku for i in avengers}
        assert not await bot.db.fetchone("SELECT 1 FROM decor_catalog")
    reply = AsyncMock()
    msg = NS(guild=NS(id=708),author=NS(bot=False,id=703),webhook_id=None,
             content=".searched x", channel=object(),reply=reply)
    await cog.on_message(msg)
    reply.assert_not_awaited()
    msg.content=".search angry"
    with patch.object(cog, "catalog", offline):
        await cog.on_message(msg)
        result = reply.await_args.kwargs["view"]
        rendered = str(result.to_components())
        assert result.items[0].sku == angry["id"] and len(result.items) > 1
        assert "Check availability in Discord" in rendered and "₱100" in rendered
    msg.content=".search prices"
    await cog.on_message(msg)
    assert isinstance(reply.await_args.kwargs["view"].children[0],PricePicker)
    msg.content=".SEARCH chococat"
    response = MagicMock(status=200, headers={"ETag":"cached"},json=AsyncMock(return_value=payload))
    client = MagicMock()
    client.return_value.__aenter__.return_value = MagicMock()
    client.return_value.__aenter__.return_value.get.return_value.__aenter__.return_value=response
    empty = dict(data=dict(game="discord", itemCount=0, sections=[], stale=False))
    await bot.db.execute("INSERT INTO decor_catalog VALUES (1, 'empty', ?, ?)",
                         (int(time.time()), json.dumps(empty)))
    with patch("cogs.decor.aiohttp.ClientSession",client):
        with patch("cogs.decor.log.warning"):
            await cog.on_message(msg)
        assert (await Catalog(bot.db).get())[0] == items
        assert client.call_count==1
        # A later empty refresh must preserve the previous items on disk and in memory.
        response.json.return_value = empty
        response.headers = {"ETag":"empty"}
        cache = Catalog(bot.db)
        await cache.get()
        cache.next_fetch = 0
        with patch("cogs.decor.log.warning"):
            fallback, _, unavailable = await cache.get()
        assert unavailable and search(fallback, "hello kitty snowfall")[0].sku == snow["id"]
        assert cache.etag == "cached" and (await Catalog(bot.db).get())[0] == items
    view = reply.await_args.kwargs["view"]
    assert view.items[0].sku == other["id"]
    assert "**Gift link**" not in str(view.to_components())
    nxt = next(i for i in view.walk_children() if getattr(i,"label",None)=="Next")
    user = NS(id=703,roles=[])
    interaction = NS(guild_id=708,permissions=NS(manage_guild=False),user=user,response=AsyncMock())
    await nxt.callback(interaction)
    second = interaction.response.edit_message.await_args.kwargs["view"]
    rendered=str(second.to_components())
    assert EXAMPLE.url in rendered and "Profile Effect" in rendered and "Data from itemshop.gg" in rendered
    assert "₱540" in rendered
    picker = next(i for i in second.walk_children() if isinstance(i,PricePicker))
    with patch.object(PricePicker,"values",["250"]):
        await picker.callback(interaction)
        args = interaction.response.send_message.await_args
        assert args.kwargs["ephemeral"] and "view" not in args.kwargs and "₱360" in args.args[0]
        interaction.permissions.manage_guild=True
        await picker.callback(interaction)
    save=interaction.response.send_message.await_args.kwargs["view"]
    interaction.permissions.manage_guild=False
    await save.save.callback(interaction)
    assert not await bot.db.fetchone("SELECT 1 FROM decor_tiers")
    interaction.permissions.manage_guild=True
    await save.save.callback(interaction)
    modal=interaction.response.send_modal.await_args.args[0]
    assert modal.to_components()[0]["component"]["value"]=="3"
    with patch.object(type(modal.fields[0]),"value",property(lambda f:f.default or "")):
        await modal.on_submit(interaction)
    msg.content=".search Chococat Bundle"
    await cog.on_message(msg)
    rendered=str(reply.await_args.kwargs["view"].to_components())
    assert all(price in rendered for price in ("₱360","₱270","₱420")) and "$28" not in rendered
    msg.guild.id=709
    interaction.guild_id=msg.guild.id
    await cog.on_message(msg)
    assert "₱360" not in str(reply.await_args.kwargs["view"].to_components())
    msg.content=".search angry"
    await cog.on_message(msg)
    result=reply.await_args.kwargs["view"]
    rendered=str(result.to_components())
    assert result.items[0].sku == angry["id"] and "Estimated tier" in rendered
    assert all(value in rendered for value in ("₱100","₱80","₱90"))
    assert any(isinstance(i,PricePicker) for i in result.walk_children())
    await bot.db.execute("INSERT INTO decor_tiers (guild_id,sku,nb_php) VALUES (?,?,?)",(709,angry["id"],250))
    await cog.on_message(msg)
    rendered=str(reply.await_args.kwargs["view"].to_components())
    assert "Estimated tier" not in rendered and "₱120" in rendered and "₱100" not in rendered
    msg.content=".search angry bundle"
    await cog.on_message(msg)
    rendered=str(reply.await_args.kwargs["view"].to_components())
    assert "2 items" in rendered and "₱200" in rendered and "₱100" not in rendered
    msg.content=".search woodsprites bundle"
    await cog.on_message(msg)
    result=reply.await_args.kwargs["view"]
    rendered=str(result.to_components())
    assert "3 items" in rendered and "bought separately" not in rendered
    assert "**Original DC price**  [View in Shop](<https://discord.com/shop#itemSkuId=1447609132822560808>)" in rendered
    assert "₱885" not in rendered and "₱1,140" not in rendered
    assert all(p in rendered for p in ("₱405","₱285","₱495"))
    picker=next(i for i in result.walk_children() if isinstance(i,PricePicker))
    with patch.object(PricePicker,"values",["295"]):
        await picker.callback(interaction)
    staff_view=interaction.response.send_message.await_args.kwargs["view"]
    await staff_view.save.callback(interaction)
    modal=interaction.response.send_modal.await_args.args[0]
    fields=dict(zip(modal.fields,["4","700","900"]))
    with patch.object(type(modal.fields[0]),"value",property(fields.get)):
        await modal.on_submit(interaction)
    await cog.on_message(msg)
    rendered=str(reply.await_args.kwargs["view"].to_components())
    assert "**Original DC price**  ₱700 with NB  ·  ₱900 without NB" in rendered
    assert all(p in rendered for p in ("4 items","₱700","₱900","₱540","₱380","₱660"))
    # A background rotation adds a product, removes one, and updates a duplicate.
    fresh = dict(other, id="1000000000000001", name="Brand New Sparkle")
    rotated = dict(data=dict(game="discord", sections=[
        dict(title="December", items=[dict(other,name="Updated Chococat"),fresh,fresh])]))
    response.json.return_value = rotated
    response.headers = {"ETag":"rotation"}
    cog.catalog.next_fetch = 0
    with patch("cogs.decor.aiohttp.ClientSession", client), patch("cogs.decor.time.time",return_value=time.time()+3):
        await cog.sync_catalog()
        await cog.sync_catalog()
    assert client.call_count == 3
    restored = Catalog(bot.db)
    newest, _, stale = await restored.lookup("latest")
    assert not stale and [i.sku for i in newest] == [fresh["id"],other["id"]]
    assert newest[1].name == "Updated Chococat"
    older, _, stale = await restored.lookup("angry bundle")
    assert stale and older[0].sku == "1234567890123456788"
    msg.content = ".search latest"
    await cog.on_message(msg)
    assert reply.await_args.kwargs["view"].items[0].name == "Brand New Sparkle"
    print("Decor catalog, search, paging, PHP tiers, permissions and cache passed")
