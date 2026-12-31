import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import cards
import emojis
import storage
import toons
from cogs.raid import RaidCog, _can_host, _can_set_up, _next_channel_name
from embeds import (
    build_cancelled_embed,
    build_completed_embed,
    build_manage_embed,
    build_run_embed,
    join_capped,
)
from runs import RunSetup
from text import find_roblox_link, strip_links
from views.cards import AddCardsView, CardsForm, CardsPanel
from views.manage import ManagePanel, RunPicker
from views.setup import SetupPanel, ToonPanel, save_toon
from views.signup import ToonPicker
from views.start import DetailsForm, StartPanel, parse_limit, parse_slots
from voice import VoiceChannels

GUILD = 1
VOICE = 99
LINK = "https://www.roblox.com/share?code=abc&type=Server"


# Fakes

def fake_member(member_id, nick=None):
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.nick = nick
    member.display_name = nick or f"User{member_id}"
    member.name = f"User{member_id}"
    member.global_name = None
    member.voice = None
    member.bot = False
    member.top_role = 1

    async def edit(*, nick):
        member.nick = nick

    member.edit.side_effect = edit
    return member


def fake_role(role_id, name):
    role = MagicMock(spec=discord.Role)
    role.id = role_id
    role.name = name
    role.mention = f"<@&{role_id}>"
    role.is_default.return_value = role_id == GUILD
    role.mentionable = False
    role.permissions = discord.Permissions.all()
    return role


def fake_voice(guild, channel_id, name):
    """A voice channel that remembers its name and permission overwrites."""
    vc = MagicMock(spec=discord.VoiceChannel)
    vc.id, vc.name, vc.guild = channel_id, name, guild
    vc.mention = f"<#{channel_id}>"
    vc.overwrites = {}
    vc.permissions_for.return_value = discord.Permissions.all()
    vc.overwrites_for.side_effect = lambda role: discord.PermissionOverwrite.from_pair(
        *vc.overwrites.get(role, discord.PermissionOverwrite()).pair()
    )

    async def set_permissions(role, *, overwrite):
        vc.overwrites.pop(role, None)
        if overwrite:
            vc.overwrites[role] = overwrite

    async def edit(*, name):
        vc.name = name

    vc.set_permissions.side_effect = set_permissions
    vc.edit.side_effect = edit
    return vc


def fake_guild(*members):
    guild = MagicMock(spec=discord.Guild)
    guild.id = GUILD
    guild.emojis = []
    guild.owner_id = 0
    guild.members = list(members)
    guild.me.guild_permissions = discord.Permissions.all()
    guild.me.top_role = 5
    guild.default_role = fake_role(GUILD, "@everyone")
    guild.roles = [guild.default_role]
    guild.chunked = True
    guild.get_role.side_effect = lambda i: next((r for r in guild.roles if r.id == i), None)
    guild.get_member.side_effect = {m.id: m for m in members}.get

    async def fetch_member(member_id):
        member = guild.get_member(member_id)
        if member is None:
            raise discord.NotFound(MagicMock(status=404), "Unknown member")
        return member

    guild.fetch_member.side_effect = fetch_member
    vc = fake_voice(guild, VOICE, "General")
    chat = MagicMock(spec=discord.TextChannel)
    chat.id, chat.guild = 7, guild
    chat.overwrites = {}
    chat.overwrites_for.side_effect = lambda target: discord.PermissionOverwrite.from_pair(
        *chat.overwrites.get(target, discord.PermissionOverwrite()).pair()
    )
    chat.permissions_for.side_effect = lambda member: discord.Permissions(
        view_channel=True, administrator=member == guild.me,
    )

    async def edit_chat(*, overwrites):
        chat.overwrites = overwrites

    chat.edit.side_effect = edit_chat
    guild.signup_channel = chat
    guild.fetch_channel.side_effect = {chat.id: chat, vc.id: vc}.__getitem__
    guild.voice_channels = [vc]
    guild.get_channel.side_effect = (
        lambda i: chat if i == chat.id else next((c for c in guild.voice_channels if c.id == i), None)
    )
    for m in members:
        m.guild = guild
    return guild


def fake_interaction(guild, user):
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.user = user
    interaction.channel_id = 7
    interaction.app_permissions = discord.Permissions.all()
    interaction.channel = guild.signup_channel
    interaction.channel.send = AsyncMock()
    post = MagicMock(id=555, jump_url="https://discord.com/channels/1/7/555")
    post.edit = AsyncMock()
    interaction.channel.get_partial_message.return_value = post
    interaction.response = MagicMock()
    for name in ("defer", "send_message", "edit_message", "send_modal"):
        setattr(interaction.response, name, AsyncMock())
    interaction.response.is_done.return_value = True
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock(return_value=SimpleNamespace(id=555))
    interaction.edit_original_response = AsyncMock()
    return interaction


def replies(interaction):
    return [c.args[0] for c in interaction.followup.send.await_args_list if c.args]


# Payload checks against Discord's documented limits

class BotTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "guild_config.json")
        patcher = patch.object(storage, "GUILD_CONFIG_FILE", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

        # Same length as the real thing, so the size checks are honest
        art = {
            p.stem: discord.PartialEmoji(name=p.stem, id=1234567890123456789)
            for p in emojis.EMOJI_DIR.glob("*.png")
        }
        patcher = patch.dict(emojis._app_emojis, art, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cog = RaidCog(MagicMock())

    def write_config(self, cfg):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({str(GUILD): cfg}, f)

    def check_embed(self, embed):
        self.assertLessEqual(len(embed), 6000)
        self.assertLessEqual(len(embed.description or ""), 4096)
        self.assertLessEqual(len(embed.fields), 25)
        for f in embed.fields:
            self.assertTrue(1 <= len(f.value) <= 1024, f.name)
            self.assertTrue(1 <= len(f.name) <= 256, f.name)

    def check_view(self, view):
        rows = view.to_components()
        self.assertLessEqual(len(rows), 5)
        ids = []
        for row in rows:
            self.assertLessEqual(len(row["components"]), 5)
            for c in row["components"]:
                ids.append(c["custom_id"])
                if "options" in c:
                    self.assertTrue(1 <= len(c["options"]) <= 25)
                    self.assertLessEqual(c["max_values"], len(c["options"]))
                    self.assertLessEqual(len(c["placeholder"]), 150)
                elif c["type"] == 2:
                    self.assertTrue(c.get("label") or c.get("emoji"))
        self.assertEqual(len(ids), len(set(ids)))

    def check_panel(self, panel):
        panel.clear_items()
        panel.build()
        self.check_embed(panel.embed())
        self.check_view(panel)

    async def start(self, setup, *members):
        host = fake_member(100)
        self.guild = fake_guild(host, *members)
        self.vc = self.guild.voice_channels[0]
        self.cog.voice = VoiceChannels()
        setup.voice_channel_id = VOICE
        self.post = fake_interaction(self.guild, host)
        self.assertIsNone(await self.cog.start_run(self.post, setup))
        await self.renames()
        return self.cog.runs[GUILD][-1]

    async def renames(self):
        await asyncio.gather(*self.cog.voice._tasks)


# Roster

class RosterTests(BotTestCase):
    def test_every_toon_has_art(self):
        files = {p.stem for p in emojis.EMOJI_DIR.glob("*.png")}
        self.assertEqual(files, {toons.emoji_name(t) for t in toons.PLAYABLE + toons.LETHAL})
        self.assertEqual(40, len(set(toons.PLAYABLE)))
        self.assertTrue(all(toons.art_path(t) for t in toons.PLAYABLE))

    def test_names_are_matched_loosely(self):
        self.assertEqual("Razzle & Dazzle", toons.canonical("razzle and dazzle"))
        self.assertEqual("Vee", toons.canonical(" vee "))
        self.assertEqual("Someone", toons.canonical("Someone"))

    def test_groups_fit_menus_even_with_many_old_custom_toons(self):
        names = toons.PLAYABLE + [f"Custom{i}" for i in range(23)]
        groups = toons.group(names)
        self.assertLessEqual(len(groups), 3)
        self.assertTrue(all(len(members) <= 25 for _, members in groups))
        self.assertCountEqual(names, [n for _, members in groups for n in members])


# Storage

class StorageTests(BotTestCase):
    def test_old_config_is_upgraded_and_gets_new_toons(self):
        self.write_config({
            "characters": {"Shelly": 2, "Vee": 1, "Mystery": 4},
            "character_emojis": {"Shelly": "ISB_shilli", "Vee": "my_vee"},
            "casual_roles": ["R"],
            "waitroom_channel_id": 5,
        })
        roster = storage.get_roster(GUILD)
        self.assertEqual(2, roster["Shelly"])
        self.assertEqual(4, roster["Mystery"])
        self.assertIn("Waxwell", roster)
        self.assertEqual(["Shelly", "Vee", "Mystery"], storage.get_default_team(GUILD))
        self.assertEqual({"Vee": "my_vee"}, storage.get_emoji_overrides(GUILD))
        self.assertEqual(["R"], storage.get_casual_roles(GUILD))

        storage.set_ping_role_id(GUILD, 6)
        self.assertEqual(roster, storage.get_roster(GUILD))

    def test_hiding_a_toon_keeps_it_but_custom_toons_are_deleted(self):
        storage.set_toon(GUILD, "Mystery", 2)
        storage.set_offered_toons(GUILD, ["Astro", "Vee", "Mystery"], ["Vee"])
        self.assertNotIn("Astro", storage.get_roster(GUILD))
        self.assertIn("Astro", storage.get_all_toons(GUILD))
        self.assertNotIn("Mystery", storage.get_all_toons(GUILD))

    def test_save_toon(self):
        guild = fake_guild()
        self.assertIn("Saved **Vee**", save_toon(guild, "vee", "3", ""))
        self.assertEqual(3, storage.get_roster(GUILD)["Vee"])
        save_toon(guild, "Vee", "", "none")
        self.assertEqual(3, storage.get_roster(GUILD)["Vee"])
        self.assertNotIn("Vee", emojis.emoji_map(guild, ["Vee"]))
        save_toon(guild, "Vee", "", "reset")
        self.assertIn("Vee", emojis.emoji_map(guild, ["Vee"]))
        self.assertIn("1 to 8", save_toon(guild, "Vee", "9", ""))
        self.assertIn("Nothing was saved", save_toon(guild, "New", "1", "missing"))
        self.assertNotIn("New", storage.get_all_toons(GUILD))

    def test_server_emoji_wins_over_built_in(self):
        guild = fake_guild()
        mine = MagicMock(spec=discord.Emoji)
        mine.name = "my_vee"
        guild.emojis = [mine]
        save_toon(guild, "Vee", "", "my_vee")
        self.assertIs(mine, emojis.emoji_map(guild, ["Vee"])["Vee"])

    def test_last_setup_is_remembered_without_link_or_ping(self):
        setup = RunSetup(team={"Vee": 2}, ping=True, roblox_link="x", rules="Be nice")
        self.assertTrue(setup.voice_activity_on)
        setup.toggle_voice_activity()
        setup.save(GUILD, 1)
        loaded = RunSetup.load(GUILD, 1)
        self.assertEqual(({"Vee": 2}, "Be nice"), (loaded.team, loaded.rules))
        self.assertEqual((False, ""), (loaded.ping, loaded.roblox_link))
        self.assertFalse(loaded.voice_activity_on)
        self.assertIn("Bassie", RunSetup.load(GUILD, 2).team)

    def test_damaged_settings_never_wipe_other_servers(self):
        storage.set_casual_roles(1, ["A"])
        storage.set_casual_roles(2, ["B"])
        storage.set_casual_roles(2, ["C"])
        with open(self.path, "w") as f:
            f.write("{broken")
        storage.set_casual_roles(3, ["D"])
        self.assertEqual(["A"], storage.get_casual_roles(1))
        self.assertEqual(["B"], storage.get_casual_roles(2))
        self.assertEqual(["D"], storage.get_casual_roles(3))

        for name in (self.path, self.path + ".bak"):
            with open(name, "w") as f:
                f.write("{broken")
        with self.assertRaises(RuntimeError):
            storage.set_casual_roles(1, ["E"])
        with open(self.path) as f:
            self.assertEqual("{broken", f.read())


# Parsing

class ParsingTests(unittest.TestCase):
    def test_slots(self):
        team = {"Shelly": 3, "Boxten": 1, "Razzle & Dazzle": 1}
        result, bad = parse_slots("shelly: 2\nBoxten x4\nRazzle & Dazzle 2\nVee: 1\nShelly: 99", team)
        self.assertEqual({"Shelly": 2, "Boxten": 4, "Razzle & Dazzle": 2}, result)
        self.assertEqual(["Vee: 1", "Shelly: 99"], bad)

    def test_limit(self):
        self.assertIsNone(parse_limit(" "))
        self.assertEqual(8, parse_limit("8"))
        for text in ("0", "-1", "abc"):
            with self.assertRaises(ValueError):
                parse_limit(text)

    def test_join_capped(self):
        text = join_capped(["x" * 50] * 50, ", ", 1024)
        self.assertLessEqual(len(text), 1024)
        self.assertRegex(text, r"…and \d+ more$")

    def test_channel_names(self):
        self.assertEqual("Lab (Open) Run", _next_channel_name("Lab (Open)", {"General"}))
        self.assertEqual("Lab Run 3", _next_channel_name("Lab", {"Lab Run", "Lab Run 2"}))

    def test_only_roblox_links_get_through(self):
        self.assertEqual(LINK, find_roblox_link(f"join me: {LINK} now"))
        self.assertEqual("https://roblox.com/games/1", find_roblox_link("roblox.com/games/1"))
        self.assertEqual("https://ro.blox.com/a?b=c", find_roblox_link("http://ro.blox.com/a?b=c"))
        for bad in (
            "", "Free Robux https://evil.example/login", "https://www.roblox.com.evil.example/x",
            "https://www.roblox.com@evil.example/x", "https://evilroblox.com/x",
            "https://evil.example/roblox.com/x", "https://roblox.com\\@evil.example",
            "https://login.evil.example/https://www.roblox.com/x",
        ):
            found = find_roblox_link(bad)
            self.assertTrue(found is None or found.startswith("https://www.roblox.com/"), bad)
            self.assertNotIn("evil", found or "")

    def test_links_are_removed_from_other_text(self):
        for text in ("[Staff](https://evil.example)", "x HTTP://evil.example", "discord.gg/abc"):
            self.assertNotRegex(strip_links(text).lower(), r"evil|discord\.gg")
        self.assertEqual("Be nice\nNo AFK", strip_links("Be nice\nNo AFK"))

    def test_cards(self):
        self.assertEqual(136, len(cards.EFFECTS))
        deck, extra = cards.parse("day off, TURBO\nboxten ward; Fast Feat, Recess, my new card")
        self.assertEqual(["Day Off", "Turbo", "Ward: Boxten", "Fast Feet"], deck)
        self.assertEqual(["Recess", "my new card"], extra)
        self.assertEqual((["Mystery"], []), cards.parse(" mystery , mystery https://evil.example".replace("mystery", "Mystery")))
        self.assertEqual(([], []), cards.parse(" , \n"))


# Panels stay inside Discord's limits

class PayloadTests(BotTestCase):
    async def test_start_panel(self):
        panel = StartPanel(self.cog, fake_guild(), fake_member(1))
        self.check_panel(panel)
        panel.setup.team = dict(panel.roster)
        panel.setup.rules = "r" * 800
        panel.setup.banned = "b" * 400
        self.check_panel(panel)
        panel.setup.team = {}
        self.check_panel(panel)
        for raid_type in ("casual", "lab", "lab_casual", "serious"):
            panel.setup.raid_type = raid_type
            self.check_panel(panel)
        panel.setup.team = dict(panel.roster)
        panel.picking_toons = True
        self.check_panel(panel)
        panel.setup.any_spots = 8
        self.check_panel(panel)
        self.assertIn("Duplicates: On", [getattr(c, "label", None) for c in panel.children])
        panel.picking_toons = False
        self.check_panel(panel)

    async def test_start_panel_pick_keeps_other_menus_and_slots(self):
        panel = StartPanel(self.cog, fake_guild(), fake_member(1))
        panel.setup.team = {"Shelly": 2, "Cosmo": 1}
        panel.pick(toons.MAIN, ["Shelly", "Astro"])
        self.assertEqual({"Astro": 1, "Shelly": 2, "Cosmo": 1}, panel.setup.team)

    async def test_setup_panels(self):
        guild = fake_guild()
        self.check_panel(SetupPanel(self.cog, guild))
        self.check_panel(ToonPanel(self.cog, guild))
        for i in range(toons.MAX_CUSTOM_TOONS):
            save_toon(guild, f"A long custom toon name {i}", "8", "")
        self.assertIn("only room", save_toon(guild, "One more", "1", ""))
        self.check_panel(ToonPanel(self.cog, guild))
        storage.set_offered_toons(GUILD, toons.MAIN, [])
        self.check_panel(ToonPanel(self.cog, guild))

    async def test_run_posts(self):
        rules = {"rules": "\n".join(["rule"] * 160), "banned": "\n".join(["b"] * 200)}
        setups = [
            RunSetup(team={n: 8 for n in toons.PLAYABLE[:20]}, **rules),
            RunSetup(team={n: 8 for n in toons.PLAYABLE}, **rules),
            RunSetup(raid_type="casual"),
            RunSetup(raid_type="lab_casual", **rules),
            RunSetup(raid_type="lab", team={n: 8 for n in toons.PLAYABLE[:20]}, **rules),
            RunSetup(raid_type="lab", team={n: 8 for n in toons.PLAYABLE}, **rules),
            RunSetup(raid_type="lab", team={n: 8 for n in toons.PLAYABLE[:19]}, any_spots=8, **rules),
            RunSetup(raid_type="lab", team={n: 8 for n in toons.PLAYABLE}, any_spots=8, **rules),
            RunSetup(any_spots=8, **rules),
        ]
        longest = sorted(cards.EFFECTS, key=len)[-4:]
        for setup in setups:
            setup.roblox_link = LINK
            setup.host_name = "Gin"
            run = await self.start(setup)
            embed = build_run_embed(run)
            self.assertIn(f"Host: <@{run.host_id}>", embed.description)
            self.assertIn(f"VC: {run.vc.mention}\n**Rules**", embed.description)
            self.check_embed(embed)
            self.check_view(run.view)
            member_id = 10**18
            for slot in run.players:
                for _ in range(8):
                    run.add(slot, fake_member(member_id), "Razzle & Dazzle")
                    run.cards[member_id] = longest if member_id % 2 else []
                    member_id += 1
            run.waitlist = list(range(10**18, 10**18 + 100))
            run.view.refresh()
            for embed in (
                build_run_embed(run), build_manage_embed(run),
                build_completed_embed(run, "", ""),
            ):
                self.check_embed(embed)
            self.check_view(run.view)
            self.check_panel(ManagePanel(self.cog, run))
            self.check_panel(RunPicker(self.cog, [run] * 30, self.guild))

    async def test_25_casual_roles_use_a_menu(self):
        storage.set_casual_roles(GUILD, [f"Role {i}" for i in range(25)])
        run = await self.start(RunSetup(raid_type="casual"))
        self.check_view(run.view)
        self.check_embed(build_run_embed(run))


# Run lifecycle

class LifecycleTests(BotTestCase):
    async def test_signup_chat_stays_locked_until_the_last_run_releases_it(self):
        host, mod, player = (fake_member(i) for i in (41, 42, 43))
        guild = fake_guild(host, mod, player)
        channel = guild.signup_channel
        host_role, player_role = fake_role(51, "Host"), fake_role(52, "Player")
        host.roles = [host_role]
        guild.roles.extend([host_role, player_role])
        storage.set_host_role_ids(GUILD, [host_role.id])
        channel.permissions_for.side_effect = lambda member: discord.Permissions(
            view_channel=True, manage_messages=member == mod, administrator=member == guild.me,
        )
        overwrite = discord.PermissionOverwrite
        original = {
            player_role: overwrite(send_messages=True, view_channel=True),
            player: overwrite(send_messages=True),
        }
        channel.overwrites = dict(original)
        self.assertIsNone(await self.cog.start_run(
            fake_interaction(guild, host), RunSetup(team={"Vee": 1}, voice_channel_id=VOICE),
        ))
        self.assertFalse(channel.overwrites[guild.default_role].send_messages)
        self.assertTrue(channel.overwrites[host].send_messages)
        self.assertTrue(channel.overwrites[mod].send_messages)
        self.assertFalse(channel.overwrites[player_role].send_messages)
        self.assertTrue(channel.overwrites[player_role].view_channel)
        self.assertFalse(channel.overwrites[player].send_messages)

        self.assertTrue(await self.cog.signup_chat.claim(guild, channel.id))
        await self.cog.finish_run(guild, self.cog.runs[GUILD][0], build_cancelled_embed())
        self.assertFalse(channel.overwrites[guild.default_role].send_messages)
        self.assertTrue(await self.cog.signup_chat.release(guild, channel.id))
        self.assertEqual(original, channel.overwrites)
        self.assertEqual({}, storage.get_signup_chat_locks(GUILD))
        await self.renames()

    async def test_signup_chat_updates_moderator_access_and_recovers_after_restart(self):
        mod = fake_member(42)
        guild = fake_guild(mod)
        channel = guild.signup_channel
        channel.permissions_for.side_effect = lambda member: discord.Permissions(
            view_channel=True, manage_messages=member == mod, administrator=member == guild.me,
        )
        self.assertTrue(await self.cog.signup_chat.claim(guild, channel.id))
        self.assertTrue(channel.overwrites[mod].send_messages)
        channel.permissions_for.side_effect = lambda member: discord.Permissions(view_channel=True)
        await self.cog.signup_chat.reconcile(guild, active_only=True)
        self.assertNotIn(mod, channel.overwrites)

        await RaidCog(MagicMock(guilds=[guild])).on_ready()
        self.assertEqual({}, channel.overwrites)
        self.assertEqual({}, storage.get_signup_chat_locks(GUILD))

    async def test_signup_post_shows_roblox_link_only_to_current_players(self):
        player, visitor = fake_member(1), fake_member(2)
        run = await self.start(
            RunSetup(team={"Vee": 1}, roblox_link=LINK, auto_close=True), player, visitor,
        )
        await self.cog.signup(fake_interaction(self.guild, player), run, "Vee")
        button = next(item for item in run.view.children if item.custom_id == "raid_roblox")
        self.assertIsNone(button.url)
        self.assertFalse(button.disabled)

        joined = fake_interaction(self.guild, player)
        await button.callback(joined)
        reply = joined.response.send_message.await_args.kwargs
        self.assertTrue(reply["ephemeral"])
        self.assertEqual(LINK, reply["view"].children[0].url)

        await self.cog.leave(fake_interaction(self.guild, player), run)
        for member in (visitor, player):
            interaction = fake_interaction(self.guild, member)
            await button.callback(interaction)
            reply = interaction.response.send_message.await_args
            self.assertIn("Sign up first", reply.args[0])
            self.assertTrue(reply.kwargs["ephemeral"])
            self.assertNotIn("view", reply.kwargs)

    async def test_signup_switch_leave(self):
        a = fake_member(1, nick="Ann")
        run = await self.start(RunSetup(team={"Vee": 1, "Shelly": 2}, roblox_link="link"), a)
        i = fake_interaction(self.guild, a)

        await self.cog.signup(i, run, "Vee")
        a.edit.assert_awaited_with(nick="[Vee] Ann")
        a.send.assert_awaited_once()

        a.nick = a.display_name = "[Vee] Ann"
        await self.cog.signup(i, run, "Shelly")
        a.edit.assert_awaited_with(nick="[Shelly] Ann")
        self.assertEqual({"Vee": [], "Shelly": [1]}, run.players)
        a.send.assert_awaited_once()

        await self.cog.leave(i, run)
        a.edit.assert_awaited_with(nick="Ann")
        self.assertEqual(0, run.filled)
        self.assertIn("left", replies(i)[-1])

    async def test_waitlist_and_notification(self):
        a, b = fake_member(1), fake_member(2)
        run = await self.start(RunSetup(team={"Vee": 1}, roblox_link="link"), a, b)
        ia, ib = fake_interaction(self.guild, a), fake_interaction(self.guild, b)

        await self.cog.join_waitlist(ib, run)
        self.assertIn("spot open", replies(ib)[-1])
        await self.cog.signup(ia, run, "Vee")
        self.assertEqual("Run Full — Ready to go!", run.title)
        await self.cog.signup(ib, run, "Vee")
        self.assertIn("full", replies(ib)[-1])
        await self.cog.join_waitlist(ib, run)
        self.assertEqual([2], run.waitlist)

        await self.cog.set_closed(self.guild, run, True)
        await self.cog.remove_player(self.guild, run, 1)
        b.send.assert_not_awaited()
        await self.cog.set_closed(self.guild, run, False)
        b.send.assert_awaited_once()

        # Leaving and rejoining over and over can't spam the person waiting
        for _ in range(5):
            await self.cog.signup(ia, run, "Vee")
            await self.cog.leave(ia, run)
        b.send.assert_awaited_once()
        run.told[2] -= 10 * 60
        await self.cog.signup(ia, run, "Vee")
        await self.cog.leave(ia, run)
        self.assertEqual(2, b.send.await_count)

        await self.cog.signup(ib, run, "Vee")
        self.assertEqual([], run.waitlist)

    async def test_capped_run_blocks_new_players_but_allows_switching(self):
        a, b, c = (fake_member(i) for i in (1, 2, 3))
        run = await self.start(RunSetup(raid_type="casual", max_players=2), a, b, c)
        for m in (a, b, c):
            await self.cog.signup(fake_interaction(self.guild, m), run, "Support")
        self.assertEqual([1, 2], run.players["Support"])
        await self.cog.signup(fake_interaction(self.guild, a), run, "Extractor")
        self.assertEqual([1], run.players["Extractor"])

    async def test_auto_close(self):
        a = fake_member(1)
        run = await self.start(RunSetup(team={"Vee": 1}, auto_close=True, roblox_link="l"), a)
        i = fake_interaction(self.guild, a)
        await self.cog.signup(i, run, "Vee")
        self.assertTrue(run.closed)
        i.channel.send.assert_awaited_once()

    async def test_dms_off_falls_back_to_private_reply(self):
        a = fake_member(1)
        a.send.side_effect = discord.Forbidden(MagicMock(status=403), {"code": 50007})
        run = await self.start(RunSetup(team={"Vee": 1}, roblox_link="link"), a)
        i = fake_interaction(self.guild, a)
        await self.cog.signup(i, run, "Vee")
        self.assertIn("couldn't DM you", replies(i)[-1])
        card = i.followup.send.await_args.kwargs
        self.assertTrue(card["ephemeral"])
        self.assertNotIn("file", card)
        self.assertIsNone(card["embed"].image.url)
        self.assertEqual("Note: Join on Roblox opens the Roblox link.", card["embed"].footer.text)

    async def test_signup_shows_private_link_before_rate_limited_dm(self):
        a = fake_member(1)
        run = await self.start(
            RunSetup(raid_type="lab", team={"Vee": 1}, roblox_link=LINK), a,
        )
        i = fake_interaction(self.guild, a)

        async def rate_limited(**kwargs):
            reply = i.followup.send.await_args.kwargs
            self.assertTrue(reply["ephemeral"])
            buttons = {button.label: button.url for button in reply["view"].children}
            self.assertEqual(LINK, buttons["Join on Roblox"])
            self.assertIn("Pick Cards", buttons)
            raise discord.HTTPException(MagicMock(status=429), {"code": 0})

        a.send.side_effect = rate_limited
        with self.assertLogs("cogs.raid", level="WARNING") as logs:
            await self.cog.signup(i, run, "Vee")

        self.assertIn("HTTP 429", logs.output[0])
        self.assertIn("couldn't DM you", replies(i)[-1])
        self.assertTrue(i.followup.send.await_args.kwargs["ephemeral"])

    async def test_join_card(self):
        a = fake_member(1)
        setup = RunSetup(
            raid_type="lab", team={"Razzle & Dazzle": 1}, roblox_link=LINK, floor="25",
            rules="r\n" * 400, banned="b\n" * 200, host_name="Ann",
        )
        setup.toggle_voice_activity()
        run = await self.start(setup, a)
        await self.cog.signup(fake_interaction(self.guild, a), run, "Razzle & Dazzle")
        card = a.send.await_args.kwargs
        self.check_embed(card["embed"])
        self.assertEqual("You're in the Lab Run!", card["embed"].title)
        description = card["embed"].description
        icon = run.emojis["Razzle & Dazzle"]
        self.assertEqual([
            f"Toon: {icon} Razzle & Dazzle", "Host: Ann  •  NA", f"VC: {run.vc.mention}",
            "Goal: Floor 25", "Push to Talk", "**Rules**",
        ], description.splitlines()[:6])
        self.assertIn("\n**Banned**\n> - b", description)
        self.assertNotIn("\n\n", description)
        self.assertIsNone(card["embed"].image.url)
        self.assertIsNone(card["embed"].thumbnail.url)
        self.assertNotIn("file", card)
        self.assertEqual("Note: Join on Roblox opens the Roblox link.", card["embed"].footer.text)
        self.assertEqual([LINK, run.message.jump_url], [b.url for b in card["view"].children])

        # An open run shows the role without an icon.
        self.cog.runs.clear()
        run = await self.start(RunSetup(raid_type="casual", roblox_link=LINK), a)
        await self.cog.signup(fake_interaction(self.guild, a), run, "Support")
        card = a.send.await_args.kwargs
        self.assertNotIn("file", card)
        self.assertIn("Role: Support", card["embed"].description)
        self.assertNotIn("Push to Talk", card["embed"].description)
        run.setup.roblox_link = ""
        self.assertIsNone(self.cog._join_card(self.guild, run, "Support")["embed"].footer.text)
        self.guild.get_member(100).display_name = "https://evil.example"
        self.assertNotIn("evil", self.cog._join_card(self.guild, run, "Support")["embed"].description)

    async def test_finish_restores_everything_once(self):
        a = fake_member(1, nick="Ann")
        run = await self.start(RunSetup(team={"Vee": 1}, roblox_link="l"), a)
        i = fake_interaction(self.guild, a)
        await self.cog.signup(i, run, "Vee")
        self.assertTrue(await self.cog.finish_run(self.guild, run, build_cancelled_embed()))
        self.assertFalse(await self.cog.finish_run(self.guild, run, build_cancelled_embed()))
        a.edit.assert_awaited_with(nick="Ann")
        await self.renames()
        self.assertEqual("General", self.vc.name)
        self.vc.delete.assert_not_called()
        self.assertEqual([], self.cog.runs[GUILD])
        edits = run.message.edit.await_count
        await self.cog.refresh_post(run)
        self.assertEqual(edits, run.message.edit.await_count)

    async def test_restart_retries_failed_nickname_restore(self):
        a = fake_member(1, nick="Ann")
        run = await self.start(RunSetup(team={"Flyte": 1}), a)
        await self.cog.signup(fake_interaction(self.guild, a), run, "Flyte")
        self.assertEqual("[Flyte] Ann", a.nick)
        edit = a.edit.side_effect
        a.edit.side_effect = discord.Forbidden(MagicMock(status=403), {"code": 50013})
        with self.assertLogs("cogs.raid", level="WARNING"):
            await self.cog.finish_run(self.guild, run, build_cancelled_embed())
        self.assertEqual("Ann", storage.get_run_nicknames(GUILD)["1"]["original"])

        a.edit.side_effect = edit
        self.cog.bot.guilds = [self.guild]
        await RaidCog(self.cog.bot).on_ready()
        self.assertEqual("Ann", a.nick)
        self.assertEqual({}, storage.get_run_nicknames(GUILD))

    async def test_finish_waits_for_signup_nickname_edit(self):
        a = fake_member(1)
        run = await self.start(RunSetup(team={"Flyte": 1}), a)
        editing = asyncio.Event()
        resume = asyncio.Event()
        edit = a.edit.side_effect

        async def slow_edit(*, nick):
            if nick:
                editing.set()
                await resume.wait()
            await edit(nick=nick)

        a.edit.side_effect = slow_edit
        signup = asyncio.create_task(self.cog.signup(fake_interaction(self.guild, a), run, "Flyte"))
        await asyncio.wait_for(editing.wait(), timeout=2)
        finish = asyncio.create_task(self.cog.finish_run(self.guild, run, build_cancelled_embed()))
        await asyncio.sleep(0)
        resume.set()
        await asyncio.gather(signup, finish)
        self.assertIsNone(a.nick)
        self.assertEqual({}, storage.get_run_nicknames(GUILD))

    async def test_finish_preserves_a_nickname_changed_after_signup(self):
        a = fake_member(1, nick="Ann")
        run = await self.start(RunSetup(team={"Flyte": 1}), a)
        await self.cog.signup(fake_interaction(self.guild, a), run, "Flyte")
        a.nick = "New nickname"
        await self.cog.finish_run(self.guild, run, build_cancelled_embed())
        self.assertEqual("New nickname", a.nick)
        a.edit.assert_awaited_once()
        self.assertEqual({}, storage.get_run_nicknames(GUILD))

    async def test_kick_works_after_member_left_server(self):
        a = fake_member(1)
        run = await self.start(RunSetup(team={"Vee": 1}, roblox_link="l"), a)
        await self.cog.signup(fake_interaction(self.guild, a), run, "Vee")
        self.guild.get_member.side_effect = lambda _: None
        self.assertTrue(await self.cog.remove_player(self.guild, run, 1))
        self.assertEqual(0, run.filled)

    async def test_lab_cards(self):
        a, b = fake_member(1), fake_member(2)
        run = await self.start(RunSetup(raid_type="lab", team={"Bassie": 1, "Vee": 1}, any_spots=1), a, b)
        ia, ib = fake_interaction(self.guild, a), fake_interaction(self.guild, b)
        self.assertEqual("Lab Run", self.vc.name)

        await self.cog.open_cards(ia, run)
        self.assertIn("Sign up first", ia.response.send_message.await_args.args[0])
        await self.cog.signup(ia, run, "Bassie")
        self.assertIsInstance(ia.followup.send.await_args.kwargs["view"], AddCardsView)
        await self.cog.signup(ib, run, "Vee")

        await self.cog.open_cards(ia, run)
        self.assertIsInstance(ia.response.send_message.await_args.kwargs["view"], CardsPanel)
        form = CardsForm(CardsPanel(self.cog, run, 1))
        form.typed._value = "day of, zzz"
        await form.on_submit(ia)
        self.assertEqual({1: ["Day Off", "zzz"]}, run.cards)
        self.assertEqual(f"{run.emojis['Bassie']} <@1>: Day Off, zzz", build_run_embed(run).fields[0].value)
        summary = build_manage_embed(run).description
        self.assertIn("**Day Off**: One fewer Twisted", summary)
        self.assertIn("No cards added: <@2>", summary)

        await self.cog.signup(ia, run, toons.ANY, "Astro")
        self.assertEqual(f"{run.emojis['Astro']} <@1>: Day Off, zzz", build_run_embed(run).fields[0].value)

        await self.cog.leave(ia, run)
        self.assertEqual({}, run.cards)

    async def test_card_panel(self):
        a = fake_member(1)
        run = await self.start(RunSetup(raid_type="lab", team={"Vee": 1}), a)
        i = fake_interaction(self.guild, a)
        await self.cog.signup(i, run, "Vee")
        panel = CardsPanel(self.cog, run, 1)
        self.check_panel(panel)
        for deck in ([], ["Day Off"], ["Day Off", "Turbo", "Ward: Vee", "Bored"], ["q", "boxten"]):
            panel.set_deck(deck)
            for group in (None, *cards.GROUPS):
                panel.group = group
                self.check_panel(panel)

        self.assertEqual("Turbo", cards.search("turb")[0])
        self.assertIn("Fast Feet", cards.search("feet"))

        # Picking from a menu keeps cards from the other menus
        panel.set_deck(["Turbo", "Day Off"])
        panel.group = "Rare"
        panel.clear_items()
        panel.build()
        menu = next(c for c in panel.children if getattr(c, "options", None))
        self.assertEqual(3, menu.max_values)
        menu._values = ["Cardio", "Blind Spot"]
        with patch.object(type(menu), "values", ["Cardio", "Blind Spot"]):
            await menu.callback(i)
        self.assertEqual(["Turbo", "Cardio", "Blind Spot"], run.cards[1])

        # Unknown cards get suggestions
        panel.read("boxten, my own card, turbo, recess, bored")
        self.assertEqual(["boxten", "my own card", "Turbo", "Recess"], run.cards[1])
        self.assertIn("Bored", panel.note)
        name, close = panel._unknown()
        self.assertEqual(("boxten", "Ward: Boxten"), (name, close[0]))
        await panel._swap(name, close[0])(i)
        self.assertEqual("Ward: Boxten", run.cards[1][0])
        if panel._unknown():
            await panel._skip("my own card")(i)
        self.assertIsNone(panel._unknown())

        # The buttons stop working once the player leaves
        await self.cog.leave(i, run)
        self.assertFalse(await panel.interaction_check(i))

    async def test_voice_channel_problems(self):
        host = fake_member(100)
        guild = fake_guild(host)
        vc = guild.voice_channels[0]
        i = fake_interaction(guild, host)
        setup = RunSetup(team={"Vee": 1})
        self.assertIn("Pick a voice channel", await self.cog.start_run(i, setup))
        setup.voice_channel_id = VOICE
        none, everything = discord.Permissions.none(), discord.Permissions.all()
        vc.permissions_for.side_effect = lambda who: none if who is host else everything
        self.assertIn("join yourself", await self.cog.start_run(i, setup))
        vc.permissions_for.side_effect = lambda who: everything if who is host else none
        self.assertIn("Manage Channels", await self.cog.start_run(i, setup))
        vc.permissions_for.side_effect = None
        self.assertIsNone(await self.cog.start_run(i, setup))
        self.assertIn("another run", await self.cog.start_run(i, setup))

    async def test_failed_post_puts_the_channel_back(self):
        host = fake_member(100)
        guild = fake_guild(host)
        i = fake_interaction(guild, host)
        i.followup.send.side_effect = discord.Forbidden(MagicMock(status=403), "no")
        with self.assertRaises(discord.Forbidden):
            await self.cog.start_run(i, RunSetup(team={"Vee": 1}, voice_channel_id=VOICE))
        await self.renames()
        self.assertEqual("General", guild.voice_channels[0].name)
        self.assertEqual(set(), self.cog.voice.in_use)
        self.assertEqual({}, guild.signup_channel.overwrites)
        self.assertEqual({}, storage.get_signup_chat_locks(GUILD))

    async def test_voice_activity_keeps_a_private_channel_private(self):
        host = fake_member(100)
        guild = fake_guild(host)
        vc = guild.voice_channels[0]
        everyone, mod, vip = guild.default_role, fake_role(5, "Mod"), fake_role(6, "VIP")
        guild.roles += [mod, vip]
        Overwrite = discord.PermissionOverwrite
        before = {
            everyone: Overwrite(view_channel=False),
            vip: Overwrite(view_channel=True, use_voice_activation=True),
            host: Overwrite(speak=True, use_voice_activation=False),
        }
        vc.overwrites = dict(before)
        setup = RunSetup(team={"Vee": 1}, voice_channel_id=VOICE, floor="25")
        setup.toggle_voice_activity()
        await self.cog.start_run(fake_interaction(guild, host), setup)
        run = self.cog.runs[GUILD][0]
        self.assertEqual(Overwrite(view_channel=False, use_voice_activation=False), vc.overwrites[everyone])
        self.assertEqual(Overwrite(view_channel=True), vc.overwrites[vip])
        self.assertTrue(vc.overwrites[mod].use_voice_activation)
        self.assertEqual(Overwrite(speak=True, use_voice_activation=True), vc.overwrites[host])
        description = build_run_embed(run).description
        self.assertNotIn("Floor 25", description.splitlines()[0])
        self.assertIn(f"VC: {vc.mention}\nGoal: Floor 25\nPush to Talk\n**Rules**", description)

        self.assertEqual("", await self.cog.toggle_voice_activity(run))
        self.assertEqual(before, vc.overwrites)
        self.assertIn(f"VC: {vc.mention}\nGoal: Floor 25\n**Rules**", build_run_embed(run).description)
        await self.cog.toggle_voice_activity(run)
        await self.cog.finish_run(guild, run, build_cancelled_embed())
        await self.renames()
        self.assertEqual(before, vc.overwrites)
        self.assertEqual({}, storage.get_all_borrowed(GUILD))

    async def test_voice_activity_on_unblocks_a_push_to_talk_channel(self):
        host = fake_member(100)
        guild = fake_guild(host)
        vc = guild.voice_channels[0]
        vc.overwrites = {guild.default_role: discord.PermissionOverwrite(use_voice_activation=False)}
        setup = RunSetup(raid_type="casual", voice_channel_id=VOICE)
        await self.cog.start_run(fake_interaction(guild, host), setup)
        self.assertTrue(vc.overwrites[guild.default_role].use_voice_activation)
        await self.cog.finish_run(guild, self.cog.runs[GUILD][0], build_cancelled_embed())
        self.assertFalse(vc.overwrites[guild.default_role].use_voice_activation)

    async def test_restart_puts_channels_back_and_upgrades_host_roles(self):
        self.write_config({"waitroom_channel_id": 5})
        await self.start(RunSetup(team={"Vee": 1}))
        self.assertEqual("Gardenview Run", self.vc.name)
        self.guild.roles += [fake_role(5, "Host"), fake_role(6, "Other")]
        self.cog = RaidCog(MagicMock(guilds=[self.guild]))
        await self.cog.on_ready()
        await self.renames()
        self.assertEqual("General", self.vc.name)
        self.assertEqual({}, self.vc.overwrites)
        self.assertEqual({}, storage.get_all_borrowed(GUILD))
        self.assertEqual([5], storage.get_host_role_ids(GUILD))

    async def test_back_to_back_runs_keep_the_real_name(self):
        run = await self.start(RunSetup(team={"Vee": 1}))
        # The rename back is still waiting on Discord when the next run starts
        waiting = asyncio.Event()
        edit = self.vc.edit.side_effect

        async def slow_edit(*, name):
            await waiting.wait()
            await edit(name=name)

        self.vc.edit.side_effect = slow_edit
        await self.cog.finish_run(self.guild, run, build_cancelled_embed())
        await asyncio.sleep(0)
        await self.cog.start_run(self.post, RunSetup(raid_type="lab", team={"Vee": 1}, voice_channel_id=VOICE))
        waiting.set()
        await self.renames()
        self.assertEqual("Lab Run", self.vc.name)
        await self.cog.finish_run(self.guild, self.cog.runs[GUILD][0], build_cancelled_embed())
        await self.renames()
        self.assertEqual("General", self.vc.name)
        self.assertEqual({}, self.vc.overwrites)

    async def test_run_ping_reaches_only_the_run_role(self):
        host = fake_member(100)
        guild = fake_guild(host)
        guild.roles.append(fake_role(7, "Dandy's World"))
        i = fake_interaction(guild, host)
        await self.cog.start_run(i, RunSetup(team={"Vee": 1}, ping=True, voice_channel_id=VOICE))
        allowed = i.followup.send.await_args.kwargs["allowed_mentions"].to_dict()
        self.assertEqual([7], allowed["roles"])
        self.assertEqual([], allowed["parse"])

        panel = SetupPanel(self.cog, guild)
        await panel._set_role(i, [guild.default_role])
        self.assertIsNone(storage.get_ping_role_id(GUILD))
        await panel._set_host_roles(i, [guild.default_role, guild.roles[1]])
        self.assertEqual([7], storage.get_host_role_ids(GUILD))

    async def test_opening_ping_disables_ping_for_players_for_fifteen_minutes(self):
        host = fake_member(100)
        host.guild_permissions = discord.Permissions(manage_guild=True)
        guild = fake_guild(host)
        role = fake_role(7, "Dandy's World")
        role.mentionable = True
        guild.roles.append(role)
        i = fake_interaction(guild, host)
        with patch("cogs.raid.time.time", return_value=10_000):
            await self.cog.start_run(i, RunSetup(team={"Vee": 1}, ping=True, voice_channel_id=VOICE))
        run = self.cog.runs[GUILD][0]
        panel = ManagePanel(self.cog, run)
        for now, disabled in ((10_000, True), (10_899, True), (10_900, False)):
            with patch("cogs.raid.time.time", return_value=now):
                await panel.open(i)
            button = next(item for item in panel.children if item.label == "Ping for Players")
            self.assertEqual(disabled, button.disabled)
        i.channel.send.assert_not_awaited()

    async def test_skipped_opening_ping_allows_one_immediate_request(self):
        run = await self.start(RunSetup(team={"Vee": 1}))
        host = self.post.user
        host.guild_permissions = discord.Permissions(manage_guild=True)
        role = fake_role(7, "Dandy's World")
        role.mentionable = True
        self.guild.roles.append(role)
        panel = ManagePanel(self.cog, run)
        await panel.open(self.post)
        button = next(item for item in panel.children if item.label == "Ping for Players")
        self.assertFalse(button.disabled)

        with patch("cogs.raid.time.time", return_value=10_000):
            await asyncio.gather(button.callback(self.post), button.callback(self.post))
        self.post.channel.send.assert_awaited_once()
        mention = self.post.channel.send.await_args.kwargs["allowed_mentions"].to_dict()
        self.assertEqual([7], mention["roles"])
        self.assertEqual([], mention["parse"])
        self.assertIn(run.message.jump_url, self.post.channel.send.await_args.args[0])
        with patch("cogs.raid.time.time", return_value=10_899):
            fresh_cog = RaidCog(self.cog.bot)
            self.assertIn("recently", await fresh_cog.ping_for_players(self.post, run))
        other_host = fake_member(101)
        other_host.guild_permissions = discord.Permissions(manage_guild=True)
        self.assertIn("Only this run's host", await self.cog.ping_for_players(
            fake_interaction(self.guild, other_host), run,
        ))
        run.closed = True
        self.assertIn("signups are open", await self.cog.ping_for_players(self.post, run))

    async def test_posting_is_stopped_when_it_would_fail_silently(self):
        host = fake_member(100)
        guild = fake_guild(host)
        i = fake_interaction(guild, host)
        setup = RunSetup(team={"Vee": 1}, voice_channel_id=VOICE, roblox_link=LINK)
        i.app_permissions = discord.Permissions(send_messages=True)
        self.assertIn("**View Channel**, **Embed Links**", await self.cog.start_run(i, setup))
        self.assertEqual("General", guild.voice_channels[0].name)

        i.app_permissions = discord.Permissions(view_channel=True, embed_links=True)
        setup.ping = True
        self.assertIn("no role to ping", await self.cog.start_run(i, setup))
        role = fake_role(7, "Dandy's World")
        guild.roles.append(role)
        panel = StartPanel(self.cog, guild, host)
        panel.setup = setup
        await panel._post(i)
        self.assertIn("Mention Everyone", i.edit_original_response.await_args.kwargs["embed"].fields[-1].value)
        self.assertNotIn(GUILD, self.cog.runs)
        role.mentionable = True
        self.assertIn("Manage Roles", await self.cog.start_run(i, setup))
        i.app_permissions.manage_roles = True
        i.app_permissions.manage_channels = True
        self.assertIsNone(await self.cog.start_run(i, setup))

    async def test_setup_check(self):
        a = fake_member(1)
        guild = fake_guild(a)
        i = fake_interaction(guild, a)
        panel = SetupPanel(self.cog, guild)
        await panel.show(i)

        def check():
            return i.edit_original_response.await_args.kwargs["embed"].fields[0].value

        self.assertEqual(3, check().count("✅"))
        self.assertIn("optional", check())
        guild.me.guild_permissions = discord.Permissions(manage_nicknames=True)
        guild.me.top_role = 1
        i.app_permissions = discord.Permissions.none()
        guild.roles.append(fake_role(7, "Dandy's World"))
        await panel.show(i)
        self.assertEqual(4, check().count("❌"))
        self.assertIn("too low to rename 1 member.", check())
        self.check_panel(panel)
        guild.me.guild_permissions = i.app_permissions = discord.Permissions(administrator=True)
        guild.me.top_role = 5
        await panel.show(i)
        self.assertEqual(4, check().count("✅"))

    async def test_picking_who_skips_push_to_talk(self):
        host = fake_member(100)
        guild = fake_guild(host)
        mod, helper = fake_role(5, "Mod"), fake_role(6, "Helper")
        guild.roles += [mod, helper]
        panel = SetupPanel(self.cog, guild)
        self.assertEqual([mod], panel._ptt_roles())
        await panel._set_ptt_roles(fake_interaction(guild, host), [helper])
        setup = RunSetup(team={"Vee": 1}, voice_channel_id=VOICE)
        setup.toggle_voice_activity()
        await self.cog.start_run(fake_interaction(guild, host), setup)
        vc = guild.voice_channels[0]
        self.assertTrue(vc.overwrites[helper].use_voice_activation)
        self.assertNotIn(mod, vc.overwrites)
        await panel._set_ptt_roles(fake_interaction(guild, host), [])
        self.assertEqual([], panel._ptt_roles())

    async def test_welcome_message(self):
        guild = fake_guild()
        everything, none = discord.Permissions.all(), discord.Permissions.none()

        def channel(bot, everyone):
            c = MagicMock(spec=discord.TextChannel)
            c.permissions_for.side_effect = lambda who: bot if who is guild.me else everyone
            return c

        staff, chat = channel(everything, none), channel(everything, everything)
        guild.system_channel = channel(none, everything)
        guild.text_channels = [staff, chat]
        await self.cog.on_guild_join(guild)
        chat.send.assert_awaited_once()
        staff.send.assert_not_awaited()
        self.check_embed(chat.send.await_args.kwargs["embed"])
        guild.text_channels = [staff]
        await self.cog.on_guild_join(guild)
        staff.send.assert_not_awaited()

    async def test_a_role_called_host_is_not_enough(self):
        storage.set_casual_roles(GUILD, ["R"])
        guild = fake_guild()
        self.assertFalse(storage.needs_host_roles(GUILD))
        a = fake_member(1)
        a.guild_permissions.manage_guild = False
        a.roles = [fake_role(5, "Host")]
        i = fake_interaction(guild, a)
        self.assertFalse(_can_host(i))
        storage.set_host_role_ids(GUILD, [5])
        self.assertTrue(_can_host(i))
        self.assertFalse(_can_set_up(i))

    async def test_only_admins_can_manage(self):
        a = fake_member(1)
        run = await self.start(RunSetup(team={"Vee": 1}), a)
        a.guild_permissions.manage_guild = False
        a.roles = []
        i = fake_interaction(self.guild, a)
        await self.cog.open_manage(i, run)
        self.assertIn("Manage Server", i.response.send_message.await_args.args[0])

    async def choose(self, run, member, toon):
        """Press Any Toon, then pick a toon from the menu."""
        i = fake_interaction(self.guild, member)
        await self.cog.open_any(i, run)
        picker = i.response.send_message.await_args.kwargs.get("view")
        if not picker:
            return i.response.send_message.await_args.args[0]
        self.check_view(picker)
        self.check_embed(picker.embed())
        menu = next(c for c in picker.children if toon in [o.value for o in c.options])
        with patch.object(type(menu), "values", [toon]):
            await menu.callback(i)
        return replies(i)[0]

    async def test_any_spots(self):
        a, b, c, d = (fake_member(i) for i in (1, 2, 3, 4))
        setup = RunSetup(raid_type="lab", team={"Vee": 1}, any_spots=2, roblox_link=LINK)
        run = await self.start(setup, a, b, c, d)
        self.assertEqual(3, run.total)
        self.assertIn(toons.ANY, [x.label for x in run.view.children])

        # An open required toon is filled before an Any spot
        self.assertIn("**Vee**", await self.choose(run, a, "Vee"))
        self.assertEqual({"Vee": [1], toons.ANY: []}, run.players)

        self.assertIn("**Cosmo**", await self.choose(run, b, "Cosmo"))
        b.edit.assert_awaited_with(nick="[Cosmo] User2")
        card = b.send.await_args.kwargs
        self.assertIn("Cosmo", card["embed"].description)
        self.assertNotIn("file", card)
        field = next(f for f in build_run_embed(run).fields if f.name.startswith(toons.ANY))
        self.assertEqual(f"{toons.ANY} (1/2)", field.name)
        self.assertIn("Cosmo", field.value)

        # Duplicates are fine by default, and changing toon works while the Any spots are full
        await self.choose(run, c, "Cosmo")
        self.assertTrue(run.is_full)
        self.assertIn("Switched to **Astro**", await self.choose(run, c, "Astro"))
        self.assertIn("already signed up", await self.choose(run, c, "Astro"))
        self.assertIn("full", await self.choose(run, d, "Goob"))
        self.assertIn("full right now", await self.choose(run, a, "Goob"))

        # Leaving frees the required spot, and someone in an Any spot can take it
        await self.cog.leave(fake_interaction(self.guild, a), run)
        await self.cog.signup(fake_interaction(self.guild, c), run, "Vee")
        self.assertEqual({"Vee": [3], toons.ANY: [2]}, run.players)
        self.assertEqual({2: "Cosmo"}, run.picks)
        await self.cog.remove_player(self.guild, run, 2)
        self.assertEqual({}, run.picks)

    async def test_any_spots_stay_held_for_required_toons(self):
        a, b = fake_member(1), fake_member(2)
        run = await self.start(RunSetup(team={"Vee": 1}, any_spots=1), a, b)
        await self.choose(run, a, "Cosmo")
        self.assertFalse(run.is_full)
        self.assertIn("Any spots are full", await self.choose(run, b, "Goob"))
        await self.cog.signup(fake_interaction(self.guild, b), run, "Vee")
        self.assertTrue(run.is_full)

        panel = StartPanel(self.cog, self.guild, self.guild.get_member(100))
        panel.setup = RunSetup(team={"Vee": 1}, any_spots=8, max_players=8)
        i = fake_interaction(self.guild, self.guild.get_member(100))
        await panel._post(i)
        note = i.edit_original_response.await_args.kwargs["embed"].fields[-1].value
        self.assertIn("9 spots but the player limit is 8", note)

    async def test_any_spots_without_duplicates(self):
        a, b = fake_member(1), fake_member(2)
        run = await self.start(RunSetup(team={"Shelly": 2}, any_spots=3, duplicates=False), a, b)
        await self.choose(run, a, "Cosmo")
        self.assertNotIn("Cosmo", ToonPicker(self.cog, run, 2)._available())
        self.assertIn("Shelly", ToonPicker(self.cog, run, 2)._available())
        i = fake_interaction(self.guild, b)
        await self.cog.signup(i, run, toons.ANY, "Cosmo")  # both had the menu open
        self.assertIn("already playing **Cosmo**", replies(i)[0])
        self.assertIsNone(run.slot_of(2))

    def test_any_spots_are_remembered_and_the_name_is_reserved(self):
        RunSetup(any_spots=6, duplicates=False).save(GUILD, 1)
        loaded = RunSetup.load(GUILD, 1)
        self.assertEqual((6, False), (loaded.any_spots, loaded.duplicates))
        storage.set_last_setup(GUILD, 2, {"raid_type": "lab", "team": {"Vee": 1}})
        self.assertEqual({"Vee": 1}, RunSetup.load(GUILD, 2).slots)
        self.assertIn("already used", save_toon(fake_guild(), "any toon", "1", ""))

    async def test_open_lab_run(self):
        a, b = fake_member(1), fake_member(2)
        run = await self.start(RunSetup(raid_type="lab_casual"), a, b)
        self.assertEqual("Lab (Open) Run", self.vc.name)
        self.assertEqual(["Distractor", "Extractor", "Support"], list(run.players))
        self.assertIn("My Cards", [c.label for c in run.view.children])
        for member in (a, b):  # no slot limits
            await self.cog.signup(fake_interaction(self.guild, member), run, "Support")
        self.assertEqual([1, 2], run.players["Support"])
        run.cards[1] = [next(iter(cards.EFFECTS))]
        embed = build_run_embed(run)
        self.check_embed(embed)
        self.assertEqual(f"<@1>: {run.cards[1][0]}", next(f.value for f in embed.fields if f.name == "Lab Cards"))
        self.assertIn("Lab (Open) Run (2)", embed.description)

    def test_saved_runs_from_before_open_lab_still_load(self):
        storage.set_last_setup(GUILD, 1, {
            "raid_type": "casual", "voice_activity": {"serious": True, "casual": False, "lab": True},
        })
        setup = RunSetup.load(GUILD, 1)
        self.assertEqual("Gardenview (Open)", setup.kind)
        self.assertFalse(setup.voice_activity_on)
        setup.raid_type = "lab_casual"
        self.assertTrue(setup.voice_activity_on)

    async def test_owner_commands_only_show_in_the_owners_server(self):
        import bot

        def names(client, guild=None):
            return {c.name for c in client.tree.get_commands(guild=guild)}

        async def started(server_id):
            client = bot.RunBot(command_prefix="!", intents=discord.Intents.none())
            with (
                patch.dict(os.environ, {"OWNER_SERVER_ID": server_id}),
                patch("emojis.sync_app_emojis", AsyncMock()),
                patch.object(client.tree, "sync", AsyncMock()) as sync,
            ):
                await client.setup_hook()
            return client, sync

        home = discord.Object(GUILD)
        client, sync = await started(str(GUILD))
        self.assertEqual({"raid"}, names(client))
        self.assertEqual({"admin"}, names(client, home))
        self.assertEqual([None, home], [c.kwargs.get("guild") for c in sync.await_args_list])

        for unset in ("", "not a number"):
            client, sync = await started(unset)
            self.assertEqual({"raid", "admin"}, names(client))
            sync.assert_awaited_once_with()

    async def test_post_button_flow(self):
        host = fake_member(100)
        guild = fake_guild(host)
        panel = StartPanel(self.cog, guild, host)
        i = fake_interaction(guild, host)
        await panel._post(i)
        i.response.send_modal.assert_not_awaited()  # no voice channel yet

        panel.setup.voice_channel_id = VOICE
        await panel._post(i)
        form = i.response.send_modal.await_args.args[0]
        self.assertIsInstance(form, DetailsForm)
        form.roblox_link._value = "Free Robux https://evil.example"
        form.host_name._value = "Ann [x](https://evil.example)"
        await form.on_submit(i)
        self.assertNotIn(GUILD, self.cog.runs)
        self.assertIn("isn't a Roblox link", i.edit_original_response.await_args.kwargs["embed"].fields[-1].value)

        form.roblox_link._value = LINK
        await form.on_submit(i)
        setup = self.cog.runs[GUILD][0].setup
        self.assertEqual((LINK, "Ann"), (setup.roblox_link, setup.host_name))
        self.assertIn("Run posted", i.edit_original_response.await_args.kwargs["content"])


if __name__ == "__main__":
    unittest.main()
