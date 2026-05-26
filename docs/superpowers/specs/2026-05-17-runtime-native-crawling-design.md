# Runtime-Native Crawling Design

## Goal

让 `policy-insight-runtime` 具备独立自主的抓取、调度、落库与后续文章产出能力，不再通过旧项目 `policy-insight-agent` 的 runtime、任务调度或抓取表来完成抓取工作。

本次设计只覆盖 runtime-native crawling 子项目，不包含完整的事件抽取、知识重建、通知回放或问答数据面切流。它的目标是先建立一条完全由 `policy_runtime` 持有的抓取闭环。

## Current Context

当前 `policy-insight-runtime` 的抓取能力并不独立：

- `src/policy_runtime/runtime/operations/service.py` 中的 `dispatch_runtime_due_crawls()` 仍然通过 `LegacyOperationsAdapter` 调旧项目的 `schedule_due_crawls`
- `src/policy_runtime/infrastructure/adapters/legacy_operations.py` 通过 `sys.path` 注入旧仓库源码并动态 import `policy_insight.*`
- runtime 当前没有自己持有的 source / crawl / raw / article 表结构
- runtime 当前 `pyproject.toml` 也没有完整声明 crawler 所需依赖

这意味着 runtime 今天即使具备新的 control plane 和问答路由，也仍然没有自己的 crawling substrate，无法满足“这个项目独立自主抓取”的目标。

## Requirements

### Functional Requirements

1. runtime 必须拥有自己的 source registry、crawl scheduler、crawl dispatch、crawl execution、raw ingest、article normalize 链路。
2. runtime 必须将抓取数据写入自己的 `policy_runtime` schema，不再读写旧项目 `policy_insight` schema 的抓取表。
3. runtime 必须保留 CLI 和 Celery/beat 的抓取入口，支持手动和周期性触发。
4. runtime 必须支持 RSS、web、api、pdf 四类抓取方式，优先复用旧项目中已验证的 crawler 行为，但运行时必须完全归属于 runtime。
5. runtime 必须至少能完成 `source -> raw -> article` 的独立闭环，并为下游 latest/news/evidence 链路提供可查询数据面。

### Non-Goals

- 本阶段不做旧项目抓取表向新表的历史迁移
- 本阶段不把 `policy_event / knowledge / notification` 全量切到新 schema
- 本阶段不重做整套事件抽取与知识构建
- 本阶段不要求一次性替换掉所有旧 substrate 查询

## Proposed Approaches

### Approach 1: New Runtime Schema in Existing Postgres Instance

在现有 PostgreSQL 实例中新增并专用 `policy_runtime` schema，runtime 的抓取表和运行状态全部写入这个 schema。

优点：

- 最快建立独立边界
- 无需新增数据库实例或重做运维连接
- 与旧 `policy_insight` schema 自然隔离，便于逐步切流

缺点：

- 数据库实例仍与旧项目共享
- 仍需注意连接池和实例级资源竞争

### Approach 2: New Prefixed Tables in Shared Default Schema

在当前默认 schema 下新建 `runtime_*` 前缀表，不额外创建 schema。

优点：

- 迁移最少
- 上手最快

缺点：

- 边界弱，后续容易再次混入旧数据面
- 不利于长期治理和切流审计

### Approach 3: Dedicated Database for Runtime

给 runtime 配置单独 database 或单独实例，抓取链路完全物理隔离。

优点：

- 隔离最彻底
- 长期运维边界最清晰

缺点：

- 当前改造成本最高
- 需要额外处理环境、备份、迁移和部署切换

## Recommended Approach

采用 Approach 1：在现有 PostgreSQL 实例中创建并专用 `policy_runtime` schema。

这是本次重构的最优平衡点：它已经实现了抓取表和调度状态的独立持有，同时不会把工作量扩展到数据库基础设施重建上。对当前目标“runtime 自己抓”来说，这个方案足够硬，也足够快。

## Architecture

### Runtime-Owned Data Plane

抓取子系统在 `policy_runtime` schema 中持有以下表：

- `runtime_sources`
- `runtime_crawl_runs`
- `runtime_raw_contents`
- `runtime_articles`
- `runtime_dispatch_leases`

可选预留：

- `runtime_article_embeddings`

### Runtime-Owned Execution Plane

抓取执行链路固定为：

`source registry`
-> `runtime scheduler`
-> `crawl dispatch`
-> `crawl_source task`
-> `runtime crawler`
-> `raw ingest`
-> `article normalize`
-> `downstream trigger`

这里的关键要求是：

- 调度、任务分发、抓取执行、落库全部在 `policy_runtime` 内完成
- 不允许新的抓取主链路再动态 import `policy_insight.*`
- 旧项目代码只能作为迁移参考，不能再作为 runtime-time dependency

## Data Model

### `policy_runtime.runtime_sources`

用途：记录 runtime 自己管理的数据源和抓取配置。

核心字段：

- `id`
- `name`
- `base_url`
- `country`
- `source_tier`
- `crawl_method`
- `crawl_interval_hours`
- `crawl_config`
- `is_active`
- `last_crawl_started_at`
- `last_crawled_at`
- `last_crawl_status`
- `last_crawl_error`
- `created_at`
- `updated_at`

