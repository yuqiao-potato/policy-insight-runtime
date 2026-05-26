# Single-Turn Operator Audit Checklist

## Major Improvements

- `Q026-Q060` 不再普遍掉回 bootstrap/source-onboarding 占位答案
- 单轮 100 题里已有 `29/100` 题返回真实引用
- `Q026` `尼日利亚最新有什么新闻` 已不再优先答到 PFOS 这类明显跑题新闻
- `Q041` `Q042` factual 主路径已经能返回真实证据
- `Q091` `Q092` `Q100` 这类 coverage/capability 问法比上一轮更稳

## Remaining Major Gaps

- `Q053` `Q056` 暴露出 `肯尼亚 -> 索马里内容串入` 的跨国证据污染
- `Q043` `Q044` `Q045` factual 同义问法仍会掉成 `briefing`
- `Q053` `Q059` knowledge/trend 同义问法仍不稳
- `Q093` 混合问题仍只走单一路径，不能组合回答

## Remaining Minor / Medium Gaps

- `Q007` `你现在能查监管机构吗` 仍偏 inventory 执行，不是 capability 回答
- `Q009` `你能做 source inventory 吗` 仍偏 inventory overview
- `Q097` 仍要求先给国家，而不是回答 coverage 范围
- `Q099` 仍没有真正解释 `source type overview` 和 `capability` 的区别
- `Q051` `Q052` knowledge 已可回答，但常常只是事件摘要重述，不够像稳定的知识层

## Strong Passes

- `inventory_qa` 主路径整体仍然稳定
- `ops_status_qa` 主路径稳定
- `sensitive_refusal` 稳定
- `abstain` 稳定

## Readiness View

- `capability`: improved, partially usable
- `inventory`: usable
- `ops`: usable
- `sensitive`: good
- `abstain`: good
- `briefing/factual/knowledge`: partially live, but not yet operator-grade

## Next Debug Priority

- 先查清 `肯尼亚问句 -> 索马里证据` 的数据或检索污染来源
- 然后补 factual / knowledge paraphrase 的 mode 召回
- 最后再补 compound intent 的组合回答
