import asyncio
import time
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import (
    AstrMessageEvent,
    MessageChain,
    MessageEventResult,
    filter,
)
from astrbot.api.star import Context, Star, StarTools

from .script.database import (
    MAX_SERVERS_PER_SCOPE,
    AmbiguousPurgeTargetError,
    McDatabase,
)
from .script.get_server_info import get_server_status
from .script.group_sharing import (
    GroupSharingResolver,
    NotificationRoute,
    ScopeAccess,
)
from .script.mcdata_args import RangeParseError, parse_mcdata_arguments
from .script.mcrun_args import McrunParseError, parse_mcrun_message
from .script.player_notifications import (
    PlayerChange,
    PlayerNotificationState,
    complete_player_names,
    detect_player_changes,
    format_player_changes,
)
from .script.rcon_config import (
    RconConfigError,
    RconConfigResolver,
    RconPasswordError,
    migrate_rcon_config_to_server_entries,
    rcon_host_from_server_address,
)
from .script.rcon_executor import (
    RconErrorCode,
    RconExecutionResult,
    RconExecutor,
    RconTarget,
)
from .script.server_address import ServerAddressError, parse_server_address
from .script.server_match import (
    find_server_matches,
    format_ambiguous_server_match,
)
from .script.trend_chart import calculate_query_interval, generate_trend_chart_image


PLUGIN_DATA_NAME = "astrbot_mcgetter"
MAX_QUERY_CONCURRENCY = 8
QUERY_TIMEOUT_SECONDS = 10
NOTIFICATION_SEND_TIMEOUT_SECONDS = 10
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
MAX_SERVER_NAME_LENGTH = 64
MAX_STATUS_SERVERS = 50
MAX_TREND_IMAGES = 8
MAX_PLAYER_NAMES = 50
MAX_PLAYER_TEXT_LENGTH = 1500
MAX_RCON_RESPONSE_TEXT_LENGTH = 3000
MAX_RCON_LIST_TEXT_LENGTH = 3000
MAX_SERVER_IDS_TEXT_LENGTH = 3000

HELP_INFO = """
Minecraft 服务器查询帮助

查询命令（所有人可用）

/mchelp
  查看本帮助。

/mc [服务器名称片段或 ID]
  不带参数：查询服务器当前在线人数，每次最多显示 50 台。
  带参数：查询唯一匹配的单服，并按服务器支持情况显示玩家名称。
  名称片段匹配多台时拒绝查询，请改用完整名称或 ID。
  非绑定子群的无参数查询还会软删除 10 天没有成功记录的服务器。

/mclist
  列出服务器 ID、名称和地址，每次最多显示 50 台（不含已删除服务器）。
  绑定子群读取其 Q 群的服务器配置。

/mcids
  列出全部服务器 ID 与状态（含已删除归档，供 /mcdata 按 ID 查历史）。
  绑定子群读取其 Q 群的服务器数据。

/mcdata [服务器名称片段或 ID] [时间范围=24h]
  时间范围为正整数加 h 或 d，不写单位时为小时，最长 3650 天。
  示例：/mcdata 7d 查询全服 7 天；/mcdata 9 7d 查询 ID 9。
  单个纯数字命中服务器 ID 时查询该服，否则作为全服小时数。
  全服模式只返回在用且有历史数据的服务器，每次最多生成 8 张图片。
  已删除服务器不在全服模式显示，可按 ID 查询（时间范围截至删除时刻倒查）。
  名称片段匹配多台时拒绝查询，请改用完整名称或 ID。

管理员查询命令（绑定子群可用）

/mcget 完整服务器名称或 ID
  获取精确匹配服务器的地址；绑定子群读取其 Q 群的数据。

管理员远程控制命令（绑定子群可用）

/mcrun 服务器名称片段或 ID "命令"
  通过 WebUI 中对应的 RCON 配置执行 Minecraft 命令。
  每张 RCON 配置卡只对应一台服务器；同一个 Q 群可新增多张卡，
  每台服务器的主机、端口和密码相互独立。
  名称片段匹配多台时拒绝执行，请改用完整名称或 ID。
  命令必须使用 ASCII 双引号完整包围，支持空格、\" 和 \\。
  允许执行包括 stop、op 在内的任意命令；RCON 本身不加密。

/mcrunlist
  列出当前群已启用的 RCON 服务器、主机和端口，不显示密码。
  绑定子群读取其主群的 RCON 配置。

服务器管理命令（仅 AstrBot 管理员，绑定子群不可用）

/mcadd 服务器名称 服务器地址 [force]
  添加服务器。force=True 只跳过连通性预检，不能绕过地址格式、
  私网访问保护、重复地址或每个会话最多 50 台的限制。

/mcdel 完整服务器名称或 ID
  软删除精确匹配的服务器：从 /mc、/mclist 和全服 /mcdata 中隐藏并停止采样，
  保留其 ID、趋势和故障历史（可按 ID 查询截至删除时的历史趋势）。

/mcpurge 服务器 ID 或完整名称
  彻底删除（真删除）服务器并级联清除其全部趋势和故障历史，不可恢复，ID 不回收。
  可删除在用或已归档服务器；多个已删除服务器重名时请指定 ID。

/mcup 完整服务器名称或 ID 新名称 [新地址]
  更新名称，并可同时更新地址；只改地址时请把当前名称填作新名称。

/mccleanup
  软删除 10 天没有成功查询记录的服务器并保留历史数据（可用 /mcpurge 彻底清除）。

WebUI 群额外功能配置
  “绑定子群”可以留空；绑定后子群只读使用 Q 群的服务器数据。
  玩家进出通报需要开启开关，并填写通报群号和服务器 ID。
  通报群可以是当前 Q 群或其绑定子群；启动首次采样只建立基线，
  此后仅在线人数变化时通报，人数不变的玩家替换无法检测。
""".strip()


