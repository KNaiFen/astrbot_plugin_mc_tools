from __future__ import annotations

import ipaddress
import json
import os
import re
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

from .group_sharing import GroupSharingResolver


DEFAULT_RCON_PORT = 25575
MAX_RCON_HOST_LENGTH = 253
MAX_RCON_PASSWORD_LENGTH = 1024
MAX_RCON_SERVERS_PER_GROUP = 50
MAX_LEGACY_RCON_SERVERS_JSON_LENGTH = 65536
_DOMAIN_LABEL = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.IGNORECASE,
)
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BRACKETED_SERVER_ADDRESS = re.compile(r"\[([^\]]+)](?::[0-9]+)?")
_FLAT_CONNECTION_FIELDS = frozenset(
    {"server_id", "rcon_host", "rcon_port", "rcon_password"}
)
_FLAT_ENTRY_FIELDS = frozenset(
    {
        "__template_key",
        "enabled",
        "group_id",
        "server_id",
        "rcon_host",
        "rcon_port",
        "rcon_password",
    }
)
_GROUPED_ENTRY_FIELDS = frozenset({"__template_key", "enabled", "group_id", "servers"})
_GROUPED_SERVER_FIELDS = frozenset(
    {"enabled", "server_id", "rcon_host", "rcon_port", "rcon_password"}
)


class RconConfigError(ValueError):
    """RCON 配置格式或群归属无效。"""


class RconPasswordError(ValueError):
    """RCON 密码引用无法在运行时解析。"""


@dataclass(frozen=True)
class RconServerConfig:
    group_id: str
    server_id: int
    host: str | None
    port: int
    password_source: str

    def resolve_password(self, environ: Mapping[str, str] | None = None) -> str:
        if self.password_source.startswith("env:"):
            variable = self.password_source[4:]
            environment = os.environ if environ is None else environ
            password = environment.get(variable)
            if password is None or not password:
                raise RconPasswordError(f"环境变量 {variable} 未设置或为空")
        else:
            password = self.password_source
        if len(password) > MAX_RCON_PASSWORD_LENGTH:
            raise RconPasswordError(
                f"RCON 密码不能超过 {MAX_RCON_PASSWORD_LENGTH} 个字符"
            )
        if any(ord(character) < 32 for character in password):
            raise RconPasswordError("RCON 密码不能包含控制字符")
        return password


