# 开发资料索引

- [项目结构与运行机制](project-overview.md)：命令、唯一名称匹配、群额外功能、子群共享、玩家进出通报、RCON、SQLite schema、旧 JSON 迁移、采样压缩、失败区间、趋势渲染和已知风险。
- [AstrBot 插件开发接口](astrbot-plugin-development.md)：固定到 AstrBot 4.26.7 的官方接口摘要、项目兼容性和升级检查表。
- [Minecraft RCON 实现与协议依据](minecraft-rcon-development.md)：服务端配置、Source RCON 边界、参考插件、`mctools` 固定版本、安全模型和真实冒烟顺序。
- [Grafana 时间序列策略参考](grafana-trend-strategy.md)：固定到 Grafana v13.1.0 的查询间隔、聚合、连线、点标记和缺口策略。

阅读顺序：先看项目结构，再按任务需要查 AstrBot 接口。接口快照附有上游提交号；升级 AstrBot 或修改接口适配前，应先刷新快照。
