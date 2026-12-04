from __future__ import annotations

import base64
import inspect
import io
import math
import re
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
DEFAULT_CHART_WIDTH = 1500
DEFAULT_CHART_HEIGHT = 780
LOGICAL_BASE_WIDTH = 1000.0
LOGICAL_BASE_HEIGHT = 520.0
PLOT_LEFT_LOGICAL = 56
PLOT_RIGHT_LOGICAL = 28
PLOT_TOP_LOGICAL = 110
PLOT_BOTTOM_PADDING_LOGICAL = 86
PLOT_LEFT_PIXELS = int(round(PLOT_LEFT_LOGICAL * DEFAULT_CHART_WIDTH / LOGICAL_BASE_WIDTH))
PLOT_RIGHT_PADDING_PIXELS = int(
    round(PLOT_RIGHT_LOGICAL * DEFAULT_CHART_WIDTH / LOGICAL_BASE_WIDTH)
)
PLOT_BOTTOM_PADDING_PIXELS = int(
    round(PLOT_BOTTOM_PADDING_LOGICAL * DEFAULT_CHART_HEIGHT / LOGICAL_BASE_HEIGHT)
)
POINT_VISIBILITY_SPACING = 8
CAPSULE_MIN_TARGET_BARS = 48
CAPSULE_MAX_TARGET_BARS = 90
CAPSULE_SLOT_SPACING_PIXELS = 9.5
SOFT_Y_FLOOR = 4
STATUS_STRIP_HEIGHT = 5
STATUS_STRIP_GAP = 10
MIN_QUERY_INTERVAL_SECONDS = 60
_SUPPORTS_ROUNDED_CORNERS = (
    "corners" in inspect.signature(ImageDraw.ImageDraw.rounded_rectangle).parameters
)
_TITLE_ID_PREFIX_RE = re.compile(r"^(\[\d+\])(.+)$")
DAY_SECONDS = 24 * 60 * 60
TWO_DAYS_SECONDS = 2 * DAY_SECONDS
DAY_DIVIDER_MIN_DURATION_SECONDS = 2 * DAY_SECONDS
DAY_DIVIDER_MAX_DURATION_SECONDS = 8 * DAY_SECONDS
WEEK_DIVIDER_MAX_DURATION_SECONDS = 8 * 7 * DAY_SECONDS
MONTH_DIVIDER_MAX_DURATION_SECONDS = 365 * DAY_SECONDS
MAX_SPARSE_BADGES = 6
MAX_SHORT_SPARSE_BADGES = 4
MAX_MIXED_SPARSE_BADGES = 4
MIXED_SPARSE_LOW_DUTY_RATIO = 0.04

