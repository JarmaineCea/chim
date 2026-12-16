"""Server-scoped saved cards shared by the editor and message commands."""
import json
import re

import discord
from utils.spacing import spaced
from discord import ui

from utils.auto_buttons import check_url, NO_PINGS

URLS = {"thumbnail", "image", "author_icon", "footer_icon", "title_url", "author_url", "url"}


def fill(value, user, guild):
    values = {"user": user.mention, "user_name": discord.utils.escape_markdown(discord.utils.escape_mentions(user.display_name)),
              "server_name": discord.utils.escape_markdown(discord.utils.escape_mentions(guild.name)),
              "member_count": str(guild.member_count or 0), "user_avatar": user.display_avatar.url,
              "server_icon": guild.icon.url if guild.icon else ""}
    return re.sub(r"\{(user|user_name|server_name|member_count|user_avatar|server_icon)\}",
                  lambda match: values[match[1]], value)


def field_text(field, user, guild):
    label = spaced(fill(field["name"], user, guild))
    value = spaced(fill(field["value"], user, guild))
    return f"**{label}**\n{value}"


def footer_text(data, user, guild):
    template = data.get("footer", "")
    if data.get("show_members") and "{member_count}" not in template:
        template = " • ".join(filter(None, (template, "Members: {member_count}")))
    return spaced(fill(template, user, guild), 2048)


def render(view, data, user, guild, *, preview=False):
    """Only this portion of the editor is copied to the public message."""
    def value(key):
        raw = fill(data.get(key, ""), user, guild)
        return raw if key in URLS or key in ("color", "alt") else spaced(raw, 4000)

    def linked(key):
        label, url = value(key), value(key + "_url")
        return f"[{label}](<{url}>)" if label and url else label

    def block(text, icon):
        if not text:
            return
        part = ui.TextDisplay(text)
        if icon:
            part = ui.Section(part, accessory=ui.Thumbnail(icon))
        card.add_item(part)

    for key in URLS:
        if data.get(key):
            if data[key] == "{server_icon}" and not guild.icon:
                continue
            check_url(value(key))
    for key in ("author", "title"):
        if value(key + "_url") and not value(key):
            raise ValueError(f"Add a {key} for this link.")
    color = value("color").lstrip("#")
    if data.get("color") and not re.fullmatch(r"[0-9a-fA-F]{6}", color):
        raise ValueError("Enter a six-digit hex color or clear the box.")
    if value("intro"):
        view.add_item(ui.TextDisplay(value("intro")))
    card = ui.Container(accent_colour=int(color, 16) if color else None)
    author = linked("author")
    if value("author_icon") and not author:
        raise ValueError("Add an author name for the icon.")
    block(f"**{author}**" if author else "", value("author_icon"))
    title = linked("title")
    main = [f"### {title}" if title else "", value("body")]
    for field in data.get("Field", []):
        main.append(field_text(field, user, guild))
    text = "\n".join(filter(None, main))
    if value("thumbnail") and not text:
        raise ValueError("Add a title or description before adding a thumbnail.")
    block(text, value("thumbnail"))
    if value("image"):
        card.add_item(ui.MediaGallery(discord.MediaGalleryItem(
            value("image"), description=value("alt") or None)))
    footer = footer_text(data, user, guild)
    if data.get("timestamp"):
        footer = " • ".join(filter(None, [footer, discord.utils.format_dt(discord.utils.utcnow(), "f")]))
    if value("footer_icon") and not footer:
        raise ValueError("Add footer text or a timestamp for the footer icon.")
    block("-# " + footer if footer else "", value("footer_icon"))
    if data.get("Link"):
        row = ui.ActionRow()
        for link in data["Link"]:
            check_url(link["url"])
            row.add_item(ui.Button(label=spaced(link["name"], 80), url=link["url"]))
        card.add_item(row)
    if not card.children:
        if not preview:
            raise ValueError("Add some card content before posting.")
        card.add_item(ui.TextDisplay("### Your card\nChoose Text to start writing."))
    view.add_item(card)
    if sum(len(i.content.encode("utf-16-le")) // 2 for i in view.walk_children()
           if isinstance(i, ui.TextDisplay)) > 3750:
        raise ValueError("Shorten the card to 3,750 characters including formatting.")


def compact_layout(data):
    # Only a native embed can shrink the gap beside a section thumbnail.
    return bool(data.get("thumbnail") and not data.get("image") and not data.get("rounded"))


