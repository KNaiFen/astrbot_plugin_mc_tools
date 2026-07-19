import unittest

from script.player_notifications import (
    PlayerChange,
    PlayerNotificationState,
    complete_player_names,
    detect_player_changes,
    format_player_changes,
)


class PlayerNotificationTests(unittest.TestCase):
    def test_complete_names_require_explicit_matching_detail(self):
        self.assertEqual(
            complete_player_names(
                {
                    "players_complete": True,
                    "players_list": [" Alice ", "Bob"],
                },
                2,
            ),
            frozenset({"Alice", "Bob"}),
        )
        self.assertIsNone(
            complete_player_names(
                {
                    "players_complete": False,
                    "players_list": ["Alice"],
                },
                1,
            )
        )
        self.assertIsNone(
            complete_player_names(
                {
                    "players_complete": True,
                    "players_list": ["Alice"],
                },
                2,
            )
        )

    def test_complete_snapshots_report_named_set_difference(self):
        previous = PlayerNotificationState(
            host="server.example.com",
            online_count=2,
            players=frozenset({"Alice", "Bob"}),
        )

        changes = detect_player_changes(
            previous,
            host="server.example.com",
            online_count=3,
            players=frozenset({"Bob", "carol", "Dave"}),
            server_id=9,
            server_name="九号服",
        )

        self.assertEqual(
            format_player_changes(changes),
            "「carol」进入了「九号服」\n"
            "「Dave」进入了「九号服」\n"
            "「Alice」退出了「九号服」",
        )

    def test_incomplete_snapshot_reports_anonymous_net_change(self):
        previous = PlayerNotificationState(
            host="server.example.com",
            online_count=1,
            players=frozenset({"Alice"}),
        )

        changes = detect_player_changes(
            previous,
            host="server.example.com",
            online_count=3,
            players=None,
            server_id=9,
            server_name="九号服",
        )

        self.assertEqual(
            format_player_changes(changes),
            "一名匿名玩家进入了「九号服」\n"
            "一名匿名玩家进入了「九号服」",
        )
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].count, 2)

    def test_large_anonymous_delta_is_capped_without_expanding_event_list(self):
        previous = PlayerNotificationState(
            host="server.example.com",
            online_count=0,
            players=None,
        )

        changes = detect_player_changes(
            previous,
            host="server.example.com",
            online_count=1_000_000,
            players=None,
            server_id=9,
            server_name="九号服",
        )
        lines = format_player_changes(changes).splitlines()

        self.assertEqual(len(changes), 1)
        self.assertEqual(len(lines), 101)
        self.assertEqual(lines[-1], "另有 999900 条玩家进出变动未逐条显示")

    def test_same_count_or_changed_host_does_not_report(self):
        previous = PlayerNotificationState(
            host="old.example.com",
            online_count=2,
            players=frozenset({"Alice", "Bob"}),
        )

        for host, count in (
            ("old.example.com", 2),
            ("new.example.com", 3),
        ):
            with self.subTest(host=host, count=count):
                self.assertEqual(
                    detect_player_changes(
                        previous,
                        host=host,
                        online_count=count,
                        players=None,
                        server_id=9,
                        server_name="九号服",
                    ),
                    [],
                )

    def test_message_is_sorted_and_capped(self):
        changes = [
            PlayerChange(14, "十四号服", False, f"Player{index:03d}")
            for index in range(105)
        ] + [PlayerChange(9, "九号服", True, "Alice")]

        message = format_player_changes(changes)
        lines = message.splitlines()

        self.assertEqual(lines[0], "「Alice」进入了「九号服」")
        self.assertEqual(len(lines), 101)
        self.assertEqual(lines[-1], "另有 6 条玩家进出变动未逐条显示")


if __name__ == "__main__":
    unittest.main()
