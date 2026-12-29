"""Trial measures: counts, first correct call, tokens and struggle signals read off task, truth, trace and verdict."""

from typing import Any

import pytest

from slayer_evals import core, grading
from slayer_evals.core import Profile, Submission, Table, Task, ToolCall, Trace, Usage
from slayer_evals.grading import grade
from tests.helpers import (
    error_call,
    make_task,
    mcp_fixture,
    plain_call,
    query_call,
    sql_call,
    submission_of,
    trace_of,
)

TRUTH = Table(columns=["v"], rows=[[42.0]])
QUERY = {"population": "orders", "metrics": [{"metric": "sum(orders.amount)", "alias": "v"}]}
SEMANTIC_ERROR = "Error executing tool query: UnknownReferenceError: Cannot resolve reference 'orders.nope'."
ARGUMENT_ERRORS = ("arg_error_undeclared", "arg_error_input_schema", "arg_error_query_object")
SLAYER_ERRORS = ("query_error_granularity", "query_error_unknown_column")


def task() -> Task:
    return make_task(id="t", compare={"values": ["v"]})


def hit(elapsed_s: float | None = None) -> ToolCall:
    """A successful `query` whose own result is the truth."""
    return query_call(QUERY, ["v"], [[42.0]]).model_copy(update={"elapsed_s": elapsed_s})


def miss(value: float = 41.0) -> ToolCall:
    return query_call(QUERY, ["v"], [[value]])


def failed(text: str = SEMANTIC_ERROR, tool: str = "query") -> ToolCall:
    return error_call(tool, {"query": QUERY}, text)


def inspect(**args: Any) -> ToolCall:
    return plain_call("inspect", args)


def captured(name: str) -> ToolCall:
    fx = mcp_fixture(name)
    return ToolCall(tool=fx["tool"], args=fx["args"], result_text=fx["text"], is_error=fx["is_error"])


def measure(
    *calls: ToolCall,
    profile: Profile = "slayer",
    t: Task | None = None,
    submission: Submission | None = None,
    **trace_kw: Any,
) -> "core.TrialMeasures":
    t = t or task()
    trace = Trace(profile=profile, calls=list(calls), **trace_kw)
    sub = submission_of(TRUTH) if submission is None else submission
    return grading.trial_measures(t, TRUTH, trace, grade(t, TRUTH, sub, trace))


# Counts.


def test_turns_and_calls_per_tool():
    m = measure(inspect(entity_type="dataset", reference="orders"), miss(), hit(), turns=4)
    assert m.turns == 4
    assert m.calls_per_tool == {"inspect": 1, "query": 2}


def test_failed_queries_before_the_first_success():
    m = measure(inspect(entity_type="dataset", reference="orders"), failed(), failed(), hit())
    assert (m.failed_queries_before_success, m.first_success_call) == (2, 4)


def test_failed_queries_after_the_first_success_do_not_count():
    m = measure(failed(), hit(), failed())
    assert (m.failed_queries_before_success, m.first_success_call) == (1, 2)


def test_all_queries_failed():
    m = measure(
        failed(), plain_call("search", {"query": "x"}), failed(), failed(), submission=Submission(columns=[], rows=[])
    )
    assert (m.failed_queries_before_success, m.first_success_call) == (3, None)


def test_failed_sql_calls_count_as_failed_queries():
    bad = error_call("sql", {"sql": "select nope"}, 'Binder Error: Referenced column "nope" not found')
    m = measure(bad, sql_call("select 42.0 as v", ["v"], [[42.0]]), profile="sql+python")
    assert (m.failed_queries_before_success, m.first_success_call) == (1, 2)


def test_total_tokens():
    usage = Usage(input_tokens=100, output_tokens=20, cache_read_tokens=5000, cache_write_tokens=300)
    assert measure(hit(), usage=usage).total_tokens == 5420


# Help reads.


def test_help_reads_counted_per_topic():
    m = measure(
        inspect(reference=["help:time", "help:queries"], entity_type="help"),
        inspect(entity_type="help"),
        hit(),
    )
    assert (m.help_reads, m.help_reads_before_query) == (3, 3)
    assert "help_before_query" in m.signals


def test_single_help_reference_counts_once():
    assert measure(inspect(reference="help:intro", entity_type="help"), hit()).help_reads == 1


def test_help_reads_after_the_first_query():
    m = measure(hit(), inspect(reference=["help:time"], entity_type="help"))
    assert (m.help_reads, m.help_reads_before_query) == (1, 0)
    assert "help_before_query" not in m.signals


def test_non_help_inspect_is_not_a_help_read():
    m = measure(inspect(reference="orders", entity_type="dataset"), inspect(reference=["orders", "customers"]), hit())
    assert m.help_reads == 0