# 全跨度统一胶囊柱分桶：全部严格整除 24 小时（分钟档整除 60 分钟）或为 24 小时整数倍
_CAPSULE_BAR_INTERVALS_SECONDS = (
    60,
    2 * 60,
    3 * 60,
    5 * 60,
    6 * 60,
    10 * 60,
    15 * 60,
    20 * 60,
    30 * 60,
    60 * 60,
    2 * 60 * 60,
    3 * 60 * 60,
    4 * 60 * 60,
    6 * 60 * 60,
    8 * 60 * 60,
    12 * 60 * 60,
    DAY_SECONDS,
    2 * DAY_SECONDS,
    3 * DAY_SECONDS,
    4 * DAY_SECONDS,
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

# 统一深海石墨无框暗色系（确保 128 色 FASTOCTREE 量化下纯净无偏色）
CANVAS_BG = (16, 21, 30)
CARD_BG = CANVAS_BG
CARD_BORDER = (32, 41, 56)
HEADER_DIVIDER = (31, 40, 55)
KPI_BG = (22, 29, 41)
KPI_BORDER = (38, 48, 66)
DAY_BAND_BG = (22, 29, 41)
DAY_DIVIDER = (36, 46, 63)
BACKGROUND = CANVAS_BG
FOREGROUND = (241, 245, 249)
ID_ACCENT = (125, 211, 252)
MUTED = (138, 150, 171)
GRID = (34, 43, 58)
BASELINE = (58, 71, 93)
PEAK_COLOR = (56, 189, 248)
AVG_COLOR = (52, 211, 153)
AVG_CAP_COLOR = (110, 231, 183)
CURVE = PEAK_COLOR
POINT = PEAK_COLOR
UNREACHABLE = (248, 113, 113)
STATUS_ONLINE = (36, 134, 105)
STATUS_UNKNOWN = (34, 43, 58)
BADGE_BG = (26, 36, 52)
BADGE_TEXT = (226, 242, 255)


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


@dataclass(frozen=True)
class MixedSparseAnnotation:
    center_x: float
    anchor_count: float
    text: str
    priority: float
    kind: str
    span_x0: float
    span_x1: float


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


def time_band_label(duration_seconds: int | float) -> str | None:
    """返回当前跨度对应的背景交替带周期说明（不足 2 天返回 None）。"""
    duration = float(duration_seconds)
    if duration < DAY_DIVIDER_MIN_DURATION_SECONDS:
        return None
    if duration <= DAY_DIVIDER_MAX_DURATION_SECONDS:
        return "跨日带"
    if duration <= WEEK_DIVIDER_MAX_DURATION_SECONDS:
        return "跨周带"
    if duration <= MONTH_DIVIDER_MAX_DURATION_SECONDS:
        return "跨月带"
    return "跨年带"


def build_time_band_dividers(
    start_time: int | float,
    end_time: int | float,
) -> list[int]:
    """按北京时间生成四级中性背景交替带分界点（严格排除窗口首尾）：

    - 2 天～8 天（含两端）：跨日带（每日 00:00）
    - 8 天～8 周（<=56 天）：跨周带（每周一 00:00）
    - 8 周～1 年（<=365 天）：跨月带（每月 1 日 00:00）
    - 1 年以上（>365 天）：跨年带（每年 1 月 1 日 00:00）
    """
    duration_seconds = float(end_time) - float(start_time)
    if duration_seconds < DAY_DIVIDER_MIN_DURATION_SECONDS:
        return []
    if duration_seconds <= DAY_DIVIDER_MAX_DURATION_SECONDS:
        return build_day_divider_timestamps(start_time, end_time)

    start_dt = datetime.fromtimestamp(start_time, SHANGHAI_TZ)
    dividers: list[int] = []
    if duration_seconds <= WEEK_DIVIDER_MAX_DURATION_SECONDS:
        candidate_date = start_dt.date() - timedelta(days=start_dt.weekday())
        while True:
            boundary = datetime.combine(
                candidate_date,
                datetime_time.min,
                SHANGHAI_TZ,
            )
            timestamp = int(boundary.timestamp())
            if timestamp >= end_time:
                break
            if timestamp > start_time:
                dividers.append(timestamp)
            candidate_date += timedelta(days=7)
    elif duration_seconds <= MONTH_DIVIDER_MAX_DURATION_SECONDS:
        current = datetime(start_dt.year, start_dt.month, 1, tzinfo=SHANGHAI_TZ)
        while True:
            timestamp = int(current.timestamp())
            if timestamp >= end_time:
                break
            if timestamp > start_time:
                dividers.append(timestamp)
            current = _next_month_start(current)
    else:
        year = start_dt.year
        while True:
            timestamp = int(datetime(year, 1, 1, tzinfo=SHANGHAI_TZ).timestamp())
            if timestamp >= end_time:
                break
            if timestamp > start_time:
                dividers.append(timestamp)
            year += 1
    return dividers


def max_data_points_for_width(width: int = DEFAULT_CHART_WIDTH) -> int:
    """Grafana 风格：按逻辑绘图区像素宽度计算查询点数上限。

    默认 1500x780 画布为 1.5x 高清输出（逻辑画布 1000x520），按逻辑宽度换算
    可保证 7d=15m、30d=1h、365d=12h、3650d=7d 与分层存储严格整除对齐。
    """
    dpi_scale = DEFAULT_CHART_WIDTH / LOGICAL_BASE_WIDTH
    logical_width = (
        int(round(width / dpi_scale))
        if int(width) >= DEFAULT_CHART_WIDTH
        else int(width)
    )
    return max(
        2,
        logical_width - PLOT_LEFT_LOGICAL - PLOT_RIGHT_LOGICAL,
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


def calculate_capsule_bar_interval(
    duration_seconds: int,
    *,
    plot_width_pixels: float,
    min_interval_seconds: int = MIN_QUERY_INTERVAL_SECONDS,
) -> int:
    """计算全跨度统一圆角胶囊柱的 24 小时对齐分桶宽度（目标 48~90 根）。

    采用单一连续候选序列（整除 60 分钟 / 整除 24 小时 / 24 小时整数倍），
    默认 1000px 画布下取第一个使柱数 <= 90 的档位：
    - 短中周期：7h=5m(84)、24h=20m(72)、48h=1h(48)、3d=1h(72)、7d=2h(84)、10d=3h(80)、14d=4h(84)
    - 中长周期：15d=4h(90)、20d=6h(80)、30d=8h(90)、45d=12h(90)、60d=1d(60)、90d=1d(90)、180d=2d(90)、365d=7d(52)
    """
    duration = max(1, int(duration_seconds))
    target_bars = max(
        CAPSULE_MIN_TARGET_BARS,
        min(
            CAPSULE_MAX_TARGET_BARS,
            int(float(plot_width_pixels) / CAPSULE_SLOT_SPACING_PIXELS),
        ),
    )
    raw = max(float(min_interval_seconds), duration / float(target_bars))
    for candidate in _CAPSULE_BAR_INTERVALS_SECONDS:
        if candidate >= raw:
            return candidate
    largest = _CAPSULE_BAR_INTERVALS_SECONDS[-1]
    return int(math.ceil(raw / largest) * largest)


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
    """按时间范围与活跃稀疏度选择统一的胶囊视觉形态（无折线尖刺/梳子）。

    - ``sparse_impulse``：中长周期（>48h）且极稀疏“长草服”，按精确时刻绘脉冲胶囊 + 峰顶时长标签。
    - ``capsule_bars``：全跨度统一圆角胶囊柱（目标 48~90 根、严格 24 小时整除/倍数分桶）；
      若极稀疏则自动在孤立峰顶附带时长胶囊。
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

    return "capsule_bars"


def format_interval(interval_seconds: int) -> str:
    interval = max(1, int(interval_seconds))
    if interval % (24 * 60 * 60) == 0:
        return f"{interval // (24 * 60 * 60)} 天"
    if interval % (60 * 60) == 0:
        return f"{interval // (60 * 60)} 小时"
    if interval % 60 == 0:
        return f"{interval // 60} 分钟"
    return f"{interval} 秒"


def format_active_duration(
    active_minutes: float,
    *,
    day_threshold_hours: float = 24.0,
    compact: bool = False,
) -> str:
    """按实际有人时长动态进位单位（分钟 → 小时 → 天），避免 60 分钟或数千小时的边界别扭。"""
    minutes = max(0.0, float(active_minutes))
    sep = "" if compact else " "
    if minutes <= 0:
        return f"0{sep}分钟"
    if minutes < 1.0:
        return "约1分钟"
    if minutes < 59.5:
        return f"{round(minutes)}{sep}分钟"
    hours = minutes / 60.0
    hour_cutoff = (
        day_threshold_hours - 0.5
        if day_threshold_hours >= 10.0
        else day_threshold_hours
    )
    if hours < hour_cutoff:
        if hours < 10.0:
            value = f"{hours:.1f}".rstrip("0").rstrip(".")
            return f"{value}{sep}小时"
        return f"{round(hours)}{sep}小时"
    days = hours / 24.0
    if days < 10.0:
        value = f"{days:.1f}".rstrip("0").rstrip(".")
        return f"{value}{sep}天"
    return f"{round(days)}{sep}天"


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
    elif duration <= 2 * 365 * DAY_SECONDS:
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
    elif duration <= 4 * 365 * DAY_SECONDS:
        year = start_dt.year
        while year <= end_dt.year:
            for month in (1, 7):
                candidate = datetime(year, month, 1, tzinfo=SHANGHAI_TZ)
                ts = int(candidate.timestamp())
                if start_ts <= ts <= end_ts:
                    label = (
                        candidate.strftime("%Y-%m")
                        if month == 1 or not ticks
                        else "07月"
                    )
                    ticks.append((ts, label))
            year += 1
    else:
        year = start_dt.year
        while year <= end_dt.year:
            candidate = datetime(year, 1, 1, tzinfo=SHANGHAI_TZ)
            ts = int(candidate.timestamp())
            if start_ts <= ts <= end_ts:
                ticks.append((ts, f"{year}年"))
            year += 1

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


def _draw_top_rounded_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    *,
    radius: float,
    fill: tuple[int, int, int, int] | None = None,
    outline: tuple[int, int, int, int] | None = None,
    width: int = 1,
) -> None:
    """绘制顶部圆角、底部贴齐基线的柱形（兼容 Pillow 9.1~12.x）。"""
    x0, y0, x1, y1 = box
    box_w = x1 - x0
    box_h = y1 - y0
    if box_w <= 0 or box_h <= 0:
        return
    ix0 = int(round(x0))
    iy0 = int(round(y0))
    ix1 = int(round(x1))
    iy1 = int(round(y1))
    int_w = ix1 - ix0
    int_h = iy1 - iy0
    stroke_w = max(1, int(round(width)))
    # Pillow 对部分圆角 corners=(True, True, False, False) 先 round 坐标，
    # 再按 top=[x0+r+1, ..., x1-r-1, ...] 与 left/right=[..., y0+r+1, ..., y1]
    # 绘边框和填充，需保证 2*r+2 <= int_w 且 r <= int_h-1，防止奇数宽柱触发 ValueError。
    max_r = min((int_w - 2) // 2, int_h - 1)
    r = min(float(radius), float(max_r))
    if r < 1.0:
        draw.rectangle(
            (ix0, iy0, ix1, iy1),
            fill=fill,
            outline=outline,
            width=stroke_w,
        )
        return
    if _SUPPORTS_ROUNDED_CORNERS:
        draw.rounded_rectangle(
            (ix0, iy0, ix1, iy1),
            radius=r,
            fill=fill,
            outline=outline,
            width=stroke_w,
            corners=(True, True, False, False),
        )
        return
    steps = 6
    points: list[tuple[float, float]] = [(ix0, iy1), (ix0, iy0 + r)]
    for i in range(1, steps + 1):
        angle = math.pi - (math.pi / 2.0) * (i / steps)
        points.append((ix0 + r + r * math.cos(angle), iy0 + r - r * math.sin(angle)))
    points.append((ix1 - r, iy0))
    for i in range(1, steps + 1):
        angle = (math.pi / 2.0) * (1.0 - i / steps)
        points.append((ix1 - r + r * math.cos(angle), iy0 + r - r * math.sin(angle)))
    points.append((ix1, iy1))
    draw.polygon(points, fill=fill, outline=outline)


def _split_title_id_prefix(text: str) -> tuple[str, str]:
    match = _TITLE_ID_PREFIX_RE.match(text)
    if match is None:
        return "", text
    return match.group(1), match.group(2)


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
        duration_text = format_active_duration(
            active_minutes,
            day_threshold_hours=48.0,
        )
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
        return (
            "新记录有人",
            format_active_duration(active_minutes, day_threshold_hours=48.0),
            AVG_COLOR,
        )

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
    scale: int | float,
    font: ImageFont.ImageFont,
) -> None:
    stroke_w = max(1, int(round(scale)))
    prioritized = sorted(
        clusters,
        key=lambda item: (-item.peak_count, item.center_x),
    )[:max_badges]
    placed_boxes: list[tuple[float, float, float, float]] = []
    for cluster in sorted(prioritized, key=lambda item: item.center_x):
        if cluster.stats_complete:
            dur_text = format_active_duration(
                cluster.active_minutes,
                day_threshold_hours=24.0,
                compact=True,
            )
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
            outline=(*PEAK_COLOR, 135),
            width=stroke_w,
        )
        draw.text(
            (px + 7 * scale - tx, py + 4 * scale - ty),
            badge_text,
            fill=(*BADGE_TEXT, 255),
            font=font,
        )


def detect_mixed_sparse_annotations(
    all_bar_points: Sequence[TrendSeriesPoint],
    *,
    start_time: int,
    end_time: int,
    bar_interval: int,
    x_at: Any,
    left: float,
    right: float,
    bar_w: float,
    scale: int | float,
) -> list[MixedSparseAnnotation]:
    """在密疏混合胶囊柱图中识别两类稀疏区域并生成动态单位标注：

    1. 孤立稀疏事件簇（<=3 柱宽且左右留白均 >= 44px 且 >= 2.4 格）：标 `{峰}人 · 约{分钟/小时/天}`；
    2. 连续低占空稀疏段（>=4 根、单柱活跃占比 <=4%、跨度 >=85px）：标 `稀疏期 · 峰{峰}人 · 累计约{时长}`。
    """
    nonzero = [point for point in all_bar_points if point.count > 0]
    if not nonzero:
        return []

    duration = max(1, int(end_time) - int(start_time))
    plot_width = max(1.0, float(right) - float(left))
    slot_px = plot_width * (bar_interval / duration)
    isolation_px = max(44.0 * scale, slot_px * 2.4)

    def slot_of(point: TrendSeriesPoint) -> int:
        return (point.timestamp + SHANGHAI_OFFSET_SECONDS) // bar_interval

    def is_low_duty(point: TrendSeriesPoint) -> bool:
        if (
            point.stats_complete
            and point.active_minutes is not None
            and point.weight_minutes
        ):
            return (
                point.active_minutes / max(1, point.weight_minutes)
            ) <= MIXED_SPARSE_LOW_DUTY_RATIO
        return False

    groups: list[list[TrendSeriesPoint]] = []
    for point in nonzero:
        if not groups or (slot_of(point) - slot_of(groups[-1][-1])) > 2:
            groups.append([point])
        else:
            groups[-1].append(point)

    annotations: list[MixedSparseAnnotation] = []
    max_chart_count = max(point.count for point in nonzero)

    for index, group in enumerate(groups):
        gx0 = float(x_at(group[0].timestamp))
        gx1 = float(x_at(group[-1].timestamp))
        span_slots = slot_of(group[-1]) - slot_of(group[0]) + 1

        left_gap = (
            gx0 - float(x_at(groups[index - 1][-1].timestamp))
            if index > 0
            else float("inf")
        )
        right_gap = (
            float(x_at(groups[index + 1][0].timestamp)) - gx1
            if index + 1 < len(groups)
            else float("inf")
        )

        is_isolated = (
            span_slots <= 3
            and (gx1 - gx0) <= max(slot_px * 2.5, 40.0 * scale)
            and left_gap >= isolation_px
            and right_gap >= isolation_px
        )
        if is_isolated:
            peak_pt = max(group, key=lambda item: item.count)
            complete = all(
                item.stats_complete and item.active_minutes is not None
                for item in group
            )
            if complete:
                total_mins = sum(
                    float(item.active_minutes)
                    for item in group
                    if item.active_minutes is not None
                )
                dur_text = format_active_duration(
                    total_mins,
                    day_threshold_hours=24.0,
                    compact=True,
                )
                if not dur_text.startswith("约"):
                    dur_text = f"约{dur_text}"
                label = f"{peak_pt.count}人 · {dur_text}"
            else:
                label = f"峰值 {peak_pt.count}人"
            annotations.append(
                MixedSparseAnnotation(
                    center_x=float(x_at(peak_pt.timestamp)),
                    anchor_count=float(peak_pt.count),
                    text=label,
                    priority=100.0 + float(peak_pt.count),
                    kind="isolated",
                    span_x0=max(left, gx0 - bar_w / 2.0),
                    span_x1=min(right, gx1 + bar_w / 2.0),
                )
            )
            continue

        # 宽群体内部：提取连续极低占空比长草段（如 365 天淡季）
        low_runs: list[list[TrendSeriesPoint]] = []
        for point in group:
            if is_low_duty(point) and point.count <= max(4, max_chart_count * 0.45):
                if not low_runs or (slot_of(point) - slot_of(low_runs[-1][-1])) > 2:
                    low_runs.append([point])
                else:
                    low_runs[-1].append(point)
        for run in low_runs:
            rx0 = float(x_at(run[0].timestamp))
            rx1 = float(x_at(run[-1].timestamp))
            if len(run) >= 4 and (rx1 - rx0) >= 85.0 * scale:
                peak_pt = max(run, key=lambda item: item.count)
                total_mins = sum(
                    float(item.active_minutes)
                    for item in run
                    if item.active_minutes is not None
                )
                dur_text = format_active_duration(
                    total_mins,
                    day_threshold_hours=24.0,
                    compact=True,
                )
                if not dur_text.startswith("约"):
                    dur_text = f"约{dur_text}"
                annotations.append(
                    MixedSparseAnnotation(
                        center_x=(rx0 + rx1) / 2.0,
                        anchor_count=float(max(item.count for item in run)),
                        text=f"稀疏期 · 峰{peak_pt.count}人 · 累计{dur_text}",
                        priority=50.0 + (rx1 - rx0) / max(1, scale),
                        kind="lull",
                        span_x0=max(left, rx0 - bar_w / 2.0),
                        span_x1=min(right, rx1 + bar_w / 2.0),
                    )
                )

    return annotations


def _draw_mixed_sparse_annotations(
    draw: ImageDraw.ImageDraw,
    annotations: Sequence[MixedSparseAnnotation],
    *,
    nonzero_points: Sequence[TrendSeriesPoint],
    max_badges: int,
    x_at: Any,
    y_at: Any,
    y_maximum: int,
    left: float,
    right: float,
    top: float,
    scale: int | float,
    font: ImageFont.ImageFont,
) -> None:
    stroke_w = max(1, int(round(scale)))
    prioritized = sorted(
        annotations,
        key=lambda item: (-item.priority, item.center_x),
    )[:max_badges]
    placed_boxes: list[tuple[float, float, float, float]] = []

    for annot in sorted(prioritized, key=lambda item: item.center_x):
        tw, th, tx, ty = _text_metrics(draw, annot.text, font)
        pw = tw + 14 * scale
        ph = th + 8 * scale
        px = min(right - pw, max(left, annot.center_x - pw / 2.0))

        # 避让下方相邻的密集高柱，防止胶囊压住高柱顶部
        local_max = annot.anchor_count
        for point in nonzero_points:
            bx = float(x_at(point.timestamp))
            if px - 6 * scale <= bx <= px + pw + 6 * scale:
                local_max = max(local_max, float(point.count))
        if local_max > annot.anchor_count + max(2.0, y_maximum * 0.25):
            left_tall = any(
                point.count > annot.anchor_count + 2
                for point in nonzero_points
                if px - 6 * scale <= float(x_at(point.timestamp)) < annot.center_x
            )
            right_tall = any(
                point.count > annot.anchor_count + 2
                for point in nonzero_points
                if annot.center_x < float(x_at(point.timestamp)) <= px + pw + 6 * scale
            )
            if left_tall and not right_tall:
                px = min(right - pw, annot.center_x - 8 * scale)
            elif right_tall and not left_tall:
                px = max(left, annot.center_x - pw + 8 * scale)
            local_max = annot.anchor_count
            for point in nonzero_points:
                bx = float(x_at(point.timestamp))
                if px - 4 * scale <= bx <= px + pw + 4 * scale:
                    local_max = max(local_max, float(point.count))

        py = max(top + 4 * scale, y_at(local_max) - ph - 10 * scale)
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

        if annot.kind == "lull":
            bracket_y = py + ph + 4 * scale
            draw.line(
                (annot.span_x0, bracket_y, annot.span_x1, bracket_y),
                fill=(*PEAK_COLOR, 95),
                width=stroke_w,
            )
            draw.line(
                (annot.span_x0, bracket_y, annot.span_x0, bracket_y + 4 * scale),
                fill=(*PEAK_COLOR, 95),
                width=stroke_w,
            )
            draw.line(
                (annot.span_x1, bracket_y, annot.span_x1, bracket_y + 4 * scale),
                fill=(*PEAK_COLOR, 95),
                width=stroke_w,
            )
            mid_x = min(annot.span_x1, max(annot.span_x0, px + pw / 2.0))
            draw.line(
                (mid_x, py + ph, mid_x, bracket_y),
                fill=(*PEAK_COLOR, 95),
                width=stroke_w,
            )
        else:
            peak_y = float(y_at(annot.anchor_count))
            if py + ph + 2 * scale < peak_y - 3 * scale:
                draw.line(
                    (annot.center_x, py + ph + scale, annot.center_x, peak_y - 3 * scale),
                    fill=(*PEAK_COLOR, 110),
                    width=stroke_w,
                )

        draw.rounded_rectangle(
            (px, py, px + pw, py + ph),
            radius=6 * scale,
            fill=(*BADGE_BG, 238),
            outline=(*PEAK_COLOR, 135),
            width=stroke_w,
        )
        draw.text(
            (px + 7 * scale - tx, py + 4 * scale - ty),
            annot.text,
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
    ui = min(width / LOGICAL_BASE_WIDTH, height / LOGICAL_BASE_HEIGHT)
    unit = scale * ui
    stroke_w = max(1, int(round(unit)))
    hairline_w = max(1, int(round(scale * max(0.75, ui * 0.7))))

    canvas = Image.new("RGBA", (width * scale, height * scale), (*CANVAS_BG, 255))
    draw = ImageDraw.Draw(canvas)

    title_font = _load_font(max(12, int(round(24 * unit))))
    subtitle_font = _load_font(max(10, int(round(12 * unit))))
    kpi_label_font = _load_font(max(10, int(round(11.5 * unit))))
    kpi_value_font = _load_font(max(10, int(round(13 * unit))))
    axis_font = _load_font(max(10, int(round(11.5 * unit))))
    legend_font = _load_font(max(10, int(round(10.5 * unit))))
    badge_font = _load_font(max(10, int(round(10 * unit))))

    header_left = PLOT_RIGHT_LOGICAL * unit
    right = width * scale - PLOT_RIGHT_LOGICAL * unit

    # 右上角三行无框纯文字指标（左对齐标签 + 右对齐彩色数值，与绘图区右边齐平）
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
    kpi_label_metrics = [
        _text_metrics(draw, label_text, kpi_label_font)
        for label_text, _val, _col in kpis
    ]
    kpi_value_metrics = [
        _text_metrics(draw, value_text, kpi_value_font)
        for _lbl, value_text, _col in kpis
    ]
    max_label_w = max(item[0] for item in kpi_label_metrics)
    max_value_w = max(item[0] for item in kpi_value_metrics)
    kpi_col_gap = 18 * unit
    kpi_block_w = max_label_w + kpi_col_gap + max_value_w
    kpi_block_left = right - kpi_block_w
    kpi_first_y = 22 * unit
    kpi_row_step = 20 * unit
    for row_index, ((label_text, value_text, value_color), lm, vm) in enumerate(
        zip(kpis, kpi_label_metrics, kpi_value_metrics)
    ):
        row_cy = kpi_first_y + row_index * kpi_row_step + 8 * unit
        _lw, lh, lx, ly = lm
        vw, vh, vx, vy = vm
        draw.text(
            (kpi_block_left - lx, row_cy - lh / 2.0 - ly),
            label_text,
            fill=(*MUTED, 255),
            font=kpi_label_font,
        )
        draw.text(
            (right - vw - vx, row_cy - vh / 2.0 - vy),
            value_text,
            fill=(*value_color, 255),
            font=kpi_value_font,
        )

    # 左上角标题（细长主题色竖条贯穿主副标题 + [ID] 柔和强调 + 清晰主标题与时间副标题）
    accent_bar_w = 3.5 * unit
    accent_gap = 12 * unit
    title_x = header_left + accent_bar_w + accent_gap
    header_max_width = max(160 * unit, kpi_block_left - title_x - 20 * unit)
    clean_server_name = " ".join(str(server_name).splitlines())
    title_text = _fit_text(draw, clean_server_name, title_font, header_max_width)
    _tw_full, _th_full, tx_full, ty_full = _text_metrics(draw, title_text, title_font)
    title_top = 23 * unit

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
    _sw, sh, sx, sy = _text_metrics(draw, subtitle_text, subtitle_font)
    subtitle_top = 60 * unit

    draw.rounded_rectangle(
        (
            header_left,
            title_top + 1 * unit,
            header_left + accent_bar_w,
            subtitle_top + sh + 1 * unit,
        ),
        radius=accent_bar_w / 2.0,
        fill=(*PEAK_COLOR, 235),
    )
    id_prefix, name_body = _split_title_id_prefix(title_text)
    if id_prefix:
        prefix_w = _text_width(draw, id_prefix, title_font)
        draw.text(
            (title_x - tx_full, title_top - ty_full),
            id_prefix,
            fill=(*ID_ACCENT, 255),
            font=title_font,
        )
        draw.text(
            (title_x - tx_full + prefix_w + 3 * unit, title_top - ty_full),
            name_body,
            fill=(*FOREGROUND, 255),
            font=title_font,
        )
    else:
        draw.text(
            (title_x - tx_full, title_top - ty_full),
            title_text,
            fill=(*FOREGROUND, 255),
            font=title_font,
        )

    draw.text(
        (title_x - sx, subtitle_top - sy),
        subtitle_text,
        fill=(*MUTED, 255),
        font=subtitle_font,
    )

    # 顶部细分割线（分隔标题与数据区，无外框束缚）
    divider_y = 92 * unit
    draw.line(
        (header_left, divider_y, right, divider_y),
        fill=(*HEADER_DIVIDER, 255),
        width=hairline_w,
    )

    # 绘图区边界
    widest_tick = max(_text_width(draw, str(tick), axis_font) for tick in ticks)
    left = max(PLOT_LEFT_LOGICAL * unit, widest_tick + 34 * unit)
    top = PLOT_TOP_LOGICAL * unit
    bottom = height * scale - PLOT_BOTTOM_PADDING_LOGICAL * unit
    plot_width = right - left
    plot_height = bottom - top

    def x_at(timestamp: int | float) -> float:
        bounded = min(float(end_time), max(float(start_time), float(timestamp)))
        return left + plot_width * (bounded - start_time) / duration_seconds

    def y_at(count: int | float) -> float:
        clamped = min(float(y_maximum), max(0.0, float(count)))
        return bottom - plot_height * clamped / max(1, y_maximum)

    # 1) 四级中性交替背景带 + 零点竖线（2~8d 跨日、8d~8w 跨周、8w~1y 跨月、>1y 跨年）
    band_dividers = build_time_band_dividers(start_time, end_time)
    if band_dividers:
        boundaries = [int(start_time), *band_dividers, int(end_time)]
        for band_index, (band_start, band_end) in enumerate(
            zip(boundaries, boundaries[1:])
        ):
            if band_index % 2 == 1:
                x0, x1 = x_at(band_start), x_at(band_end)
                if x1 > x0:
                    draw.rectangle((x0, top, x1, bottom), fill=(*DAY_BAND_BG, 255))
        for timestamp in band_dividers:
            x = x_at(timestamp)
            draw.line((x, top, x, bottom), fill=(*DAY_DIVIDER, 255), width=hairline_w)

    # 2) 水平虚线网格 + Y 轴刻度
    for tick in ticks:
        y = y_at(tick)
        if tick == 0:
            draw.line((left, y, right, y), fill=(*BASELINE, 255), width=stroke_w)
        else:
            dash_x = left
            while dash_x < right:
                draw.line(
                    (dash_x, y, min(right, dash_x + 4 * unit), y),
                    fill=(*GRID, 255),
                    width=hairline_w,
                )
                dash_x += 9 * unit
        tw, th, _tx, ty = _text_metrics(draw, str(tick), axis_font)
        draw.text(
            (left - 12 * unit - tw, y - th / 2 - ty),
            str(tick),
            fill=(*MUTED, 255),
            font=axis_font,
        )

    # 3) 半透明数据与故障图层
    overlay = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    ov = ImageDraw.Draw(overlay)

    # 故障淡红竖向背景带（柔和提示，避免把背景切成密集红竖条）
    for gap_start, gap_end in explicit_gaps:
        gx0 = x_at(gap_start)
        gx1 = max(gx0 + 2.5 * unit, x_at(gap_end))
        ov.rectangle((gx0, top, gx1, bottom), fill=(*UNREACHABLE, 18))
        ov.line((gx0, top, gx0, bottom), fill=(*UNREACHABLE, 42), width=hairline_w)

    runs = split_series_on_gaps(series, explicit_gaps=explicit_gaps)

    bar_interval: int | None = None
    if chart_mode == "sparse_impulse":
        nonzero_points = [point for point in series if point.count > 0]
        for point in nonzero_points:
            half_bucket_sec = max(display_interval // 2, point.resolution_minutes * 30)
            cx = x_at(point.timestamp)
            bucket_px = x_at(point.timestamp + half_bucket_sec) - x_at(
                point.timestamp - half_bucket_sec
            )
            bar_w = max(6 * unit, min(14 * unit, bucket_px))
            bx0 = max(left, cx - bar_w / 2)
            bx1 = min(right, cx + bar_w / 2)
            y_peak = y_at(point.count)
            _draw_top_rounded_rect(
                ov,
                (bx0, y_peak, bx1, bottom),
                radius=min(3 * unit, (bx1 - bx0) / 2),
                fill=(*PEAK_COLOR, 64),
                outline=(*PEAK_COLOR, 175),
                width=hairline_w,
            )
            if point.stats_complete and point.avg_count is not None and point.avg_count > 0:
                y_avg = min(bottom - 3 * unit, y_at(point.avg_count))
                inner_x0 = bx0 + hairline_w
                inner_x1 = bx1 - hairline_w
                if inner_x1 > inner_x0:
                    _draw_top_rounded_rect(
                        ov,
                        (inner_x0, y_avg, inner_x1, bottom),
                        radius=min(2 * unit, max(1.0, (inner_x1 - inner_x0) / 2)),
                        fill=(*AVG_COLOR, 220),
                    )
            radius = 4 * unit
            ov.ellipse(
                (cx - radius, y_peak - radius, cx + radius, y_peak + radius),
                fill=(*PEAK_COLOR, 255),
                outline=(*CANVAS_BG, 255),
                width=stroke_w,
            )

        # 活跃事件簇峰顶胶囊（最多 MAX_SPARSE_BADGES 个，按峰值优先防碰撞）
        clusters = _build_sparse_clusters(
            nonzero_points,
            x_at=x_at,
            merge_distance=44 * unit,
        )
        _draw_cluster_badges(
            ov,
            clusters,
            max_badges=MAX_SPARSE_BADGES,
            y_at=y_at,
            left=left,
            right=right,
            top=top,
            scale=unit,
            font=badge_font,
        )

    else:
        # capsule_bars：全跨度统一平底圆顶均值柱 + 半透明峰值浮帽（零折线尖刺与梳子毛刺）
        bar_interval = calculate_capsule_bar_interval(
            duration_seconds,
            plot_width_pixels=plot_width / unit,
            min_interval_seconds=display_interval,
        )
        slot_px = plot_width * (bar_interval / duration_seconds)
        bar_w = max(5 * unit, min(26 * unit, slot_px * 0.72))
        if bar_interval > display_interval and len(series) >= 2:
            all_bar_points = aggregate_history_max(
                series,
                int(start_time),
                int(end_time),
                interval_seconds=bar_interval,
            )
        else:
            all_bar_points = list(series)

        nonzero_bar_points: list[TrendSeriesPoint] = []
        for point in all_bar_points:
            if point.count <= 0:
                continue
            nonzero_bar_points.append(point)
            raw_cx = (
                left
                + plot_width * (float(point.timestamp) - start_time) / duration_seconds
            )
            bx0 = max(left, raw_cx - bar_w / 2.0)
            bx1 = min(right, raw_cx + bar_w / 2.0)
            if bx1 - bx0 < 2 * unit:
                if raw_cx <= left:
                    bx0 = left
                    bx1 = min(right, left + 2 * unit)
                elif raw_cx >= right:
                    bx1 = right
                    bx0 = max(left, right - 2 * unit)
                else:
                    bx1 = min(right, bx0 + 2 * unit)
            y_peak = y_at(point.count)
            bar_r = min(3.2 * unit, (bx1 - bx0) / 2.0)
            _draw_top_rounded_rect(
                ov,
                (bx0, y_peak, bx1, bottom),
                radius=bar_r,
                fill=(*PEAK_COLOR, 48),
                outline=(*PEAK_COLOR, 108),
                width=hairline_w,
            )
            _draw_top_rounded_rect(
                ov,
                (bx0, y_peak, bx1, min(bottom, y_peak + 2.5 * unit)),
                radius=min(1.8 * unit, (bx1 - bx0) / 2.0),
                fill=(*PEAK_COLOR, 242),
            )
            if (
                point.stats_complete
                and point.avg_count is not None
                and point.avg_count > 0
            ):
                y_avg = min(bottom - 3 * unit, y_at(point.avg_count))
                inner_x0 = bx0 + hairline_w
                inner_x1 = bx1 - hairline_w
                if inner_x1 > inner_x0:
                    avg_r = min(2.4 * unit, (inner_x1 - inner_x0) / 2.0)
                    _draw_top_rounded_rect(
                        ov,
                        (inner_x0, y_avg, inner_x1, bottom),
                        radius=avg_r,
                        fill=(*AVG_COLOR, 214),
                    )
                    _draw_top_rounded_rect(
                        ov,
                        (inner_x0, y_avg, inner_x1, min(bottom, y_avg + 1.6 * unit)),
                        radius=min(1.4 * unit, (inner_x1 - inner_x0) / 2.0),
                        fill=(*AVG_CAP_COLOR, 240),
                    )

        # 极稀疏场景（如长草服查 24h）或在密疏混合图中，给稀疏区域自动附带动态时长标注胶囊
        if nonzero_bar_points:
            short_nonzero_ratio = len(nonzero_bar_points) / max(1, len(all_bar_points))
            short_clusters = _build_sparse_clusters(
                nonzero_bar_points,
                x_at=x_at,
                merge_distance=max(bar_w * 2.5, 36 * unit),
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
                    scale=unit,
                    font=badge_font,
                )
            else:
                mixed_annotations = detect_mixed_sparse_annotations(
                    all_bar_points,
                    start_time=int(start_time),
                    end_time=int(end_time),
                    bar_interval=bar_interval,
                    x_at=x_at,
                    left=left,
                    right=right,
                    bar_w=bar_w,
                    scale=unit,
                )
                if mixed_annotations:
                    _draw_mixed_sparse_annotations(
                        ov,
                        mixed_annotations,
                        nonzero_points=nonzero_bar_points,
                        max_badges=MAX_MIXED_SPARSE_BADGES,
                        x_at=x_at,
                        y_at=y_at,
                        y_maximum=y_maximum,
                        left=left,
                        right=right,
                        top=top,
                        scale=unit,
                        font=badge_font,
                    )

    # 4) 底部精致健康状态条（取代 -1 刻度：底灰无数据 -> 深绿正常在线 -> 珊瑚红故障）
    strip_y0 = bottom + STATUS_STRIP_GAP * unit
    strip_y1 = strip_y0 + STATUS_STRIP_HEIGHT * unit
    strip_r = (STATUS_STRIP_HEIGHT / 2.0) * unit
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
        sx1 = max(sx0 + 2 * unit, x_at(run[-1].timestamp + last_half))
        ov.rounded_rectangle(
            (sx0, strip_y0, sx1, strip_y1),
            radius=strip_r,
            fill=(*STATUS_ONLINE, 255),
        )
    for gap_start, gap_end in explicit_gaps:
        gx0 = x_at(gap_start)
        gx1 = max(gx0 + 4 * unit, x_at(gap_end))
        gx1 = min(right, gx1)
        gx0 = min(gx0, right - 4 * unit)
        ov.rounded_rectangle(
            (gx0, strip_y0, gx1, strip_y1),
            radius=min(strip_r, (gx1 - gx0) / 2),
            fill=(*UNREACHABLE, 248),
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
        min_gap=18 * unit,
    )
    for label in axis_labels:
        _tw, _th, tx, ty = _text_metrics(draw, label.text, axis_font)
        draw.text(
            (label.left - tx, strip_y1 + 10 * unit - ty),
            label.text,
            fill=(*MUTED, 255),
            font=axis_font,
        )

    # 6) 底部紧凑图例 + 右下角单格时长说明
    legend_y = height * scale - 28 * unit
    legend_x = left
    has_complete_stats = any(
        point.stats_complete and point.avg_count is not None
        for point in series
    )
    if chart_mode == "sparse_impulse":
        legend_items = [("短时峰值脉冲", _blend_rgb(PEAK_COLOR, CANVAS_BG, 0.72))]
        if has_complete_stats:
            legend_items.append(("桶内均值", AVG_COLOR))
    else:
        legend_items = [
            (
                "峰值在线上限" if has_complete_stats else "区间峰值人数",
                _blend_rgb(PEAK_COLOR, CANVAS_BG, 0.68),
            )
        ]
        if has_complete_stats:
            legend_items.append(("持续在线均值", AVG_COLOR))
    legend_items.append(("服务在线", STATUS_ONLINE))
    if explicit_gaps:
        legend_items.append(("离线 / 不可达", UNREACHABLE))

    for legend_text, color in legend_items:
        draw.rounded_rectangle(
            (
                legend_x,
                legend_y + 2.5 * unit,
                legend_x + 12 * unit,
                legend_y + 8 * unit,
            ),
            radius=2.5 * unit,
            fill=(*color, 255),
        )
        tw, th, tx, ty = _text_metrics(draw, legend_text, legend_font)
        draw.text(
            (legend_x + 17 * unit - tx, legend_y + 5.2 * unit - th / 2 - ty),
            legend_text,
            fill=(*MUTED, 255),
            font=legend_font,
        )
        legend_x += tw + 34 * unit

    # 右下角仅写明单格/统计粒度时长（不额外写出跨日/周/月/年带文字）
    meta_text = (
        f"每格 {format_interval(bar_interval)}"
        if bar_interval is not None
        else f"统计粒度 {format_interval(display_interval)}"
    )
    mw, mh, mx, my = _text_metrics(draw, meta_text, legend_font)
    meta_x = right - mw
    if meta_x >= legend_x + 12 * unit:
        draw.text(
            (meta_x - mx, legend_y + 5.2 * unit - mh / 2 - my),
            meta_text,
            fill=(*MUTED, 255),
            font=legend_font,
        )

    output = canvas.convert("RGB").resize(
        (width, height),
        Image.Resampling.LANCZOS,
    )
    output = output.quantize(
        colors=OUTPUT_PALETTE_COLORS,
        method=Image.Quantize.FASTOCTREE,
        dither=Image.Dither.NONE,
    )
    buffer = io.BytesIO()
    output.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")
