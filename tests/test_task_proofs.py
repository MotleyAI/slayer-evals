"""Task proofs: every reference SLayer query answers its task, every trap's naive SQL misses it."""

import asyncio
import datetime as dt
import os
from pathlib import Path

import pytest
from slayer.core.time_points import SLAYER_NOW
from slayer.storage.yaml_storage import YAMLStorage

from slayer_evals import tasks as tasks_module
from slayer_evals.core import Dataset, Table, Task
from slayer_evals.dataset import BuiltDataset
from slayer_evals.grading import match_tables
from slayer_evals.grading.tables import resolve_column
from slayer_evals.tasks import (
    ProofError,
    ReferenceResult,
    compute_truths,
    load_tasks,
    missing_markers,
    run_naive,
    run_references,
    saved_definitions,
)
from tests.helpers import REPO, make_jaffle_task, make_task

TASKS_DIR = REPO / "tasks"
COUNT_QUERY = {"query": {"population": "orders", "metrics": [{"metric": "count(orders.*)", "alias": "n"}]}}
DEPRECATED = "deprecated_input"


def reference_problems(task: Task, truth: Table, ref: ReferenceResult) -> list[str]:
    """Why `task`'s reference query does not answer it (empty when it does)."""
    return tasks_module.reference_problems(task, truth, ref)


def naive_problems(task: Task, truth: Table, tables: list[Table]) -> list[str]:
    """Why `task`'s naive SQL is not a live trap (empty when every statement misses the truth)."""
    names = [*task.compare.keys, *task.compare.values] or list(truth.columns)
    problems = []
    for k, table in enumerate(tables, start=1):
        unresolved = [n for n in names if resolve_column(n, table.columns)[0] is None]
        if unresolved:
            problems.append(f"{task.id}: naive_sql #{k} has no column for {', '.join(unresolved)}")
        elif match_tables(truth, table, task.compare).ok:
            problems.append(f"{task.id}: naive_sql #{k} returns the truth (dead trap)")
    return problems


def marker_problems(task: Task) -> list[str]:
    return [f"{task.id}: covers {row} but slayer_query has none of its markers" for row in missing_markers(task)]


# The proof machinery on synthetic tasks.


def no_chdir(*_a, **_k):
    raise AssertionError("proofs must not chdir")


