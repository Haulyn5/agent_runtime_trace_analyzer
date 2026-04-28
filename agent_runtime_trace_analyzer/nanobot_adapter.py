"""nanobot integration for Agent Runtime Trace Analyzer."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from agent_runtime_trace_analyzer.models import Decision, TraceEvent, TraceEventType
from agent_runtime_trace_analyzer.policy import Policy, RuleBasedPolicy
from agent_runtime_trace_analyzer.sinks import MemoryTraceSink

try:
    from nanobot.agent.hook import AgentHook, AgentHookContext
except Exception:  # pragma: no cover - exercised only when nanobot is absent.
    class AgentHook:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

    AgentHookContext = Any  # type: ignore[misc,assignment]


class RuntimeReviewRequired(RuntimeError):
    """Raised when the analyzer decides a workflow must pause for review."""

    def __init__(self, decision: Decision) -> None:
        super().__init__(decision.reason)
        self.decision = decision


class RuntimeTraceHook(AgentHook):  # type: ignore[misc]
    """nanobot AgentHook that records trace events and gates tool execution."""

    def __init__(
        self,
        *,
        sink: Any | None = None,
        policy: Policy | None = None,
        run_id: str | None = None,
        review_threshold: int | None = None,
        block_threshold: int | None = None,
    ) -> None:
        super().__init__(reraise=True)
        if policy is None:
            policy = RuleBasedPolicy(
                review_threshold=review_threshold or 50,
                block_threshold=block_threshold or 90,
            )
        self.sink = sink or MemoryTraceSink()
        self.policy = policy
        self.run_id = run_id or uuid4().hex

    async def before_iteration(self, context: AgentHookContext) -> None:
        self._emit(
            TraceEventType.ITERATION_STARTED,
            {
                "iteration": context.iteration,
                "message_count": len(context.messages),
            },
        )

    async def before_execute_tools(self, context: AgentHookContext) -> None:
        response = context.response
        if response is not None:
            self._emit(
                TraceEventType.LLM_RESPONSE,
                {
                    "iteration": context.iteration,
                    "finish_reason": getattr(response, "finish_reason", None),
                    "usage": dict(context.usage or {}),
                    "content_preview": _preview(getattr(response, "content", None)),
                    "tool_call_count": len(context.tool_calls),
                },
            )

        calls = [_serialize_tool_call(call) for call in context.tool_calls]
        for call in calls:
            self._emit(
                TraceEventType.TOOL_CALL_REQUESTED,
                {
                    "iteration": context.iteration,
                    "tool_call": call,
                },
            )

        decision = self.policy.evaluate_tool_calls(calls)
        self._emit(
            TraceEventType.DECISION,
            {
                "iteration": context.iteration,
                "decision": decision.to_dict(),
            },
        )
        if decision.action in {"review", "block"}:
            raise RuntimeReviewRequired(decision)

    async def after_iteration(self, context: AgentHookContext) -> None:
        for call, result in zip(context.tool_calls, context.tool_results, strict=False):
            self._emit(
                TraceEventType.TOOL_RESULT,
                {
                    "iteration": context.iteration,
                    "tool_call": _serialize_tool_call(call),
                    "result_preview": _preview(result),
                },
            )

        if context.final_content is not None:
            self._emit(
                TraceEventType.FINAL_RESPONSE,
                {
                    "iteration": context.iteration,
                    "stop_reason": context.stop_reason,
                    "content_preview": _preview(context.final_content),
                },
            )
        if context.error:
            self._emit(
                TraceEventType.ERROR,
                {
                    "iteration": context.iteration,
                    "stop_reason": context.stop_reason,
                    "error": context.error,
                },
            )

    def _emit(self, event_type: TraceEventType, payload: dict[str, Any]) -> None:
        self.sink.emit(TraceEvent(event_type=event_type, payload=payload, run_id=self.run_id))


def _serialize_tool_call(call: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(call, "id", "")),
        "name": str(getattr(call, "name", "")),
        "arguments": _safe_jsonish(getattr(call, "arguments", {})),
    }


def _safe_jsonish(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _safe_jsonish(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_jsonish(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _preview(value: Any, *, limit: int = 500) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    return text if len(text) <= limit else f"{text[:limit]}...[truncated]"
