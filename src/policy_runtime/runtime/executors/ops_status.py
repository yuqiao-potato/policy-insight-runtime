from __future__ import annotations

from policy_runtime.domains.ops_status.service import summarize_public_runtime_status


def execute_ops_status_answer(query: str) -> str:
    _ = query
    summary = summarize_public_runtime_status()
    runtime_label = "运行正常" if summary["runtime_ok"] else "部分依赖未就绪"
    database_label = "就绪" if summary["database_ready"] else "未就绪"
    lark_label = "已配置" if summary["lark_configured"] else "未配置"
    router_label = "已配置" if summary["router_llm_configured"] else "未配置"
    scheduler_label = "可见" if summary["scheduler_observable"] else "暂不可见"
    return "\n".join(
        [
            f"当前运行状态：{runtime_label}。",
            f"- 数据库：{database_label}",
            f"- Lark 接入：{lark_label}",
            f"- 路由 LLM：{router_label}",
            f"- 调度观测：{scheduler_label}",
        ]
    )
