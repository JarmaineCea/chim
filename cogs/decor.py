"""Discord collectibles search and per-server Amaya PHP quotes."""
import asyncio
import json
import logging
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import aiohttp
import discord
from discord import ui
from discord.ext import commands, tasks

log = logging.getLogger(__name__)
API = "https://itemshop.gg/api/v1/shop/discord"
SOURCE = "https://itemshop.gg/discord"
SNAPSHOT = Path(__file__).with_name("decor_catalog.json")
REFRESH_SECONDS = 120
NO_PINGS = discord.AllowedMentions.none()


@dataclass(frozen=True)
class Tier:
    regular: int | None
    gift: int | None
    login_nb: int
    login_regular: int


# Keyed by Discord's PHP price WITH NB. A regular price can also be another
# item's NB price, so an unqualified peso amount isn't enough to set a tier.
TIERS = {
    209: Tier(250, 110, 80, 90),
    250: Tier(339, 130, 90, 140),
    295: Tier(380, 140, 95, 165),
    339: Tier(425, 150, 135, 225),
    359: Tier(None, None, 145, 250),
    380: Tier(440, 190, 165, 260),
    425: Tier(475, 210, 220, 290),
    459: Tier(539, 230, 255, 350),
}

# Estimated Discord PH tiers for individual cosmetics only. The catalog
# sometimes reports the Orbs option instead of the regular USD listing.
# These are price bands, not currency conversions or bundle prices.
CATALOG_NB = {
    ("orbs", 4100): 209,
    ("usd", 5.99): 209,
    ("usd", 7.99): 250,
    ("usd", 8.99): 295,
    ("usd", 9.99): 339,
    ("usd", 10.99): 380,
    ("usd", 12.99): 425,
    ("usd", 15.99): 459,
}
SINGLE_TYPES = {"avatar decoration", "nameplate", "profile effect", "profile frame"}

# The same bundle price can buy different quantities across collections.
# Only infer a count when the collection has a single known unit tier AND
# that tier and bundle listing match an observed pair.
PACK_SIZES = {
    ("orbs", 209): {7600: 2, 11000: 3, 14400: 4},
    ("usd", 250): {14.99: 2, 20.99: 3},
    ("usd", 295): {16.99: 2, 23.99: 3, 30.99: 4},
    ("usd", 339): {17.99: 2},
    ("usd", 380): {19.99: 2, 28.99: 3, 37.99: 4},
    ("usd", 425): {23.99: 2, 34.99: 3},
    ("usd", 459): {28.99: 2},
}

# Confirmed pieces and per-piece NB tier when the feed omits the contents.
KNOWN_BUNDLES = {
    "1447609132822560808": (295, ("Avatar Decoration", "Nameplate", "Profile Effect")),
    "1488891531095052519": (380, ("Avatar Decoration", "Nameplate", "Profile Effect")),
    "1427463138634109025": (None, ("Avatar Decoration", "Nameplate", "Profile Effect")),
    "1565507897952174111": (None, ("Avatar Decoration", "Nameplate", "Profile Effect")),
}


def estimate_nb(kind, price):
    if kind.strip().casefold() not in SINGLE_TYPES:
        return None
    try:
        amount = float(price.get("amount"))
    except (ValueError, TypeError):
        return None
    return CATALOG_NB.get((str(price.get("currency")).strip().casefold(), amount))


def tier_label(nb):
    regular = TIERS[nb].regular
    return f"₱{nb} with NB" + (f"  ·  ₱{regular} without NB" if regular else "  ·  Log-in only")


def bundle_original(dc_nb, dc_regular, url):
    """Only confirmed whole-bundle prices belong in the Discord comparison."""
    check = f"[View in Shop](<{url}>)" if url else "View in Shop"
    if dc_nb is None and dc_regular is None:
        return check
    return "  ·  ".join(
        f"{f'₱{price:,}' if price is not None else check} {label}"
        for price, label in ((dc_nb, "with NB"), (dc_regular, "without NB"))
    )


