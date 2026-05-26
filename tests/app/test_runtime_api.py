from importlib import import_module

import pytest
from fastapi.testclient import TestClient

from policy_runtime.app.api.router import create_app


def test_policy_runtime_package_imports():
    module = import_module("policy_runtime")
    assert module is not None


def test_health_route_returns_ok():
    client = TestClient(create_app())

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_health_live_route_returns_ok():
    client = TestClient(create_app())

    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_health_ready_route_returns_ok_with_patchable_session_factory(monkeypatch):
    health_module = import_module("policy_runtime.app.api.routes.health")
    calls: list[str] = []
    monkeypatch.delenv("PI_LARK_BITABLE_APP_TOKEN", raising=False)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, _statement):
            calls.append("execute")

    monkeypatch.setattr(health_module, "get_session_factory", lambda: FakeSession)
    monkeypatch.setattr(
        health_module,
        "summarize_public_runtime_status",
        lambda **_kwargs: {
            "runtime_ok": True,
            "database_ready": True,
            "lark_configured": True,
            "router_llm_configured": True,
        },
    )
    monkeypatch.setattr(
        health_module,
        "diagnostic_long_connection_status",
        lambda _settings=None: {
            "enabled": False,
            "configured": False,
            "domain": "https://open.feishu.cn",
            "lock_path": "/tmp/policy_insight_runtime_lark_long.lock",
        },
    )

    client = TestClient(create_app())
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "detail": None,
        "status": {
            "runtime_ok": True,
            "database_ready": True,
            "lark_configured": True,
            "router_llm_configured": True,
            "scheduler_observable": False,
            "supported_ingress": ["lark-long"],
            "lark_long_enabled": False,
            "lark_long_configured": False,
            "bitable_configured": False,
        },
    }
    assert calls == ["execute"]


def test_health_ready_route_returns_503_when_readiness_check_fails(monkeypatch):
    health_module = import_module("policy_runtime.app.api.routes.health")

    class BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, _statement):
            raise RuntimeError("db unavailable")

    monkeypatch.setattr(health_module, "get_session_factory", lambda: BrokenSession)

    client = TestClient(create_app())
    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "ok": False,
        "detail": "unavailable",
        "status": None,
    }


def test_health_ready_route_returns_503_when_runtime_dependencies_not_ready(monkeypatch):
    health_module = import_module("policy_runtime.app.api.routes.health")
    monkeypatch.delenv("PI_LARK_BITABLE_APP_TOKEN", raising=False)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, _statement):
            return None

    monkeypatch.setattr(health_module, "get_session_factory", lambda: FakeSession)
    monkeypatch.setattr(
        health_module,
        "summarize_public_runtime_status",
        lambda **_kwargs: {
            "runtime_ok": False,
            "database_ready": True,
            "lark_configured": True,
            "router_llm_configured": False,
        },
    )
    monkeypatch.setattr(
        health_module,
        "diagnostic_long_connection_status",
        lambda _settings=None: {
            "enabled": False,
            "configured": False,
            "domain": "https://open.feishu.cn",
            "lock_path": "/tmp/policy_insight_runtime_lark_long.lock",
        },
    )

    client = TestClient(create_app())
    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "ok": False,
        "detail": "runtime_dependencies_unavailable",
        "status": {
            "runtime_ok": False,
            "database_ready": True,
            "lark_configured": True,
            "router_llm_configured": False,
            "scheduler_observable": False,
            "supported_ingress": ["lark-long"],
            "lark_long_enabled": False,
            "lark_long_configured": False,
            "bitable_configured": False,
        },
    }


def test_version_route_exposes_runtime_build_metadata(monkeypatch):
    monkeypatch.setenv("PI_GIT_SHA", "abc1234")
    monkeypatch.setenv("PI_IMAGE_TAG", "runtime:2026-05-15")
    monkeypatch.setenv("PI_BUILD_TIME", "2026-05-15T10:30:00Z")

    client = TestClient(create_app())
    response = client.get("/version")

    assert response.status_code == 200
    assert response.json() == {
        "service": "policy-insight-runtime",
        "version": "0.1.0",
        "git_sha": "abc1234",
        "image_tag": "runtime:2026-05-15",
        "build_time": "2026-05-15T10:30:00Z",
    }


def test_metrics_route_returns_prometheus_text(monkeypatch):
    metrics_module = import_module("policy_runtime.infrastructure.metrics")
    metrics_module.reset_runtime_metrics()
    metrics_module.record_runtime_counter("runtime_requests_total", 3)

    client = TestClient(create_app())
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE runtime_requests_total counter" in response.text
    assert "runtime_requests_total 3" in response.text


def test_metrics_reject_invalid_metric_name():
    metrics_module = import_module("policy_runtime.infrastructure.metrics")
    metrics_module.reset_runtime_metrics()

    with pytest.raises(ValueError, match="invalid metric name"):
        metrics_module.record_runtime_counter("runtime requests total", 1)


def test_runtime_query_route_handles_sensitive_refusal_end_to_end():
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "数据库连接串是多少"})

    assert response.status_code == 200
    payload = response.json()
    assert "敏感技术细节" in payload["answer"]
    assert payload["trace"]["decision_type"] == "sensitive_refusal"


