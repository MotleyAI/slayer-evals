"""Normalizing Claude Agent SDK messages into the agent-agnostic `Trace`."""

import json
from typing import Any

from claude_agent_sdk import AssistantMessage, ResultMessage, ToolResultBlock, ToolUseBlock, UserMessage

from slayer_evals.core import EndReason, ParsedResult, Profile, PythonAudit, ToolCall, Trace, TurnUsage, Usage

PYTHON_TOOL = "python"
# Tools whose successful results are tables.
TABLE_TOOLS = ("query", "sql")


def tool_name(name: str) -> str:
    """`mcp__<server>__<tool>` → `<tool>`."""
    return name.split("__", 2)[2] if name.startswith("mcp__") and name.count("__") >= 2 else name


def _unwrap(text: str) -> str:
    """The CLI hands a tool's structured content back as `{"result": "<text>"}`; return the tool's own text."""
    if not text.startswith('{"result"'):
        return text
    try:
        payload = json.loads(text)
    except ValueError:
        return text
    if isinstance(payload, dict) and set(payload) == {"result"} and isinstance(payload["result"], str):
        return payload["result"]
    return text


def result_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return _unwrap(content)
    texts = [str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type", "text") == "text"]
    return "\n".join(_unwrap(t) for t in texts)


def _usage(raw: dict[str, Any] | None) -> tuple[int, int, int, int]:
    raw = raw or {}
    return (
        int(raw.get("input_tokens") or 0),
        int(raw.get("output_tokens") or 0),
        int(raw.get("cache_read_input_tokens") or 0),
        int(raw.get("cache_creation_input_tokens") or 0),
    )


def _fallback_usage(messages: list[Any]) -> tuple[Usage, int]:
    """Per-turn usage summed once per assistant message id (one API turn may span several messages)."""
    seen: dict[str, dict[str, Any] | None] = {}
    for k, msg in enumerate(messages):
        if isinstance(msg, AssistantMessage):
            seen.setdefault(msg.message_id or f"anon-{k}", msg.usage)
    totals = [sum(col) for col in zip(*(_usage(u) for u in seen.values()), strict=True)] or [0, 0, 0, 0]
    usage = Usage(
        input_tokens=totals[0],
        output_tokens=totals[1],
        cache_read_tokens=totals[2],
        cache_write_tokens=totals[3],
        partial=True,
    )
    return usage, len(seen)


def _turn_usage(raw: dict[str, Any] | None) -> TurnUsage:
    inp, _, read, write = _usage(raw)
    return TurnUsage(input_tokens=inp, cache_read_tokens=read, cache_write_tokens=write)


def _estimate_result_tokens(calls: list[ToolCall], turns: list[TurnUsage]) -> None:
    """Each call's share of its turn's prompt growth to the next turn, by result length (equal when all are empty)."""
    for turn in range(1, len(turns)):
        growth = turns[turn].prompt_tokens - turns[turn - 1].prompt_tokens
        issued = [c for c in calls if c.turn == turn]
        if growth <= 0 or not issued:
            continue
        lengths = [len(c.result_text) for c in issued]
        total = sum(lengths)
        for call, length in zip(issued, lengths, strict=True):
            call.result_tokens = round(growth * (length / total if total else 1 / len(issued)))


class _Calls:
    """Tool calls in issue order, with each API turn's input usage, filled message by message."""

    def __init__(self, received_s: list[float] | None):
        self.received_s = received_s
        self.calls: dict[str, ToolCall] = {}
        self.turn_ids: dict[str, int] = {}
        self.turn_usage: list[TurnUsage] = []

    def issued(self, k: int, msg: AssistantMessage) -> None:
        mid = msg.message_id or f"anon-{k}"
        if mid not in self.turn_ids:
            self.turn_ids[mid] = len(self.turn_ids) + 1
            self.turn_usage.append(_turn_usage(msg.usage))
        for block in msg.content:
            if isinstance(block, ToolUseBlock):
                tool = tool_name(block.name)
                self.calls[block.id] = ToolCall(tool=tool, args=dict(block.input), turn=self.turn_ids[mid])

    def answered(self, k: int, msg: UserMessage) -> None:
        for block in msg.content if isinstance(msg.content, list) else []:
            if not isinstance(block, ToolResultBlock) or block.tool_use_id not in self.calls:
                continue
            call = self.calls[block.tool_use_id]
            call.result_text = result_text(block.content)
            call.is_error = bool(block.is_error)
            if self.received_s is not None and k < len(self.received_s):
                call.elapsed_s = self.received_s[k]
            if call.tool in TABLE_TOOLS and not call.is_error:
                call.parsed = ParsedResult.from_text(call.result_text)


def normalize_messages(
    messages: list[Any],
    end_reason: EndReason,
    error: str | None = None,
    python_audits: list[PythonAudit] | None = None,
    profile: Profile = "slayer",
    received_s: list[float] | None = None,
) -> Trace:
    """`received_s[k]`: when message `k` arrived, in seconds after the prompt was sent."""
    seen = _Calls(received_s)
    result: ResultMessage | None = None
    for k, msg in enumerate(messages):
        if isinstance(msg, AssistantMessage):
            seen.issued(k, msg)
        elif isinstance(msg, UserMessage):
            seen.answered(k, msg)
        elif isinstance(msg, ResultMessage):
            result = msg
    turn_usage = seen.turn_usage
    ordered = list(seen.calls.values())
    _estimate_result_tokens(ordered, turn_usage)
    audits = iter(python_audits or [])
    for call in ordered:
        if call.tool == PYTHON_TOOL:
            call.audit = next(audits, None)
    if result is not None:
        inp, out, read, write = _usage(result.usage)
        usage = Usage(input_tokens=inp, output_tokens=out, cache_read_tokens=read, cache_write_tokens=write)
        turns, cost = result.num_turns, result.total_cost_usd
    else:
        usage, turns = _fallback_usage(messages)
        cost = None
    return Trace(
        profile=profile,
        calls=ordered,
        turn_usage=turn_usage,
        usage=usage,
        cost_usd=cost,
        turns=turns,
        end_reason=end_reason,
        error=error,
    )


def _jsonable(obj: Any) -> Any:
    if hasattr(obj, "__dict__"):
        return {"type": type(obj).__name__, **vars(obj)}
    return str(obj)


def transcript_line(msg: Any) -> str:
    return json.dumps(_jsonable(msg), default=_jsonable)
