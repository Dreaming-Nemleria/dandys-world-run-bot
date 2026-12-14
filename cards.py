"""cards.py — Lab Cards players can bring into The Labs

Names and effects come from the Dandy's World wiki (December 2026) and live in assets/cards.json.
To add a card, put its name and effect in that file and restart the bot.
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

import config
from text import strip_links

# Cards

_FILE = Path(__file__).parent / "assets" / "cards.json"

# card name -> what it does
EFFECTS = {
    name: effect
    for group in json.loads(_FILE.read_text(encoding="utf-8")).values()
    for name, effect in group.items()
}

NAME_LIMIT = 40


# Reading what players type

def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


_BY_KEY = {_key(name): name for name in EFFECTS}
# "Boxten ward" is as natural to type as "Ward: Boxten"
_BY_KEY |= {_key(f"{n.split(': ')[1]} ward"): n for n in EFFECTS if n.startswith("Ward: ")}


def canonical(typed: str) -> str:
    """Return the official card name, allowing for typos, or the text unchanged if unknown."""
    key = _key(typed)
    if key in _BY_KEY:
        return _BY_KEY[key]
    close = difflib.get_close_matches(key, _BY_KEY, n=1, cutoff=0.85)
    return _BY_KEY[close[0]] if close else typed[:NAME_LIMIT]


def parse(text: str) -> tuple[list[str], list[str]]:
    """Split typed cards on commas or new lines. Returns the deck and any cards over the limit."""
    typed = (part.strip(" \t-•*") for part in re.split(r"[,;\n]", strip_links(text)))
    names = list(dict.fromkeys(canonical(t) for t in typed if t))
    return names[:config.MAX_CARDS], names[config.MAX_CARDS:]


def short_effect(name: str, limit: int = 90) -> str:
    """The card's effect cut to one short line, or an empty string for unknown cards."""
    effect = EFFECTS.get(name, "")
    return effect if len(effect) <= limit else effect[:limit - 1].rstrip() + "…"
