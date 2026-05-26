# Runtime 单入口 + 旧问答底座打包上线设计

## 背景

当前 `policy-insight-runtime` 已经承担新的对外控制面：

- 飞书消息入口
- intent understanding / boundary enforcement
- control plane / executor
- 通知、签收、Bitable、ops

但问答真正依赖的数据和部分操作能力仍来自旧 `policy_insight` 底座：

- `policy_insight.policy_events`
- `policy_insight.knowledge_base`
- `policy_insight.services.source_seed_service`
- `policy_insight.services.knowledge_ops_service`
- `policy_insight.services.pipeline_ops_service`

而当前仓库仍存在对本机旧项目路径的硬编码依赖，例如：

- `src/policy_runtime/infrastructure/adapters/legacy_operations.py`
- `src/policy_runtime/domains/inventory/repository.py`
- `src/policy_runtime/domains/policy_events/repository.py`

这意味着当前 `main` 虽然在本机可运行，但并不是一个可独立部署的“单仓单入口”产物。

## 目标

- 把 `policy-insight-runtime` 收敛成唯一对外服务入口。
- 将旧 `policy_insight` 问答底座以仓库内 bundled package 方式一起打包。
- 消除对 `/Users/yuqiao/policy-insight-agent/src` 这类本机绝对路径的依赖。
- 保留现有 `policy_insight` schema 作为问答事件层和知识层 SSOT。
- 上线时支持“冷启动快照 + 线上继续全量爬虫/知识重建”的混合模式。

## 非目标

- 本轮不把 `policy_events -> knowledge_base` 全链路重写成 runtime-native。
- 本轮不拆成双服务架构。
- 本轮不要求 wheel/pip 发布形态；默认以源码仓库部署。
- 本轮不清理所有旧代码，只处理上线所需的最小闭环。

## 选型

采用：

1. 单进程、单入口、单仓库部署
2. 旧 `policy_insight` 代码直接 vendoring 到当前仓库
3. `policy_runtime` 继续负责新控制面
4. `policy_insight` 继续负责旧问答底座和知识/通知补操作
5. 冷启动使用一次性 DB snapshot，后续 freshness 由线上爬虫补齐

不采用：

1. 双进程双服务部署
2. 运行时从外部目录注入旧项目源码
3. 首日完全依赖线上从零重建 `policy_events / knowledge_base`

## 最终形态

### 服务形态

- 对外只有 `policy-insight-runtime`
- 不再启动独立 `policy-insight-agent` HTTP 服务
- 旧 `policy_insight` 只作为内嵌 Python package 被 import

### 数据形态

一个 PostgreSQL，两个核心 schema：

- `policy_runtime`
  - source / crawl / raw content / runtime article / runtime state
- `policy_insight`
  - `policy_events`
  - `knowledge_base`
  - `event_sources`
  - `cleaned_articles`
  - `raw_contents`
  - `sources`
  - 以及旧知识/通知补链路依赖的关联表

### 启动顺序

1. 准备空 PostgreSQL
2. 恢复 prod-init snapshot
3. 执行 `alembic upgrade head`
4. 启动 `policy-insight-runtime`
5. 启动 worker / beat / lark-long
6. 执行 `crawl-bootstrap`
7. 执行线上全量 crawl
8. 执行 `knowledge-rebuild`
9. 执行群聊、私聊、推送、签收、Bitable 联调

## Bundled Legacy Substrate 方案

### 目录策略

将旧项目中的 `src/policy_insight` 直接 vendoring 到当前仓库的：

- `src/policy_insight/`

这是推荐路径，因为：

- Python 在源码部署时天然可 import
- 不需要再做 `sys.path` 指向外部仓库
- 与当前 `src/policy_runtime` 并列，结构最清晰

### 兼容策略

保留 runtime 的 adapter 边界，不让业务层直接散落大量 `policy_insight.*` import：

- `legacy_substrate.py` 继续负责老表读取
- `legacy_operations.py` 继续负责旧知识重建/通知 replay 调用
- `inventory/repository.py` 继续通过旧 seed service 读 source inventory

但这些模块内部不得再使用本机绝对路径。

### 代码层要求

必须移除以下硬编码行为：

1. `sys.path.append("/Users/yuqiao/policy-insight-agent/src")`
2. 直接读取 `/Users/yuqiao/policy-insight-agent/.../default_sources.json`
3. 假设部署机器存在独立旧仓库 checkout

改为：

1. 直接 import 仓库内的 `policy_insight`
2. 数据文件从 vendored package 相对路径读取
3. import 失败时给出明确错误，提示 bundled substrate 缺失

## 依赖策略

当前 runtime venv 缺少多项旧底座依赖，例如：

- `pydantic-settings`
- `qdrant-client`
- `prometheus-client`
- `structlog`
- `tenacity`
- `orjson`
- `readability-lxml`
- `pypdf`
- `playwright`

因此仅复制源码还不够，必须同步补齐运行依赖。

本轮策略：

1. 将旧底座所需依赖并入当前仓库 `pyproject.toml`
2. 以“旧底座真实 import 成功”为准做校验
3. 不为了减依赖而临时手工裁剪旧包

## 数据初始化策略

采用“混合初始化”：

1. `prod-init snapshot` 负责冷启动：
   - `policy_insight` 问答底座
   - 必要 `policy_runtime` 运行证据面
2. 线上全量 crawl 负责补最新文章
3. `knowledge-rebuild` 负责追平知识层

这比“纯线上重建”更稳，因为当前 runtime 还没有完整自产 `policy_events / knowledge_base` 的闭环。

## 验证要求

至少覆盖以下验证：

1. `policy_runtime` 可直接 import `policy_insight` 相关模块，不依赖本机外部仓库
2. `inventory`、`knowledge-rebuild`、`notification replay` 能通过 bundled package 调用
3. `prod-init` 恢复后，问答链路仍能读取 `policy_events / knowledge_base`
4. 在只保留当前仓库的情况下，主服务/worker/lark-long 可启动
5. 私聊问答、群聊问答、latest push、knowledge rebuild 的关键回归通过

## 风险

### 1. 依赖膨胀

vendoring 整个 `policy_insight` 会带来更多运行依赖，但这比“线上缺底座”风险更可控。

### 2. 双代码树长期漂移

`src/policy_insight` 被复制进来后，后续与旧仓库可能会漂移。

本轮接受这个风险，因为当前目标是先获得可独立上线的单仓产物。

### 3. 初始化快照陈旧

快照只保证冷启动基线，不保证最新数据，因此必须在恢复后立即跑线上 crawl 和 knowledge rebuild。

## 结论

本轮上线方案定为：

- `policy-insight-runtime` 作为唯一对外服务
- `policy_insight` 作为 vendored 内嵌问答底座
- `policy_insight` schema 继续承担事件层和知识层 SSOT
- 冷启动用快照
- freshness 用线上爬虫和 rebuild 追平

这是一条“先上线可用、再逐步 runtime-native 化”的务实路径。
