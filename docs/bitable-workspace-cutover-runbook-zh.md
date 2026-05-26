# Bitable 工作区收口执行手册

## 目标

把当前混有旧占位表 `policy_runtime_*` 的多维表工作区，收口成只保留正式五张中文业务表的工作区：

1. `技术同步表`
2. `运营事件看板`
3. `强通知运营看板`
4. `签收明细表`
5. `事件时间线`

## 适用场景

- 当前工作区已经存在旧的 `policy_runtime_*` 占位表
- 当前工作区里还残留旧字段、旧状态选项
- 需要把 runtime 切到正式五表契约

## 前置条件

在执行前，需要确认运行环境已配置：

- `PI_LARK_APP_ID`
- `PI_LARK_APP_SECRET`
- `PI_LARK_BITABLE_APP_TOKEN`

建议先确认当前 shell 能读取到这些变量：

```bash
env | rg '^PI_LARK_(APP_ID|APP_SECRET|BITABLE_APP_TOKEN)='
```

## 推荐执行顺序

### 1. 审计当前工作区里的旧占位表

```bash
python -m policy_runtime.app.cli bitable-audit-placeholders
```

预期结果：

- 返回 `placeholder_table_count`
- 返回每张旧占位表的 `name`、`table_id`、`record_count`

用途：

- 确认当前是否还残留 `policy_runtime_event_board`
- 确认是否还有 `policy_runtime_receipt_detail`
- 确认旧占位表里是否还有历史脏数据

### 2. 清空旧占位表中的记录

```bash
python -m policy_runtime.app.cli bitable-clear-placeholders
```

预期结果：

- 返回每张占位表的 `listed`、`deleted`、`delete_batches`

说明：

- 这个动作只清空旧占位表的数据
- 不会删除正式五张中文表
- 也不会删除表本身

### 3. 确保正式五张表存在

```bash
python -m policy_runtime.app.cli bitable-ensure-workspace
```

预期结果：

- 返回五张正式表的 `table_id`
- 如果字段缺失，会自动补齐字段

### 4. 审计正式五张表与 runtime 契约的偏差

```bash
python -m policy_runtime.app.cli bitable-audit-contracts
```

预期结果：

- 返回 `table_drift_count`
- 返回每张正式表的 `actual_field_count`、`expected_field_count`
- 区分 `system_extra_fields` 与 `legacy_extra_fields`
- 标记每张表的 `status` 为 `ok` 或 `drift`

说明：

- `system_extra_fields` 当前主要是飞书自动生成的 `多行文本`
- `legacy_extra_fields` 是历史遗留字段，说明当前工作区还混有旧 schema
- 这一步是上线前必做检查，因为它能直接识别哪些表还在“看起来能用，但契约已经漂移”

### 5. 清理正式五张表中的历史遗留字段

先做默认 `dry-run`，只输出计划删除项：

```bash
python -m policy_runtime.app.cli bitable-clear-legacy-fields
```

确认清单无误后，再真正执行删除：

```bash
python -m policy_runtime.app.cli bitable-clear-legacy-fields --apply
```

预期结果：

- `dry_run=true` 时只返回 `planned`
- `--apply` 时返回 `deleted`
- 只删除 `legacy_extra_fields`
- 不会删除飞书系统默认字段 `多行文本`

### 6. 重建正式五张表数据

默认建议先清空正式五张表，再全量重建：

```bash
python -m policy_runtime.app.cli bitable-rebuild
```

如果只是想在不清空已有正式表的前提下补写，可以使用：

```bash
python -m policy_runtime.app.cli bitable-rebuild --no-clear-first
```

预期结果：

- 返回 `tables`
- 每张表包含 `processed`、`created`、`updated`

## 推荐验收点

执行完成后，重点检查以下几点：

### 工作区结构

- 正式业务查看时，只关注五张中文表
- `policy_runtime_*` 不再作为业务工作入口

### 字段检查

`运营事件看板` 应包含：

- `事件ID`
- `事件标题`
- `国家/地区`
- `政策类型`
- `影响等级`
- `日期`
- `发布机构`
- `摘要`
- `业务洞察`
- `来源数`
- `签收状态`
- `复核状态`
- `更新时间`

`强通知运营看板` 的 `处理状态` 只应出现：

- `已通知`
- `待签收`
- `已签收`

不应再出现：

- `pending_analysis`
- `analyzing_t1`
- `analyzing_t2`
- `validating`
- `validated`
- `confirmed`
- `needs_reanalysis`

### 契约漂移检查

- `bitable-audit-contracts` 返回的 `table_drift_count` 应尽量收敛到 `0`
- 允许存在 `system_extra_fields=["多行文本"]`
- 不应长期保留 `legacy_extra_fields`

截至 `2026-05-21 11:20:01 CST`，清理前真实工作区审计结果为：

- `技术同步表`: `ok`
  仅有系统默认字段 `多行文本`
- `签收明细表`: `ok`
  仅有系统默认字段 `多行文本`
- `运营事件看板`: `drift`
  仍残留 `国家枚举`、`处理状态`、`审批状态`、`知识状态`、`事件关联键`、`已签收人数`、`待签收人数`、`全部签收时间`
- `强通知运营看板`: `drift`
  仍残留 `父记录`
- `事件时间线`: `drift`
  仍残留 `时间线主键`

截至 `2026-05-21 11:31:00 CST`，执行 `bitable-clear-legacy-fields --apply` 后，真实工作区结果为：

- `table_drift_count=0`
- 五张正式表均为 `status=ok`
- 当前仅保留飞书系统默认字段 `多行文本`

### 旧表处理

- 旧 `policy_runtime_*` 表即使仍存在，也应为空表
- 后续如需彻底删除表本身，建议在飞书侧人工归档或删除

## 风险说明

### 风险 1：历史字段和字段选项不会自动删除

当前 runtime 已支持：

- 识别旧占位表
- 清空旧占位表数据
- 重建正式五张表数据
- 审计正式五张表的字段契约漂移
- 按契约安全清理 `legacy_extra_fields`

但不会自动删除飞书里已经存在的旧字段、旧选项。

因此如果某张正式中文表早期曾按错误 schema 建过，可能仍残留历史字段或历史选项。

### 风险 2：最干净的方式仍然是新工作区

如果你希望：

- 完全没有旧字段
- 完全没有旧状态选项
- 完全没有旧占位表视觉干扰

最佳实践仍然是：

1. 新建一个全新的 Bitable 工作区
2. 配置新的 `PI_LARK_BITABLE_APP_TOKEN`
3. 只执行 `bitable-ensure-workspace`
4. 再执行 `bitable-rebuild`

## 建议

如果当前目标是快速灰度：

- 先在现有工作区执行审计、清空占位表、重建正式五表

如果当前目标是最终上线：

- 建议切到全新工作区，避免历史字段遗留
- 或至少先用 `bitable-audit-contracts` 锁定遗留字段，再决定是否人工清理
