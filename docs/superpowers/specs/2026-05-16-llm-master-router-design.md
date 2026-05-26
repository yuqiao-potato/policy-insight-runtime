# Policy Insight Runtime LLM Master Router Design

## Summary

- 目标：将 `policy-insight-runtime` 的问答主链路从当前 `rule-first intent classifier` 重构为 `LLM-first master router`。
- 核心要求：飞书消息进入后，第一层理解必须由一个统一的 `LLM` 完成；`LLM` 输出结构化路由结果；然后由 runtime 执行硬边界裁决；最后再进入 `capability / inventory / ops / evidence-answer` 执行链路。
- 非目标：本次设计不允许继续以关键词规则分类作为主路径；规则分类只能保留为 fallback/debug，不再代表目标态。

## Problem Statement

当前 runtime 的主路由身份仍是：

`ingress -> rule classifier -> boundary -> executor`

这与要求中的目标态不一致。当前问题包括：

- 第一层意图理解不是 `LLM`，而是关键词规则。
- `sensitive_refusal / abstain` 没有被纳入统一的 master routing understanding。
- `capability / inventory / ops / evidence-answer` 的上游控制面仍然是旧式静态规则，不具备统一结构化理解能力。
- 后续如果继续沿现状修补，会不断把“当前实现”误当成“目标架构”。

## Final Target Architecture

唯一有效的目标态定义如下：

`ingress -> llm master-router -> structured route -> runtime hard boundary -> executor -> answer`

任何后续实现都必须以这个架构为准，不得回退到 `rule classifier` 作为主路径。

### End-to-End Flow

1. 飞书消息进入 runtime ingress。
2. ingress 完成回调校验、解密、去重、群聊 `@` 触发判断、私聊直达判断、文本抽取、thread 上下文抽取。
3. ingress 将标准化后的 query context 交给 `LLM master-router`。
4. `LLM master-router` 执行统一的 intent understanding，并输出严格结构化的 route result。
5. runtime 对 route result 做 schema validation 和 whitelist validation。
6. runtime 对 route result 执行 `boundary enforcement`。
7. 如果 boundary 最终裁定为 `sensitive_refusal`，直接返回拒答。
8. 如果 boundary 最终裁定为 `abstain`，直接返回 abstain。
9. 如果 boundary 允许放行，则根据 `decision_type` 分发到 `capability / inventory / ops / evidence-answer` executor。
10. executor 返回 answer / citations / card payload。
11. runtime 将结果回复到对应群聊或私聊。

## Responsibilities By Layer

### 1. Ingress Layer

Ingress 只负责输入标准化，不负责业务意图判断。

职责包括：

- 飞书 callback verification
- token/signature/encrypt 校验
- 群聊是否 `@bot`
- 私聊默认触发
- 消息去重
- message text 提取
- `thread_id / chat_id / message_id / channel_type` 提取

Ingress 不允许直接根据文本内容做 domain routing。

### 2. LLM Master Router

`LLM master-router` 是问答链路的第一层业务理解器，也是目标态中的唯一主路由入口。

职责包括：

- 理解用户问题的真实意图
- 识别问题所属域
- 决定是否是 `capability / inventory / ops / evidence-answer`
- 决定 `evidence-answer` 的 `answer_mode`
- 同时给出 `sensitive_refusal / abstain` 的边界候选判断
- 给出 focus terms / country scope / time scope 供下游检索使用

`LLM master-router` 不允许：

- 直接生成最终业务答案
- 直接绕过 runtime 进入 executor
- 输出非白名单结构
- 输出未定义的 executor name

### 3. Runtime Validation Layer

Runtime 必须对 `LLM` 输出做强约束校验。

包括：

- JSON schema validation
- enum whitelist validation
- required field completeness check
- illegal combination rejection

一旦 router 输出不合法，runtime 必须进入安全 fallback，而不能直接信任 LLM。

### 4. Boundary Enforcement Layer

`sensitive_refusal / abstain` 必须进入 master prompt 统一理解，但 runtime 保留最终硬裁决权。

最终原则：

- LLM 可以建议 `allow / sensitive_refusal / abstain`
- runtime 可以把 `allow` 收紧成 `sensitive_refusal / abstain`
- runtime 不能因为 LLM 说 `allow` 就放松敏感边界

也就是说：

- `LLM boundary candidate` 是建议
- `runtime boundary result` 才是最终生效结果

### 5. Executor Layer

Executor 只负责执行，不再承担第一层路由职责。

保留以下四个主 executor：

- `capability_intro`
- `inventory_qa`
- `ops_status_qa`
- `evidence_answer`

其中：

- `capability_intro`：回答能力范围
- `inventory_qa`：必须先 toolcall / repository lookup，再组织答案
- `ops_status_qa`：仅回答 public-safe ops 状态
- `evidence_answer`：统一承接 briefing / factual / knowledge

## Structured Routing Contract

`LLM master-router` 必须输出一个严格结构化对象，建议 contract 如下：

```json
{
  "decision_type": "capability_intro | inventory_qa | ops_status_qa | evidence_answer | sensitive_refusal | abstain",
  "resolved_domain": "capability_intro | inventory | ops_status | policy_event | sensitive_refusal",
  "answer_mode": "none | briefing | factual | knowledge",
  "boundary_candidate": "allow | sensitive_refusal | abstain",
  "data_surface": "capability_catalog | source_inventory | runtime_status | policy_events | knowledge_base | none",
  "focus_terms": ["..."],
  "country_scope": ["TZ"],
  "time_scope": "recent | latest | explicit_range | none",
  "reason_short": "short explanation",
  "confidence": 0.0
}
```

