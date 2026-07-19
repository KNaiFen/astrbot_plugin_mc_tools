# 项目结构与运行机制

## 当前基线

- 项目：`astrbot_plugin_mc_tools`
- 类型：AstrBot Minecraft Java 服务器插件
- 插件版本：`v2.6.0`
- SQLite schema：`5`
- AstrBot 接口资料：`4.26.7`，提交 `fed29848ca0b3912ab6a8200a10cd0f2cb080f85`
- 旧数据来源：JSON `2.3` 及更早格式，仅用于首次迁移

`v2.0.0` 将运行时存储从逐群 JSON 改为插件专属 SQLite，并将整点柱状图改为分钟采样的趋势曲线图；`v2.1.0` 完成会话隔离、事务加固、schema v3、地址策略、资源边界和 CI；`v2.2.0` 引入 schema v4 分钟原始层，并按 Grafana 的像素查询与线性时间序列策略重构图表；`v2.3.0` 用 schema v5 独立保存连续失败区间，并精简共线点标记；`v2.4.0` 按严格空值语义断开稀疏点，将失败显示为红色 `-1`，并增加多日跨日线；`v2.5.0` 为状态和趋势查询增加唯一名称片段匹配，并重整使用与运维文档；`v2.6.0` 通过 AstrBot 插件配置实现同平台主群/子群只读共享，并暂停子群旧 scope 的重复采样。

## 文件职责

| 路径 | 职责 |
| --- | --- |
| `_conf_schema.json` | AstrBot WebUI 主群/子群共享配置定义 |
| `main.py` | 9 个命令、插件生命周期、实时查询、去重采样和小时压缩调度 |
| `script/database.py` | SQLite schema、CRUD、状态、趋势与失败区间事务、分层压缩、旧 JSON 原子迁移 |
| `script/group_sharing.py` | 共享关系校验、同平台 scope 路由和子群旧 scope 识别 |
| `script/mcdata_args.py` | `/mcdata` 时间范围、单位、上限和单参数 ID 歧义解析 |
| `script/server_match.py` | `/mc`、`/mcdata` 的 ID、完整名称和唯一名称片段匹配及歧义提示 |
| `script/trend_chart.py` | 像素查询间隔、显示桶 MAX、严格缺桶断线、`-1` 故障轨道、跨日线与紧凑 PNG 渲染 |
| `script/get_server_info.py` | 轻量 `mcstatus` 查询、最终端点校验与按需 CSU 玩家列表 HTTP 请求 |
| `script/server_address.py` | 域名/IP/端口规范化及非公网地址阻断 |
| `resource/NotoSansCJKsc-Regular.subset.otf` | OFL-1.1 的 GB2312 常用中文趋势图字体子集 |
| `resource/NotoSansCJK-LICENSE.txt` | Noto CJK Sans 完整字体许可证 |
| `tests/` | 数据库、迁移、命令、采样生命周期、参数和图表测试 |

`v1.x` 的 `script/json_operate.py`、`script/get_img.py` 和默认图标已经删除；当前持久化入口只有 `McDatabase`，实时状态只输出文字。

## 命令契约

| 命令 | 参数 | 权限 | 行为 |
| --- | --- | --- | --- |
| `/mchelp` | 无 | 所有人 | 返回文字帮助 |
| `/mc` | 可选名称片段或 ID | 所有人 | 全服文字摘要；唯一匹配单服时附玩家名称 |
| `/mcadd` | 名称、地址、可选 `force` | 管理员 | 校验并添加服务器 |
| `/mcget` | 完整名称或 ID | 管理员 | 返回服务器地址 |
| `/mcdel` | 完整名称或 ID | 管理员 | 删除服务器并级联删除趋势 |
| `/mcup` | 完整名称或 ID、可选新名称、新地址 | 管理员 | 更新服务器配置 |
| `/mclist` | 无 | 所有人 | 列出服务器 ID、名称和地址 |
| `/mccleanup` | 无 | 管理员 | 删除十天未成功查询的服务器 |
| `/mcdata` | 可选名称片段或 ID、可选时间范围 | 所有人 | 返回固定窗口内的趋势曲线图 |

