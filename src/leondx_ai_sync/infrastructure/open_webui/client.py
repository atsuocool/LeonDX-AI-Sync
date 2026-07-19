"""Minimal Open WebUI HTTP client used for connection checks."""

from __future__ import annotations

import httpx


class OpenWebUIConnectionError(RuntimeError):
    """Raised when Open WebUI cannot be reached successfully."""


class OpenWebUIClient:
    """Perform a TLS-verified Open WebUI health check."""

    def __init__(
        self,
        base_url: str,
        *,
        health_path: str = "/health",
        timeout_seconds: float = 10.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._health_path = health_path
        self._timeout_seconds = timeout_seconds

    def check_connection(self) -> None:
        """Raise a sanitized error unless Open WebUI returns a successful response."""

        url = f"{self._base_url}{self._health_path}"
        try:
            with httpx.Client(timeout=self._timeout_seconds) as client:
                # /health is a public liveness endpoint. Never send the API key to it.
                response = client.get(url, headers={"User-Agent": "LeonDX-AI-Sync/0.1"})
        except httpx.HTTPError as error:
            raise OpenWebUIConnectionError(
                f"Open WebUIへ接続できません: {self._base_url}"
            ) from error

        if not response.is_success:
            raise OpenWebUIConnectionError(
                f"Open WebUIの接続確認に失敗しました: HTTP {response.status_code}"
            )
