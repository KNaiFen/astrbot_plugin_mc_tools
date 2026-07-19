import unittest

from script.server_match import (
    MAX_AMBIGUOUS_MATCHES,
    find_server_matches,
    format_ambiguous_server_match,
)


class ServerMatchTests(unittest.TestCase):
    def setUp(self):
        self.servers = {
            "2": {"id": 2, "name": "生存十四号服"},
            "14": {"id": 14, "name": "十四号服"},
            "15": {"id": 15, "name": "十四号备服"},
        }

    def test_id_wins_over_name_matches_and_accepts_zero_padding(self):
        self.assertEqual(find_server_matches(self.servers, "014"), [self.servers["14"]])

    def test_literal_exact_name_wins_over_other_substrings(self):
        servers = {
            **self.servers,
            "16": {"id": 16, "name": "十四"},
        }

        self.assertEqual(find_server_matches(servers, "十四"), [servers["16"]])

    def test_casefolded_exact_name_wins_over_broader_substring(self):
        servers = {
            "1": {"id": 1, "name": "Survival"},
            "2": {"id": 2, "name": "Survival Backup"},
        }

        self.assertEqual(find_server_matches(servers, "survival"), [servers["1"]])

    def test_unique_substring_can_match_anywhere_in_name(self):
        self.assertEqual(find_server_matches(self.servers, "生存十"), [self.servers["2"]])

    def test_numeric_without_matching_id_can_match_name_fragment(self):
        servers = {
            "2": {"id": 2, "name": "节点14号服"},
        }

        self.assertEqual(find_server_matches(servers, "14"), [servers["2"]])

    def test_multiple_substrings_are_returned_in_id_order(self):
        self.assertEqual(
            find_server_matches(self.servers, "十四号"),
            [self.servers["2"], self.servers["14"], self.servers["15"]],
        )

    def test_casefolded_duplicate_exact_names_remain_ambiguous(self):
        servers = {
            "9": {"id": 9, "name": "SURVIVAL"},
            "3": {"id": 3, "name": "Survival"},
        }

        self.assertEqual(
            find_server_matches(servers, "survival"),
            [servers["3"], servers["9"]],
        )

    def test_empty_query_does_not_match_every_server(self):
        self.assertEqual(find_server_matches(self.servers, "  \t  "), [])

    def test_ambiguous_message_caps_and_counts_candidates(self):
        matches = [
            {"id": index, "name": f"十四号服{index}"}
            for index in range(MAX_AMBIGUOUS_MATCHES + 2, 0, -1)
        ]

        message = format_ambiguous_server_match(" 十四 ", matches)

        self.assertIn("名称“十四”匹配到多个服务器", message)
        self.assertIn("[1]十四号服1", message)
        self.assertIn(f"[{MAX_AMBIGUOUS_MATCHES}]十四号服{MAX_AMBIGUOUS_MATCHES}", message)
        self.assertNotIn(f"[{MAX_AMBIGUOUS_MATCHES + 1}]", message)
        self.assertIn("另有 2 个匹配结果未显示", message)


if __name__ == "__main__":
    unittest.main()
