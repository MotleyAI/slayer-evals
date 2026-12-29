"""Trace flags: informational facts read off the trace, independent of passing."""

import json
from typing import Any

import pytest

from slayer_evals.core import AuditEvent, PythonAudit, Table, ToolCall, TraceFlags
from slayer_evals.grading import grade, trace_flags
from tests.helpers import error_call, make_task, plain_call, query_call, sql_call, submission_of, trace_of

TRUTH = Table(columns=["v"], rows=[[42.0]])
PLAIN = {"source_model": "orders", "measures": [{"formula": "sum(amount)", "name": "v"}]}


def answer() -> ToolCall:
    return query_call(PLAIN, ["orders.v"], [[42.0]])


def python_call() -> ToolCall:
    audit = PythonAudit(sandbox_dir="/s", events=[AuditEvent(event="open", path="/etc/hosts")])
    return ToolCall(tool="python", args={"code": "print(1)"}, result_text="1", audit=audit)


def inline(column: dict[str, Any]) -> ToolCall:
    q = {
        "source_model": {"source_name": "orders", "columns": [column]},
        "measures": [{"formula": "sum(x)", "name": "v"}],
    }
    return query_call(q, ["orders.v"], [[42.0]])


def test_clean_trace_has_no_flags():
    assert trace_flags([answer()]) == TraceFlags()


def test_used_python():
    assert trace_flags([answer(), python_call()]).used_python


@pytest.mark.parametrize(
    "call",
    [
        plain_call("create_model", {"name": "agg", "sql": "select customer_id, sum(amount) from orders group by 1"}),
        plain_call(
            "create_model", {"name": "o2", "sql_table": "orders", "columns": [{"name": "n", "sql": "amount * 2"}]}
        ),
        plain_call("edit_model", {"model_name": "orders", "columns": [{"name": "a", "filter": "status = 'ok'"}]}),
        plain_call("edit_model", {"model_name": "orders", "aggregations": [{"name": "s", "formula": "SUM({value})"}]}),
        plain_call("edit_model", {"model_name": "orders", "add_filters": ["amount > 0"]}),
        plain_call(
            "edit_model",
            {"model_name": "m", "source_queries": [{"source_model": {"source_name": "orders", "sql": "x"}}]},
        ),
        inline({"name": "x", "sql": "amount * 1.1", "type": "number"}),
        plain_call(
            "create_model",
            {
                "name": "qb",
                "query": {"source_model": {"source_name": "orders", "columns": [{"name": "x", "sql": "1"}]}},
            },
        ),
    ],
)
def test_raw_sql(call: ToolCall):
    assert trace_flags([call]).raw_sql


def test_query_backed_model_is_not_raw_sql():
    create = plain_call("create_model", {"name": "per_cust", "query": PLAIN})
    flags = trace_flags([create])
    assert not flags.raw_sql
    assert flags.edited_models


def test_query_errors_and_several_queries():
    flags = trace_flags([error_call("query", {"query": PLAIN}, "Error executing tool query: X: y"), answer()])
    assert flags.query_errors
    assert flags.several_queries
    assert not trace_flags([answer()]).several_queries


def sql_answer() -> ToolCall:
    return sql_call("select sum(amount) as v from orders", ["v"], [[42.0]])


def test_flags_from_a_raw_sql_trace():
    failed = error_call("sql", {"sql": "select nope from orders"}, 'Binder Error: Referenced column "nope" not found')
    flags = trace_flags([failed, sql_answer()])
    assert flags.raw_sql
    assert flags.query_errors
    assert flags.several_queries
    assert not flags.edited_models
    assert not flags.used_python


def test_one_sql_call_is_raw_sql_but_not_several():
    flags = trace_flags([sql_answer()])
    assert flags.raw_sql
    assert not flags.several_queries
    assert not flags.query_errors


def test_query_and_sql_count_together():
    assert trace_flags([answer(), sql_answer()]).several_queries


def test_python_and_submit_errors_are_not_query_errors():
    py = error_call("python", {"code": "1/0"}, "ZeroDivisionError")
    submit = error_call("submit_answer", {"columns": ["a"], "rows": [[1, 2]]}, "Answer rejected")
    flags = trace_flags([py, submit, sql_answer()])
    assert not flags.query_errors


def test_flags_do_not_affect_passing():
    create = plain_call("create_model", {"name": "agg", "sql": "select 1"})
    trace = trace_of(
        create, error_call("query", {"query": PLAIN}, "Error executing tool query: X: y"), answer(), python_call()
    )
    v = grade(make_task(id="t", compare={"values": ["v"]}), TRUTH, submission_of(TRUTH), trace)
    assert v.passed
    assert v.flags == TraceFlags(
        used_python=True, raw_sql=True, edited_models=True, query_errors=True, several_queries=True
    )


# SLayer 2.x spellings.