def quote(nb, count=None, *, dc_nb=None, dc_regular=None, shop_url=None):
    t = TIERS[nb]
    qty = count or 1
    original = tier_label(nb)
    heading = "**Shop prices**"
    if count:
        heading += f"  ·  {count} items"
        original = bundle_original(dc_nb, dc_regular, shop_url)
    gift = f"₱{t.gift * qty:,}" if t.gift else "No listed price"
    return (f"**Original DC price**  {original}\n\n"
            f"{heading}\n"
            f"**Gift link**  {gift}\n"
            f"**Log-in**  ₱{t.login_nb * qty:,} with NB  ·  ₱{t.login_regular * qty:,} without NB")


@dataclass(frozen=True)
class Item:
    sku: str
    name: str
    category: str
    kind: str
    image: str
    includes: str = ""
    orbs: bool = False
    estimated_nb: int | None = None
    piece_count: int | None = None
    inferred_count: bool = False

    @property
    def is_bundle(self):
        return self.kind.casefold() == "bundle"

    @property
    def url(self):
        return "https://discord.com/shop#itemSkuId=" + self.sku


# Reference item supplied by the shop. Its example price isn't an Amaya tier.
EXAMPLE = Item("1488891531095052519", "Chococat Bundle", "Hello Kitty and Friends", "Bundle",
               "https://cdn.discordapp.com/media/v1/collectibles-shop/1488891531095052519/static",
               "Avatar Decoration, Nameplate, Profile Effect", estimated_nb=380, piece_count=3)


def bundle_info(sku, price, contents, section_tier):
    """Count before shortening the display list. Multiple parts can share a type."""
    known_nb, known_parts = KNOWN_BUNDLES.get(sku, (None, ()))
    unit = known_nb if known_parts else section_tier
    if contents:
        count = 0
        tiers = set()
        for part in contents:
            quantity = part.get("quantity", 1) if isinstance(part, dict) else 1
            if type(quantity) is not int or quantity < 1:
                return unit, None, False
            count += quantity
            if isinstance(part, dict):
                tier = estimate_nb(part.get("type") or "", part.get("price") or {})
                if tier:
                    tiers.add(tier)
        if tiers:
            unit = next(iter(tiers)) if len(tiers) == 1 else None
        return unit, count, False
    if known_parts:
        return unit, len(known_parts), False
    currency = str(price.get("currency")).casefold()
    try:
        amount = float(price.get("amount"))
    except (ValueError, TypeError):
        return unit, None, False
    count = PACK_SIZES.get((currency, unit), {}).get(amount)
    return unit, count, bool(count)


def parse_catalog(payload):
    data = payload["data"]
    if data.get("game") != "discord" or not isinstance(data["sections"], list):
        raise ValueError("Not a Discord shop response")
    source = ((payload.get("meta") or {}).get("attribution") or {}).get("url") or SOURCE
    if not re.fullmatch(r"https://itemshop\.gg(?:/[\w/-]*)?", source):
        source = SOURCE
    items = {}
    for section in data["sections"]:
        if section.get("upcoming"):
            continue
        entries = section.get("items") or []
        tiers = {estimate_nb(entry["type"], entry.get("price") or {}) for entry in entries
                 if (entry.get("type") or "").casefold() in SINGLE_TYPES and not entry.get("soldOut")}
        section_tier = next(iter(tiers)) if len(tiers) == 1 else None
        for raw in entries:
            sku = str(raw.get("id"))
            if raw.get("soldOut") or not re.fullmatch(r"[0-9]{16,20}", sku) or not raw.get("name"):
                continue
            image = (raw.get("images") or {}).get("card") or ""
            if not re.fullmatch(r"https://(?:cdn\.discordapp\.com|media\.discordapp\.net|itemshop\.gg)/[^\s]+", image):
                image = f"https://cdn.discordapp.com/media/v1/collectibles-shop/{sku}/static"
            parts = []
            contents = raw.get("contents") or []
            for part in contents:
                name = (part.get("type") or part.get("name")) if isinstance(part, dict) else part
                if isinstance(name, str) and name and name not in parts:
                    parts.append(name)
            includes = ", ".join(parts)[:180]
            if not includes and sku in KNOWN_BUNDLES:
                includes = ", ".join(KNOWN_BUNDLES[sku][1])
            price = raw.get("price") or {}
            kind = (raw.get("type") or "Collectible")[:60]
            orbs = str(price.get("currency")).lower() in ("orb", "orbs")
            nb = estimate_nb(kind, price)
            count, inferred = None, False
            if kind.casefold() == "bundle":
                nb, count, inferred = bundle_info(sku, price, contents, section_tier)
            if sku not in items or (items[sku].orbs and not orbs):
                items[sku] = Item(sku, raw["name"][:100], (section.get("title") or "Discord Shop")[:100],
                                  kind, image, includes, orbs, nb, count, inferred)
    # A rotation can temporarily report zero items with stale=false. Don't
    # replace a usable catalog or load an empty snapshot from earlier builds.
    if not items:
        raise ValueError("No readable Discord items")
    return list(items.values()), source, bool(data.get("stale"))


