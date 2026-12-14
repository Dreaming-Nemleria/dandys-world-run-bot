"""views/cards.py — where players type the Lab Cards they're bringing"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

import config
from runs import Run
from views.base import PANEL_TIMEOUT, Form, report_error

if TYPE_CHECKING:
    from cogs.raid import RaidCog


class CardsForm(Form, title="My Lab Cards"):
    typed = discord.ui.TextInput(
        label=f"Up to {config.MAX_CARDS} cards, separated by commas",
        placeholder="Day Off, Fast Feet, Last Call, Turbo",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=300,
    )

    def __init__(self, cog: RaidCog, run: Run, member_id: int):
        super().__init__()
        self.cog = cog
        self.run = run
        self.typed.default = ", ".join(run.cards.get(member_id, [])) or None

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.save_cards(interaction, self.run, self.typed.value)


class AddCardsView(discord.ui.View):
    """One button under the private "You've joined" reply on lab runs."""

    def __init__(self, cog: RaidCog, run: Run):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.cog = cog
        self.run = run

    @discord.ui.button(label="Add My Cards", style=discord.ButtonStyle.primary)
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.open_cards(interaction, self.run)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        await report_error(interaction, error)