QUERY_2X = {"population": "orders", "metrics": [{"metric": "sum(orders.amount)", "alias": "v"}]}


def answer_2x() -> ToolCall:
    return query_call(QUERY_2X, ["v"], [[42.0]])


def test_flags_from_a_2x_trace():
    failed = error_call("query", {"query": QUERY_2X}, "Error executing tool query: UnknownReferenceError: x")
    create = plain_call(
        "create_dataset", {"name": "agg", "source": "SELECT customer_id, sum(amount) FROM orders GROUP BY 1"}
    )
    trace = trace_of(failed, create, answer_2x(), python_call())
    v = grade(make_task(id="t", compare={"values": ["v"]}), TRUTH, submission_of(TRUTH), trace)
    assert v.flags == TraceFlags(
        used_python=True, raw_sql=True, edited_models=True, query_errors=True, several_queries=True
    )
    assert v.passed


def test_table_source_is_not_raw_sql():
    flags = trace_flags([plain_call("create_dataset", {"name": "o2", "source": "orders"})])
    assert flags.edited_models
    assert not flags.raw_sql


@pytest.mark.parametrize(
    "call",
    [
        plain_call(
            "create_dataset", {"name": "agg", "source": "select customer_id, sum(amount) from orders group by 1"}
        ),
        plain_call(
            "create_dataset", {"name": "o2", "source": "orders", "fields": [{"name": "n", "expression": "amount * 2"}]}
        ),
        plain_call("edit_dataset", {"dataset_name": "orders", "fields": [{"name": "a", "filter": "status = 'ok'"}]}),
        plain_call(
            "edit_dataset", {"dataset_name": "orders", "aggregations": [{"name": "s", "expression": "SUM({value})"}]}
        ),
        plain_call("edit_dataset", {"dataset_name": "orders", "add_filters": ["amount > 0"]}),
        query_call(
            {
                "population": {
                    "name": "o",
                    "source": "orders",
                    "fields": [{"name": "x", "expression": "amount * 1.1"}],
                },
                "metrics": [{"metric": "sum(o.x)", "alias": "v"}],
            },
            ["v"],
            [[42.0]],
        ),
        query_call(
            {
                "population": {"name": "o", "source": "select * from orders where amount > 0"},
                "metrics": [{"metric": "count(o.*)", "alias": "v"}],
            },
            ["v"],
            [[42.0]],
        ),
        query_call(
            {
                "population": "orders",
                "extensions": [{"dataset": "orders", "fields": [{"name": "x", "expression": "amount * 2"}]}],
                "metrics": [{"metric": "sum(orders.x)", "alias": "v"}],
            },
            ["v"],
            [[42.0]],
        ),
        query_call(
            [
                {
                    "name": "s1",
                    "population": {"name": "o", "source": "orders", "fields": [{"name": "x", "expression": "1"}]},
                    "metrics": [{"metric": "sum(o.x)", "alias": "v"}],
                },
                {"population": "s1", "metrics": [{"metric": "sum(s1.v)", "alias": "v"}]},
            ],
            ["v"],
            [[42.0]],
        ),
        plain_call(
            "create_dataset",
            {
                "name": "qb",
                "query": {
                    "population": {"name": "o", "source": "orders", "fields": [{"name": "x", "expression": "1"}]}
                },
            },
        ),
    ],
    ids=[
        "select-source",
        "field-expression",
        "field-filter",
        "aggregation-expression",
        "add-filters",
        "inline-population-field",
        "inline-population-select",
        "extension-field",
        "stage-inline-population",
        "query-backed-inline-population",
    ],
)
def test_raw_sql_2x(call: ToolCall):
    assert trace_flags([call]).raw_sql


@pytest.mark.parametrize(
    "call",
    [
        inline({"name": "x", "sql": "amount * 1.1", "type": "number"}),
        plain_call("edit_model", {"model_name": "orders", "aggregations": [{"name": "s", "formula": "SUM({value})"}]}),
        plain_call("edit_model", {"model_name": "orders", "filters": ["amount > 0"]}),
        plain_call("create_model", {"name": "agg", "sql": "select 1"}),
    ],
    ids=["inline-source-model-column-sql", "aggregation-formula", "model-filters", "model-sql"],
)
def test_pre_2x_spellings_still_raw_sql(call: ToolCall):
    assert trace_flags([call]).raw_sql


def test_query_backed_dataset_is_not_raw_sql():
    flags = trace_flags([plain_call("create_dataset", {"name": "per_cust", "query": QUERY_2X})])
    assert not flags.raw_sql
    assert flags.edited_models


@pytest.mark.parametrize("tool", ["create_dataset", "edit_dataset", "create_model", "edit_model"])
def test_dataset_edits(tool: str):
    assert trace_flags([plain_call(tool, {"name": "x"})]).edited_models


