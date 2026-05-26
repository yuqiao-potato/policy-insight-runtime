from policy_runtime.domains.inventory.repository import (
    get_inventory_source_type_overview,
    list_government_sources_by_country,
    list_media_sources_by_country,
    list_regulator_sources_by_country,
    list_tax_finance_sources_by_country,
)


_COUNTRY_HINTS = {
    "KE": ("肯尼亚", "kenya"),
    "NG": ("尼日利亚", "nigeria"),
    "TZ": ("坦桑尼亚", "tanzania"),
    "UG": ("乌干达", "uganda"),
}
_COUNTRY_DISPLAY_NAMES = {
    "KE": "肯尼亚",
    "NG": "尼日利亚",
    "TZ": "坦桑尼亚",
    "UG": "乌干达",
}
_MISSING_REGULATOR_COUNTRY_GUIDANCE = (
    "监管机构问答需要先明确国家。目前支持尼日利亚、肯尼亚、坦桑尼亚、乌干达。"
    "请直接问“尼日利亚有哪些监管机构”这类问题。"
)
_INSTITUTION_NAME_HINTS = {
    "NG": (
        ("拉各斯", "Lagos State Lotteries and Gaming Authority"),
        ("阿布贾", "FCT Lottery Regulatory Office"),
        ("fct", "FCT Lottery Regulatory Office"),
    ),
}


def _resolve_country(query: str) -> str | None:
    folded = query.casefold()
    for country_code, hints in _COUNTRY_HINTS.items():
        if any(hint in folded for hint in hints):
            return country_code
    return None


def _resolve_country_from_scope(country_scope: list[str] | None) -> str | None:
    if not country_scope:
        return None
    for value in country_scope:
        normalized = str(value or "").strip().upper()
        if normalized in _COUNTRY_DISPLAY_NAMES:
            return normalized
    return None


def _format_inventory_list(prefix: str, names: list[str]) -> str:
    visible_names = names[:8]
    total = len(names)
    visible = "、".join(visible_names)
    if total <= 8:
        return f"{prefix}：共 {total} 个，{visible}"
    return f"{prefix}：共 {total} 个，当前展示 8 个：{visible}"


def _is_institution_name_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return any(term in normalized for term in ("名称是什么", "机构名称", "监管名称", "全称", "叫什么"))


def _is_country_source_overview_query(query: str, *, country: str | None) -> bool:
    normalized = str(query or "").strip()
    if country is None:
        return False
    return "数据源" in normalized and any(term in normalized for term in ("哪些", "有哪些", "情况", "包括"))


def _is_regulator_bucket_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return any(term in normalized for term in ("监管类机构", "监管类数据源", "监管源")) or (
        "监管" in normalized and any(term in normalized for term in ("哪", "哪些", "几个", "详细", "展开", "具体"))
    )


def _is_generic_country_source_detail_followup_query(query: str, *, country: str | None) -> bool:
    normalized = str(query or "").strip()
    if country is None:
        return False
    if any(term in normalized for term in ("监管机构", "监管类", "新闻源", "媒体", "来源", "名称")):
        return False
    return any(term in normalized for term in ("详细", "展开", "具体", "明细", "列一下", "说一下"))


def _build_country_source_breakdown(country: str) -> str:
    regulator_records = list_regulator_sources_by_country(country)
    government_records = list_government_sources_by_country(country)
    tax_finance_records = list_tax_finance_sources_by_country(country)
    media_records = list_media_sources_by_country(country)
    return (
        f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的数据源包括："
        f"监管机构类 {len(regulator_records)} 个，"
        f"政府/立法类 {len(government_records)} 个，"
        f"税务/金融类 {len(tax_finance_records)} 个，"
        f"可信媒体类 {len(media_records)} 个。"
    )


