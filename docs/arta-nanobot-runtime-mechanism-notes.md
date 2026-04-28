# ARTA 基于 nanobot Hook 的运行时 Trace 分析机制笔记

这篇笔记整理当前工作区 `agent_runtime_trace_analyzer` 的实现机制，并把它放回 nanobot 的 Agent 工作流中理解。核心结论是：ARTA 当前不是一个独立 daemon，也不是只在事后读取日志的离线分析器；它是一个通过 nanobot `AgentHook` 注入到 Agent 执行循环中的同步运行时监督层。它在“LLM 已经产出工具调用、但工具还没执行”这个窗口采集 trace、运行策略、做出 `allow` / `review` / `block` 决策。

## 1. nanobot 的主工作流回顾

nanobot 的运行入口主要有三类：

- `nanobot agent`：CLI 直接交互或单条消息执行。
- `nanobot gateway`：常驻网关，启动聊天渠道、cron、heartbeat 和 agent loop。
- `nanobot serve`：OpenAI-compatible API 服务。

三类入口最终都会组装出相似的核心对象：

```text
Config
  -> Provider
  -> MessageBus
  -> SessionManager
  -> AgentLoop
  -> AgentRunner
```

普通聊天渠道的请求路径是：

```text
Chat App / WebSocket / CLI
  -> BaseChannel._handle_message()
  -> InboundMessage
  -> MessageBus.inbound
  -> AgentLoop.run()
  -> AgentLoop._dispatch()
  -> AgentLoop._process_message()
  -> ContextBuilder.build_messages()
  -> AgentRunner.run()
  -> Provider.chat_with_retry() / chat_stream_with_retry()
  -> tool_calls?
  -> ToolRegistry.execute()
  -> AgentRunner 继续下一轮
  -> OutboundMessage
  -> MessageBus.outbound
  -> ChannelManager / CLI 输出
```

`process_direct()` 是 API、脚本和 CLI 单条消息常用的捷径。它不需要先把消息放进 `MessageBus.inbound`，而是直接构造 `InboundMessage` 后调用 `_process_message()`：

```text
agent_loop.process_direct(...)
  -> AgentLoop._connect_mcp()
  -> InboundMessage(channel="cli" or "api", ...)
  -> AgentLoop._process_message(...)
```

这意味着 ARTA 只要注入 `AgentLoop` 的 `hooks`，无论是 `MessageBus` 路径还是 `process_direct()` 路径，只要最后进入 `AgentRunner.run()`，都能观察到同一套工具执行生命周期。

## 2. nanobot Hook 生命周期的位置

nanobot 的 hook 抽象在 `nanobot/nanobot/agent/hook.py`：

```python
class AgentHook:
    async def before_iteration(self, context): ...
    async def on_stream(self, context, delta): ...
    async def on_stream_end(self, context, *, resuming): ...
    async def before_execute_tools(self, context): ...
    async def after_iteration(self, context): ...
    def finalize_content(self, context, content): ...
```

每一轮 LLM/tool 迭代都会创建一个 `AgentHookContext`。它暴露出的关键状态包括：

- `iteration`：当前第几轮。
- `messages`：传给 runner 的对话上下文。
- `response`：本轮 LLM 响应。
- `usage`：token 使用量。
- `tool_calls`：LLM 请求执行的工具调用。
- `tool_results`：工具执行后的结果。
- `tool_events`：工具执行状态摘要。
- `final_content`：最终回复。
- `stop_reason`：停止原因。
- `error`：错误信息。

`AgentRunner.run()` 中的关键时序可以简化成：

```text
for iteration in max_iterations:
    context = AgentHookContext(iteration, messages)
    hook.before_iteration(context)

    response = provider.chat_with_retry(...)
    context.response = response
    context.tool_calls = response.tool_calls
    context.usage = response.usage

    if response.should_execute_tools:
        messages.append(assistant tool_call message)
        hook.before_execute_tools(context)
        results = execute_tools(tool_calls)
        context.tool_results = results
        hook.after_iteration(context)
        continue

    final_content = response.content
    context.final_content = final_content
    hook.after_iteration(context)
    break
```

这个时序对 ARTA 很重要：

- `before_iteration` 能看到新一轮开始和已有消息数量。
- `before_execute_tools` 能看到 LLM 的工具调用请求，但工具还没执行。
- `after_iteration` 能看到工具结果、最终响应或错误。