def normalize(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def search(items, query):
    key = normalize(query)
    key = re.sub(r"\bdr doom\b", "doctor doom", key)
    if not key:
        return []
    found = []
    for item in items:
        name = normalize(item.name)
        if key == item.sku or key == name:
            rank = 0
        elif name.startswith(key):
            rank = 1
        elif key in name:
            rank = 2
        elif all(word in normalize(f"{item.name} {item.kind} {item.category}") or
                 (word == "marvel" and item.category == "Avengers: Doomsday")
                 for word in key.split()):
            rank = 3
        else:
            continue
        found.append((rank, item))
    found.sort(key=lambda pair: (pair[0], pair[1].name.casefold(), pair[1].kind))
    return [item for _, item in found]


class Catalog:
    def __init__(self, db):
        self.db = db
        self.lock = asyncio.Lock()
        self.next_fetch = 0
        self.current = None
        self.etag = None
        self.offline = False
        self.auto_sync = False
        self.archive = {}
        self.first_seen = {}
        self.snapshot = None
        self.snapshot_date = ""
        self.shop_date = ""

    async def bundled(self):
        if self.snapshot is None:
            try:
                raw = await asyncio.to_thread(SNAPSHOT.read_text, encoding="utf-8")
                payload = json.loads(raw)
                self.snapshot = parse_catalog(payload)
                self.snapshot_date = payload["data"].get("shopDate") or ""
            except (OSError, KeyError, TypeError, AttributeError, ValueError):
                log.exception("Cannot load bundled decoration catalog")
                self.snapshot = ([EXAMPLE], None, True)
        return self.snapshot

    async def lookup(self, query):
        items, source, stale = await self.get()
        if stale and self.shop_date:
            bundled = await self.bundled()
            if self.snapshot_date > self.shop_date:
                # An older database may predate the release bundled with an update.
                saved = {item.sku: item for item in bundled[0]}
                for item in items:
                    saved.setdefault(item.sku, item)
                items = list(saved.values())
                if query.casefold() == "latest":
                    return items, SOURCE, True
        if query.casefold() == "latest":
            # Preserve shop order for each batch. Discord can allocate IDs before release.
            newest = sorted(items, key=lambda i: self.first_seen.get(i.sku, 0), reverse=True)
            return newest, source, stale
        results = search(items, query)
        if not results:
            previous = self.archive.copy()
            for item in (await self.bundled())[0]:
                previous.setdefault(item.sku, item)
            for item in items:
                previous.pop(item.sku, None)
            results = search(previous.values(), query)
            if results:
                return results, SOURCE, True
        return results, source, stale

    async def refresh(self):
        headers = {"User-Agent": "Chim-Amaya/1.0 (Discord decoration search)"}
        if self.etag:
            headers["If-None-Match"] = self.etag
        async with aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=20)) as client:
            async with client.get(API, headers=headers, allow_redirects=False) as response:
                if response.status == 304 and self.current is not None:
                    await self.db.execute("UPDATE decor_catalog SET fetched=? WHERE id=1", (int(time.time()),))
                    return
                if response.status == 429:
                    self.next_fetch = time.time() + max(REFRESH_SECONDS, int(response.headers.get("Retry-After", "120")))
                response.raise_for_status()
                payload = await response.json()
                parsed = parse_catalog(payload)
                etag = response.headers.get("ETag")
                now = int(time.time())
                previous = self.current or await self.bundled()
                archive = self.archive.copy()
                if previous is not self.snapshot:
                    archive.update((i.sku, i) for i in previous[0])
                seen = self.first_seen.copy()
                for item in previous[0]:
                    seen.setdefault(item.sku, 0)
                for item in parsed[0]:
                    archive.pop(item.sku, None)
                    seen.setdefault(item.sku, now)
                # Save the live feed and its history atomically, without replacing
                # the feed's listings with products that have rotated out.
                payload["_archive"] = [asdict(item) for item in archive.values()]
                payload["_first_seen"] = seen
                await self.db.execute("INSERT OR REPLACE INTO decor_catalog VALUES (1,?,?,?)",
                                      (etag, now, json.dumps(payload, separators=(",", ":"))))
                self.archive, self.first_seen = archive, seen
                self.shop_date = payload["data"].get("shopDate") or ""
                self.current, self.etag = parsed, etag

    async def get(self, *, background=False):
        if self.lock.locked() or (self.current and self.auto_sync and not background):
            items, source, stale = self.current or await self.bundled()
            return items, source, stale or self.offline
        async with self.lock:
            if self.current is None and not self.next_fetch:
                row = await self.db.fetchone("SELECT * FROM decor_catalog WHERE id=1")
                if row:
                    try:
                        cached = json.loads(row["payload"])
                        parsed = parse_catalog(cached)
                        self.archive = {i["sku"]: Item(**i) for i in cached.get("_archive", [])}
                        self.first_seen = cached.get("_first_seen", {})
                        self.shop_date = cached["data"].get("shopDate") or ""
                        self.current = parsed
                    except (KeyError, TypeError, AttributeError, ValueError):
                        log.warning("Ignoring invalid cached decoration data")
                    else:
                        self.next_fetch = row["fetched"] + REFRESH_SECONDS
                        self.etag = row["etag"]
            if time.time() >= self.next_fetch:
                self.next_fetch = time.time() + REFRESH_SECONDS
                try:
                    await self.refresh()
                    self.offline = False
                except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, TypeError, AttributeError, ValueError) as exc:
                    log.warning("Shop refresh failed (%s). Keeping saved results.", exc or type(exc).__name__)
                    self.offline = True
            if self.current is None:
                self.current = await self.bundled()
                self.offline = True
            items, source, stale = self.current
            return items, source, stale or self.offline



