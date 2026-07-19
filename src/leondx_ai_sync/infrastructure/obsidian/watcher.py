"""Debounced watchdog adapter with no knowledge of Open WebUI."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer


def is_watch_candidate(path: Path) -> bool:
    return (
        path.suffix == ".md"
        and ".obsidian" not in path.parts
        and not any(part.startswith(".") for part in path.parts)
        and not path.name.startswith("~")
        and not path.name.endswith((".tmp", ".swp", "~"))
        and not path.is_symlink()
    )


class DebouncedEventHandler(FileSystemEventHandler):
    def __init__(self, callback: Callable[[tuple[Path, ...]], None], delay: float) -> None:
        self._callback = callback
        self._delay = delay
        self._paths: set[Path] = set()
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        path = Path(event.src_path)
        if not is_watch_candidate(path):
            return
        with self._lock:
            self._paths.add(path)
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._delay, self.flush)
            self._timer.daemon = True
            self._timer.start()

    def flush(self) -> None:
        with self._lock:
            paths = tuple(sorted(self._paths))
            self._paths.clear()
            self._timer = None
        if paths:
            self._callback(paths)

    def close(self) -> None:
        with self._lock:
            timer = self._timer
            self._timer = None
        if timer is not None:
            timer.cancel()
        self.flush()


class VaultWatcher:
    def __init__(
        self, root: Path, callback: Callable[[tuple[Path, ...]], None], delay: float
    ) -> None:
        self._root = root
        self._handler = DebouncedEventHandler(callback, delay)
        self._observer = Observer()

    def start(self) -> None:
        self._observer.schedule(self._handler, str(self._root), recursive=True)
        self._observer.start()

    def wait(self) -> None:
        try:
            while self._observer.is_alive():
                self._observer.join(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self) -> None:
        self._handler.close()
        self._observer.stop()
        self._observer.join()
