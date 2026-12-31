"""views/signup.py — the public buttons and menus on a run's signup post, and the Any Toon menu"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

import config
import toons
from embeds import BUTTON_LIMIT
from runs import Run
from views.base import Panel, report_error

if TYPE_CHECKING:
    from cogs.raid import RaidCog


class JoinLinks(discord.ui.View):
    """The buttons under a player's join card."""

    def __init__(self, run: Run):
        super().__init__(timeout=None)
        if run.setup.roblox_link:
            self.add_item(discord.ui.Button(label="Join on Roblox", url=run.setup.roblox_link))
        self.add_item(discord.ui.Button(label="View Signup Post", url=run.message.jump_url))


class ToonPicker(Panel):
    """The private menu where a player chooses the toon for an Any spot."""

    expired_text = f"This menu timed out. Press **{toons.ANY}** on the signup post to reopen it."

    def __init__(self, cog: RaidCog, run: Run, member_id: int):
        super().__init__()
        self.cog = cog
        self.run = run
        self.member_id = member_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.run.ended:
            await self.close(interaction, "This run is no longer active.")
            return False
        return True

    def _available(self) -> list[str]:
        return [t for t in self.run.choices if self.run.can_pick(t, self.member_id)]

    def embed(self) -> discord.Embed:
        return discord.Embed(
            title="Which toon will you play?",
            description=(
                "Pick one from a menu below." if self._available() else "Every toon is taken."
            ),
            color=config.EMBED_COLOR,
        )

    def build(self) -> None:
        for row, (label, names) in enumerate(toons.group(self._available())):
            self._add_menu(label, names, row)

    def _add_menu(self, label: str, names: list[str], row: int) -> None:
        run = self.run
        menu = discord.ui.Select(
            placeholder=label,
            options=[
                discord.SelectOption(
                    label=n,
                    emoji=run.emojis.get(n),
                    description=(
                        "Required for this run" if n in run.players and not run.slot_full(n)
                        else None
                    ),
                )
                for n in names
            ],
            row=row,
        )

        async def callback(interaction: discord.Interaction):
            toon = menu.values[0]
            await self.cog.signup(interaction, run, toons.ANY, toon)
            if run.toon_of(self.member_id) == toon:
                await self.close(interaction, f"You picked **{toon}**.")
            else:
                await self.show(interaction)

        menu.callback = callback
        self.add_item(menu)


class SignupView(discord.ui.View):
    """One button per slot, or menus when there are too many slots for buttons."""

    def __init__(self, cog: RaidCog, run: Run):
        super().__init__(timeout=None)
        self.cog = cog
        self.run = run
        self.refresh()

    def refresh(self) -> None:
        """Rebuild every component from the run's current state."""
        self.clear_items()
        if len(self.run.players) <= BUTTON_LIMIT:
            self._add_buttons()
        else:
            self._add_menus()
        self._add_controls()

    def _add_buttons(self) -> None:
        run = self.run
        for idx, slot in enumerate(run.players):
            if slot == toons.ANY:
                self._add_any_button(idx // 5)
                continue
            emoji = run.emojis.get(slot)
            btn = discord.ui.Button(
                label=None if emoji else slot,
                emoji=emoji,
                style=(
                    discord.ButtonStyle.primary if run.setup.uses_toons
                    else discord.ButtonStyle.secondary
                ),
                custom_id=f"raid_signup_{idx}",
                disabled=run.closed or run.slot_full(slot),
                row=idx // 5,
            )
            btn.callback = self._button_callback(slot)
            self.add_item(btn)

    def _add_any_button(self, row: int) -> None:
        """Stays on when the Any spots are full, so players in one can still change their toon."""
        btn = discord.ui.Button(
            label=toons.ANY, style=discord.ButtonStyle.primary, custom_id="raid_any",
            disabled=self.run.closed, row=row,
        )
        btn.callback = lambda interaction: self.cog.open_any(interaction, self.run)
        self.add_item(btn)

    def _add_menus(self) -> None:
        run = self.run
        uses_toons = run.setup.uses_toons
        slots = [s for s in run.players if s != toons.ANY]
        groups = toons.group(slots) if uses_toons else [("Roles", slots)]
        if toons.ANY in run.players:
            self._add_any_button(3)
        for idx, (label, names) in enumerate(groups):
            options = [
                discord.SelectOption(
                    label=n,
                    emoji=run.emojis.get(n),
                    description=(
                        f"{len(run.players[n])}/{run.setup.team[n]} filled" if uses_toons else None
                    ),
                )
                for n in names
                if not run.slot_full(n)
            ]
            menu = discord.ui.Select(
                placeholder=label if options else f"{label} (all taken)",
                options=options or [discord.SelectOption(label="All taken")],
                custom_id=f"raid_menu_{idx}",
                disabled=run.closed or not options,
                row=idx,
            )
            menu.callback = self._menu_callback(menu)
            self.add_item(menu)

    def _add_controls(self) -> None:
        run = self.run
        waiting = len(run.waitlist)
        leave = discord.ui.Button(
            label="Leave Run", style=discord.ButtonStyle.danger, custom_id="raid_leave", row=4
        )
        waitlist = discord.ui.Button(
            label=f"Join Waitlist ({waiting})" if waiting else "Join Waitlist",
            style=discord.ButtonStyle.secondary,
            custom_id="raid_waitlist",
            disabled=run.closed or not run.is_full,
            row=4,
        )
        manage = discord.ui.Button(
            label="Manage", emoji="⚙️", style=discord.ButtonStyle.secondary,
            custom_id="raid_manage", row=4,
        )
        leave.callback = lambda interaction: self.cog.leave(interaction, run)
        waitlist.callback = lambda interaction: self.cog.join_waitlist(interaction, run)
        manage.callback = lambda interaction: self.cog.open_manage(interaction, run)
        buttons = [leave, waitlist, manage]
        if run.setup.roblox_link:
            roblox = discord.ui.Button(
                label="Join on Roblox", style=discord.ButtonStyle.success,
                custom_id="raid_roblox", row=4,
            )
            roblox.callback = lambda interaction: self.cog.open_roblox(interaction, run)
            buttons.insert(0, roblox)
        if run.setup.is_lab:
            my_cards = discord.ui.Button(
                label="My Cards", style=discord.ButtonStyle.success, custom_id="raid_cards", row=4
            )
            my_cards.callback = lambda interaction: self.cog.open_cards(interaction, run)
            buttons.insert(0, my_cards)
        for btn in buttons:
            self.add_item(btn)

    def _button_callback(self, slot: str):
        async def callback(interaction: discord.Interaction):
            await self.cog.signup(interaction, self.run, slot)
        return callback

    def _menu_callback(self, menu: discord.ui.Select):
        async def callback(interaction: discord.Interaction):
            await self.cog.signup(interaction, self.run, menu.values[0])
        return callback

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        await report_error(interaction, error)
