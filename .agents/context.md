# Context

## 目标

- 长期维护并逐步重构 AstrBot Minecraft 服务器查询插件。
- 每个可独立验证的增量都保留中文 Git 提交记录。
- 项目事实、上游接口依据和未完成工作保存在仓库内，不依赖聊天上下文。

## 当前状态

- 当前插件版本：`v2.12.0`。
- SQLite schema：`7`。
- 正式 Git 仓库：`https://github.com/KNaiFen/astrbot_plugin_mc_tools`（已同步写入 `metadata.yaml` 的 `repo` 字段）；采用双分支策略：`dev` 保存完整开发历史、文档、测试、CI 与 `.agents/` 记忆，`main` 为纯净发布分支，仅保留插件运行代码、资源、许可证与用户文档（不含 `docs/`、`AGENTS.md`、`.agents/`、`tests/` 等开发资料）。
- 数据目录：`data/plugin_data/astrbot_mcgetter/`。
- 正式数据库：`mcgetter.sqlite3`。
- AstrBot 接口资料固定到 `4.26.7`、提交 `fed29848ca0b3912ab6a8200a10cd0f2cb080f85`。
- 运行范围：Python `>=3.10`，AstrBot `>=4.16.0,<5.0.0`；`mctools >=1.4.1,<2` 提供异步 RCON，`tzdata` 保证精简环境可加载北京时间。
- Git 提交身份以当前电脑配置为准；未配置时按 `AGENTS.md` 使用单次身份，不依赖旧电脑的配置。
- 跨电脑迁移步骤见 README；源码 ZIP 不含 Git 历史、虚拟环境、构建产物或 AstrBot 外置数据与配置。项目内没有 GKD、项目级 Skills 或本机绝对路径依赖。
- `.gitattributes` 统一约定文本文件使用 LF 换行符，避免 Windows 下检出或 `git archive` 产物变成 CRLF。

## 架构摘要

- `main.py`：13 个命令、统一会话 scope、SQLite 生命周期、实时查询、分钟采样、玩家进出通报、RCON 路由和小时压缩调度。
- `script/database.py`：五表 schema v7（`servers.deleted_time` 软删除归档 + 仅在用部分唯一索引 + 真删除 `purge_server`）、scope 配额、唯一地址、CRUD、趋势多统计与失败区间事务、北京时间对齐显示桶聚合、单 SQL 分层压缩和旧 JSON 原子迁移。
- `script/group_sharing.py`：解析 AstrBot 群额外功能配置，校验子群与通报目标，并将 scope 和主动消息路由限制在同一平台实例。
- `script/player_notifications.py`：维护内存玩家基线，计算实名/匿名进出事件并生成最多 100 行的合并消息。
- `script/mcdata_args.py`：`/mcdata` 参数兼容、单位与 3650 天边界。
- `script/mcrun_args.py`：`/mcrun` 原始消息、严格 ASCII 双引号、转义和 1446 字节边界解析。
- `script/rcon_config.py`：解析每服务器一项的 RCON 表单卡，为每个服务器 ID 保存独立主机、端口和密码，并迁移旧按群 JSON。
- `script/rcon_executor.py`：一次性异步 RCON 连接、分片响应、同目标串行、全局并发与结构化不确定结果。
- `script/server_match.py`：ID、完整名称、忽略大小写的唯一名称片段匹配和候选提示。
- `script/trend_chart.py`：全幅无外框深海石墨暗色画布（默认 `1500x780` 高清输出）、左上角主题色竖条串联 `[ID]` 强调主副标题、右上角三行无框纯文字指标（动态单位 `分钟/小时/天`）、自然时间刻度（含多年 `YYYY年`）、Y 轴软地板、全跨度统一平底圆顶柱（目标 `48~90` 根、严格 24 小时整除/倍数连续分桶）、密疏混合图局部稀疏/长草段动态标注与右下角 `每格 X` 角标（不写出跨日/周带文字）、`>48h` 长草服精准脉冲柱、底部状态条故障呈现、四级中性交替背景带（`2~8d` 跨日 / `8d~8w` 跨周 / `8w~1y` 跨月 / `>1y` 跨年）和 `FASTOCTREE` 紧凑 128 色 PNG。
- `script/get_server_info.py`：轻量 `mcstatus` 与单服查询时按需获取的 CSU 玩家列表。
- `script/server_address.py`：服务器地址规范化、端口校验和最终非公网端点阻断。
- `resource/NotoSansCJKsc-Regular.subset.otf`：OFL-1.1 的约 3.2 MiB 常用中文字体子集；许可证和来源见 `resource/README.md`。