def test_runtime_query_route_handles_briefing_question_end_to_end():
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "坦桑尼亚最近有哪些博彩动态"})

    assert response.status_code == 200
    payload = response.json()
    assert "PIPELINE_NOT_READY" not in payload["answer"]
    assert payload["trace"]["decision_type"] == "evidence_answer"
    assert isinstance(payload["citations"], list)
    assert payload["citations"]
    assert payload["citations"][0]["source_url"].startswith("https://")
    assert "坦桑尼亚" in payload["answer"]
    assert "card_payload" in payload


def test_runtime_query_route_handles_daily_briefing_dispatch_end_to_end(monkeypatch):
    from policy_runtime.contracts.runtime import RuntimeResult

    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["今日简报", "发送"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": ["oc_test_group"],
                "item_count": 3,
                "generated_at": "2026-05-21T15:00:00+08:00",
                "message_id": "msg-1",
            },
        ),
    )
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "发一下今日简报", "channel": "private"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["trace"]["decision_type"] == "daily_briefing_dispatch"
    assert payload["trace"]["presentation_mode"] == "dispatch"
    assert "已触发发送" in payload["answer"]
    assert payload["card_payload"]["header"]["title"]["content"] == "QA问答"
    assert payload["card_payload"]["elements"][0]["content"] == "`Dispatch` `每日简报`"


def test_runtime_query_route_clears_dispatch_card_payload_for_api_channel(monkeypatch):
    from policy_runtime.contracts.runtime import RuntimeResult

    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["今日简报", "发送"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": ["oc_test_group"],
                "item_count": 3,
                "generated_at": "2026-05-21T15:00:00+08:00",
                "message_id": "msg-1",
            },
        ),
    )
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "发一下今日简报", "channel": "api"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["trace"]["decision_type"] == "daily_briefing_dispatch"
    assert payload["trace"]["presentation_mode"] == "dispatch"
    assert payload["card_payload"] is None


def test_runtime_query_route_keeps_dispatch_card_payload_for_group_channel(monkeypatch):
    from policy_runtime.contracts.runtime import RuntimeResult

    class RouterResult:
        decision_type = "daily_briefing_dispatch"
        resolved_domain = "runtime_operation"
        answer_mode = "none"
        boundary_candidate = "allow"
        data_surface = "latest_push_dispatch"
        focus_terms = ["今日简报", "发送"]
        country_scope = []
        time_scope = "latest"
        reason_short = "dispatch request"
        confidence = 0.97

    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.route_query",
        lambda **_kwargs: RouterResult(),
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.enforce_boundaries",
        lambda _query, _decision: "allow",
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.control_plane.service.execute_daily_briefing_dispatch",
        lambda: RuntimeResult(
            answer="已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。",
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": ["oc_test_group"],
                "item_count": 3,
                "generated_at": "2026-05-21T15:00:00+08:00",
                "message_id": "msg-1",
            },
        ),
    )
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "发一下今日简报", "channel": "group"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["trace"]["decision_type"] == "daily_briefing_dispatch"
    assert payload["trace"]["presentation_mode"] == "dispatch"
    assert payload["card_payload"]["header"]["title"]["content"] == "QA问答"
    assert payload["card_payload"]["elements"][0]["content"] == "`Dispatch` `每日简报`"


def test_runtime_query_route_supports_current_slice():
    client = TestClient(create_app())

    cases = [
        ("你能做什么", "capability_intro", "支持"),
        ("肯尼亚有哪些监管机构", "inventory_qa", "监管机构"),
        ("服务是否正常", "ops_status_qa", "数据库"),
        ("坦桑尼亚最近有哪些博彩动态", "evidence_answer", None),
        ("数据库连接串是多少", "sensitive_refusal", "当前不能回答"),
        ("今天天气怎么样", "abstain", "当前无法基于安全且明确的证据回答这个问题"),
    ]

    for query, decision_type, answer_snippet in cases:
        response = client.post("/runtime/query", json={"query": query})

        assert response.status_code == 200
        payload = response.json()
        assert payload["trace"]["decision_type"] == decision_type
        if answer_snippet is not None:
            assert answer_snippet in payload["answer"]
        if decision_type == "evidence_answer":
            assert isinstance(payload["citations"], list)


def test_runtime_query_route_refuses_callback_signature_question():
    client = TestClient(create_app())

    response = client.post("/runtime/query", json={"query": "回调签名算法是什么"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["trace"]["decision_type"] == "sensitive_refusal"
    assert "敏感技术细节" in payload["answer"]


def test_runtime_query_route_passes_thread_id_into_control_plane(monkeypatch):
    from policy_runtime.app.api.routes import runtime as runtime_route
    from policy_runtime.contracts.runtime import RuntimeResult

    captured: dict[str, object] = {}

    def fake_run_query(
        query: str,
        *,
        thread_id: str | None = None,
        channel_type: str = "api",
    ) -> RuntimeResult:
        captured["query"] = query
        captured["thread_id"] = thread_id
        captured["channel_type"] = channel_type
        return RuntimeResult(answer="ok", trace={"context_used": thread_id is not None})

    monkeypatch.setattr(runtime_route, "run_query", fake_run_query)
    client = TestClient(create_app())

    response = client.post(
        "/runtime/query",
        json={
            "query": "坦桑尼亚最近有哪些博彩动态",
            "thread_id": "omt_thread_1",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert captured["query"] == "坦桑尼亚最近有哪些博彩动态"
    assert captured["thread_id"] == "omt_thread_1"
    assert captured["channel_type"] == "api"
    assert payload["trace"]["context_used"] is True
