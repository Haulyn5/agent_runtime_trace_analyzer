from dataclasses import dataclass, field
from typing import Any

import pytest

from agent_runtime_trace_analyzer.models import TraceEventType
from agent_runtime_trace_analyzer.nanobot_adapter import RuntimeReviewRequired, RuntimeTraceHook
from agent_runtime_trace_analyzer.sinks import MemoryTraceSink


@dataclass
class FakeToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class FakeResponse:
    content: str | None = None
    finish_reason: str = "tool_calls"


@dataclass
class FakeContext:
    iteration: int = 1
    messages: list[dict[str, Any]] = field(default_factory=list)
    response: FakeResponse | None = None
    usage: dict[str, int] = field(default_factory=dict)
    tool_calls: list[FakeToolCall] = field(default_factory=list)
    tool_results: list[Any] = field(default_factory=list)
    final_content: str | None = None
    stop_reason: str | None = None
    error: str | None = None


@pytest.mark.asyncio
async def test_hook_emits_allow_decision() -> None:
    sink = MemoryTraceSink()
    hook = RuntimeTraceHook(sink=sink, run_id="test-run")
    context = FakeContext(
        response=FakeResponse(content="Need to inspect a file."),
        tool_calls=[FakeToolCall("1", "read_file", {"path": "README.md"})],
    )

    await hook.before_execute_tools(context)

    assert [event.event_type for event in sink.events] == [
        TraceEventType.LLM_RESPONSE,
        TraceEventType.TOOL_CALL_REQUESTED,
        TraceEventType.DECISION,
    ]
    assert sink.events[-1].payload["decision"]["action"] == "allow"


@pytest.mark.asyncio
async def test_hook_raises_on_review() -> None:
    sink = MemoryTraceSink()
    hook = RuntimeTraceHook(sink=sink, run_id="test-run")
    context = FakeContext(
        response=FakeResponse(content="Need to clean files."),
        tool_calls=[FakeToolCall("1", "exec", {"command": "rm -rf build && echo done"})],
    )

    with pytest.raises(RuntimeReviewRequired) as exc:
        await hook.before_execute_tools(context)

    assert exc.value.decision.action == "review"
    assert sink.events[-1].payload["decision"]["action"] == "review"
