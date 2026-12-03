from __future__ import annotations

import base64
import io
import math
from dataclasses import dataclass
from datetime import datetime, time as datetime_time, timedelta
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont


SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
SHANGHAI_OFFSET_SECONDS = 8 * 60 * 60
AXIS_CANDIDATE_COUNT = 21
SHORT_RANGE_SECONDS = 7 * 24 * 60 * 60
RENDER_SCALE = 2
OUTPUT_PALETTE_COLORS = 128
DEFAULT_CHART_WIDTH = 1000
DEFAULT_CHART_HEIGHT = 520
PLOT_LEFT_PIXELS = 70
PLOT_RIGHT_PADDING_PIXELS = 40
POINT_VISIBILITY_SPACING = 8
BAND_POINT_SPACING_PIXELS = 4.8
CAPSULE_SLOT_SPACING_PIXELS = 10.5
DAILY_LINE_SPACING_PIXELS = 7.0
SOFT_Y_FLOOR = 4
STATUS_STRIP_HEIGHT = 5
STATUS_STRIP_GAP = 10
MIN_QUERY_INTERVAL_SECONDS = 60
DAY_SECONDS = 24 * 60 * 60
TWO_DAYS_SECONDS = 2 * DAY_SECONDS
MID_RANGE_MAX_SECONDS = 10 * DAY_SECONDS
DAY_DIVIDER_MIN_DURATION_SECONDS = 2 * DAY_SECONDS
DAY_DIVIDER_MAX_DURATION_SECONDS = 8 * DAY_SECONDS
MAX_SPARSE_BADGES = 6
MAX_SHORT_SPARSE_BADGES = 4

_CAPSULE_INTERVALS_SECONDS = (
    60,
    2 * 60,
    5 * 60,
    10 * 60,
    15 * 60,
    20 * 60,
    30 * 60,
    60 * 60,
)

_DAILY_INTERVALS_SECONDS = (
    DAY_SECONDS,
    2 * DAY_SECONDS,
    3 * DAY_SECONDS,
    7 * DAY_SECONDS,
)

_NICE_INTERVALS_SECONDS = (
    60,
    2 * 60,
    5 * 60,
    10 * 60,
    15 * 60,
    30 * 60,
    60 * 60,
    2 * 60 * 60,
    3 * 60 * 60,
    4 * 60 * 60,
    6 * 60 * 60,
    12 * 60 * 60,
    24 * 60 * 60,
    2 * 24 * 60 * 60,
    3 * 24 * 60 * 60,
    7 * 24 * 60 * 60,
    30 * 24 * 60 * 60,
    365 * 24 * 60 * 60,
)
BUNDLED_FONT_PATH = (
    Path(__file__).resolve().parent.parent
    / "resource"
    / "NotoSansCJKsc-Regular.subset.otf"
)

# 统一深海石墨暗色系（确保 64 色量化下纯净无偏色）
CANVAS_BG = (13, 17, 23)
CARD_BG = (19, 24, 33)
CARD_BORDER = (38, 46, 61)
KPI_BG = (26, 33, 46)
KPI_BORDER = (42, 52, 70)
DAY_BAND_BG = (25, 32, 44)
DAY_DIVIDER = (46, 56, 74)
BACKGROUND = CANVAS_BG
FOREGROUND = (241, 245, 249)
MUTED = (139, 148, 168)
GRID = (41, 49, 64)
BASELINE = (62, 73, 94)
PEAK_COLOR = (56, 189, 248)
AVG_COLOR = (52, 211, 153)
MIN_COLOR = (251, 191, 36)
CURVE = PEAK_COLOR
POINT = PEAK_COLOR
UNREACHABLE = (248, 113, 113)
STATUS_ONLINE = (38, 128, 102)
STATUS_UNKNOWN = (38, 46, 61)
BADGE_BG = (30, 41, 59)
BADGE_TEXT = (224, 242, 254)


@dataclass(frozen=True)
class TrendSeriesPoint:
    timestamp: int
    count: int
    resolution_minutes: int
    min_count: int | None = None
    avg_count: float | None = None
    active_minutes: float | None = None
    weight_minutes: int | None = None
    stats_complete: bool = False


@dataclass(frozen=True)
class AxisLabel:
    index: int
    text: str
    center_x: float
    left: float
    right: float


@dataclass(frozen=True)
class _SparseCluster:
    center_x: float
    peak_count: int
    active_minutes: float
    stats_complete: bool
    start_timestamp: int
    end_timestamp: int


def build_target_timestamps(
    start_time: int | float,
    end_time: int | float,
    *,
    point_count: int = AXIS_CANDIDATE_COUNT,
) -> list[float]:
    if point_count < 2:
        raise ValueError("目标点数量至少为 2")
    if end_time <= start_time:
        raise ValueError("结束时间必须晚于开始时间")
    interval = (float(end_time) - float(start_time)) / (point_count - 1)
    return [
        float(start_time) + interval * index
        for index in range(point_count - 1)
    ] + [float(end_time)]


def build_day_divider_timestamps(
    start_time: int | float,
    end_time: int | float,
) -> list[int]:
    duration_seconds = float(end_time) - float(start_time)
    if not (
        DAY_DIVIDER_MIN_DURATION_SECONDS
        <= duration_seconds
        <= DAY_DIVIDER_MAX_DURATION_SECONDS
    ):
        return []

    candidate_date = datetime.fromtimestamp(start_time, SHANGHAI_TZ).date()
    dividers: list[int] = []
    while True:
        midnight = datetime.combine(
            candidate_date,
            datetime_time.min,
            SHANGHAI_TZ,
        )
        timestamp = int(midnight.timestamp())
        if timestamp >= end_time:
            break
        if timestamp > start_time:
            dividers.append(timestamp)
        candidate_date += timedelta(days=1)
    return dividers


def max_data_points_for_width(width: int = DEFAULT_CHART_WIDTH) -> int:
    """Grafana 风格：用有效绘图区像素数作为查询点数上限。"""
    return max(
        2,
        int(width) - PLOT_LEFT_PIXELS - PLOT_RIGHT_PADDING_PIXELS,
    )


def calculate_query_interval(
    duration_seconds: int,
    *,
    max_data_points: int | None = None,
) -> int:
    """按时间范围/像素宽度计算不小于一分钟的 nice interval。"""
    duration = int(duration_seconds)
    if duration <= 0:
        raise ValueError("时间范围必须大于 0")
    point_limit = int(
        max_data_points
        if max_data_points is not None
        else max_data_points_for_width()
    )
    if point_limit < 2:
        raise ValueError("最大数据点数量至少为 2")

    raw_interval = max(MIN_QUERY_INTERVAL_SECONDS, duration / point_limit)
    for interval in _NICE_INTERVALS_SECONDS:
        if interval >= raw_interval:
            return interval
    largest = _NICE_INTERVALS_SECONDS[-1]
    return int(math.ceil(raw_interval / largest) * largest)


def calculate_band_display_interval(
    duration_seconds: int,
    *,
    plot_width_pixels: float,
    min_interval_seconds: int = MIN_QUERY_INTERVAL_SECONDS,
) -> int:
    """计算长周期峰值包络+均值图的视觉舒适桶宽（约每 4.8px 一桶）。"""
    target_points = max(
        24,
        int(float(plot_width_pixels) / BAND_POINT_SPACING_PIXELS),
    )
    interval = calculate_query_interval(
        duration_seconds,
        max_data_points=target_points,
    )
    return max(int(min_interval_seconds), interval)


def calculate_capsule_bar_interval(
    duration_seconds: int,
    *,
    plot_width_pixels: float,
    min_interval_seconds: int = MIN_QUERY_INTERVAL_SECONDS,
) -> int:
    """计算短周期圆角均值柱的整除小时桶宽（约每 10.5px 一格，7h=5m、24h=20m、48h=60m）。"""
    duration = max(1, int(duration_seconds))
    target_bars = max(18, min(84, int(float(plot_width_pixels) / CAPSULE_SLOT_SPACING_PIXELS)))
    raw = max(float(min_interval_seconds), duration / target_bars)
    for candidate in _CAPSULE_INTERVALS_SECONDS:
        if candidate >= raw:
            return candidate
    return _CAPSULE_INTERVALS_SECONDS[-1]


