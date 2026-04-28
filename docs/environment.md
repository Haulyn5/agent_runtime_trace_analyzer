# Environment Setup

This project uses a dedicated Python virtual environment at `.venv`.

The server is assumed to be in mainland China, so the commands below use a PyPI mirror. The default mirror used in this project is:

```text
https://pypi.tuna.tsinghua.edu.cn/simple
```

## Create the Environment

Clone nanobot first. The `nanobot/` directory is intentionally ignored by this repository, so it is not present after cloning ARTA:

```bash
cd /root/project/agent_runtime_trace_analyzer
git clone https://github.com/HKUDS/nanobot.git nanobot
```

Then create the environment:

```bash
bash scripts/create_env.sh
```

The script will:

- create `.venv` if it does not exist
- install ARTA in editable mode with test dependencies
- install the local `./nanobot` checkout in editable mode
- use the Tsinghua PyPI mirror by default

To use another mirror:

```bash
PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple bash scripts/create_env.sh
```

To choose a specific Python executable:

```bash
PYTHON_BIN=python3.11 bash scripts/create_env.sh
```

## Use the Environment

Activate it:

```bash
source .venv/bin/activate
```

Check Python and installed commands:

```bash
python --version
nanobot --version
arta-analyze-jsonl --help
```

You can also run commands without activation by using the `.venv/bin/` prefix:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python scripts/run_nanobot_with_arta.py --help
.venv/bin/nanobot --version
```

## Run Tests

```bash
source .venv/bin/activate
pytest -q
```

Expected result for the current test suite:

```text
6 passed
```

## Run nanobot With ARTA

After configuring nanobot with `nanobot onboard`, run:

```bash
source .venv/bin/activate
python scripts/run_nanobot_with_arta.py \
  --message "List the files in the current workspace." \
  --trace runtime-traces/smoke.jsonl
```

Inspect trace output:

```bash
python -m agent_runtime_trace_analyzer.cli runtime-traces/smoke.jsonl
```

## Manual Install Commands

If you do not use the setup script, the equivalent commands are:

```bash
python -m venv .venv
git clone https://github.com/HKUDS/nanobot.git nanobot
.venv/bin/python -m pip install \
  --index-url https://pypi.tuna.tsinghua.edu.cn/simple \
  -e '.[dev]' \
  -e ./nanobot
```

## Notes

Do not commit `.venv` or generated trace files. They are ignored by `.gitignore`.