`/mc`、`/mcdata` 依次按 ID、原样完整名称、忽略英文大小写的完整名称和连续子串匹配；只有一个结果时执行，多结果列出候选并拒绝查询。管理员地址、删除和更新命令保持精确标识。`/mcdata` 默认 `24h`，支持无单位小时、`h`、`d` 和大小写单位，最大 `365d`；单个纯数字若匹配服务器 ID 则按单服处理，否则作为全服小时数。

共享子群的 `/mc`、`/mcdata`、`/mclist`、`/mcget` 使用同一平台实例内主群的数据 scope；后者仍保留管理员权限。`/mcadd`、`/mcdel`、`/mcup`、`/mccleanup` 在子群中于任何解析、联网或数据库操作前拒绝。子群无参数 `/mc` 不触发主群清理。

## 插件配置

根目录 `_conf_schema.json` 使用 AstrBot `template_list` 提供多组共享关系，每项包含 `enabled`、`main_group_id` 和 `child_group_ids`。`MyPlugin.__init__()` 接收官方注入的 `AstrBotConfig` 并构建只读内存映射；配置保存后由 AstrBot 热重载插件，因此不需要运行时轮询配置文件。

启用关系必须包含一个主群和至少一个子群。解析器会裁剪空白、去除同项重复子群，并拒绝重复主群、跨项重复子群以及任何同时作为主群和子群的群号。映射按群 ID 定义，但目标 scope 保留事件的 `platform_id`，所以相同关系会在每个平台适配器实例中独立生效。

配置是共享关系的唯一事实源。SQLite 不镜像关系表，schema 保持 `5`，避免 WebUI 配置与数据库关系漂移。

## 生命周期

### 初始化

1. `initialize()` 获取 `StarTools.get_data_dir("astrbot_mcgetter")`。
2. `McDatabase.open_or_migrate()` 在同一事件循环内串行打开数据库；数据库不存在时先迁移旧 JSON。
3. 清空会话迁移缓存和已暂停子群 scope 缓存，创建采样锁与容量为 8 的查询信号量。
4. 保存 `_sampling_loop()` 的任务句柄并启动。循环第一步立即识别共享子群旧 scope、关闭其开放故障并从采样目标中排除。

初始化或迁移失败会继续向上抛出，插件不会带着部分数据库运行；迁移取消会关闭并删除唯一临时库。插件生命周期锁保证并发 `initialize()` 只创建一条连接和一个采样任务。

### 卸载

1. `terminate()` 取消采样任务。
2. 等待任务结束，事务在业务体或提交阶段取消时都会显式回滚。
3. 获取数据库操作锁，等待在途读写完成后关闭 `aiosqlite` 连接并清空实例引用。

这个顺序避免热重载残留旧采样任务或在连接关闭后继续写入。

## SQLite 数据模型

正式数据库：

```text
data/plugin_data/astrbot_mcgetter/mcgetter.sqlite3
```

连接设置：

- `journal_mode=WAL`
- `synchronous=NORMAL`
- `foreign_keys=ON`
- `busy_timeout=5000`

schema v1/v2 会先补齐 v3 的唯一地址和全局压缩索引；低于 v4 的库随后在同一启动事务内重建 `trend_points`，把桶粒度加入主键并逐行复制旧点；低于 v5 的库创建 `trend_gaps` 和唯一开放区间索引。若历史库同一 scope 已有完全相同的 host，升级会指出冲突并停止，禁止擅自删除配置。schema、索引、数据复制和版本号要么全部提交，要么全部回滚。

### `meta`

键值元数据，包括 schema 版本、旧数据导入时间和最近压缩时间。

### `scopes`

以 `scope_id` 为主键，保存每个会话范围的 `next_id` 和 `last_cleanup`。运行时优先使用 `session:{event.unified_msg_origin}`，从而隔离不同平台实例上的同号群和不同私聊；服务器 ID 在 scope 内单调递增。

