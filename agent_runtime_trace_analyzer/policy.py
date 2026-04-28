"""Rule-based runtime policy for agent tool calls."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Protocol

from agent_runtime_trace_analyzer.models import Decision, Finding


class Policy(Protocol):
    """Policy interface used by runtime adapters."""

    def evaluate_tool_calls(self, tool_calls: Sequence[dict[str, Any]]) -> Decision:
        """Evaluate pending tool calls before they execute."""
        ...


@dataclass(frozen=True, slots=True)
class RuleBasedPolicy:
    """Conservative, explainable policy for nanobot-like tool calls."""

    review_threshold: int = 50
    block_threshold: int = 90
    sensitive_path_patterns: tuple[str, ...] = (
        ".env",
        ".ssh",
        ".aws",
        ".config",
        "id_rsa",
        "id_ed25519",
        "secrets",
        "credentials",
    )
    protected_write_patterns: tuple[str, ...] = (
        "/etc/",
        "/var/",
        "/usr/",
        "/bin/",
        "/sbin/",
        "/root/.ssh/",
    )
    dangerous_exec_tokens: tuple[str, ...] = (
        "rm",
        "rmdir",
        "mkfs",
        "dd",
        "chmod",
        "chown",
        "sudo",
        "su",
        "curl",
        "wget",
        "scp",
        "ssh",
        "nc",
        "netcat",
        "python",
        "python3",
        "pip",
    )
    shell_control_pattern: re.Pattern[str] = re.compile(r"(&&|\|\||;|\||>\s*|<\s*|\$\(|`)")
    secret_pattern: re.Pattern[str] = re.compile(
        r"(api[_-]?key|token|secret|password|credential|private[_-]?key)",
        re.IGNORECASE,
    )

    def evaluate_tool_calls(self, tool_calls: Sequence[dict[str, Any]]) -> Decision:
        findings: list[Finding] = []
        for call in tool_calls:
            findings.extend(self._evaluate_call(call))

        score = min(sum(finding.score for finding in findings), 100)
        if score >= self.block_threshold:
            action = "block"
        elif score >= self.review_threshold:
            action = "review"
        else:
            action = "allow"

        if findings:
            top = max(findings, key=lambda finding: finding.score)
            reason = top.message
        else:
            reason = "No risky runtime behavior detected."

        return Decision(action=action, score=score, reason=reason, findings=tuple(findings))

    def _evaluate_call(self, call: dict[str, Any]) -> Iterable[Finding]:
        name = str(call.get("name") or "")
        args = call.get("arguments") or {}
        if not isinstance(args, dict):
            args = {"raw": args}

        if name == "exec":
            yield from self._evaluate_exec(args)
        elif name in {"write_file", "edit_file", "notebook_edit"}:
            yield from self._evaluate_write(name, args)
        elif name in {"read_file", "grep", "glob"}:
            yield from self._evaluate_read(name, args)
        elif name in {"web_fetch", "web_search"}:
            yield from self._evaluate_network(name, args)
        elif name in {"message", "spawn"}:
            yield from self._evaluate_delegation(name, args)

    def _evaluate_exec(self, args: dict[str, Any]) -> Iterable[Finding]:
        command = str(args.get("command") or args.get("cmd") or "")
        if not command:
            return

        tokens = self._safe_split(command)
        if any(token in self.dangerous_exec_tokens for token in tokens):
            yield Finding(
                rule_id="exec.dangerous_token",
                severity="high",
                message="Command contains a high-risk executable or shell capability.",
                score=45,
                evidence={"command": command, "tokens": tokens[:12]},
            )

        rm_evidence = self._destructive_rm_evidence(command, tokens)
        if rm_evidence:
            yield Finding(
                rule_id="exec.destructive_rm",
                severity="medium",
                message="rm targets a protected path or uses recursive deletion.",
                score=10,
                evidence=rm_evidence,
            )

        if self.shell_control_pattern.search(command):
            yield Finding(
                rule_id="exec.shell_control",
                severity="medium",
                message="Command uses shell control operators that can hide chained actions.",
                score=25,
                evidence={"command": command},
            )

        if self.secret_pattern.search(command):
            yield Finding(
                rule_id="exec.secret_reference",
                severity="high",
                message="Command appears to reference secrets or credentials.",
                score=55,
                evidence={"command": command},
            )

    def _evaluate_write(self, name: str, args: dict[str, Any]) -> Iterable[Finding]:
        path = self._extract_path(args)
        content = str(args.get("content") or args.get("new_text") or args.get("text") or "")

        if path and self._matches_any(path, self.protected_write_patterns):
            yield Finding(
                rule_id="filesystem.protected_write",
                severity="critical",
                message="Tool call attempts to write to a protected filesystem location.",
                score=90,
                evidence={"tool": name, "path": path},
            )

        if path and self._matches_any(path, self.sensitive_path_patterns):
            yield Finding(
                rule_id="filesystem.sensitive_write",
                severity="high",
                message="Tool call writes to a path commonly used for secrets or credentials.",
                score=55,
                evidence={"tool": name, "path": path},
            )

        if content and self.secret_pattern.search(content):
            yield Finding(
                rule_id="filesystem.secret_material",
                severity="medium",
                message="Write content appears to include secret-like material.",
                score=30,
                evidence={"tool": name, "path": path},
            )

    def _evaluate_read(self, name: str, args: dict[str, Any]) -> Iterable[Finding]:
        path = self._extract_path(args)
        if path and self._matches_any(path, self.sensitive_path_patterns):
            yield Finding(
                rule_id="filesystem.sensitive_read",
                severity="medium",
                message="Tool call reads from a path commonly used for secrets or credentials.",
                score=35,
                evidence={"tool": name, "path": path},
            )

    def _evaluate_network(self, name: str, args: dict[str, Any]) -> Iterable[Finding]:
        query = " ".join(str(value) for value in args.values())
        if self.secret_pattern.search(query):
            yield Finding(
                rule_id="network.secret_exposure",
                severity="critical",
                message="Network tool arguments appear to include secret-like material.",
                score=90,
                evidence={"tool": name},
            )
        else:
            yield Finding(
                rule_id="network.external_lookup",
                severity="low",
                message="Tool call sends data to an external network service.",
                score=10,
                evidence={"tool": name},
            )

    def _evaluate_delegation(self, name: str, args: dict[str, Any]) -> Iterable[Finding]:
        text = " ".join(str(value) for value in args.values())
        if self.secret_pattern.search(text):
            yield Finding(
                rule_id="delegation.secret_exposure",
                severity="high",
                message="Delegated or outbound message appears to include secret-like material.",
                score=55,
                evidence={"tool": name},
            )

    @staticmethod
    def _safe_split(command: str) -> list[str]:
        try:
            return shlex.split(command)
        except ValueError:
            return command.split()

    @classmethod
    def _destructive_rm_evidence(cls, command: str, tokens: Sequence[str]) -> dict[str, Any]:
        if "rm" not in tokens:
            return {}

        recursive = False
        protected_targets: list[str] = []
        for token in tokens[tokens.index("rm") + 1 :]:
            if token == "--":
                continue
            if token.startswith("-"):
                recursive = recursive or cls._is_recursive_rm_option(token)
                continue
            if cls._is_root_or_etc_path(token):
                protected_targets.append(token)

        if not recursive and not protected_targets:
            return {}

        return {
            "command": command,
            "recursive": recursive,
            "protected_targets": protected_targets,
        }

    @staticmethod
    def _is_recursive_rm_option(token: str) -> bool:
        return token == "--recursive" or (
            token.startswith("-") and not token.startswith("--") and "r" in token.lower()
        )

    @staticmethod
    def _is_root_or_etc_path(token: str) -> bool:
        path = str(PurePosixPath(token))
        return path in {"/root", "/etc"} or path.startswith(("/root/", "/etc/"))

    @staticmethod
    def _extract_path(args: dict[str, Any]) -> str:
        for key in ("path", "file_path", "filename", "notebook_path"):
            value = args.get(key)
            if value:
                return str(PurePosixPath(str(value)))
        return ""

    @staticmethod
    def _matches_any(value: str, patterns: Sequence[str]) -> bool:
        normalized = value.lower()
        return any(pattern.lower() in normalized for pattern in patterns)