## 数据契约

- `StarTools.get_data_dir("astrbot_mcgetter")` 是历史目录契约，不得直接改名。
- 当前持久化只使用 SQLite；数据库存在后不得更新旧 JSON。
- 首次迁移严格支持 JSON `2.0` 至 `2.3`、旧顶层服务器和旧单服 `trend`；坏字段整体失败，旧文件原地只读保留。
- 服务器 ID 在 scope 内单调递增且不复用。
- 趋势当前 48 小时为 1 分钟、48 小时至 7 天为 5 分钟、7 天至 30 天为 15 分钟、30 天以上为永久 60 分钟多统计桶（保存 `max_online`、`min_online`、`sum_online`、`active_minutes`、`weight_minutes`、`sample_count` 和 `stats_complete`）。
- schema v6 仍以 `(scope_id, server_id, bucket_start, bucket_minutes)` 为趋势主键，保留 `10/30` 分钟合法约束以兼容旧库历史点；1 分钟桶采用分钟槽位时间加权以防重复 `/mc` 污染均值，历史旧粗桶标记 `stats_complete=0` 且在 30 天外自然归并进 60 分钟层。
- 连续查询失败使用 `trend_gaps` 半开区间永久保留；失败不写人数 0 或 -1，下一次成功关闭区间，迟到事件不能重开已结束缺口。趋势图通过底部健康状态条和淡红背景带展示故障，不污染人数 Y 轴。
- 所有存储时间为 Unix 秒，显示为 `Asia/Shanghai`。
- `servers` 通过 `deleted_time` 支持软删除归档，并在用名称和地址使用 `WHERE deleted_time IS NULL` 的部分唯一索引：`/mcdel` 与 10 天清理只写入 `deleted_time` 并关闭开放 `trend_gaps`，不删除历史数据、不占在用配额、不参与采样，且允许原名称/地址以递增的新 ID 重新添加；只有 `/mcpurge` 执行物理删除并通过外键级联清除全部趋势点和失败区间（ID 同样不回收）。
- 默认运行时 scope 为 `session:{event.unified_msg_origin}`；共享子群使用同平台实例的主群 scope。旧纯群号 scope 首次访问时原子迁移，归属不明的旧空私聊 scope 不自动认领。
- 共享关系以 AstrBot 插件配置为唯一事实源，不写入 SQLite；子群原有数据不迁移、不合并、不删除。
- 绑定子群允许为空；同一子群最多绑定一个 Q 群。通知群可以是当前 Q 群或其绑定子群，通报服务器 ID 为去重正整数，不存在的 ID 按实际 scope 跳过并每次加载警告一次。
- 玩家通知基线按 `(主群 scope, server_id)` 只存内存；前后名单都完整时按集合差实名通报，否则按人数净变化匿名通报。插件重启、地址变化或故障恢复后的首次详情只建立基线。
- RCON 配置和密码只存在 AstrBot 插件配置或进程环境，不写 SQLite；`rcon_server_configs` 每张表单卡按 `(拥有群, 服务器 ID)` 唯一，每台服务器连接参数独立，绑定子群不能成为配置所有者。

## 命令契约

