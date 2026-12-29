"""Shared builders for tests: traces, tasks, captured MCP responses and in-process SDK servers."""

import json
from pathlib import Path
from typing import Any

import yaml
from mcp import Client

from slayer_evals.core import (
    COVERED_ROWS,
    ParsedResult,
    Profile,
    ResultWarning,
    Submission,
    Table,
    Task,
    ToolCall,
    Trace,
)

REPO = Path(__file__).resolve().parent.parent
MCP_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mcp"
Q1_SLAYER_QUERY = {
    "population": "orders_flat",
    "dimensions": ["orders_flat.region", "orders_flat.city"],
    "metrics": [{"metric": "sum(orders_flat.amount, partition_by=orders_flat.region)", "alias": "region_total"}],
}


MOTLEY_ROW_LIMIT = 10000


def motley_payload(
    columns: list[str],
    rows: list[list[Any]],
    truncated: bool = False,
    sql: str | None = None,
    reminder: str | None = None,
    history_url: str | None = None,
) -> dict[str, Any]:
    """A Motley `query` payload as storyline's `query_tools._response_to_payload` builds it."""
    payload: dict[str, Any] = {
        "columns": [
            {"name": c, "role": "dimension", "type": "string", "title": c, "granularity": None, "aggregation": None}
            for c in columns
        ],
        "rows": [dict(zip(columns, r, strict=True)) for r in rows],
        "row_count": len(rows),
        "truncated": truncated,
    }
    if truncated:
        payload["hint"] = _motley_row_note(payload)
    if history_url:
        payload["history_url"] = history_url
    if sql:
        payload["sql"] = sql
    if reminder:
        payload["reminder"] = reminder
    return payload


def _motley_row_note(payload: dict[str, Any]) -> str:
    if payload["truncated"]:
        return (
            f"truncated to {payload['row_count']} rows — more rows exist; pass a "
            f"higher 'limit' tool argument (up to {MOTLEY_ROW_LIMIT}) to get them. "
            "MCP clients often truncate or spill responses beyond ~1,000 rows, "
            "so prefer aggregating server-side."
        )
    return f"{payload['row_count']} rows"


def motley_json(columns: list[str], rows: list[list[Any]], **kw: Any) -> str:
    """Motley's default `query` result text: the payload dumped with `indent=2`."""
    return json.dumps(motley_payload(columns, rows, **kw), indent=2)


def motley_markdown(columns: list[str], rows: list[list[Any]], **kw: Any) -> str:
    """Motley's `format="markdown"` result, as storyline's `query_tools._render_markdown` renders it."""
    payload = motley_payload(columns, rows, **kw)
    names = [c["name"] for c in payload["columns"]]
    lines = ["| " + " | ".join(names) + " |", "| " + " | ".join(["---"] * len(names)) + " |"]
    for row in payload["rows"]:
        lines.append("| " + " | ".join("" if row.get(n) is None else str(row.get(n)) for n in names) + " |")
    if payload.get("sql"):
        lines.append(f"\n```sql\n{payload['sql']}\n```")
    note = _motley_row_note(payload)
    if payload.get("history_url"):
        note += f"; history: {payload['history_url']}"
    lines.append(f"\n_({note})_")
    if payload.get("reminder"):
        lines.append(f"\n{payload['reminder']}")
    return "\n".join(lines)


def mcp_fixture(name: str) -> dict[str, Any]:
    """A response captured from a real `slayer mcp` (tool, args, is_error, text)."""
    return json.loads((MCP_FIXTURES / f"{name}.json").read_text())


LOOKUP = {"kind": "field", "reference": "accounts.balance"}


