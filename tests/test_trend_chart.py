import base64
import io
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from script.trend_chart import (
    AXIS_CANDIDATE_COUNT,
    BUNDLED_FONT_PATH,
    CURVE,
    UNREACHABLE_LANE_HEIGHT,
    TrendSeriesPoint,
    _load_font,
    aggregate_history_max,
    build_day_divider_timestamps,
    build_target_timestamps,
    calculate_query_interval,
    format_axis_timestamp,
    filter_points_in_gaps,
    generate_trend_chart_image,
    max_data_points_for_width,
    normalize_gap_ranges,
    select_marker_points,
    select_time_labels,
    should_show_points,
    split_series_on_gaps,
)


SHANGHAI = ZoneInfo("Asia/Shanghai")


def is_unreachable_pixel(pixel):
    red, green, blue = pixel
    return red >= 120 and red >= green + 35 and red >= blue + 35


class TrendChartTests(unittest.TestCase):
    def test_bundled_open_source_font_is_loaded(self):
        font = _load_font(18)

        self.assertTrue(BUNDLED_FONT_PATH.is_file())
        self.assertEqual(BUNDLED_FONT_PATH.resolve(), Path(font.path).resolve())
        self.assertGreater(font.getlength("测试服务器"), 0)

    def test_axis_candidates_are_twenty_one_equal_points_with_endpoints(self):
        targets = build_target_timestamps(100, 2100)

        self.assertEqual(len(targets), AXIS_CANDIDATE_COUNT)
        self.assertEqual(targets[0], 100)
        self.assertEqual(targets[-1], 2100)
        self.assertTrue(
            all(
                targets[index + 1] - targets[index] == 100
                for index in range(AXIS_CANDIDATE_COUNT - 1)
            )
        )

    def test_day_dividers_use_shanghai_midnights_for_two_to_eight_days(self):
        start = int(datetime(2026, 1, 30, 12, tzinfo=SHANGHAI).timestamp())

        two_days = build_day_divider_timestamps(start, start + 2 * 24 * 3600)
        eight_days = build_day_divider_timestamps(start, start + 8 * 24 * 3600)

        self.assertEqual(
            [datetime.fromtimestamp(value, SHANGHAI) for value in two_days],
            [
                datetime(2026, 1, 31, 0, tzinfo=SHANGHAI),
                datetime(2026, 2, 1, 0, tzinfo=SHANGHAI),
            ],
        )
        self.assertEqual(len(eight_days), 8)
        self.assertEqual(
            datetime.fromtimestamp(eight_days[-1], SHANGHAI),
            datetime(2026, 2, 7, 0, tzinfo=SHANGHAI),
        )
        self.assertEqual(
            build_day_divider_timestamps(start, start + 2 * 24 * 3600 - 1),
            [],
        )
        self.assertEqual(
            build_day_divider_timestamps(start, start + 8 * 24 * 3600 + 1),
            [],
        )

    def test_day_dividers_strictly_exclude_window_edges(self):
        start = int(datetime(2026, 2, 1, 0, tzinfo=SHANGHAI).timestamp())
        end = start + 2 * 24 * 3600

        self.assertEqual(
            build_day_divider_timestamps(start, end),
            [int(datetime(2026, 2, 2, 0, tzinfo=SHANGHAI).timestamp())],
        )

    def test_query_interval_uses_plot_width_and_nice_steps(self):
        max_points = max_data_points_for_width(1000)

        self.assertEqual(max_points, 890)
        self.assertEqual(calculate_query_interval(24 * 3600), 2 * 60)
        self.assertEqual(calculate_query_interval(7 * 24 * 3600), 15 * 60)
        self.assertEqual(calculate_query_interval(365 * 24 * 3600), 12 * 3600)
        self.assertLessEqual(
            (24 * 3600 + calculate_query_interval(24 * 3600) - 1)
            // calculate_query_interval(24 * 3600),
            max_points,
        )

    def test_display_buckets_use_maximum_and_are_not_limited_to_axis_labels(self):
        history = [
            (minute * 60, minute % 7, 1)
            for minute in range(60)
        ]
        one_minute = aggregate_history_max(
            history,
            0,
            3600,
            interval_seconds=60,
        )
        five_minutes = aggregate_history_max(
            history,
            0,
            3600,
            interval_seconds=5 * 60,
        )

        self.assertEqual(len(one_minute), 60)
        self.assertGreater(len(one_minute), AXIS_CANDIDATE_COUNT)
        self.assertEqual(len(five_minutes), 12)
        self.assertEqual(
            [point.count for point in five_minutes[:3]],
            [4, 6, 6],
        )

    def test_long_sampling_gap_creates_curve_break(self):
        history = [
            *((minute * 60, minute % 4, 1) for minute in range(11)),
            *((7200 + minute * 60, minute % 5, 1) for minute in range(11)),
        ]
        series = aggregate_history_max(
            history,
            0,
            8000,
            interval_seconds=60,
        )
        runs = split_series_on_gaps(series)

        self.assertEqual([len(run) for run in runs], [11, 11])

    def test_explicit_twenty_nine_minute_gap_breaks_coarse_old_series(self):
        series = [
            TrendSeriesPoint(
                timestamp=15 * 60 + index * 30 * 60,
                count=index % 5,
                resolution_minutes=30,
            )
            for index in range(8)
        ]
        gaps = normalize_gap_ranges(
            [(60 * 60, 60 * 60 + 29 * 60)],
            start_time=0,
            end_time=4 * 60 * 60,
        )
        visible = filter_points_in_gaps(series, gaps)

        inferred_runs = split_series_on_gaps(
            visible,
        )
        explicit_runs = split_series_on_gaps(
            visible,
            explicit_gaps=gaps,
        )

        self.assertEqual(gaps, [(3600, 5340)])
        self.assertNotIn(4500, {point.timestamp for point in visible})
        self.assertEqual(len(inferred_runs), 2)
        self.assertEqual(len(explicit_runs), 2)

    def test_gap_ranges_clip_open_intervals_and_merge_adjacent_ranges(self):
        gaps = normalize_gap_ranges(
            [(-60, 60), (60, 120), (200, None), (400, None)],
            start_time=0,
            end_time=300,
        )

        self.assertEqual(gaps, [(0, 120), (200, 300)])

    def test_legacy_hourly_observations_are_isolated(self):
        legacy_hourly = [
            (300 + index * 3600, index % 10, 10)
            for index in range(24)
        ]
        series = aggregate_history_max(
            legacy_hourly,
            0,
            24 * 3600,
            interval_seconds=2 * 60,
        )
        runs = split_series_on_gaps(series)

        self.assertEqual(len(series), 24)
        self.assertEqual(len(runs), 24)
        self.assertTrue(all(len(run) == 1 for run in runs))

    def test_contiguous_bucket_coverage_stays_connected(self):
        for resolution_minutes in (1, 10, 30, 60):
            resolution_seconds = resolution_minutes * 60
            series = [
                TrendSeriesPoint(
                    timestamp=resolution_seconds // 2 + index * resolution_seconds,
                    count=index,
                    resolution_minutes=resolution_minutes,
                )
                for index in range(4)
            ]

            with self.subTest(resolution_minutes=resolution_minutes):
                self.assertEqual(split_series_on_gaps(series), [series])

    def test_missing_complete_bucket_breaks_curve(self):
        series = [
            TrendSeriesPoint(timestamp=300, count=2, resolution_minutes=10),
            TrendSeriesPoint(timestamp=1500, count=3, resolution_minutes=10),
        ]

        self.assertEqual(split_series_on_gaps(series), [[series[0]], [series[1]]])

    def test_touching_mixed_resolution_buckets_stay_connected(self):
        series = [
            TrendSeriesPoint(timestamp=300, count=2, resolution_minutes=10),
            TrendSeriesPoint(timestamp=1500, count=3, resolution_minutes=30),
        ]

        self.assertEqual(split_series_on_gaps(series), [series])

    def test_point_markers_follow_pixel_density(self):
        self.assertTrue(should_show_points(40, 890))
        self.assertFalse(should_show_points(500, 890))

    def test_collinear_middle_markers_are_hidden_but_turns_remain(self):
        series = aggregate_history_max(
            [
                (index * 60, count, 1)
                for index, count in enumerate((2, 2, 2, 2, 5, 8, 11, 9))
            ],
            0,
            8 * 60,
            interval_seconds=60,
        )

        markers = select_marker_points(series, show_all_points=True)

        self.assertEqual(
            [(point.timestamp, point.count) for point in markers],
            [(30, 2), (210, 2), (390, 11), (450, 9)],
        )
        self.assertEqual(
            select_marker_points(series, show_all_points=False),
            [],
        )
        self.assertEqual(
            select_marker_points(series[:1], show_all_points=False),
            series[:1],
        )

    def test_axis_time_uses_shanghai_timezone_and_range_specific_format(self):
        epoch = 0
        self.assertEqual(format_axis_timestamp(epoch, 24 * 3600), "01-01 08:00")
        self.assertEqual(format_axis_timestamp(epoch, 30 * 24 * 3600), "01-01")

    def test_greedy_labels_keep_edges_and_do_not_overlap_across_month(self):
        start = int(datetime(2026, 1, 30, 12, tzinfo=SHANGHAI).timestamp())
        end = int(datetime(2026, 2, 2, 12, tzinfo=SHANGHAI).timestamp())
        timestamps = build_target_timestamps(start, end)
        positions = [80 + index * 44 for index in range(AXIS_CANDIDATE_COUNT)]
        image = Image.new("RGB", (1000, 120))
        draw = ImageDraw.Draw(image)
        labels = select_time_labels(
            timestamps,
            positions,
            duration_seconds=end - start,
            draw=draw,
            font=_load_font(12),
            left_bound=80,
            right_bound=960,
            min_gap=12,
        )

        self.assertEqual(labels[0].index, 0)
        self.assertEqual(labels[-1].index, AXIS_CANDIDATE_COUNT - 1)
        self.assertIn("01-30", labels[0].text)
        self.assertIn("02-02", labels[-1].text)
        for previous, following in zip(labels, labels[1:]):
            self.assertLessEqual(previous.right + 12, following.left)

    def test_long_range_axis_does_not_repeat_same_day_label(self):
        start = int(datetime(2026, 1, 1, 0, tzinfo=SHANGHAI).timestamp())
        end = start + 10 * 24 * 3600
        timestamps = build_target_timestamps(start, end)
        positions = [80 + index * 44 for index in range(AXIS_CANDIDATE_COUNT)]
        image = Image.new("RGB", (1000, 120))
        draw = ImageDraw.Draw(image)

        labels = select_time_labels(
            timestamps,
            positions,
            duration_seconds=end - start,
            draw=draw,
            font=_load_font(12),
            left_bound=80,
            right_bound=960,
            min_gap=12,
        )

        texts = [label.text for label in labels]
        self.assertEqual(len(texts), len(set(texts)))

    def test_png_is_decodable_nonempty_and_has_expected_dimensions(self):
        start = int(datetime(2026, 7, 18, 12, tzinfo=SHANGHAI).timestamp())
        end = start + 24 * 3600
        history = [
            (start + hour * 3600, (hour * 3) % 17)
            for hour in range(25)
        ]

        encoded = generate_trend_chart_image(
            history,
            "测试服务器",
            start_time=start,
            end_time=end,
            range_label="24 小时",
        )
        payload = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(payload))
        image.load()

        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (1000, 520))
        self.assertGreater(len(payload), 10_000)
        self.assertLess(len(encoded.encode("ascii")), 64 * 1024)
        self.assertEqual(image.mode, "P")
        self.assertIsNotNone(image.getbbox())
        self.assertGreater(len(image.getcolors(maxcolors=1_000_000)), 20)

    def test_unreachable_lane_separates_zero_and_keeps_subpixel_gap_visible(self):
        start = int(datetime(2026, 7, 12, 12, tzinfo=SHANGHAI).timestamp())
        end = start + 7 * 24 * 3600
        history = [
            (start + 5 * 60 + index * 10 * 60, 0, 10)
            for index in range(7 * 24 * 6)
        ]
        gap_start = start + 2 * 24 * 3600 + 3600
        tiny_gap_start = start + 5 * 24 * 3600 + 12_345

        encoded = generate_trend_chart_image(
            history,
            "测试服务器",
            start_time=start,
            end_time=end,
            range_label="7 天",
            interval_seconds=15 * 60,
            gap_ranges=[
                (gap_start, gap_start + 29 * 60),
                (tiny_gap_start, tiny_gap_start + 30),
            ],
        )
        image = Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGB")

        def near_color(pixel, expected):
            return all(
                abs(actual - target) <= 45
                for actual, target in zip(pixel, expected)
            )

        red_x_positions = sorted(
            {
                x
                for y in range(image.height - 80, image.height - 60)
                for x in range(100, image.width - 30)
                if is_unreachable_pixel(image.getpixel((x, y)))
            }
        )
        red_groups = sum(
            following > previous + 1
            for previous, following in zip(red_x_positions, red_x_positions[1:])
        ) + bool(red_x_positions)
        green_rows = [
            y
            for y in range(110, image.height - 60)
            for x in range(100, image.width - 30)
            if near_color(image.getpixel((x, y)), CURVE)
        ]

        self.assertGreaterEqual(red_groups, 2)
        self.assertTrue(green_rows)
        self.assertGreaterEqual(
            image.height - 70 - max(green_rows),
            UNREACHABLE_LANE_HEIGHT - 4,
        )

    def test_two_day_png_contains_dashed_midnight_dividers(self):
        start = int(datetime(2026, 1, 30, 12, tzinfo=SHANGHAI).timestamp())
        end = start + 2 * 24 * 3600
        encoded = generate_trend_chart_image(
            [],
            "测试服务器",
            start_time=start,
            end_time=end,
            range_label="2 天",
        )
        image = Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGB")

        for timestamp in build_day_divider_timestamps(start, end):
            expected_x = round(78 + 890 * (timestamp - start) / (end - start))
            red_rows = {
                y
                for x in range(expected_x - 2, expected_x + 3)
                for y in range(112, image.height - 70)
                if is_unreachable_pixel(image.getpixel((x, y)))
            }
            self.assertGreater(len(red_rows), 30)
            self.assertLess(len(red_rows), image.height - 182)

    def test_open_unreachable_interval_renders_without_population_points(self):
        start = int(datetime(2026, 7, 18, 12, tzinfo=SHANGHAI).timestamp())
        end = start + 24 * 3600

        encoded = generate_trend_chart_image(
            [],
            "测试服务器",
            start_time=start,
            end_time=end,
            range_label="24 小时",
            gap_ranges=[(start + 3600, None)],
        )
        payload = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(payload)).convert("RGB")
        red_pixels = sum(
            is_unreachable_pixel(image.getpixel((x, y)))
            for y in range(image.height - 80, image.height - 60)
            for x in range(100, image.width - 30)
        )

        self.assertGreater(red_pixels, 100)
        self.assertLess(len(encoded.encode("ascii")), 64 * 1024)


if __name__ == "__main__":
    unittest.main()
