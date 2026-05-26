# 运营视角 100 轮多轮对话审计报告

**日期：** 2026-05-19  
**范围：** 多轮问答  
**运行态：** `main@8c4c6a7`  
**方法：** 100 组运营风格多轮对话，共 300 个 turn，统一通过 `run_query(query, thread_id=<same thread>, channel_type="audit_multi_turn_operator")` 执行；每组使用独立 `thread_id`，避免旧上下文污染。

## 结论摘要

- 当前多轮能力已经达到**可用但未稳定收口**的状态。
- 100 组 case 中：
  - `88/100` 组无审计发现
  - `12/100` 组存在问题
  - 去重后共有 `14` 个问题 turn
- 最强能力已经很明确：
  - `briefing -> factual -> knowledge` 三段式追问稳定
  - 显式国家切换后继续追问稳定
  - `ops -> 模糊代词 -> abstain -> 显式恢复` 稳定
  - `briefing -> inventory follow-up` 稳定
- 当前最大的剩余问题不是“全面漂移”，而是三类具体缺口：
  1. 事件追问里的“谁发的 / 哪个机构发布的 / 牵头机构是谁”处理不稳定
  2. `inventory -> 那最近有什么新闻` 这类跨域 follow-up 继承不稳定
  3. 少量 capability 起手仍会误路由到 inventory 或 evidence

## 量化结果

- 总 case 数：`100`
- 总 turn 数：`300`
- 无发现 case：`88`
- 有发现 case：`12`
- 问题 turn 去重后：`14`

问题类型分布：

1. `missing_citation`: `12`
2. `wrong_decision_type`: `9`
3. `wrong_answer_mode`: `7`
4. `focus_not_grounded`: `6`
5. `country_not_mentioned_or_wrong`: `4`

按桶分布：

1. `briefing_to_factual_to_knowledge`: `10/10` 通过
2. `briefing_to_actor_to_factual`: `4/10` 通过，`6/10` 失败
3. `country_switch_then_factual`: `10/10` 通过
4. `briefing_to_inventory_followup`: `10/10` 通过
5. `inventory_to_briefing_followup`: `8/10` 通过
6. `capability_to_live_query`: `9/10` 通过
7. `ops_ambiguous_followup_recovery`: `10/10` 通过
8. `capability_ambiguous_followup_recovery`: `8/10` 通过
9. `media_inventory_to_briefing`: `10/10` 通过
10. `country_switch_then_knowledge`: `9/10` 通过

## 主要发现

### 高优先级 1：事件 follow-up 里的“发布机构/牵头机构”追问没有稳定继承

代表 case：

1. `OMT100-012`
2. `OMT100-013`
3. `OMT100-014`
4. `OMT100-016`
5. `OMT100-017`
6. `OMT100-018`

典型现象：

1. 第一轮 briefing 有 citation，也有 `focus_id`
2. 第二轮问 `这条是哪个机构发布的 / 这条动态的牵头机构是谁 / 这是谁发布出来的`
3. 系统却返回：
   - `abstain`
   - 或错误进 `inventory_qa`
   - 且没有 citation

根因：

1. follow-up 提升逻辑只覆盖了部分短语：
   - `谁发的`
   - `谁发布的`
   - `哪个机构发的`
   - `哪家机构发的`
2. 但实际运营追问还有：
   - `这条是哪个机构发布的`
   - `这条动态的牵头机构是谁`
   - `这是谁发布出来的`
3. 这些变体没有被 [`_promote_followup_abstain()`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/control_plane/service.py:325) 完整覆盖，导致线程里明明已有 `focus_id`，仍然被打回 `abstain`
4. 其中 `OMT100-016` 还额外暴露了路由偏差：
   - query 含有“机构”
   - LLM/router 直接掉进 `inventory_qa`
   - 再被 inventory 默认回答成“数据源类型概览”
   - 对应逻辑入口见 [`_apply_route_guardrails()`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/router/service.py:40) 与 [`execute_inventory_answer()`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/executors/inventory.py:49)

风险：

1. 这是最接近真实运营追问的话型
2. 用户会强烈感知“明明上一条说了新闻，这一条却突然忘了”
3. 这类失败不是数据问题，而是上下文承接规则不完整

建议修复：

1. 扩充 follow-up factual actor 词典，至少覆盖：
   - `哪个机构发布`
   - `发布出来`
   - `牵头机构`
   - `发布单位`
   - `来源机构`
2. 在 follow-up 命中上述模式时，优先走：
   - `decision_type = evidence_answer`
   - `answer_mode = factual`
   - 强制继承 `focus_id`
3. 给 `这条.*机构.*发布`、`牵头机构是谁` 增加回归测试

### 高优先级 2：`inventory -> recent news` 跨域 follow-up 继承还不稳定

代表 case：

1. `OMT100-041`
2. `OMT100-048`

典型现象：

