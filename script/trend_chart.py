from __future__ import annotations

import base64
import io
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont


SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
TARGET_POINT_COUNT = 21
SHORT_RANGE_SECONDS = 7 * 24 * 60 * 60
RENDER_SCALE = 2
OUTPUT_PALETTE_COLORS = 64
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


@dataclass(frozen=True)
class SampledPoint:
    target_timestamp: float
    count: int | None
    source_timestamp: int | None
    source_resolution_minutes: int | None = None
    segment_id: int | None = None


@dataclass(frozen=True)
class _SourcePoint:
    timestamp: int
    count: int
    resolution_minutes: int
    segment_id: int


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
    point_count: int = TARGET_POINT_COUNT,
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


def resample_nearest(
    history: Sequence[tuple[int, int] | tuple[int, int, int]],
    start_time: int,
    end_time: int,
    *,
    point_count: int = TARGET_POINT_COUNT,
) -> list[SampledPoint]:
    """按等距目标时间选择唯一的最近源桶，并保留真实采样缺口。"""
    targets = build_target_timestamps(
        start_time,
        end_time,
        point_count=point_count,
    )
    interval = (end_time - start_time) / (point_count - 1)

    deduplicated: dict[int, tuple[int, int]] = {}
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
        previous = deduplicated.get(normalized_timestamp)
        if previous is None or normalized_count > previous[0]:
            deduplicated[normalized_timestamp] = (
                normalized_count,
                normalized_resolution,
            )

    source_values = sorted(
        (timestamp, count, resolution)
        for timestamp, (count, resolution) in deduplicated.items()
    )
    source: list[_SourcePoint] = []
    segment_id = -1
    coverage_end: float | None = None
    for timestamp, count, resolution in source_values:
        half_bucket = resolution * 30
        coverage_start = timestamp - half_bucket
        if coverage_end is None or coverage_start > coverage_end + interval:
            segment_id += 1
        coverage_end = max(
            float(timestamp + half_bucket),
            coverage_end if coverage_end is not None else float("-inf"),
        )
        source.append(
            _SourcePoint(timestamp, count, resolution, segment_id)
        )

    sampled = [SampledPoint(target, None, None) for target in targets]
    candidates: list[tuple[float, int, int]] = []
    for target_index, target in enumerate(targets):
        for source_index, point in enumerate(source):
            midpoint_distance = abs(point.timestamp - target)
            half_bucket = point.resolution_minutes * 30
            distance_to_coverage = max(0.0, midpoint_distance - half_bucket)
            if distance_to_coverage <= interval:
                candidates.append((midpoint_distance, target_index, source_index))

    used_targets: set[int] = set()
    used_sources: set[int] = set()
    for _distance, target_index, source_index in sorted(candidates):
        if target_index in used_targets or source_index in used_sources:
            continue
        nearest = source[source_index]
        sampled[target_index] = SampledPoint(
            targets[target_index],
            nearest.count,
            nearest.timestamp,
            nearest.resolution_minutes or None,
            nearest.segment_id,
        )
        used_targets.add(target_index)
        used_sources.add(source_index)
    return sampled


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