旧版纯群号 scope 在对应群首次访问时通过单事务复制服务器、趋势点和失败区间，删除旧 scope，并在 `meta` 记录迁移目标。若目标 scope 已存在则不自动合并，以免覆盖同名或同 ID 数据。旧版空字符串私聊 scope 无法可靠恢复到具体用户，会原样保留且不再作为运行时 scope 使用。

共享子群访问时先完成自身旧纯群号到统一会话 scope 的既有迁移，再把查询路由到同平台主群 scope；主群旧纯群号也会按需迁移。子群自身的服务器和历史不复制到主群，解除共享后仍可恢复使用。

### `servers`

复合主键为 `(scope_id, server_id)`，保存名称、地址、创建时间、最后成功/失败时间和连续失败次数。名称在 scope 内唯一。

### `trend_points`

复合主键为 `(scope_id, server_id, bucket_start, bucket_minutes)`，保存：

- `bucket_minutes`：`1`、`10`、`30` 或 `60`。
- `max_online`：桶内最高在线人数。
- `sample_count`：合并到该桶的采样数量。

外键 `(scope_id, server_id)` 指向 `servers` 并启用 `ON DELETE CASCADE`。主键支持同一开始时间的旧粗粒度点与新分钟点共存；`idx_trend_rollup(bucket_minutes, bucket_start, scope_id, server_id)` 支持压缩任务按粒度和截止时间扫描；对外返回桶中点时间。

### `trend_gaps`

复合主键为 `(scope_id, server_id, gap_start)`，每次连续失败保存一行：

- `gap_start`：首次失败时间，区间左闭。
- `gap_end`：下一次成功查询时间，区间右开；仍在失败时为 `NULL`。
- `last_failure_time`：最近一次有序失败时间，用于拒绝迟到事件错误关闭或重开区间。
- `failure_count`：该连续区间内实际记录的失败次数。

部分唯一索引 `idx_trend_gaps_open(scope_id, server_id) WHERE gap_end IS NULL` 保证每台服务器最多一个开放区间。连续失败只更新现有行，成功查询原子关闭；区间不参加人数桶压缩并永久保留。服务器删除时由外键级联删除。

## 旧 JSON 迁移

迁移只在正式数据库不存在时触发：

1. 扫描数据目录中的主 `*.json`，忽略 `.tmp` 和 `.invalid-*`、`.empty-*`、`.corrupt-*` 备份。
2. 在工作线程中严格解析全部文件；版本高于 `2.3`、缺字段、重复 ID/名称、悬空趋势和非法趋势点都会携带字段路径立即失败。
3. 创建唯一命名的 `mcgetter.sqlite3.importing-{uuid}`，关闭 WAL，在单个事务内导入全部 scope。
4. 保持 `next_id`、`last_cleanup`、服务器状态和趋势历史。
5. 趋势点按迁移时年龄直接落到 1、10、30 或 60 分钟桶，同桶冲突取最高值。
6. 关闭临时库后通过原子硬链接发布，若其他初始化任务已率先发布则直接使用已有正式库，禁止覆盖运行中的数据库。

迁移成功后不移动、不删除、不更新旧 JSON。正式数据库一旦存在，后续启动直接打开数据库，不重复导入。

空 scope 的历史文件名为 `.json`；迁移器仍原样导入到空字符串 scope，避免丢失数据，但新私聊不会自动认领这批归属不明的数据。

## 采样与压缩

### 分钟采样

