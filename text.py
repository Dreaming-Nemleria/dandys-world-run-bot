"""text.py — keeps links out of everything hosts and players type, except a real Roblox link"""

from __future__ import annotations

import re

# The host part has to be followed by "/", so roblox.com.evil.com and roblox.com@evil.com don't match
_ROBLOX = re.compile(
    r"(?<![\w./@:-])(?:https?://)?((?:(?:www|web)\.)?roblox\.com/[\w\-./?=&%#+]+|ro\.blox\.com/[\w\-./?=&%#+]+)",
    re.IGNORECASE | re.ASCII,
)


def find_roblox_link(text: str) -> str | None:
    """Return only the Roblox link from some text, or None if there isn't one."""
    match = _ROBLOX.search(text)
    return f"https://{match[1]}" if match else None


def strip_links(text: str) -> str:
    """Remove web links, including ones hidden behind other text."""
    return re.sub(r"\S*(?:://|discord\.gg/)\S*", "", text, flags=re.IGNORECASE).strip()