class MyPlugin(Star):
    """Minecraft 服务器状态和趋势查询插件。"""

    def __init__(
        self,
        context: Context,
        config: AstrBotConfig | None = None,
    ):
        super().__init__(context)
        self.config = config
        self._group_sharing = GroupSharingResolver.from_config(config)
        original_rcon_configs = (
            config.get("rcon_server_configs") if config is not None else None
        )
        rcon_config_migrated = migrate_rcon_config_to_server_entries(config)
        try:
            self._rcon_configs = RconConfigResolver.from_config(
                config,
                self._group_sharing,
            )
        except Exception:
            if rcon_config_migrated and config is not None:
                config["rcon_server_configs"] = original_rcon_configs
            raise
        self._rcon_config_migrated = rcon_config_migrated
        self._rcon_executor = RconExecutor()
        self._database: McDatabase | None = None
        self._trend_task: asyncio.Task[None] | None = None
        self._sampling_lock: asyncio.Lock | None = None
        self._query_semaphore: asyncio.Semaphore | None = None
        self._last_compaction_hour: int | None = None
        self._resolved_scope_ids: set[str] = set()
        self._paused_child_scope_ids: set[str] = set()
        self._player_notification_states: dict[
            tuple[str, int],
            PlayerNotificationState,
        ] = {}
        self._warned_missing_notification_servers: set[tuple[str, int]] = set()
        self._warned_notification_scopes: set[str] = set()
        self._lifecycle_lock = asyncio.Lock()

    async def initialize(self) -> None:
        async with self._lifecycle_lock:
            if self._database is not None:
                return

            if self._rcon_config_migrated:
                save_config_async = getattr(self.config, "save_config_async", None)
                save_config = getattr(self.config, "save_config", None)
                migration_saved = True
                save_available = callable(save_config_async) or callable(save_config)
                try:
                    if callable(save_config_async):
                        migration_saved = await save_config_async() is not False
                    elif callable(save_config):
                        await asyncio.to_thread(save_config)
                except Exception as exc:
                    logger.warning("保存 RCON 单服务器表单迁移失败: %s", exc)
                else:
                    if not save_available:
                        self._rcon_config_migrated = False
                        logger.warning(
                            "当前配置对象不支持保存，RCON 单服务器表单迁移仅在内存生效"
                        )
                    elif migration_saved:
                        self._rcon_config_migrated = False
                        logger.info(
                            "已将旧版 RCON 服务器 JSON 列表转换为单服务器表单"
                        )
                    else:
                        self._rcon_config_migrated = False
                        logger.warning("RCON 单服务器表单迁移保存被更新版本取代")

            data_dir = StarTools.get_data_dir(PLUGIN_DATA_NAME)
            try:
                database = await McDatabase.open_or_migrate(data_dir)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("SQLite 初始化或旧 JSON 迁移失败，插件无法启动")
                raise

            try:
                self._sampling_lock = asyncio.Lock()
                self._query_semaphore = asyncio.Semaphore(MAX_QUERY_CONCURRENCY)
                self._last_compaction_hour = None
                self._resolved_scope_ids.clear()
                self._paused_child_scope_ids.clear()
                self._player_notification_states.clear()
                self._warned_missing_notification_servers.clear()
                self._warned_notification_scopes.clear()
                self._database = database
                self._trend_task = asyncio.create_task(
                    self._sampling_loop(),
                    name="astrbot-mcgetter-sampling",
                )
            except BaseException:
                self._database = None
                await asyncio.shield(database.close())
                raise
            logger.info("MCGetter SQLite 初始化完成，分钟采样任务已启动")

    async def terminate(self) -> None:
        async with self._lifecycle_lock:
            task = self._trend_task
            self._trend_task = None
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception as exc:
                    logger.warning("停止分钟采样任务时发生异常: %s", exc)

            database = self._database
            self._database = None
            if database is not None:
                await database.close()
            self._resolved_scope_ids.clear()
            self._paused_child_scope_ids.clear()
            self._player_notification_states.clear()
            self._warned_missing_notification_servers.clear()
            self._warned_notification_scopes.clear()
            logger.info("MCGetter 后台任务和 SQLite 连接已关闭")

    @property
    def database(self) -> McDatabase:
        if self._database is None:
            raise RuntimeError("插件数据库尚未初始化")
        return self._database

    @staticmethod
    def _scope_identity(event: AstrMessageEvent) -> tuple[str, str | None]:
        origin = str(getattr(event, "unified_msg_origin", "") or "").strip()
        group_id = str(event.get_group_id() or "").strip()
        if origin:
            return f"session:{origin}", group_id or None

        get_platform_id = getattr(event, "get_platform_id", None)
        platform_id = str(get_platform_id() if callable(get_platform_id) else "").strip()
        get_session_id = getattr(event, "get_session_id", None)
        session_id = str(get_session_id() if callable(get_session_id) else "").strip()
        get_sender_id = getattr(event, "get_sender_id", None)
        sender_id = str(get_sender_id() if callable(get_sender_id) else "").strip()

        platform_key = platform_id or "unknown-platform"
        if group_id:
            return f"session:{platform_key}:group:{group_id}", group_id
        private_key = session_id or sender_id
        if not private_key:
            raise RuntimeError("当前消息事件缺少可用于隔离私聊数据的稳定会话 ID")
        return f"session:{platform_key}:private:{private_key}", None

    @staticmethod
    def _platform_identity(event: AstrMessageEvent, raw_scope_id: str) -> str:
        get_platform_id = getattr(event, "get_platform_id", None)
        platform_id = str(
            get_platform_id() if callable(get_platform_id) else ""
        ).strip()
        if platform_id:
            return platform_id
        if raw_scope_id.startswith("session:"):
            return raw_scope_id[len("session:") :].split(":", 1)[0]
        return "unknown-platform"

    async def _migrate_scope_once(
        self,
        legacy_scope_id: str | None,
        scope_id: str,
    ) -> None:
        if scope_id in self._resolved_scope_ids:
            return
        if legacy_scope_id:
            migrated = await self.database.migrate_legacy_scope(
                legacy_scope_id,
                scope_id,
            )
            if migrated:
                logger.info(
                    "已迁移旧群聊 scope: %s -> %s",
                    legacy_scope_id,
                    scope_id,
                )
        self._resolved_scope_ids.add(scope_id)

    async def _scope_access(self, event: AstrMessageEvent) -> ScopeAccess:
        raw_scope_id, group_id = self._scope_identity(event)
        await self._migrate_scope_once(group_id, raw_scope_id)
        access = self._group_sharing.resolve(
            raw_scope_id=raw_scope_id,
            group_id=group_id,
            platform_id=self._platform_identity(event, raw_scope_id),
        )
        if access.is_child:
            await self._migrate_scope_once(
                access.main_group_id,
                access.data_scope_id,
            )
        return access

    async def _scope_id(self, event: AstrMessageEvent) -> str:
        return (await self._scope_access(event)).data_scope_id

    def _child_main_group(self, event: AstrMessageEvent) -> str | None:
        return self._group_sharing.main_group_for(event.get_group_id())

    @staticmethod
    def _child_readonly_message(main_group_id: str) -> str:
        return (
            f"当前群是主群 {main_group_id} 的只读子群，"
            "共享服务器只能在主群中管理。"
        )

    @staticmethod
    def _empty_scope_message(access: ScopeAccess) -> str:
        if access.is_child:
            return (
                f"主群 {access.main_group_id} 尚未配置服务器，"
                "请在主群使用 /mcadd 添加。"
            )
        return "请先使用 /mcadd 添加服务器"

    @staticmethod
    def _seconds_until_next_minute(now: float) -> float:
        remainder = now % 60
        return 60.0 if remainder == 0 else 60.0 - remainder

    @staticmethod
    def _online_count(status: Dict[str, Any] | None) -> int | None:
        if not status:
            return None
        try:
            return max(0, int(status["plays_online"]))
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _normalize_server_name(name: str) -> str:
        normalized = " ".join(str(name).split())
        if not normalized:
            raise ValueError("服务器名称不能为空")
        if len(normalized) > MAX_SERVER_NAME_LENGTH:
            raise ValueError(f"服务器名称不能超过 {MAX_SERVER_NAME_LENGTH} 个字符")
        return normalized

    @staticmethod
    def _format_player_names(players: list[str]) -> str:
        displayed = players[:MAX_PLAYER_NAMES]
        while displayed and len("、".join(displayed)) > MAX_PLAYER_TEXT_LENGTH:
            displayed.pop()
        omitted = len(players) - len(displayed)
        text = "、".join(displayed)
        if omitted:
            text += f"（另有 {omitted} 人未显示）"
        return text

    async def _query_server_status(
        self,
        host: str,
        *,
        include_players: bool = False,
    ) -> Dict[str, Any] | None:
        semaphore = self._query_semaphore
        if semaphore is None:
            semaphore = asyncio.Semaphore(MAX_QUERY_CONCURRENCY)
            self._query_semaphore = semaphore

        async def run_query() -> Dict[str, Any] | None:
            async with semaphore:
                return await get_server_status(
                    host,
                    include_players=include_players,
                )

        try:
            return await asyncio.wait_for(
                run_query(),
                timeout=QUERY_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.warning("服务器查询超时（%s 秒）: %s", QUERY_TIMEOUT_SECONDS, host)
            return None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("服务器查询失败: host=%s, error=%s", host, exc)
            return None

    async def _query_and_record_server(
        self,
        host: str,
        server_id: Optional[str] = None,
        scope_id: Optional[str] = None,
        *,
        include_players: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """查询单服，并原子记录状态与成功时的当前趋势桶。"""
        status = await self._query_server_status(
            host,
            include_players=include_players,
        )
        online_count = self._online_count(status)
        if scope_id is not None and server_id is not None:
            await self.database.record_poll_results(
                [(scope_id, server_id, online_count)],
                timestamp=int(time.time()),
            )
        return status if online_count is not None else None

    async def _query_hosts(
        self,
        hosts: list[str] | set[str] | tuple[str, ...],
        *,
        include_players: bool,
    ) -> dict[str, Dict[str, Any] | None]:
        ordered_hosts = list(hosts)
        results: dict[str, Dict[str, Any] | None] = {}
        worker_count = min(MAX_QUERY_CONCURRENCY, len(ordered_hosts))
        if not worker_count:
            return results

        queue: asyncio.Queue[str | None] = asyncio.Queue(
            maxsize=MAX_QUERY_CONCURRENCY * 2
        )

        async def produce() -> None:
            for host in ordered_hosts:
                await queue.put(host)
            for _index in range(worker_count):
                await queue.put(None)

        async def worker() -> None:
            while True:
                host = await queue.get()
                try:
                    if host is None:
                        return
                    if include_players:
                        status = await self._query_server_status(
                            host,
                            include_players=True,
                        )
                    else:
                        status = await self._query_server_status(host)
                    results[host] = status
                finally:
                    queue.task_done()

        await asyncio.gather(
            produce(),
            *(worker() for _index in range(worker_count)),
        )
        return results

    def _notification_runtime_state(
        self,
    ) -> tuple[
        dict[tuple[str, int], PlayerNotificationState],
        set[tuple[str, int]],
        set[str],
    ]:
        if not hasattr(self, "_player_notification_states"):
            self._player_notification_states = {}
        if not hasattr(self, "_warned_missing_notification_servers"):
            self._warned_missing_notification_servers = set()
        if not hasattr(self, "_warned_notification_scopes"):
            self._warned_notification_scopes = set()
        return (
            self._player_notification_states,
            self._warned_missing_notification_servers,
            self._warned_notification_scopes,
        )

    async def _send_player_change_notifications(
        self,
        changes_by_origin: dict[str, list[PlayerChange]],
    ) -> None:
        if not changes_by_origin:
            return
        if self.context is None:
            logger.warning("玩家进出通报缺少 AstrBot Context，本轮消息已跳过")
            return
        send_semaphore = asyncio.Semaphore(MAX_QUERY_CONCURRENCY)

        async def send(origin: str, changes: list[PlayerChange]) -> None:
            message = format_player_changes(changes)
            if not message:
                return

            async def run_send() -> None:
                async with send_semaphore:
                    await self.context.send_message(
                        origin,
                        MessageChain([Comp.Plain(message)]),
                    )

            try:
                await asyncio.wait_for(
                    run_send(),
                    timeout=NOTIFICATION_SEND_TIMEOUT_SECONDS,
                )
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                logger.warning(
                    "玩家进出通报发送超时（%s 秒）: %s",
                    NOTIFICATION_SEND_TIMEOUT_SECONDS,
                    origin,
                )
            except Exception as exc:
                logger.warning(
                    "玩家进出通报发送失败: origin=%s, error=%s",
                    origin,
                    exc,
                )

        await asyncio.gather(
            *(send(origin, changes) for origin, changes in changes_by_origin.items())
        )

    async def _sample_all_servers(self) -> bool:
        lock = self._sampling_lock
        if lock is None:
            lock = asyncio.Lock()
            self._sampling_lock = lock
        if lock.locked():
            logger.warning("上一轮服务器采样尚未结束，本轮已跳过")
            return False

        async with lock:
            targets = await self.database.get_all_server_targets()
            sampled_at = int(time.time())
            child_scope_ids = {
                str(target["scope_id"])
                for target in targets
                if self._group_sharing.is_child_scope_id(str(target["scope_id"]))
            }
            newly_paused = child_scope_ids - self._paused_child_scope_ids
            if newly_paused:
                await self.database.close_open_gaps_for_scopes(
                    newly_paused,
                    timestamp=sampled_at,
                )
                self._paused_child_scope_ids.update(newly_paused)

            host_map: dict[str, list[dict[str, Any]]] = {}
            for target in targets:
                if str(target["scope_id"]) in child_scope_ids:
                    continue
                host = str(target.get("host") or "").strip()
                if host:
                    host_map.setdefault(host, []).append(target)

            light_status_by_host = await self._query_hosts(
                list(host_map),
                include_players=False,
            )
            final_count_by_host = {
                host: self._online_count(light_status_by_host.get(host))
                for host in host_map
            }

            states, warned_missing, warned_scopes = (
                self._notification_runtime_state()
            )
            next_states = dict(states)
            routes_by_scope: dict[str, NotificationRoute] = {}
            actual_server_ids_by_scope: dict[str, set[int]] = {}
            targets_by_scope: dict[str, list[dict[str, Any]]] = {}
            for targets_for_host in host_map.values():
                for target in targets_for_host:
                    scope_id = str(target["scope_id"])
                    route = self._group_sharing.notification_route_for_scope(
                        scope_id
                    )
                    if route is None:
                        continue
                    routes_by_scope[scope_id] = route
                    actual_server_ids_by_scope.setdefault(scope_id, set()).add(
                        int(target["id"])
                    )
                    targets_by_scope.setdefault(scope_id, []).append(target)

            notification_targets: list[
                tuple[dict[str, Any], NotificationRoute]
            ] = []
            active_notification_keys: set[tuple[str, int]] = set()
            for scope_id, route in routes_by_scope.items():
                configured_server_ids = set(route.share.notification_server_ids)
                missing_server_ids = configured_server_ids - actual_server_ids_by_scope[
                    scope_id
                ]
                for server_id in sorted(missing_server_ids):
                    warning_key = (scope_id, server_id)
                    if warning_key not in warned_missing:
                        logger.warning(
                            "玩家进出通报跳过不存在的服务器 ID: scope=%s, server_id=%s",
                            scope_id,
                            server_id,
                        )
                        warned_missing.add(warning_key)

                selected_targets = [
                    target
                    for target in targets_by_scope[scope_id]
                    if int(target["id"]) in configured_server_ids
                ]
                if selected_targets and route.platform_id is None:
                    if scope_id not in warned_scopes:
                        logger.warning(
                            "玩家进出通报无法从旧 scope 构造平台消息目标，"
                            "等待群会话迁移: scope=%s",
                            scope_id,
                        )
                        warned_scopes.add(scope_id)
                    continue
                for target in selected_targets:
                    key = (scope_id, int(target["id"]))
                    notification_targets.append((target, route))
                    active_notification_keys.add(key)

            for stale_key in set(states) - active_notification_keys:
                next_states.pop(stale_key, None)

            detail_hosts: set[str] = set()
            for target, _route in notification_targets:
                scope_id = str(target["scope_id"])
                server_id = int(target["id"])
                host = str(target.get("host") or "").strip()
                online_count = final_count_by_host.get(host)
                key = (scope_id, server_id)
                previous = states.get(key)
                if online_count is None:
                    next_states.pop(key, None)
                elif (
                    previous is None
                    or previous.host != host
                    or previous.online_count != online_count
                ):
                    detail_hosts.add(host)

            detail_status_by_host = await self._query_hosts(
                detail_hosts,
                include_players=True,
            )
            for host, status in detail_status_by_host.items():
                detail_count = self._online_count(status)
                if detail_count is not None:
                    final_count_by_host[host] = detail_count

            changes_by_origin: dict[str, list[PlayerChange]] = {}
            for target, route in notification_targets:
                scope_id = str(target["scope_id"])
                server_id = int(target["id"])
                host = str(target.get("host") or "").strip()
                online_count = final_count_by_host.get(host)
                key = (scope_id, server_id)
                if online_count is None:
                    next_states.pop(key, None)
                    continue

                previous = states.get(key)
                if host not in detail_hosts:
                    continue
                detail_status = detail_status_by_host.get(host)
                players = complete_player_names(detail_status, online_count)
                if previous is not None:
                    changes = detect_player_changes(
                        previous,
                        host=host,
                        online_count=online_count,
                        players=players,
                        server_id=server_id,
                        server_name=str(target.get("name") or f"ID:{server_id}"),
                    )
                    for origin in route.unified_msg_origins:
                        changes_by_origin.setdefault(origin, []).extend(changes)
                next_states[key] = PlayerNotificationState(
                    host=host,
                    online_count=online_count,
                    players=players,
                )

            poll_results: list[tuple[str, int, int | None]] = []
            for host in host_map:
                online_count = final_count_by_host[host]
                for target in host_map[host]:
                    poll_results.append(
                        (
                            str(target["scope_id"]),
                            int(target["id"]),
                            online_count,
                        )
                    )

            if poll_results:
                await self.database.record_poll_results(
                    poll_results,
                    timestamp=sampled_at,
                )
            states.clear()
            states.update(next_states)
            await self._send_player_change_notifications(changes_by_origin)
            logger.debug(
                "分钟采样完成: unique_hosts=%s, targets=%s",
                len(host_map),
                len(poll_results),
            )
            return True

    async def _sampling_loop(self) -> None:
        """启动后立即采样，此后按整分钟对齐，并每小时幂等压缩。"""
        while True:
            try:
                await self._sample_all_servers()
                now = int(time.time())
                current_hour = now // 3600
                if self._last_compaction_hour != current_hour:
                    await self.database.compact(now=now)
                    self._last_compaction_hour = current_hour
                await asyncio.sleep(self._seconds_until_next_minute(time.time()))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("分钟采样循环异常: %s", exc)
                await asyncio.sleep(self._seconds_until_next_minute(time.time()))

    @filter.command("mchelp")
    async def get_help(self, event: AstrMessageEvent) -> MessageEventResult:
        yield event.plain_result(HELP_INFO)

    @filter.command("mc")
    async def mcgetter(
        self,
        event: AstrMessageEvent,
        identifier: Optional[str] = None,
    ) -> Optional[MessageEventResult]:
        """查询全部或指定服务器的当前在线状态。"""
        try:
            access = await self._scope_access(event)
            scope_id = access.data_scope_id
            servers = await self.database.get_all_servers(scope_id)
            if not servers:
                yield event.plain_result(self._empty_scope_message(access))
                return

            single_server = identifier is not None
            if single_server:
                matches = find_server_matches(servers, str(identifier))
                if not matches:
                    yield event.plain_result(f"没有找到服务器 {identifier}")
                    return
                if len(matches) > 1:
                    yield event.plain_result(
                        format_ambiguous_server_match(str(identifier), matches)
                    )
                    return
                selected = matches[0]
                server_items = [(str(selected["id"]), selected)]
            else:
                server_items = list(servers.items())
            omitted_servers = max(0, len(server_items) - MAX_STATUS_SERVERS)
            server_items = server_items[:MAX_STATUS_SERVERS]

            async def query_server(
                server_id: str,
                server_info: dict[str, Any],
            ) -> Optional[Dict[str, Any]]:
                host = str(server_info.get("host") or "")
                if not host:
                    return None
                return await self._query_and_record_server(
                    host=host,
                    server_id=server_id,
                    scope_id=scope_id,
                    include_players=single_server,
                )

            statuses = await asyncio.gather(
                *(
                    query_server(server_id, server_info)
                    for server_id, server_info in server_items
                )
            )

            status_lines: List[str] = []
            selected_status: Optional[Dict[str, Any]] = None
            for (server_id, server_info), status in zip(server_items, statuses):
                server_name = server_info.get("name", f"ID:{server_id}")

                if status:
                    status_lines.append(
                        f"[{server_id}]{server_name}: {self._online_count(status) or 0} 人在线"
                    )
                else:
                    status_lines.append(f"[{server_id}]{server_name}: 无法连接")
                if single_server:
                    selected_status = status

            if single_server:
                if selected_status:
                    players = [
                        str(player).strip()
                        for player in (selected_status.get("players_list") or [])
                        if str(player).strip()
                    ]
                    if players:
                        status_lines.append(
                            f"在线玩家：{self._format_player_names(players)}"
                        )
                    elif (self._online_count(selected_status) or 0) == 0:
                        status_lines.append("在线玩家：无")
                    else:
                        status_lines.append("在线玩家：服务器未提供玩家名单")
                yield event.plain_result("\n".join(status_lines))
                return

            if omitted_servers:
                status_lines.append(
                    f"另有 {omitted_servers} 个服务器未显示，请使用 /mc <ID> 单独查询"
                )
            deleted_servers = []
            if not access.is_child:
                deleted_servers = await self.database.cleanup_stale_servers(scope_id)
                for server in deleted_servers:
                    self._clear_notification_baseline(scope_id, int(server["id"]))
            yield event.plain_result("\n".join(status_lines))
            if deleted_servers:
                yield event.plain_result(self._format_cleanup_message(deleted_servers))
        except Exception as exc:
            logger.exception("执行 mc 命令时出错: %s", exc)
            yield event.plain_result("查询服务器信息时发生错误")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcadd")
    async def mcadd(
        self,
        event: AstrMessageEvent,
        name: str,
        host: str,
        force: bool = False,
    ) -> MessageEventResult:
        try:
            main_group_id = self._child_main_group(event)
            if main_group_id is not None:
                yield event.plain_result(
                    self._child_readonly_message(main_group_id)
                )
                return

            try:
                normalized_name = self._normalize_server_name(name)
                normalized_host = parse_server_address(host).value
            except (ValueError, ServerAddressError) as exc:
                yield event.plain_result(str(exc))
                return

            checked_status = None
            if not force:
                checked_status = await self._query_server_status(normalized_host)
                if self._online_count(checked_status) is None:
                    yield event.plain_result(
                        "预查询失败，请检查服务器是否在线或地址是否正确，或在完整的 /mcadd 命令后加上 True 强制添加"
                    )
                    return

            scope_id = await self._scope_id(event)
            if await self.database.get_server_count(scope_id) >= MAX_SERVERS_PER_SCOPE:
                yield event.plain_result(
                    f"每个会话最多保存 {MAX_SERVERS_PER_SCOPE} 个服务器"
                )
                return
            duplicate = await self.database.find_server_by_host(
                scope_id,
                normalized_host,
            )
            if duplicate:
                yield event.plain_result(
                    f"已存在相同地址的服务器 {duplicate['name']} (ID: {duplicate['id']})"
                )
                return

            server = await self.database.add_server(
                scope_id,
                normalized_name,
                normalized_host,
            )
            if server is None:
                yield event.plain_result(
                    f"无法添加 {normalized_name}，请检查名称、地址或数量上限"
                )
                return

            online_count = self._online_count(checked_status)
            if online_count is not None:
                await self.database.record_poll_results(
                    [(scope_id, server["id"], online_count)],
                    timestamp=int(time.time()),
                )
            yield event.plain_result(
                f"成功添加服务器 {normalized_name} (ID: {server['id']})"
            )
        except Exception as exc:
            logger.exception("执行 mcadd 命令时出错: %s", exc)
            yield event.plain_result("添加服务器时发生错误")

    def _clear_notification_baseline(self, scope_id: str, server_id: int) -> None:
        states = getattr(self, "_player_notification_states", None)
        if isinstance(states, dict):
            states.pop((str(scope_id), int(server_id)), None)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcdel")
    async def mcdel(
        self,
        event: AstrMessageEvent,
        identifier: str,
    ) -> MessageEventResult:
        try:
            main_group_id = self._child_main_group(event)
            if main_group_id is not None:
                yield event.plain_result(
                    self._child_readonly_message(main_group_id)
                )
                return

            scope_id = await self._scope_id(event)
            deleted = await self.database.delete_server(
                scope_id,
                str(identifier),
            )
            if deleted:
                self._clear_notification_baseline(scope_id, int(deleted["id"]))
                yield event.plain_result(
                    f"成功删除服务器 {deleted['name']} (ID: {deleted['id']})，"
                    f"历史趋势已保留（可用 /mcdata {deleted['id']} <时间范围> 查看，"
                    f"或用 /mcpurge {deleted['id']} 彻底清除）"
                )
            else:
                yield event.plain_result(f"无法删除 {identifier}，请检查是否存在")
        except Exception as exc:
            logger.exception("执行 mcdel 命令时出错: %s", exc)
            yield event.plain_result("删除服务器时发生错误")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcpurge")
    async def mcpurge(
        self,
        event: AstrMessageEvent,
        identifier: str,
    ) -> MessageEventResult:
        """彻底删除（真删除）服务器及其全部历史趋势与故障记录。"""
        try:
            main_group_id = self._child_main_group(event)
            if main_group_id is not None:
                yield event.plain_result(
                    self._child_readonly_message(main_group_id)
                )
                return

            scope_id = await self._scope_id(event)
            try:
                purged = await self.database.purge_server(
                    scope_id,
                    str(identifier),
                )
            except AmbiguousPurgeTargetError as exc:
                lines = [
                    f"找到多个名为 {exc.identifier} 的已删除服务器，请改用 /mcpurge <ID> 彻底删除："
                ]
                for item in exc.matches[:10]:
                    deleted_at = item.get("deleted_time")
                    time_text = (
                        datetime.fromtimestamp(int(deleted_at), SHANGHAI_TZ).strftime(
                            "%Y-%m-%d %H:%M"
                        )
                        if deleted_at
                        else "未知时间"
                    )
                    lines.append(f"- [{item['id']}]{item['name']}（已删除 {time_text}）")
                if len(exc.matches) > 10:
                    lines.append(f"另有 {len(exc.matches) - 10} 台未显示")
                yield event.plain_result("\n".join(lines))
                return

            if purged:
                self._clear_notification_baseline(scope_id, int(purged["id"]))
                yield event.plain_result(
                    f"已彻底删除服务器 {purged['name']} (ID: {purged['id']}) 及其全部历史数据"
                )
            else:
                yield event.plain_result(
                    f"无法彻底删除 {identifier}，请检查服务器 ID 或名称是否存在"
                )
        except Exception as exc:
            logger.exception("执行 mcpurge 命令时出错: %s", exc)
            yield event.plain_result("彻底删除服务器时发生错误")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcget")
    async def mcget(
        self,
        event: AstrMessageEvent,
        identifier: str,
    ) -> MessageEventResult:
        try:
            server = await self.database.get_server(
                await self._scope_id(event),
                str(identifier),
            )
            if not server:
                yield event.plain_result(f"没有找到服务器 {identifier}")
                return
            yield event.plain_result(
                f"{server['name']} (ID: {server['id']}) 的地址是:"
            )
            yield event.plain_result(server["host"])
        except Exception as exc:
            logger.exception("执行 mcget 命令时出错: %s", exc)
            yield event.plain_result("获取服务器信息时发生错误")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcrun")
    async def mcrun(self, event: AstrMessageEvent) -> MessageEventResult:
        """在当前群或其主群的指定服务器上执行 RCON 命令。"""
        try:
            try:
                arguments = parse_mcrun_message(event.get_message_str())
            except McrunParseError as exc:
                yield event.plain_result(str(exc))
                return

            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("RCON 远程控制只能在群聊中使用")
                return
            access = await self._scope_access(event)
            owner_group_id = access.main_group_id or access.group_id
            if owner_group_id is None:
                yield event.plain_result("无法确定当前群的 RCON 配置归属")
                return

            servers = await self.database.get_all_servers(access.data_scope_id)
            matches = find_server_matches(servers, arguments.server_identifier)
            if not matches:
                yield event.plain_result(
                    f"没有找到服务器 {arguments.server_identifier}"
                )
                return
            if len(matches) > 1:
                yield event.plain_result(
                    format_ambiguous_server_match(
                        arguments.server_identifier,
                        matches,
                    )
                )
                return

            server = matches[0]
            server_id = int(server["id"])
            binding = self._rcon_configs.get(owner_group_id, server_id)
            server_label = f"[{server_id}]{server['name']}"
            if binding is None:
                yield event.plain_result(
                    f"{server_label} 尚未配置 RCON，请在 WebUI 的“RCON 服务器配置”中"
                    f"为 Q 群 {owner_group_id} 的该服务器新增一张配置卡"
                )
                return

            try:
                password = binding.resolve_password()
                rcon_host = binding.host or rcon_host_from_server_address(
                    server.get("host")
                )
            except (RconConfigError, RconPasswordError) as exc:
                yield event.plain_result(f"{server_label} RCON 配置不可用：{exc}")
                return

            started = time.monotonic()
            result = await self._rcon_executor.execute(
                RconTarget(rcon_host, binding.port, password),
                arguments.command,
            )
            elapsed_ms = round((time.monotonic() - started) * 1000)
            error_code = result.error_code.value if result.error_code else "none"
            logger.info(
                "RCON 执行: platform=%s group=%s owner_group=%s actor=%s "
                "server_id=%s command_root=%s success=%s stage=%s code=%s "
                "may_have_run=%s elapsed_ms=%s",
                self._platform_identity(event, access.raw_scope_id),
                group_id,
                owner_group_id,
                str(event.get_sender_id() or ""),
                server_id,
                arguments.command.split(maxsplit=1)[0].lower(),
                result.success,
                result.error_stage or "none",
                error_code,
                result.command_may_have_run,
                elapsed_ms,
            )
            yield event.plain_result(self._format_rcon_result(server_label, result))
        except Exception as exc:
            logger.exception("执行 mcrun 命令时出错: %s", exc)
            yield event.plain_result("执行 RCON 命令时发生错误")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcrunlist")
    async def mcrunlist(self, event: AstrMessageEvent) -> MessageEventResult:
        """列出当前群或其主群已启用的 RCON 服务器，不显示密码。"""
        try:
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("RCON 远程控制只能在群聊中使用")
                return
            access = await self._scope_access(event)
            owner_group_id = access.main_group_id or access.group_id
            if owner_group_id is None:
                yield event.plain_result("无法确定当前群的 RCON 配置归属")
                return

            bindings = self._rcon_configs.for_group(owner_group_id)
            if not bindings:
                yield event.plain_result("当前群尚未配置可用的 RCON 服务器")
                return
            servers = await self.database.get_all_servers(access.data_scope_id)
            yield event.plain_result(
                self._format_rcon_server_list(
                    owner_group_id,
                    bindings,
                    servers,
                )
            )
        except Exception as exc:
            logger.exception("执行 mcrunlist 命令时出错: %s", exc)
            yield event.plain_result("获取 RCON 服务器列表时发生错误")

    @staticmethod
    def _format_rcon_endpoint(host: str, port: int) -> str:
        if ":" in host:
            return f"[{host}]:{port}"
        return f"{host}:{port}"

    @classmethod
    def _format_rcon_server_list(
        cls,
        owner_group_id: str,
        bindings: tuple[Any, ...],
        servers: Dict[str, Dict[str, Any]],
    ) -> str:
        lines = [f"Q 群 {owner_group_id} 的 RCON 服务器："]
        for index, binding in enumerate(bindings):
            server_id = int(binding.server_id)
            server = servers.get(str(server_id))
            if server is None:
                server_label = f"[{server_id}]（当前服务器配置不存在）"
            else:
                server_label = f"[{server_id}]{server['name']}"

            if binding.host is not None:
                endpoint = cls._format_rcon_endpoint(binding.host, binding.port)
            elif server is None:
                endpoint = f"使用状态地址主机（端口 {binding.port}）"
            else:
                try:
                    endpoint = cls._format_rcon_endpoint(
                        rcon_host_from_server_address(server.get("host")),
                        binding.port,
                    )
                    endpoint += "（使用状态地址主机）"
                except RconConfigError:
                    endpoint = f"状态地址主机不可用（端口 {binding.port}）"

            line = f"{server_label}: {endpoint}"
            if len("\n".join([*lines, line])) > MAX_RCON_LIST_TEXT_LENGTH:
                remaining = len(bindings) - index
                lines.append(f"另有 {remaining} 台已配置服务器未显示")
                break
            lines.append(line)
        return "\n".join(lines)

    @staticmethod
    def _format_rcon_result(
        server_label: str,
        result: RconExecutionResult,
    ) -> str:
        if result.success:
            response = str(result.response or "")
            response = response.replace("\r\n", "\n").replace("\r", "\n")
            response = "".join(
                character
                for character in response
                if character == "\n"
                or unicodedata.category(character) != "Cc"
            ).strip()
            if not response:
                return f"{server_label}: 命令已发送，服务器未返回文本"
            omitted = max(0, len(response) - MAX_RCON_RESPONSE_TEXT_LENGTH)
            displayed = response[:MAX_RCON_RESPONSE_TEXT_LENGTH]
            if omitted:
                displayed += f"\n（响应过长，另有 {omitted} 个字符未显示）"
            return f"{server_label} 命令执行结果：\n{displayed}"

        if result.command_may_have_run:
            return (
                f"{server_label}: RCON 连接在命令发送后中断，结果不确定，"
                "命令可能已执行；插件没有自动重试"
            )
        if result.error_code is RconErrorCode.AUTHENTICATION:
            return f"{server_label}: RCON 认证失败，请检查密码"
        if result.error_code is RconErrorCode.TIMEOUT:
            return f"{server_label}: RCON 操作超时，命令未发送"
        if result.error_code is RconErrorCode.CONNECTION:
            return f"{server_label}: 无法连接 RCON 服务"
        if result.error_code is RconErrorCode.PROTOCOL:
            return f"{server_label}: RCON 协议或响应格式错误"
        return f"{server_label}: RCON 执行失败"

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mcup")
    async def mcup(
        self,
        event: AstrMessageEvent,
        identifier: str,
        new_name: Optional[str] = None,
        new_host: Optional[str] = None,
    ) -> MessageEventResult:
        try:
            main_group_id = self._child_main_group(event)
            if main_group_id is not None:
                yield event.plain_result(
                    self._child_readonly_message(main_group_id)
                )
                return

            if not new_name and not new_host:
                yield event.plain_result("请提供要更新的信息（新名称或新地址）")
                return
            try:
                normalized_name = (
                    self._normalize_server_name(new_name)
                    if new_name is not None
                    else None
                )
                normalized_host = (
                    parse_server_address(new_host).value
                    if new_host is not None
                    else None
                )
            except (ValueError, ServerAddressError) as exc:
                yield event.plain_result(str(exc))
                return

            updated = await self.database.update_server(
                await self._scope_id(event),
                str(identifier),
                normalized_name,
                normalized_host,
            )
            if updated:
                yield event.plain_result(
                    f"成功更新服务器信息: {updated['name']} (ID: {updated['id']})"
                )
            else:
                yield event.plain_result(
                    f"无法更新 {identifier}，请检查是否存在或名称是否冲突"
                )
        except Exception as exc:
            logger.exception("执行 mcup 命令时出错: %s", exc)
            yield event.plain_result("更新服务器信息时发生错误")

    @filter.command("mclist")
    async def mclist(self, event: AstrMessageEvent) -> MessageEventResult:
        try:
            access = await self._scope_access(event)
            servers = await self.database.get_all_servers(access.data_scope_id)
            if not servers:
                if access.is_child:
                    yield event.plain_result(self._empty_scope_message(access))
                else:
                    yield event.plain_result("没有保存的服务器")
                return
            lines = ["当前保存的服务器列表:"]
            lines.extend(
                f"ID: {server_id}, 名称: {server['name']}, 地址: {server['host']}"
                for server_id, server in list(servers.items())[:MAX_STATUS_SERVERS]
            )
            if len(servers) > MAX_STATUS_SERVERS:
                lines.append(
                    f"另有 {len(servers) - MAX_STATUS_SERVERS} 个服务器未显示"
                )
            yield event.plain_result("\n".join(lines))
        except Exception as exc:
            logger.exception("执行 mclist 命令时出错: %s", exc)
            yield event.plain_result("获取服务器列表时发生错误")

    @filter.command("mcids")
    async def mcids(self, event: AstrMessageEvent) -> MessageEventResult:
        """列出当前会话（或主群）全部服务器 ID，包含已删除归档服务器。"""
        try:
            access = await self._scope_access(event)
            servers = await self.database.get_all_servers(
                access.data_scope_id,
                include_deleted=True,
            )
            if not servers:
                if access.is_child:
                    yield event.plain_result(self._empty_scope_message(access))
                else:
                    yield event.plain_result("没有保存的服务器")
                return
            yield event.plain_result(self._format_all_server_ids(servers))
        except Exception as exc:
            logger.exception("执行 mcids 命令时出错: %s", exc)
            yield event.plain_result("获取全部服务器 ID 时发生错误")

    @staticmethod
    def _format_all_server_ids(servers: Dict[str, Dict[str, Any]]) -> str:
        items = list(servers.values())
        active_count = sum(1 for item in items if item.get("deleted_time") is None)
        deleted_count = len(items) - active_count
        lines = [
            f"全部服务器 ID（共 {len(items)} 台，在用 {active_count} 台，已删除 {deleted_count} 台）："
        ]
        for index, server in enumerate(items):
            deleted_time = server.get("deleted_time")
            if deleted_time is not None:
                deleted_text = datetime.fromtimestamp(
                    int(deleted_time),
                    SHANGHAI_TZ,
                ).strftime("%Y-%m-%d %H:%M")
                line = f"[{server['id']}]{server['name']} - 已删除（{deleted_text}）"
            else:
                line = f"[{server['id']}]{server['name']} - 在用"
            if len("\n".join([*lines, line])) > MAX_SERVER_IDS_TEXT_LENGTH:
                remaining = len(items) - index
                lines.append(f"另有 {remaining} 台服务器未显示")
                break
            lines.append(line)
        return "\n".join(lines)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("mccleanup")
    async def mccleanup(self, event: AstrMessageEvent) -> MessageEventResult:
        try:
            main_group_id = self._child_main_group(event)
            if main_group_id is not None:
                yield event.plain_result(
                    self._child_readonly_message(main_group_id)
                )
                return

            scope_id = await self._scope_id(event)
            deleted = await self.database.cleanup_stale_servers(scope_id)
            if deleted:
                for server in deleted:
                    self._clear_notification_baseline(scope_id, int(server["id"]))
                yield event.plain_result(self._format_cleanup_message(deleted))
            else:
                yield event.plain_result("没有需要清理的服务器")
        except Exception as exc:
            logger.exception("自动清理时发生错误: %s", exc)
            yield event.plain_result("自动清理时发生错误")

    @staticmethod
    def _format_cleanup_message(servers: list[dict[str, Any]]) -> str:
        lines = [
            "自动清理完成，以下服务器因 10 天未查询成功已移出列表（历史数据已保留，可按 ID 查询或用 /mcpurge 彻底删除）:"
        ]
        for server in servers:
            timestamp = server.get("last_success_time")
            if timestamp:
                last_success = datetime.fromtimestamp(
                    int(timestamp),
                    SHANGHAI_TZ,
                ).strftime("%Y-%m-%d %H:%M:%S")
            else:
                last_success = "无记录"
            lines.append(
                f"- {server['name']} (ID: {server['id']}) - 地址: {server['host']} - 最后成功: {last_success}"
            )
        return "\n".join(lines)

    @filter.command("mcdata")
    async def mcdata(
        self,
        event: AstrMessageEvent,
        identifier: Optional[str] = None,
        time_range: Optional[str] = None,
    ) -> Optional[MessageEventResult]:
        """输出全部或指定服务器在固定时间窗口内的在线人数趋势图。"""
        try:
            access = await self._scope_access(event)
            scope_id = access.data_scope_id
            all_servers = await self.database.get_all_servers(
                scope_id,
                include_deleted=True,
            )
            if not all_servers:
                yield event.plain_result(self._empty_scope_message(access))
                return

            active_servers = {
                server_id: server
                for server_id, server in all_servers.items()
                if server.get("deleted_time") is None
            }

            try:
                request = parse_mcdata_arguments(identifier, time_range, all_servers)
            except RangeParseError as exc:
                yield event.plain_result(str(exc))
                return

            now = int(time.time())
            query_interval = calculate_query_interval(request.duration.seconds)

            selected_servers: list[dict[str, Any]]
            if request.identifier:
                normalized_id = (
                    str(int(request.identifier))
                    if request.identifier.isdigit()
                    else None
                )
                if normalized_id is not None and normalized_id in all_servers:
                    selected_servers = [all_servers[normalized_id]]
                else:
                    matches = find_server_matches(active_servers, request.identifier)
                    if not matches:
                        yield event.plain_result(
                            f"没有找到服务器 {request.identifier}"
                        )
                        return
                    if len(matches) > 1:
                        yield event.plain_result(
                            format_ambiguous_server_match(
                                request.identifier,
                                matches,
                            )
                        )
                        return
                    selected_servers = [matches[0]]
            else:
                if not active_servers:
                    yield event.plain_result(
                        "当前没有在用服务器；如需查看已删除服务器的历史趋势，"
                        "请先用 /mcids 查看全部 ID，再执行 /mcdata <ID> <时间范围>。"
                    )
                    return
                selected_servers = list(active_servers.values())

            rendered_count = 0
            has_renderable_data = False
            limit_reached = False
            for server in selected_servers:
                if not request.identifier and rendered_count >= MAX_TREND_IMAGES:
                    limit_reached = True
                    break
                deleted_time = server.get("deleted_time")
                server_end_time = int(deleted_time) if deleted_time is not None else now
                server_start_time = server_end_time - request.duration.seconds
                chart_range_label = (
                    f"{request.duration.label}（截至删除）"
                    if deleted_time is not None
                    else request.duration.label
                )
                points = await self.database.get_trend_points(
                    scope_id,
                    server["id"],
                    server_start_time,
                    server_end_time,
                    interval_seconds=query_interval,
                )
                history: list[Any] = []
                for point in points:
                    resolution = max(
                        0,
                        int(getattr(point, "resolution_minutes", 0) or 0),
                    )
                    half_bucket = resolution * 30
                    if (
                        point.timestamp + half_bucket < server_start_time
                        or point.timestamp - half_bucket > server_end_time
                    ):
                        continue
                    if (
                        getattr(point, "avg_count", None) is not None
                        or getattr(point, "stats_complete", None) is not None
                    ):
                        history.append(point)
                    else:
                        history.append((point.timestamp, point.count, resolution))
                gaps = await self.database.get_trend_gaps(
                    scope_id,
                    server["id"],
                    server_start_time,
                    server_end_time,
                )
                gap_ranges = [
                    (gap.start_time, gap.end_time)
                    for gap in gaps
                ]
                if not history and not gap_ranges:
                    continue
                has_renderable_data = True
                try:
                    image_base64 = await asyncio.to_thread(
                        generate_trend_chart_image,
                        history,
                        f"[{server['id']}]{server['name']}",
                        start_time=server_start_time,
                        end_time=server_end_time,
                        range_label=chart_range_label,
                        interval_seconds=query_interval,
                        gap_ranges=gap_ranges,
                    )
                except Exception as exc:
                    logger.exception(
                        "生成单服趋势图失败: scope=%s, server_id=%s, error=%s",
                        scope_id,
                        server["id"],
                        exc,
                    )
                    if request.identifier:
                        yield event.plain_result("生成该服务器趋势图失败，请稍后再试。")
                        return
                    continue

                rendered_count += 1
                yield event.chain_result([Comp.Image.fromBase64(image_base64)])

            if rendered_count:
                if limit_reached:
                    yield event.plain_result(
                        f"全服趋势每次最多返回 {MAX_TREND_IMAGES} 张图片，"
                        "请使用 /mcdata <ID> <时间范围> 查询其他服务器。"
                    )
                return
            if has_renderable_data:
                yield event.plain_result("趋势图生成失败，请稍后再试。")
            elif request.identifier:
                yield event.plain_result("指定时段内暂无该服务器的趋势数据。")
            else:
                yield event.plain_result("指定时段内暂无服务器趋势数据。")
        except Exception as exc:
            logger.exception("生成趋势图失败: %s", exc)
            yield event.plain_result("生成趋势图失败，请稍后再试。")
