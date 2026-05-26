# Runtime Deploy Helper

Run from the production repo root:

```bash
bash deploy/runtime/update-and-restart.sh
```

Defaults:

- repo root: `/home/custom/apps/policy-insight-runtime`
- env file: `.env.prod`
- branch: `main`

What it does:

- pulls `main`
- installs the editable package into `.venv`
- runs `alembic upgrade head`
- restarts `serve`, `worker`, `beat`, and `lark-long`
- checks `/health/live`, `/health/ready`, and `ops-diagnostics`

Logs:

- `.run/api.log`
- `.run/worker.log`
- `.run/beat.log`
- `.run/lark-long.log`

Online test mode:

```bash
PI_RUNTIME_TEST_MODE=true
PI_RUNTIME_TEST_TRACE_FOOTER_ENABLED=true
PI_RUNTIME_SCHEDULED_PUSH_ENABLED=false
PI_RUNTIME_LARK_REPLY_ENABLED=true
PI_RUNTIME_LARK_GROUP_REPLY_ENABLED=true
PI_RUNTIME_LARK_PRIVATE_REPLY_ENABLED=true
```

- `PI_RUNTIME_TEST_MODE=true` adds a small trace footer to QA cards for debugging.
- `PI_RUNTIME_SCHEDULED_PUSH_ENABLED=false` disables non-question-triggered pushes, including latest push, breaking-news scan, ops diagnostics, and receipt reminders.
- `PI_RUNTIME_LARK_GROUP_REPLY_ENABLED=false` or `PI_RUNTIME_LARK_PRIVATE_REPLY_ENABLED=false` can pause one channel without stopping `lark-long`.
- Diagnose a live issue with `policy-runtime lark-diagnose --message-id om_xxx` or `policy-runtime lark-diagnose --chat-id oc_xxx`.

Safety notes:

- it only stops processes whose pid files or current working directory belong to this repo
- it does not use global `pkill` or `killall`
- if the repo has tracked changes, the script exits instead of deploying over them
