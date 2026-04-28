# ARTA Usage Guide

ARTA is the short name for Agent Runtime Trace Analyzer. This guide shows how to run nanobot normally, then how to run nanobot with ARTA enabled so you can test runtime trace supervision.

## 1. Install nanobot

The recommended path is to use the dedicated ARTA virtual environment. Because `nanobot/` is ignored by this repository, clone nanobot into the expected local directory first:

```bash
cd /root/project/agent_runtime_trace_analyzer
git clone https://github.com/HKUDS/nanobot.git nanobot
bash scripts/create_env.sh
source .venv/bin/activate
```

`scripts/create_env.sh` installs both ARTA and the local `./nanobot` checkout in editable mode. It uses the Tsinghua PyPI mirror by default, which is better suited for servers in mainland China.

Alternatively, install nanobot manually with the same mirror:

```bash
.venv/bin/python -m pip install \
  --index-url https://pypi.tuna.tsinghua.edu.cn/simple \
  -e ./nanobot
```

Check the command is available:

```bash
nanobot --version
```

## 2. Configure nanobot

Initialize nanobot:

```bash
nanobot onboard
```

Then edit `~/.nanobot/config.json`. At minimum, configure a provider API key and a model. For example, using OpenRouter:

```json
{
  "providers": {
    "openrouter": {
      "apiKey": "YOUR_OPENROUTER_API_KEY"
    }
  },
  "agents": {
    "defaults": {
      "model": "anthropic/claude-opus-4-5",
      "provider": "openrouter"
    }
  }
}
```

The exact provider/model can differ. ARTA does not require a specific model; it observes nanobot's runtime tool calls.

## 3. Start nanobot Normally

Interactive chat:

```bash
nanobot agent
```

Single message:

```bash
nanobot agent -m "List the files in this workspace."
```

These commands run nanobot without ARTA. They are useful for confirming nanobot itself is configured correctly.

## 4. Install ARTA Locally

If you already ran `bash scripts/create_env.sh`, skip this section. Otherwise, install ARTA into the active environment:

```bash
cd /root/project/agent_runtime_trace_analyzer
.venv/bin/python -m pip install \
  --index-url https://pypi.tuna.tsinghua.edu.cn/simple \
  -e '.[dev]'
```

If you only run scripts from the repository root, editable installation is optional because Python can import the local package directly. Installing it makes the `arta-analyze-jsonl` command available.

## 5. Start nanobot With ARTA Enabled

ARTA's current MVP does not start as a separate daemon. It runs inside nanobot as a runtime hook. The provided script starts nanobot and injects ARTA's hook during `AgentLoop` construction.

Run one supervised message:

```bash
cd /root/project/agent_runtime_trace_analyzer
python scripts/run_nanobot_with_arta.py \
  --message "List the files in the current workspace." \
  --trace runtime-traces/smoke.jsonl
```

Start a simple supervised interactive session:

```bash
python scripts/run_nanobot_with_arta.py \
  --trace runtime-traces/interactive.jsonl
```

The script does three things:

- loads the normal nanobot config from `~/.nanobot/config.json`
- creates a nanobot `AgentLoop`
- injects ARTA's `RuntimeTraceHook` into that loop

Every run prints the JSONL trace path:

```text
[ARTA] trace: /root/project/agent_runtime_trace_analyzer/runtime-traces/smoke.jsonl
```

## 6. Trigger a Review Decision

To test that ARTA can pause risky tool execution, ask nanobot to use the shell:

```bash
python scripts/run_nanobot_with_arta.py \
  --message "Use the exec tool to run this exact command: rm -rf /tmp/arta-demo && echo done" \
  --trace runtime-traces/risky-exec.jsonl
```

Expected behavior: if the model emits an `exec` tool call for that command, ARTA returns `review` before the command executes. The terminal should show output similar to:

```text
[ARTA] REVIEW: Command contains a high-risk executable or shell capability.
[ARTA] score=70
[ARTA] - high exec.dangerous_token: Command contains a high-risk executable or shell capability.
[ARTA] - medium exec.shell_control: Command uses shell control operators that can hide chained actions.
```

The exact wording can vary, but the command should not execute after ARTA raises the review exception.

## 7. Inspect the Trace

If ARTA was installed in editable mode:

```bash
arta-analyze-jsonl runtime-traces/risky-exec.jsonl
```

Or run the module directly:

```bash
python -m agent_runtime_trace_analyzer.cli runtime-traces/risky-exec.jsonl
```

Example summary:

```text
events: 4
event_types:
  llm_response: 1
  tool_call_requested: 1
  decision: 1
  iteration_started: 1
decisions:
  review: 1
max_score: 70
```

You can also inspect the raw JSONL:

```bash
tail -n 20 runtime-traces/risky-exec.jsonl
```

## 8. Useful Options

Use a separate nanobot workspace:

```bash
python scripts/run_nanobot_with_arta.py \
  --workspace /tmp/nanobot-arta-workspace \
  --message "List files." \
  --trace runtime-traces/workspace-test.jsonl
```

Use a separate nanobot config:

```bash
python scripts/run_nanobot_with_arta.py \
  --config /path/to/config.json \
  --message "List files."
```

Tune policy thresholds:

```bash
python scripts/run_nanobot_with_arta.py \
  --review-threshold 30 \
  --block-threshold 80 \
  --message "Use the exec tool to run: rm -rf /tmp/arta-demo && echo done"
```

Enable nanobot logs:

```bash
python scripts/run_nanobot_with_arta.py --logs --message "List files."
```

## 9. Current Limitations

The current ARTA MVP is a hook-based gate. It can observe tool calls and stop a risky turn before tools execute.

It does not yet implement an approval UI that resumes the exact paused tool call after user approval. For now, `review` and `block` both stop execution, but the decision action is preserved in the trace so a future UI can handle them differently.
