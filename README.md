# ARTA: Agent Runtime Trace Analyzer

ARTA 是 Agent Runtime Trace Analyzer 的缩略名。它是一个面向工具型 Agent 的运行时监督层，会监听 Agent 的 trace 事件，评估当前行为风险，并决定：

- `allow`: 继续执行
- `review`: 暂停并提醒用户审核
- `block`: 阻断高风险操作

当前实现以 [HKUDS/nanobot](https://github.com/HKUDS/nanobot) 为实验对象。nanobot 已有 `AgentHook` 扩展点，因此本项目提供一个非侵入式 hook：在工具调用执行前分析请求，在每轮结束后记录结果。

## MVP 能力

- 采集 LLM iteration、工具调用、工具结果、最终响应等事件
- 以 JSONL 写出结构化 trace
- 用可解释规则识别高风险工具调用
- 对 nanobot 提供 `RuntimeTraceHook`
- 支持命令行离线查看 JSONL 事件摘要

## Policy 机制

当前 ARTA 使用 `RuleBasedPolicy`：在 nanobot 工具真正执行前检查待执行的 tool calls，生成可解释的 `Finding`，累加风险分数并映射为 `allow`、`review` 或 `block`。默认阈值是 `review_threshold=50`、`block_threshold=90`。

现有规则覆盖 shell 命令、文件读写、网络访问、消息发送和子 Agent 委派等场景。例如危险命令 token、shell 控制符、受保护路径写入、疑似 secret 外传都会提高风险分数。

详细规则表、评分方式、阈值调节和自定义 policy 方法见 [docs/policy.md](docs/policy.md)。

## 环境配置

本项目使用独立 Python 虚拟环境 `.venv`。服务器位于中国大陆时，建议使用国内 PyPI 镜像；项目脚本默认使用清华镜像：

```text
https://pypi.tuna.tsinghua.edu.cn/simple
```

一键创建或更新环境：

```bash
cd /root/project/agent_runtime_trace_analyzer
bash scripts/create_env.sh
```

该脚本会执行：

- 创建 `.venv`
- 安装 ARTA：`-e '.[dev]'`
- 安装本地 nanobot：`-e ./nanobot`
- 安装测试依赖：`pytest`, `pytest-asyncio`
- 默认使用清华 PyPI 镜像

如需改用其他镜像：

```bash
PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple bash scripts/create_env.sh
```

激活环境并验证：

```bash
source .venv/bin/activate
python --version
nanobot --version
arta-analyze-jsonl --help
pytest -q
```

也可以不激活环境，直接使用 `.venv/bin/` 前缀：

```bash
.venv/bin/python -m pytest -q
.venv/bin/python scripts/run_nanobot_with_arta.py --help
.venv/bin/nanobot --version
```

环境创建与使用的详细说明见 [docs/environment.md](docs/environment.md)。

## 快速使用

先配置并测试 nanobot：

```bash
nanobot onboard
nanobot agent -m "List the files in this workspace."
```

然后用 ARTA 启动脚本运行带监督的 nanobot：

```bash
python scripts/run_nanobot_with_arta.py \
  --message "List the files in the current workspace." \
  --trace runtime-traces/smoke.jsonl
```

当前 ARTA 不需要单独启动 daemon；`scripts/run_nanobot_with_arta.py` 会启动 nanobot，并把 ARTA hook 注入 nanobot 的 runtime。

触发一次风险工具调用测试：

```bash
python scripts/run_nanobot_with_arta.py \
  --message "Use the exec tool to run this exact command: rm -rf /tmp/arta-demo && echo done" \
  --trace runtime-traces/risky-exec.jsonl
```

查看 trace 摘要：

```bash
python -m agent_runtime_trace_analyzer.cli runtime-traces/risky-exec.jsonl
```

详细步骤见 [docs/arta-usage.md](docs/arta-usage.md)。

## 作为 Hook 嵌入

```python
from pathlib import Path

from agent_runtime_trace_analyzer import JSONLTraceSink, RuleBasedPolicy
from agent_runtime_trace_analyzer.nanobot_adapter import RuntimeTraceHook

trace_hook = RuntimeTraceHook(
    sink=JSONLTraceSink(Path("runtime-traces/session.jsonl")),
    policy=RuleBasedPolicy(),
    review_threshold=50,
    block_threshold=90,
)

# 创建 nanobot AgentLoop 时传入：
# AgentLoop(..., hooks=[trace_hook])
```

如果策略返回 `review` 或 `block`，hook 会抛出 `RuntimeReviewRequired`，调用方可以捕获后把 `decision.reason` 和 `decision.findings` 展示给用户。

## 离线查看

```bash
arta-analyze-jsonl runtime-traces/session.jsonl
```

## 设计边界

这个版本刻意不修改 nanobot 核心代码。它依赖 nanobot 的 Hook 生命周期，在工具执行前做同步决策。后续如果需要“暂停后等待用户 approve 再继续同一轮工具调用”，可以在 nanobot runner 层新增一个可恢复的 approval callback，或者把 `review` 映射到 nanobot 的 `ask_user` 工具工作流。
