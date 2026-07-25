# Minecraft RCON 实现与协议依据

## 快照范围

- 整理日期：2026-07-21（Asia/Shanghai）
- 参考插件：`advent259141/astrbot_plugin_mc_manager`
- 参考插件提交：`4409915577267ffed0cbaa876258c733b570d99d`
- RCON 客户端：`mctools 1.4.1`
- `mctools` 提交：`2ed16cfbce1c24e1037dee142b5503e91b532472`
- AstrBot 接口基线：`4.26.7`，提交 `fed29848ca0b3912ab6a8200a10cd0f2cb080f85`

本文保存本项目实现 RCON 时核对的来源、协议边界和架构取舍。Minecraft Java 服务端没有发布一套完整、稳定的 Mojang RCON 客户端 SDK 文档；应把原版服务端实际生成和读取的 `server.properties` 视为配置行为依据，把 Minecraft Wiki 和 Valve Source RCON 页面视为社区协议资料，不应将后两者表述为 Mojang 官方 API。

## 资料来源

1. [Minecraft Java 服务端下载页](https://www.minecraft.net/download/server)：Mojang 提供的原版服务端分发入口。
2. [Minecraft Wiki：`server.properties`](https://minecraft.wiki/w/Server.properties)：`enable-rcon`、`rcon.port`、`rcon.password` 和 `broadcast-rcon-to-ops` 的配置说明；该站点明确不是 Mojang 官方网站。
3. [Minecraft Wiki：RCON](https://minecraft.wiki/w/RCON)：Minecraft 对 Source RCON 的实现、包结构、认证和分片限制。
4. [Valve Developer Community：Source RCON Protocol](https://developer.valvesoftware.com/wiki/Source_RCON_Protocol)：Source RCON 原始协议和多包响应行为。
5. [`mctools 1.4.1`](https://github.com/Owen-Cochell/mctools/tree/2ed16cfbce1c24e1037dee142b5503e91b532472)：本项目实际使用的异步客户端实现。
6. [参考 AstrBot 插件](https://github.com/advent259141/astrbot_plugin_mc_manager/tree/4409915577267ffed0cbaa876258c733b570d99d)：用于比较 AstrBot 配置、异步 RCON 封装和未来工具层的组织方式。

固定提交链接用于避免上游实现漂移。升级 `mctools`、改变命令长度或接入 AI 工具前，必须重新核对当前版本源码和本文结论。

## 服务端配置

原版 Java 服务端通过 `server.properties` 启用 RCON，修改后必须重启：

```properties
enable-rcon=true
rcon.port=25575
rcon.password=高强度随机密码
broadcast-rcon-to-ops=false
```

RCON 与状态查询端口是两套独立配置。状态地址可以是 `play.example.com:25565`，而 RCON 可以监听另一主机或端口；只有 WebUI 的 `rcon_host` 留空时，本插件才复用状态地址的主机部分，端口始终使用独立的 `rcon_port`。

## 协议边界

Source RCON 使用 TCP，整数使用小端序。一个包依次包含：

1. 4 字节包体长度，不包含该长度字段自身。
2. 4 字节请求 ID。
3. 4 字节包类型。
4. UTF-8 或服务端可接受编码的载荷。
5. 两个 NUL 终止字节。

Minecraft 常用包类型为认证请求 `3`、命令请求 `2` 和响应 `0` 或 `2`。认证失败通常以请求 ID `-1` 返回；成功认证后命令响应可能被拆成多个包，不能假定一次 TCP 读取就是完整响应。

Minecraft 的请求总包边界为 1460 字节，扣除长度、请求 ID、包类型和两个终止字节后，命令载荷最多 1446 个 UTF-8 字节。本项目先用自身校验严格限制 `<=1446`，再关闭 `mctools` 内部的长度检查：`mctools 1.4.1` 使用 `len(packet) >= 1460`，会额外拒绝总长恰好 1460 字节的边界包。该覆盖只修正等号边界，不允许更长命令。

`mctools` 的分片探测会发送额外终止请求并合并响应。本地假 RCON 服务覆盖超过 4 KiB 的多包响应，防止后续升级退化成只返回首包。

## 安全模型

- RCON 不提供 TLS，密码、命令和响应可能被链路观察者读取。优先使用本机、受信任局域网或 VPN，并用防火墙限制来源。
- `/mcrun` 只信任 AstrBot 的 `ADMIN` 权限，不把 QQ 群管理员自动视为 AstrBot 管理员。
- 按用户确认的产品契约，插件允许任意 Minecraft 命令，不设置黑名单或二次确认。账号权限、强密码、网络隔离和备份是必要的外部控制。
- 密码支持明文或 `env:NAME`。明文由 AstrBot 配置文件保存；环境变量只在执行时解析，缺失不会阻止插件加载。
- 日志只记录平台、调用群、配置拥有群、调用者、服务器 ID、命令首词、阶段、耗时和结果状态，不记录密码、完整命令参数或完整响应。

## 本项目实现

### 配置层

`script/rcon_config.py` 解析独立顶层 `rcon_server_configs`。每个条目是一台服务器的原生表单卡，直接提供 `group_id`、`server_id`、`rcon_host`、`rcon_port`、`rcon_password` 和 `enabled`；同一 Q 群可创建多张卡。运行时仍按 `(group_id, server_id)` 唯一索引，所以 `/mcrun` 只会选择目标 ID 自己的地址、端口和密码，不存在群级共享连接参数。

采用平铺 `template_list` 是因为 AstrBot 4.26.7 的 Dashboard 不能可靠编辑嵌套模板列表，也没有可由插件 schema 声明的单条复制按钮。每张卡使用原生字段而不是 JSON 文本，解析器限制每群最多 50 台，并拒绝未知字段、重复启用 ID 和非法连接参数。当前按群 JSON 仅作为 `v2.9.x` 自动迁移来源，迁移时仍严格拒绝无效 JSON、重复字段和非有限数值。

`v2.9.x` 中按群保存的 `servers` JSON 会在插件构造时自动展开为多张服务器卡。展开不会把连接参数提升到群级，而是把每台旧服务器的主机、端口、密码和有效启用状态写入自己的卡；完整解析失败时恢复原配置，验证成功后再由 `initialize()` 异步持久化。已经是单服务器卡的配置不会重复迁移。

`group_id` 必须是拥有服务器配置的主群或独立群，绑定子群不能成为配置所有者。主机允许环回、私网和公网，因为 RCON 的典型部署正是本机或 LAN；这与状态查询默认禁止访问私网的 SSRF 边界不同。

RCON 条目和密码不写 SQLite，schema 保持 `5`。服务器 ID 是否存在依赖具体平台 scope，因此在命令执行时检查，不在插件构造阶段跨平台猜测。

### 参数层

`script/mcrun_args.py` 从 `event.get_message_str()` 解析完整原始消息。语法固定为：

```text
/mcrun <服务器名称片段或 ID> "<Minecraft 命令>"
```

服务器标识可以包含空格，并在命令开始的 ASCII 双引号前结束。命令层按 ID、完整名称、忽略大小写完整名称、唯一连续片段依次解析该标识；多结果在读取 RCON 配置和联网前拒绝。只解释 `\"` 和 `\\`，保留其他反斜杠；可移除命令开头的一个 `/`。解析器拒绝引号外尾随内容、换行、NUL、控制字符、空命令和超长载荷。

AstrBot 4.26.7 核心命令解析器内部存在用于吞并剩余文本的 `GreedyStr`，但它没有从公共 `astrbot.api.event.filter` 导出。本项目不引入 `astrbot.core.*` 内部依赖，因此处理器保持无命令参数签名，并自行解析原始消息。冻结命令契约测试确保 `/mcrun` 仍由 `@filter.command` 和 `@filter.permission_type(ADMIN)` 注册。

### 执行层

`script/rcon_executor.py` 的 `RconExecutor` 与 AstrBot 事件、群关系和数据库解耦，输入 `RconTarget` 与已验证命令，返回 `RconExecutionResult`：

- 每条命令建立一次连接，在 `finally` 中关闭。
- 同一 `(host, port)` 使用锁串行，全局信号量最多允许 4 条命令并发。
- 排队、连接、认证、发送和读取响应共用 10 秒总超时。
- 不自动重试，避免 `give`、`stop` 等非幂等命令重复执行。
- `command_may_have_run` 在进入客户端命令调用前置为真。此标记是保守判断：连接在该点后失败时无法证明服务端是否已处理，所以必须向用户报告结果不确定。
- 使用 `AsyncRCONClient.REMOVE` 清理 Minecraft 格式码；AstrBot 回复层再过滤控制字符并截断到 3000 字符。

未来 AI 模块可以复用 `RconExecutor`，但必须在调用前自行完成用户授权、群 scope、服务器存在性、RCON 条目和命令策略校验。执行器本身故意不感知权限，也不注册 `llm_tool`。

### 命令层

`main.py` 的 `/mcrun` 固定按以下顺序执行：

1. 校验严格引号语法和命令载荷。
2. 拒绝私聊并解析当前群关系。
3. 从当前群或同平台主群的数据 scope 查找服务器 ID。
4. 从配置拥有群查找 RCON 条目并解析密码、回退主机。
5. 最后才建立网络连接。

绑定子群允许执行，但只能使用其主群的数据 scope 和 RCON 条目。相同群号在不同平台实例中仍通过 scope 隔离；配置不能借此跨主群读取服务器。

`/mcrunlist` 同样仅允许 AstrBot 管理员在群聊调用，并使用相同的主群/子群路由。它读取该拥有群的启用 RCON 条目和有效数据 scope 中的服务器名称，按服务器 ID 输出主机与端口；不调用 `resolve_password()`，也不会输出明文密码或 `env:` 环境变量名，更不会建立 RCON 网络连接。RCON 主机留空时显示从状态地址推导出的主机；已删除服务器仍保留一行缺失提示，方便维护者识别旧配置。

## 与参考插件的差异

参考插件的 `MinecraftRCON` 展示了把 RCON 客户端从 AstrBot 工具函数中抽离的可行结构，但本项目没有直接复制其执行策略：

- 参考实现维护长连接并在连接异常后重试；本项目每命令新建连接且绝不重试，以保留非幂等命令的至多一次尝试语义。
- 参考实现会记录完整命令与响应；本项目只记录命令首词和结构化状态，减少敏感参数泄露。
- 参考实现包含危险命令开关和 AI 工具注入；本项目按用户要求允许任意命令，同时暂不接入 AI。
- 参考实现面向单套 RCON 配置；本项目按 Q 群和服务器 ID 配置，并复用既有同平台主群/子群 scope 规则。
- 本项目使用 `mctools` 的异步客户端和分片处理，不自行实现 Source RCON 编解码。

## 验证

自动化测试覆盖：

- 单服务器配置卡、独立地址/端口/密码选择、旧按群 JSON 展开、禁用项、明文和环境变量密码、主机回退、私网地址、重复条目、子群误配置和端口边界。
- 双引号、中文、JSON、转义、控制字符和 1446 字节边界解析。
- 本地异步假 RCON 服务的认证、错误密码、空响应、多包分片、超时、断连、连接关闭、同目标串行和绝不重试。
- 主群、独立群、绑定子群、平台隔离、私聊拒绝、缺服务器、缺配置、缺环境变量和响应截断；`/mcrunlist` 的 ID 排序、主群路由、状态地址回退、过期配置提示和凭据隐藏。

发布前的真实服务端冒烟顺序固定为：

1. `list`：确认连接、认证和普通响应。
2. `say`：确认含空格的命令。
3. 带 JSON 的 `tellraw`：确认引号与反斜杠转义。
4. `stop`：只在前三项成功且已安排停机窗口后执行。

仓库内没有真实 AstrBot、QQ 适配器或 Minecraft 服务端，因此最后一层必须在部署环境完成并记录结果。
