"""Open WebUI API client with version-sensitive endpoints in one module."""

from __future__ import annotations

import logging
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
FILE_DETAIL_ENDPOINT = "/api/v1/files/{file_id}"
FILE_CONTENT_UPDATE_ENDPOINT = "/api/v1/files/{file_id}/data/content/update"
KNOWLEDGE_FILE_ADD_ENDPOINT = "/api/v1/knowledge/{knowledge_id}/file/add"
KNOWLEDGE_FILE_REMOVE_ENDPOINT = "/api/v1/knowledge/{knowledge_id}/file/remove"
KNOWLEDGE_FILE_ADD_OPERATION = "Knowledge file registration"

log = logging.getLogger(__name__)


class OpenWebUIAPIError(RuntimeError):
    """Sanitized error shared by every Open WebUI API operation."""

    def __init__(
        self,
        message: str,
        *,
        operation: str,
        status_code: int | None = None,
        diagnostic_response_json: Any = None,
        diagnostic_request_json_keys: tuple[str, ...] = (),
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.operation = operation
        self.status_code = status_code
        # Diagnostics are intentionally absent from str/repr. They are populated only for the
        # v0.10.2 Knowledge-add HTTP 400 case and are sanitized before being stored.
        self.diagnostic_response_json = diagnostic_response_json
        self.diagnostic_request_json_keys = diagnostic_request_json_keys
        self.error_code = error_code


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
        max_retries: int = 3,
        retry_base_seconds: float = 1.0,
        sleeper: Any = time.sleep,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._health_path = health_path
        self._timeout_seconds = timeout_seconds
        self._processing_timeout_seconds = processing_timeout_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._transport = transport
        self._max_retries = max_retries
        self._retry_base_seconds = retry_base_seconds
        self._sleeper = sleeper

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
            operation=KNOWLEDGE_FILE_ADD_OPERATION,
            authenticated=True,
            json={"file_id": file_id},
        )

    def file_exists(self, file_id: str) -> bool:
        """Return False only when Open WebUI explicitly reports a missing remote file."""

        file_id = self._validate_identifier(file_id, "File ID")
        try:
            self._request_json(
                "GET",
                FILE_DETAIL_ENDPOINT.format(file_id=file_id),
                operation="remote file verification",
                authenticated=True,
            )
        except OpenWebUIAPIError as error:
            if error.status_code == 404:
                return False
            raise
        return True

    def update_file_content(self, file_id: str, content: str) -> None:
        """Update extracted content and dependent embeddings, not physical file bytes."""

        file_id = self._validate_identifier(file_id, "File ID")
        self._request_json(
            "POST",
            FILE_CONTENT_UPDATE_ENDPOINT.format(file_id=file_id),
            operation="file content update",
            authenticated=True,
            json={"content": content},
        )

    def remove_file_from_knowledge(self, knowledge_id: str, file_id: str) -> None:
        """Remove only the Knowledge association; never globally delete the File object."""

        knowledge_id = self._validate_identifier(knowledge_id, "Knowledge ID")
        file_id = self._validate_identifier(file_id, "File ID")
        self._request_json(
            "POST",
            KNOWLEDGE_FILE_REMOVE_ENDPOINT.format(knowledge_id=knowledge_id),
            operation="Knowledge file removal",
            authenticated=True,
            params={"delete_file": "false"},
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

        headers = {"Accept": "application/json", "User-Agent": "LeonDX-AI-Sync/0.3"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self._api_key}"

        response: httpx.Response | None = None
        for attempt in range(self._max_retries + 1):
            for file_spec in kwargs.get("files", {}).values():
                if (
                    isinstance(file_spec, tuple)
                    and len(file_spec) >= 2
                    and hasattr(file_spec[1], "seek")
                ):
                    file_spec[1].seek(0)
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
            except httpx.TransportError:
                if attempt >= self._max_retries:
                    raise error_type(
                        f"Open WebUIとの通信に失敗しました: {operation}",
                        operation=operation,
                    ) from None
                self._sleeper(self._retry_base_seconds * (2**attempt))
                continue
            if (
                response.status_code == 429 or response.status_code >= 500
            ) and attempt < self._max_retries:
                self._sleeper(self._retry_base_seconds * (2**attempt))
                continue
            break

        if response is None:
            raise error_type(f"Open WebUIとの通信に失敗しました: {operation}", operation=operation)
        if not response.is_success:
            message = self._status_error_message(operation, response.status_code)
            response_json, request_json_keys = self._knowledge_add_diagnostics(
                response,
                operation=operation,
                request_json=kwargs.get("json"),
            )
            raise error_type(
                message,
                operation=operation,
                status_code=response.status_code,
                diagnostic_response_json=response_json,
                diagnostic_request_json_keys=request_json_keys,
                error_code=(
                    "duplicate_content"
                    if self._contains_duplicate_content(response_json)
                    else None
                ),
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

    def _knowledge_add_diagnostics(
        self,
        response: httpx.Response,
        *,
        operation: str,
        request_json: Any,
    ) -> tuple[Any, tuple[str, ...]]:
        """Capture sanitized details only for Knowledge-add HTTP 400 responses."""

        if operation != KNOWLEDGE_FILE_ADD_OPERATION or response.status_code != 400:
            return None, ()
        try:
            response_json = response.json()
        except ValueError:
            response_json = None
        sanitized = self._sanitize_diagnostic_value(response_json)
        request_keys = (
            tuple(sorted(str(key) for key in request_json))
            if isinstance(request_json, dict)
            else ()
        )
        log.debug(
            "Knowledge add HTTP 400 diagnostic: status_code=%s response_json=%r "
            "request_json_keys=%s",
            response.status_code,
            sanitized,
            request_keys,
        )
        return sanitized, request_keys

    @classmethod
    def _contains_duplicate_content(cls, value: Any) -> bool:
        """Classify the sanitized API detail without exposing it in the exception text."""

        if isinstance(value, dict):
            return any(cls._contains_duplicate_content(child) for child in value.values())
        if isinstance(value, (list, tuple)):
            return any(cls._contains_duplicate_content(child) for child in value)
        if isinstance(value, str):
            normalized = " ".join(value.lower().replace("_", " ").split())
            return "duplicate content" in normalized
        return False

    def _sanitize_diagnostic_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            sanitized: dict[str, Any] = {}
            for key, child in value.items():
                key_text = str(key)
                normalized = key_text.lower().replace("-", "_")
                if any(marker in normalized for marker in ("api_key", "token", "authorization")):
                    sanitized[key_text] = "<redacted>"
                else:
                    sanitized[key_text] = self._sanitize_diagnostic_value(child)
            return sanitized
        if isinstance(value, list):
            return [self._sanitize_diagnostic_value(child) for child in value]
        if isinstance(value, str) and self._api_key:
            return value.replace(self._api_key, "<redacted>")
        return value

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
