# Open Items

## 下一步

- [ ] 补齐 JSON 测试基线：覆盖默认值隔离、旧格式迁移、并发读改写、趋势保留和损坏恢复。

## 已完成

- [x] 为 `/mc` 建立轻量命令测试，覆盖全服文字摘要、ID/名称单服查询、玩家名单、离线状态和趋势记录。

## 待排期

- [ ] 为后台采样任务补充 `initialize()` / `terminate()` 生命周期，验证热重载后只有一个任务。
- [ ] 移除已废弃的 `@register(...)`，改用 `metadata.yaml` 作为元数据来源，并切换消息组件到 `astrbot.api.message_components`。
- [ ] 修复 `DEFAULT_CONFIG` 浅拷贝和读改写锁粒度，防止跨群共享状态及并发覆盖。
- [ ] 设计群聊与私聊都稳定隔离的数据键，迁移现有 `{group_id}.json` 而不丢数据。
- [ ] 为网络查询添加明确超时、并发上限和可测试的服务边界。
- [ ] 补齐 `aiofiles` 直接依赖并决定第三方依赖版本范围。
- [ ] 统一 README 与 `LICENSE` 的许可证声明；当前 README 写 MIT，实际许可证文件为 AGPL-3.0。
- [ ] 确认真实 GitHub 仓库地址并统一 README 与 `metadata.yaml` 中的拼写。
- [ ] 优化或裁剪 21 MiB 字体；当前基线 Git ZIP 约 13 MiB，需为官方市场 16 MB 限制保留发布余量。
- [ ] 确定最低 Python 与 AstrBot 版本，在 `metadata.yaml` 增加 `astrbot_version`。
- [ ] 建立 AstrBot 测试实例的加载、命令、图片、数据迁移和热重载冒烟流程。
