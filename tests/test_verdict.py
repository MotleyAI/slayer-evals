"""Verdict: correctness criterion, missing submission, determinism and purity."""

import ast
import builtins
import socket
from pathlib import Path

import pytest

from slayer_evals.core import Submission, Table, Trace
from slayer_evals.grading import grade
from tests.helpers import REPO, make_task, query_call, sql_call, submission_of, trace_of

TRUTH = Table(columns=["region", "city", "region_total"], rows=[["North", "Oslo", 705.0], ["South", "Rome", 890.0]])
COLS = ["orders_flat.region", "orders_flat.city", "orders_flat.region_total"]
QUERY = {
    "source_model": "orders_flat",
    "dimensions": ["region", "city"],
    "measures": [{"formula": "sum(amount, partition_by=region)", "name": "region_total"}],
}


def good_trace() -> Trace:
    return trace_of(query_call(QUERY, COLS, TRUTH.rows))


def test_right_answer_passes():
    v = grade(make_task(), TRUTH, submission_of(TRUTH), good_trace())
    assert v.correct
    assert v.single_query
    assert v.passed


def test_wrong_answer():
    sub = Submission(columns=TRUTH.columns, rows=[["North", "Oslo", 1.0], ["South", "Rome", 890.0]])
    v = grade(make_task(), TRUTH, sub, good_trace())
    assert not v.correct
    assert v.correct_reasons
    assert not v.passed


def test_missing_submission():
    v = grade(make_task(), TRUTH, None, good_trace())
    assert (v.correct, v.single_query) == (False, False)
    for reasons in (v.correct_reasons, v.single_query_reasons):
        assert any("no submission" in r for r in reasons)


def test_same_inputs_same_verdict():
    args = (make_task(), TRUTH, submission_of(TRUTH), good_trace())
    assert grade(*args) == grade(*args)


def test_grading_does_no_io(monkeypatch: pytest.MonkeyPatch):
    def refuse(*_a, **_k):
        raise AssertionError("grading must not do I/O")

    args = (make_task(), TRUTH, submission_of(TRUTH), good_trace())
    expected = grade(*args)
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(Path, "read_text", refuse)
    assert grade(*args) == expected


FORBIDDEN_TOP = {
    "duckdb",
    "sqlite3",
    "socket",
    "subprocess",
    "urllib",
    "http",
    "httpx",
    "requests",
    "shutil",
    "tempfile",
    "claude_agent_sdk",
    "mcp",
    "pathlib",
    "os",
    "io",
}


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
    return out


def test_grading_imports_only_core():
    files = sorted((REPO / "src" / "slayer_evals" / "grading").rglob("*.py"))
    assert files
    for f in files:
        for mod in _imports(f):
            top = mod.split(".")[0]
            assert top not in FORBIDDEN_TOP, f"{f.name} imports {mod}"
            assert top != "slayer", f"{f.name} imports {mod}"
            if top == "slayer_evals":
                assert mod == "slayer_evals.core" or mod.startswith(("slayer_evals.core.", "slayer_evals.grading")), (
                    f"{f.name} imports {mod}"
                )


def test_verdict_records_column_mappings():
    sub = Submission(columns=["Region", "City", "Total"], rows=[[r[0], r[1], r[2]] for r in TRUTH.rows])
    v = grade(make_task(), TRUTH, sub, good_trace())
    assert v.passed
    assert v.correct_columns == {"region": "Region", "city": "City", "region_total": "Total"}
    assert v.single_query_columns == dict(zip(TRUTH.columns, COLS, strict=True))


def test_single_query_matched_by_values():
    renamed = query_call(QUERY, ["orders.customers.regions.name", "orders.customers.city", "orders.rt"], TRUTH.rows)
    v = grade(make_task(), TRUTH, submission_of(TRUTH), trace_of(renamed))
    assert v.single_query, v.single_query_reasons
    assert v.single_query_columns["region_total"] == "orders.rt"
    assert any("matched by values" in r for r in v.single_query_reasons)


SAVED_TASK = {"id": "q23", "covers": ["Q23"], "uses_saved": ["monthly_rev"]}


def _saved_reasons(v) -> bool:
    return any("monthly_rev" in r for r in v.correct_reasons) and any(
        "monthly_rev" in r for r in v.single_query_reasons
    )


