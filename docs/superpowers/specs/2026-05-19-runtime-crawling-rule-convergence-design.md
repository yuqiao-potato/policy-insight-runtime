# Runtime爬虫规则收敛设计

## 背景

当前 `policy-insight-runtime` 已经具备 runtime-native 的 `source -> crawl run -> raw content -> article` 基础链路，也已经完成了 RSS、web crawler、API provider、Bitable、latest push 等基础设施收口。但是，从最近几轮真实抓取、问答回放和新闻抽查来看，runtime 当前的爬虫系统仍然存在明显的“规则声明已迁入、规则执行未迁入”问题。

典型现象包括：

- `The Guardian Nigeria` 被抓成 homepage，而不是具体新闻页
- `National Assembly of Nigeria` 被抓成列表页，而不是具体法案/新闻页
- `FCT Lottery Regulatory Office` 的静态政策页被当作“最新新闻”
- `MediaStack Nigeria Gambling Monitor` 混入厨师比赛、田径比赛等泛尼日利亚新闻
- “最近新闻”查询默认把 `created_at` 当成发布时间回退使用，导致抓取时间冒充内容发布时间

这些问题说明：新 runtime 目前已经继承了大量旧项目 `crawl_config` 字段与 seed vocabulary，但尚未继承旧项目真正成熟的 crawler rule engine、cleaning、relevance filtering、source validation 和 serving semantics。

本设计的目标，是在不回退旧 runtime 顶层身份的前提下，把旧项目已经验证过的抓取规则能力收敛到新 runtime 内部，使 `policy-insight-runtime` 成为唯一对外 control plane，同时具备可解释、可回归、可灰度的高质量抓取底座。

## 目标

- 保持 `policy-insight-runtime` 继续作为唯一对外 control plane
- 把旧项目中稳定的 crawler rule engine、source validation、cleaning、relevance filtering、diagnostics 收敛进新 runtime
- source seed 不再只是“规则字段集合”，而要真正被 crawler 执行
- 对外 recent query、briefing、news QA 默认只基于“真实 article + 真实发布时间 + is_relevant=true”
- 每条抓取结果都能回答三个问题：
  - 为什么被抓到
  - 为什么被保留
  - 为什么被用于对外展示

## 非目标

- 不恢复旧项目的 `skills.md -> planner -> executor` 顶层运行身份
- 不让旧项目重新成为对外 QA 主路径
- 不在本次设计里重做数据库大改版
- 不在本次设计里引入 LLM 参与抓取规则判断
- 不在本次设计里处理知识抽取、Tier-1/Tier-2 analysis 的重构细节

## 当前审计结论

### 1. 规则字段已迁入，但规则执行没有迁入

新 runtime 的 `default_sources.json` 已经包含大量旧项目规则字段，包括：

- `list_page_urls`
- `article_link_selector`
- `url_allow_patterns`
- `url_deny_patterns`
- `required_terms`
- `required_all_terms`
- `country_terms`
- `blocked_terms`
- `recent_urls_limit`
- `use_curl_fallback`
- `verify_tls`
- `use_playwright`

但当前 runtime 的 crawler 实现大多没有真正执行这些字段。

### 2. Web crawler 只抓入口，不做文章发现

当前 runtime `WebCrawler` 只执行：

- 优先使用 `article_urls`
- 否则抓 `entrypoint_url`
- 直接把整页写入 `RuntimeArticleModel`

它不会：

- 使用 `list_page_urls`
- 使用 `article_link_selector`
- 用 `url_allow_patterns / url_deny_patterns` 过滤候选链接
- 用 `required_terms` 过滤候选链接或正文
- 用 `recent_urls_limit` 做稳定去重

这就是 homepage、栏目页、静态政策页被当成“文章”的直接原因。

### 3. RSS / API crawler 缺少后置相关性过滤

当前 runtime：

- RSS 基本上把 feed entry 原样写入
- API 基本上把 provider 返回项原样写入

没有完整执行：

- `required_terms`
- `required_all_terms`
- `country_terms`
- `blocked_terms`
- `url_allow_patterns`
- `url_deny_patterns`
- `recent_urls_limit`

