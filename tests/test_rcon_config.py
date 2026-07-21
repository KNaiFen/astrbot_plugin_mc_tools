import json
import unittest
from pathlib import Path

from script.group_sharing import GroupSharingResolver
from script.rcon_config import (
    RconConfigError,
    RconConfigResolver,
    RconPasswordError,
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
        self.assertEqual(items["server_id"]["type"], "int")
        self.assertEqual(items["rcon_port"]["default"], 25575)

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
            (
                {"rcon_server_configs": [rcon_entry(), rcon_entry()]},
                "被重复配置",
            ),
        )

        for config, message in invalid:
            with self.subTest(message=message):
                with self.assertRaisesRegex(RconConfigError, message):
                    RconConfigResolver.from_config(config, self.sharing)


if __name__ == "__main__":
    unittest.main()