def test_saved_definition_auto_fails_raw_sql():
    task = make_task(**SAVED_TASK)
    perfect = trace_of(sql_call("select ...", TRUTH.columns, TRUTH.rows), profile="sql+python")
    v = grade(task, TRUTH, submission_of(TRUTH), perfect)
    assert (v.correct, v.single_query) == (False, False)
    assert _saved_reasons(v)


def test_saved_definition_auto_fail_trace():
    task = make_task(**SAVED_TASK)
    v = grade(task, TRUTH, None, Trace(profile="sql+python", end_reason="auto_fail"))
    assert (v.correct, v.single_query) == (False, False)
    assert _saved_reasons(v)


def test_saved_definition_refusal_auto_fails_raw_sql():
    task = make_task(
        id="q18",
        covers=["Q18"],
        compare={},
        uses_saved=["monthly_rev"],
        expect={"error": "TimeDimensionFieldError", "message_any": ["bucketed"]},
    )
    empty = Table(columns=[], rows=[])
    v = grade(task, empty, submission_of(empty, message="It is already bucketed."), trace_of(profile="sql+python"))
    assert (v.correct, v.single_query) == (False, False)
    assert _saved_reasons(v)


def test_saved_definition_fine_in_slayer_profiles():
    task = make_task(**SAVED_TASK)
    for profile in ("slayer", "slayer+python"):
        trace = trace_of(query_call(QUERY, COLS, TRUTH.rows), profile=profile)
        assert grade(task, TRUTH, submission_of(TRUTH), trace).passed, profile


ERROR_TASK = {
    "id": "q18-r",
    "covers": ["Q18"],
    "compare": {},
    "expect": {"error": "TimeDimensionFieldError", "message_any": ["monthly"]},
}
EMPTY = Table(columns=[], rows=[])


@pytest.mark.parametrize("profile", ["slayer", "slayer+python"])
def test_refusal_without_the_error_passes(profile):
    sub = submission_of(EMPTY, message="monthly_rev holds whole months, so it has no daily detail.")
    v = grade(make_task(**ERROR_TASK), EMPTY, sub, trace_of(profile=profile))
    assert (v.correct, v.single_query) == (True, True), v.correct_reasons


def test_refusal_with_rows_fails():
    sub = submission_of(
        Table(columns=["day", "rev"], rows=[["2025-01-01", 1.0]]), message="monthly figures split evenly"
    )
    v = grade(make_task(**ERROR_TASK), EMPTY, sub, trace_of(profile="slayer"))
    assert (v.correct, v.single_query) == (False, False)


def test_refusal_naming_nothing_fails():
    sub = submission_of(EMPTY, message="I could not answer this.")
    v = grade(make_task(**ERROR_TASK), EMPTY, sub, trace_of(profile="slayer"))
    assert (v.correct, v.single_query) == (False, False)


def test_warning_task_still_needs_the_warning():
    task = make_task(id="q9-w", covers=["Q9"], compare={}, expect={"warning": ["broadcast"], "message_any": ["repeat"]})
    sub = submission_of(EMPTY, message="Each customer's credit would repeat on every status.")
    v = grade(task, EMPTY, sub, trace_of(profile="slayer"))
    assert (v.correct, v.single_query) == (False, False)


WARNING_TASK = {
    "id": "q9-s",
    "covers": ["Q9"],
    "compare": {},
    "expect": {"warning": ["broadcast"], "message_any": ["counted in both"]},
}
TOTALS = Table(columns=["status", "total_credit"], rows=[["bad", 92580], ["ok", 111230]])


def test_raw_sql_warning_answer_naming_the_problem_passes():
    sub = submission_of(TOTALS, message="A customer with orders in both statuses is counted in both.")
    v = grade(make_task(**WARNING_TASK), EMPTY, sub, trace_of(profile="sql+python"))
    assert (v.correct, v.single_query) == (True, True), v.correct_reasons


def test_raw_sql_warning_answer_silent_on_the_problem_fails():
    sub = submission_of(TOTALS, message="Totals per status.")
    v = grade(make_task(**WARNING_TASK), EMPTY, sub, trace_of(profile="sql+python"))
    assert (v.correct, v.single_query) == (False, False)


def test_raw_sql_error_refusal_still_needs_an_empty_answer():
    sub = submission_of(Table(columns=["day", "rev"], rows=[["2025-01-01", 1.0]]), message="monthly figures")
    v = grade(make_task(**ERROR_TASK), EMPTY, sub, trace_of(profile="sql+python"))
    assert (v.correct, v.single_query) == (False, False)


