import asyncio
import importlib.util
import inspect
import json
import logging
import sys
import types
import typing
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, call, patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "astrbot_mcgetter_enhanced"
TEST_SCOPE_ID = "session:adapter-a:GroupMessage:10001"


def _decorator(*_args, **_kwargs):
    def apply(target):
        return target

    return apply


async def _async_noop(*_args, **_kwargs):
    return None


def _install_astrbot_stubs() -> None:
    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    api.logger = logging.getLogger("astrbot-test")

    class AstrBotConfig(dict):
        pass

    api.AstrBotConfig = AstrBotConfig

    components = types.ModuleType("astrbot.api.message_components")

    class Plain:
        def __init__(self, text):
            self.text = text

    class Image:
        @staticmethod
        def fromBase64(value):
            return value

    components.Plain = Plain
    components.Image = Image

    event = types.ModuleType("astrbot.api.event")

    class PermissionType:
        ADMIN = "admin"

    event.filter = types.SimpleNamespace(
        command=_decorator,
        permission_type=_decorator,
        PermissionType=PermissionType,
    )
    event.AstrMessageEvent = object

    class MessageChain:
        def __init__(self, chain=None):
            self.chain = list(chain or [])

    event.MessageChain = MessageChain
    event.MessageEventResult = object

    star = types.ModuleType("astrbot.api.star")

    class Context:
        pass

    class Star:
        def __init__(self, context):
            self.context = context

    class StarTools:
        @staticmethod
        def get_data_dir(_name):
            return Path("/tmp/plugin-data")

    star.Context = Context
    star.Star = Star
    star.StarTools = StarTools
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.message_components": components,
            "astrbot.api.event": event,
            "astrbot.api.star": star,
        }
    )


def _install_project_dependency_stubs() -> None:
    package = types.ModuleType(PACKAGE_NAME)
    package.__path__ = [str(ROOT)]
    script_package = types.ModuleType(f"{PACKAGE_NAME}.script")
    script_package.__path__ = [str(ROOT / "script")]

    server_info = types.ModuleType(f"{PACKAGE_NAME}.script.get_server_info")
    server_info.get_server_status = _async_noop

    chart = types.ModuleType(f"{PACKAGE_NAME}.script.trend_chart")
    chart.calculate_query_interval = lambda *_args, **_kwargs: 120
    chart.generate_trend_chart_image = lambda *_args, **_kwargs: "image"

    sys.modules.update(
        {
            PACKAGE_NAME: package,
            f"{PACKAGE_NAME}.script": script_package,
            f"{PACKAGE_NAME}.script.get_server_info": server_info,
            f"{PACKAGE_NAME}.script.trend_chart": chart,
        }
    )


