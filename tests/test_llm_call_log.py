"""Full text-LLM call log: capture, redaction, retention, clearing and the owner-only API."""

from __future__ import annotations

import pytest

from novelvideo import llm_call_log


@pytest.fixture(autouse=True)
def runtime_dir(tmp_path, monkeypatch):
    from novelvideo import config

    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.delenv("LLM_CALL_LOG_ENABLED", raising=False)
    monkeypatch.delenv("LLM_CALL_LOG_MAX_MB", raising=False)
    return tmp_path / "runtime"


def _record(**overrides):
    kwargs = dict(
        source="pydantic_ai",
        model="deepseek-v4-pro",
        request={"messages": [{"role": "user", "content": "hello"}]},
        response={"parts": [{"content": "hi"}]},
        duration_ms=12,
        input_tokens=3,
        output_tokens=1,
        tags={"task_type": "build_characters", "task_id": "t1", "project_id": "p1"},
    )
    kwargs.update(overrides)
    llm_call_log.record_call(**kwargs)


def test_record_list_get_round_trip():
    _record()
    page = llm_call_log.list_calls()
    assert len(page["items"]) == 1
    item = page["items"][0]
    assert item["task_type"] == "build_characters"
    assert item["status"] == "ok"
    assert "request_json" not in item

    full = llm_call_log.get_call(item["id"])
    assert full["request"] == {"messages": [{"role": "user", "content": "hello"}]}
    assert full["response"] == {"parts": [{"content": "hi"}]}


def test_errors_are_recorded_with_status_error():
    _record(response=None, error=RuntimeError("upstream 502"))
    item = llm_call_log.list_calls(status="error")["items"][0]
    assert item["error"] == "RuntimeError: upstream 502"


def test_filters_and_pagination():
    for index in range(5):
        _record(tags={"task_type": "a" if index % 2 else "b", "task_id": "", "project_id": ""})
    assert len(llm_call_log.list_calls(task_type="a")["items"]) == 2
    first = llm_call_log.list_calls(limit=2)
    assert len(first["items"]) == 2 and first["next_before_id"]
    rest = llm_call_log.list_calls(limit=10, before_id=first["next_before_id"])
    assert len(rest["items"]) == 3 and rest["next_before_id"] is None


def test_secrets_and_binary_payloads_are_not_stored():
    _record(
        request={
            "api_key": "sk-supersecretvalue123",
            "headers": {"Authorization": "Bearer abc"},
            "messages": [
                {"content": "key is sk-abcdefghijklmnop"},
                {"kind": "binary", "data": "QUJD" * 10, "media_type": "image/png"},
            ],
        }
    )
    full = llm_call_log.get_call(llm_call_log.list_calls()["items"][0]["id"])
    text = str(full["request"])
    assert "supersecret" not in text and "abcdefghijklmnop" not in text
    assert "headers" not in full["request"] and "api_key" not in full["request"]
    assert full["request"]["messages"][1]["data"] == "<30 bytes image/png>"


def test_retention_drops_oldest_calls(monkeypatch):
    monkeypatch.setenv("LLM_CALL_LOG_MAX_MB", "1")
    big = "x" * 300_000
    for _ in range(6):
        _record(request={"prompt": big})
    items = llm_call_log.list_calls(limit=50)["items"]
    assert sum(item["bytes"] for item in items) <= 1024 * 1024
    assert len(items) < 6


def test_disabled_log_records_nothing(monkeypatch):
    monkeypatch.setenv("LLM_CALL_LOG_ENABLED", "false")
    _record()
    monkeypatch.delenv("LLM_CALL_LOG_ENABLED")
    assert llm_call_log.list_calls()["items"] == []


def test_clear_removes_everything_and_reports_stats():
    _record()
    _record()
    assert llm_call_log.stats()["count"] == 2
    result = llm_call_log.clear_calls()
    assert result["deleted"] == 2
    assert llm_call_log.stats()["count"] == 0


