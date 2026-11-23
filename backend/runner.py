"""One async entry point for every LLM call: run_agent().

It drives the Claude Agent SDK, which spawns the local `claude` CLI and
authenticates with your Claude Code login, so usage bills to the subscription
rather than an API key. This replaces the old LangChain/subprocess wrapper:
LangGraph nodes are plain async functions, so they can await this directly.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, Callable

from . import config, logbus

# Built-ins that could change the filesystem or spawn work; nodes only read.
DISALLOWED_BUILTINS = [
    "Bash", "BashOutput", "KillShell", "Write", "Edit", "MultiEdit",
    "NotebookEdit", "Task", "TodoWrite", "ExitPlanMode",
]

# The tools a write_guard unlocks. Everything else in DISALLOWED_BUILTINS stays blocked.
WRITE_TOOLS = ("Edit", "Write")

# Given the file_path of an Edit or Write, return a reason to refuse it, or None to allow it.
WriteGuard = Callable[[str], "str | None"]


def write_hook(guard: WriteGuard):
    """A PreToolUse hook that approves or refuses each Edit/Write by its path.

    The write tools are left out of allowed_tools, so this hook is the only thing that can
    approve a write: if it is ever not consulted, the call falls to "ask", which a headless
    CLI refuses. Other tools get no opinion ({}), so allowed_tools decides for them.
    """
    async def gate(input_data: dict, *_: Any) -> dict:  # also passed tool_use_id and context
        name = input_data.get("tool_name", "")
        if name not in WRITE_TOOLS:
            return {}
        path = str((input_data.get("tool_input") or {}).get("file_path") or "")
        reason = guard(path)
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny" if reason else "allow",
            "permissionDecisionReason": reason or "inside the editable folders",
        }}
    return gate


@dataclass
class AgentResult:
    text: str
    structured_output: Any = None
    cost_usd: float | None = None
    duration_ms: int | None = None
    num_turns: int | None = None
    session_id: str | None = None
    usage: dict = field(default_factory=dict)
    duration_api_ms: int | None = None
    tokens: dict = field(default_factory=dict)  # input, output, cache_read, cache_write, web_searches
    model: str = ""  # the model this call ran on

    def usage_record(self, node: str, model: str) -> dict:
        return {
            "node": node,
            "model": model,
            "cost_usd": self.cost_usd,
            "duration_ms": self.duration_ms,
            "num_turns": self.num_turns,
            "session_id": self.session_id,
        }


def token_counts(usage: dict | None, model_usage: dict | None) -> dict:
    """Token and web-search totals for one call.

    model_usage (per model, camelCase) covers every model the CLI used, so it is
    preferred; the flat usage dict is the fallback for older CLIs.
    """
    if model_usage:
        def total(key: str) -> int:
            return sum(int(m.get(key) or 0) for m in model_usage.values())
        return {
            "input": total("inputTokens"),
            "output": total("outputTokens"),
            "cache_read": total("cacheReadInputTokens"),
            "cache_write": total("cacheCreationInputTokens"),
            "web_searches": total("webSearchRequests"),
        }
    if usage:
        return {
            "input": usage.get("input_tokens"),
            "output": usage.get("output_tokens"),
            "cache_read": usage.get("cache_read_input_tokens"),
            "cache_write": usage.get("cache_creation_input_tokens"),
            "web_searches": (usage.get("server_tool_use") or {}).get("web_search_requests"),
        }
    return {}


class AgentError(RuntimeError):
    pass


async def run_agent(
    prompt: str,
    *,
    node: str,
    system_prompt: str,
    run_id: str | None = None,
    output_schema: dict | None = None,
    cwd: str | os.PathLike | None = None,
    add_dirs: list[str | os.PathLike] | None = None,
    max_turns: int = 80,
    model: str | None = None,
    write_guard: WriteGuard | None = None,
) -> AgentResult:
    """Without write_guard, every write tool is blocked. With it, Edit and Write are available
    (if the node lists them) and each call is approved or refused by write_guard(file_path)."""
    settings = config.NODE_SETTINGS[node]
    model = model or settings["model"]
    if config.FAKE_LLM:
        from .fakes import fake_result

        logbus.log(run_id, f"{node}: FAKE_LLM response ({model})")
        await asyncio.sleep(0.3)
        r = fake_result(node, prompt, output_schema, write_guard)
        r.model = model
        return r

    from claude_agent_sdk import (
        AssistantMessage,
        ClaudeAgentOptions,
        HookMatcher,
        ResultMessage,
        TextBlock,
        ToolUseBlock,
        query,
    )

    # The CLI subprocess inherits os.environ. If an API key is set (e.g. in .env),
    # the CLI would silently bill the API instead of the subscription login.
    os.environ.pop("ANTHROPIC_API_KEY", None)

    tools = list(settings["tools"])
    allowed, disallowed, hooks = tools, DISALLOWED_BUILTINS, None
    if write_guard is not None:
        allowed = [t for t in tools if t not in WRITE_TOOLS]
        disallowed = [t for t in DISALLOWED_BUILTINS if t not in WRITE_TOOLS]
        # on_failure="block": a hook that crashes refuses the write instead of letting it through.
        hooks = {"PreToolUse": [HookMatcher(hooks=[write_hook(write_guard)], on_failure="block")]}
    options = ClaudeAgentOptions(
        system_prompt=system_prompt,
        model=model,
        effort=settings["effort"],
        allowed_tools=allowed,
        tools=tools,
        disallowed_tools=disallowed,
        permission_mode="default",  # fail closed: only allow-listed (or hook-approved) tools run
        setting_sources=[],  # don't inherit user/project CLAUDE.md or settings
        max_turns=max_turns,
        cwd=str(cwd or config.ROOT),
        add_dirs=[str(d) for d in (add_dirs or [])],
        output_format={"type": "json_schema", "schema": output_schema} if output_schema else None,
        hooks=hooks,
    )

    logbus.log(run_id, f"{node}: started ({model}, effort {settings['effort']})")
    text_parts: list[str] = []
    result: ResultMessage | None = None
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    text_parts.append(block.text)
                elif isinstance(block, ToolUseBlock):
                    detail = block.input.get("query") or block.input.get("url") or block.input.get("pattern") or block.input.get("file_path") or ""
                    logbus.log(run_id, f"{node}: {block.name} {str(detail)[:120]}", kind="tool")
        elif isinstance(message, ResultMessage):
            result = message

    if result is None:
        raise AgentError(f"{node}: CLI ended without a result message")
    if result.is_error:
        raise AgentError(f"{node}: {result.subtype} {result.errors or result.result or ''}".strip())

    text = (result.result or "".join(text_parts)).strip()
    cost = f"${result.total_cost_usd:.3f}" if result.total_cost_usd is not None else "n/a"
    logbus.log(run_id, f"{node}: done in {result.duration_ms / 1000:.0f}s, {result.num_turns} turns, {cost}")
    return AgentResult(
        text=text,
        structured_output=result.structured_output,
        cost_usd=result.total_cost_usd,
        duration_ms=result.duration_ms,
        num_turns=result.num_turns,
        session_id=result.session_id,
        usage=result.usage or {},
        duration_api_ms=result.duration_api_ms,
        tokens=token_counts(result.usage, result.model_usage),
        model=model,
    )
