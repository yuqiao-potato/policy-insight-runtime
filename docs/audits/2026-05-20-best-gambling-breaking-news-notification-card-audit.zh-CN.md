# 最佳博彩突发通知卡片审计报告

- 审计时间：2026-05-20
- 审计 skill：`best-gambling-breaking-news-notification-card`
- 审计对象：runtime 当前通用通知卡片壳，以及其承载“突发新闻通知”时的结构适配性
- 相关实现：
  - [cards.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/notifications/cards.py:8)
  - [service.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/notifications/service.py:50)
  - [service.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/operations/service.py:62)

## 总体结论

当前 runtime 的通知卡片更像“通用消息外壳”，还不是“管理层可用的博彩突发新闻通知卡片”。它能完成发送、签收、提醒这些基础传输能力，但内容层仍基本依赖 `title + markdown body`，没有专门表达突发判断、业务影响、事实与判断分层、时效与置信度、下一步观察点。因此它适合作为 delivery shell，不适合作为 breaking-news intelligence card 的最终产品形态。

## 主要问题

### 1. 高：没有突发通知专用结构，所有关键信息被压进一个 markdown 大块

- 症状：`build_notification_card()` 只接收 `title`、`body` 和可选按钮，然后把正文整体塞进一个 markdown element。[cards.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/notifications/cards.py:17)
- 根因：通知层当前只有“发送壳”，没有 breaking-news 专用 payload schema。
- 风险：`突发判断`、`核心事实`、`业务含义`、`待确认点` 会混在一起，读者无法 5 到 10 秒扫完。
- 建议：新增 `breaking_news_card_payload` 或等价结构体，字段最少包括：
  - alert_level
  - country / authority
  - headline
  - factual_summary
  - why_it_matters
  - confidence_note
  - next_watchpoint
  - source_url
  - source_published_at

### 2. 高：群卡与私聊卡内容几乎相同，没有区分“告警”与“签收”

- 症状：群卡和私聊卡都调用同一个 `build_notification_card()`；私聊版只是多了一个确认按钮。[service.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/notifications/service.py:95)
- 根因：当前把“内容表达”和“交互动作”耦合在同一个通用模板里。
- 风险：群卡缺少 alert-first 的信息密度优化，私聊卡缺少“你为什么收到这条、现在要不要确认”的解释。
- 建议：
  - 群卡：优先突出事件判断和影响，不放确认动作
  - 私聊卡：保留同一事实底稿，但增加“收到原因 / 是否需确认 / 截止时间”

### 3. 高：没有显式 freshness / confidence 字段，容易把旧闻或单源判断包装成突发

- 症状：通知卡片壳本身没有 `发布时间`、`生成时间`、`证据新鲜度`、`置信度` 等固定位置。
- 根因：卡片模板没有为时效性和不确定性预留信息槽位。
- 风险：一旦上游把较旧新闻或单源摘要送进来，卡片会天然放大“这是刚发生的重大变化”的错觉。
- 建议：在固定结构里增加：
  - `证据时间`
  - `生成时间`
  - `置信提示`
  - `待确认项`

### 4. 高：事实与判断没有制度化分层

- 症状：当前模板对正文内容不做结构约束，上游任何“事实 + 解读 + 评级 + 猜测”都可能直接混写。
- 根因：通知服务只处理字符串，不理解内容语义层次。
- 风险：像“监管趋严”“进入窗口收紧”“高影响”这类判断，容易被读者当成已确认事实。
- 建议：强制拆成两个区块：
  - `核心事实`：谁、何时、发布了什么
  - `业务含义`：这意味着什么、为什么值得关注

### 5. 中：缺少“下一步关注”，卡片像快讯而不是情报动作卡

- 症状：当前壳子只负责展示正文，没有鼓励输出“后续看什么”。
- 根因：通知模板定位停留在“发消息”，不是“推动业务判断”。
- 风险：管理层知道“出事了”，但不知道下一步要盯细则、执行口径、落地时间还是二次澄清。
- 建议：增加固定字段 `下一步关注`，例如：
  - 是否等待正式细则
  - 是否关注监管 FAQ / 执法口径
  - 是否观察其他国家同步动作

### 6. 中：标题和头部样式过于通用，无法表达严重程度

- 症状：头部始终是蓝色模板，标题文本也没有 severity / signal cue。[cards.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/notifications/cards.py:42)
- 根因：卡片层没有 severity-aware header 设计。
- 风险：真正高优先级事件与普通通知的视觉区别不够明显，容易削弱告警价值。
- 建议：至少区分：
  - `red`：重大政策 / 执法 / 牌照冻结 / 高影响税务变化
  - `orange`：重要跟踪 / 待确认但高相关
  - `blue`：普通信息提示

### 7. 中：没有结构化 payload 留痕，不利于后续审计和样式演进

- 症状：发送记录里 `body_payload_json` 仍是硬编码 `"{}"`。[service.py](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/notifications/service.py:78)
- 根因：通知服务只保存扁平字符串正文，没有保存 card-level semantic fields。
- 风险：后续很难审计“当时为什么判定为突发”“发出去的业务含义是什么”“是否漏了 confidence note”。
- 建议：把 breaking-news card 的结构化字段一起入库，便于 replay、抽检、Bitable 同步和回归测试。

## 修正方向

### 结构改造

建议把博彩突发通知卡片固定成 6 段：

1. `突发判断`
2. `核心事实`
3. `业务含义`
4. `当前风险 / 待确认`
5. `下一步关注`
6. `原文链接`

### 数据改造

breaking-news card 最少应有这些字段：

- 通知级别
- 国家
- 机构
- 事件标题
- 事实一句话
- 业务含义一句话
- 置信提示
- 原文链接
- 原文时间
- 卡片生成时间

### 渲染策略

- 群卡：强调告警判断和影响，绝不要求确认
- 私聊卡：仅对重要通知单独发送，并带确认动作
- 签收提醒：复用私聊卡骨架，但弱化正文、强化“未确认”状态

## 更优的卡片样例

`突发判断`
坦桑尼亚监管方暂停新 slot / route operation licence 发放，这是一条直接影响市场进入节奏的高信号监管动作，值得立即关注。

`核心事实`
Gaming Board of Tanzania 发布通知，暂停新的 slot machine / route operation licences。证据时间为 2026-05-20，原始来源为官方监管页面。

`业务含义`
短期内新增 route / slot 扩张窗口收紧；如果你正在评估进入节奏、牌照预期或合作谈判，这条变化会直接影响时点判断。

`当前风险 / 待确认`
目前仍需确认暂停范围是否覆盖全部 route variants，以及是否附带过渡期安排。

`下一步关注`
关注官方后续 FAQ、执行细则和恢复发证条件。

`原文链接`
[监管原文](https://example.com)