### Contract Rules

- `decision_type` 必须是白名单枚举值
- `answer_mode` 只能在 `evidence_answer` 下为 `briefing / factual / knowledge`
- `capability_intro / inventory_qa / ops_status_qa` 的 `answer_mode` 必须为 `none`
- `sensitive_refusal / abstain` 不允许进入 executor dispatch
- `focus_terms / country_scope / time_scope` 仅作为下游检索辅助，不得替代最终答案

## Master Prompt Policy

Master prompt 必须统一承载以下内容：

- intent understanding
- domain routing
- answer mode selection
- `sensitive_refusal`
- `abstain`

按你的要求，旧的“作 master prompt 分类”要收敛为：

- `abstain.md` 的规则内嵌到 master prompt
- `sensitive_refusal.md` 的规则内嵌到 master prompt
- `capability_intro.md` 的能力范围保持不变，但由 router 决定何时进入该 executor

换句话说，`abstain` 和 `sensitive_refusal` 不再是 router 之外单独漂浮的一套逻辑描述，而是 master prompt 中的统一理解内容。

## Evidence-Answer Target Flow

`evidence_answer` 是目标态下唯一的证据型问答执行路径。

原来的 `knowledge_brief` 和 `news_briefing` 目标态需要合并，不再保留两套顶层路径。

### Evidence-Answer Flow

1. `LLM master-router` 产出 `focus_terms`
2. runtime 对 focus terms 做标准化整理
3. query 到检索层，执行类似 `grep "A|B|C"` 的关键词组合检索或 repository equivalent
4. 命中 `news_id / event_id`
5. 做 `slice` 或必要时全量拼接
6. 交给下游总结器生成 `briefing / factual / knowledge`

### Mode Rules

- `briefing`：面向“最近发生了什么，值得关注什么”
- `factual`：面向“核心事实是什么”
- `knowledge`：面向“基于近期动态可归纳出什么知识结论”

目标态下，`knowledge` 不应独立走另一套路由，而应是 `evidence_answer` 的一种 answer mode。

## Group Chat And Private Chat

群聊和私聊共用同一条问答主链路，只在 ingress eligibility 上有差异：

- 私聊：默认触发
- 群聊：必须 `@bot` 才触发

一旦进入 runtime 主链路，两者必须统一走：

`LLM master-router -> boundary -> executor`

不允许为群聊和私聊维护两套不同的意图识别控制面。

## Fallback Policy

虽然目标态是 `LLM-first`，但运行时仍需要安全 fallback。

允许存在两类 fallback：

- schema/parse fallback：当 router 输出不合法时，直接进入安全的 `abstain` 或受控 debug 路径
- emergency rule fallback：仅用于开发调试或 LLM 不可用时的应急开关，不可作为默认主路径

禁止事项：

- 禁止 fallback 默默成为正式主路径
- 禁止在正常流量下继续默认走规则 classifier

## Trace Contract

trace 必须明确体现新控制面身份，建议至少包含：

- `router_source=llm`
- `router_version`
- `decision_type`
- `resolved_domain`
- `answer_mode`
- `boundary_candidate`
- `boundary_final`
- `data_surface`
- `context_used`
- `router_confidence`

trace 的目的，是确保后续再看日志时，不会把 `rule-first` 和 `LLM-first` 混为一谈。

## Required Codebase Changes

目标态对应的代码改造方向必须明确如下：

### Must Replace As Primary Path

- `runtime/intent/service.py`
  当前 rule-first classifier 不再是主实现

### Must Introduce

- 一个新的 `llm_master_router` 模块
- 一个新的 router output schema / validator
- 一个新的 master prompt contract

### Must Keep But Reposition

- `runtime/boundaries/service.py`
  从“主路由旁路逻辑”变为“LLM 之后的最终硬边界”

- `runtime/control_plane/service.py`
  改为先调用 `LLM master-router`，再做 boundary，再 dispatch executor

## Acceptance Criteria

完成目标态后，必须满足以下验收标准：

1. 任意群聊或私聊问答，第一层业务理解都来自 `LLM master-router`
2. `boundary enforcement` 始终发生在 router 之后、executor 之前
3. `sensitive_refusal / abstain` 已并入 master prompt 的统一结构化理解
4. runtime 对边界仍保留最终硬裁决权
5. 群聊与私聊共用同一条问答主链路
6. `evidence_answer` 成为唯一证据型问答主路径
7. 旧关键词 rule classifier 不再是默认主路径

## Non-Goals

以下内容不属于本设计要解决的问题：

- 直接恢复旧项目 `selected_skill -> executor` 顶层身份
- 让 router 直接生成最终业务答案
- 将群通知、私聊签收、通知生命周期并入问答主路由
- 在没有结构化 schema 的前提下放任 LLM 自由输出

## One-Sentence Final Definition

本项目后续的唯一目标定义是：

`飞书消息进入 -> LLM 做统一 intent understanding -> 输出结构化路由结果 -> runtime 执行最终 boundary enforcement -> dispatch capability/inventory/ops/evidence-answer executor -> 返回答案`
