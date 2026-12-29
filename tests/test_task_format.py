"""Task YAML loading and validation."""

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from slayer_evals.core import Task
from slayer_evals.tasks import TaskFormatError, load_task, load_tasks
from tests.helpers import make_task, write_task

SLAYER_QUERY = {
    "query": {
        "population": "orders",
        "time_dimensions": [{"field": "orders.order_date", "granularity": "month"}],
        "metrics": [{"metric": "cumsum(sum(orders.amount))", "alias": "running_total"}],
    }
}


def _doc(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "id": "q4-running-total",
        "covers": ["Q4"],
        "prompt": "Monthly revenue in 2025 with a running total.",
        "truth_sql": "select 1 as month, 2 as rev",
        "slayer_query": SLAYER_QUERY,
    }
    doc.update(overrides)
    return doc


def _trap(**overrides: Any) -> dict[str, Any]:
    trap: dict[str, Any] = {
        "id": "t-chasm",
        "covers": ["Q6", "chasm"],
        "naive_sql": "select region, sum(amount) as revenue from orders_flat join returns using (customer_id) group by 1",
    }
    return _doc(**{**trap, **overrides})


def test_valid_task_loads_with_defaults(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc()))
    assert task.id == "q4-running-total"
    assert task.covers == ["Q4"]
    assert task.prompt == "Monthly revenue in 2025 with a running total."
    assert task.truth_sql == "select 1 as month, 2 as rev"
    assert task.slayer_query == SLAYER_QUERY
    assert task.compare.keys == []
    assert task.compare.values == []
    assert task.compare.tolerance == 1e-6
    assert task.compare.ordered is False
    assert task.compare.columns_exact is False
    assert task.compare.null_as_zero is False
    assert task.expect == "match"
    assert task.naive_sql is None
    assert task.uses_saved == []
    assert task.xfail is None
    assert task.now is None
    assert task.agent_prompt == task.prompt


def test_now_leads_the_agent_prompt(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc(now=dt.date(2026, 1, 15))))
    assert task.now == dt.date(2026, 1, 15)
    assert task.prompt == "Monthly revenue in 2025 with a running total."
    assert task.agent_prompt == "Today is Thursday, 15 January 2026. Monthly revenue in 2025 with a running total."


def test_now_from_yaml_text(tmp_path: Path):
    path = write_task(tmp_path, _doc())
    path.write_text(path.read_text() + "now: 2026-03-01\n")
    assert load_task(path).agent_prompt.startswith("Today is Sunday, 1 March 2026. ")


@pytest.mark.parametrize("now", ["mid-January", "2026-02-30"])
def test_malformed_now_rejected(tmp_path: Path, now: Any):
    path = write_task(tmp_path, _doc(now=now), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad" in str(exc.value)
    assert "now" in str(exc.value)


def test_all_fields_load(tmp_path: Path):
    doc = _doc(
        compare={
            "keys": ["month"],
            "values": ["rev"],
            "tolerance": 0.01,
            "ordered": True,
            "columns_exact": True,
            "null_as_zero": True,
        },
        expect={"error": "TimeDimensionFieldError", "message_any": ["already bucketed", "month"]},
        uses_saved=["monthly_rev"],
        xfail={"issue": "DEV-1", "reason": "no pinned clock"},
    )
    task = load_task(write_task(tmp_path, doc))
    assert task.compare.keys == ["month"]
    assert task.compare.tolerance == 0.01
    assert task.compare.ordered
    assert task.compare.null_as_zero
    assert task.expect != "match"
    assert task.expect.error == "TimeDimensionFieldError"
    assert task.expect.message_any == ["already bucketed", "month"]
    assert task.uses_saved == ["monthly_rev"]
    assert task.xfail is not None
    assert task.xfail.issue == "DEV-1"


def test_saved_query_reference_loads(tmp_path: Path):
    ref = {"query": "monthly_rev", "refine": {"dimensions": ["customers.regions.name"]}}
    task = load_task(write_task(tmp_path, _doc(covers=["Q23"], slayer_query=ref)))
    assert task.slayer_query == ref


def test_trap_loads_with_one_or_many_naive_statements(tmp_path: Path):
    one = load_task(write_task(tmp_path, _trap(), name="one"))
    assert one.covers == ["Q6", "chasm"]
    assert isinstance(one.naive_sql, str)
    many = load_task(write_task(tmp_path, _trap(naive_sql=["select 1 as revenue", "select 2 as revenue"]), name="two"))
    assert many.naive_sql == ["select 1 as revenue", "select 2 as revenue"]


def test_warning_expectation(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc(expect={"warning": "broadcast", "message_any": ["repeat"]})))
    assert task.expect != "match"
    assert task.expect.warning == "broadcast"