这就是泛国家新闻、体育、娱乐新闻混入监控结果的直接原因。

### 4. Ingest 层没有真实 relevance gate

当前 `ingest_crawl_item()` 负责的是：

- raw content 去重
- article row 创建
- clean_text 基础抽取

但它不会：

- 给文章打真实 relevance 判断
- 写入解释性 `relevance_label`
- 记录 rule-based reason codes

因此现在库里的 `is_relevant` 几乎只是默认值，并不代表真正审过。

### 5. Source config 缺少 schema validation

旧项目对 source config 有较完整的合法性校验，例如：

- `api` source 必须有 `api_provider`
- `api` source 必须至少有 `query` 或 `keywords`
- `list_page_urls` 存在时必须有 `article_link_selector`

当前 runtime bootstrap 只是把 seed JSON 写入数据库，没有对应 validator。这样会导致：

- 配置错误只能在运行时暴露
- 错误 source 可以静默进入生产
- 同一类 source 行为不一致时难以诊断

### 6. 对外 recent query 语义错误

当前很多 operator-facing 查询实际上按：

- `coalesce(published_at, created_at)` 倒序

这会把：

- homepage
- list page
- 静态政策页
- 当天新抓到但并不新的文章

都顶到“最近新闻”前列。

这不是排序小 bug，而是 serving contract 定义错误。

## 旧项目可复用能力审计

### 建议复用的旧能力

旧项目中成熟且建议迁入 runtime 的能力包括：

- `source schema validation`
- `web list-page discovery + article URL extraction`
- `rss post-filter engine`
- `api post-filter engine`
- `curl / playwright / TLS fallback strategy`
- `cleaning / extraction`
- `source diagnostics`
- `recent_urls` 去重与 crawl_state 语义

这些能力已经在旧项目里积累过大量 source-specific 实战经验，直接重写会重复踩坑。

### 不建议复用的旧能力

不建议复用旧项目以下内容：

- 旧 runtime 顶层调度身份
- 旧 QA 主路由
- 旧 agent / skill selection 顶层编排
- 对外多分叉问答主链路

这些都不符合当前 runtime 的产品方向。

## 目标态架构

目标态采用“新 control plane + 收敛后的 runtime crawler substrate”模式。

### 1. Source Contract Layer

职责：

- 定义 source config 的结构契约
- 在 seed bootstrap、后台 source CRUD、CLI 导入时统一校验
- 在错误进入运行链路前拦截

要求：

- 复用旧项目的字段约束语义
- runtime 内部维护自己的 validator 模块
- 任何不合法 source 一律失败，不允许静默降级

核心校验示例：

- `rss` 必须有 `feed_url`
- `api` 必须有 `api_provider`
- `api` 必须有 `query` 或 `keywords`
- `list_page_urls` 存在时必须有 `article_link_selector`
- `pdf` 必须有 `entrypoint_url` 或 `pdf_urls`

### 2. Discovery Layer

职责：

- 从 source 中发现候选 article URL 或 feed/API item
- 不在 discovery 阶段直接决定是否对外展示

按 source 类型分：

- `web`
  - 从 `list_page_urls` 抓列表页
  - 用 `article_link_selector` 抽候选链接
  - 用 `url_allow_patterns / url_deny_patterns / required_terms` 做第一轮过滤
- `rss`
  - 从 feed entry 中提取标题、摘要、链接、时间
  - 做 entry 级第一轮过滤
- `api`
  - 先按 provider query 获取较宽候选集合
  - 统一转换为 normalized item，再做本地过滤
- `pdf`
  - 保持 pdf URL 候选集合机制

### 3. Fetch Layer

职责：

- 对 discovery 产出的候选对象抓正文或补齐原文 HTML
- 提供网络鲁棒性与 fallback 策略

要求：

- 支持 `verify_tls`
- 支持 `request_headers`
- 支持 `use_curl_fallback`
- 支持 `use_playwright`
- 支持条件请求、最近 URL 去重和 challenge 识别

### 4. Cleaning Layer

职责：

- 从 HTML / feed entry / API item 中抽取真正的文章级字段

包括：

