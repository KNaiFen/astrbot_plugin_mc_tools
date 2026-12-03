from __future__ import annotations

import asyncio
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from mctools import AsyncRCONClient
from mctools.errors import (
    ProtocolError,
    RCONAuthenticationError,
    RCONError,
)


MAX_RCON_COMMAND_BYTES = 1446
MAX_RCON_CONCURRENCY = 4
RCON_TIMEOUT_SECONDS = 10.0


class RconCommandError(ValueError):
    """RCON 命令载荷不符合 Minecraft 协议边界。"""


class RconErrorCode(str, Enum):
    TIMEOUT = "timeout"
    CONNECTION = "connection"
    AUTHENTICATION = "authentication"
    PROTOCOL = "protocol"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RconTarget:
    host: str
    port: int
    password: str


@dataclass(frozen=True)
class RconExecutionResult:
    success: bool
    response: str = ""
    error_code: RconErrorCode | None = None
    error_stage: str | None = None
    command_may_have_run: bool = False

    @classmethod
    def succeeded(cls, response: str) -> RconExecutionResult:
        return cls(success=True, response=response)

    @classmethod
    def failed(
        cls,
        code: RconErrorCode,
        stage: str,
        *,
        command_may_have_run: bool = False,
    ) -> RconExecutionResult:
        return cls(
            success=False,
            error_code=code,
            error_stage=stage,
            command_may_have_run=command_may_have_run,
        )


def validate_rcon_command(command: str) -> str:
    if not isinstance(command, str):
        raise RconCommandError("RCON 命令必须是字符串")
    if not command:
        raise RconCommandError("RCON 命令不能为空")
    if any(
        unicodedata.category(character) in {"Cc", "Zl", "Zp"}
        for character in command
    ):
        raise RconCommandError("RCON 命令不能包含换行、NUL 或其他控制字符")
    encoded_length = len(command.encode("utf-8"))
    if encoded_length > MAX_RCON_COMMAND_BYTES:
        raise RconCommandError(
            f"RCON 命令不能超过 {MAX_RCON_COMMAND_BYTES} 个 UTF-8 字节"
        )
    return command


class RconExecutor:
    """与 AstrBot 事件和数据库解耦的一次性异步 RCON 执行器。"""

    def __init__(
        self,
        *,
        timeout_seconds: float = RCON_TIMEOUT_SECONDS,
        max_concurrency: int = MAX_RCON_CONCURRENCY,
        client_factory: Callable[..., Any] = AsyncRCONClient,
    ):
        if timeout_seconds <= 0:
            raise ValueError("RCON 超时必须大于 0")
        if max_concurrency <= 0:
            raise ValueError("RCON 并发数必须大于 0")
        self.timeout_seconds = float(timeout_seconds)
        self._client_factory = client_factory
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._target_locks: dict[tuple[str, int], asyncio.Lock] = {}

    async def execute(
        self,
        target: RconTarget,
        command: str,
    ) -> RconExecutionResult:
        normalized_command = validate_rcon_command(command)
        state = {"stage": "queue", "command_started": False}
        target_lock = self._target_locks.setdefault(
            (target.host, target.port),
            asyncio.Lock(),
        )

        async def run() -> RconExecutionResult:
            async with self._semaphore:
                async with target_lock:
                    return await self._execute_once(
                        target,
                        normalized_command,
                        state,
                    )

        try:
            return await asyncio.wait_for(run(), timeout=self.timeout_seconds)
        except asyncio.TimeoutError:
            return RconExecutionResult.failed(
                RconErrorCode.TIMEOUT,
                str(state["stage"]),
                command_may_have_run=bool(state["command_started"]),
            )

    async def _execute_once(
        self,
        target: RconTarget,
        command: str,
        state: dict[str, object],
    ) -> RconExecutionResult:
        socket_timeout = min(5.0, self.timeout_seconds)
        client = self._client_factory(
            target.host,
            port=target.port,
            format_method=AsyncRCONClient.REMOVE,
            timeout=socket_timeout,
        )
        try:
            state["stage"] = "connect"
            await client.start()
            state["stage"] = "authenticate"
            authenticated = await client.login(target.password)
            if not authenticated:
                return RconExecutionResult.failed(
                    RconErrorCode.AUTHENTICATION,
                    "authenticate",
                )

            state["stage"] = "command"
            state["command_started"] = True
            # validate_rcon_command 已按 1460 字节总包边界限制载荷；mctools
            # 使用 >= 1460，会错误拒绝总长恰好为 1460 的合法边界包。
            response = await client.command(command, length_check=False)
            return RconExecutionResult.succeeded(str(response or ""))
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            return RconExecutionResult.failed(
                RconErrorCode.TIMEOUT,
                str(state["stage"]),
                command_may_have_run=bool(state["command_started"]),
            )
        except RCONAuthenticationError:
            return RconExecutionResult.failed(
                RconErrorCode.AUTHENTICATION,
                str(state["stage"]),
                command_may_have_run=bool(state["command_started"]),
            )
        except (RCONError, ProtocolError, UnicodeError, ValueError):
            return RconExecutionResult.failed(
                RconErrorCode.PROTOCOL,
                str(state["stage"]),
                command_may_have_run=bool(state["command_started"]),
            )
        except (ConnectionError, OSError):
            return RconExecutionResult.failed(
                RconErrorCode.CONNECTION,
                str(state["stage"]),
                command_may_have_run=bool(state["command_started"]),
            )
        except Exception:
            return RconExecutionResult.failed(
                RconErrorCode.UNKNOWN,
                str(state["stage"]),
                command_may_have_run=bool(state["command_started"]),
            )
        finally:
            try:
                await asyncio.wait_for(client.stop(), timeout=socket_timeout)
            except (asyncio.CancelledError, Exception):
                pass
