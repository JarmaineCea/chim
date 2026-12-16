"""Protect intentional spacing at display time, never in the saved template."""
import re

# Ignore inline and fenced code, including literal values copied by customers.
_CODE_OR_SPACE = re.compile(r"(?P<code>\x60{3}[\s\S]*?\x60{3}|\x60{2}[^\n]*?\x60{2}|\x60[^\n]*?\x60)|"
                            r"(?P<spaces> {2,})|(?P<blank>^$)", re.MULTILINE)


def spaced(text, limit=2000):
    if not text:
        return text

    def protect(match):
        if match["code"]:
            return match[0]
        if match["spaces"]:
            # Keep a normal break opportunity and Markdown's separator space.
            return " " + "\u00a0" * (len(match[0]) - 1)
        return "\u200b"

    result = _CODE_OR_SPACE.sub(protect, text)
    if result.startswith((" ", "\t")):
        result = "\u200b" + result
    if result.endswith((" ", "\t", "\u00a0")):
        result += "\u200b"
    # Never truncate a message just to insert invisible padding.
    if len(result.encode("utf-16-le")) // 2 > limit:
        return text
    return result