- `title`
- `clean_text`
- `author`
- `published_at`
- `structured metadata`
- `source-specific cleaned body`

要求：

- 复用旧项目的 selector、meta、JSON-LD、fallback 提取逻辑
- 区分“正文为空”“只抓到列表页”“结构化时间缺失”等不同失败模式

### 5. Relevance Gate

职责：

- 用规则引擎决定候选内容是否可进入 publishable article 集合

规则包含：

- `required_terms`
- `required_all_terms`
- `country_terms`
- `blocked_terms`
- `url_allow_patterns`
- `url_deny_patterns`
- `strict_country_focus`

输出必须包含：

- `is_relevant`
- `relevance_label`
- `relevance_reason_codes`
- `matched_required_terms`
- `matched_blocked_terms`

### 6. Persistence Layer

职责：

- 明确区分“抓到的东西”和“可展示的文章”

建议逻辑模型：

- `raw_candidate`
  - 原始抓取页面或 API item
- `clean_article`
  - 清洗后的 article 结构
- `relevance_decision`
  - 规则判定和 reason codes
- `crawl_state`
  - recent urls、last published、etag、not modified、conditions

如果短期不新增表，也至少要扩展现有 `RuntimeArticleModel` 的元数据字段，保证可以解释判定结果。

### 7. Serving Layer

职责：

- 为问答、简报、latest push、运营抽查提供统一的“可对外内容集合”

默认 serving contract：

- `document_kind = article`
- `is_relevant = true`
- `published_at is not null`
- `list_page/homepage/static page` 默认不参与 recent news

如果必须降级使用抓取时间，必须显式标记：

- `time_semantics = crawled_at_fallback`

不能再把它当作内容发布时间直接展示。

## 与旧项目的复用边界

### 复用范围

本次建议复用旧项目的“业务底座能力”，而不是顶层身份：

- source schema validation
- web discovery rule engine
- rss filtering engine
- api filtering engine
- cleaning/extraction
- diagnostics/recent-url semantics

### 不复用范围

- 旧项目 QA 对外主路由
- 旧顶层 runtime 身份
- 旧 planner / executor 作为运行主入口

### 复用方式

推荐顺序：

1. 先迁代码进入 runtime 内部模块
2. 再统一改 runtime import 和 contracts
3. 过渡期必要时允许 adapter 包装
4. 最终移除双身份依赖

原则是：

- 最大复用规则底座
- 最小复用旧 runtime 身份

## 方案选型

### 方案 A：全量搬旧 crawler engine

优点：

- 收敛速度快
- 最接近旧项目行为

缺点：

- 容易把旧 runtime 耦合带回来
- 新项目边界会被污染

### 方案 B：完全重写 runtime crawler engine

优点：

- 边界最干净
- 模块命名和契约完全统一

缺点：

- 周期最长
- 风险最高
- 容易重复踩旧坑

### 方案 C：混合收敛方案

优点：

- 保留新 runtime 身份
- 复用旧项目成熟规则逻辑
- 风险和工期最平衡

缺点：

- 需要做一轮模块切片与适配

### 推荐

推荐采用方案 C。

原则是：

- 新 runtime 保留 control plane
- 旧 crawler 规则逻辑作为 substrate 迁入
- 不恢复旧 runtime 的对外身份

## 分阶段落地计划

### Phase 0：查询口径止血

目标：

- 先阻止对外 recent query 继续返回 homepage、列表页、无发布时间内容

动作：

- recent news 查询只看 `is_relevant=true`
- 默认要求 `published_at is not null`
- 新增 `document_kind` 或最小等价判定
- 明确区分 `published_at` 与 `created_at`

收益：

- 先修正用户看见的“最近新闻”结果

### Phase 1：Source Contract 收敛

目标：

- 把旧项目 source schema validation 迁进 runtime

动作：

- 新增 runtime source validator
- bootstrap 时执行
- CLI/后台写 source 时执行
- 对现有 seed 做一次 consistency audit

收益：

- 错误 source 不再静默进入生产

### Phase 2：Web Discovery Engine 迁入

目标：

- 不再把 homepage/list page 当 article

动作：

