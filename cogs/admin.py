"""
cogs/admin.py - bot owner commands

Slash commands:
  /admin guilds            - list every server the bot is in (owner only)
  /admin leave <server_id> - leave a server by ID (owner only)

They only show up in the server set as OWNER_SERVER_ID, or in every server if it isn't set.
"""

from __future__ import annotations

import os

import discord
from discord import app_commands
from discord.ext import commands

import config


def owner_server() -> discord.Object | None:
    """The only server that should list these commands, or None for every server."""
    server_id = os.getenv("OWNER_SERVER_ID", "").strip()
    return discord.Object(int(server_id)) if server_id.isdecimal() else None


async def _is_bot_owner(interaction: discord.Interaction) -> bool:
    return await interaction.client.is_owner(interaction.user)


class AdminCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # Hidden from everyone who isn't a server administrator, to keep players' command lists short
    admin_group = app_commands.Group(
        name="admin",
        description="Bot owner commands",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    @admin_group.command(name="guilds", description="List every server the bot is in (owner only)")
    @app_commands.check(_is_bot_owner)
    async def admin_guilds(self, interaction: discord.Interaction):
        guilds = sorted(self.bot.guilds, key=lambda g: g.name.lower())
        lines = []
        for g in guilds:
            owner = g.owner.display_name if g.owner else "Unknown"
            lines.append(f"**{g.name}** — `{g.id}` — {g.member_count} members — Owner: {owner}")
        desc = "\n".join(lines) if lines else "Not in any servers."
        embed = discord.Embed(
            title=f"Servers ({len(guilds)})",
            description=desc,
            color=config.EMBED_COLOR,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @admin_group.command(name="leave", description="Leave a server by ID (owner only)")
    @app_commands.check(_is_bot_owner)
    @app_commands.describe(server_id="The server ID to leave (copy from /admin guilds)")
    async def admin_leave(self, interaction: discord.Interaction, server_id: str):
        try:
            gid = int(server_id)
        except ValueError:
            await interaction.response.send_message("Invalid ID — must be a number.", ephemeral=True)
            return
        guild = self.bot.get_guild(gid)
        if not guild:
            await interaction.response.send_message(
                f"No server found with ID `{server_id}`. The bot may not be in it.",
                ephemeral=True,
            )
            return
        name = guild.name
        # Respond before leaving so the message goes through even if this is the current guild
        await interaction.response.send_message(f"Leaving **{name}** (`{gid}`).", ephemeral=True)
        await guild.leave()

    @admin_guilds.error
    @admin_leave.error
    async def on_owner_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CheckFailure):
            await interaction.response.send_message(
                "This command is restricted to the bot owner.", ephemeral=True
            )


async def setup(bot: commands.Bot):
    server = owner_server()
    if server:
        await bot.add_cog(AdminCog(bot), guild=server)
    else:
        await bot.add_cog(AdminCog(bot))
