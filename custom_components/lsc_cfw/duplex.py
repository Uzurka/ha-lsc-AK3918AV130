"""One-shot client for the firmware's existing local TCP tuning protocol."""
from __future__ import annotations

import asyncio
import re

from .api import LscError, normalize_host
from .const import CONTROL_PORT


class DuplexClient:
    """Never run arbitrary commands; only read/set talk.duplex."""

    def __init__(self, host: str, port: int = CONTROL_PORT) -> None:
        self.host = normalize_host(host)
        self.port = port

    async def _exchange(self, value: bool | None) -> bool:
        writer = None
        try:
            async with asyncio.timeout(4):
                reader, writer = await asyncio.open_connection(self.host, self.port, limit=4096)
                async def reply(command: str, pattern: bytes) -> bool:
                    writer.write(command.encode("ascii") + b"\n")
                    await writer.drain()
                    for _ in range(256):
                        line = await reader.readline()
                        if not line:
                            raise LscError("Audio control disconnected")
                        if line.startswith(b"LOG "):
                            continue
                        if line.startswith(b"ERR "):
                            raise LscError("Camera rejected the duplex command")
                        match = re.fullmatch(pattern, line.rstrip(b"\r\n"))
                        if match:
                            return match[1] == b"1"
                    raise LscError("No matching audio control response")

                actual = await reply("GET talk.duplex", rb"talk\.duplex=([01])")
                if value is not None and value != actual:
                    ack = await reply(f"SET talk.duplex {int(value)}",
                                      rb"OK talk\.duplex=([01])(?: \(applied at next talk activation\))?")
                    if ack != value:
                        raise LscError("Camera returned an unexpected duplex acknowledgement")
                    actual = await reply("GET talk.duplex", rb"talk\.duplex=([01])")
                    if actual != value:
                        raise LscError("Camera did not retain the duplex setting")
                return actual
        except (OSError, TimeoutError, ValueError):
            raise LscError("Audio control port 8091 is unavailable") from None
        finally:
            if writer is not None:
                writer.close()
                try:
                    async with asyncio.timeout(1):
                        await writer.wait_closed()
                except (OSError, TimeoutError):
                    pass

    async def sync(self, value: bool | None = None) -> bool:
        if value is not None and type(value) is not bool:
            raise ValueError("Invalid duplex setting")
        return await self._exchange(value)
