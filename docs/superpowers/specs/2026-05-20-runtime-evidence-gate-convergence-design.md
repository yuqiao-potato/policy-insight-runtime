# Runtime Evidence Gate 收口设计

## 背景

当前 `policy-insight-runtime` 在“抓取入库”和“对外问答”之间，已经形成了一条新的 runtime 主链路，但仍存在三类会直接影响上线质量的收口问题：

1. `duplicate` 分支可能绕过最新的 article hard gate。
2. legacy 数据桥接依赖 URL 归一化匹配，存在一对多或不稳定命中的风险。
3. `recent/latest + country` 的 fallback 过宽，容易把“没找到用户问的内容”退化成“返回该国别的最近新闻”，带来漂移。

这三个问题的共同本质不是“单点 bug”，而是“证据准入、证据桥接、证据退化”三层规则还没有收敛成同一套语义。只要三层语义不一致，就会继续出现：

- 被 ingest 挡住的内容，可能被 duplicate 补建回来。
- 旧库桥接出来的内容，可能在上游是重复的、在下游又被二次去重。
- 用户问的是具体事实，系统却因为 fallback 退化成泛新闻回答。

## 目标

- 建立单一、确定性的“证据级文章准入语义”。
- 保留 `runtime_raw_contents` 作为抓取痕迹层，不丢失调试和追溯能力。
- 保证 `runtime_articles` 是唯一对外证据文章层。
- 保证 legacy 桥接只把“确定可用”的文章暴露给问答链路。
- 保证 `recent/latest` fallback 只在“泛问”下触发，不再污染具体问答。

## 非目标

- 不回退到旧项目的 `selected_skill -> executor` 顶层 runtime 身份。
- 不重做整套数据库 schema。
- 不在本次设计里引入新的 LLM 判定抓取质量。
- 不一次性废弃 legacy 数据面；本次只做桥接收紧。

## 方案对比

### 方案 1：继续保留多层兜底，分别补丁

做法：

- 继续在 ingest、legacy bridge、answer pipeline 各自补规则。
- 出现脏数据或漂移时，再在对应层补新判断。

优点：

- 改动小，局部见效快。

缺点：

- 同一条内容在不同层会被不同标准处理。
- 规则越补越散，后续排障成本持续上升。
- 很容易再次出现“上游挡住、下游绕回”的情况。

结论：

- 不推荐。

### 方案 2：以 `runtime_articles` 为唯一证据准入面

做法：

- `runtime_raw_contents` 保留全部抓取痕迹。
- 只有通过准入门槛的内容才进入 `runtime_articles`。
- legacy bridge 和 retrieval 只能消费 `runtime_articles`。
- duplicate、fallback、dedup 都围绕这一层收敛。

优点：

- 证据边界清晰。
- 上游和下游使用同一语义。
- 最符合“宁可少答，也不要脏答”的上线目标。

缺点：

- 需要同步改 ingest、legacy bridge、repository 检索策略。

结论：

- 推荐采用。

### 方案 3：彻底切为 runtime-only，废弃 legacy bridge

做法：

- 所有问答只读 runtime 原生事件与文章，不再桥接旧库。

优点：

- 结构最纯。

缺点：

- 迁移面太大。
- 当前数据沉淀和产品链路还没完全 ready。

结论：

- 暂不采用。

## 最终决策

采用方案 2，核心原则是：

- `runtime_raw_contents` 是痕迹层。
- `runtime_articles` 是唯一证据文章层。
- legacy bridge 只允许把 runtime 已确认的文章带入旧库查询结果。
- `recent/latest` fallback 只能服务“泛问”，不能服务“具体问”。

## 目标态设计

### 1. 文章准入单一真相

新增并统一使用一个确定性规则：

- `should_materialize_runtime_article(...)`

它是 article 物化的唯一准入判断，输入至少包括：

- `source_semantic_class`
- `relevance`
- `published_at_present`

规则：

1. `source_semantic_class` 必须是 `event_news`
2. `published_at` 必须存在
3. `relevance.is_relevant` 必须为 `true`
4. `relevance_label` 不能属于硬拒绝集合

硬拒绝集合至少包括：

- `homepage`
- `list_page`
- `static_reference_page`
- `blocked_terms`
- `missing_required_terms`
- `missing_published_at`
- `non_daily_insight`

### 2. duplicate 路径不得绕过准入

当前 duplicate 分支的问题是：

- 它会在缺失 article 时尝试“补建 article”
- 且补建时没有完整复用 source 规则和原始判定结果
- 最终可能把本该被挡掉的内容重新放进 `runtime_articles`

目标态规则：

1. duplicate 分支不再自行重算一套宽松判定
2. duplicate 分支只允许：
   - 回填缺失的 `published_at`
   - 返回已有 article
   - 或明确返回“raw 已存在，但 article 不应物化”
3. 如果一条 raw 过去因为 hard gate 没有 article，那么后续 duplicate 也不能补建 article，除非显式触发受控 repair/rebuild

