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
| 48 小时 | 5 分钟 |
| 7 天 | 15 分钟 |
| 30 天 | 1 小时 |
| 365 天 | 12 小时 |

### 数据源聚合

`main.py` 把显示间隔传给 `McDatabase.get_trend_points()`。SQLite 只扫描与请求窗口相交的存储桶，以存储桶中点按北京时间偏移（UTC+8）归入显示桶，并计算可加多统计量：

```text
display max    = MAX(max_online)
display min    = MIN(min_online)
display avg    = SUM(sum_online) / SUM(weight_minutes)   (仅 stats_complete=1)
active minutes = SUM(active_minutes)                     (仅 stats_complete=1)
sample count   = SUM(sample_count)
```

返回时间使用显示桶中点。渲染器会再执行一次相同语义的幂等聚合，保证直接调用渲染函数时也具备完整统计与旧元组兼容。X 轴改为按 `Asia/Shanghai` 自然时间边界（整点、每日零点、固定自然日步长或每月 1 日）生成候选刻度，再按真实字体宽度防重叠筛选。

### 图表形态、连线与缺口

- 按时间范围与活跃稀疏度自动选择四种无梳子尖刺的渲染形态：
  1. **短周期紧凑圆角均值柱与峰值浮帽（`capsule_bars`）**：请求范围 `<= 48 小时` 或全 0 时使用。按整除小时的紧凑柱宽聚合（如 7h 用 `5 分钟`、24h 用 `20 分钟`、48h 用 `60 分钟`，柱宽占格宽 `72%`），翡翠绿实心胶囊柱表达持续在线均值，上方淡蓝半透明延展段与亮蓝顶帽表达短时冲高峰值；当短周期窗口内本身也极稀疏（非零柱 `<= 12%` 且活跃簇 `<= 4` 个）时，自动在孤立峰顶附带时长胶囊；旧版无均值数据则只绘制淡蓝峰值柱。
  2. **中长周期极稀疏脉冲柱（`sparse_impulse`）**：`> 48 小时` 且极稀疏偶发登录（“长草服”：非零显示桶 `<= 24`、非零占比 `<= 10%`、活跃簇 `<= 6`，且满足非零桶 `<= 12` 占比 `<= 6%` 或观测活跃占比 `<= 4%`）时使用，绘制柔和圆角脉冲柱、桶内均值底条及最多 6 枚防重叠峰顶时长胶囊。
  3. **中周期峰值包络与均值主线（`range_band`）**：`3 天 ~ 10 天`（`48h < duration <= 10d`）的常态活跃服使用，保留完整的日内昼夜节律。渲染层会在连续覆盖段内按约 `4.8px/桶` 做幂等二次聚合（例如 7 天用 `1 小时`），并使用 **Fritsch-Carlson 单调保形三次插值** 绘制浅蓝峰值包络带与翡翠绿时间加权均值主线；旧历史子段仅绘制平滑峰值线而不伪造均值。
  4. **长周期按日干脆三线折线（`daily_tri_linear`）**：`> 10 天`（如 `14d / 30d / 90d / 365d`）的常态活跃服使用。视觉桶宽恒 `>= 1 天`（按北京时间自然日对齐：14d/30d/90d 为 `1 天`、180d 为 `2 天`、365d 为 `3 天`），彻底消除 24 小时昼夜周期造成的横轴梳子效应；直接采用干脆直线折线（不平滑）绘制 **每日峰值 `Max`（天蓝）+ 每日均值 `Avg`（翡翠绿）+ 每日谷值 `Min`（琥珀金）** 三层包络（点数 `<= 45` 时显示精致峰值折点），短于单桶的故障由淡红竖带和底部状态条标示，仅完整覆盖日桶的长故障才断开日线。
- Y 轴默认应用软地板 `4`（`SOFT_Y_FLOOR = 4`），防止 1~2 人短时登录撑满整屏纵轴。
- 本项目继续采用 Grafana 默认 `Connect null values = Never`：每个显示点按 `resolution_minutes` 还原桶覆盖区间，只有相邻覆盖区间相接或重叠时才连接，缺失完整显示桶即拆段。
- `trend_gaps` 故障区间除无条件拆开正常人数曲线外，不再占用人数 Y 轴上的 `-1` 刻度，而是在 0 基线下方绘制独立红/绿/灰健康状态条并在绘图区叠加淡红竖向背景带；不足 4 像素的短故障在状态条中仍至少保留 4 像素可见。

### 时间辅助带

查询跨度在 2 至 8 天（含边界）时，渲染器按 `Asia/Shanghai` 日历计算窗口内部的本地零点，并在网格下方绘制同色系深蓝灰单双日交替背景带与中性零点竖线，不再使用与故障撞色的红色虚线。

## 存储分辨率配套

像素查询和均值包络只有在短期数据足够细且各层互相整除时才有意义。schema v6 的人数点采用互相整除的四级多统计存储：

```text
0～48h：1 分钟（按分钟槽位等权合并，防同分钟多次 /mc 扭曲均值）
48h～7d：5 分钟
7d～30d：15 分钟
30d+：60 分钟永久保留
```

所有层级同步保存 `max_online`、`min_online`、`sum_online`、`active_minutes`、`weight_minutes`、`sample_count` 与 `stats_complete`。schema v5 升级前的 `10/30/60` 分钟旧桶原样保留并标记 `stats_complete=0`，历史 `10` 分钟桶在 7~30 天不会被错误并入非整除的 `15` 分钟层，而是随 30 天外压缩整除归并进 `60` 分钟层。

连续查询失败单独保存在 `trend_gaps`，不参加人数压缩；一次故障只占一行，因此 29 分钟故障在七天后仍能在底部健康状态条和淡红背景带中清晰可见。升级前没有记录的短时故障无法反推。

## 修改检查表

1. 核对 Grafana 当前文档和固定版本源码是否改变默认线型、点策略或 interval 计算。
2. 保持查询点、轴标签候选和存储分辨率三个概念独立。
3. 修改 nice interval、桶覆盖断线、显式失败区间或聚合函数时，同步更新数据库和图表测试。
4. 至少验证 7h、24h、7d、30d、365d，以及分钟密集数据、旧小时稀疏数据和中间长缺口。
5. 实际生成 PNG，检查曲线覆盖、标签重叠、点密度、解码、尺寸和 Base64 载荷。
