# Runtime 业务流程

## 1. 概览

这个 runtime 负责接收飞书群聊 / 私聊消息，先由 LLM 做意图理解，再做边界控制和结构化路由，最后进入对应的能力链路并返回答案。它还独立拥有自己的爬虫流水线，包括来源初始化、调度、抓取执行、入库和文章规范化。

## 2. 主对话流程

```mermaid
flowchart TD
  A["飞书消息"] --> B["入口校验"]
  B --> C["LLM 意图理解"]
  C --> D["结构化路由输出"]
  D --> E["边界控制"]
  E --> F{"能力路由"}
  F --> G["capability_intro"]
  F --> H["inventory_qa"]
  F --> I["ops_status"]
  F --> J["evidence_answer"]
  F --> K["evidence_answer (briefing / factual / knowledge)"]
  G --> L["答案合成"]
  H --> L
  I --> L
  J --> L
  K --> L
  L --> M["回复飞书"]
```

### 2.1 首先发生什么

1. 消息可以来自群聊、私聊、API 或 CLI。
2. 入口层会校验消息，必要时做去重，并绑定上下文。
3. LLM 先做意图理解，输出结构化路由结果。
4. 边界控制判断请求是否允许继续、是否需要 abstain，或者是否因为敏感原因拒绝。
5. 请求再进入对应的能力链路。

### 2.2 能力链路

- `capability_intro`：解释当前支持哪些能力。
- `inventory_qa`：先 tool call，再回答。
- `ops_status`：runtime 健康状态和运维状态查询。
- `evidence_answer`：检索、排序、切片并合成证据。
- `evidence_answer`：先分词抓重点，再 grep 关键词，拉取 news id，按全量或切片 prompt 交给 LLM 总结；`briefing / factual / knowledge` 只是同一条路径下的 answer mode。
- `recent fallback`：只在 generic recent query 下触发，例如“最近有什么新闻”“最近有哪些博彩动态”；对“这条动态的核心事实是什么”这类具体追问，主检索没命中时必须直接返回空或 abstain。

## 3. 爬虫流程

```mermaid
flowchart TD
  A["默认来源种子"] --> B["runtime_sources 初始化"]
  B --> C["crawl-dispatch"]
  C --> D["crawl-source worker"]
  D --> E["爬虫解析器"]
  E --> F["RSS / Web / API / PDF 爬虫"]
  F --> G["原始入库"]
  G --> H["文章规范化"]
  H --> I["runtime_articles / runtime_crawl_runs"]
  I --> J["下游证据 / 简报"]
```

### 3.1 爬虫子系统自己负责什么

- 自己的 `runtime_sources`。
- 自己的 `runtime_crawl_runs`。
- 自己的 `runtime_raw_contents`。
- 自己的 `runtime_articles`。
- 自己的 dispatch lease。

### 3.2 执行顺序

1. 将默认来源 bootstrap 到 `runtime_sources`。
2. 调度器扫描到期来源。
3. dispatch 抢占 lease 并投递 `crawl-source`。
4. worker 解析爬虫类型。
5. 爬虫抓取 RSS、网页、API 或 PDF 内容。
6. ingest 先写入 `runtime_raw_contents` 作为抓取痕迹层，再按 hard gate 决定是否物化到 `runtime_articles`。
7. 更新 run / source 状态。

### 3.3 证据准入边界

- `runtime_raw_contents`：抓取痕迹层，可以保留被拒绝物化的内容，方便追溯和排障。
- `runtime_articles`：唯一证据文章层，只接收通过 hard gate 的文章，供 retrieval、briefing 和 synthesis 使用。
- duplicate ingest 只能回填已有痕迹或返回已有 article，不能绕过 hard gate 补建 article。
- legacy bridge 只桥接已物化的 runtime article，且每个 legacy article 最多稳定桥到一条 runtime article。

## 4. 通知流程

```mermaid
flowchart TD
  A["答案或事件"] --> B["群消息"]
  B --> C["重要消息可选私聊"]
  C --> D["签收 / 提醒 / 过期循环"]
```

- 群消息不需要手动确认。
- 重要消息可以额外单独私聊给个人。
- 签收、提醒、过期都由配置项驱动。

## 5. 状态边界

### 5.1 `state`

`state` 描述的是 runtime 对象当前的生命周期状态，比如通知签收记录或爬虫运行记录。

示例：

- `pending`
- `running`
- `completed`
- `failed`

### 5.2 `status`

`status` 描述的是一个流程或运行对外可见的结果。

示例：

- `ok`
- `completed`
- `failed`
- `refused`

## 6. 重要入口

- `POST /lark/events`
- `GET /health/live`
- `GET /health/ready`
- `GET /version`
- `GET /metrics`
- `crawl-dispatch`
- `crawl-source`
- `crawl-bootstrap`

## 7. 当前目标态

- 飞书消息进入后，先由 LLM 做意图理解。
- 路由必须是结构化输出，而不是纯规则判断。
- 先做边界控制，再进入能力执行。
- 爬虫由 runtime 自己独立负责，不再依赖旧项目 runtime。
- 对外证据统一以 `runtime_articles` 为准，`runtime_raw_contents` 只承担抓取痕迹职责。
- `recent fallback` 仅适用于 generic recent query，不适用于具体 referential 问题。
- 群聊回复保持直回；重要消息可以额外分流到私聊。