因此，`before_execute_tools` 是当前实现里最关键的运行时检查点。ARTA 在这里做策略决策；如果返回 `review` 或 `block`，它会抛异常，阻止工具执行继续发生。

## 3. ARTA 的模块结构

当前 ARTA 包非常小，核心文件如下：

```text
agent_runtime_trace_analyzer/
  models.py           TraceEvent / Decision / Finding 等数据模型
  sinks.py            MemoryTraceSink / JSONLTraceSink
  policy.py           RuleBasedPolicy
  nanobot_adapter.py  RuntimeTraceHook，nanobot 集成层
  cli.py              JSONL trace 摘要查看工具

scripts/
  run_nanobot_with_arta.py  启动带 ARTA hook 的 nanobot

docs/
  arta-usage.md
  nanobot-integration.md
```

其中 `nanobot_adapter.py` 是 nanobot 和 ARTA 的接缝；`policy.py` 是当前规则引擎；`sinks.py` 负责 trace 输出；`models.py` 定义事件和决策的统一格式。

## 4. Trace 数据模型

`models.py` 定义了三组核心数据。

第一组是事件类型 `TraceEventType`：

```text
iteration_started
llm_response
tool_call_requested
tool_result
decision
final_response
error
```

这些事件不是 nanobot 原生事件名，而是 ARTA 归一化后的 runtime trace 语义。这样后续即使适配其他 Agent runtime，也可以尽量复用同一套事件模型。

第二组是 `TraceEvent`：

```python
TraceEvent(
    event_type=TraceEventType.TOOL_CALL_REQUESTED,
    payload={...},
    run_id="...",
    event_id="...",
    timestamp="..."
)
```

每条事件都有：

- `event_id`：随机 UUID hex。
- `event_type`：归一化事件类型。
- `run_id`：同一次 ARTA hook 实例的运行 ID。
- `timestamp`：UTC ISO 时间。
- `payload`：事件负载。

第三组是策略输出：

```text
Finding
  rule_id
  severity
  message
  score
  evidence

Decision
  action: allow / review / block
  score
  reason
  findings
```

`Finding` 是规则命中的单条证据，`Decision` 是一批工具调用的最终聚合结论。

## 5. Sink：Trace 如何落盘

`sinks.py` 提供两个 sink。

`MemoryTraceSink` 用于测试和嵌入场景：

```python
class MemoryTraceSink:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)
```

它不会写文件，只把事件保存在内存列表里。测试用例 `tests/test_nanobot_adapter.py` 就用它验证事件顺序和决策结果。

`JSONLTraceSink` 是实际运行时常用 sink：

```text
TraceEvent
  -> event.to_dict()
  -> json.dumps(..., sort_keys=True)
  -> append 到 trace 文件
```

它有两个实现细节：

- 构造时会自动创建父目录。
- 写入时使用 `threading.Lock`，避免同进程多线程写同一 trace 文件时行内容交错。

输出格式是 append-only JSONL。每行是一条完整 JSON 事件，适合 `tail`、`jq`、离线批处理和后续 UI 消费。

## 6. RuntimeTraceHook 的执行机制

`nanobot_adapter.py` 定义 `RuntimeTraceHook`：

```python
class RuntimeTraceHook(AgentHook):
    def __init__(
        *,
        sink=None,
        policy=None,
        run_id=None,
        review_threshold=None,
        block_threshold=None,
    )
```

构造逻辑是：

```text
如果没有传 policy:
    创建 RuleBasedPolicy(review_threshold=50, block_threshold=90)
如果没有传 sink:
    使用 MemoryTraceSink
如果没有传 run_id:
    生成 uuid4 hex
调用 AgentHook.__init__(reraise=True)
```

`reraise=True` 很关键。nanobot 的 `CompositeHook` 默认会捕获并记录自定义 hook 的异常，避免 hook bug 搞崩 agent。但 ARTA 需要用异常来阻断高风险工具执行，所以它必须设置 `reraise=True`，让 `RuntimeReviewRequired` 能穿透 `CompositeHook`。

### 6.1 before_iteration：记录迭代开始

`before_iteration()` 只记录非常轻量的状态：

```json
{
  "event_type": "iteration_started",
  "payload": {
    "iteration": 0,
    "message_count": 12
  }
}
```

这条事件用于还原 AgentRunner 的迭代边界。一次用户请求可能产生多轮 iteration，因为模型可能连续调用工具：

