# astrbot_mcgetter_enhanced

[![CI](https://github.com/xiaoxi68/astrbot_mcgetter_enhanced/actions/workflows/ci.yml/badge.svg)](https://github.com/xiaoxi68/astrbot_mcgetter_enhanced/actions/workflows/ci.yml)

适用于 AstrBot 的 Minecraft Java 服务器状态与在线人数趋势插件。`/mc` 使用文字快速返回实时状态，`/mcdata` 使用按图宽聚合的时间序列曲线展示历史趋势。

当前版本：`v2.2.0`，完整版本记录见 [CHANGELOG.md](CHANGELOG.md)。

运行环境：Python `>=3.10`，AstrBot `>=4.16.0,<5.0.0`。项目接口快照和测试基线为 AstrBot `4.26.7`。

## 功能

- 一个群组可管理多台服务器，服务器 ID 单调递增且删除后不复用。
- `/mc` 无参数时一行显示一台服务器的名称与在线人数。
- `/mc <名称或ID>` 查询单服，并在服务器提供样本时显示在线玩家名称。
- 后台每分钟自动采样，同一地址跨群只请求一次。
- 趋势按 1、10、30、60 分钟分层保存，30 天以上的小时数据永久保留。
- `/mcdata` 支持小时和天，最长可查询 365 天。
- 服务器 10 天没有任何成功查询记录时，可自动或手动清理。

## 安装

1. 在 AstrBot 插件市场安装，或将本仓库放入 AstrBot 插件目录。
2. 安装 `requirements.txt` 中的依赖；其中 `tzdata` 用于没有系统时区库的 Windows 和精简镜像。
3. 重启 AstrBot 或重新加载插件。
4. 使用 `/mchelp` 检查插件是否加载成功。

插件运行数据位于：

```text
data/plugin_data/astrbot_mcgetter/
```

## 命令

| 命令 | 参数 | 权限 | 说明 |
| --- | --- | --- | --- |
| `/mchelp` | 无 | 所有人 | 查看帮助 |
| `/mc` | 可选服务器名称或 ID | 所有人 | 查询全部服务器，或查询单服并显示玩家名称 |
| `/mcadd` | 名称 地址 `[force]` | 管理员 | 添加公网服务器；`True` 可跳过连通性预检 |
| `/mcget` | 名称或 ID | 管理员 | 查看服务器地址 |
| `/mcdel` | 名称或 ID | 管理员 | 删除服务器及其趋势数据 |
| `/mcup` | 名称或 ID `[新名称]` `[新地址]` | 管理员 | 更新服务器 |
| `/mclist` | 无 | 所有人 | 列出服务器 ID、名称和地址 |
| `/mccleanup` | 无 | 管理员 | 删除 10 天未成功查询的服务器 |
| `/mcdata` | `[名称或ID]` `[时间范围]` | 所有人 | 生成全部或单服趋势曲线图 |

### 实时状态

```text
/mc

[1]一号服: 12 人在线
[2]二号服: 无法连接
```

```text
/mc 9

[9]九号服: 2 人在线
在线玩家：Alice、Bob
```

全服状态会在全局并发上限内并行查询，并按服务器 ID 顺序输出；查询完成后执行十天失联清理。指定单服时才请求玩家名称，且不会清理其他服务器。

### 趋势查询

时间范围为正整数加可选单位：

- 不写单位或使用 `h`：小时。
- 使用 `d`：天。
- 单位不区分大小写。
- 默认 `24h`，最大 `365d`。

```text
/mcdata             # 全部服务器，最近 24 小时
/mcdata 7d          # 全部服务器，最近 7 天
/mcdata 9            # ID 9，最近 24 小时
/mcdata 9 168        # ID 9，最近 168 小时
/mcdata 9 7h         # ID 9，最近 7 小时
/mcdata 9 7d         # ID 9，最近 7 天
/mcdata 生存服 30d  # 按名称查询最近 30 天
```

单个纯数字若能匹配服务器 ID，会优先作为服务器；否则作为全服小时数。历史图不要求服务器当前在线。指定时段没有数据时返回文字提示；全服模式逐张发送有数据服务器的图片，避免多张 Base64 图片组成的消息过大而被平台静默丢弃。

趋势图保持 `1000x520` PNG 输出，并在高分辨率绘制、下采样后转换为紧凑调色板图片，减少 OneBot/NapCat 上传内联 Base64 图片时的超时概率。`retcode=1200` 也可能来自 NapCat、QQ 网络或账号状态；若压缩后仍持续出现，应同时升级或重启 NapCat 并检查账号连接状态。

## 数据存储

`v2.0.0` 使用插件专属 SQLite：

```text
data/plugin_data/astrbot_mcgetter/mcgetter.sqlite3
```

数据库启用 WAL、`synchronous=NORMAL`、外键和查询索引。schema v4 使用唯一 `(scope_id, host)` 防止同一会话重复地址；趋势主键为 `(scope_id, server_id, bucket_start, bucket_minutes)`，允许升级期间旧粗粒度桶与新分钟桶共存，并使用 `(bucket_minutes, bucket_start, scope_id, server_id)` 加速分层压缩。服务器配置、状态字段和趋势点统一存储在 `scopes`、`servers`、`trend_points`、`meta` 四张表中；删除服务器时，其趋势数据由外键级联删除。

所有时间在数据库内使用 Unix 秒；用户可见时间按 `Asia/Shanghai` 显示。

scope 使用 AstrBot 的统一会话来源标识，群聊和私聊均按平台实例与会话隔离。旧版纯群号 scope 会在该群首次执行数据命令时原子迁移；旧版所有私聊共用的空 scope 因无法判断数据归属而只读保留，不会自动分配给任意私聊用户。

### 旧 JSON 自动迁移

只有正式数据库不存在时才会执行一次迁移：

1. 读取并严格校验数据目录内所有主 JSON，支持 JSON `2.0` 至 `2.3`、旧顶层服务器格式和旧单服 `trend` 格式。
2. 每个服务器和趋势点都必须结构完整；坏字段会携带具体路径终止整次迁移，不会静默跳过。
3. 在唯一命名的临时 SQLite 中用单个事务导入，并以不覆盖现有文件的方式原子发布正式数据库。
4. 旧 JSON 原地只读保留，不移动、不删除、不再更新。

如果任一主 JSON 无法解析、版本高于 `2.3` 或字段无效，迁移会整体终止且不会生成正式数据库；迁移任务被取消时也会清理临时库。修复文件后，下次启动会重新尝试。建议升级前照常备份数据目录，但不需要重新添加服务器。

## 采样与保留

- 插件初始化后立即采样，之后按整分钟对齐。
- 同地址跨群去重，最大并发为 8；10 秒超时覆盖信号量排队和实际查询全过程。
- 采样使用容量 16 的队列和固定 8 个 worker，不会按服务器数量无限创建协程。
- 分钟采样只读取在线人数，不读取图标、版本或玩家名单；特定服务器的外部玩家接口失败不会覆盖已成功的核心状态。
- 成功结果写入当前 1 分钟桶，同一分钟内只保留在线人数最高值并累计采样次数。
- 失败采样只更新失败状态，不写入 0，因此趋势图会显示真实缺口。
- 最近 24 小时保留 1 分钟粒度。
- 24 小时至 7 天压缩为 10 分钟粒度，取区间最高值。
- 7 天至 30 天压缩为 30 分钟粒度，取区间最高值。
- 30 天以上压缩为 60 分钟粒度，取区间最高值并永久保留。
- 压缩每小时执行一次，事务幂等。

手动 `/mc` 查询成功时也会写入当前 1 分钟桶。schema v3 升级到 v4 时，已有 10/30/60 分钟桶原样保留；已经聚合掉的分钟值无法恢复，新旧粒度会在后续压缩中自然归并。

## 地址与资源边界

- 地址支持域名、IPv4、IPv6 和可选的 `1..65535` 端口，并在保存前规范化。
- Minecraft SRV 解析完成后、连接前校验最终 A/AAAA；私网、环回、链路本地、保留地址和组播目标一律拒绝。
- 每个会话最多保存 50 台服务器；已有超额数据不会自动删除，但不能继续新增。
- `/mc` 和 `/mclist` 单次最多显示 50 台，玩家名单最多显示 50 个名称；全服 `/mcdata` 单次最多返回 8 张图，均会在截断时给出文字提示。

## 趋势图规则

- 请求窗口固定为 `[当前时间-范围, 当前时间]`。
- 参考 Grafana，以有效绘图区像素宽度作为 `max data points`，按“时间范围 / 点数上限”选择不小于 1 分钟的 nice interval；24 小时图通常为 2 分钟，7 天图通常为 15 分钟。
- SQLite 直接按显示间隔分桶并取 `MAX`；21 个等距时间仅作为 X 轴标签候选，不再决定数据点数量。
- 连线采用 Grafana Time series 默认的线性插值；长缺口按显示间隔、观测间隔 75 分位数和源桶粒度计算阈值后断开，不补 0，旧小时级稀疏数据仍可连续。
- 点标记按绘图区密度自动显示或隐藏，不在每个点旁绘制数值，避免分钟级数据挤满画面。
- X 轴使用北京时间，并按实际文字宽度筛选标签，保留首尾、去除重复日期且避免重叠。
- 图片在高分辨率画布上渲染后下采样，以改善曲线和点的抗锯齿效果。

## 开发与验证

本地开发资料：

- [项目结构与运行机制](docs/project-overview.md)
- [AstrBot 插件开发接口快照](docs/astrbot-plugin-development.md)
- [Grafana 时间序列策略参考](docs/grafana-trend-strategy.md)

最小验证：

```bash
python3 -m compileall -q main.py script tests
python3 -m unittest discover -s tests -v
ruff check main.py script tests
```

仓库要求每个可独立验证的改动使用中文描述创建 Git 提交，详见 [AGENTS.md](AGENTS.md)。

## 已知边界

- 旧版空私聊 scope 无法自动判断数据归属；原数据保留，需结合部署记录手动迁移。
- schema v4 只能保留既有粗粒度历史，无法重建升级前已被聚合掉的分钟值。
- 仓库没有内置 AstrBot 运行实例，插件加载、权限、平台消息和热重载仍需在真实 AstrBot 环境做冒烟测试。

## 许可证

本项目使用 [AGPL-3.0](LICENSE) 许可证。

趋势图内置的 Noto Sans CJK SC 字体子集使用 SIL Open Font License 1.1，来源、子集范围和完整字体许可证见 [`resource/README.md`](resource/README.md) 与 [`resource/NotoSansCJK-LICENSE.txt`](resource/NotoSansCJK-LICENSE.txt)。

## 支持

- [AstrBot 文档](https://astrbot.app)
- [GitHub Issues](https://github.com/xiaoxi68/astrbot_mcgetter_enhanced/issues)
