# Runtime 现有 Source 全量抓取执行设计

## 背景

当前 `policy-insight-runtime` 已具备 runtime-native 的抓取底座，包括：

- `crawl-bootstrap`：把默认 source seed 写入 runtime 自有 source registry
- `crawl-source`：针对单个 source 执行抓取、入 raw、按硬门槛物化 article
- `crawl-dispatch`：按“是否到期”派发 source 抓取
- `knowledge-rebuild`：对下游知识层做重建

但从这几轮真实问答、多轮审计和新闻抽查来看，现阶段最需要解决的不是“再补新站”，而是先把当前 runtime 已注册的 source 全部稳定跑通，并把“能抓到、且符合产品要求”的内容真正沉淀入库。

当前默认 seed 中共有 `54` 个 source，按国家分布为：

- `NG`：23
- `KE`：8
- `UG`：7
- `TZ`：4
- 跨国或未显式标注国家：12

本次设计聚焦于“只跑当前 54 个已注册源”的一次完整执行闭环，不先扩 source registry，避免在 source 扩张、规则修正、抓取执行、入库质量审计这几类变量同时变动时无法定位问题。

## 目标

- 对当前 `54` 个已注册 source 做一次真正的全量抓取，而不是只跑“到期 source”。
- 把所有“能抓到且符合产品要求”的内容落入 runtime 数据面。
- 对抓取结果给出可审计的分层统计，明确哪些被成功物化、哪些被规则拒绝、哪些 source 失败。
- 在必要时对污染 article 做定向清理，并在 clean article 集合上执行 `knowledge-rebuild`。
- 为后续问答、简报、推送建立一轮更干净、更新鲜的 evidence 基线。

## 非目标

- 本次不新增新的 source 站点。
- 本次不重构 crawler 规则引擎。
- 本次不恢复旧项目 runtime 顶层编排。
- 本次不把“抓得更多”作为唯一成功标准。
- 本次不直接承诺所有国家都会明显增量；若某些国家 source 本身信号稀少，也要如实暴露。

## 关键约束

### 1. 只跑现有 source

source 范围固定为当前 `default_sources.json` 中已登记、且 bootstrap 后处于 `is_active=true` 的 source。

### 2. 不使用 dispatch 代替 full run

`crawl-dispatch` 的语义是“派发到期 source”，不是“跑全量 source”。

这是由当前 scheduler 契约决定的：

- `last_crawled_at is null` 才会被视为 `never_crawled`
- 或 `last_crawled_at + crawl_interval_hours <= as_of` 时才会被视为 `interval_elapsed`

因此，如果只执行一次 `crawl-dispatch`，无法保证 54 个 source 本轮都被真实抓到。

### 3. article 必须继续受硬门槛约束

本次全量抓取不能为了“多入库”而放松已有 article materialization gate。运行结果必须继续遵守：

- homepage 不进 `runtime_articles`
- list page 不进 `runtime_articles`
- static reference page 不进 `runtime_articles`
- 缺少 `published_at` 的内容不进 `runtime_articles`
- `non_daily_insight`、blocked terms、missing required terms 不进 `runtime_articles`

raw 层可以保留抓取痕迹，但 article 层必须保持证据语料语义。

## 产品口径

本次入库成功的内容，必须尽量符合“博彩洞察日报 / QA 问答 / latest push”的统一要求，即内容优先服务以下场景：

- 外部政策变化
- 监管动向
- 行业新闻
- 市场机会
- 跨国比较

不符合这一口径的内容，即使抓到了，也不应因为“全量抓取”而被默认视为有效 evidence。

## 方案对比

### 方案 1：直接打一发 `crawl-dispatch`

做法：

- 先 bootstrap
- 然后只执行一次 `crawl-dispatch`
- 观察数据库变化

优点：

- 操作最少

缺点：

- 只能跑“到期 source”
- 不能保证 54 个 source 本轮都被执行
- 无法满足“全量跑现有 source”目标

结论：

- 不采用

### 方案 2：按 active source 逐个执行 full crawl，再做审计与重建

做法：

- bootstrap 对齐 source registry
- 枚举全部 active source
- 逐个执行 `crawl-source`
- 统一汇总 run 结果
- 做 post-run audit
- 必要时清理污染 article
- 执行 `knowledge-rebuild`

优点：

- 能严格满足“全量跑现有 source”
- 每个 source 都有明确执行结果
- 问题定位最清楚

缺点：

- 执行时间更长
- 若部分 source 网络慢或失败，需要单独记录

结论：

- 推荐采用

### 方案 3：先扩 source registry 再 full crawl

做法：

- 先补新 source
- 再跑全量

优点：

- 理论上覆盖面更大

缺点：

- 本轮变量过多
- 无法区分是旧 source 没跑好，还是新 source 引入了问题

结论：

- 本次不采用

## 最终决策

采用方案 2：对当前 bootstrap 后的全部 active source 做一次逐个执行的 full crawl，并在运行后执行统一审计、必要清理和 knowledge rebuild。

## 执行流程

```text
crawl-bootstrap
-> load active sources
-> foreach source: crawl-source
-> aggregate crawl results
-> post-run audit
-> cleanup polluted articles if needed
-> knowledge-rebuild
-> runtime QA / briefing verification
```

## 具体执行步骤

### 第 1 步：Bootstrap 对齐

执行一次 `crawl-bootstrap`，目标是：

