def build_memory_identity(
    resolved_domain: str,
    answer_mode: str | None = None,
    country: str | None = None,
) -> str:
    resolved_answer_mode = answer_mode or "none"
    resolved_country = country or "global"
    return f"{resolved_domain}:{resolved_answer_mode}:{resolved_country}"
