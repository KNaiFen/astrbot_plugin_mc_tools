from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .group_sharing import GroupSharingResolver


DEFAULT_RCON_PORT = 25575
MAX_RCON_HOST_LENGTH = 253
MAX_RCON_PASSWORD_LENGTH = 1024
_DOMAIN_LABEL = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.IGNORECASE,
)
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BRACKETED_SERVER_ADDRESS = re.compile(r"\[([^\]]+)](?::[0-9]+)?")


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
        server_id = int(value.strip())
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
        port = int(value.strip())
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


class RconConfigResolver:
    """解析 WebUI RCON 条目，并按配置所有群和服务器 ID 定位。"""

    def __init__(self, configs: tuple[RconServerConfig, ...] = ()):
        self.configs = configs
        self._by_server = {
            (config.group_id, config.server_id): config for config in configs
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
            server_id = _normalize_server_id(
                raw_entry.get("server_id"),
                field=f"{entry_path}.server_id",
            )
            key = (group_id, server_id)
            if key in seen:
                raise RconConfigError(
                    f"Q 群 {group_id} 的服务器 ID {server_id} 被重复配置"
                )
            seen.add(key)
            parsed.append(
                RconServerConfig(
                    group_id=group_id,
                    server_id=server_id,
                    host=normalize_rcon_host(
                        raw_entry.get("rcon_host", ""),
                        field=f"{entry_path}.rcon_host",
                    ),
                    port=_normalize_port(
                        raw_entry.get("rcon_port", DEFAULT_RCON_PORT),
                        field=f"{entry_path}.rcon_port",
                    ),
                    password_source=_normalize_password_source(
                        raw_entry.get("rcon_password"),
                        field=f"{entry_path}.rcon_password",
                    ),
                )
            )
        return cls(tuple(parsed))

    def get(self, group_id: str, server_id: int) -> RconServerConfig | None:
        return self._by_server.get((str(group_id).strip(), int(server_id)))
