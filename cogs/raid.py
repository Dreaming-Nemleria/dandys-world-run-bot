"""
cogs/raid.py - all raid commands for Dandy's World Run Bot

Slash commands:
  /raid start   - hosts only, opens the panel for setting up and posting a run
  /raid manage  - hosts only, opens the panel for closing, editing, ending or cancelling a run
  /raid cards   - pick Lab Cards with suggestions while typing
  /raid list    - show all active runs in this server
  /raid setup   - Manage Server only, host roles, ping role, toons, emojis, casual roles
  /raid help    - explain how everything works

Hosts = Manage Server permission OR a host role picked in /raid setup.

Multiple concurrent runs are supported. Each run is tied to its signup post,
and the Manage button on a post always acts on that run.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

import cards
import config
import emojis
import storage
import toons
from embeds import build_help_embed, build_join_embed, build_run_embed, build_run_list_embed
from runs import Run, RunSetup
from text import strip_links
from views.cards import AddCardsView, CardsPanel
from views.manage import ManagePanel, RunPicker
from views.setup import SetupPanel
from views.signup import JoinLinks, SignupView
from views.start import StartPanel
from voice import VoiceChannels


# Permission checks

def _can_set_up(interaction: discord.Interaction) -> bool:
    return interaction.user.guild_permissions.manage_guild


def _can_host(interaction: discord.Interaction) -> bool:
    """True if the user has Manage Server or a host role picked in /raid setup."""
    if _can_set_up(interaction):
        return True
    host_roles = storage.get_host_role_ids(interaction.guild.id)
    return any(r.id in host_roles for r in interaction.user.roles)


HOSTS_ONLY = (
    "You need the **Manage Server** permission or a host role. "
    "Someone with Manage Server can pick host roles in `/raid setup`."
)


VOICE_FAILED = (
    "I couldn't change voice activity for this channel. "
    "Check that I have **Manage Roles** and **Use Voice Activity** there."
)


# Voice channel names

def _next_channel_name(kind: str, taken: set[str]) -> str:
    base = f"{kind} Run"
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base} {number}"
    return name


# Cog

class RaidCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.runs: dict[int, list[Run]] = {}  # guild ID -> active runs, oldest first
        self.voice = VoiceChannels()

    raid_group = app_commands.Group(
        name="raid", description="Dandy's World run commands", guild_only=True
    )

    # Startup

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            if storage.needs_host_roles(guild.id):
                storage.set_host_role_ids(
                    guild.id, [r.id for r in guild.roles if r.name in config.ADMIN_ROLES]
                )
            await self.voice.release_leftovers(guild)

    # Commands

    @raid_group.command(name="start", description="Set up and post a run (hosts only)")
    @app_commands.check(_can_host)
    async def raid_start(self, interaction: discord.Interaction):
        await StartPanel(self, interaction.guild, interaction.user).open(interaction)

    @raid_group.command(
        name="manage", description="Close, edit, end or cancel a run, or remove a player (hosts only)"
    )
    @app_commands.check(_can_host)
    async def raid_manage(self, interaction: discord.Interaction):
        runs = self.runs.get(interaction.guild.id, [])
        if not runs:
            await interaction.response.send_message(
                "There is no active run right now.", ephemeral=True
            )
            return
        here = [r for r in runs if r.channel_id == interaction.channel_id]
        hosted = [r for r in here if r.host_id == interaction.user.id]
        for matches in (here, hosted, runs):
            if len(matches) == 1:
                await ManagePanel(self, matches[0]).open(interaction)
                return
        await RunPicker(self, runs, interaction.guild).open(interaction)

    @raid_group.command(name="cards", description="Set the Lab Cards you're bringing to a lab run")
    @app_commands.describe(
        card1="Start typing to see suggestions", card2="Another card",
        card3="Another card", card4="Another card",
    )
    async def raid_cards(
        self, interaction: discord.Interaction, card1: str = "", card2: str = "",
        card3: str = "", card4: str = "",
    ):
        mine = [
            r for r in self.runs.get(interaction.guild.id, [])
            if r.setup.is_lab and r.slot_of(interaction.user.id)
        ]
        here = [r for r in mine if r.channel_id == interaction.channel_id]
        if not mine:
            await interaction.response.send_message("Sign up for a lab run first.", ephemeral=True)
            return
        run = (here or mine)[-1]
        panel = CardsPanel(self, run, interaction.user.id)
        typed = [c for c in (card1, card2, card3, card4) if c]
        if typed:
            panel.read("\n".join(typed))
        await panel.open(interaction)
        if typed:
            await self.refresh_post(run)

    @raid_cards.autocomplete("card1")
    @raid_cards.autocomplete("card2")
    @raid_cards.autocomplete("card3")
    @raid_cards.autocomplete("card4")
    async def suggest_cards(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        picked = {value for _, value in interaction.namespace if value != current}
        names = [n for n in cards.search(current, 30) if n not in picked][:25]
        return [
            app_commands.Choice(name=f"{n}: {cards.short_effect(n)}"[:100], value=n) for n in names
        ]

    @raid_group.command(name="list", description="Show all active runs in this server")
    async def raid_list(self, interaction: discord.Interaction):
        runs = self.runs.get(interaction.guild.id, [])
        if not runs:
            await interaction.response.send_message("No active runs right now.", ephemeral=True)
            return
        await interaction.response.send_message(embed=build_run_list_embed(runs), ephemeral=True)

    @raid_group.command(
        name="setup",
        description="Host roles, ping role, toons, emojis and casual roles (Manage Server only)",
    )
    @app_commands.check(_can_set_up)
    async def raid_setup(self, interaction: discord.Interaction):
        await SetupPanel(self, interaction.guild).open(interaction)

    @raid_group.command(name="help", description="How to join, host and set up runs")
    async def raid_help(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=build_help_embed(), ephemeral=True)

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        if isinstance(error, app_commands.CheckFailure):
            setup = interaction.command.name == "setup"
            text = "You need the **Manage Server** permission to use this." if setup else HOSTS_ONLY
            await interaction.response.send_message(text, ephemeral=True)

    # Server lookups

    def ping_role(self, guild: discord.Guild) -> discord.Role | None:
        role = guild.get_role(storage.get_ping_role_id(guild.id) or 0)
        return role or discord.utils.find(
            lambda r: r.name.lower() == config.PING_ROLE.lower(), guild.roles
        )

    # Starting a run

    async def start_run(self, interaction: discord.Interaction, setup: RunSetup) -> str | None:
        """Rename the voice channel and make the signup post. Returns an error message on failure."""
        guild = interaction.guild
        vc = guild.get_channel(setup.voice_channel_id or 0)
        problem = self.voice.problem(vc, interaction.user)
        if problem:
            return problem
        slots = setup.team if setup.uses_toons else storage.get_casual_roles(guild.id)
        run = Run(
            setup=setup,
            host_id=interaction.user.id,
            channel_id=interaction.channel_id,
            vc=vc,
            players={slot: [] for slot in slots},
            emojis=emojis.emoji_map(guild, slots) if setup.uses_toons else {},
        )
        name = _next_channel_name(setup.kind, {c.name for c in guild.voice_channels if c != vc})
        voice_ok = await self.voice.claim(vc, name, setup.voice_activity_on)

        role = self.ping_role(guild) if setup.ping else None
        run.view = SignupView(self, run)
        try:
            post = await interaction.followup.send(
                content=f"{role.mention} — A run is open, sign up below!" if role else None,
                embed=build_run_embed(run),
                view=run.view,
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[role] if role else False
                ),
                wait=True,
            )
        except Exception:
            await self.voice.release(guild, vc.id)
            raise
        # A partial message is edited with the bot's own token, which doesn't expire like this one
        run.message = interaction.channel.get_partial_message(post.id)
        self.runs.setdefault(guild.id, []).append(run)
        setup.save(guild.id, interaction.user.id)

        notes = []
        if setup.ping and not role:
            notes.append("I couldn't find a role to ping. Pick one in `/raid setup`.")
        if not voice_ok:
            notes.append(VOICE_FAILED)
        if notes:
            await interaction.followup.send("\n".join(notes), ephemeral=True)
        return None

    # Updating a run

    async def refresh_post(self, run: Run) -> None:
        """Redraw the signup post from the run's current state."""
        async with run.post_lock:
            if run.ended:
                return
            run.view.refresh()
            try:
                await run.message.edit(embed=build_run_embed(run), view=run.view)
            except discord.HTTPException as e:
                print(f"[WARNING] Could not update a signup post: {e}")

    async def set_closed(self, guild: discord.Guild, run: Run, closed: bool) -> None:
        run.closed = closed
        await self.refresh_post(run)
        await self._notify_waitlist(guild, run)

    async def toggle_voice_activity(self, run: Run) -> str:
        """Switch voice activity for a run. Returns a line to show the host if it failed."""
        run.setup.toggle_voice_activity()
        ok = await self.voice.set_voice_activity(run.vc, run.setup.voice_activity_on)
        await self.refresh_post(run)
        return "" if ok else VOICE_FAILED

    async def remove_player(self, guild: discord.Guild, run: Run, member_id: int) -> bool:
        """Take a player out of the run and undo everything signing up did."""
        async with run.lock:
            if run.ended or not run.remove(member_id):
                return False
            nick = run.nicks.pop(member_id, None)

        member = guild.get_member(member_id)
        if member:
            await self._restore_nick(member, nick)

        await self.refresh_post(run)
        await self._notify_waitlist(guild, run)
        return True

    async def finish_run(self, guild: discord.Guild, run: Run, embed: discord.Embed) -> bool:
        """Close down a run and replace its post. Returns False if it was already over."""
        async with run.lock:
            if run.ended:
                return False
            run.ended = True
        self.runs[guild.id].remove(run)

        for member_id, nick in run.nicks.items():
            member = guild.get_member(member_id)
            if member:
                await self._restore_nick(member, nick)

        await self.voice.release(guild, run.vc.id)
        async with run.post_lock:
            try:
                await run.message.edit(content=None, embed=embed, view=None)
            except discord.HTTPException as e:
                print(f"[WARNING] Could not update a finished run's post: {e}")
        run.view.stop()
        return True

    # Member helpers

    async def _restore_nick(self, member: discord.Member, nick: str | None) -> None:
        try:
            await member.edit(nick=nick)
        except discord.HTTPException:
            pass

    async def _notify_waitlist(self, guild: discord.Guild, run: Run) -> None:
        """DM the next person waiting, if there is now a spot they could take."""
        if not run.waitlist or run.ended or run.closed or run.is_full:
            return
        # Nobody gets a DM more than once every 10 minutes, however often a spot opens and fills
        member_id = run.next_to_tell()
        member = guild.get_member(member_id) if member_id else None
        if member:
            try:
                await member.send(
                    "A slot has opened up in the run you're waiting for! "
                    f"Claim it before it fills again: {run.message.jump_url}"
                )
            except discord.HTTPException:
                pass

    # Signup post buttons

    async def _reply_if_over(self, interaction: discord.Interaction, run: Run) -> bool:
        if run.ended:
            await interaction.response.send_message("This run is no longer active.", ephemeral=True)
        return run.ended

    async def open_manage(self, interaction: discord.Interaction, run: Run):
        if await self._reply_if_over(interaction, run):
            return
        if not _can_host(interaction):
            await interaction.response.send_message(HOSTS_ONLY, ephemeral=True)
            return
        await ManagePanel(self, run).open(interaction)

    async def signup(self, interaction: discord.Interaction, run: Run, slot: str):
        if await self._reply_if_over(interaction, run):
            return
        await interaction.response.defer()
        member = interaction.user

        async with run.lock:
            previous = run.slot_of(member.id)
            problem = None
            if run.ended:
                problem = "This run is no longer active."
            elif run.closed:
                problem = "Signups are closed for this run."
            elif previous == slot:
                problem = f"You're already signed up as **{slot}**."
            elif run.is_full and not previous:
                problem = "This run is full. Join the waitlist if you want a heads-up."
            elif not run.can_join(slot, member.id):
                problem = f"**{slot}** was just taken. Pick another one."
            if problem:
                await interaction.followup.send(problem, ephemeral=True)
                return

            run.add(slot, member)
            auto_closed = run.setup.auto_close and run.is_full
            if auto_closed:
                run.closed = True

        await self.refresh_post(run)

        notes = []
        try:
            await member.edit(nick=run.nickname(slot, member.id))
        except discord.HTTPException:
            notes.append(
                "I couldn't update your nickname. Either you own this server, "
                "or my role needs to be above yours in **Server Settings > Roles**."
            )

        if previous:
            reply = f"Switched to **{slot}**!"
        else:
            reply = f"You've joined the run as **{slot}**! I'm sending you the Roblox link."
        extra = {}
        if run.setup.is_lab and not run.cards.get(member.id):
            notes.append("Bringing Lab Cards? Add them so the host can see.")
            extra["view"] = AddCardsView(self, run, member.id)
        await interaction.followup.send("\n".join([reply, *notes]), ephemeral=True, **extra)
        if not previous:
            await self._send_join_card(interaction, run, slot)

        if auto_closed:
            try:
                await interaction.channel.send(
                    f"<@{run.host_id}> The run is full — signups have been automatically closed."
                )
            except discord.HTTPException:
                pass

    async def _send_join_card(self, interaction: discord.Interaction, run: Run, slot: str) -> None:
        """DM a new player the run details and Roblox link, or show them privately if DMs are off."""
        try:
            await interaction.user.send(**self._join_card(interaction.guild, run, slot))
        except discord.HTTPException:
            await interaction.followup.send(
                "Your DMs are off, so here it is instead.",
                ephemeral=True,
                **self._join_card(interaction.guild, run, slot),
            )

    def _join_card(self, guild: discord.Guild, run: Run, slot: str) -> dict:
        host = guild.get_member(run.host_id)
        name = run.setup.host_name or strip_links(host.display_name if host else "") or run.host
        card = {"embed": build_join_embed(run, slot, name), "view": JoinLinks(run)}
        art = toons.art_path(slot)
        if art:
            card["file"] = discord.File(art)
        return card

    async def leave(self, interaction: discord.Interaction, run: Run):
        if await self._reply_if_over(interaction, run):
            return
        await interaction.response.defer()
        member_id = interaction.user.id

        if await self.remove_player(interaction.guild, run, member_id):
            text = "You've left the run."
        elif member_id in run.waitlist:
            run.waitlist.remove(member_id)
            await self.refresh_post(run)
            text = "Removed you from the waitlist."
        else:
            text = "You're not signed up for this run."
        await interaction.followup.send(text, ephemeral=True)

    async def open_cards(self, interaction: discord.Interaction, run: Run):
        if await self._reply_if_over(interaction, run):
            return
        if not run.slot_of(interaction.user.id):
            await interaction.response.send_message(
                "Pick a toon first, then add your cards.", ephemeral=True
            )
            return
        await CardsPanel(self, run, interaction.user.id).open(interaction)

    async def join_waitlist(self, interaction: discord.Interaction, run: Run):
        if await self._reply_if_over(interaction, run):
            return
        await interaction.response.defer()
        member_id = interaction.user.id

        if run.closed:
            text = "Signups are closed for this run."
        elif run.slot_of(member_id):
            text = "You're already signed up for this run."
        elif member_id in run.waitlist:
            text = f"You're already on the waitlist (position {run.waitlist.index(member_id) + 1})."
        elif not run.is_full:
            text = "There's a spot open right now. Pick one above!"
        else:
            run.waitlist.append(member_id)
            text = (
                f"You've joined the waitlist (position {len(run.waitlist)}). "
                "We'll DM you when a slot opens."
            )
            await self.refresh_post(run)
        await interaction.followup.send(text, ephemeral=True)


# Setup

async def setup(bot: commands.Bot):
    await bot.add_cog(RaidCog(bot))
