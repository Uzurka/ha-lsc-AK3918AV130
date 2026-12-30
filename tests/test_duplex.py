"""Contract tests for the existing F/W control socket."""
import asyncio
import importlib
from pathlib import Path
import sys
import types
import unittest

package = types.ModuleType("lsc_duplex_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/lsc_cfw")]
sys.modules[package.__name__] = package
duplex = importlib.import_module(package.__name__ + ".duplex")


class DuplexTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.actual = False
        self.commands = []
        self.reject = False
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.client = duplex.DuplexClient("127.0.0.1", self.server.sockets[0].getsockname()[1])
        self.addAsyncCleanup(self.server.wait_closed)
        self.addCleanup(self.server.close)
        # Close server before awaiting wait_closed (async cleanups are LIFO).
        self.addAsyncCleanup(self.close_server)

    async def close_server(self):
        self.server.close()

    async def handle(self, reader, writer):
        try:
            while line := await reader.readline():
                command = line.strip()
                self.commands.append(command)
                writer.write(b"LOG [ae] window n=15\n")
                if command == b"GET talk.duplex":
                    writer.write(f"talk.duplex={int(self.actual)}\n".encode())
                elif self.reject:
                    writer.write(b"ERR refused\n")
                else:
                    self.actual = command.endswith(b"1")
                    writer.write(f"OK talk.duplex={int(self.actual)} (applied at next talk activation)\n".encode())
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_unset_preference_read_only(self):
        self.assertFalse(await self.client.sync())
        self.assertEqual(self.commands, [b"GET talk.duplex"])

    async def test_set_and_verify_then_restore_after_reboot(self):
        self.assertTrue(await self.client.sync(True))
        self.assertEqual(self.commands, [b"GET talk.duplex", b"SET talk.duplex 1", b"GET talk.duplex"])
        self.commands.clear()
        self.assertTrue(await self.client.sync(True))
        self.assertEqual(self.commands, [b"GET talk.duplex"])
        self.actual = False  # camera restarted
        self.assertTrue(await self.client.sync(True))
        self.assertTrue(self.actual)

    async def test_refusal(self):
        self.reject = True
        with self.assertRaises(duplex.LscError):
            await self.client.sync(True)
        self.assertFalse(self.actual)

    async def test_off(self):
        self.actual = True
        self.assertFalse(await self.client.sync(False))
        self.assertFalse(self.actual)
