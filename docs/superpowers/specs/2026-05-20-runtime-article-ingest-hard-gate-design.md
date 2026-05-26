# Runtime 文章入库硬门槛与历史回收设计

## 背景

截至 2026-05-19 的审计结果，`policy_runtime.runtime_articles` 共 199 条，其中只有 37 条可直接服务于“博彩洞察日报 / QA 问答 / latest push”，其余 162 条属于明显噪音或不满足证据语料要求的数据。

主要问题不是“没有规则”，而是“规则生效得太晚”：

- `signal_only` 来源会被正常抓取、正常入库，直到问答或 push 阶段才被过滤。
- `reference_inventory` 来源会被抓成文章，即使它们本质上只是静态清单页或参考页。
- 部分 `event_news` 即使缺少 `published_at`，也仍然进入了 `runtime_articles`。
- 最近新增的 `non_daily_insight` 判定已经存在，但目前仍更接近“相关性标记”，而不是“文章物化硬门槛”。

这导致当前 runtime 的对外回答链路可以通过读取侧过滤变得“相对干净”，但 `runtime_articles` 本身仍不是干净语料层。只要文章表继续被污染，后续的日报、推送、审计、报表、回归测试都会反复受影响。

## 目标

- 让 `runtime_articles` 成为“证据级文章语料层”，不再承载信号流、静态参考页和缺少发布时间的内容。
- 保留 runtime-native 抓取架构，不回退旧项目顶层 runtime 身份。
- 保留对抓取结果的可追溯性和调试能力，避免一刀切丢失所有抓取痕迹。
- 为历史 199 条数据提供一次可重复、可审计、可回滚策略明确的回收方案。

## 非目标

- 不重做 `runtime_raw_contents` / `runtime_articles` 表结构大改版。
- 不在本次设计里引入新的 LLM 判断抓取质量。
- 不在本次设计里重构 legacy substrate 的业务表。
- 不把 `signal_only` 独立拆成一整套新数据库或新 schema。

## 方案对比

### 方案 1：只做读取侧过滤

做法：

- 保持当前入库逻辑不变。
- 继续在 query / briefing / latest push 阶段过滤脏数据。

优点：

- 改动最小。
- 对现有 ingest 风险最低。

缺点：

- `runtime_articles` 永远不是可信语料层。
- 任何新消费方都需要重复写过滤规则。
- 历史脏数据持续堆积，后续审计和运维成本越来越高。

结论：

- 不推荐。

### 方案 2：入库前硬门槛 + 历史回收

做法：

- 所有抓取结果先进入 `runtime_raw_contents` 作为抓取痕迹层。
- 只有满足“证据级文章条件”的结果，才物化进 `runtime_articles`。
- 对已有脏数据执行一次定向回收。

优点：

- `runtime_articles` 语义清晰。
- 增量和存量问题一起收口。
- 不需要大改 schema，能和现有 runtime 平滑衔接。

缺点：

- 需要补一套拒绝准入规则和清理脚本。
- 需要明确 raw 层和 article 层的职责边界。

结论：

- 推荐采用。

### 方案 3：把 signal/reference 拆到独立表

做法：

- 给 `signal_only`、`reference_inventory` 新建并行存储层。
- `runtime_articles` 只保留 event-news 类文章。

优点：

- 语义最严格。
- 后续能做更细粒度分析。

缺点：

- 成本高。
- 需要新增 schema、迁移、消费接口和运维链路。
- 超出本次收口所需范围。

结论：

- 当前阶段不采用。

## 最终决策

采用方案 2：

- `runtime_raw_contents` 继续作为“抓取痕迹层”。
- `runtime_articles` 收敛为“证据级文章语料层”。
- 对不满足准入条件的抓取结果，可以保留 raw content，但不再创建 article row。
- 对已污染的 article rows 做一次定向清理，必要时保留 raw content 以支持追溯。

## 目标态语义

### 1. `runtime_raw_contents`

职责：

- 保留每次抓取的原始内容、URL、内容哈希、采集时间、抓取元信息。
- 允许保存“被拒绝物化”的抓取结果，以便调试、复爬和规则审计。

约束：

- `runtime_raw_contents` 不代表“可对外使用”。
- 它只代表“runtime 确实抓到过这份内容”。

### 2. `runtime_articles`

职责：

- 作为所有 briefing / factual / knowledge / latest push 的文章级证据输入层。
- 只收纳具备“文章级、可引用、可排序、可解释”的内容。

约束：

- 进入该表即默认具备“可成为对外证据候选”的资格。
- 不再允许 `signal_only`、`reference_inventory`、缺少发布时间、明显非日报噪音内容进入。

## 入库硬门槛

### 必须满足的条件

抓取结果只有同时满足以下条件，才允许创建 `RuntimeArticleModel`：

1. `source_semantic_class` 必须可被视为 `event_news`
2. `published_at` 必须存在
3. `relevance.is_relevant` 必须为 `true`
4. `relevance_label` 不能属于硬拒绝集合

### 硬拒绝集合

以下情况直接拒绝 article 物化：

