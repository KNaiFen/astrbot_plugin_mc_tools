import json
import unittest
from pathlib import Path

from script.group_sharing import (
    GroupSharingConfigError,
    GroupSharingResolver,
)


ROOT = Path(__file__).resolve().parents[1]


def share(
    main_group_id,
    child_group_ids=(),
    *,
    enabled=True,
    notify=False,
    notification_groups=(),
    notification_servers=(),
):
    return {
        "__template_key": "main_group",
        "enabled": enabled,
        "main_group_id": main_group_id,
        "child_group_ids": list(child_group_ids),
        "notify_player_changes_enabled": notify,
        "notification_group_ids": list(notification_groups),
        "notification_server_ids": list(notification_servers),
    }


class GroupSharingTests(unittest.TestCase):
    def test_schema_uses_supported_template_list_shape(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))

        sharing = schema["shared_group_sets"]
        template = sharing["templates"]["main_group"]
        self.assertEqual(sharing["type"], "template_list")
        self.assertEqual(sharing["default"], [])
        self.assertEqual(template["items"]["enabled"]["type"], "bool")
        self.assertEqual(template["items"]["main_group_id"]["type"], "string")
        self.assertEqual(template["items"]["child_group_ids"]["type"], "list")
        self.assertEqual(
            template["items"]["notify_player_changes_enabled"]["type"],
            "bool",
        )
        self.assertEqual(
            template["items"]["notification_group_ids"]["type"],
            "list",
        )
        self.assertEqual(
            template["items"]["notification_server_ids"]["type"],
            "list",
        )

    def test_default_disabled_and_multiple_sets(self):
        self.assertFalse(GroupSharingResolver.from_config(None).enabled)
        resolver = GroupSharingResolver.from_config(
            {
                "shared_group_sets": [
                    share("100", [" 101 ", "102", "101"]),
                    share("200", ["201"]),
                    share("300", ["301"], enabled=False),
                ]
            }
        )

        self.assertEqual(resolver.main_group_for("101"), "100")
        self.assertEqual(resolver.main_group_for("102"), "100")
        self.assertEqual(resolver.main_group_for("201"), "200")
        self.assertIsNone(resolver.main_group_for("301"))
        self.assertEqual(resolver.shares[0].child_group_ids, ("101", "102"))

    def test_empty_children_and_legacy_config_are_supported(self):
        resolver = GroupSharingResolver.from_config(
            {
                "shared_group_sets": [
                    {
                        "__template_key": "main_group",
                        "enabled": True,
                        "main_group_id": "100",
                        "child_group_ids": [],
                    }
                ]
            }
        )

        self.assertEqual(resolver.shares[0].child_group_ids, ())
        self.assertIsNone(resolver.main_group_for("101"))
        self.assertFalse(resolver.enabled)

    def test_notification_configuration_is_normalized(self):
        resolver = GroupSharingResolver.from_config(
            {
                "shared_group_sets": [
                    share(
                        "100",
                        [" 101 ", "102"],
                        notify=True,
                        notification_groups=["100", "102", " 101 ", "102"],
                        notification_servers=["14", 9, "14"],
                    )
                ]
            }
        )

        configured = resolver.share_for_main("100")
        self.assertIsNotNone(configured)
        self.assertTrue(configured.notify_player_changes_enabled)
        self.assertEqual(configured.notification_group_ids, ("100", "102", "101"))
        self.assertEqual(configured.notification_server_ids, (14, 9))

    def test_main_group_can_be_only_notification_target_without_children(self):
        resolver = GroupSharingResolver.from_config(
            {
                "shared_group_sets": [
                    share(
                        "100",
                        notify=True,
                        notification_groups=["100"],
                        notification_servers=[9],
                    )
                ]
            }
        )

        route = resolver.notification_route_for_scope(
            "session:adapter-a:GroupMessage:100"
        )

        self.assertEqual(resolver.shares[0].child_group_ids, ())
        self.assertEqual(
            route.unified_msg_origins,
            ("adapter-a:GroupMessage:100",),
        )

    def test_notification_routes_keep_adapter_isolation(self):
        resolver = GroupSharingResolver.from_config(
            {
                "shared_group_sets": [
                    share(
                        "100",
                        ["101", "102"],
                        notify=True,
                        notification_groups=["100", "101", "102"],
                        notification_servers=[9],
                    )
                ]
            }
        )

        first = resolver.notification_route_for_scope(
            "session:adapter-a:GroupMessage:100"
        )
        second = resolver.notification_route_for_scope(
            "session:adapter-b:group:100"
        )
        legacy = resolver.notification_route_for_scope("100")

        self.assertEqual(
            first.unified_msg_origins,
            (
                "adapter-a:GroupMessage:100",
                "adapter-a:GroupMessage:101",
                "adapter-a:GroupMessage:102",
            ),
        )
        self.assertEqual(
            second.unified_msg_origins,
            (
                "adapter-b:GroupMessage:100",
                "adapter-b:GroupMessage:101",
                "adapter-b:GroupMessage:102",
            ),
        )
        self.assertEqual(legacy.unified_msg_origins, ())

    def test_child_resolves_to_main_inside_same_adapter(self):
        resolver = GroupSharingResolver.from_config(
            {"shared_group_sets": [share("100", ["101"])]}
        )

        first = resolver.resolve(
            raw_scope_id="session:adapter-a:GroupMessage:101",
            group_id="101",
            platform_id="adapter-a",
        )
        second = resolver.resolve(
            raw_scope_id="session:adapter-b:GroupMessage:101",
            group_id="101",
            platform_id="adapter-b",
        )

        self.assertTrue(first.is_child)
        self.assertEqual(first.data_scope_id, "session:adapter-a:GroupMessage:100")
        self.assertEqual(second.data_scope_id, "session:adapter-b:GroupMessage:100")
        self.assertNotEqual(first.data_scope_id, second.data_scope_id)

    def test_private_main_and_unconfigured_groups_keep_raw_scope(self):
        resolver = GroupSharingResolver.from_config(
            {"shared_group_sets": [share("100", ["101"])]}
        )

        for raw_scope, group_id in (
            ("session:adapter-a:FriendMessage:user", None),
            ("session:adapter-a:GroupMessage:100", "100"),
            ("session:adapter-a:GroupMessage:999", "999"),
        ):
            with self.subTest(raw_scope=raw_scope):
                access = resolver.resolve(
                    raw_scope_id=raw_scope,
                    group_id=group_id,
                    platform_id="adapter-a",
                )
                self.assertFalse(access.is_child)
                self.assertEqual(access.data_scope_id, raw_scope)

    def test_child_scope_detection_handles_current_legacy_and_observed_scopes(self):
        resolver = GroupSharingResolver.from_config(
            {"shared_group_sets": [share("100", ["101"])]}
        )
        resolver.resolve(
            raw_scope_id="custom-child-scope",
            group_id="101",
            platform_id="adapter-a",
        )

        self.assertTrue(resolver.is_child_scope_id("101"))
        self.assertTrue(
            resolver.is_child_scope_id("session:adapter-a:GroupMessage:101")
        )
        self.assertTrue(resolver.is_child_scope_id("session:adapter-a:group:101"))
        self.assertTrue(resolver.is_child_scope_id("custom-child-scope"))
        self.assertFalse(
            resolver.is_child_scope_id("session:adapter-a:GroupMessage:100")
        )

    def test_invalid_shapes_and_relationship_conflicts_are_rejected(self):
        invalid_configs = (
            ({"shared_group_sets": {}}, "必须是列表"),
            ({"shared_group_sets": [None]}, "必须是对象"),
            ({"shared_group_sets": [share("", ["101"])]}, "不能为空"),
            (
                {
                    "shared_group_sets": [
                        share("100", ["101"]),
                        share("100", ["102"]),
                    ]
                },
                "被重复配置",
            ),
            (
                {
                    "shared_group_sets": [
                        share("100", ["101"]),
                        share("200", ["101"]),
                    ]
                },
                "同时属于",
            ),
            (
                {
                    "shared_group_sets": [
                        share("100", ["101"]),
                        share("101", ["102"]),
                    ]
                },
                "同时作为主群和子群",
            ),
            (
                {
                    "shared_group_sets": [
                        share(
                            "100",
                            ["101"],
                            notify=True,
                            notification_servers=[1],
                        )
                    ]
                },
                "至少需要一个通报群号",
            ),
            (
                {
                    "shared_group_sets": [
                        share(
                            "100",
                            ["101"],
                            notify=True,
                            notification_groups=["101"],
                        )
                    ]
                },
                "至少需要一个服务器 ID",
            ),
            (
                {
                    "shared_group_sets": [
                        share(
                            "100",
                            ["101"],
                            notify=True,
                            notification_groups=["102"],
                            notification_servers=[1],
                        )
                    ]
                },
                "既不是当前 Q 群也不属于绑定子群",
            ),
            (
                {
                    "shared_group_sets": [
                        share(
                            "100",
                            ["101"],
                            notification_servers=[0],
                        )
                    ]
                },
                "必须是正整数服务器 ID",
            ),
        )

        for config, message in invalid_configs:
            with self.subTest(message=message):
                with self.assertRaisesRegex(GroupSharingConfigError, message):
                    GroupSharingResolver.from_config(config)


if __name__ == "__main__":
    unittest.main()