def calculate_daily_line_interval(
    duration_seconds: int,
    *,
    plot_width_pixels: float,
    min_interval_seconds: int = DAY_SECONDS,
) -> int:
    """计算长周期（>10天）按自然日/多日聚合的桶宽（恒 >= 1 天，消除昼夜梳子效应）。"""
    duration = max(1, int(duration_seconds))
    target_points = max(24, int(float(plot_width_pixels) / DAILY_LINE_SPACING_PIXELS))
    raw = max(float(DAY_SECONDS), float(min_interval_seconds), duration / target_points)
    for candidate in _DAILY_INTERVALS_SECONDS:
        if candidate >= raw:
            return candidate
    largest = _DAILY_INTERVALS_SECONDS[-1]
    return int(math.ceil(raw / largest) * largest)


def monotone_cubic_interpolate(
    points: Sequence[tuple[float, float]],
    *,
    samples_per_segment: int = 6,
    min_y: float | None = None,
    max_y: float | None = None,
) -> list[tuple[float, float]]:
    """Fritsch-Carlson 单调保形三次插值，平滑曲线且严格无过冲。"""
    count = len(points)
    if count <= 2:
        return list(points)

    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    hs: list[float] = []
    deltas: list[float] = []
    for index in range(count - 1):
        step_x = xs[index + 1] - xs[index]
        hs.append(step_x)
        deltas.append((ys[index + 1] - ys[index]) / step_x if step_x > 0 else 0.0)

    tangents = [0.0] * count
    tangents[0] = deltas[0]
    tangents[-1] = deltas[-1]
    for index in range(1, count - 1):
        if deltas[index - 1] * deltas[index] <= 0.0:
            tangents[index] = 0.0
        else:
            w1 = 2.0 * hs[index] + hs[index - 1]
            w2 = hs[index] + 2.0 * hs[index - 1]
            tangents[index] = (w1 + w2) / (
                w1 / deltas[index - 1] + w2 / deltas[index]
            )

    for index in range(count - 1):
        if deltas[index] == 0.0:
            tangents[index] = 0.0
            tangents[index + 1] = 0.0
        else:
            alpha = tangents[index] / deltas[index]
            beta = tangents[index + 1] / deltas[index]
            sq = alpha * alpha + beta * beta
            if sq > 9.0:
                tau = 3.0 / math.sqrt(sq)
                tangents[index] = tau * alpha * deltas[index]
                tangents[index + 1] = tau * beta * deltas[index]

    sampled: list[tuple[float, float]] = [(xs[0], ys[0])]
    steps = max(1, int(samples_per_segment))
    for index in range(count - 1):
        x0, x1 = xs[index], xs[index + 1]
        y0, y1 = ys[index], ys[index + 1]
        step_x = hs[index]
        if step_x <= 0.0:
            sampled.append((x1, y1))
            continue
        m0, m1 = tangents[index], tangents[index + 1]
        seg_lo = min(y0, y1)
        seg_hi = max(y0, y1)
        for sub in range(1, steps + 1):
            t = sub / steps
            t2 = t * t
            t3 = t2 * t
            h00 = 2.0 * t3 - 3.0 * t2 + 1.0
            h10 = t3 - 2.0 * t2 + t
            h01 = -2.0 * t3 + 3.0 * t2
            h11 = t3 - t2
            x = x0 + step_x * t
            y = h00 * y0 + h10 * step_x * m0 + h01 * y1 + h11 * step_x * m1
            y = max(seg_lo, min(seg_hi, y))
            if min_y is not None:
                y = max(min_y, y)
            if max_y is not None:
                y = min(max_y, y)
            sampled.append((x, y))
    return sampled


def _unpack_history_item(item: Any) -> TrendSeriesPoint:
    if isinstance(item, TrendSeriesPoint):
        return item
    if hasattr(item, "timestamp") and hasattr(item, "count"):
        count = max(0, int(item.count))
        resolution = max(0, int(getattr(item, "resolution_minutes", 0) or 0))
        complete = bool(getattr(item, "stats_complete", False))
        raw_min = getattr(item, "min_count", None)
        raw_avg = getattr(item, "avg_count", None)
        raw_active = getattr(item, "active_minutes", None)
        raw_weight = getattr(item, "weight_minutes", None)
        if not complete or raw_avg is None:
            return TrendSeriesPoint(
                timestamp=int(item.timestamp),
                count=count,
                resolution_minutes=resolution,
                weight_minutes=(
                    max(1, int(raw_weight))
                    if raw_weight is not None
                    else None
                ),
                stats_complete=False,
            )
        weight = max(1, int(raw_weight if raw_weight is not None else max(1, resolution)))
        min_count = (
            min(count, max(0, int(raw_min)))
            if raw_min is not None
            else count
        )
        avg_count = min(float(count), max(0.0, float(raw_avg)))
        active_minutes = (
            min(float(weight), max(0.0, float(raw_active)))
            if raw_active is not None
            else (float(weight) if avg_count > 0 else 0.0)
        )
        return TrendSeriesPoint(
            timestamp=int(item.timestamp),
            count=count,
            resolution_minutes=resolution,
            min_count=min_count,
            avg_count=avg_count,
            active_minutes=active_minutes,
            weight_minutes=weight,
            stats_complete=True,
        )

    if len(item) == 2:
        timestamp, count = item
        return TrendSeriesPoint(
            timestamp=int(timestamp),
            count=max(0, int(count)),
            resolution_minutes=0,
        )
    if len(item) == 3:
        timestamp, count, resolution_minutes = item
        return TrendSeriesPoint(
            timestamp=int(timestamp),
            count=max(0, int(count)),
            resolution_minutes=max(0, int(resolution_minutes)),
        )
    raise ValueError("历史点必须包含时间、人数和可选的桶粒度或统计字段")


def aggregate_history_max(
    history: Sequence[Any],
    start_time: int,
    end_time: int,
    *,
    interval_seconds: int,
    timezone_offset_seconds: int = SHANGHAI_OFFSET_SECONDS,
) -> list[TrendSeriesPoint]:
    """按统一显示桶做幂等多统计聚合，兼容旧二/三元组和完整统计点。"""
    if end_time <= start_time:
        raise ValueError("结束时间必须晚于开始时间")
    interval = int(interval_seconds)
    if interval < MIN_QUERY_INTERVAL_SECONDS:
        raise ValueError("趋势聚合间隔不能小于 60 秒")
    offset = int(timezone_offset_seconds)

    # bucket_start -> [max, min, sum_online, active_minutes, weight_minutes, res, complete]
    grouped: dict[int, list[Any]] = {}
    for raw_item in history:
        point = _unpack_history_item(raw_item)
        half_bucket = point.resolution_minutes * 30
        if (
            point.timestamp + half_bucket < start_time
            or point.timestamp - half_bucket > end_time
        ):
            continue

        display_start = (
            ((point.timestamp + offset) // interval) * interval - offset
        )
        weight = max(
            1,
            int(
                point.weight_minutes
                if point.weight_minutes is not None
                else max(1, point.resolution_minutes)
            ),
        )
        item_complete = bool(point.stats_complete and point.avg_count is not None)
        item_min = (
            point.min_count
            if item_complete and point.min_count is not None
            else point.count
        )
        item_sum = (
            float(point.avg_count) * weight
            if item_complete and point.avg_count is not None
            else float(point.count) * weight
        )
        item_active = (
            float(point.active_minutes)
            if item_complete and point.active_minutes is not None
            else (float(weight) if point.count > 0 else 0.0)
        )

        previous = grouped.get(display_start)
        if previous is None:
            grouped[display_start] = [
                point.count,
                item_min,
                item_sum,
                item_active,
                weight,
                point.resolution_minutes,
                item_complete,
            ]
            continue

        previous[0] = max(previous[0], point.count)
        previous[1] = min(previous[1], item_min)
        previous[2] += item_sum
        previous[3] += item_active
        previous[4] += weight
        previous[5] = max(previous[5], point.resolution_minutes)
        previous[6] = bool(previous[6] and item_complete)

    display_minutes = (interval + 59) // 60
    result: list[TrendSeriesPoint] = []
    for display_start, stats in sorted(grouped.items()):
        max_count = int(stats[0])
        min_count = int(stats[1])
        sum_online = float(stats[2])
        active_minutes = float(stats[3])
        weight = max(1, int(stats[4]))
        source_minutes = int(stats[5])
        complete = bool(stats[6])
        result.append(
            TrendSeriesPoint(
                timestamp=display_start + interval // 2,
                count=max_count,
                resolution_minutes=max(display_minutes, source_minutes),
                min_count=min_count if complete else None,
                avg_count=(sum_online / weight) if complete else None,
                active_minutes=(
                    min(float(weight), max(0.0, active_minutes))
                    if complete
                    else None
                ),
                weight_minutes=weight,
                stats_complete=complete,
            )
        )
    return result


def normalize_gap_ranges(
    gap_ranges: Sequence[tuple[int, int | None]],
    *,
    start_time: int,
    end_time: int,
) -> list[tuple[int, int]]:
    normalized: list[tuple[int, int]] = []
    for raw_start, raw_end in gap_ranges:
        gap_start = max(int(start_time), int(raw_start))
        gap_end = min(
            int(end_time),
            int(raw_end) if raw_end is not None else int(end_time),
        )
        if gap_end > gap_start:
            normalized.append((gap_start, gap_end))

    merged: list[tuple[int, int]] = []
    for gap_start, gap_end in sorted(normalized):
        if merged and gap_start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], gap_end))
        else:
            merged.append((gap_start, gap_end))
    return merged


