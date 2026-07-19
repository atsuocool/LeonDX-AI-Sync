"""Open WebUI API client with version-sensitive endpoints in one module."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from leondx_ai_sync.domain.models import Knowledge, KnowledgeRegistration, UploadedFile

# Keep endpoint differences isolated here so application and CLI code remain stable.
HEALTH_ENDPOINT = "/health"
VERSION_ENDPOINT = "/api/version"
LEGACY_CONFIG_ENDPOINT = "/api/config"
KNOWLEDGE_LIST_ENDPOINT = "/api/v1/knowledge/"
KNOWLEDGE_DETAIL_ENDPOINT = "/api/v1/knowledge/{knowledge_id}"
FILE_UPLOAD_ENDPOINT = "/api/v1/files/"
FILE_PROCESS_STATUS_ENDPOINT = "/api/v1/files/{file_id}/process/status"
KNOWLEDGE_FILE_ADD_ENDPOINT = "/api/v1/knowledge/{knowledge_id}/file/add"


class OpenWebUIAPIError(RuntimeError):
    """Sanitized error shared by every Open WebUI API operation."""

    def __init__(
        self,
        message: str,
        *,
        operation: str,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.operation = operation
        self.status_code = status_code


class OpenWebUIConnectionError(OpenWebUIAPIError):
    """Backward-compatible error type for the health check."""


class OpenWebUIClient:
    """Small synchronous client for manual Open WebUI Knowledge operations."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        health_path: str = HEALTH_ENDPOINT,
        timeout_seconds: float = 10.0,
        processing_timeout_seconds: float = 60.0,
        poll_interval_seconds: float = 0.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._health_path = health_path
        self._timeout_seconds = timeout_seconds
        self._processing_timeout_seconds = processing_timeout_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._transport = transport

    def __repr__(self) -> str:
        api_key = "<redacted>" if self._api_key else None
        return (
            f"{type(self).__name__}(base_url={self._base_url!r}, "
            f"api_key={api_key!r}, timeout_seconds={self._timeout_seconds!r})"
        )

    def check_health(self) -> bool:
        """Check the public liveness endpoint without sending the API key."""

        payload = self._request_json(
            "GET",
            self._health_path,
            operation="health check",
            authenticated=False,
            error_type=OpenWebUIConnectionError,
        )
        if not isinstance(payload, dict) or payload.get("status") is not True:
            raise OpenWebUIConnectionError(
                "Open WebUIのhealthレスポンスが正常状態ではありません",
                operation="health check",
            )
        return True

    def check_connection(self) -> None:
        """Preserve the v0.1 connection-check interface."""

        self.check_health()

    def get_version(self) -> str:
        """Return the Open WebUI version, with a legacy config fallback."""

        try:
            payload = self._request_json(
                "GET",
                VERSION_ENDPOINT,
                operation="version retrieval",
                authenticated=False,
            )
        except OpenWebUIAPIError as error:
            if error.status_code != 404:
                raise
            payload = self._request_json(
                "GET",
                LEGACY_CONFIG_ENDPOINT,
                operation="legacy version retrieval",
                authenticated=False,
            )

        if isinstance(payload, dict) and isinstance(payload.get("version"), str):
            return payload["version"]
        raise OpenWebUIAPIError(
            "Open WebUIのversionレスポンスを解釈できません",
            operation="version retrieval",
        )

    def list_knowledge(self) -> tuple[Knowledge, ...]:
        """Return all visible Knowledge entries for old and paginated APIs."""

        results: list[Knowledge] = []
        page = 1
        while True:
            payload = self._request_json(
                "GET",
                KNOWLEDGE_LIST_ENDPOINT,
                operation="Knowledge list retrieval",
                authenticated=True,
                params={"page": page},
            )

            if isinstance(payload, list):
                return tuple(self._parse_knowledge(item) for item in payload)
            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise OpenWebUIAPIError(
                    "Open WebUIのKnowledge一覧レスポンスを解釈できません",
                    operation="Knowledge list retrieval",
                )

            items = payload["items"]
            results.extend(self._parse_knowledge(item) for item in items)
            total = payload.get("total")
            if not items or not isinstance(total, int) or len(results) >= total:
                break
            page += 1
            if page > 1000:
                raise OpenWebUIAPIError(
                    "Knowledge一覧のページ数が上限を超えました",
                    operation="Knowledge list retrieval",
                )

        return tuple(results)

    def get_knowledge(self, knowledge_id: str) -> Knowledge:
        """Validate the target Knowledge before creating an uploaded file."""

        knowledge_id = self._validate_identifier(knowledge_id, "Knowledge ID")
        payload = self._request_json(
            "GET",
            KNOWLEDGE_DETAIL_ENDPOINT.format(knowledge_id=knowledge_id),
            operation="Knowledge retrieval",
            authenticated=True,
        )
        return self._parse_knowledge(payload)

    def upload_file(self, markdown_file: str | Path) -> UploadedFile:
        """Upload one Markdown file and start Open WebUI processing."""

        path = Path(markdown_file)
        if path.suffix != ".md" or not path.is_file() or path.is_symlink():
            raise OpenWebUIAPIError(
                "アップロード対象は通常の.mdファイルである必要があります",
                operation="file upload",
            )

        try:
            with path.open("rb") as file:
                payload = self._request_json(
                    "POST",
                    FILE_UPLOAD_ENDPOINT,
                    operation="file upload",
                    authenticated=True,
                    params={"process": "true", "process_in_background": "true"},
                    files={"file": (path.name, file, "text/markdown")},
                )
        except OSError:
            raise OpenWebUIAPIError(
                f"Markdownファイルを開けません: {path.name}",
                operation="file upload",
            ) from None

        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            raise OpenWebUIAPIError(
                "Open WebUIのfile uploadレスポンスを解釈できません",
                operation="file upload",
            )
        filename = payload.get("filename")
        file_id = self._validate_identifier(payload["id"], "File ID")
        return UploadedFile(
            id=file_id,
            filename=filename if isinstance(filename, str) else path.name,
        )

    def wait_for_file_processing(self, file_id: str) -> None:
        """Wait until asynchronous extraction finishes, without exceeding the overall limit."""

        file_id = self._validate_identifier(file_id, "File ID")
        deadline = time.monotonic() + self._processing_timeout_seconds
        while True:
            payload = self._request_json(
                "GET",
                FILE_PROCESS_STATUS_ENDPOINT.format(file_id=file_id),
                operation="file processing status",
                authenticated=True,
            )
            status = payload.get("status") if isinstance(payload, dict) else None
            if status == "completed":
                return
            if status in {"failed", "not_found"}:
                raise OpenWebUIAPIError(
                    f"Open WebUIのファイル処理が失敗しました: status={status}",
                    operation="file processing status",
                )
            if time.monotonic() >= deadline:
                raise OpenWebUIAPIError(
                    "Open WebUIのファイル処理が"
                    f"{self._processing_timeout_seconds:g}秒以内に完了しませんでした",
                    operation="file processing status",
                )
            time.sleep(self._poll_interval_seconds)

    def add_file_to_knowledge(self, knowledge_id: str, file_id: str) -> None:
        """Register an already processed file with the selected Knowledge."""

        knowledge_id = self._validate_identifier(knowledge_id, "Knowledge ID")
        file_id = self._validate_identifier(file_id, "File ID")
        self._request_json(
            "POST",
            KNOWLEDGE_FILE_ADD_ENDPOINT.format(knowledge_id=knowledge_id),
            operation="Knowledge file registration",
            authenticated=True,
            json={"file_id": file_id},
        )

    def register_markdown(
        self, markdown_file: str | Path, knowledge_id: str
    ) -> KnowledgeRegistration:
        """Validate Knowledge, upload, wait for processing, and register one Markdown."""

        knowledge = self.get_knowledge(knowledge_id)
        if knowledge.write_access is False:
            raise OpenWebUIAPIError(
                "指定されたKnowledgeへの書き込み権限がありません",
                operation="Knowledge validation",
                status_code=403,
            )
        uploaded = self.upload_file(markdown_file)
        self.wait_for_file_processing(uploaded.id)
        self.add_file_to_knowledge(knowledge.id, uploaded.id)
        return KnowledgeRegistration(
            knowledge_id=knowledge.id,
            file_id=uploaded.id,
            filename=uploaded.filename,
        )

    def _request_json(
        self,
        method: str,
        endpoint: str,
        *,
        operation: str,
        authenticated: bool,
        error_type: type[OpenWebUIAPIError] = OpenWebUIAPIError,
        **kwargs: Any,
    ) -> Any:
        if authenticated and not self._api_key:
            raise error_type(
                "Open WebUI APIキーが未設定です。LEONDX_OPEN_WEBUI_API_KEYを設定してください",
                operation=operation,
            )

        headers = {"Accept": "application/json", "User-Agent": "LeonDX-AI-Sync/0.2"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self._api_key}"

        network_failed = False
        try:
            with httpx.Client(
                timeout=self._timeout_seconds,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = client.request(
                    method,
                    f"{self._base_url}{endpoint}",
                    headers=headers,
                    **kwargs,
                )
        except httpx.HTTPError:
            network_failed = True

        if network_failed:
            raise error_type(
                f"Open WebUIとの通信に失敗しました: {operation}",
                operation=operation,
            )
        if not response.is_success:
            message = self._status_error_message(operation, response.status_code)
            raise error_type(
                message,
                operation=operation,
                status_code=response.status_code,
            )

        json_failed = False
        try:
            payload = response.json()
        except ValueError:
            json_failed = True
            payload = None
        if json_failed:
            raise error_type(
                f"Open WebUIからJSONではないレスポンスを受信しました: {operation}",
                operation=operation,
                status_code=response.status_code,
            )
        return payload

    @staticmethod
    def _status_error_message(operation: str, status_code: int) -> str:
        if status_code in {401, 403}:
            return f"Open WebUIの認証または権限確認に失敗しました: HTTP {status_code}"
        return f"Open WebUI APIが処理を拒否しました: {operation}, HTTP {status_code}"

    @staticmethod
    def _parse_knowledge(payload: Any) -> Knowledge:
        if not isinstance(payload, dict):
            raise OpenWebUIAPIError(
                "Open WebUIのKnowledgeレスポンスを解釈できません",
                operation="Knowledge response parsing",
            )
        knowledge_id = payload.get("id")
        name = payload.get("name")
        if not isinstance(knowledge_id, str) or not isinstance(name, str):
            raise OpenWebUIAPIError(
                "Open WebUIのKnowledgeレスポンスにidまたはnameがありません",
                operation="Knowledge response parsing",
            )
        description = payload.get("description")
        write_access = payload.get("write_access")
        return Knowledge(
            id=OpenWebUIClient._validate_identifier(knowledge_id, "Knowledge ID"),
            name=name,
            description=description if isinstance(description, str) else "",
            write_access=write_access if isinstance(write_access, bool) else None,
        )

    @staticmethod
    def _validate_identifier(value: str, label: str) -> str:
        value = value.strip()
        if not value or any(character in value for character in "/?#"):
            raise OpenWebUIAPIError(
                f"Open WebUIの{label}が安全な形式ではありません",
                operation="identifier validation",
            )
        if any(not character.isprintable() for character in value):
            raise OpenWebUIAPIError(
                f"Open WebUIの{label}に制御文字が含まれています",
                operation="identifier validation",
            )
        return value
