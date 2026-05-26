# Runtime Crawler Substrate 收敛设计

## 背景

当前 `policy-insight-runtime` 已经具备 runtime-native 的抓取主身份：

- source registry 在 `policy_runtime` schema 内
- `dispatch -> crawl -> raw -> article` 主链已经存在
- RSS / web / API / PDF 四类 crawler 已可运行

但从最近的抓取审计与问答回放来看，runtime 当前爬虫仍然有三个根问题：

1. 调度与恢复能力明显弱于旧项目，缺少 retry backoff、circuit breaker、stuck recovery、stale dispatch 保护。
2. RSS / web / API 的状态化发现能力没有迁入，缺少 `ETag`、`If-Modified-Since`、`recent_urls`、`list_page_conditions`、304 not modified 等机制。
3. source 侧预筛过薄，大量噪音依赖 ingest 后硬拒绝，导致抓取预算浪费、有效 article 产出率低。

与此同时，旧项目 `policy-insight-agent` 中已经存在一套更成熟的 crawler substrate，但我们不能把旧 runtime 顶层身份重新带回新项目，也不能回退到 `selected_skill -> executor`。

因此，本次设计采用“保留 runtime 主身份，只迁入旧爬虫底座能力”的路线。

## 目标

- 保持 `policy-insight-runtime` 作为唯一对外 control plane。
- 保持 runtime 自己的 `dispatch -> crawl -> ingest -> materialize` 主链不变。
- 选择性迁入旧项目 crawler substrate 的成熟能力，而不是恢复旧 runtime。
- 显著提升 source 调度稳定性、候选内容召回率、噪音前置过滤能力。
- 为后续全量爬虫执行、真实问答、简报、推送提供更可靠的数据底座。

## 非目标

- 不恢复旧项目的 QA 主路由、planner、executor 顶层身份。
- 不把 `perplexity_service` 纳入主抓取链路。
- 不在本轮重做事件抽取、知识构建、briefing 主流程。
- 不做数据库 schema 全量重构，只做 crawler substrate 必需的最小扩展。

## 方案对比

### 方案 1：保持 runtime 主身份，选择性迁入旧爬虫底座能力

做法：

- runtime 继续持有 source / run / raw / article / lease
- 旧项目只提供“能力参考与适配迁移”
- 优先迁入调度恢复、状态化发现、API 标准化、source 预筛

优点：

- 最符合当前产品方向
- 不会把旧 runtime 身份和历史包袱一起带回来
- 能直接改善真实抓取质量

缺点：

- 需要做适配，不是简单复制旧代码

结论：

- 推荐采用

### 方案 2：大块迁回旧 crawler 实现

做法：

- 将旧项目的 crawler service / scheduler / crawlers 大段搬回 runtime

优点：

- 见效最快

缺点：

- 容易夹带旧 runtime 语义
- 代码边界会再次变脏

结论：

- 不采用

### 方案 3：继续完全重写 runtime crawler，不复用旧能力

做法：

- 继续基于当前 runtime crawler 自行补齐全部能力

优点：

- 架构最纯

缺点：

- 风险最高
- 周期最长
- 容易重复踩旧项目已经踩过的坑

结论：

- 不采用

## 最终决策

采用方案 1：保留 runtime 主身份，只迁入旧项目里已经验证过的 crawler substrate 能力。

## 关键设计决策

### 1. Runtime 主链保持不变

继续使用当前 runtime 的主路径：

`runtime_sources`
-> `scheduler`
-> `dispatch lease`
-> `crawl run`
-> `crawler`
-> `raw ingest`
-> `article materialization`

旧项目不能重新成为 runtime-time dependency，也不能作为对外抓取主身份存在。

### 2. 必须新增 source 级 crawl state 持久化

这是本次收敛的关键前提。

旧项目的很多成熟能力依赖 source 级状态记忆，例如：

- feed `ETag` / `If-Modified-Since`
- web `recent_urls`
- list page conditions
- article conditions
- retry state
- circuit breaker state
- dispatch run token

当前 runtime 的 `RuntimeSourceModel` 只有：

- `last_crawl_started_at`
- `last_crawled_at`
- `last_crawl_status`
- `last_crawl_error`

它没有 source 级 `crawl_state` 字段，导致很多状态只能临时写在 `RuntimeCrawlRunModel.payload_json` 中，不能被下次抓取直接利用。

因此需要在 `runtime_sources` 上新增一个 source 级 JSON 文本字段，例如：

- `crawl_state_json`

该字段作为 crawler substrate 的长期状态容器；`runtime_crawl_runs.payload_json` 继续只保存单次 run 的审计信息。

### 3. 调度恢复能力前移到 scheduler + service

当前 runtime scheduler 只处理：

- `never_crawled`
- `interval_elapsed`

目标态需要补齐：

- stuck recovery
- failure retry backoff
- circuit breaker reopen window
- stale dispatch token 防旧任务覆盖

其中：

- “是否 due” 由 scheduler 负责
- “如何写入 source / run 状态” 由 crawling service 负责

### 4. 状态化发现能力按 crawler 类型分别迁入

#### RSS

迁入：

- `ETag`
- `If-Modified-Since`
- feed recent URLs
- entry 级 prefilter

