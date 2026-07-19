from __future__ import annotations

import base64
import io
import math
from dataclasses import dataclass
from datetime import datetime, time as datetime_time, timedelta
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont


SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
AXIS_CANDIDATE_COUNT = 21
SHORT_RANGE_SECONDS = 7 * 24 * 60 * 60
RENDER_SCALE = 2
OUTPUT_PALETTE_COLORS = 64
DEFAULT_CHART_WIDTH = 1000
DEFAULT_CHART_HEIGHT = 520
PLOT_LEFT_PIXELS = 78
PLOT_RIGHT_PADDING_PIXELS = 32
POINT_VISIBILITY_SPACING = 8
UNREACHABLE_LANE_HEIGHT = 32
MIN_QUERY_INTERVAL_SECONDS = 60
DAY_SECONDS = 24 * 60 * 60
DAY_DIVIDER_MIN_DURATION_SECONDS = 2 * DAY_SECONDS
DAY_DIVIDER_MAX_DURATION_SECONDS = 8 * DAY_SECONDS
DAY_DIVIDER_DASH_PIXELS = 4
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
    6 * 60 * 60,
    12 * 60 * 60,
    24 * 60 * 60,
    2 * 24 * 60 * 60,
    7 * 24 * 60 * 60,
    30 * 24 * 60 * 60,
    365 * 24 * 60 * 60,
)
BUNDLED_FONT_PATH = (
    Path(__file__).resolve().parent.parent
    / "resource"
    / "NotoSansCJKsc-Regular.subset.otf"
)

BACKGROUND = (24, 26, 28)
FOREGROUND = (238, 240, 242)
MUTED = (166, 173, 181)
GRID = (58, 63, 68)
CURVE = (82, 214, 164)
POINT = (255, 184, 77)
UNREACHABLE = (244, 92, 92)
UNREACHABLE_LABEL = "-1"
DAY_DIVIDER = (184, 82, 82)


@dataclass(frozen=True)
class TrendSeriesPoint:
    timestamp: int
    count: int
    resolution_minutes: int


@dataclass(frozen=True)
class AxisLabel:
    index: int
    text: str
    center_x: float
    left: float
    right: float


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


def aggregate_history_max(
    history: Sequence[tuple[int, int] | tuple[int, int, int]],
    start_time: int,
    end_time: int,
    *,
    interval_seconds: int,
) -> list[TrendSeriesPoint]:
    """按统一显示桶取最大值，不把轴标签位置当作数据采样位置。"""
    if end_time <= start_time:
        raise ValueError("结束时间必须晚于开始时间")
    interval = int(interval_seconds)
    if interval < MIN_QUERY_INTERVAL_SECONDS:
        raise ValueError("趋势聚合间隔不能小于 60 秒")

    grouped: dict[int, tuple[int, int]] = {}
    for item in history:
        if len(item) == 2:
            timestamp, count = item
            resolution_minutes = 0
        elif len(item) == 3:
            timestamp, count, resolution_minutes = item
        else:
            raise ValueError("历史点必须包含时间、人数和可选的桶粒度")
        normalized_timestamp = int(timestamp)
        normalized_count = max(0, int(count))
        normalized_resolution = max(0, int(resolution_minutes))
        half_bucket = normalized_resolution * 30
        if (
            normalized_timestamp + half_bucket < start_time
            or normalized_timestamp - half_bucket > end_time
        ):
            continue

        display_start = normalized_timestamp // interval * interval
        previous = grouped.get(display_start)
        if previous is None:
            grouped[display_start] = (
                normalized_count,
                normalized_resolution,
            )
            continue
        grouped[display_start] = (
            max(previous[0], normalized_count),
            max(previous[1], normalized_resolution),
        )

    display_minutes = (interval + 59) // 60
    return [
        TrendSeriesPoint(
            timestamp=display_start + interval // 2,
            count=count,
            resolution_minutes=max(display_minutes, source_minutes),
        )
        for display_start, (count, source_minutes) in sorted(grouped.items())
    ]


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


