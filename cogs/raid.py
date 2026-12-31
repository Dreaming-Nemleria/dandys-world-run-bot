"""
cogs/raid.py - all raid commands for Dandy's World Run Bot

Slash commands:
  /raid start   - hosts only, opens the panel for setting up and posting a run
  /raid manage  - hosts only, opens the panel for closing, editing, ending or cancelling a run
  /raid setup   - Manage Server only, permission check, roles, toons, emojis, open run roles

Hosts = Manage Server permission OR a host role picked in /raid setup.

Multiple concurrent runs are supported. Each run is tied to its signup post,
and the Manage button on a post always acts on that run.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from weakref import WeakValueDictionary

import discord
from discord import app_commands
from discord.ext import commands

import checks
import config
import emojis
import storage
import toons
from embeds import build_join_embed, build_run_embed, build_welcome_embed
from runs import Run, RunSetup
from signup_chat import LOCK_FAILED, SignupChat
from text import strip_links
from views.cards import AddCardsView, CardsPanel
from views.manage import ManagePanel, RunPicker
from views.setup import SetupPanel
from views.signup import JoinLinks, SignupView, ToonPicker
from views.start import StartPanel
from voice import VoiceChannels


log = logging.getLogger(__name__)
RUN_PING_COOLDOWN = 15 * 60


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
    "I couldn't change Push-to-Talk Only for this channel. "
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
        self.nickname_locks = WeakValueDictionary()
        self.ping_locks = WeakValueDictionary()
        self.voice = VoiceChannels()
        self.signup_chat = SignupChat()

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
            await self.signup_chat.reconcile(guild)
            for member_id in storage.get_run_nicknames(guild.id):
                await self._restore_nick(guild, int(member_id))

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        channel = checks.welcome_channel(guild)
        if channel:
            try:
                await channel.send(embed=build_welcome_embed())
            except discord.HTTPException as e:
                print(f"[WARNING] Could not send a welcome message: {e}")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        await self.signup_chat.reconcile(member.guild, active_only=True)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.roles != after.roles:
            await self.signup_chat.reconcile(after.guild, active_only=True)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        if before.permissions != after.permissions:
            await self.signup_chat.reconcile(after.guild, active_only=True)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        await self.signup_chat.reconcile(role.guild, active_only=True)

    @commands.Cog.listener()
    async def on_signup_host_roles_update(self, guild: discord.Guild):
        await self.signup_chat.reconcile(guild, active_only=True)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        if self.signup_chat.active[after.id] and before.overwrites != after.overwrites:
            await self.signup_chat.reconcile(after.guild, active_only=True, channel_id=after.id)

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

    @raid_group.command(
        name="setup",
        description="Host roles, ping role, toons, emojis and open run roles (Manage Server only)",
    )
    @app_commands.check(_can_set_up)
    async def raid_setup(self, interaction: discord.Interaction):
        await SetupPanel(self, interaction.guild).open(interaction)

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
        if role is not None and role.id != guild.id:
            return role
        return discord.utils.find(
            lambda r: r.name.lower() == config.PING_ROLE.lower(), guild.roles
        )

    def _ping_lock(self, guild_id: int) -> asyncio.Lock:
        return self.ping_locks.setdefault(guild_id, asyncio.Lock())

    def ping_wait_until(self, guild: discord.Guild, role: discord.Role) -> int | None:
        ready_at = storage.get_run_ping_time(guild.id, role.id) + RUN_PING_COOLDOWN
        return ready_at if ready_at > time.time() else None

    async def ping_for_players(self, interaction: discord.Interaction, run: Run) -> str:
        if interaction.user.id != run.host_id or not _can_host(interaction):
            return "Only this run's host can request another ping."
        guild = interaction.guild
        async with self._ping_lock(guild.id), run.lock:
            if run.ended or run.closed or run.is_full:
                return "Another ping is only available while signups are open and spots remain."
            channel = guild.get_channel(run.channel_id)
            if channel is None:
                return "I can't find the signup channel."
            role = self.ping_role(guild)
            problem = checks.ping_problem(channel.permissions_for(guild.me), role)
            if problem:
                return problem
            ready_at = self.ping_wait_until(guild, role)
            if ready_at:
                return f"That role was pinged recently. Try again <t:{ready_at}:R>."
            try:
                await channel.send(
                    f"{role.mention} More players needed! Sign up here: {run.message.jump_url}",
                    allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[role]),
                )
            except discord.HTTPException:
                return "I couldn't send the ping. Check my permissions in the signup channel."
            storage.set_run_ping_time(guild.id, role.id, math.ceil(time.time()))
            return "Ping sent in the signup channel."

    # Starting a run

    def problem(self, interaction: discord.Interaction, setup: RunSetup) -> str | None:
        """Say why a run can't be posted here yet, or return None if it can."""
        here = interaction.app_permissions
        vc = interaction.guild.get_channel(setup.voice_channel_id or 0)
        return (
            checks.post_problem(here)
            or self.voice.problem(vc, interaction.user)
            or (setup.ping and checks.ping_problem(here, self.ping_role(interaction.guild)))
            or checks.signup_chat_problem(interaction.channel, here)
            or None
        )

    async def start_run(self, interaction: discord.Interaction, setup: RunSetup) -> str | None:
        """Rename the voice channel and make the signup post. Returns an error message on failure."""
        guild = interaction.guild
        problem = self.problem(interaction, setup)
        if problem:
            return problem
        vc = guild.get_channel(setup.voice_channel_id)
        slots = setup.slots if setup.uses_toons else storage.get_casual_roles(guild.id)
        choices = list(storage.get_roster(guild.id)) if toons.ANY in slots else []
        run = Run(
            setup=setup,
            host_id=interaction.user.id,
            channel_id=interaction.channel_id,
            vc=vc,
            players={slot: [] for slot in slots},
            emojis=emojis.emoji_map(guild, {*slots, *choices}) if setup.uses_toons else {},
            choices=choices,
        )
        name = _next_channel_name(setup.kind, {c.name for c in guild.voice_channels if c != vc})
        role = self.ping_role(guild) if setup.ping else None
        run.view = SignupView(self, run)
        if not await self.signup_chat.claim(guild, run.channel_id):
            return LOCK_FAILED
        try:
            voice_ok = await self.voice.claim(vc, name, setup.voice_activity_on, interaction.user)
            async with self._ping_lock(guild.id):
                post = await interaction.followup.send(
                    content=f"{role.mention} — A run is open, sign up below!" if role else None,
                    embed=build_run_embed(run),
                    view=run.view,
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, users=False, roles=[role] if role else False
                    ),
                    wait=True,
                )
                if role:
                    storage.set_run_ping_time(guild.id, role.id, math.ceil(time.time()))
        except Exception:
            try:
                await self.voice.release(guild, vc.id)
            finally:
                await self.signup_chat.release(guild, run.channel_id)
            raise
        # A partial message is edited with the bot's own token, which doesn't expire like this one
        run.message = interaction.channel.get_partial_message(post.id)
        self.runs.setdefault(guild.id, []).append(run)
        setup.save(guild.id, interaction.user.id)

        if not voice_ok:
            await interaction.followup.send(VOICE_FAILED, ephemeral=True)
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
        async with run.lock:
            run.closed = closed
        await self.refresh_post(run)
        await self._notify_waitlist(guild, run)

    async def toggle_voice_activity(self, run: Run) -> str:
        """Switch voice activity for a run. Returns a line to show the host if it failed."""
        async with run.lock:
            if run.ended:
                return "This run has already ended."
            run.setup.toggle_voice_activity()
            host = run.vc.guild.get_member(run.host_id)
            ok = await self.voice.set_voice_activity(run.vc, run.setup.voice_activity_on, host)
        await self.refresh_post(run)
        return "" if ok else VOICE_FAILED

    async def remove_player(self, guild: discord.Guild, run: Run, member_id: int) -> bool:
        """Take a player out of the run and undo everything signing up did."""
        async with run.lock:
            if run.ended or not run.remove(member_id):
                return False
            await self._restore_nick(guild, member_id)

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
        run.chat_restore_failed = not await self.signup_chat.release(guild, run.channel_id)

        for member_id in run.member_ids:
            await self._restore_nick(guild, member_id)

        await self.voice.release(guild, run.vc.id)
        async with run.post_lock:
            try:
                await run.message.edit(content=None, embed=embed, view=None)
            except discord.HTTPException as e:
                print(f"[WARNING] Could not update a finished run's post: {e}")
        run.view.stop()
        return True

    # Member helpers

    def _nickname_lock(self, guild_id: int, member_id: int) -> asyncio.Lock:
        return self.nickname_locks.setdefault((guild_id, member_id), asyncio.Lock())

    async def _apply_run_nick(self, member: discord.Member, run: Run, toon: str) -> None:
        guild_id = member.guild.id
        async with self._nickname_lock(guild_id, member.id):
            record = storage.get_run_nicknames(guild_id).get(str(member.id))
            if record is None:
                record = {"original": member.nick, "applied": []}
            elif member.nick in record["applied"]:
                run.names[member.id] = record["original"] or member.global_name or member.name
            nick = run.nickname(toon, member.id)
            if nick not in record["applied"]:
                record["applied"].append(nick)
            storage.set_run_nickname(guild_id, member.id, record)
            await member.edit(nick=nick)

    async def _restore_nick(self, guild: discord.Guild, member_id: int) -> None:
        async with self._nickname_lock(guild.id, member_id):
            if any(run.slot_of(member_id) for run in self.runs.get(guild.id, ())):
                return
            record = storage.get_run_nicknames(guild.id).get(str(member_id))
            if record is None:
                return
            try:
                member = await guild.fetch_member(member_id)
                if member.nick in record["applied"] and member.nick != record["original"]:
                    await member.edit(nick=record["original"])
            except discord.NotFound:
                pass
            except discord.HTTPException as error:
                log.warning("Run nickname restore failed (HTTP %s, Discord code %s)", error.status, error.code)
                return
            storage.set_run_nickname(guild.id, member_id, None)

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

    async def open_any(self, interaction: discord.Interaction, run: Run):
        if await self._reply_if_over(interaction, run):
            return
        member_id = interaction.user.id
        if run.can_join(toons.ANY, member_id):
            await ToonPicker(self, run, member_id).open(interaction)
            return
        await interaction.response.send_message(
            "This run is full. Join the waitlist if you want a heads-up."
            if run.is_full and not run.slot_of(member_id) else "The Any spots are full right now.",
            ephemeral=True,
        )

    async def signup(
        self, interaction: discord.Interaction, run: Run, slot: str, toon: str | None = None
    ):
        """Put a player in a slot. `toon` is the one they chose if they pressed Any Toon."""
        if await self._reply_if_over(interaction, run):
            return
        await interaction.response.defer()
        member = interaction.user
        notes = []

        async with run.lock:
            if toon:
                slot = run.spot_for(toon, member.id)
            name = toon or slot
            previous = run.toon_of(member.id)
            problem = None
            if run.ended:
                problem = "This run is no longer active."
            elif run.closed:
                problem = "Signups are closed for this run."
            elif previous == name and run.slot_of(member.id) == slot:
                problem = f"You're already signed up as **{name}**."
            elif run.is_full and not previous:
                problem = "This run is full. Join the waitlist if you want a heads-up."
            elif not run.can_join(slot, member.id):
                problem = (
                    "The Any spots just filled up." if slot == toons.ANY
                    else f"**{slot}** was just taken. Pick another one."
                )
            elif toon and not run.can_pick(toon, member.id):
                problem = f"Someone is already playing **{toon}**. Pick another one."
            if problem:
                await interaction.followup.send(problem, ephemeral=True)
                return

            run.add(slot, member, toon)
            auto_closed = run.setup.auto_close and run.is_full
            if auto_closed:
                run.closed = True
            try:
                await self._apply_run_nick(member, run, name)
            except discord.HTTPException:
                notes.append(
                    "I couldn't update your nickname. Either you own this server, "
                    "or my role needs to be above yours in **Server Settings > Roles**."
                )

        await self.refresh_post(run)

        if previous:
            reply = f"Switched to **{name}**!"
        else:
            reply = f"You've joined the run as **{name}**!"
        view = None
        if run.setup.is_lab and not run.cards.get(member.id):
            notes.append("Bringing Lab Cards? Add them so the host can see.")
            view = AddCardsView(self, run, member.id)
        if not previous and run.setup.roblox_link:
            if view is None:
                view = discord.ui.View()
            view.add_item(discord.ui.Button(label="Join on Roblox", url=run.setup.roblox_link))
        await interaction.followup.send("\n".join([reply, *notes]), ephemeral=True, view=view)
        if not previous:
            await self._send_join_card(interaction, run, name)

        if auto_closed:
            try:
                await interaction.channel.send(
                    f"<@{run.host_id}> The run is full — signups have been automatically closed."
                )
            except discord.HTTPException:
                pass

    async def _send_join_card(self, interaction: discord.Interaction, run: Run, slot: str) -> None:
        """DM the join card, or show it privately if Discord rejects the DM."""
        try:
            await interaction.user.send(**self._join_card(interaction.guild, run, slot))
        except discord.HTTPException as error:
            log.warning("Signup DM failed (HTTP %s, Discord code %s)", error.status, error.code)
            await interaction.followup.send(
                "I couldn't DM you, so here are the run details.",
                ephemeral=True,
                **self._join_card(interaction.guild, run, slot),
            )

    def _join_card(self, guild: discord.Guild, run: Run, slot: str) -> dict:
        host = guild.get_member(run.host_id)
        name = run.setup.host_name or strip_links(host.display_name if host else "") or run.host
        return {"embed": build_join_embed(run, slot, name), "view": JoinLinks(run)}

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
                "Sign up first, then add your cards.", ephemeral=True
            )
            return
        await CardsPanel(self, run, interaction.user.id).open(interaction)

    async def open_roblox(self, interaction: discord.Interaction, run: Run):
        if await self._reply_if_over(interaction, run):
            return
        if not run.slot_of(interaction.user.id):
            await interaction.response.send_message(
                "Sign up first to get the Roblox link.", ephemeral=True,
            )
            return
        if not run.setup.roblox_link:
            await interaction.response.send_message(
                "This run has no Roblox link.", ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Here's your Roblox link.", ephemeral=True, view=JoinLinks(run),
        )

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