def test_write_failure_never_raises(monkeypatch):
    def broken():
        raise OSError("disk full")

    monkeypatch.setattr(llm_call_log, "_connect", broken)
    _record()  # must not raise


async def test_pydantic_ai_model_request_is_logged(monkeypatch):
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.usage import RequestUsage

    from novelvideo import config

    async def fake_request(self, messages, settings, parameters):
        return ModelResponse(
            parts=[TextPart("hi there")],
            model_name=self.model_name,
            usage=RequestUsage(input_tokens=7, output_tokens=2),
        )

    monkeypatch.setattr(OpenAIChatModel, "request", fake_request)
    model = config._newapi_text_openai_model(
        "deepseek-v4-pro",
        api_key="sk-testkeyvalue1234",
        base_url="http://127.0.0.1:9/v1",
        timeout_seconds=5,
        profile=None,
    )
    await model.request(
        [ModelRequest(parts=[UserPromptPart(content="extract characters")])],
        None,
        ModelRequestParameters(),
    )

    item = llm_call_log.list_calls()["items"][0]
    assert item["source"] == "pydantic_ai"
    assert item["model"] == "deepseek-v4-pro"
    assert (item["input_tokens"], item["output_tokens"]) == (7, 2)
    full = llm_call_log.get_call(item["id"])
    assert "extract characters" in str(full["request"]["messages"])
    assert full["response"]["parts"][0]["content"] == "hi there"
    assert "sk-testkeyvalue1234" not in str(full)


async def test_litellm_wrapper_logs_once(monkeypatch):
    litellm = pytest.importorskip("litellm")

    class Usage:
        prompt_tokens = 4
        completion_tokens = 5

    class Response:
        usage = Usage()

        def model_dump(self, mode="json"):
            return {"choices": [{"message": {"content": "ok"}}]}

    async def original(*args, **kwargs):
        return Response()

    monkeypatch.setattr(litellm, "acompletion", original)
    llm_call_log.install_litellm_call_log()
    llm_call_log.install_litellm_call_log()
    await litellm.acompletion(
        model="openai/deepseek-v4-pro",
        messages=[{"role": "user", "content": "hello"}],
        api_key="sk-hiddenkey123456",
    )

    items = llm_call_log.list_calls()["items"]
    assert len(items) == 1
    assert items[0]["source"] == "litellm"
    assert (items[0]["input_tokens"], items[0]["output_tokens"]) == (4, 5)
    full = llm_call_log.get_call(items[0]["id"])
    assert full["response"] == {"choices": [{"message": {"content": "ok"}}]}
    assert "sk-hiddenkey" not in str(full)


def test_api_is_owner_only_and_clears(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from novelvideo.api.auth import get_api_user
    from novelvideo.api.routes import llm_logs

    app = FastAPI()
    app.include_router(llm_logs.router, prefix="/api/v1")
    role = {"value": "owner"}
    app.dependency_overrides[get_api_user] = lambda: {"role": role["value"]}
    client = TestClient(app)

    _record()
    listing = client.get("/api/v1/llm-logs").json()
    assert listing["ok"] and len(listing["data"]["items"]) == 1
    call_id = listing["data"]["items"][0]["id"]
    assert client.get(f"/api/v1/llm-logs/{call_id}").json()["data"]["model"] == "deepseek-v4-pro"
    stats = client.get("/api/v1/llm-logs/stats").json()["data"]
    assert stats["count"] == 1 and stats["task_types"] == ["build_characters"]
    assert client.get("/api/v1/llm-logs/999").status_code == 404

    role["value"] = "editor"
    assert client.get("/api/v1/llm-logs").status_code == 403

    role["value"] = "owner"
    assert client.delete("/api/v1/llm-logs").json()["data"]["deleted"] == 1
    assert client.get("/api/v1/llm-logs").json()["data"]["items"] == []
