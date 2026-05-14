"""Generic script handler.

Escape hatch for servers that don't fit any other handler. The script
runs in the bot's container and must print JSON on stdout for status:

    {"alive": true, "players": ["alice", "bob"]}
    {"alive": true, "players": null, "count": 3}
    {"alive": false, "reason": "process not found"}

For start/stop, exit code is the only signal: 0=ok, non-zero=fail.
"""

from __future__ import annotations

import asyncio
import json

import structlog

from .base import Handler, HandlerError, StatusResult

log = structlog.get_logger(__name__)


class ScriptHandler(Handler):
    def __init__(self, *, path: str, timeout_seconds: float = 10.0) -> None:
        self._path = path
        self._timeout = timeout_seconds

    async def query_status(self) -> StatusResult:
        rc, stdout, stderr = await self._run()
        if rc != 0:
            return StatusResult(
                responsive=False,
                reason=f"script exited {rc}: {stderr.strip()[:200]}",
            )
        try:
            data = json.loads(stdout.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError) as e:
            raise HandlerError(
                f"script {self._path} did not produce valid JSON: {e}\n"
                f"stdout: {stdout!r}"
            ) from e

        if not isinstance(data, dict):
            raise HandlerError(f"script JSON must be an object, got {type(data).__name__}")

        if not data.get("alive", False):
            return StatusResult(
                responsive=False,
                reason=str(data.get("reason", "script reported not alive")),
            )

        players = data.get("players")
        count = data.get("count")
        if isinstance(players, list):
            return StatusResult(
                responsive=True,
                player_count=len(players),
                player_names=[str(p) for p in players],
            )
        if isinstance(count, int):
            return StatusResult(responsive=True, player_count=count)
        return StatusResult(responsive=True)

    async def send_stop(self) -> None:
        rc, _stdout, stderr = await self._run()
        if rc != 0:
            raise HandlerError(f"stop script exited {rc}: {stderr.strip()[:200]}")

    async def send_start(self) -> None:
        rc, _stdout, stderr = await self._run()
        if rc != 0:
            raise HandlerError(f"start script exited {rc}: {stderr.strip()[:200]}")

    async def _run(self) -> tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            self._path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=self._timeout
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise HandlerError(f"script {self._path} timed out after {self._timeout}s") from None

        return (
            proc.returncode or 0,
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
        )