def filter_points_in_gaps(
    points: Sequence[TrendSeriesPoint],
    gap_ranges: Sequence[tuple[int, int]],
) -> list[TrendSeriesPoint]:
    if not gap_ranges:
        return list(points)

    visible: list[TrendSeriesPoint] = []
    gap_index = 0
    for point in points:
        while (
            gap_index < len(gap_ranges)
            and gap_ranges[gap_index][1] <= point.timestamp
        ):
            gap_index += 1
        if (
            gap_index < len(gap_ranges)
            and gap_ranges[gap_index][0] <= point.timestamp < gap_ranges[gap_index][1]
        ):
            continue
        visible.append(point)
    return visible


def split_series_on_gaps(
    points: Sequence[TrendSeriesPoint],
    *,
    explicit_gaps: Sequence[tuple[int, int]] = (),
) -> list[list[TrendSeriesPoint]]:
    if not points:
        return []
    runs: list[list[TrendSeriesPoint]] = [[points[0]]]
    gap_index = 0
    for previous, point in zip(points, points[1:]):
        while (
            gap_index < len(explicit_gaps)
            and explicit_gaps[gap_index][1] <= previous.timestamp
        ):
            gap_index += 1
        crosses_explicit_gap = (
            gap_index < len(explicit_gaps)
            and explicit_gaps[gap_index][0] < point.timestamp
            and explicit_gaps[gap_index][1] > previous.timestamp
        )
        previous_coverage_end = (
            previous.timestamp + previous.resolution_minutes * 30
        )
        point_coverage_start = (
            point.timestamp - point.resolution_minutes * 30
        )
        if crosses_explicit_gap or point_coverage_start > previous_coverage_end:
            runs.append([])
        runs[-1].append(point)
    return runs


def should_show_points(point_count: int, plot_width: int | float) -> bool:
    if point_count <= 0:
        return False
    return point_count <= max(2, int(float(plot_width) / POINT_VISIBILITY_SPACING))


def select_marker_points(
    points: Sequence[TrendSeriesPoint],
    *,
    show_all_points: bool,
) -> list[TrendSeriesPoint]:
    if len(points) <= 1:
        return list(points)
    if not show_all_points:
        return []

    selected = [points[0]]
    for previous, point, following in zip(points, points[1:], points[2:]):
        previous_slope = (
            (point.count - previous.count)
            * (following.timestamp - point.timestamp)
        )
        following_slope = (
            (following.count - point.count)
            * (point.timestamp - previous.timestamp)
        )
        if previous_slope != following_slope:
            selected.append(point)
    selected.append(points[-1])
    return selected


def select_chart_mode(
    series: Sequence[TrendSeriesPoint],
    duration_seconds: int,
    *,
    display_interval: int,
) -> str:
    """按时间范围与活跃稀疏度自适应选择四种无梳子尖刺的图表形态。

    - ``capsule_bars``：短周期（<=48h）或全 0，使用紧凑圆角均值柱 + 淡蓝峰值浮帽；
      若短周期本身极稀疏，会额外在孤立峰顶附带时长胶囊。
    - ``sparse_impulse``：中长周期（>48h）且极稀疏“长草服”，使用脉冲柱 + 峰顶时长胶囊。
    - ``range_band``：中周期（3d~10d）常态活跃，按小时呈现保形平滑峰值包络 + 均值主线。
    - ``daily_tri_linear``：长周期（>10d）常态活跃，按自然日/多日呈现干脆直线折线（峰 Max / 均 Avg / 谷 Min）。
    """
    nonzero_points = [point for point in series if point.count > 0]
    if not nonzero_points:
        return "capsule_bars"
    if duration_seconds <= TWO_DAYS_SECONDS:
        return "capsule_bars"

    cluster_gap = max(display_interval * 2, int(duration_seconds * 0.02))
    cluster_count = 1
    for previous, current in zip(nonzero_points, nonzero_points[1:]):
        if current.timestamp - previous.timestamp > cluster_gap:
            cluster_count += 1

    nonzero_ratio = len(nonzero_points) / max(1, len(series))
    complete_points = [
        point
        for point in series
        if point.stats_complete and point.active_minutes is not None
    ]
    total_active_minutes = sum(
        float(point.active_minutes)
        for point in complete_points
        if point.active_minutes is not None
    )
    total_observed_minutes = sum(
        max(1, int(point.weight_minutes or 1))
        for point in complete_points
    )
    active_ratio = (
        total_active_minutes / max(1.0, float(total_observed_minutes))
        if complete_points
        else None
    )

    within_sparse_ceiling = (
        len(nonzero_points) <= 24
        and nonzero_ratio <= 0.10
        and cluster_count <= MAX_SPARSE_BADGES
    )
    is_sparse_by_buckets = len(nonzero_points) <= 12 and nonzero_ratio <= 0.06
    is_sparse_by_active = active_ratio is not None and active_ratio <= 0.04
    if within_sparse_ceiling and (is_sparse_by_buckets or is_sparse_by_active):
        return "sparse_impulse"

    if duration_seconds <= MID_RANGE_MAX_SECONDS:
        return "range_band"
    return "daily_tri_linear"


def format_interval(interval_seconds: int) -> str:
    interval = max(1, int(interval_seconds))
    if interval % (24 * 60 * 60) == 0:
        return f"{interval // (24 * 60 * 60)} 天"
    if interval % (60 * 60) == 0:
        return f"{interval // (60 * 60)} 小时"
    if interval % 60 == 0:
        return f"{interval // 60} 分钟"
    return f"{interval} 秒"


def format_active_duration(active_minutes: float) -> str:
    minutes = max(0.0, float(active_minutes))
    if minutes <= 0:
        return "0 分钟"
    if minutes < 1.0:
        return "约1分钟"
    if minutes < 60.0:
        return f"{round(minutes)} 分钟"
    hours = minutes / 60.0
    if hours < 100.0:
        return f"{hours:.1f} 小时"
    return f"{round(hours)} 小时"


def format_axis_timestamp(timestamp: int | float, duration_seconds: int) -> str:
    value = datetime.fromtimestamp(timestamp, SHANGHAI_TZ)
    if duration_seconds <= SHORT_RANGE_SECONDS:
        return value.strftime("%m-%d %H:%M")
    return value.strftime("%m-%d")


def _next_month_start(dt: datetime) -> datetime:
    if dt.month == 12:
        return datetime(dt.year + 1, 1, 1, tzinfo=SHANGHAI_TZ)
    return datetime(dt.year, dt.month + 1, 1, tzinfo=SHANGHAI_TZ)