def make_task(**overrides: Any) -> Task:
    """A question, or a lookup when `covers` holds C26."""
    if "C26" in overrides.get("covers", []):
        return make_lookup(**overrides)
    doc: dict[str, Any] = {
        "id": "q1-region-total",
        "covers": ["Q1"],
        "prompt": "Revenue per region and city, with each region's total revenue alongside.",
        "truth_sql": "select 1",
        "slayer_query": {"query": Q1_SLAYER_QUERY},
        "compare": {"keys": ["region", "city"], "values": ["region_total"]},
    }
    needs_naive = any(c not in COVERED_ROWS or c == "C25" for c in overrides.get("covers", []))
    if needs_naive and "naive_sql" not in overrides:
        doc["naive_sql"] = "select 1"
    doc.update(overrides)
    return Task.model_validate(doc)


def make_lookup(**overrides: Any) -> Task:
    doc: dict[str, Any] = {
        "id": "e-balance-field",
        "covers": ["C26"],
        "prompt": "Which field holds what an account held at the end of a month?",
        "lookup": dict(LOOKUP),
    }
    doc.update(overrides)
    return Task.model_validate(doc)


def make_jaffle_task(**overrides: Any) -> Task:
    doc: dict[str, Any] = {
        "id": "j-q02-orders-2025",
        "dataset": "jaffle",
        "prompt": "How many orders did we take in 2025?",
        "truth_sql": "select count(*) as orders from orders",
        "slayer_query": {
            "query": {"population": "orders", "metrics": [{"metric": "count(orders.*)", "alias": "orders"}]}
        },
        "compare": {"values": ["orders"]},
    }
    doc.update(overrides)
    return Task.model_validate(doc)


def write_task(directory: Path, doc: dict[str, Any], name: str | None = None) -> Path:
    path = directory / f"{name or doc.get('id', 'task')}.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    return path


def query_call(
    query: Any,
    columns: list[str],
    rows: list[list[Any]],
    warnings: list[str] | None = None,
    **extra_args: Any,
) -> ToolCall:
    """A successful `query` call whose parsed result is (columns, rows)."""
    data = [dict(zip(columns, r)) for r in rows]
    kinds = warnings or []
    text = json.dumps({"data": data, "warnings": [{"kind": k} for k in kinds]})
    return ToolCall(
        tool="query",
        args={"query": query, **extra_args},
        result_text=text,
        parsed=ParsedResult(columns=columns, rows=rows, warnings=[ResultWarning(kind=k, message=k) for k in kinds]),
    )


def sql_call(sql: str, columns: list[str], rows: list[list[Any]], truncated: bool = False) -> ToolCall:
    """A successful `sql` call whose parsed result is (columns, rows)."""
    text = json.dumps({"columns": columns, "rows": rows, "truncated": truncated})
    return ToolCall(tool="sql", args={"sql": sql}, result_text=text, parsed=ParsedResult(columns=columns, rows=rows))


def error_call(tool: str, args: dict[str, Any], text: str) -> ToolCall:
    return ToolCall(tool=tool, args=args, result_text=text, is_error=True)


def plain_call(tool: str, args: dict[str, Any], text: str = "ok") -> ToolCall:
    return ToolCall(tool=tool, args=args, result_text=text)


def trace_of(*calls: ToolCall, profile: Profile = "slayer") -> Trace:
    return Trace(profile=profile, calls=list(calls))


def submission_of(table: Table, message: str = "") -> Submission:
    return Submission(columns=list(table.columns), rows=[list(r) for r in table.rows], message=message)


def servers_of(options: Any) -> dict[str, Any]:
    """`ClaudeAgentOptions.mcp_servers` as the dict the agent builds."""
    assert isinstance(options.mcp_servers, dict)
    return dict(options.mcp_servers)


async def list_sdk_tools(server_config: Any) -> list[str]:
    """Tool names an in-process SDK MCP server advertises."""
    async with Client(server_config["instance"]) as client:
        res = await client.list_tools()
    return sorted(t.name for t in res.tools)


async def call_sdk_tool(server_config: Any, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    """Call a tool of an in-process SDK MCP server; returns (is_error, text)."""
    async with Client(server_config["instance"]) as client:
        res = await client.call_tool(name, arguments)
    text = "\n".join(c.text for c in res.content if c.type == "text")
    return bool(res.is_error), text