- 把数据库里的 runtime source registry 与代码中的 `default_sources.json` 对齐
- 修正已有 source 的配置漂移
- 不新增本轮范围外的新站点

输出要求：

- `seeded_count`
- `created_count`
- `updated_count`
- bootstrap 是否成功

### 第 2 步：枚举 active source

读取 bootstrap 后 source registry 中 `is_active=true` 的 source 列表，形成本轮 full crawl 的固定输入集合。

输出要求：

- active source 总数
- source id / name / country 基本清单

### 第 3 步：逐个执行 `crawl-source`

对每个 active source 单独执行一次 `crawl-source --source-id <id>`，而不是依赖 due-scheduler。

每个 source 至少输出：

- `source_id`
- `run_id`
- `status`
- `item_count`
- `created_count`
- `duplicate_count`
- `rejected_count`（若有）
- `error`（若失败）

执行策略要求：

- 允许部分 source 失败，但失败必须显式记录
- 不因个别 source 失败而中断整轮 full crawl
- 最终输出 source 级结果清单

### 第 4 步：抓取后统一审计

抓取完成后，从 `runtime_crawl_runs`、`runtime_raw_contents`、`runtime_articles` 三层做统一统计。

至少要回答以下问题：

1. 本轮有多少 source 成功执行，多少失败？
2. 每个国家分别新增了多少 raw / article？
3. 哪些 source 抓到了内容，但大多被规则拒绝？
4. 拒绝原因主要集中在哪些标签？
5. 当前 article 集合里是否仍混入明显不该服务于产品的内容？

建议统计维度：

- 按 source 统计
- 按 country 统计
- 按 crawl status 统计
- 按 `relevance_label` 统计
- 按 `rejected_reason` 统计

### 第 5 步：必要时定向清理

若本轮后 article 层仍存在明显污染内容，例如：

- homepage 冒充新闻
- 比赛、厨师、娱乐等泛新闻误入库
- 静态参考页被当作 article
- 与博彩洞察产品口径明显无关的文章

则按审计结果执行定向 article 清理。

清理原则：

- 优先删除 `runtime_articles` 污染记录
- 不默认删除对应 `runtime_raw_contents`
- 清理必须可审计、可复核

### 第 6 步：执行 `knowledge-rebuild`

在 article 层完成收口后执行 `knowledge-rebuild`，目标是：

- 让 downstream knowledge 与更干净的 article 集合同步
- 降低旧脏数据继续污染问答和 briefing 的概率

### 第 7 步：运行后验证

至少做一轮运行后验证，确认新增 evidence 已进入对外链路。

验证重点：

- briefing 是否能用新增 article 回答
- factual 是否能围绕同一事件给出更具体事实
- knowledge 是否不再直接复述脏 article 标题
- 最近新闻排序是否更符合真实发布时间与有效证据语义

## 审计输出物

本次 full crawl 建议至少产出以下输出物：

- full crawl 执行结果 JSON
- source 级汇总清单
- country 级统计清单
- rejected reason 汇总
- article 污染审计报告
- 如有清理，输出 cleanup 明细
- rebuild 后的验证结论

这些输出物既服务于本轮执行复盘，也服务于后续 source 扩展和灰度测试。

## 成功判定

本次 full crawl 不以“新增文章条数越多越好”作为成功标准，而以以下条件共同成立作为成功：

1. 当前 active source 都至少执行过一轮抓取
2. 每个 source 都有明确的成功或失败结果
3. 进入 `runtime_articles` 的内容总体符合产品定义的 evidence 范围
4. 明显噪音内容不会因为“全量抓取”而重新污染 article 层
5. `knowledge-rebuild` 完成后，问答与 briefing 对新增 evidence 有可见收益

## 风险与应对

### 风险 1：部分 source 本身没有可抓的新内容

表现：

- 抓取成功，但 `item_count` 或 `created_count` 很低

应对：

- 这不视为执行失败
- 要与“source 失效”明确区分

### 风险 2：部分 source 网络或反爬导致失败

表现：

- `crawl-source` 返回 failed

应对：

- 全量流程不因单点失败终止
- 记录失败 source，后续再做定点修复

### 风险 3：抓到了很多 raw，但有效 article 增量有限

表现：

- `raw` 上涨明显，但 `article` 增量有限

应对：

- 优先视为规则生效，而不是默认视为坏事
- 若 evidence 仍不足，再决定是补 source 还是补规则

### 风险 4：历史脏数据继续影响问答

表现：

- 新一轮 full crawl 后，问答仍引用旧污染 article

应对：

- 必须把 cleanup 与 `knowledge-rebuild` 视为 full crawl 的配套步骤，而不是可选尾项

## 推荐执行顺序

推荐按以下顺序落地：

1. `crawl-bootstrap`
2. 生成 active source 清单
3. 逐个执行 full crawl
4. 产出 post-run audit
5. 视情况执行 article cleanup
6. `knowledge-rebuild`
7. 做一轮 runtime QA / briefing 验证

## 为什么这套方案是当前最优解

因为当前最核心的问题，不是“source 不够多”，而是“现有 source 是否都真正跑过、跑后是否形成了干净可用的 evidence 层”。

在这个阶段，直接扩 source registry 会把问题混在一起；而只跑 `crawl-dispatch` 又无法满足“全量跑”的定义。只有采用“现有 active source 逐个执行 + 统一审计 + 必要清理 + rebuild”这条链路，才能把抓取底座真正跑透，并为下一轮 source 扩展或灰度上线建立可信基线。
