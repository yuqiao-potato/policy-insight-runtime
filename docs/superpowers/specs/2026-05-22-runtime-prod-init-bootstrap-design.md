# Runtime 生产初始化包设计

## 背景

当前 `policy-insight-runtime` 已经以新 runtime 代码作为对外问答与通知控制面，但在数据读取上仍然处于“新旧混合底座”状态：

- 新抓取与 runtime 证据面主要落在 `policy_runtime` schema
- 通知与签收运行态落在 `public.notification_*`
- 问答底座与知识归纳仍会通过 `legacy_substrate` 读取旧 `policy_insight` schema

因此，如果生产环境是空库，单纯部署代码并只初始化 `policy_runtime` 新表，无法保证当前 `main` 分支的问答链路完整可用。为了支撑这次上线，需要一份可随代码提交、可在线上直接恢复的“一次性生产初始化包”，把当前问答必需的数据库底座一并带上去。

## 目标

- 为首次生产部署提供一份一次性数据库初始化包。
- 初始化包能够随项目代码一起提交、push、拉取和执行。
- 线上只需要准备一个空 PostgreSQL 数据库，并执行一条恢复脚本即可完成数据恢复。
- 初始化包恢复后，当前 `main` 分支的问答链路应具备完整的数据底座。
- 恢复脚本默认拒绝覆盖非空库，避免误操作。

## 非目标

- 不在本轮实现可重复增量同步机制。
- 不在本轮实现自定义 importer 或 JSON/CSV seed 系统。
- 不在本轮同步通知历史、签收历史或调度租约等运行态脏数据。
- 不在本轮自动创建 PostgreSQL 实例或数据库；目标数据库需由运维或部署方预先创建。
- 不在本轮去除 `main` 分支对 `policy_insight` 旧 schema 的依赖。

## 方案选型

本次采用：

1. 项目内提交 PostgreSQL 自定义 dump 初始化包
2. 初始化包附带 manifest、README 与统一恢复脚本
3. 恢复脚本仅支持往空库执行恢复
4. 恢复后再补跑 `alembic upgrade head`

不采用：

- 纯 SQL 文本快照：文件大、diff 脏、恢复慢
- JSON/CSV seed + 自定义 importer：首次上线成本高、关系复杂、容易漏表
- 线上手工拼 `pg_restore` 命令：容易版本不一致、不可复用、操作不稳定

## 初始化包形态

初始化包放在项目内固定目录，建议按日期命名：

- `deploy/bootstrap/prod-init-2026-05-22/README.md`
- `deploy/bootstrap/prod-init-2026-05-22/manifest.json`
- `deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump`
- `deploy/bootstrap/prod-init-2026-05-22/restore.sh`

各文件职责如下：

### `runtime-prod-init.dump`

使用 `pg_dump -Fc` 导出的 PostgreSQL 自定义格式初始化包，包含本次生产首次启动所需的基础 schema 与数据。

### `manifest.json`

记录这份初始化包的元信息，至少包括：

- 导出日期
- 导出时仓库 commit
- 初始化包版本号
- 预期 Alembic revision
- 包含的 schema / 表清单
- 明确排除的表清单
- 导出时本地数据库名或逻辑标识

### `README.md`

面向部署执行者的最短使用说明，包含：

- 环境前置要求
- 恢复步骤
- 常见失败原因
- 恢复后的校验命令

### `restore.sh`

线上唯一恢复入口。部署者在拉取代码并配置好 `PI_DATABASE_URL` 后，只执行这一支脚本即可完成：

1. 环境检查
2. 空库检查
3. `pg_restore`
4. `alembic upgrade head`
5. SQL 校验与结果输出

## 数据边界

### 必须包含的数据

初始化包必须包含：

- 整个 `policy_insight` schema
- `policy_runtime.runtime_sources`
- `policy_runtime.runtime_crawl_runs`
- `policy_runtime.runtime_raw_contents`
- `policy_runtime.runtime_articles`
- `public.alembic_version`

说明：

- `policy_insight` schema 必须整包带上，因为当前 `main` 的问答底座仍依赖其内的 `policy_events`、`knowledge_base`、`event_sources`、`cleaned_articles`、`sources`、`raw_contents` 等表。
- `runtime_crawl_runs` 必须跟随 `runtime_raw_contents` 一起导出，因为后者存在外键依赖。
- `public.alembic_version` 需要与恢复后的 schema 状态保持一致，供后续 `alembic upgrade head` 正常工作。

### 明确不包含的数据

初始化包明确不带：

- `policy_runtime.runtime_dispatch_leases`
- `public.notification_sends`
- `public.notification_receipt_states`
- 本地 `.env`
- 本地缓存、审计文件、`__pycache__`

原因：

- `runtime_dispatch_leases` 是调度租约，纯运行态，不应作为初始化基线。
- 通知发送历史与签收历史属于业务运行态，不适合作为生产首日基线。
- 环境文件与缓存文件不属于数据库恢复范围。

## 恢复脚本行为设计

### 环境前置检查

`restore.sh` 启动后先校验：

1. `PI_DATABASE_URL` 已配置
2. `psql` 可用
3. `pg_restore` 可用
4. 项目 Python 环境可用
5. `alembic` 可执行
6. `runtime-prod-init.dump` 存在
7. `manifest.json` 存在