def slayer_sql_call(sql: str = "SELECT status, count(*) AS n FROM orders GROUP BY status") -> ToolCall:
    """A successful SLayer `query` call given a SLayer SQL statement instead of a query object."""
    call = query_call(None, ["status", "n"], [["ok", 1]])
    return call.model_copy(update={"args": {"sql": sql, "format": "json"}})


def test_slayer_sql_is_not_raw_sql():
    flags = trace_flags([slayer_sql_call(), slayer_sql_call()], profile="slayer-sql")
    assert flags.slayer_sql
    assert not flags.raw_sql
    assert flags.several_queries


@pytest.mark.parametrize("sql", ["", "   ", None])
def test_empty_sql_argument_is_not_slayer_sql(sql: str | None):
    assert not trace_flags([query_call(QUERY_2X, ["v"], [[42.0]], sql=sql)]).slayer_sql


def test_raw_sql_trace_has_no_slayer_sql():
    failed = error_call("sql", {"sql": "select nope from orders"}, 'Binder Error: Referenced column "nope" not found')
    flags = trace_flags([failed, sql_answer()], profile="sql+python")
    assert (flags.raw_sql, flags.query_errors, flags.several_queries) == (True, True, True)
    assert (flags.edited_models, flags.slayer_sql) == (False, False)


def test_verdict_without_slayer_sql_reads_false():
    assert TraceFlags.model_validate({"raw_sql": True}).slayer_sql is False


# A join the agent wrote itself.

JOIN_SQL = "select c.name from customers c join returns r on r.customer_id = c.id"
JOINED = {
    "dataset": "customers",
    "alias": "c",
    "joins": [{"type": "inner", "dataset": "returns", "alias": "r", "on": "r.customer_id = c.id"}],
}
COUNT = [{"metric": "count(c.*)", "alias": "n"}]


def joined_query(population: Any = JOINED) -> dict[str, Any]:
    return {"population": population, "metrics": COUNT}


@pytest.mark.parametrize(
    "sql",
    [JOIN_SQL, JOIN_SQL.upper(), "SELECT 1 FROM orders o\nLEFT JOIN\ncustomers c ON c.id = o.customer_id"],
    ids=["lower", "upper", "own-line"],
)
def test_written_join_in_a_statement(sql: str):
    flags = trace_flags([slayer_sql_call(sql)], profile="slayer-sql")
    assert flags.written_join
    assert flags.slayer_sql


@pytest.mark.parametrize(
    "sql",
    [
        "select customers.regions.name, joined_at from orders",
        "select count(*) as joins from orders",
        "select rejoin, joiner from orders",
    ],
)
def test_join_inside_a_name_is_not_a_written_join(sql: str):
    assert not trace_flags([slayer_sql_call(sql)], profile="slayer-sql").written_join


def test_path_query_is_not_a_written_join():
    paths = {"population": "orders", "dimensions": ["customers.regions.name"], "metrics": COUNT}
    assert not trace_flags([query_call(paths, ["n"], [[1]])]).written_join
    assert not trace_flags([query_call(QUERY_2X, ["v"], [[42.0]])]).written_join
    assert not trace_flags([query_call(joined_query({"dataset": "customers", "joins": []}), ["n"], [[1]])]).written_join


@pytest.mark.parametrize(
    "query",
    [
        joined_query(),
        json.dumps(joined_query()),
        joined_query(json.dumps(JOINED)),
        [joined_query()],
        [{"name": "base", "population": "orders", "metrics": COUNT}, joined_query()],
        json.dumps([{"name": "base", "population": "orders", "metrics": COUNT}, joined_query()]),
    ],
    ids=["object", "json-text", "population-json-text", "one-stage", "second-stage", "stages-json-text"],
)
def test_written_join_in_a_query_object(query: Any):
    flags = trace_flags([query_call(query, ["n"], [[1]])])
    assert flags.written_join
    assert not flags.slayer_sql


def test_written_join_in_a_motley_query():
    assert trace_flags([query_call(joined_query(), ["n"], [[1]])], profile="motley").written_join


def test_written_join_only_from_query_calls():
    edit = plain_call("create_dataset", {"name": "j", "source": JOIN_SQL})
    raw = sql_call(JOIN_SQL, ["name"], [["Ada"]])
    assert not trace_flags([edit]).written_join
    assert not trace_flags([raw], profile="sql+python").written_join


def test_written_join_does_not_affect_passing():
    call = query_call(joined_query(), ["orders.v"], [[42.0]])
    v = grade(make_task(compare={"values": ["v"]}), TRUTH, submission_of(TRUTH), trace_of(call))
    assert v.passed
    assert v.flags.written_join
    assert not v.flags.raw_sql


def test_verdict_without_written_join_reads_false():
    assert TraceFlags.model_validate({"raw_sql": True}).written_join is False
