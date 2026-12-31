"""views/setup.py — the private panels behind /raid setup"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

import checks
import config
import emojis
import storage
import toons
from embeds import join_capped, plural, toon_label
from text import strip_links
from views.base import Form, Panel
from views.start import MAX_SLOTS

if TYPE_CHECKING:
    from cogs.raid import RaidCog

MAX_CASUAL_ROLES = 25
MAX_ROLES = 10  # host roles, and roles that skip push-to-talk


# Forms

class ToonForm(Form, title="Add or Edit a Toon"):
    name = discord.ui.TextInput(
        label="Toon name", placeholder="An existing toon, or a new name", max_length=30
    )
    slots = discord.ui.TextInput(
        label=f"Slots (1 to {MAX_SLOTS})", placeholder="Blank = no change, or 1 for a new toon",
        required=False, max_length=1,
    )
    emoji = discord.ui.TextInput(
        label="Server emoji name (optional)",
        placeholder="Blank = no change · none = show the name · reset = built-in",
        required=False,
        max_length=100,
    )

    def __init__(self, panel: ToonPanel):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        self.panel.note = save_toon(
            interaction.guild, self.name.value, self.slots.value.strip(), self.emoji.value.strip()
        )
        await self.panel.show(interaction)


def save_toon(guild: discord.Guild, typed: str, slots: str, emoji: str) -> str:
    """Add or update a toon and return a line saying what happened."""
    known = storage.get_all_toons(guild.id)
    typed = toons.canonical(strip_links(typed))
    name = next((n for n in known if n.lower() == typed.lower()), typed)
    if not name:
        return "The toon needs a name."
    if name.lower() == toons.ANY.lower():
        return f"**{toons.ANY}** is already used for spots where players choose their own toon."

    slots = slots or str(known.get(name, 1))
    if not slots.isdecimal() or not 1 <= int(slots) <= MAX_SLOTS:
        return f"Slots has to be a number from 1 to {MAX_SLOTS}."

    custom = [n for n in known if n not in toons.PLAYABLE]
    if name not in known and len(custom) >= toons.MAX_CUSTOM_TOONS:
        return f"There's only room for {toons.MAX_CUSTOM_TOONS} custom toons. Untick one first."

    if emoji.lower() == "none":
        storage.set_emoji_override(guild.id, name, "")
    elif emoji.lower() == "reset":
        storage.set_emoji_override(guild.id, name, None)
    elif emoji:
        found = emojis.find_guild_emoji(guild, emoji)
        if not found:
            return f"I couldn't find the emoji `{emoji}` in this server. Nothing was saved."
        storage.set_emoji_override(guild.id, name, found.name)

    storage.set_toon(guild.id, name, int(slots))
    return f"Saved **{name}** with {plural(int(slots), 'slot')}."


class CasualRolesForm(Form, title="Open Run Roles"):
    roles = discord.ui.TextInput(
        label="One role button per line", style=discord.TextStyle.paragraph, max_length=1500
    )

    def __init__(self, panel: SetupPanel):
        super().__init__()
        self.panel = panel
        self.roles.default = "\n".join(storage.get_casual_roles(panel.guild.id))

    async def on_submit(self, interaction: discord.Interaction):
        lines = (line.strip()[:80] for line in strip_links(self.roles.value).splitlines())
        roles = list(dict.fromkeys(filter(None, lines)))
        if not roles:
            self.panel.note = "Open runs need at least one role."
        elif len(roles) > MAX_CASUAL_ROLES:
            self.panel.note = f"Open runs can have up to {MAX_CASUAL_ROLES} roles."
        else:
            storage.set_casual_roles(interaction.guild.id, roles)
            self.panel.note = "Open run roles saved."
        await self.panel.show(interaction)


# Panels

class SetupPanel(Panel):
    expired_text = "Setup timed out. Run `/raid setup` again."

    def __init__(self, cog: RaidCog, guild: discord.Guild):
        super().__init__()
        self.cog = cog
        self.guild = guild
        self.note = ""

    def embed(self) -> discord.Embed:
        guild_id = self.guild.id
        offered = len(storage.get_roster(guild_id))
        hidden = len(storage.get_all_toons(guild_id)) - offered
        host_roles = self._host_roles()
        ping_role = self.cog.ping_role(self.guild)
        embed = discord.Embed(
            title="Run Bot Setup",
            description="Changes save right away and apply to the next run.",
            color=config.EMBED_COLOR,
        )
        here = self.last_interaction.app_permissions if self.last_interaction else None
        embed.add_field(
            name="Setup check",
            value=checks.setup_check(
                self.guild, here or self.guild.me.guild_permissions, ping_role
            ),
            inline=False,
        )
        embed.add_field(name="Toons", value=f"{offered} offered, {hidden} hidden")
        embed.add_field(
            name="Who can host",
            value="Anyone with Manage Server"
            + "".join(f", {r.mention}" for r in host_roles),
        )
        embed.add_field(name="Ping role", value=ping_role.mention if ping_role else "Not found")
        ptt_roles = self._ptt_roles()
        embed.add_field(
            name="Skips push-to-talk",
            value=", ".join(r.mention for r in ptt_roles[:MAX_ROLES]) or "Nobody",
        )
        embed.add_field(
            name="Open run roles",
            value=join_capped(storage.get_casual_roles(guild_id), ", "),
            inline=False,
        )
        if self.note:
            embed.add_field(name="Update", value=self.note, inline=False)
            self.note = ""
        return embed

    def _host_roles(self) -> list[discord.Role]:
        ids = storage.get_host_role_ids(self.guild.id)
        return [r for r in self.guild.roles if r.id in ids]

    def _ptt_roles(self) -> list[discord.Role]:
        return checks.ptt_roles(self.guild, config.SERIOUS_PTT_ROLES)

    def build(self) -> None:
        host_menu = discord.ui.RoleSelect(
            placeholder="Roles that can host and manage runs…",
            min_values=0,
            max_values=MAX_ROLES,
            default_values=self._host_roles()[:MAX_ROLES],
            row=0,
        )
        host_menu.callback = lambda i: self._set_host_roles(i, host_menu.values)
        self.add_item(host_menu)

        ping_role = self.cog.ping_role(self.guild)
        role_menu = discord.ui.RoleSelect(
            placeholder="Role to ping for new runs…",
            min_values=0,
            default_values=[ping_role] if ping_role else [],
            row=1,
        )
        role_menu.callback = lambda i: self._set_role(i, role_menu.values)
        self.add_item(role_menu)

        ptt_menu = discord.ui.RoleSelect(
            placeholder="Roles that skip push-to-talk…",
            min_values=0,
            max_values=MAX_ROLES,
            default_values=self._ptt_roles()[:MAX_ROLES],
            row=2,
        )
        ptt_menu.callback = lambda i: self._set_ptt_roles(i, ptt_menu.values)
        self.add_item(ptt_menu)

        self.button("Toons & Emojis", self._open_toons, style=discord.ButtonStyle.primary, row=3)
        self.button("Open Run Roles", self._open_roles, row=3)
        self.button("Fix Run Channels", self._fix_channels, row=3)
        self.button("Check Again", self.show, row=3)

    async def _set_host_roles(self, interaction: discord.Interaction, picked: list):
        roles = [r for r in picked if not r.is_default()]
        storage.set_host_role_ids(self.guild.id, [r.id for r in roles])
        interaction.client.dispatch("signup_host_roles_update", self.guild)
        self.note = "Host roles saved." if roles else "Only people with Manage Server can host now."
        if len(roles) < len(picked):
            self.note += " I left out @everyone, or the whole server could host."
        await self.show(interaction)

    async def _set_role(self, interaction: discord.Interaction, picked: list):
        if picked and picked[0].is_default():
            self.note = "Runs can't ping @everyone. Pick another role."
            await self.show(interaction)
            return
        storage.set_ping_role_id(self.guild.id, picked[0].id if picked else None)
        self.note = (
            "Ping role saved." if picked
            else f"Ping role reset to the default, **{config.PING_ROLE}**."
        )
        await self.show(interaction)

    async def _set_ptt_roles(self, interaction: discord.Interaction, picked: list):
        storage.set_ptt_role_ids(self.guild.id, [r.id for r in picked if not r.is_default()])
        self.note = "Push-to-talk roles saved. They apply to the next run."
        await self.show(interaction)

    async def _open_toons(self, interaction: discord.Interaction):
        self.stop()
        await ToonPanel(self.cog, self.guild).show(interaction)

    async def _open_roles(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CasualRolesForm(self))

    async def _fix_channels(self, interaction: discord.Interaction):
        await interaction.response.defer()
        restored, failed = await self.cog.voice.release_leftovers(self.guild)
        chats_restored, chats_failed = await self.cog.signup_chat.reconcile(self.guild)
        self.note = ""
        if restored:
            self.note = (
                f"Putting {plural(restored, 'voice channel')} back to normal. "
                "Discord can make a rename wait up to 10 minutes."
            )
        if failed:
            self.note += (
                f" Couldn't restore {plural(failed, 'voice channel')}."
            )
        if chats_restored:
            self.note += f" Restored posting in {plural(chats_restored, 'signup channel')}."
        if chats_failed:
            self.note += f" Couldn't restore posting in {plural(chats_failed, 'signup channel')}."
        if failed or chats_failed:
            self.note += " Check my **Manage Channels** and **Manage Roles**."
        self.note = self.note.strip() or "Every finished run's channels are back to normal."
        await self.show(interaction)


class ToonPanel(Panel):
    """Pick which toons hosts can choose from, and edit their slots and emojis."""

    expired_text = SetupPanel.expired_text

    def __init__(self, cog: RaidCog, guild: discord.Guild):
        super().__init__()
        self.cog = cog
        self.guild = guild
        self.note = ""

    def embed(self) -> discord.Embed:
        roster = storage.get_roster(self.guild.id)
        emoji_map = emojis.emoji_map(self.guild, roster)
        embed = discord.Embed(
            title="Toons & Emojis",
            description=(
                "Ticked toons can be picked in `/raid start`. Untick one to hide it.\n"
                "Unticking a custom toon deletes it."
            ),
            color=config.EMBED_COLOR,
        )
        for label, names in toons.group(roster):
            lines = [
                toon_label(n, emoji_map) + (f" ×{roster[n]}" if roster[n] > 1 else "")
                for n in names
            ]
            embed.add_field(
                name=f"{label} ({len(names)})", value=join_capped(lines, "  "), inline=False
            )
        if self.note:
            embed.add_field(name="Update", value=self.note, inline=False)
            self.note = ""
        return embed

    def build(self) -> None:
        all_toons = storage.get_all_toons(self.guild.id)
        roster = storage.get_roster(self.guild.id)
        emoji_map = emojis.emoji_map(self.guild, all_toons)
        for row, (label, names) in enumerate(toons.group(all_toons)):
            menu = discord.ui.Select(
                placeholder=f"{label} (none offered)",
                options=[
                    discord.SelectOption(
                        label=n,
                        emoji=emoji_map.get(n),
                        description=plural(roster[n], "slot") if n in roster else "Hidden",
                        default=n in roster,
                    )
                    for n in names
                ],
                min_values=0,
                max_values=len(names),
                row=row,
            )
            menu.callback = self._menu_callback(menu, names)
            self.add_item(menu)
        self.button(
            "Add or Edit a Toon", self._open_form, style=discord.ButtonStyle.primary, row=3
        )
        self.button("Back", self._back, row=3)

    def _menu_callback(self, menu: discord.ui.Select, names: list[str]):
        async def callback(interaction: discord.Interaction):
            storage.set_offered_toons(self.guild.id, names, menu.values)
            await self.show(interaction)
        return callback

    async def _open_form(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ToonForm(self))

    async def _back(self, interaction: discord.Interaction):
        self.stop()
        await SetupPanel(self.cog, self.guild).show(interaction)