- 迁入 `list_page_urls + article_link_selector` 发现机制
- 迁入 `url_allow_patterns / url_deny_patterns`
- 迁入 `recent_urls_limit`
- 保留 curl/playwright fallback

收益：

- 解决最显眼的 homepage/list page 问题

### Phase 3：RSS / API Filtering 收敛

目标：

- 让 RSS/API 真正执行 seed 规则

动作：

- 迁入 `required_terms`
- 迁入 `required_all_terms`
- 迁入 `country_terms`
- 迁入 `blocked_terms`
- 迁入 strict country focus

收益：

- 杜绝体育/娱乐/泛国家新闻混入监控结果

### Phase 4：Cleaning / Extraction 收敛

目标：

- 提升 `published_at / title / author / clean_text` 质量

动作：

- 迁入 source-specific selectors
- 迁入 JSON-LD/meta 时间提取
- 增加 cleaning diagnostics

收益：

- 对外展示的 article 质量更稳定

### Phase 5：Diagnostics / Replay / Release Gate

目标：

- 把抓取系统变成可解释、可灰度、可回归的底座

动作：

- source diagnostics 页面或 CLI
- replay 某 source / 某 run / 某 article
- 规则命中 reason codes 可视化
- 灰度前 capability matrix 和固定回归源集

收益：

- 后续排障成本显著下降

## 验收标准

### 功能验收

- `web` source 不再把 homepage/list page 直接当 article
- `rss/api` source 会执行 rule-based relevance filter
- `api` source 不再把明显不相关新闻混入监控结果
- `published_at` 缺失内容不会默认作为 recent news 对外展示

### 工程验收

- 所有 source seed 都经过 schema validation
- 每条 rejected item 都能说明 reason code
- 每类 crawler 都有最小回归测试和真实样本回归
- diagnostics 可回答“为什么抓到 / 为什么没抓到 / 为什么被拒绝”

### 产品验收

- 运营抽查某国最近 10 条新闻时，不再出现 homepage、列表页、体育娱乐噪声
- 问答、briefing、latest push 看到的证据源与 recent news 一致

## 测试方案

### 单元测试

- source schema validation tests
- web discovery tests
- rss relevance filter tests
- api relevance filter tests
- cleaning extraction tests
- recent query serving contract tests

### 集成测试

- `crawler -> ingest -> article -> recent query`
- 真实 seed 样本回归
- provider-specific payload compatibility tests

### 真人灰度测试

- 每个国家固定 3-5 个 source
- 每类 source 至少一个：
  - official regulator
  - parliament/government
  - media
  - api aggregator
- 抽查三类问题：
  - homepage/list page
  - irrelevant article leakage
  - wrong time semantics

## 排期建议

### P0：1-2 天

- recent query 口径修正
- source schema validation 补齐

### P1：3-5 天

- web discovery engine 迁入
- rss/api relevance filtering 迁入

### P2：3-4 天

- cleaning/extraction 收敛
- diagnostics 和 replay 补齐

### P3：2-3 天

- 真人灰度
- 固定回归样本
- release gate 文档化

总计建议排期：

- 快速可见改善：`2` 天内
- 爬虫规则主闭环收敛：`1` 到 `1.5` 周
- 带灰度和运维闭环的稳定上线：`约 2` 周

## 默认决策

- 默认采用“混合收敛方案”
- 默认迁规则底座，不迁旧 runtime 顶层身份
- 默认 operator-facing recent query 只展示 publishable article
- 默认 relevance 以规则引擎为主，不让 LLM 参与抓取阶段判断

## 风险与注意事项

- 旧项目模块迁入时要避免顺手带入 QA/runtime 顶层依赖
- source-specific selector 行为回归需要真实样本验证，不能只靠单测
- 某些 source 规则过宽时，配置本身也要收窄，不能只靠代码补救
- `trust_env=False` 这类网络策略要做成 crawler-level config，而不是永久硬编码全局行为

## 建议的下一步

完成本设计后，下一步应立即进入实现计划编写，按以下顺序执行：

1. 先写 `Phase 0 + Phase 1` 的实施计划
2. 落 recent query 口径修正与 source validator
3. 再进入 `web/rss/api` 规则引擎迁移

