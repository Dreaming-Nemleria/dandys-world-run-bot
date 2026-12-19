"""toons.py — the Dandy's World roster (checked against the wiki for v1.1.3, December 2026)

To add a new toon: put its name in the right list below and drop a matching
DW<Name>.png (letters only) into assets/emojis. The bot uploads it on the next start.
For the picture on the join card, also add <Name>.png to assets/art.
"""

from __future__ import annotations

import re
from pathlib import Path

# Roster

MAIN = ["Astro", "Pebble", "Shelly", "Sprout", "Vee", "Bassie", "Bobette", "Gourdy"]

REGULAR = [
    "Blot", "Boxten", "Brightney", "Brusha", "Connie", "Cosmo", "Finn", "Flutter",
    "Gigi", "Glisten", "Goob", "Looey", "Poppy", "Razzle & Dazzle", "Rodger", "Scraps",
    "Shrimpo", "Squirm", "Teagan", "Tisha", "Toodles", "Waxwell", "Yatta",
]

HOLIDAY = [
    "Cocoa", "Eggson", "Flyte",
    "Eclipse", "Ribecca", "Soulvester",
    "Coal", "Ginger", "Rudie",
]

# Developer-only, so not offered by default. Servers can still add them in /raid setup.
LETHAL = ["Dandy", "Dessa", "Dioda", "Dyle"]

PLAYABLE = MAIN + REGULAR + HOLIDAY

# The spot where players choose their own toon. Custom toons can't use this name.
ANY = "Any Toon"

# Discord allows 25 options per menu, and custom toons share the holiday menu.
SELECT_LIMIT = 25
MAX_CUSTOM_TOONS = SELECT_LIMIT - len(HOLIDAY)


# Lookup helpers

ART_DIR = Path(__file__).parent / "assets" / "art"

def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower().replace(" and ", " "))


_BY_KEY = {_key(name): name for name in PLAYABLE + LETHAL}


def canonical(name: str) -> str:
    """Return the official spelling of a toon's name, or the name unchanged if it isn't one."""
    return _BY_KEY.get(_key(name), name.strip())


def _file_name(toon: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", toon)


def emoji_name(toon: str) -> str:
    return "DW" + _file_name(toon)


def art_path(toon: str) -> Path | None:
    """The toon's full-body picture, or None for custom toons and open run roles."""
    path = ART_DIR / f"{_file_name(toon)}.png"
    return path if toon in PLAYABLE and path.exists() else None


def group(names) -> list[tuple[str, list[str]]]:
    """Split toon names into up to 3 labelled menus of at most 25, skipping empty ones."""
    names = list(names)
    custom = [n for n in names if n not in PLAYABLE]
    groups = [
        # Servers upgraded from the old bot can have more custom toons than the holiday menu fits
        ("Main characters", [n for n in names if n in MAIN] + custom[MAX_CUSTOM_TOONS:]),
        ("Regular toons", [n for n in names if n in REGULAR]),
        (
            "Holiday and custom toons" if custom else "Holiday toons",
            [n for n in names if n in HOLIDAY] + custom[:MAX_CUSTOM_TOONS],
        ),
    ]
    return [(label, members) for label, members in groups if members]
