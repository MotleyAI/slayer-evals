"""Informational trace flags: Python used, raw SQL, SLayer SQL, written joins, dataset edits, query errors, several
queries."""

import json
import re
from typing import Any

from slayer_evals.core import PROFILE_SPECS, Profile, ToolCall, TraceFlags

PYTHON_TOOL = "python"
SQL_TOOL = "sql"
# Calls that neither query the data nor go to SLayer.
NON_QUERY_TOOLS = (PYTHON_TOOL, "submit_answer")
# Motley's semantic-layer tools; its product tools (documents, feedback, …) are not data tools.
MOTLEY_DATA_TOOLS = (
    "query",
    "inspect",
    "search",
    "create_model",
    "edit_model",
    "delete",
    "save_memory",
    "switch_branch",
)
QUERY_TOOLS = ("query", SQL_TOOL)
# SLayer 2.x dataset edits, then their pre-2.0 names.
MODEL_TOOLS = ("create_dataset", "edit_dataset", "create_model", "edit_model")
_SQL_LIST_KEYS = ("add_filters", "filters")
# Each spelling of a dataset's fields, a field's SQL and an aggregation's SQL: 2.x first, then pre-2.0.
_FIELD_KEYS = ("fields", "columns")
_FIELD_SQL_KEYS = ("expression", "filter", "sql")
_AGGREGATION_SQL_KEYS = ("expression", "formula")
# A dataset `source` that is a statement rather than a table name.
_SQL_SOURCE_RE = re.compile(r"[\s(]")
_JOIN_RE = re.compile(r"\bjoin\b", re.IGNORECASE)


def _decode(value: Any) -> Any:
    """JSON text an agent passed instead of an object, decoded; anything else unchanged."""
    if isinstance(value, str) and value.strip().startswith(("{", "[")):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _items(value: Any) -> list[Any]:
    value = _decode(value)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _any_text(part: Any, keys: tuple[str, ...]) -> bool:
    return isinstance(part, dict) and any(_text(part.get(k)) for k in keys)


def _model_has_sql(model: dict[str, Any]) -> bool:
    """A dataset-shaped dict (tool args, an inline population or `source_model`, an extension) carrying SQL."""
    source = model.get("source")
    if _text(model.get("sql")) or (isinstance(source, str) and _SQL_SOURCE_RE.search(source.strip())):
        return True
    if any(_any_text(f, _FIELD_SQL_KEYS) for key in _FIELD_KEYS for f in _items(model.get(key))):
        return True
    if any(_any_text(a, _AGGREGATION_SQL_KEYS) for a in _items(model.get("aggregations"))):
        return True
    return any(_text(f) for key in _SQL_LIST_KEYS for f in _items(model.get(key)))


def _stage_has_sql(stage: dict[str, Any]) -> bool:
    inline = [_decode(stage.get(k)) for k in ("population", "source_model")]
    extensions = [e for e in _items(stage.get("extensions")) if isinstance(e, dict)]
    return any(isinstance(d, dict) and _model_has_sql(d) for d in [*inline, *extensions])


def _query_has_sql(query: Any) -> bool:
    return any(_stage_has_sql(stage) for stage in _items(query) if isinstance(stage, dict))


def _has_sql(call: ToolCall) -> bool:
    if call.tool == SQL_TOOL:
        return True
    if call.tool in MODEL_TOOLS:
        return (
            _model_has_sql(call.args)
            or _query_has_sql(call.args.get("query"))
            or _query_has_sql(call.args.get("source_queries"))
        )
    return call.tool == "query" and _query_has_sql(call.args.get("query"))


def _is_slayer_sql(call: ToolCall) -> bool:
    """A SLayer `query` given a top-level SLayer SQL statement."""
    return call.tool == "query" and _text(call.args.get("sql"))


def _stage_joins(stage: dict[str, Any]) -> bool:
    population = _decode(stage.get("population"))
    return isinstance(population, dict) and bool(_items(population.get("joins")))


def _writes_join(call: ToolCall) -> bool:
    """A `query` whose statement holds the word JOIN, or whose query object joins in some stage's population."""
    if call.tool != "query":
        return False
    sql = call.args.get("sql")
    if isinstance(sql, str) and _JOIN_RE.search(sql):
        return True
    return any(_stage_joins(stage) for stage in _items(call.args.get("query")) if isinstance(stage, dict))


def is_data_tool(tool: str, profile: Profile) -> bool:
    """Whether an error from `tool` counts as a query error in `profile`."""
    surface = PROFILE_SPECS[profile].surface
    if surface == "motley":
        return tool in MOTLEY_DATA_TOOLS
    if surface == "sql":
        return tool == SQL_TOOL
    return tool not in NON_QUERY_TOOLS


def trace_flags(calls: list[ToolCall], profile: Profile = "slayer") -> TraceFlags:
    data = [c for c in calls if c.tool not in NON_QUERY_TOOLS]
    return TraceFlags(
        used_python=any(c.tool == PYTHON_TOOL for c in calls),
        raw_sql=any(_has_sql(c) for c in data),
        slayer_sql=any(_is_slayer_sql(c) for c in data),
        written_join=any(_writes_join(c) for c in data),
        edited_models=any(c.tool in MODEL_TOOLS for c in data),
        query_errors=any(c.is_error and is_data_tool(c.tool, profile) for c in calls),
        several_queries=sum(c.tool in QUERY_TOOLS for c in data) > 1,
    )
