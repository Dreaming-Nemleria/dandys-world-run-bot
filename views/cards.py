"""views/cards.py — where players pick or type the Lab Cards they're bringing"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

import cards
import config
from runs import Run
from views.base import PANEL_TIMEOUT, Form, Panel, report_error

if TYPE_CHECKING:
    from cogs.raid import RaidCog


# Forms

class CardsForm(Form, title="My Lab Cards"):
    typed = discord.ui.TextInput(
        label=f"Up to {config.MAX_CARDS} cards, separated by commas",
        placeholder="Day Off, Fast Feet, Last Call, Turbo",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=300,
    )

    def __init__(self, panel: CardsPanel):
        super().__init__()
        self.panel = panel
        self.typed.default = ", ".join(panel.deck) or None

    async def on_submit(self, interaction: discord.Interaction):
        if await self.panel.interaction_check(interaction):
            self.panel.read(self.typed.value)
            await self.panel.show(interaction)
            await self.panel.cog.refresh_post(self.panel.run)


# Panels

class CardsPanel(Panel):
    """A player's private deck: pick from menus, type a list, or fix a card we don't know."""

    expired_text = "This panel timed out. Press **My Cards** on the signup post to reopen it."

    def __init__(self, cog: RaidCog, run: Run, member_id: int):
        super().__init__()
        self.cog = cog
        self.run = run
        self.member_id = member_id
        self.group: str | None = None
        self.skipped: set[str] = set()  # unknown cards the player wants to keep as typed
        self.note = ""

    @property
    def deck(self) -> list[str]:
        return self.run.cards.get(self.member_id, [])

    def set_deck(self, deck: list[str]) -> None:
        self.run.cards[self.member_id] = list(dict.fromkeys(deck))[:config.MAX_CARDS]

    def read(self, typed: str) -> None:
        """Replace the deck with what the player typed."""
        deck, extra = cards.parse(typed)
        self.set_deck(deck)
        if extra:
            self.note = f"You can bring {config.MAX_CARDS}, so I left out {', '.join(extra)}."

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.run.ended:
            await self.close(interaction, "This run is no longer active.")
            return False
        if not self.run.slot_of(self.member_id):
            await self.close(interaction, "You're not signed up for this run any more.")
            return False
        return True

    def _unknown(self) -> tuple[str, list[str]] | None:
        """The first card we don't know, with the closest real ones."""
        for name in self.deck:
            if name not in cards.EFFECTS and name not in self.skipped:
                close = [c for c in cards.search(name, 3 + len(self.deck)) if c not in self.deck][:3]
                if close:
                    return name, close
        return None

    def embed(self) -> discord.Embed:
        lines = []
        for name in self.deck:
            effect = cards.short_effect(name)
            lines.append(f"**{name}**" + (f": {effect}" if effect else ""))
        embed = discord.Embed(
            title=f"My Lab Cards ({len(self.deck)}/{config.MAX_CARDS})",
            description="\n".join(lines) or "Pick a group below, or press **Type Cards**.",
            color=config.EMBED_COLOR,
        )
        unknown = self._unknown()
        if unknown:
            embed.add_field(
                name="Did you mean?", value=f"I don't know **{unknown[0]}**.", inline=False
            )
        if self.note:
            embed.add_field(name="Heads up", value=self.note, inline=False)
            self.note = ""
        return embed

    def build(self) -> None:
        for group in cards.GROUPS:
            on = group == self.group
            style = discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary
            self.button(group, self._open_group(group), style=style, row=0)
        if self.group:
            for row, names in enumerate(cards.menus(self.group), 1):
                self._add_menu(names, row)
        self.button("Done", self._done, style=discord.ButtonStyle.success, row=3)
        self.button("Type Cards", self._type, row=3)
        self.button("Clear", self._clear, row=3, disabled=not self.deck)
        unknown = self._unknown()
        if unknown:
            name, close = unknown
            for card in close:
                self.button(card, self._swap(name, card), style=discord.ButtonStyle.primary, row=4)
            self.button("None of These", self._skip(name), row=4)

    def _add_menu(self, names: list[str], row: int) -> None:
        room = config.MAX_CARDS - len([c for c in self.deck if c not in names])
        label = f"{self.group}: {names[0]} to {names[-1]}"
        menu = discord.ui.Select(
            placeholder=label if room else "Your deck is full",
            options=[
                discord.SelectOption(
                    label=n, description=cards.short_effect(n), default=n in self.deck
                )
                for n in names
            ],
            min_values=0,
            max_values=max(1, min(room, len(names))),
            disabled=not room,
            row=row,
        )

        async def callback(interaction: discord.Interaction):
            await self._change(
                interaction, [c for c in self.deck if c not in names] + menu.values
            )

        menu.callback = callback
        self.add_item(menu)

    async def _change(self, interaction: discord.Interaction, deck: list[str]) -> None:
        self.set_deck(deck)
        await self.show(interaction)
        await self.cog.refresh_post(self.run)

    def _open_group(self, group: str):
        async def callback(interaction: discord.Interaction):
            self.group = None if group == self.group else group
            await self.show(interaction)
        return callback

    def _swap(self, old: str, new: str):
        async def callback(interaction: discord.Interaction):
            await self._change(interaction, [new if c == old else c for c in self.deck])
        return callback

    def _skip(self, name: str):
        async def callback(interaction: discord.Interaction):
            self.skipped.add(name)
            await self.show(interaction)
        return callback

    async def _type(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CardsForm(self))

    async def _clear(self, interaction: discord.Interaction):
        await self._change(interaction, [])

    async def _done(self, interaction: discord.Interaction):
        await self.close(interaction, f"Your cards: **{', '.join(self.deck) or 'none'}**")


class AddCardsView(discord.ui.View):
    """The buttons under the private "You've joined" reply on lab runs."""

    def __init__(self, cog: RaidCog, run: Run, member_id: int):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.panel = CardsPanel(cog, run, member_id)

    @discord.ui.button(label="Pick Cards", style=discord.ButtonStyle.primary)
    async def pick(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self.panel.interaction_check(interaction):
            await self.panel.show(interaction)

    @discord.ui.button(label="Type Cards", style=discord.ButtonStyle.secondary)
    async def type(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self.panel.interaction_check(interaction):
            await interaction.response.send_modal(CardsForm(self.panel))

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        await report_error(interaction, error)
