import asyncio
import contextlib
import struct
import unittest

from script.rcon_executor import (
    MAX_RCON_COMMAND_BYTES,
    RconCommandError,
    RconErrorCode,
    RconExecutor,
    RconTarget,
    validate_rcon_command,
)


async def read_packet(reader):
    length = struct.unpack("<i", await reader.readexactly(4))[0]
    data = await reader.readexactly(length)
    request_id, request_type = struct.unpack("<ii", data[:8])
    if data[-2:] != b"\x00\x00":
        raise AssertionError("RCON packet terminator is invalid")
    return request_id, request_type, data[8:-2].decode("utf-8")


async def write_packet(writer, request_id, request_type, payload):
    body = (
        struct.pack("<ii", request_id, request_type)
        + payload.encode("utf-8")
        + b"\x00\x00"
    )
    writer.write(struct.pack("<i", len(body)) + body)
    await writer.drain()


class FakeRconServer:
    def __init__(self, behavior="success", response="done", delay=0.0):
        self.behavior = behavior
        self.response = response
        self.delay = delay
        self.commands = []
        self.active_commands = 0
        self.max_active_commands = 0
        self.closed_connections = 0
        self._server = None
        self.host = "127.0.0.1"
        self.port = 0

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._handle, self.host, 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, _exc_type, _exc, _tb):
        self._server.close()
        await self._server.wait_closed()

    async def _handle(self, reader, writer):
        try:
            auth_id, auth_type, password = await read_packet(reader)
            self.assert_packet_type(auth_type, 3)
            if password != "secret":
                await write_packet(writer, -1, 2, "")
                return
            await write_packet(writer, auth_id, 2, "")

            command_id, command_type, command = await read_packet(reader)
            self.assert_packet_type(command_type, 2)
            self.commands.append(command)
            self.active_commands += 1
            self.max_active_commands = max(
                self.max_active_commands,
                self.active_commands,
            )
            try:
                if self.delay:
                    await asyncio.sleep(self.delay)
                if self.behavior == "disconnect":
                    return
                if self.behavior == "timeout":
                    await reader.read()
                    return
                if self.behavior == "fragmented":
                    first = self.response[:4086]
                    remainder = self.response[4086:]
                    await write_packet(writer, command_id, 0, first)
                    await write_packet(writer, command_id, 0, remainder)
                    junk_id, junk_type, _payload = await read_packet(reader)
                    self.assert_packet_type(junk_type, 0)
                    await write_packet(writer, junk_id, 0, "Unknown request 0")
                else:
                    await write_packet(writer, command_id, 0, self.response)
            finally:
                self.active_commands -= 1
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(reader.read(), timeout=1)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
            self.closed_connections += 1

    @staticmethod
    def assert_packet_type(actual, expected):
        if actual != expected:
            raise AssertionError(f"expected packet type {expected}, got {actual}")


class RconExecutorTests(unittest.IsolatedAsyncioTestCase):
    def test_command_protocol_boundaries(self):
        self.assertEqual(validate_rcon_command("say 测试"), "say 测试")
        self.assertEqual(
            validate_rcon_command("a" * MAX_RCON_COMMAND_BYTES),
            "a" * MAX_RCON_COMMAND_BYTES,
        )
        for command in (
            "",
            "say hi\nstop",
            "say hi\x7fstop",
            "a" * (MAX_RCON_COMMAND_BYTES + 1),
        ):
            with self.subTest(command_length=len(command)):
                with self.assertRaises(RconCommandError):
                    validate_rcon_command(command)

    async def test_success_empty_response_and_format_codes(self):
        async with FakeRconServer(response="§aDone") as server:
            result = await RconExecutor().execute(
                RconTarget(server.host, server.port, "secret"),
                "say hello world",
            )
        self.assertTrue(result.success)
        self.assertEqual(result.response, "Done")
        self.assertEqual(server.commands, ["say hello world"])
        self.assertEqual(server.closed_connections, 1)

        async with FakeRconServer(response="") as empty_server:
            empty = await RconExecutor().execute(
                RconTarget(empty_server.host, empty_server.port, "secret"),
                "save-all",
            )
        self.assertTrue(empty.success)
        self.assertEqual(empty.response, "")

    async def test_exact_command_byte_limit_reaches_server(self):
        command = "a" * MAX_RCON_COMMAND_BYTES
        async with FakeRconServer() as server:
            result = await RconExecutor().execute(
                RconTarget(server.host, server.port, "secret"),
                command,
            )

        self.assertTrue(result.success)
        self.assertEqual(server.commands, [command])

    async def test_wrong_password_is_not_sent_as_command(self):
        async with FakeRconServer() as server:
            result = await RconExecutor().execute(
                RconTarget(server.host, server.port, "wrong"),
                "stop",
            )
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, RconErrorCode.AUTHENTICATION)
        self.assertFalse(result.command_may_have_run)
        self.assertEqual(server.commands, [])

    async def test_fragmented_response_is_reassembled(self):
        response = "x" * 5000
        async with FakeRconServer("fragmented", response=response) as server:
            result = await RconExecutor().execute(
                RconTarget(server.host, server.port, "secret"),
                "help",
            )
        self.assertTrue(result.success)
        self.assertEqual(result.response, response)
        self.assertEqual(server.commands, ["help"])

    async def test_timeout_and_disconnect_are_not_retried(self):
        for behavior in ("timeout", "disconnect"):
            with self.subTest(behavior=behavior):
                async with FakeRconServer(behavior) as server:
                    result = await RconExecutor(timeout_seconds=0.1).execute(
                        RconTarget(server.host, server.port, "secret"),
                        "give Steve diamond 1",
                    )
                    await asyncio.sleep(0)
                self.assertFalse(result.success)
                self.assertTrue(result.command_may_have_run)
                self.assertEqual(server.commands, ["give Steve diamond 1"])
                self.assertEqual(server.closed_connections, 1)

    async def test_same_target_commands_are_serialized(self):
        async with FakeRconServer(delay=0.05) as server:
            executor = RconExecutor(timeout_seconds=1)
            target = RconTarget(server.host, server.port, "secret")
            results = await asyncio.gather(
                executor.execute(target, "say first"),
                executor.execute(target, "say second"),
            )
        self.assertTrue(all(result.success for result in results))
        self.assertEqual(server.max_active_commands, 1)
        self.assertEqual(server.commands, ["say first", "say second"])


if __name__ == "__main__":
    unittest.main()
