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
MAX_RCON_SERVERS_JSON_LENGTH = 65536
_DOMAIN_LABEL = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.IGNORECASE,
)
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BRACKETED_SERVER_ADDRESS = re.compile(r"\[([^\]]+)](?::[0-9]+)?")
_LEGACY_CONNECTION_FIELDS = frozenset(
    {"server_id", "rcon_host", "rcon_port", "rcon_password"}
)
_SERVER_CONFIG_FIELDS = frozenset(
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


def _is_legacy_entry(entry: Mapping[str, Any]) -> bool:
    servers = entry.get("servers")
    servers_are_empty = not servers or (
        isinstance(servers, str) and servers.strip() == "[]"
    )
    return bool(_LEGACY_CONNECTION_FIELDS.intersection(entry)) and servers_are_empty


def migrate_legacy_rcon_config(config: MutableMapping[str, Any] | None) -> bool:
    """把 v2.8 的同群单服条目合并为按群服务器记录列表。"""
    if config is None:
        return False
    raw_entries = config.get("rcon_server_configs")
    if not isinstance(raw_entries, list):
        return False

    legacy_groups: dict[str, list[tuple[int, Mapping[str, Any], str]]] = {}
    grouped_group_ids = {
        str(entry.get("group_id", "")).strip()
        for entry in raw_entries
        if isinstance(entry, Mapping)
        and not _is_legacy_entry(entry)
        and entry.get("servers")
        and str(entry.get("group_id", "")).strip()
    }
    for index, entry in enumerate(raw_entries):
        if not isinstance(entry, Mapping) or not _is_legacy_entry(entry):
            continue
        enabled = entry.get("enabled", True)
        group_id = entry.get("group_id")
        try:
            normalized_group = _normalize_group_id(
                group_id,
                field=f"rcon_server_configs[{index + 1}].group_id",
            )
            normalized_server = _normalize_server_id(
                entry.get("server_id"),
                field=f"rcon_server_configs[{index + 1}].server_id",
            )
        except RconConfigError:
            continue
        if not isinstance(enabled, bool) or normalized_group in grouped_group_ids:
            continue
        legacy_groups.setdefault(normalized_group, []).append(
            (index, entry, str(normalized_server))
        )

    migratable: dict[int, dict[str, Any]] = {}
    skipped_indices: set[int] = set()
    for group_id, group_entries in legacy_groups.items():
        server_ids = [server_id for _, _, server_id in group_entries]
        if len(server_ids) != len(set(server_ids)):
            continue
        servers: list[dict[str, Any]] = []
        for _, entry, server_id in group_entries:
            servers.append(
                {
                    "enabled": entry.get("enabled", True),
                    "server_id": int(server_id),
                    "rcon_host": entry.get("rcon_host", ""),
                    "rcon_port": entry.get("rcon_port", DEFAULT_RCON_PORT),
                    "rcon_password": entry.get("rcon_password", ""),
                }
            )
        first_index = group_entries[0][0]
        migratable[first_index] = {
            "__template_key": "rcon_server",
            "enabled": any(entry.get("enabled", True) for _, entry, _ in group_entries),
            "group_id": group_id,
            "servers": json.dumps(servers, ensure_ascii=False, indent=2),
        }
        skipped_indices.update(index for index, _, _ in group_entries[1:])

    if not migratable:
        return False
    migrated_entries: list[Any] = []
    for index, entry in enumerate(raw_entries):
        replacement = migratable.get(index)
        if replacement is not None:
            migrated_entries.append(replacement)
        elif index not in skipped_indices:
            migrated_entries.append(entry)
    config["rcon_server_configs"] = migrated_entries
    return True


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


def _decode_server_records(value: Any, *, field: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, str):
        raise RconConfigError(f"{field} 必须是 JSON 数组文本")
    raw = value.strip()
    if not raw:
        raise RconConfigError(f"{field} 不能为空")
    if len(raw) > MAX_RCON_SERVERS_JSON_LENGTH:
        raise RconConfigError(
            f"{field} 不能超过 {MAX_RCON_SERVERS_JSON_LENGTH} 个字符"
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

        parsed: list[RconServerConfig] = []
        seen: set[tuple[str, int]] = set()
        grouped_groups: set[str] = set()
        legacy_groups: set[str] = set()
        for index, raw_entry in enumerate(raw_configs, start=1):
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
            raw_servers = raw_entry.get("servers")
            if raw_servers:
                if group_id in grouped_groups or group_id in legacy_groups:
                    raise RconConfigError(
                        f"Q 群 {group_id} 的 RCON 群配置重复，"
                        "请合并到同一个服务器 JSON 数组"
                    )
                grouped_groups.add(group_id)
                server_configs: list[RconServerConfig] = []
                for server_index, raw_server in enumerate(
                    _decode_server_records(
                        raw_servers,
                        field=f"{entry_path}.servers",
                    ),
                    start=1,
                ):
                    server_path = f"{entry_path}.servers 第 {server_index} 项"
                    server_enabled = raw_server.get("enabled", True)
                    if not isinstance(server_enabled, bool):
                        raise RconConfigError(f"{server_path}.enabled 必须是布尔值")
                    if not server_enabled:
                        continue
                    unknown_fields = set(raw_server) - _SERVER_CONFIG_FIELDS
                    if unknown_fields:
                        names = "、".join(sorted(str(name) for name in unknown_fields))
                        raise RconConfigError(
                            f"{server_path} 包含未知字段：{names}"
                        )
                    server_id = _normalize_server_id(
                        raw_server.get("server_id"),
                        field=f"{server_path}.server_id",
                    )
                    server_configs.append(
                        _parse_server_config(
                            raw_config=raw_server,
                            field=server_path,
                            group_id=group_id,
                            server_id=server_id,
                        )
                    )
            elif _is_legacy_entry(raw_entry):
                if group_id in grouped_groups:
                    raise RconConfigError(
                        f"Q 群 {group_id} 同时存在新旧 RCON 配置，"
                        "请合并到同一个服务器 JSON 数组"
                    )
                legacy_groups.add(group_id)
                server_id = _normalize_server_id(
                    raw_entry.get("server_id"),
                    field=f"{entry_path}.server_id",
                )
                server_configs = [
                    _parse_server_config(
                        raw_config=raw_entry,
                        field=entry_path,
                        group_id=group_id,
                        server_id=server_id,
                    )
                ]
            else:
                if raw_servers is not None and not isinstance(raw_servers, str):
                    raise RconConfigError(f"{entry_path}.servers 必须是 JSON 数组文本")
                raise RconConfigError(f"{entry_path}.servers 至少需要一台服务器")

            for server_config in server_configs:
                server_id = server_config.server_id
                key = (group_id, server_id)
                if key in seen:
                    raise RconConfigError(
                        f"Q 群 {group_id} 的服务器 ID {server_id} 被重复配置"
                    )
                seen.add(key)
                parsed.append(server_config)
        return cls(tuple(parsed))

    def get(self, group_id: str, server_id: int) -> RconServerConfig | None:
        return self._by_server.get((str(group_id).strip(), int(server_id)))

    def for_group(self, group_id: str) -> tuple[RconServerConfig, ...]:
        """返回一个 Q 群所有启用的 RCON 服务器，按服务器 ID 排序。"""
        return self._by_group.get(str(group_id).strip(), ())