#### Web

迁入：

- list page recent URLs
- list page conditions
- article conditions
- 304 not modified
- PDF 检测
- challenge response fallback
- Playwright 路径延续

#### API

迁入：

- normalized API item
- provider scan limit
- recent URL merge
- richer source/url metadata

### 5. Source 预筛和 article 硬门槛分层

本次不取消 ingest hard gate，而是把旧项目一部分判断前移。

分层原则：

- crawler prefilter 负责“别把明显无关的候选抓进来太多”
- ingest hard gate 负责“即使抓进来了，也不能让无效 article 物化”

应前移到 crawler prefilter 的内容：

- allow / deny patterns
- blocked terms
- country focus 粗筛
- 泛体育 / 娱乐 / 比赛等明显噪音
- provider scan limit / recent URL 限流

继续留在 ingest hard gate 的内容：

- homepage / list page / static page 拒绝
- missing published_at
- missing required terms
- missing country terms
- article 级 clean_text 语义判断

### 6. 暂不把 LLM relevance 重新放入主抓取链路

旧项目 relevance service 有 LLM 辅助能力，但本轮先不恢复为生产主依赖。

原因：

- 当前目标是先把确定性的 substrate 恢复好
- LLM relevance 会增加时延、成本和不稳定性
- 先把 rule-based substrate 收敛，后续再决定是否把 LLM 作为可选复核层

## 目标态模块划分

### 1. Source State Layer

位置：

- `src/policy_runtime/infrastructure/db/models/crawling.py`
- `src/policy_runtime/domains/crawling/contracts.py`
- `src/policy_runtime/domains/crawling/source_repository.py`

职责：

- 持久化并读写 source 级 `crawl_state`
- 约束 state 的结构边界

### 2. Crawl Runtime Layer

位置：

- `src/policy_runtime/domains/crawling/scheduler.py`
- `src/policy_runtime/domains/crawling/service.py`

职责：

- 计算 due runtime
- 维护 retry / circuit breaker / dispatch / last_run 状态
- 保护 stale run 不覆盖新状态

### 3. Stateful Discovery Layer

位置：

- `src/policy_runtime/infrastructure/crawlers/rss.py`
- `src/policy_runtime/infrastructure/crawlers/web.py`
- `src/policy_runtime/infrastructure/crawlers/api.py`
- `src/policy_runtime/infrastructure/crawlers/discovery.py`
- `src/policy_runtime/infrastructure/crawlers/fetch.py`

职责：

- 复用旧项目状态化发现语义
- 降低重复抓取与噪音候选

### 4. Validation And Prefilter Layer

位置：

- `src/policy_runtime/domains/crawling/validation.py`
- `src/policy_runtime/domains/crawling/relevance.py`
- `src/policy_runtime/domains/crawling/ingest.py`

职责：

- source 配置合法性校验
- crawler prefilter 与 article hard gate 的边界定义

## 实施顺序

### 阶段 1：补 source 级 crawl state 与调度恢复

先解决“状态没地方存”的问题，再补 scheduler / service 的恢复能力。

### 阶段 2：补 RSS / Web 状态化发现

这是当前召回率与噪音问题最重的一层，优先级最高。

### 阶段 3：补 API 标准化与 recent memory

把 API 源的 provider 结果从“简单抓取”升级为“可审计的标准化候选”。

### 阶段 4：补 source prefilter 与 validation 收口

把明显噪音前移拦截，同时保持 article hard gate 不放松。

### 阶段 5：跑全量 source 回归与产出审计

使用当前 runtime source registry 做一次完整执行，验证：

- 抓取稳定性
- 有效 article 产出率
- 国家覆盖质量
- reject reasons 可解释性

## 测试策略

### 单元测试

- scheduler due 计算
- retry / circuit breaker 状态转移
- RSS conditional headers
- web recent URL / list page conditions
- API normalization 与 recent merge
- source validation

### 集成测试

- `crawl_runtime_source_now()` 的 run state 演进
- crawl_state 持久化后再次抓取的行为变化
- rejected / duplicate / created 统计一致性

### 产品级验证

- 全量 source crawl audit
- 各国家前 10 条 article 样本复核
- QA 问答对“最近动态”类问题的改善

## 风险与缓解

### 风险 1：状态字段新增会涉及 migration

缓解：

- 只新增最小字段 `crawl_state_json`
- 不重做原有表结构

### 风险 2：旧逻辑整段搬运会污染 runtime 结构

缓解：

- 只迁语义，不迁旧 runtime 身份
- 迁移点必须映射到 runtime 当前文件边界

### 风险 3：prefilter 过强导致召回变低

缓解：

- crawler prefilter 只拦明显噪音
- ingest hard gate 保持解释性 reason codes
- 用审计结果回看误杀

## 成功标准

- runtime source 具备稳定的 source 级 crawl state 持久化
- scheduler 支持 retry / circuit breaker / stuck recovery
- RSS / web / API 至少各有一条状态化发现能力被真实使用
- 有效 article 产出率明显高于当前基线
- “明明页面有新闻但没入库”的典型问题显著减少
- 不重新引入旧 runtime 顶层身份
