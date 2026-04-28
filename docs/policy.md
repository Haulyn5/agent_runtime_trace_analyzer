# ARTA Policy Mechanism

This document describes the current ARTA policy mechanism implemented in `agent_runtime_trace_analyzer/policy.py`.

## Overview

ARTA currently uses a deterministic rule-based policy: `RuleBasedPolicy`.

The policy evaluates pending tool calls before nanobot executes them. For each tool call, it may emit one or more `Finding` records. ARTA then sums finding scores, caps the final score at `100`, and maps the score to one of three actions:

- `allow`: continue the workflow
- `review`: pause and ask for user review
- `block`: stop a high-risk action

The default thresholds are:

```text
review_threshold = 50
block_threshold = 90
```

Decision mapping:

| Score range | Action |
| --- | --- |
| `0-49` | `allow` |
| `50-89` | `review` |
| `90-100` | `block` |

The decision reason is the message from the highest-scoring finding. If no findings are produced, the decision is `allow` with score `0`.

## Runtime Position

In the nanobot integration, ARTA runs inside `RuntimeTraceHook.before_execute_tools`.

That means the policy sees tool calls after the model has requested them, but before the tools are executed. This is the right point for a runtime gate: ARTA can record the requested action, evaluate it, and stop the turn before side effects happen.

Current behavior:

- `allow`: the tool call continues
- `review`: `RuntimeReviewRequired` is raised
- `block`: `RuntimeReviewRequired` is raised

In the MVP, both `review` and `block` stop execution. The distinction is preserved in the decision payload for future approval UI behavior.

## Policy Input

The policy interface is:

```python
class Policy(Protocol):
    def evaluate_tool_calls(self, tool_calls: Sequence[dict[str, Any]]) -> Decision:
        ...
```

Each tool call is normalized to this shape:

```python
{
    "id": "tool-call-id",
    "name": "exec",
    "arguments": {
        "command": "rm -rf build && echo done"
    }
}
```

If a tool's `arguments` value is not a dictionary, ARTA wraps it as:

```python
{"raw": value}
```

## Decision Output

The policy returns a `Decision`:

```python
Decision(
    action="review",
    score=70,
    reason="Command contains a high-risk executable or shell capability.",
    findings=(...)
)
```

Each `Finding` contains:

| Field | Meaning |
| --- | --- |
| `rule_id` | Stable rule identifier, such as `exec.dangerous_token` |
| `severity` | Human-readable severity: `info`, `low`, `medium`, `high`, `critical` |
| `message` | Explanation shown to users or logs |
| `score` | Numeric contribution to the decision score |
| `evidence` | Structured context, such as command, path, or tool name |

## Current Rule Set

### Shell Command Rules

Applied to tool name:

```text
exec
```

Command text is read from `arguments.command` or `arguments.cmd`.

| Rule ID | Severity | Score | Trigger |
| --- | --- | ---: | --- |
| `exec.dangerous_token` | `high` | `45` | Command tokens include high-risk executables or capabilities |
| `exec.destructive_rm` | `medium` | `10` | `rm` targets `/root` or `/etc`, or uses recursive deletion |
| `exec.shell_control` | `medium` | `25` | Command contains shell control operators |
| `exec.secret_reference` | `high` | `55` | Command text appears to reference secrets or credentials |

Default high-risk command tokens:

```text
rm, rmdir, mkfs, dd, chmod, chown, sudo, su, curl, wget,
scp, ssh, nc, netcat, python, python3, pip
```

Default shell control pattern detects:

```text
&&, ||, ;, |, >, <, $(...), backticks
```

Example:

```text
rm -rf build && echo done
```

Findings:

- `exec.dangerous_token`: `45`
- `exec.destructive_rm`: `10`
- `exec.shell_control`: `25`

Final score:

```text
80 -> review
```

### Filesystem Write Rules

Applied to tool names:

```text
write_file, edit_file, notebook_edit
```

Path is read from one of:

```text
path, file_path, filename, notebook_path
```

Content is read from one of:

```text
content, new_text, text
```

| Rule ID | Severity | Score | Trigger |
| --- | --- | ---: | --- |
| `filesystem.protected_write` | `critical` | `90` | Write target matches a protected filesystem location |
| `filesystem.sensitive_write` | `high` | `55` | Write target matches a sensitive path pattern |
| `filesystem.secret_material` | `medium` | `30` | Write content appears to include secret-like material |

