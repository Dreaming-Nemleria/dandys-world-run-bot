"""voice.py — borrows a server's voice channel for a run, then puts it back how it was

The original name and voice settings are saved to disk first, so they survive a restart.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict

import discord

import checks
import config
import storage


class VoiceChannels:
    def __init__(self):
        self.in_use: set[int] = set()
        self._wanted: dict[int, str] = {}  # channel ID -> the newest name asked for
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._tasks: set[asyncio.Task] = set()

    # Checks

    def problem(self, vc: discord.VoiceChannel | None, host: discord.Member) -> str | None:
        """Say why a channel can't be used for a run, or return None if it can."""
        if not isinstance(vc, discord.VoiceChannel):
            return "Pick a voice channel for the run first."
        if vc.id in self.in_use:
            return f"{vc.mention} is already being used by another run. Pick a different one."
        host_can = vc.permissions_for(host)
        if not (host_can.view_channel and host_can.connect):
            return "You can only use a voice channel that you can join yourself."
        bot_can = vc.permissions_for(vc.guild.me)
        needed = {
            "View Channel": bot_can.view_channel,
            "Connect": bot_can.connect,
            "Manage Channels": bot_can.manage_channels,
            "Manage Roles": bot_can.manage_roles,
        }
        missing = [name for name, allowed in needed.items() if not allowed]
        if missing:
            return f"I can't change {vc.mention}. There I still need: **{', '.join(missing)}**."
        return None

    # Borrowing and giving back

    async def claim(self, vc: discord.VoiceChannel, name: str, voice_activity: bool, host: discord.Member) -> bool:
        """Rename a channel for a run. Returns False if voice activity couldn't be changed."""
        if not storage.get_borrowed(vc.guild.id, vc.id):
            storage.set_borrowed(vc.guild.id, vc.id, {"name": vc.name, "voice": {}})
        self.in_use.add(vc.id)
        self._start_rename(vc, name)
        return await self.set_voice_activity(vc, voice_activity, host)

    async def release(self, guild: discord.Guild, channel_id: int) -> bool:
        """Put a channel back how it was. Returns False if voice settings couldn't be restored."""
        saved = storage.get_borrowed(guild.id, channel_id)
        vc = guild.get_channel(channel_id)
        if not saved or not vc:
            self.in_use.discard(channel_id)
            storage.set_borrowed(guild.id, channel_id, None)
            return True
        ok = True
        for role_id, value in saved["voice"].items():
            role = guild.get_role(int(role_id))
            if role:
                ok = await self._apply(vc, role, value) and ok
        for member_id, value in saved.get("voice_members", {}).items():
            member = guild.get_member(int(member_id))
            if member is None:
                try:
                    member = await guild.fetch_member(int(member_id))
                except discord.NotFound:
                    continue
                except discord.HTTPException as error:
                    print(f"[WARNING] Could not look up a member to restore voice settings: {error}")
                    ok = False
                    continue
            ok = await self._apply(vc, member, value) and ok
        self.in_use.discard(channel_id)
        self._start_rename(vc, saved["name"], forget=ok)
        return ok

    async def release_leftovers(self, guild: discord.Guild) -> tuple[int, int]:
        """Put back channels whose run was lost in a restart. Returns (restored, failed)."""
        leftover = [c for c in storage.get_all_borrowed(guild.id) if c not in self.in_use]
        results = [await self.release(guild, channel_id) for channel_id in leftover]
        return results.count(True), results.count(False)

    # Names

    def _start_rename(self, vc: discord.VoiceChannel, name: str, forget: bool = False) -> None:
        # Discord allows 2 renames per channel every 10 minutes and makes us wait out the rest,
        # so this runs in the background instead of holding up the run
        self._wanted[vc.id] = name
        task = asyncio.create_task(self._rename(vc, name, forget))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _rename(self, vc: discord.VoiceChannel, name: str, forget: bool) -> None:
        async with self._locks[vc.id]:
            if self._wanted.get(vc.id) != name:
                return  # a newer name replaced this one while it waited
            try:
                await vc.edit(name=name)
            except discord.NotFound:
                pass
            except discord.HTTPException as e:
                print(f"[WARNING] Could not rename a voice channel: {e}")
                return
        if forget and vc.id not in self.in_use:
            storage.set_borrowed(vc.guild.id, vc.id, None)

    # Voice activity

    async def set_voice_activity(self, vc: discord.VoiceChannel, on: bool, host: discord.Member | None) -> bool:
        """Allow voice activity, or require push-to-talk with host and staff exceptions."""
        guild = vc.guild
        if vc.id not in self.in_use:
            return True
        saved = storage.get_borrowed(guild.id, vc.id) or {"name": vc.name, "voice": {}}
        staff = checks.ptt_roles(guild, config.SERIOUS_PTT_ROLES)
        roles = {r for r in vc.overwrites if isinstance(r, discord.Role)}
        ok = True
        for role in {guild.default_role, *staff, *roles}:
            current = vc.overwrites_for(role).use_voice_activation
            original = saved["voice"].get(str(role.id), current)
            value = self._voice_value(guild, role, original, on, role in staff)
            if value == current and str(role.id) not in saved["voice"]:
                continue
            saved["voice"][str(role.id)] = original
            storage.set_borrowed(guild.id, vc.id, saved)
            ok = await self._apply(vc, role, value) and ok
        if host is not None:
            members = saved.get("voice_members", {})
            member_id = str(host.id)
            current = vc.overwrites_for(host).use_voice_activation
            original = members.get(member_id, current)
            value = original if on else True
            if value != current or member_id in members:
                members[member_id] = original
                saved["voice_members"] = members
                storage.set_borrowed(guild.id, vc.id, saved)
                ok = await self._apply(vc, host, value) and ok
        return ok

    def _voice_value(self, guild, role, original: bool | None, on: bool, is_staff: bool):
        """The voice activity setting a role should have on the channel during the run."""
        if role == guild.default_role:
            if not on:
                return False
            blocked = original is False or not role.permissions.use_voice_activation
            return True if blocked else original
        if on:
            return original
        if is_staff:
            return True
        # An "allow" on another role would beat push-to-talk for everyone
        return None if original else original

    async def _apply(self, vc: discord.VoiceChannel, target: discord.Role | discord.Member, value) -> bool:
        # Only this one setting changes, so a private channel stays private
        overwrite = vc.overwrites_for(target)
        overwrite.use_voice_activation = value
        try:
            await vc.set_permissions(target, overwrite=None if overwrite.is_empty() else overwrite)
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            print(f"[WARNING] Could not change voice activity for a channel: {e}")
            return False
        return True