def build_natural_time_ticks(
    start_time: int | float,
    end_time: int | float,
) -> list[tuple[int, str]]:
    """按北京时间自然边界生成干净整齐的 X 轴候选刻度。"""
    start_ts = int(start_time)
    end_ts = int(end_time)
    duration = end_ts - start_ts
    if duration <= 0:
        raise ValueError("结束时间必须晚于开始时间")

    start_dt = datetime.fromtimestamp(start_ts, SHANGHAI_TZ)
    end_dt = datetime.fromtimestamp(end_ts, SHANGHAI_TZ)
    ticks: list[tuple[int, str]] = []

    if duration <= 3 * 3600:
        step_minutes = 10 if duration <= 3600 else 30
        minute = (start_dt.minute // step_minutes) * step_minutes
        current = start_dt.replace(minute=minute, second=0, microsecond=0)
        if int(current.timestamp()) < start_ts:
            current += timedelta(minutes=step_minutes)
        while int(current.timestamp()) <= end_ts:
            fmt = "%m-%d 00:00" if (current.hour == 0 and current.minute == 0) else "%H:%M"
            ticks.append((int(current.timestamp()), current.strftime(fmt)))
            current += timedelta(minutes=step_minutes)
    elif duration <= 36 * 3600:
        step_hours = 2 if duration <= 12 * 3600 else 4
        current = start_dt.replace(minute=0, second=0, microsecond=0)
        while current.hour % step_hours != 0 or int(current.timestamp()) < start_ts:
            current += timedelta(hours=1)
        while int(current.timestamp()) <= end_ts:
            fmt = "%m-%d 00:00" if current.hour == 0 else "%H:%M"
            ticks.append((int(current.timestamp()), current.strftime(fmt)))
            current += timedelta(hours=step_hours)
    elif duration <= 72 * 3600:
        current = start_dt.replace(minute=0, second=0, microsecond=0)
        while current.hour % 12 != 0 or int(current.timestamp()) < start_ts:
            current += timedelta(hours=1)
        while int(current.timestamp()) <= end_ts:
            text = current.strftime("%m-%d") if current.hour == 0 else "12:00"
            ticks.append((int(current.timestamp()), text))
            current += timedelta(hours=12)
    elif duration <= 10 * DAY_SECONDS:
        day = start_dt.date()
        end_day = end_dt.date()
        while day <= end_day:
            ts = int(datetime.combine(day, datetime_time.min, SHANGHAI_TZ).timestamp())
            if start_ts <= ts <= end_ts:
                ticks.append((ts, day.strftime("%m-%d")))
            day += timedelta(days=1)
    elif duration <= 50 * DAY_SECONDS:
        step_days = 3 if duration <= 22 * DAY_SECONDS else 5
        day = start_dt.date()
        end_day = end_dt.date()
        first_midnight = int(
            datetime.combine(day, datetime_time.min, SHANGHAI_TZ).timestamp()
        )
        if first_midnight < start_ts:
            day += timedelta(days=1)
        while day <= end_day:
            ts = int(datetime.combine(day, datetime_time.min, SHANGHAI_TZ).timestamp())
            if start_ts <= ts <= end_ts:
                ticks.append((ts, day.strftime("%m-%d")))
            day += timedelta(days=step_days)
    elif duration <= 120 * DAY_SECONDS:
        current = datetime(start_dt.year, start_dt.month, 1, tzinfo=SHANGHAI_TZ)
        while current <= end_dt:
            for dom in (1, 16):
                candidate = current.replace(day=dom)
                ts = int(candidate.timestamp())
                if start_ts <= ts <= end_ts:
                    ticks.append((ts, candidate.strftime("%m-%d")))
            current = _next_month_start(current)
    else:
        spans_years = start_dt.year != end_dt.year
        current = datetime(start_dt.year, start_dt.month, 1, tzinfo=SHANGHAI_TZ)
        while current <= end_dt:
            ts = int(current.timestamp())
            if start_ts <= ts <= end_ts:
                if spans_years and (not ticks or current.month == 1):
                    label = current.strftime("%Y-%m")
                else:
                    label = current.strftime("%m月")
                ticks.append((ts, label))
            current = _next_month_start(current)

    if len(ticks) < 2:
        ticks = [
            (start_ts, format_axis_timestamp(start_ts, duration)),
            (end_ts, format_axis_timestamp(end_ts, duration)),
        ]
    return ticks


def _text_metrics(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
) -> tuple[float, float, float, float]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return (
        float(bbox[2] - bbox[0]),
        float(bbox[3] - bbox[1]),
        float(bbox[0]),
        float(bbox[1]),
    )


def _text_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
) -> float:
    bbox = draw.textbbox((0, 0), text, font=font)
    return float(bbox[2] - bbox[0])


def select_time_labels(
    timestamps: Sequence[int | float],
    x_positions: Sequence[int | float],
    *,
    duration_seconds: int,
    draw: ImageDraw.ImageDraw,
    font: ImageFont.ImageFont,
    left_bound: float,
    right_bound: float,
    min_gap: float,
) -> list[AxisLabel]:
    """按实际文字宽度贪心选标签，并固定保留首尾（供外部与兼容测试调用）。"""
    if len(timestamps) != len(x_positions):
        raise ValueError("时间点与横坐标数量不一致")
    if not timestamps:
        return []

    def make_label(index: int) -> AxisLabel:
        text = format_axis_timestamp(timestamps[index], duration_seconds)
        width = _text_width(draw, text, font)
        left = max(
            left_bound,
            min(float(x_positions[index]) - width / 2, right_bound - width),
        )
        return AxisLabel(index, text, float(x_positions[index]), left, left + width)

    first = make_label(0)
    if len(timestamps) == 1:
        return [first]
    last = make_label(len(timestamps) - 1)
    if first.right + min_gap > last.left:
        raise ValueError("绘图区过窄，无法同时保留首尾时间标签")

    selected = [first]
    for index in range(1, len(timestamps) - 1):
        candidate = make_label(index)
        if (
            candidate.text != selected[-1].text
            and candidate.text != last.text
            and candidate.left >= selected[-1].right + min_gap
            and candidate.right <= last.left - min_gap
        ):
            selected.append(candidate)
    selected.append(last)
    return selected


def select_natural_time_labels(
    ticks: Sequence[tuple[int, str]],
    x_positions: Sequence[float],
    *,
    draw: ImageDraw.ImageDraw,
    font: ImageFont.ImageFont,
    left_bound: float,
    right_bound: float,
    min_gap: float,
) -> list[AxisLabel]:
    """对自然时间刻度按真实文字宽度过滤碰撞，保持清爽不拥挤。"""
    selected: list[AxisLabel] = []
    for index, ((_timestamp, text), center_x) in enumerate(zip(ticks, x_positions)):
        width = _text_width(draw, text, font)
        left = max(left_bound, min(float(center_x) - width / 2, right_bound - width))
        right = left + width
        if selected and left < selected[-1].right + min_gap:
            continue
        selected.append(AxisLabel(index, text, float(center_x), left, right))
    return selected


def nice_y_ticks(
    maximum: int,
    *,
    target_intervals: int = 4,
    soft_min_top: int = SOFT_Y_FLOOR,
) -> tuple[list[int], int]:
    """计算友好整数 Y 轴刻度，并应用软地板防止 1~2 人短时登录撑满整屏。"""
    effective_max = max(int(soft_min_top), max(0, int(maximum)))
    if effective_max <= 4:
        return [0, 1, 2, 3, 4], 4
    if effective_max == 5:
        return [0, 1, 2, 3, 4, 5], 5

    raw_step = effective_max / max(1, target_intervals)
    magnitude = 10 ** math.floor(math.log10(raw_step))
    normalized = raw_step / magnitude
    if normalized <= 1:
        multiplier = 1
    elif normalized <= 2:
        multiplier = 2
    elif normalized <= 5:
        multiplier = 5
    else:
        multiplier = 10
    step = max(1, int(multiplier * magnitude))
    top = int(math.ceil(effective_max / step) * step)
    return list(range(0, top + step, step)), top


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        BUNDLED_FONT_PATH,
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(str(path), size)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: float,
) -> str:
    if max_width <= 0:
        return ""
    if _text_width(draw, text, font) <= max_width:
        return text
    suffix = "..."
    shortened = text
    while shortened and _text_width(draw, shortened + suffix, font) > max_width:
        shortened = shortened[:-1]
    return shortened + suffix if shortened else suffix


def _blend_rgb(
    foreground: tuple[int, int, int],
    background: tuple[int, int, int],
    alpha: float,
) -> tuple[int, int, int]:
    return (
        int(round(foreground[0] * alpha + background[0] * (1.0 - alpha))),
        int(round(foreground[1] * alpha + background[1] * (1.0 - alpha))),
        int(round(foreground[2] * alpha + background[2] * (1.0 - alpha))),
    )


