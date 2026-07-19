import socket
import unittest
from unittest.mock import patch

from script.server_address import (
    ServerAddressError,
    ensure_public_endpoint,
    parse_server_address,
)


class ServerAddressTests(unittest.IsolatedAsyncioTestCase):
    def test_domain_ipv4_and_ipv6_are_normalized(self):
        domain = parse_server_address("Example.COM.:25565")
        ipv4 = parse_server_address("8.8.8.8:25566")
        ipv6 = parse_server_address("[2606:4700:4700::1111]:25565")

        self.assertEqual(domain.value, "example.com:25565")
        self.assertEqual(ipv4.value, "8.8.8.8:25566")
        self.assertEqual(ipv6.value, "[2606:4700:4700::1111]:25565")

    def test_invalid_ports_urls_and_private_literals_are_rejected(self):
        invalid = (
            "example.com:0",
            "example.com:65536",
            "https://example.com",
            "example.com/path",
            "127.0.0.1:25565",
            "192.168.1.10",
            "[::1]:25565",
        )
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ServerAddressError):
                    parse_server_address(value)

    async def test_public_dns_results_are_allowed(self):
        result = [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("8.8.8.8", 25565),
            )
        ]
        with patch.object(socket, "getaddrinfo", return_value=result):
            await ensure_public_endpoint("mc.example.com", 25565)

    async def test_any_private_dns_result_rejects_domain(self):
        result = [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("8.8.8.8", 25565),
            ),
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("10.0.0.8", 25565),
            ),
        ]
        with patch.object(socket, "getaddrinfo", return_value=result):
            with self.assertRaisesRegex(ServerAddressError, r"非公网"):
                await ensure_public_endpoint("mixed.example.com", 25565)


if __name__ == "__main__":
    unittest.main()
