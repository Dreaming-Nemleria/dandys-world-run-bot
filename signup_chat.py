"""Temporarily restrict posting in a run's signup text channel."""

import asyncio
from collections import Counter
from weakref import WeakValueDictionary

import discord

import storage


LOCK_FAILED = "I couldn't lock signup chat. Check my **Manage Channels** and **Manage Roles** permissions here."
UNLOCK_FAILED = "I couldn't restore signup chat permissions. Check my **Manage Channels** and **Manage Roles** permissions here."


class SignupChat:
    def __init__(self):
        self.active = Counter()
        self.locks = WeakValueDictionary()

    def _lock(self, channel_id):
        return self.locks.setdefault(channel_id, asyncio.Lock())

    async def claim(self, guild, channel_id):
        async with self._lock(channel_id):
            if not self.active[channel_id]:
                try:
                    if not guild.chunked:
                        await asyncio.wait_for(guild.chunk(), timeout=10)
                    await self._apply(guild, channel_id, locked=True)
                except (discord.HTTPException, TimeoutError):
                    await self._restore(guild, channel_id)
                    return False
            self.active[channel_id] += 1
            return True

    async def release(self, guild, channel_id):
        async with self._lock(channel_id):
            if self.active[channel_id] > 1:
                self.active[channel_id] -= 1
                return True
            self.active.pop(channel_id, None)
            return await self._restore(guild, channel_id)

    async def reconcile(self, guild, *, active_only=False, channel_id=None):
        if active_only and not self.active:
            return 0, 0
        channels = storage.get_signup_chat_locks(guild.id)
        if channel_id is not None:
            channels = [str(channel_id)] if str(channel_id) in channels else []
        restored = failed = 0
        for saved_channel in channels:
            channel_id = int(saved_channel)
            async with self._lock(channel_id):
                if self.active[channel_id]:
                    try:
                        await self._apply(guild, channel_id, locked=True)
                    except discord.HTTPException:
                        print(f"[WARNING] {LOCK_FAILED}")
                elif not active_only:
                    if await self._restore(guild, channel_id):
                        restored += 1
                    else:
                        failed += 1
        return restored, failed

    async def _restore(self, guild, channel_id):
        try:
            await self._apply(guild, channel_id, locked=False)
        except discord.NotFound:
            storage.set_signup_chat_lock(guild.id, channel_id, None)
        except discord.HTTPException:
            print(f"[WARNING] {UNLOCK_FAILED}")
            return False
        return True

    async def _apply(self, guild, channel_id, *, locked):
        previous = storage.get_signup_chat_locks(guild.id).get(str(channel_id))
        if not locked and previous is None:
            return
        saved = dict(previous or {})
        channel = await guild.fetch_channel(channel_id)
        current = channel.overwrites
        targets = {str(target.id): target for target in current}
        allowed = set()
        if locked:
            allowed = set(self._allowed_members(channel))
            targets[str(guild.id)] = guild.default_role
            targets.update({str(m.id): m for m in allowed})
        for target_id, record in saved.items():
            if target_id in targets:
                continue
            target_id_int = int(target_id)
            target = guild.get_role(target_id_int) if record[0] else guild.get_member(target_id_int)
            if target is not None:
                targets[target_id] = target

        changes = {}
        for target_id, target in targets.items():
            overwrite = channel.overwrites_for(target)
            value = overwrite.send_messages
            record = saved.get(target_id)
            original = record[1] if record and value == record[2] else value
            desired = self._locked_value(guild, target, original, allowed) if locked else original
            if desired != value:
                changes[target] = overwrite
                overwrite.send_messages = desired
            if locked and desired != original:
                is_role = isinstance(target, discord.Role) or getattr(target, "type", None) is discord.Role
                saved[target_id] = [is_role, original, desired]

        if locked and previous != saved:
            # Save before editing so a restart can recover even if the request was interrupted.
            storage.set_signup_chat_lock(guild.id, channel_id, saved)
        if changes:
            current.update(changes)
            await channel.edit(overwrites={t: o for t, o in current.items() if not o.is_empty()})
        if not locked:
            storage.set_signup_chat_lock(guild.id, channel_id, None)

    def _allowed_members(self, channel):
        guild = channel.guild
        host_roles = set(storage.get_host_role_ids(guild.id))
        for member in guild.members:
            permissions = channel.permissions_for(member)
            if permissions.administrator or member.id == guild.owner_id:
                continue
            if member == guild.me or (
                permissions.view_channel and (
                    permissions.manage_messages or any(role.id in host_roles for role in member.roles)
                )
            ):
                yield member

    def _locked_value(self, guild, target, original, allowed):
        if target.id == guild.id:
            return False
        if target in allowed:
            return True if original is not False or target == guild.me else False
        return False if original is True else original