async def can_price(db, interaction):
    if interaction.permissions.manage_guild:
        return True
    row = await db.fetchone("SELECT staff_role_id FROM ticket_config WHERE guild_id=?", (interaction.guild_id,))
    return bool(row and any(role.id == row["staff_role_id"] for role in interaction.user.roles))


def clean(text):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(" ".join(text.split())))


async def saved_price(db, guild_id, sku):
    row = await db.fetchone("SELECT * FROM decor_tiers WHERE guild_id=? AND sku=?", (guild_id, sku))
    return dict(row) if row else {}


class BundleEditor(ui.Modal, title="Save bundle pricing"):
    def __init__(self, db, guild_id, item, nb, saved):
        super().__init__(timeout=300)
        self.db, self.guild_id, self.item, self.nb = db, guild_id, item, nb
        self.fields = []
        for label, default, required in (
            (f"Item count at ₱{nb} each with NB", saved.get("piece_count") or item.piece_count, True),
            ("Discord bundle PHP with NB (optional)", saved.get("bundle_nb"), False),
            ("Discord bundle PHP without NB (optional)", saved.get("bundle_regular"), False),
        ):
            field = ui.TextInput(default=str(default) if default else None, required=required, max_length=8)
            self.add_item(ui.Label(text=label, component=field))
            self.fields.append(field)

    async def on_submit(self, interaction):
        if interaction.guild_id != self.guild_id or not await can_price(self.db, interaction):
            return await interaction.response.send_message("Staff only.", ephemeral=True)
        try:
            count, dc_nb, dc_regular = [int(f.value.strip()) if f.value.strip() else None for f in self.fields]
            if not count or count < 2 or any(p is not None and p < 1 for p in (dc_nb, dc_regular)):
                raise ValueError
        except ValueError:
            return await interaction.response.send_message(
                "Enter at least two items and use positive whole pesos for any prices.", ephemeral=True)
        await self.db.execute(
            """INSERT OR REPLACE INTO decor_tiers
               (guild_id,sku,nb_php,piece_count,bundle_nb,bundle_regular) VALUES (?,?,?,?,?,?)""",
            (self.guild_id, self.item.sku, self.nb, count, dc_nb, dc_regular))
        await interaction.response.send_message(
            f"Saved **{clean(self.item.name)}** for this server.\n" +
            quote(self.nb, count, dc_nb=dc_nb, dc_regular=dc_regular, shop_url=self.item.url),
            allowed_mentions=NO_PINGS, ephemeral=True)


