import unittest

from script.mcdata_args import (
    DAY_SECONDS,
    DEFAULT_DURATION_SECONDS,
    HOUR_SECONDS,
    RangeParseError,
    parse_duration,
    parse_mcdata_arguments,
)


class McDataArgumentTests(unittest.TestCase):
    def setUp(self):
        self.servers = {
            "9": {"id": 9, "name": "九号服"},
            "12": {"id": 12, "name": "十二号服"},
        }

    def test_default_is_twenty_four_hours(self):
        request = parse_mcdata_arguments(None, None, self.servers)
        self.assertIsNone(request.identifier)
        self.assertEqual(request.duration.seconds, DEFAULT_DURATION_SECONDS)

    def test_legacy_number_and_explicit_hour_unit(self):
        legacy = parse_mcdata_arguments("9", "168", self.servers)
        explicit = parse_mcdata_arguments("9", "7h", self.servers)

        self.assertEqual(legacy.identifier, "9")
        self.assertEqual(legacy.duration.seconds, 168 * HOUR_SECONDS)
        self.assertEqual(explicit.identifier, "9")
        self.assertEqual(explicit.duration.seconds, 7 * HOUR_SECONDS)

    def test_day_unit_and_uppercase_units(self):
        days = parse_mcdata_arguments("9", "7d", self.servers)
        upper_hours = parse_mcdata_arguments("9", "7H", self.servers)
        upper_days = parse_mcdata_arguments("9", "7D", self.servers)

        self.assertEqual(days.duration.seconds, 7 * DAY_SECONDS)
        self.assertEqual(upper_hours.duration.seconds, 7 * HOUR_SECONDS)
        self.assertEqual(upper_days.duration.seconds, 7 * DAY_SECONDS)

    def test_single_duration_targets_all_servers(self):
        request = parse_mcdata_arguments("7d", None, self.servers)
        self.assertIsNone(request.identifier)
        self.assertEqual(request.duration.seconds, 7 * DAY_SECONDS)

    def test_single_numeric_id_wins_otherwise_it_is_hours(self):
        server_request = parse_mcdata_arguments("9", None, self.servers)
        padded_server_request = parse_mcdata_arguments("09", None, self.servers)
        all_request = parse_mcdata_arguments("168", None, self.servers)

        self.assertEqual(server_request.identifier, "9")
        self.assertEqual(padded_server_request.identifier, "9")
        self.assertEqual(server_request.duration.seconds, DEFAULT_DURATION_SECONDS)
        self.assertIsNone(all_request.identifier)
        self.assertEqual(all_request.duration.seconds, 168 * HOUR_SECONDS)

    def test_server_name_with_range_is_supported(self):
        request = parse_mcdata_arguments("九号服", "30d", self.servers)
        self.assertEqual(request.identifier, "九号服")
        self.assertEqual(request.duration.seconds, 30 * DAY_SECONDS)

    def test_maximum_is_ten_years_3650_days(self):
        self.assertEqual(parse_duration("365d").seconds, 365 * DAY_SECONDS)
        self.assertEqual(parse_duration("3650d").seconds, 3650 * DAY_SECONDS)
        self.assertEqual(parse_duration("87600h").seconds, 3650 * DAY_SECONDS)
        with self.assertRaisesRegex(RangeParseError, "不能超过 3650 天"):
            parse_duration("3651d")
        with self.assertRaisesRegex(RangeParseError, "不能超过 3650 天"):
            parse_duration("87601")

    def test_invalid_or_non_positive_range_is_rejected(self):
        for value in ("0", "-1h", "1.5d", "7w", ""):
            with self.subTest(value=value):
                with self.assertRaises(RangeParseError):
                    parse_duration(value)


if __name__ == "__main__":
    unittest.main()