def _normalize_group_id(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise RconConfigError(f"{field} 必须是字符串")
    normalized = value.strip()
    if not normalized:
        raise RconConfigError(f"{field} 不能为空")
    if any(ord(character) < 32 for character in normalized):
        raise RconConfigError(f"{field} 不能包含控制字符")
    return normalized


def _normalize_server_id(value: Any, *, field: str) -> int:
    if isinstance(value, bool):
        raise RconConfigError(f"{field} 必须是正整数")
    if isinstance(value, int):
        server_id = value
    elif isinstance(value, str) and value.strip().isdigit():
        try:
            server_id = int(value.strip())
        except ValueError as exc:
            raise RconConfigError(f"{field} 必须是正整数") from exc
    else:
        raise RconConfigError(f"{field} 必须是正整数")
    if server_id <= 0:
        raise RconConfigError(f"{field} 必须是正整数")
    return server_id


def _normalize_port(value: Any, *, field: str) -> int:
    if isinstance(value, bool):
        raise RconConfigError(f"{field} 必须是 1 至 65535 的整数")
    if isinstance(value, int):
        port = value
    elif isinstance(value, str) and value.strip().isdigit():
        try:
            port = int(value.strip())
        except ValueError as exc:
            raise RconConfigError(
                f"{field} 必须是 1 至 65535 的整数"
            ) from exc
    else:
        raise RconConfigError(f"{field} 必须是 1 至 65535 的整数")
    if not 1 <= port <= 65535:
        raise RconConfigError(f"{field} 必须是 1 至 65535 的整数")
    return port


def normalize_rcon_host(value: Any, *, field: str = "rcon_host") -> str | None:
    if not isinstance(value, str):
        raise RconConfigError(f"{field} 必须是字符串")
    raw = value.strip()
    if not raw:
        return None
    if len(raw) > MAX_RCON_HOST_LENGTH:
        raise RconConfigError(f"{field} 过长")
    if any(character.isspace() for character in raw) or "://" in raw:
        raise RconConfigError(f"{field} 只能填写主机名或 IP，不可包含空白或协议")
    if any(character in raw for character in "/?#@"):
        raise RconConfigError(f"{field} 只能填写主机名或 IP")

    candidate = raw[1:-1] if raw.startswith("[") and raw.endswith("]") else raw
    try:
        parsed_ip = ipaddress.ip_address(candidate)
    except ValueError:
        parsed_ip = None
    if parsed_ip is not None:
        return parsed_ip.compressed
    if ":" in raw or "[" in raw or "]" in raw:
        raise RconConfigError(f"{field} 端口必须单独填写，IPv6 格式不正确")

    try:
        hostname = raw.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise RconConfigError(f"{field} 格式不正确") from exc
    if not hostname or len(hostname) > MAX_RCON_HOST_LENGTH:
        raise RconConfigError(f"{field} 格式不正确")
    if any(_DOMAIN_LABEL.fullmatch(label) is None for label in hostname.split(".")):
        raise RconConfigError(f"{field} 格式不正确")
    return hostname


def rcon_host_from_server_address(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RconConfigError("服务器状态地址为空，无法推导 RCON 主机")
    raw = value.strip()
    if raw.startswith("["):
        match = _BRACKETED_SERVER_ADDRESS.fullmatch(raw)
        if match is None:
            raise RconConfigError("服务器状态地址中的 IPv6 格式不正确")
        host = match.group(1)
    elif raw.count(":") == 1 and raw.rsplit(":", 1)[1].isdigit():
        host = raw.rsplit(":", 1)[0]
    else:
        host = raw
    normalized = normalize_rcon_host(host, field="服务器状态地址主机")
    if normalized is None:
        raise RconConfigError("服务器状态地址为空，无法推导 RCON 主机")
    return normalized


def _normalize_password_source(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise RconConfigError(f"{field} 必须是字符串")
    if not value:
        raise RconConfigError(f"{field} 不能为空")
    if len(value) > MAX_RCON_PASSWORD_LENGTH:
        raise RconConfigError(f"{field} 不能超过 {MAX_RCON_PASSWORD_LENGTH} 个字符")
    if any(ord(character) < 32 for character in value):
        raise RconConfigError(f"{field} 不能包含控制字符")
    if value.startswith("env:"):
        variable = value[4:]
        if _ENVIRONMENT_NAME.fullmatch(variable) is None:
            raise RconConfigError(f"{field} 的环境变量名格式不正确")
    return value


def _parse_server_config(
    *,
    raw_config: Mapping[str, Any],
    field: str,
    group_id: str,
    server_id: int,
) -> RconServerConfig:
    return RconServerConfig(
        group_id=group_id,
        server_id=server_id,
        host=normalize_rcon_host(
            raw_config.get("rcon_host", ""),
            field=f"{field}.rcon_host",
        ),
        port=_normalize_port(
            raw_config.get("rcon_port", DEFAULT_RCON_PORT),
            field=f"{field}.rcon_port",
        ),
        password_source=_normalize_password_source(
            raw_config.get("rcon_password"),
            field=f"{field}.rcon_password",
        ),
    )


def _decode_grouped_server_records(
    value: Any,
    *,
    field: str,
) -> list[Mapping[str, Any]]:
    if not isinstance(value, str):
        raise RconConfigError(f"{field} 必须是 JSON 数组文本")
    raw = value.strip()
    if not raw:
        raise RconConfigError(f"{field} 不能为空")
    if len(raw) > MAX_LEGACY_RCON_SERVERS_JSON_LENGTH:
        raise RconConfigError(
            f"{field} 不能超过 {MAX_LEGACY_RCON_SERVERS_JSON_LENGTH} 个字符"
        )

    def object_without_duplicate_keys(
        pairs: list[tuple[str, Any]],
    ) -> dict[str, Any]:
        parsed: dict[str, Any] = {}
        for key, item in pairs:
            if key in parsed:
                raise RconConfigError(f"{field} 中 JSON 字段 {key!r} 重复")
            parsed[key] = item
        return parsed

    def reject_non_finite_number(value: str) -> None:
        raise RconConfigError(f"{field} 不能包含非有限数值 {value}")

    try:
        records = json.loads(
            raw,
            object_pairs_hook=object_without_duplicate_keys,
            parse_constant=reject_non_finite_number,
        )
    except json.JSONDecodeError as exc:
        raise RconConfigError(
            f"{field} 不是有效 JSON（第 {exc.lineno} 行第 {exc.colno} 列）"
        ) from exc
    except RecursionError as exc:
        raise RconConfigError(f"{field} 的 JSON 嵌套过深") from exc
    if not isinstance(records, list):
        raise RconConfigError(f"{field} 的 JSON 顶层必须是数组")
    if not records:
        raise RconConfigError(f"{field} 至少需要一台服务器")
    if len(records) > MAX_RCON_SERVERS_PER_GROUP:
        raise RconConfigError(
            f"{field} 每个 Q 群最多配置 {MAX_RCON_SERVERS_PER_GROUP} 台服务器"
        )
    for index, record in enumerate(records, start=1):
        if not isinstance(record, Mapping):
            raise RconConfigError(f"{field} 第 {index} 项必须是对象")
    return records


def _has_flat_connection_fields(entry: Mapping[str, Any]) -> bool:
    return bool(_FLAT_CONNECTION_FIELDS.intersection(entry))


def _server_id_for_form(value: Any) -> Any:
    """把旧版整数 ID 转为新版字符串表单字段。"""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value


def _is_empty_legacy_servers_placeholder(value: Any) -> bool:
    return value is None or value == [] or (
        isinstance(value, str) and value.strip() in {"", "[]"}
    )


def _flatten_grouped_entry(
    raw_entry: Mapping[str, Any],
    *,
    entry_path: str,
) -> list[dict[str, Any]]:
    """展开 v2.9 按群 JSON 条目，保留每台服务器自己的连接参数。"""
    outer_enabled = raw_entry.get("enabled", True)
    if not isinstance(outer_enabled, bool):
        raise RconConfigError(f"{entry_path}.enabled 必须是布尔值")

    unknown_outer_fields = set(raw_entry) - _GROUPED_ENTRY_FIELDS
    if outer_enabled and unknown_outer_fields:
        names = "、".join(sorted(str(name) for name in unknown_outer_fields))
        raise RconConfigError(f"{entry_path} 包含未知字段：{names}")

    raw_group_id = raw_entry.get("group_id")
    if outer_enabled:
        group_id = _normalize_group_id(
            raw_group_id,
            field=f"{entry_path}.group_id",
        )
    else:
        group_id = raw_group_id.strip() if isinstance(raw_group_id, str) else ""
    raw_servers = raw_entry.get("servers")
    if not outer_enabled and _is_empty_legacy_servers_placeholder(raw_servers):
        return [
            {
                "__template_key": "rcon_server",
                "enabled": False,
                "group_id": group_id,
                "server_id": "",
                "rcon_host": "",
                "rcon_port": DEFAULT_RCON_PORT,
                "rcon_password": "",
            }
        ]
    records = _decode_grouped_server_records(
        raw_servers,
        field=f"{entry_path}.servers",
    )
    flattened: list[dict[str, Any]] = []
    for server_index, raw_server in enumerate(records, start=1):
        server_path = f"{entry_path}.servers 第 {server_index} 项"
        server_enabled = raw_server.get("enabled", True)
        if not isinstance(server_enabled, bool):
            if outer_enabled:
                raise RconConfigError(f"{server_path}.enabled 必须是布尔值")
            server_enabled = False
        if outer_enabled and server_enabled:
            unknown_fields = set(raw_server) - _GROUPED_SERVER_FIELDS
            if unknown_fields:
                names = "、".join(sorted(str(name) for name in unknown_fields))
                raise RconConfigError(f"{server_path} 包含未知字段：{names}")
        flattened.append(
            {
                "__template_key": "rcon_server",
                "enabled": outer_enabled and server_enabled,
                "group_id": group_id,
                "server_id": _server_id_for_form(raw_server.get("server_id", "")),
                "rcon_host": raw_server.get("rcon_host", ""),
                "rcon_port": raw_server.get("rcon_port", DEFAULT_RCON_PORT),
                "rcon_password": raw_server.get("rcon_password", ""),
            }
        )
    return flattened


def _flatten_rcon_entries(raw_entries: list[Any]) -> tuple[list[Any], bool]:
    """返回平铺 RCON 条目，且不就地修改原始配置列表。"""
    flattened_entries: list[Any] = []
    changed = False
    for index, raw_entry in enumerate(raw_entries, start=1):
        entry_path = f"rcon_server_configs[{index}]"
        if not isinstance(raw_entry, Mapping):
            flattened_entries.append(raw_entry)
            continue

        has_flat_fields = _has_flat_connection_fields(raw_entry)
        has_servers = "servers" in raw_entry
        if has_flat_fields and has_servers:
            servers = raw_entry.get("servers")
            if not _is_empty_legacy_servers_placeholder(servers):
                raise RconConfigError(
                    f"{entry_path} 不能同时包含单服务器字段和 servers JSON"
                )
            flattened_entry = dict(raw_entry)
            flattened_entry.pop("servers", None)
            server_id = _server_id_for_form(flattened_entry.get("server_id"))
            if server_id != flattened_entry.get("server_id"):
                flattened_entry["server_id"] = server_id
            flattened_entries.append(flattened_entry)
            changed = True
            continue
        if has_flat_fields:
            server_id = _server_id_for_form(raw_entry.get("server_id"))
            if server_id == raw_entry.get("server_id"):
                flattened_entries.append(raw_entry)
            else:
                flattened_entry = dict(raw_entry)
                flattened_entry["server_id"] = server_id
                flattened_entries.append(flattened_entry)
                changed = True
            continue
        if has_servers:
            flattened_entries.extend(
                _flatten_grouped_entry(raw_entry, entry_path=entry_path)
            )
            changed = True
            continue
        flattened_entries.append(raw_entry)
    return flattened_entries, changed


def migrate_rcon_config_to_server_entries(
    config: MutableMapping[str, Any] | None,
) -> bool:
    """将旧版按群 JSON RCON 配置原子展开为每服务器一项。"""
    if config is None:
        return False
    raw_entries = config.get("rcon_server_configs")
    if not isinstance(raw_entries, list):
        return False
    flattened_entries, changed = _flatten_rcon_entries(raw_entries)
    if changed:
        config["rcon_server_configs"] = flattened_entries
    return changed


class RconConfigResolver:
    """解析 WebUI RCON 条目，并按配置所有群和服务器 ID 定位。"""

    def __init__(self, configs: tuple[RconServerConfig, ...] = ()):
        self.configs = configs
        self._by_server = {
            (config.group_id, config.server_id): config for config in configs
        }
        by_group: dict[str, list[RconServerConfig]] = {}
        for config in configs:
            by_group.setdefault(config.group_id, []).append(config)
        self._by_group = {
            group_id: tuple(
                sorted(group_configs, key=lambda config: config.server_id)
            )
            for group_id, group_configs in by_group.items()
        }

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any] | None,
        group_sharing: GroupSharingResolver,
    ) -> RconConfigResolver:
        if config is None:
            return cls()
        raw_configs = config.get("rcon_server_configs", [])
        if not isinstance(raw_configs, list):
            raise RconConfigError("rcon_server_configs 必须是列表")
        raw_entries, _ = _flatten_rcon_entries(raw_configs)

        parsed: list[RconServerConfig] = []
        seen: set[tuple[str, int]] = set()
        group_counts: dict[str, int] = {}
        for index, raw_entry in enumerate(raw_entries, start=1):
            entry_path = f"rcon_server_configs[{index}]"
            if not isinstance(raw_entry, Mapping):
                raise RconConfigError(f"{entry_path} 必须是对象")
            enabled = raw_entry.get("enabled", True)
            if not isinstance(enabled, bool):
                raise RconConfigError(f"{entry_path}.enabled 必须是布尔值")
            if not enabled:
                continue

            group_id = _normalize_group_id(
                raw_entry.get("group_id"),
                field=f"{entry_path}.group_id",
            )
            owner = group_sharing.main_group_for(group_id)
            if owner is not None:
                raise RconConfigError(
                    f"{entry_path}.group_id 是主群 {owner} 的绑定子群，"
                    "请改为填写主群号"
                )
            unknown_fields = set(raw_entry) - _FLAT_ENTRY_FIELDS
            if unknown_fields:
                names = "、".join(sorted(str(name) for name in unknown_fields))
                raise RconConfigError(f"{entry_path} 包含未知字段：{names}")
            server_id = _normalize_server_id(
                raw_entry.get("server_id"),
                field=f"{entry_path}.server_id",
            )
            key = (group_id, server_id)
            if key in seen:
                raise RconConfigError(
                    f"Q 群 {group_id} 的服务器 ID {server_id} 被重复配置"
                )
            group_counts[group_id] = group_counts.get(group_id, 0) + 1
            if group_counts[group_id] > MAX_RCON_SERVERS_PER_GROUP:
                raise RconConfigError(
                    f"Q 群 {group_id} 最多配置 {MAX_RCON_SERVERS_PER_GROUP} 台服务器"
                )
            seen.add(key)
            parsed.append(
                _parse_server_config(
                    raw_config=raw_entry,
                    field=entry_path,
                    group_id=group_id,
                    server_id=server_id,
                )
            )
        return cls(tuple(parsed))

    def get(self, group_id: str, server_id: int) -> RconServerConfig | None:
        return self._by_server.get((str(group_id).strip(), int(server_id)))

    def for_group(self, group_id: str) -> tuple[RconServerConfig, ...]:
        """返回一个 Q 群所有启用的 RCON 服务器，按服务器 ID 排序。"""
        return self._by_group.get(str(group_id).strip(), ())
