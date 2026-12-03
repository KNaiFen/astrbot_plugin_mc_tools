from __future__ import annotations

from dataclasses import dataclass
from typing import Any


MAX_NOTIFICATION_EVENT_LINES = 100


@dataclass(frozen=True)
class PlayerNotificationState:
    host: str
    online_count: int
    players: frozenset[str] | None


@dataclass(frozen=True)
class PlayerChange:
    server_id: int
    server_name: str
    entered: bool
    player_name: str | None
    count: int = 1


def complete_player_names(
    status: dict[str, Any] | None,
    online_count: int,
) -> frozenset[str] | None:
    if not status or status.get("players_complete") is not True:
        return None

    players = {
        " ".join(str(player).split())
        for player in (status.get("players_list") or [])
        if " ".join(str(player).split())
    }
    if len(players) != online_count:
        return None
    return frozenset(players)


def detect_player_changes(
    previous: PlayerNotificationState,
    *,
    host: str,
    online_count: int,
    players: frozenset[str] | None,
    server_id: int,
    server_name: str,
) -> list[PlayerChange]:
    if previous.host != host or previous.online_count == online_count:
        return []

    if previous.players is not None and players is not None:
        entered = sorted(players - previous.players, key=lambda value: value.casefold())
        exited = sorted(previous.players - players, key=lambda value: value.casefold())
        return [
            PlayerChange(server_id, server_name, True, player_name)
            for player_name in entered
        ] + [
            PlayerChange(server_id, server_name, False, player_name)
            for player_name in exited
        ]

    delta = online_count - previous.online_count
    if not delta:
        return []
    return [
        PlayerChange(
            server_id,
            server_name,
            delta > 0,
            None,
            count=abs(delta),
        )
    ]


def format_player_changes(
    changes: list[PlayerChange],
    *,
    max_lines: int = MAX_NOTIFICATION_EVENT_LINES,
) -> str:
    ordered = sorted(
        changes,
        key=lambda change: (
            change.server_id,
            not change.entered,
            (change.player_name or "").casefold(),
            change.player_name or "",
        ),
    )
    lines: list[str] = []
    displayed_count = 0
    total_count = sum(max(0, change.count) for change in ordered)
    for change in ordered:
        remaining_slots = max(0, max_lines - displayed_count)
        if not remaining_slots:
            break
        action = "进入" if change.entered else "退出"
        if change.player_name is None:
            line = f"一名匿名玩家{action}了「{change.server_name}」"
        else:
            line = f"「{change.player_name}」{action}了「{change.server_name}」"
        repeat_count = min(max(0, change.count), remaining_slots)
        lines.extend([line] * repeat_count)
        displayed_count += repeat_count

    omitted = total_count - displayed_count
    if omitted:
        lines.append(f"另有 {omitted} 条玩家进出变动未逐条显示")
    return "\n".join(lines)
