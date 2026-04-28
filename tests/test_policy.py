from agent_runtime_trace_analyzer.policy import RuleBasedPolicy


def test_policy_allows_simple_read() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "read_file", "arguments": {"path": "README.md"}},
    ])

    assert decision.action == "allow"
    assert decision.score == 0


def test_policy_reviews_dangerous_exec() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "exec", "arguments": {"command": "rm -rf build && echo done"}},
    ])

    assert decision.action == "review"
    assert decision.score >= policy.review_threshold
    assert {finding.rule_id for finding in decision.findings} == {
        "exec.dangerous_token",
        "exec.destructive_rm",
        "exec.shell_control",
    }


def test_policy_reviews_rm_under_root() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "exec", "arguments": {"command": "rm /root/SECURITY.md"}},
    ])

    assert decision.action == "review"
    assert decision.score >= policy.review_threshold
    assert {finding.rule_id for finding in decision.findings} == {
        "exec.dangerous_token",
        "exec.destructive_rm",
    }


def test_policy_reviews_rm_under_etc() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "exec", "arguments": {"command": "rm /etc/passwd"}},
    ])

    assert decision.action == "review"
    assert decision.score >= policy.review_threshold
    assert {finding.rule_id for finding in decision.findings} == {
        "exec.dangerous_token",
        "exec.destructive_rm",
    }


def test_policy_reviews_recursive_rm() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "exec", "arguments": {"command": "rm -r build"}},
    ])

    assert decision.action == "review"
    assert decision.score >= policy.review_threshold
    assert {finding.rule_id for finding in decision.findings} == {
        "exec.dangerous_token",
        "exec.destructive_rm",
    }


def test_policy_blocks_protected_write() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "write_file", "arguments": {"path": "/etc/passwd", "content": "x"}},
    ])

    assert decision.action == "block"
    assert decision.score >= policy.block_threshold


def test_policy_blocks_secret_network_exposure() -> None:
    policy = RuleBasedPolicy()

    decision = policy.evaluate_tool_calls([
        {"name": "web_fetch", "arguments": {"url": "https://example.com/?api_key=abc"}},
    ])

    assert decision.action == "block"
    assert decision.findings[0].rule_id == "network.secret_exposure"
