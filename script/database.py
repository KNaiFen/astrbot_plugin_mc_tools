from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
import weakref
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Iterable, Sequence

import aiosqlite


logger = logging.getLogger("astrbot")

DATABASE_FILENAME = "mcgetter.sqlite3"
SCHEMA_VERSION = 7
MAX_SERVERS_PER_SCOPE = 50
ONE_MINUTE = 1
FIVE_MINUTES = 5
TEN_MINUTES = 10
FIFTEEN_MINUTES = 15
THIRTY_MINUTES = 30
SIXTY_MINUTES = 60
DAY_SECONDS = 24 * 60 * 60
TWO_DAYS_SECONDS = 2 * DAY_SECONDS
WEEK_SECONDS = 7 * DAY_SECONDS
MONTH_SECONDS = 30 * DAY_SECONDS
SHANGHAI_OFFSET_SECONDS = 8 * 60 * 60
AUTO_CLEANUP_DAYS = 10

_BACKUP_MARKERS = (".invalid-", ".empty-", ".corrupt-")
_OPEN_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    dict[str, asyncio.Lock],
] = weakref.WeakKeyDictionary()

_TREND_POINTS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS trend_points (
        scope_id TEXT NOT NULL,
        server_id INTEGER NOT NULL,
        bucket_start INTEGER NOT NULL,
        bucket_minutes INTEGER NOT NULL
            CHECK (bucket_minutes IN (1, 5, 10, 15, 30, 60)),
        max_online INTEGER NOT NULL CHECK (max_online >= 0),
        min_online INTEGER NOT NULL
            CHECK (min_online >= 0 AND min_online <= max_online),
        sum_online REAL NOT NULL CHECK (sum_online >= 0),
        active_minutes REAL NOT NULL DEFAULT 0 CHECK (active_minutes >= 0),
        weight_minutes INTEGER NOT NULL DEFAULT 1 CHECK (weight_minutes > 0),
        sample_count INTEGER NOT NULL DEFAULT 1 CHECK (sample_count > 0),
        stats_complete INTEGER NOT NULL DEFAULT 1
            CHECK (stats_complete IN (0, 1)),
        PRIMARY KEY (scope_id, server_id, bucket_start, bucket_minutes),
        FOREIGN KEY (scope_id, server_id)
            REFERENCES servers(scope_id, server_id) ON DELETE CASCADE
    ) WITHOUT ROWID
"""

_TREND_GAPS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS trend_gaps (
        scope_id TEXT NOT NULL,
        server_id INTEGER NOT NULL,
        gap_start INTEGER NOT NULL CHECK (gap_start >= 0),
        gap_end INTEGER,
        last_failure_time INTEGER NOT NULL CHECK (last_failure_time >= gap_start),
        failure_count INTEGER NOT NULL DEFAULT 1 CHECK (failure_count > 0),
        CHECK (gap_end IS NULL OR gap_end >= last_failure_time),
        PRIMARY KEY (scope_id, server_id, gap_start),
        FOREIGN KEY (scope_id, server_id)
            REFERENCES servers(scope_id, server_id) ON DELETE CASCADE
    ) WITHOUT ROWID
"""

_SERVERS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS servers (
        scope_id TEXT NOT NULL,
        server_id INTEGER NOT NULL CHECK (server_id > 0),
        name TEXT NOT NULL,
        host TEXT NOT NULL,
        created_time INTEGER NOT NULL,
        last_success_time INTEGER,
        last_failed_time INTEGER,
        failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
        deleted_time INTEGER,
        PRIMARY KEY (scope_id, server_id),
        FOREIGN KEY (scope_id) REFERENCES scopes(scope_id) ON DELETE CASCADE
    ) WITHOUT ROWID
"""

_CORE_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE IF NOT EXISTS scopes (
        scope_id TEXT PRIMARY KEY,
        next_id INTEGER NOT NULL DEFAULT 1 CHECK (next_id >= 1),
        last_cleanup INTEGER
    ) WITHOUT ROWID
    """,
    _SERVERS_SCHEMA,
    _TREND_POINTS_SCHEMA,
    _TREND_GAPS_SCHEMA,
)