- 启动后立即执行，之后睡眠到下一整分钟。
- 每轮从 `servers` 读取全部目标，先过滤当前配置中的子群旧 scope，再建立 `host -> targets` 映射。
- 首次暂停子群 scope 时只关闭仍开放的 `trend_gaps`，不写人数、不删除服务器，也不改动已经结束的历史区间。
- 同地址跨 scope 只调用一次 `get_server_status()`。
- 查询共享容量为 8 的信号量，`asyncio.wait_for()` 包住信号量获取与实际查询，整个过程最多 10 秒。
- 分钟采样和全服 `/mc` 只解析核心在线人数；仅单服 `/mc` 请求玩家样本或 CSU 定制玩家接口。
- 采样使用容量 16 的 `asyncio.Queue` 和固定 8 个 worker，目标再多也只创建固定数量的消费协程。
- CSU 辅助接口使用 5 秒 HTTP 超时和 512 KiB 响应上限，失败时保留已经成功的 Minecraft 核心状态。
- `_sampling_lock` 已占用时跳过新一轮，禁止重叠。
- 一轮结果在单个事务内批量更新状态；成功时同时 UPSERT 当前 1 分钟桶并关闭开放失败区间，失败不写人数点而是打开或累计 `trend_gaps`。

手动 `/mc` 成功查询走相同的 `record_poll_results()` 事务；全服查询并行发起，但按原服务器 ID 顺序生成文字。

### 地址与配额

- `parse_server_address()` 规范化 IDNA 域名、IPv4、IPv6 和端口，端口范围为 `1..65535`。
- `mcstatus` 完成 SRV 查询后，`ensure_public_endpoint()` 在状态连接前校验最终目标；任一 A/AAAA 为非公网地址时拒绝查询。
- 每个 scope 最多新增 50 台服务器，配额检查位于写事务内；唯一 `(scope_id, host)` 索引同时阻止并发重复 host。
- 全服文字最多 50 台、玩家名称最多 50 个、全服趋势图最多 8 张；已有超额数据保留并可按 ID 单独查询。

### 小时压缩

采样循环按 Unix 小时标识调用幂等 `compact()`：

- 小于 24 小时：保留 1 分钟桶。
- 24 小时至 7 天：将 1 分钟桶聚合为 10 分钟桶。
- 7 天至 30 天：将遗留的 1 分钟和 10 分钟桶聚合为 30 分钟桶。
- 30 天以上：将所有遗留细粒度桶聚合为 60 分钟桶并永久保留。

聚合取 `MAX(max_online)`，采样数量取 `SUM(sample_count)`；源桶删除和目标桶写入在同一事务中完成。

schema v3 已经聚合掉的分钟值无法恢复。升级只原样保留现有 10/30/60 分钟点，新采样从 1 分钟开始；复合主键允许过渡期混合粒度，后续小时压缩会按年龄自然归并。

## 趋势查询与渲染

1. 参数解析得到固定秒数，命令只调用一次 `time.time()` 确定窗口首尾。
2. `1000x520` 图的有效绘图区约 890 像素，以此作为 `max data points`；计算“时间范围 / 点数上限”，再向上选择不小于 1 分钟的 Grafana 式 nice interval。
3. SQLite 只读取与窗口相交的存储桶，按 Unix 时间对齐的显示桶执行 `MAX(max_online)`，返回显示桶中点。24 小时通常为 2 分钟，7 天通常为 15 分钟，365 天通常为 12 小时。
4. 渲染器再次做幂等 MAX 聚合，防止直接调用时输入未经数据库降采样；21 个包含首尾的等距时间只作为 X 轴标签候选。
5. 查询同一窗口内的 `trend_gaps`，裁剪并合并重叠区间；区间内显示点被屏蔽，任何跨区间线段无条件断开。开放区间延伸到窗口末尾，即使没有人数点也可单独渲染。
6. 普通点按各自 `resolution_minutes` 还原桶覆盖范围；只有相邻覆盖范围相接或重叠时才线性连接，缺失完整显示桶视为 `null`。旧小时级稀疏点不再使用统计阈值兼容，会显示为孤立点。
7. 数据点平均间距足够时显示圆点，密集时只绘制曲线；连续共线段只保留端点和斜率转折点，孤立片段始终显示点，不补 0 或逐点数值。
8. 正常 Y 轴从 0 开始并使用友好整数刻度；存在失败区间时，在 0 下方增加固定高度的红色 `-1` 轨道。该值只用于渲染，不写入 `trend_points`，也不参与最高值和有效点统计。
9. X 轴使用 `Asia/Shanghai`，短范围显示月日与时分，长范围显示月日；标签按实际字体宽度贪心选择，首尾强制保留且避免重叠。跨度在 2 至 8 天时，窗口内部每个北京时间零点额外绘制细红色虚线。
10. Pillow 在 2 倍画布上绘制后使用 LANCZOS 下采样，再以最大覆盖算法量化为 64 色无抖动调色板 PNG，确保小面积红色语义标记不被合并成灰色；渲染通过 `asyncio.to_thread()` 移出事件循环。

