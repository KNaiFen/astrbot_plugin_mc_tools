from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .rcon_executor import RconCommandError, validate_rcon_command


_COMMAND_PREFIX = re.compile(r"^/?mcrun(?:\s+|$)")
_COMMAND_QUOTE = re.compile(r"\s+(?=\")")


class McrunParseError(ValueError):
    """`/mcrun` 原始消息不符合严格引号语法。"""


@dataclass(frozen=True)
class McrunArguments:
    server_identifier: str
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
        raise McrunParseError("用法：/mcrun <服务器名称片段或 ID> \"<命令>\"")
    remainder = raw[prefix.end() :]
    command_quote = _COMMAND_QUOTE.search(remainder)
    if command_quote is None:
        raise McrunParseError(
            "服务器名称或 ID 后必须以空格和 ASCII 双引号包围 Minecraft 命令"
        )
    server_identifier = remainder[: command_quote.start()].strip()
    if not server_identifier:
        raise McrunParseError("服务器名称或 ID 不能为空")

    quoted = remainder[command_quote.end() :]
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
    return McrunArguments(
        server_identifier=server_identifier,
        command=command,
    )
