"""checks.py — finds missing permissions before they cause trouble, and says how to fix them"""

from __future__ import annotations

import discord

import storage
from embeds import plural

# Permission checks

def _missing(perms: discord.Permissions, **names: str) -> str:
    """Names of the permissions that aren't allowed, ready to show."""
    if perms.administrator:
        return ""
    return ", ".join(f"**{label}**" for flag, label in names.items() if not getattr(perms, flag))


def post_problem(here: discord.Permissions) -> str:
    """Say why a signup post wouldn't work in a channel, or return an empty string."""
    missing = _missing(here, view_channel="View Channel", embed_links="Embed Links")
    return f"I can't keep a post updated in this channel. Give me {missing} here." if missing else ""


def signup_chat_problem(channel, here: discord.Permissions) -> str:
    if not isinstance(channel, discord.TextChannel):
        return "Start the run in a server text channel so I can lock signup chat."
    missing = _missing(here, manage_channels="Manage Channels", manage_roles="Manage Roles")
    return f"I can't lock signup chat. Give me {missing} here." if missing else ""


def ping_problem(here: discord.Permissions, role: discord.Role | None) -> str:
    """Say why a run ping wouldn't reach anyone, or return an empty string."""
    if not role:
        return "There's no role to ping. Pick one in `/raid setup`."
    if role.mentionable or not _missing(here, mention_everyone="Mention Everyone"):
        return ""
    return f"I can't ping {role.mention}. Give me **Mention Everyone**, or let anyone mention the role."


def voice_problem(guild: discord.Guild) -> str:
    missing = _missing(
        guild.me.guild_permissions,
        view_channel="View Channel", connect="Connect", manage_channels="Manage Channels",
        manage_roles="Manage Roles", use_voice_activation="Use Voice Activity",
    )
    return f"Give me {missing}." if missing else ""


def nickname_problem(guild: discord.Guild) -> str:
    if _missing(guild.me.guild_permissions, manage_nicknames="Manage Nicknames"):
        return "Give me **Manage Nicknames**."
    above = sum(
        m.top_role >= guild.me.top_role
        for m in guild.members if not m.bot and m.id != guild.owner_id
    )
    if not above:
        return ""
    return (
        f"My role is too low to rename {plural(above, 'member')}. "
        "Drag it higher in **Server Settings > Roles**."
    )


def setup_check(guild: discord.Guild, here: discord.Permissions, ping_role) -> str:
    """One line per feature, for /raid setup."""
    results = {
        "Signup posts": post_problem(here),
        "Voice channels": voice_problem(guild),
        "Nicknames": nickname_problem(guild),
        "Run ping": ping_problem(here, ping_role) if ping_role else "",
    }
    lines = [f"❌ {name}: {text}" if text else f"✅ {name}" for name, text in results.items()]
    if not ping_role:
        lines[-1] = "➖ Run ping: no role picked (optional)"
    return "\n".join(lines)


# Roles that skip push-to-talk

def ptt_roles(guild: discord.Guild, default_names: list[str]) -> list[discord.Role]:
    """The roles picked in /raid setup, or the ones with the default names if nobody picked any."""
    ids = storage.get_ptt_role_ids(guild.id)
    if ids is None:
        return [r for r in guild.roles if r.name in default_names]
    return [r for r in guild.roles if r.id in ids]


# Welcome message

def welcome_channel(guild: discord.Guild) -> discord.TextChannel | None:
    """The server's welcome channel, or the first channel where everyone can chat."""
    def usable(channel) -> bool:
        return not _missing(
            channel.permissions_for(guild.me),
            view_channel="View Channel", send_messages="Send Messages",
            embed_links="Embed Links",
        )

    if guild.system_channel and usable(guild.system_channel):
        return guild.system_channel
    for channel in guild.text_channels:
        everyone = channel.permissions_for(guild.default_role)
        if everyone.view_channel and everyone.send_messages and usable(channel):
            return channel
    return None