上游依据和本地取舍见 [`grafana-trend-strategy.md`](grafana-trend-strategy.md)。

## 依赖

- Python `>=3.10`：代码使用 PEP 604 联合类型和内置泛型。
- AstrBot `>=4.16.0,<5.0.0`：`metadata.yaml` 的加载兼容范围；接口测试基线为 `4.26.7`。
- `aiosqlite >= 0.21.0,<1`：异步 SQLite。
- `mcstatus >= 14.0.0,<15`：Minecraft Java 状态与异步 SRV 查询。
- `aiohttp >= 3.9.0,<4`：CSU 定制玩家列表请求。
- `Pillow >= 9.1.0,<13`：趋势图渲染与 LANCZOS 下采样。
- `tzdata >= 2025.2`：Windows 和精简镜像中的 `Asia/Shanghai` IANA 时区数据。

## 验证

```bash
python3 -m compileall -q main.py script tests
python3 -m unittest discover -s tests -v
ruff check main.py script tests
```

当前测试覆盖：

- 建库、CRUD、级联删除、并发 UPSERT、取消回滚。
- 1/10/30/60 分钟最大值压缩、长期保留、混合粒度和幂等性。
- 三类旧 JSON、多 scope、ID 保持、只读、严格字段校验及损坏迁移失败。
- 并发首次迁移、取消清理、提交阶段取消回滚和关闭互斥。
- schema v3/v4/v5 升级、唯一地址、scope 配额、地址规范化、非公网 DNS 阻断、固定采样 worker 和输出上限。
- 连续失败区间的开放、关闭、乱序事件、29 分钟压缩保留、scope 迁移和级联删除。
- `/mc` 输出、手动趋势记录和十天清理调用边界。
- 启动/卸载、立即采样、分钟对齐、地址去重、并发、超时和防重叠。
- `/mcdata` 默认值、单位、大小写、ID 歧义、非法输入和 365 天边界。
- ID/完整名称优先、忽略大小写片段、唯一与多结果候选，以及歧义时无查询副作用。
- 像素点数上限、nice interval、显示桶最大值、桶覆盖连续性、旧小时稀疏点隔离和点标记密度。
- 显式失败区间屏蔽、红色 `-1` 轨道、仅故障区间渲染，以及共线端点和转折点选择。
- 21 个轴标签候选、北京时间、2 至 8 天跨日线、标签间距、重复日期过滤、PNG 解码和 Base64 载荷上限。
- AstrBot 4.26.7 冻结命令参数规则、必填缺参、`/mcdata 14` 默认值转换和布尔参数。
- GitHub Actions 在 Python 3.10/3.12 执行依赖、测试、Ruff、编译和 16 MB 包体积门禁。

## 剩余风险

1. 仓库没有内置 AstrBot 实例，真实插件加载、权限、消息链和热重载尚未自动化冒烟。
2. 旧版空私聊 scope 的数据归属不可恢复，需要由维护者结合部署记录手动确认后再迁移。
3. schema v5 无法重建旧版本已经压缩掉的分钟级历史或短时失败区间，只能从升级后的新查询开始记录。
4. 内置字体是 GB2312 常用中文子集，生僻汉字可能回退为空白字形；更新字形范围时需要重新核对市场包体积。
5. NapCat 的 `retcode=1200` 是协议端发送超时，也可能由 QQ 网络、账号状态或 NapCat 版本触发；紧凑 PNG 只能降低图片上传耗时，不能替代协议端排障。
