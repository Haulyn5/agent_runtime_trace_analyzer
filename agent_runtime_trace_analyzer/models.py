"""Shared data models for runtime traces and policy decisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

DecisionAction = Literal["allow", "review", "block"]
Severity = Literal["info", "low", "medium", "high", "critical"]


class TraceEventType(StrEnum):
    """Normalized lifecycle events emitted by runtime adapters."""

    ITERATION_STARTED = "iteration_started"
    LLM_RESPONSE = "llm_response"
    TOOL_CALL_REQUESTED = "tool_call_requested"
    TOOL_RESULT = "tool_result"
    DECISION = "decision"
    FINAL_RESPONSE = "final_response"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class TraceEvent:
    """A normalized event from an agent runtime."""

    event_type: TraceEventType
    payload: dict[str, Any]
    run_id: str
    event_id: str = field(default_factory=lambda: uuid4().hex)
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type.value,
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "payload": self.payload,
        }


@dataclass(frozen=True, slots=True)
class Finding:
    """A single policy finding attached to a decision."""

    rule_id: str
    severity: Severity
    message: str
    score: int
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "message": self.message,
            "score": self.score,
            "evidence": self.evidence,
        }


@dataclass(frozen=True, slots=True)
class Decision:
    """Policy decision for a batch of pending runtime actions."""

    action: DecisionAction
    score: int
    reason: str
    findings: tuple[Finding, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "score": self.score,
            "reason": self.reason,
            "findings": [finding.to_dict() for finding in self.findings],
        }