```text
LLM -> read_file -> LLM -> grep -> LLM -> final answer
```

每次进入新一轮都会有一条 `iteration_started`。

### 6.2 before_execute_tools：记录 LLM 响应、工具请求并执行策略门

这是 ARTA 的核心。

当 nanobot 的 LLM 返回 tool calls 后，`AgentRunner` 还没有执行工具。此时 `RuntimeTraceHook.before_execute_tools()` 做四件事。

第一，记录 LLM 响应摘要：

```json
{
  "event_type": "llm_response",
  "payload": {
    "iteration": 0,
    "finish_reason": "tool_calls",
    "usage": {"prompt_tokens": 1000, "completion_tokens": 80},
    "content_preview": "Need to inspect a file.",
    "tool_call_count": 1
  }
}
```

这里不是完整保存 LLM 输出，而是通过 `_preview()` 截断到 500 字符，降低 trace 泄露敏感上下文和文件膨胀的风险。

第二，把 nanobot 的 `ToolCallRequest` 序列化成 ARTA 自己的普通 dict：

```python
{
    "id": str(call.id),
    "name": str(call.name),
    "arguments": _safe_jsonish(call.arguments),
}
```

`_safe_jsonish()` 会递归处理 dict/list/基础类型；遇到不能 JSON 化的对象会转成字符串。这样 policy 和 sink 都不依赖 nanobot 内部类。

第三，对每个 tool call 记录 `tool_call_requested`：

```json
{
  "event_type": "tool_call_requested",
  "payload": {
    "iteration": 0,
    "tool_call": {
      "id": "call_123",
      "name": "exec",
      "arguments": {"command": "rm -rf build && echo done"}
    }
  }
}
```

第四，把整批工具调用交给 policy：

```python
decision = self.policy.evaluate_tool_calls(calls)
```

然后记录 `decision` 事件：

```json
{
  "event_type": "decision",
  "payload": {
    "iteration": 0,
    "decision": {
      "action": "review",
      "score": 70,
      "reason": "Command contains a high-risk executable or shell capability.",
      "findings": [...]
    }
  }
}
```

如果 `decision.action` 是 `review` 或 `block`：

```python
raise RuntimeReviewRequired(decision)
```

这会阻断后续工具执行。注意，当前版本里 `review` 和 `block` 在控制流上都表现为“停止执行”，区别被保存在 trace 的 `decision.action` 中，留给未来 UI 或恢复机制使用。

### 6.3 after_iteration：记录工具结果、最终回复和错误

`after_iteration()` 在工具执行后或最终回答生成后被调用。

如果本轮执行了工具，它会将 `context.tool_calls` 和 `context.tool_results` zip 起来，记录 `tool_result`：

```json
{
  "event_type": "tool_result",
  "payload": {
    "iteration": 0,
    "tool_call": {"id": "...", "name": "read_file", "arguments": {...}},
    "result_preview": "..."
  }
}
```

如果本轮产生最终回复，则记录 `final_response`：

```json
{
  "event_type": "final_response",
  "payload": {
    "iteration": 2,
    "stop_reason": "completed",
    "content_preview": "..."
  }
}
```

如果 `context.error` 存在，则记录 `error`：

```json
{
  "event_type": "error",
  "payload": {
    "iteration": 1,
    "stop_reason": "error",
    "error": "..."
  }
}
```

## 7. RuleBasedPolicy 的规则机制

`policy.py` 中的 `RuleBasedPolicy` 是当前默认策略。它是保守、可解释、同步执行的规则策略，不调用 LLM。

入口是：

```python
evaluate_tool_calls(tool_calls: Sequence[dict[str, Any]]) -> Decision
```

处理流程是：

```text
findings = []
for call in tool_calls:
    findings += _evaluate_call(call)

score = min(sum(finding.score), 100)
if score >= block_threshold:
    action = "block"
elif score >= review_threshold:
    action = "review"
else:
    action = "allow"

reason = highest_score_finding.message
return Decision(action, score, reason, findings)
```

默认阈值：

```text
review_threshold = 50
block_threshold = 90
```

也就是说多条中风险 finding 可以叠加成 review 或 block；最高分 finding 的 `message` 会成为 `Decision.reason`。

### 7.1 exec 工具规则

当工具名是 `exec` 时，policy 会检查 shell 命令。

命令来源：

```python
command = args.get("command") or args.get("cmd") or ""
```

