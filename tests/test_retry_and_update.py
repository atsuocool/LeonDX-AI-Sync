import json

import httpx
import pytest

from leondx_ai_sync.infrastructure.open_webui.client import OpenWebUIAPIError, OpenWebUIClient


def test_retries_timeout_429_and_500_without_real_sleep() -> None:
    statuses = [429, 500, 200]
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status = statuses.pop(0)
        return httpx.Response(status, json={"items": [], "total": 0})

    client = OpenWebUIClient(
        "https://example.test",
        api_key="secret",
        transport=httpx.MockTransport(handler),
        sleeper=sleeps.append,
        max_retries=3,
    )
    assert client.list_knowledge() == ()
    assert sleeps == [1.0, 2.0]


def test_retries_transport_error() -> None:
    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("unavailable", request=request)
        return httpx.Response(200, json={"items": [], "total": 0})

    client = OpenWebUIClient(
        "https://example.test",
        api_key="secret",
        transport=httpx.MockTransport(handler),
        sleeper=sleeps.append,
    )
    assert client.list_knowledge() == ()
    assert sleeps == [1.0]


def test_does_not_retry_authentication_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"detail": "secret response"})

    client = OpenWebUIClient(
        "https://example.test",
        api_key="secret",
        transport=httpx.MockTransport(handler),
        sleeper=lambda _: pytest.fail("must not sleep"),
    )
    with pytest.raises(OpenWebUIAPIError) as error:
        client.list_knowledge()
    assert calls == 1
    assert "secret response" not in str(error.value)


def test_content_update_remove_and_404_check_use_confirmed_endpoints() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("missing"):
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"ok": True})

    client = OpenWebUIClient(
        "https://example.test",
        api_key="secret",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    )
    assert client.file_exists("missing") is False
    client.update_file_content("file-1", "private markdown")
    client.remove_file_from_knowledge("knowledge-1", "file-1")
    assert json.loads(requests[1].content) == {"content": "private markdown"}
    assert requests[2].url.params["delete_file"] == "false"
