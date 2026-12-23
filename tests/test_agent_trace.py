"""Trace normalization from SDK messages."""

import json

from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage

from slayer_evals import core
from slayer_evals.agents.claude import normalize_messages
from slayer_evals.core import AuditEvent, PythonAudit, Trace
from tests.fake_sdk import result_message, text_turn, tool_result, tool_use, turn_usage
from tests.helpers import mcp_fixture


def test_tool_calls_normalized():
    ok = mcp_fixture("query_markdown")
    err = mcp_fixture("query_error_granularity")
    created = mcp_fixture("create_dataset_from_query")
    msgs = [
        tool_use("a", "mcp__slayer__query", ok["args"], message_id="m1"),
        tool_result("a", ok["text"]),
        tool_use("b", "mcp__slayer__query", err["args"], message_id="m2"),
        tool_result("b", err["text"], is_error=True),
        tool_use("c", "mcp__slayer__create_dataset", created["args"], message_id="m3"),
        tool_result("c", created["text"], as_list=False),
        result_message(),
    ]
    trace = normalize_messages(msgs, end_reason="submitted")
    assert [c.tool for c in trace.calls] == ["query", "query", "create_dataset"]
    q, e, c = trace.calls
    assert q.args == ok["args"]
    assert q.result_text == ok["text"]
    assert not q.is_error
    assert q.parsed is not None
    assert "region_total" in q.parsed.columns
    assert e.is_error
    assert e.result_text == err["text"]
    assert c.parsed is None
    assert c.result_text == created["text"]


def test_parallel_tool_calls_matched_by_id():
    a, b = mcp_fixture("query_json"), mcp_fixture("query_json_dates")
    msgs = [
        AssistantMessage(
            content=[
                ToolUseBlock(id="x", name="mcp__slayer__query", input=a["args"]),
                ToolUseBlock(id="y", name="mcp__slayer__query", input=b["args"]),
            ],
            model="m",
        ),
        UserMessage(
            content=[
                ToolResultBlock(tool_use_id="y", content=[{"type": "text", "text": b["text"]}]),
                ToolResultBlock(tool_use_id="x", content=[{"type": "text", "text": a["text"]}]),
            ]
        ),
    ]
    trace = normalize_messages(msgs, end_reason="error")
    assert [c.args for c in trace.calls] == [a["args"], b["args"]]
    assert [c.result_text for c in trace.calls] == [a["text"], b["text"]]


def test_call_without_result_kept():
    trace = normalize_messages([tool_use("a", "mcp__slayer__query", {"query": "monthly_rev"})], end_reason="timeout")
    assert len(trace.calls) == 1
    assert trace.calls[0].result_text == ""
    assert trace.end_reason == "timeout"


def test_usage_from_result_message():
    msgs = [text_turn("x", message_id="m1", usage=turn_usage()), result_message(turns=7, cost=0.5)]
    trace = normalize_messages(msgs, end_reason="submitted")
    assert trace.usage.input_tokens == 1000
    assert trace.usage.output_tokens == 200
    assert trace.usage.cache_read_tokens == 5000
    assert trace.usage.cache_write_tokens == 300
    assert not trace.usage.partial
    assert trace.turns == 7
    assert trace.cost_usd == 0.5


def test_usage_fallback_deduplicated():
    u1, u2 = turn_usage(inp=10, out=1, read=2, write=3), turn_usage(inp=20, out=2, read=4, write=6)
    msgs = [
        text_turn("a", message_id="m1", usage=u1),
        text_turn("b", message_id="m1", usage=u1),
        text_turn("c", message_id="m2", usage=u2),
    ]
    trace = normalize_messages(msgs, end_reason="error", error="boom")
    u = trace.usage
    assert u.partial
    assert (u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens) == (30, 3, 6, 9)
    assert trace.error == "boom"
    assert trace.cost_usd is None


def test_python_audits_attached_in_order():
    audits = [
        PythonAudit(sandbox_dir="/s", allowed_prefixes=[], events=[AuditEvent(event="open", path="/s/a")]),
        PythonAudit(sandbox_dir="/s", allowed_prefixes=[], events=[AuditEvent(event="open", path="/etc/b")]),
    ]
    msgs = [
        tool_use("a", "mcp__bench__python", {"code": "1"}),
        tool_result("a", "1"),
        tool_use("q", "mcp__slayer__list_datasources", {}),
        tool_result("q", "- bench (duckdb)"),
        tool_use("b", "mcp__bench__python", {"code": "2"}),
        tool_result("b", "2"),
    ]
    trace = normalize_messages(msgs, end_reason="submitted", python_audits=audits)
    py = [c for c in trace.calls if c.tool == "python"]
    assert [c.audit for c in py] == audits
    assert next(c for c in trace.calls if c.tool == "list_datasources").audit is None


def test_trace_serializes():
    msgs = [
        tool_use("a", "mcp__slayer__query", {"query": "x"}),
        tool_result("a", "Error executing tool query: X: y", True),
    ]
    trace = normalize_messages(msgs, end_reason="error")
    assert Trace.model_validate_json(trace.model_dump_json()) == trace


def test_cli_result_envelope_unwrapped():
    fx = mcp_fixture("query_json")
    wrapped = json.dumps({"result": fx["text"]})
    msgs = [tool_use("a", "mcp__slayer__query", fx["args"]), tool_result("a", wrapped)]
    (call,) = normalize_messages(msgs, end_reason="submitted").calls
    assert call.result_text == fx["text"]
    assert call.parsed is not None


