"""views/signup.py — the public buttons and menus on a run's signup post"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

import toons
from embeds import BUTTON_LIMIT
from runs import Run
from views.base import report_error

if TYPE_CHECKING:
    from cogs.raid import RaidCog


class JoinLinks(discord.ui.View):
    """The buttons under a player's join card."""

    def __init__(self, run: Run):
        super().__init__(timeout=None)
        if run.setup.roblox_link:
            self.add_item(discord.ui.Button(label="Join on Roblox", url=run.setup.roblox_link))
        self.add_item(discord.ui.Button(label="View Signup Post", url=run.message.jump_url))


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

    def _add_menus(self) -> None:
        run = self.run
        uses_toons = run.setup.uses_toons
        groups = toons.group(run.players) if uses_toons else [("Roles", list(run.players))]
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
