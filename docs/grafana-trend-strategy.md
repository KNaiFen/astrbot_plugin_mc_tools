# Grafana 时间序列策略参考

## 基线

- 调研日期：2026-07-19（Asia/Shanghai）
- Grafana 版本：`v13.1.0`
- 用途：为本插件 `/mcdata` 的查询分辨率、聚合、连线、点标记和缺口处理提供可复核依据

本文是给后续工作流使用的本地摘要，不表示本项目完整复刻 Grafana。Grafana 会持续演进；修改趋势算法前，应重新核对上游文档与固定版本源码。

## 权威来源

1. [Query options：Max data points 与 Min interval](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/query-transform-data/#query-options)
2. [Time series：线型、点标记与 Connect null values](https://grafana.com/docs/grafana/latest/visualizations/time-series/)
3. [Time series v13.1.0 默认配置](https://github.com/grafana/grafana/blob/v13.1.0/public/app/plugins/panel/timeseries/config.ts)
4. [uPlot 线型和缺口映射](https://github.com/grafana/grafana/blob/v13.1.0/packages/grafana-ui/src/components/uPlot/config/UPlotSeriesBuilder.ts)
5. [Grafana 时间间隔计算](https://github.com/grafana/grafana/blob/v13.1.0/packages/grafana-data/src/datetime/rangeutil.ts)

源码结论固定到 tag `v13.1.0`，普通 `latest` 文档链接只用于阅读当前说明；发生冲突时以固定 tag 源码为准。

## 上游策略摘要

- `Max data points` 默认取图表像素宽度。它是查询分辨率提示，不是强制从原始序列挑出固定数量的最近点。
- 查询间隔约为“时间范围 / max data points”，再取适合展示和数据源分桶的 nice interval，并受 `Min interval` 下限约束。
- 降采样通常由数据源按时间桶完成；每桶可使用 average、max 等聚合函数。Grafana 面板消费降采样后的时间序列。
- Time series 默认 `lineInterpolation=Linear`。Smooth 是可选显示模式，不是默认值。
- 点标记默认 `Auto`：稀疏时可见，密集时隐藏，避免点覆盖曲线。
- 空值连接支持 `Never`、`Always` 和 `Threshold`。默认 `spanNulls=false`；只有明确选择阈值时才跨越有限缺口。

## 本项目实现

### 查询间隔

默认图片为 `1000x520`，左右边界扣除后有效绘图区约 890 像素，因此默认 `max data points=890`。最小间隔固定为 1 分钟，与后台采样频率一致。

`script/trend_chart.py` 先计算：

```text
raw interval = max(60 秒, 请求范围秒数 / 890)
```

再向上选择第一个 nice interval。常见结果：

| 请求范围 | 显示间隔 |
| --- | --- |
| 7 小时 | 1 分钟 |
| 24 小时 | 2 分钟 |
| 7 天 | 15 分钟 |
| 30 天 | 1 小时 |
| 365 天 | 12 小时 |

### 数据源聚合

`main.py` 把显示间隔传给 `McDatabase.get_trend_points()`。SQLite 只扫描与请求窗口相交的存储桶，以存储桶中点归入 Unix 时间对齐的显示桶，并计算：

```text
display value = MAX(max_online)
sample count = SUM(sample_count)
```

返回时间使用显示桶中点。渲染器会再执行一次相同语义的幂等 MAX 聚合，保证直接调用渲染函数时也不会回到固定点抽样。

21 个包含首尾的等距时间仍然存在，但只作为 X 轴标签候选；标签再按实际字体宽度贪心筛选，绝不参与数据点选择。

### 连线与缺口

- 连续有效点使用线性连接；2 倍画布和 LANCZOS 下采样只改善抗锯齿，不插值出虚构人数。
- 本项目采用 Grafana 默认 `Connect null values = Never`，不使用统计阈值跨越空值。
- 每个显示点按 `resolution_minutes` 还原桶覆盖区间；只有相邻覆盖区间相接或重叠时才连线，缺失完整显示桶即拆段。
- 旧版可能每小时只有一个 10 分钟桶的数据不再强制连接；这些没有连续覆盖证据的点显示为孤立点。
- schema v5 另外查询 `trend_gaps`：区间内显示点被屏蔽，所有跨区间线段无条件断开。

这里不生成逐分钟 null 行，而是根据聚合后显示桶的覆盖空档推断 null。连续失败保存为紧凑的半开时间区间，除拆开正常人数曲线外，还会在人数 0 下方的独立轨道绘制红色 `-1` 区间；`-1` 是渲染哨兵，不会写入非负的 `trend_points.max_online`。

### 时间辅助线

查询跨度在 2 至 8 天（含边界）时，渲染器按 `Asia/Shanghai` 日历计算窗口内部的本地零点，并在网格之上、数据曲线之下绘制 1px 低饱和红色虚线。零点严格排除窗口首尾，不额外增加文字标签。

### 点标记

平均可用宽度达到约 8 像素一个点时显示标记；更密集时隐藏标记，只保留曲线。稀疏图的连续共线段只保留端点和斜率转折点；只有一个点的孤立片段始终显示标记。

## 存储分辨率配套

像素查询只有在短期数据足够细时才有意义。schema v5 的人数点继续使用：

```text
0～24h：1 分钟
24h～7d：10 分钟
7d～30d：30 分钟
30d+：60 分钟永久保留
```

所有层级取区间最高在线人数。schema v3 已经压缩掉的分钟值无法恢复，升级只保留原有粗粒度桶；新分钟点开始写入后，两种粒度可以暂时共存并由后续压缩自然归并。

连续查询失败单独保存在 `trend_gaps`，不参加上述压缩；一次故障只占一行，因此 29 分钟故障在七天后仍能显示为红色 `-1`，不足一个像素的区间也至少保留一个红点。升级前没有记录的短时故障无法反推。

## 修改检查表

1. 核对 Grafana 当前文档和固定版本源码是否改变默认线型、点策略或 interval 计算。
2. 保持查询点、轴标签候选和存储分辨率三个概念独立。
3. 修改 nice interval、桶覆盖断线、显式失败区间或聚合函数时，同步更新数据库和图表测试。
4. 至少验证 7h、24h、7d、30d、365d，以及分钟密集数据、旧小时稀疏数据和中间长缺口。
5. 实际生成 PNG，检查曲线覆盖、标签重叠、点密度、解码、尺寸和 Base64 载荷。
