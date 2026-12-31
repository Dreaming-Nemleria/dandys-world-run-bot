"""views/manage.py — the private panel behind the Manage button and /raid manage"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

import config
from embeds import build_cancelled_embed, build_completed_embed, build_manage_embed
from runs import Run
from signup_chat import UNLOCK_FAILED
from text import strip_links
from views.base import Form, Panel
from views.start import DetailsForm

if TYPE_CHECKING:
    from cogs.raid import RaidCog

ENDED_TEXT = "This run has already ended."


# Forms

class EndForm(Form, title="Run Results"):
    floor_reached = discord.ui.TextInput(
        label="Floor reached", placeholder="Floor number, or leave blank",
        required=False, max_length=10,
    )
    time_taken = discord.ui.TextInput(
        label="Time taken", placeholder="mm:ss, or leave blank", required=False, max_length=20
    )

    def __init__(self, panel: ManagePanel):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        embed = build_completed_embed(
            self.panel.run,
            strip_links(self.floor_reached.value),
            strip_links(self.time_taken.value),
        )
        await self.panel.finish(
            interaction, embed, "Run ended. Nicknames and the voice channel are back to normal."
        )


# Panels

class ManagePanel(Panel):
    expired_text = "This panel timed out. Press **Manage** on the signup post to reopen it."

    def __init__(self, cog: RaidCog, run: Run):
        super().__init__()
        self.cog = cog
        self.run = run
        self.confirming: int | str | None = None  # member ID to remove, or "cancel"
        self.note = ""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.run.ended:
            await self.close(interaction, ENDED_TEXT)
            return False
        return True

    def embed(self) -> discord.Embed:
        embed = build_manage_embed(self.run)
        if not self.confirming and self._is_run_host():
            role = self.cog.ping_role(self.last_interaction.guild)
            ready_at = self.cog.ping_wait_until(self.last_interaction.guild, role) if role else None
            if ready_at and not self.run.closed and not self.run.is_full:
                embed.add_field(
                    name="Next role ping",
                    value=f"Available <t:{ready_at}:R>. Reopen **Manage** to refresh the button.",
                    inline=False,
                )
        if self.confirming == "cancel":
            embed.add_field(
                name="Cancel this run?",
                value="This puts nicknames and the voice channel back to normal. "
                      "No results are posted, and it can't be undone.",
                inline=False,
            )
        elif self.confirming:
            embed.add_field(
                name="Remove this player?", value=f"<@{self.confirming}>", inline=False
            )
        if self.note:
            embed.add_field(name="Heads up", value=self.note, inline=False)
            self.note = ""
        return embed

    def build(self) -> None:
        danger = discord.ButtonStyle.danger
        if self.confirming:
            if self.confirming == "cancel":
                self.button("Yes, Cancel Run", self._cancel_run, style=danger)
            else:
                self.button("Remove Player", self._remove_player, style=danger)
            self.button("Go Back", self._confirm(None))
            return

        self.button("End Run", self._open_end, style=discord.ButtonStyle.success, row=0)
        self.button("Open Signups" if self.run.closed else "Close Signups", self._toggle, row=0)
        self.button("Edit Info", self._open_details, row=0)
        action = "On" if self.run.setup.voice_activity_on else "Off"
        self.button(f"Turn {action} Push-to-Talk Only", self._toggle_voice, row=0)
        self.button("Cancel Run", self._confirm("cancel"), style=danger, row=0)
        if self.run.member_ids:
            self._add_player_menu()
        if self._is_run_host():
            guild = self.last_interaction.guild
            role = self.cog.ping_role(guild)
            disabled = (
                self.run.ended or self.run.closed or self.run.is_full or role is None
                or self.cog.ping_wait_until(guild, role) is not None
            )
            self.button("Ping for Players", self._ping_for_players, disabled=disabled, row=2)

    def _is_run_host(self) -> bool:
        return self.last_interaction is not None and self.last_interaction.user.id == self.run.host_id

    async def _ping_for_players(self, interaction: discord.Interaction):
        await interaction.response.defer()
        self.note = await self.cog.ping_for_players(interaction, self.run)
        await self.show(interaction)

    def _add_player_menu(self) -> None:
        ids = self.run.member_ids
        if len(ids) <= 25:
            menu = discord.ui.Select(
                placeholder="Remove a player…",
                options=[
                    discord.SelectOption(
                        label=self.run.names[m], value=str(m), description=self.run.toon_of(m)
                    )
                    for m in ids
                ],
                row=1,
            )
        else:
            menu = discord.ui.UserSelect(placeholder="Remove a player…", row=1)

        async def callback(interaction: discord.Interaction):
            value = menu.values[0]
            member_id = int(value) if isinstance(value, str) else value.id
            if self.run.slot_of(member_id):
                await self._confirm(member_id)(interaction)
            else:
                await interaction.response.send_message(
                    "They're not signed up for this run.", ephemeral=True
                )

        menu.callback = callback
        self.add_item(menu)

    def _confirm(self, what: int | str | None):
        async def callback(interaction: discord.Interaction):
            self.confirming = what
            await self.show(interaction)
        return callback

    async def _toggle(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.set_closed(interaction.guild, self.run, not self.run.closed)
        await self.show(interaction)

    async def _toggle_voice(self, interaction: discord.Interaction):
        await interaction.response.defer()
        self.note = await self.cog.toggle_voice_activity(self.run)
        await self.show(interaction)

    async def _remove_player(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.remove_player(interaction.guild, self.run, self.confirming)
        self.confirming = None
        await self.show(interaction)

    async def _open_details(self, interaction: discord.Interaction):
        await interaction.response.send_modal(DetailsForm(self.run.setup, self._details_saved))

    async def _details_saved(self, interaction: discord.Interaction, problem: str):
        self.note = problem
        if self.run.ended:
            await self.close(interaction, ENDED_TEXT)
            return
        await interaction.response.defer()
        await self.cog.refresh_post(self.run)
        await self.show(interaction)

    async def _open_end(self, interaction: discord.Interaction):
        await interaction.response.send_modal(EndForm(self))

    async def _cancel_run(self, interaction: discord.Interaction):
        await self.finish(interaction, build_cancelled_embed(), "Run cancelled.")

    async def finish(self, interaction: discord.Interaction, embed: discord.Embed, text: str):
        await interaction.response.defer()
        finished = await self.cog.finish_run(interaction.guild, self.run, embed)
        if finished and self.run.chat_restore_failed:
            text += f"\n{UNLOCK_FAILED}"
        await self.close(interaction, text if finished else ENDED_TEXT)


class RunPicker(Panel):
    """Shown by /raid manage when it isn't clear which run is meant."""

    expired_text = "This panel timed out. Run `/raid manage` again."

    def __init__(self, cog: RaidCog, runs: list[Run], guild: discord.Guild):
        super().__init__()
        self.cog = cog
        self.runs = runs[:25]
        self.guild = guild

    def embed(self) -> discord.Embed:
        return discord.Embed(title="Which run?", color=config.EMBED_COLOR)

    def build(self) -> None:
        menu = discord.ui.Select(
            placeholder="Choose a run…",
            options=[
                discord.SelectOption(
                    label=f"{run.vc.name} ({run.count})",
                    value=str(i),
                    description=self._describe(run),
                )
                for i, run in enumerate(self.runs)
            ],
        )

        async def callback(interaction: discord.Interaction):
            run = self.runs[int(menu.values[0])]
            if run.ended:
                await self.close(interaction, ENDED_TEXT)
            else:
                self.stop()
                await ManagePanel(self.cog, run).show(interaction)

        menu.callback = callback
        self.add_item(menu)

    def _describe(self, run: Run) -> str:
        member = self.guild.get_member(run.host_id)
        host = run.setup.host_name or (member.display_name if member else "Unknown")
        channel = self.guild.get_channel_or_thread(run.channel_id)
        return f"Host: {host}" + (f" · #{channel.name}" if channel else "")[:40]