def compact_payload(data, user, guild):
    def value(key):
        raw = fill(data.get(key, ""), user, guild)
        return raw if key in URLS or key == "color" else spaced(raw, 4000)

    body = [value("body")]
    for field in data.get("Field", []):
        body.append(field_text(field, user, guild))
    embed = discord.Embed(title=value("title") or None, url=value("title_url") or None,
                          description="\n".join(filter(None, body)) or None)
    if value("color"):
        embed.colour = int(value("color").lstrip("#"), 16)
    if value("author"):
        embed.set_author(name=value("author"), icon_url=value("author_icon") or None,
                         url=value("author_url") or None)
    if value("thumbnail"):
        embed.set_thumbnail(url=value("thumbnail"))
    footer = footer_text(data, user, guild)
    if footer:
        embed.set_footer(text=footer, icon_url=value("footer_icon") or None)
    if data.get("timestamp"):
        embed.timestamp = discord.utils.utcnow()
    if any(len(value(key).encode("utf-16-le"))//2 > limit for key,limit in
           (("intro",2000), ("title",256), ("author",256), ("footer",2048))):
        raise ValueError("Shorten the greeting, title, author or footer for compact mode.")
    return dict(content=value("intro") or None, embed=embed)


def link_buttons(data):
    return [ui.Button(label=spaced(link["name"], 80), url=link["url"]) for link in data.get("Link", [])]



TAG = re.compile(r"\{embed\s*:\s*([^{}]+)\}", re.I)


class CardError(discord.app_commands.AppCommandError):
    """A template cannot be sent. Never fall back to posting the literal tag."""


def append_buttons(layout, extra):
    if extra:
        for start in range(0, len(extra.children), 5):
            layout.add_item(ui.ActionRow(*extra.children[start:start+5]))


def card_payload(data, user, guild, *, before="", after="", buttons=None, file=None):
    view = ui.LayoutView(timeout=None)
    if before:
        view.add_item(ui.TextDisplay(before))
    render(view, data, user, guild)
    if after:
        view.add_item(ui.TextDisplay(after))
        if sum(len(i.content.encode("utf-16-le"))//2 for i in view.walk_children()
               if isinstance(i, ui.TextDisplay)) > 4000:
            raise ValueError("Shorten the text around the card.")
    if file:
        view.add_item(ui.MediaGallery(discord.MediaGalleryItem(file)))
    payload = {"allowed_mentions": NO_PINGS}
    links = data.get("Link", [])
    if (compact_layout(data) and not after and
            len(links) + (len(buttons.children) if buttons else 0) <= 25):
        compact = compact_payload(data, user, guild)
        text = "\n".join(filter(None, [before, compact["content"]]))
        if len(text.encode("utf-16-le")) <= 4000:
            compact["content"] = text or None
            actions = ui.View(timeout=None)
            for item in link_buttons(data) + (buttons.children if buttons else []):
                actions.add_item(item)
            return dict(payload, **compact, view=actions if actions.children else None)
    append_buttons(view, buttons)
    return dict(payload, view=view)


async def resolve(db, guild, user, template, *, buttons=None, transform=None, file=None):
    """Expand only a configured template, before substituting member-supplied text."""
    if not template or "{embed" not in template.lower():
        return None
    matches = list(TAG.finditer(template))
    if len(matches) != 1 or template.lower().count("{embed") != 1:
        raise CardError("Use one saved card per message, like {embed:welcome}.")
    ref = matches[0]
    name = ref[1].strip()
    query = "SELECT data FROM embed_cards WHERE guild_id=? AND name=?"
    row = await db.fetchone(query, (guild.id, name))
    if not row and name.startswith("[") and name.endswith("]"):
        row = await db.fetchone(query, (guild.id, name[1:-1].strip()))
    if not row:
        raise CardError("Saved embed not found in this server. Check /embed list.")
    # A card already occupies its own line. Keep additional blank lines.
    before = template[:ref.start()].removesuffix("\n").removesuffix("\r")
    after = template[ref.end():].removeprefix("\r").removeprefix("\n")
    if transform:
        before, after = transform(before), transform(after)
    try:
        return card_payload(json.loads(row["data"]), user, guild, before=spaced(before),
                            after=spaced(after), buttons=buttons, file=file)
    except ValueError as exc:
        raise CardError(str(exc)) from exc


async def refresh_panel(message, buttons):
    """Preserve the saved card and link buttons when panel actions change."""
    if message.flags.components_v2:
        view = ui.LayoutView.from_message(message, timeout=None)
        for child in list(view.children):
            if isinstance(child, ui.ActionRow):
                view.remove_item(child)
        append_buttons(view, buttons)
    else:
        view = ui.View(timeout=None)
        for row in message.components:
            for component in getattr(row, "children", []):
                if getattr(component, "url", None):
                    view.add_item(ui.Button.from_component(component))
        for item in buttons.children:
            view.add_item(item)
    await message.edit(view=view, allowed_mentions=NO_PINGS)
