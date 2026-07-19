"""Console/file logging that redacts authorization-shaped values."""

from __future__ import annotations

import logging
from pathlib import Path


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._secrets = tuple(secret for secret in secrets if secret)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        for secret in self._secrets:
            message = message.replace(secret, "<redacted>")
        if "Bearer " in message:
            prefix, _, _ = message.partition("Bearer ")
            message = f"{prefix}Bearer <redacted>"
        record.msg = message
        record.args = ()
        return True


def configure_logging(
    level: str, *, api_key: str | None = None, log_file: Path | None = None
) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    formatter = logging.Formatter("%(levelname)s %(message)s")
    redactor = RedactingFilter((api_key,) if api_key else ())
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(redactor)
    logging.basicConfig(level=level, handlers=handlers, force=True)
    application_logger = logging.getLogger("leondx_ai_sync")
    application_logger.setLevel(level)
    application_logger.propagate = True