def test_motley_help_memories_are_help_reads():
    m = measure(
        inspect(reference="memory:help.intro", entity_type="memory"),
        inspect(reference="memory:jaffle-revenue-definition", entity_type="memory"),
        inspect(reference="orders", entity_type="model"),
        hit(),
        profile="motley",
    )
    assert (m.help_reads, m.help_reads_before_query) == (1, 1)


def test_no_help_reads_in_raw_sql():
    m = measure(
        inspect(reference="help:intro", entity_type="help"),
        sql_call("select 42.0 as v", ["v"], [[42.0]]),
        profile="sql+python",
    )
    assert m.help_reads == 0
    assert "help_before_query" not in m.signals


# Argument errors apart from SLayer errors.


@pytest.mark.parametrize("name", ARGUMENT_ERRORS)
def test_argument_error_captures(name: str):
    assert grading.is_argument_error(captured(name))


@pytest.mark.parametrize("name", SLAYER_ERRORS)
def test_slayer_error_captures(name: str):
    assert not grading.is_argument_error(captured(name))


@pytest.mark.parametrize(
    "text",
    [
        "Error executing tool query: ConnectionError: database is locked",
        "MCP error -32000: Connection closed",
        "",
    ],
    ids=["transport-class", "transport-text", "empty"],
)
def test_transport_errors_are_not_argument_errors(text: str):
    assert not grading.is_argument_error(failed(text))


@pytest.mark.parametrize(
    "text",
    [
        "Error executing tool query: TimeDimensionFieldError: the field 'x' does not take the argument 'day'",
        "Error executing tool query: UnknownReferenceError: 1 validation error for queryArguments in 'orders.nope'",
    ],
    ids=["refusal-wording", "validation-wording"],
)
def test_exception_class_wins_over_text(text: str):
    assert not grading.is_argument_error(failed(text))


def test_successful_call_is_not_an_argument_error():
    assert not grading.is_argument_error(hit())


def test_argument_errors_apart_from_slayer_errors():
    m = measure(
        captured("arg_error_undeclared"), captured("arg_error_input_schema"), captured("query_error_granularity"), hit()
    )
    assert (m.argument_errors, m.slayer_errors) == (2, 1)
    trace = trace_of(
        captured("arg_error_undeclared"), captured("arg_error_input_schema"), captured("query_error_granularity")
    )
    assert grade(task(), TRUTH, submission_of(TRUTH), trace).flags.query_errors


def test_non_data_tool_errors_are_neither():
    py = error_call("python", {"code": "1/0"}, "ZeroDivisionError: division by zero")
    submit = error_call("submit_answer", {"columns": ["a"], "rows": [[1, 2]]}, "Answer rejected")
    m = measure(py, submit, hit(), profile="slayer+python")
    assert (m.argument_errors, m.slayer_errors) == (0, 0)


def test_motley_product_tool_errors_are_neither():
    doc = error_call("create_document", {"title": "x"}, "Error executing tool create_document: ValueError: no")
    m = measure(doc, failed(), hit(), profile="motley")
    assert (m.argument_errors, m.slayer_errors) == (0, 1)


# First correct call.


def test_first_correct_call_and_its_time():
    m = measure(inspect(entity_type="dataset", reference="orders"), miss(), hit(elapsed_s=12.5), hit(elapsed_s=20.0))
    assert (m.first_correct_call, m.first_correct_s) == (3, 12.5)


def test_first_correct_call_without_a_time():
    m = measure(miss(), hit())
    assert (m.first_correct_call, m.first_correct_s) == (2, None)


def test_no_correct_call():
    m = measure(miss(), miss(40.0))
    assert (m.first_correct_call, m.first_correct_s) == (None, None)


def test_first_correct_sql_call():
    m = measure(
        sql_call("select 41.0 as v", ["v"], [[41.0]]),
        sql_call("select 42.0 as v", ["v"], [[42.0]]),
        profile="sql+python",
    )
    assert m.first_correct_call == 2


def error_task() -> Task:
    return make_task(
        id="q18",
        covers=["Q18"],
        compare={},
        expect={"error": "TimeDimensionFieldError", "message_any": ["bucketed"]},
    )


def test_first_correct_call_of_an_error_task():
    gran = captured("query_error_granularity").model_copy(update={"elapsed_s": 7.0})
    sub = Submission(columns=[], rows=[], message="already bucketed at month")
    m = measure(captured("query_error_unknown_column"), gran, t=error_task(), submission=sub)
    assert (m.first_correct_call, m.first_correct_s) == (2, 7.0)