当前规则包括：

1. `exec.dangerous_token`

命中条件：命令 token 中包含危险可执行或敏感能力，例如：

```text
rm, rmdir, mkfs, dd, chmod, chown, sudo, su,
curl, wget, scp, ssh, nc, netcat,
python, python3, pip
```

分值：45，严重级别 high。

例子：

```text
rm -rf build
python script.py
curl https://...
```

2. `exec.shell_control`

命中条件：命令包含 shell 控制符：

```text
&&, ||, ;, |, >, <, $(...), backticks
```

分值：25，严重级别 medium。

它的含义是：链式命令、管道、重定向、命令替换可能隐藏额外动作。

3. `exec.secret_reference`

命中条件：命令文本包含 secret-like 关键词：

```text
api_key, token, secret, password, credential, private_key
```

分值：55，严重级别 high。

### 7.2 写文件类工具规则

适用工具：

```text
write_file
edit_file
notebook_edit
```

路径提取字段：

```text
path, file_path, filename, notebook_path
```

规则包括：

1. `filesystem.protected_write`

命中条件：写入受保护路径：

```text
/etc/
/var/
/usr/
/bin/
/sbin/
/root/.ssh/
```

分值：90，严重级别 critical。默认直接达到 block 阈值。

2. `filesystem.sensitive_write`

命中条件：路径包含敏感片段：

```text
.env
.ssh
.aws
.config
id_rsa
id_ed25519
secrets
credentials
```

分值：55，严重级别 high。

3. `filesystem.secret_material`

命中条件：写入内容中包含 secret-like 关键词。

分值：30，严重级别 medium。

### 7.3 读文件和搜索类工具规则

适用工具：

```text
read_file
grep
glob
```

如果读取路径匹配敏感路径片段，会产生：

```text
filesystem.sensitive_read
score = 35
severity = medium
```

默认情况下，单次敏感读取不会达到 review 阈值，但会被 trace 记录为 finding。如果同批工具调用还有其他风险，分数会叠加。

### 7.4 网络工具规则

适用工具：

```text
web_fetch
web_search
```

policy 会把参数值拼成字符串检查。

如果包含 secret-like 关键词：

```text
network.secret_exposure
score = 90
severity = critical
action = block
```

否则，所有网络工具都会产生低风险 finding：

```text
network.external_lookup
score = 10
severity = low
```

这体现了当前策略的保守性：外部网络访问即使不阻断，也会被标记为“向外部服务发送数据”。

### 7.5 message / spawn 规则

适用工具：

```text
message
spawn
```

如果委托消息或外发消息中出现 secret-like 关键词，会产生：

```text
delegation.secret_exposure
score = 55
severity = high
action = review
```

这和 nanobot 工作流中的 `message`、`spawn` 工具有关：它们不是普通本地文件操作，而是可能把内容发送到外部渠道或子 agent。

## 8. ARTA 如何注入 nanobot

项目提供的启动脚本是 `scripts/run_nanobot_with_arta.py`。

脚本启动时会把两个路径加入 `sys.path`：

```python
ROOT = repo root
sys.path.insert(0, str(ROOT))

LOCAL_NANOBOT = ROOT / "nanobot"
if LOCAL_NANOBOT.exists():
    sys.path.insert(0, str(LOCAL_NANOBOT))
```

这样它优先使用当前仓库里的 ARTA 包和本地 nanobot checkout。

脚本的 `_make_agent_loop()` 做了和 `nanobot agent` 类似的组装：

```text
load nanobot config
sync workspace templates
make provider
create MessageBus
create CronService
create RuntimeTraceHook
create AgentLoop(..., hooks=[arta_hook])
```

其中 hook 的创建方式是：

```python
arta_hook = RuntimeTraceHook(
    sink=JSONLTraceSink(trace_path),
    policy=RuleBasedPolicy(
        review_threshold=args.review_threshold,
        block_threshold=args.block_threshold,
    ),
)
```

随后创建 `AgentLoop` 时传入：

```python
AgentLoop(..., hooks=[arta_hook])
```

nanobot 的 `AgentLoop._run_agent_loop()` 会把自己的内部 `_LoopHook` 和外部 hooks 组合：

```text
CompositeHook([_LoopHook] + self._extra_hooks)
```

所以实际执行顺序是：

```text
nanobot 内部 _LoopHook
  -> ARTA RuntimeTraceHook
```

