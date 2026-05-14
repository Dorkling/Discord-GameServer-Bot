"""Slash commands."""

from __future__ import annotations

import discord
import structlog
from discord import app_commands
from discord.ext import commands

from .permissions import PermissionDenied, check_admin, check_user
from .server import (
    GroupConflict,
    PlayerInfo,
    Server,
    ServerError,
    ServerState,
    ServerStatus,
    StopRefused,
)

log = structlog.get_logger(__name__)


_GREEN = 0x2ECC71
_YELLOW = 0xF1C40F
_RED = 0xE74C3C
_BLUE = 0x3498DB
_GREY = 0x95A5A6


def _colour_for(state: ServerState) -> int:
    return {
        ServerState.ONLINE: _GREEN,
        ServerState.STARTING: _YELLOW,
        ServerState.UNRESPONSIVE: _YELLOW,
        ServerState.OFFLINE: _GREY,
        ServerState.NOT_FOUND: _RED,
        ServerState.ERROR: _RED,
    }.get(state, _GREY)


def _emoji_for(state: ServerState) -> str:
    return {
        ServerState.ONLINE: "🟢",
        ServerState.STARTING: "🟡",
        ServerState.UNRESPONSIVE: "🟠",
        ServerState.OFFLINE: "⚫",
        ServerState.NOT_FOUND: "❓",
        ServerState.ERROR: "🔴",
    }.get(state, "❔")


