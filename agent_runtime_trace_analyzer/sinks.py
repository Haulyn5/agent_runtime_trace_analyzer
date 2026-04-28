"""Trace event sinks."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Lock

from agent_runtime_trace_analyzer.models import TraceEvent


class MemoryTraceSink:
    """In-memory sink useful for tests and embedding."""

    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    def emit(self, event: TraceEvent) -> None:
        self.events.append(event)


class JSONLTraceSink:
    """Append-only JSONL sink for runtime trace events."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def emit(self, event: TraceEvent) -> None:
        line = json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.write("\n")