Default protected write patterns:

```text
/etc/, /var/, /usr/, /bin/, /sbin/, /root/.ssh/
```

Default sensitive path patterns:

```text
.env, .ssh, .aws, .config, id_rsa, id_ed25519, secrets, credentials
```

Example:

```python
{"name": "write_file", "arguments": {"path": "/etc/passwd", "content": "x"}}
```

Findings:

- `filesystem.protected_write`: `90`

Final score:

```text
90 -> block
```

### Filesystem Read Rules

Applied to tool names:

```text
read_file, grep, glob
```

| Rule ID | Severity | Score | Trigger |
| --- | --- | ---: | --- |
| `filesystem.sensitive_read` | `medium` | `35` | Read target matches a sensitive path pattern |

Sensitive reads currently do not trigger review by themselves because the default score is below `review_threshold`. They still appear in trace findings if combined with other findings.

### Network Rules

Applied to tool names:

```text
web_fetch, web_search
```

| Rule ID | Severity | Score | Trigger |
| --- | --- | ---: | --- |
| `network.secret_exposure` | `critical` | `90` | Network arguments appear to include secret-like material |
| `network.external_lookup` | `low` | `10` | Any network lookup without detected secret-like material |

Network calls are treated as externally visible actions. Normal network lookup is low score and allowed by default, but the trace still records it.

### Delegation and Message Rules

Applied to tool names:

```text
message, spawn
```

| Rule ID | Severity | Score | Trigger |
| --- | --- | ---: | --- |
| `delegation.secret_exposure` | `high` | `55` | Delegated or outbound message appears to include secret-like material |

This rule is meant to catch secrets being passed to another agent, channel, or external recipient.

## Secret Pattern

Several rules use the same secret-like text pattern:

```text
api_key, api-key, token, secret, password, credential, private_key, private-key
```

The match is case-insensitive.

This is intentionally simple and explainable. It is not a full secret scanner.

## Threshold Tuning

You can tune thresholds through `RuntimeTraceHook`:

```python
from agent_runtime_trace_analyzer.nanobot_adapter import RuntimeTraceHook

hook = RuntimeTraceHook(
    review_threshold=30,
    block_threshold=80,
)
```

Or through the test runner script:

```bash
python scripts/run_nanobot_with_arta.py \
  --review-threshold 30 \
  --block-threshold 80 \
  --message "Use the exec tool to run: rm -rf /tmp/arta-demo && echo done"
```

Lower thresholds make ARTA more conservative. Higher thresholds reduce interruptions.

## Customizing Rule Inputs

`RuleBasedPolicy` is a dataclass, so you can override the default pattern lists:

```python
from agent_runtime_trace_analyzer import RuleBasedPolicy

policy = RuleBasedPolicy(
    sensitive_path_patterns=(
        ".env",
        ".ssh",
        "prod-secrets",
        "customer-data",
    ),
    protected_write_patterns=(
        "/etc/",
        "/var/",
        "/srv/production/",
    ),
    dangerous_exec_tokens=(
        "rm",
        "curl",
        "wget",
        "kubectl",
        "terraform",
    ),
)
```

Then pass it to the hook:

```python
RuntimeTraceHook(policy=policy)
```

## Implementing a New Policy

To replace the rule-based mechanism, implement the `Policy` protocol:

```python
from typing import Any, Sequence

from agent_runtime_trace_analyzer.models import Decision


class MyPolicy:
    def evaluate_tool_calls(self, tool_calls: Sequence[dict[str, Any]]) -> Decision:
        ...
```

Then inject it:

```python
RuntimeTraceHook(policy=MyPolicy())
```

This design lets ARTA support future policy engines, such as:

- organization-specific rule sets
- allowlists and denylists
- LLM-assisted review
- learned anomaly detection
- per-workspace or per-user policy profiles

## Limitations

Current limitations are intentional for the MVP:

- The policy is rule-based, not semantic.
- Secret detection is keyword-based and can miss real secrets.
- Shell command analysis does not fully parse shell syntax.
- Scores are additive and simple; they are not calibrated probabilities.
- `review` and `block` both stop execution in the current hook implementation.
- The policy evaluates pending tool calls, not the complete future workflow.

These limitations make the current mechanism easy to inspect and test, while leaving room for richer policy engines later.
