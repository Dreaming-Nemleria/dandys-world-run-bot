"""views/start.py — the private panel behind /raid start"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import discord

import config
import emojis
import storage
import toons
from embeds import build_setup_embed, plural
from runs import RunSetup
from text import find_roblox_link, strip_links
from views.base import Form, Panel

if TYPE_CHECKING:
    from cogs.raid import RaidCog

MAX_SLOTS = 8  # a Dandy's World run holds 8 players

BAD_LINK = (
    "That isn't a Roblox link, so I didn't save it. "
    "It has to start with `https://www.roblox.com/` or `https://ro.blox.com/`."
)


# Parsing helpers

def parse_slots(text: str, team: dict[str, int]) -> tuple[dict[str, int], list[str]]:
    """Read lines like "Shelly: 3". Returns the updated team and any lines that made no sense."""
    result = dict(team)
    bad = []
    for line in filter(None, map(str.strip, text.splitlines())):
        match = re.fullmatch(r"(.+?)[\s:x×=-]+(\d+)", line)
        name = toons.canonical(match[1]) if match else ""
        if name in team and 1 <= int(match[2]) <= MAX_SLOTS:
            result[name] = int(match[2])
        else:
            bad.append(line)
    return result, bad


def parse_limit(text: str) -> int | None:
    """Return a whole number of players, or None when blank. Raises ValueError otherwise."""
    text = text.strip()
    if not text:
        return None
    limit = int(text)
    if limit < 1:
        raise ValueError
    return limit


# Forms

class DetailsForm(Form, title="Run Details"):
    roblox_link = discord.ui.TextInput(
        label="Roblox invite link",
        placeholder="https://www.roblox.com/share?code=...",
        max_length=500,
    )
    host_name = discord.ui.TextInput(
        label="Host name (blank = your Discord name)",
        placeholder="Your name or alias",
        required=False,
        max_length=50,
    )
    region = discord.ui.TextInput(
        label="Region (blank = NA)",
        placeholder="NA · EU · SEA · AU · etc.",
        required=False,
        max_length=30,
    )
    rules = discord.ui.TextInput(
        label="Rules (one per line)",
        placeholder="Stay in voice chat\nFollow the host\nNo spoilers",
        required=False,
        style=discord.TextStyle.paragraph,
        max_length=800,
    )
    banned = discord.ui.TextInput(
        label="Banned (one per line)",
        placeholder="AFK players\nUnsupported builds",
        required=False,
        style=discord.TextStyle.paragraph,
        max_length=400,
    )

    FIELDS = ("roblox_link", "host_name", "region", "rules", "banned")

    def __init__(self, setup: RunSetup, on_saved):
        super().__init__()
        self.setup = setup
        self.on_saved = on_saved
        for name in self.FIELDS:
            getattr(self, name).default = getattr(setup, name) or None

    async def on_submit(self, interaction: discord.Interaction):
        for name in self.FIELDS[1:]:
            setattr(self.setup, name, strip_links(getattr(self, name).value))
        link = find_roblox_link(self.roblox_link.value)
        if link:
            self.setup.roblox_link = link
        await self.on_saved(interaction, "" if link else BAD_LINK)


class FloorForm(Form, title="Floor and Player Limit"):
    floor = discord.ui.TextInput(
        label="Target floor", placeholder="e.g. 100, or leave blank", required=False, max_length=10
    )
    limit = discord.ui.TextInput(
        label="Player limit", placeholder="e.g. 8, or leave blank for no limit",
        required=False, max_length=2,
    )

    def __init__(self, panel: StartPanel):
        super().__init__()
        self.panel = panel
        self.floor.default = panel.setup.floor or None
        self.limit.default = str(panel.setup.max_players or "") or None

    async def on_submit(self, interaction: discord.Interaction):
        self.panel.setup.floor = strip_links(self.floor.value)
        try:
            self.panel.setup.max_players = parse_limit(self.limit.value)
        except ValueError:
            self.panel.note = "The player limit has to be a whole number, like 8."
        await self.panel.show(interaction)


class SlotsForm(Form, title="Slots for This Run"):
    slots = discord.ui.TextInput(
        label=f"Change the numbers (1 to {MAX_SLOTS})",
        style=discord.TextStyle.paragraph,
        max_length=2000,
    )

    def __init__(self, panel: StartPanel):
        super().__init__()
        self.panel = panel
        self.slots.default = "\n".join(f"{n}: {s}" for n, s in panel.setup.team.items())

    async def on_submit(self, interaction: discord.Interaction):
        self.panel.setup.team, bad = parse_slots(self.slots.value, self.panel.setup.team)
        if bad:
            self.panel.note = "Skipped lines I couldn't use: " + ", ".join(bad)[:300]
        await self.panel.show(interaction)


# Panel

class StartPanel(Panel):
    expired_text = "Run setup timed out. Run `/raid start` again."

    def __init__(self, cog: RaidCog, guild: discord.Guild, host: discord.Member):
        super().__init__()
        self.cog = cog
        self.host = host
        self.setup = RunSetup.load(guild.id, host.id)
        self.roster = storage.get_roster(guild.id)
        self.emojis = emojis.emoji_map(guild, self.roster)
        self.note = ""
        self.posting = False
        self.picking_toons = False  # the toon menus are on a second page
        if not guild.get_channel(self.setup.voice_channel_id or 0):
            here = host.voice.channel if host.voice else None
            self.setup.voice_channel_id = (
                here.id if isinstance(here, discord.VoiceChannel) else None
            )

    def embed(self) -> discord.Embed:
        embed = build_setup_embed(self.setup, self.host.display_name, self.emojis)
        if self.note:
            embed.add_field(name="Heads up", value=self.note, inline=False)
            self.note = ""
        return embed

    def build(self) -> None:
        if self.picking_toons:
            self._build_toons()
            return
        setup = self.setup
        for raid_type, name in config.RUN_TYPES.items():
            self._switch(name, setup.raid_type == raid_type, self._set_type(raid_type), 0)
        self._add_channel_menu()
        ptt_only = not setup.voice_activity_on
        self._switch(f"Push-to-Talk Only: {'On' if ptt_only else 'Off'}", ptt_only, self._toggle_voice, 2)
        for name, label in (("ping", "Ping"), ("auto_close", "Auto-close")):
            on = getattr(setup, name)
            self._switch(f"{label}: {'On' if on else 'Off'}", on, self._toggle(name), 2)

        self.button("Post Run", self._post, style=discord.ButtonStyle.success, row=3)
        if setup.uses_toons:
            self.button("Toons", self._show_toons(True), row=3)
        self.button("Details", self._open_details, row=3)
        self.button("Floor & Limit", self._open_floor, row=3)

    def _build_toons(self) -> None:
        for row, (label, names) in enumerate(toons.group(self.roster)):
            self._add_toon_menu(label, names, row)
        self._add_any_menu()
        self.button("Done", self._show_toons(False), style=discord.ButtonStyle.success, row=4)
        self.button("Slots", self._open_slots, row=4, disabled=not self.setup.team)
        self.button("Clear Toons", self._clear, row=4, disabled=not self.setup.team)
        if self.setup.any_spots:
            on = self.setup.duplicates
            self._switch(f"Duplicates: {'On' if on else 'Off'}", on, self._toggle("duplicates"), 4)

    def _add_any_menu(self) -> None:
        menu = discord.ui.Select(
            placeholder="Any spots",
            options=[
                discord.SelectOption(
                    label=f"Any spots: {n or 'None'}",
                    value=str(n),
                    description=(
                        "Players choose their own toon" if n else "Only the toons ticked above"
                    ),
                    default=n == self.setup.any_spots,
                )
                for n in range(MAX_SLOTS + 1)
            ],
            row=3,
        )

        async def callback(interaction: discord.Interaction):
            self.setup.any_spots = int(menu.values[0])
            await self.show(interaction)

        menu.callback = callback
        self.add_item(menu)

    def _add_channel_menu(self) -> None:
        picked = self.setup.voice_channel_id
        menu = discord.ui.ChannelSelect(
            channel_types=[discord.ChannelType.voice],
            placeholder="Voice channel to use and rename…",
            default_values=[discord.Object(picked, type=discord.VoiceChannel)] if picked else [],
            row=1,
        )

        async def callback(interaction: discord.Interaction):
            self.setup.voice_channel_id = menu.values[0].id
            await self.show(interaction)

        menu.callback = callback
        self.add_item(menu)

    def _show_toons(self, picking: bool):
        async def callback(interaction: discord.Interaction):
            self.picking_toons = picking
            await self.show(interaction)
        return callback

    async def _toggle_voice(self, interaction: discord.Interaction):
        self.setup.toggle_voice_activity()
        await self.show(interaction)

    def _switch(self, label: str, on: bool, callback, row: int) -> None:
        style = discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary
        self.button(label, callback, style=style, row=row)

    def _add_toon_menu(self, label: str, names: list[str], row: int) -> None:
        team = self.setup.team
        menu = discord.ui.Select(
            placeholder=label,
            options=[
                discord.SelectOption(
                    label=n,
                    emoji=self.emojis.get(n),
                    description=plural(team.get(n, self.roster[n]), "slot"),
                    default=n in team,
                )
                for n in names
            ],
            min_values=0,
            max_values=len(names),
            row=row,
        )

        async def callback(interaction: discord.Interaction):
            self.pick(names, menu.values)
            await self.show(interaction)

        menu.callback = callback
        self.add_item(menu)

    def pick(self, names: list[str], picked: list[str]) -> None:
        """Apply one menu's selection, keeping roster order and any custom slot counts."""
        team = self.setup.team
        self.setup.team = {
            n: team.get(n, slots)
            for n, slots in self.roster.items()
            if (n in picked if n in names else n in team)
        }

    def _set_type(self, raid_type: str):
        async def callback(interaction: discord.Interaction):
            self.setup.raid_type = raid_type
            await self.show(interaction)
        return callback

    def _toggle(self, name: str):
        async def callback(interaction: discord.Interaction):
            setattr(self.setup, name, not getattr(self.setup, name))
            await self.show(interaction)
        return callback

    async def _clear(self, interaction: discord.Interaction):
        self.setup.team = {}
        await self.show(interaction)

    async def _open_details(self, interaction: discord.Interaction):
        await interaction.response.send_modal(DetailsForm(self.setup, self._details_saved))

    async def _open_floor(self, interaction: discord.Interaction):
        await interaction.response.send_modal(FloorForm(self))

    async def _open_slots(self, interaction: discord.Interaction):
        await interaction.response.send_modal(SlotsForm(self))

    async def _details_saved(self, interaction: discord.Interaction, problem: str):
        self.note = problem
        await self.show(interaction)

    async def _details_saved_then_post(self, interaction: discord.Interaction, problem: str):
        if problem:
            await self._details_saved(interaction, problem)
        else:
            await self._finish(interaction)

    async def _post(self, interaction: discord.Interaction):
        if self.setup.uses_toons and not self.setup.slots:
            self.note = "Press **Toons** and pick at least one toon or Any spot first."
        elif self.setup.uses_toons and self._over_limit():
            self.note = (
                f"There are {sum(self.setup.slots.values())} spots but the player limit is "
                f"{self.setup.max_players}, so required toons could miss out. "
                "Lower the Any spots or raise the limit."
            )
        else:
            self.note = self.cog.problem(interaction, self.setup) or ""
        if self.note:
            await self.show(interaction)
        elif not self.setup.roblox_link:
            await interaction.response.send_modal(
                DetailsForm(self.setup, self._details_saved_then_post)
            )
        else:
            await self._finish(interaction)

    def _over_limit(self) -> bool:
        """True if Any spots could fill the run before the required toons are taken."""
        setup = self.setup
        return bool(
            setup.any_spots and setup.team and setup.max_players
            and sum(setup.slots.values()) > setup.max_players
        )

    async def _finish(self, interaction: discord.Interaction):
        # Changing the voice channel can take over 3 seconds, so answer Discord first
        await interaction.response.defer()
        if self.posting:
            return
        self.posting = True
        try:
            self.note = await self.cog.start_run(interaction, self.setup) or ""
        finally:
            self.posting = False
        if self.note:
            await self.show(interaction)
        else:
            await self.close(
                interaction, "Run posted! Use **Manage** on the post to close, edit or end it."
            )