- `/mc` 无参数返回一条多行文字摘要，状态行固定为 `[ID]名称: 状态`；指定唯一名称片段、完整名称或 ID 时才显示玩家名称。
- `/mc`、`/mcdata` 按 ID、原样完整名称、忽略大小写完整名称、连续子串依次匹配在用服务器；多结果拒绝执行并列出候选。管理员地址和写操作保持精确标识。
- `/mcids` 列出当前会话（或主群）全部服务器 ID 与状态（含已删除归档与删除时间，输出上限 3000 字符），所有人与绑定子群可用。
- `/mcdata` 默认 `24h`，无单位或 `h` 表示小时，`d` 表示天，最大 `3650d`。全服模式只包含在用服务器；指定已删除归档服务器的数字 ID 时仍可查询，且查询窗口截至其 `deleted_time` 倒查（图表副标题标注“截至删除”）。
- `/mcdata` 单个纯数字匹配服务器 ID（含已删除归档）时优先视为服务器，否则视为全服小时数。
- 历史图不依赖服务器当前可达性；人数点或失败区间任一存在即可渲染，全服模式跳过两者都没有的服务器。
- 趋势图标题固定为 `[ID]服务器名称`；`/mcdel` 软删除并保留历史（回复提示 `/mcdata <ID>` 与 `/mcpurge <ID>`）；`/mcpurge` 仅管理员在主群/独立群使用，按 ID 或精确名称彻底删除服务器及全部趋势/故障历史（多台重名已删除服务器时报错并列出候选 ID）。
- 共享子群的 `/mc`、`/mcdata`、`/mclist`、`/mcids`、`/mcget` 读取主群 scope；`/mcadd`、`/mcdel`、`/mcpurge`、`/mcup`、`/mccleanup` 在任何副作用前拒绝。
- `/mcrun <服务器名称片段或 ID> "<命令>"` 仅 AstrBot 管理员群聊可用，按 ID、完整名称、忽略大小写完整名称和唯一连续片段匹配服务器；允许任意 Minecraft 命令，绑定子群固定使用同平台主群 scope 和 RCON 条目，私聊拒绝。
- `/mcrun` 每次只尝试一次；成功响应标题固定为 `[ID]名称 命令执行结果：`，命令开始发送后断连或超时必须提示“结果不确定，命令可能已执行”；响应最多显示 3000 字符，不修改趋势、故障区间或通知基线。
- `/mcrunlist` 仅 AstrBot 管理员群聊可用，按当前群或同平台主群列出启用 RCON 条目的 ID、名称、主机和端口；不解析或显示密码、环境变量名，不建立 RCON 连接，私聊拒绝。

## 后台契约

- `initialize()` 打开或迁移数据库，并启动保存句柄的后台任务。
- 启动后立即采样，随后按整分钟对齐；共享子群旧 scope 暂停采样并关闭开放故障。同地址跨有效 scope 去重，容量 16 的队列由 8 个 worker 消费，排队与查询共用 10 秒超时。
- 采样第一阶段只查人数；启用通报的服务器在启动建基线或人数变化时按地址追加一次详情查询。详情人数作为最终采样值，数据库提交后才推进基线并向同平台绑定子群合并发送通知。
- 采样轮次由锁防重叠；失败不写 0，而是打开或累计紧凑失败区间。
- `terminate()` 先取消并等待任务，再关闭数据库连接。

## 约束

- 所有用户沟通使用中文。
- 默认由主 Agent 直接执行；只有用户当前明确要求时才使用协作代理。
- 优先使用 `astrbot.api.*` 公共入口。
- 网络和持久化保持异步；Pillow 渲染移到工作线程。
- RCON 保持每命令一次连接、同目标串行、全局并发 4、总超时 10 秒且不自动重试；日志不得记录密码、完整命令参数或完整响应。
- 每个完成任务都要验证并用中文描述提交。
- 不覆盖或回退非当前任务改动。
- `v1.x` 的 JSON/状态图模块已经删除；不得重新引入双持久化路径。

## 有用路径

- 工作规则：`AGENTS.md`
- 项目说明：`docs/project-overview.md`
- AstrBot 接口：`docs/astrbot-plugin-development.md`
- RCON 依据：`docs/minecraft-rcon-development.md`
- 长期决定：`.agents/decisions.md`
- 下一步：`.agents/open-items.md`

## 当前验证能力

- 编译：`python -m compileall -q main.py script tests`（推荐在虚拟环境中执行；部分 macOS/Linux 全局环境使用 `python3`）
- 单元测试：`python -m unittest discover -s tests -v`
- 静态检查：`ruff check main.py script tests`
- 覆盖数据库、迁移、共享/RCON 多服务器配置、旧按群 RCON JSON 展开、命令、采样生命周期、参数、假 RCON 服务和 PNG 渲染。
- CI 使用 Python 3.10/3.12，并检查依赖、Ruff、编译和 16 MiB 市场包上限。
- 真实 AstrBot 加载、权限、平台消息、热重载和 Minecraft RCON `list`、`say`、`tellraw`、`stop` 仍需外部测试环境。
