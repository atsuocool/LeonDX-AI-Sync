import json
from pathlib import Path

import httpx
import pytest

from leondx_ai_sync.infrastructure.open_webui.client import (
    OpenWebUIAPIError,
    OpenWebUIClient,
)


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