def test_reference_query_returns_its_table(built: BuiltDataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # From an unrelated cwd without chdir, the store's trial-relative `bench.duckdb` only resolves if rewritten.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "chdir", no_chdir)
    task = make_task(
        id="count",
        covers=["Q1"],
        truth_sql="select count(*) as n from orders",
        slayer_query=COUNT_QUERY,
        compare={"values": ["n"]},
    )
    truth = compute_truths([task], built.db_path)["count"]
    ref = run_references([task], built.store_dir, built.db_path)["count"]
    assert ref.error is None
    assert ref.table is not None
    assert ref.table.columns == ["n"]
    assert reference_problems(task, truth, ref) == []


def test_reference_error_kind_under_the_tool_error_wrappers(built: BuiltDataset):
    query = {
        "query": {
            "population": "monthly_rev",
            "time_dimensions": [{"field": "monthly_rev.order_date", "granularity": "day"}],
            "metrics": [{"metric": "sum(monthly_rev.rev)", "alias": "v"}],
        }
    }
    task = make_task(
        id="q18",
        covers=["Q18"],
        slayer_query=query,
        compare={},
        expect={"error": "TimeDimensionFieldError", "message_any": ["bucketed"]},
    )
    ref = run_references([task], built.store_dir, built.db_path)["q18"]
    assert ref.table is None
    assert ref.error == "TimeDimensionFieldError"
    assert reference_problems(task, Table(columns=[], rows=[]), ref) == []


def test_reference_warning_kinds(built: BuiltDataset):
    query = {
        "query": {
            "population": "customers",
            "dimensions": ["orders.status"],
            "metrics": [{"metric": "sum(customers.credit)", "alias": "v"}],
        }
    }
    task = make_task(
        id="q9",
        covers=["Q9"],
        slayer_query=query,
        compare={},
        expect={"warning": "associated", "message_any": ["overlap"]},
    )
    ref = run_references([task], built.store_dir, built.db_path)["q9"]
    assert "associated" in ref.warnings
    assert reference_problems(task, Table(columns=[], rows=[]), ref) == []


def test_deprecated_spelling_fails_the_proof(built: BuiltDataset):
    legacy = {"query": {"source_model": "orders", "measures": [{"formula": "count(*)", "name": "n"}]}}
    task = make_task(
        id="legacy",
        covers=["Q1"],
        truth_sql="select count(*) as n from orders",
        slayer_query=legacy,
        compare={"values": ["n"]},
    )
    truth = compute_truths([task], built.db_path)["legacy"]
    ref = run_references([task], built.store_dir, built.db_path)["legacy"]
    assert DEPRECATED in ref.warnings
    assert reference_problems(task, truth, ref) == [
        "legacy: slayer_query uses a deprecated spelling (deprecated_input)"
    ]


LAST_MONTH = {
    "query": {
        "population": "orders",
        "time_dimensions": [{"field": "orders.order_date", "granularity": "month", "date_range": "last month"}],
        "metrics": [{"metric": "count(orders.*)", "alias": "n"}],
    }
}


def test_reference_runs_on_the_task_s_pinned_clock(built: BuiltDataset, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(SLAYER_NOW, "2024-07-04")
    tasks = [
        make_task(id=tid, covers=["Q20"], slayer_query=LAST_MONTH, compare={"values": ["n"]}, now=now)
        for tid, now in (("jan", dt.date(2025, 2, 10)), ("jun", dt.date(2025, 7, 1)), ("host", None))
    ]
    refs = run_references(tasks, built.store_dir, built.db_path)
    months = {tid: [str(r[0])[:7] for r in ref.table.rows] for tid, ref in refs.items() if ref.table is not None}
    # Unpinned runs on the real clock, as in a trial: the host's SLAYER_NOW does not reach it, and today's "last month"
    # is past the data.
    assert months == {"jan": ["2025-01"], "jun": ["2025-06"], "host": []}
    assert os.environ[SLAYER_NOW] == "2024-07-04"


def test_unpinned_reference_leaves_no_clock_behind(built: BuiltDataset, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(SLAYER_NOW, raising=False)
    task = make_task(
        id="jan", covers=["Q20"], slayer_query=LAST_MONTH, compare={"values": ["n"]}, now=dt.date(2025, 2, 10)
    )
    run_references([task], built.store_dir, built.db_path)
    assert SLAYER_NOW not in os.environ


def test_saved_query_with_refinement(built: BuiltDataset):
    query = {"query": "monthly_rev", "refine": {"dimensions": ["orders.status"]}}
    task = make_task(id="q23", covers=["Q23"], slayer_query=query)
    ref = run_references([task], built.store_dir, built.db_path)["q23"]
    assert ref.error is None
    assert ref.table is not None
    assert ref.table.rows


def test_wrong_reference_query_reported(built: BuiltDataset):
    task = make_task(
        id="off-by-one",
        covers=["Q1"],
        truth_sql="select count(*) + 1 as n from orders",
        slayer_query=COUNT_QUERY,
        compare={"values": ["n"]},
    )
    truth = compute_truths([task], built.db_path)["off-by-one"]
    ref = run_references([task], built.store_dir, built.db_path)["off-by-one"]
    problems = reference_problems(task, truth, ref)
    assert problems
    assert "off-by-one" in problems[0]


async def _datasource_path(store_dir: Path) -> str | None:
    ds = await YAMLStorage(base_dir=str(store_dir)).get_datasource("bench")
    return None if ds is None else ds.database


def test_references_leave_the_store_template_alone(built: BuiltDataset):
    before = asyncio.run(_datasource_path(built.store_dir))
    files_before = sorted(p.relative_to(built.store_dir) for p in built.store_dir.rglob("*"))
    run_references([make_task(id="count", slayer_query=COUNT_QUERY, compare={})], built.store_dir, built.db_path)
    assert asyncio.run(_datasource_path(built.store_dir)) == before
    assert before is not None
    assert not Path(before).is_absolute()
    assert sorted(p.relative_to(built.store_dir) for p in built.store_dir.rglob("*")) == files_before


def test_naive_statements_one_table_each(built: BuiltDataset):
    trap = make_task(
        id="trap",
        covers=["Q6", "fan_out"],
        truth_sql="select count(*) as n from orders",
        naive_sql=["select count(*) as n from orders_flat", "select count(*) - 1 as n from orders"],
        compare={"values": ["n"]},
    )
    tables = run_naive([trap], built.db_path)["trap"]
    assert len(tables) == 2
    assert all(t.columns == ["n"] for t in tables)


def test_naive_string_must_be_one_statement(built: BuiltDataset):
    trap = make_task(
        id="two-in-one", covers=["Q6", "fan_out"], naive_sql="select 1 as n; select 2 as n", compare={"values": ["n"]}
    )
    with pytest.raises(ProofError) as exc:
        run_naive([trap], built.db_path)
    assert "two-in-one" in str(exc.value)


def test_dead_trap_detected(built: BuiltDataset):
    sql = "select count(*) as n from orders"
    trap = make_task(id="dead-trap", covers=["Q6", "fan_out"], truth_sql=sql, naive_sql=sql, compare={"values": ["n"]})
    truth = compute_truths([trap], built.db_path)["dead-trap"]
    problems = naive_problems(trap, truth, run_naive([trap], built.db_path)["dead-trap"])
    assert len(problems) == 1
    assert "dead-trap" in problems[0]


def test_naive_columns_must_resolve(built: BuiltDataset):
    trap = make_task(
        id="renamed",
        covers=["Q6", "fan_out"],
        truth_sql="select count(*) as n from orders",
        naive_sql="select count(*) + 1 as total from orders",
        compare={"values": ["n"]},
    )
    truth = compute_truths([trap], built.db_path)["renamed"]
    problems = naive_problems(trap, truth, run_naive([trap], built.db_path)["renamed"])
    assert problems
    assert problems == ["renamed: naive_sql #1 has no column for n"]


def test_failing_naive_sql_names_the_task(built: BuiltDataset):
    trap = make_task(id="broken-trap", covers=["Q6", "fan_out"], naive_sql="select nope from orders")
    with pytest.raises(ProofError) as exc:
        run_naive([trap], built.db_path)
    assert "broken-trap" in str(exc.value)


def test_mislabelled_cover_detected():
    task = make_task(
        id="mislabelled",
        covers=["Q14"],
        slayer_query={"query": {"population": "orders", "metrics": [{"metric": "sum(orders.amount)", "alias": "v"}]}},
    )
    assert missing_markers(task) == ["Q14"]
    problems = marker_problems(task)
    assert len(problems) == 1
    assert "mislabelled" in problems[0]
    assert "Q14" in problems[0]


def test_list_row_without_a_list_construct_detected():
    plain = {"query": {"population": "customers", "metrics": [{"metric": "count(customers.*)", "alias": "n"}]}}
    task = make_task(id="no-list", covers=["Q27"], slayer_query=plain)
    assert missing_markers(task) == ["Q27"]
    assert any("no-list" in p and "Q27" in p for p in marker_problems(task))


@pytest.mark.parametrize(
    "construct",
    [
        {"filters": ["contains_any(customers.tags, ['vip', 'eu'])"]},
        {"filters": ["customers.tags.value = 'vip'"]},
        {"dimensions": [{"field": "length(customers.tags)", "alias": "n_tags"}]},
        {"metrics": [{"metric": "collect(customers.tags.value)", "alias": "tag_set"}]},
    ],
)
def test_list_constructs_are_markers(construct: dict):
    query = {"population": "customers", "metrics": [{"metric": "count(customers.*)", "alias": "n"}], **construct}
    assert missing_markers(make_task(id="listy", covers=["Q27"], slayer_query={"query": query})) == []


def test_markers_found_anywhere_in_the_query():
    query = [
        {
            "name": "ranked",
            "population": "orders",
            "dimensions": ["orders.customer_id"],
            "metrics": [{"metric": "rank(sum(orders.amount))", "alias": "rk"}],
        },
        {"population": "ranked", "dimensions": ["ranked.customer_id"], "filters": ["ranked.rk <= 2"]},
    ]
    assert missing_markers(make_task(id="t", covers=["Q14", "Q8"], slayer_query={"query": query})) == []


def test_inline_extension_or_computed_field_is_the_q16_marker():
    extended = {
        "population": "orders",
        "extensions": [{"dataset": "orders", "metrics": [{"name": "big", "expression": "sum(orders.amount)"}]}],
        "metrics": [{"metric": "big", "alias": "v"}],
    }
    assert missing_markers(make_task(id="ext", covers=["Q16"], slayer_query={"query": extended})) == []
    computed = {
        "population": "orders",
        "dimensions": [{"field": "iif(orders.amount > 100, 'big', 'small')", "alias": "size"}],
        "metrics": [{"metric": "count(orders.*)", "alias": "n"}],
    }
    assert missing_markers(make_task(id="computed", covers=["Q16"], slayer_query={"query": computed})) == []
    legacy = {"source_model": {"source_name": "orders", "columns": []}, "measures": ["count(*)"]}
    assert missing_markers(make_task(id="legacy", covers=["Q16"], slayer_query={"query": legacy})) == ["Q16"]


def test_saved_definitions(built: BuiltDataset):
    names = saved_definitions(built.store_dir)
    assert "monthly_rev" in names
    assert "aov" in names
    assert "orders" not in names


# Proofs of the newer task kinds.

N_TRUTH = Table(columns=["n"], rows=[[5]])
WARNED = {"warning": "unrelated_dataset", "message_any": ["overall"], "answer": "match"}


def _counted(**kw) -> Task:
    return make_task(id="counted", covers=["Q26"], slayer_query=COUNT_QUERY, compare={"values": ["n"]}, **kw)


def test_answer_with_a_warning_proven_on_both():
    task = _counted(expect=WARNED)
    right, wrong = Table(columns=["n"], rows=[[5]]), Table(columns=["n"], rows=[[6]])
    assert reference_problems(task, N_TRUTH, ReferenceResult(table=right, warnings=["unrelated_dataset"])) == []
    for ref in (
        ReferenceResult(table=right),
        ReferenceResult(table=right, warnings=["broadcast"]),
        ReferenceResult(table=wrong, warnings=["unrelated_dataset"]),
        ReferenceResult(error="SomeError"),
    ):
        problems = reference_problems(task, N_TRUTH, ref)
        assert problems, ref
        assert all("counted" in p for p in problems)


def test_bare_warning_task_needs_no_matching_answer():
    task = _counted(expect={"warning": "unrelated_dataset", "message_any": ["overall"]})
    ref = ReferenceResult(table=Table(columns=["n"], rows=[[6]]), warnings=["unrelated_dataset"])
    assert reference_problems(task, N_TRUTH, ref) == []


@pytest.mark.parametrize("variables", [None, {}, "", []])
def test_reference_lacking_a_required_argument(variables):
    query = dict(COUNT_QUERY) if variables is None else {**COUNT_QUERY, "variables": variables}
    task = make_task(
        id="needs-vars", covers=["Q23"], slayer_query=query, compare={"values": ["n"]}, requires_args=["variables"]
    )
    problems = reference_problems(task, N_TRUTH, ReferenceResult(table=N_TRUTH))
    assert len(problems) == 1
    assert "needs-vars" in problems[0]
    assert "variables" in problems[0]


def test_reference_passing_its_required_argument():
    query = {**COUNT_QUERY, "variables": {"tier": "gold"}}
    task = make_task(
        id="has-vars", covers=["Q23"], slayer_query=query, compare={"values": ["n"]}, requires_args=["variables"]
    )
    assert reference_problems(task, N_TRUTH, ReferenceResult(table=N_TRUTH)) == []


def test_truncated_reference_result_fails():
    task = _counted()
    problems = reference_problems(task, N_TRUTH, ReferenceResult(table=N_TRUTH, warnings=["truncated"]))
    assert len(problems) == 1
    assert "counted" in problems[0]
    assert "truncated" in problems[0]


MANY_ROWS = {
    "id": "many",
    "covers": ["Q8"],
    "truth_sql": "select id from orders where id <= 25",
    "compare": {"keys": ["id"]},
    "many_rows": True,
}
FIRST_ORDERS = {"population": "orders", "dimensions": ["orders.id"], "filters": ["orders.id <= 25"]}


def test_many_rows_reference_needs_a_limit(built: BuiltDataset):
    unlimited = make_task(**MANY_ROWS, slayer_query={"query": FIRST_ORDERS})
    truth = compute_truths([unlimited], built.db_path)["many"]
    assert len(truth.rows) == 25
    ref = run_references([unlimited], built.store_dir, built.db_path)["many"]
    problems = reference_problems(unlimited, truth, ref)
    assert problems
    assert all("many" in p for p in problems)
    limited = make_task(**MANY_ROWS, slayer_query={"query": {**FIRST_ORDERS, "limit": 100}})
    ref = run_references([limited], built.store_dir, built.db_path)["many"]
    assert reference_problems(limited, truth, ref) == []


def test_reference_reads_the_second_datasource(built: BuiltDataset):
    count = {"population": "shipments", "metrics": [{"metric": "count(shipments.*)", "alias": "n"}]}
    tasks = [
        make_task(
            id=f"shipments-{source}",
            covers=["Q8"],
            truth_sql=f"select count(*) as n from {schema}.shipments",
            slayer_query={"query": count, "data_source": source},
            compare={"values": ["n"]},
        )
        for source, schema in (("archive", "archive"), ("bench", "main"))
    ]
    truths = compute_truths(tasks, built.db_path)
    refs = run_references(tasks, built.store_dir, built.db_path)
    for task in tasks:
        assert refs[task.id].error is None, (task.id, refs[task.id].error)
        assert reference_problems(task, truths[task.id], refs[task.id]) == []


async def _datasource_paths(store_dir: Path) -> dict[str, str | None]:
    storage = YAMLStorage(base_dir=str(store_dir))
    out: dict[str, str | None] = {}
    for name in await storage.list_datasources():
        ds = await storage.get_datasource(name)
        out[name] = None if ds is None else ds.database
    return out


def test_references_leave_every_datasource_of_the_template_alone(built: BuiltDataset):
    before = asyncio.run(_datasource_paths(built.store_dir))
    assert set(before) == {"bench", "archive"}
    run_references([make_task(id="count", slayer_query=COUNT_QUERY, compare={})], built.store_dir, built.db_path)
    assert asyncio.run(_datasource_paths(built.store_dir)) == before
    assert all(path is not None and not Path(path).is_absolute() for path in before.values())


def test_memory_task_whose_rule_changes_nothing_detected(built: BuiltDataset):
    sql = "select count(*) as n from orders"
    dead = make_task(id="dead-rule", covers=["C25"], truth_sql=sql, naive_sql=sql, compare={"values": ["n"]})
    truth = compute_truths([dead], built.db_path)["dead-rule"]
    problems = naive_problems(dead, truth, run_naive([dead], built.db_path)["dead-rule"])
    assert len(problems) == 1
    assert "dead-rule" in problems[0]
    live = dead.model_copy(update={"id": "live-rule", "naive_sql": "select count(*) + 1 as n from orders"})
    assert naive_problems(live, truth, run_naive([live], built.db_path)["live-rule"]) == []


def _lookup(tid: str, kind: str, reference: str) -> Task:
    return make_task(id=tid, covers=["C26"], lookup={"kind": kind, "reference": reference})


@pytest.mark.parametrize(
    "kind, reference",
    [("field", "customers.credit"), ("dataset", "orders"), ("metric", "orders.aov"), ("dataset", "shipments")],
)
def test_lookup_reference_proven(built: BuiltDataset, kind: str, reference: str):
    assert tasks_module.lookup_problems([_lookup("e-ok", kind, reference)], built.store_dir, built.db_path) == []


@pytest.mark.parametrize(
    "kind, reference",
    [
        ("field", "customers.credet"),
        ("field", "custommers.credit"),
        ("dataset", "ordrs"),
        ("metric", "orders.amount"),
        ("metric", "orders.nope"),
        ("field", "orders.aov"),
    ],
    ids=["no-field", "no-dataset-of-field", "no-dataset", "field-not-metric", "no-metric", "metric-not-field"],
)
def test_lookup_reference_missing_from_the_store(built: BuiltDataset, kind: str, reference: str):
    problems = tasks_module.lookup_problems([_lookup("e-bad", kind, reference)], built.store_dir, built.db_path)
    assert len(problems) == 1
    assert "e-bad" in problems[0]
    assert reference in problems[0]


@pytest.mark.parametrize("kind, reference", [("dataset", "monthly_rev"), ("field", "monthly_rev.rev")])
def test_lookup_reference_absent_from_the_database(built: BuiltDataset, kind: str, reference: str):
    problems = tasks_module.lookup_problems([_lookup("e-saved", kind, reference)], built.store_dir, built.db_path)
    assert len(problems) == 1
    assert "e-saved" in problems[0]


def test_lookup_problems_cover_every_task(built: BuiltDataset):
    tasks = [_lookup("e-one", "dataset", "ordrs"), _lookup("e-two", "dataset", "orders"), make_task(id="q")]
    problems = tasks_module.lookup_problems(tasks, built.store_dir, built.db_path)
    assert len(problems) == 1
    assert "e-one" in problems[0]


def test_lookups_have_no_reference_query(built: BuiltDataset):
    tasks = [make_task(id="count", slayer_query=COUNT_QUERY, compare={}), _lookup("e-one", "dataset", "orders")]
    assert set(run_references(tasks, built.store_dir, built.db_path)) == {"count"}


def _query(**parts) -> dict:
    return {"query": {"population": "orders", "metrics": [{"metric": "count(orders.*)", "alias": "n"}], **parts}}


NEW_MARKERS = [
    ("Q14", _query(metrics=[{"metric": "consecutive_periods(count(orders.*) > 0)", "alias": "streak"}])),
    ("Q17", _query(metrics=[{"metric": "orders.period_share", "alias": "share"}])),
    ("Q23", {"query": "tier_revenue", "variables": {"tier": "gold"}}),
    ("Q29", {"sql": "select c.name from customers c join returns r on r.customer_id = c.id"}),
    ("Q29", _query(population={"dataset": "customers", "alias": "c", "joins": [{"dataset": "returns", "alias": "r"}]})),
    ("Q30", _query(time_zone="America/Los_Angeles")),
    ("Q30", _query(filters=["cast(events.event_ts as TIME) >= TIME '09:15'"])),
    ("C14", _query(time_dimensions=[{"field": "orders.order_date", "granularity": "fiscal_year"}])),
    ("C14", _query(time_dimensions=[{"field": "events.event_ts", "granularity": "quarter_hour"}])),
    ("C19", _query(population="time_spine")),
    ("C20", _query(population={"dataset": "time_spine", "alias": "s"})),
]


@pytest.mark.parametrize("row, query", NEW_MARKERS)
def test_markers_of_the_new_rows(row: str, query: dict):
    assert missing_markers(make_task(id="marked", covers=[row], slayer_query=query)) == []


@pytest.mark.parametrize("row", ["Q29", "Q30", "C14", "C19", "C20"])
def test_new_row_without_its_marker_detected(row: str):
    task = make_task(id="unmarked", covers=[row], slayer_query=_query(dimensions=["orders.joined_at"]))
    assert missing_markers(task) == [row]
    assert any("unmarked" in p and row in p for p in marker_problems(task))


@pytest.mark.parametrize("row", ["C17", "C21", "C25"])
def test_rows_without_markers(row: str):
    assert missing_markers(make_task(id="free", covers=[row], slayer_query=_query())) == []


def test_lookup_has_no_markers():
    assert missing_markers(make_task(id="e", covers=["C26"])) == []


def test_saved_definitions_of_the_newer_tasks(built: BuiltDataset):
    names = saved_definitions(built.store_dir)
    assert {"aov", "period_share", "monthly_rev", "tier_revenue"} <= names
    assert "shipments" not in names


# The proof machinery on the Jaffle store.


def test_reference_query_on_the_jaffle_store(
    built_jaffle: BuiltDataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "chdir", no_chdir)
    task = make_jaffle_task(
        id="j-stores",
        truth_sql="select count(*) as n from stores",
        slayer_query={"query": {"population": "stores", "metrics": [{"metric": "count(stores.*)", "alias": "n"}]}},
        compare={"values": ["n"]},
    )
    truth = compute_truths([task], built_jaffle.db_path)["j-stores"]
    assert truth.rows == [[6]]
    ref = run_references([task], built_jaffle.store_dir, built_jaffle.db_path)["j-stores"]
    assert ref.error is None
    assert reference_problems(task, truth, ref) == []


def test_saved_definitions_of_the_jaffle_store(built_jaffle: BuiltDataset, built: BuiltDataset):
    jaffle = saved_definitions(built_jaffle.store_dir, dataset="jaffle")
    assert {"net_sales", "order_count", "line_sales"} <= jaffle
    assert "monthly_rev" not in jaffle
    assert "net_sales" not in saved_definitions(built.store_dir)


# The committed task set, each task on its own dataset.


@pytest.fixture(scope="module")
def committed() -> list[Task]:
    return load_tasks(TASKS_DIR)


@pytest.fixture(scope="module")
def datasets(built: BuiltDataset, built_jaffle: BuiltDataset) -> dict[Dataset, BuiltDataset]:
    return {"bench": built, "jaffle": built_jaffle}


def by_dataset(tasks: list[Task]) -> dict[Dataset, list[Task]]:
    out: dict[Dataset, list[Task]] = {}
    for t in tasks:
        out.setdefault(t.dataset, []).append(t)
    return out


@pytest.fixture(scope="module")
def truths(committed: list[Task], datasets: dict[Dataset, BuiltDataset]) -> dict[str, Table]:
    out: dict[str, Table] = {}
    for dataset, tasks in by_dataset(committed).items():
        out |= compute_truths(tasks, datasets[dataset].db_path)
    return out


def test_committed_set_spans_both_datasets(committed: list[Task]):
    assert set(by_dataset(committed)) == {"bench", "jaffle"}


def test_reference_query_answers_every_question(
    committed: list[Task], truths: dict[str, Table], datasets: dict[Dataset, BuiltDataset]
):
    questions = [t for t in committed if t.lookup is None]
    refs: dict[str, ReferenceResult] = {}
    for dataset, tasks in by_dataset(questions).items():
        refs |= run_references(tasks, datasets[dataset].store_dir, datasets[dataset].db_path)
    assert set(refs) == set(truths) == {t.id for t in questions}
    problems = [p for t in questions for p in reference_problems(t, truths[t.id], refs[t.id])]
    assert problems == []


def test_every_trap_and_memory_rule_is_live(committed: list[Task], truths: dict[str, Table], built: BuiltDataset):
    naive_tasks = [t for t in committed if t.suite in ("trap", "memory")]
    assert {t.suite for t in naive_tasks} == {"trap", "memory"}
    naive = run_naive(naive_tasks, built.db_path)
    assert all(naive[t.id] for t in naive_tasks)
    problems = [p for t in naive_tasks for p in naive_problems(t, truths[t.id], naive[t.id])]
    assert problems == []


def test_every_lookup_names_an_entity_of_its_store(committed: list[Task], built: BuiltDataset):
    lookups = [t for t in committed if t.lookup is not None]
    assert len(lookups) == 3
    assert tasks_module.lookup_problems(lookups, built.store_dir, built.db_path) == []


def test_covered_rows_have_their_markers(committed: list[Task]):
    assert [p for t in committed for p in marker_problems(t)] == []


def test_saved_definitions_exist(committed: list[Task], datasets: dict[Dataset, BuiltDataset]):
    unknown = []
    for dataset, tasks in by_dataset(committed).items():
        names = saved_definitions(datasets[dataset].store_dir, dataset=dataset)
        unknown += [f"{t.id}: {n}" for t in tasks for n in t.uses_saved if n not in names]
    assert unknown == []
