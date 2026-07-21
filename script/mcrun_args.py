from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .rcon_executor import RconCommandError, validate_rcon_command


_COMMAND_PREFIX = re.compile(r"^/?mcrun(?:\s+|$)")
_SERVER_ID = re.compile(r"([0-9]+)(?:\s+|$)")


class McrunParseError(ValueError):
    """`/mcrun` 原始消息不符合严格引号语法。"""


@dataclass(frozen=True)
class McrunArguments:
    server_id: int
    command: str


def parse_mcrun_message(message: str) -> McrunArguments:
    if not isinstance(message, str):
        raise McrunParseError("命令消息必须是文本")
    if any(
        unicodedata.category(character) in {"Cc", "Zl", "Zp"}
        for character in message
    ):
        raise McrunParseError("命令消息不能包含换行、NUL 或其他控制字符")
    raw = message.strip()
    prefix = _COMMAND_PREFIX.match(raw)
    if prefix is None:
        raise McrunParseError("用法：/mcrun <服务器ID> \"<命令>\"")
    remainder = raw[prefix.end() :]
    server_match = _SERVER_ID.match(remainder)
    if server_match is None:
        raise McrunParseError("服务器 ID 必须是正整数")
    server_id = int(server_match.group(1))
    if server_id <= 0:
        raise McrunParseError("服务器 ID 必须是正整数")

    quoted = remainder[server_match.end() :].lstrip()
    if not quoted.startswith('"'):
        raise McrunParseError("Minecraft 命令必须使用 ASCII 双引号完整包围")

    decoded: list[str] = []
    index = 1
    closed = False
    while index < len(quoted):
        character = quoted[index]
        if character == "\\" and index + 1 < len(quoted):
            escaped = quoted[index + 1]
            if escaped in {'"', "\\"}:
                decoded.append(escaped)
                index += 2
                continue
            decoded.append(character)
            index += 1
            continue
        if character == '"':
            if quoted[index + 1 :].strip():
                raise McrunParseError("结束引号后不能再附加其他内容")
            closed = True
            break
        decoded.append(character)
        index += 1
    if not closed:
        raise McrunParseError("Minecraft 命令缺少结束双引号")

    command = "".join(decoded).strip()
    if command.startswith("/"):
        command = command[1:].lstrip()
    try:
        command = validate_rcon_command(command)
    except RconCommandError as exc:
        raise McrunParseError(str(exc)) from exc
    return McrunArguments(server_id=server_id, command=command)