def _monotone_curve_points(
    points: Sequence[tuple[float, float]],
    *,
    samples_per_segment: int = 32,
) -> list[tuple[float, float]]:
    """用保形 PCHIP 插值生成不会越过相邻端点的平滑曲线。"""
    if len(points) < 2:
        return list(points)

    widths = [
        points[index + 1][0] - points[index][0]
        for index in range(len(points) - 1)
    ]
    if any(width <= 0 for width in widths):
        raise ValueError("曲线点横坐标必须严格递增")
    slopes = [
        (points[index + 1][1] - points[index][1])
        / widths[index]
        for index in range(len(points) - 1)
    ]
    if len(points) == 2:
        tangents = [slopes[0], slopes[0]]
    else:
        tangents = [0.0] * len(points)
        for index in range(1, len(points) - 1):
            previous = slopes[index - 1]
            following = slopes[index]
            if previous * following <= 0:
                continue
            previous_width = widths[index - 1]
            following_width = widths[index]
            previous_weight = 2 * following_width + previous_width
            following_weight = following_width + 2 * previous_width
            tangents[index] = (previous_weight + following_weight) / (
                previous_weight / previous + following_weight / following
            )

        def endpoint_tangent(
            width: float,
            adjacent_width: float,
            slope: float,
            adjacent_slope: float,
        ) -> float:
            tangent = (
                (2 * width + adjacent_width) * slope
                - width * adjacent_slope
            ) / (width + adjacent_width)
            if tangent * slope <= 0:
                return 0.0
            if slope * adjacent_slope < 0 and abs(tangent) > abs(3 * slope):
                return 3 * slope
            return tangent

        tangents[0] = endpoint_tangent(
            widths[0],
            widths[1],
            slopes[0],
            slopes[1],
        )
        tangents[-1] = endpoint_tangent(
            widths[-1],
            widths[-2],
            slopes[-1],
            slopes[-2],
        )

    curve: list[tuple[float, float]] = [points[0]]
    for index in range(len(points) - 1):
        x0, y0 = points[index]
        x1, y1 = points[index + 1]
        width = x1 - x0
        low, high = sorted((y0, y1))
        for sample_index in range(1, samples_per_segment + 1):
            t = sample_index / samples_per_segment
            t2 = t * t
            t3 = t2 * t
            h00 = 2 * t3 - 3 * t2 + 1
            h10 = t3 - 2 * t2 + t
            h01 = -2 * t3 + 3 * t2
            h11 = t3 - t2
            y = (
                h00 * y0
                + h10 * width * tangents[index]
                + h01 * y1
                + h11 * width * tangents[index + 1]
            )
            curve.append((x0 + width * t, min(high, max(low, y))))
    return curve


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
    width: int = 1000,
    height: int = 520,
) -> str:
    """生成固定 21 点、缺口断线的紧凑趋势 PNG，并返回 Base64。"""
    if width < 720 or height < 420:
        raise ValueError("趋势图画布至少为 720x420")

    duration_seconds = end_time - start_time
    window_history: list[tuple[int, int] | tuple[int, int, int]] = []
    for item in history:
        timestamp = int(item[0])
        count = max(0, int(item[1]))
        resolution = max(0, int(item[2])) if len(item) == 3 else 0
        half_bucket = resolution * 30
        if timestamp + half_bucket < start_time or timestamp - half_bucket > end_time:
            continue
        window_history.append(
            (timestamp, count, resolution) if resolution else (timestamp, count)
        )
    sampled = resample_nearest(window_history, start_time, end_time)
    real_maximum = max((point[1] for point in window_history), default=0)
    valid_count = sum(point.count is not None for point in sampled)
    ticks, y_maximum = nice_y_ticks(real_maximum)

    scale = RENDER_SCALE
    canvas = Image.new("RGB", (width * scale, height * scale), BACKGROUND)
    draw = ImageDraw.Draw(canvas)

    title_font = _load_font(23 * scale)
    stat_font = _load_font(12 * scale)
    axis_font = _load_font(12 * scale)

    widest_tick = max(_text_width(draw, str(tick), axis_font) for tick in ticks)
    left = max(78 * scale, widest_tick + 24 * scale)
    right = (width - 32) * scale
    top = 112 * scale
    bottom = (height - 70) * scale
    plot_width = right - left
    plot_height = bottom - top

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
        f"最高值 {real_maximum}    有效点 {valid_count}/{TARGET_POINT_COUNT}    "
        f"时间范围 {displayed_range} ({start_text} 至 {end_text})"
    )
    stat_text = _fit_text(draw, stat_text, stat_font, (width - 64) * scale)
    draw.text((left, 62 * scale), stat_text, fill=MUTED, font=stat_font)

    def x_at(index: int) -> float:
        return left + plot_width * index / (TARGET_POINT_COUNT - 1)

    def y_at(count: int) -> float:
        return bottom - plot_height * count / max(1, y_maximum)

    for tick in ticks:
        y = y_at(tick)
        draw.line((left, y, right, y), fill=GRID, width=scale)
        text = str(tick)
        bbox = draw.textbbox((0, 0), text, font=axis_font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        draw.text(
            (left - 12 * scale - text_width, y - text_height / 2 - bbox[1]),
            text,
            fill=MUTED,
            font=axis_font,
        )
    draw.rectangle((left, top, right, bottom), outline=GRID, width=scale)

    target_times = [point.target_timestamp for point in sampled]
    x_positions = [x_at(index) for index in range(TARGET_POINT_COUNT)]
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

    runs: list[list[tuple[float, float]]] = []
    current_run: list[tuple[float, float]] = []
    current_segment: int | None = None
    for index, point in enumerate(sampled):
        if point.count is None:
            continue
        if current_run and point.segment_id != current_segment:
            runs.append(current_run)
            current_run = []
        current_run.append((x_at(index), y_at(point.count)))
        current_segment = point.segment_id
    if current_run:
        runs.append(current_run)

    for run in runs:
        if len(run) >= 2:
            draw.line(
                _monotone_curve_points(run),
                fill=CURVE,
                width=3 * scale,
                joint="curve",
            )

    radius = 4 * scale
    for index, point in enumerate(sampled):
        if point.count is None:
            continue
        x = x_at(index)
        y = y_at(point.count)
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            fill=POINT,
            outline=BACKGROUND,
            width=scale,
        )

    output = canvas.resize(
        (width, height),
        Image.Resampling.LANCZOS,
    )
    output = output.quantize(
        colors=OUTPUT_PALETTE_COLORS,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    buffer = io.BytesIO()
    output.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")
