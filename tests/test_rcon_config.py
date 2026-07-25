import copy
import json
import unittest
from pathlib import Path

from script.group_sharing import GroupSharingResolver
from script.rcon_config import (
    RconConfigError,
    RconConfigResolver,
    RconPasswordError,
    migrate_rcon_config_to_server_entries,
    normalize_rcon_host,
    rcon_host_from_server_address,
)


ROOT = Path(__file__).resolve().parents[1]


def rcon_entry(**overrides):
    entry = {
        "__template_key": "rcon_server",
        "enabled": True,
        "group_id": "10000",
        "server_id": "3",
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

    def test_schema_defines_single_server_native_fields(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        rcon = schema["rcon_server_configs"]
        template = rcon["templates"]["rcon_server"]
        items = template["items"]

        self.assertEqual(rcon["type"], "template_list")
        self.assertEqual(rcon["default"], [])
        self.assertEqual(template["display_item"], "server_id")
        self.assertEqual(items["group_id"]["type"], "string")
        self.assertEqual(items["server_id"]["type"], "string")
        self.assertEqual(items["rcon_host"]["type"], "string")
        self.assertEqual(items["rcon_port"]["type"], "int")
        self.assertEqual(items["rcon_port"]["default"], 25575)
        self.assertEqual(items["rcon_password"]["type"], "string")
        self.assertNotIn("servers", items)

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

    def test_multiple_cards_can_bind_independent_servers(self):
        resolver = RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    rcon_entry(
                        server_id="1",
                        rcon_host="127.0.0.1",
                        rcon_port=25571,
                        rcon_password="one",
                    ),
                    rcon_entry(
                        server_id="2",
                        rcon_host="192.168.1.2",
                        rcon_port=25572,
                        rcon_password="two",
                    ),
                    rcon_entry(
                        server_id="14",
                        rcon_host="rcon.example.com",
                        rcon_port=25575,
                        rcon_password="env:MC_RCON_14",
                    ),
                ]
            },
            self.sharing,
        )

        self.assertEqual([config.server_id for config in resolver.configs], [1, 2, 14])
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
        self.assertEqual(
            [config.server_id for config in resolver.for_group(" 10000 ")],
            [1, 2, 14],
        )
        self.assertEqual(resolver.for_group("10001"), ())

    def test_grouped_json_is_expanded_without_sharing_connections(self):
        config = {
            "rcon_server_configs": [
                rcon_group_entry(
                    group_id=" 10000 ",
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
                    ),
                )
            ]
        }

        self.assertTrue(migrate_rcon_config_to_server_entries(config))
        entries = config["rcon_server_configs"]
        self.assertEqual(len(entries), 3)
        self.assertEqual([entry["group_id"] for entry in entries], ["10000"] * 3)
        self.assertEqual([entry["server_id"] for entry in entries], ["1", "2", "14"])
        self.assertTrue(all("servers" not in entry for entry in entries))
        self.assertEqual(entries[0]["rcon_port"], 25571)
        self.assertEqual(entries[1]["rcon_host"], "192.168.1.2")
        self.assertEqual(entries[2]["rcon_password"], "env:MC_RCON_14")

        resolver = RconConfigResolver.from_config(config, self.sharing)
        self.assertEqual(resolver.get("10000", 1).port, 25571)
        self.assertEqual(resolver.get("10000", 14).port, 25575)
        self.assertFalse(migrate_rcon_config_to_server_entries(config))

    def test_grouped_migration_preserves_effective_disabled_state(self):
        config = {
            "rcon_server_configs": [
                rcon_group_entry(
                    enabled=False,
                    servers=json.dumps(
                        [
                            {
                                "server_id": 1,
                                "rcon_host": "127.0.0.1",
                                "rcon_port": 25571,
                                "rcon_password": "one",
                            },
                            {"enabled": "ignored while the group is disabled"},
                        ]
                    ),
                )
            ]
        }

        self.assertTrue(migrate_rcon_config_to_server_entries(config))
        entries = config["rcon_server_configs"]
        self.assertEqual([entry["enabled"] for entry in entries], [False, False])
        self.assertEqual(entries[1]["server_id"], "")
        self.assertEqual(RconConfigResolver.from_config(config, self.sharing).configs, ())

    def test_disabled_empty_grouped_entry_becomes_disabled_card(self):
        config = {
            "rcon_server_configs": [
                rcon_group_entry(enabled=False, group_id="10000", servers="[]")
            ]
        }

        self.assertTrue(migrate_rcon_config_to_server_entries(config))
        self.assertEqual(
            config["rcon_server_configs"],
            [
                {
                    "__template_key": "rcon_server",
                    "enabled": False,
                    "group_id": "10000",
                    "server_id": "",
                    "rcon_host": "",
                    "rcon_port": 25575,
                    "rcon_password": "",
                }
            ],
        )
        self.assertEqual(RconConfigResolver.from_config(config, self.sharing).configs, ())

    def test_flat_entries_are_not_repeatedly_migrated(self):
        config = {"rcon_server_configs": [rcon_entry(server_id="1"), rcon_entry(server_id="14")]}
        original_entries = copy.deepcopy(config["rcon_server_configs"])

        self.assertFalse(migrate_rcon_config_to_server_entries(config))
        self.assertEqual(config["rcon_server_configs"], original_entries)

    def test_legacy_flat_integer_server_id_is_normalized_for_the_form(self):
        config = {"rcon_server_configs": [rcon_entry(server_id=14)]}

        self.assertTrue(migrate_rcon_config_to_server_entries(config))
        self.assertEqual(config["rcon_server_configs"][0]["server_id"], "14")
        self.assertEqual(
            RconConfigResolver.from_config(config, self.sharing).get("10000", 14).port,
            25575,
        )

    def test_legacy_flat_placeholder_is_removed(self):
        config = {"rcon_server_configs": [rcon_entry(server_id="14", servers="[]")]}

        self.assertTrue(migrate_rcon_config_to_server_entries(config))
        self.assertNotIn("servers", config["rcon_server_configs"][0])
        self.assertEqual(
            RconConfigResolver.from_config(config, self.sharing).get("10000", 14).port,
            25575,
        )

    def test_disabled_card_can_be_incomplete(self):
        resolver = RconConfigResolver.from_config(
            {"rcon_server_configs": [{"enabled": False}]},
            self.sharing,
        )

        self.assertEqual(resolver.configs, ())

    def test_migration_does_not_partially_replace_invalid_grouped_data(self):
        config = {
            "rcon_server_configs": [
                rcon_group_entry(),
                rcon_group_entry(servers="not json"),
            ]
        }
        original = copy.deepcopy(config)

        with self.assertRaisesRegex(RconConfigError, "不是有效 JSON"):
            migrate_rcon_config_to_server_entries(config)

        self.assertEqual(config, original)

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
            {"rcon_server_configs": [rcon_entry(rcon_password="env:NOT_CONFIGURED")]},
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
            (
                {"rcon_server_configs": [rcon_entry(rcon_host="host:25575")]},
                "端口必须单独填写",
            ),
            ({"rcon_server_configs": [rcon_entry(rcon_password="")]}, "不能为空"),
            (
                {"rcon_server_configs": [rcon_entry(rcon_password="env:BAD-NAME")]},
                "变量名格式",
            ),
            ({"rcon_server_configs": [rcon_entry(group_id="10001")]}, "绑定子群"),
            ({"rcon_server_configs": [rcon_entry(rcon_extra="bad")]}, "未知字段"),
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
                            servers=(
                                '[{"server_id":3,"server_id":4,'
                                '"rcon_password":"secret"}]'
                            )
                        )
                    ]
                },
                "字段 'server_id' 重复",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers=(
                                '[{"server_id":3,"rcon_password":"secret",'
                                '"rcon_prot":25575}]'
                            )
                        )
                    ]
                },
                "未知字段：rcon_prot",
            ),
            (
                {
                    "rcon_server_configs": [
                        rcon_group_entry(
                            servers=(
                                '[{"server_id":3,"rcon_password":"secret",'
                                '"rcon_port":NaN}]'
                            )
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
                            servers=(
                                '[{"server_id":3,"rcon_password":"secret",'
                                '"rcon_port":65536}]'
                            )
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
                        rcon_entry(server_id="3", servers='[{"server_id":4}]')
                    ]
                },
                "不能同时包含单服务器字段和 servers JSON",
            ),
        )

        for config, message in invalid:
            with self.subTest(message=message):
                with self.assertRaisesRegex(RconConfigError, message):
                    RconConfigResolver.from_config(config, self.sharing)

    def test_group_server_count_is_bounded(self):
        entries = [
            rcon_entry(server_id=str(server_id)) for server_id in range(1, 52)
        ]

        with self.assertRaisesRegex(RconConfigError, "最多配置 50 台"):
            RconConfigResolver.from_config(
                {"rcon_server_configs": entries},
                self.sharing,
            )


if __name__ == "__main__":
    unittest.main()