def test_error_task_without_the_expected_kind():
    sub = Submission(columns=[], rows=[], message="already bucketed at month")
    m = measure(captured("query_error_unknown_column"), t=error_task(), submission=sub)
    assert (m.first_correct_call, m.first_correct_s) == (None, None)


def test_first_correct_call_of_a_warning_task():
    t = make_task(id="q9", covers=["Q9"], compare={}, expect={"warning": "associated", "message_any": ["overlap"]})
    warned = query_call(QUERY, ["v"], [[1.0]], warnings=["associated"]).model_copy(update={"elapsed_s": 3.0})
    sub = Submission(columns=["v"], rows=[[1.0]], message="the cells overlap")
    m = measure(query_call(QUERY, ["v"], [[1.0]]), warned, t=t, submission=sub)
    assert (m.first_correct_call, m.first_correct_s) == (2, 3.0)


# Struggle signals.


def explore(n: int) -> list[ToolCall]:
    tools = ["inspect", "search"]
    return [plain_call(tools[k % 2], {"reference": f"r{k}"}) for k in range(n)]


def test_long_exploration_at_its_threshold():
    assert "long_exploration" in measure(*explore(5), hit()).signals
    assert "long_exploration" not in measure(*explore(4), hit()).signals


def test_long_exploration_without_any_query():
    assert "long_exploration" in measure(*explore(5), submission=Submission(columns=[], rows=[])).signals
    assert "long_exploration" not in measure(*explore(4), submission=Submission(columns=[], rows=[])).signals


def test_long_exploration_ignores_python_and_submit():
    py = plain_call("python", {"code": "print(1)"})
    submit = error_call("submit_answer", {"columns": [], "rows": []}, "Answer rejected")
    m = measure(*explore(4), py, py, submit, hit(), profile="slayer+python")
    assert "long_exploration" not in m.signals


def test_long_exploration_counts_only_calls_before_the_first_query():
    assert "long_exploration" not in measure(*explore(2), hit(), *explore(5)).signals


def test_long_exploration_before_a_failed_query():
    assert "long_exploration" in measure(*explore(5), failed(), hit()).signals


def test_repeated_identical_error():
    a = failed("Error executing tool query: UnknownReferenceError: Cannot resolve  'x'.\n  at metric 'v'")
    b = failed("Error executing tool query: UnknownReferenceError: Cannot resolve 'x'. at  metric 'v' ")
    assert "repeated_error" in measure(a, b, hit()).signals


def test_repeated_error_broken_by_another_call():
    a = failed()
    assert "repeated_error" not in measure(a, inspect(reference="orders"), failed(), hit()).signals


def test_repeated_error_needs_the_same_text():
    other = failed("Error executing tool query: UnknownReferenceError: Cannot resolve reference 'orders.other'.")
    assert "repeated_error" not in measure(failed(), other, hit()).signals


def test_repeated_error_needs_the_same_tool():
    assert "repeated_error" not in measure(failed(tool="query"), failed(tool="inspect"), hit()).signals


def test_assembled_answer():
    parts = [miss(1.0), miss(2.0), miss(3.0)]
    m = measure(*parts)
    assert "assembled_answer" in m.signals


def test_no_assembled_answer_from_one_query_or_a_single_query_pass():
    assert "assembled_answer" not in measure(miss(1.0)).signals
    assert "assembled_answer" not in measure(miss(1.0), hit()).signals


def test_no_assembled_answer_when_wrong():
    m = measure(miss(1.0), miss(2.0), submission=Submission(columns=["v"], rows=[[1.0]]))
    assert "assembled_answer" not in m.signals


def test_clean_trial_has_no_signals():
    assert measure(inspect(reference="orders", entity_type="dataset"), hit()).signals == []


def test_auto_fail_measures():
    t = make_task(id="saved", uses_saved=["monthly_rev"], compare={"values": ["v"]})
    trace = Trace(profile="sql+python", end_reason="auto_fail")
    m = grading.trial_measures(t, TRUTH, trace, grade(t, TRUTH, None, trace))
    assert m == core.TrialMeasures()
    assert (m.first_correct_call, m.signals, m.total_tokens) == (None, [], 0)


# Lookups.


def test_lookup_trial_has_no_first_correct_call():
    lookup = make_task(id="e-balance", covers=["C26"])
    sub = Submission(columns=["name"], rows=[["accounts.balance"]])
    trace = Trace(profile="slayer", calls=[inspect(entity_type="dataset", reference="accounts"), hit(1.0)], turns=3)
    verdict = grade(lookup, None, sub, trace)
    assert verdict.passed
    m = grading.trial_measures(lookup, None, trace, verdict)
    assert (m.first_correct_call, m.first_correct_s) == (None, None)
    assert (m.turns, m.calls_per_tool, m.signals) == (3, {"inspect": 1, "query": 1}, [])
