from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping


HOUR_SECONDS = 60 * 60
DAY_SECONDS = 24 * HOUR_SECONDS
DEFAULT_DURATION_SECONDS = 24 * HOUR_SECONDS
MAX_DURATION_DAYS = 3650
MAX_DURATION_SECONDS = MAX_DURATION_DAYS * DAY_SECONDS

_DURATION_PATTERN = re.compile(r"^(\d+)([hHdD]?)$")


class RangeParseError(ValueError):
    """`/mcdata` 时间范围不合法。"""


@dataclass(frozen=True)
class DurationRange:
    amount: int
    unit: str
    seconds: int

    @property
    def label(self) -> str:
        return f"{self.amount} {'天' if self.unit == 'd' else '小时'}"


@dataclass(frozen=True)
class McDataRequest:
    identifier: str | None
    duration: DurationRange


def parse_duration(value: str | int | None) -> DurationRange:
    if value is None:
        return DurationRange(24, "h", DEFAULT_DURATION_SECONDS)

    text = str(value).strip()
    match = _DURATION_PATTERN.fullmatch(text)
    if match is None:
        raise RangeParseError("时间范围格式错误，请使用正整数，可选单位 h 或 d。")

    try:
        amount = int(match.group(1))
    except ValueError as exc:
        raise RangeParseError("时间范围格式错误，请使用正整数，可选单位 h 或 d。") from exc
    if amount <= 0:
        raise RangeParseError("时间范围格式错误，请使用正整数，可选单位 h 或 d。")
    unit = (match.group(2) or "h").lower()
    seconds = amount * (DAY_SECONDS if unit == "d" else HOUR_SECONDS)
    if seconds > MAX_DURATION_SECONDS:
        raise RangeParseError(f"时间范围不能超过 {MAX_DURATION_DAYS} 天。")
    return DurationRange(amount, unit, seconds)


def parse_mcdata_arguments(
    first: str | None,
    second: str | None,
    servers: Mapping[str, Mapping[str, Any]],
) -> McDataRequest:
    """解析兼容参数；只有单个纯数字且命中 ID 时优先视为服务器。"""
    if first is None:
        return McDataRequest(None, parse_duration(second))

    first_text = str(first).strip()
    if second is not None:
        return McDataRequest(first_text, parse_duration(second))

    if first_text.isdigit():
        try:
            normalized_id = str(int(first_text))
        except ValueError:
            normalized_id = first_text
        if normalized_id in servers:
            return McDataRequest(normalized_id, parse_duration(None))

    if _DURATION_PATTERN.fullmatch(first_text):
        return McDataRequest(None, parse_duration(first_text))

    return McDataRequest(first_text, parse_duration(None))