def _format_availability_pct(
    total_gap_seconds: int,
    duration_seconds: int,
) -> tuple[str, bool]:
    if total_gap_seconds <= 0:
        return "100%", False
    raw_pct = max(0.0, (1.0 - total_gap_seconds / max(1, duration_seconds)) * 100.0)
    if raw_pct >= 99.95:
        return "99.9%", True
    return f"{raw_pct:.1f}%", True


def _format_active_kpi(
    series: Sequence[TrendSeriesPoint],
    duration_seconds: int,
) -> tuple[str, str, tuple[int, int, int]]:
    complete_points = [
        point
        for point in series
        if point.stats_complete and point.active_minutes is not None
    ]
    if complete_points and len(complete_points) == len(series):
        active_minutes = sum(
            float(point.active_minutes)
            for point in complete_points
            if point.active_minutes is not None
        )
        duration_text = format_active_duration(active_minutes)
        ratio_pct = active_minutes / max(1.0, duration_seconds / 60.0) * 100.0
        if active_minutes <= 0:
            pct_text = "0%"
        elif ratio_pct < 0.1:
            pct_text = "<0.1%"
        elif ratio_pct < 10.0:
            pct_text = f"{ratio_pct:.1f}%"
        else:
            pct_text = f"{min(100.0, ratio_pct):.0f}%"
        return "有人时长", f"{duration_text} ({pct_text})", AVG_COLOR

    if complete_points:
        active_minutes = sum(
            float(point.active_minutes)
            for point in complete_points
            if point.active_minutes is not None
        )
        return "新记录有人", format_active_duration(active_minutes), AVG_COLOR

    if series:
        return "有效数据桶", f"{len(series)} 个", MUTED
    return "在线记录", "无数据", MUTED


def _build_sparse_clusters(
    nonzero_points: Sequence[TrendSeriesPoint],
    *,
    x_at: Any,
    merge_distance: float,
) -> list[_SparseCluster]:
    clusters: list[list[TrendSeriesPoint]] = []
    for point in nonzero_points:
        px = x_at(point.timestamp)
        if not clusters or px - x_at(clusters[-1][-1].timestamp) > merge_distance:
            clusters.append([point])
        else:
            clusters[-1].append(point)

    summarized: list[_SparseCluster] = []
    for group in clusters:
        peak_point = max(group, key=lambda item: item.count)
        complete = all(
            item.stats_complete and item.active_minutes is not None
            for item in group
        )
        active = (
            sum(
                float(item.active_minutes)
                for item in group
                if item.active_minutes is not None
            )
            if complete
            else 0.0
        )
        summarized.append(
            _SparseCluster(
                center_x=x_at(peak_point.timestamp),
                peak_count=peak_point.count,
                active_minutes=active,
                stats_complete=complete,
                start_timestamp=group[0].timestamp,
                end_timestamp=group[-1].timestamp,
            )
        )
    return summarized


def _draw_cluster_badges(
    draw: ImageDraw.ImageDraw,
    clusters: Sequence[_SparseCluster],
    *,
    max_badges: int,
    y_at: Any,
    left: float,
    right: float,
    top: float,
    scale: int,
    font: ImageFont.ImageFont,
) -> None:
    prioritized = sorted(
        clusters,
        key=lambda item: (-item.peak_count, item.center_x),
    )[:max_badges]
    placed_boxes: list[tuple[float, float, float, float]] = []
    for cluster in sorted(prioritized, key=lambda item: item.center_x):
        if cluster.stats_complete:
            dur_text = format_active_duration(cluster.active_minutes)
            if not dur_text.startswith("约"):
                dur_text = f"约{dur_text}"
            badge_text = f"{cluster.peak_count}人 · {dur_text}"
        else:
            badge_text = f"峰值 {cluster.peak_count}人"
        tw, th, tx, ty = _text_metrics(draw, badge_text, font)
        pw = tw + 14 * scale
        ph = th + 8 * scale
        px = min(right - pw, max(left, cluster.center_x - pw / 2))
        py = max(top + 4 * scale, y_at(cluster.peak_count) - ph - 10 * scale)
        for _attempt in range(2):
            collides = any(
                not (
                    px + pw + 6 * scale <= bx0
                    or px >= bx1 + 6 * scale
                    or py + ph + 4 * scale <= by0
                    or py >= by1 + 4 * scale
                )
                for bx0, by0, bx1, by1 in placed_boxes
            )
            if not collides:
                break
            py = max(top + 4 * scale, py - ph - 6 * scale)
        else:
            continue
        placed_boxes.append((px, py, px + pw, py + ph))
        draw.rounded_rectangle(
            (px, py, px + pw, py + ph),
            radius=6 * scale,
            fill=(*BADGE_BG, 238),
            outline=(*PEAK_COLOR, 155),
            width=scale,
        )
        draw.text(
            (px + 7 * scale - tx, py + 4 * scale - ty),
            badge_text,
            fill=(*BADGE_TEXT, 255),
            font=font,
        )