class SaveTier(ui.View):
    """Offered privately to staff only after previewing a price."""
    def __init__(self, db, guild_id, item, nb):
        super().__init__(timeout=120)
        self.db, self.guild_id, self.item, self.nb = db, guild_id, item, nb
        if self.nb is None:
            self.save.label = "Clear saved tier"
            self.save.style = discord.ButtonStyle.danger
        elif item.is_bundle:
            self.save.label = "Set count & save bundle"

    @ui.button(label="Save for this item", style=discord.ButtonStyle.primary)
    async def save(self, interaction, button):
        if interaction.guild_id != self.guild_id or not await can_price(self.db, interaction):
            return await interaction.response.send_message("Staff only.", ephemeral=True)
        if self.nb is None:
            await self.db.execute("DELETE FROM decor_tiers WHERE guild_id=? AND sku=?", (self.guild_id, self.item.sku))
            status = "Saved tier cleared. Automatic estimates will show when available."
        elif self.item.is_bundle:
            saved = await saved_price(self.db, self.guild_id, self.item.sku)
            return await interaction.response.send_modal(
                BundleEditor(self.db, self.guild_id, self.item, self.nb, saved))
        else:
            await self.db.execute("INSERT OR REPLACE INTO decor_tiers (guild_id,sku,nb_php) VALUES (?,?,?)",
                                  (self.guild_id, self.item.sku, self.nb))
            status = "Saved for this server."
        await interaction.response.edit_message(content=status + " New searches will reflect this change.", view=None)
        self.stop()


class PricePicker(ui.Select):
    def __init__(self, db, item=None):
        options = [discord.SelectOption(label=tier_label(nb), value=str(nb)) for nb in TIERS]
        options.append(discord.SelectOption(label="My price isn't listed", value="other"))
        hint = "Choose the DC price of ONE item (PHP)" if item and item.is_bundle else "Choose the price shown in Discord (PHP)"
        super().__init__(placeholder=hint, options=options)
        self.db, self.item = db, item

    async def callback(self, interaction):
        nb = int(self.values[0]) if self.values[0] in {str(n) for n in TIERS} else None
        text = quote(nb) if nb else "No matching tier. Please ask staff for a quote."
        options = {}
        if self.item:
            if self.item.is_bundle and nb:
                saved = await saved_price(self.db, interaction.guild_id, self.item.sku)
                count = saved.get("piece_count") or self.item.piece_count
                if count:
                    text = quote(nb, count, dc_nb=saved.get("bundle_nb"), dc_regular=saved.get("bundle_regular"),
                                 shop_url=self.item.url)
                    if self.item.inferred_count and not saved.get("piece_count"):
                        text += "\n-# Estimated item count · confirm in Discord."
                else:
                    text = "Staff need to confirm the number of items before quoting this bundle."
            text = f"**{clean(self.item.name)}** · {clean(self.item.kind)}\n" + text
            if await can_price(self.db, interaction):
                options["view"] = SaveTier(self.db, interaction.guild_id, self.item, nb)
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS, **options)