def format_interval(interval_seconds: int) -> str:
    interval = max(1, int(interval_seconds))
    if interval % (24 * 60 * 60) == 0:
        return f"{interval // (24 * 60 * 60)} 天"
    if interval % (60 * 60) == 0:
        return f"{interval // (60 * 60)} 小时"
    if interval % 60 == 0:
        return f"{interval // 60} 分钟"
    return f"{interval} 秒"


def format_axis_timestamp(timestamp: int | float, duration_seconds: int) -> str:
    value = datetime.fromtimestamp(timestamp, SHANGHAI_TZ)
    if duration_seconds <= SHORT_RANGE_SECONDS:
        return value.strftime("%m-%d %H:%M")
    return value.strftime("%m-%d")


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
    """按实际文字宽度贪心选标签，并固定保留首尾。"""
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


def nice_y_ticks(maximum: int, *, target_intervals: int = 5) -> tuple[list[int], int]:
    maximum = max(0, int(maximum))
    if maximum == 0:
        return [0, 1], 1

    raw_step = maximum / max(1, target_intervals)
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
    top = int(math.ceil(maximum / step) * step)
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
    if _text_width(draw, text, font) <= max_width:
        return text
    suffix = "..."
    shortened = text
    while shortened and _text_width(draw, shortened + suffix, font) > max_width:
        shortened = shortened[:-1]
    return shortened + suffix if shortened else suffix