结论：

- “是否能进入 article 层”只能由首次 ingest 的统一门控或显式 repair 流程决定
- duplicate 只是幂等去重，不是第二条准入通道

### 3. legacy bridge 收紧为确定性桥接

当前桥接逻辑通过归一化 URL 将旧库 `raw_contents` 关联到 runtime 的 `runtime_raw_contents/runtime_articles`。这能快速打通，但有两个问题：

- 不是严格唯一键
- 一旦同 URL 出现多条 runtime raw/article，SQL join 会放大为重复结果

目标态分两步：

#### 短期

- 保留 URL 归一化桥接
- 但桥接时必须收敛为单条确定记录
- 规则优先级建议为：
  1. `runtime_articles.published_at` 最新
  2. 若相同，再按 `runtime_raw_contents.collected_at` 最新
  3. 若仍相同，再按主键稳定排序

这样 legacy 查询看到的是“每个 legacy article 最多桥到一条 runtime article”

#### 中期

- 增加显式 bridge 映射能力
- 不再依赖 URL 猜配对

本次实施只做短期收口，不扩展 schema。

### 4. retrieval fallback 只服务泛问

当前 `recent/latest + country` fallback 在主检索无结果时会退化成“该国最近事件”。  
这对“最近有什么动态”有帮助，但会伤害具体问答的准确性。

目标态按问题类型区分：

#### 允许 fallback 的问题

- “尼日利亚最近有什么新闻”
- “坦桑尼亚最近有哪些博彩动态”
- “乌干达最新监管动向是什么”

这类问题的意图是“给我看最近值得关注的内容”，即使 query term 命中弱，也可以退回国家级 recent list。

#### 不允许 fallback 的问题

- “这条动态的核心事实是什么”
- “围绕某法案，可以归纳出什么知识结论”
- “某机构发布了什么具体要求”
- “某事件对牌照有什么影响”

这类问题具有明确 referent 或明确主题约束。主检索没命中时，应该：

- 返回 `abstain` 或证据不足
- 不能退化成“给你该国另一条最近新闻”

实现上，fallback 触发条件要从“`time_scope + country`”升级成“`time_scope + country + generic_recent_query`”。

### 5. 去重职责边界

去重仍然需要保留两层，但职责要分开：

#### ingest 层去重

- 目标：避免重复创建 raw/article
- 键：`source_id + canonical_url + content_hash`

#### retrieval 层去重

- 目标：避免 bridge 或多源聚合后同一事件重复展示
- 键优先级：
  1. 规范化 `source_url`
  2. `event_id`
  3. `country + normalized title`

约束：

- retrieval dedup 只是展示层幂等保护
- 不能再承担“纠正错误桥接”的主职责

## 数据流变化

目标态数据流如下：

1. crawler 抓取页面
2. ingest 生成 raw content
3. 统一 hard gate 决定是否物化 article
4. legacy bridge 只桥接已物化 article
5. repository 检索返回 event rows
6. fallback 仅在 generic recent query 下触发
7. rank / slice / synthesize 基于干净证据面回答

## 测试策略

### ingest

- duplicate raw 且无 article 时，不得补建 article
- source rules 必须在主路径与 duplicate 路径一致生效
- 被 `non_daily_insight`、`missing_required_terms`、`signal_only` 挡掉的内容，只保留 raw

### legacy bridge

- 同一归一化 URL 对应多条 runtime article 时，只能稳定选中一条
- bridge 后查询结果不得因 join fan-out 出现重复

### repository fallback

- generic recent query 主检索无结果时，应触发 recent-country fallback
- referential / topic-specific query 主检索无结果时，不得 fallback

### answer pipeline

- 不得再出现“问 A，返回同国另一条 B 新闻”
- dedup 后 top1 必须稳定

## 风险与缓解

### 风险 1：回答量下降

收紧后，一些过去“能答但不稳”的问题会转成 `abstain`。

缓解：

- 这是符合目标的有意收缩
- 先保证不漂移，再逐步补证据覆盖

### 风险 2：legacy bridge 命中量下降

桥接从宽匹配改成确定性单条后，部分历史数据可能不再命中。

缓解：

- 短期接受命中量收缩
- 后续通过显式 bridge 映射补足

### 风险 3：repair 场景复杂化

被 reject 的 raw 后续若想重新进入 article，需要明确 repair/rebuild 策略。

缓解：

- 本次先禁止 duplicate 自动补建
- 后续如确有需要，再设计显式 repair CLI，而不是留隐式旁路

## 上线前验收标准

满足以下条件才算本次收口完成：

1. duplicate 分支不再绕过 hard gate
2. legacy bridge 查询在重复 URL 场景下结果稳定且不 fan-out
3. generic recent query 可以 fallback
4. referential / specific query 不再错误 fallback
5. 单轮和多轮 QA 中，“同国错跳新闻”问题显著下降
6. crawl / ingest / retrieval / answer pipeline 对应测试补齐并通过
