from __future__ import annotations

from typing import Any, Mapping, Sequence


MAX_AMBIGUOUS_MATCHES = 10


def _normalized_query(identifier: str) -> str:
    return " ".join(str(identifier).split())


def _by_server_id(server: Mapping[str, Any]) -> int:
    return int(server["id"])


def find_server_matches(
    servers: Mapping[str, dict[str, Any]],
    identifier: str,
) -> list[dict[str, Any]]:
    """按 ID、完整名称和唯一名称片段依次匹配服务器。"""
    query = _normalized_query(identifier)
    if not query:
        return []

    if query.isdigit():
        try:
            normalized_id = str(int(query))
        except ValueError:
            normalized_id = query
        server = servers.get(normalized_id)
        if server is not None:
            return [server]

    ordered = sorted(servers.values(), key=_by_server_id)
    exact = [server for server in ordered if str(server["name"]) == query]
    if exact:
        return exact

    folded_query = query.casefold()
    folded_exact = [
        server
        for server in ordered
        if str(server["name"]).casefold() == folded_query
    ]
    if folded_exact:
        return folded_exact

    return [
        server
        for server in ordered
        if folded_query in str(server["name"]).casefold()
    ]


def format_ambiguous_server_match(
    identifier: str,
    matches: Sequence[Mapping[str, Any]],
) -> str:
    query = _normalized_query(identifier)
    displayed = sorted(matches, key=_by_server_id)[:MAX_AMBIGUOUS_MATCHES]
    lines = [f"名称“{query}”匹配到多个服务器，请使用完整名称或 ID："]
    lines.extend(f"[{server['id']}]{server['name']}" for server in displayed)
    omitted = len(matches) - len(displayed)
    if omitted:
        lines.append(f"另有 {omitted} 个匹配结果未显示")
    return "\n".join(lines)
