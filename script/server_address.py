from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass


DEFAULT_MINECRAFT_PORT = 25565
MAX_ADDRESS_LENGTH = 320
_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)


class ServerAddressError(ValueError):
    """服务器地址语法或访问策略不允许时抛出。"""


@dataclass(frozen=True)
class ServerAddress:
    value: str
    hostname: str
    port: int | None
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None


def _parse_port(value: str | None) -> int | None:
    if value is None:
        return None
    if not value.isdigit():
        raise ServerAddressError("端口必须是 1 至 65535 的整数")
    port = int(value)
    if not 1 <= port <= 65535:
        raise ServerAddressError("端口必须是 1 至 65535 的整数")
    return port


def parse_server_address(value: str) -> ServerAddress:
    raw = str(value).strip()
    if not raw:
        raise ServerAddressError("服务器地址不能为空")
    if len(raw) > MAX_ADDRESS_LENGTH:
        raise ServerAddressError("服务器地址过长")
    if any(character.isspace() for character in raw) or "://" in raw:
        raise ServerAddressError("服务器地址不能包含空白或 URL 协议")
    if any(character in raw for character in "/?#@"):
        raise ServerAddressError("服务器地址只能包含主机名和可选端口")

    hostname: str
    port: int | None
    if raw.startswith("["):
        match = re.fullmatch(r"\[([^\]]+)\](?::([^:]+))?", raw)
        if match is None:
            raise ServerAddressError("IPv6 地址格式不正确")
        hostname = match.group(1)
        port = _parse_port(match.group(2))
        try:
            parsed_ip = ipaddress.IPv6Address(hostname)
        except ValueError as exc:
            raise ServerAddressError("IPv6 地址格式不正确") from exc
    else:
        parsed_ip = None
        if raw.count(":") == 1:
            possible_host, possible_port = raw.rsplit(":", 1)
            if possible_port.isdigit():
                hostname = possible_host
                port = _parse_port(possible_port)
            else:
                hostname = raw
                port = None
        elif raw.count(":") > 1:
            hostname = raw
            port = None
            try:
                parsed_ip = ipaddress.IPv6Address(hostname)
            except ValueError as exc:
                raise ServerAddressError("IPv6 地址带端口时必须使用 [地址]:端口") from exc
        else:
            hostname = raw
            port = None

        if parsed_ip is None:
            try:
                parsed_ip = ipaddress.ip_address(hostname)
            except ValueError:
                parsed_ip = None

    if parsed_ip is not None:
        hostname = parsed_ip.compressed
        if not parsed_ip.is_global:
            raise ServerAddressError("不允许访问私网、环回、链路本地或保留 IP")
        normalized = (
            f"[{hostname}]:{port}"
            if parsed_ip.version == 6 and port is not None
            else f"{hostname}:{port}"
            if port is not None
            else hostname
        )
        return ServerAddress(normalized, hostname, port, parsed_ip)

    try:
        hostname = hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ServerAddressError("域名格式不正确") from exc
    if not hostname or len(hostname) > 253:
        raise ServerAddressError("域名格式不正确")
    labels = hostname.split(".")
    if any(_DOMAIN_LABEL.fullmatch(label) is None for label in labels):
        raise ServerAddressError("域名格式不正确")

    normalized = f"{hostname}:{port}" if port is not None else hostname
    return ServerAddress(normalized, hostname, port, None)


async def ensure_public_endpoint(hostname: str, port: int | None = None) -> None:
    """解析最终连接端点，拒绝任何非公网 A/AAAA。"""
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            raise ServerAddressError("服务器最终地址不是公网 IP")
        return

    try:
        addresses = await asyncio.to_thread(
            socket.getaddrinfo,
            hostname,
            port or DEFAULT_MINECRAFT_PORT,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ServerAddressError("服务器域名无法解析") from exc
    if not addresses:
        raise ServerAddressError("服务器域名没有可用的 A/AAAA 记录")

    resolved = {
        ipaddress.ip_address(sockaddr[0])
        for _family, _type, _protocol, _canonname, sockaddr in addresses
    }
    if any(not address.is_global for address in resolved):
        raise ServerAddressError("服务器域名解析到了非公网 IP")