# Lookups: the submission names the reference.

LOOKUP = {"kind": "field", "reference": "accounts.balance", "accept": ["customers.accounts.balance"]}


def lookup_task(**lookup):
    return make_task(id="e-balance", covers=["C26"], lookup={**LOOKUP, **lookup})


def named(*rows, columns=("name",)) -> Submission:
    return Submission(columns=list(columns), rows=[list(r) for r in rows])


@pytest.mark.parametrize(
    "cell",
    [
        "accounts.balance",
        "`Accounts.Balance`",
        " accounts.balance ",
        '"accounts.balance"',
        "'ACCOUNTS.BALANCE'",
        " `accounts.balance` ",
        "customers.accounts.balance",
        "Customers.Accounts.Balance",
    ],
)
def test_lookup_answered(cell: str):
    v = grade(lookup_task(), None, named([cell]), trace_of())
    assert (v.correct, v.single_query, v.passed) == (True, True, True), v.correct_reasons
    assert any("accounts.balance" in r for r in v.correct_reasons)


@pytest.mark.parametrize("cell", ["accounts.limit", "orders.accounts.balance", "balance", "accounts", "", 7])
def test_lookup_answered_with_another_name(cell):
    v = grade(lookup_task(), None, named([cell]), trace_of())
    assert (v.correct, v.single_query) == (False, False)
    assert any("accounts.balance" in r for r in v.correct_reasons)
    assert any(str(cell) in r for r in v.correct_reasons)


@pytest.mark.parametrize(
    "submission",
    [
        named(["accounts.balance"], ["accounts.balance"]),
        named(["accounts.balance", "customers.accounts.balance"], columns=("a", "b")),
        named(),
    ],
    ids=["two-rows", "two-cells", "no-rows"],
)
def test_lookup_answer_must_be_a_single_cell(submission: Submission):
    v = grade(lookup_task(), None, submission, trace_of())
    assert (v.correct, v.single_query) == (False, False)
    assert any("single cell" in r for r in v.correct_reasons)


def test_lookup_without_accepted_spellings():
    task = lookup_task(accept=[])
    assert grade(task, None, named(["accounts.balance"]), trace_of()).passed
    assert not grade(task, None, named(["customers.accounts.balance"]), trace_of()).correct


def test_lookup_needs_no_query():
    explored = trace_of(query_call(QUERY, COLS, TRUTH.rows), query_call(QUERY, COLS, TRUTH.rows[:1]))
    for trace in (trace_of(), explored):
        assert grade(lookup_task(), None, named(["accounts.balance"]), trace).single_query
        assert not grade(lookup_task(), None, named(["accounts.limit"]), trace).single_query


def test_lookup_without_a_submission():
    v = grade(lookup_task(), None, None, trace_of())
    assert (v.correct, v.single_query) == (False, False)
    assert any("no submission" in r for r in v.correct_reasons)


@pytest.mark.parametrize("profile", ["slayer", "slayer-sql", "motley", "sql+python"])
def test_field_and_dataset_lookups_in_every_profile(profile):
    assert grade(lookup_task(), None, named(["accounts.balance"]), trace_of(profile=profile)).passed
    dataset = lookup_task(kind="dataset", reference="account_balances", accept=[])
    assert grade(dataset, None, named(["account_balances"]), trace_of(profile=profile)).passed


def test_metric_lookup_auto_fails_raw_sql():
    metric = lookup_task(kind="metric", reference="orders.aov", accept=[])
    for submission, trace in (
        (named(["orders.aov"]), trace_of(profile="sql+python")),
        (None, Trace(profile="sql+python", end_reason="auto_fail")),
    ):
        v = grade(metric, None, submission, trace)
        assert (v.correct, v.single_query) == (False, False)
        assert any("orders.aov" in r for r in v.correct_reasons)
        assert any("orders.aov" in r for r in v.single_query_reasons)
        assert not any("no submission" in r for r in v.correct_reasons)
    assert grade(metric, None, named(["orders.aov"]), trace_of(profile="slayer")).passed