def test_other_json_results_kept():
    text = json.dumps({"result": "x", "other": 1})
    msgs = [tool_use("a", "mcp__slayer__inspect", {}), tool_result("a", text)]
    assert normalize_messages(msgs, end_reason="submitted").calls[0].result_text == text


def test_sql_results_parsed():
    payload = {"columns": ["region", "revenue"], "rows": [["North", 1.5]], "truncated": False}
    msgs = [
        tool_use("a", "mcp__bench__sql", {"sql": "select region, sum(amount) as revenue from orders_flat group by 1"}),
        tool_result("a", json.dumps(payload)),
        tool_use("b", "mcp__bench__sql", {"sql": "select nope from orders"}),
        tool_result("b", 'Binder Error: Referenced column "nope" not found', is_error=True),
    ]
    ok, failed = normalize_messages(msgs, end_reason="submitted").calls
    assert ok.tool == "sql"
    assert ok.parsed is not None
    assert ok.parsed.columns == ["region", "revenue"]
    assert ok.parsed.rows == [["North", 1.5]]
    assert failed.is_error
    assert failed.parsed is None


def test_python_output_not_parsed():
    payload = {"columns": ["a"], "rows": [[1]], "truncated": False}
    msgs = [tool_use("a", "mcp__bench__python", {"code": "print(...)"}), tool_result("a", json.dumps(payload))]
    assert normalize_messages(msgs, end_reason="submitted").calls[0].parsed is None


def test_profile_recorded():
    trace = normalize_messages([], end_reason="error", profile="sql+python")
    assert trace.profile == "sql+python"


def prompt_usage(prompt: int) -> dict[str, int]:
    """A turn's usage whose prompt (input + cache read + cache write) is `prompt` tokens."""
    return turn_usage(inp=prompt // 10, out=7, read=prompt - prompt // 10 - 5, write=5)


def use(tid: str, mid: str, prompt: int, name: str = "mcp__slayer__query") -> AssistantMessage:
    return tool_use(tid, name, {"query": tid}, message_id=mid, usage=prompt_usage(prompt))


def test_turn_usage_deduplicated_by_message_id():
    msgs = [
        use("a", "m1", 800),
        tool_result("a", "x"),
        use("b", "m2", 1000),
        use("c", "m2", 1000),
        tool_result("b", "y"),
        tool_result("c", "z"),
        text_turn("done", message_id="m3", usage=prompt_usage(1400)),
        result_message(),
    ]
    trace = normalize_messages(msgs, end_reason="submitted")
    assert trace.turn_usage == [
        core.TurnUsage(input_tokens=80, cache_read_tokens=715, cache_write_tokens=5),
        core.TurnUsage(input_tokens=100, cache_read_tokens=895, cache_write_tokens=5),
        core.TurnUsage(input_tokens=140, cache_read_tokens=1255, cache_write_tokens=5),
    ]
    assert [c.turn for c in trace.calls] == [1, 2, 2]
    assert trace.usage.output_tokens == 200


def test_calls_carry_their_turn():
    msgs = [use("a", "m1", 500), tool_result("a", "x"), use("b", "m2", 600), use("c", "m2", 600)]
    trace = normalize_messages(msgs, end_reason="timeout")
    assert len(trace.turn_usage) == 2
    assert [c.turn for c in trace.calls] == [1, 2, 2]


def test_result_tokens_split_by_result_length():
    msgs = [
        use("a", "m1", 800),
        tool_result("a", "x" * 50),
        use("b", "m2", 1000),
        use("c", "m2", 1000),
        tool_result("b", "y" * 300),
        tool_result("c", "z" * 100),
        text_turn("done", message_id="m3", usage=prompt_usage(1400)),
    ]
    a, b, c = normalize_messages(msgs, end_reason="submitted").calls
    assert (a.result_tokens, b.result_tokens, c.result_tokens) == (200, 300, 100)


def test_result_tokens_split_equally_between_empty_results():
    msgs = [
        use("b", "m1", 1000),
        use("c", "m1", 1000),
        tool_result("b", ""),
        tool_result("c", ""),
        text_turn("done", message_id="m2", usage=prompt_usage(1400)),
    ]
    assert [c.result_tokens for c in normalize_messages(msgs, end_reason="submitted").calls] == [200, 200]


def test_no_result_tokens_when_the_prompt_does_not_grow():
    msgs = [
        use("a", "m1", 1000),
        tool_result("a", "x" * 10),
        use("b", "m2", 900),
        tool_result("b", "y" * 10),
        use("c", "m3", 900),
        tool_result("c", "z"),
    ]
    a, b, c = normalize_messages(msgs, end_reason="submitted").calls
    assert (a.result_tokens, b.result_tokens) == (None, None)
    assert c.result_tokens is None


def test_no_result_tokens_in_the_last_turn():
    msgs = [use("a", "m1", 1000), tool_result("a", "x"), use("b", "m2", 1300), tool_result("b", "y" * 99)]
    a, b = normalize_messages(msgs, end_reason="submitted").calls
    assert a.result_tokens == 300
    assert b.result_tokens is None


def test_elapsed_time_of_a_call():
    msgs = [use("a", "m1", 100), tool_result("a", "x"), use("b", "m2", 200)]
    trace = normalize_messages(msgs, end_reason="timeout", received_s=[1.0, 3.5, 4.0])
    assert [c.elapsed_s for c in trace.calls] == [3.5, None]


def test_no_elapsed_times_without_arrivals():
    msgs = [use("a", "m1", 100), tool_result("a", "x")]
    assert normalize_messages(msgs, end_reason="submitted").calls[0].elapsed_s is None
