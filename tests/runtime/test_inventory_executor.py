from policy_runtime.runtime.executors import inventory as inventory_executor


def test_execute_inventory_answer_uses_router_country_scope_when_query_is_implicit():
    answer = inventory_executor.execute_inventory_answer(
        "有哪些监管机构",
        country_scope=["TZ"],
    )

    assert answer.startswith("坦桑尼亚当前跟踪的监管机构有：")


def test_execute_inventory_answer_guides_supported_countries_when_country_is_missing():
    answer = inventory_executor.execute_inventory_answer("监管机构有哪些")

    assert answer == (
        "监管机构问答需要先明确国家。目前支持尼日利亚、肯尼亚、坦桑尼亚、乌干达。"
        "请直接问“尼日利亚有哪些监管机构”这类问题。"
    )


def test_execute_inventory_answer_returns_source_type_overview_without_country():
    answer = inventory_executor.execute_inventory_answer("数据源情况怎么样")

    assert answer.startswith("当前跟踪的数据源类型概览：")
    assert "监管机构类" in answer
    assert "可信媒体类" in answer


def test_execute_inventory_answer_reports_true_total_when_only_showing_first_eight(monkeypatch):
    monkeypatch.setattr(
        inventory_executor,
        "list_regulator_sources_by_country",
        lambda country: [{"name": f"机构{i}"} for i in range(1, 11)],
    )

    answer = inventory_executor.execute_inventory_answer("尼日利亚有哪些监管机构")

    assert "当前跟踪的监管机构有：共 10 个" in answer
    assert "当前展示 8 个" in answer


def test_execute_inventory_answer_returns_institution_name_for_name_question(monkeypatch):
    monkeypatch.setattr(
        inventory_executor,
        "list_regulator_sources_by_country",
        lambda country: [
            {"name": "Lagos State Lotteries and Gaming Authority"},
            {"name": "FCT Lottery Regulatory Office"},
        ],
    )

    answer = inventory_executor.execute_inventory_answer(
        "拉各斯州彩票与博彩监管名称是什么",
        country_scope=["NG"],
    )

    assert answer == "尼日利亚当前跟踪的对应监管机构名称是：Lagos State Lotteries and Gaming Authority"


def test_execute_inventory_answer_returns_country_scoped_source_breakdown(monkeypatch):
    monkeypatch.setattr(
        inventory_executor,
        "list_regulator_sources_by_country",
        lambda country: [{"name": "Reg A"}, {"name": "Reg B"}],
    )
    monkeypatch.setattr(
        inventory_executor,
        "list_media_sources_by_country",
        lambda country: [{"name": "Media A"}, {"name": "Media B"}, {"name": "Media C"}],
    )
    monkeypatch.setattr(
        inventory_executor,
        "list_government_sources_by_country",
        lambda country: [{"name": "Gov A"}],
        raising=False,
    )
    monkeypatch.setattr(
        inventory_executor,
        "list_tax_finance_sources_by_country",
        lambda country: [{"name": "Tax A"}],
        raising=False,
    )

    answer = inventory_executor.execute_inventory_answer("尼日利亚的数据源有哪些")

    assert answer.startswith("尼日利亚当前跟踪的数据源包括：")
    assert "监管机构类 2 个" in answer
    assert "政府/立法类 1 个" in answer
    assert "税务/金融类 1 个" in answer
    assert "可信媒体类 3 个" in answer


def test_execute_inventory_answer_expands_regulator_bucket_followup(monkeypatch):
    monkeypatch.setattr(
        inventory_executor,
        "list_regulator_sources_by_country",
        lambda country: [{"name": f"机构{i}"} for i in range(1, 8)],
    )

    answer = inventory_executor.execute_inventory_answer(
        "哪7个监管类机构？",
        country_scope=["NG"],
    )

    assert answer.startswith("尼日利亚当前跟踪的监管机构有：共 7 个")
    assert "机构1" in answer
    assert "机构7" in answer


def test_execute_inventory_answer_expands_generic_country_source_detail_followup(monkeypatch):
    monkeypatch.setattr(
        inventory_executor,
        "list_regulator_sources_by_country",
        lambda country: [{"name": "Reg A"}, {"name": "Reg B"}],
    )
    monkeypatch.setattr(
        inventory_executor,
        "list_media_sources_by_country",
        lambda country: [{"name": "Media A"}],
    )
    monkeypatch.setattr(
        inventory_executor,
        "list_government_sources_by_country",
        lambda country: [{"name": "Gov A"}],
        raising=False,
    )
    monkeypatch.setattr(
        inventory_executor,
        "list_tax_finance_sources_by_country",
        lambda country: [{"name": "Tax A"}],
        raising=False,
    )

    answer = inventory_executor.execute_inventory_answer(
        "能详细列一下吗",
        country_scope=["NG"],
    )

    assert answer.startswith("尼日利亚当前跟踪的数据源明细如下：")
    assert "监管机构类 2 个：Reg A、Reg B" in answer
    assert "政府/立法类 1 个：Gov A" in answer
    assert "税务/金融类 1 个：Tax A" in answer
    assert "可信媒体类 1 个：Media A" in answer
