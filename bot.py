import os
import traceback

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

import emojis
from cogs.admin import owner_server
from notify import Notifier

load_dotenv()

# members intent is required to edit nicknames and look up roles
intents = discord.Intents.default()
intents.members = True


class RunBot(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.notifier = Notifier(self)

    async def setup_hook(self):
        self.notifier.start()
        await emojis.sync_app_emojis(self)
        await self.load_extension("cogs.raid")
        await self.load_extension("cogs.admin")
        await self.tree.sync()
        server = owner_server()
        if server:
            try:
                await self.tree.sync(guild=server)
            except discord.HTTPException as e:
                print(f"[WARNING] Could not add the /admin commands to the owner's server: {e}")
        print("Slash commands synced.")

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id}). Bot is ready.")

    async def close(self):
        self.notifier.stop()
        await super().close()


bot = RunBot(
    command_prefix=commands.when_mentioned,
    intents=intents,
    help_command=None,
    # Nothing typed by a host or player can ping a role or everyone. The run ping opts in by itself.
    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False),
)


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
):
    """Catch any unhandled slash command error and report it visibly."""
    if isinstance(error, app_commands.CheckFailure):
        # Already handled by the command's own error handler — don't double-respond
        return
    tb = traceback.format_exception(type(error), error, error.__traceback__)
    short = str(error)
    print(f"[COMMAND ERROR] {short}\n{''.join(tb)}")
    msg = f"Something went wrong:\n```{short}```"
    try:
        await interaction.response.send_message(msg, ephemeral=True)
    except discord.InteractionResponded:
        await interaction.followup.send(msg, ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "BOT_TOKEN is not set. "
            "Create a .env file with BOT_TOKEN=your_token_here"
        )
    bot.run(token)
