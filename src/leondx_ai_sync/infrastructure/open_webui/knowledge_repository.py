"""Application-facing Open WebUI Knowledge adapter."""

from __future__ import annotations

from pathlib import Path

from leondx_ai_sync.infrastructure.open_webui.client import OpenWebUIClient


class OpenWebUIKnowledgeRepository:
    def __init__(self, client: OpenWebUIClient) -> None:
        self._client = client

    def create(self, path: Path, knowledge_id: str) -> str:
        return self._client.register_markdown(path, knowledge_id).file_id

    def update_content(self, file_id: str, content: str) -> None:
        self._client.update_file_content(file_id, content)

    def file_exists(self, file_id: str) -> bool:
        return self._client.file_exists(file_id)

    def add_existing(self, file_id: str, knowledge_id: str) -> None:
        self._client.add_file_to_knowledge(knowledge_id, file_id)

    def remove_from_knowledge(self, file_id: str, knowledge_id: str) -> None:
        self._client.remove_file_from_knowledge(knowledge_id, file_id)
