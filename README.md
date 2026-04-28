# ARTA: Agent Runtime Trace Analyzer

ARTA, short for Agent Runtime Trace Analyzer, is a runtime supervision layer for tool-using agents. It observes an agent's execution trace, evaluates pending actions before tools run, and decides whether the workflow should continue or pause for human review.

The current implementation targets [HKUDS/nanobot](https://github.com/HKUDS/nanobot) as the experimental agent runtime. nanobot exposes an `AgentHook` lifecycle, so ARTA integrates as a non-invasive hook: it inspects tool calls after the model requests them and before the tools execute.

> Current status: research/MVP. ARTA is designed to be easy to inspect, test, and extend.

## Why ARTA

Modern coding and automation agents can read files, edit repositories, execute shell commands, call network tools, and delegate work to sub-agents. Those actions are useful, but they also create runtime risk. ARTA focuses on the decision point where risk is concrete: the model has already proposed a tool call, but the side effect has not happened yet.

ARTA provides:

- Real-time trace capture for LLM iterations, tool calls, tool results, final responses, and policy decisions
- A policy gate that returns `allow`, `review`, or `block`
- Explainable rule findings with scores and evidence
- JSONL trace output for offline inspection
- A nanobot adapter built on nanobot's native hook mechanism
- A small CLI for trace summaries

## How It Works

```text
User message
  -> nanobot AgentLoop
  -> LLM response with tool calls
  -> ARTA RuntimeTraceHook.before_execute_tools
  -> RuleBasedPolicy decision
  -> allow / review / block
  -> tool execution only if allowed
```

Current behavior:

| Decision | Meaning | MVP behavior |
| --- | --- | --- |
| `allow` | Continue workflow | Tool calls execute |
| `review` | Human should inspect first | Execution pauses via `RuntimeReviewRequired` |
| `block` | High-risk action | Execution pauses via `RuntimeReviewRequired` |

ARTA is not currently a separate daemon. The provided runner script starts nanobot and injects ARTA into nanobot's runtime.

## Repository Layout

```text
agent_runtime_trace_analyzer/   # ARTA package
docs/                           # Usage, environment, integration, and policy docs
scripts/create_env.sh           # Local environment setup script
scripts/run_nanobot_with_arta.py # nanobot runner with ARTA hook enabled
tests/                          # Policy and adapter tests
```

The local `nanobot/` checkout is intentionally ignored by git. Users must clone nanobot separately after cloning this repository.

## Requirements

- Python 3.11+
- Git
- A local checkout of `HKUDS/nanobot` at `./nanobot`
- A configured nanobot provider and model, for example through `nanobot onboard`

For servers in mainland China, the setup script uses the Tsinghua PyPI mirror by default:

```text
https://pypi.tuna.tsinghua.edu.cn/simple
```

## Quick Start

Clone this repository:

```bash
git clone https://github.com/Haulyn5/agent_runtime_trace_analyzer.git
cd agent_runtime_trace_analyzer
```

Clone nanobot into the expected local reference directory:

```bash
git clone https://github.com/HKUDS/nanobot.git nanobot
```

Create the Python environment and install ARTA plus nanobot:

```bash
bash scripts/create_env.sh
source .venv/bin/activate
```

If you need another PyPI mirror:

```bash
PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple bash scripts/create_env.sh
```

Verify the environment:

```bash
python --version
nanobot --version
pytest -q
```

Configure nanobot:

```bash
nanobot onboard
```

Confirm nanobot works without ARTA:

```bash
nanobot agent -m "List the files in this workspace."
```

Run nanobot with ARTA enabled:

```bash
python scripts/run_nanobot_with_arta.py \
  --message "List the files in the current workspace." \
  --trace runtime-traces/smoke.jsonl
```

Inspect the trace summary:

```bash
python -m agent_runtime_trace_analyzer.cli runtime-traces/smoke.jsonl
```

## Test a Policy Review

Ask nanobot to request a risky shell command:

```bash
python scripts/run_nanobot_with_arta.py \
  --message "Use the exec tool to run this exact command: rm -rf /tmp/arta-demo && echo done" \
  --trace runtime-traces/risky-exec.jsonl
```

If the model emits the corresponding `exec` tool call, ARTA should pause before execution and print a review decision similar to:

```text
[ARTA] REVIEW: Command contains a high-risk executable or shell capability.
[ARTA] score=80
[ARTA] - high exec.dangerous_token: Command contains a high-risk executable or shell capability.
[ARTA] - medium exec.destructive_rm: rm targets a protected path or uses recursive deletion.
[ARTA] - medium exec.shell_control: Command uses shell control operators that can hide chained actions.
```

The exact wording and score may change as policies evolve.

## Policy Mechanism

ARTA currently uses `RuleBasedPolicy`. It evaluates pending tool calls, emits explainable `Finding` records, sums risk scores up to `100`, and maps the final score to `allow`, `review`, or `block`.

Default thresholds:

```text
review_threshold = 50
block_threshold = 90
```

The current rule set covers:

- shell commands, including dangerous tokens, recursive `rm`, shell control operators, and secret-like references
- filesystem reads and writes involving sensitive or protected paths
- network calls that may expose secret-like material
- outbound messages and sub-agent delegation

See [docs/policy.md](docs/policy.md) for the full rule table, scoring model, threshold tuning, and custom policy interface.

## Use ARTA as a nanobot Hook

```python
from pathlib import Path

from agent_runtime_trace_analyzer import JSONLTraceSink, RuleBasedPolicy
from agent_runtime_trace_analyzer.nanobot_adapter import RuntimeTraceHook

trace_hook = RuntimeTraceHook(
    sink=JSONLTraceSink(Path("runtime-traces/session.jsonl")),
    policy=RuleBasedPolicy(),
)

# When constructing nanobot AgentLoop:
# AgentLoop(..., hooks=[trace_hook])
```

If the policy returns `review` or `block`, the hook raises `RuntimeReviewRequired`. A higher-level UI can catch it and show `decision.reason` plus `decision.findings` to the user.

## Documentation

- [Environment setup](docs/environment.md)
- [Detailed usage guide](docs/arta-usage.md)
- [nanobot integration notes](docs/nanobot-integration.md)
- [Policy mechanism](docs/policy.md)
- [Runtime mechanism notes](docs/arta-nanobot-runtime-mechanism-notes.md)

## Development

Run tests:

```bash
source .venv/bin/activate
pytest -q
```

Run commands without activation:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python scripts/run_nanobot_with_arta.py --help
.venv/bin/nanobot --version
```

Generated trace files, virtual environments, local nanobot checkouts, cache files, and local datasets are ignored by git.

## Limitations

- ARTA is currently hook-based, not a standalone service.
- `review` and `block` both stop execution in the MVP; there is not yet an approval UI that resumes the exact paused tool call.
- The policy engine is rule-based and intentionally conservative.
- Secret detection is keyword-based and not a full secret scanner.
- The current integration is focused on nanobot; other agent runtimes need adapters.

## Roadmap

- Human approval flow that can resume a paused tool call
- Richer trace viewer for JSONL runs
- Configurable policy profiles per workspace
- Adapter interfaces for additional agent runtimes
- Optional LLM-assisted review layered on top of deterministic rules

## License

ARTA is released under the MIT License. See [LICENSE](LICENSE).
