# Multi-Turn Context Audit Checklist

## Major Findings

- `context_used` 当前语义失真，`24/24` turn 都显示为 `true`
- 实际上系统并没有稳定继承结构化 focus
- 同主题 follow-up 经常不能继续围绕上一条已回答事件
- 模糊代词追问多数只能 `abstain`
- 最危险的问题是跨域代词追问可能答到无根据的新国家结果

## Stronger Cases

- 明确重说国家时，多轮表现会明显改善
- `MT007` 说明当前系统更像“每轮重新做单轮解析”，而不是稳定的上下文继承

## Weak / Broken Cases

- `MT001` 同一条动态的 factual / knowledge 追问无法接住
- `MT002` `这个说明了什么` 无法基于上一条事件继续
- `MT006` `这个国家最近有什么新闻` 从 ops 问题漂到 Kenya 新闻，属于明显答非所问
- `MT010` 前一轮已是 Kenya，下一轮 `把监管机构也告诉我` 仍要求重新给国家

## Product Readiness View

- 多轮目前不适合宣称“已支持自然追问”
- 适合的说法应是：支持 thread continuity，但尚未完成 referent grounding

## Next Fix Priority

- 先修 `context_used` 指标语义
- 再做结构化 follow-up state 持久化
- 然后补 pronoun / ellipsis follow-up resolver
