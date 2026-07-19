import importlib.util
import logging
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, call, patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "astrbot_mcgetter_enhanced"


def _decorator(*_args, **_kwargs):
    def apply(target):
        return target

    return apply


async def _async_noop(*_args, **_kwargs):
    return None


def _install_astrbot_stubs() -> None:
    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    core = types.ModuleType("astrbot.core")
    core.__path__ = []
    message = types.ModuleType("astrbot.core.message")
    message.__path__ = []
    components = types.ModuleType("astrbot.core.message.components")

    class Image:
        @staticmethod
        def fromBase64(value):
            return value

    components.Image = Image

    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    api.logger = logging.getLogger("astrbot-test")
    event = types.ModuleType("astrbot.api.event")

    class PermissionType:
        ADMIN = "admin"

    event.filter = types.SimpleNamespace(
        command=_decorator,
        permission_type=_decorator,
        PermissionType=PermissionType,
    )
    event.AstrMessageEvent = object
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
    star.register = _decorator

    modules = {
        "astrbot": astrbot,
        "astrbot.core": core,
        "astrbot.core.message": message,
        "astrbot.core.message.components": components,
        "astrbot.api": api,
        "astrbot.api.event": event,
        "astrbot.api.star": star,
    }
    sys.modules.update(modules)


def _install_project_dependency_stubs() -> None:
    package = types.ModuleType(PACKAGE_NAME)
    package.__path__ = [str(ROOT)]
    script_package = types.ModuleType(f"{PACKAGE_NAME}.script")
    script_package.__path__ = [str(ROOT / "script")]

    server_info = types.ModuleType(f"{PACKAGE_NAME}.script.get_server_info")
    server_info.get_server_status = _async_noop

    image = types.ModuleType(f"{PACKAGE_NAME}.script.get_img")
    image.generate_server_info_image = _async_noop

    chart = types.ModuleType(f"{PACKAGE_NAME}.script.bar_chart")
    chart.generate_bar_chart_image = lambda *_args, **_kwargs: ""

    json_operate = types.ModuleType(f"{PACKAGE_NAME}.script.json_operate")
    for name in (
        "read_json",
        "add_data",
        "del_data",
        "update_data",
        "get_all_servers",
        "get_server_info",
        "update_server_status",
        "auto_cleanup_servers",
        "append_trend_point",
        "get_trend_history",
        "get_all_trend_histories",
    ):
        setattr(json_operate, name, _async_noop)

    def get_server_by_name(data, name):
        for server_id, server in data.get("servers", {}).items():
            if server.get("name") == name:
                return server_id, server
        return None

    json_operate.get_server_by_name = get_server_by_name

    modules = {
        PACKAGE_NAME: package,
        f"{PACKAGE_NAME}.script": script_package,
        f"{PACKAGE_NAME}.script.get_server_info": server_info,
        f"{PACKAGE_NAME}.script.get_img": image,
        f"{PACKAGE_NAME}.script.bar_chart": chart,
        f"{PACKAGE_NAME}.script.json_operate": json_operate,
    }
    sys.modules.update(modules)


def _load_main_module():
    module_name = f"{PACKAGE_NAME}.main"
    stub_names = (
        "astrbot",
        "astrbot.core",
        "astrbot.core.message",
        "astrbot.core.message.components",
        "astrbot.api",
        "astrbot.api.event",
        "astrbot.api.star",
        PACKAGE_NAME,
        f"{PACKAGE_NAME}.script",
        f"{PACKAGE_NAME}.script.get_server_info",
        f"{PACKAGE_NAME}.script.get_img",
        f"{PACKAGE_NAME}.script.bar_chart",
        f"{PACKAGE_NAME}.script.json_operate",
        module_name,
    )
    missing = object()
    previous_modules = {name: sys.modules.get(name, missing) for name in stub_names}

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
        for name, previous in previous_modules.items():
            if previous is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


MAIN = _load_main_module()


class FakeEvent:
    def get_group_id(self):
        return "10001"

    def plain_result(self, text):
        return text


async def collect_results(generator):
    return [result async for result in generator]


class McCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin = MAIN.MyPlugin.__new__(MAIN.MyPlugin)
        self.plugin.context = None
        self.plugin.get_json_path = AsyncMock(return_value=Path("/tmp/group.json"))
        self.event = FakeEvent()

    async def test_all_servers_return_one_sorted_text_message_without_player_names(self):
        data = {
            "servers": {
                "9": {"id": 9, "name": "九号服", "host": "nine.example.com"},
                "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
            }
        }

        async def query_status(*, host, server_id, json_path):
            self.assertEqual(json_path, "/tmp/group.json")
            if host == "two.example.com":
                return {"plays_online": 3, "players_list": ["Alice"]}
            return None

        self.plugin._query_and_record_server = AsyncMock(side_effect=query_status)
        cleanup = AsyncMock(return_value=[])
        with (
            patch.object(MAIN, "read_json", AsyncMock(return_value=data)),
            patch.object(MAIN, "auto_cleanup_servers", cleanup),
        ):
            results = await collect_results(self.plugin.mcgetter(self.event))

        self.assertEqual(results, ["二号服：3 人在线\n九号服：无法连接"])
        self.assertEqual(
            self.plugin._query_and_record_server.await_args_list,
            [
                call(host="two.example.com", server_id="2", json_path="/tmp/group.json"),
                call(host="nine.example.com", server_id="9", json_path="/tmp/group.json"),
            ],
        )
        cleanup.assert_awaited_once_with("/tmp/group.json")

    async def test_single_server_by_id_includes_player_names_and_skips_cleanup(self):
        data = {
            "servers": {
                "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
                "9": {"id": 9, "name": "九号服", "host": "nine.example.com"},
            }
        }
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 2, "players_list": ["Alice", "Bob"]}
        )
        cleanup = AsyncMock(return_value=[])
        with (
            patch.object(MAIN, "read_json", AsyncMock(return_value=data)),
            patch.object(MAIN, "auto_cleanup_servers", cleanup),
        ):
            results = await collect_results(self.plugin.mcgetter(self.event, "9"))

        self.assertEqual(results, ["九号服：2 人在线\n在线玩家：Alice、Bob"])
        self.plugin._query_and_record_server.assert_awaited_once_with(
            host="nine.example.com",
            server_id="9",
            json_path="/tmp/group.json",
        )
        cleanup.assert_not_awaited()

    async def test_single_server_reports_hidden_player_list(self):
        data = {
            "servers": {
                "9": {"id": 9, "name": "九号服", "host": "nine.example.com"},
            }
        }
        self.plugin._query_and_record_server = AsyncMock(
            return_value={"plays_online": 4, "players_list": []}
        )
        with patch.object(MAIN, "read_json", AsyncMock(return_value=data)):
            results = await collect_results(self.plugin.mcgetter(self.event, "九号服"))

        self.assertEqual(results, ["九号服：4 人在线\n在线玩家：服务器未提供玩家名单"])

    async def test_unknown_server_returns_clear_message_without_query(self):
        data = {
            "servers": {
                "2": {"id": 2, "name": "二号服", "host": "two.example.com"},
            }
        }
        self.plugin._query_and_record_server = AsyncMock()
        with patch.object(MAIN, "read_json", AsyncMock(return_value=data)):
            results = await collect_results(self.plugin.mcgetter(self.event, "9"))

        self.assertEqual(results, ["没有找到服务器 9"])
        self.plugin._query_and_record_server.assert_not_awaited()

    async def test_query_helper_records_success_and_trend(self):
        status = {"plays_online": 5, "players_list": ["Alice"]}
        update = AsyncMock(return_value=True)
        append = AsyncMock(return_value=True)
        with (
            patch.object(MAIN, "get_server_status", AsyncMock(return_value=status)),
            patch.object(MAIN, "update_server_status", update),
            patch.object(MAIN, "append_trend_point", append),
        ):
            result = await self.plugin._query_and_record_server(
                "nine.example.com",
                "9",
                "/tmp/group.json",
            )

        self.assertIs(result, status)
        update.assert_awaited_once_with("/tmp/group.json", "9", True)
        self.assertEqual(append.await_count, 1)
        self.assertEqual(append.await_args.args[0:2], ("/tmp/group.json", "9"))
        self.assertEqual(append.await_args.args[3], 5)

    async def test_query_helper_records_failure_without_trend(self):
        update = AsyncMock(return_value=True)
        append = AsyncMock(return_value=True)
        with (
            patch.object(MAIN, "get_server_status", AsyncMock(return_value=None)),
            patch.object(MAIN, "update_server_status", update),
            patch.object(MAIN, "append_trend_point", append),
        ):
            result = await self.plugin._query_and_record_server(
                "offline.example.com",
                "9",
                "/tmp/group.json",
            )

        self.assertIsNone(result)
        update.assert_awaited_once_with("/tmp/group.json", "9", False)
        append.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
