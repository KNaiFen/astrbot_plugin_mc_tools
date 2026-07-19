# AGENTS.md

## 适用范围

- 本文件适用于整个仓库；只有子目录确实需要不同规则时，才新增更近层级的 `AGENTS.md`。
- 所有面向用户的说明使用中文。
- 默认由主 Agent 直接完成任务。只有用户在当前任务中明确要求多 Agent、子 Agent 或独立评审时，才使用协作能力。

## 开始任务

1. 先读取本文件，以及 `.agents/context.md`、`.agents/decisions.md`、`.agents/open-items.md`。
2. 涉及 AstrBot 接口时，再读取 `docs/astrbot-plugin-development.md`；涉及业务行为时读取 `docs/project-overview.md`；涉及趋势查询或图表时读取 `docs/grafana-trend-strategy.md`。
3. 执行 `git status --short --branch`，确认现有改动并保留所有非本任务改动。
4. 先定位最小改动面，再编辑；不要顺手重构无关代码。

## 项目约束

- 这是 AstrBot 的 Minecraft Java 服务器状态查询插件，当前插件版本为 `v2.2.0`，SQLite schema 版本为 `4`。
- `main.py` 中的命令名称、参数语义和权限是用户可见契约；未获明确授权时保持兼容。
- 持久数据位于 `StarTools.get_data_dir("astrbot_mcgetter") / "mcgetter.sqlite3"`。这个目录名与 `metadata.yaml` 的插件名不同，修改时必须提供数据迁移，禁止直接改名导致旧数据不可见。
- 旧 JSON `2.3` 及更早格式只作为首次 SQLite 迁移来源；数据库存在后不得再写旧 JSON，迁移必须保持原子性、幂等性和旧文件只读。
- 趋势数据使用 1/10/30/60 分钟最大值分层，边界为 24 小时、7 天和 30 天；修改压缩边界、桶主键或时间语义时必须提供迁移与回归测试。
- 优先从 `astrbot.api.*` 导入公共接口，避免新增对 `astrbot.core.*` 内部模块的依赖。
- 网络和文件操作保持异步；不要在事件循环中加入阻塞请求或长时间 CPU 工作。
- 创建后台任务时必须保存句柄，并在 `terminate()` 中取消和等待任务结束，保证插件重载不会残留任务。
- 插件版本变更时同步检查 `metadata.yaml`、README 版本说明以及仍存在的代码内版本声明。
- 不提交密钥、运行时数据、缓存、虚拟环境或本地 IDE 配置。

## AstrBot 接口基线

- 本地接口资料固定到 AstrBot `4.26.7`、提交 `fed29848ca0b3912ab6a8200a10cd0f2cb080f85`，见 `docs/astrbot-plugin-development.md`。
- 上游源码是最终依据，其次是主仓库 `docs/`，最后才是插件模板。
- 类装饰器 `@register(...)` 在该基线中仍可用但已废弃；不要在新代码中扩散它。
- 修改接口适配时，必须重新核对上游当前版本，不要把本地快照当成永久不变的 API。

## 验证要求

- Python 改动至少执行：`python3 -m compileall -q main.py script tests`。
- 提交前执行 `ruff check main.py script tests`，不得新增默认规则错误。
- 存储逻辑改动需要覆盖临时目录中的读写、迁移、损坏恢复和并发场景。
- 图片逻辑改动需要实际生成 PNG，并校验可解码、尺寸合理及关键文字不越界。
- 命令或 AstrBot 接口改动应优先增加单元测试；能访问 AstrBot 运行环境时，再做插件加载、命令回复与热重载验证。
- 文档改动需检查链接、版本号、提交号和文件引用。
- 提交前检查暂存差异、调试残留和敏感信息；无法运行的验证必须明确记录。

## 持久记忆

- `.agents/context.md` 记录当前事实、架构和约束。
- `.agents/decisions.md` 只记录需要跨会话保留的决定及原因。
- `.agents/open-items.md` 记录未完成事项和唯一的下一步。
- 每个任务完成前更新受影响的记忆文件；不要把临时过程日志塞入长期记忆。

## Git 规则

- 每完成一个可独立验证的任务，就立即创建一个 Git 提交；不要把多个版本或无关主题堆进同一提交。
- 提交标题使用 `<type>: <中文描述>`，例如 `fix: 修复并发写入覆盖`、`docs: 更新 AstrBot 接口基线`。
- 提交前先检查状态，只暂存本任务文件，并运行最小必要验证。
- 若环境没有配置 Git 身份，不要擅自修改用户或全局配置；自动化提交可用单次命令身份 `Codex <codex@localhost>`，用户提供身份后优先使用用户身份。
- 版本发布改动必须单独提交，提交说明写明版本号和核心变化。
- 未经用户明确要求，不执行 `commit --amend`、rebase、强制推送、历史重写或破坏性清理。
- 任务结束时仓库应尽量保持干净；若必须留下未提交内容，在 `.agents/open-items.md` 写明原因和下一步。