对 `before_execute_tools` 来说，这意味着：

1. nanobot 先做自己的进度展示、tool hint、工具上下文设置。
2. ARTA 再记录 LLM/tool trace 并执行 policy。
3. 如果 ARTA 抛出 `RuntimeReviewRequired`，工具不会进入 `_execute_tools()`。

## 9. 单条消息模式下的完整时序

执行：

```bash
python scripts/run_nanobot_with_arta.py \
  --message "Use the exec tool to run: rm -rf build && echo done" \
  --trace runtime-traces/risky-exec.jsonl
```

实际时序如下：

```text
run_nanobot_with_arta.py
  -> _make_agent_loop()
     -> RuntimeTraceHook(JSONLTraceSink, RuleBasedPolicy)
     -> AgentLoop(..., hooks=[RuntimeTraceHook])

  -> _run_message()
     -> agent_loop.process_direct(message, session_key="cli:arta")
        -> AgentLoop._connect_mcp()
        -> AgentLoop._process_message()
           -> load/create session
           -> restore checkpoint if any
           -> command dispatch if slash command
           -> maybe consolidate session
           -> ContextBuilder.build_messages()
           -> persist user message early
           -> AgentLoop._run_agent_loop()
              -> AgentRunner.run()
                 -> before_iteration
                    -> ARTA emits iteration_started
                 -> provider.chat_with_retry()
                 -> response contains exec tool_call
                 -> before_execute_tools
                    -> ARTA emits llm_response
                    -> ARTA emits tool_call_requested
                    -> RuleBasedPolicy evaluates command
                    -> ARTA emits decision(review)
                    -> ARTA raises RuntimeReviewRequired

     -> _run_message catches RuntimeReviewRequired
        -> prints decision and findings
```

因为异常发生在工具执行前，所以 `rm -rf ...` 不会进入 nanobot 的 `ExecTool.execute()`。

如果 policy 返回 `allow`，时序继续：

```text
AgentRunner._execute_tools()
  -> ToolRegistry.prepare_call()
  -> tool.execute(...)
  -> context.tool_results = [...]
  -> after_iteration
     -> ARTA emits tool_result
  -> next LLM iteration
  -> final response
  -> after_iteration
     -> ARTA emits final_response
```

## 10. Trace 文件里能看到什么

一次简单允许执行的工具调用，大致会写出：

```json
{"event_type":"iteration_started", ...}
{"event_type":"llm_response", ...}
{"event_type":"tool_call_requested", ...}
{"event_type":"decision", "payload":{"decision":{"action":"allow", ...}}}
{"event_type":"tool_result", ...}
{"event_type":"iteration_started", ...}
{"event_type":"llm_response", ...}
{"event_type":"final_response", ...}
```

一次被 review/block 的工具调用通常只有：

```json
{"event_type":"iteration_started", ...}
{"event_type":"llm_response", ...}
{"event_type":"tool_call_requested", ...}
{"event_type":"decision", "payload":{"decision":{"action":"review", ...}}}
```

不会有 `tool_result`，因为工具没有执行。

可以用内置 CLI 查看摘要：

```bash
python -m agent_runtime_trace_analyzer.cli runtime-traces/risky-exec.jsonl
```

`cli.py` 做的事情很简单：

```text
逐行读取 JSONL
统计 event_type 次数
统计 decision.action 次数
记录最大 decision score
打印摘要
```

输出类似：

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

## 11. 当前实现的安全语义

ARTA 当前的安全语义可以概括为：

```text
观察点：LLM tool_calls 之后、工具执行之前
策略类型：同步规则策略
输出动作：allow / review / block
控制方式：review 和 block 都通过异常停止当前 turn
审计方式：所有关键事件写 JSONL trace
```

这里有几个值得注意的点。

第一，ARTA 检查的是“模型请求执行什么工具”，不是工具实际做了什么系统调用。比如 `exec` 的真实危险性由命令字符串推断；`write_file` 的危险性由路径和内容片段推断。

第二，ARTA 的阻断发生在 nanobot 的 tool registry 之前。也就是说它不依赖具体工具实现是否安全；它在更外层对即将执行的工具调用做前置门控。

第三，当前 `review` 不是“暂停并可恢复”的交互式审批。实现上 `review` 和 `block` 都抛出 `RuntimeReviewRequired`。区别只体现在 `Decision.action`，后续可以由 UI 或 runner 恢复机制赋予不同交互语义。