class Results(ui.LayoutView):
    def __init__(self, cog, guild_id, requester, items, source, stale, index=0):
        super().__init__(timeout=600)
        self.cog, self.guild_id, self.requester = cog, guild_id, requester
        self.items, self.source, self.stale, self.index = items, source, stale, index

    async def render(self):
        item = self.items[self.index]
        db = self.cog.bot.db
        row = await saved_price(db, self.guild_id, item.sku)
        lines = [f"### {clean(item.name)}", f"**Category**  {clean(item.category)}",
                 f"**Type**  {clean(item.kind)}"]
        if item.includes:
            lines.append(f"**Includes**  {clean(item.includes)}")
        count = row.get("piece_count") or item.piece_count
        nb = row.get("nb_php", item.estimated_nb)
        if item.is_bundle and not count:
            lines.append("\n**Bundle price**  Staff need to confirm the item count.")
        elif nb in TIERS:
            lines.append("\n" + quote(nb, count, dc_nb=row.get("bundle_nb"), dc_regular=row.get("bundle_regular"),
                                      shop_url=item.url))
            if item.inferred_count and not row.get("piece_count"):
                lines.append("-# Estimated bundle · confirm the item count and tier in Discord.")
            elif not row and item.sku not in KNOWN_BUNDLES:
                lines.append("-# Estimated tier · check the Discord price before ordering.")
        elif item.orbs:
            lines.append("\nNo confirmed PHP tier. If Discord shows a peso price, choose it below.")
        else:
            lines.append("\nChoose your Discord price below for a private Amaya quote.")
        if self.stale:
            lines.append("-# Saved listing. Check availability in Discord.")
        card = ui.Container(ui.Section(ui.TextDisplay("\n".join(lines)), accessory=ui.Thumbnail(item.image)))
        controls = ui.ActionRow(ui.Button(label="View in Shop", url=item.url))
        if len(self.items) > 1:
            for label, delta in (("Previous", -1), ("Next", 1)):
                target = self.index + delta
                button = ui.Button(label=label, disabled=not 0 <= target < len(self.items))
                async def change(interaction, page=target):
                    if interaction.user.id != self.requester:
                        return await interaction.response.send_message("Run your own `.search` to browse.", ephemeral=True)
                    updated = Results(self.cog, self.guild_id, self.requester, self.items, self.source, self.stale, page)
                    await interaction.response.edit_message(view=await updated.render(), allowed_mentions=NO_PINGS)
                    self.stop()
                button.callback = change
                controls.add_item(button)
        card.add_item(controls)
        card.add_item(ui.ActionRow(PricePicker(db, item)))
        footer = f"猫 amaya ♡  ·  {self.index+1}/{len(self.items)}"
        if self.source:
            footer += f"  ·  [Data from itemshop.gg](<{self.source}>)"
        card.add_item(ui.TextDisplay("-# " + footer))
        self.add_item(card)
        return self


class Decor(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.catalog = Catalog(bot.db)

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.sync_catalog.is_running():
            self.catalog.auto_sync = True
            self.sync_catalog.start()

    def cog_unload(self):
        self.catalog.auto_sync = False
        self.sync_catalog.cancel()

    @tasks.loop(seconds=30)
    async def sync_catalog(self):
        # get() enforces the two-minute fetch interval and server retry delays.
        try:
            await self.catalog.get(background=True)
        except Exception:
            log.exception("Decoration sync failed, will retry")

    @commands.Cog.listener()
    async def on_message(self, message):
        if not message.guild or message.author.bot or message.webhook_id:
            return
        parts = message.content.strip().split(maxsplit=1)
        if not parts or parts[0].casefold() != ".search":
            return
        query = parts[1].strip() if len(parts) > 1 else ""
        options = dict(allowed_mentions=NO_PINGS, mention_author=False)
        if not query or query.casefold() == "prices" or len(query) > 120:
            view = ui.View(timeout=600)
            view.add_item(PricePicker(self.bot.db))
            sent = await message.reply("Try `.search Chococat Bundle` or choose a Discord PHP price below.",
                                       view=view, **options)
        else:
            results, source, stale = await self.catalog.lookup(query)
            if results:
                view = Results(self, message.guild.id, message.author.id, results, source, stale)
                sent = await message.reply(view=await view.render(), **options)
            else:
                note = ("No match in the saved catalog. Try a shorter name." if stale and source else
                        "The shop catalog didn't load. Try again in a couple of minutes." if stale else
                        "No match in the current shop. Try a shorter name.")
                sent = await message.reply(note + " Use `.search prices` for a PHP quote.", **options)
        self.bot.schedule_sticky_refresh(message.channel, after_id=sent.id)


async def setup(bot):
    await bot.add_cog(Decor(bot))
