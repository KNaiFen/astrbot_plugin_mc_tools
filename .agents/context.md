# Context

## 目标

- 长期维护并逐步重构 AstrBot Minecraft 服务器查询插件。
- 后续允许较大改动，但每个可验证增量都必须保留中文 Git 提交记录。
- 把项目事实、上游接口依据和未完成工作保存在仓库内，而不是依赖聊天上下文。

## 当前状态

- 初始化日期：2026-07-19。
- Git 仓库已初始化，默认分支为 `main`。
- 接手时插件版本为 `v1.5.0`，JSON 数据版本为 `2.3`。
- 原始业务代码已作为独立基线提交保存；初始化阶段未修改运行逻辑。
- 根目录规则、持久记忆和本地开发文档已经建立。
- 已建立 `/mc` 命令的标准库单元测试；JSON、渲染和 AstrBot 集成测试仍待补充。
- AstrBot 本地接口资料固定到 `4.26.7`、提交 `fed29848ca0b3912ab6a8200a10cd0f2cb080f85`。
- 当前环境没有配置 Git 用户身份；初始化提交使用单次命令身份 `Codex <codex@localhost>`，未修改用户或全局 Git 配置。

## 架构摘要

- `main.py`：9 个命令、文字状态与柱状图回复、群组数据路径、每小时后台采样。
- `script/get_server_info.py`：`mcstatus` 查询与 CSU 特例 HTTP 玩家列表。
- `script/get_img.py`：服务器状态图渲染。
- `script/bar_chart.py`：最近 1 至 168 小时柱状图渲染。
- `script/json_operate.py`：JSON v2.3 的初始化、迁移、CRUD、趋势、损坏恢复和自动清理。
- `resource/`：默认图标和约 21 MiB 的微软雅黑字体。

## 数据契约

- 当前数据目录：`data/plugin_data/astrbot_mcgetter/`。
- 每个群组使用 `{group_id}.json`；私聊的 `group_id` 为空，需要后续确认隔离策略。
- 服务器 ID 单调递增且不复用。
- 趋势按小时存储，每服最多 168 点。
- 数据目录名、JSON 键、命令名称和参数语义在迁移方案完成前都视为兼容性契约。

## 约束

- 所有用户沟通使用中文。
- 默认由主 Agent 直接执行；只有用户在当前任务明确要求时才使用协作代理。
- 优先使用 `astrbot.api.*` 公共入口。
- 后台任务必须有明确生命周期。
- 变更 JSON 必须提供迁移与测试。
- 每个完成任务都要验证并用中文描述提交。
- 不覆盖或回退非当前任务改动。

## 有用路径

- 工作规则：`AGENTS.md`
- 项目说明：`docs/project-overview.md`
- AstrBot 接口：`docs/astrbot-plugin-development.md`
- 长期决定：`.agents/decisions.md`
- 下一步：`.agents/open-items.md`

## 当前验证能力

- 可运行 Python 语法编译：`python3 -m compileall -q main.py script`。
- 可运行命令单元测试：`python3 -m unittest discover -s tests -v`。
- 当前没有随仓库提供 AstrBot 运行实例。
- AstrBot 加载、权限、平台消息和热重载需要外部 AstrBot 测试环境。