class ServerCog(commands.Cog):
    def __init__(self, bot: commands.Bot, servers: dict[str, Server], role_name: str) -> None:
        self.bot = bot
        self.servers = servers
        self.role_name = role_name

    async def _server_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        current = current.lower()
        return [
            app_commands.Choice(name=srv.display_name, value=srv.name)
            for srv in self.servers.values()
            if current in srv.name.lower() or current in srv.display_name.lower()
        ][:25]

    @app_commands.command(name="list", description="List configured servers")
    async def list_cmd(self, interaction: discord.Interaction) -> None:
        try:
            check_user(interaction, self.role_name)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        if not self.servers:
            await interaction.response.send_message(
                "No servers configured. Drop a YAML in `config/servers/` and restart the bot.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(title="Configured servers", colour=_BLUE)
        for srv in self.servers.values():
            kind = srv.config.status.type.value
            details: list[str] = [f"type: `{kind}`"]
            if srv.config.group:
                details.append(f"group: `{srv.config.group}`")
            if srv.config.features.whitelist:
                details.append("whitelist enabled")
            if srv.config.features.auto_shutdown_idle:
                details.append("auto-shutdown enabled")
            embed.add_field(
                name=srv.display_name,
                value=f"`{srv.name}` — {', '.join(details)}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="status", description="Get the status of a server")
    @app_commands.describe(server="Which server to query")
    async def status_cmd(self, interaction: discord.Interaction, server: str) -> None:
        try:
            check_user(interaction, self.role_name)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        srv = self.servers.get(server)
        if srv is None:
            await interaction.response.send_message(
                f"❌ unknown server `{server}` — try `/server list`",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            status = await srv.status()
        except ServerError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        await interaction.followup.send(embed=_status_embed(status), ephemeral=True)

    @status_cmd.autocomplete("server")
    async def _status_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._server_autocomplete(interaction, current)

    @app_commands.command(name="status_all", description="Status of every configured server")
    async def status_all_cmd(self, interaction: discord.Interaction) -> None:
        try:
            check_user(interaction, self.role_name)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        if not self.servers:
            await interaction.response.send_message("No servers configured.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        embed = discord.Embed(title="All servers", colour=_BLUE)
        for srv in self.servers.values():
            try:
                status = await srv.status()
            except ServerError as e:
                embed.add_field(
                    name=f"🔴 {srv.display_name}",
                    value=f"error: {e}",
                    inline=False,
                )
                continue
            embed.add_field(
                name=f"{_emoji_for(status.state)} {srv.display_name}",
                value=_status_summary_line(status),
                inline=False,
            )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="players", description="List players online")
    @app_commands.describe(server="Which server to query")
    async def players_cmd(self, interaction: discord.Interaction, server: str) -> None:
        try:
            check_user(interaction, self.role_name)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        srv = self.servers.get(server)
        if srv is None:
            await interaction.response.send_message(
                f"❌ unknown server `{server}`", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            info = await srv.players()
        except ServerError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        await interaction.followup.send(
            embed=_players_embed(srv.display_name, info), ephemeral=True
        )

    @players_cmd.autocomplete("server")
    async def _players_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._server_autocomplete(interaction, current)

    @app_commands.command(name="start", description="Start a server")
    @app_commands.describe(server="Which server to start")
    async def start_cmd(self, interaction: discord.Interaction, server: str) -> None:
        try:
            check_user(interaction, self.role_name)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        srv = self.servers.get(server)
        if srv is None:
            await interaction.response.send_message(
                f"❌ unknown server `{server}`", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await srv.start(peers=list(self.servers.values()))
        except GroupConflict as e:
            await interaction.followup.send(
                f"❌ blocked — `{e.conflicting}` is running in the same group. "
                f"Stop it first.",
                ephemeral=True,
            )
            return
        except ServerError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"🚀 {srv.display_name} starting",
            description=(
                "Container is up. The game itself usually takes 30–90 seconds "
                "to be fully ready — check `/server status` in a bit."
            ),
            colour=_YELLOW,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        log.info("start invoked", server=srv.name, user=interaction.user.id)

    @start_cmd.autocomplete("server")
    async def _start_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._server_autocomplete(interaction, current)

    @app_commands.command(name="stop", description="Stop a server gracefully")
    @app_commands.describe(
        server="Which server to stop",
        force="Stop even if players are online (default: false)",
    )
    async def stop_cmd(
        self,
        interaction: discord.Interaction,
        server: str,
        force: bool = False,
    ) -> None:
        try:
            check_user(interaction, self.role_name)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        srv = self.servers.get(server)
        if srv is None:
            await interaction.response.send_message(
                f"❌ unknown server `{server}`", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await srv.stop(force=force)
        except StopRefused as e:
            await interaction.followup.send(
                f"❌ refused — `{e.player_count}` players online. "
                f"Pass `force: true` to override.",
                ephemeral=True,
            )
            return
        except ServerError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"🛑 {srv.display_name} stopped",
            colour=_GREY,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        log.info("stop invoked", server=srv.name, force=force, user=interaction.user.id)

    @stop_cmd.autocomplete("server")
    async def _stop_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._server_autocomplete(interaction, current)

    @app_commands.command(
        name="hard_stop",
        description="Force-stop a server immediately (no save). Admin only.",
    )
    @app_commands.describe(server="Which server to kill")
    async def hard_stop_cmd(self, interaction: discord.Interaction, server: str) -> None:
        try:
            check_admin(interaction)
        except PermissionDenied as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        srv = self.servers.get(server)
        if srv is None:
            await interaction.response.send_message(
                f"❌ unknown server `{server}`", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await srv.hard_stop()
        except ServerError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"💀 {srv.display_name} killed",
            description="Process ended without a graceful save. Use sparingly.",
            colour=_RED,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        log.warning("hard_stop invoked", server=srv.name, user=interaction.user.id)

    @hard_stop_cmd.autocomplete("server")
    async def _hard_stop_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._server_autocomplete(interaction, current)


def _status_embed(status: ServerStatus) -> discord.Embed:
    embed = discord.Embed(
        title=f"{_emoji_for(status.state)} {status.display_name}",
        colour=_colour_for(status.state),
    )
    embed.add_field(name="State", value=status.state.value, inline=True)

    if status.state == ServerState.ONLINE and status.player_count is not None:
        if status.player_names:
            embed.add_field(
                name=f"Players ({status.player_count})",
                value=", ".join(status.player_names),
                inline=False,
            )
        else:
            embed.add_field(
                name="Players",
                value=str(status.player_count),
                inline=True,
            )

    if status.state in {ServerState.UNRESPONSIVE, ServerState.STARTING} and status.reason:
        embed.add_field(name="Detail", value=status.reason[:1024], inline=False)

    if status.state == ServerState.NOT_FOUND and status.reason:
        embed.add_field(name="Detail", value=status.reason[:1024], inline=False)

    if status.container_state:
        embed.set_footer(text=f"container: {status.container_state}")

    return embed


def _status_summary_line(status: ServerStatus) -> str:
    if status.state == ServerState.ONLINE:
        if status.player_count is None:
            return "online"
        if status.player_count == 0:
            return "online — empty"
        return f"online — {status.player_count} player{'s' if status.player_count != 1 else ''}"
    if status.state == ServerState.STARTING:
        return "starting up"
    if status.state == ServerState.UNRESPONSIVE:
        return "running but not responding (soft crash?)"
    if status.state == ServerState.OFFLINE:
        return "offline"
    if status.state == ServerState.NOT_FOUND:
        return "container not found — has it been deployed?"
    return status.state.value


def _players_embed(display_name: str, info: PlayerInfo) -> discord.Embed:
    if info.count is None:
        return discord.Embed(
            title=display_name,
            description=info.note or "couldn't determine player count",
            colour=_GREY,
        )

    if info.count == 0:
        return discord.Embed(
            title=display_name,
            description="empty",
            colour=_GREY,
        )

    embed = discord.Embed(
        title=display_name,
        description=f"{info.count} player{'s' if info.count != 1 else ''} online",
        colour=_GREEN,
    )
    if info.names:
        embed.add_field(name="Players", value=", ".join(info.names), inline=False)
    elif info.note:
        embed.set_footer(text=info.note)
    return embed
