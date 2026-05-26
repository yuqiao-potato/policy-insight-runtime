# QA 链路接入“日报发送意图”设计

## 背景

当前 `policy-insight-runtime` 里，用户如果在群聊或私聊中直接对 agent 说“发一下今日简报”，这条消息会先进入主路由 LLM，被理解成一条 `briefing/latest` 类问答，再进入 `evidence_answer` 路径。由于该问题缺少明确国家、机构或时间范围，最终返回的是一条 `abstain` 风格的 `QA问答` 卡片，而不会触发真实日报发送。

但系统内部其实已经具备一条独立的“每日简报发送”能力：`generate_runtime_latest_push()` 会收集近 24 小时高信号事件，生成标题为“每日简报”的群卡片，并通过 `NotificationService.send_notification()` 发到默认群目标。这条链路当前可被 CLI、任务调度或 worker 调用，但还没有被 QA 控制面直接调起。

本设计的目标，是在不破坏现有 `LLM intent understanding -> boundary enforcement -> executor` 主结构的前提下，为 QA 链路增加一个新的主动执行类意图：`日报发送意图`。用户说“发一下今日简报”时，agent 不再把它当成普通问答，而是识别为一次真实的 runtime 操作，请求系统立即向默认日报群发送当日简报，并在当前会话里返回一张执行结果卡片。

## 目标

- 让“发一下今日简报 / 把今天日报推到群里 / 现在发每日简报”等表达，进入新的日报发送执行链路。
- 保持总体控制面不变：仍然先由 LLM 做 intent understanding，再做 boundary enforcement，再进入 executor。
- 最大化复用现有日报生成与发送能力，不重复实现简报正文逻辑。
- 发送目标先固定为默认日报群，不在本轮支持用户在问句中指定目标群。
- 群日报发送后，当前提问者收到的是“执行回执”卡片，而不是私聊签收提醒。

## 非目标

- 不在本轮重做“每日简报”正文模板。
- 不在本轮开放“指定国家生成日报”的 QA 参数化能力。
- 不在本轮开放“指定群发送日报”的 QA 参数化能力。
- 不在本轮把日报发送改成审批流、确认流或多步对话流。
- 不在本轮改变“重要通知私聊签收”机制；日报发送仍不要求签收。

## 方案选型

本次采用以下方案：

1. 由主路由 LLM 新增识别一种结构化意图：`daily_briefing_dispatch`
2. control plane 新增一个日报发送 executor 分支
3. executor 直接复用 `generate_runtime_latest_push()` 完成真实发送
4. QA 链路返回一张“执行回执”卡片，用于告知是否发送成功

不采用以下方案：

- 不采用纯关键词直连任务的方案，因为这会削弱当前已经确定的“LLM 优先做意图理解”的控制面目标。
- 不把发送逻辑塞进 `evidence_answer` 或 `capability_intro` 内部做特判，因为这会污染问答 executor 的职责边界。

## 设计总览

### 1. 新增路由意图

在主路由 schema 中新增：

- `decision_type = daily_briefing_dispatch`
- `resolved_domain = runtime_operation`
- `answer_mode = none`
- `data_surface = latest_push_dispatch`

这代表：

- 它不是问答型 evidence 路径
- 它是一个“主动执行 runtime 操作”的意图
- 输出结果仍然通过 `RuntimeResult` 返回，但语义是执行反馈而非知识回答

### 2. LLM-first 路由，guardrail 兜底

主路由 prompt 需要显式教给 LLM：

- “发一下今日简报”
- “把今天日报推到群里”
- “现在发每日简报”

这类表达属于 `daily_briefing_dispatch`，而不是 `evidence_answer`。

同时保留一层轻量 guardrail 兜底：

- 当 query 同时命中发送类动词，如“发 / 发送 / 推送 / 推一下”
- 且命中日报类名词，如“今日简报 / 每日简报 / 日报”
- 如果 LLM 误判成 `evidence_answer`、`capability_intro` 或 `abstain`
- 则在 router service 中纠正为 `daily_briefing_dispatch`

guardrail 的角色只是降低明显漂移概率，不替代 LLM 主判。

### 3. boundary enforcement 保持原结构

`daily_briefing_dispatch` 仍走统一 boundary enforcement。

预期行为：

- 这类请求默认是 `allow`
- 如果 query 同时夹带敏感技术内容，例如要求暴露 token、群 ID、回调细节等，仍应落入 `sensitive_refusal`
- 如果未来出现超出支持范围的发送型请求，例如“给我发天气日报”，则应由路由层或 boundary 层继续拦住

本轮不新增专门的日报发送 boundary 类型，继续沿用当前 `allow / sensitive_refusal / abstain` 三段式模型。

### 4. executor 设计

新增一个独立 executor，例如：

- `execute_daily_briefing_dispatch()`

职责只做三件事：

1. 调用现有 `generate_runtime_latest_push(chat_id=None, countries=None, scan_limit=500)`
2. 将结果转换成统一 `RuntimeResult`
3. 为飞书群聊/私聊场景补一张 `QA问答` 风格的执行回执卡片

该 executor 不负责：

- 自己检索事件
- 自己拼日报内容
- 自己决定群目标
- 自己发私聊签收

这些继续完全复用已有 latest push 能力。

### 5. 发送目标规则

日报发送意图命中后，发送目标统一为默认日报群：

- 优先读取 `notification_group_default_targets`
- 若为空，则回退到 `notification_default_targets` 中以 `oc_` 开头的群目标
- 若仍为空，则返回明确失败结果，不做 silent fail

