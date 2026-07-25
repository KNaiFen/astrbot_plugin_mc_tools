import json
import unittest
from pathlib import Path

from script.group_sharing import GroupSharingResolver
from script.rcon_config import (
    RconConfigError,
    RconConfigResolver,
    RconPasswordError,
    migrate_legacy_rcon_config,
    normalize_rcon_host,
    rcon_host_from_server_address,
)


ROOT = Path(__file__).resolve().parents[1]


def rcon_entry(**overrides):
    entry = {
        "__template_key": "rcon_server",
        "enabled": True,
        "group_id": "10000",
        "server_id": 3,
        "rcon_host": "127.0.0.1",
        "rcon_port": 25575,
        "rcon_password": "secret",
    }
    entry.update(overrides)
    return entry


def rcon_group_entry(**overrides):
    entry = {
        "__template_key": "rcon_server",
        "enabled": True,
        "group_id": "10000",
        "servers": json.dumps(
            [
                {
                    "server_id": 3,
                    "rcon_host": "127.0.0.1",
                    "rcon_port": 25575,
                    "rcon_password": "secret",
                }
            ]
        ),
    }
    entry.update(overrides)
    return entry


class RconConfigTests(unittest.TestCase):
    def setUp(self):
        self.sharing = GroupSharingResolver.from_config(
            {
                "shared_group_sets": [
                    {
                        "enabled": True,
                        "main_group_id": "10000",
                        "child_group_ids": ["10001"],
                    }
                ]
            }
        )

    def test_schema_defines_independent_rcon_template_list(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        rcon = schema["rcon_server_configs"]
        items = rcon["templates"]["rcon_server"]["items"]

        self.assertEqual(rcon["type"], "template_list")
        self.assertEqual(rcon["default"], [])
        self.assertEqual(items["group_id"]["type"], "string")
        self.assertNotIn("server_id", items)
        self.assertEqual(items["servers"]["type"], "text")
        self.assertTrue(items["servers"]["editor_mode"])
        self.assertEqual(items["servers"]["default"], "[]")

    def test_enabled_entries_are_normalized_and_resolved(self):
        resolver = RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    rcon_entry(
                        group_id=" 10000 ",
                        server_id="3",
                        rcon_host="LOCALHOST.",
                        rcon_port="25576",
                        rcon_password="env:MC_RCON_3",
                    ),
                    rcon_entry(enabled=False, group_id="", rcon_password=""),
                ]
            },
            self.sharing,
        )

        target = resolver.get("10000", 3)
        self.assertEqual(target.host, "localhost")
        self.assertEqual(target.port, 25576)
        self.assertEqual(target.resolve_password({"MC_RCON_3": "resolved"}), "resolved")
        self.assertIsNone(resolver.get("10000", 4))

    def test_one_group_entry_can_bind_independent_servers(self):
        resolver = RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    rcon_group_entry(
                        servers=json.dumps(
                            [
                                {
                                    "server_id": 1,
                                    "rcon_host": "127.0.0.1",
                                    "rcon_port": 25571,
                                    "rcon_password": "one",
                                },
                                {
                                    "server_id": 2,
                                    "rcon_host": "192.168.1.2",
                                    "rcon_port": 25572,
                                    "rcon_password": "two",
                                },
                                {
                                    "server_id": 14,
                                    "rcon_host": "rcon.example.com",
                                    "rcon_port": 25575,
                                    "rcon_password": "env:MC_RCON_14",
                                },
                            ]
                        )
                    ),
                ]
            },
            self.sharing,
        )

        self.assertEqual(
            [config.server_id for config in resolver.configs],
            [1, 2, 14],
        )
        self.assertEqual(resolver.get("10000", 1).host, "127.0.0.1")
        self.assertEqual(resolver.get("10000", 1).port, 25571)
        self.assertEqual(resolver.get("10000", 2).host, "192.168.1.2")
        self.assertEqual(resolver.get("10000", 2).port, 25572)
        self.assertEqual(resolver.get("10000", 14).host, "rcon.example.com")
        self.assertEqual(resolver.get("10000", 14).port, 25575)
        self.assertEqual(
            resolver.get("10000", 14).resolve_password({"MC_RCON_14": "resolved"}),
            "resolved",
        )
        self.assertIsNone(resolver.get("10000", 3))
        self.assertEqual(
            [config.server_id for config in resolver.for_group(" 10000 ")],
            [1, 2, 14],
        )
        self.assertEqual(resolver.for_group("10001"), ())

    def test_disabled_server_in_group_can_be_incomplete(self):
        resolver = RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    rcon_group_entry(servers='[{"enabled":false}]'),
                ]
            },
            self.sharing,
        )

        self.assertEqual(resolver.configs, ())

    def test_legacy_entries_are_merged_without_sharing_connections(self):
        config = {
            "rcon_server_configs": [
                rcon_entry(server_id=1, rcon_host="127.0.0.1", rcon_port=25571),
                rcon_entry(server_id=14, rcon_host="192.168.1.14", rcon_port=25574),
            ]
        }

        self.assertTrue(migrate_legacy_rcon_config(config))
        self.assertEqual(len(config["rcon_server_configs"]), 1)
        grouped = config["rcon_server_configs"][0]
        records = json.loads(grouped["servers"])
        self.assertEqual([record["server_id"] for record in records], [1, 14])
        self.assertEqual(records[0]["rcon_port"], 25571)
        self.assertEqual(records[1]["rcon_host"], "192.168.1.14")

        resolver = RconConfigResolver.from_config(config, self.sharing)
        self.assertEqual(resolver.get("10000", 1).port, 25571)
        self.assertEqual(resolver.get("10000", 14).port, 25574)
        self.assertFalse(migrate_legacy_rcon_config(config))

    def test_legacy_entry_with_new_default_is_still_migrated(self):
        config = {
            "rcon_server_configs": [
                rcon_entry(server_id=14, servers="[]"),
            ]
        }

        self.assertTrue(migrate_legacy_rcon_config(config))
        records = json.loads(config["rcon_server_configs"][0]["servers"])
        self.assertEqual(records[0]["server_id"], 14)

    def test_disabled_legacy_child_entry_remains_ignored_after_migration(self):
        config = {
            "rcon_server_configs": [
                rcon_entry(enabled=False, group_id="10001"),
            ]
        }

        self.assertTrue(migrate_legacy_rcon_config(config))
        self.assertFalse(config["rcon_server_configs"][0]["enabled"])
        resolver = RconConfigResolver.from_config(config, self.sharing)
        self.assertEqual(resolver.configs, ())

    def test_empty_host_and_private_ip_are_allowed(self):
        self.assertIsNone(normalize_rcon_host(""))
        self.assertEqual(normalize_rcon_host("192.168.1.10"), "192.168.1.10")
        self.assertEqual(normalize_rcon_host("[::1]"), "::1")
        self.assertEqual(
            rcon_host_from_server_address("Example.COM:25565"),
            "example.com",
        )
        self.assertEqual(
            rcon_host_from_server_address("[::1]:25565"),
            "::1",
        )

    def test_plaintext_password_is_preserved(self):
        resolver = RconConfigResolver.from_config(
            {"rcon_server_configs": [rcon_entry(rcon_password=" has spaces ")]},
            self.sharing,
        )

        self.assertEqual(resolver.get("10000", 3).resolve_password({}), " has spaces ")

    def test_missing_environment_variable_is_runtime_error(self):
        resolver = RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    rcon_entry(rcon_password="env:NOT_CONFIGURED")
                ]
            },
            self.sharing,
        )

        with self.assertRaisesRegex(RconPasswordError, "NOT_CONFIGURED"):
            resolver.get("10000", 3).resolve_password({})

        with self.assertRaisesRegex(RconPasswordError, "控制字符"):
            resolver.get("10000", 3).resolve_password(
                {"NOT_CONFIGURED": "secret\nvalue"}
            )

    def test_invalid_entries_are_rejected(self):
        invalid = (
            ({"rcon_server_configs": {}}, "必须是列表"),
            ({"rcon_server_configs": [None]}, "必须是对象"),
            ({"rcon_server_configs": [rcon_entry(group_id="")]}, "不能为空"),
            ({"rcon_server_configs": [rcon_entry(server_id=0)]}, "正整数"),
            ({"rcon_server_configs": [rcon_entry(rcon_port=65536)]}, "1 至 65535"),
            ({"rcon_server_configs": [rcon_entry(rcon_host="http://host")]}, "协议"),
            ({"rcon_server_configs": [rcon_entry(rcon_host="host:25575")]}, "端口必须单独填写"),
            ({"rcon_server_configs": [rcon_entry(rcon_password="")]}, "不能为空"),
            ({"rcon_server_configs": [rcon_entry(rcon_password="env:BAD-NAME")]}, "变量名格式"),
            ({"rcon_server_configs": [rcon_entry(group_id="10001")]}, "绑定子群"),
            ({"rcon_server_configs": [rcon_group_entry(servers=[])]}, "必须是 JSON 数组文本"),
            ({"rcon_server_configs": [rcon_group_entry(servers="[]")]}, "至少需要"),
            (
                {"rcon_server_configs": [rcon_group_entry(servers="bad")]},
                "不是有效 JSON",
            ),
            (
                {"rcon_server_configs": [rcon_group_entry(servers='{"server_id":3}')]},
                "顶层必须是数组",
            ),
            (
                {"rcon_server_configs": [rcon_group_entry(servers='["bad"]')]},
                "第 1 项必须是对象",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers='[{"server_id":3,"server_id":4,"rcon_password":"secret"}]'
                        )
                    ]
                },
                "字段 'server_id' 重复",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers='[{"server_id":3,"rcon_password":"secret","rcon_prot":25575}]'
                        )
                    ]
                },
                "未知字段：rcon_prot",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers='[{"server_id":3,"rcon_password":"secret","rcon_port":NaN}]'
                        )
                    ]
                },
                "非有限数值 NaN",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers='[{"server_id":0,"rcon_password":"secret"}]'
                        )
                    ]
                },
                "正整数",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers='[{"server_id":3,"rcon_password":"secret","rcon_port":65536}]'
                        )
                    ]
                },
                "1 至 65535",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers=(
                                '[{"server_id":3,"rcon_password":"one"},'
                                '{"server_id":3,"rcon_password":"two"}]'
                            )
                        )
                    ]
                },
                "被重复配置",
            ),
            (
                {"rcon_server_configs": [rcon_entry(), rcon_entry()]},
                "被重复配置",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(),
                        rcon_group_entry(
                            servers=json.dumps(
                                [
                                    {
                                        "server_id": 4,
                                        "rcon_host": "127.0.0.1",
                                        "rcon_port": 25575,
                                        "rcon_password": "secret",
                                    }
                                ]
                            )
                        ),
                    ]
                },
                "群配置重复",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(),
                        rcon_entry(server_id=4),
                    ]
                },
                "同时存在新旧",
            ),
        )

        for config, message in invalid:
            with self.subTest(message=message):
                with self.assertRaisesRegex(RconConfigError, message):
                    RconConfigResolver.from_config(config, self.sharing)

    def test_group_server_count_is_bounded(self):
        servers = [
            {"server_id": server_id, "rcon_password": "secret"}
            for server_id in range(1, 52)
        ]

        with self.assertRaisesRegex(RconConfigError, "最多配置 50 台"):
            RconConfigResolver.from_config(
                {
                    "rcon_server_configs": [
                        rcon_group_entry(servers=json.dumps(servers))
                    ]
                },
                self.sharing,
            )


if __name__ == "__main__":
    unittest.main()