def generate_trend_chart_image(
    history: Sequence[tuple[int, int] | tuple[int, int, int]],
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
    """按像素分辨率生成 MAX 聚合、线性连接的紧凑趋势 PNG。"""
    if width < 720 or height < 420:
        raise ValueError("趋势图画布至少为 720x420")

    duration_seconds = end_time - start_time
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
        start_time,
        end_time,
        interval_seconds=display_interval,
    )
    explicit_gaps = normalize_gap_ranges(
        gap_ranges,
        start_time=start_time,
        end_time=end_time,
    )
    has_unreachable = bool(explicit_gaps)
    series = filter_points_in_gaps(series, explicit_gaps)
    real_maximum = max((point.count for point in series), default=0)
    valid_count = len(series)
    ticks, y_maximum = nice_y_ticks(real_maximum)

    scale = RENDER_SCALE
    canvas = Image.new("RGB", (width * scale, height * scale), BACKGROUND)
    draw = ImageDraw.Draw(canvas)

    title_font = _load_font(23 * scale)
    stat_font = _load_font(12 * scale)
    axis_font = _load_font(12 * scale)

    y_labels = [str(tick) for tick in ticks]
    if has_unreachable:
        y_labels.append(UNREACHABLE_LABEL)
    widest_tick = max(_text_width(draw, text, axis_font) for text in y_labels)
    left = max(PLOT_LEFT_PIXELS * scale, widest_tick + 24 * scale)
    right = (width - PLOT_RIGHT_PADDING_PIXELS) * scale
    top = 112 * scale
    bottom = (height - 70) * scale
    normal_bottom = bottom - (
        UNREACHABLE_LANE_HEIGHT * scale if has_unreachable else 0
    )
    plot_width = right - left
    normal_plot_height = normal_bottom - top

    title = _fit_text(
        draw,
        f"{' '.join(str(server_name).splitlines())} 在线人数趋势",
        title_font,
        (width - 64) * scale,
    )
    draw.text((left, 18 * scale), title, fill=FOREGROUND, font=title_font)

    start_text = datetime.fromtimestamp(start_time, SHANGHAI_TZ).strftime(
        "%Y-%m-%d %H:%M"
    )
    end_text = datetime.fromtimestamp(end_time, SHANGHAI_TZ).strftime(
        "%Y-%m-%d %H:%M"
    )
    displayed_range = range_label or f"{duration_seconds // 3600} 小时"
    stat_text = (
        f"最高值 {real_maximum}    数据点 {valid_count}    "
        f"查询间隔 {format_interval(display_interval)}    "
        f"时间范围 {displayed_range} ({start_text} 至 {end_text})"
    )
    stat_text = _fit_text(draw, stat_text, stat_font, (width - 64) * scale)
    draw.text((left, 62 * scale), stat_text, fill=MUTED, font=stat_font)

    def x_at(timestamp: int | float) -> float:
        bounded = min(float(end_time), max(float(start_time), float(timestamp)))
        return left + plot_width * (bounded - start_time) / duration_seconds

    def y_at(count: int) -> float:
        return normal_bottom - normal_plot_height * count / max(1, y_maximum)

    def draw_y_label(text: str, y: float, color: tuple[int, int, int]) -> None:
        bbox = draw.textbbox((0, 0), text, font=axis_font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        draw.text(
            (left - 12 * scale - text_width, y - text_height / 2 - bbox[1]),
            text,
            fill=color,
            font=axis_font,
        )

    for tick in ticks:
        y = y_at(tick)
        draw.line((left, y, right, y), fill=GRID, width=scale)
        draw_y_label(str(tick), y, MUTED)
    if has_unreachable:
        draw_y_label(UNREACHABLE_LABEL, bottom, UNREACHABLE)
    draw.rectangle((left, top, right, bottom), outline=GRID, width=scale)

    target_times = build_target_timestamps(start_time, end_time)
    x_positions = [x_at(timestamp) for timestamp in target_times]
    labels = select_time_labels(
        target_times,
        x_positions,
        duration_seconds=duration_seconds,
        draw=draw,
        font=axis_font,
        left_bound=left,
        right_bound=right,
        min_gap=12 * scale,
    )
    for label in labels:
        draw.line(
            (label.center_x, bottom, label.center_x, bottom + 5 * scale),
            fill=GRID,
            width=scale,
        )
        bbox = draw.textbbox((0, 0), label.text, font=axis_font)
        draw.text(
            (label.left - bbox[0], bottom + 12 * scale - bbox[1]),
            label.text,
            fill=MUTED,
            font=axis_font,
        )

    divider_dash = DAY_DIVIDER_DASH_PIXELS * scale
    for timestamp in build_day_divider_timestamps(start_time, end_time):
        x = x_at(timestamp)
        dash_start = top
        while dash_start < bottom:
            dash_end = min(bottom, dash_start + divider_dash)
            draw.line(
                (x, dash_start, x, dash_end),
                fill=DAY_DIVIDER,
                width=scale,
            )
            dash_start += divider_dash * 2

    runs = split_series_on_gaps(
        series,
        explicit_gaps=explicit_gaps,
    )
    for run in runs:
        if len(run) >= 2:
            draw.line(
                [(x_at(point.timestamp), y_at(point.count)) for point in run],
                fill=CURVE,
                width=3 * scale,
                joint="curve",
            )

    show_all_points = should_show_points(valid_count, plot_width / scale)
    radius = 4 * scale
    for run in runs:
        for point in select_marker_points(
            run,
            show_all_points=show_all_points,
        ):
            x = x_at(point.timestamp)
            y = y_at(point.count)
            draw.ellipse(
                (x - radius, y - radius, x + radius, y + radius),
                fill=POINT,
                outline=BACKGROUND,
                width=scale,
            )

    if has_unreachable:
        unreachable_radius = 4 * scale
        for gap_start, gap_end in explicit_gaps:
            start_x = x_at(gap_start)
            end_x = x_at(gap_end)
            draw.line(
                (start_x, bottom, end_x, bottom),
                fill=UNREACHABLE,
                width=2 * scale,
            )
            for marker_x in (start_x, end_x):
                draw.ellipse(
                    (
                        marker_x - unreachable_radius,
                        bottom - unreachable_radius,
                        marker_x + unreachable_radius,
                        bottom + unreachable_radius,
                    ),
                    fill=UNREACHABLE,
                    outline=BACKGROUND,
                    width=scale,
                )

    output = canvas.resize(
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
