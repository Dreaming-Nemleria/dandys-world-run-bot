"""runs.py — run setup and signup state for Dandy's World Run Bot"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import discord

import config
import storage
import toons
from text import find_roblox_link, strip_links

# Fields remembered per host. The Roblox link and ping are left out on purpose:
# old links go stale, and nobody should ping a role by accident.
_REMEMBERED = (
    "raid_type", "floor", "team", "auto_close", "max_players",
    "host_name", "region", "rules", "banned", "voice_channel_id", "voice_activity",
    "any_spots", "duplicates",
)

# Someone waiting for a spot hears about openings at most this often
WAITLIST_COOLDOWN = 10 * 60


# Run setup (what the host picks before posting)

@dataclass
class RunSetup:
    raid_type: str = "serious"
    floor: str = ""
    team: dict[str, int] = field(default_factory=dict)  # toon -> slots
    ping: bool = False
    auto_close: bool = False
    max_players: int | None = None
    roblox_link: str = find_roblox_link(config.ROBLOX_INVITE) or ""
    host_name: str = ""
    region: str = ""
    rules: str = ""
    banned: str = ""
    voice_channel_id: int | None = None
    voice_activity: dict[str, bool] = field(default_factory=dict)  # run type -> on or off
    any_spots: int = 0  # spots where players choose their own toon
    duplicates: bool = True  # whether an Any spot can repeat a toon someone already has

    def __post_init__(self):
        self.voice_activity = {**config.VOICE_ACTIVITY, **self.voice_activity}

    @property
    def kind(self) -> str:
        return config.RUN_TYPES[self.raid_type]

    @property
    def uses_toons(self) -> bool:
        """Open runs have roles anyone can pick instead of toon slots."""
        return self.raid_type not in ("casual", "lab_casual")

    @property
    def slots(self) -> dict[str, int]:
        """The required toons, then the Any spots if there are some."""
        return self.team | ({toons.ANY: self.any_spots} if self.any_spots else {})

    @property
    def is_lab(self) -> bool:
        return self.raid_type in ("lab", "lab_casual")

    @property
    def voice_activity_on(self) -> bool:
        return self.voice_activity[self.raid_type]

    def toggle_voice_activity(self) -> None:
        self.voice_activity[self.raid_type] = not self.voice_activity_on

    @classmethod
    def load(cls, guild_id: int, user_id: int) -> RunSetup:
        """Start from this host's last run, or the server's default team if they have none."""
        roster = storage.get_roster(guild_id)
        saved = storage.get_last_setup(guild_id, user_id)
        if saved:
            setup = cls(**{k: v for k, v in saved.items() if k in _REMEMBERED})
            setup.team = {n: s for n, s in setup.team.items() if n in roster}
            for name in ("host_name", "region", "rules", "banned"):
                setattr(setup, name, strip_links(getattr(setup, name)))
            return setup
        return cls(team={n: roster[n] for n in storage.get_default_team(guild_id) if n in roster})

    def save(self, guild_id: int, user_id: int) -> None:
        storage.set_last_setup(guild_id, user_id, {k: getattr(self, k) for k in _REMEMBERED})


# Run state

@dataclass(eq=False)
class Run:
    setup: RunSetup
    host_id: int
    channel_id: int
    players: dict[str, list[int]]  # toon, toons.ANY or open run role -> member IDs
    emojis: dict[str, discord.Emoji] = field(default_factory=dict)
    vc: discord.VoiceChannel | None = None
    message: discord.PartialMessage | None = None
    view: discord.ui.View | None = None
    choices: list[str] = field(default_factory=list)            # toons offered for Any spots
    picks: dict[int, str] = field(default_factory=dict)         # member ID -> toon in an Any spot
    waitlist: list[int] = field(default_factory=list)
    told: dict[int, float] = field(default_factory=dict)        # member ID -> last waitlist DM
    cards: dict[int, list[str]] = field(default_factory=dict)   # member ID -> Lab Cards
    nicks: dict[int, str | None] = field(default_factory=dict)  # member ID -> nickname to restore
    names: dict[int, str] = field(default_factory=dict)         # member ID -> display name at signup
    closed: bool = False
    ended: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)       # guards signups
    post_lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # keeps post edits in order

    @property
    def host(self) -> str:
        return self.setup.host_name or f"<@{self.host_id}>"

    @property
    def member_ids(self) -> list[int]:
        return [m for members in self.players.values() for m in members]

    @property
    def filled(self) -> int:
        return len(self.member_ids)

    @property
    def total(self) -> int | None:
        """Most players the run can hold, or None for an open run with no limit."""
        limits = []
        if self.setup.uses_toons:
            limits.append(sum(self.setup.slots.values()))
        if self.setup.max_players:
            limits.append(self.setup.max_players)
        return min(limits) if limits else None

    @property
    def count(self) -> str:
        return str(self.filled) if self.total is None else f"{self.filled}/{self.total}"

    @property
    def is_full(self) -> bool:
        return self.total is not None and self.filled >= self.total

    @property
    def title(self) -> str:
        if self.closed:
            return "Signups Closed"
        return "Run Full — Ready to go!" if self.is_full else "Signups Open"

    def slot_of(self, member_id: int) -> str | None:
        return next((s for s, members in self.players.items() if member_id in members), None)

    def slot_full(self, slot: str) -> bool:
        return self.setup.uses_toons and len(self.players[slot]) >= self.setup.slots[slot]

    def toon_of(self, member_id: int) -> str | None:
        """What the member is playing: their own choice in an Any spot, or the spot itself."""
        return self.picks.get(member_id) or self.slot_of(member_id)

    def spot_for(self, toon: str, member_id: int) -> str:
        """Where a chosen toon goes. A required spot comes first, so the Any spots stay free."""
        if toon in self.players and (not self.slot_full(toon) or self.slot_of(member_id) == toon):
            return toon
        return toons.ANY

    def can_pick(self, toon: str, member_id: int) -> bool:
        """False if someone else has the toon and the host turned duplicates off."""
        if self.setup.duplicates or self.spot_for(toon, member_id) == toon:
            return True
        return all(self.toon_of(m) != toon for m in self.member_ids if m != member_id)

    def can_join(self, slot: str, member_id: int) -> bool:
        """True if the member fits in the slot. Switching slots is allowed even in a full run."""
        current = self.slot_of(member_id)
        # Someone in an Any spot can change their toon even when the Any spots are full
        if slot not in self.players or (self.slot_full(slot) and current != slot):
            return False
        return not self.is_full or current is not None

    def add(self, slot: str, member: discord.Member, toon: str | None = None) -> None:
        """Put a member in a slot. `toon` is their choice when the slot is an Any spot."""
        current = self.slot_of(member.id)
        if current is None:
            self.nicks[member.id] = member.nick
            self.names[member.id] = member.display_name
        else:
            self.players[current].remove(member.id)
        self.players[slot].append(member.id)
        self.picks.pop(member.id, None)
        if slot == toons.ANY and toon:
            self.picks[member.id] = toon
        if member.id in self.waitlist:
            self.waitlist.remove(member.id)

    def remove(self, member_id: int) -> str | None:
        """Take a member out of the run and return the slot they had."""
        slot = self.slot_of(member_id)
        if slot:
            self.players[slot].remove(member_id)
            self.cards.pop(member_id, None)
            self.picks.pop(member_id, None)
        return slot

    def next_to_tell(self) -> int | None:
        """The first person waiting who hasn't had a DM recently, marked as told."""
        now = time.monotonic()
        for member_id in self.waitlist:
            if now - self.told.get(member_id, -WAITLIST_COOLDOWN) >= WAITLIST_COOLDOWN:
                self.told[member_id] = now
                return member_id
        return None

    def nickname(self, slot: str, member_id: int) -> str:
        return f"[{slot}] {self.names[member_id]}"[:32]
