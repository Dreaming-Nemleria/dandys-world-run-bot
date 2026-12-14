"""embeds.py — embed builders and formatting for Dandy's World Run Bot"""

from __future__ import annotations

import time
from collections import Counter

import discord

import cards
import config
import toons
from runs import Run, RunSetup

# Up to this many slots get their own button and embed field. Bigger runs use menus and lists.
BUTTON_LIMIT = 20
FIELD_LIMIT = 1024
EMBED_LIMIT = 6000


# Formatting helpers

def _format_section_lines(raw: str, empty: str) -> str:
    """
    Convert a raw multi-line string into a blockquote list.
    Strips blank lines and any leading dashes or bullets the user typed.
    """
    lines = []
    for line in raw.splitlines():
        line = line.strip().lstrip("-•* ").strip()
        if line:
            lines.append(f"> - {line}")
    return "\n".join(lines) if lines else f"> - {empty}"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def join_capped(parts: list[str], sep: str, limit: int = FIELD_LIMIT) -> str:
    """Join parts, ending with "…and N more" if they would go over Discord's length limit."""
    text = sep.join(parts)
    if len(text) <= limit:
        return text
    kept = []
    for i, part in enumerate(parts):
        tail = f"{sep}…and {len(parts) - i} more"
        if len(sep.join([*kept, part])) + len(tail) > limit:
            return sep.join(kept) + tail
        kept.append(part)
    return sep.join(kept)


def toon_label(name: str, emojis: dict) -> str:
    return f"{emojis[name]} {name}" if name in emojis else name


def _header(run: Run) -> str:
    return f"**{run.setup.kind} Run ({run.count})**"


def _voice_label(setup: RunSetup) -> str:
    return "Voice activity on" if setup.voice_activity_on else "Push to talk"


# Signup post

def build_run_embed(run: Run) -> discord.Embed:
    setup = run.setup
    header = _header(run)
    if setup.floor:
        header += f"  •  Floor {setup.floor}"
    desc_lines = [
        header,
        f"Host: {run.host}  •  {setup.region or 'NA'}",
        f"VC: {run.vc.mention}  •  {_voice_label(setup)}",
        "",
        f"**Rules**\n{_format_section_lines(setup.rules, 'No specific rules listed.')}",
        f"**Banned**\n{_format_section_lines(setup.banned, 'Nothing listed.')}",
    ]
    embed = discord.Embed(
        title=run.title, description="\n".join(desc_lines), color=config.EMBED_COLOR
    )
    if setup.is_lab:
        _add_card_field(embed, run)
    if len(run.players) <= BUTTON_LIMIT:
        _add_slot_fields(embed, run)
        embed.set_footer(text="Click a button below to sign up. Click another one to switch.")
    else:
        _add_list_fields(embed, run)
        embed.set_footer(text="Pick from a menu below to sign up. Pick again to switch.")
    return embed


