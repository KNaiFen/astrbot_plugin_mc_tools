from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


MAX_GROUP_ID_LENGTH = 256
GROUP_MESSAGE_TYPES = {"GroupMessage", "group"}


class GroupSharingConfigError(ValueError):
    """群额外功能配置无效。"""


@dataclass(frozen=True)
class GroupShare:
    main_group_id: str
    child_group_ids: tuple[str, ...]
    notify_player_changes_enabled: bool = False
    notification_group_ids: tuple[str, ...] = ()
    notification_server_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class NotificationRoute:
    share: GroupShare
    platform_id: str | None

    @property
    def unified_msg_origins(self) -> tuple[str, ...]:
        if self.platform_id is None:
            return ()
        return tuple(
            f"{self.platform_id}:GroupMessage:{group_id}"
            for group_id in self.share.notification_group_ids
        )


@dataclass(frozen=True)
class ScopeAccess:
    raw_scope_id: str
    data_scope_id: str
    group_id: str | None
    main_group_id: str | None = None

    @property
    def is_child(self) -> bool:
        return self.main_group_id is not None


def _normalize_group_id(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise GroupSharingConfigError(f"{field} 必须是字符串")
    normalized = value.strip()
    if not normalized:
        raise GroupSharingConfigError(f"{field} 不能为空")
    if len(normalized) > MAX_GROUP_ID_LENGTH:
        raise GroupSharingConfigError(
            f"{field} 不能超过 {MAX_GROUP_ID_LENGTH} 个字符"
        )
    if any(ord(character) < 32 for character in normalized):
        raise GroupSharingConfigError(f"{field} 不能包含控制字符")
    return normalized


def _normalize_group_id_list(value: Any, *, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise GroupSharingConfigError(f"{field} 必须是列表")

    normalized_values: list[str] = []
    seen_values: set[str] = set()
    for index, item in enumerate(value, start=1):
        normalized = _normalize_group_id(
            item,
            field=f"{field}[{index}]",
        )
        if normalized not in seen_values:
            normalized_values.append(normalized)
            seen_values.add(normalized)
    return tuple(normalized_values)


def _normalize_server_id_list(value: Any, *, field: str) -> tuple[int, ...]:
    if not isinstance(value, list):
        raise GroupSharingConfigError(f"{field} 必须是列表")

    normalized_values: list[int] = []
    seen_values: set[int] = set()
    for index, item in enumerate(value, start=1):
        item_field = f"{field}[{index}]"
        if isinstance(item, bool):
            raise GroupSharingConfigError(f"{item_field} 必须是正整数服务器 ID")
        if isinstance(item, int):
            normalized = item
        elif isinstance(item, str) and item.strip().isdigit():
            normalized = int(item.strip())
        else:
            raise GroupSharingConfigError(f"{item_field} 必须是正整数服务器 ID")
        if normalized <= 0:
            raise GroupSharingConfigError(f"{item_field} 必须是正整数服务器 ID")
        if normalized not in seen_values:
            normalized_values.append(normalized)
            seen_values.add(normalized)
    return tuple(normalized_values)


def _parse_group_scope(scope_id: str) -> tuple[str, str, str] | None:
    value = str(scope_id)
    if not value.startswith("session:"):
        return None
    parts = value[len("session:") :].split(":", 2)
    if len(parts) != 3 or parts[1] not in GROUP_MESSAGE_TYPES:
        return None
    platform_id, message_type, session_id = parts
    if not platform_id or not session_id:
        return None
    return platform_id, message_type, session_id


class GroupSharingResolver:
    """把 AstrBot 插件配置解析为同平台内的只读 scope 路由。"""

    def __init__(self, shares: tuple[GroupShare, ...] = ()):
        self.shares = shares
        self._share_by_main = {share.main_group_id: share for share in shares}
        self._main_by_child = {
            child_group_id: share.main_group_id
            for share in shares
            for child_group_id in share.child_group_ids
        }
        self._observed_child_scopes: set[str] = set()

    @classmethod
    def from_config(cls, config: Mapping[str, Any] | None) -> GroupSharingResolver:
        if config is None:
            return cls()
        raw_sets = config.get("shared_group_sets", [])
        if not isinstance(raw_sets, list):
            raise GroupSharingConfigError("shared_group_sets 必须是列表")

        shares: list[GroupShare] = []
        seen_main_groups: set[str] = set()
        child_owner: dict[str, str] = {}
        for index, raw_entry in enumerate(raw_sets, start=1):
            entry_path = f"shared_group_sets[{index}]"
            if not isinstance(raw_entry, Mapping):
                raise GroupSharingConfigError(f"{entry_path} 必须是对象")

            enabled = raw_entry.get("enabled", True)
            if not isinstance(enabled, bool):
                raise GroupSharingConfigError(f"{entry_path}.enabled 必须是布尔值")
            if not enabled:
                continue

            main_group_id = _normalize_group_id(
                raw_entry.get("main_group_id"),
                field=f"{entry_path}.main_group_id",
            )
            children = _normalize_group_id_list(
                raw_entry.get("child_group_ids", []),
                field=f"{entry_path}.child_group_ids",
            )
            notify_enabled = raw_entry.get(
                "notify_player_changes_enabled",
                False,
            )
            if not isinstance(notify_enabled, bool):
                raise GroupSharingConfigError(
                    f"{entry_path}.notify_player_changes_enabled 必须是布尔值"
                )
            notification_groups = _normalize_group_id_list(
                raw_entry.get("notification_group_ids", []),
                field=f"{entry_path}.notification_group_ids",
            )
            notification_servers = _normalize_server_id_list(
                raw_entry.get("notification_server_ids", []),
                field=f"{entry_path}.notification_server_ids",
            )
            if notify_enabled:
                if not notification_groups:
                    raise GroupSharingConfigError(
                        f"{entry_path} 开启通报后至少需要一个通报群号"
                    )
                if not notification_servers:
                    raise GroupSharingConfigError(
                        f"{entry_path} 开启通报后至少需要一个服务器 ID"
                    )
                allowed_notification_groups = set(children) | {main_group_id}
                invalid_notification_groups = sorted(
                    set(notification_groups) - allowed_notification_groups
                )
                if invalid_notification_groups:
                    joined = "、".join(invalid_notification_groups)
                    raise GroupSharingConfigError(
                        f"{entry_path} 的通报群 {joined} "
                        "既不是当前 Q 群也不属于绑定子群"
                    )
            if main_group_id in seen_main_groups:
                raise GroupSharingConfigError(f"主群 {main_group_id} 被重复配置")
            seen_main_groups.add(main_group_id)

            for child in children:
                owner = child_owner.get(child)
                if owner is not None:
                    raise GroupSharingConfigError(
                        f"子群 {child} 同时属于主群 {owner} 和 {main_group_id}"
                    )
                child_owner[child] = main_group_id
            shares.append(
                GroupShare(
                    main_group_id=main_group_id,
                    child_group_ids=children,
                    notify_player_changes_enabled=notify_enabled,
                    notification_group_ids=notification_groups,
                    notification_server_ids=notification_servers,
                )
            )

        conflicting_groups = sorted(seen_main_groups.intersection(child_owner))
        if conflicting_groups:
            joined = "、".join(conflicting_groups)
            raise GroupSharingConfigError(
                f"群 {joined} 不能同时作为主群和子群"
            )
        return cls(tuple(shares))

    @property
    def enabled(self) -> bool:
        return bool(self._main_by_child)

    def main_group_for(self, group_id: str | None) -> str | None:
        if group_id is None:
            return None
        return self._main_by_child.get(str(group_id).strip())

    def share_for_main(self, group_id: str | None) -> GroupShare | None:
        if group_id is None:
            return None
        return self._share_by_main.get(str(group_id).strip())

    def notification_route_for_scope(
        self,
        scope_id: str,
    ) -> NotificationRoute | None:
        parsed_scope = _parse_group_scope(scope_id)
        if parsed_scope is None:
            main_group_id = str(scope_id).strip()
            platform_id = None
        else:
            platform_id, _message_type, main_group_id = parsed_scope
            if platform_id == "unknown-platform":
                platform_id = None

        share = self.share_for_main(main_group_id)
        if share is None or not share.notify_player_changes_enabled:
            return None
        return NotificationRoute(share=share, platform_id=platform_id)

    def resolve(
        self,
        *,
        raw_scope_id: str,
        group_id: str | None,
        platform_id: str | None,
    ) -> ScopeAccess:
        normalized_group_id = str(group_id or "").strip() or None
        main_group_id = self.main_group_for(normalized_group_id)
        if main_group_id is None:
            return ScopeAccess(raw_scope_id, raw_scope_id, normalized_group_id)

        self._observed_child_scopes.add(raw_scope_id)
        parsed_scope = _parse_group_scope(raw_scope_id)
        if parsed_scope is not None:
            platform_key, message_type, _session_id = parsed_scope
        else:
            platform_key = str(platform_id or "").strip() or "unknown-platform"
            message_type = "GroupMessage"
        main_scope_id = f"session:{platform_key}:{message_type}:{main_group_id}"
        return ScopeAccess(
            raw_scope_id=raw_scope_id,
            data_scope_id=main_scope_id,
            group_id=normalized_group_id,
            main_group_id=main_group_id,
        )

    def is_child_scope_id(self, scope_id: str) -> bool:
        normalized = str(scope_id)
        if normalized in self._observed_child_scopes:
            return True
        if normalized in self._main_by_child:
            return True
        parsed_scope = _parse_group_scope(normalized)
        return bool(
            parsed_scope is not None
            and parsed_scope[2] in self._main_by_child
        )
