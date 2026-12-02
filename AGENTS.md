# AGENTS.md

## 适用范围

- 本文件适用于整个仓库；只有子目录确实需要不同规则时，才新增更近层级的 `AGENTS.md`。
- 所有面向用户的说明使用中文。
- 默认由主 Agent 直接完成任务。只有用户在当前任务中明确要求多 Agent、子 Agent 或独立评审时，才使用协作能力。

## 开始任务

1. 先读取本文件，以及 `.agents/context.md`、`.agents/decisions.md`、`.agents/open-items.md`。
2. 涉及 AstrBot 接口时，再读取 `docs/astrbot-plugin-development.md`；涉及业务行为时读取 `docs/project-overview.md`；涉及趋势查询或图表时读取 `docs/grafana-trend-strategy.md`；涉及 RCON 时读取 `docs/minecraft-rcon-development.md`。
3. 执行 `git status --short --branch`，确认现有改动并保留所有非本任务改动。
4. 先定位最小改动面，再编辑；不要顺手重构无关代码。

## 项目约束

- 这是 AstrBot 的 Minecraft Java 服务器状态查询与 RCON 远程控制插件，当前插件版本为 `v2.10.0`，SQLite schema 版本为 `6`。
- `main.py` 中的命令名称、参数语义和权限是用户可见契约；未获明确授权时保持兼容。
- `/mc`、`/mcdata` 可按唯一名称片段查询；ID 和完整名称优先，多结果必须拒绝执行。`/mcget`、`/mcdel`、`/mcup` 保持精确名称或 ID 语义。
- `_conf_schema.json` 的群额外功能、子群关系、通报目标和 RCON 条目以 AstrBot 配置为唯一事实源，不得镜像到 SQLite；同一配置只在同一平台适配器实例内生效。
- 共享子群的状态、列表、地址和趋势查询使用主群 scope；增删改、清理及无参数 `/mc` 的自动清理必须保持只读。子群旧 scope 保留并暂停采样，解除共享后恢复。
- 玩家进出通报只复用后台分钟采样：基线缺失或人数变化时才查询玩家详情，数据库提交后再推进内存基线和主动发送；不得把玩家名单持久化或让发送失败中断趋势采样。
- `/mcrun` 仅限 AstrBot 管理员在群聊按唯一名称片段、完整名称或 ID 使用，Minecraft 命令必须完整包在 ASCII 双引号中；绑定子群固定使用同平台主群的数据 scope 和 RCON 条目，私聊不得执行。
- `/mcrunlist` 仅限 AstrBot 管理员在群聊使用，列出当前群或同平台主群已启用的 RCON 服务器、主机和端口；不得解析或显示密码、环境变量名，私聊不得执行。
- `RconExecutor` 必须保持与 AstrBot 和数据库解耦：每条命令一次连接、同目标串行、全局并发 4、总超时 10 秒且绝不自动重试。发送后异常必须保留“可能已执行”的不确定状态。
- RCON 密码只允许来自 AstrBot 配置中的明文或 `env:NAME`，不得写入 SQLite 或日志；仓库不得提交真实密码，测试只能使用明显的固定假值。日志不得包含完整命令参数和完整响应。
- 持久数据位于 `StarTools.get_data_dir("astrbot_mcgetter") / "mcgetter.sqlite3"`。这个目录名与 `metadata.yaml` 的插件名不同，修改时必须提供数据迁移，禁止直接改名导致旧数据不可见。
- 旧 JSON `2.3` 及更早格式只作为首次 SQLite 迁移来源；数据库存在后不得再写旧 JSON，迁移必须保持原子性、幂等性和旧文件只读。
- 趋势数据使用 1/5/15/60 分钟整除多统计分层（`max_online`、`min_online`、`sum_online`、`active_minutes`、`weight_minutes`、`stats_complete`），边界为 48 小时、7 天和 30 天，并兼容历史 10/30 分钟旧桶自然归并至 60 分钟层；修改压缩边界、桶主键或时间语义时必须提供迁移与回归测试。
- 连续查询失败保存在 `trend_gaps`，失败不写人数 `0` 或 `-1`，趋势图通过底部健康状态条和淡红背景带呈现不可达区间；修改区间开闭、乱序事件或渲染语义时必须覆盖持久化和图表测试。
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

- Python 改动至少执行：`python -m compileall -q main.py script tests`（推荐在虚拟环境中执行；部分 macOS/Linux 全局环境使用 `python3`）。
- 提交前执行 `ruff check main.py script tests`，不得新增默认规则错误。
- 存储逻辑改动需要覆盖临时目录中的读写、迁移、损坏恢复和并发场景。
- 图片逻辑改动需要实际生成 PNG，并校验可解码、尺寸合理及关键文字不越界。
- 命令或 AstrBot 接口改动应优先增加单元测试；能访问 AstrBot 运行环境时，再做插件加载、命令回复与热重载验证。
- RCON 改动至少使用本地异步假服务覆盖认证、分片、超时、断连、连接关闭和不重试；真实环境按 `list`、`say`、`tellraw`、`stop` 顺序冒烟。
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