def _build_country_source_detail_breakdown(country: str) -> str:
    regulator_records = list_regulator_sources_by_country(country)
    government_records = list_government_sources_by_country(country)
    tax_finance_records = list_tax_finance_sources_by_country(country)
    media_records = list_media_sources_by_country(country)

    def _format_bucket_detail(label: str, records: list[dict]) -> str:
        names = [str(record.get("name") or "").strip() for record in records if str(record.get("name") or "").strip()]
        if not names:
            return f"{label} {len(records)} 个：暂无"
        return f"{label} {len(records)} 个：{'、'.join(names)}"

    return (
        f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的数据源明细如下："
        f"{_format_bucket_detail('监管机构类', regulator_records)}；"
        f"{_format_bucket_detail('政府/立法类', government_records)}；"
        f"{_format_bucket_detail('税务/金融类', tax_finance_records)}；"
        f"{_format_bucket_detail('可信媒体类', media_records)}。"
    )


def _match_named_regulator(query: str, country: str, records: list[dict]) -> str | None:
    normalized = str(query or "").casefold()
    for hint, canonical_name in _INSTITUTION_NAME_HINTS.get(country, ()):
        if hint.casefold() not in normalized:
            continue
        for record in records:
            name = str(record.get("name") or "").strip()
            if name == canonical_name:
                return name
    return None


def execute_inventory_answer(query: str, *, country_scope: list[str] | None = None) -> str:
    normalized = query.strip()
    lowered = normalized.casefold()
    country = _resolve_country(normalized) or _resolve_country_from_scope(country_scope)

    if _is_country_source_overview_query(normalized, country=country):
        return _build_country_source_breakdown(country)

    if _is_generic_country_source_detail_followup_query(normalized, country=country):
        return _build_country_source_detail_breakdown(country)

    if "监管机构类" in normalized and any(term in lowered for term in ("数据源", "来源", "source")):
        overview = get_inventory_source_type_overview()
        return (
            f"当前跟踪的监管机构类数据源有 {overview['regulator']} 个。"
            "如需具体机构，可直接问“尼日利亚有哪些监管机构”。"
        )

    if any(term in lowered for term in ("新闻源", "媒体", "来源")):
        if country is None:
            return "新闻源问答需要先明确国家。请直接问“尼日利亚的新闻源有哪些”这类问题。"
        records = list_media_sources_by_country(country)
        if not records:
            return "当前已接入数据中，暂未整理出可直接回答的新闻源清单。"
        names = [record["name"] for record in records if record["name"]]
        return _format_inventory_list(
            f"{_COUNTRY_DISPLAY_NAMES[country]}当前重点跟踪的新闻源有",
            names,
        )

    if "监管机构" in normalized:
        if country is None:
            return _MISSING_REGULATOR_COUNTRY_GUIDANCE
        records = list_regulator_sources_by_country(country)
        if not records:
            return "当前已接入数据中，暂未整理出可直接回答的监管机构清单。"
        names = [record["name"] for record in records if record["name"]]
        return _format_inventory_list(f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的监管机构有", names)

    if _is_regulator_bucket_followup_query(normalized):
        if country is None:
            return _MISSING_REGULATOR_COUNTRY_GUIDANCE
        records = list_regulator_sources_by_country(country)
        if not records:
            return "当前已接入数据中，暂未整理出可直接回答的监管机构清单。"
        names = [record["name"] for record in records if record["name"]]
        return _format_inventory_list(f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的监管机构有", names)

    if _is_institution_name_query(normalized):
        if country is None:
            return "机构名称问答需要先明确国家。请直接问“尼日利亚某监管机构名称是什么”这类问题。"
        records = list_regulator_sources_by_country(country)
        if not records:
            return "当前已接入数据中，暂未整理出可直接回答的监管机构清单。"
        matched = _match_named_regulator(normalized, country, records)
        if matched:
            return f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的对应监管机构名称是：{matched}"
        names = [record["name"] for record in records if record["name"]]
        if len(names) == 1:
            return f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的对应监管机构名称是：{names[0]}"
        visible = "、".join(names[:5])
        return f"{_COUNTRY_DISPLAY_NAMES[country]}当前跟踪的监管机构候选有：{visible}"

    overview = get_inventory_source_type_overview()
    return (
        "当前跟踪的数据源类型概览："
        f"监管机构类 {overview['regulator']} 个，"
        f"政府/立法类 {overview['government_or_legislature']} 个，"
        f"税务/金融类 {overview['tax_or_finance']} 个，"
        f"可信媒体类 {overview['credible_media']} 个。"
    )
