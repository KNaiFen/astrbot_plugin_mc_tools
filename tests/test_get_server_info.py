import types
import unittest
from unittest.mock import AsyncMock, patch

from script import get_server_info


def fake_status(*, online=3, players=("Bob", "alice", "Bob")):
    sample = [types.SimpleNamespace(name=name) for name in players]
    return types.SimpleNamespace(
        players=types.SimpleNamespace(online=online, sample=sample),
    )


class ServerInfoTests(unittest.IsolatedAsyncioTestCase):
    async def query(
        self,
        host,
        *,
        include_players,
        online=3,
        players=("Bob", "alice", "Bob"),
    ):
        server = types.SimpleNamespace(
            address=types.SimpleNamespace(host="8.8.8.8", port=25565),
            async_status=AsyncMock(
                return_value=fake_status(online=online, players=players)
            ),
        )
        with patch.object(
            get_server_info.JavaServer,
            "async_lookup",
            AsyncMock(return_value=server),
        ) as lookup:
            result = await get_server_info.get_server_status(
                host,
                include_players=include_players,
            )
        lookup.assert_awaited_once_with(host)
        server.async_status.assert_awaited_once_with()
        return result

    async def test_lightweight_status_skips_player_detail_requests(self):
        with patch.object(
            get_server_info,
            "fetch_players_names",
            AsyncMock(),
        ) as fetch_players:
            result = await self.query(
                get_server_info.CSU_HOST,
                include_players=False,
            )

        self.assertEqual(
            result,
            {
                "plays_online": 3,
                "players_list": [],
                "players_complete": False,
            },
        )
        fetch_players.assert_not_awaited()

    async def test_default_detail_mode_returns_sorted_unique_sample(self):
        result = await self.query("example.com", include_players=True)

        self.assertEqual(result["plays_online"], 3)
        self.assertEqual(result["players_list"], ["alice", "Bob"])
        self.assertFalse(result["players_complete"])

    async def test_detail_marks_only_full_unique_player_list_complete(self):
        result = await self.query(
            "example.com",
            include_players=True,
            online=2,
        )

        self.assertEqual(result["players_list"], ["alice", "Bob"])
        self.assertTrue(result["players_complete"])

    async def test_auxiliary_player_failure_does_not_hide_core_status(self):
        with patch.object(
            get_server_info,
            "fetch_players_names",
            AsyncMock(side_effect=RuntimeError("map unavailable")),
        ):
            result = await self.query(
                get_server_info.CSU_HOST,
                include_players=True,
            )

        self.assertEqual(result["plays_online"], 3)
        self.assertEqual(result["players_list"], ["alice", "Bob"])
        self.assertFalse(result["players_complete"])


if __name__ == "__main__":
    unittest.main()
