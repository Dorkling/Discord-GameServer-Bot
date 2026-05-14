"""Background loops: auto-shutdown of idle servers, presence updater."""

from __future__ import annotations

from collections import defaultdict

import discord
import structlog
from discord.ext import tasks

from .server import Server, ServerError, ServerState

log = structlog.get_logger(__name__)


# 4 ticks at 5min each = 20 min idle before stop. Generous on purpose:
# brief disconnect/reconnect by a single player shouldn't kill the server.
_IDLE_TICKS_BEFORE_STOP = 4


class AutoShutdownLoop:
    def __init__(self, servers: dict[str, Server]) -> None:
        self._servers = servers
        self._idle_counts: dict[str, int] = defaultdict(int)
        self.task = tasks.loop(minutes=5)(self._tick)

    async def _tick(self) -> None:
        for srv in self._servers.values():
            if not srv.config.features.auto_shutdown_idle:
                continue
            try:
                await self._check_one(srv)
            except Exception as e:
                log.warning("auto-shutdown check failed", server=srv.name, error=str(e))

    async def _check_one(self, srv: Server) -> None:
        try:
            status = await srv.status()
        except ServerError as e:
            log.debug("auto-shutdown skip", server=srv.name, error=str(e))
            return

        # Don't count starting/unresponsive ticks as idle — killing a
        # still-booting server is a bad experience.
        if status.state != ServerState.ONLINE:
            self._idle_counts[srv.name] = 0
            return

        if status.player_count is None or status.player_count > 0:
            self._idle_counts[srv.name] = 0
            return

        self._idle_counts[srv.name] += 1
        ticks = self._idle_counts[srv.name]
        log.info(
            "auto-shutdown: idle",
            server=srv.name,
            consecutive_ticks=ticks,
            threshold=_IDLE_TICKS_BEFORE_STOP,
        )

        if ticks >= _IDLE_TICKS_BEFORE_STOP:
            log.info("auto-shutdown: stopping", server=srv.name)
            try:
                await srv.stop(force=False)
                self._idle_counts[srv.name] = 0
            except ServerError as e:
                log.warning("auto-shutdown stop failed", server=srv.name, error=str(e))


class PresenceLoop:
    def __init__(self, bot: discord.Client, servers: dict[str, Server]) -> None:
        self._bot = bot
        self._servers = servers
        self.task = tasks.loop(minutes=1)(self._tick)
        # Wait for the gateway before the first tick — change_presence
        # hits a None websocket otherwise.
        self.task.before_loop(self._bot.wait_until_ready)

    async def _tick(self) -> None:
        online = 0
        total_players = 0
        for srv in self._servers.values():
            try:
                status = await srv.status()
            except ServerError:
                continue
            if status.state == ServerState.ONLINE:
                online += 1
                if status.player_count is not None:
                    total_players += status.player_count

        if online == 0:
            text = "the deadlock"
        elif total_players == 0:
            text = f"{online} server{'s' if online != 1 else ''} idling"
        else:
            text = (
                f"{total_players} player{'s' if total_players != 1 else ''} "
                f"on {online} server{'s' if online != 1 else ''}"
            )

        await self._bot.change_presence(
            activity=discord.Activity(type=discord.ActivityType.watching, name=text)
        )
