import json
import logging
from pathlib import Path

import httpx
import pytest

from leondx_ai_sync.infrastructure.open_webui.client import (
    OpenWebUIAPIError,
    OpenWebUIClient,
)
from leondx_ai_sync.logging_config import configure_logging


def test_inspect_list_and_register_markdown(tmp_path: Path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": True})
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.8.12"})
        if path == "/api/v1/knowledge/":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "knowledge-1",
                            "name": "Technical Notes",
                            "description": "Test collection",
                            "write_access": True,
                        }
                    ],
                    "total": 1,
                },
            )
        if path == "/api/v1/knowledge/knowledge-1" and request.method == "GET":
            return httpx.Response(
                200,
                json={"id": "knowledge-1", "name": "Technical Notes", "write_access": True},
            )
        if path == "/api/v1/files/" and request.method == "POST":
            assert "note.md" in request.content.decode("utf-8")
            return httpx.Response(200, json={"id": "file-1", "filename": "note.md"})
        if path == "/api/v1/files/file-1/process/status":
            return httpx.Response(200, json={"status": "completed"})
        if path == "/api/v1/knowledge/knowledge-1/file/add":
            assert json.loads(request.content) == {"file_id": "file-1"}
            return httpx.Response(200, json={"id": "knowledge-1", "name": "Technical Notes"})
        return httpx.Response(404, json={"detail": "not found"})

    secret = "test-api-secret"
    client = OpenWebUIClient(
        "https://open-webui.example.test///",
        api_key=secret,
        transport=httpx.MockTransport(handler),
        poll_interval_seconds=0,
    )
    markdown = tmp_path / "note.md"
    markdown.write_text("# Test", encoding="utf-8")

    assert client.check_health() is True
    assert client.get_version() == "0.8.12"
    assert client.list_knowledge()[0].id == "knowledge-1"
    result = client.register_markdown(markdown, "knowledge-1")

    assert result.file_id == "file-1"
    assert result.knowledge_id == "knowledge-1"
    assert secret not in repr(client)
    assert requests[0].headers.get("Authorization") is None
    assert requests[1].headers.get("Authorization") is None
    for request in requests[2:]:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        assert "//api/" not in str(request.url)


def test_list_knowledge_supports_paginated_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page")
        item = {"id": f"knowledge-{page}", "name": f"Knowledge {page}"}
        return httpx.Response(200, json={"items": [item], "total": 2})

    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    assert [item.id for item in client.list_knowledge()] == ["knowledge-1", "knowledge-2"]


def test_version_and_knowledge_support_legacy_responses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(404, json={"detail": "not found"})
        if request.url.path == "/api/config":
            return httpx.Response(200, json={"version": "0.5.0"})
        if request.url.path == "/api/v1/knowledge/":
            return httpx.Response(200, json=[{"id": "legacy-1", "name": "Legacy"}])
        return httpx.Response(404, json={"detail": "not found"})

    client = OpenWebUIClient(
        "https://open-webui.example.test/",
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    assert client.get_version() == "0.5.0"
    assert client.list_knowledge()[0].id == "legacy-1"


def test_api_error_does_not_expose_api_key_or_response_body() -> None:
    secret = "highly-sensitive-api-key"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": f"invalid token {secret}"})

    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key=secret,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(OpenWebUIAPIError) as captured:
        client.list_knowledge()

    assert captured.value.status_code == 401
    assert secret not in str(captured.value)
    assert secret not in repr(captured.value)
    assert secret not in repr(client)


def test_knowledge_add_400_exposes_only_sanitized_opt_in_diagnostics(caplog) -> None:
    secret = "highly-sensitive-api-key"

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"file_id": "file-1"}
        return httpx.Response(
            400,
            json={
                "detail": "vector processing failed",
                "authorization": f"Bearer {secret}",
                "nested": {"token": secret},
            },
        )

    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key=secret,
        transport=httpx.MockTransport(handler),
        max_retries=0,
    )
    logger_name = "leondx_ai_sync.infrastructure.open_webui.client"
    with (
        caplog.at_level(logging.DEBUG, logger=logger_name),
        pytest.raises(OpenWebUIAPIError) as captured,
    ):
        client.add_file_to_knowledge("knowledge-1", "file-1")

    error = captured.value
    assert error.status_code == 400
    assert error.diagnostic_request_json_keys == ("file_id",)
    assert error.diagnostic_response_json == {
        "detail": "vector processing failed",
        "authorization": "<redacted>",
        "nested": {"token": "<redacted>"},
    }
    assert "status_code=400" in caplog.text
    assert "request_json_keys=('file_id',)" in caplog.text
    assert "vector processing failed" in caplog.text
    assert secret not in caplog.text
    assert "vector processing failed" not in str(error)
    assert "vector processing failed" not in repr(error)


def test_non_knowledge_add_error_never_captures_response_json() -> None:
    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key="secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(400, json={"detail": "must stay hidden"})
        ),
        max_retries=0,
    )
    with pytest.raises(OpenWebUIAPIError) as captured:
        client.list_knowledge()
    assert captured.value.diagnostic_response_json is None
    assert captured.value.diagnostic_request_json_keys == ()
    assert "must stay hidden" not in str(captured.value)


def test_knowledge_add_duplicate_content_has_safe_machine_readable_code() -> None:
    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key="secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400, json={"detail": "Duplicate content detected in knowledge"}
            )
        ),
        max_retries=0,
    )
    with pytest.raises(OpenWebUIAPIError) as captured:
        client.add_file_to_knowledge("knowledge-1", "file-1")
    assert captured.value.error_code == "duplicate_content"
    assert "Duplicate content" not in str(captured.value)


def test_knowledge_add_response_json_is_not_written_at_normal_log_level(caplog) -> None:
    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key="secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(400, json={"detail": "debug-only detail"})
        ),
        max_retries=0,
    )
    logger_name = "leondx_ai_sync.infrastructure.open_webui.client"
    with caplog.at_level(logging.INFO, logger=logger_name), pytest.raises(OpenWebUIAPIError):
        client.add_file_to_knowledge("knowledge-1", "file-1")
    assert "debug-only detail" not in caplog.text


def test_configure_logging_debug_emits_knowledge_add_diagnostic(capsys) -> None:
    secret = "diagnostic-secret"
    client = OpenWebUIClient(
        "https://open-webui.example.test",
        api_key=secret,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400,
                json={"detail": "real-config diagnostic", "token": secret},
            )
        ),
        max_retries=0,
    )
    try:
        configure_logging("DEBUG", api_key=secret)
        with pytest.raises(OpenWebUIAPIError):
            client.add_file_to_knowledge("knowledge-1", "file-1")
        output = capsys.readouterr().err
        assert "DEBUG Knowledge add HTTP 400 diagnostic" in output
        assert "status_code=400" in output
        assert "response_json={'detail': 'real-config diagnostic', 'token': '<redacted>'}" in output
        assert "request_json_keys=('file_id',)" in output
        assert secret not in output
    finally:
        configure_logging("WARNING")
