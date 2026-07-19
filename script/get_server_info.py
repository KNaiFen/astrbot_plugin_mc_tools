import asyncio
import json
import logging
import socket
from typing import Any

import aiohttp
from mcstatus import JavaServer

from .server_address import (
    ServerAddressError,
    ensure_public_endpoint,
    parse_server_address,
)

try:
    from astrbot.api import logger
except ImportError:  # 允许在独立单元测试中加载网络模块
    logger = logging.getLogger("astrbot")


CSU_HOST = "csu-mc.org"
CSU_PLAYERS_URL = "https://map.magicalsheep.cn/tiles/players.json"
PLAYER_REQUEST_TIMEOUT_SECONDS = 5
MAX_PLAYER_RESPONSE_BYTES = 512 * 1024


async def get_server_status(
    host: str,
    *,
    include_players: bool = True,
) -> dict[str, Any] | None:
    """查询核心在线状态，并仅在需要时补充玩家名称。"""
    try:
        address = parse_server_address(host)
        server = await JavaServer.async_lookup(address.value)
        await ensure_public_endpoint(server.address.host, server.address.port)
        status = await server.async_status()
        online_count = max(0, int(status.players.online))
    except ServerAddressError as exc:
        logger.warning("服务器地址被访问策略拒绝: host=%s, error=%s", host, exc)
        return None
    except (socket.gaierror, ConnectionRefusedError, OSError) as exc:
        logger.warning("连接 Minecraft 服务器失败: host=%s, error=%s", host, exc)
        return None
    except asyncio.TimeoutError:
        logger.warning("获取 Minecraft 服务器状态超时: %s", host)
        return None
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("获取 Minecraft 服务器状态失败: host=%s, error=%s", host, exc)
        return None

    players: list[str] = []
    players_complete = False
    if include_players:
        sample = status.players.sample or []
        players = [
            str(player.name).strip()
            for player in sample
            if str(getattr(player, "name", "")).strip()
        ]
        if host.casefold().rstrip(".") == CSU_HOST:
            try:
                players = await fetch_players_names(CSU_PLAYERS_URL)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("CSU 玩家列表查询失败，保留核心状态: %s", exc)
        players = sorted(set(players), key=str.casefold)
        players_complete = len(players) == online_count

    return {
        "plays_online": online_count,
        "players_list": players,
        "players_complete": players_complete,
    }


async def fetch_players_names(url: str) -> list[str]:
    timeout = aiohttp.ClientTimeout(total=PLAYER_REQUEST_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as response:
            response.raise_for_status()
            if (
                response.content_length is not None
                and response.content_length > MAX_PLAYER_RESPONSE_BYTES
            ):
                raise ValueError("玩家列表响应体过大")
            payload = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                payload.extend(chunk)
                if len(payload) > MAX_PLAYER_RESPONSE_BYTES:
                    raise ValueError("玩家列表响应体过大")

    decoded = await asyncio.to_thread(json.loads, bytes(payload))
    if not isinstance(decoded, dict) or not isinstance(decoded.get("players", []), list):
        raise ValueError("玩家列表响应格式无效")

    names: list[str] = []
    for player in decoded.get("players", []):
        if not isinstance(player, dict):
            continue
        name = player.get("name")
        if isinstance(name, str) and name and not name.startswith("bot_"):
            names.append(name)
    return names
