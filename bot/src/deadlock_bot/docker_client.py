"""Async Docker client.

Talks to docker-socket-proxy over TCP. Surfaces typed exceptions
instead of aiodocker's generic DockerError.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import AsyncIterator

import aiodocker
import structlog
from aiodocker.exceptions import DockerError

log = structlog.get_logger(__name__)


class DockerClientError(Exception):
    pass


class ContainerNotFound(DockerClientError):
    pass


class ContainerNotRunning(DockerClientError):
    pass


class DockerUnreachable(DockerClientError):
    pass


@dataclass(frozen=True, slots=True)
class ContainerStatus:
    name: str
    state: str
    running: bool
    exit_code: int | None
    oom_killed: bool
    started_at: str | None
    finished_at: str | None


class DockerClient:
    def __init__(self, host: str) -> None:
        self._host = host
        self._docker: aiodocker.Docker | None = None

    async def __aenter__(self) -> DockerClient:
        await self._connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def _connect(self) -> None:
        if self._docker is not None:
            return
        try:
            self._docker = aiodocker.Docker(url=self._host)
        except Exception as e:
            raise DockerUnreachable(f"could not connect to {self._host}: {e}") from e

    async def close(self) -> None:
        if self._docker is not None:
            await self._docker.close()
            self._docker = None

    async def ping(self) -> None:
        await self._connect()
        assert self._docker is not None
        try:
            await self._docker.system.info()
        except DockerError as e:
            raise DockerUnreachable(f"ping failed: {e}") from e
        except Exception as e:
            raise DockerUnreachable(f"ping failed: {e}") from e

    async def inspect(self, name: str) -> ContainerStatus:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
            data = await container.show()
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            raise DockerClientError(f"inspect {name}: {e}") from e

        state = data.get("State", {})
        return ContainerStatus(
            name=name,
            state=state.get("Status", "unknown"),
            running=bool(state.get("Running", False)),
            exit_code=state.get("ExitCode") if not state.get("Running") else None,
            oom_killed=bool(state.get("OOMKilled", False)),
            started_at=state.get("StartedAt"),
            finished_at=state.get("FinishedAt"),
        )

    async def start(self, name: str) -> None:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
            await container.start()
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            if e.status == 304:
                return  # already running
            raise DockerClientError(f"start {name}: {e}") from e

    async def stop(self, name: str, timeout: int = 30) -> None:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
            await container.stop(timeout=timeout)
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            if e.status == 304:
                return
            raise DockerClientError(f"stop {name}: {e}") from e

    async def kill(self, name: str) -> None:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
            await container.kill()
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            if e.status == 409:
                return
            raise DockerClientError(f"kill {name}: {e}") from e

    async def wait_for_stopped(self, name: str, timeout: float) -> bool:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            try:
                status = await self.inspect(name)
            except ContainerNotFound:
                return True
            if not status.running:
                return True
            await asyncio.sleep(1.0)
        return False

    async def exec_in(
        self,
        name: str,
        cmd: list[str],
        timeout: float = 10.0,
    ) -> tuple[int, str]:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            raise DockerClientError(f"exec_in {name}: {e}") from e

        info = await container.show()
        if not info.get("State", {}).get("Running", False):
            raise ContainerNotRunning(name)

        try:
            execution = await container.exec(
                cmd=cmd,
                stdout=True,
                stderr=True,
            )
            async with execution.start(detach=False) as stream:
                output_chunks: list[bytes] = []
                try:
                    async with asyncio.timeout(timeout):
                        while True:
                            msg = await stream.read_out()
                            if msg is None:
                                break
                            output_chunks.append(msg.data)
                except TimeoutError:
                    return (-1, b"".join(output_chunks).decode("utf-8", "replace"))

            inspect_data = await execution.inspect()
            exit_code = inspect_data.get("ExitCode", -1)
            return (exit_code, b"".join(output_chunks).decode("utf-8", "replace"))
        except DockerError as e:
            raise DockerClientError(f"exec_in {name}: {e}") from e

    async def attach_stdin(
        self,
        name: str,
        command: str,
        settle_seconds: float,
    ) -> str:
        # Container needs stdin_open and tty in compose for this to work.
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            raise DockerClientError(f"attach_stdin {name}: {e}") from e

        info = await container.show()
        if not info.get("State", {}).get("Running", False):
            raise ContainerNotRunning(name)

        payload = (command + "\n").encode("utf-8")
        output_chunks: list[bytes] = []

        try:
            async with container.attach(stdin=True, stdout=True, stderr=True) as stream:
                await stream.write_in(payload)
                try:
                    async with asyncio.timeout(settle_seconds):
                        while True:
                            msg = await stream.read_out()
                            if msg is None:
                                break
                            output_chunks.append(msg.data)
                except TimeoutError:
                    pass
        except DockerError as e:
            raise DockerClientError(f"attach_stdin {name}: {e}") from e

        return b"".join(output_chunks).decode("utf-8", "replace")

    async def logs_tail(self, name: str, lines: int = 50) -> str:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
            logs = await container.log(stdout=True, stderr=True, tail=lines)
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            raise DockerClientError(f"logs_tail {name}: {e}") from e
        if isinstance(logs, list):
            return "".join(logs)
        return str(logs)

    async def stream_logs(self, name: str) -> AsyncIterator[str]:
        await self._connect()
        assert self._docker is not None
        try:
            container = await self._docker.containers.get(name)
        except DockerError as e:
            if e.status == 404:
                raise ContainerNotFound(name) from e
            raise DockerClientError(f"stream_logs {name}: {e}") from e

        async for line in container.log(stdout=True, stderr=True, follow=True):
            yield line if isinstance(line, str) else line.decode("utf-8", "replace")
