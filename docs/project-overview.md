# 项目结构与运行机制

## 基线

- 项目：`astrbot_mcgetter_enhanced`
- 类型：AstrBot 插件
- 插件元数据版本：`v1.5.0`
- 代码装饰器版本：`1.5.0`
- JSON 数据版本：`2.3`
- 接手日期：2026-07-19
- 初始代码提交：见 Git 历史中的 `chore: 建立项目代码基线`

本文件描述接手时的现有行为，不等同于理想设计。后续变更应同步更新这里和 `.agents/` 中的持久状态。

## 文件职责

| 路径 | 职责 |
| --- | --- |
| `main.py` | 插件注册、命令处理、AstrBot 消息回复、数据目录选择、每小时后台采样 |
| `script/get_server_info.py` | 使用 `mcstatus` 查询 Java 服务器，并处理一个 CSU 定制玩家接口 |
| `script/get_img.py` | 生成服务器状态 PNG，返回裸 Base64 字符串 |
| `script/bar_chart.py` | 将小时在线人数历史渲染成柱状图 PNG，返回裸 Base64 字符串 |
| `script/json_operate.py` | JSON 初始化、迁移、原子写入、服务器 CRUD、趋势历史和自动清理 |
| `resource/default_icon.png` | 64x64 默认服务器图标 |
| `resource/msyh.ttf` | 中文字体，约 21 MiB |
| `metadata.yaml` | AstrBot 插件唯一名、描述、版本、作者和仓库地址 |
| `requirements.txt` | 插件第三方依赖声明 |
| `tests/test_mc_command.py` | 使用标准库接口桩验证 `/mc` 的文字输出、单服选择和状态记录 |

## 命令契约

| 命令 | 参数 | 当前权限 | 行为 |
| --- | --- | --- | --- |
| `/mchelp` | 无 | 所有人 | 返回文本帮助 |
| `/mc` | 可选名称或 ID | 所有人 | 无参数时一服一行返回名称与在线人数；指定单服时额外返回玩家名单 |
| `/mcadd` | 名称、地址、可选 `force` | 管理员 | 校验地址和连通性后添加服务器 |
| `/mcget` | 名称或 ID | 管理员 | 返回服务器地址 |
| `/mcdel` | 名称或 ID | 管理员 | 删除服务器 |
| `/mcup` | 名称或 ID、可选新名称、可选新地址 | 管理员 | 更新服务器信息 |
| `/mclist` | 无 | 所有人 | 列出服务器 ID、名称和地址 |
| `/mccleanup` | 无 | 管理员 | 手动删除十天没有成功记录的服务器 |
| `/mcdata` | 可选名称或 ID、可选小时数 | 所有人 | 查询当前可达性并返回最近 1 至 168 小时柱状图 |

命令参数由 AstrBot 根据处理函数签名解析。`/mcdata` 另有兼容逻辑：单个纯数字参数优先匹配服务器 ID；没有该 ID 时才视为小时数。

## 主流程

### 状态查询

1. `main.py` 从事件读取 `group_id`。
2. `StarTools.get_data_dir("astrbot_mcgetter")` 返回插件数据目录。
3. `read_json()` 创建或读取 `{group_id}.json`，必要时迁移旧格式或恢复损坏文件。
4. `get_server_status()` 通过 `mcstatus.JavaServer.async_lookup()` 和 `async_status()` 查询状态。
5. `/mc` 把全服结果合并为一条多行文字；指定单服时追加玩家名单。
6. 成功或失败状态写回 JSON；成功时也追加当前小时人数。
7. 只有无参数全服查询会执行自动清理；`/mcdata` 仍使用 Pillow 输出柱状图图片。

### 后台采样

插件构造函数通过 `asyncio.create_task()` 启动 `_bar_data_loop()`。循环会：

1. 扫描数据目录中的所有 `*.json`。
2. 建立 `host -> [(json_path, server_id)]` 映射，使相同地址每轮只查询一次。
3. 把查询结果写回所有引用该地址的群组文件。
4. 睡眠到下一个整点；异常时等待 300 秒重试。

当前没有 `terminate()` 取消该任务。插件热重载或停用后，旧任务可能继续运行，这是优先生命周期风险。

## 数据模型

运行时文件位于 AstrBot 数据目录下的：

```text
data/plugin_data/astrbot_mcgetter/{group_id}.json
```

主要结构：

```json
{
  "version": "2.3",
  "next_id": 2,
  "last_cleanup": null,
  "servers": {
    "1": {
      "id": 1,
      "name": "示例服",
      "host": "mc.example.com:25565",
      "created_time": 1750000000,
      "last_success_time": 1750000000,
      "last_failed_time": null,
      "failed_count": 0
    }
  },
  "trends": {
    "1": {
      "history": [
        {"ts": 1750000000, "count": 3}
      ]
    }
  }
}
```

- ID 单调递增，删除后不复用。
- 趋势时间戳按整点归一化，每个服务器最多保留 168 条。
- 自动清理使用 `last_success_time` 与最新趋势时间中的较大值。
- 写入采用同进程路径锁、临时文件和 `os.replace()` 原子替换。
- 旧版“服务器名称作为顶层键”和旧版单服 `trend` 结构会自动迁移。

## 依赖与外部系统

- `mcstatus`：Minecraft Java 服务器查询。
- `aiohttp`：CSU 定制玩家列表 HTTP 请求。
- `Pillow`：图片与柱状图渲染。
- `aiofiles`：JSON 异步读写；代码直接使用，但当前未写入插件 `requirements.txt`，实际依赖 AstrBot 环境间接提供。
- `https://map.magicalsheep.cn/tiles/players.json`：仅当地址严格等于 `csu-mc.org` 时调用。

## 已知风险与待验证点

这些是接手时的基线事实，不表示已经在初始化任务中修复：

1. 后台任务没有在 `terminate()` 中取消，热重载可能出现重复采样。
2. `@register(...)` 在 AstrBot 4.26.7 源码中已标记废弃。
3. 消息组件从 `astrbot.core.message.components` 内部路径导入；公共入口是 `astrbot.api.message_components`。
4. JSON 锁只覆盖单次写入，没有覆盖完整的“读、修改、写”事务；并发更新可能相互覆盖。
5. `DEFAULT_CONFIG` 及迁移逻辑使用浅拷贝，嵌套字典存在跨文件共享可变状态的风险。
6. 所有私聊事件的 `group_id` 可能为空，从而共用 `.json`；需要在真实适配器中确认并改为稳定会话键。
7. `/mc` 已有轻量单元测试，但 JSON、图片、网络边界和 AstrBot 加载仍缺少自动化验证。
8. 依赖没有版本范围，`aiofiles` 也没有直接声明。
9. README 声称 MIT，但仓库 `LICENSE` 实际是 AGPL-3.0，发布前必须统一。
10. 字体文件未压缩时约 21 MiB；当前基线的 Git ZIP 实测约 13 MiB，虽未超过官方插件市场 16 MB 限制，但发布余量很小。
11. README 与 `metadata.yaml` 中的仓库链接拼写不一致，需要确认真实远端后统一。

优先级与下一步记录在 `.agents/open-items.md`。

## 当前最小验证

任何 Python 修改至少运行：

```bash
python3 -m compileall -q main.py script
python3 -m unittest discover -s tests -v
```

图片相关改动还应实际调用渲染函数，将 Base64 解码为 PNG 并用 Pillow 重新打开。AstrBot 命令、权限、持久目录和热重载行为只能在 AstrBot 运行环境中完整验证；若没有该环境，交付时必须明确说明未做集成验证。
