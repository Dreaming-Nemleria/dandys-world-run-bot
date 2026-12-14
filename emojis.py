"""emojis.py — toon emojis, uploaded to the bot's own application so they work in every server"""

from __future__ import annotations

from pathlib import Path

import discord

import storage
import toons

EMOJI_DIR = Path(__file__).parent / "assets" / "emojis"

_app_emojis: dict[str, discord.Emoji] = {}


async def sync_app_emojis(client: discord.Client) -> None:
    """Upload any emoji in assets/emojis that the application doesn't have yet."""
    try:
        for emoji in await client.fetch_application_emojis():
            _app_emojis[emoji.name] = emoji
    except discord.HTTPException as e:
        print(f"[WARNING] Could not load application emojis, using text labels: {e}")
        return

    missing = [p for p in sorted(EMOJI_DIR.glob("*.png")) if p.stem not in _app_emojis]
    if missing:
        print(f"Uploading {len(missing)} toon emojis (first start only)...")
    for path in missing:
        try:
            _app_emojis[path.stem] = await client.create_application_emoji(
                name=path.stem, image=path.read_bytes()
            )
        except discord.HTTPException as e:
            print(f"[WARNING] Could not upload emoji {path.name}: {e}")


def emoji_map(guild: discord.Guild, names) -> dict[str, discord.Emoji]:
    """Map toon names to emojis. A server's own choice wins over the built-in one."""
    overrides = storage.get_emoji_overrides(guild.id)
    result = {}
    for name in names:
        override = overrides.get(name)
        if override == "":
            continue
        emoji = discord.utils.get(guild.emojis, name=override) if override else None
        emoji = emoji or _app_emojis.get(toons.emoji_name(name))
        if emoji:
            result[name] = emoji
    return result


def find_guild_emoji(guild: discord.Guild, text: str) -> discord.Emoji | None:
    """Find a server emoji from a mention like <:name:id>, from :name:, or from a plain name."""
    text = text.strip()
    partial = discord.PartialEmoji.from_str(text)
    if partial.id:
        return discord.utils.get(guild.emojis, id=partial.id)
    return discord.utils.get(guild.emojis, name=text.strip(":"))
