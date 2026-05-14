"""Entry point. Run with `python -m deadlock_bot`."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

import discord
import structlog
from discord.ext import commands

from .cog import ServerCog
from .config import AppConfig, BotConfig, load_app_config
from .docker_client import DockerClient, DockerUnreachable
from .server import Server
from .tasks import AutoShutdownLoop, PresenceLoop


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, level),
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level)),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


log = structlog.get_logger("deadlock_bot")


class DeadlockBot(commands.Bot):
    def __init__(
        self,
        *,
        bot_config: BotConfig,
        app_config: AppConfig,
        docker: DockerClient,
        servers: dict[str, Server],
    ) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.members = True

        super().__init__(command_prefix="!", intents=intents)

        self.bot_config = bot_config
        self.app_config = app_config
        self.docker = docker
        self.servers = servers

        self.auto_shutdown = AutoShutdownLoop(self.servers)
        self.presence = PresenceLoop(self, self.servers)

    async def setup_hook(self) -> None:
        await self.add_cog(
            ServerCog(self, self.servers, role_name=self.bot_config.role_name)
        )

        # Reparent the cog's commands into a /server group. discord.py
        # registers them at the top level by default; we want /server start.
        group = discord.app_commands.Group(
            name="server",
            description="Game server controls",
            guild_only=True,
        )
        cog = self.get_cog("ServerCog")
        assert cog is not None
        for cmd in cog.get_app_commands():
            self.tree.remove_command(cmd.name, type=discord.AppCommandType.chat_input)
            group.add_command(cmd)
        self.tree.add_command(group, guild=discord.Object(id=self.bot_config.guild_id))

        await self.tree.sync(guild=discord.Object(id=self.bot_config.guild_id))
        log.info("commands synced", guild_id=self.bot_config.guild_id)

        self.auto_shutdown.task.start()
        self.presence.task.start()

    async def on_ready(self) -> None:
        log.info(
            "bot logged in",
            user=str(self.user),
            user_id=self.user.id if self.user else None,
            servers_configured=len(self.servers),
        )

    async def close(self) -> None:
        log.info("shutting down")
        if self.auto_shutdown.task.is_running():
            self.auto_shutdown.task.cancel()
        if self.presence.task.is_running():
            self.presence.task.cancel()
        await self.docker.close()
        await super().close()


async def _async_main() -> int:
    app_config = load_app_config()

    _setup_logging(app_config.bot.log_level)
    log.info(
        "config loaded",
        servers=list(app_config.servers.keys()),
        secrets=len(app_config.secrets),
    )

    docker = DockerClient(app_config.bot.docker_host)
    try:
        await docker.ping()
        log.info("docker socket-proxy reachable", host=app_config.bot.docker_host)
    except DockerUnreachable as e:
        log.critical("cannot reach docker", error=str(e))
        return 1

    servers: dict[str, Server] = {}
    for name, cfg in app_config.servers.items():
        try:
            servers[name] = Server(cfg, app_config=app_config, docker=docker)
        except Exception as e:
            log.critical("failed to construct server", server=name, error=str(e))
            return 1
    log.info("servers constructed", count=len(servers))

    bot = DeadlockBot(
        bot_config=app_config.bot,
        app_config=app_config,
        docker=docker,
        servers=servers,
    )

    # SIGTERM (docker stop) and SIGINT (Ctrl+C) — shut down within 10s.
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _request_stop() -> None:
        log.info("shutdown signal received")
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _request_stop)

    bot_task = asyncio.create_task(bot.start(app_config.bot.discord_token))
    stop_task = asyncio.create_task(stop_event.wait())

    done, pending = await asyncio.wait(
        {bot_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
    )

    if stop_task in done:
        await bot.close()
        try:
            await asyncio.wait_for(bot_task, timeout=10)
        except TimeoutError:
            log.warning("bot did not stop within 10s, forcing")
            bot_task.cancel()
    else:
        for task in pending:
            task.cancel()
        try:
            bot_task.result()
        except discord.errors.LoginFailure as e:
            # LoginFailure also fires when setup_hook crashes before
            # the gateway connects, so log the underlying exception.
            log.critical(
                "discord login failed — check token, or setup_hook raised",
                error=str(e),
                exc_info=True,
            )
            return 1
        except discord.errors.PrivilegedIntentsRequired:
            log.critical(
                "Server Members intent not enabled — turn it on in the "
                "Discord Developer Portal under your bot's settings"
            )
            return 1
        except Exception as e:
            log.critical("bot crashed", error=str(e), exc_info=True)
            return 1

    log.info("clean shutdown complete")
    return 0


def main() -> None:
    try:
        rc = asyncio.run(_async_main())
    except KeyboardInterrupt:
        rc = 0
    sys.exit(rc)


if __name__ == "__main__":
    main()
