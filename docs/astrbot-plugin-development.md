# AstrBot 插件开发接口快照

## 快照范围

- 抓取日期：2026-07-19（Asia/Shanghai）
- AstrBot 版本：`4.26.7`
- 上游分支：`AstrBotDevs/AstrBot` 的 `master`
- 上游提交：`fed29848ca0b3912ab6a8200a10cd0f2cb080f85`
- 官方模板：`Soulter/helloworld`
- 模板提交：`0c0d52b17e2feb76a7bcff887cac3d0e12eecc09`

这是给本仓库后续工作流使用的本地摘要。AstrBot 会持续演进；修改接口适配或声明兼容版本前，必须重新核对上游源码。

## 权威来源

按可信度从高到低使用：

1. [AstrBot 主仓库源码](https://github.com/AstrBotDevs/AstrBot/tree/fed29848ca0b3912ab6a8200a10cd0f2cb080f85)
2. [主仓库中的中文插件开发文档](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/docs/zh/dev/star/plugin-new.md)
3. [在线开发文档](https://docs.astrbot.app/dev/star/plugin-new.html)
4. [官方文档推荐的插件模板](https://github.com/Soulter/helloworld/tree/0c0d52b17e2feb76a7bcff887cac3d0e12eecc09)

重点文件：

- [事件与命令文档](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/docs/zh/dev/star/guides/listen-message-event.md)
- [插件配置文档](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/docs/zh/dev/star/guides/plugin-config.md)
- [消息发送文档](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/docs/zh/dev/star/guides/send-message.md)
- [存储文档](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/docs/zh/dev/star/guides/storage.md)
- [`astrbot.api.star` 公共导出](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/api/star/__init__.py)
- [`astrbot.api.event` 公共导出](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/api/event/__init__.py)
- [事件过滤器公共导出](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/api/event/filter/__init__.py)
- [`Star` 生命周期源码](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/core/star/base.py)
- [`StarTools.get_data_dir` 源码](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/core/star/star_tools.py)
- [`AstrMessageEvent` 源码](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/core/platform/astr_message_event.py)
- [消息组件源码](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/core/message/components.py)

旧的 `AstrBotDevs/AstrBot-docs` 仓库已归档，并明确说明文档已迁移到主仓库 `docs/`；不要再以旧仓库作为当前接口依据。

## 来源冲突处理

上游模板仍使用 `@register(...)`，但 AstrBot 4.26.7 的 `register_star()` 源码明确标记该装饰器已废弃，并说明 v3.5.19 之后会自动识别 `Star` 子类。遇到这种冲突时，以当前主仓库源码为准：旧插件可暂时兼容，新代码不应继续依赖该装饰器。

## 插件基本结构

最小目录：

```text
astrbot_plugin_example/
├── main.py
├── metadata.yaml
├── requirements.txt
└── README.md
```

- 插件类必须位于 `main.py` 并继承 `Star`。
- 处理函数必须定义在插件类中，前两个参数是 `self` 和 `event`。
- 复杂业务应下沉到独立模块，处理函数只负责解析事件和组织回复。
- 第三方依赖写入 `requirements.txt`。
- 持久数据放到 AstrBot 的 `data/plugin_data/`，不要写进插件源码目录，否则更新或重装时可能丢失。

推荐生命周期骨架：

```python
import asyncio
from contextlib import suppress

from astrbot.api.star import Context, Star


class MyPlugin(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        self._worker: asyncio.Task | None = None

    async def initialize(self) -> None:
        self._worker = asyncio.create_task(self._run_worker())

    async def terminate(self) -> None:
        if self._worker is None:
            return
        self._worker.cancel()
        with suppress(asyncio.CancelledError):
            await self._worker
        self._worker = None
```

`Star.initialize()` 会在插件激活时调用，`Star.terminate()` 会在禁用或重载时调用。后台任务应在这两个生命周期之间成对管理。

## 元数据

`metadata.yaml` 的常用字段：

```yaml
name: astrbot_plugin_example
display_name: 示例插件
desc: 插件的完整简介
short_desc: 用一句话说明插件用途
version: v1.0.0
author: YourName
repo: https://github.com/owner/repo
astrbot_version: ">=4.16,<5"
support_platforms:
  - aiocqhttp
  - telegram
```

- `name` 是唯一识别名，推荐以 `astrbot_plugin_` 开头、全小写且不含空格。
- `version` 使用带 `v` 的插件版本格式。
- `astrbot_version` 使用 PEP 440 范围，不带 `v`；不满足时 AstrBot 会阻止加载并提示不兼容。
- `display_name`、`short_desc`、`support_platforms` 都是可选字段。
- 可选 Logo 使用根目录 `logo.png`，推荐 1:1、256x256。
- 插件市场压缩包不得超过 16 MB。

## 插件配置

AstrBot 会在插件根目录发现 `_conf_schema.json`，根据 schema 在 WebUI 生成配置界面，并把配置实体保存到 `data/config/{插件目录名}_config.json`。配置通过公共 `AstrBotConfig` 类型注入插件构造函数：

```python
from astrbot.api import AstrBotConfig
from astrbot.api.star import Context, Star


class ConfigPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
```

本项目使用的配置类型：

- `template_list`：从 AstrBot `4.10.4` 起支持，适合添加多组同结构条目；本项目最低版本 `4.16.0` 可直接使用。
- `bool`、`string`、`int`、`list`：分别承载启用开关、Q 群号、服务器 ID、端口和列表。
- `display_item`：在折叠条目中显示关键字符串字段；本项目分别显示 Q 群号或 Minecraft 服务器 ID。
- `default`：未配置时 `shared_group_sets=[]`、`rcon_server_configs=[]`，保持旧版逐会话隔离且不开放远程控制。

本项目为兼容既有配置继续使用根键 `shared_group_sets` 和模板键 `main_group`，但 WebUI 显示为“群额外功能配置”和“Q 群额外功能”。`child_group_ids` 默认空列表，不是必填项；玩家通报使用独立布尔开关及两个列表字段，跨字段约束由插件构造函数中的同步解析器校验。RCON 使用第二个顶层 `template_list`：`rcon_server_configs`，每项是一台服务器的原生表单卡，直接填写 `group_id`、`server_id`、`rcon_host`、`rcon_port`、`rcon_password` 和启用状态。同一 Q 群可以新增多张卡，从而保留不同服务器的独立地址、端口和密码，无需嵌套 `template_list` 或 JSON 编辑器。Dashboard schema 只负责字段形状和默认值，不能验证“通知群必须是当前 Q 群或其绑定子群”“RCON 配置不能归属绑定子群”或“服务器 ID 是否存在于某个平台 scope”。

AstrBot 4.26.7 的插件 schema 没有独立的密码或密钥字段类型，RCON 表单卡的 `rcon_password` 仍保存在普通文本中。因此直接填写的密码会明文写入插件配置 JSON；WebUI 提示优先使用 `env:环境变量名`，插件在执行命令时再解析进程环境。环境变量引用的语法错误会阻止加载，但引用存在而变量尚未设置不会阻止插件启动。

`AstrBotConfig.save_config_async()` 在该基线中会在线程中原子写入配置快照并返回该快照是否实际提交。本项目只用它持久化 `v2.9.x` 按群 RCON JSON 条目展开为单服务器表单卡的自动迁移结果：返回 `False` 表示更新版本的配置快照已经提交，不再用旧迁移覆盖；抛出异常时保留重试标记并在下一次启动继续尝试。

AstrBot `4.26.7` 的 Dashboard 在配置格式校验并保存后，会调用 `plugin_manager.reload(plugin_name)` 热重载插件。插件应在构造函数中完成同步配置校验，在 `initialize()` 中建立依赖数据库的运行状态；不要自行监听或重复写入 AstrBot 配置文件。

固定基线的 [`TemplateListEditor.vue`](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/dashboard/src/components/shared/TemplateListEditor.vue) 只有 `addEntry` 和 `removeEntry` 操作。配置档案页的复制按钮复制的是整套 AstrBot 配置档案，不是某个插件的模板条目；插件 schema 不能为 RCON 单卡声明复制按钮。

上游源码依据：

- [`AstrBotConfig` 公共导出](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/api/__init__.py)
- [插件 schema 加载与构造注入](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/core/star/star_manager.py)
- [Dashboard 保存后热重载](https://github.com/AstrBotDevs/AstrBot/blob/fed29848ca0b3912ab6a8200a10cd0f2cb080f85/astrbot/dashboard/services/config_service.py)

## 公共导入入口

本项目直接相关的稳定入口：

```python
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools
import astrbot.api.message_components as Comp
```

避免新增 `astrbot.core.*` 导入。公共模块本身会转发到 core 实现，但内部文件路径和实现细节更容易变化。

## 命令与过滤器

基础命令：

```python
@filter.command("status")
async def status(self, event: AstrMessageEvent):
    yield event.plain_result("ok")
```

带参命令通过函数签名声明参数，AstrBot 负责解析：

```python
@filter.command("add")
async def add(self, event: AstrMessageEvent, name: str, port: int = 25565):
    yield event.plain_result(f"{name}:{port}")
```

AstrBot 4.26.7 的核心命令解析器定义了可吞并剩余文本的 `GreedyStr`，但 `astrbot.api.event.filter` 没有公开导出该类型。`/mcrun` 需要保留空格、ASCII 双引号和 `\"`、`\\` 转义，若从 `astrbot.core.*` 导入内部类型会扩大版本耦合。因此本项目让处理器只接收 `event`，通过 `event.get_message_str()` 获取完整文本，并在独立纯函数中完成严格解析；权限仍由公共 `@filter.permission_type(ADMIN)` 负责。

管理员权限：

```python
@filter.permission_type(filter.PermissionType.ADMIN)
@filter.command("admin_only")
async def admin_only(self, event: AstrMessageEvent):
    yield event.plain_result("ok")
```

多个过滤器使用 AND 逻辑。常用过滤器还包括：

- `filter.command(name, alias={...})`
- `filter.command_group(name)`
- `filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE)`
- `filter.platform_adapter_type(...)`
- `filter.permission_type(...)`
- `filter.regex(...)`

事件钩子不应与命令、事件类型、平台或权限过滤器混用。

## `AstrMessageEvent`

本项目常用接口：

| 接口 | 用途 |
| --- | --- |
| `event.message_str` / `get_message_str()` | 获取纯文本消息 |
| `event.get_messages()` | 获取消息组件列表 |
| `event.get_group_id()` | 获取群 ID；私聊返回空字符串 |
| `event.get_session_id()` | 获取平台会话 ID |
| `event.unified_msg_origin` | 获取可用于主动消息的统一会话标识 |
| `event.get_sender_id()` / `get_sender_name()` | 获取发送者信息 |
| `event.is_private_chat()` | 判断私聊 |
| `event.plain_result(text)` | 创建纯文本被动回复 |
| `event.image_result(url_or_path)` | 创建单图片回复 |
| `event.chain_result(chain)` | 创建富媒体消息链回复 |
| `event.stop_event()` | 停止事件继续传播 |

处理器可以多次 `yield`。主动发送则使用 `self.context.send_message(unified_msg_origin, message_chain)`；并非所有平台都支持主动消息。本项目从标准数据 scope `session:{platform_id}:GroupMessage:{Q群号}` 取出平台 ID，并为通知子群构造 `{platform_id}:GroupMessage:{子群号}`。旧纯群号 scope 缺少平台证据，必须等待一次真实群会话迁移后才能主动发送。

纯文本主动消息使用公共接口：

```python
await context.send_message(
    unified_msg_origin,
    MessageChain([Comp.Plain(text)]),
)
```

生产代码应为主动发送设置超时并隔离单目标异常，不能让平台发送失败回滚已经提交的业务数据或中断其他目标。

## 消息组件

公共入口：

```python
import astrbot.api.message_components as Comp
```

常见组件：`Plain`、`At`、`Image`、`Record`、`Video`、`File`。图片构造：

```python
Comp.Image.fromURL("https://example.com/image.png")
Comp.Image.fromFileSystem("/absolute/path/image.png")
Comp.Image.fromBase64(png_base64)
```

AstrBot 4.26.7 的 `Image.fromBase64()` 会自行添加 `base64://` 前缀，因此传入裸 Base64 字符串即可。本项目趋势图渲染器返回裸 Base64，行为匹配。该版本的 `aiocqhttp` 适配器会对 `Image` 统一调用 `convert_to_base64()`，即使组件最初来自本地路径或 URL，最终仍以内联 Base64 交给 OneBot；切换图片构造函数不能降低协议载荷，需在图片编码阶段控制体积。

## 插件数据目录

AstrBot 4.26.7 提供：

```python
from astrbot.api.star import StarTools

data_dir = StarTools.get_data_dir("astrbot_plugin_example")
```

返回路径为 `data/plugin_data/{plugin_name}`，并会创建目录。省略参数时会尝试从调用模块元数据推断插件名；显式传入更直观，但名称一旦用于线上数据，就不能直接改动。改名必须先设计迁移和回滚。

另有插件级简单 KV 接口，AstrBot >= 4.9.2 可用：

```python
await self.put_kv_data("key", value)
value = await self.get_kv_data("key", default)
await self.delete_kv_data("key")
```

大结构、图片和历史数据仍应放独立数据目录，而不是塞入简单 KV。

## 异步与网络

- 官方开发原则要求避免同步 `requests`，使用 `aiohttp`、`httpx` 等异步客户端。
- 客户端应配置连接和总超时，校验状态码，并限制响应体大小。
- 不要在事件循环中直接执行阻塞文件 I/O、DNS 外的重 CPU 渲染或无限并发查询。
- 后台循环要响应取消，并在 `terminate()` 中清理。
- 每个外部请求失败都应转成可观察日志和稳定的用户回复，不能让单个服务器拖垮整条命令。

## 本项目兼容性对照

| 当前用法 | 4.26.7 状态 | 后续动作 |
| --- | --- | --- |
| `Star`、`Context`、`StarTools` | 公共 API，存在 | 保留 |
| `_conf_schema.json`、`AstrBotConfig` | 公共插件配置机制与异步保存均存在 | 用于群额外功能、通报目标、单服务器 RCON 表单卡和旧按群 JSON 展开，WebUI 保存后依赖官方热重载 |
| 原始消息解析 `/mcrun` | `get_message_str()` 为公共事件接口；`GreedyStr` 未公共导出 | 处理器保持无参数签名，独立解析严格引号命令 |
| `@filter.command` | 公共 API，存在 | 保留并补命令测试 |
| `@filter.permission_type(ADMIN)` | 公共 API，存在 | 保留，确认每个命令的权限意图 |
| `event.get_group_id()` | 存在；私聊为空 | 改造存储键前先覆盖群聊与私聊测试 |
| `plain_result()`、`chain_result()` | 存在 | 保留 |
| `Comp.Image.fromBase64()` | 存在 | 保留裸 Base64 输入 |
| `StarTools.get_data_dir("astrbot_mcgetter")` | 存在 | 视为历史数据契约，改名必须迁移 |
| `@register(...)` | 仍可用但已废弃 | 已移除，插件元数据完全由 `metadata.yaml` 提供 |
| `astrbot.core.message.components` | 内部路径可用 | 改为 `astrbot.api.message_components` |
| 构造函数内 `create_task()` | Python 可运行 | 已移至 `initialize()` 并在 `terminate()` 取消 |

本项目当前在 `metadata.yaml` 声明 `astrbot_version: ">=4.16.0,<5.0.0"`，并以 `4.26.7` 做源码核对和命令契约测试；进入 AstrBot 5.x 前必须重新完成本文件末尾的升级检查表。

## 开发与调试

官方推荐把插件仓库克隆到 AstrBot 的 `data/plugins/` 下，通过 WebUI 的“重载插件”调试。插件代码加载、命令解析、权限和平台消息能力依赖 AstrBot 本体，单独运行本仓库无法完成完整集成测试。

推荐验证层次：

1. 本仓库单元测试：SQLite、旧 JSON 迁移、参数归一化、渲染和网络服务封装。
2. Python 编译和静态检查。
3. AstrBot 测试实例加载插件。
4. 群聊与私聊分别执行命令。
5. WebUI 热重载后确认只有一个后台采样任务。
6. 检查 SQLite 迁移、事务回滚与旧 JSON 只读保留。

## 升级检查表

升级 AstrBot 或修改接口前：

1. 获取 `AstrBotDevs/AstrBot` 当前版本、分支和完整提交号。
2. 比较 `astrbot/api/` 的公共导出。
3. 比较 `Star` 的 `initialize()`、`terminate()` 和 `StarTools.get_data_dir()`。
4. 比较命令注册、权限过滤和参数解析实现。
5. 比较 `AstrMessageEvent` 的会话、群 ID、结果构造和消息发送接口。
6. 比较 `Image.fromBase64()` 及消息组件公共入口。
7. 比较 `_conf_schema.json` 支持类型、密码字段能力、`AstrBotConfig` 注入和 Dashboard 配置热重载流程。
8. 阅读主仓库 `docs/zh/dev/star/` 的变更。
9. 更新本文件顶部的版本、提交号、链接与兼容性表。
10. 更新 `metadata.yaml` 的 `astrbot_version` 约束。
11. 在真实 AstrBot 实例做加载、配置保存、命令、图片、持久化和热重载验证。

建议用固定提交链接记录结论，避免普通 `master` 链接日后漂移。更新本快照应单独创建中文文档提交。