本轮不支持：

- 在问句里指定任意 chat_id
- 从 QA 链路传入新群目标
- 对不同会话上下文做不同群路由

这样可以避免误发，也与现有 `_resolve_latest_push_targets()` 行为一致。

## 执行回执设计

这里的“回执”是 `执行回执`，不是 `通知签收`。

### 执行回执

当用户说“发一下今日简报”后，QA 链路在当前会话里返回一张结果卡片，用于说明这次发送动作是否成功执行。它服务的是“操作反馈”，不是“消息确认闭环”。

执行回执至少应包含：

- 执行结果：已触发发送 / 发送失败
- 目标群数量
- 本次生成 item 数
- 生成时间
- 消息 ID 或 response ref

### 非签收

日报本身发到群里后：

- 不要求群成员点确认
- 不创建私聊签收动作
- 不触发 reminder / TTL 机制

即使日报正文为空高信号事件，只要系统成功生成了“安静日简报”或“数据异常简报”，也应视为发送成功，并在执行回执里说明本次简报类型。

## 成功与失败语义

### 成功

只要 `generate_runtime_latest_push()` 成功返回且至少完成一次群消息投递，就视为成功。

成功回执中可区分三种内容态：

1. `recent_items > 0`
   代表成功发送了含新增高信号事件的日报
2. `recent_items = 0` 但存在观察窗口项
   代表成功发送了安静日简报
3. 无可用事件证据
   代表成功发送了数据异常提示版简报

这三种都属于“发送成功”，只是内容类型不同。

### 失败

以下情况属于执行失败：

- 未配置默认日报群
- latest push 生成链路抛异常
- NotificationService 发送异常
- 返回结构缺少关键字段，无法判断是否投递成功

失败时，QA 链路仍返回结构化执行回执，但结论为发送失败，并尽量提供可读错误原因。

## 对现有模块的改动点

### router contracts / schema

需要放开新的：

- `DecisionType.daily_briefing_dispatch`
- `ResolvedDomain.runtime_operation`

并保持非 evidence 类型仍然只能使用 `answer_mode=none`。

### master router prompt

需要在系统提示中新增：

- 新 decision_type
- 新 resolved_domain
- 新 routing rule
- 至少一条日报发送示例

### router guardrail

新增一个发送意图 guardrail，用于把明显的日报发送请求从误判结果纠正回来。

### control plane

`run_query()` 中新增 `daily_briefing_dispatch` 分支：

- 调用日报发送 executor
- 生成 trace
- 统一走飞书卡片装饰

### executor

新增日报发送 executor，并将最新推送结果映射成 `RuntimeResult`。

### QA card presentation

沿用当前 `QA问答` 卡片框架，但新增一种更偏执行反馈的内容模板。

建议标签格式：

- `Dispatch` `每日简报`

建议正文区块：

- 执行结果
- 发送目标
- 生成摘要
- 消息引用

## 测试策略

本改动必须采用 TDD。

### 1. 路由测试

新增测试覆盖：

- `发一下今日简报` -> `daily_briefing_dispatch`
- `把今天日报推到群里` -> `daily_briefing_dispatch`
- 问“今日有哪些博彩动态”仍然是 `evidence_answer`，防止把普通 briefing 误判成 dispatch

### 2. guardrail 测试

新增测试覆盖：

- 当 LLM 返回 `evidence_answer`，但 query 明显是“发送日报”表达时，被纠正为 `daily_briefing_dispatch`
- 普通“日报内容问答”不被 guardrail 误伤

### 3. control plane 测试

新增测试覆盖：

- 命中 dispatch 意图时调用日报发送 executor
- 成功时返回非空执行回执 answer 与 card payload
- 失败时返回结构化失败说明，而不是 `abstain`

### 4. executor 测试

新增测试覆盖：

- 复用 `generate_runtime_latest_push()`
- 成功结果能映射出 `sent / item_count / generated_at / target_ids`
- 未配置默认群时报明确失败
- 发送异常时报明确失败

### 5. API 测试

新增 `/runtime/query` 测试：

- POST `发一下今日简报`
- 返回 trace 中的 `decision_type=daily_briefing_dispatch`
- 返回 card payload 标题仍为 `QA问答`

## 风险与约束

### 风险 1：LLM 误判

即使加了 prompt，LLM 仍可能把部分“日报发送”表达看成普通 briefing。这个风险由 guardrail 降低，但不可能完全消除。

### 风险 2：发送型与问答型语义混淆

“今天日报是什么”与“发一下今天日报”只差一个动词，guardrail 必须只在发送语义足够明确时触发，避免误把问答请求执行成真实发送。

### 风险 3：重复发送

用户在群里多次重复说“发一下今日简报”，会真实多次发送。本轮不做去重、冷却时间或审批确认，因为你已明确要求命中即发。

## 默认口径

- 日报发送意图命中后立即真实发送，不需要二次确认
- 发送目标只用默认群配置
- 不做私聊签收
- QA 链路只返回执行回执
- 仍坚持 `LLM intent understanding -> boundary enforcement -> executor` 主结构

## 验收标准

满足以下条件视为本轮完成：

1. 在群聊或私聊中说“发一下今日简报”，不再返回 `abstain`
2. 路由 trace 显示新的 `daily_briefing_dispatch` 决策类型
3. 系统会真实调用日报发送链路，把“每日简报”发到默认日报群
4. 当前提问者收到的是执行回执卡片，而不是签收卡片
5. 普通“今日发生了什么”类问答仍保持原有 briefing 行为，不被误路由到 dispatch