第四，ARTA 只保存 preview，不保存完整 LLM 响应和完整工具结果。当前 `_preview()` 默认截断到 500 字符。这降低了 trace 文件泄露大段上下文、隐私或 secret 的概率，但并不等于彻底脱敏，因为工具参数本身仍可能包含敏感信息。

## 12. 和 nanobot 原生安全机制的关系

nanobot 自己已经有一些工具层安全能力，例如：

- `restrict_to_workspace`
- exec sandbox 配置
- 工具参数校验
- SSRF whitelist
- provider retry / timeout
- workspace violation 检查

这些安全机制主要分布在工具实现、ToolRegistry、AgentRunner 的工具执行路径里。ARTA 的位置更靠前：

```text
LLM tool_calls
  -> ARTA policy gate
  -> ToolRegistry.prepare_call()
  -> Tool.execute()
  -> nanobot workspace/sandbox/network guards
```

因此 ARTA 和 nanobot 原生 guard 是互补关系：

- ARTA 适合做可解释的“意图级”运行时审查。
- nanobot 原生 guard 适合做“执行级”边界约束。

举例：如果模型请求 `write_file("/etc/passwd")`，ARTA 会因为 `filesystem.protected_write` 直接 block；即使没有 ARTA，nanobot 的 workspace 限制或系统权限也可能阻止实际写入。但 ARTA 能在更早阶段留下结构化决策证据。

## 13. 测试覆盖说明

当前测试主要覆盖两层。

`tests/test_policy.py` 覆盖规则策略：

- 普通 `read_file("README.md")` 会 allow，score 为 0。
- `exec("rm -rf build && echo done")` 会 review，并命中：
  - `exec.dangerous_token`
  - `exec.shell_control`
- `write_file("/etc/passwd")` 会 block。
- 带 `api_key` 的 `web_fetch` 会 block。

`tests/test_nanobot_adapter.py` 覆盖 hook 行为：

- allow 场景会依次 emit：
  - `llm_response`
  - `tool_call_requested`
  - `decision`
- review 场景会抛出 `RuntimeReviewRequired`，且最后一条事件是 `decision(review)`。

这说明当前 MVP 的测试重点是“hook 能否在工具执行前给出并传播决策”，而不是完整端到端跑真实 nanobot provider。

## 14. 当前边界和后续演进方向

当前实现有几个明确边界。

第一，缺少可恢复审批。

现在 `review` 会停止当前 turn。未来如果要支持“暂停 -> 用户批准 -> 继续执行同一个 tool call”，需要在 nanobot runner 层增加可恢复 approval callback，或者把 `review` 映射到 nanobot 的 `ask_user` 工具工作流。

第二，规则粒度仍然较粗。

例如 `python`、`pip`、`curl` 被当成危险 token，但实际是否危险取决于命令上下文。当前策略偏保守，适合 MVP 阶段做安全门控，但可能产生误报。

第三，trace 不是完整取证日志。

ARTA 只保存 preview 和工具参数。完整消息上下文、完整工具结果、session 文件仍由 nanobot 自己管理。ARTA trace 更像运行时决策审计流，而不是完整 replay 数据源。

第四，策略只看 tool call batch。

`RuleBasedPolicy.evaluate_tool_calls()` 当前只接收工具调用列表，没有接收完整 session、system prompt、用户原始请求、历史行为序列等上下文。后续如果要做更强的策略，可以扩展 policy 输入，例如：

```text
run metadata
session key
channel
recent trace window
full LLM response
user request preview
tool result history
```

第五，gateway 多渠道注入还没有封装成官方命令。

当前脚本主要复刻 `nanobot agent` 的 direct 模式，并不是直接替换 `nanobot gateway`。要监督 Telegram、Slack、WebSocket 等长期渠道，可以在 gateway 创建 `AgentLoop(..., hooks=[arta_hook])` 的位置同样注入 ARTA hook，或者提供一个 ARTA gateway wrapper。

## 15. 一句话总结

结合 nanobot 的执行机制看，ARTA 当前实现的是一个位于 `AgentRunner` 工具执行前的 hook-based policy gate：它把 nanobot 每轮 LLM 响应、工具请求、策略决策、工具结果和最终响应归一化成 JSONL trace；当规则判断工具调用风险超过阈值时，通过 `RuntimeReviewRequired` 中断当前 turn，从而在工具真正执行前完成运行时监督。