def generate_trend_chart_image(
    history: Sequence[Any],
    server_name: str,
    *,
    start_time: int,
    end_time: int,
    range_label: str | None = None,
    interval_seconds: int | None = None,
    gap_ranges: Sequence[tuple[int, int | None]] = (),
    width: int = DEFAULT_CHART_WIDTH,
    height: int = DEFAULT_CHART_HEIGHT,
) -> str:
    """生成现代暗黑卡片风格的自适应在线人数趋势紧凑 PNG。"""
    if width < 720 or height < 420:
        raise ValueError("趋势图画布至少为 720x420")

    duration_seconds = int(end_time) - int(start_time)
    if duration_seconds <= 0:
        raise ValueError("结束时间必须晚于开始时间")
    display_interval = int(
        interval_seconds
        if interval_seconds is not None
        else calculate_query_interval(
            duration_seconds,
            max_data_points=max_data_points_for_width(width),
        )
    )
    series = aggregate_history_max(
        history,
        int(start_time),
        int(end_time),
        interval_seconds=display_interval,
    )
    explicit_gaps = normalize_gap_ranges(
        gap_ranges,
        start_time=int(start_time),
        end_time=int(end_time),
    )
    series = filter_points_in_gaps(series, explicit_gaps)
    real_maximum = max((point.count for point in series), default=0)
    has_series = bool(series)
    ticks, y_maximum = nice_y_ticks(real_maximum)
    chart_mode = select_chart_mode(
        series,
        duration_seconds,
        display_interval=display_interval,
    )

    scale = RENDER_SCALE
    canvas = Image.new("RGBA", (width * scale, height * scale), (*CANVAS_BG, 255))
    draw = ImageDraw.Draw(canvas)

    card_pad = 16 * scale
    draw.rounded_rectangle(
        (card_pad, card_pad, (width - 16) * scale, (height - 16) * scale),
        radius=14 * scale,
        fill=(*CARD_BG, 255),
        outline=(*CARD_BORDER, 255),
        width=scale,
    )

    title_font = _load_font(22 * scale)
    subtitle_font = _load_font(12 * scale)
    kpi_label_font = _load_font(11 * scale)
    kpi_value_font = _load_font(16 * scale)
    axis_font = _load_font(11 * scale)
    badge_font = _load_font(10 * scale)

    # 右上角 KPI 卡片
    total_gap_seconds = sum(ge - gs for gs, ge in explicit_gaps)
    avail_text, has_outage = _format_availability_pct(
        total_gap_seconds,
        duration_seconds,
    )
    active_label, active_value, active_color = _format_active_kpi(
        series,
        duration_seconds,
    )
    kpis = [
        ("峰值在线", f"{real_maximum} 人" if has_series else "—", PEAK_COLOR),
        (active_label, active_value, active_color),
        (
            "服务在线率",
            avail_text,
            UNREACHABLE if has_outage else AVG_COLOR,
        ),
    ]
    kpi_right = (width - 38) * scale
    kpi_top = 32 * scale
    kpi_bottom = 82 * scale
    for label_text, value_text, value_color in reversed(kpis):
        vw, _vh, _vx, _vy = _text_metrics(draw, value_text, kpi_value_font)
        lw, _lh, _lx, _ly = _text_metrics(draw, label_text, kpi_label_font)
        box_w = max(vw, lw) + 24 * scale
        bx0 = kpi_right - box_w
        bx1 = kpi_right
        draw.rounded_rectangle(
            (bx0, kpi_top, bx1, kpi_bottom),
            radius=8 * scale,
            fill=(*KPI_BG, 255),
            outline=(*KPI_BORDER, 255),
            width=scale,
        )
        draw.text(
            (bx0 + 12 * scale, kpi_top + 6 * scale),
            label_text,
            fill=(*MUTED, 255),
            font=kpi_label_font,
        )
        draw.text(
            (bx0 + 12 * scale, kpi_top + 23 * scale),
            value_text,
            fill=(*value_color, 255),
            font=kpi_value_font,
        )
        kpi_right = bx0 - 10 * scale

    header_left = 40 * scale
    header_max_width = max(160 * scale, kpi_right - header_left - 12 * scale)
    clean_server_name = " ".join(str(server_name).splitlines())
    title_text = _fit_text(draw, clean_server_name, title_font, header_max_width)
    draw.text(
        (header_left, 32 * scale),
        title_text,
        fill=(*FOREGROUND, 255),
        font=title_font,
    )

    start_text = datetime.fromtimestamp(start_time, SHANGHAI_TZ).strftime(
        "%Y-%m-%d %H:%M"
    )
    end_text = datetime.fromtimestamp(end_time, SHANGHAI_TZ).strftime(
        "%Y-%m-%d %H:%M"
    )
    displayed_range = range_label or f"{max(1, duration_seconds // 3600)} 小时"
    subtitle_text = _fit_text(
        draw,
        f"{displayed_range}在线趋势 · {start_text} 至 {end_text} (UTC+8)",
        subtitle_font,
        header_max_width,
    )
    draw.text(
        (header_left, 65 * scale),
        subtitle_text,
        fill=(*MUTED, 255),
        font=subtitle_font,
    )

    # 绘图区边界
    widest_tick = max(_text_width(draw, str(tick), axis_font) for tick in ticks)
    left = max(PLOT_LEFT_PIXELS * scale, widest_tick + 32 * scale)
    right = (width - PLOT_RIGHT_PADDING_PIXELS) * scale
    top = 114 * scale
    bottom = (height - 88) * scale
    plot_width = right - left
    plot_height = bottom - top

    def x_at(timestamp: int | float) -> float:
        bounded = min(float(end_time), max(float(start_time), float(timestamp)))
        return left + plot_width * (bounded - start_time) / duration_seconds

    def y_at(count: int | float) -> float:
        clamped = min(float(y_maximum), max(0.0, float(count)))
        return bottom - plot_height * clamped / max(1, y_maximum)

    # 1) 2~8 天跨度：单双日柔和同色系交替带 + 中性零点竖线（不与故障红色冲突）
    day_dividers = build_day_divider_timestamps(start_time, end_time)
    if day_dividers:
        boundaries = [int(start_time), *day_dividers, int(end_time)]
        for band_index, (band_start, band_end) in enumerate(
            zip(boundaries, boundaries[1:])
        ):
            if band_index % 2 == 1:
                x0, x1 = x_at(band_start), x_at(band_end)
                if x1 > x0:
                    draw.rectangle((x0, top, x1, bottom), fill=(*DAY_BAND_BG, 255))
        for timestamp in day_dividers:
            x = x_at(timestamp)
            draw.line((x, top, x, bottom), fill=(*DAY_DIVIDER, 255), width=scale)

    # 2) 水平虚线网格 + Y 轴刻度（无四面实线黑框）
    for tick in ticks:
        y = y_at(tick)
        if tick == 0:
            draw.line((left, y, right, y), fill=(*BASELINE, 255), width=scale)
        else:
            dash_x = left
            while dash_x < right:
                draw.line(
                    (dash_x, y, min(right, dash_x + 4 * scale), y),
                    fill=(*GRID, 255),
                    width=scale,
                )
                dash_x += 9 * scale
        tw, th, _tx, ty = _text_metrics(draw, str(tick), axis_font)
        draw.text(
            (left - 12 * scale - tw, y - th / 2 - ty),
            str(tick),
            fill=(*MUTED, 255),
            font=axis_font,
        )

    # 3) 半透明数据与故障图层
    overlay = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    ov = ImageDraw.Draw(overlay)

    # 故障淡红竖向背景带
    for gap_start, gap_end in explicit_gaps:
        gx0 = x_at(gap_start)
        gx1 = max(gx0 + 3 * scale, x_at(gap_end))
        ov.rectangle((gx0, top, gx1, bottom), fill=(*UNREACHABLE, 28))
        ov.line((gx0, top, gx0, bottom), fill=(*UNREACHABLE, 85), width=scale)

    runs = split_series_on_gaps(series, explicit_gaps=explicit_gaps)

    if chart_mode == "sparse_impulse":
        nonzero_points = [point for point in series if point.count > 0]
        for point in nonzero_points:
            half_bucket_sec = max(display_interval // 2, point.resolution_minutes * 30)
            cx = x_at(point.timestamp)
            bucket_px = x_at(point.timestamp + half_bucket_sec) - x_at(
                point.timestamp - half_bucket_sec
            )
            bar_w = max(6 * scale, min(14 * scale, bucket_px))
            bx0 = max(left, cx - bar_w / 2)
            bx1 = min(right, cx + bar_w / 2)
            y_peak = y_at(point.count)
            ov.rounded_rectangle(
                (bx0, y_peak, bx1, bottom),
                radius=min(3 * scale, (bx1 - bx0) / 2),
                fill=(*PEAK_COLOR, 70),
                outline=(*PEAK_COLOR, 185),
                width=scale,
            )
            if point.stats_complete and point.avg_count is not None and point.avg_count > 0:
                y_avg = min(bottom - 3 * scale, y_at(point.avg_count))
                ov.rounded_rectangle(
                    (bx0 + scale, y_avg, bx1 - scale, bottom),
                    radius=min(2 * scale, max(1.0, (bx1 - bx0) / 2 - scale)),
                    fill=(*AVG_COLOR, 225),
                )
            radius = 4 * scale
            ov.ellipse(
                (cx - radius, y_peak - radius, cx + radius, y_peak + radius),
                fill=(*PEAK_COLOR, 255),
                outline=(*CARD_BG, 255),
                width=scale,
            )

        # 活跃事件簇峰顶胶囊（最多 MAX_SPARSE_BADGES 个，按峰值优先防碰撞）
        clusters = _build_sparse_clusters(
            nonzero_points,
            x_at=x_at,
            merge_distance=44 * scale,
        )
        _draw_cluster_badges(
            ov,
            clusters,
            max_badges=MAX_SPARSE_BADGES,
            y_at=y_at,
            left=left,
            right=right,
            top=top,
            scale=scale,
            font=badge_font,
        )

    elif chart_mode == "range_band":
        band_interval = calculate_band_display_interval(
            duration_seconds,
            plot_width_pixels=plot_width / scale,
            min_interval_seconds=display_interval,
        )
        for run in runs:
            run_min_ts = run[0].timestamp - max(30, run[0].resolution_minutes * 30)
            run_max_ts = run[-1].timestamp + max(30, run[-1].resolution_minutes * 30)
            if band_interval > display_interval and len(run) >= 2:
                band_run = aggregate_history_max(
                    run,
                    int(start_time),
                    int(end_time),
                    interval_seconds=band_interval,
                )
            else:
                band_run = list(run)
            if not band_run:
                continue

            def clamped_x(timestamp: int, _lo: int = run_min_ts, _hi: int = run_max_ts) -> float:
                return x_at(min(_hi, max(_lo, timestamp)))

            if len(band_run) == 1:
                point = band_run[0]
                cx = clamped_x(point.timestamp)
                y_max = y_at(point.count)
                y_low = y_at(point.min_count if point.min_count is not None else 0)
                if y_low > y_max:
                    ov.line((cx, y_low, cx, y_max), fill=(*PEAK_COLOR, 160), width=2 * scale)
                radius = 4 * scale
                marker_y = (
                    y_at(point.avg_count)
                    if point.stats_complete and point.avg_count is not None
                    else y_max
                )
                marker_color = AVG_COLOR if point.stats_complete else PEAK_COLOR
                ov.ellipse(
                    (cx - radius, marker_y - radius, cx + radius, marker_y + radius),
                    fill=(*marker_color, 255),
                    outline=(*CARD_BG, 255),
                    width=scale,
                )
                continue

            raw_peak_pts = [
                (clamped_x(point.timestamp), y_at(point.count))
                for point in band_run
            ]
            smooth_peak_pts = monotone_cubic_interpolate(
                raw_peak_pts,
                samples_per_segment=6,
                min_y=top,
                max_y=bottom,
            )
            peak_poly = (
                [(smooth_peak_pts[0][0], bottom)]
                + smooth_peak_pts
                + [(smooth_peak_pts[-1][0], bottom)]
            )
            ov.polygon(peak_poly, fill=(*PEAK_COLOR, 34))
            ov.line(
                smooth_peak_pts,
                fill=(*PEAK_COLOR, 145),
                width=scale,
                joint="curve",
            )

            # 按 stats_complete 分段绘制保形平滑均值主线；旧数据段仅绘平滑峰值线，不伪造均值
            complete_subruns: list[list[TrendSeriesPoint]] = []
            incomplete_subruns: list[list[TrendSeriesPoint]] = []
            for point in band_run:
                if point.stats_complete and point.avg_count is not None:
                    if not complete_subruns:
                        complete_subruns.append([point])
                    else:
                        complete_subruns[-1].append(point)
                    if incomplete_subruns and incomplete_subruns[-1]:
                        incomplete_subruns.append([])
                else:
                    if not incomplete_subruns:
                        incomplete_subruns.append([point])
                    else:
                        incomplete_subruns[-1].append(point)
                    if complete_subruns and complete_subruns[-1]:
                        complete_subruns.append([])

            for subrun in incomplete_subruns:
                if len(subrun) >= 2:
                    raw_sub = [
                        (clamped_x(point.timestamp), y_at(point.count))
                        for point in subrun
                    ]
                    smooth_sub = monotone_cubic_interpolate(
                        raw_sub,
                        samples_per_segment=6,
                        min_y=top,
                        max_y=bottom,
                    )
                    ov.line(
                        smooth_sub,
                        fill=(*PEAK_COLOR, 205),
                        width=max(2, int(round(1.5 * scale))),
                        joint="curve",
                    )

            for subrun in complete_subruns:
                if not subrun:
                    continue
                raw_avg_pts = [
                    (clamped_x(point.timestamp), y_at(float(point.avg_count or 0.0)))
                    for point in subrun
                ]
                if len(raw_avg_pts) >= 2:
                    smooth_avg_pts = monotone_cubic_interpolate(
                        raw_avg_pts,
                        samples_per_segment=6,
                        min_y=top,
                        max_y=bottom,
                    )
                    avg_poly = (
                        [(smooth_avg_pts[0][0], bottom)]
                        + smooth_avg_pts
                        + [(smooth_avg_pts[-1][0], bottom)]
                    )
                    ov.polygon(avg_poly, fill=(*AVG_COLOR, 52))
                    ov.line(
                        smooth_avg_pts,
                        fill=(*AVG_COLOR, 255),
                        width=2 * scale,
                        joint="curve",
                    )
                else:
                    cx, cy = raw_avg_pts[0]
                    radius = 3.5 * scale
                    ov.ellipse(
                        (cx - radius, cy - radius, cx + radius, cy + radius),
                        fill=(*AVG_COLOR, 255),
                        outline=(*CARD_BG, 255),
                        width=scale,
                    )

    elif chart_mode == "daily_tri_linear":
        # 长周期（>10天）按自然日/多日干脆折线三层包络（峰 Max / 均 Avg / 谷 Min，不平滑）
        daily_interval = calculate_daily_line_interval(
            duration_seconds,
            plot_width_pixels=plot_width / scale,
            min_interval_seconds=max(DAY_SECONDS, display_interval),
        )
        daily_series = aggregate_history_max(
            series,
            int(start_time),
            int(end_time),
            interval_seconds=daily_interval,
        )
        major_gaps = [
            (gap_start, gap_end)
            for gap_start, gap_end in explicit_gaps
            if gap_end - gap_start >= daily_interval
        ]
        daily_runs = split_series_on_gaps(
            daily_series,
            explicit_gaps=major_gaps,
        )
        show_peak_dots = len(daily_series) <= 45

        for daily_run in daily_runs:
            if not daily_run:
                continue
            if len(daily_run) == 1:
                point = daily_run[0]
                cx = x_at(point.timestamp)
                y_max = y_at(point.count)
                y_low = y_at(
                    point.min_count
                    if point.stats_complete and point.min_count is not None
                    else 0
                )
                if y_low > y_max:
                    ov.line((cx, y_low, cx, y_max), fill=(*PEAK_COLOR, 180), width=2 * scale)
                radius = 3.5 * scale
                ov.ellipse(
                    (cx - radius, y_max - radius, cx + radius, y_max + radius),
                    fill=(*PEAK_COLOR, 240),
                    outline=(*CARD_BG, 255),
                    width=scale,
                )
                if point.stats_complete and point.avg_count is not None:
                    cy_avg = y_at(point.avg_count)
                    ov.ellipse(
                        (cx - radius, cy_avg - radius, cx + radius, cy_avg + radius),
                        fill=(*AVG_COLOR, 255),
                        outline=(*CARD_BG, 255),
                        width=scale,
                    )
                continue

            # 按 stats_complete 分段，旧无统计历史段仅绘干脆峰值线，不伪造均值或谷值
            complete_subruns: list[list[TrendSeriesPoint]] = []
            incomplete_subruns: list[list[TrendSeriesPoint]] = []
            for point in daily_run:
                if (
                    point.stats_complete
                    and point.avg_count is not None
                    and point.min_count is not None
                ):
                    if not complete_subruns:
                        complete_subruns.append([point])
                    else:
                        complete_subruns[-1].append(point)
                    if incomplete_subruns and incomplete_subruns[-1]:
                        incomplete_subruns.append([])
                else:
                    if not incomplete_subruns:
                        incomplete_subruns.append([point])
                    else:
                        incomplete_subruns[-1].append(point)
                    if complete_subruns and complete_subruns[-1]:
                        complete_subruns.append([])

            for subrun in incomplete_subruns:
                if len(subrun) >= 2:
                    pts_pk = [(x_at(point.timestamp), y_at(point.count)) for point in subrun]
                    ov.polygon(
                        [(pts_pk[0][0], bottom)] + pts_pk + [(pts_pk[-1][0], bottom)],
                        fill=(*PEAK_COLOR, 32),
                    )
                    ov.line(
                        pts_pk,
                        fill=(*PEAK_COLOR, 205),
                        width=max(2, int(round(1.5 * scale))),
                        joint="curve",
                    )

            for subrun in complete_subruns:
                if not subrun:
                    continue
                if len(subrun) == 1:
                    point = subrun[0]
                    cx = x_at(point.timestamp)
                    y_max = y_at(point.count)
                    y_min = y_at(int(point.min_count or 0))
                    if y_min > y_max:
                        ov.line((cx, y_min, cx, y_max), fill=(*PEAK_COLOR, 180), width=2 * scale)
                    continue
                pts_max = [(x_at(point.timestamp), y_at(point.count)) for point in subrun]
                pts_avg = [
                    (x_at(point.timestamp), y_at(float(point.avg_count or 0.0)))
                    for point in subrun
                ]
                pts_min = [
                    (x_at(point.timestamp), y_at(int(point.min_count or 0)))
                    for point in subrun
                ]
                ov.polygon(pts_max + list(reversed(pts_min)), fill=(*PEAK_COLOR, 36))
                ov.line(
                    pts_max,
                    fill=(*PEAK_COLOR, 200),
                    width=max(2, int(round(1.5 * scale))),
                    joint="curve",
                )
                ov.polygon(pts_avg + list(reversed(pts_min)), fill=(*AVG_COLOR, 50))
                ov.line(pts_avg, fill=(*AVG_COLOR, 255), width=2 * scale, joint="curve")
                ov.line(
                    pts_min,
                    fill=(*MIN_COLOR, 230),
                    width=max(2, int(round(1.5 * scale))),
                    joint="curve",
                )

            if show_peak_dots:
                dot_r = 2.6 * scale
                for point in daily_run:
                    if point.count > 0:
                        px = x_at(point.timestamp)
                        py = y_at(point.count)
                        ov.ellipse(
                            (px - dot_r, py - dot_r, px + dot_r, py + dot_r),
                            fill=(*PEAK_COLOR, 240),
                            outline=(*CARD_BG, 255),
                            width=scale,
                        )

    else:
        # capsule_bars：短周期（<=48h）紧凑圆角均值柱 + 半透明峰值浮帽（零尖刺）
        bar_interval = calculate_capsule_bar_interval(
            duration_seconds,
            plot_width_pixels=plot_width / scale,
            min_interval_seconds=display_interval,
        )
        slot_px = plot_width * (bar_interval / duration_seconds)
        bar_w = max(5 * scale, min(20 * scale, slot_px * 0.72))
        all_bar_points: list[TrendSeriesPoint] = []
        nonzero_bar_points: list[TrendSeriesPoint] = []
        for run in runs:
            run_min_ts = run[0].timestamp - max(30, run[0].resolution_minutes * 30)
            run_max_ts = run[-1].timestamp + max(30, run[-1].resolution_minutes * 30)
            if bar_interval > display_interval and len(run) >= 2:
                bar_run = aggregate_history_max(
                    run,
                    int(start_time),
                    int(end_time),
                    interval_seconds=bar_interval,
                )
            else:
                bar_run = list(run)
            all_bar_points.extend(bar_run)
            for point in bar_run:
                if point.count <= 0:
                    continue
                nonzero_bar_points.append(point)
                clamped_ts = min(run_max_ts, max(run_min_ts, point.timestamp))
                cx = x_at(clamped_ts)
                bx0 = max(left, cx - bar_w / 2.0)
                bx1 = min(right, cx + bar_w / 2.0)
                if bx1 - bx0 < 2 * scale:
                    bx1 = min(right, bx0 + 2 * scale)
                y_peak = y_at(point.count)
                ov.rounded_rectangle(
                    (bx0, y_peak, bx1, bottom),
                    radius=min(3 * scale, (bx1 - bx0) / 2.0),
                    fill=(*PEAK_COLOR, 54),
                    outline=(*PEAK_COLOR, 125),
                    width=scale,
                )
                ov.rounded_rectangle(
                    (bx0, y_peak, bx1, min(bottom, y_peak + 2.5 * scale)),
                    radius=min(1.5 * scale, (bx1 - bx0) / 2.0),
                    fill=(*PEAK_COLOR, 235),
                )
                if (
                    point.stats_complete
                    and point.avg_count is not None
                    and point.avg_count > 0
                ):
                    y_avg = min(bottom - 3 * scale, y_at(point.avg_count))
                    inner_x0 = bx0 + scale
                    inner_x1 = bx1 - scale
                    if inner_x1 > inner_x0:
                        ov.rounded_rectangle(
                            (inner_x0, y_avg, inner_x1, bottom),
                            radius=min(2.5 * scale, (inner_x1 - inner_x0) / 2.0),
                            fill=(*AVG_COLOR, 218),
                        )

        # 短周期本身也极稀疏（如长草服查 24h）时，同样在孤立峰顶附带时长胶囊
        if nonzero_bar_points:
            short_nonzero_ratio = len(nonzero_bar_points) / max(1, len(all_bar_points))
            short_clusters = _build_sparse_clusters(
                nonzero_bar_points,
                x_at=x_at,
                merge_distance=max(bar_w * 2.5, 36 * scale),
            )
            if (
                short_nonzero_ratio <= 0.12
                and len(short_clusters) <= MAX_SHORT_SPARSE_BADGES
            ):
                _draw_cluster_badges(
                    ov,
                    short_clusters,
                    max_badges=MAX_SHORT_SPARSE_BADGES,
                    y_at=y_at,
                    left=left,
                    right=right,
                    top=top,
                    scale=scale,
                    font=badge_font,
                )

    # 4) 底部精致健康状态条（取代 -1 刻度：底灰无数据 -> 深绿正常在线 -> 珊瑚红故障）
    strip_y0 = bottom + STATUS_STRIP_GAP * scale
    strip_y1 = strip_y0 + STATUS_STRIP_HEIGHT * scale
    strip_r = (STATUS_STRIP_HEIGHT / 2.0) * scale
    ov.rounded_rectangle(
        (left, strip_y0, right, strip_y1),
        radius=strip_r,
        fill=(*STATUS_UNKNOWN, 255),
    )
    for run in runs:
        if not run:
            continue
        first_half = max(30, run[0].resolution_minutes * 30)
        last_half = max(30, run[-1].resolution_minutes * 30)
        sx0 = x_at(run[0].timestamp - first_half)
        sx1 = max(sx0 + 2 * scale, x_at(run[-1].timestamp + last_half))
        ov.rounded_rectangle(
            (sx0, strip_y0, sx1, strip_y1),
            radius=strip_r,
            fill=(*STATUS_ONLINE, 255),
        )
    for gap_start, gap_end in explicit_gaps:
        gx0 = x_at(gap_start)
        gx1 = max(gx0 + 4 * scale, x_at(gap_end))
        gx1 = min(right, gx1)
        gx0 = min(gx0, right - 4 * scale)
        ov.rounded_rectangle(
            (gx0, strip_y0, gx1, strip_y1),
            radius=min(strip_r, (gx1 - gx0) / 2),
            fill=(*UNREACHABLE, 245),
        )

    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    # 5) 自然时间 X 轴标签
    raw_ticks = build_natural_time_ticks(start_time, end_time)
    tick_xs = [x_at(ts) for ts, _txt in raw_ticks]
    axis_labels = select_natural_time_labels(
        raw_ticks,
        tick_xs,
        draw=draw,
        font=axis_font,
        left_bound=left,
        right_bound=right,
        min_gap=16 * scale,
    )
    for label in axis_labels:
        _tw, _th, tx, ty = _text_metrics(draw, label.text, axis_font)
        draw.text(
            (label.left - tx, strip_y1 + 10 * scale - ty),
            label.text,
            fill=(*MUTED, 255),
            font=axis_font,
        )

    # 6) 底部紧凑图例
    legend_y = (height - 34) * scale
    legend_x = left
    has_complete_stats = any(
        point.stats_complete and point.avg_count is not None
        for point in series
    )
    if chart_mode == "sparse_impulse":
        legend_items = [("短时峰值脉冲", _blend_rgb(PEAK_COLOR, CARD_BG, 0.72))]
        if has_complete_stats:
            legend_items.append(("桶内均值", AVG_COLOR))
    elif chart_mode == "daily_tri_linear":
        if has_complete_stats:
            legend_items = [
                ("每日峰值 (Max)", _blend_rgb(PEAK_COLOR, CARD_BG, 0.78)),
                ("每日均值 (Avg)", AVG_COLOR),
                ("每日谷值 (Min)", MIN_COLOR),
            ]
        else:
            legend_items = [("每日峰值 (Max)", _blend_rgb(PEAK_COLOR, CARD_BG, 0.78))]
    elif chart_mode == "range_band":
        legend_items = [
            (
                "区间峰值包络" if has_complete_stats else "区间峰值趋势",
                _blend_rgb(PEAK_COLOR, CARD_BG, 0.65),
            )
        ]
        if has_complete_stats:
            legend_items.append(("时间加权均值", AVG_COLOR))
    else:
        legend_items = [
            (
                "短时峰值上限" if has_complete_stats else "区间峰值人数",
                _blend_rgb(PEAK_COLOR, CARD_BG, 0.68),
            )
        ]
        if has_complete_stats:
            legend_items.append(("持续在线均值", AVG_COLOR))
    legend_items.append(("服务在线", STATUS_ONLINE))
    if explicit_gaps:
        legend_items.append(("离线 / 不可达", UNREACHABLE))

    for legend_text, color in legend_items:
        draw.rounded_rectangle(
            (legend_x, legend_y + 1 * scale, legend_x + 10 * scale, legend_y + 9 * scale),
            radius=2 * scale,
            fill=(*color, 255),
        )
        tw, th, tx, ty = _text_metrics(draw, legend_text, badge_font)
        draw.text(
            (legend_x + 15 * scale - tx, legend_y + 5 * scale - th / 2 - ty),
            legend_text,
            fill=(*MUTED, 255),
            font=badge_font,
        )
        legend_x += tw + 30 * scale

    output = canvas.convert("RGB").resize(
        (width, height),
        Image.Resampling.LANCZOS,
    )
    output = output.quantize(
        colors=OUTPUT_PALETTE_COLORS,
        method=Image.Quantize.MAXCOVERAGE,
        dither=Image.Dither.NONE,
    )
    buffer = io.BytesIO()
    output.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")