如果任一前置条件不满足，立即退出并给出明确错误。

### 版本一致性检查

脚本读取 `manifest.json`，校验或提示以下信息：

- 初始化包生成时的 git commit
- 当前仓库 HEAD commit
- 预期 Alembic revision

默认策略：

- commit 不一致时给出警告，但不强制中断
- manifest 缺少关键字段时中断

这样可以提醒部署者避免“代码版本与初始化包版本明显错配”的情况。

### 空库保护

脚本默认只允许对空库执行恢复。

恢复前先查询目标数据库是否已存在以下任一对象：

- `policy_insight` schema
- `policy_runtime` schema
- `public.notification_sends`
- `public.notification_receipt_states`

只要发现任意对象存在，就直接退出，并提示：

- 目标库不是空库
- 当前初始化脚本拒绝覆盖已有数据库
- 若要二次导入，需要另行设计迁移或覆盖流程

本轮不支持：

- 自动清空数据库
- 自动 drop schema
- 强制覆盖已有数据

### 实际恢复过程

恢复命令建议采用：

```bash
pg_restore \
  --dbname="$PI_DATABASE_URL" \
  --no-owner \
  --no-privileges \
  --single-transaction \
  --exit-on-error \
  deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump
```

恢复成功后，再执行：

```bash
PI_DATABASE_URL="$PI_DATABASE_URL" .venv/bin/alembic upgrade head
```

如果项目使用的是系统 Python 或指定虚拟环境，脚本应优先尝试：

1. 项目 `.venv/bin/alembic`
2. 当前 shell 可见的 `alembic`

### 恢复后校验输出

脚本最后至少打印以下统计信息：

- `alembic_version`
- `policy_insight.policy_events` 条数
- `policy_insight.knowledge_base` 条数
- `policy_runtime.runtime_sources` 条数
- `policy_runtime.runtime_articles` 条数
- 最近若干条 `policy_runtime.runtime_articles.published_at`

这些输出用于确认：

- schema 恢复成功
- 问答底座存在
- runtime 文章证据存在
- 数据时间分布基本合理

## 导出行为设计

初始化包生成时，推荐使用一条固定导出命令，由本地操作者在可信数据库环境下执行。

推荐导出范围：

```bash
pg_dump "$LOCAL_DATABASE_URL" \
  --format=custom \
  --no-owner \
  --no-privileges \
  --schema=policy_insight \
  --table=policy_runtime.runtime_sources \
  --table=policy_runtime.runtime_crawl_runs \
  --table=policy_runtime.runtime_raw_contents \
  --table=policy_runtime.runtime_articles \
  --table=public.alembic_version \
  --file=deploy/bootstrap/prod-init-2026-05-22/runtime-prod-init.dump
```

导出动作不在本轮要求自动封装为 CLI；可以先由维护者按固定命令离线生成，再提交到仓库。

## 使用体验

线上操作应收敛为：

```bash
git pull
cd /path/to/policy-insight-runtime
export PI_DATABASE_URL='postgresql://user:pass@host:5432/dbname'
bash deploy/bootstrap/prod-init-2026-05-22/restore.sh
```

也就是说，生产首次恢复不再依赖手工拼接 `pg_restore`、`alembic` 与校验 SQL。

## 错误处理原则

脚本错误处理遵循以下原则：

- 缺少环境变量：立即失败
- 工具不存在：立即失败
- 目标库非空：立即失败
- `pg_restore` 失败：立即失败
- `alembic upgrade head` 失败：立即失败
- 校验 SQL 失败：立即失败

脚本不做 silent fail，也不吞错继续。

## 测试与验收建议

### 本地验证

至少完成一次完整 dry run：

1. 新建一个空 PostgreSQL 数据库
2. 执行 `restore.sh`
3. 校验恢复结果
4. 启动 runtime 服务做一轮真实问答 smoke test

### 上线验收

上线后至少验证：

- 一条国家相关 `briefing` 问答
- 一条 `factual` follow-up 问答
- 一条 `knowledge` 归纳问答
- inventory 能否正常返回
- 群聊 / 私聊问答入口是否工作

## 风险与后续演进

### 当前风险

- 初始化包是二进制 dump，体积可能较大
- 当前 `main` 仍依赖 `policy_insight` 旧底座，初始化包不得只带 `policy_runtime`
- 如果本地导出数据本身存在脏数据，初始化包也会把它带到生产

### 后续演进方向

- 将导出动作标准化成项目 CLI
- 为初始化包增加 checksum 校验
- 为 `restore.sh` 增加 `--dry-run` 模式
- 长期目标是让问答链路逐步摆脱 `policy_insight` 旧 schema，只依赖 runtime 自有数据面

## 结论

本次生产首次上线，最稳妥的方案是：

- 采用项目内提交的 PostgreSQL 自定义初始化包
- 打包 `policy_insight` 问答底座 + `policy_runtime` 核心证据表
- 明确排除通知历史、签收历史与调度租约
- 线上只允许对空库执行恢复
- 恢复后统一执行 `alembic upgrade head` 与 SQL 校验

这能以最小操作复杂度，保证当前 `main` 分支在生产首次启动时具备完整问答底座。
