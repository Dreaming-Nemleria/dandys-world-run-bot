"""notify.py - tells systemd whether the bot is connected to Discord

`systemctl status` shows it. The service file needs NotifyAccess=main, which makes systemd set
NOTIFY_SOCKET. Without that, nothing is sent.
"""

import asyncio
import os
import socket
import time

EVERY = 30  # seconds between reports


class Notifier:
    def __init__(self, bot):
        self.bot = bot
        self.address = ""
        self.logged_in = False  # Discord accepted the login on the current connection
        self.task = None

    @property
    def connected(self) -> bool:
        """Whether the connection works right now.

        is_ready() stays true while discord.py reconnects, and a new connection is open before
        Discord accepts the login, so this needs both the events and the open connection.
        """
        ws = self.bot.ws
        return self.logged_in and ws is not None and ws.open and not self.bot.is_closed()

    def start(self) -> None:
        address = os.getenv("NOTIFY_SOCKET")
        if self.task or not address or not hasattr(socket, "AF_UNIX"):
            return
        self.address = "\0" + address[1:] if address.startswith("@") else address
        # Not on_ready: it comes late, and can still come after the connection is lost
        self.bot.add_listener(self._on_login, "on_connect")
        self.bot.add_listener(self._on_login, "on_resumed")
        self.bot.add_listener(self._on_disconnect, "on_disconnect")
        self.task = asyncio.create_task(self._run())

    def stop(self) -> None:
        """Call this before the bot closes, because discord.py can't run listeners after that."""
        if not self.task:
            return
        self.bot.remove_listener(self._on_login, "on_connect")
        self.bot.remove_listener(self._on_login, "on_resumed")
        self.bot.remove_listener(self._on_disconnect, "on_disconnect")
        self.task.cancel()
        self.task = None
        self.logged_in = False
        self.send()

    def send(self) -> None:
        state = "connected" if self.connected else "disconnected"
        message = f"STATUS=discord {state} {int(time.time())}"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.setblocking(False)
                s.sendto(message.encode(), self.address)
        except OSError:
            pass  # the next report tries again

    async def _run(self) -> None:
        while True:
            self.send()
            await asyncio.sleep(EVERY)

    async def _on_login(self) -> None:
        self.logged_in = True
        self.send()

    async def _on_disconnect(self) -> None:
        self.logged_in = False
        self.send()
