import base64
import io
import math
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from script.trend_chart import (
    AVG_COLOR,
    AXIS_CANDIDATE_COUNT,
    BUNDLED_FONT_PATH,
    CANVAS_BG,
    CARD_BG,
    DAY_BAND_BG,
    DAY_DIVIDER,
    DEFAULT_CHART_HEIGHT,
    DEFAULT_CHART_WIDTH,
    PEAK_COLOR,
    PLOT_BOTTOM_PADDING_PIXELS,
    PLOT_LEFT_PIXELS,
    PLOT_RIGHT_PADDING_PIXELS,
    SOFT_Y_FLOOR,
    STATUS_ONLINE,
    STATUS_STRIP_GAP,
    STATUS_STRIP_HEIGHT,
    TrendSeriesPoint,
    _draw_top_rounded_rect,
    _load_font,
    aggregate_history_max,
    build_day_divider_timestamps,
    build_natural_time_ticks,
    build_target_timestamps,
    build_time_band_dividers,
    calculate_capsule_bar_interval,
    calculate_query_interval,
    detect_mixed_sparse_annotations,
    filter_points_in_gaps,
    format_active_duration,
    format_axis_timestamp,
    generate_trend_chart_image,
    max_data_points_for_width,
    nice_y_ticks,
    normalize_gap_ranges,
    select_chart_mode,
    select_marker_points,
    select_time_labels,
    should_show_points,
    split_series_on_gaps,
    time_band_label,
)


SHANGHAI = ZoneInfo("Asia/Shanghai")


def is_unreachable_pixel(pixel):
    red, green, blue = pixel
    return red >= 140 and red >= green + 40 and red >= blue + 40


