import asyncio
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import aiosqlite

from script.database import (
    AmbiguousPurgeTargetError,
    DATABASE_FILENAME,
    DAY_SECONDS,
    FIFTEEN_MINUTES,
    FIVE_MINUTES,
    LegacyMigrationError,
    MAX_SERVERS_PER_SCOPE,
    McDatabase,
    ONE_MINUTE,
    SCHEMA_VERSION,
    SIXTY_MINUTES,
    TEN_MINUTES,
)


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.database: McDatabase | None = None

    async def asyncTearDown(self):
        if self.database is not None:
            await self.database.close()
        self.temp_dir.cleanup()

    async def open_database(self, *, now: int = 2_000_000_000) -> McDatabase:
        self.database = await McDatabase.open_or_migrate(self.data_dir, now=now)
        return self.database

    async def test_crud_status_and_cascade_delete(self):
        database = await self.open_database()
        first = await database.add_server("100", "一号服", "one.example.com")
        second = await database.add_server("100", "二号服", "two.example.com")

        self.assertEqual(first["id"], 1)
        self.assertEqual(second["id"], 2)
        self.assertIsNone(await database.add_server("100", "一号服", "dup.example.com"))
        self.assertIsNone(await database.add_server("100", "重复地址", "two.example.com"))

        updated = await database.update_server(
            "100",
            "1",
            new_name="主服",
            new_host="main.example.com",
        )
        self.assertEqual(updated["name"], "主服")
        self.assertEqual(updated["host"], "main.example.com")

        await database.update_server_status("100", "1", False, now=100)
        await database.update_server_status("100", "1", True, now=200)
        current = await database.get_server("100", "主服")
        self.assertEqual(current["last_failed_time"], 100)
        self.assertEqual(current["last_success_time"], 200)
        self.assertEqual(current["failed_count"], 0)

        await database.record_sample("100", 1, 600, 4)
        deleted = await database.delete_server("100", "1", now=900)
        self.assertEqual(deleted["name"], "主服")
        self.assertEqual(deleted["deleted_time"], 900)
        # 软删除保留趋势历史，并从默认在用列表中隐藏
        self.assertEqual(
            [p.count for p in await database.get_trend_points("100", 1, 0, 1200)],
            [4],
        )
        self.assertEqual(list((await database.get_all_servers("100")).keys()), ["2"])
        self.assertEqual(
            list((await database.get_all_servers("100", include_deleted=True)).keys()),
            ["1", "2"],
        )
        # 彻底删除（purge_server）级联清除趋势历史，且 ID 仍不回收
        purged = await database.purge_server("100", "1")
        self.assertEqual(purged["id"], 1)
        self.assertEqual(
            await database.get_trend_points("100", 1, 0, 1200),
            [],
        )
        self.assertEqual(
            list((await database.get_all_servers("100", include_deleted=True)).keys()),
            ["2"],
        )

    async def test_scope_server_quota_is_enforced_inside_transaction(self):
        database = await self.open_database()
        for index in range(MAX_SERVERS_PER_SCOPE):
            server = await database.add_server(
                "quota",
                f"服务器{index}",
                f"server-{index}.example.com",
            )
            self.assertIsNotNone(server)

        self.assertEqual(
            await database.get_server_count("quota"),
            MAX_SERVERS_PER_SCOPE,
        )
        self.assertIsNone(
            await database.add_server(
                "quota",
                "超额服务器",
                "overflow.example.com",
            )
        )

    async def test_concurrent_samples_keep_bucket_maximum_and_count(self):
        database = await self.open_database()
        server = await database.add_server("100", "主服", "main.example.com")
        bucket = 12_000

        await asyncio.gather(
            *(
                database.record_sample("100", server["id"], bucket + offset, count)
                for offset, count in enumerate(range(1, 11))
            )
        )

        points = await database.get_trend_points("100", server["id"], bucket, bucket + 600)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].count, 10)
        self.assertEqual(points[0].resolution_minutes, ONE_MINUTE)
        self.assertEqual(points[0].sample_count, 10)

    async def test_chart_query_aggregates_each_interval_with_maximum(self):
        database = await self.open_database()
        server = await database.add_server("100", "主服", "main.example.com")
        await database.record_samples(
            [
                ("100", server["id"], 0, 1),
                ("100", server["id"], 60, 9),
                ("100", server["id"], 120, 3),
                ("100", server["id"], 300, 4),
                ("100", server["id"], 360, 8),
            ]
        )

        points = await database.get_trend_points(
            "100",
            server["id"],
            0,
            600,
            interval_seconds=300,
        )

        self.assertEqual(
            [
                (
                    point.timestamp,
                    point.count,
                    point.resolution_minutes,
                    point.sample_count,
                )
                for point in points
            ],
            [(150, 9, 5, 3), (450, 8, 5, 2)],
        )

    async def test_legacy_group_scope_migrates_atomically_and_only_once(self):
        database = await self.open_database()
        server = await database.add_server("10001", "主服", "main.example.com")
        await database.record_sample("10001", server["id"], 12_345, 7)
        failure_time = int(time.time()) + 60
        await database.record_poll_results(
            [("10001", server["id"], None)],
            timestamp=failure_time,
        )

        new_scope = "session:adapter-a:GroupMessage:10001"
        self.assertTrue(await database.migrate_legacy_scope("10001", new_scope))
        self.assertEqual(await database.get_all_servers("10001"), {})
        migrated = await database.get_server(new_scope, str(server["id"]))
        self.assertEqual(migrated["name"], "主服")
        points = await database.get_trend_points(new_scope, server["id"], 12_000, 13_000)
        self.assertEqual([point.count for point in points], [7])
        gaps = await database.get_trend_gaps(
            new_scope,
            server["id"],
            failure_time - 1,
            failure_time + 1,
        )
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0].start_time, failure_time)
        self.assertIsNone(gaps[0].end_time)
        self.assertEqual(
            await database.get_meta("scope_migration:10001"),
            new_scope,
        )
        added = await database.add_server(new_scope, "二号服", "two.example.com")
        self.assertEqual(added["id"], 2)
        self.assertFalse(await database.migrate_legacy_scope("10001", new_scope))

    async def test_legacy_scope_is_not_merged_into_existing_target(self):
        database = await self.open_database()
        await database.add_server("10001", "旧服", "old.example.com")
        target = "session:adapter-a:GroupMessage:10001"
        await database.add_server(target, "新服", "new.example.com")

        self.assertFalse(await database.migrate_legacy_scope("10001", target))
        self.assertIsNotNone(await database.get_server("10001", "旧服"))
        self.assertIsNotNone(await database.get_server(target, "新服"))

    async def test_poll_results_update_status_and_only_success_writes_trend(self):
        database = await self.open_database()
        with patch("script.database.time.time", return_value=12_000):
            online = await database.add_server("100", "在线服", "online.example.com")
            offline = await database.add_server("100", "离线服", "offline.example.com")

        await database.record_poll_results(
            [
                ("100", online["id"], 6),
                ("100", offline["id"], None),
            ],
            timestamp=12_345,
        )

        online_server = await database.get_server("100", str(online["id"]))
        offline_server = await database.get_server("100", str(offline["id"]))
        self.assertEqual(online_server["last_success_time"], 12_345)
        self.assertEqual(online_server["failed_count"], 0)
        self.assertEqual(offline_server["last_failed_time"], 12_345)
        self.assertEqual(offline_server["failed_count"], 1)
        self.assertEqual(
            [
                point.count
                for point in await database.get_trend_points(
                    "100", online["id"], 12_000, 13_000
                )
            ],
            [6],
        )
        self.assertEqual(
            await database.get_trend_points(
                "100", offline["id"], 12_000, 13_000
            ),
            [],
        )
        gaps = await database.get_trend_gaps("100", offline["id"], 12_000, 13_000)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0].start_time, 12_345)
        self.assertIsNone(gaps[0].end_time)

    async def test_pausing_scope_closes_open_gap_without_writing_population(self):
        database = await self.open_database()
        with patch("script.database.time.time", return_value=0):
            child = await database.add_server("child", "子群服", "child.example.com")
            active = await database.add_server(
                "active",
                "独立服",
                "active.example.com",
            )
        await database.record_poll_results(
            [("child", child["id"], None), ("active", active["id"], None)],
            timestamp=100,
        )

        closed = await database.close_open_gaps_for_scopes(
            {"child", "missing"},
            timestamp=200,
        )
        closed_again = await database.close_open_gaps_for_scopes(
            {"child"},
            timestamp=300,
        )

        self.assertEqual(closed, 1)
        self.assertEqual(closed_again, 0)
        child_gaps = await database.get_trend_gaps("child", child["id"], 0, 400)
        active_gaps = await database.get_trend_gaps("active", active["id"], 0, 400)
        self.assertEqual(
            [(gap.start_time, gap.end_time) for gap in child_gaps],
            [(100, 200)],
        )
        self.assertEqual(
            [(gap.start_time, gap.end_time) for gap in active_gaps],
            [(100, None)],
        )
        self.assertEqual(
            await database.get_trend_points("child", child["id"], 0, 400),
            [],
        )

    async def test_twenty_nine_minute_gap_survives_old_data_compaction(self):
        now = 50 * DAY_SECONDS
        database = await self.open_database(now=now)
        with patch("script.database.time.time", return_value=0):
            server = await database.add_server("100", "主服", "main.example.com")
        gap_start = now - 8 * DAY_SECONDS

        for minute in range(29):
            await database.record_poll_results(
                [("100", server["id"], None)],
                timestamp=gap_start + minute * 60,
            )

        open_gaps = await database.get_trend_gaps(
            "100",
            server["id"],
            gap_start - 1,
            gap_start + 30 * 60,
        )
        self.assertEqual(len(open_gaps), 1)
        self.assertIsNone(open_gaps[0].end_time)
        self.assertEqual(open_gaps[0].failure_count, 29)

        gap_end = gap_start + 29 * 60
        await database.record_poll_results(
            [("100", server["id"], 4)],
            timestamp=gap_end,
        )
        await database.record_poll_results(
            [("100", server["id"], None)],
            timestamp=gap_end - 60,
        )
        await database.compact(now=now)

        gaps = await database.get_trend_gaps(
            "100",
            server["id"],
            gap_start - DAY_SECONDS,
            gap_end + DAY_SECONDS,
        )
        self.assertEqual(
            [
                (gap.start_time, gap.end_time, gap.failure_count)
                for gap in gaps
            ],
            [(gap_start, gap_end, 29)],
        )

        await database.delete_server("100", str(server["id"]), now=now)
        # 软删除保留故障历史
        self.assertEqual(
            len(
                await database.get_trend_gaps(
                    "100",
                    server["id"],
                    gap_start - DAY_SECONDS,
                    gap_end + DAY_SECONDS,
                )
            ),
            1,
        )
        # 彻底删除级联清除故障历史
        await database.purge_server("100", str(server["id"]))
        self.assertEqual(
            await database.get_trend_gaps(
                "100",
                server["id"],
                gap_start - DAY_SECONDS,
                gap_end + DAY_SECONDS,
            ),
            [],
        )

    async def test_cancelled_transaction_rolls_back_and_releases_connection(self):
        database = await self.open_database()

        with self.assertRaises(asyncio.CancelledError):
            async with database._transaction() as connection:
                await connection.execute(
                    "INSERT INTO scopes(scope_id, next_id) VALUES('cancelled', 1)"
                )
                raise asyncio.CancelledError

        server = await database.add_server("active", "可用服", "active.example.com")
        self.assertEqual(server["id"], 1)
        self.assertEqual(await database.get_all_servers("cancelled"), {})

    async def test_cancellation_during_commit_rolls_back_before_next_write(self):
        database = await self.open_database()
        commit_started = asyncio.Event()
        never_release = asyncio.Event()

        async def blocked_commit():
            commit_started.set()
            await never_release.wait()

        with patch.object(database.connection, "commit", side_effect=blocked_commit):
            task = asyncio.create_task(
                database.add_server("cancelled", "未提交服", "cancelled.example.com")
            )
            await asyncio.wait_for(commit_started.wait(), timeout=1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        server = await database.add_server("active", "可用服", "active.example.com")
        self.assertEqual(server["id"], 1)
        self.assertEqual(await database.get_all_servers("cancelled"), {})

    async def test_close_waits_for_inflight_transaction(self):
        database = await self.open_database()
        transaction_started = asyncio.Event()
        release_transaction = asyncio.Event()

        async def hold_transaction():
            async with database._transaction() as connection:
                await connection.execute(
                    "INSERT INTO scopes(scope_id, next_id) VALUES('active', 1)"
                )
                transaction_started.set()
                await release_transaction.wait()

        writer = asyncio.create_task(hold_transaction())
        await asyncio.wait_for(transaction_started.wait(), timeout=1)
        closer = asyncio.create_task(database.close())
        await asyncio.sleep(0)
        self.assertFalse(closer.done())

        release_transaction.set()
        await writer
        await closer
        self.database = None

    async def test_initialize_failure_closes_connection(self):
        path = self.data_dir / DATABASE_FILENAME
        path.write_bytes(b"not-a-sqlite-database")
        database = McDatabase(path)

        with self.assertRaises(aiosqlite.DatabaseError):
            await database.initialize()

        self.assertIsNone(database._connection)

    async def test_compaction_uses_maximum_and_is_idempotent(self):
        now = 50 * DAY_SECONDS
        database = await self.open_database(now=now)
        server = await database.add_server("100", "主服", "main.example.com")
        server_id = server["id"]

        recent = now - 36 * 60 * 60
        three_days_old = now - 3 * DAY_SECONDS
        eight_days_old = now - 8 * DAY_SECONDS
        forty_days_old = now - 40 * DAY_SECONDS

        samples = [
            ("100", server_id, recent, 2),
            ("100", server_id, three_days_old, 0),
            ("100", server_id, three_days_old + 60, 9),
            ("100", server_id, eight_days_old, 4),
            ("100", server_id, eight_days_old + 300, 7),
            ("100", server_id, forty_days_old, 5),
        ]
        await database.record_samples(samples)
        await database.compact(now=now)

        points = await database.get_trend_points(
            "100",
            server_id,
            forty_days_old - 3600,
            now,
        )
        by_resolution = {
            ONE_MINUTE: [point for point in points if point.resolution_minutes == ONE_MINUTE],
            FIVE_MINUTES: [point for point in points if point.resolution_minutes == FIVE_MINUTES],
            FIFTEEN_MINUTES: [point for point in points if point.resolution_minutes == FIFTEEN_MINUTES],
            SIXTY_MINUTES: [point for point in points if point.resolution_minutes == SIXTY_MINUTES],
        }
        self.assertEqual([point.count for point in by_resolution[ONE_MINUTE]], [2])
        self.assertEqual([point.count for point in by_resolution[FIVE_MINUTES]], [9])
        self.assertEqual(by_resolution[FIVE_MINUTES][0].min_count, 0)
        self.assertAlmostEqual(by_resolution[FIVE_MINUTES][0].avg_count, 4.5)
        self.assertAlmostEqual(by_resolution[FIVE_MINUTES][0].active_minutes, 1.0)
        self.assertEqual(by_resolution[FIVE_MINUTES][0].weight_minutes, 2)
        self.assertTrue(by_resolution[FIVE_MINUTES][0].stats_complete)
        self.assertEqual([point.count for point in by_resolution[FIFTEEN_MINUTES]], [7])
        self.assertAlmostEqual(by_resolution[FIFTEEN_MINUTES][0].avg_count, 5.5)
        self.assertAlmostEqual(by_resolution[FIFTEEN_MINUTES][0].active_minutes, 2.0)
        self.assertEqual([point.count for point in by_resolution[SIXTY_MINUTES]], [5])

        snapshot = points
        await database.compact(now=now)
        self.assertEqual(
            await database.get_trend_points(
                "100",
                server_id,
                forty_days_old - 3600,
                now,
            ),
            snapshot,
        )

        await database.compact(now=now + 400 * DAY_SECONDS)
        permanent = await database.get_trend_points(
            "100",
            server_id,
            forty_days_old - 3600,
            forty_days_old + 3600,
        )
        self.assertEqual(len(permanent), 1)
        self.assertEqual(permanent[0].resolution_minutes, SIXTY_MINUTES)

    async def test_repeated_queries_in_same_minute_do_not_skew_rollup_stats(self):
        now = 50 * DAY_SECONDS
        database = await self.open_database(now=now)
        server = await database.add_server("100", "主服", "main.example.com")
        base = now - 3 * DAY_SECONDS

        samples = [
            *(("100", server["id"], base + offset, 10) for offset in range(10)),
            ("100", server["id"], base + 60, 0),
            ("100", server["id"], base + 120, 0),
            ("100", server["id"], base + 180, 0),
            ("100", server["id"], base + 240, 0),
        ]
        await database.record_samples(samples)
        await database.compact(now=now)

        points = await database.get_trend_points(
            "100",
            server["id"],
            base - 300,
            base + 600,
        )
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].resolution_minutes, FIVE_MINUTES)
        self.assertEqual(points[0].count, 10)
        self.assertEqual(points[0].min_count, 0)
        self.assertAlmostEqual(points[0].avg_count, 2.0)
        self.assertAlmostEqual(points[0].active_minutes, 1.0)
        self.assertEqual(points[0].weight_minutes, 5)
        self.assertEqual(points[0].sample_count, 14)
        self.assertTrue(points[0].stats_complete)

    async def test_schema_v5_upgrade_preserves_legacy_buckets_and_honors_completeness(self):
        now = 50 * DAY_SECONDS
        database = await self.open_database(now=now)
        server = await database.add_server("100", "主服", "main.example.com")
        recent_single = now - 600
        recent_multi = now - 540
        ten_day_old = now - 10 * DAY_SECONDS
        forty_day_old = now - 40 * DAY_SECONDS

        async with database._transaction() as connection:
            await connection.execute("DROP INDEX idx_trend_rollup")
            await connection.execute("DROP TABLE trend_points")
            await connection.execute(
                """
                CREATE TABLE trend_points (
                    scope_id TEXT NOT NULL,
                    server_id INTEGER NOT NULL,
                    bucket_start INTEGER NOT NULL,
                    bucket_minutes INTEGER NOT NULL
                        CHECK (bucket_minutes IN (1, 10, 30, 60)),
                    max_online INTEGER NOT NULL CHECK (max_online >= 0),
                    sample_count INTEGER NOT NULL DEFAULT 1 CHECK (sample_count > 0),
                    PRIMARY KEY (scope_id, server_id, bucket_start, bucket_minutes),
                    FOREIGN KEY (scope_id, server_id)
                        REFERENCES servers(scope_id, server_id) ON DELETE CASCADE
                ) WITHOUT ROWID
                """
            )
            await connection.executemany(
                """
                INSERT INTO trend_points(
                    scope_id, server_id, bucket_start, bucket_minutes,
                    max_online, sample_count
                ) VALUES('100', ?, ?, ?, ?, ?)
                """,
                [
                    (server["id"], recent_single, 1, 3, 1),
                    (server["id"], recent_multi, 1, 6, 4),
                    (server["id"], ten_day_old, 10, 8, 10),
                    (server["id"], forty_day_old, 10, 5, 10),
                ],
            )
            await connection.execute("PRAGMA user_version = 5")
            await connection.execute(
                "UPDATE meta SET value = '5' WHERE key = 'schema_version'"
            )

        await database.close()
        upgraded = McDatabase(self.data_dir / DATABASE_FILENAME)
        await upgraded.initialize()
        self.database = upgraded

        points = await upgraded.get_trend_points(
            "100",
            server["id"],
            forty_day_old - 3600,
            now,
        )
        by_ts = {point.timestamp: point for point in points}
        self.assertTrue(by_ts[recent_single + 30].stats_complete)
        self.assertEqual(by_ts[recent_single + 30].min_count, 3)
        self.assertAlmostEqual(by_ts[recent_single + 30].avg_count, 3.0)
        self.assertAlmostEqual(by_ts[recent_single + 30].active_minutes, 1.0)

        self.assertFalse(by_ts[recent_multi + 30].stats_complete)
        self.assertIsNone(by_ts[recent_multi + 30].avg_count)
        self.assertIsNone(by_ts[recent_multi + 30].active_minutes)
        self.assertFalse(by_ts[ten_day_old + 300].stats_complete)

        # 10 分钟旧桶在 7~30 天不并入非整除的 15 分钟桶，在 30 天外整除归并进 60 分钟桶
        await upgraded.compact(now=now)
        compacted = await upgraded.get_trend_points(
            "100",
            server["id"],
            forty_day_old - 3600,
            now,
        )
        ten_day_points = [
            point
            for point in compacted
            if abs(point.timestamp - (ten_day_old + 300)) < 900
        ]
        forty_day_points = [
            point
            for point in compacted
            if abs(point.timestamp - (forty_day_old + 1800)) < 3600
        ]
        self.assertEqual(ten_day_points[0].resolution_minutes, TEN_MINUTES)
        self.assertEqual(forty_day_points[0].resolution_minutes, SIXTY_MINUTES)
        self.assertFalse(forty_day_points[0].stats_complete)

    async def test_display_query_aligns_twelve_hour_buckets_to_shanghai_midnight(self):
        shanghai = ZoneInfo("Asia/Shanghai")
        database = await self.open_database()
        server = await database.add_server("100", "主服", "main.example.com")
        morning_a = int(datetime(2026, 5, 1, 0, 30, tzinfo=shanghai).timestamp())
        morning_b = int(datetime(2026, 5, 1, 11, 30, tzinfo=shanghai).timestamp())
        afternoon = int(datetime(2026, 5, 1, 12, 30, tzinfo=shanghai).timestamp())
        day_start = int(datetime(2026, 5, 1, 0, 0, tzinfo=shanghai).timestamp())
        day_end = int(datetime(2026, 5, 2, 0, 0, tzinfo=shanghai).timestamp())

        await database.record_samples(
            [
                ("100", server["id"], morning_a, 2),
                ("100", server["id"], morning_b, 6),
                ("100", server["id"], afternoon, 4),
            ]
        )
        points = await database.get_trend_points(
            "100",
            server["id"],
            day_start,
            day_end,
            interval_seconds=12 * 3600,
        )

        self.assertEqual(len(points), 2)
        self.assertEqual(points[0].timestamp, day_start + 6 * 3600)
        self.assertEqual(points[0].count, 6)
        self.assertAlmostEqual(points[0].avg_count, 4.0)
        self.assertAlmostEqual(points[0].active_minutes, 2.0)
        self.assertEqual(points[1].timestamp, day_start + 18 * 3600)
        self.assertEqual(points[1].count, 4)

    async def test_schema_v3_upgrade_preserves_points_and_allows_mixed_resolution(self):
        database = await self.open_database()
        server = await database.add_server("100", "主服", "main.example.com")

        async with database._transaction() as connection:
            await connection.execute("DROP INDEX idx_trend_rollup")
            await connection.execute(
                "ALTER TABLE trend_points RENAME TO trend_points_v4_backup"
            )
            await connection.execute(
                """
                CREATE TABLE trend_points (
                    scope_id TEXT NOT NULL,
                    server_id INTEGER NOT NULL,
                    bucket_start INTEGER NOT NULL,
                    bucket_minutes INTEGER NOT NULL
                        CHECK (bucket_minutes IN (10, 30, 60)),
                    max_online INTEGER NOT NULL CHECK (max_online >= 0),
                    sample_count INTEGER NOT NULL DEFAULT 1 CHECK (sample_count > 0),
                    PRIMARY KEY (scope_id, server_id, bucket_start),
                    FOREIGN KEY (scope_id, server_id)
                        REFERENCES servers(scope_id, server_id) ON DELETE CASCADE
                ) WITHOUT ROWID
                """
            )
            await connection.execute(
                """
                INSERT INTO trend_points(
                    scope_id, server_id, bucket_start, bucket_minutes,
                    max_online, sample_count
                ) VALUES('100', ?, 12000, 10, 7, 3)
                """,
                (server["id"],),
            )
            await connection.execute("DROP TABLE trend_points_v4_backup")
            await connection.execute("PRAGMA user_version = 3")
            await connection.execute(
                "UPDATE meta SET value = '3' WHERE key = 'schema_version'"
            )

        await database.close()
        upgraded = McDatabase(self.data_dir / DATABASE_FILENAME)
        await upgraded.initialize()
        self.database = upgraded

        await upgraded.record_sample("100", server["id"], 12_000, 9)
        points = await upgraded.get_trend_points("100", server["id"], 12_000, 12_600)
        self.assertEqual(
            {
                (point.resolution_minutes, point.count, point.sample_count)
                for point in points
            },
            {(ONE_MINUTE, 9, 1), (TEN_MINUTES, 7, 3)},
        )

        cursor = await upgraded.connection.execute("PRAGMA table_info('trend_points')")
        primary_key = [
            row["name"]
            for row in sorted(
                (row for row in await cursor.fetchall() if int(row["pk"]) > 0),
                key=lambda row: int(row["pk"]),
            )
        ]
        self.assertEqual(
            primary_key,
            ["scope_id", "server_id", "bucket_start", "bucket_minutes"],
        )

    async def test_schema_v4_upgrade_adds_failure_gap_storage(self):
        database = await self.open_database()
        server = await database.add_server("100", "主服", "main.example.com")
        await database.record_sample("100", server["id"], 12_345, 7)

        async with database._transaction() as connection:
            await connection.execute("DROP TABLE trend_gaps")
            await connection.execute("PRAGMA user_version = 4")
            await connection.execute(
                "UPDATE meta SET value = '4' WHERE key = 'schema_version'"
            )

        await database.close()
        upgraded = McDatabase(self.data_dir / DATABASE_FILENAME)
        await upgraded.initialize()
        self.database = upgraded

        cursor = await upgraded.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'trend_gaps'"
        )
        self.assertIsNotNone(await cursor.fetchone())
        cursor = await upgraded.connection.execute("PRAGMA index_list('trend_gaps')")
        indexes = {row["name"]: bool(row["unique"]) for row in await cursor.fetchall()}
        self.assertTrue(indexes["idx_trend_gaps_open"])
        self.assertEqual(
            [
                point.count
                for point in await upgraded.get_trend_points("100", 1, 12_000, 13_000)
            ],
            [7],
        )

    async def test_schema_v1_upgrades_indexes_without_losing_data(self):
        database = await self.open_database()
        server = await database.add_server("100", "主服", "main.example.com")
        await database.record_sample("100", server["id"], 12_345, 7)

        async with database._transaction() as connection:
            await connection.execute("DROP INDEX idx_servers_active_scope_host")
            await connection.execute("DROP INDEX idx_servers_active_scope_name")
            await connection.execute("DROP INDEX idx_trend_rollup")
            await connection.execute(
                "CREATE INDEX idx_servers_host ON servers(host)"
            )
            await connection.execute(
                """
                CREATE INDEX idx_trend_time
                ON trend_points(scope_id, server_id, bucket_start)
                """
            )
            await connection.execute("PRAGMA user_version = 1")
            await connection.execute(
                "UPDATE meta SET value = '1' WHERE key = 'schema_version'"
            )

        await database.close()
        upgraded = McDatabase(self.data_dir / DATABASE_FILENAME)
        await upgraded.initialize()
        self.database = upgraded

        cursor = await upgraded.connection.execute("PRAGMA user_version")
        self.assertEqual((await cursor.fetchone())[0], SCHEMA_VERSION)
        self.assertEqual(await upgraded.get_meta("schema_version"), str(SCHEMA_VERSION))
        self.assertEqual((await upgraded.get_server("100", "1"))["name"], "主服")
        self.assertEqual(
            [
                point.count
                for point in await upgraded.get_trend_points("100", 1, 12_000, 13_000)
            ],
            [7],
        )

        async def indexes(table):
            cursor = await upgraded.connection.execute(f"PRAGMA index_list('{table}')")
            return {
                row["name"]: bool(row["unique"])
                for row in await cursor.fetchall()
            }

        server_indexes = await indexes("servers")
        trend_indexes = await indexes("trend_points")
        self.assertIn("idx_servers_active_scope_host", server_indexes)
        self.assertTrue(server_indexes["idx_servers_active_scope_host"])
        self.assertIn("idx_servers_active_scope_name", server_indexes)
        self.assertTrue(server_indexes["idx_servers_active_scope_name"])
        self.assertNotIn("idx_servers_host", server_indexes)
        self.assertNotIn("idx_servers_scope_host", server_indexes)
        self.assertIn("idx_trend_rollup", trend_indexes)
        self.assertNotIn("idx_trend_time", trend_indexes)

        cursor = await upgraded.connection.execute(
            """
            EXPLAIN QUERY PLAN
            SELECT scope_id, server_id, MAX(max_online)
            FROM trend_points
            WHERE bucket_minutes IN (10, 30) AND bucket_start < ?
            GROUP BY scope_id, server_id
            """,
            (20_000,),
        )
        plan = "\n".join(row["detail"] for row in await cursor.fetchall())
        self.assertIn("idx_trend_rollup", plan)

    async def test_schema_v3_rejects_ambiguous_duplicate_hosts(self):
        database = await self.open_database()
        await database.add_server("100", "一号服", "same.example.com")
        async with database._transaction() as connection:
            await connection.execute("DROP INDEX idx_servers_active_scope_host")
            await connection.execute(
                "CREATE INDEX idx_servers_scope_host ON servers(scope_id, host)"
            )
            await connection.execute(
                """
                INSERT INTO servers(
                    scope_id, server_id, name, host, created_time,
                    last_success_time, failed_count
                ) VALUES('100', 2, '二号服', 'same.example.com', 1, 1, 0)
                """
            )
            await connection.execute("PRAGMA user_version = 2")
            await connection.execute(
                "UPDATE meta SET value = '2' WHERE key = 'schema_version'"
            )
        await database.close()
        self.database = None

        incompatible = McDatabase(self.data_dir / DATABASE_FILENAME)
        with self.assertRaisesRegex(RuntimeError, r"重复地址"):
            await incompatible.initialize()

        self.assertIsNone(incompatible._connection)

    async def test_imports_current_old_and_single_trend_formats_once(self):
        now = 2_000_000_000
        current_path = self.data_dir / "100.json"
        current_data = {
            "version": "2.3",
            "next_id": 12,
            "last_cleanup": now - 100,
            "servers": {
                "9": {
                    "id": 9,
                    "name": "九号服",
                    "host": "nine.example.com",
                    "created_time": now - 1000,
                    "last_success_time": now - 100,
                    "last_failed_time": None,
                    "failed_count": 0,
                }
            },
            "trends": {
                "9": {
                    "history": [
                        {"ts": now - 3000, "count": 3},
                        {"ts": now - 2990, "count": 8},
                    ]
                }
            },
        }
        current_text = json.dumps(current_data, ensure_ascii=False)
        current_path.write_text(current_text, encoding="utf-8")

        (self.data_dir / "200.json").write_text(
            json.dumps(
                {"旧服": {"name": "旧服", "host": "old.example.com"}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.data_dir / "300.json").write_text(
            json.dumps(
                {
                    "version": "2.2",
                    "servers": {
                        "3": {"id": 3, "name": "三号服", "host": "three.example.com"}
                    },
                    "trend": {
                        "server_id": "3",
                        "history": [{"ts": now - 2 * DAY_SECONDS, "count": 6}],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.data_dir / "100.invalid-20260101.json").write_text("{", encoding="utf-8")

        database = await self.open_database(now=now)
        self.assertTrue((self.data_dir / DATABASE_FILENAME).exists())
        self.assertEqual(current_path.read_text(encoding="utf-8"), current_text)
        self.assertEqual((await database.get_server("100", "9"))["name"], "九号服")
        self.assertEqual((await database.get_server("200", "1"))["name"], "旧服")
        self.assertEqual((await database.get_server("300", "3"))["name"], "三号服")

        points = await database.get_trend_points("100", 9, now - 4000, now)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].count, 8)
        self.assertEqual(points[0].resolution_minutes, ONE_MINUTE)

        old_points = await database.get_trend_points(
            "300",
            3,
            now - 3 * DAY_SECONDS,
            now,
        )
        self.assertEqual(old_points[0].resolution_minutes, FIVE_MINUTES)
        self.assertTrue(old_points[0].stats_complete)
        self.assertAlmostEqual(old_points[0].avg_count, 6.0)
        self.assertIsNotNone(await database.get_meta("legacy_imported_at"))

        added = await database.add_server("100", "十二号服", "twelve.example.com")
        self.assertEqual(added["id"], 12)
        await database.close()
        self.database = None

        current_data["servers"]["10"] = {
            "id": 10,
            "name": "不应再次导入",
            "host": "skip.example.com",
        }
        current_path.write_text(json.dumps(current_data), encoding="utf-8")
        database = await self.open_database(now=now + 1)
        self.assertIsNone(await database.get_server("100", "10"))

    async def test_corrupt_primary_json_leaves_no_database(self):
        broken = self.data_dir / "100.json"
        broken.write_text("{not-json", encoding="utf-8")

        with self.assertRaises(LegacyMigrationError):
            await McDatabase.open_or_migrate(self.data_dir, now=2_000_000_000)

        self.assertEqual(broken.read_text(encoding="utf-8"), "{not-json")
        self.assertFalse((self.data_dir / DATABASE_FILENAME).exists())
        self.assertEqual(
            list(self.data_dir.glob(f"{DATABASE_FILENAME}.importing*")),
            [],
        )

    async def test_invalid_legacy_fields_abort_entire_migration(self):
        (self.data_dir / "100.json").write_text(
            json.dumps(
                {
                    "version": "2.3",
                    "servers": {
                        "1": {"id": 1, "name": "缺地址服"},
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(LegacyMigrationError, r"host 缺失"):
            await McDatabase.open_or_migrate(self.data_dir)

        self.assertFalse((self.data_dir / DATABASE_FILENAME).exists())
        self.assertEqual(
            list(self.data_dir.glob(f"{DATABASE_FILENAME}.importing*")),
            [],
        )

    async def test_invalid_trend_point_and_future_version_are_rejected(self):
        invalid_trend = {
            "version": "2.3",
            "servers": {
                "1": {"id": 1, "name": "主服", "host": "main.example.com"},
            },
            "trends": {"1": {"history": [{"ts": "bad", "count": 2}]}},
        }
        path = self.data_dir / "100.json"
        path.write_text(json.dumps(invalid_trend), encoding="utf-8")

        with self.assertRaisesRegex(LegacyMigrationError, r"history\[0\]\.ts"):
            await McDatabase.open_or_migrate(self.data_dir)

        invalid_trend["version"] = "3.0"
        invalid_trend["trends"] = {}
        path.write_text(json.dumps(invalid_trend), encoding="utf-8")
        with self.assertRaisesRegex(LegacyMigrationError, r"不支持的数据版本"):
            await McDatabase.open_or_migrate(self.data_dir)

        self.assertFalse((self.data_dir / DATABASE_FILENAME).exists())

    async def test_cancelled_first_migration_removes_unique_temporary_database(self):
        (self.data_dir / "100.json").write_text(
            json.dumps(
                {"服务器": {"name": "服务器", "host": "main.example.com"}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        import_started = asyncio.Event()
        never_release = asyncio.Event()

        async def blocked_import(_database, _legacy_data, *, now):
            del now
            import_started.set()
            await never_release.wait()

        with patch.object(McDatabase, "import_legacy_data", blocked_import):
            task = asyncio.create_task(McDatabase.open_or_migrate(self.data_dir))
            await asyncio.wait_for(import_started.wait(), timeout=1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        self.assertFalse((self.data_dir / DATABASE_FILENAME).exists())
        self.assertEqual(
            list(self.data_dir.glob(f"{DATABASE_FILENAME}.importing*")),
            [],
        )

    async def test_concurrent_first_open_builds_one_complete_database(self):
        (self.data_dir / "100.json").write_text(
            json.dumps(
                {"服务器": {"name": "服务器", "host": "main.example.com"}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        first, second = await asyncio.gather(
            McDatabase.open_or_migrate(self.data_dir),
            McDatabase.open_or_migrate(self.data_dir),
        )
        try:
            self.assertEqual((await first.get_server("100", "1"))["name"], "服务器")
            self.assertEqual((await second.get_server("100", "1"))["name"], "服务器")
            self.assertEqual(
                list(self.data_dir.glob(f"{DATABASE_FILENAME}.importing*")),
                [],
            )
        finally:
            await first.close()
            await second.close()

    async def test_migration_preserves_empty_scope_dot_json(self):
        (self.data_dir / ".json").write_text(
            json.dumps(
                {
                    "version": "2.3",
                    "servers": {
                        "1": {
                            "id": 1,
                            "name": "私聊服",
                            "host": "private.example.com",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        database = await self.open_database()

        self.assertEqual((await database.get_server("", "1"))["name"], "私聊服")

    async def test_cleanup_uses_recent_trend_as_success(self):
        now = 100 * DAY_SECONDS
        database = await self.open_database(now=now)
        stale = await database.add_server("100", "失联服", "stale.example.com")
        active = await database.add_server("100", "活跃服", "active.example.com")

        async with database._transaction() as connection:
            await connection.execute(
                "UPDATE servers SET last_success_time = 0 WHERE scope_id = '100'"
            )
        await database.record_sample("100", active["id"], now - DAY_SECONDS, 2)

        deleted = await database.cleanup_stale_servers("100", now=now)
        self.assertEqual([server["id"] for server in deleted], [stale["id"]])
        self.assertEqual(deleted[0]["deleted_time"], now)
        self.assertIsNotNone(await database.get_server("100", str(active["id"])))
        self.assertIsNone(await database.get_server("100", str(stale["id"])))
        archived = await database.get_server(
            "100", str(stale["id"]), include_deleted=True
        )
        self.assertIsNotNone(archived)
        self.assertEqual(archived["deleted_time"], now)

    async def test_soft_delete_allows_reusing_name_and_host_with_monotonic_id(self):
        database = await self.open_database()
        first = await database.add_server("100", "生存主服", "mc.example.com")
        self.assertEqual(first["id"], 1)
        await database.record_poll_results([("100", 1, 5)], timestamp=1000)
        await database.record_poll_results([("100", 1, None)], timestamp=1200)

        deleted = await database.delete_server("100", "生存主服", now=1500)
        self.assertEqual(deleted["id"], 1)
        self.assertEqual(deleted["deleted_time"], 1500)

        # 软删除后不参与后台采样、不计入配额、迟到采样不会再写入
        self.assertEqual(await database.get_all_server_targets(), [])
        self.assertEqual(await database.get_server_count("100"), 0)
        await database.record_poll_results([("100", 1, 9)], timestamp=1800)
        points = await database.get_trend_points("100", 1, 0, 2000)
        self.assertEqual([p.count for p in points], [5])
        # 软删除同时关闭开放故障区间
        gaps = await database.get_trend_gaps("100", 1, 0, 2000)
        self.assertEqual([(g.start_time, g.end_time) for g in gaps], [(1200, 1500)])

        # 同名同地址可重新添加，且 ID 单调递增为 2
        second = await database.add_server("100", "生存主服", "mc.example.com")
        self.assertIsNotNone(second)
        self.assertEqual(second["id"], 2)
        await database.delete_server("100", "2", now=2000)

        # 两个同名已删除服务器按名称 purge 会触发歧义错误，按 ID 可精准彻底删除
        with self.assertRaises(AmbiguousPurgeTargetError) as ctx:
            await database.purge_server("100", "生存主服")
        self.assertEqual([m["id"] for m in ctx.exception.matches], [1, 2])

        purged = await database.purge_server("100", "1")
        self.assertEqual(purged["id"], 1)
        self.assertEqual(await database.get_trend_points("100", 1, 0, 2000), [])
        self.assertEqual(await database.get_trend_gaps("100", 1, 0, 2000), [])
        # 再新建仍延续 ID=3，不复用已删除的 ID
        third = await database.add_server("100", "生存主服", "mc.example.com")
        self.assertEqual(third["id"], 3)

    async def test_schema_v6_upgrades_to_v7_preserving_trends_and_gaps(self):
        db_path = self.data_dir / DATABASE_FILENAME
        async with aiosqlite.connect(db_path) as connection:
            await connection.execute("PRAGMA foreign_keys = ON")
            await connection.executescript(
                """
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
                CREATE TABLE scopes (
                    scope_id TEXT PRIMARY KEY,
                    next_id INTEGER NOT NULL DEFAULT 1,
                    last_cleanup INTEGER
                ) WITHOUT ROWID;
                CREATE TABLE servers (
                    scope_id TEXT NOT NULL,
                    server_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    host TEXT NOT NULL,
                    created_time INTEGER NOT NULL,
                    last_success_time INTEGER,
                    last_failed_time INTEGER,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (scope_id, server_id),
                    UNIQUE (scope_id, name),
                    FOREIGN KEY (scope_id) REFERENCES scopes(scope_id) ON DELETE CASCADE
                ) WITHOUT ROWID;
                CREATE UNIQUE INDEX idx_servers_scope_host ON servers(scope_id, host);
                CREATE TABLE trend_points (
                    scope_id TEXT NOT NULL,
                    server_id INTEGER NOT NULL,
                    bucket_start INTEGER NOT NULL,
                    bucket_minutes INTEGER NOT NULL,
                    max_online INTEGER NOT NULL,
                    min_online INTEGER NOT NULL,
                    sum_online REAL NOT NULL,
                    active_minutes REAL NOT NULL DEFAULT 0,
                    weight_minutes INTEGER NOT NULL DEFAULT 1,
                    sample_count INTEGER NOT NULL DEFAULT 1,
                    stats_complete INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (scope_id, server_id, bucket_start, bucket_minutes),
                    FOREIGN KEY (scope_id, server_id) REFERENCES servers(scope_id, server_id) ON DELETE CASCADE
                ) WITHOUT ROWID;
                CREATE TABLE trend_gaps (
                    scope_id TEXT NOT NULL,
                    server_id INTEGER NOT NULL,
                    gap_start INTEGER NOT NULL,
                    gap_end INTEGER,
                    last_failure_time INTEGER NOT NULL,
                    failure_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (scope_id, server_id, gap_start),
                    FOREIGN KEY (scope_id, server_id) REFERENCES servers(scope_id, server_id) ON DELETE CASCADE
                ) WITHOUT ROWID;
                INSERT INTO meta VALUES('schema_version', '6');
                INSERT INTO scopes VALUES('100', 2, NULL);
                INSERT INTO servers VALUES('100', 1, '老服', 'old.example.com', 100, 200, NULL, 0);
                INSERT INTO trend_points VALUES('100', 1, 600, 1, 7, 7, 7.0, 1.0, 1, 1, 1);
                INSERT INTO trend_gaps VALUES('100', 1, 900, 1020, 960, 2);
                PRAGMA user_version = 6;
                """
            )
            await connection.commit()

        upgraded = McDatabase(db_path)
        await upgraded.initialize()
        self.database = upgraded

        self.assertEqual(await upgraded.get_meta("schema_version"), "7")
        cursor = await upgraded.connection.execute("PRAGMA foreign_keys")
        self.assertEqual((await cursor.fetchone())[0], 1)
        # 原趋势点和故障区间 100% 完整保留，未被重建表误级联删除
        points = await upgraded.get_trend_points("100", 1, 0, 2000)
        gaps = await upgraded.get_trend_gaps("100", 1, 0, 2000)
        self.assertEqual([p.count for p in points], [7])
        self.assertEqual([(g.start_time, g.end_time) for g in gaps], [(900, 1020)])
        # 软删除后可同名同址重建
        await upgraded.delete_server("100", "1", now=1500)
        recreated = await upgraded.add_server("100", "老服", "old.example.com")
        self.assertEqual(recreated["id"], 2)


if __name__ == "__main__":
    unittest.main()