def _load_main_module():
    module_name = f"{PACKAGE_NAME}.main"
    managed_names = (
        "astrbot",
        "astrbot.api",
        "astrbot.api.message_components",
        "astrbot.api.event",
        "astrbot.api.star",
        PACKAGE_NAME,
        f"{PACKAGE_NAME}.script",
        f"{PACKAGE_NAME}.script.get_server_info",
        f"{PACKAGE_NAME}.script.mcdata_args",
        f"{PACKAGE_NAME}.script.player_notifications",
        f"{PACKAGE_NAME}.script.server_match",
        f"{PACKAGE_NAME}.script.trend_chart",
        f"{PACKAGE_NAME}.script.database",
        module_name,
    )
    missing = object()
    previous = {name: sys.modules.get(name, missing) for name in managed_names}

    try:
        _install_astrbot_stubs()
        _install_project_dependency_stubs()
        spec = importlib.util.spec_from_file_location(module_name, ROOT / "main.py")
        if spec is None or spec.loader is None:
            raise RuntimeError("无法加载 main.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        for name, old_value in previous.items():
            if old_value is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old_value


MAIN = _load_main_module()


class FakeEvent:
    def __init__(
        self,
        *,
        origin="adapter-a:GroupMessage:10001",
        group_id="10001",
        platform_id="adapter-a",
        session_id="10001",
        sender_id="user-a",
        message_str="",
    ):
        self.unified_msg_origin = origin
        self._group_id = group_id
        self._platform_id = platform_id
        self._session_id = session_id
        self._sender_id = sender_id
        self._message_str = message_str

    def get_group_id(self):
        return self._group_id

    def get_platform_id(self):
        return self._platform_id

    def get_session_id(self):
        return self._session_id

    def get_sender_id(self):
        return self._sender_id

    def get_message_str(self):
        return self._message_str

    def plain_result(self, text):
        return text

    def chain_result(self, chain):
        return chain


async def collect_results(generator):
    return [result async for result in generator]


def astrbot_426_handler_params(handler):
    """复刻 AstrBot 4.26.7 CommandFilter 对处理器签名的读取方式。"""
    parameters = list(inspect.signature(handler).parameters.items())[2:]
    return {
        name: parameter.annotation
        if parameter.default is inspect.Parameter.empty
        else parameter.default
        for name, parameter in parameters
    }


def astrbot_426_parse_params(handler, raw_params):
    """覆盖本插件用到的 4.26.7 默认值、str 和 bool 转换分支。"""
    result = {}
    for index, (name, type_or_default) in enumerate(
        astrbot_426_handler_params(handler).items()
    ):
        if index >= len(raw_params):
            if (
                isinstance(type_or_default, (type, types.UnionType))
                or typing.get_origin(type_or_default) is typing.Union
                or type_or_default is inspect.Parameter.empty
            ):
                raise ValueError("必要参数缺失")
            result[name] = type_or_default
            continue

        raw = raw_params[index]
        if type_or_default is None:
            result[name] = int(raw) if raw.isdigit() else raw
        elif isinstance(type_or_default, str):
            result[name] = raw
        elif isinstance(type_or_default, bool):
            lowered = raw.lower()
            if lowered in {"true", "yes", "1"}:
                result[name] = True
            elif lowered in {"false", "no", "0"}:
                result[name] = False
            else:
                raise ValueError("参数必须是布尔值")
        else:
            result[name] = type_or_default(raw)
    return result


def make_database_mock():
    return types.SimpleNamespace(
        get_all_servers=AsyncMock(return_value={}),
        get_server_count=AsyncMock(return_value=0),
        get_all_server_targets=AsyncMock(return_value=[]),
        get_server=AsyncMock(return_value=None),
        find_server_by_host=AsyncMock(return_value=None),
        add_server=AsyncMock(return_value=None),
        delete_server=AsyncMock(return_value=None),
        purge_server=AsyncMock(return_value=None),
        update_server=AsyncMock(return_value=None),
        migrate_legacy_scope=AsyncMock(return_value=False),
        close_open_gaps_for_scopes=AsyncMock(return_value=0),
        record_poll_results=AsyncMock(),
        cleanup_stale_servers=AsyncMock(return_value=[]),
        compact=AsyncMock(),
        get_trend_points=AsyncMock(return_value=[]),
        get_trend_gaps=AsyncMock(return_value=[]),
        close=AsyncMock(),
    )


def configure_group_sharing(plugin, main_group_id="10000", child_group_ids=None):
    plugin._group_sharing = MAIN.GroupSharingResolver.from_config(
        {
            "shared_group_sets": [
                {
                    "__template_key": "main_group",
                    "enabled": True,
                    "main_group_id": main_group_id,
                    "child_group_ids": child_group_ids or ["10001"],
                }
            ]
        }
    )


def configure_player_notifications(
    plugin,
    *,
    server_ids=(9,),
    notification_groups=("10001",),
):
    plugin._group_sharing = MAIN.GroupSharingResolver.from_config(
        {
            "shared_group_sets": [
                {
                    "__template_key": "main_group",
                    "enabled": True,
                    "main_group_id": "10000",
                    "child_group_ids": ["10001", "10002"],
                    "notify_player_changes_enabled": True,
                    "notification_group_ids": list(notification_groups),
                    "notification_server_ids": list(server_ids),
                }
            ]
        }
    )


class McCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = MAIN.MyPlugin.__new__(MAIN.MyPlugin)
        self.plugin.context = None
        self.plugin._database = make_database_mock()
        self.plugin._trend_task = None
        self.plugin._sampling_lock = None
        self.plugin._query_semaphore = None
        self.plugin._last_compaction_hour = None
        self.plugin._resolved_scope_ids = set()
        self.plugin._paused_child_scope_ids = set()
        self.plugin._group_sharing = MAIN.GroupSharingResolver()
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            None,
            self.plugin._group_sharing,
        )
        self.plugin._rcon_executor = types.SimpleNamespace(execute=AsyncMock())
        self.event = FakeEvent()

    async def test_all_servers_return_one_sorted_text_message_without_player_names(self):
        servers = {
            "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
            "9": {"id": 9, "name": "九号服", "host": "nine.example.com"},
        }
        self.plugin.database.get_all_servers.return_value = servers

        async def query_status(*, host, server_id, scope_id, include_players):
            self.assertEqual(scope_id, TEST_SCOPE_ID)
            self.assertFalse(include_players)
            if host == "two.example.com":
                return {"plays_online": 3, "players_list": ["Alice"]}
            return None

        self.plugin._query_and_record_server = AsyncMock(side_effect=query_status)

        results = await collect_results(self.plugin.mcgetter(self.event))

        self.assertEqual(
            results,
            ["[2]二号服: 3 人在线\n[9]九号服: 无法连接"],
        )
        self.assertEqual(
            self.plugin._query_and_record_server.await_args_list,
            [
                call(
                    host="two.example.com",
                    server_id="2",
                    scope_id=TEST_SCOPE_ID,
                    include_players=False,
                ),
                call(
                    host="nine.example.com",
                    server_id="9",
                    scope_id=TEST_SCOPE_ID,
                    include_players=False,
                ),
            ],
        )
        self.plugin.database.cleanup_stale_servers.assert_awaited_once_with(TEST_SCOPE_ID)

    async def test_single_server_by_id_includes_player_names_and_skips_cleanup(self):
        selected = {"id": 9, "name": "九号服", "host": "nine.example.com"}
        self.plugin.database.get_all_servers.return_value = {"9": selected}
        self.plugin.database.get_server.return_value = selected
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 2, "players_list": ["Alice", "Bob"]}
        )

        results = await collect_results(self.plugin.mcgetter(self.event, "9"))

        self.assertEqual(results, ["[9]九号服: 2 人在线\n在线玩家：Alice、Bob"])
        self.plugin._query_and_record_server.assert_awaited_once_with(
            host="nine.example.com",
            server_id="9",
            scope_id=TEST_SCOPE_ID,
            include_players=True,
        )
        self.plugin.database.cleanup_stale_servers.assert_not_awaited()

    async def test_unique_name_fragment_queries_matching_server(self):
        selected = {
            "id": 14,
            "name": "十四号服",
            "host": "fourteen.example.com",
        }
        self.plugin.database.get_all_servers.return_value = {
            "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
            "14": selected,
        }
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 2, "players_list": ["Alice"]}
        )

        results = await collect_results(self.plugin.mcgetter(self.event, "十四"))

        self.assertEqual(results, ["[14]十四号服: 2 人在线\n在线玩家：Alice"])
        self.plugin._query_and_record_server.assert_awaited_once_with(
            host="fourteen.example.com",
            server_id="14",
            scope_id=TEST_SCOPE_ID,
            include_players=True,
        )

    async def test_ambiguous_name_fragment_lists_candidates_without_query(self):
        self.plugin.database.get_all_servers.return_value = {
            "14": {
                "id": 14,
                "name": "十四号服",
                "host": "fourteen.example.com",
            },
            "15": {
                "id": 15,
                "name": "十四号备服",
                "host": "fifteen.example.com",
            },
        }
        self.plugin._query_and_record_server = AsyncMock()

        results = await collect_results(self.plugin.mcgetter(self.event, "十四"))

        self.assertEqual(
            results,
            [
                "名称“十四”匹配到多个服务器，请使用完整名称或 ID：\n"
                "[14]十四号服\n[15]十四号备服"
            ],
        )
        self.plugin._query_and_record_server.assert_not_awaited()
        self.plugin.database.cleanup_stale_servers.assert_not_awaited()

    async def test_all_server_queries_run_concurrently_but_keep_id_order(self):
        servers = {
            "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
            "9": {"id": 9, "name": "九号服", "host": "nine.example.com"},
        }
        self.plugin.database.get_all_servers.return_value = servers
        both_started = asyncio.Event()
        release = asyncio.Event()
        started = 0

        async def query_status(**_kwargs):
            nonlocal started
            started += 1
            if started == 2:
                both_started.set()
            await release.wait()
            return {"plays_online": started, "players_list": []}

        self.plugin._query_and_record_server = AsyncMock(side_effect=query_status)
        command = asyncio.create_task(collect_results(self.plugin.mcgetter(self.event)))
        await asyncio.wait_for(both_started.wait(), timeout=1)
        release.set()
        results = await command

        self.assertEqual(
            results,
            ["[2]二号服: 2 人在线\n[9]九号服: 2 人在线"],
        )

    async def test_single_server_reports_hidden_player_list(self):
        selected = {"id": 9, "name": "九号服", "host": "nine.example.com"}
        self.plugin.database.get_all_servers.return_value = {"9": selected}
        self.plugin.database.get_server.return_value = selected
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 4, "players_list": []}
        )

        results = await collect_results(self.plugin.mcgetter(self.event, "九号服"))

        self.assertEqual(
            results,
            ["[9]九号服: 4 人在线\n在线玩家：服务器未提供玩家名单"],
        )

    async def test_unknown_server_returns_clear_message_without_query(self):
        self.plugin.database.get_all_servers.return_value = {
            "2": {"id": 2, "name": "二号服", "host": "two.example.com"}
        }
        self.plugin._query_and_record_server = AsyncMock()

        results = await collect_results(self.plugin.mcgetter(self.event, "9"))

        self.assertEqual(results, ["没有找到服务器 9"])
        self.plugin._query_and_record_server.assert_not_awaited()

    async def test_mcget_keeps_exact_identifier_matching(self):
        self.plugin.database.get_all_servers.return_value = {
            "14": {
                "id": 14,
                "name": "十四号服",
                "host": "fourteen.example.com",
            }
        }

        results = await collect_results(self.plugin.mcget(self.event, "十四"))

        self.assertEqual(results, ["没有找到服务器 十四"])
        self.plugin.database.get_server.assert_awaited_once_with(
            TEST_SCOPE_ID,
            "十四",
        )
        self.plugin.database.get_all_servers.assert_not_awaited()

    async def test_mcdel_success_returns_deleted_name_and_id(self):
        self.plugin._player_notification_states = {
            (TEST_SCOPE_ID, 12): MAIN.PlayerNotificationState(
                host="twelve.example.com",
                online_count=1,
                players=frozenset({"Steve"}),
            )
        }
        self.plugin.database.delete_server.return_value = {
            "id": 12,
            "name": "十二号服",
            "host": "twelve.example.com",
            "deleted_time": 1_700_000_000,
        }

        results = await collect_results(self.plugin.mcdel(self.event, "12"))

        self.assertEqual(len(results), 1)
        self.assertIn("成功删除服务器 十二号服 (ID: 12)", results[0])
        self.assertIn("/mcdata 12", results[0])
        self.assertIn("/mcpurge 12", results[0])
        self.assertNotIn((TEST_SCOPE_ID, 12), self.plugin._player_notification_states)
        self.plugin.database.delete_server.assert_awaited_once_with(
            TEST_SCOPE_ID,
            "12",
        )

    async def test_mcpurge_deletes_server_and_handles_ambiguous_or_missing(self):
        self.plugin._player_notification_states = {
            (TEST_SCOPE_ID, 12): MAIN.PlayerNotificationState(
                host="twelve.example.com",
                online_count=1,
                players=frozenset({"Steve"}),
            )
        }
        self.plugin.database.purge_server.return_value = {
            "id": 12,
            "name": "十二号服",
            "host": "twelve.example.com",
            "deleted_time": 1_700_000_000,
        }

        purged = await collect_results(self.plugin.mcpurge(self.event, "12"))

        self.assertEqual(
            purged,
            ["已彻底删除服务器 十二号服 (ID: 12) 及其全部历史数据"],
        )
        self.assertNotIn((TEST_SCOPE_ID, 12), self.plugin._player_notification_states)
        self.plugin.database.purge_server.assert_awaited_once_with(
            TEST_SCOPE_ID,
            "12",
        )

        self.plugin.database.purge_server.reset_mock()
        self.plugin.database.purge_server.side_effect = (
            MAIN.AmbiguousPurgeTargetError(
                "旧服",
                [
                    {"id": 1, "name": "旧服", "deleted_time": 1_700_000_000},
                    {"id": 3, "name": "旧服", "deleted_time": 1_700_086_400},
                ],
            )
        )
        ambiguous = await collect_results(self.plugin.mcpurge(self.event, "旧服"))
        self.assertIn("找到多个名为 旧服 的已删除服务器", ambiguous[0])
        self.assertIn("[1]旧服", ambiguous[0])
        self.assertIn("[3]旧服", ambiguous[0])
        self.assertIn("/mcpurge <ID>", ambiguous[0])

        self.plugin.database.purge_server.reset_mock()
        self.plugin.database.purge_server.side_effect = None
        self.plugin.database.purge_server.return_value = None
        missing = await collect_results(self.plugin.mcpurge(self.event, "999"))
        self.assertIn("无法彻底删除 999", missing[0])

    async def test_mcids_lists_active_and_deleted_servers_and_supports_child_scope(self):
        self.plugin.database.get_all_servers.return_value = {
            "1": {
                "id": 1,
                "name": "旧周目",
                "host": "old.example.com",
                "deleted_time": 1_700_000_000,
            },
            "2": {
                "id": 2,
                "name": "新周目",
                "host": "new.example.com",
                "deleted_time": None,
            },
        }

        results = await collect_results(self.plugin.mcids(self.event))

        self.assertEqual(len(results), 1)
        self.assertIn("共 2 台，在用 1 台，已删除 1 台", results[0])
        self.assertIn("[1]旧周目 - 已删除（", results[0])
        self.assertIn("[2]新周目 - 在用", results[0])
        self.plugin.database.get_all_servers.assert_awaited_once_with(
            TEST_SCOPE_ID,
            include_deleted=True,
        )

        # 绑定子群读取主群 scope
        configure_group_sharing(self.plugin)
        main_scope = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_servers.reset_mock()
        child_results = await collect_results(self.plugin.mcids(self.event))
        self.assertIn("[1]旧周目 - 已删除（", child_results[0])
        self.plugin.database.get_all_servers.assert_awaited_once_with(
            main_scope,
            include_deleted=True,
        )

        # 超长列表按上限截断
        self.plugin.database.get_all_servers.return_value = {
            str(index): {
                "id": index,
                "name": f"超长服务器名称_{index:03d}_" + "x" * 20,
                "host": f"s{index}.example.com",
                "deleted_time": 1_700_000_000 + index * 60,
            }
            for index in range(1, 150)
        }
        bounded = await collect_results(self.plugin.mcids(self.event))
        self.assertIn("台服务器未显示", bounded[0])
        self.assertLessEqual(len(bounded[0]), MAIN.MAX_SERVER_IDS_TEXT_LENGTH + 40)

    async def test_child_read_commands_use_main_scope_without_cleanup(self):
        configure_group_sharing(self.plugin)
        main_scope = "session:adapter-a:GroupMessage:10000"
        server = {"id": 9, "name": "主服", "host": "main.example.com"}
        self.plugin.database.get_all_servers.return_value = {"9": server}
        self.plugin.database.get_server.return_value = server
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 2, "players_list": []}
        )

        mc_results = await collect_results(self.plugin.mcgetter(self.event))
        list_results = await collect_results(self.plugin.mclist(self.event))
        get_results = await collect_results(self.plugin.mcget(self.event, "9"))

        self.assertEqual(mc_results, ["[9]主服: 2 人在线"])
        self.assertIn("ID: 9, 名称: 主服", list_results[0])
        self.assertEqual(get_results, ["主服 (ID: 9) 的地址是:", "main.example.com"])
        self.plugin._query_and_record_server.assert_awaited_once_with(
            host="main.example.com",
            server_id="9",
            scope_id=main_scope,
            include_players=False,
        )
        self.assertEqual(
            self.plugin.database.get_all_servers.await_args_list,
            [call(main_scope), call(main_scope)],
        )
        self.plugin.database.get_server.assert_awaited_once_with(main_scope, "9")
        self.plugin.database.cleanup_stale_servers.assert_not_awaited()

    async def test_child_empty_scope_points_to_main_group(self):
        configure_group_sharing(self.plugin)

        results = await collect_results(self.plugin.mcgetter(self.event))

        self.assertEqual(
            results,
            ["主群 10000 尚未配置服务器，请在主群使用 /mcadd 添加。"],
        )

    async def test_child_management_commands_reject_before_side_effects(self):
        configure_group_sharing(self.plugin)
        self.plugin._query_server_status = AsyncMock()
        expected = "当前群是主群 10000 的只读子群，共享服务器只能在主群中管理。"

        with patch.object(MAIN, "parse_server_address") as parse_address:
            results = [
                await collect_results(
                    self.plugin.mcadd(self.event, "新服", "new.example.com")
                ),
                await collect_results(self.plugin.mcdel(self.event, "1")),
                await collect_results(self.plugin.mcpurge(self.event, "1")),
                await collect_results(
                    self.plugin.mcup(
                        self.event,
                        "1",
                        "新名称",
                        "updated.example.com",
                    )
                ),
                await collect_results(self.plugin.mccleanup(self.event)),
            ]

        self.assertEqual(
            results,
            [[expected], [expected], [expected], [expected], [expected]],
        )
        parse_address.assert_not_called()
        self.plugin._query_server_status.assert_not_awaited()
        self.plugin.database.migrate_legacy_scope.assert_not_awaited()
        self.plugin.database.get_server_count.assert_not_awaited()
        self.plugin.database.add_server.assert_not_awaited()
        self.plugin.database.delete_server.assert_not_awaited()
        self.plugin.database.purge_server.assert_not_awaited()
        self.plugin.database.update_server.assert_not_awaited()
        self.plugin.database.cleanup_stale_servers.assert_not_awaited()

    async def test_all_server_output_is_capped_with_clear_summary(self):
        servers = {
            str(index): {
                "id": index,
                "name": f"服务器{index}",
                "host": f"server-{index}.example.com",
            }
            for index in range(1, MAIN.MAX_STATUS_SERVERS + 2)
        }
        self.plugin.database.get_all_servers.return_value = servers
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 1, "players_list": []}
        )

        results = await collect_results(self.plugin.mcgetter(self.event))

        self.assertEqual(
            self.plugin._query_and_record_server.await_count,
            MAIN.MAX_STATUS_SERVERS,
        )
        self.assertIn("另有 1 个服务器未显示", results[0])

    async def test_mcadd_normalizes_address_and_enforces_quota(self):
        self.plugin._query_server_status = AsyncMock(
            return_value={"plays_online": 1, "players_list": []}
        )
        self.plugin.database.add_server.return_value = {
            "id": 1,
            "name": "主服",
            "host": "example.com:25565",
        }

        results = await collect_results(
            self.plugin.mcadd(self.event, "主服", "Example.COM.:25565")
        )

        self.assertEqual(results, ["成功添加服务器 主服 (ID: 1)"])
        self.plugin._query_server_status.assert_awaited_once_with(
            "example.com:25565"
        )
        self.plugin.database.add_server.assert_awaited_once_with(
            TEST_SCOPE_ID,
            "主服",
            "example.com:25565",
        )

        self.plugin.database.get_server_count.return_value = MAIN.MAX_SERVERS_PER_SCOPE
        quota_results = await collect_results(
            self.plugin.mcadd(self.event, "超额服", "quota.example.com", True)
        )
        self.assertEqual(
            quota_results,
            [f"每个会话最多保存 {MAIN.MAX_SERVERS_PER_SCOPE} 个服务器"],
        )

    async def test_mcadd_rejects_private_literal_even_with_force(self):
        results = await collect_results(
            self.plugin.mcadd(self.event, "内网服", "127.0.0.1:25565", True)
        )

        self.assertIn("不允许访问", results[0])
        self.plugin.database.add_server.assert_not_awaited()

    def test_player_names_are_bounded(self):
        players = [f"Player-{index}" for index in range(100)]

        result = self.plugin._format_player_names(players)

        self.assertIn("另有 50 人未显示", result)
        self.assertLessEqual(len(result), MAIN.MAX_PLAYER_TEXT_LENGTH + 20)

    async def test_query_helper_records_success_and_trend(self):
        status = {"plays_online": 5, "players_list": ["Alice"]}
        with (
            patch.object(
                MAIN,
                "get_server_status",
                AsyncMock(return_value=status),
            ) as get_status,
            patch.object(MAIN.time, "time", return_value=120),
        ):
            result = await self.plugin._query_and_record_server(
                "nine.example.com",
                "9",
                "10001",
            )

        self.assertIs(result, status)
        get_status.assert_awaited_once_with(
            "nine.example.com",
            include_players=False,
        )
        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [("10001", "9", 5)],
            timestamp=120,
        )

    async def test_query_helper_records_failure_without_zero_point(self):
        with (
            patch.object(MAIN, "get_server_status", AsyncMock(return_value=None)),
            patch.object(MAIN.time, "time", return_value=180),
        ):
            result = await self.plugin._query_and_record_server(
                "offline.example.com",
                "9",
                "10001",
            )

        self.assertIsNone(result)
        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [("10001", "9", None)],
            timestamp=180,
        )

    async def test_mcrun_executes_configured_server_in_independent_group(self):
        server = {"id": 3, "name": "三号服", "host": "play.example.com:25565"}
        self.plugin.database.get_all_servers.return_value = {"3": server}
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "enabled": True,
                        "group_id": "10001",
                        "server_id": 3,
                        "rcon_host": "127.0.0.1",
                        "rcon_port": 25575,
                        "rcon_password": "secret",
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        self.plugin._rcon_executor.execute.return_value = (
            MAIN.RconExecutionResult.succeeded("Done")
        )
        event = FakeEvent(message_str='/mcrun 3 "say hello world"')

        results = await collect_results(self.plugin.mcrun(event))

        self.assertEqual(results, ["[3]三号服 命令执行结果：\nDone"])
        self.plugin.database.get_all_servers.assert_awaited_once_with(TEST_SCOPE_ID)
        self.plugin._rcon_executor.execute.assert_awaited_once_with(
            MAIN.RconTarget("127.0.0.1", 25575, "secret"),
            "say hello world",
        )
        self.plugin.database.record_poll_results.assert_not_awaited()

    async def test_mcrun_resolves_unique_name_fragment_before_rcon(self):
        server = {"id": 14, "name": "GTNH_2.9.0B1", "host": "gtnh.example.com"}
        self.plugin.database.get_all_servers.return_value = {"14": server}
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "enabled": True,
                        "group_id": "10001",
                        "server_id": 14,
                        "rcon_host": "127.0.0.1",
                        "rcon_port": 25575,
                        "rcon_password": "secret",
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        self.plugin._rcon_executor.execute.return_value = (
            MAIN.RconExecutionResult.succeeded("Done")
        )

        results = await collect_results(
            self.plugin.mcrun(FakeEvent(message_str='/mcrun gtnh_2.9 "list"'))
        )

        self.assertEqual(results, ["[14]GTNH_2.9.0B1 命令执行结果：\nDone"])
        self.plugin.database.get_all_servers.assert_awaited_once_with(TEST_SCOPE_ID)
        self.plugin._rcon_executor.execute.assert_awaited_once_with(
            MAIN.RconTarget("127.0.0.1", 25575, "secret"),
            "list",
        )

    async def test_mcrun_rejects_ambiguous_name_before_rcon(self):
        self.plugin.database.get_all_servers.return_value = {
            "14": {"id": 14, "name": "十四号服", "host": "one.example.com"},
            "15": {"id": 15, "name": "十四测试服", "host": "two.example.com"},
        }

        results = await collect_results(
            self.plugin.mcrun(FakeEvent(message_str='/mcrun 十四 "list"'))
        )

        self.assertEqual(
            results,
            [
                "名称“十四”匹配到多个服务器，请使用完整名称或 ID：\n"
                "[14]十四号服\n[15]十四测试服"
            ],
        )
        self.plugin._rcon_executor.execute.assert_not_awaited()

    async def test_mcrun_selects_independent_connection_from_group_config(self):
        server = {"id": 14, "name": "十四号服", "host": "play.example.com:25565"}
        self.plugin.database.get_all_servers.return_value = {"14": server}
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "enabled": True,
                        "group_id": "10001",
                        "servers": json.dumps(
                            [
                                {
                                    "server_id": 1,
                                    "rcon_host": "127.0.0.1",
                                    "rcon_port": 25571,
                                    "rcon_password": "one",
                                },
                                {
                                    "server_id": 14,
                                    "rcon_host": "192.168.1.14",
                                    "rcon_port": 25574,
                                    "rcon_password": "fourteen",
                                },
                            ]
                        ),
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        self.plugin._rcon_executor.execute.return_value = (
            MAIN.RconExecutionResult.succeeded("Done")
        )
        event = FakeEvent(message_str='/mcrun 14 "list"')

        results = await collect_results(self.plugin.mcrun(event))

        self.assertEqual(results, ["[14]十四号服 命令执行结果：\nDone"])
        self.plugin._rcon_executor.execute.assert_awaited_once_with(
            MAIN.RconTarget("192.168.1.14", 25574, "fourteen"),
            "list",
        )

    async def test_mcrunlist_shows_enabled_targets_without_passwords(self):
        self.plugin.database.get_all_servers.return_value = {
            "3": {"id": 3, "name": "三号服", "host": "three.example.com"},
            "9": {"id": 9, "name": "九号服", "host": "nine.example.com:25565"},
            "14": {"id": 14, "name": "十四号服", "host": "fourteen.example.com"},
        }
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "enabled": True,
                        "group_id": "10001",
                        "servers": json.dumps(
                            [
                                {
                                    "server_id": 14,
                                    "rcon_host": "::1",
                                    "rcon_port": 25576,
                                    "rcon_password": "env:MC_RCON_14",
                                },
                                {
                                    "server_id": 3,
                                    "rcon_host": "127.0.0.1",
                                    "rcon_port": 25575,
                                    "rcon_password": "plain-secret",
                                },
                                {
                                    "server_id": 9,
                                    "rcon_host": "",
                                    "rcon_port": 25577,
                                    "rcon_password": "another-secret",
                                },
                                {
                                    "server_id": 99,
                                    "rcon_host": "stale.example.com",
                                    "rcon_port": 25578,
                                    "rcon_password": "stale-secret",
                                },
                            ]
                        ),
                    }
                ]
            },
            self.plugin._group_sharing,
        )

        results = await collect_results(self.plugin.mcrunlist(self.event))

        self.assertEqual(
            results,
            [
                "Q 群 10001 的 RCON 服务器：\n"
                "[3]三号服: 127.0.0.1:25575\n"
                "[9]九号服: nine.example.com:25577（使用状态地址主机）\n"
                "[14]十四号服: [::1]:25576\n"
                "[99]（当前服务器配置不存在）: stale.example.com:25578"
            ],
        )
        self.assertNotIn("plain-secret", results[0])
        self.assertNotIn("MC_RCON_14", results[0])
        self.assertNotIn("stale-secret", results[0])
        self.plugin._rcon_executor.execute.assert_not_awaited()

    async def test_mcrunlist_child_uses_main_group_and_private_is_rejected(self):
        configure_group_sharing(self.plugin)
        main_scope = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_servers.return_value = {
            "3": {"id": 3, "name": "主服", "host": "main.example.com"}
        }
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "group_id": "10000",
                        "server_id": 3,
                        "rcon_host": "127.0.0.1",
                        "rcon_port": 25575,
                        "rcon_password": "secret",
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        private = FakeEvent(
            origin="adapter-a:FriendMessage:user-a",
            group_id="",
            session_id="user-a",
        )

        child_results = await collect_results(self.plugin.mcrunlist(self.event))
        private_results = await collect_results(self.plugin.mcrunlist(private))

        self.assertEqual(
            child_results,
            ["Q 群 10000 的 RCON 服务器：\n[3]主服: 127.0.0.1:25575"],
        )
        self.assertEqual(private_results, ["RCON 远程控制只能在群聊中使用"])
        self.plugin.database.get_all_servers.assert_awaited_once_with(main_scope)

    async def test_mcrunlist_reports_when_no_enabled_target_exists(self):
        results = await collect_results(self.plugin.mcrunlist(self.event))

        self.assertEqual(results, ["当前群尚未配置可用的 RCON 服务器"])
        self.plugin.database.get_all_servers.assert_not_awaited()

    async def test_mcrun_child_uses_main_scope_and_main_binding(self):
        configure_group_sharing(self.plugin)
        main_scope = "session:adapter-a:GroupMessage:10000"
        server = {"id": 3, "name": "主服", "host": "main.example.com:25565"}
        self.plugin.database.get_all_servers.return_value = {"3": server}
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "enabled": True,
                        "group_id": "10000",
                        "server_id": 3,
                        "rcon_host": "",
                        "rcon_port": 25576,
                        "rcon_password": "env:TEST_RCON_PASSWORD",
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        self.plugin._rcon_executor.execute.return_value = (
            MAIN.RconExecutionResult.succeeded("")
        )
        event = FakeEvent(message_str='/mcrun 3 "stop"')

        with patch.dict("os.environ", {"TEST_RCON_PASSWORD": "resolved"}):
            results = await collect_results(self.plugin.mcrun(event))

        self.assertEqual(results, ["[3]主服: 命令已发送，服务器未返回文本"])
        self.plugin.database.get_all_servers.assert_awaited_once_with(main_scope)
        self.plugin._rcon_executor.execute.assert_awaited_once_with(
            MAIN.RconTarget("main.example.com", 25576, "resolved"),
            "stop",
        )

    async def test_mcrun_rejects_invalid_private_and_missing_state_before_network(self):
        invalid = FakeEvent(message_str="/mcrun 3 stop")
        private = FakeEvent(
            origin="adapter-a:FriendMessage:user-a",
            group_id="",
            session_id="user-a",
            message_str='/mcrun 3 "stop"',
        )

        invalid_results = await collect_results(self.plugin.mcrun(invalid))
        private_results = await collect_results(self.plugin.mcrun(private))

        self.assertIn("双引号", invalid_results[0])
        self.assertEqual(private_results, ["RCON 远程控制只能在群聊中使用"])
        self.plugin.database.get_all_servers.assert_not_awaited()
        self.plugin._rcon_executor.execute.assert_not_awaited()

    async def test_mcrun_reports_missing_server_config_and_environment(self):
        event = FakeEvent(message_str='/mcrun 3 "stop"')
        missing_server = await collect_results(self.plugin.mcrun(event))
        self.assertEqual(missing_server, ["没有找到服务器 3"])

        server = {"id": 3, "name": "三号服", "host": "play.example.com"}
        self.plugin.database.get_all_servers.return_value = {"3": server}
        missing_config = await collect_results(self.plugin.mcrun(event))
        self.assertIn("尚未配置 RCON", missing_config[0])

        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "group_id": "10001",
                        "server_id": 3,
                        "rcon_host": "127.0.0.1",
                        "rcon_port": 25575,
                        "rcon_password": "env:MISSING_RCON_PASSWORD",
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        with patch.dict("os.environ", {}, clear=True):
            missing_environment = await collect_results(self.plugin.mcrun(event))
        self.assertIn("MISSING_RCON_PASSWORD", missing_environment[0])
        self.plugin._rcon_executor.execute.assert_not_awaited()

    async def test_mcrun_uncertain_failure_and_response_limit_are_explicit(self):
        server = {"id": 3, "name": "三号服", "host": "play.example.com"}
        self.plugin.database.get_all_servers.return_value = {"3": server}
        self.plugin._rcon_configs = MAIN.RconConfigResolver.from_config(
            {
                "rcon_server_configs": [
                    {
                        "group_id": "10001",
                        "server_id": 3,
                        "rcon_host": "127.0.0.1",
                        "rcon_port": 25575,
                        "rcon_password": "secret",
                    }
                ]
            },
            self.plugin._group_sharing,
        )
        event = FakeEvent(message_str='/mcrun 3 "help"')
        self.plugin._rcon_executor.execute.return_value = MAIN.RconExecutionResult(
            success=False,
            error_code=MAIN.RconErrorCode.CONNECTION,
            error_stage="command",
            command_may_have_run=True,
        )

        uncertain = await collect_results(self.plugin.mcrun(event))

        self.assertIn("结果不确定", uncertain[0])
        self.assertIn("没有自动重试", uncertain[0])

        self.plugin._rcon_executor.execute.reset_mock()
        self.plugin._rcon_executor.execute.return_value = (
            MAIN.RconExecutionResult.succeeded(
                "x" * (MAIN.MAX_RCON_RESPONSE_TEXT_LENGTH + 12)
            )
        )
        bounded = await collect_results(self.plugin.mcrun(event))
        self.assertIn("另有 12 个字符未显示", bounded[0])


class McDataCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = MAIN.MyPlugin.__new__(MAIN.MyPlugin)
        self.plugin.context = None
        self.plugin._database = make_database_mock()
        self.plugin._trend_task = None
        self.plugin._sampling_lock = None
        self.plugin._query_semaphore = None
        self.plugin._last_compaction_hour = None
        self.plugin._resolved_scope_ids = set()
        self.plugin._paused_child_scope_ids = set()
        self.plugin._group_sharing = MAIN.GroupSharingResolver()
        self.event = FakeEvent()
        self.servers = {
            "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
            "9": {"id": 9, "name": "九号服", "host": "nine.example.com"},
        }
        self.plugin.database.get_all_servers.return_value = self.servers

    async def test_child_history_uses_main_scope(self):
        configure_group_sharing(self.plugin)
        main_scope = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(
                timestamp=99_000,
                count=4,
                resolution_minutes=10,
            )
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(MAIN, "generate_trend_chart_image", return_value="chart"),
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "9"))

        self.assertEqual(results, [["chart"]])
        self.plugin.database.get_all_servers.assert_awaited_once_with(
            main_scope,
            include_deleted=True,
        )
        self.plugin.database.get_trend_points.assert_awaited_once_with(
            main_scope,
            9,
            13_600,
            100_000,
            interval_seconds=120,
        )
        self.plugin.database.get_trend_gaps.assert_awaited_once_with(
            main_scope,
            9,
            13_600,
            100_000,
        )

    async def test_default_window_renders_only_servers_with_data(self):
        async def trend_points(_scope, server_id, _start, _end, **_kwargs):
            if server_id == 9:
                return [
                    types.SimpleNamespace(
                        timestamp=99_000,
                        count=4,
                        resolution_minutes=10,
                    )
                ]
            return []

        self.plugin.database.get_trend_points.side_effect = trend_points
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event))

        self.assertEqual(results, [["chart"]])
        render.assert_called_once_with(
            [(99_000, 4, 10)],
            "[9]九号服",
            start_time=13_600,
            end_time=100_000,
            range_label="24 小时",
            interval_seconds=120,
            gap_ranges=[],
        )

    async def test_numeric_argument_selects_server_when_id_exists(self):
        server = {"id": 14, "name": "十四号服", "host": "14.example.com"}
        self.plugin.database.get_all_servers.return_value = {"14": server}
        self.plugin.database.get_server.return_value = server
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=99_000, count=5, resolution_minutes=10)
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(MAIN, "generate_trend_chart_image", return_value="chart"),
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "14"))

        self.assertEqual(results, [["chart"]])
        self.plugin.database.get_server.assert_not_awaited()
        self.plugin.database.get_trend_points.assert_awaited_once_with(
            TEST_SCOPE_ID,
            14,
            13_600,
            100_000,
            interval_seconds=120,
        )

    async def test_unique_name_fragment_renders_matching_server_history(self):
        server = {
            "id": 14,
            "name": "十四号服",
            "host": "fourteen.example.com",
        }
        self.plugin.database.get_all_servers.return_value = {
            "2": self.servers["2"],
            "14": server,
        }
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=99_000, count=5, resolution_minutes=10)
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(
                self.plugin.mcdata(self.event, "十四", "7d")
            )

        self.assertEqual(results, [["chart"]])
        self.plugin.database.get_trend_points.assert_awaited_once_with(
            TEST_SCOPE_ID,
            14,
            -504_800,
            100_000,
            interval_seconds=120,
        )
        self.assertEqual(
            render.call_args.args[:2],
            ([(99_000, 5, 10)], "[14]十四号服"),
        )

    async def test_ambiguous_name_fragment_does_not_read_or_render_history(self):
        self.plugin.database.get_all_servers.return_value = {
            "14": {
                "id": 14,
                "name": "十四号服",
                "host": "fourteen.example.com",
            },
            "15": {
                "id": 15,
                "name": "十四号备服",
                "host": "fifteen.example.com",
            },
        }

        with patch.object(MAIN, "generate_trend_chart_image") as render:
            results = await collect_results(
                self.plugin.mcdata(self.event, "十四", "7d")
            )

        self.assertEqual(
            results,
            [
                "名称“十四”匹配到多个服务器，请使用完整名称或 ID：\n"
                "[14]十四号服\n[15]十四号备服"
            ],
        )
        self.plugin.database.get_trend_points.assert_not_awaited()
        self.plugin.database.get_trend_gaps.assert_not_awaited()
        render.assert_not_called()

    async def test_failure_intervals_are_passed_to_renderer(self):
        server = self.servers["9"]
        self.plugin.database.get_server.return_value = server
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=50_000, count=5, resolution_minutes=30)
        ]
        self.plugin.database.get_trend_gaps.return_value = [
            types.SimpleNamespace(
                start_time=40_000,
                end_time=41_740,
                failure_count=29,
            )
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "9"))

        self.assertEqual(results, [["chart"]])
        self.plugin.database.get_trend_gaps.assert_awaited_once_with(
            TEST_SCOPE_ID,
            9,
            13_600,
            100_000,
        )
        self.assertEqual(
            render.call_args.kwargs["gap_ranges"],
            [(40_000, 41_740)],
        )

    async def test_failure_interval_without_population_points_still_renders(self):
        server = self.servers["9"]
        self.plugin.database.get_server.return_value = server
        self.plugin.database.get_trend_gaps.return_value = [
            types.SimpleNamespace(
                start_time=40_000,
                end_time=None,
                failure_count=12,
            )
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "9"))

        self.assertEqual(results, [["chart"]])
        render.assert_called_once_with(
            [],
            "[9]九号服",
            start_time=13_600,
            end_time=100_000,
            range_label="24 小时",
            interval_seconds=120,
            gap_ranges=[(40_000, None)],
        )

    async def test_numeric_argument_is_all_server_hours_when_id_is_absent(self):
        async def trend_points(_scope, server_id, _start, _end, **_kwargs):
            return [
                types.SimpleNamespace(
                    timestamp=99_000,
                    count=server_id,
                    resolution_minutes=10,
                )
            ]

        self.plugin.database.get_trend_points.side_effect = trend_points
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                side_effect=["chart-2", "chart-9"],
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "14"))

        self.assertEqual(results, [["chart-2"], ["chart-9"]])
        self.plugin.database.get_server.assert_not_awaited()
        self.assertEqual(render.call_count, 2)
        for render_call in render.call_args_list:
            self.assertEqual(render_call.kwargs["start_time"], 49_600)
            self.assertEqual(render_call.kwargs["end_time"], 100_000)
            self.assertEqual(render_call.kwargs["range_label"], "14 小时")
            self.assertEqual(render_call.kwargs["interval_seconds"], 120)
            self.assertEqual(render_call.kwargs["gap_ranges"], [])

    async def test_all_server_render_failure_does_not_hide_other_images(self):
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=99_000, count=4, resolution_minutes=10)
        ]
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                side_effect=[RuntimeError("broken"), "chart-9"],
            ),
        ):
            results = await collect_results(self.plugin.mcdata(self.event))

        self.assertEqual(results, [["chart-9"]])

    async def test_history_does_not_require_server_to_be_currently_online(self):
        selected = self.servers["9"]
        self.plugin.database.get_server.return_value = selected
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=90_000, count=6, resolution_minutes=10)
        ]
        status_query = AsyncMock()
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(MAIN, "get_server_status", status_query),
            patch.object(MAIN, "generate_trend_chart_image", return_value="chart"),
        ):
            results = await collect_results(
                self.plugin.mcdata(self.event, "9", "7h")
            )

        self.assertEqual(results, [["chart"]])
        status_query.assert_not_awaited()

    async def test_selected_server_without_data_returns_clear_text(self):
        self.plugin.database.get_server.return_value = self.servers["9"]

        results = await collect_results(self.plugin.mcdata(self.event, "9", "7d"))

        self.assertEqual(results, ["指定时段内暂无该服务器的趋势数据。"])

    async def test_bucket_overlapping_window_edge_is_included(self):
        self.plugin.database.get_server.return_value = self.servers["9"]
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(
                timestamp=13_400,
                count=6,
                resolution_minutes=10,
            )
        ]
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "9"))

        self.assertEqual(results, [["chart"]])
        render.assert_called_once_with(
            [(13_400, 6, 10)],
            "[9]九号服",
            start_time=13_600,
            end_time=100_000,
            range_label="24 小时",
            interval_seconds=120,
            gap_ranges=[],
        )

    async def test_invalid_or_oversized_range_is_not_silently_clamped(self):
        results = await collect_results(self.plugin.mcdata(self.event, "9", "3651d"))

        self.assertEqual(results, ["时间范围不能超过 3650 天。"])
        self.plugin.database.get_server.assert_not_awaited()

    async def test_all_server_images_are_capped(self):
        self.plugin.database.get_all_servers.return_value = {
            str(index): {
                "id": index,
                "name": f"服务器{index}",
                "host": f"server-{index}.example.com",
            }
            for index in range(1, MAIN.MAX_TREND_IMAGES + 2)
        }
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(
                timestamp=99_000,
                count=4,
                resolution_minutes=10,
            )
        ]
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(MAIN, "generate_trend_chart_image", return_value="chart"),
        ):
            results = await collect_results(self.plugin.mcdata(self.event))

        self.assertEqual(len(results), MAIN.MAX_TREND_IMAGES + 1)
        self.assertIn("每次最多返回", results[-1])

    async def test_mcdata_preserves_multi_stat_trend_points_for_renderer(self):
        rich_point = types.SimpleNamespace(
            timestamp=99_000,
            count=6,
            resolution_minutes=15,
            min_count=1,
            avg_count=2.5,
            active_minutes=8.0,
            weight_minutes=15,
            stats_complete=True,
        )
        self.plugin.database.get_trend_points.return_value = [rich_point]
        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "9", "7d"))

        self.assertEqual(results, [["chart"]])
        self.assertEqual(render.call_args.args[0], [rich_point])

    async def test_all_server_mcdata_hides_soft_deleted_servers(self):
        self.plugin.database.get_all_servers.return_value = {
            "2": {
                "id": 2,
                "name": "二号服",
                "host": "two.example.com",
                "deleted_time": None,
            },
            "5": {
                "id": 5,
                "name": "归档服",
                "host": "old.example.com",
                "deleted_time": 80_000,
            },
        }
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=99_000, count=4, resolution_minutes=1)
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            results = await collect_results(self.plugin.mcdata(self.event, "7d"))

        self.assertEqual(results, [["chart"]])
        render.assert_called_once()
        self.assertEqual(render.call_args.args[1], "[2]二号服")
        self.assertEqual(render.call_args.kwargs["end_time"], 100_000)

    async def test_all_server_mcdata_when_only_deleted_servers_prompts_mcids(self):
        self.plugin.database.get_all_servers.return_value = {
            "5": {
                "id": 5,
                "name": "归档服",
                "host": "old.example.com",
                "deleted_time": 80_000,
            }
        }

        results = await collect_results(self.plugin.mcdata(self.event))

        self.assertEqual(len(results), 1)
        self.assertIn("/mcids", results[0])
        self.assertIn("/mcdata <ID>", results[0])
        self.plugin.database.get_trend_points.assert_not_awaited()

    async def test_mcdata_by_deleted_id_queries_range_ending_at_deleted_time(self):
        deleted_at = 2_000_000
        self.plugin.database.get_all_servers.return_value = {
            "5": {
                "id": 5,
                "name": "归档服",
                "host": "old.example.com",
                "deleted_time": deleted_at,
            }
        }
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(
                timestamp=deleted_at - 3600,
                count=7,
                resolution_minutes=15,
            )
        ]

        with (
            patch.object(MAIN.time, "time", return_value=9_000_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            seven_days = await collect_results(
                self.plugin.mcdata(self.event, "5", "7d")
            )
            default_day = await collect_results(self.plugin.mcdata(self.event, "5"))

        self.assertEqual(seven_days, [["chart"]])
        self.assertEqual(default_day, [["chart"]])
        seven_day_start = deleted_at - 7 * 24 * 3600
        one_day_start = deleted_at - 24 * 3600
        self.assertEqual(
            self.plugin.database.get_trend_points.await_args_list,
            [
                call(
                    TEST_SCOPE_ID,
                    5,
                    seven_day_start,
                    deleted_at,
                    interval_seconds=120,
                ),
                call(
                    TEST_SCOPE_ID,
                    5,
                    one_day_start,
                    deleted_at,
                    interval_seconds=120,
                ),
            ],
        )
        self.assertEqual(
            self.plugin.database.get_trend_gaps.await_args_list,
            [
                call(TEST_SCOPE_ID, 5, seven_day_start, deleted_at),
                call(TEST_SCOPE_ID, 5, one_day_start, deleted_at),
            ],
        )
        self.assertEqual(
            render.call_args_list[0].kwargs["range_label"],
            "7 天（截至删除）",
        )
        self.assertEqual(render.call_args_list[0].kwargs["end_time"], deleted_at)
        self.assertEqual(
            render.call_args_list[1].kwargs["range_label"],
            "24 小时（截至删除）",
        )
        self.assertEqual(render.call_args_list[1].kwargs["end_time"], deleted_at)

    async def test_mcdata_by_name_ignores_soft_deleted_servers(self):
        self.plugin.database.get_all_servers.return_value = {
            "1": {
                "id": 1,
                "name": "主服",
                "host": "main.example.com",
                "deleted_time": 50_000,
            },
            "2": {
                "id": 2,
                "name": "主服",
                "host": "main.example.com",
                "deleted_time": None,
            },
            "3": {
                "id": 3,
                "name": "已退役服",
                "host": "retired.example.com",
                "deleted_time": 60_000,
            },
        }
        self.plugin.database.get_trend_points.return_value = [
            types.SimpleNamespace(timestamp=99_000, count=5, resolution_minutes=15)
        ]

        with (
            patch.object(MAIN.time, "time", return_value=100_000),
            patch.object(
                MAIN,
                "generate_trend_chart_image",
                return_value="chart",
            ) as render,
        ):
            active_hit = await collect_results(
                self.plugin.mcdata(self.event, "主服", "7d")
            )
            deleted_name_miss = await collect_results(
                self.plugin.mcdata(self.event, "已退役服", "7d")
            )

        self.assertEqual(active_hit, [["chart"]])
        render.assert_called_once()
        self.assertEqual(render.call_args.args[1], "[2]主服")
        self.assertEqual(render.call_args.kwargs["end_time"], 100_000)
        self.assertEqual(deleted_name_miss, ["没有找到服务器 已退役服"])


class SamplingLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = MAIN.MyPlugin.__new__(MAIN.MyPlugin)
        self.plugin.context = types.SimpleNamespace(send_message=AsyncMock())
        self.plugin._database = make_database_mock()
        self.plugin._trend_task = None
        self.plugin._sampling_lock = None
        self.plugin._query_semaphore = None
        self.plugin._last_compaction_hour = None
        self.plugin._resolved_scope_ids = set()
        self.plugin._paused_child_scope_ids = set()
        self.plugin._player_notification_states = {}
        self.plugin._warned_missing_notification_servers = set()
        self.plugin._warned_notification_scopes = set()
        self.plugin._group_sharing = MAIN.GroupSharingResolver()

    async def test_notification_startup_builds_complete_baseline_without_message(self):
        configure_player_notifications(self.plugin)
        scope_id = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            }
        ]
        self.plugin._query_server_status = AsyncMock(
            side_effect=[
                {"plays_online": 2},
                {
                    "plays_online": 2,
                    "players_list": ["Alice", "Bob"],
                    "players_complete": True,
                },
            ]
        )

        with patch.object(MAIN.time, "time", return_value=600):
            await self.plugin._sample_all_servers()

        self.assertEqual(
            self.plugin._query_server_status.await_args_list,
            [call("nine.example.com"), call("nine.example.com", include_players=True)],
        )
        self.assertEqual(
            self.plugin._player_notification_states[(scope_id, 9)],
            MAIN.PlayerNotificationState(
                host="nine.example.com",
                online_count=2,
                players=frozenset({"Alice", "Bob"}),
            ),
        )
        self.plugin.context.send_message.assert_not_awaited()
        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [(scope_id, 9, 2)],
            timestamp=600,
        )

    async def test_unchanged_population_skips_player_detail(self):
        configure_player_notifications(self.plugin)
        scope_id = "session:adapter-a:GroupMessage:10000"
        state = MAIN.PlayerNotificationState(
            host="nine.example.com",
            online_count=2,
            players=frozenset({"Alice", "Bob"}),
        )
        self.plugin._player_notification_states[(scope_id, 9)] = state
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            }
        ]
        self.plugin._query_server_status = AsyncMock(
            return_value={"plays_online": 2}
        )

        await self.plugin._sample_all_servers()

        self.plugin._query_server_status.assert_awaited_once_with("nine.example.com")
        self.assertEqual(self.plugin._player_notification_states[(scope_id, 9)], state)
        self.plugin.context.send_message.assert_not_awaited()

    async def test_named_changes_from_multiple_servers_are_batched_per_group(self):
        configure_player_notifications(
            self.plugin,
            server_ids=(14, 9),
            notification_groups=("10000", "10001"),
        )
        scope_id = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 14,
                "name": "十四号服",
                "host": "fourteen.example.com",
            },
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            },
        ]
        self.plugin._player_notification_states.update(
            {
                (scope_id, 14): MAIN.PlayerNotificationState(
                    "fourteen.example.com",
                    2,
                    frozenset({"Carol", "Dave"}),
                ),
                (scope_id, 9): MAIN.PlayerNotificationState(
                    "nine.example.com",
                    1,
                    frozenset({"Alice"}),
                ),
            }
        )

        async def query(host, *, include_players=False):
            if not include_players:
                return {
                    "plays_online": 1 if host.startswith("fourteen") else 2
                }
            if host.startswith("fourteen"):
                return {
                    "plays_online": 1,
                    "players_list": ["Dave"],
                    "players_complete": True,
                }
            return {
                "plays_online": 2,
                "players_list": ["Alice", "Bob"],
                "players_complete": True,
            }

        self.plugin._query_server_status = AsyncMock(side_effect=query)

        await self.plugin._sample_all_servers()

        self.assertEqual(self.plugin._query_server_status.await_count, 4)
        messages = {
            sent.args[0]: sent.args[1].chain[0].text
            for sent in self.plugin.context.send_message.await_args_list
        }
        expected = (
            "「Bob」进入了「九号服」\n"
            "「Carol」退出了「十四号服」"
        )
        self.assertEqual(
            messages,
            {
                "adapter-a:GroupMessage:10000": expected,
                "adapter-a:GroupMessage:10001": expected,
            },
        )

    async def test_detail_failure_uses_anonymous_change_and_keeps_trend(self):
        configure_player_notifications(self.plugin)
        scope_id = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            }
        ]
        self.plugin._player_notification_states[(scope_id, 9)] = (
            MAIN.PlayerNotificationState(
                "nine.example.com",
                1,
                frozenset({"Alice"}),
            )
        )
        self.plugin._query_server_status = AsyncMock(
            side_effect=[{"plays_online": 3}, None]
        )

        with patch.object(MAIN.time, "time", return_value=600):
            await self.plugin._sample_all_servers()

        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [(scope_id, 9, 3)],
            timestamp=600,
        )
        sent_chain = self.plugin.context.send_message.await_args.args[1]
        self.assertEqual(
            sent_chain.chain[0].text,
            "一名匿名玩家进入了「九号服」\n"
            "一名匿名玩家进入了「九号服」",
        )
        self.assertIsNone(
            self.plugin._player_notification_states[(scope_id, 9)].players
        )

    async def test_failed_light_query_resets_baseline_and_recovery_is_silent(self):
        configure_player_notifications(self.plugin)
        scope_id = "session:adapter-a:GroupMessage:10000"
        target = {
            "scope_id": scope_id,
            "id": 9,
            "name": "九号服",
            "host": "nine.example.com",
        }
        self.plugin.database.get_all_server_targets.return_value = [target]
        self.plugin._player_notification_states[(scope_id, 9)] = (
            MAIN.PlayerNotificationState(
                "nine.example.com",
                2,
                frozenset({"Alice", "Bob"}),
            )
        )
        self.plugin._query_server_status = AsyncMock(return_value=None)

        await self.plugin._sample_all_servers()

        self.assertNotIn((scope_id, 9), self.plugin._player_notification_states)
        self.plugin._query_server_status = AsyncMock(
            side_effect=[
                {"plays_online": 1},
                {
                    "plays_online": 1,
                    "players_list": ["Alice"],
                    "players_complete": True,
                },
            ]
        )
        self.plugin.context.send_message.reset_mock()

        await self.plugin._sample_all_servers()

        self.plugin.context.send_message.assert_not_awaited()
        self.assertEqual(
            self.plugin._player_notification_states[(scope_id, 9)].players,
            frozenset({"Alice"}),
        )

    async def test_detail_query_is_deduplicated_for_same_host(self):
        configure_player_notifications(self.plugin, server_ids=(9, 10))
        scope_id = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": server_id,
                "name": f"{server_id}号服",
                "host": "same.example.com",
            }
            for server_id in (9, 10)
        ]
        for server_id in (9, 10):
            self.plugin._player_notification_states[(scope_id, server_id)] = (
                MAIN.PlayerNotificationState(
                    "same.example.com",
                    1,
                    frozenset({"Alice"}),
                )
            )
        self.plugin._query_server_status = AsyncMock(
            side_effect=[
                {"plays_online": 2},
                {
                    "plays_online": 2,
                    "players_list": ["Alice", "Bob"],
                    "players_complete": True,
                },
            ]
        )

        await self.plugin._sample_all_servers()

        self.assertEqual(
            self.plugin._query_server_status.await_args_list,
            [call("same.example.com"), call("same.example.com", include_players=True)],
        )

    async def test_notification_send_failure_does_not_undo_recorded_sample(self):
        configure_player_notifications(self.plugin)
        scope_id = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            }
        ]
        self.plugin._player_notification_states[(scope_id, 9)] = (
            MAIN.PlayerNotificationState(
                "nine.example.com",
                1,
                frozenset({"Alice"}),
            )
        )
        self.plugin._query_server_status = AsyncMock(
            side_effect=[
                {"plays_online": 2},
                {
                    "plays_online": 2,
                    "players_list": ["Alice", "Bob"],
                    "players_complete": True,
                },
            ]
        )
        self.plugin.context.send_message.side_effect = RuntimeError("unavailable")

        completed = await self.plugin._sample_all_servers()

        self.assertTrue(completed)
        self.plugin.database.record_poll_results.assert_awaited_once()

    async def test_notification_send_timeout_is_isolated(self):
        async def never_returns(*_args):
            await asyncio.Event().wait()

        self.plugin.context.send_message.side_effect = never_returns
        changes = {
            "adapter-a:GroupMessage:10001": [
                MAIN.PlayerChange(9, "九号服", True, "Alice")
            ]
        }

        with patch.object(MAIN, "NOTIFICATION_SEND_TIMEOUT_SECONDS", 0.01):
            await self.plugin._send_player_change_notifications(changes)

        self.plugin.context.send_message.assert_awaited_once()

    async def test_database_failure_does_not_advance_notification_baseline(self):
        configure_player_notifications(self.plugin)
        scope_id = "session:adapter-a:GroupMessage:10000"
        previous = MAIN.PlayerNotificationState(
            "nine.example.com",
            1,
            frozenset({"Alice"}),
        )
        self.plugin._player_notification_states[(scope_id, 9)] = previous
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            }
        ]
        self.plugin.database.record_poll_results.side_effect = RuntimeError(
            "database unavailable"
        )
        self.plugin._query_server_status = AsyncMock(
            side_effect=[
                {"plays_online": 2},
                {
                    "plays_online": 2,
                    "players_list": ["Alice", "Bob"],
                    "players_complete": True,
                },
            ]
        )

        with self.assertRaisesRegex(RuntimeError, "database unavailable"):
            await self.plugin._sample_all_servers()

        self.assertEqual(
            self.plugin._player_notification_states[(scope_id, 9)],
            previous,
        )
        self.plugin.context.send_message.assert_not_awaited()

    async def test_missing_server_id_warns_once_without_extra_query(self):
        configure_player_notifications(self.plugin, server_ids=(9, 99))
        scope_id = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": scope_id,
                "id": 9,
                "name": "九号服",
                "host": "nine.example.com",
            }
        ]
        self.plugin._query_server_status = AsyncMock(
            side_effect=[
                {"plays_online": 0},
                {
                    "plays_online": 0,
                    "players_list": [],
                    "players_complete": True,
                },
                {"plays_online": 0},
            ]
        )

        await self.plugin._sample_all_servers()
        await self.plugin._sample_all_servers()

        self.assertIn(
            (scope_id, 99),
            self.plugin._warned_missing_notification_servers,
        )
        self.assertEqual(self.plugin._query_server_status.await_count, 3)

    def test_minute_alignment(self):
        self.assertEqual(self.plugin._seconds_until_next_minute(120.0), 60.0)
        self.assertAlmostEqual(self.plugin._seconds_until_next_minute(121.25), 58.75)
        self.assertAlmostEqual(self.plugin._seconds_until_next_minute(179.9), 0.1)

    async def test_sampling_deduplicates_hosts_across_scopes(self):
        self.plugin.database.get_all_server_targets.return_value = [
            {"scope_id": "100", "id": 1, "host": "same.example.com"},
            {"scope_id": "200", "id": 8, "host": "same.example.com"},
            {"scope_id": "100", "id": 2, "host": "other.example.com"},
        ]

        async def query(host):
            return {"plays_online": 7 if host.startswith("same") else 3}

        self.plugin._query_server_status = AsyncMock(side_effect=query)
        with patch.object(MAIN.time, "time", return_value=600):
            completed = await self.plugin._sample_all_servers()

        self.assertTrue(completed)
        self.assertEqual(self.plugin._query_server_status.await_count, 2)
        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [("100", 1, 7), ("200", 8, 7), ("100", 2, 3)],
            timestamp=600,
        )

    async def test_shared_child_scope_is_paused_and_resumes_when_unlinked(self):
        configure_group_sharing(self.plugin)
        child_scope = "session:adapter-a:GroupMessage:10001"
        main_scope = "session:adapter-a:GroupMessage:10000"
        self.plugin.database.get_all_server_targets.return_value = [
            {"scope_id": child_scope, "id": 1, "host": "same.example.com"},
            {"scope_id": main_scope, "id": 9, "host": "same.example.com"},
            {"scope_id": "legacy", "id": 2, "host": "other.example.com"},
        ]
        self.plugin._query_server_status = AsyncMock(return_value={"plays_online": 5})

        with patch.object(MAIN.time, "time", return_value=600):
            await self.plugin._sample_all_servers()

        self.plugin.database.close_open_gaps_for_scopes.assert_awaited_once_with(
            {child_scope},
            timestamp=600,
        )
        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [(main_scope, 9, 5), ("legacy", 2, 5)],
            timestamp=600,
        )

        self.plugin._group_sharing = MAIN.GroupSharingResolver()
        self.plugin.database.record_poll_results.reset_mock()
        self.plugin.database.close_open_gaps_for_scopes.reset_mock()
        with patch.object(MAIN.time, "time", return_value=660):
            await self.plugin._sample_all_servers()

        self.plugin.database.close_open_gaps_for_scopes.assert_not_awaited()
        self.plugin.database.record_poll_results.assert_awaited_once_with(
            [
                (child_scope, 1, 5),
                (main_scope, 9, 5),
                ("legacy", 2, 5),
            ],
            timestamp=660,
        )

    async def test_legacy_child_scope_is_excluded_from_sampling(self):
        configure_group_sharing(self.plugin)
        self.plugin.database.get_all_server_targets.return_value = [
            {"scope_id": "10001", "id": 1, "host": "old.example.com"},
        ]
        self.plugin._query_server_status = AsyncMock()

        with patch.object(MAIN.time, "time", return_value=600):
            await self.plugin._sample_all_servers()

        self.plugin.database.close_open_gaps_for_scopes.assert_awaited_once_with(
            {"10001"},
            timestamp=600,
        )
        self.plugin._query_server_status.assert_not_awaited()
        self.plugin.database.record_poll_results.assert_not_awaited()

    async def test_sampling_uses_fixed_worker_pool_for_many_hosts(self):
        self.plugin.database.get_all_server_targets.return_value = [
            {
                "scope_id": "100",
                "id": index,
                "host": f"server-{index}.example.com",
            }
            for index in range(100)
        ]
        active = 0
        maximum = 0

        async def query(_host):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0)
            active -= 1
            return {"plays_online": 1}

        self.plugin._query_server_status = AsyncMock(side_effect=query)
        await self.plugin._sample_all_servers()

        self.assertEqual(self.plugin._query_server_status.await_count, 100)
        self.assertEqual(maximum, MAIN.MAX_QUERY_CONCURRENCY)

    async def test_query_concurrency_is_limited_to_eight(self):
        active = 0
        maximum = 0

        async def query(_host, *, include_players):
            nonlocal active, maximum
            self.assertFalse(include_players)
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0.01)
            active -= 1
            return {"plays_online": 1}

        with patch.object(MAIN, "get_server_status", side_effect=query):
            await asyncio.gather(
                *(self.plugin._query_server_status(f"host-{index}") for index in range(20))
            )

        self.assertEqual(maximum, MAIN.MAX_QUERY_CONCURRENCY)

    async def test_query_timeout_becomes_failed_sample(self):
        async def never_finishes(_host, *, include_players):
            self.assertFalse(include_players)
            await asyncio.sleep(10)

        with (
            patch.object(MAIN, "QUERY_TIMEOUT_SECONDS", 0.01),
            patch.object(MAIN, "get_server_status", side_effect=never_finishes),
        ):
            result = await self.plugin._query_server_status("slow.example.com")

        self.assertIsNone(result)

    async def test_query_timeout_includes_semaphore_wait(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        async def blocked_query(_host, *, include_players):
            self.assertFalse(include_players)
            entered.set()
            await release.wait()
            return {"plays_online": 1}

        self.plugin._query_semaphore = asyncio.Semaphore(1)
        with patch.object(MAIN, "get_server_status", side_effect=blocked_query) as query:
            first = asyncio.create_task(self.plugin._query_server_status("first.example.com"))
            await asyncio.wait_for(entered.wait(), timeout=1)
            with patch.object(MAIN, "QUERY_TIMEOUT_SECONDS", 0.01):
                second = await self.plugin._query_server_status("queued.example.com")
            release.set()
            await first

        self.assertIsNone(second)
        query.assert_awaited_once_with(
            "first.example.com",
            include_players=False,
        )

    async def test_overlapping_sampling_round_is_skipped(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        async def targets():
            entered.set()
            await release.wait()
            return []

        self.plugin.database.get_all_server_targets.side_effect = targets
        first = asyncio.create_task(self.plugin._sample_all_servers())
        await entered.wait()
        second = await self.plugin._sample_all_servers()
        release.set()
        self.assertTrue(await first)
        self.assertFalse(second)
        self.assertEqual(self.plugin.database.get_all_server_targets.await_count, 1)

    async def test_sampling_loop_samples_immediately_and_compacts_once_per_hour(self):
        self.plugin._sample_all_servers = AsyncMock(return_value=True)
        sleep = AsyncMock(side_effect=asyncio.CancelledError)
        with (
            patch.object(MAIN.time, "time", return_value=7200),
            patch.object(MAIN.asyncio, "sleep", sleep),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await self.plugin._sampling_loop()

        self.plugin._sample_all_servers.assert_awaited_once_with()
        self.plugin.database.compact.assert_awaited_once_with(now=7200)
        sleep.assert_awaited_once_with(60.0)

    async def test_initialize_starts_task_and_terminate_closes_database(self):
        database = make_database_mock()
        started = asyncio.Event()

        async def loop():
            started.set()
            await asyncio.Event().wait()

        plugin = MAIN.MyPlugin(None)
        plugin._sampling_loop = loop
        with patch.object(
            MAIN.McDatabase,
            "open_or_migrate",
            AsyncMock(return_value=database),
        ) as open_database:
            await plugin.initialize()
            await asyncio.wait_for(started.wait(), timeout=1)
            self.assertIsNotNone(plugin._trend_task)
            await plugin.terminate()

        open_database.assert_awaited_once_with(Path("/tmp/plugin-data"))
        database.close.assert_awaited_once_with()
        self.assertIsNone(plugin._trend_task)
        self.assertIsNone(plugin._database)

    async def test_initialize_persists_grouped_rcon_as_server_cards_once(self):
        class SaveableConfig(dict):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.save_config_async = AsyncMock(return_value=True)

        config = SaveableConfig(
            rcon_server_configs=[
                {
                    "enabled": True,
                    "group_id": "10001",
                    "servers": json.dumps(
                        [
                            {
                                "server_id": 1,
                                "rcon_host": "127.0.0.1",
                                "rcon_port": 25571,
                                "rcon_password": "one",
                            },
                            {
                                "server_id": 14,
                                "rcon_host": "192.168.1.14",
                                "rcon_port": 25574,
                                "rcon_password": "fourteen",
                            },
                        ]
                    ),
                },
            ]
        )
        database = make_database_mock()
        started = asyncio.Event()

        async def loop():
            started.set()
            await asyncio.Event().wait()

        plugin = MAIN.MyPlugin(None, config=config)
        plugin._sampling_loop = loop
        self.assertTrue(plugin._rcon_config_migrated)
        config.save_config_async.assert_not_awaited()

        with patch.object(
            MAIN.McDatabase,
            "open_or_migrate",
            AsyncMock(return_value=database),
        ):
            await plugin.initialize()
            await asyncio.wait_for(started.wait(), timeout=1)
            await plugin.initialize()
            await plugin.terminate()

        config.save_config_async.assert_awaited_once_with()
        self.assertFalse(plugin._rcon_config_migrated)
        self.assertEqual(plugin._rcon_configs.get("10001", 1).port, 25571)
        self.assertEqual(plugin._rcon_configs.get("10001", 14).port, 25574)
        self.assertEqual(len(config["rcon_server_configs"]), 2)
        self.assertTrue(all("servers" not in item for item in config["rcon_server_configs"]))

    async def test_initialize_keeps_runtime_migration_when_save_is_superseded(self):
        class SaveableConfig(dict):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.save_config_async = AsyncMock(return_value=False)

        config = SaveableConfig(
            rcon_server_configs=[
                {
                    "enabled": True,
                    "group_id": "10001",
                    "servers": json.dumps(
                        [
                            {
                                "server_id": 14,
                                "rcon_host": "192.168.1.14",
                                "rcon_port": 25574,
                                "rcon_password": "fourteen",
                            }
                        ]
                    ),
                }
            ]
        )
        database = make_database_mock()

        plugin = MAIN.MyPlugin(None, config=config)
        plugin._sampling_loop = AsyncMock(side_effect=asyncio.CancelledError)

        with (
            patch.object(
                MAIN.McDatabase,
                "open_or_migrate",
                AsyncMock(return_value=database),
            ),
            self.assertLogs(MAIN.logger, level="WARNING") as logs,
        ):
            await plugin.initialize()
            await plugin.terminate()

        config.save_config_async.assert_awaited_once_with()
        self.assertFalse(plugin._rcon_config_migrated)
        self.assertEqual(plugin._rcon_configs.get("10001", 14).port, 25574)
        self.assertTrue(any("被更新版本取代" in message for message in logs.output))

    async def test_initialize_keeps_runtime_migration_when_save_fails(self):
        class SaveableConfig(dict):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.save_config_async = AsyncMock(side_effect=OSError("disk full"))

        config = SaveableConfig(
            rcon_server_configs=[
                {
                    "enabled": True,
                    "group_id": "10001",
                    "servers": json.dumps(
                        [
                            {
                                "server_id": 14,
                                "rcon_host": "192.168.1.14",
                                "rcon_port": 25574,
                                "rcon_password": "fourteen",
                            }
                        ]
                    ),
                }
            ]
        )
        database = make_database_mock()

        plugin = MAIN.MyPlugin(None, config=config)
        plugin._sampling_loop = AsyncMock(side_effect=asyncio.CancelledError)

        with (
            patch.object(
                MAIN.McDatabase,
                "open_or_migrate",
                AsyncMock(return_value=database),
            ),
            self.assertLogs(MAIN.logger, level="WARNING") as logs,
        ):
            await plugin.initialize()
            await plugin.terminate()

        config.save_config_async.assert_awaited_once_with()
        self.assertTrue(plugin._rcon_config_migrated)
        self.assertEqual(plugin._rcon_configs.get("10001", 14).port, 25574)
        self.assertTrue(any("保存 RCON 单服务器表单迁移失败" in message for message in logs.output))

    async def test_concurrent_initialize_creates_only_one_database_and_task(self):
        database = make_database_mock()
        started = asyncio.Event()

        async def loop():
            started.set()
            await asyncio.Event().wait()

        plugin = MAIN.MyPlugin(None)
        plugin._sampling_loop = loop
        with patch.object(
            MAIN.McDatabase,
            "open_or_migrate",
            AsyncMock(return_value=database),
        ) as open_database:
            await asyncio.gather(plugin.initialize(), plugin.initialize())
            await asyncio.wait_for(started.wait(), timeout=1)
            task = plugin._trend_task
            await plugin.terminate()

        open_database.assert_awaited_once_with(Path("/tmp/plugin-data"))
        self.assertIsNotNone(task)
        database.close.assert_awaited_once_with()


class ScopeIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = MAIN.MyPlugin.__new__(MAIN.MyPlugin)
        self.plugin._database = make_database_mock()
        self.plugin._resolved_scope_ids = set()
        self.plugin._paused_child_scope_ids = set()
        self.plugin._group_sharing = MAIN.GroupSharingResolver()

    async def test_child_scope_routes_to_main_and_migrates_both_once(self):
        configure_group_sharing(self.plugin)
        raw_child_scope = "session:adapter-a:GroupMessage:10001"
        main_scope = "session:adapter-a:GroupMessage:10000"

        first = await self.plugin._scope_access(FakeEvent())
        second = await self.plugin._scope_access(FakeEvent())

        self.assertTrue(first.is_child)
        self.assertEqual(first.raw_scope_id, raw_child_scope)
        self.assertEqual(first.data_scope_id, main_scope)
        self.assertEqual(second, first)
        self.assertEqual(
            self.plugin.database.migrate_legacy_scope.await_args_list,
            [call("10001", raw_child_scope), call("10000", main_scope)],
        )

    async def test_child_scope_sharing_stays_inside_each_adapter(self):
        configure_group_sharing(self.plugin)

        first = await self.plugin._scope_id(FakeEvent())
        second = await self.plugin._scope_id(
            FakeEvent(
                origin="adapter-b:GroupMessage:10001",
                platform_id="adapter-b",
            )
        )

        self.assertEqual(first, "session:adapter-a:GroupMessage:10000")
        self.assertEqual(second, "session:adapter-b:GroupMessage:10000")
        self.assertNotEqual(first, second)

    async def test_same_group_id_on_different_adapters_is_isolated(self):
        first = FakeEvent(origin="adapter-a:GroupMessage:10001")
        second = FakeEvent(
            origin="adapter-b:GroupMessage:10001",
            platform_id="adapter-b",
        )

        first_scope = await self.plugin._scope_id(first)
        second_scope = await self.plugin._scope_id(second)

        self.assertEqual(first_scope, "session:adapter-a:GroupMessage:10001")
        self.assertEqual(second_scope, "session:adapter-b:GroupMessage:10001")
        self.assertNotEqual(first_scope, second_scope)
        self.assertEqual(
            self.plugin.database.migrate_legacy_scope.await_args_list,
            [call("10001", first_scope), call("10001", second_scope)],
        )

    async def test_private_sessions_are_isolated_and_do_not_claim_empty_scope(self):
        first = FakeEvent(
            origin="adapter-a:FriendMessage:user-a",
            group_id="",
            session_id="user-a",
            sender_id="user-a",
        )
        second = FakeEvent(
            origin="adapter-a:FriendMessage:user-b",
            group_id="",
            session_id="user-b",
            sender_id="user-b",
        )

        first_scope = await self.plugin._scope_id(first)
        second_scope = await self.plugin._scope_id(second)

        self.assertNotEqual(first_scope, second_scope)
        self.plugin.database.migrate_legacy_scope.assert_not_awaited()

    async def test_scope_migration_check_is_cached_for_session(self):
        event = FakeEvent()

        await self.plugin._scope_id(event)
        await self.plugin._scope_id(event)

        self.plugin.database.migrate_legacy_scope.assert_awaited_once_with(
            "10001",
            TEST_SCOPE_ID,
        )


class AstrBotCommandContractTests(unittest.TestCase):
    def test_help_matches_current_commands_permissions_and_edge_cases(self):
        help_text = MAIN.HELP_INFO
        command_tokens = {
            line.split(maxsplit=1)[0]
            for line in help_text.splitlines()
            if line.startswith("/")
        }

        self.assertEqual(help_text, help_text.strip())
        self.assertTrue(
            {
                "/mchelp",
                "/mc",
                "/mclist",
                "/mcids",
                "/mcdata",
                "/mcget",
                "/mcadd",
                "/mcdel",
                "/mcpurge",
                "/mcup",
                "/mccleanup",
                "/mcrun",
                "/mcrunlist",
            }.issubset(command_tokens)
        )
        for expected in (
            "管理员查询命令（绑定子群可用）",
            "服务器管理命令（仅 AstrBot 管理员，绑定子群不可用）",
            "列出服务器 ID、名称和地址",
            "列出全部服务器 ID 与状态",
            "最长 3650 天",
            "时间范围截至删除时刻倒查",
            "彻底删除（真删除）",
            "force=True 只跳过连通性预检",
            "私网访问保护",
            "单个纯数字命中服务器 ID 时查询该服，否则作为全服小时数",
            "只改地址时请把当前名称填作新名称",
            "通报群可以是当前 Q 群或其绑定子群",
            "人数不变的玩家替换无法检测",
            "管理员远程控制命令（绑定子群可用）",
            "每张 RCON 配置卡只对应一台服务器",
            "/mcrun 服务器名称片段或 ID \"命令\"",
            "/mcrunlist",
            "不显示密码",
            "名称片段匹配多台时拒绝执行",
            "命令必须使用 ASCII 双引号完整包围",
            "包括 stop、op 在内的任意命令",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, help_text)
        for obsolete in (
            "跳过预查询检查强制添加",
            "列出所有服务器及其 ID",
            "仅传时间范围时输出",
        ):
            with self.subTest(obsolete=obsolete):
                self.assertNotIn(obsolete, help_text)

    def test_constructor_accepts_astrbot_config_injection(self):
        plugin = MAIN.MyPlugin(
            None,
            config={
                "shared_group_sets": [
                    {
                        "__template_key": "main_group",
                        "enabled": True,
                        "main_group_id": "100",
                        "child_group_ids": ["101"],
                    }
                ]
            },
        )

        self.assertEqual(plugin._group_sharing.main_group_for("101"), "100")

    def test_invalid_rcon_configuration_keeps_original_entries(self):
        entries = [
            {
                "group_id": "100",
                "server_id": 3,
                "rcon_password": "secret",
            },
            {
                "group_id": "100",
                "server_id": 4,
                "rcon_password": "",
            },
        ]
        config = {"rcon_server_configs": entries}

        with self.assertRaisesRegex(MAIN.RconConfigError, "不能为空"):
            MAIN.MyPlugin(None, config=config)

        self.assertIs(config["rcon_server_configs"], entries)

    def test_required_command_parameters_keep_runtime_types(self):
        required_parameters = {
            "mcadd": ("name", "host"),
            "mcdel": ("identifier",),
            "mcpurge": ("identifier",),
            "mcget": ("identifier",),
            "mcup": ("identifier",),
        }

        for method_name, parameter_names in required_parameters.items():
            signature = inspect.signature(getattr(MAIN.MyPlugin, method_name))
            for parameter_name in parameter_names:
                with self.subTest(method=method_name, parameter=parameter_name):
                    self.assertIs(signature.parameters[parameter_name].annotation, str)

    def test_frozen_command_filter_rejects_missing_required_arguments(self):
        for method_name in ("mcadd", "mcdel", "mcpurge", "mcget", "mcup"):
            with self.subTest(method=method_name):
                with self.assertRaisesRegex(ValueError, "必要参数缺失"):
                    astrbot_426_parse_params(
                        getattr(MAIN.MyPlugin, method_name),
                        [],
                    )

    def test_frozen_command_filter_preserves_optional_mcdata_compatibility(self):
        empty = astrbot_426_parse_params(MAIN.MyPlugin.mcdata, [])
        numeric = astrbot_426_parse_params(MAIN.MyPlugin.mcdata, ["14"])

        self.assertEqual(empty, {"identifier": None, "time_range": None})
        self.assertEqual(numeric, {"identifier": 14, "time_range": None})

    def test_frozen_command_filter_parses_mcadd_force_boolean(self):
        parsed = astrbot_426_parse_params(
            MAIN.MyPlugin.mcadd,
            ["主服", "example.com", "True"],
        )

        self.assertEqual(
            parsed,
            {"name": "主服", "host": "example.com", "force": True},
        )


if __name__ == "__main__":
    unittest.main()
