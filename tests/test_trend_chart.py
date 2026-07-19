import base64
import io
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from script.trend_chart import (
    BUNDLED_FONT_PATH,
    TARGET_POINT_COUNT,
    _load_font,
    _monotone_curve_points,
    build_target_timestamps,
    format_axis_timestamp,
    generate_trend_chart_image,
    resample_nearest,
    select_time_labels,
)


SHANGHAI = ZoneInfo("Asia/Shanghai")


class TrendChartTests(unittest.TestCase):
    def test_bundled_open_source_font_is_loaded(self):
        font = _load_font(18)

        self.assertTrue(BUNDLED_FONT_PATH.is_file())
        self.assertEqual(BUNDLED_FONT_PATH.resolve(), Path(font.path).resolve())
        self.assertGreater(font.getlength("测试服务器"), 0)

    def test_target_timestamps_are_twenty_one_equal_points_with_endpoints(self):
        targets = build_target_timestamps(100, 2100)

        self.assertEqual(len(targets), TARGET_POINT_COUNT)
        self.assertEqual(targets[0], 100)
        self.assertEqual(targets[-1], 2100)
        self.assertTrue(
            all(
                targets[index + 1] - targets[index] == 100
                for index in range(TARGET_POINT_COUNT - 1)
            )
        )

    def test_nearest_point_is_selected_and_distant_values_leave_gaps(self):
        sampled = resample_nearest(
            [(0, 1), (21, 3), (100, 7)],
            0,
            200,
        )

        self.assertEqual(len(sampled), TARGET_POINT_COUNT)
        self.assertEqual(sampled[2].target_timestamp, 20)
        self.assertEqual(sampled[2].source_timestamp, 21)
        self.assertEqual(sampled[2].count, 3)
        self.assertIsNone(sampled[4].count)
        self.assertEqual(sampled[10].count, 7)

    def test_short_window_uses_each_ten_minute_bucket_only_once(self):
        history = [
            (300 + index * 600, index, 10)
            for index in range(7)
        ]

        sampled = resample_nearest(history, 0, 3600)
        valid = [point for point in sampled if point.count is not None]

        self.assertEqual(len(valid), 7)
        self.assertEqual(
            len({point.source_timestamp for point in valid}),
            len(valid),
        )
        self.assertEqual({point.segment_id for point in valid}, {0})

    def test_missing_database_bucket_creates_real_curve_break(self):
        history = [
            (300, 1, 10),
            (900, 2, 10),
            (2100, 4, 10),
            (2700, 5, 10),
        ]

        sampled = resample_nearest(history, 0, 3600)
        segment_ids = [
            point.segment_id
            for point in sampled
            if point.count is not None
        ]

        self.assertEqual(segment_ids, [0, 0, 1, 1])

    def test_downsampling_keeps_eligible_source_segments_connected(self):
        history = [
            (index * 1800 + 900, index % 10, 30)
            for index in range(7 * 48)
        ]

        sampled = resample_nearest(history, 0, 7 * 24 * 3600)
        valid = [point for point in sampled if point.count is not None]

        self.assertEqual(len(valid), TARGET_POINT_COUNT)
        self.assertEqual({point.segment_id for point in valid}, {0})

        legacy_hourly = [
            (300 + index * 3600, index % 10, 10)
            for index in range(24)
        ]
        legacy_sampled = resample_nearest(legacy_hourly, 0, 24 * 3600)
        legacy_valid = [
            point for point in legacy_sampled if point.count is not None
        ]

        self.assertGreater(len(legacy_valid), 2)
        self.assertEqual({point.segment_id for point in legacy_valid}, {0})

    def test_monotone_curve_never_overshoots_adjacent_values(self):
        source = [(0.0, 0.0), (10.0, 100.0), (20.0, 90.0), (30.0, 200.0)]
        curve = _monotone_curve_points(source)

        self.assertEqual(len(curve), (len(source) - 1) * 32 + 1)

        for x, y in curve:
            segment = min(2, int(x // 10))
            low, high = sorted((source[segment][1], source[segment + 1][1]))
            self.assertGreaterEqual(y, low)
            self.assertLessEqual(y, high)

    def test_axis_time_uses_shanghai_timezone_and_range_specific_format(self):
        epoch = 0
        self.assertEqual(format_axis_timestamp(epoch, 24 * 3600), "01-01 08:00")
        self.assertEqual(format_axis_timestamp(epoch, 30 * 24 * 3600), "01-01")

    def test_greedy_labels_keep_edges_and_do_not_overlap_across_month(self):
        start = int(datetime(2026, 1, 30, 12, tzinfo=SHANGHAI).timestamp())
        end = int(datetime(2026, 2, 2, 12, tzinfo=SHANGHAI).timestamp())
        timestamps = build_target_timestamps(start, end)
        positions = [80 + index * 44 for index in range(TARGET_POINT_COUNT)]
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
        self.assertEqual(labels[-1].index, TARGET_POINT_COUNT - 1)
        self.assertIn("01-30", labels[0].text)
        self.assertIn("02-02", labels[-1].text)
        for previous, following in zip(labels, labels[1:]):
            self.assertLessEqual(previous.right + 12, following.left)

    def test_long_range_axis_does_not_repeat_same_day_label(self):
        start = int(datetime(2026, 1, 1, 0, tzinfo=SHANGHAI).timestamp())
        end = start + 10 * 24 * 3600
        timestamps = build_target_timestamps(start, end)
        positions = [80 + index * 44 for index in range(TARGET_POINT_COUNT)]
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


if __name__ == "__main__":
    unittest.main()
