# nanobot Integration Notes

nanobot exposes `AgentHook` in `nanobot.agent.hook`. `AgentLoop` accepts `hooks` and composes them with its internal hook.

The analyzer uses these lifecycle points:

- `before_iteration`: emit an iteration start event
- `before_execute_tools`: emit LLM response and tool call events, evaluate policy, optionally raise `RuntimeReviewRequired`
- `after_iteration`: emit tool result, final response, and error events

Minimal integration:

```python
from pathlib import Path

from agent_runtime_trace_analyzer import JSONLTraceSink, RuleBasedPolicy
from agent_runtime_trace_analyzer.nanobot_adapter import RuntimeTraceHook

hook = RuntimeTraceHook(
    sink=JSONLTraceSink(Path("runtime-traces/session.jsonl")),
    policy=RuleBasedPolicy(),
)

loop = AgentLoop(
    bus=bus,
    provider=provider,
    workspace=workspace,
    hooks=[hook],
)
```

Current behavior is intentionally conservative: `review` and `block` both stop execution by raising `RuntimeReviewRequired`. The difference is preserved in `decision.action` so a higher-level UI can present reviewable vs blocked cases differently.