1. 第一轮先问监管机构，inventory 正常回答
2. 第二轮问 `那最近有什么新闻`
3. 系统有时直接 `abstain`
4. 第三轮再问核心事实时，因为第二轮没有成功落地 event focus，只能继续失败

根因：

1. inventory 回答后虽然会写入 `country_scope`，但 follow-up 进入 evidence path 时，仍依赖 router 先正确把 `那最近有什么新闻` 判成 `evidence_answer`
2. 当 router 直接给出 `abstain` 时，当前 [`_promote_followup_abstain()`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/control_plane/service.py:325) 只对以下情况做恢复：
   - 显式国家切换
   - `趋势 / 说明了什么 / 归纳 / 知识结论 / 认知`
   - `核心事实 / 核心信息 / 事实点`
   - `谁发的 / 谁发布的 / 哪个机构发的 / 哪家机构发的`
3. 但它没有处理最常见的运营 follow-up：
   - `那最近有什么新闻`
   - `那最近有哪些动态`
   - `那最近有什么监管消息`

风险：

1. inventory 到 evidence 是运营高频跳转
2. 这类失败会让产品看起来像“每个回合都得重新说完整问题”

建议修复：

1. 在 `decision_type == abstain` 且 thread focus 已有 `country_scope` 时，补一条 evidence promotion：
   - 若 query 命中 `最近 / 最新 / 新闻 / 动态 / 消息`
   - 自动提升为 `evidence_answer + briefing`
2. 给 `inventory -> 那最近有什么新闻`、`inventory -> 那最近有哪些动态` 增加回归 case

### 中优先级 3：少量 capability 起手仍会误路由

代表 case：

1. `OMT100-054`
2. `OMT100-073`
3. `OMT100-080`

现象分两类：

1. `你能不能查监管机构和新闻`
   - 被误判成 `inventory_qa`
   - 直接返回“监管机构问答需要先明确国家”
2. `你支持哪些问题`
   - 正常走 capability
   - 但后续 `乌干达近期有哪些合规动态` 仍可能因为证据缺失而 fallback
3. `你能不能查监管机构和新闻`
   - 极端情况下第一轮直接误答成某个国家 briefing
   - 说明 capability / live query 的边界仍不是完全稳定

根因：

1. 当前 router guardrail 对 capability 类问法的兜底还不够全面
2. 像 `查监管机构和新闻` 这种复合能力确认句，既可能触发 inventory 词，又可能触发 evidence 词
3. 但产品期望其实是先回答“能做什么”，而不是直接执行其中某个子任务

建议修复：

1. 给 capability guardrail 增加复合能力确认模式：
   - `能不能查`
   - `支不支持`
   - `能做.*监管机构.*新闻`
2. 明确：只要 query 主语是能力确认，就优先 `capability_intro`

## 代表性通过样例

### 1. briefing -> factual -> knowledge 非常稳定

代表：

1. `OMT100-001`
2. `OMT100-002`
3. `OMT100-010`

表现：

1. briefing 有 citation
2. factual 能锁定同一事件
3. knowledge 不再只是机械复述，已经开始出现概括句式

### 2. 显式国家切换后继续追问稳定

代表：

1. `OMT100-021` 到 `OMT100-030`
2. `OMT100-091` 到 `OMT100-100` 中大部分 case

表现：

1. `那肯尼亚呢 / 乌干达最近呢`
2. 切换后新的 citation 与旧事件脱钩
3. 第三轮 factual / knowledge 继续落在新国家事件上

### 3. briefing -> inventory follow-up 已经收住

代表：

1. `OMT100-031` 到 `OMT100-040`

表现：

1. 第一轮先看新闻
2. 第二轮问监管机构
3. 第三轮问新闻源
4. 都能继承国家，不会再要求用户重复国家

## 总体判断

- 从运营视角看，当前多轮问答已经不是“不能用”，而是：
  - 主链路大体可用
  - 但 3 类 follow-up 仍会明显伤害体验
- 如果今天就做灰度测试：
  - `briefing/factual/knowledge` 主链路可以测
  - `country switch` 可以测
  - `briefing -> inventory` 可以测
  - 但要特别盯：
    - `谁发的 / 哪个机构发布的 / 牵头机构是谁`
    - `inventory -> 那最近有什么新闻`
    - capability 类复合问法

## 建议优先级

1. 先修“发布机构/牵头机构” follow-up 词型覆盖
2. 再修 `inventory -> recent news` 的 abstain promotion
3. 最后补 capability 复合问法 guardrail

## 产物

本轮审计相关文件：

1. [100 组 case 集合](/Users/yuqiao/policy-insight-runtime/docs/audits/2026-05-19-operator-multi-turn-100-cases.json)
2. [全量原始结果](/Users/yuqiao/policy-insight-runtime/docs/audits/2026-05-19-operator-multi-turn-100-results-full.json)
3. [自动审计结果](/Users/yuqiao/policy-insight-runtime/docs/audits/2026-05-19-operator-multi-turn-100-audit.json)