### `policy_runtime.runtime_crawl_runs`

用途：记录每次抓取执行的生命周期和结果统计。

核心字段：

- `id`
- `source_id`
- `run_token`
- `trigger`
- `status`
- `attempt_no`
- `started_at`
- `finished_at`
- `fetched_count`
- `created_count`
- `duplicate_count`
- `error_message`
- `payload`
- `created_at`

### `policy_runtime.runtime_raw_contents`

用途：持久化抓取到的原始条目，支持去重、回放和审计。

核心字段：

- `id`
- `source_id`
- `crawl_run_id`
- `url`
- `canonical_url`
- `content_hash`
- `body_hash`
- `raw_html`
- `title`
- `published_at`
- `collected_at`
- `crawl_metadata`
- `created_at`

唯一性约束优先考虑：

- `source_id + canonical_url`
- 或 `source_id + url + body_hash`

### `policy_runtime.runtime_articles`

用途：持久化清洗、结构化后的文章视图，为后续问答和 briefing 提供统一检索面。

核心字段：

- `id`
- `raw_content_id`
- `source_id`
- `title`
- `clean_text`
- `author`
- `published_at`
- `language`
- `country_hints`
- `semantic_keywords`
- `is_relevant`
- `relevance_label`
- `normalization_metadata`
- `created_at`
- `updated_at`

### `policy_runtime.runtime_dispatch_leases`

用途：做轻量防重调度和 lease 占用。

核心字段：

- `lease_key`
- `owner`
- `acquired_at`
- `expires_at`
- `payload`

## Components

### 1. Source Registry

新增 runtime-native source repository 和 seed loader。`default_sources.json` 迁移到 runtime 自己的 bootstrap 目录继续使用，但 seed 读取逻辑不能再从旧项目 import。

### 2. Scheduler and Dispatch

新增 runtime-native crawl scheduler service：

- 根据 `crawl_interval_hours / last_crawled_at / last_crawl_status` 判断是否 due
- 用 `runtime_dispatch_leases` 避免同一 source 被重复派发
- 产出 `crawl_source` 任务给 runtime 自己的 Celery worker

### 3. Crawler Substrate

将旧项目中的稳定 crawler 代码迁移到 runtime：

- `BaseCrawler`
- `RSSCrawler`
- `WebCrawler`
- `APICrawler`
- `PDFCrawler`

迁移时保持行为一致，但引用、配置和 model 都改为 `policy_runtime` 自己的实现。

### 4. Ingest and Normalize

新增 runtime-native ingest service：

- 原始抓取结果先写 `runtime_raw_contents`
- 再做最小文章清洗与标准化
- 输出到 `runtime_articles`

本阶段只做文章层，不进入事件抽取层。

### 5. App Entrypoints

新增或改造以下入口：

- CLI: `policy-runtime crawl-dispatch`
- CLI: `policy-runtime crawl-source <source>`
- Worker task: `policy_runtime.runtime.operations.crawl_dispatch`
- Worker task: `policy_runtime.runtime.operations.crawl_source`
- Beat: 定时调度 runtime 自己的 crawl dispatch

## Migration Plan

### Phase 1

先建立 runtime-native schema、表模型、Alembic migration、source repository、scheduler、dispatch、crawl run tracking。

验收标准：

- `policy-runtime crawl-dispatch` 不再 import 旧项目
- 能正确识别 due source 并派发 runtime 自己的 crawl task

### Phase 2

迁移 crawler substrate 与最小抓取执行链路，支持单源独立抓取。

验收标准：

- `policy-runtime crawl-source <source>` 能完成一次 runtime-native 抓取
- 结果落到 `policy_runtime.runtime_raw_contents`

### Phase 3

接入 article normalize，形成 `raw -> article` 闭环，并将 CLI / worker / beat 全部稳定化。

验收标准：

- `runtime_articles` 正常产出
- beat 周期性驱动新链路

## Error Handling

- 调度防重失败时返回可审计的 lease 冲突结果，不隐式吞掉
- 单源抓取失败时写 `runtime_crawl_runs`、`runtime_sources.last_crawl_error`
- 网络失败、超时、HTTP 错误需要保留 crawler 级别的错误分类和重试信息
- raw ingest 去重命中时不视为失败，但需要更新 crawl run 统计

## Testing Strategy

### Unit Tests

- due 判定逻辑
- dispatch lease 获取与重复派发拦截
- crawl run 状态流转
- raw ingest 去重
- article normalize 最小路径

### Integration Tests

- CLI `crawl-dispatch`
- CLI `crawl-source`
- worker task `crawl_dispatch`
- worker task `crawl_source`
- runtime-native source -> raw -> article 最小回归样本

### Regression Guardrails

- 验证新的 crawl path 不再 import `policy_insight.*`
- 验证新 migration 只创建 `policy_runtime` schema 下的 runtime-owned 表

## Success Criteria

以下条件同时满足，视为本子项目完成：

1. runtime 抓取主链路不再依赖 `LegacyOperationsAdapter`
2. runtime 拥有独立 `policy_runtime` schema 抓取表
3. runtime 可独立完成 `source -> raw -> article` 抓取闭环
4. runtime 的 CLI、worker、beat 都能驱动这条链路