- `source_semantic_class = signal_only`
- `source_semantic_class = reference_inventory`
- `relevance_label = homepage`
- `relevance_label = list_page`
- `relevance_label = static_reference_page`
- `relevance_label = blocked_terms`
- `relevance_label = missing_required_terms`
- `relevance_label = missing_published_at`
- `relevance_label = non_daily_insight`

### 说明

- `signal_only` 仍然可以被抓取，因为它对运营监控、线索发现、后续人工研判仍然有价值。
- `reference_inventory` 仍然可以被抓取，因为它对 inventory 维护和官方来源索引仍然有价值。
- 但这两类结果不再进入 `runtime_articles`，也不再自然流入 evidence-answer 主链路。

## ingest 目标态流程

目标态 ingest 顺序如下：

1. 规范化 URL 与内容哈希。
2. 基于 `source_id + canonical_url + content_hash` 查重。
3. 抽取 `clean_text`。
4. 执行 `evaluate_crawl_relevance(...)`。
5. 结合 source semantic class 与 relevance 结果，做 `article materialization decision`。
6. 无论是否允许物化，都可以写入 `runtime_raw_contents`。
7. 只有 `can_materialize_article = true` 时，才创建 `runtime_articles`。

核心变化：

- “raw content persistence” 和 “article materialization” 被明确拆开。
- article 不是抓到就建，而是过门槛后才建。

## 物化决策函数

建议新增一个确定性函数，例如：

- `should_materialize_runtime_article(source_record, relevance, published_at) -> bool`

它只做一件事：

- 判断当前抓取结果是否允许进入 `runtime_articles`

它不负责：

- 排序
- 摘要生成
- QA 路由

这样可以让规则集中在一个函数里，被 ingest 测试、cleanup 审计和后续运维工具共同复用。

## 历史回收策略

### 回收对象

对 `policy_runtime.runtime_articles` 中以下记录执行清理：

1. 来源 `source_semantic_class` 为 `signal_only`
2. 来源 `source_semantic_class` 为 `reference_inventory`
3. `published_at is null`
4. 已存在明确硬拒绝 `relevance_label`

### 回收粒度

优先删除 `runtime_articles` 行，不默认删除对应 `runtime_raw_contents`：

- 这样可以让 article 语料层立即变干净。
- 同时保留 raw 层供追溯和调试。

如果后续确认需要彻底瘦身，可以再加可选的 orphan raw prune 步骤，但不作为本次默认行为。

### 回收执行方式

提供一份可重复执行的 runtime 脚本或 CLI：

- 默认先 dry-run 输出统计
- 明确列出将删除的 article 数量与分类
- 用户显式确认后再真正执行删除

建议脚本输出至少包含：

- 总扫描数
- 命中 `signal_only` 数
- 命中 `reference_inventory` 数
- 命中 `missing_published_at` 数
- 命中 `hard_relevance_reject` 数
- 最终删除 article 数

## 服务层契约

本次收口后，对外服务层契约保持并强化：

- `recent/latest` 只读取真实 `published_at`
- `recent/latest` 只读取真实 `event_news`
- `briefing/factual/knowledge` 不从 `signal_only` / `reference_inventory` 回补

也就是说：

- 读取层过滤继续保留
- 但它将从“最后一道补救过滤”变成“和入库门槛一致的安全兜底”

## 风险与控制

### 风险 1：误杀仍有参考价值的内容

例如某些 `signal_only` 文章虽然来自行业媒体，但确实包含有价值的政策线索。

控制：

- 本次只讨论是否进入 `runtime_articles`
- 不禁止其保留在 raw 层
- 后续如果需要“线索流”，可以单独基于 raw 层或专门表建设

### 风险 2：历史清理影响已有审计样本

控制：

- 默认只删 article 行，不删 raw content
- 先 dry-run，再执行
- 输出审计报告快照

### 风险 3：已有测试假设“所有抓取结果都会建 article”

控制：

- 需要同步更新 ingest 测试与 service 测试
- 明确区分“raw created”和“article materialized”

## 测试策略

### 单元测试

- `signal_only` source 被抓取后只创建 raw，不创建 article
- `reference_inventory` source 被抓取后只创建 raw，不创建 article
- 缺少 `published_at` 的 `event_news` 只创建 raw，不创建 article
- `non_daily_insight` 命中时只创建 raw，不创建 article
- 正常 `event_news + published_at + relevant` 仍正常创建 article

### 集成测试

- crawl service 在 mixed source 输入下，article 计数只增加允许物化的结果
- recent/latest query 不受 signal/reference 污染
- latest push 不再读到被清理类别

### 清理脚本测试

- dry-run 输出分类统计正确
- execute 模式只删除 article，不误删 raw
- 重复执行幂等

## 实施顺序

1. 先实现 article materialization gate
2. 补 ingest / service / repository 测试
3. 实现 cleanup dry-run 与 execute 脚本
4. 先在当前库跑 dry-run，对照审计结果
5. 确认无误后执行真实清理

## 成功标准

- 新抓取的 `signal_only` / `reference_inventory` / `missing_published_at` / `non_daily_insight` 内容不再进入 `runtime_articles`
- 现有历史污染 article 被定向清理
- `runtime_articles` 的剩余集合可以直接作为 briefing / QA 的文章证据层
- 后续审计中，“库里很多没用新闻”不再是 article 层问题，而只可能出现在 raw 抓取层
