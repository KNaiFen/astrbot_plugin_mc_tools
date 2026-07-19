from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


MAX_GROUP_ID_LENGTH = 256
GROUP_MESSAGE_TYPES = {"GroupMessage", "group"}


class GroupSharingConfigError(ValueError):
    """主群与子群共享配置无效。"""


@dataclass(frozen=True)
class GroupShare:
    main_group_id: str
    child_group_ids: tuple[str, ...]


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
            raw_children = raw_entry.get("child_group_ids", [])
            if not isinstance(raw_children, list):
                raise GroupSharingConfigError(
                    f"{entry_path}.child_group_ids 必须是列表"
                )

            children: list[str] = []
            seen_children: set[str] = set()
            for child_index, value in enumerate(raw_children, start=1):
                child = _normalize_group_id(
                    value,
                    field=f"{entry_path}.child_group_ids[{child_index}]",
                )
                if child not in seen_children:
                    children.append(child)
                    seen_children.add(child)
            if not children:
                raise GroupSharingConfigError(f"{entry_path} 至少需要一个子群")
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
            shares.append(GroupShare(main_group_id, tuple(children)))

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