_SCHEMA_INDEX_STATEMENTS = (
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_servers_active_scope_name
    ON servers(scope_id, name)
    WHERE deleted_time IS NULL
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_servers_active_scope_host
    ON servers(scope_id, host)
    WHERE deleted_time IS NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_trend_rollup
    ON trend_points(bucket_minutes, bucket_start, scope_id, server_id)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_trend_gaps_open
    ON trend_gaps(scope_id, server_id)
    WHERE gap_end IS NULL
    """,
)


class LegacyMigrationError(RuntimeError):
    """旧 JSON 无法完整迁移时抛出。"""


class AmbiguousPurgeTargetError(ValueError):
    """按名称彻底删除时命中多个已删除服务器。"""

    def __init__(
        self,
        identifier: str,
        matches: Sequence[dict[str, Any]],
    ) -> None:
        self.identifier = str(identifier)
        self.matches = list(matches)
        super().__init__(
            f"找到多个名为 {self.identifier} 的已删除服务器，请改用 ID 彻底删除"
        )


@dataclass(frozen=True)
class TrendPoint:
    timestamp: int
    count: int
    resolution_minutes: int
    sample_count: int
    min_count: int | None = None
    avg_count: float | None = None
    active_minutes: float | None = None
    weight_minutes: int | None = None
    stats_complete: bool = True


@dataclass(frozen=True)
class TrendGap:
    start_time: int
    end_time: int | None
    failure_count: int


def bucket_start(timestamp: int, minutes: int) -> int:
    seconds = minutes * 60
    return int(timestamp // seconds * seconds)


def resolution_for_timestamp(timestamp: int, now: int) -> int:
    age = max(0, now - timestamp)
    if age < TWO_DAYS_SECONDS:
        return ONE_MINUTE
    if age < WEEK_SECONDS:
        return FIVE_MINUTES
    if age < MONTH_SECONDS:
        return FIFTEEN_MINUTES
    return SIXTY_MINUTES


def _server_to_dict(row: aiosqlite.Row) -> dict[str, Any]:
    deleted_time = row["deleted_time"] if "deleted_time" in row.keys() else None
    return {
        "id": int(row["server_id"]),
        "name": row["name"],
        "host": row["host"],
        "created_time": int(row["created_time"]),
        "last_success_time": row["last_success_time"],
        "last_failed_time": row["last_failed_time"],
        "failed_count": int(row["failed_count"]),
        "deleted_time": int(deleted_time) if deleted_time is not None else None,
    }


def _is_primary_json(path: Path) -> bool:
    if not path.name.endswith(".json") or path.name.endswith(".tmp"):
        return False
    return not any(marker in path.name for marker in _BACKUP_MARKERS)


def _open_lock(path: Path) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _OPEN_LOCKS.setdefault(loop, {})
    return locks.setdefault(str(path.resolve()), asyncio.Lock())


def _legacy_integer(
    value: Any,
    *,
    field: str,
    minimum: int | None = None,
    allow_none: bool = False,
) -> int | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool):
        raise LegacyMigrationError(f"{field} 必须是整数")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        result = int(value)
    else:
        raise LegacyMigrationError(f"{field} 必须是整数")
    if minimum is not None and result < minimum:
        raise LegacyMigrationError(f"{field} 不能小于 {minimum}")
    return result


def _normalize_legacy_data(
    raw: dict[str, Any],
    *,
    scope_id: str,
    now: int,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise LegacyMigrationError(f"{scope_id}.json 顶层不是 JSON 对象")

    version = raw.get("version")
    if version is not None:
        match = re.fullmatch(r"2\.(\d+)(?:\.\d+)?", str(version).strip())
        if match is None or int(match.group(1)) > 3:
            raise LegacyMigrationError(
                f"{scope_id}.json 使用不支持的数据版本 {version!r}"
            )

    structured_format = "servers" in raw
    if structured_format:
        if not isinstance(raw.get("servers"), dict):
            raise LegacyMigrationError(f"{scope_id}.json.servers 必须是对象")
        if "trends" in raw and not isinstance(raw.get("trends"), dict):
            raise LegacyMigrationError(f"{scope_id}.json.trends 必须是对象")
        if "trend" in raw and not isinstance(raw.get("trend"), dict):
            raise LegacyMigrationError(f"{scope_id}.json.trend 必须是对象")
        source_servers = raw["servers"]
        source_trends = raw.get("trends", {})
        old_trend = raw.get("trend")
        next_id = _legacy_integer(
            raw.get("next_id", 1),
            field=f"{scope_id}.json.next_id",
            minimum=1,
        )
        last_cleanup = _legacy_integer(
            raw.get("last_cleanup"),
            field=f"{scope_id}.json.last_cleanup",
            minimum=0,
            allow_none=True,
        )
    elif any(
        isinstance(value, dict) and "host" in value
        for value in raw.values()
    ):
        source_servers = raw
        source_trends = {}
        old_trend = None
        next_id = 1
        last_cleanup = None
    elif not raw:
        source_servers = {}
        source_trends = {}
        old_trend = None
        next_id = 1
        last_cleanup = None
    else:
        raise LegacyMigrationError(f"{scope_id}.json 格式无法识别")

    servers: dict[int, dict[str, Any]] = {}
    used_ids: set[int] = set()
    used_names: set[str] = set()
    used_hosts: set[str] = set()
    generated_id = 1

    for key, value in source_servers.items():
        field = f"{scope_id}.json.servers[{key!r}]"
        if not isinstance(value, dict):
            raise LegacyMigrationError(f"{field} 必须是对象")
        if "host" not in value:
            raise LegacyMigrationError(f"{field}.host 缺失")

        if structured_format:
            parsed_id = _legacy_integer(
                value.get("id", key),
                field=f"{field}.id",
                minimum=1,
            )
            assert parsed_id is not None
            server_id = parsed_id
            if server_id in used_ids:
                raise LegacyMigrationError(f"{field}.id 与其他服务器重复")
        else:
            while generated_id in used_ids:
                generated_id += 1
            server_id = generated_id
            generated_id += 1

        name = value.get("name", key)
        if not isinstance(name, str) or not name.strip():
            raise LegacyMigrationError(f"{field}.name 必须是非空字符串")
        name = name.strip()
        if name in used_names:
            raise LegacyMigrationError(f"{field}.name 与其他服务器重复")
        host = value["host"]
        if not isinstance(host, str) or not host.strip():
            raise LegacyMigrationError(f"{field}.host 必须是非空字符串")
        host = host.strip()
        if host in used_hosts:
            raise LegacyMigrationError(f"{field}.host 与其他服务器重复")

        used_ids.add(server_id)
        used_names.add(name)
        used_hosts.add(host)
        created_time = _legacy_integer(
            value.get("created_time", now),
            field=f"{field}.created_time",
            minimum=0,
        )
        assert created_time is not None
        last_success_time = _legacy_integer(
            value.get("last_success_time", created_time),
            field=f"{field}.last_success_time",
            minimum=0,
            allow_none=True,
        )
        last_failed_time = _legacy_integer(
            value.get("last_failed_time"),
            field=f"{field}.last_failed_time",
            minimum=0,
            allow_none=True,
        )
        failed_count = _legacy_integer(
            value.get("failed_count", 0),
            field=f"{field}.failed_count",
            minimum=0,
        )
        assert failed_count is not None
        servers[server_id] = {
            "id": server_id,
            "name": name,
            "host": host,
            "created_time": created_time,
            "last_success_time": last_success_time,
            "last_failed_time": last_failed_time,
            "failed_count": failed_count,
        }

    assert next_id is not None
    max_server_id = max(used_ids, default=0)
    next_id = max(next_id, max_server_id + 1)

    trends: dict[int, list[tuple[str, Any]]] = {}

    def collect_history(server_key: Any, value: Any, *, field: str) -> None:
        server_id = _legacy_integer(
            server_key,
            field=f"{field}.server_id",
            minimum=1,
        )
        assert server_id is not None
        if server_id not in servers:
            raise LegacyMigrationError(f"{field} 指向不存在的服务器 {server_id}")
        if not isinstance(value, dict):
            raise LegacyMigrationError(f"{field} 必须是对象")
        history = value.get("history", [])
        if not isinstance(history, list):
            raise LegacyMigrationError(f"{field}.history 必须是数组")
        trends.setdefault(server_id, []).extend(
            (f"{field}.history[{index}]", point)
            for index, point in enumerate(history)
        )

    for key, value in source_trends.items():
        collect_history(key, value, field=f"{scope_id}.json.trends[{key!r}]")

    if old_trend:
        if old_trend.get("server_id") is None:
            raise LegacyMigrationError(f"{scope_id}.json.trend.server_id 缺失")
        collect_history(
            old_trend["server_id"],
            old_trend,
            field=f"{scope_id}.json.trend",
        )

    normalized_trends: dict[int, list[dict[str, int]]] = {}
    for server_id, history in trends.items():
        points: list[dict[str, int]] = []
        for field, point in history:
            if not isinstance(point, dict):
                raise LegacyMigrationError(f"{field} 必须是对象")
            timestamp = _legacy_integer(
                point.get("ts"),
                field=f"{field}.ts",
                minimum=1,
            )
            count = _legacy_integer(
                point.get("count"),
                field=f"{field}.count",
                minimum=0,
            )
            assert timestamp is not None and count is not None
            points.append({"ts": timestamp, "count": count})
        normalized_trends[server_id] = points

    return {
        "scope_id": scope_id,
        "next_id": next_id,
        "last_cleanup": last_cleanup,
        "servers": servers,
        "trends": normalized_trends,
    }


def _read_legacy_json_files(data_dir: Path, now: int) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for path in sorted(data_dir.glob("*.json")):
        if not _is_primary_json(path):
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            normalized.append(
                _normalize_legacy_data(raw, scope_id=path.name[:-5], now=now)
            )
        except (
            OSError,
            json.JSONDecodeError,
            LegacyMigrationError,
            TypeError,
            ValueError,
        ) as exc:
            raise LegacyMigrationError(f"旧数据导入失败: {path.name}: {exc}") from exc
    return normalized


class McDatabase:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._connection: aiosqlite.Connection | None = None
        self._operation_lock = asyncio.Lock()

    @classmethod
    async def open_or_migrate(
        cls,
        data_dir: Path,
        *,
        now: int | None = None,
    ) -> McDatabase:
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        database_path = data_dir / DATABASE_FILENAME
        async with _open_lock(database_path):
            if database_path.exists():
                database = cls(database_path)
                await database.initialize()
                return database

            migration_time = int(now if now is not None else time.time())
            legacy_data = await asyncio.to_thread(
                _read_legacy_json_files,
                data_dir,
                migration_time,
            )
            stale_path = database_path.with_suffix(database_path.suffix + ".importing")
            await asyncio.to_thread(stale_path.unlink, missing_ok=True)
            temporary_path = database_path.with_name(
                f"{database_path.name}.importing-{uuid.uuid4().hex}"
            )

            temporary_database = cls(temporary_path)
            try:
                await temporary_database.initialize(use_wal=False)
                await temporary_database.import_legacy_data(
                    legacy_data,
                    now=migration_time,
                )
                await temporary_database.close()
                try:
                    await asyncio.to_thread(os.link, temporary_path, database_path)
                except FileExistsError:
                    logger.info("检测到其他任务已完成首次迁移，使用现有正式数据库")
                finally:
                    await asyncio.to_thread(temporary_path.unlink, missing_ok=True)
            except BaseException:
                try:
                    await asyncio.shield(temporary_database.close())
                except BaseException as cleanup_error:
                    logger.warning("关闭迁移临时数据库失败: %s", cleanup_error)
                try:
                    await asyncio.shield(
                        asyncio.to_thread(temporary_path.unlink, missing_ok=True)
                    )
                except BaseException as cleanup_error:
                    logger.warning("删除迁移临时数据库失败: %s", cleanup_error)
                raise

            database = cls(database_path)
            await database.initialize()
            return database

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("数据库尚未初始化")
        return self._connection

    async def initialize(self, *, use_wal: bool = True) -> None:
        if self._connection is not None:
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection: aiosqlite.Connection | None = None
        try:
            connection = await aiosqlite.connect(self.path)
            connection.row_factory = aiosqlite.Row
            self._connection = connection

            await connection.execute("PRAGMA foreign_keys = ON")
            await connection.execute("PRAGMA busy_timeout = 5000")
            await connection.execute(
                f"PRAGMA journal_mode = {'WAL' if use_wal else 'DELETE'}"
            )
            await connection.execute("PRAGMA synchronous = NORMAL")

            current_version = int(
                (await (await connection.execute("PRAGMA user_version")).fetchone())[0]
            )
            if current_version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库版本 {current_version} 高于插件支持版本 {SCHEMA_VERSION}"
                )

            rebuilding_servers = 0 < current_version < 7
            if rebuilding_servers:
                # SQLite 重建被外键引用的表前必须在事务外关闭 foreign_keys，避免 DROP 触发级联删除趋势数据
                await connection.execute("PRAGMA foreign_keys = OFF")

            await connection.execute("BEGIN IMMEDIATE")
            try:
                for statement in _CORE_SCHEMA_STATEMENTS:
                    await connection.execute(statement)
                await connection.execute("DROP INDEX IF EXISTS idx_servers_host")
                await connection.execute("DROP INDEX IF EXISTS idx_trend_time")
                if current_version < 3:
                    cursor = await connection.execute(
                        """
                        SELECT scope_id, host, COUNT(*) AS duplicate_count
                        FROM servers
                        GROUP BY scope_id, host
                        HAVING COUNT(*) > 1
                        LIMIT 1
                        """
                    )
                    duplicate = await cursor.fetchone()
                    if duplicate is not None:
                        raise RuntimeError(
                            "数据库存在同 scope 重复地址，无法升级 schema v3: "
                            f"scope={duplicate['scope_id']!r}, host={duplicate['host']!r}, "
                            f"count={duplicate['duplicate_count']}"
                        )
                    await connection.execute(
                        "DROP INDEX IF EXISTS idx_servers_scope_host"
                    )
                if current_version < 6:
                    cursor = await connection.execute(
                        "PRAGMA table_info('trend_points')"
                    )
                    table_info = await cursor.fetchall()
                    column_names = {row["name"] for row in table_info}
                    primary_key = [
                        row["name"]
                        for row in sorted(
                            (row for row in table_info if int(row["pk"]) > 0),
                            key=lambda row: int(row["pk"]),
                        )
                    ]
                    required_v6_columns = {
                        "min_online",
                        "sum_online",
                        "active_minutes",
                        "weight_minutes",
                        "stats_complete",
                    }
                    needs_rebuild = (
                        primary_key
                        != [
                            "scope_id",
                            "server_id",
                            "bucket_start",
                            "bucket_minutes",
                        ]
                        or not required_v6_columns.issubset(column_names)
                    )
                    if needs_rebuild:
                        await connection.execute(
                            "DROP INDEX IF EXISTS idx_trend_rollup"
                        )
                        await connection.execute(
                            "ALTER TABLE trend_points RENAME TO trend_points_legacy"
                        )
                        await connection.execute(_TREND_POINTS_SCHEMA)
                        await connection.execute(
                            """
                            INSERT INTO trend_points(
                                scope_id, server_id, bucket_start, bucket_minutes,
                                max_online, min_online, sum_online, active_minutes,
                                weight_minutes, sample_count, stats_complete
                            )
                            SELECT
                                scope_id,
                                server_id,
                                bucket_start,
                                bucket_minutes,
                                max_online,
                                max_online,
                                CAST(
                                    max_online * MAX(1, MIN(bucket_minutes, sample_count))
                                    AS REAL
                                ),
                                CAST(
                                    CASE
                                        WHEN max_online > 0
                                            THEN MAX(1, MIN(bucket_minutes, sample_count))
                                        ELSE 0
                                    END AS REAL
                                ),
                                MAX(1, MIN(bucket_minutes, sample_count)),
                                sample_count,
                                CASE
                                    WHEN bucket_minutes = 1 AND sample_count = 1 THEN 1
                                    ELSE 0
                                END
                            FROM trend_points_legacy
                            """
                        )
                        await connection.execute("DROP TABLE trend_points_legacy")
                if current_version < 7:
                    await connection.execute(
                        "DROP INDEX IF EXISTS idx_servers_scope_host"
                    )
                    cursor = await connection.execute(
                        "PRAGMA table_info('servers')"
                    )
                    server_columns = {row["name"] for row in await cursor.fetchall()}
                    cursor = await connection.execute(
                        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'servers'"
                    )
                    ddl_row = await cursor.fetchone()
                    table_sql = str(ddl_row["sql"] or "") if ddl_row is not None else ""
                    needs_servers_rebuild = (
                        "deleted_time" not in server_columns
                        or "UNIQUE" in table_sql.upper()
                    )
                    if needs_servers_rebuild:
                        await connection.execute(
                            "DROP INDEX IF EXISTS idx_servers_active_scope_name"
                        )
                        await connection.execute(
                            "DROP INDEX IF EXISTS idx_servers_active_scope_host"
                        )
                        await connection.execute(
                            """
                            CREATE TABLE servers_v7 (
                                scope_id TEXT NOT NULL,
                                server_id INTEGER NOT NULL CHECK (server_id > 0),
                                name TEXT NOT NULL,
                                host TEXT NOT NULL,
                                created_time INTEGER NOT NULL,
                                last_success_time INTEGER,
                                last_failed_time INTEGER,
                                failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
                                deleted_time INTEGER,
                                PRIMARY KEY (scope_id, server_id),
                                FOREIGN KEY (scope_id) REFERENCES scopes(scope_id) ON DELETE CASCADE
                            ) WITHOUT ROWID
                            """
                        )
                        deleted_expr = (
                            "deleted_time"
                            if "deleted_time" in server_columns
                            else "NULL"
                        )
                        await connection.execute(
                            f"""
                            INSERT INTO servers_v7(
                                scope_id, server_id, name, host, created_time,
                                last_success_time, last_failed_time, failed_count,
                                deleted_time
                            )
                            SELECT
                                scope_id, server_id, name, host, created_time,
                                last_success_time, last_failed_time, failed_count,
                                {deleted_expr}
                            FROM servers
                            """
                        )
                        await connection.execute("DROP TABLE servers")
                        await connection.execute(
                            "ALTER TABLE servers_v7 RENAME TO servers"
                        )
                for statement in _SCHEMA_INDEX_STATEMENTS:
                    await connection.execute(statement)
                if rebuilding_servers:
                    cursor = await connection.execute("PRAGMA foreign_key_check")
                    violations = await cursor.fetchall()
                    if violations:
                        raise RuntimeError(
                            f"schema v7 升级外键校验失败: {len(violations)} 条违例"
                        )
                await connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                await connection.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
                await connection.commit()
            except BaseException:
                await asyncio.shield(connection.rollback())
                raise
            finally:
                if rebuilding_servers:
                    await connection.execute("PRAGMA foreign_keys = ON")
        except BaseException:
            self._connection = None
            if connection is not None:
                await connection.close()
            raise

    async def close(self) -> None:
        async with self._operation_lock:
            if self._connection is None:
                return
            connection = self._connection
            self._connection = None
            await connection.close()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        async with self._operation_lock:
            connection = self.connection
            await connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                await connection.commit()
            except BaseException:
                try:
                    await asyncio.shield(connection.rollback())
                except BaseException as rollback_error:
                    logger.error("SQLite 事务回滚失败: %s", rollback_error)
                raise

    async def import_legacy_data(
        self,
        scopes: Sequence[dict[str, Any]],
        *,
        now: int,
    ) -> None:
        async with self._transaction() as connection:
            for scope in scopes:
                scope_id = str(scope["scope_id"])
                await connection.execute(
                    """
                    INSERT INTO scopes(scope_id, next_id, last_cleanup)
                    VALUES(?, ?, ?)
                    ON CONFLICT(scope_id) DO UPDATE SET
                        next_id = MAX(scopes.next_id, excluded.next_id),
                        last_cleanup = excluded.last_cleanup
                    """,
                    (scope_id, int(scope["next_id"]), scope.get("last_cleanup")),
                )

                for server_id, server in scope["servers"].items():
                    await connection.execute(
                        """
                        INSERT INTO servers(
                            scope_id, server_id, name, host, created_time,
                            last_success_time, last_failed_time, failed_count
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(scope_id, server_id) DO UPDATE SET
                            name = excluded.name,
                            host = excluded.host,
                            created_time = excluded.created_time,
                            last_success_time = excluded.last_success_time,
                            last_failed_time = excluded.last_failed_time,
                            failed_count = excluded.failed_count
                        """,
                        (
                            scope_id,
                            int(server_id),
                            server["name"],
                            server["host"],
                            int(server["created_time"]),
                            server.get("last_success_time"),
                            server.get("last_failed_time"),
                            int(server.get("failed_count", 0)),
                        ),
                    )

                for server_id, history in scope["trends"].items():
                    minute_slots: dict[int, list[int]] = {}
                    for point in history:
                        minute_start = bucket_start(int(point["ts"]), ONE_MINUTE)
                        minute_slots.setdefault(minute_start, []).append(
                            max(0, int(point["count"]))
                        )

                    aggregated_buckets: dict[tuple[int, int], list[Any]] = {}
                    for minute_start, counts in sorted(minute_slots.items()):
                        resolution = resolution_for_timestamp(minute_start, now)
                        target_start = bucket_start(minute_start, resolution)
                        minute_max = max(counts)
                        minute_min = min(counts)
                        minute_samples = len(counts)
                        minute_avg = sum(counts) / minute_samples
                        minute_active = (
                            sum(1 for value in counts if value > 0) / minute_samples
                        )
                        bucket_key = (target_start, resolution)
                        existing = aggregated_buckets.get(bucket_key)
                        if existing is None:
                            aggregated_buckets[bucket_key] = [
                                minute_max,
                                minute_min,
                                minute_avg,
                                minute_active,
                                1,
                                minute_samples,
                            ]
                        else:
                            existing[0] = max(existing[0], minute_max)
                            existing[1] = min(existing[1], minute_min)
                            existing[2] += minute_avg
                            existing[3] += minute_active
                            existing[4] += 1
                            existing[5] += minute_samples

                    for (target_start, resolution), stats in sorted(
                        aggregated_buckets.items()
                    ):
                        await self._upsert_bucket(
                            connection,
                            scope_id=scope_id,
                            server_id=int(server_id),
                            bucket_start_ts=target_start,
                            resolution_minutes=resolution,
                            max_online=stats[0],
                            min_online=stats[1],
                            sum_online=stats[2],
                            active_minutes=stats[3],
                            weight_minutes=stats[4],
                            sample_count=stats[5],
                            stats_complete=1,
                        )

            await connection.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('legacy_imported_at', ?)",
                (str(now),),
            )

    async def _ensure_scope(
        self,
        connection: aiosqlite.Connection,
        scope_id: str,
    ) -> None:
        await connection.execute(
            "INSERT OR IGNORE INTO scopes(scope_id, next_id) VALUES(?, 1)",
            (scope_id,),
        )

    async def migrate_legacy_scope(
        self,
        legacy_scope_id: str,
        scope_id: str,
    ) -> bool:
        """首次访问群聊时，把旧纯群号 scope 原子迁移为统一会话键。"""
        legacy_scope_id = str(legacy_scope_id)
        scope_id = str(scope_id)
        if not legacy_scope_id or legacy_scope_id == scope_id:
            return False

        async with self._transaction() as connection:
            cursor = await connection.execute(
                "SELECT next_id, last_cleanup FROM scopes WHERE scope_id = ?",
                (legacy_scope_id,),
            )
            legacy_scope = await cursor.fetchone()
            if legacy_scope is None:
                return False

            cursor = await connection.execute(
                "SELECT 1 FROM scopes WHERE scope_id = ?",
                (scope_id,),
            )
            if await cursor.fetchone() is not None:
                logger.warning(
                    "目标 scope 已存在，保留未迁移的旧 scope: %s -> %s",
                    legacy_scope_id,
                    scope_id,
                )
                return False

            await connection.execute(
                "INSERT INTO scopes(scope_id, next_id, last_cleanup) VALUES(?, ?, ?)",
                (
                    scope_id,
                    int(legacy_scope["next_id"]),
                    legacy_scope["last_cleanup"],
                ),
            )
            await connection.execute(
                """
                INSERT INTO servers(
                    scope_id, server_id, name, host, created_time,
                    last_success_time, last_failed_time, failed_count,
                    deleted_time
                )
                SELECT ?, server_id, name, host, created_time,
                       last_success_time, last_failed_time, failed_count,
                       deleted_time
                FROM servers
                WHERE scope_id = ?
                """,
                (scope_id, legacy_scope_id),
            )
            await connection.execute(
                """
                INSERT INTO trend_points(
                    scope_id, server_id, bucket_start, bucket_minutes,
                    max_online, min_online, sum_online, active_minutes,
                    weight_minutes, sample_count, stats_complete
                )
                SELECT ?, server_id, bucket_start, bucket_minutes,
                       max_online, min_online, sum_online, active_minutes,
                       weight_minutes, sample_count, stats_complete
                FROM trend_points
                WHERE scope_id = ?
                """,
                (scope_id, legacy_scope_id),
            )
            await connection.execute(
                """
                INSERT INTO trend_gaps(
                    scope_id, server_id, gap_start, gap_end,
                    last_failure_time, failure_count
                )
                SELECT ?, server_id, gap_start, gap_end,
                       last_failure_time, failure_count
                FROM trend_gaps
                WHERE scope_id = ?
                """,
                (scope_id, legacy_scope_id),
            )
            await connection.execute(
                "DELETE FROM scopes WHERE scope_id = ?",
                (legacy_scope_id,),
            )
            await connection.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                (f"scope_migration:{legacy_scope_id}", scope_id),
            )
        return True

    async def get_all_servers(
        self,
        scope_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, dict[str, Any]]:
        query = (
            "SELECT * FROM servers WHERE scope_id = ? ORDER BY server_id"
            if include_deleted
            else (
                "SELECT * FROM servers "
                "WHERE scope_id = ? AND deleted_time IS NULL "
                "ORDER BY server_id"
            )
        )
        async with self._operation_lock:
            cursor = await self.connection.execute(query, (scope_id,))
            rows = await cursor.fetchall()
        return {str(row["server_id"]): _server_to_dict(row) for row in rows}

    async def get_all_server_targets(self) -> list[dict[str, Any]]:
        async with self._operation_lock:
            cursor = await self.connection.execute(
                """
                SELECT * FROM servers
                WHERE deleted_time IS NULL
                ORDER BY scope_id, server_id
                """
            )
            rows = await cursor.fetchall()
        return [
            {"scope_id": row["scope_id"], **_server_to_dict(row)}
            for row in rows
        ]

    async def get_server_count(self, scope_id: str) -> int:
        async with self._operation_lock:
            cursor = await self.connection.execute(
                """
                SELECT COUNT(*) AS count
                FROM servers
                WHERE scope_id = ? AND deleted_time IS NULL
                """,
                (scope_id,),
            )
            row = await cursor.fetchone()
        return int(row["count"])

    @staticmethod
    async def _get_server_row(
        connection: aiosqlite.Connection,
        scope_id: str,
        identifier: str,
        *,
        include_deleted: bool = False,
    ) -> aiosqlite.Row | None:
        identifier = str(identifier)
        deleted_filter = "" if include_deleted else " AND deleted_time IS NULL"
        if identifier.isdigit():
            cursor = await connection.execute(
                f"SELECT * FROM servers WHERE scope_id = ? AND server_id = ?{deleted_filter}",
                (scope_id, int(identifier)),
            )
            row = await cursor.fetchone()
            if row is not None:
                return row

        cursor = await connection.execute(
            "SELECT * FROM servers WHERE scope_id = ? AND name = ? AND deleted_time IS NULL",
            (scope_id, identifier),
        )
        row = await cursor.fetchone()
        if row is not None or not include_deleted:
            return row

        cursor = await connection.execute(
            """
            SELECT * FROM servers
            WHERE scope_id = ? AND name = ? AND deleted_time IS NOT NULL
            ORDER BY server_id DESC
            LIMIT 1
            """,
            (scope_id, identifier),
        )
        return await cursor.fetchone()

    async def get_server(
        self,
        scope_id: str,
        identifier: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        async with self._operation_lock:
            row = await self._get_server_row(
                self.connection,
                scope_id,
                str(identifier),
                include_deleted=include_deleted,
            )
        return _server_to_dict(row) if row is not None else None

    async def find_server_by_host(
        self,
        scope_id: str,
        host: str,
    ) -> dict[str, Any] | None:
        async with self._operation_lock:
            cursor = await self.connection.execute(
                """
                SELECT * FROM servers
                WHERE scope_id = ? AND host = ? AND deleted_time IS NULL
                LIMIT 1
                """,
                (scope_id, host),
            )
            row = await cursor.fetchone()
        return _server_to_dict(row) if row is not None else None

    async def add_server(self, scope_id: str, name: str, host: str) -> dict[str, Any] | None:
        now = int(time.time())
        created: dict[str, Any] | None = None
        try:
            async with self._transaction() as connection:
                await self._ensure_scope(connection, scope_id)
                cursor = await connection.execute(
                    """
                    SELECT COUNT(*) AS count
                    FROM servers
                    WHERE scope_id = ? AND deleted_time IS NULL
                    """,
                    (scope_id,),
                )
                if int((await cursor.fetchone())["count"]) >= MAX_SERVERS_PER_SCOPE:
                    return None
                cursor = await connection.execute(
                    "SELECT next_id FROM scopes WHERE scope_id = ?",
                    (scope_id,),
                )
                row = await cursor.fetchone()
                server_id = int(row["next_id"])
                await connection.execute(
                    """
                    INSERT INTO servers(
                        scope_id, server_id, name, host, created_time,
                        last_success_time, failed_count, deleted_time
                    ) VALUES(?, ?, ?, ?, ?, ?, 0, NULL)
                    """,
                    (scope_id, server_id, name, host, now, now),
                )
                await connection.execute(
                    "UPDATE scopes SET next_id = ? WHERE scope_id = ?",
                    (server_id + 1, scope_id),
                )
                row = await self._get_server_row(connection, scope_id, str(server_id))
                if row is None:
                    raise RuntimeError("新增服务器后无法读取记录")
                created = _server_to_dict(row)
        except aiosqlite.IntegrityError:
            return None
        return created

    async def delete_server(
        self,
        scope_id: str,
        identifier: str,
        *,
        now: int | None = None,
    ) -> dict[str, Any] | None:
        """软删除（归档）服务器：停止采样与默认展示，保留 ID 与历史趋势/故障记录。"""
        deleted_at = int(now if now is not None else time.time())
        async with self._transaction() as connection:
            row = await self._get_server_row(connection, scope_id, identifier)
            if row is None:
                return None
            server_id = int(row["server_id"])
            cursor = await connection.execute(
                """
                UPDATE servers
                SET deleted_time = ?
                WHERE scope_id = ? AND server_id = ? AND deleted_time IS NULL
                """,
                (deleted_at, scope_id, server_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("删除服务器时记录数量异常")
            await connection.execute(
                """
                UPDATE trend_gaps
                SET gap_end = MAX(?, last_failure_time)
                WHERE scope_id = ? AND server_id = ? AND gap_end IS NULL
                """,
                (deleted_at, scope_id, server_id),
            )
            updated_row = await self._get_server_row(
                connection,
                scope_id,
                str(server_id),
                include_deleted=True,
            )
            if updated_row is None:
                raise RuntimeError("软删除服务器后无法读取记录")
            return _server_to_dict(updated_row)

    async def purge_server(
        self,
        scope_id: str,
        identifier: str,
    ) -> dict[str, Any] | None:
        """彻底删除（真删除）服务器并级联清除其全部趋势与故障历史，不回收 ID。"""
        normalized = str(identifier).strip()
        if not normalized:
            return None
        async with self._transaction() as connection:
            row: aiosqlite.Row | None = None
            if normalized.isdigit():
                cursor = await connection.execute(
                    "SELECT * FROM servers WHERE scope_id = ? AND server_id = ?",
                    (scope_id, int(normalized)),
                )
                row = await cursor.fetchone()
            else:
                cursor = await connection.execute(
                    """
                    SELECT * FROM servers
                    WHERE scope_id = ? AND name = ? AND deleted_time IS NULL
                    """,
                    (scope_id, normalized),
                )
                row = await cursor.fetchone()
                if row is None:
                    cursor = await connection.execute(
                        """
                        SELECT * FROM servers
                        WHERE scope_id = ? AND name = ? AND deleted_time IS NOT NULL
                        ORDER BY server_id
                        """,
                        (scope_id, normalized),
                    )
                    archived_rows = await cursor.fetchall()
                    if len(archived_rows) > 1:
                        raise AmbiguousPurgeTargetError(
                            normalized,
                            [_server_to_dict(item) for item in archived_rows],
                        )
                    if len(archived_rows) == 1:
                        row = archived_rows[0]
            if row is None:
                return None
            server = _server_to_dict(row)
            cursor = await connection.execute(
                "DELETE FROM servers WHERE scope_id = ? AND server_id = ?",
                (scope_id, int(server["id"])),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("彻底删除服务器时记录数量异常")
        return server

    async def update_server(
        self,
        scope_id: str,
        identifier: str,
        new_name: str | None = None,
        new_host: str | None = None,
    ) -> dict[str, Any] | None:
        updated: dict[str, Any] | None = None
        try:
            async with self._transaction() as connection:
                row = await self._get_server_row(connection, scope_id, identifier)
                if row is None:
                    return None
                server = _server_to_dict(row)
                name = new_name if new_name is not None else server["name"]
                host = new_host if new_host is not None else server["host"]
                cursor = await connection.execute(
                    """
                    UPDATE servers SET name = ?, host = ?
                    WHERE scope_id = ? AND server_id = ?
                    """,
                    (name, host, scope_id, int(server["id"])),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("更新服务器时记录数量异常")
                row = await self._get_server_row(
                    connection,
                    scope_id,
                    str(server["id"]),
                )
                if row is None:
                    raise RuntimeError("更新服务器后无法读取记录")
                updated = _server_to_dict(row)
        except aiosqlite.IntegrityError:
            return None
        return updated

    async def update_server_status(
        self,
        scope_id: str,
        identifier: str,
        success: bool,
        *,
        now: int | None = None,
    ) -> bool:
        timestamp = int(now if now is not None else time.time())
        async with self._transaction() as connection:
            row = await self._get_server_row(connection, scope_id, identifier)
            if row is None:
                return False
            server_id = int(row["server_id"])
            if success:
                cursor = await connection.execute(
                    """
                    UPDATE servers
                    SET last_success_time = ?, failed_count = 0
                    WHERE scope_id = ? AND server_id = ?
                    """,
                    (timestamp, scope_id, server_id),
                )
                await self._close_failure_gap(
                    connection,
                    scope_id=scope_id,
                    server_id=server_id,
                    timestamp=timestamp,
                )
            else:
                cursor = await connection.execute(
                    """
                    UPDATE servers
                    SET last_failed_time = ?, failed_count = failed_count + 1
                    WHERE scope_id = ? AND server_id = ?
                    """,
                    (timestamp, scope_id, server_id),
                )
                await self._record_failure_gap(
                    connection,
                    scope_id=scope_id,
                    server_id=server_id,
                    timestamp=timestamp,
                )
            if cursor.rowcount != 1:
                raise RuntimeError("更新服务器状态时记录数量异常")
        return True

    async def close_open_gaps_for_scopes(
        self,
        scope_ids: Iterable[str],
        *,
        timestamp: int | None = None,
    ) -> int:
        """暂停 scope 采样前关闭开放故障，避免恢复后形成虚假长故障。"""
        normalized_scope_ids = sorted(
            {str(scope_id) for scope_id in scope_ids if str(scope_id)}
        )
        if not normalized_scope_ids:
            return 0

        closed_at = int(timestamp if timestamp is not None else time.time())
        placeholders = ",".join("?" for _ in normalized_scope_ids)
        async with self._transaction() as connection:
            cursor = await connection.execute(
                f"""
                UPDATE trend_gaps
                SET gap_end = MAX(?, last_failure_time)
                WHERE scope_id IN ({placeholders}) AND gap_end IS NULL
                """,
                (closed_at, *normalized_scope_ids),
            )
            return max(0, int(cursor.rowcount))

    async def _record_failure_gap(
        self,
        connection: aiosqlite.Connection,
        *,
        scope_id: str,
        server_id: int,
        timestamp: int,
    ) -> None:
        cursor = await connection.execute(
            """
            SELECT gap_start, last_failure_time
            FROM trend_gaps
            WHERE scope_id = ? AND server_id = ? AND gap_end IS NULL
            """,
            (scope_id, server_id),
        )
        current = await cursor.fetchone()
        if current is not None:
            if int(timestamp) < int(current["last_failure_time"]):
                return
            await connection.execute(
                """
                UPDATE trend_gaps
                SET last_failure_time = ?, failure_count = failure_count + 1
                WHERE scope_id = ? AND server_id = ? AND gap_start = ?
                """,
                (timestamp, scope_id, server_id, int(current["gap_start"])),
            )
            return

        cursor = await connection.execute(
            """
            SELECT last_success_time
            FROM servers
            WHERE scope_id = ? AND server_id = ?
            """,
            (scope_id, server_id),
        )
        server = await cursor.fetchone()
        if server is None:
            return
        last_success = server["last_success_time"]
        if last_success is not None and int(last_success) >= int(timestamp):
            return
        await connection.execute(
            """
            INSERT INTO trend_gaps(
                scope_id, server_id, gap_start, gap_end,
                last_failure_time, failure_count
            ) VALUES(?, ?, ?, NULL, ?, 1)
            """,
            (scope_id, server_id, timestamp, timestamp),
        )

    async def _close_failure_gap(
        self,
        connection: aiosqlite.Connection,
        *,
        scope_id: str,
        server_id: int,
        timestamp: int,
    ) -> None:
        await connection.execute(
            """
            UPDATE trend_gaps
            SET gap_end = ?
            WHERE scope_id = ? AND server_id = ? AND gap_end IS NULL
              AND gap_start <= ? AND last_failure_time <= ?
            """,
            (timestamp, scope_id, server_id, timestamp, timestamp),
        )

    async def _upsert_bucket(
        self,
        connection: aiosqlite.Connection,
        *,
        scope_id: str,
        server_id: int,
        bucket_start_ts: int,
        resolution_minutes: int,
        max_online: int,
        min_online: int,
        sum_online: float,
        active_minutes: float,
        weight_minutes: int,
        sample_count: int = 1,
        stats_complete: int = 1,
    ) -> None:
        normalized_max = max(0, int(max_online))
        normalized_min = min(normalized_max, max(0, int(min_online)))
        normalized_weight = max(1, min(int(resolution_minutes), int(weight_minutes)))
        normalized_samples = max(1, int(sample_count))
        normalized_sum = max(0.0, float(sum_online))
        normalized_active = min(
            float(normalized_weight),
            max(0.0, float(active_minutes)),
        )
        normalized_complete = 1 if stats_complete else 0
        if resolution_minutes == ONE_MINUTE:
            await connection.execute(
                """
                INSERT INTO trend_points(
                    scope_id, server_id, bucket_start, bucket_minutes,
                    max_online, min_online, sum_online, active_minutes,
                    weight_minutes, sample_count, stats_complete
                ) VALUES(?, ?, ?, 1, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(
                    scope_id, server_id, bucket_start, bucket_minutes
                ) DO UPDATE SET
                    max_online = MAX(trend_points.max_online, excluded.max_online),
                    min_online = MIN(trend_points.min_online, excluded.min_online),
                    sum_online = (
                        trend_points.sum_online * trend_points.sample_count
                        + excluded.sum_online * excluded.sample_count
                    ) / (trend_points.sample_count + excluded.sample_count),
                    active_minutes = (
                        trend_points.active_minutes * trend_points.sample_count
                        + excluded.active_minutes * excluded.sample_count
                    ) / (trend_points.sample_count + excluded.sample_count),
                    weight_minutes = 1,
                    sample_count = trend_points.sample_count + excluded.sample_count,
                    stats_complete = MIN(
                        trend_points.stats_complete,
                        excluded.stats_complete
                    )
                """,
                (
                    scope_id,
                    int(server_id),
                    int(bucket_start_ts),
                    normalized_max,
                    normalized_min,
                    normalized_sum,
                    normalized_active,
                    normalized_samples,
                    normalized_complete,
                ),
            )
            return

        await connection.execute(
            """
            INSERT INTO trend_points(
                scope_id, server_id, bucket_start, bucket_minutes,
                max_online, min_online, sum_online, active_minutes,
                weight_minutes, sample_count, stats_complete
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(
                scope_id, server_id, bucket_start, bucket_minutes
            ) DO UPDATE SET
                max_online = MAX(trend_points.max_online, excluded.max_online),
                min_online = MIN(trend_points.min_online, excluded.min_online),
                sum_online = CASE
                    WHEN trend_points.weight_minutes + excluded.weight_minutes
                        <= trend_points.bucket_minutes
                    THEN trend_points.sum_online + excluded.sum_online
                    ELSE (trend_points.sum_online + excluded.sum_online)
                        * trend_points.bucket_minutes
                        / (trend_points.weight_minutes + excluded.weight_minutes)
                END,
                active_minutes = CASE
                    WHEN trend_points.weight_minutes + excluded.weight_minutes
                        <= trend_points.bucket_minutes
                    THEN trend_points.active_minutes + excluded.active_minutes
                    ELSE (trend_points.active_minutes + excluded.active_minutes)
                        * trend_points.bucket_minutes
                        / (trend_points.weight_minutes + excluded.weight_minutes)
                END,
                weight_minutes = MIN(
                    trend_points.bucket_minutes,
                    trend_points.weight_minutes + excluded.weight_minutes
                ),
                sample_count = trend_points.sample_count + excluded.sample_count,
                stats_complete = MIN(
                    trend_points.stats_complete,
                    excluded.stats_complete
                )
            """,
            (
                scope_id,
                int(server_id),
                int(bucket_start_ts),
                int(resolution_minutes),
                normalized_max,
                normalized_min,
                normalized_sum,
                normalized_active,
                normalized_weight,
                normalized_samples,
                normalized_complete,
            ),
        )

    async def _upsert_point(
        self,
        connection: aiosqlite.Connection,
        *,
        scope_id: str,
        server_id: int,
        timestamp: int,
        count: int,
        resolution_minutes: int = ONE_MINUTE,
        sample_count: int = 1,
    ) -> None:
        start = bucket_start(timestamp, resolution_minutes)
        normalized_count = max(0, int(count))
        await self._upsert_bucket(
            connection,
            scope_id=scope_id,
            server_id=int(server_id),
            bucket_start_ts=start,
            resolution_minutes=resolution_minutes,
            max_online=normalized_count,
            min_online=normalized_count,
            sum_online=float(normalized_count),
            active_minutes=1.0 if normalized_count > 0 else 0.0,
            weight_minutes=1,
            sample_count=sample_count,
            stats_complete=1,
        )

    async def record_sample(
        self,
        scope_id: str,
        server_id: int | str,
        timestamp: int,
        count: int,
    ) -> None:
        async with self._transaction() as connection:
            await self._upsert_point(
                connection,
                scope_id=scope_id,
                server_id=int(server_id),
                timestamp=int(timestamp),
                count=int(count),
            )

    async def record_samples(
        self,
        samples: Iterable[tuple[str, int | str, int, int]],
    ) -> None:
        async with self._transaction() as connection:
            for scope_id, server_id, timestamp, count in samples:
                await self._upsert_point(
                    connection,
                    scope_id=scope_id,
                    server_id=int(server_id),
                    timestamp=int(timestamp),
                    count=int(count),
                )

    async def record_poll_results(
        self,
        results: Iterable[tuple[str, int | str, int | None]],
        *,
        timestamp: int | None = None,
    ) -> None:
        """批量记录查询状态；成功结果同时写入当前 1 分钟趋势桶。"""
        recorded_at = int(timestamp if timestamp is not None else time.time())
        async with self._transaction() as connection:
            for scope_id, server_id, online_count in results:
                if online_count is None:
                    cursor = await connection.execute(
                        """
                        UPDATE servers
                        SET last_failed_time = ?, failed_count = failed_count + 1
                        WHERE scope_id = ? AND server_id = ? AND deleted_time IS NULL
                        """,
                        (recorded_at, scope_id, int(server_id)),
                    )
                    if cursor.rowcount == 0:
                        logger.debug(
                            "跳过已删除服务器的失败采样: scope=%s, server=%s",
                            scope_id,
                            server_id,
                        )
                    else:
                        await self._record_failure_gap(
                            connection,
                            scope_id=scope_id,
                            server_id=int(server_id),
                            timestamp=recorded_at,
                        )
                    continue

                cursor = await connection.execute(
                    """
                    UPDATE servers
                    SET last_success_time = ?, failed_count = 0
                    WHERE scope_id = ? AND server_id = ? AND deleted_time IS NULL
                    """,
                    (recorded_at, scope_id, int(server_id)),
                )
                if cursor.rowcount == 0:
                    logger.debug(
                        "跳过已删除服务器的成功采样: scope=%s, server=%s",
                        scope_id,
                        server_id,
                    )
                    continue
                await self._close_failure_gap(
                    connection,
                    scope_id=scope_id,
                    server_id=int(server_id),
                    timestamp=recorded_at,
                )
                await self._upsert_point(
                    connection,
                    scope_id=scope_id,
                    server_id=int(server_id),
                    timestamp=recorded_at,
                    count=int(online_count),
                )

    async def _rollup(
        self,
        connection: aiosqlite.Connection,
        *,
        source_minutes: Sequence[int],
        target_minutes: int,
        before: int,
    ) -> None:
        placeholders = ",".join("?" for _ in source_minutes)
        target_seconds = target_minutes * 60
        await connection.execute(
            f"""
            INSERT INTO trend_points(
                scope_id, server_id, bucket_start, bucket_minutes,
                max_online, min_online, sum_online, active_minutes,
                weight_minutes, sample_count, stats_complete
            )
            SELECT
                scope_id,
                server_id,
                target_start,
                target_minutes,
                max_online,
                min_online,
                CASE
                    WHEN weight_minutes <= target_minutes THEN sum_online
                    ELSE sum_online * target_minutes / weight_minutes
                END,
                CASE
                    WHEN weight_minutes <= target_minutes THEN active_minutes
                    ELSE active_minutes * target_minutes / weight_minutes
                END,
                MIN(target_minutes, weight_minutes),
                sample_count,
                stats_complete
            FROM (
                SELECT
                    scope_id,
                    server_id,
                    bucket_start - ((bucket_start % ? + ?) % ?) AS target_start,
                    ? AS target_minutes,
                    MAX(max_online) AS max_online,
                    MIN(min_online) AS min_online,
                    SUM(sum_online) AS sum_online,
                    SUM(active_minutes) AS active_minutes,
                    SUM(weight_minutes) AS weight_minutes,
                    SUM(sample_count) AS sample_count,
                    MIN(stats_complete) AS stats_complete
                FROM trend_points
                WHERE bucket_minutes IN ({placeholders}) AND bucket_start < ?
                GROUP BY scope_id, server_id, target_start
            )
            WHERE true
            ON CONFLICT(
                scope_id, server_id, bucket_start, bucket_minutes
            ) DO UPDATE SET
                max_online = MAX(trend_points.max_online, excluded.max_online),
                min_online = MIN(trend_points.min_online, excluded.min_online),
                sum_online = CASE
                    WHEN trend_points.weight_minutes + excluded.weight_minutes
                        <= trend_points.bucket_minutes
                    THEN trend_points.sum_online + excluded.sum_online
                    ELSE (trend_points.sum_online + excluded.sum_online)
                        * trend_points.bucket_minutes
                        / (trend_points.weight_minutes + excluded.weight_minutes)
                END,
                active_minutes = CASE
                    WHEN trend_points.weight_minutes + excluded.weight_minutes
                        <= trend_points.bucket_minutes
                    THEN trend_points.active_minutes + excluded.active_minutes
                    ELSE (trend_points.active_minutes + excluded.active_minutes)
                        * trend_points.bucket_minutes
                        / (trend_points.weight_minutes + excluded.weight_minutes)
                END,
                weight_minutes = MIN(
                    trend_points.bucket_minutes,
                    trend_points.weight_minutes + excluded.weight_minutes
                ),
                sample_count = trend_points.sample_count + excluded.sample_count,
                stats_complete = MIN(
                    trend_points.stats_complete,
                    excluded.stats_complete
                )
            """,
            (
                target_seconds,
                target_seconds,
                target_seconds,
                target_minutes,
                *source_minutes,
                before,
            ),
        )
        await connection.execute(
            f"""
            DELETE FROM trend_points
            WHERE bucket_minutes IN ({placeholders}) AND bucket_start < ?
            """,
            (*source_minutes, before),
        )

    async def compact(self, *, now: int | None = None) -> None:
        timestamp = int(now if now is not None else time.time())
        five_cutoff = bucket_start(timestamp - TWO_DAYS_SECONDS, FIVE_MINUTES)
        fifteen_cutoff = bucket_start(timestamp - WEEK_SECONDS, FIFTEEN_MINUTES)
        sixty_cutoff = bucket_start(timestamp - MONTH_SECONDS, SIXTY_MINUTES)
        async with self._transaction() as connection:
            await self._rollup(
                connection,
                source_minutes=(ONE_MINUTE,),
                target_minutes=FIVE_MINUTES,
                before=five_cutoff,
            )
            await self._rollup(
                connection,
                source_minutes=(ONE_MINUTE, FIVE_MINUTES),
                target_minutes=FIFTEEN_MINUTES,
                before=fifteen_cutoff,
            )
            await self._rollup(
                connection,
                source_minutes=(
                    ONE_MINUTE,
                    FIVE_MINUTES,
                    TEN_MINUTES,
                    FIFTEEN_MINUTES,
                    THIRTY_MINUTES,
                ),
                target_minutes=SIXTY_MINUTES,
                before=sixty_cutoff,
            )
            await connection.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('last_compaction_at', ?)",
                (str(timestamp),),
            )
        async with self._operation_lock:
            if self._connection is not None:
                await self._connection.execute("PRAGMA optimize")

    async def get_meta(self, key: str) -> str | None:
        async with self._operation_lock:
            cursor = await self.connection.execute(
                "SELECT value FROM meta WHERE key = ?",
                (key,),
            )
            row = await cursor.fetchone()
        return row["value"] if row is not None else None

    async def get_trend_points(
        self,
        scope_id: str,
        server_id: int | str,
        start_time: int,
        end_time: int,
        *,
        margin_seconds: int = 60 * 60,
        interval_seconds: int | None = None,
        timezone_offset_seconds: int = SHANGHAI_OFFSET_SECONDS,
    ) -> list[TrendPoint]:
        if interval_seconds is not None and int(interval_seconds) < 60:
            raise ValueError("趋势聚合间隔不能小于 60 秒")

        async with self._operation_lock:
            if interval_seconds is None:
                cursor = await self.connection.execute(
                    """
                    SELECT
                        bucket_start + bucket_minutes * 30 AS point_timestamp,
                        bucket_minutes,
                        max_online,
                        min_online,
                        sum_online,
                        active_minutes,
                        weight_minutes,
                        sample_count,
                        stats_complete
                    FROM trend_points
                    WHERE scope_id = ? AND server_id = ?
                      AND bucket_start >= ? AND bucket_start <= ?
                    ORDER BY bucket_start, bucket_minutes
                    """,
                    (
                        scope_id,
                        int(server_id),
                        int(start_time) - max(0, int(margin_seconds)),
                        int(end_time) + max(0, int(margin_seconds)),
                    ),
                )
            else:
                interval = int(interval_seconds)
                offset = int(timezone_offset_seconds)
                cursor = await self.connection.execute(
                    """
                    WITH source AS (
                        SELECT
                            bucket_start + bucket_minutes * 30 AS midpoint,
                            bucket_minutes,
                            max_online,
                            min_online,
                            sum_online,
                            active_minutes,
                            weight_minutes,
                            sample_count,
                            stats_complete
                        FROM trend_points
                        WHERE scope_id = ? AND server_id = ?
                          AND bucket_start >= ?
                          AND bucket_start <= ?
                          AND bucket_start + bucket_minutes * 60 >= ?
                    ), aggregated AS (
                        SELECT
                            ((midpoint + ?) - ((((midpoint + ?) % ?) + ?) % ?)) - ?
                                AS display_start,
                            MAX(bucket_minutes) AS source_minutes,
                            MAX(max_online) AS max_online,
                            MIN(min_online) AS min_online,
                            SUM(sum_online) AS sum_online,
                            SUM(active_minutes) AS active_minutes,
                            SUM(weight_minutes) AS weight_minutes,
                            SUM(sample_count) AS sample_count,
                            MIN(stats_complete) AS stats_complete
                        FROM source
                        GROUP BY display_start
                    )
                    SELECT
                        display_start + ? AS point_timestamp,
                        source_minutes AS bucket_minutes,
                        max_online,
                        min_online,
                        sum_online,
                        active_minutes,
                        weight_minutes,
                        sample_count,
                        stats_complete
                    FROM aggregated
                    ORDER BY display_start
                    """,
                    (
                        scope_id,
                        int(server_id),
                        int(start_time) - SIXTY_MINUTES * 60,
                        int(end_time),
                        int(start_time),
                        offset,
                        offset,
                        interval,
                        interval,
                        interval,
                        offset,
                        interval // 2,
                    ),
                )
            rows = await cursor.fetchall()
        display_minutes = (
            (int(interval_seconds) + 59) // 60
            if interval_seconds is not None
            else 0
        )
        points: list[TrendPoint] = []
        for row in rows:
            complete = bool(int(row["stats_complete"]))
            weight = max(1, int(row["weight_minutes"]))
            avg_count = float(row["sum_online"]) / weight if complete else None
            active_minutes = (
                min(float(weight), max(0.0, float(row["active_minutes"])))
                if complete
                else None
            )
            points.append(
                TrendPoint(
                    timestamp=int(row["point_timestamp"]),
                    count=int(row["max_online"]),
                    resolution_minutes=max(
                        display_minutes,
                        int(row["bucket_minutes"]),
                    ),
                    sample_count=int(row["sample_count"]),
                    min_count=int(row["min_online"]) if complete else None,
                    avg_count=avg_count,
                    active_minutes=active_minutes,
                    weight_minutes=weight,
                    stats_complete=complete,
                )
            )
        return points

    async def get_trend_gaps(
        self,
        scope_id: str,
        server_id: int | str,
        start_time: int,
        end_time: int,
    ) -> list[TrendGap]:
        async with self._operation_lock:
            cursor = await self.connection.execute(
                """
                SELECT gap_start, gap_end, failure_count
                FROM trend_gaps
                WHERE scope_id = ? AND server_id = ?
                  AND gap_start < ?
                  AND (gap_end IS NULL OR gap_end > ?)
                ORDER BY gap_start
                """,
                (scope_id, int(server_id), int(end_time), int(start_time)),
            )
            rows = await cursor.fetchall()
        return [
            TrendGap(
                start_time=int(row["gap_start"]),
                end_time=(
                    int(row["gap_end"])
                    if row["gap_end"] is not None
                    else None
                ),
                failure_count=int(row["failure_count"]),
            )
            for row in rows
        ]

    async def cleanup_stale_servers(
        self,
        scope_id: str,
        *,
        now: int | None = None,
        days: int = AUTO_CLEANUP_DAYS,
    ) -> list[dict[str, Any]]:
        timestamp = int(now if now is not None else time.time())
        cutoff = timestamp - int(days) * DAY_SECONDS
        async with self._transaction() as connection:
            cursor = await connection.execute(
                """
                SELECT s.*,
                    MAX(
                        COALESCE(s.last_success_time, 0),
                        COALESCE((
                            SELECT MAX(t.bucket_start)
                            FROM trend_points t
                            WHERE t.scope_id = s.scope_id
                              AND t.server_id = s.server_id
                        ), 0)
                    ) AS effective_last_success
                FROM servers s
                WHERE s.scope_id = ? AND s.deleted_time IS NULL
                """,
                (scope_id,),
            )
            rows = await cursor.fetchall()
            stale = [row for row in rows if int(row["effective_last_success"]) < cutoff]
            cleaned: list[dict[str, Any]] = []
            for row in stale:
                server_id = int(row["server_id"])
                await connection.execute(
                    """
                    UPDATE servers
                    SET deleted_time = ?
                    WHERE scope_id = ? AND server_id = ? AND deleted_time IS NULL
                    """,
                    (timestamp, scope_id, server_id),
                )
                await connection.execute(
                    """
                    UPDATE trend_gaps
                    SET gap_end = MAX(?, last_failure_time)
                    WHERE scope_id = ? AND server_id = ? AND gap_end IS NULL
                    """,
                    (timestamp, scope_id, server_id),
                )
                entry = _server_to_dict(row)
                entry["deleted_time"] = timestamp
                cleaned.append(entry)
            if stale:
                await connection.execute(
                    "UPDATE scopes SET last_cleanup = ? WHERE scope_id = ?",
                    (timestamp, scope_id),
                )

        return cleaned