def near_color(pixel, expected, tolerance=35):
    return all(
        abs(actual - target) <= tolerance
        for actual, target in zip(pixel, expected)
    )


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

    def test_time_band_dividers_cover_day_week_month_and_year_tiers(self):
        # < 2 天无背景带
        start = int(datetime(2026, 12, 1, 12, tzinfo=SHANGHAI).timestamp())
        self.assertEqual(build_time_band_dividers(start, start + 24 * 3600), [])

        # 2d~8d：跨日带（每日 00:00）
        day_divs = build_time_band_dividers(start, start + 7 * 24 * 3600)
        self.assertEqual(
            day_divs,
            build_day_divider_timestamps(start, start + 7 * 24 * 3600),
        )

        # >8d~8w(56d)：跨周带（每周一 00:00，严格排除窗口首尾）
        monday_start = int(datetime(2026, 11, 2, 0, tzinfo=SHANGHAI).timestamp())
        week_divs_14d = build_time_band_dividers(
            monday_start, monday_start + 14 * 24 * 3600
        )
        self.assertEqual(
            [datetime.fromtimestamp(ts, SHANGHAI) for ts in week_divs_14d],
            [datetime(2026, 11, 9, 0, tzinfo=SHANGHAI)],
        )
        end_30d = int(datetime(2026, 12, 3, 12, tzinfo=SHANGHAI).timestamp())
        week_divs_56d = build_time_band_dividers(
            end_30d - 56 * 24 * 3600, end_30d
        )
        self.assertEqual(len(week_divs_56d), 8)
        self.assertTrue(
            all(
                datetime.fromtimestamp(ts, SHANGHAI).weekday() == 0
                and datetime.fromtimestamp(ts, SHANGHAI).hour == 0
                for ts in week_divs_56d
            )
        )

        # >8w(56d)~1y(365d)：跨月带（每月 1 日 00:00）
        month_divs_60d = build_time_band_dividers(
            end_30d - 60 * 24 * 3600, end_30d
        )
        self.assertEqual(
            [datetime.fromtimestamp(ts, SHANGHAI) for ts in month_divs_60d],
            [
                datetime(2026, 11, 1, 0, tzinfo=SHANGHAI),
                datetime(2026, 12, 1, 0, tzinfo=SHANGHAI),
            ],
        )
        month_divs_365d = build_time_band_dividers(
            end_30d - 365 * 24 * 3600, end_30d
        )
        self.assertEqual(len(month_divs_365d), 12)
        self.assertTrue(
            all(
                datetime.fromtimestamp(ts, SHANGHAI).day == 1
                for ts in month_divs_365d
            )
        )

        # >1y(365d)：跨年带（每年 1 月 1 日 00:00）
        year_divs_2y = build_time_band_dividers(
            end_30d - 730 * 24 * 3600, end_30d
        )
        self.assertEqual(
            [datetime.fromtimestamp(ts, SHANGHAI) for ts in year_divs_2y],
            [
                datetime(2025, 1, 1, 0, tzinfo=SHANGHAI),
                datetime(2026, 1, 1, 0, tzinfo=SHANGHAI),
            ],
        )

        # 周期文字标签与四级区间严格对应
        self.assertIsNone(time_band_label(24 * 3600))
        self.assertEqual(time_band_label(2 * 24 * 3600), "跨日带")
        self.assertEqual(time_band_label(8 * 24 * 3600), "跨日带")
        self.assertEqual(time_band_label(14 * 24 * 3600), "跨周带")
        self.assertEqual(time_band_label(56 * 24 * 3600), "跨周带")
        self.assertEqual(time_band_label(60 * 24 * 3600), "跨月带")
        self.assertEqual(time_band_label(365 * 24 * 3600), "跨月带")
        self.assertEqual(time_band_label(366 * 24 * 3600), "跨年带")

    def test_format_active_duration_promotes_units_cleanly(self):
        self.assertEqual(format_active_duration(0), "0 分钟")
        self.assertEqual(format_active_duration(0.4), "约1分钟")
        self.assertEqual(format_active_duration(25, compact=True), "25分钟")
        self.assertEqual(format_active_duration(59.4, compact=True), "59分钟")
        self.assertEqual(format_active_duration(59.6, compact=True), "1小时")
        self.assertEqual(format_active_duration(150, compact=True), "2.5小时")
        self.assertEqual(format_active_duration(12 * 60, compact=True), "12小时")
        self.assertEqual(format_active_duration(23.6 * 60, compact=True), "1天")
        self.assertEqual(format_active_duration(36 * 60, compact=True), "1.5天")
        self.assertEqual(format_active_duration(84 * 60, compact=True), "3.5天")
        self.assertEqual(format_active_duration(11 * 24 * 60, compact=True), "11天")
        # KPI 阈值 48 小时：36 小时保留小时，48 小时起进位为天
        self.assertEqual(
            format_active_duration(36 * 60, day_threshold_hours=48.0),
            "36 小时",
        )
        self.assertEqual(
            format_active_duration(48 * 60, day_threshold_hours=48.0),
            "2 天",
        )
        self.assertEqual(
            format_active_duration(128 * 24 * 60, day_threshold_hours=48.0),
            "128 天",
        )

    def test_detect_mixed_sparse_annotations_handles_isolated_lull_and_diurnal_control(
        self,
    ):
        end = int(datetime(2026, 12, 3, 12, 0, tzinfo=SHANGHAI).timestamp())
        day = 24 * 3600
        left, right = 140.0, 1920.0
        scale = 2

        def make_x_at(start_ts: int, dur: int):
            return lambda ts: left + (right - left) * (ts - start_ts) / dur

        # 1) 7 天常态活跃（每晚休眠 6 小时）：不应误标稀疏注释
        start_7d = end - 7 * day
        bars_7d = []
        for idx in range(84):
            ts = start_7d + idx * 7200 + 3600
            hod = datetime.fromtimestamp(ts, SHANGHAI).hour
            if 2 <= hod < 8:
                bars_7d.append(
                    TrendSeriesPoint(ts, 0, 120, 0, 0.0, 0.0, 120, True)
                )
            else:
                bars_7d.append(
                    TrendSeriesPoint(ts, 8, 120, 2, 5.0, 120.0, 120, True)
                )
        self.assertEqual(
            detect_mixed_sparse_annotations(
                bars_7d,
                start_time=start_7d,
                end_time=end,
                bar_interval=7200,
                x_at=make_x_at(start_7d, 7 * day),
                left=left,
                right=right,
                bar_w=15.0,
                scale=scale,
            ),
            [],
        )

        # 2) 365 天混密：旺季 + 中段孤立 3.5 天假期 + 末尾连续 12 周低占空稀疏期
        start_365d = end - 365 * day
        week = 7 * day
        bars_365d = []
        for idx in range(52):
            ts = start_365d + idx * week + week // 2
            if idx < 12 or 26 <= idx < 35:
                bars_365d.append(
                    TrendSeriesPoint(ts, 16, 10080, 2, 7.0, 7200.0, 10080, True)
                )
            elif idx == 19:
                bars_365d.append(
                    TrendSeriesPoint(ts, 9, 10080, 0, 3.0, 5040.0, 10080, True)
                )
            elif idx >= 36:
                bars_365d.append(
                    TrendSeriesPoint(ts, 3, 10080, 0, 0.05, 30.0, 10080, True)
                )
            else:
                bars_365d.append(
                    TrendSeriesPoint(ts, 0, 10080, 0, 0.0, 0.0, 10080, True)
                )
        annots_365d = detect_mixed_sparse_annotations(
            bars_365d,
            start_time=start_365d,
            end_time=end,
            bar_interval=week,
            x_at=make_x_at(start_365d, 365 * day),
            left=left,
            right=right,
            bar_w=24.0,
            scale=scale,
        )
        self.assertEqual([a.kind for a in annots_365d], ["isolated", "lull"])
        self.assertEqual(annots_365d[0].text, "9人 · 约3.5天")
        self.assertIn("稀疏期 · 峰3人 · 累计约8小时", annots_365d[1].text)

        # 3) 旧版无统计完整度孤立点不伪造时长
        legacy_bars = [
            *bars_365d[:12],
            TrendSeriesPoint(
                start_365d + 35 * week + week // 2, 6, 10080, stats_complete=False
            ),
        ]
        legacy_annots = detect_mixed_sparse_annotations(
            legacy_bars,
            start_time=start_365d,
            end_time=end,
            bar_interval=week,
            x_at=make_x_at(start_365d, 365 * day),
            left=left,
            right=right,
            bar_w=24.0,
            scale=scale,
        )
        self.assertEqual(len(legacy_annots), 1)
        self.assertEqual(legacy_annots[0].text, "峰值 6人")

    def test_query_interval_uses_plot_width_and_nice_steps(self):
        max_points = max_data_points_for_width(DEFAULT_CHART_WIDTH)

        self.assertEqual(max_points, 916)
        self.assertEqual(max_data_points_for_width(1000), 916)
        self.assertEqual(calculate_query_interval(24 * 3600), 2 * 60)
        self.assertEqual(calculate_query_interval(48 * 3600), 5 * 60)
        self.assertEqual(calculate_query_interval(7 * 24 * 3600), 15 * 60)
        self.assertEqual(calculate_query_interval(30 * 24 * 3600), 60 * 60)
        self.assertEqual(calculate_query_interval(365 * 24 * 3600), 12 * 3600)
        self.assertEqual(calculate_query_interval(3650 * 24 * 3600), 7 * 24 * 3600)
        self.assertLessEqual(
            (24 * 3600 + calculate_query_interval(24 * 3600) - 1)
            // calculate_query_interval(24 * 3600),
            max_points,
        )

    def test_capsule_bar_interval_selects_clean_units_across_all_ranges(self):
        # 统一 24 小时整除/倍数分桶（目标 48~90 根）
        expected_intervals = [
            (7 * 3600, 5 * 60),
            (24 * 3600, 20 * 60),
            (48 * 3600, 60 * 60),
            (3 * 24 * 3600, 60 * 60),
            (7 * 24 * 3600, 2 * 3600),
            (10 * 24 * 3600, 3 * 3600),
            (14 * 24 * 3600, 4 * 3600),
            (15 * 24 * 3600, 4 * 3600),
            (20 * 24 * 3600, 6 * 3600),
            (30 * 24 * 3600, 8 * 3600),
            (45 * 24 * 3600, 12 * 3600),
            (60 * 24 * 3600, 24 * 3600),
            (90 * 24 * 3600, 24 * 3600),
            (180 * 24 * 3600, 2 * 24 * 3600),
            (365 * 24 * 3600, 7 * 24 * 3600),
            (3650 * 24 * 3600, 42 * 24 * 3600),
        ]
        for duration_seconds, expected in expected_intervals:
            with self.subTest(duration_seconds=duration_seconds):
                actual = calculate_capsule_bar_interval(
                    duration_seconds, plot_width_pixels=890
                )
                self.assertEqual(actual, expected)
                # 严格满足整除 24 小时或为 24 小时整数倍，且柱数 <= 90
                day = 24 * 3600
                self.assertTrue(
                    (day % actual == 0) if actual < day else (actual % day == 0)
                )
                self.assertLessEqual(duration_seconds / actual, 90.0)

    def test_nice_y_ticks_applies_soft_floor_for_low_counts(self):
        for low in (0, 1, 2, 3, 4):
            ticks, top = nice_y_ticks(low)
            self.assertEqual(ticks, [0, 1, 2, 3, 4])
            self.assertEqual(top, SOFT_Y_FLOOR)
        self.assertEqual(nice_y_ticks(5), ([0, 1, 2, 3, 4, 5], 5))
        ticks_17, top_17 = nice_y_ticks(17)
        self.assertGreaterEqual(top_17, 17)
        self.assertEqual(ticks_17[0], 0)
        self.assertEqual(ticks_17[-1], top_17)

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

    def test_aggregate_merges_multi_stats_and_propagates_incompleteness(self):
        complete_points = [
            TrendSeriesPoint(
                timestamp=30,
                count=6,
                resolution_minutes=1,
                min_count=2,
                avg_count=4.0,
                active_minutes=1.0,
                weight_minutes=1,
                stats_complete=True,
            ),
            TrendSeriesPoint(
                timestamp=90,
                count=0,
                resolution_minutes=1,
                min_count=0,
                avg_count=0.0,
                active_minutes=0.0,
                weight_minutes=1,
                stats_complete=True,
            ),
        ]
        merged = aggregate_history_max(
            complete_points,
            0,
            300,
            interval_seconds=300,
        )
        self.assertEqual(len(merged), 1)
        self.assertTrue(merged[0].stats_complete)
        self.assertEqual(merged[0].count, 6)
        self.assertEqual(merged[0].min_count, 0)
        self.assertAlmostEqual(merged[0].avg_count, 2.0)
        self.assertAlmostEqual(merged[0].active_minutes, 1.0)
        self.assertEqual(merged[0].weight_minutes, 2)

        mixed = aggregate_history_max(
            [*complete_points, (150, 3, 1)],
            0,
            300,
            interval_seconds=300,
        )
        self.assertFalse(mixed[0].stats_complete)
        self.assertIsNone(mixed[0].avg_count)
        self.assertIsNone(mixed[0].active_minutes)

    def test_select_chart_mode_adapts_to_range_sparsity_and_completeness(self):
        # 24 小时短周期 -> 圆角均值柱 + 峰值浮帽
        short_series = [
            TrendSeriesPoint(
                timestamp=index * 120,
                count=3 if index % 5 == 0 else 0,
                resolution_minutes=2,
                min_count=0,
                avg_count=1.5 if index % 5 == 0 else 0.0,
                active_minutes=1.0 if index % 5 == 0 else 0.0,
                weight_minutes=2,
                stats_complete=True,
            )
            for index in range(100)
        ]
        self.assertEqual(
            select_chart_mode(short_series, 24 * 3600, display_interval=120),
            "capsule_bars",
        )

        # 30 天长草服仅 1 次登录 -> 稀疏脉冲柱模式
        sparse_30d = [
            TrendSeriesPoint(
                timestamp=index * 3600,
                count=1 if index == 300 else 0,
                resolution_minutes=60,
                min_count=0,
                avg_count=(5 / 60) if index == 300 else 0.0,
                active_minutes=5.0 if index == 300 else 0.0,
                weight_minutes=60,
                stats_complete=True,
            )
            for index in range(720)
        ]
        self.assertEqual(
            select_chart_mode(sparse_30d, 30 * 24 * 3600, display_interval=3600),
            "sparse_impulse",
        )

        # 7 天常态活跃 + 完整统计 -> 统一胶囊柱
        active_7d = [
            TrendSeriesPoint(
                timestamp=index * 900,
                count=8 if index % 4 != 0 else 0,
                resolution_minutes=15,
                min_count=2 if index % 4 != 0 else 0,
                avg_count=5.0 if index % 4 != 0 else 0.0,
                active_minutes=15.0 if index % 4 != 0 else 0.0,
                weight_minutes=15,
                stats_complete=True,
            )
            for index in range(672)
        ]
        self.assertEqual(
            select_chart_mode(active_7d, 7 * 24 * 3600, display_interval=900),
            "capsule_bars",
        )

        # 365 天全年活跃大服 -> 统一按周胶囊柱，绝不误入稀疏脉冲柱
        yearly_active = [
            TrendSeriesPoint(
                timestamp=index * 12 * 3600,
                count=10 if index % 2 == 0 else 0,
                resolution_minutes=720,
                min_count=0,
                avg_count=4.0 if index % 2 == 0 else 0.0,
                active_minutes=2.0 if index % 2 == 0 else 0.0,
                weight_minutes=6,
                stats_complete=True,
            )
            for index in range(730)
        ]
        self.assertEqual(
            select_chart_mode(
                yearly_active, 365 * 24 * 3600, display_interval=12 * 3600
            ),
            "capsule_bars",
        )

        # 30 天常态活跃 -> 统一按自然日胶囊柱
        active_30d = [
            TrendSeriesPoint(
                timestamp=index * 3600,
                count=8 if index % 4 != 0 else 0,
                resolution_minutes=60,
                min_count=0,
                avg_count=3.0 if index % 4 != 0 else 0.0,
                active_minutes=30.0 if index % 4 != 0 else 0.0,
                weight_minutes=60,
                stats_complete=True,
            )
            for index in range(720)
        ]
        self.assertEqual(
            select_chart_mode(
                active_30d, 30 * 24 * 3600, display_interval=3600
            ),
            "capsule_bars",
        )

        # 7 天常态活跃但全是旧版无均值数据 -> 仍走胶囊柱（仅绘峰值轮廓，不伪造均值）
        legacy_active_7d = [
            TrendSeriesPoint(
                timestamp=index * 900,
                count=8 if index % 4 != 0 else 0,
                resolution_minutes=15,
                stats_complete=False,
            )
            for index in range(672)
        ]
        self.assertEqual(
            select_chart_mode(
                legacy_active_7d, 7 * 24 * 3600, display_interval=900
            ),
            "capsule_bars",
        )

    def test_natural_time_ticks_align_to_clean_shanghai_boundaries(self):
        start_24h = int(datetime(2026, 7, 18, 2, 40, tzinfo=SHANGHAI).timestamp())
        ticks_24h = build_natural_time_ticks(start_24h, start_24h + 24 * 3600)
        self.assertGreaterEqual(len(ticks_24h), 5)
        for ts, _label in ticks_24h:
            dt = datetime.fromtimestamp(ts, SHANGHAI)
            self.assertEqual(dt.minute, 0)
            self.assertEqual(dt.hour % 4, 0)

        start_7d = int(datetime(2026, 7, 11, 2, 40, tzinfo=SHANGHAI).timestamp())
        ticks_7d = build_natural_time_ticks(start_7d, start_7d + 7 * 24 * 3600)
        self.assertEqual(len(ticks_7d), 7)
        for ts, _label in ticks_7d:
            dt = datetime.fromtimestamp(ts, SHANGHAI)
            self.assertEqual((dt.hour, dt.minute), (0, 0))

        start_year = int(datetime(2025, 11, 15, 0, 0, tzinfo=SHANGHAI).timestamp())
        ticks_year = build_natural_time_ticks(
            start_year, start_year + 365 * 24 * 3600
        )
        self.assertTrue(any("2026-01" in label for _ts, label in ticks_year))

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

        inferred_runs = split_series_on_gaps(visible)
        explicit_runs = split_series_on_gaps(visible, explicit_gaps=gaps)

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
        for resolution_minutes in (1, 5, 10, 15, 30, 60):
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
            "[1]测试服务器",
            start_time=start,
            end_time=end,
            range_label="24 小时",
        )
        payload = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(payload))
        image.load()

        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (DEFAULT_CHART_WIDTH, DEFAULT_CHART_HEIGHT))
        self.assertEqual(image.size, (1500, 780))
        self.assertGreater(len(payload), 8_000)
        self.assertLess(len(encoded.encode("ascii")), 64 * 1024)
        self.assertEqual(image.mode, "P")
        self.assertIsNotNone(image.getbbox())
        self.assertGreater(len(image.getcolors(maxcolors=1_000_000)), 20)
        # 确认全幅无外框：画布四角及旧外框位置均为统一纯底色
        rgb = image.convert("RGB")
        for corner in ((2, 2), (24, 24), (image.width - 3, 2), (image.width - 3, image.height - 3)):
            self.assertTrue(near_color(rgb.getpixel(corner), CANVAS_BG, tolerance=6))

    def test_status_strip_separates_online_and_keeps_subpixel_gap_visible(self):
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
            "[1]测试服务器",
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
        ui = image.height / 520.0
        strip_y0 = image.height - PLOT_BOTTOM_PADDING_PIXELS + round(STATUS_STRIP_GAP * ui)
        strip_y1 = strip_y0 + round(STATUS_STRIP_HEIGHT * ui)

        red_x_positions = sorted(
            {
                x
                for y in range(strip_y0, strip_y1 + 1)
                for x in range(PLOT_LEFT_PIXELS, image.width - PLOT_RIGHT_PADDING_PIXELS)
                if is_unreachable_pixel(image.getpixel((x, y)))
            }
        )
        red_groups = sum(
            following > previous + 1
            for previous, following in zip(red_x_positions, red_x_positions[1:])
        ) + bool(red_x_positions)
        online_pixels = sum(
            near_color(image.getpixel((x, strip_y0 + 3)), STATUS_ONLINE, tolerance=30)
            for x in range(PLOT_LEFT_PIXELS, image.width - PLOT_RIGHT_PADDING_PIXELS)
        )

        self.assertGreaterEqual(red_groups, 2)
        self.assertGreater(online_pixels, 600)

    def test_two_day_png_uses_neutral_day_bands_without_red_dividers(self):
        start = int(datetime(2026, 1, 30, 12, tzinfo=SHANGHAI).timestamp())
        end = start + 2 * 24 * 3600
        encoded = generate_trend_chart_image(
            [],
            "[1]测试服务器",
            start_time=start,
            end_time=end,
            range_label="2 天",
        )
        image = Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGB")
        plot_w = image.width - PLOT_LEFT_PIXELS - PLOT_RIGHT_PADDING_PIXELS

        # 确认 2 天图无故障时绘图区完全没有红色跨日线
        red_plot_pixels = sum(
            is_unreachable_pixel(image.getpixel((x, y)))
            for y in range(165, image.height - PLOT_BOTTOM_PADDING_PIXELS)
            for x in range(PLOT_LEFT_PIXELS, image.width - PLOT_RIGHT_PADDING_PIXELS)
        )
        self.assertEqual(red_plot_pixels, 0)

        # 确认零点处有中性竖线以及单双日交替背景色
        for timestamp in build_day_divider_timestamps(start, end):
            expected_x = round(
                PLOT_LEFT_PIXELS + plot_w * (timestamp - start) / (end - start)
            )
            divider_rows = {
                y
                for x in range(expected_x - 2, expected_x + 3)
                for y in range(175, image.height - PLOT_BOTTOM_PADDING_PIXELS - 10)
                if near_color(image.getpixel((x, y)), DAY_DIVIDER, tolerance=18)
            }
            self.assertGreater(len(divider_rows), 150)

        # 中间那一天应使用交替背景带色
        mid_day_x = round(PLOT_LEFT_PIXELS + plot_w * 0.5)
        self.assertTrue(
            near_color(image.getpixel((mid_day_x, 330)), DAY_BAND_BG, tolerance=12)
        )

    def test_open_unreachable_interval_renders_without_population_points(self):
        start = int(datetime(2026, 7, 18, 12, tzinfo=SHANGHAI).timestamp())
        end = start + 24 * 3600

        encoded = generate_trend_chart_image(
            [],
            "[1]测试服务器",
            start_time=start,
            end_time=end,
            range_label="24 小时",
            gap_ranges=[(start + 3600, None)],
        )
        payload = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(payload)).convert("RGB")
        ui = image.height / 520.0
        strip_y = (
            image.height
            - PLOT_BOTTOM_PADDING_PIXELS
            + round((STATUS_STRIP_GAP + STATUS_STRIP_HEIGHT / 2.0) * ui)
        )
        red_pixels = sum(
            is_unreachable_pixel(image.getpixel((x, strip_y)))
            for x in range(PLOT_LEFT_PIXELS, image.width - PLOT_RIGHT_PADDING_PIXELS)
        )

        self.assertGreater(red_pixels, 600)
        self.assertLess(len(encoded.encode("ascii")), 64 * 1024)

    def test_sparse_and_capsule_modes_render_distinct_compact_pngs(self):
        end = int(datetime(2026, 7, 20, 12, 0, tzinfo=SHANGHAI).timestamp())

        # 30 天长草服单次登录 5 分钟 -> 稀疏脉冲模式
        start_30d = end - 30 * 24 * 3600
        sparse_history = [
            TrendSeriesPoint(
                timestamp=start_30d + hour * 3600 + 1800,
                count=1 if hour == 360 else 0,
                resolution_minutes=60,
                min_count=0,
                avg_count=(5.0 / 60.0) if hour == 360 else 0.0,
                active_minutes=5.0 if hour == 360 else 0.0,
                weight_minutes=60,
                stats_complete=True,
            )
            for hour in range(30 * 24)
        ]
        sparse_b64 = generate_trend_chart_image(
            sparse_history,
            "[2]长草归档服",
            start_time=start_30d,
            end_time=end,
            range_label="30 天",
        )
        sparse_img = Image.open(io.BytesIO(base64.b64decode(sparse_b64))).convert("RGB")
        self.assertEqual(sparse_img.size, (1500, 780))
        self.assertLess(len(sparse_b64.encode("ascii")), 64 * 1024)
        # 确认 1 人脉冲柱未撑满上半屏（因为有 Y 轴软地板 4）
        upper_peak_pixels = sum(
            near_color(sparse_img.getpixel((x, y)), PEAK_COLOR, tolerance=45)
            for y in range(180, 320)
            for x in range(PLOT_LEFT_PIXELS, sparse_img.width - PLOT_RIGHT_PADDING_PIXELS)
        )
        self.assertEqual(upper_peak_pixels, 0)

        # 7 天活跃服（2h 紧凑圆角胶囊柱）
        start_7d = end - 7 * 24 * 3600
        active_history = [
            TrendSeriesPoint(
                timestamp=start_7d + step * 900 + 450,
                count=int(4 + 5 * abs(math.sin(step / 12.0))),
                resolution_minutes=15,
                min_count=int(1 + 2 * abs(math.sin(step / 12.0))),
                avg_count=2.5 + 3.0 * abs(math.sin(step / 12.0)),
                active_minutes=15.0,
                weight_minutes=15,
                stats_complete=True,
            )
            for step in range(7 * 24 * 4)
        ]
        capsule_7d_b64 = generate_trend_chart_image(
            active_history,
            "[3]活跃生存服",
            start_time=start_7d,
            end_time=end,
            range_label="7 天",
        )
        capsule_7d_img = Image.open(io.BytesIO(base64.b64decode(capsule_7d_b64))).convert("RGB")
        self.assertEqual(capsule_7d_img.size, (1500, 780))
        self.assertLess(len(capsule_7d_b64.encode("ascii")), 64 * 1024)
        avg_bar_pixels = sum(
            near_color(capsule_7d_img.getpixel((x, y)), AVG_COLOR, tolerance=40)
            for y in range(180, capsule_7d_img.height - PLOT_BOTTOM_PADDING_PIXELS)
            for x in range(PLOT_LEFT_PIXELS, capsule_7d_img.width - PLOT_RIGHT_PADDING_PIXELS)
        )
        self.assertGreater(avg_bar_pixels, 400)

        # 30 天衰减活跃服（8h 胶囊柱 + 含 2 小时短时故障）
        decay_history = []
        for hour in range(30 * 24):
            day = hour // 24
            if day < 6:
                pk, mn, av = 12, 3, 6.0
            elif day < 20:
                pk, mn, av = max(2, 10 - (day - 6) // 2), 0, 2.0
            else:
                pk, mn, av = (2, 0, 0.1) if day in (22, 27) else (0, 0, 0.0)
            decay_history.append(
                TrendSeriesPoint(
                    timestamp=start_30d + hour * 3600 + 1800,
                    count=pk,
                    resolution_minutes=60,
                    min_count=mn,
                    avg_count=av,
                    active_minutes=60.0 if pk > 0 else 0.0,
                    weight_minutes=60,
                    stats_complete=True,
                )
            )
        gap_start = start_30d + 10 * 24 * 3600 + 3 * 3600
        capsule_30d_b64 = generate_trend_chart_image(
            decay_history,
            "[4]周目生存服",
            start_time=start_30d,
            end_time=end,
            range_label="30 天",
            gap_ranges=[(gap_start, gap_start + 2 * 3600)],
        )
        capsule_30d_img = Image.open(io.BytesIO(base64.b64decode(capsule_30d_b64))).convert("RGB")
        self.assertEqual(capsule_30d_img.size, (1500, 780))
        self.assertLess(len(capsule_30d_b64.encode("ascii")), 64 * 1024)
        # 确认全幅背景量化后保持纯净深海石墨色，不偏紫，且无外框与右上角小框
        self.assertTrue(
            near_color(capsule_30d_img.getpixel((750, 120)), CARD_BG, tolerance=8)
        )
        self.assertTrue(
            near_color(capsule_30d_img.getpixel((1350, 20)), CANVAS_BG, tolerance=8)
        )
        # 确认 30 天图渲染了跨周交替背景带与周一中性竖线
        week_divs = build_time_band_dividers(start_30d, end)
        self.assertGreaterEqual(len(week_divs), 4)
        plot_w = capsule_30d_img.width - PLOT_LEFT_PIXELS - PLOT_RIGHT_PADDING_PIXELS
        first_div_x = round(
            PLOT_LEFT_PIXELS + plot_w * (week_divs[0] - start_30d) / (end - start_30d)
        )
        self.assertTrue(
            near_color(
                capsule_30d_img.getpixel((first_div_x + 35, 185)),
                DAY_BAND_BG,
                tolerance=12,
            )
        )
        avg_30d_pixels = sum(
            near_color(capsule_30d_img.getpixel((x, y)), AVG_COLOR, tolerance=40)
            for y in range(180, capsule_30d_img.height - PLOT_BOTTOM_PADDING_PIXELS)
            for x in range(PLOT_LEFT_PIXELS, capsule_30d_img.width - PLOT_RIGHT_PADDING_PIXELS)
        )
        self.assertGreater(avg_30d_pixels, 400)

        # 检查右下角单格时长说明（如“每格 8 小时”）已渲染，且左侧不含冗余的“跨周带”长尾巴
        meta_pixels = sum(
            not near_color(capsule_30d_img.getpixel((x, y)), CARD_BG, tolerance=12)
            for y in range(capsule_30d_img.height - 52, capsule_30d_img.height - 20)
            for x in range(capsule_30d_img.width - 150, capsule_30d_img.width - PLOT_RIGHT_PADDING_PIXELS)
        )
        self.assertGreater(meta_pixels, 60)
        meta_left_clean_pixels = sum(
            not near_color(capsule_30d_img.getpixel((x, y)), CARD_BG, tolerance=12)
            for y in range(capsule_30d_img.height - 52, capsule_30d_img.height - 20)
            for x in range(capsule_30d_img.width - 260, capsule_30d_img.width - 170)
        )
        self.assertEqual(meta_left_clean_pixels, 0)

        # 60 天边界非整日窗口（起点 20:00 UTC+8，首桶中点落在窗口外）：边缘胶囊按未裁剪中心投影，与次日柱保留干净空隙
        start_edge = int(datetime(2026, 5, 21, 20, 0, tzinfo=SHANGHAI).timestamp())
        end_edge = start_edge + 60 * 24 * 3600
        edge_history = [
            TrendSeriesPoint(
                timestamp=start_edge + hour * 3600 + 1800,
                count=6 if hour < 4 else 10,
                resolution_minutes=60,
                min_count=1,
                avg_count=4.0,
                active_minutes=60.0,
                weight_minutes=60,
                stats_complete=True,
            )
            for hour in range(60 * 24)
        ]
        edge_b64 = generate_trend_chart_image(
            edge_history,
            "[5]边缘对齐校验服",
            start_time=start_edge,
            end_time=end_edge,
            range_label="60 天",
        )
        edge_img = Image.open(io.BytesIO(base64.b64decode(edge_b64))).convert("RGB")
        self.assertEqual(edge_img.size, (1500, 780))
        self.assertLess(len(edge_b64.encode("ascii")), 64 * 1024)
        # 检查左边缘首柱与次日柱之间的槽位空隙为深色背景（不含胶囊蓝色填充；旧实现按边界钳位会直接覆盖此处并侵入次日柱）
        gap_x = PLOT_LEFT_PIXELS + 5
        gap_pixel = edge_img.getpixel((gap_x, 390))
        self.assertLessEqual(gap_pixel[2], CARD_BG[2] + 5)

    def test_multi_year_3650d_ticks_dividers_and_png_render_cleanly(self):
        end = int(datetime(2026, 12, 3, 12, 0, tzinfo=SHANGHAI).timestamp())
        start_3y = end - 3 * 365 * 24 * 3600
        start_10y = end - 3650 * 24 * 3600

        ticks_3y = build_natural_time_ticks(start_3y, end)
        self.assertTrue(any(label == "07月" for _ts, label in ticks_3y))
        self.assertTrue(any(label.endswith("-01") for _ts, label in ticks_3y))

        ticks_10y = build_natural_time_ticks(start_10y, end)
        self.assertEqual(
            [label for _ts, label in ticks_10y],
            [f"{year}年" for year in range(2017, 2027)],
        )
        year_divs_10y = build_time_band_dividers(start_10y, end)
        self.assertEqual(len(year_divs_10y), 10)

        week = 7 * 24 * 3600
        ten_year_history = [
            TrendSeriesPoint(
                timestamp=start_10y + idx * week + week // 2,
                count=int(4 + 8 * abs(math.sin(idx / 24.0))),
                resolution_minutes=10080,
                min_count=0,
                avg_count=2.0 + 3.0 * abs(math.sin(idx / 24.0)),
                active_minutes=4500.0,
                weight_minutes=10080,
                stats_complete=True,
            )
            for idx in range(520)
        ]
        ten_year_b64 = generate_trend_chart_image(
            ten_year_history,
            "[9]十年老服",
            start_time=start_10y,
            end_time=end,
            range_label="3650 天（截至删除）",
        )
        ten_year_img = Image.open(
            io.BytesIO(base64.b64decode(ten_year_b64))
        ).convert("RGB")
        self.assertEqual(ten_year_img.size, (1500, 780))
        self.assertLess(len(ten_year_b64.encode("ascii")), 64 * 1024)

    def test_top_rounded_rect_handles_odd_narrow_and_fractional_boxes(self):
        canvas = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        for width_px in range(1, 22):
            for height_px in (1, 2, 3, 5, 20):
                for dx0, dx1 in ((0.0, 0.0), (0.54, 0.0), (0.49, 0.51), (0.51, 0.49)):
                    box = (
                        10.0 + dx0,
                        10.0,
                        10.0 + width_px + dx1,
                        10.0 + height_px,
                    )
                    _draw_top_rounded_rect(
                        draw,
                        box,
                        radius=min(9.6, (box[2] - box[0]) / 2.0),
                        fill=(*PEAK_COLOR, 48),
                        outline=(*PEAK_COLOR, 108),
                        width=2,
                    )
        # 验证像素确实落入绘图区域且未抛 ValueError
        self.assertIsNotNone(canvas.getbbox())

    def test_edge_clipped_odd_width_bars_render_cleanly_across_modes(self):
        # 复现 20:10:54 24h 窗口下右边缘残柱取整宽 15px 时触发 Pillow rounded_rectangle 异常的场景
        end = int(datetime(2026, 12, 4, 20, 10, 54, tzinfo=SHANGHAI).timestamp())
        start_24h = end - 24 * 3600
        history_24h = [
            TrendSeriesPoint(
                timestamp=start_24h + i * 60 + 30,
                count=1,
                resolution_minutes=1,
                min_count=1,
                avg_count=1.0,
                active_minutes=1.0,
                weight_minutes=1,
                stats_complete=True,
            )
            for i in range(24 * 60)
        ]
        encoded_24h = generate_trend_chart_image(
            history_24h,
            "[28]边缘残柱测试服",
            start_time=start_24h,
            end_time=end,
            range_label="24 小时",
        )
        img_24h = Image.open(io.BytesIO(base64.b64decode(encoded_24h))).convert("RGB")
        self.assertEqual(img_24h.size, (1500, 780))
        self.assertLess(len(encoded_24h.encode("ascii")), 64 * 1024)
        right_edge_pixels = sum(
            near_color(img_24h.getpixel((x, y)), AVG_COLOR, tolerance=45)
            or near_color(img_24h.getpixel((x, y)), PEAK_COLOR, tolerance=45)
            for y in range(520, img_24h.height - PLOT_BOTTOM_PADDING_PIXELS)
            for x in range(
                img_24h.width - PLOT_RIGHT_PADDING_PIXELS - 12,
                img_24h.width - PLOT_RIGHT_PADDING_PIXELS,
            )
        )
        self.assertGreater(right_edge_pixels, 50)

        # 同时验证长草服 sparse_impulse 左右边界奇数宽脉冲柱与最小画布 720x420
        start_30d = end - 30 * 24 * 3600
        sparse_edge = [
            TrendSeriesPoint(
                timestamp=start_30d + hour * 3600 + 1800,
                count=1 if hour in (0, 30 * 24 - 1) else 0,
                resolution_minutes=60,
                min_count=0,
                avg_count=0.5 if hour in (0, 30 * 24 - 1) else 0.0,
                active_minutes=5.0 if hour in (0, 30 * 24 - 1) else 0.0,
                weight_minutes=60,
                stats_complete=True,
            )
            for hour in range(30 * 24)
        ]
        encoded_sparse = generate_trend_chart_image(
            sparse_edge,
            "[28]边缘稀疏服",
            start_time=start_30d,
            end_time=end,
            range_label="30 天",
        )
        img_sparse = Image.open(
            io.BytesIO(base64.b64decode(encoded_sparse))
        ).convert("RGB")
        self.assertEqual(img_sparse.size, (1500, 780))
        self.assertLess(len(encoded_sparse.encode("ascii")), 64 * 1024)

        encoded_small = generate_trend_chart_image(
            [history_24h[-1]],
            "[28]最小画布服",
            start_time=start_24h,
            end_time=end,
            range_label="24 小时",
            width=720,
            height=420,
        )
        img_small = Image.open(
            io.BytesIO(base64.b64decode(encoded_small))
        ).convert("RGB")
        self.assertEqual(img_small.size, (720, 420))


if __name__ == "__main__":
    unittest.main()