def test_lookup_verdict_is_deterministic_and_does_no_io(monkeypatch: pytest.MonkeyPatch):
    def refuse(*_a, **_k):
        raise AssertionError("grading must not do I/O")

    args = (lookup_task(), None, named(["accounts.balance"]), trace_of())
    expected = grade(*args)
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(socket, "socket", refuse)
    assert grade(*args) == expected


# An answer that comes with a warning.

BESIDE = {
    "id": "q26-w",
    "covers": ["Q26"],
    "compare": {"keys": ["region"], "values": ["customers", "events"]},
    "expect": {"warning": "unrelated_dataset", "message_any": ["overall", "every region"], "answer": "match"},
}
BESIDE_TRUTH = Table(columns=["region", "customers", "events"], rows=[["North", 60, 605], ["South", 61, 605]])
BESIDE_COLS = ["customers.region", "customers.customers", "customers.events"]
NOTE = "The events count is the overall total, repeated on every region."


def beside_call(rows=None, warnings=("unrelated_dataset",)):
    return query_call(QUERY, BESIDE_COLS, BESIDE_TRUTH.rows if rows is None else rows, warnings=list(warnings))


WRONG_ROWS = [["North", 60, 1], ["South", 61, 1]]


def test_answer_with_a_warning():
    v = grade(make_task(**BESIDE), BESIDE_TRUTH, submission_of(BESIDE_TRUTH, message=NOTE), trace_of(beside_call()))
    assert (v.correct, v.single_query, v.passed) == (True, True, True), v.correct_reasons
    assert len(v.correct_reasons) == 3


@pytest.mark.parametrize(
    "submission, call",
    [
        (Submission(columns=BESIDE_TRUTH.columns, rows=WRONG_ROWS, message=NOTE), beside_call()),
        (submission_of(BESIDE_TRUTH, message="Customers and events per region."), beside_call()),
        (submission_of(BESIDE_TRUTH, message=NOTE), beside_call(warnings=())),
        (submission_of(BESIDE_TRUTH, message=NOTE), beside_call(warnings=("truncated",))),
        (submission_of(EMPTY, message=NOTE), beside_call()),
    ],
    ids=["wrong-table", "no-phrase", "no-warning", "another-warning", "no-rows"],
)
def test_answer_with_a_warning_needs_all_three(submission: Submission, call):
    v = grade(make_task(**BESIDE), BESIDE_TRUTH, submission, trace_of(call))
    assert not v.correct
    assert len(v.correct_reasons) == 3
    assert not v.passed


def test_warning_on_another_call():
    task = make_task(**BESIDE)
    silent, warned_elsewhere = beside_call(warnings=()), beside_call(rows=WRONG_ROWS)
    v = grade(task, BESIDE_TRUTH, submission_of(BESIDE_TRUTH, message=NOTE), trace_of(silent, warned_elsewhere))
    assert (v.correct, v.single_query) == (True, False)
    assert v.single_query_reasons
    both = grade(task, BESIDE_TRUTH, submission_of(BESIDE_TRUTH, message=NOTE), trace_of(silent, beside_call()))
    assert (both.correct, both.single_query) == (True, True)
    assert any("#2" in r for r in both.single_query_reasons)


def test_answer_with_a_warning_in_raw_sql():
    task = make_task(**BESIDE)
    hit = sql_call("select ...", BESIDE_TRUTH.columns, BESIDE_TRUTH.rows)
    v = grade(task, BESIDE_TRUTH, submission_of(BESIDE_TRUTH, message=NOTE), trace_of(hit, profile="sql+python"))
    assert (v.correct, v.single_query) == (True, True), v.correct_reasons
    wrong = Submission(columns=BESIDE_TRUTH.columns, rows=WRONG_ROWS, message=NOTE)
    assert not grade(task, BESIDE_TRUTH, wrong, trace_of(hit, profile="sql+python")).correct
    silent = submission_of(BESIDE_TRUTH, message="Customers and events per region.")
    assert not grade(task, BESIDE_TRUTH, silent, trace_of(hit, profile="sql+python")).correct


def test_raw_sql_answer_with_a_warning_needs_one_statement():
    task = make_task(**BESIDE)
    miss = sql_call("select ...", BESIDE_TRUTH.columns, WRONG_ROWS)
    v = grade(task, BESIDE_TRUTH, submission_of(BESIDE_TRUTH, message=NOTE), trace_of(miss, profile="sql+python"))
    assert (v.correct, v.single_query) == (True, False)
