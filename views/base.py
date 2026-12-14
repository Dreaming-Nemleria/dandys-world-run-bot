"""views/base.py — shared behaviour for private panels and forms"""

from __future__ import annotations

import traceback

import discord

# Discord stops accepting edits to a private message 15 minutes after the last click
PANEL_TIMEOUT = 14 * 60


async def report_error(interaction: discord.Interaction, error: Exception) -> None:
    print("[ERROR]\n" + "".join(traceback.format_exception(error)))
    msg = f"Something went wrong:\n```{error}```"
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


class Form(discord.ui.Modal):
    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await report_error(interaction, error)


class Panel(discord.ui.View):
    """A private message that redraws itself in place after every click."""

    expired_text = "This panel timed out. Run the command again to reopen it."

    def __init__(self):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.last_interaction: discord.Interaction | None = None

    def build(self) -> None:
        """Add the panel's components. Called on every redraw."""
        raise NotImplementedError

    def embed(self) -> discord.Embed:
        raise NotImplementedError

    def _redraw(self, interaction: discord.Interaction) -> dict:
        self.last_interaction = interaction
        self.clear_items()
        self.build()
        return {"embed": self.embed(), "view": self}

    async def open(self, interaction: discord.Interaction) -> None:
        """Send the panel as a new private message."""
        await interaction.response.send_message(**self._redraw(interaction), ephemeral=True)

    async def show(self, interaction: discord.Interaction) -> None:
        """Draw the panel over the message that was clicked."""
        await self._edit(interaction, **self._redraw(interaction))

    async def close(self, interaction: discord.Interaction, text: str) -> None:
        """Replace the panel with a final line of text."""
        self.stop()
        await self._edit(interaction, content=text, embed=None, view=None)

    async def _edit(self, interaction: discord.Interaction, **payload) -> None:
        if interaction.response.is_done():
            await interaction.edit_original_response(**payload)
        else:
            await interaction.response.edit_message(**payload)

    def button(self, label: str, callback, style=discord.ButtonStyle.secondary, **kwargs) -> None:
        btn = discord.ui.Button(label=label, style=style, **kwargs)
        btn.callback = callback
        self.add_item(btn)

    async def on_timeout(self):
        try:
            await self.last_interaction.edit_original_response(
                content=self.expired_text, embed=None, view=None
            )
        except discord.HTTPException:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        await report_error(interaction, error)
