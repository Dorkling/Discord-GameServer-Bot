"""Server class.

One instance per YAML file. Owns the right handler instances and
exposes the five operations slash commands call: status, players,
start, stop, hard_stop.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

import structlog

from .config import (
    AppConfig,
    DockerStart,
    DockerStdinStatus,
    DockerStdinStop,
    RconStatus,
    RconStop,
    ScriptStart,
    ScriptStatus,
    ScriptStop,
    ServerConfig,
)
from .docker_client import (
    ContainerNotFound,
    ContainerStatus,
    DockerClient,
    DockerClientError,
)
from .handlers.base import HandlerError, StatusResult
from .handlers.docker_stdin import DockerStdinHandler
from .handlers.rcon import RconHandler
from .handlers.script import ScriptHandler
from .parsers import get_parser

log = structlog.get_logger(__name__)


class ServerState(str, Enum):
    OFFLINE = "offline"
    STARTING = "starting"
    ONLINE = "online"
    UNRESPONSIVE = "unresponsive"  # container up, game not answering — soft crash
    NOT_FOUND = "not_found"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ServerStatus:
    name: str
    display_name: str
    state: ServerState
    player_count: int | None = None
    player_names: list[str] | None = None
    container_state: str | None = None
    started_at: str | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class PlayerInfo:
    count: int | None
    names: list[str] | None
    note: str = ""


class ServerError(Exception):
    pass


class GroupConflict(ServerError):
    def __init__(self, conflicting: str) -> None:
        super().__init__(f"another server in the same group is running: {conflicting}")
        self.conflicting = conflicting


class StopRefused(ServerError):
    def __init__(self, player_count: int) -> None:
        super().__init__(f"{player_count} players online — pass force=True to override")
        self.player_count = player_count


class Server:
    def __init__(
        self,
        config: ServerConfig,
        *,
        app_config: AppConfig,
        docker: DockerClient,
    ) -> None:
        self.config = config
        self._app = app_config
        self._docker = docker
        self._lock = asyncio.Lock()

        self._status_handler = self._build_status_handler()
        self._stop_handler = self._build_stop_handler()
        self._start_handler = self._build_start_handler()

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def display_name(self) -> str:
        return self.config.display_name

    def _build_status_handler(self) -> object:
        cfg = self.config.status
        if isinstance(cfg, RconStatus):
            return RconHandler(
                host=cfg.host,
                port=cfg.port,
                password=self._app.secret(cfg.password_ref),
                parser=get_parser(cfg.parser),
                timeout_seconds=cfg.timeout_seconds,
            )
        if isinstance(cfg, DockerStdinStatus):
            return DockerStdinHandler(
                docker=self._docker,
                container=cfg.container,
                parser=get_parser(cfg.parser),
                settle_seconds=cfg.settle_seconds,
            )
        if isinstance(cfg, ScriptStatus):
            return ScriptHandler(path=cfg.path, timeout_seconds=cfg.timeout_seconds)
        raise TypeError(f"unknown status config type: {type(cfg).__name__}")

    def _build_stop_handler(self) -> object:
        cfg = self.config.stop
        if isinstance(cfg, RconStop):
            assert isinstance(self.config.status, RconStatus), (
                f"{self.name}: rcon stop requires rcon status"
            )
            s = self.config.status
            return RconHandler(
                host=s.host,
                port=s.port,
                password=self._app.secret(s.password_ref),
                parser=None,
                timeout_seconds=s.timeout_seconds,
            )
        if isinstance(cfg, DockerStdinStop):
            assert isinstance(self.config.status, DockerStdinStatus), (
                f"{self.name}: docker_stdin stop requires docker_stdin status"
            )
            return DockerStdinHandler(
                docker=self._docker,
                container=self.config.status.container,
                parser=None,
                settle_seconds=0.5,
            )
        if isinstance(cfg, ScriptStop):
            return ScriptHandler(path=cfg.path, timeout_seconds=cfg.timeout_seconds)
        raise TypeError(f"unknown stop config type: {type(cfg).__name__}")

    def _build_start_handler(self) -> object | None:
        cfg = self.config.start
        if isinstance(cfg, DockerStart):
            return None
        if isinstance(cfg, ScriptStart):
            return ScriptHandler(path=cfg.path, timeout_seconds=cfg.timeout_seconds)
        raise TypeError(f"unknown start config type: {type(cfg).__name__}")

    async def status(self) -> ServerStatus:
        async with self._lock:
            container_status = await self._inspect_container()
            return await self._build_status(container_status)

    async def players(self) -> PlayerInfo:
        async with self._lock:
            container_status = await self._inspect_container()
            if container_status is not None and not container_status.running:
                return PlayerInfo(count=None, names=None, note="server is offline")

            result = await self._query_handler_status()
            if not result.responsive:
                return PlayerInfo(count=None, names=None, note=result.reason or "no response")

            note = ""
            if result.player_names is None and result.player_count is not None:
                note = "this game doesn't expose player names"
            return PlayerInfo(
                count=result.player_count,
                names=result.player_names,
                note=note,
            )

    async def start(self, *, peers: list[Server] | None = None) -> None:
        async with self._lock:
            await self._check_group_conflict(peers or [])

            cfg = self.config.start
            if isinstance(cfg, DockerStart):
                assert self.config.container is not None
                try:
                    await self._docker.start(self.config.container)
                except DockerClientError as e:
                    raise ServerError(f"docker start failed: {e}") from e
            elif isinstance(cfg, ScriptStart):
                handler = self._start_handler
                assert isinstance(handler, ScriptHandler)
                try:
                    await handler.send_start()
                except HandlerError as e:
                    raise ServerError(f"start script failed: {e}") from e
            else:
                raise TypeError(f"unhandled start type: {type(cfg).__name__}")

            log.info("server started", server=self.name)

    async def stop(self, *, force: bool = False) -> None:
        # Sequence: refuse if players online (unless force), send graceful
        # in-game stop, wait for clean exit, escalate to docker stop if not.
        async with self._lock:
            container_status = await self._inspect_container()

            if container_status is not None and not container_status.running:
                return

            if not force:
                result = await self._query_handler_status()
                if result.responsive and result.player_count and result.player_count > 0:
                    raise StopRefused(result.player_count)

            await self._send_graceful_stop()

            if self.config.container is not None:
                wait = self._stop_wait_seconds()
                exited = await self._docker.wait_for_stopped(
                    self.config.container, timeout=wait
                )
                if not exited:
                    log.warning("graceful stop timed out, escalating", server=self.name)
                    try:
                        await self._docker.stop(self.config.container, timeout=15)
                    except DockerClientError as e:
                        raise ServerError(f"docker stop failed: {e}") from e

            log.info("server stopped", server=self.name, force=force)

    async def hard_stop(self) -> None:
        async with self._lock:
            if self.config.container is not None:
                try:
                    await self._docker.kill(self.config.container)
                except DockerClientError as e:
                    raise ServerError(f"docker kill failed: {e}") from e
                log.warning("server hard-stopped", server=self.name)
                return

            await self._send_graceful_stop()
            log.warning("server hard-stopped (no container)", server=self.name)

    async def _inspect_container(self) -> ContainerStatus | None:
        if self.config.container is None:
            return None
        try:
            return await self._docker.inspect(self.config.container)
        except ContainerNotFound:
            return None
        except DockerClientError as e:
            log.error("docker inspect failed", server=self.name, error=str(e))
            raise ServerError(f"docker error: {e}") from e

    async def _build_status(
        self, container_status: ContainerStatus | None
    ) -> ServerStatus:
        if self.config.container is None:
            result = await self._query_handler_status()
            return ServerStatus(
                name=self.name,
                display_name=self.display_name,
                state=ServerState.ONLINE if result.responsive else ServerState.OFFLINE,
                player_count=result.player_count,
                player_names=result.player_names,
                container_state="no container",
                reason=result.reason,
            )

        if container_status is None:
            return ServerStatus(
                name=self.name,
                display_name=self.display_name,
                state=ServerState.NOT_FOUND,
                reason=f"container '{self.config.container}' not found — "
                f"have you run `docker compose up -d`?",
            )

        if not container_status.running:
            return ServerStatus(
                name=self.name,
                display_name=self.display_name,
                state=ServerState.OFFLINE,
                container_state=container_status.state,
            )

        result = await self._query_handler_status()
        if result.responsive:
            return ServerStatus(
                name=self.name,
                display_name=self.display_name,
                state=ServerState.ONLINE,
                player_count=result.player_count,
                player_names=result.player_names,
                container_state=container_status.state,
                started_at=container_status.started_at,
            )

        # Container up but game silent. Use uptime as a heuristic to
        # tell "still booting" from "soft crashed".
        is_starting = False
        if container_status.started_at:
            try:
                started = datetime.fromisoformat(
                    container_status.started_at.replace("Z", "+00:00")
                )
                age = datetime.now(timezone.utc) - started
                is_starting = age.total_seconds() < 120
            except ValueError:
                pass

        return ServerStatus(
            name=self.name,
            display_name=self.display_name,
            state=ServerState.STARTING if is_starting else ServerState.UNRESPONSIVE,
            container_state=container_status.state,
            started_at=container_status.started_at,
            reason=result.reason,
        )

    async def _query_handler_status(self) -> StatusResult:
        cfg = self.config.status
        try:
            if isinstance(cfg, RconStatus):
                handler = self._status_handler
                assert isinstance(handler, RconHandler)
                return await handler.query_status(cfg.command)
            if isinstance(cfg, DockerStdinStatus):
                handler = self._status_handler
                assert isinstance(handler, DockerStdinHandler)
                return await handler.query_status(cfg.command)
            if isinstance(cfg, ScriptStatus):
                handler = self._status_handler
                assert isinstance(handler, ScriptHandler)
                return await handler.query_status()
        except HandlerError as e:
            log.warning("handler error", server=self.name, error=str(e))
            return StatusResult(responsive=False, reason=str(e))
        raise TypeError(f"unhandled status type: {type(cfg).__name__}")

    async def _send_graceful_stop(self) -> None:
        cfg = self.config.stop
        try:
            if isinstance(cfg, RconStop):
                handler = self._stop_handler
                assert isinstance(handler, RconHandler)
                await handler.send_stop(cfg.command)
            elif isinstance(cfg, DockerStdinStop):
                handler = self._stop_handler
                assert isinstance(handler, DockerStdinHandler)
                await handler.send_stop(cfg.command)
            elif isinstance(cfg, ScriptStop):
                handler = self._stop_handler
                assert isinstance(handler, ScriptHandler)
                await handler.send_stop()
            else:
                raise TypeError(f"unhandled stop type: {type(cfg).__name__}")
        except HandlerError as e:
            # Don't raise — docker stop will catch us if this fails.
            log.warning("graceful stop failed", server=self.name, error=str(e))

    def _stop_wait_seconds(self) -> float:
        cfg = self.config.stop
        if isinstance(cfg, (RconStop, DockerStdinStop)):
            return cfg.wait_seconds
        if isinstance(cfg, ScriptStop):
            return cfg.timeout_seconds
        return 30.0

    async def _check_group_conflict(self, peers: list[Server]) -> None:
        if self.config.group is None:
            return
        for peer in peers:
            if peer.name == self.name or peer.config.group != self.config.group:
                continue
            try:
                peer_status = await peer._inspect_container()
            except ServerError:
                continue
            if peer_status is not None and peer_status.running:
                raise GroupConflict(peer.name)
