"""Builds a self-contained HTML transcript of a channel that looks like Discord."""
from __future__ import annotations

import html
import io

import discord

CSS = """
body{background:#313338;color:#dbdee1;font-family:'gg sans','Segoe UI',Helvetica,Arial,sans-serif;margin:0}
header{background:#2b2d31;padding:20px 24px;border-bottom:1px solid #1e1f22}
header h1{margin:0 0 6px;font-size:20px;color:#f2f3f5}
header p{margin:2px 0;font-size:13px;color:#b5bac1}
header dl{display:grid;gap:12px;margin:16px 0;overflow-wrap:anywhere}
header dt{font-weight:700;color:#f2f3f5}
header dd{margin:3px 0 0}
header code{background:#1e1f22;padding:2px 5px;border-radius:3px}
header .mention{color:#c9cdfb;font-weight:700}
.msgs{padding:16px 24px}
.msg{display:flex;gap:14px;padding:6px 0}
.msg img.av{width:40px;height:40px;border-radius:50%;flex-shrink:0}
.name{font-weight:600;color:#f2f3f5}
.bot{background:#5865f2;color:#fff;font-size:10px;padding:1px 4px;border-radius:3px;margin-left:4px}
.time{font-size:12px;color:#949ba4;margin-left:6px}
.content{white-space:pre-wrap;word-wrap:break-word;margin-top:2px;line-height:1.4}
.embed{border-left:4px solid #5865f2;background:#2b2d31;border-radius:4px;padding:8px 12px;margin-top:6px;max-width:520px}
.embed .t,.embed>div{white-space:pre-wrap;overflow-wrap:anywhere}
.embed .t{font-weight:600;color:#f2f3f5}
.att a{color:#00a8fc}
.att img{max-width:400px;max-height:300px;border-radius:6px;margin-top:6px;display:block}
"""


def _esc(text: str | None) -> str:
    return html.escape(text or "")


def component_text(components) -> str:
    """Preserve text from Discord layout cards in the HTML history."""
    parts = []
    for component in components:
        if isinstance(component, discord.TextDisplay):
            for line in component.content.split("\n"):
                if line.startswith("-# "):
                    parts.append(f"<small>{_esc(line[3:])}</small>")
                elif line.startswith("**") and ":** " in line:
                    label, answer = line[2:].split(":** ", 1)
                    parts.append(f"<b>{_esc(label)}:</b> {_esc(answer)}")
                elif line.startswith("**") and line.endswith("**") and len(line) >= 4:
                    parts.append(f"<b>{_esc(line[2:-2])}</b>")
                else:
                    parts.append(_esc(line).replace("**staff**", "<b>staff</b>"))
        elif isinstance(component, discord.SectionComponent):
            parts.append(component_text(component.children))
        elif isinstance(component, discord.Container):
            parts.append(f'<div class="embed">{component_text(component.children)}</div>')
    return "\n".join(parts)


async def build_transcript(channel: discord.TextChannel, *, opener: discord.abc.User | None = None,
                           closed_by: discord.abc.User | None = None,
                           ticket: dict | None = None, moderator: discord.abc.User | None = None,
                           filename: str | None = None) -> discord.File:
    rows: list[str] = []
    count = 0
    async for m in channel.history(limit=None, oldest_first=True):
        count += 1
        parts = [f'<div class="content">{_esc(m.clean_content)}</div>' if m.content else ""]
        card = component_text(m.components)
        if card:
            parts.append(f'<div class="content">{card}</div>')
        for e in m.embeds:
            color = f"#{e.colour.value:06x}" if e.colour else "#5865f2"
            fields = "".join(
                f"<div><b>{_esc(f.name)}</b><br>{_esc(f.value)}</div>" for f in e.fields
            )
            parts.append(
                f'<div class="embed" style="border-color:{color}">'
                f'<div class="t">{_esc(e.title)}</div>'
                f'<div class="content">{_esc(e.description)}</div>{fields}</div>'
            )
        for a in m.attachments:
            if a.content_type and a.content_type.startswith("image/"):
                parts.append(f'<div class="att"><a href="{_esc(a.url)}">{_esc(a.filename)}</a>'
                             f'<img src="{_esc(a.url)}" alt=""></div>')
            else:
                parts.append(f'<div class="att"><a href="{_esc(a.url)}">📎 {_esc(a.filename)}</a></div>')
        bot_tag = '<span class="bot">BOT</span>' if m.author.bot else ""
        rows.append(
            f'<div class="msg"><img class="av" src="{_esc(m.author.display_avatar.url)}" alt="">'
            f'<div><span class="name">{_esc(m.author.display_name)}</span>{bot_tag}'
            f'<span class="time">{m.created_at.strftime("%Y-%m-%d %H:%M UTC")}</span>'
            f'{"".join(parts)}</div></div>'
        )

    meta = [f"<p>Server: {_esc(channel.guild.name)}</p>", f"<p>Messages: {count}</p>"]
    if ticket:
        owner_name = "@" + opener.display_name if opener else f"User {ticket['owner_id']}"
        mod_name = "@" + moderator.display_name if moderator else f"User {ticket['moderator_id']}"
        fields = [
            ("Ticket Owner", f'<span class="mention">{_esc(owner_name)}</span>'),
            ("Ticket Name", f'Current: <code>{_esc(ticket["current_name"])}</code> '
                            f'Original: <code>{_esc(ticket["original_name"])}</code>'),
            ("Panel Name", _esc(ticket["panel_name"])),
            ("Count", str(int(ticket["number"]))),
            ("Moderator", f'<span class="mention">{_esc(mod_name)}</span>'),
        ]
        if ticket.get("warranty"):
            fields.append(("Warranty", _esc(ticket["warranty"])))
        meta.insert(0, "<dl>" + "".join(
            f"<div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in fields
        ) + "</dl>")
    if opener:
        meta.append(f"<p>Opened by: {_esc(str(opener))} ({opener.id})</p>")
    if closed_by:
        meta.append(f"<p>Closed by: {_esc(str(closed_by))} ({closed_by.id})</p>")
    doc = (
        f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>Transcript #{_esc(channel.name)}</title>'
        f"<style>{CSS}</style></head><body><header><h1>#{_esc(channel.name)}</h1>{''.join(meta)}</header>"
        f'<div class="msgs">{"".join(rows)}</div></body></html>'
    )
    return discord.File(io.BytesIO(doc.encode("utf-8")), filename=filename or f"transcript-{channel.id}.html")
