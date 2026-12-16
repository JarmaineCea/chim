"""Notification policy for new channel messages authored by staff."""
import re
import discord

CHANNEL = discord.AllowedMentions(users=True, roles=True, everyone=False, replied_user=False)
_TOKEN = re.compile(r"(?<!\\)<@([!&]?)([0-9]{1,20})>")
_CODE = re.compile(r"(`+).*?\1", re.S)


def _targets(text):
    for match in _TOKEN.finditer(_CODE.sub("", text or "")):
        yield ("&" if match[1] == "&" else "", match[2])


def public_post(**payload):
    """Legacy embeds need visible mentions in content. V2 TextDisplays work directly."""
    payload["allowed_mentions"] = CHANNEL
    embeds = payload.get("embeds") or ([payload["embed"]] if payload.get("embed") else [])
    if not embeds:
        return payload
    content = payload.get("content") or ""
    seen = set(_targets(content))
    extra = []
    for embed in embeds:
        texts = [embed.title, embed.description, embed.author.name, embed.footer.text]
        for field in embed.fields:
            texts.extend((field.name, field.value))
        for text in texts:
            for target in _targets(text):
                if target not in seen:
                    seen.add(target)
                    extra.append("<@" + "".join(target) + ">")
    if extra:
        combined = "\n".join(filter(None, (content, " ".join(extra))))
        if len(combined.encode("utf-16-le")) > 4000:
            # Keep long announcements deliverable without truncating their text.
            return payload
        payload["content"] = combined
    return payload