@pytest.mark.parametrize(
    "doc, problem",
    [
        (_doc(extra_field=1), "extra_field"),
        (_doc(row="Q4"), "row"),
        ({k: v for k, v in _doc().items() if k != "id"}, "id"),
        ({k: v for k, v in _doc().items() if k != "prompt"}, "prompt"),
        ({k: v for k, v in _doc().items() if k != "truth_sql"}, "truth_sql"),
        ({k: v for k, v in _doc().items() if k != "slayer_query"}, "slayer_query"),
        ({k: v for k, v in _doc().items() if k != "covers"}, "covers"),
        (_doc(covers=[]), "covers"),
        (_doc(covers=["Q19"]), "Q19"),
        (_doc(covers=["Q22"]), "Q22"),
        (_doc(covers=["Q4", "Q22"]), "Q22"),
        (_doc(covers=["Q99"]), "Q99"),
        (_doc(covers=["Q28"]), "Q28"),
        (_doc(covers=["Q4", "Q4"]), "Q4"),
        (_trap(covers=["Q6", "chasm", "chasm"]), "chasm"),
        (_trap(covers=["chasm"]), "covers"),
        (_trap(covers=["fan_out", "chasm"]), "covers"),
        (_trap(covers=["Q6", "chasm_trap"]), "chasm_trap"),
        (_doc(capabilities=[{"kind": "call", "fn": "sum"}]), "capabilities"),
        (_doc(compare={"keys": ["a"], "bogus": 1}), "bogus"),
    ],
)
def test_malformed_task_rejected(tmp_path: Path, doc: dict[str, Any], problem: str):
    path = write_task(tmp_path, doc, name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert problem in str(exc.value)


@pytest.mark.parametrize(
    "doc",
    [
        {k: v for k, v in _trap().items() if k != "naive_sql"},
        _doc(naive_sql="select 1 as rev"),
        _doc(covers=["Q2", "Q4"], naive_sql=["select 1 as rev"]),
    ],
    ids=["trap-without-naive-sql", "capability-with-naive-sql", "combo-with-naive-sql"],
)
def test_naive_sql_tied_to_traps(tmp_path: Path, doc: dict[str, Any]):
    path = write_task(tmp_path, doc, name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert "naive_sql" in str(exc.value)


def test_new_rows_and_pitfalls_accepted(tmp_path: Path):
    q26 = load_task(write_task(tmp_path, _doc(id="q26", covers=["Q26"])))
    assert q26.rows == ["Q26"]
    assert q26.suite == "capability"
    trap = load_task(write_task(tmp_path, _trap(id="t-null-element", covers=["Q27", "null_element"])))
    assert trap.rows == ["Q27"]
    assert trap.suite == "trap"


@pytest.mark.parametrize("kind", ["count_after_unnest", "unnest_fan_out", "null_element", "same_element_and"])
def test_list_pitfalls_make_traps(tmp_path: Path, kind: str):
    task = load_task(write_task(tmp_path, _trap(id=f"t-{kind}", covers=["Q27", kind])))
    assert task.suite == "trap"
    assert task.covers == ["Q27", kind]


def test_duplicate_id_rejected(tmp_path: Path):
    write_task(tmp_path, _doc(), name="one")
    write_task(tmp_path, _doc(), name="two")
    with pytest.raises(TaskFormatError) as exc:
        load_tasks(tmp_path)
    assert "q4-running-total" in str(exc.value)
    assert "two.yaml" in str(exc.value) or "one.yaml" in str(exc.value)


def test_load_tasks_recurses_and_skips_truth_dir(tmp_path: Path):
    (tmp_path / "capability" / "q01").mkdir(parents=True)
    (tmp_path / "traps").mkdir()
    (tmp_path / "truth").mkdir()
    write_task(tmp_path / "capability" / "q01", _doc(id="q1-a", covers=["Q1"]))
    write_task(tmp_path / "traps", _trap())
    (tmp_path / "truth" / "q1-a.json").write_text('{"columns": [], "rows": []}')
    tasks = load_tasks(tmp_path)
    assert sorted(t.id for t in tasks) == ["q1-a", "t-chasm"]


def test_expectation_kind_list(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc(expect={"warning": ["broadcast", "associated"], "message_any": ["x"]})))
    assert task.expect != "match"
    assert task.expect.kinds == ["broadcast", "associated"]


@pytest.mark.parametrize(
    "covers, suite",
    [
        (["Q4"], "capability"),
        (["Q2", "Q4"], "combo"),
        (["Q6", "Q12", "Q1"], "combo"),
        (["Q6", "fan_out"], "trap"),
        (["Q6", "Q2", "chasm"], "trap"),
    ],
)
def test_suite_derivation(covers: list[str], suite: str):
    assert make_task(id="t", covers=covers).suite == suite


def _jaffle(**overrides: Any) -> dict[str, Any]:
    doc = {k: v for k, v in _doc(id="j-q01-stores", dataset="jaffle").items() if k != "covers"}
    doc.update(overrides)
    return doc


def test_valid_task_defaults_to_bench(tmp_path: Path):
    assert load_task(write_task(tmp_path, _doc())).dataset == "bench"


def test_jaffle_task_loads(tmp_path: Path):
    task = load_task(write_task(tmp_path, _jaffle()))
    assert task.dataset == "jaffle"
    assert task.covers == []
    assert task.rows == []
    assert task.suite == "jaffle"


def test_suite_derivation_with_jaffle():
    tasks = [
        make_task(id="a", covers=["Q4"]),
        make_task(id="b", covers=["Q2", "Q4"]),
        make_task(id="c", covers=["Q6", "fan_out"]),
        Task.model_validate(_jaffle()),
    ]
    assert [t.suite for t in tasks] == ["capability", "combo", "trap", "jaffle"]


@pytest.mark.parametrize(
    "doc, problem",
    [
        (_doc(dataset="nao"), "dataset"),
        ({k: v for k, v in _doc(dataset="bench").items() if k != "covers"}, "covers"),
        (_jaffle(covers=["Q1"]), "covers"),
        (_jaffle(covers=[]), "covers"),
    ],
    ids=["unknown-dataset", "bench-without-covers", "jaffle-with-covers", "jaffle-with-empty-covers"],
)
def test_dataset_and_covers_rejected(tmp_path: Path, doc: dict[str, Any], problem: str):
    path = write_task(tmp_path, doc, name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert problem in str(exc.value)


def test_jaffle_task_with_naive_sql_rejected(tmp_path: Path):
    path = write_task(tmp_path, _jaffle(naive_sql="select 1 as rev"), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "naive_sql" in str(exc.value)


def test_suite_is_not_stored(tmp_path: Path):
    path = write_task(tmp_path, _doc(suite="capability"), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "suite" in str(exc.value)
    assert "suite" not in make_task().model_dump()


# Rows, pitfalls and fields of the 2.2 to 2.5 tasks.

LOOKUP = {"kind": "field", "reference": "accounts.balance", "accept": ["customers.accounts.balance"]}
WARNING_WITH_ANSWER = {"warning": "unrelated_dataset", "message_any": ["overall"], "answer": "match"}


def _lookup(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "id": "e-balance-field",
        "covers": ["C26"],
        "prompt": "Which field holds what an account held at the end of a month?",
        "lookup": LOOKUP,
    }
    doc.update(overrides)
    return doc


def _memory(**overrides: Any) -> dict[str, Any]:
    return _doc(**{"id": "m-rule", "covers": ["C25"], "naive_sql": "select 1 as month, 3 as rev", **overrides})


def test_new_fields_default(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc()))
    assert task.holdout is False
    assert task.requires_args == []
    assert task.many_rows is False
    assert task.lookup is None


@pytest.mark.parametrize("covers", [["Q29"], ["Q30"], ["C14"], ["C17"], ["C21"], ["C19", "C20"], ["C14", "Q4"]])
def test_rows_of_the_newer_releases_load(tmp_path: Path, covers: list[str]):
    task = load_task(write_task(tmp_path, _doc(covers=covers)))
    assert task.rows == covers
    assert task.suite == ("combo" if len(covers) > 1 else "capability")


@pytest.mark.parametrize(
    "covers",
    [["Q30", "utc_bucketing"], ["Q3", "C20", "missing_inner_periods"], ["C21", "additive_over_time"]],
)
def test_pitfalls_of_the_newer_releases_make_traps(tmp_path: Path, covers: list[str]):
    task = load_task(write_task(tmp_path, _trap(id="t-new", covers=covers)))
    assert task.suite == "trap"
    assert task.rows == covers[:-1]


@pytest.mark.parametrize("row", ["Q28", "Q31", "C13", "C22", "C99"])
def test_rows_outside_the_covered_list_rejected(tmp_path: Path, row: str):
    path = write_task(tmp_path, _doc(covers=[row]), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert row in str(exc.value)


def test_holdout_and_many_rows_load(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc(holdout=True, many_rows=True)))
    assert task.holdout is True
    assert task.many_rows is True


def test_lookup_loads(tmp_path: Path):
    task = load_task(write_task(tmp_path, _lookup()))
    assert task.suite == "explore"
    assert task.lookup is not None
    assert task.lookup.kind == "field"
    assert task.lookup.reference == "accounts.balance"
    assert task.lookup.accept == ["customers.accounts.balance"]
    assert task.truth_sql is None
    assert task.slayer_query is None
    assert task.agent_prompt == task.prompt


@pytest.mark.parametrize(
    "lookup",
    [
        {"kind": "dataset", "reference": "account_balances"},
        {"kind": "metric", "reference": "orders.aov"},
        {"kind": "field", "reference": "accounts.balance", "accept": ["a.b.accounts.balance"]},
    ],
)
def test_lookup_kinds_load(tmp_path: Path, lookup: dict[str, Any]):
    task = load_task(write_task(tmp_path, _lookup(lookup=lookup)))
    assert task.lookup is not None
    assert task.lookup.kind == lookup["kind"]
    assert task.lookup.accept == lookup.get("accept", [])


@pytest.mark.parametrize(
    "doc, field",
    [
        ({k: v for k, v in _lookup().items() if k != "lookup"}, "lookup"),
        (_lookup(truth_sql="select 1"), "truth_sql"),
        (_lookup(slayer_query=SLAYER_QUERY), "slayer_query"),
        (_lookup(compare={"keys": ["a"]}), "compare"),
        (_lookup(expect="match"), "expect"),
        (_lookup(naive_sql="select 1"), "naive_sql"),
        (_lookup(uses_saved=["aov"]), "uses_saved"),
        (_lookup(requires_args=["variables"]), "requires_args"),
        (_lookup(many_rows=True), "many_rows"),
        (_lookup(lookup={**LOOKUP, "accept": ["customers.credit"]}), "accept"),
        (_lookup(lookup={**LOOKUP, "accept": ["accounts.balance"]}), "accept"),
        (_lookup(lookup={**LOOKUP, "accept": ["xaccounts.balance"]}), "accept"),
        (_lookup(lookup={"kind": "column", "reference": "accounts.balance"}), "kind"),
        (_lookup(lookup={"kind": "field", "reference": "balance"}), "reference"),
        (_lookup(lookup={"kind": "metric", "reference": "aov"}), "reference"),
        (_lookup(lookup={"kind": "dataset", "reference": "accounts.balance"}), "reference"),
        (_lookup(lookup={"kind": "field"}), "reference"),
        (_lookup(lookup={**LOOKUP, "hint": "x"}), "hint"),
        (_doc(covers=["Q5"], lookup=LOOKUP), "lookup"),
    ],
)
def test_malformed_lookup_rejected(tmp_path: Path, doc: dict[str, Any], field: str):
    path = write_task(tmp_path, doc, name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert field in str(exc.value)


def test_memory_task_loads_with_its_naive_sql(tmp_path: Path):
    task = load_task(write_task(tmp_path, _memory()))
    assert task.suite == "memory"
    assert task.naive_sql == "select 1 as month, 3 as rev"
    assert load_task(write_task(tmp_path, _memory(id="m-two", covers=["C25", "Q5"]))).suite == "memory"


def test_memory_task_needs_naive_sql(tmp_path: Path):
    path = write_task(tmp_path, {k: v for k, v in _memory().items() if k != "naive_sql"}, name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert "naive_sql" in str(exc.value)


@pytest.mark.parametrize(
    "doc",
    [_lookup(covers=["C25", "C26"]), _memory(covers=["C25", "fan_out"]), _lookup(covers=["C26", "fan_out"])],
    ids=["memory-and-explore", "memory-with-a-pitfall", "lookup-with-a-pitfall"],
)
def test_memory_and_explore_do_not_mix(tmp_path: Path, doc: dict[str, Any]):
    path = write_task(tmp_path, doc, name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert "covers" in str(exc.value)


def test_answer_with_a_warning_loads(tmp_path: Path):
    task = load_task(write_task(tmp_path, _doc(covers=["Q26"], expect=WARNING_WITH_ANSWER)))
    assert task.expect != "match"
    assert task.expect.warning == "unrelated_dataset"
    assert task.expect.answer == "match"
    bare = load_task(write_task(tmp_path, _doc(id="bare", expect={"warning": "broadcast", "message_any": ["x"]})))
    assert bare.expect != "match"
    assert bare.expect.answer is None


@pytest.mark.parametrize(
    "expect",
    [
        {"error": "SomeError", "message_any": ["x"], "answer": "match"},
        {"warning": "unrelated_dataset", "message_any": ["x"], "answer": "none"},
    ],
    ids=["on-an-error", "unknown-value"],
)
def test_misplaced_answer_rejected(tmp_path: Path, expect: dict[str, Any]):
    path = write_task(tmp_path, _doc(expect=expect), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert "answer" in str(exc.value)


@pytest.mark.parametrize("expect", ["match", WARNING_WITH_ANSWER], ids=["match", "warning-with-answer"])
def test_required_arguments_load(tmp_path: Path, expect: Any):
    task = load_task(write_task(tmp_path, _doc(covers=["Q23"], requires_args=["variables"], expect=expect)))
    assert task.requires_args == ["variables"]


@pytest.mark.parametrize(
    "expect",
    [{"error": "SomeError", "message_any": ["x"]}, {"warning": "broadcast", "message_any": ["x"]}],
    ids=["error", "bare-warning"],
)
def test_required_arguments_need_a_table(tmp_path: Path, expect: dict[str, Any]):
    path = write_task(tmp_path, _doc(requires_args=["variables"], expect=expect), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
    assert "requires_args" in str(exc.value)


def test_suite_derivation_with_memory_and_explore():
    tasks = [
        make_task(id="a", covers=["Q4"]),
        make_task(id="b", covers=["Q2", "Q4"]),
        make_task(id="c", covers=["Q6", "fan_out"]),
        make_task(id="d", covers=["C25"]),
        make_task(id="e", covers=["C26"]),
        Task.model_validate(_jaffle()),
    ]
    assert [t.suite for t in tasks] == ["capability", "combo", "trap", "memory", "explore", "jaffle"]


def test_profile_scoped_xfail_loads(tmp_path: Path):
    xfail = {"issue": "DEV-1951", "reason": "no warning yet", "profiles": ["motley", "motley+python"]}
    task = load_task(write_task(tmp_path, _doc(xfail=xfail)))
    assert task.xfail is not None
    assert task.xfail.profiles == ["motley", "motley+python"]
    assert [task.xfail.applies_to(p) for p in ("motley", "motley+python", "slayer")] == [True, True, False]
    path = write_task(tmp_path, _doc(xfail={**xfail, "profiles": ["motley", "nope"]}), name="bad")
    with pytest.raises(TaskFormatError) as exc:
        load_task(path)
    assert "bad.yaml" in str(exc.value)
