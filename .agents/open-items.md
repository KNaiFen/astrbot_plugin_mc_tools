# Open Items

## 下一步

- [ ] 在真实 AstrBot `4.26.7` 环境执行插件加载、旧数据迁移、命令回复、图片消息和热重载冒烟测试。

## 已完成

- [x] `/mc` 全服文字摘要与按名称或 ID 的单服玩家名单。
- [x] SQLite 建库、CRUD、级联删除、状态事务和并发 UPSERT。
- [x] JSON `2.3`、旧顶层格式和旧单服 `trend` 的只读原子迁移。
- [x] 一分钟采样、同地址去重、并发 8、超时 10 秒和防重叠生命周期。
- [x] 10/30/60 分钟最大值分层压缩及永久小时数据保留。
- [x] `/mcdata` 默认 `24h`、`h/d` 单位、ID 歧义和 `365d` 上限。
- [x] 21 点最近邻、缺口断线、防过冲曲线、北京时间和标签防重叠。
- [x] README 与 `LICENSE` 许可证说明统一为 AGPL-3.0。
- [x] README 与 `metadata.yaml` 使用同一仓库地址。
- [x] 消息组件切换到 `astrbot.api.message_components` 公共入口。

## 待排期

- [ ] 移除已废弃的 `@register(...)`，完全使用 `metadata.yaml` 元数据。
- [ ] 为群聊与私聊设计稳定、隔离的 scope 键，并迁移现有空 scope 数据。
- [ ] 确认没有外部依赖后删除未引用的 `script/json_operate.py` 和 `script/get_img.py`。
- [ ] 精简 `get_server_status()` 返回字段，避免分钟采样处理不再使用的状态图片数据。
- [ ] 优化或裁剪约 21 MiB 的字体，为官方市场 16 MB 打包限制保留余量。
- [ ] 确定最低 Python 与 AstrBot 版本，并在 `metadata.yaml` 增加 `astrbot_version`。
