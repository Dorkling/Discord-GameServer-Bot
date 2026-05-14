"""docker_stdin handler.

For games with no network control protocol — Terraria especially.
The container runs with stdin_open and tty true, the bot writes
commands to its stdin and reads back whatever appears.

Reads are timing-based, not delimiter-based: we wait settle_seconds
and return whatever appeared in that window. Tunable per server.
"""

from __future__ import annotations

import structlog

from ..docker_client import ContainerNotRunning, DockerClient, DockerClientError
from .base import Handler, HandlerError, StatusResult

log = structlog.get_logger(__name__)


class DockerStdinHandler(Handler):
    def __init__(
        self,
        *,
        docker: DockerClient,
        container: str,
        parser: object | None = None,
        settle_seconds: float = 1.5,
    ) -> None:
        self._docker = docker
        self._container = container
        self._parser = parser
        self._settle = settle_seconds

    async def query_status(self, command: str) -> StatusResult:
        try:
            response = await self._docker.attach_stdin(
                self._container, command, self._settle
            )
        except ContainerNotRunning:
            return StatusResult(responsive=False, reason="container not running")
        except DockerClientError as e:
            return StatusResult(responsive=False, reason=f"docker error: {e}")

        if not response.strip():
            return StatusResult(
                responsive=False,
                reason="no output — check stdin_open/tty in compose",
            )

        if self._parser is None:
            return StatusResult(responsive=True, raw=response)

        try:
            count, names = self._parser(response)  # type: ignore[operator]
        except Exception as e:
            raise HandlerError(f"parser failed: {e!r}\nraw: {response!r}") from e

        return StatusResult(
            responsive=True,
            player_count=count,
            player_names=names,
            raw=response,
        )

    async def send_stop(self, command: str) -> None:
        try:
            await self._docker.attach_stdin(self._container, command, settle_seconds=0.5)
        except ContainerNotRunning:
            return
        except DockerClientError as e:
            raise HandlerError(f"could not send stop: {e}") from e