def _add_card_field(embed: discord.Embed, run: Run) -> None:
    """One line per player, so the host can see at a glance who brings what."""
    lines = [f"<@{m}>: {', '.join(run.cards[m])}" for m in run.member_ids if run.cards.get(m)]
    # Leave at least half of what's left for the players
    limit = min(FIELD_LIMIT, (EMBED_LIMIT - 100 - len(embed)) // 3)
    embed.add_field(
        name="Lab Cards",
        value=join_capped(lines, "\n", limit) or "None yet. Sign up, then press **My Cards**.",
        inline=False,
    )


def _add_slot_fields(embed: discord.Embed, run: Run) -> None:
    fields = []
    for slot, members in run.players.items():
        lines = [f"<@{m}>" for m in members]
        if run.setup.uses_toons:
            slots = run.setup.team[slot]
            name = f"{toon_label(slot, run.emojis)} ({len(members)}/{slots})"
            lines += ["—"] * (slots - len(members))
        else:
            name = f"{slot} ({len(members)})"
        fields.append((name, lines or ["—"]))

    # Fields share what is left of Discord's 6000 characters, keeping 100 for the footer
    space = EMBED_LIMIT - 100 - len(embed) - sum(len(name) for name, _ in fields)
    limit = min(FIELD_LIMIT, space // len(fields))
    for name, lines in fields:
        embed.add_field(name=name, value=join_capped(lines, "\n", limit), inline=True)


def _add_list_fields(embed: discord.Embed, run: Run) -> None:
    signed_up = [
        f"{toon_label(slot, run.emojis)} — <@{m}>"
        for slot, members in run.players.items()
        for m in members
    ]
    still_open = [slot for slot in run.players if not run.slot_full(slot)]
    embed.add_field(
        name="Signed up", value=join_capped(signed_up, "\n") or "Nobody yet", inline=False
    )
    embed.add_field(name="Still open", value=join_capped(still_open, ", ") or "—", inline=False)


# Join card

def build_join_embed(run: Run, slot: str, host: str) -> discord.Embed:
    """What a player gets when they sign up. The Roblox link goes on a button under it."""
    setup = run.setup
    lines = [
        f"**{'Toon' if setup.uses_toons else 'Role'}:** {toon_label(slot, run.emojis)}",
        f"**Host:** {host}  •  {setup.region or 'NA'}",
    ]
    if setup.floor:
        lines.append(f"**Floor:** {setup.floor}")
    lines.append(f"**Voice:** {run.vc.mention}  •  {_voice_label(setup)}")
    for name, text in (("Rules", setup.rules), ("Banned", setup.banned)):
        if text:
            lines += ["", f"**{name}**", _format_section_lines(text, "")]
    embed = discord.Embed(
        title=f"You're in the {setup.kind} Run!",
        description="\n".join(lines),
        color=config.EMBED_COLOR,
    )
    art = toons.art_path(slot)
    if art:
        embed.set_image(url=f"attachment://{art.name}")
    elif slot in run.emojis:
        embed.set_thumbnail(url=run.emojis[slot].url)
    return embed


# Finished runs

def build_completed_embed(run: Run, floor_reached: str, time_taken: str) -> discord.Embed:
    desc_lines = [
        _header(run),
        f"Host: {run.host}",
        "",
        f"**Floor reached:** {floor_reached or 'Unknown'}",
        f"**Time taken:** {time_taken or 'Unknown'}",
        f"**Ended:** <t:{int(time.time())}:R>",
    ]
    if run.member_ids:
        players = join_capped([f"<@{m}>" for m in run.member_ids], ", ", 3000)
        desc_lines += ["", f"**Players:** {players}"]
    return discord.Embed(
        title="Run Completed!", description="\n".join(desc_lines), color=config.EMBED_COLOR
    )


def build_cancelled_embed() -> discord.Embed:
    return discord.Embed(
        title="Run Cancelled",
        description="The run was cancelled by the host.",
        color=config.EMBED_COLOR,
    )


# Host panels

def build_setup_embed(setup: RunSetup, host_display: str, emojis: dict) -> discord.Embed:
    header = f"**{setup.kind} Run**"
    if setup.floor:
        header += f"  •  Floor {setup.floor}"
    lines = [
        header,
        f"Host: {setup.host_name or host_display}  •  {setup.region or 'NA'}",
        f"Voice channel: {f'<#{setup.voice_channel_id}>' if setup.voice_channel_id else 'Not picked'}"
        f"  •  {_voice_label(setup)}",
        f"Player limit: {setup.max_players or 'None'}",
        f"Roblox link: {'Added' if setup.roblox_link else 'Asked for when you post'}",
    ]
    embed = discord.Embed(title="Host a Run", description="\n".join(lines), color=config.EMBED_COLOR)
    if setup.uses_toons:
        # Emoji codes are long, so a huge team is listed by name only to fit in one field
        icons = emojis if len(setup.team) <= BUTTON_LIMIT else {}
        team = [
            toon_label(n, icons) + (f" ×{s}" if s > 1 else "") for n, s in setup.team.items()
        ]
        embed.add_field(
            name=f"Toons ({len(team)})  •  {plural(sum(setup.team.values()), 'slot')}",
            value=join_capped(team, ", ") or "None yet. Press **Toons** to pick some.",
            inline=False,
        )
    for name, text in (("Rules", setup.rules), ("Banned", setup.banned)):
        if text:
            embed.add_field(name=name, value=join_capped(text.splitlines(), "\n"), inline=False)
    embed.set_footer(text="Only you can see this. Your choices are remembered for next time.")
    return embed


def build_manage_embed(run: Run) -> discord.Embed:
    lines = [
        _header(run),
        f"Signups: {'Closed' if run.closed else 'Open'}",
        f"Host: {run.host}",
        f"VC: {run.vc.mention}  •  {_voice_label(run.setup)}",
        f"[Go to the signup post]({run.message.jump_url})",
    ]
    if run.setup.is_lab and run.member_ids:
        lines += ["", "**Lab Cards**", *_card_summary(run)]
    embed = discord.Embed(
        title="Manage Run", description=join_capped(lines, "\n", 4000), color=config.EMBED_COLOR
    )
    if run.waitlist:
        embed.add_field(
            name=f"Waitlist ({len(run.waitlist)})",
            value=join_capped([f"{i}. <@{m}>" for i, m in enumerate(run.waitlist, 1)], "\n"),
            inline=False,
        )
    return embed


def _card_summary(run: Run) -> list[str]:
    """Each card once with what it does, then who still hasn't added any."""
    counts = Counter(c for m in run.member_ids for c in run.cards.get(m, []))
    lines = []
    for name, count in sorted(counts.items()):
        effect = cards.short_effect(name)
        lines.append(
            f"**{name}**" + (f" ×{count}" if count > 1 else "") + (f": {effect}" if effect else "")
        )
    missing = [f"<@{m}>" for m in run.member_ids if not run.cards.get(m)]
    if missing:
        lines.append(f"No cards added: {join_capped(missing, ', ', 500)}")
    return lines


def build_run_list_embed(runs: list[Run]) -> discord.Embed:
    lines = [
        f"[{r.setup.kind} run]({r.message.jump_url})"
        f" in <#{r.channel_id}> · Host: {r.host} · {r.count} · {'Closed' if r.closed else 'Open'}"
        for r in runs
    ]
    return discord.Embed(
        title=f"Active Runs ({len(runs)})",
        description=join_capped(lines, "\n", 4000),
        color=config.EMBED_COLOR,
    )


def build_help_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Dandy's World Run Bot — Help",
        description=(
            "Hosting needs **Manage Server** or a host role. `/raid setup` needs **Manage Server**."
        ),
        color=config.EMBED_COLOR,
    )
    embed.add_field(
        name="Joining a run",
        value=(
            "Pick your toon or role on the signup post. Pick another to switch.\n"
            "**Leave Run** gives up your spot or takes you off the waitlist.\n"
            "**Join Waitlist** works once a run is full. You get a DM when a spot opens."
        ),
        inline=False,
    )
    embed.add_field(
        name="Lab runs",
        value=(
            "After you pick a toon, press **My Cards** and type the cards you're bringing, "
            f"like `Day Off, Turbo`. You can bring up to {config.MAX_CARDS}."
        ),
        inline=False,
    )
    embed.add_field(
        name="Hosting a run",
        value=(
            "`/raid start` — Set up and post a run\n"
            "`/raid manage` — Close signups, edit info, switch voice activity, remove a player, "
            "end or cancel. "
            "The **Manage** button on the signup post does the same."
        ),
        inline=False,
    )
    embed.add_field(
        name="Everything else",
        value=(
            "`/raid list` — Show all active runs\n"
            "`/raid setup` — Host roles, ping role, toons, emojis, casual roles"
        ),
        inline=False,
    )
    embed.set_footer(text="Changes in /raid setup apply to the next run.")
    return embed
