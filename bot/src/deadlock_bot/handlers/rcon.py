"""Source RCON over TCP.

Used by Minecraft and anything else that speaks Valve's RCON protocol.

Packet format (little-endian):
    int32 length      (size of the rest)
    int32 request_id  (echoed back in responses)
    int32 type        (3=auth, 2=command, 0=response, 2=auth_response)
    bytes body        (NUL-terminated UTF-8)
    byte  0           (terminator)

Auth: send type=3 with password. Response type=2 with request_id=-1
means the password was wrong.

Long responses (>~4KB) get fragmented across packets — we don't
handle that yet because none of our use cases hit it.
"""

from __future__ import annotations

import asyncio
import struct

import structlog

from .base import Handler, HandlerError, StatusResult

log = structlog.get_logger(__name__)


_TYPE_AUTH = 3
_TYPE_COMMAND = 2
_TYPE_RESPONSE = 0
_TYPE_AUTH_RESPONSE = 2

_AUTH_FAIL_ID = -1


class RconHandler(Handler):
    def __init__(
        self,
        *,
        host: str,
        port: int,
        password: str,
        parser: object | None = None,
        timeout_seconds: float = 3.0,
    ) -> None:
        self._host = host
        self._port = port
        self._password = password
        self._parser = parser
        self._timeout = timeout_seconds

    async def query_status(self, command: str) -> StatusResult:
        try:
            response = await self._send_command(command)
        except (TimeoutError, ConnectionError, OSError) as e:
            return StatusResult(responsive=False, reason=f"rcon unreachable: {e}")
        except RconAuthFailed as e:
            log.warning("rcon auth failed", host=self._host, port=self._port)
            return StatusResult(responsive=False, reason=str(e))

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
        # Some servers drop the connection mid-response on stop, that's fine.
        try:
            await self._send_command(command)
        except (TimeoutError, ConnectionError, OSError):
            pass
        except RconAuthFailed as e:
            raise HandlerError(f"could not send stop: {e}") from e

    async def _send_command(self, command: str) -> str:
        async with asyncio.timeout(self._timeout):
            reader, writer = await asyncio.open_connection(self._host, self._port)
            try:
                await self._authenticate(reader, writer)
                return await self._command(reader, writer, command)
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await self._send_packet(writer, request_id=1, packet_type=_TYPE_AUTH, body=self._password)
        # Minecraft sometimes sends an empty packet before the auth response.
        for _ in range(2):
            req_id, ptype, _body = await self._read_packet(reader)
            if ptype == _TYPE_AUTH_RESPONSE:
                if req_id == _AUTH_FAIL_ID:
                    raise RconAuthFailed("authentication rejected")
                return
        raise RconAuthFailed("no auth response received")

    async def _command(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        command: str,
    ) -> str:
        await self._send_packet(writer, request_id=2, packet_type=_TYPE_COMMAND, body=command)
        _req_id, _ptype, body = await self._read_packet(reader)
        return body.rstrip("\x00")

    @staticmethod
    async def _send_packet(
        writer: asyncio.StreamWriter,
        *,
        request_id: int,
        packet_type: int,
        body: str,
    ) -> None:
        body_bytes = body.encode("utf-8")
        payload = struct.pack("<ii", request_id, packet_type) + body_bytes + b"\x00\x00"
        writer.write(struct.pack("<i", len(payload)) + payload)
        await writer.drain()

    @staticmethod
    async def _read_packet(reader: asyncio.StreamReader) -> tuple[int, int, str]:
        length_bytes = await reader.readexactly(4)
        (length,) = struct.unpack("<i", length_bytes)
        if length < 10:
            raise HandlerError(f"malformed rcon packet: length={length}")
        rest = await reader.readexactly(length)
        request_id, packet_type = struct.unpack("<ii", rest[:8])
        body = rest[8:-2].decode("utf-8", errors="replace")
        return request_id, packet_type, body


class RconAuthFailed(Exception):
    pass
