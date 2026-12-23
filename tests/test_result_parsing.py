"""Parsing captured `slayer mcp` query responses (markdown, JSON array, JSON object)."""

import importlib.metadata
import json

import pytest

from slayer_evals.core import Compare, ParsedResult, error_kind
from slayer_evals.grading import match_tables
from tests.helpers import MCP_FIXTURES, mcp_fixture

PAIRS = [
    ("query_markdown", "query_json"),
    ("query_markdown_warning", "query_json_warning"),
    ("query_markdown_truncated", "query_json_truncated"),
    ("query_markdown_dates", "query_json_dates"),
]
# Markdown abbreviates large running totals ("10.1K"), so those columns are compared in JSON only.
MARKDOWN_ROUNDED = {"query_markdown_dates": ["running"]}


def parse(name: str) -> ParsedResult:
    parsed = ParsedResult.from_text(mcp_fixture(name)["text"])
    assert parsed is not None, name
    return parsed


@pytest.mark.parametrize("md, js", PAIRS)
def test_markdown_and_json_parse_alike(md: str, js: str):
    a, b = parse(md), parse(js)
    assert a.columns == b.columns
    assert len(a.rows) == len(b.rows)
    keys = [c for c in b.columns if c not in MARKDOWN_ROUNDED.get(md, [])]
    ok = match_tables(truth=b, result=a, compare=Compare(keys=keys))
    assert ok.ok, ok.reason
    assert sorted(w.kind for w in a.warnings) == sorted(w.kind for w in b.warnings)


def test_bare_json_array_parses():
    p = parse("query_json")
    assert p.columns == ["orders_flat.region", "orders_flat.city", "rev", "region_total"]
    assert p.warnings == []
    assert any(r[0] is None for r in p.rows)


def test_markdown_values_are_typed():
    p = parse("query_markdown")
    flat = [v for r in p.rows for v in r]
    assert 677.83 in flat
    assert any(isinstance(v, float) for v in flat)
    assert None in flat


def test_markdown_footer_is_not_rows():
    p = parse("query_markdown_nulls")
    assert p.columns == ["regions.name", "n"]
    assert len(p.rows) == 5
    assert [None, 1] in p.rows


def test_markdown_warning_kind_inferred():
    assert [w.kind for w in parse("query_markdown_warning").warnings] == ["associated"]


def test_truncation_reported():
    for name in ("query_markdown_truncated", "query_json_truncated"):
        p = parse(name)
        assert len(p.rows) == 20
        assert "truncated" in [w.kind for w in p.warnings]


def test_json_object_without_warnings():
    p = ParsedResult.from_text(json.dumps({"data": [{"a": 1, "b": "x"}]}))
    assert p is not None
    assert p.columns == ["a", "b"]
    assert p.rows == [[1, "x"]]


def test_empty_json_result():
    p = ParsedResult.from_text(json.dumps({"data": [], "warnings": []}))
    assert p is not None
    assert p.rows == []


@pytest.mark.parametrize(
    "name", ["create_dataset_from_query", "create_dataset_sql", "list_datasources", "datasets_summary"]
)
def test_non_query_text_is_not_a_result(name: str):
    assert ParsedResult.from_text(mcp_fixture(name)["text"]) is None


@pytest.mark.parametrize(
    "name, kind",
    [
        ("query_error_granularity", "TimeDimensionFieldError"),
        ("query_error_reaggregation", "ReaggregationError"),
        ("query_error_unknown_column", "UnknownReferenceError"),
    ],
)
def test_error_kind(name: str, kind: str):
    fx = mcp_fixture(name)
    assert fx["is_error"]
    assert error_kind(fx["text"]) == kind


def test_deprecated_spelling_warns():
    assert {w.kind for w in parse("query_json_deprecated").warnings} == {"deprecated_input"}


def test_slayer_sql_result_parses():
    p = parse("query_slayer_sql")
    assert p.columns == ["status", "n"]
    assert len(p.rows) == 2


@pytest.mark.parametrize("path", sorted(p for p in MCP_FIXTURES.glob("*.json") if p.name != "tool_names.json"))
def test_fixtures_captured_from_the_pinned_slayer(path):
    assert json.loads(path.read_text())["slayer_version"] == importlib.metadata.version("motley-slayer")


def test_error_kind_none_for_plain_text():
    assert error_kind("Model 'x' created.") is None


@pytest.mark.parametrize("name", ["query_markdown", "query_json", "query_json_warning"])
def test_sql_preamble_skipped(name: str):
    plain = parse(name)
    sql = "WITH _base AS (\n  SELECT 1\n\n  FROM orders\n)\nSELECT * FROM _base"
    with_sql = ParsedResult.from_text(f"SQL:\n{sql}\n\n{mcp_fixture(name)['text']}")
    assert with_sql == plain


def test_columns_rows_object_parses():
    text = json.dumps({"columns": ["region", "revenue"], "rows": [["North", 1.5], [None, 2]], "truncated": False})
    p = ParsedResult.from_text(text)
    assert p is not None
    assert p.columns == ["region", "revenue"]
    assert p.rows == [["North", 1.5], [None, 2]]
    assert p.warnings == []


def test_truncated_columns_rows_object_warns():
    p = ParsedResult.from_text(json.dumps({"columns": ["a"], "rows": [[1]], "truncated": True}))
    assert p is not None
    assert [w.kind for w in p.warnings] == ["truncated"]


def test_all_four_shapes_parse_alike():
    columns, rows = ["region", "revenue"], [["North", 1.5], ["South", 2.0], [None, 3.0]]
    records = [dict(zip(columns, r, strict=True)) for r in rows]
    markdown = "| region | revenue |\n| --- | --- |\n| North | 1.5 |\n| South | 2.0 |\n|  | 3.0 |"
    shapes = [
        markdown,
        json.dumps(records),
        json.dumps({"data": records, "warnings": []}),
        json.dumps({"columns": columns, "rows": rows, "truncated": False}),
    ]
    for text in shapes:
        p = ParsedResult.from_text(text)
        assert p is not None, text
        assert p.columns == columns, text
        assert p.rows == rows, text


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({"columns": ["a"], "truncated": False}),
        json.dumps({"columns": "a", "rows": [[1]]}),
        json.dumps({"columns": ["a"], "rows": [1, 2]}),
        json.dumps({"result": "x"}),
    ],
)
def test_malformed_columns_rows_object_is_not_a_result(text: str):
    assert ParsedResult.from_text(text) is None


def test_sql_only_is_not_a_result():
    assert ParsedResult.from_text("SQL:\nSELECT 1\n\nQuery Plan:\nscan orders") is None
