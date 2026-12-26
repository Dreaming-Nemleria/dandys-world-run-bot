import asyncio
import os
import re
import socket
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import notify
from notify import Notifier


class FakeSystemd:
    """Stands in for the socket module, which has no AF_UNIX on Windows."""

    AF_UNIX, SOCK_DGRAM = 1, 2

    def __init__(self):
        self.sent, self.error = [], None

    def socket(self, *_):
        s = MagicMock()
        s.__enter__.return_value = s
        s.sendto.side_effect = self.receive
        return s

    def receive(self, data, address):
        if self.error:
            raise self.error
        self.sent.append((data.decode(), address))

    @property
    def states(self):
        return [message.split()[1] for message, _ in self.sent]


class FakeBot:
    def __init__(self):
        self.ws, self.closed, self.listeners = None, False, []

    def is_closed(self):
        return self.closed

    def add_listener(self, func, name):
        self.listeners.append((name, func))

    def remove_listener(self, func, name):
        if (name, func) in self.listeners:
            self.listeners.remove((name, func))

    async def event(self, name):
        for listener, func in list(self.listeners):
            if listener == name:
                await func()


class NotifyTestCase(unittest.IsolatedAsyncioTestCase):
    def use(self, address="/run/test/notify", fake=True):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("NOTIFY_SOCKET", None)
        if address:
            os.environ["NOTIFY_SOCKET"] = address
        self.systemd = FakeSystemd()
        if fake:
            module = patch.object(notify, "socket", self.systemd)
            module.start()
            self.addCleanup(module.stop)

    async def started(self):
        self.bot = FakeBot()
        notifier = Notifier(self.bot)
        self.addCleanup(notifier.stop)
        notifier.start()
        await asyncio.sleep(0)
        return notifier

    async def connect(self):
        self.bot.ws = SimpleNamespace(open=True)
        await self.bot.event("on_connect")


class NotifierTests(NotifyTestCase):
    async def test_message_and_address(self):
        self.use()
        with patch("notify.time.time", return_value=1700000000.9):
            await self.started()
            await self.connect()
        self.assertEqual(self.systemd.sent, [
            ("STATUS=discord disconnected 1700000000", "/run/test/notify"),
            ("STATUS=discord connected 1700000000", "/run/test/notify"),
        ])

    async def test_abstract_address(self):
        self.use("@test/notify")
        await self.started()
        self.assertEqual(self.systemd.sent[0][1], "\0test/notify")

    async def test_reconnect(self):
        self.use()
        notifier = await self.started()
        await self.connect()
        self.bot.ws.open = False
        self.assertFalse(notifier.connected)  # even before the event arrives
        await self.bot.event("on_disconnect")
        self.bot.ws = SimpleNamespace(open=True)
        notifier.send()  # open again, but Discord hasn't accepted the login yet
        await self.bot.event("on_ready")  # left over from before the connection was lost
        await self.bot.event("on_resumed")
        self.assertEqual(
            self.systemd.states, ["disconnected", "connected", "disconnected", "disconnected", "connected"]
        )

    async def test_repeats_with_one_task(self):
        self.use()
        with patch.object(notify, "EVERY", 0.01):
            notifier = await self.started()
            task = notifier.task
            await self.connect()
            await self.bot.event("on_disconnect")
            await self.connect()
            notifier.start()
            self.assertIs(notifier.task, task)
            self.assertEqual(len(self.bot.listeners), 3)
            before = len(self.systemd.sent)
            await asyncio.sleep(0.2)
            self.assertGreater(len(self.systemd.sent), before + 1)
        self.assertFalse(task.done())

    async def test_stop(self):
        self.use()
        notifier = await self.started()
        await self.connect()
        task = notifier.task
        notifier.stop()
        await asyncio.sleep(0)
        self.assertTrue(task.cancelled())
        self.assertEqual(self.bot.listeners, [])
        self.assertEqual(self.systemd.states[-1], "disconnected")

    async def test_nothing_happens_without_systemd(self):
        self.use(None)
        notifier = await self.started()
        notifier.stop()
        self.assertIsNone(notifier.task)
        self.assertEqual(self.bot.listeners, [])
        self.assertEqual(self.systemd.sent, [])

    async def test_failed_sends_are_quiet(self):
        self.use()
        for error in (FileNotFoundError(), ConnectionRefusedError(), BlockingIOError(), PermissionError()):
            self.systemd.error = error
            with self.assertNoLogs():
                notifier = await self.started()
                await self.connect()
            self.assertFalse(notifier.task.done())
            self.systemd.error = None
            notifier.send()
            self.assertEqual(self.systemd.states[-1], "connected")
            notifier.stop()


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "needs Unix sockets")
class RealSocketTests(NotifyTestCase):
    async def test_real_socket(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "notify")
            for address, bind in ((path, path), (f"@{path}", f"\0{path}")):
                self.use(address, fake=False)
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as systemd:
                    systemd.settimeout(5)
                    systemd.bind(bind)
                    notifier = await self.started()
                    self.assertRegex(systemd.recv(1024), re.compile(rb"\ASTATUS=discord disconnected \d+\Z"))
                    await self.connect()
                    self.assertRegex(systemd.recv(1024), re.compile(rb"\ASTATUS=discord connected \d+\Z"))
                notifier.send()  # nobody listens any more
                notifier.stop()

    async def test_a_full_socket_does_not_block(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "notify")
            self.use(path, fake=False)
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as systemd:
                systemd.bind(path)
                notifier = await self.started()
                async with asyncio.timeout(10):
                    for _ in range(2000):
                        notifier.send()


class RunBotTests(NotifyTestCase):
    async def test_bot_starts_and_stops_it(self):
        from bot import RunBot

        self.use()
        client = RunBot(command_prefix="!", intents=discord.Intents.none())
        with (
            patch("emojis.sync_app_emojis", AsyncMock()),
            patch.object(client, "load_extension", AsyncMock()),
            patch.object(client.tree, "sync", AsyncMock()),
        ):
            await client.setup_hook()
        await asyncio.sleep(0)
        self.assertEqual(self.systemd.states, ["disconnected"])
        self.assertEqual(len(client.extra_events["on_connect"]), 1)
        task = client.notifier.task
        await client.close()
        self.assertTrue(task.cancelled())
        self.assertFalse(client.extra_events.get("on_disconnect"))


if __name__ == "__main__":
    unittest.main()
