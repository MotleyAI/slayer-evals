"""Suite checks: unit cases for each check, then the checks over the committed task set."""

import datetime as dt
import json
from collections import Counter
from pathlib import Path

import pytest

from slayer_evals import tasks as tasks_module
from slayer_evals.core import COVERED_ROWS, PITFALLS, Dataset, Table, Task
from slayer_evals.dataset import BuiltDataset
from slayer_evals.tasks import (
    PROMPT_DENY_LIST,
    ROW_MARKERS,
    check_coverage,
    check_layout,
    check_prompts,
    check_snapshots,
    check_truth_sizes,
    compute_truths,
    load_tasks,
)
from slayer_evals.tasks import (
    SUITE_DIRS as TASK_SUITE_DIRS,
)
from tests.helpers import REPO, make_jaffle_task, make_task, write_task

TASKS_DIR = REPO / "tasks"
REFUSAL = {"error": "TimeDimensionFieldError", "message_any": ["bucket"]}
SUITE_DIRS = {
    "capability": "capability",
    "combo": "combo",
    "trap": "traps",
    "jaffle": "jaffle",
    "memory": "memory",
    "explore": "explore",
}
NEW_PITFALLS = ("utc_bucketing", "missing_inner_periods", "additive_over_time")
MOTLEY_PROFILES = ["motley", "motley+python"]


def _full_set() -> list[Task]:
    tasks = [make_task(id=f"t-{r}", covers=[r]) for r in COVERED_ROWS]
    tasks.append(make_task(id="t-Q9-warn", covers=["Q9"], expect={"warning": "broadcast", "message_any": ["x"]}))
    tasks.append(make_task(id="t-Q18-err", covers=["Q18"], expect=REFUSAL))
    # Twelve traps, one of them for each pitfall kind that must have its own.
    kinds = [*PITFALLS[:9], *NEW_PITFALLS]
    tasks += [make_task(id=f"trap-{k}", covers=["Q6", kind]) for k, kind in enumerate(kinds)]
    tasks.append(make_task(id="combo-3a", covers=["Q6", "Q12", "Q1"]))
    tasks.append(make_task(id="combo-3b", covers=["Q16", "Q2", "Q4"]))
    return tasks


def test_coverage_ok():
    assert check_coverage(_full_set()) == []


def test_jaffle_tasks_outside_coverage():
    jaffle = [make_jaffle_task(id=f"j-{k}") for k in range(30)]
    assert check_coverage(_full_set() + jaffle) == []
    gappy = [t for t in _full_set() if "Q7" not in t.covers and t.id not in ("trap-0", "combo-3b")]
    assert check_coverage(gappy + jaffle) == check_coverage(gappy)
    assert check_coverage(gappy)


def test_suite_dirs():
    assert TASK_SUITE_DIRS == SUITE_DIRS


def test_coverage_missing_row():
    problems = check_coverage([t for t in _full_set() if "Q7" not in t.covers])
    assert any("Q7" in p for p in problems)


def test_coverage_missing_list_row():
    problems = check_coverage([t for t in _full_set() if "Q27" not in t.covers])
    assert any("Q27" in p for p in problems)


def test_row_covered_only_by_a_combo_counts():
    tasks = [t for t in _full_set() if t.id != "t-Q12"]
    assert check_coverage(tasks) == []


def test_coverage_needs_refusal_tasks():
    problems = check_coverage([t for t in _full_set() if t.id != "t-Q18-err"])
    assert any("Q18" in p for p in problems)


def test_coverage_needs_twelve_traps():
    problems = check_coverage([t for t in _full_set() if t.id != "trap-0"])
    assert any("trap" in p for p in problems)


def test_coverage_needs_two_three_row_tasks():
    problems = check_coverage([t for t in _full_set() if t.id != "combo-3b"])
    assert any("three" in p or "3" in p for p in problems)


def test_deny_list_covers_spec_keywords():
    spec = (
        "partition_by",
        "time_shift",
        "cumsum",
        "window=",
        "rank(",
        "refine",
        "source_model",
        "multi-stage",
        "join",
        "duplicate",
        "double count",
        "fan-out",
        "chasm",
        "null",
        "not in",
        "counted once",
        "count each",
        "contains(",
        "contains_any",
        "contains_all",
        "length(",
        "collect(",
        "unnest",
    )
    for kw in spec:
        assert kw in PROMPT_DENY_LIST, kw


def test_leaky_prompt_detected():
    leaky = make_task(id="leaky", prompt="Use partition_by to get the region total per city.")
    problems = check_prompts([leaky, make_task(id="clean")])
    assert len(problems) == 1
    assert "leaky" in problems[0]
    assert "partition_by" in problems[0]


def test_date_sentence_passes_the_deny_list():
    pinned = make_task(id="pinned", covers=["Q20"], now=dt.date(2026, 1, 15))
    assert pinned.agent_prompt.startswith("Today is Thursday, 15 January 2026. ")
    assert check_prompts([pinned]) == []


@pytest.mark.parametrize(
    "prompt, keyword",
    [
        ("Join orders to customers and sum the amounts.", "join"),
        ("Revenue per region, ignoring NULL regions.", "null"),
        ("Count each customer once per region.", "count each"),
        ("Customers whose id is NOT IN the returns list.", "not in"),
        ("Watch out for the chasm between orders and returns.", "chasm"),
        ("Make sure nothing is counted once too often.", "counted once"),
        ("Rank(revenue) per region.", "rank("),
    ],
)
def test_pitfall_hints_detected(prompt: str, keyword: str):
    problems = check_prompts([make_task(id="hinty", prompt=prompt)])
    assert any("hinty" in p and keyword in p for p in problems), problems


@pytest.mark.parametrize(
    "prompt, keyword",
    [
        ("Customers where contains(tags, 'vip').", "contains("),
        ("Customers where contains_any of vip and eu holds.", "contains_any"),
        ("Customers passing contains_all for vip and eu.", "contains_all"),
        ("Customers grouped by length(tags).", "length("),
        ("Collect(tags) for every region.", "collect("),
        ("Unnest the tags and count the customers.", "unnest"),
    ],
)
def test_list_syntax_detected(prompt: str, keyword: str):
    problems = check_prompts([make_task(id="listy", prompt=prompt)])
    assert any("listy" in p and keyword in p for p in problems), problems


def test_list_words_in_prose_pass():
    prose = make_task(
        id="prose", prompt="Customers whose tag list contains vip, by length of stay, collected per region."
    )
    assert check_prompts([prose]) == []


@pytest.mark.parametrize(
    "prompt",
    [
        "Revenue of the adjoining regions.",
        "Revenue per region, nullified orders included.",
        "Revenue for orders not included in a campaign.",
        "Customers of Frank's shop, ranked by name.",
        "Revenue of each customer, counting returns.",
    ],
)
def test_embedded_words_pass(prompt: str):
    assert check_prompts([make_task(id="clean", prompt=prompt)]) == []


def test_truth_size_limit():
    small = Table(columns=["x"], rows=[[i] for i in range(20)])
    big = Table(columns=["x"], rows=[[i] for i in range(21)])
    assert check_truth_sizes({"small": small}) == []
    problems = check_truth_sizes({"small": small, "big": big})
    assert len(problems) == 1
    assert "big" in problems[0]


def _layout(tmp_path: Path, placements: dict[str, tuple[str, list[str]]]) -> Path:
    """Task files by id: (folder, covers); empty covers makes a `jaffle` task."""
    for tid, (folder, covers) in placements.items():
        d = tmp_path / folder / tid
        d.mkdir(parents=True)
        task = make_task(id=tid, covers=covers) if covers else make_jaffle_task(id=tid)
        doc = task.model_dump(exclude_none=True, exclude_defaults=True)
        write_task(d, {"id": tid, **doc})
    return tmp_path


def test_layout_ok(tmp_path: Path):
    root = _layout(
        tmp_path,
        {"a": ("capability", ["Q4"]), "b": ("combo", ["Q2", "Q4"]), "c": ("traps", ["Q6", "fan_out"])},
    )
    assert check_layout(root) == []


def test_misplaced_file(tmp_path: Path):
    root = _layout(tmp_path, {"a": ("capability", ["Q4"]), "c": ("combo", ["Q6", "fan_out"])})
    problems = check_layout(root)
    assert len(problems) == 1
    assert "c.yaml" in problems[0]


def test_layout_with_jaffle_ok(tmp_path: Path):
    root = _layout(tmp_path, {"a": ("capability", ["Q4"]), "j": ("jaffle", [])})
    assert check_layout(root) == []


@pytest.mark.parametrize("folder", ["capability", "combo", "traps"])
def test_misplaced_jaffle_file(tmp_path: Path, folder: str):
    root = _layout(tmp_path, {"j": (folder, [])})
    problems = check_layout(root)
    assert len(problems) == 1
    assert "j.yaml" in problems[0]


def test_bench_task_under_jaffle_misplaced(tmp_path: Path):
    root = _layout(tmp_path, {"a": ("jaffle", ["Q4"])})
    assert any("a.yaml" in p for p in check_layout(root))


def test_task_outside_a_suite_folder(tmp_path: Path):
    root = _layout(tmp_path, {"a": ("q04", ["Q4"])})
    assert any("a.yaml" in p for p in check_layout(root))


def test_row_markers():
    assert "partition_by" in ROW_MARKERS["Q2"]
    assert "partition_by" in ROW_MARKERS["Q3"]
    assert {"time_shift", "cumsum", "change"} <= set(ROW_MARKERS["Q4"])
    assert "window=" in ROW_MARKERS["Q11"]
    assert "rank(" in ROW_MARKERS["Q14"]
    assert ROW_MARKERS["Q16"] == ("extensions", "iif(")
    assert set(ROW_MARKERS["Q27"]) == {"contains", ".value", "length(", "collect("}
    assert not ROW_MARKERS.get("Q26")
    assert set(ROW_MARKERS) <= set(COVERED_ROWS)
    for row in ("Q8", "Q9", "Q10", "Q18", "Q25"):
        assert not ROW_MARKERS.get(row), row


# Rows and pitfalls of the 2.2 to 2.5 capabilities.


@pytest.mark.parametrize("row", ["Q29", "Q30", "C14", "C17", "C19", "C20", "C21", "C25", "C26"])
def test_coverage_missing_new_row(row: str):
    problems = check_coverage([t for t in _full_set() if row not in t.covers])
    assert any(row in p for p in problems)


@pytest.mark.parametrize("kind", ["utc_bucketing", "missing_inner_periods", "additive_over_time"])
def test_coverage_needs_a_trap_for_each_new_pitfall(kind: str):
    without = [t for t in _full_set() if kind not in t.covers]
    spare = make_task(id="spare-trap", covers=["Q6", "fan_out"])
    problems = check_coverage([*without, spare])
    assert len(problems) == 1
    assert kind in problems[0]


@pytest.mark.parametrize("row", ["Q28", "Q31"])
def test_rows_left_out_have_no_marker(row: str):
    assert row not in ROW_MARKERS
    assert row not in COVERED_ROWS


def test_row_markers_of_the_new_rows():
    assert {"rank(", "consecutive_periods"} <= set(ROW_MARKERS["Q14"])
    assert set(ROW_MARKERS["Q17"]) == {"aov", "period_share"}
    assert set(ROW_MARKERS["Q23"]) == {"refine", "variables"}
    assert {"fiscal_year", "quarter_hour"} <= set(ROW_MARKERS["C14"])
    assert "time_spine" in ROW_MARKERS["C19"]
    assert "time_spine" in ROW_MARKERS["C20"]
    for row in ("Q29", "Q30"):
        assert ROW_MARKERS.get(row), row
    for row in ("C17", "C21", "C25", "C26"):
        assert not ROW_MARKERS.get(row), row


def test_layout_of_memory_and_explore(tmp_path: Path):
    root = _layout(tmp_path, {"m": ("memory", ["C25"]), "e": ("explore", ["C26"]), "a": ("capability", ["Q4"])})
    assert check_layout(root) == []


@pytest.mark.parametrize(
    "folder, covers",
    [("capability", ["C25"]), ("combo", ["C25", "Q5"]), ("capability", ["C26"]), ("memory", ["C26"])],
)
def test_misplaced_memory_or_explore_file(tmp_path: Path, folder: str, covers: list[str]):
    problems = check_layout(_layout(tmp_path, {"x": (folder, covers)}))
    assert len(problems) == 1
    assert "x.yaml" in problems[0]


# Truth sizes.


def _rows(n: int) -> Table:
    return Table(columns=["x"], rows=[[i] for i in range(n)])


def test_truth_size_of_a_many_rows_task():
    truths = {"plain": _rows(25), "many": _rows(25), "few": _rows(12), "huge": _rows(1001), "edge": _rows(1000)}
    problems = check_truth_sizes(truths, exempt=["many", "few", "huge", "edge"])
    assert len(problems) == 3
    assert [next(tid for tid in truths if f"task {tid}:" in p) for p in problems] == ["few", "huge", "plain"]
    assert check_truth_sizes({"many": _rows(21)}, exempt=["many"]) == []
    assert check_truth_sizes({"many": _rows(20)}, exempt=["many"])


# The hold-out split.


def _suite_of(n: int, held: int, covers: list[str], prefix: str) -> list[Task]:
    return [make_task(id=f"{prefix}-{k}", covers=covers, holdout=k < held) for k in range(n)]


def test_balanced_split_passes():
    tasks = _suite_of(6, 2, ["Q4"], "cap") + _suite_of(3, 1, ["C25"], "mem")
    assert tasks_module.check_holdout(tasks) == []


@pytest.mark.parametrize("held", [1, 3])
def test_unbalanced_suite_detected(held: int):
    tasks = _suite_of(6, held, ["Q4"], "cap") + _suite_of(3, 1, ["C25"], "mem")
    problems = tasks_module.check_holdout(tasks)
    assert len(problems) == 1
    assert "capability" in problems[0]
    assert str(held) in problems[0]
    assert "2" in problems[0]


def test_every_unbalanced_suite_is_named():
    tasks = _suite_of(6, 0, ["Q4"], "cap") + _suite_of(3, 2, ["C26"], "exp") + _suite_of(3, 1, ["Q2", "Q4"], "combo")
    problems = tasks_module.check_holdout(tasks)
    assert len(problems) == 2
    assert any("capability" in p for p in problems)
    assert any("explore" in p for p in problems)


@pytest.mark.parametrize("n, held", [(1, 0), (2, 1), (4, 1), (5, 2), (28, 9), (26, 9), (45, 15)])
def test_hold_out_share_is_a_third_rounded(n: int, held: int):
    assert tasks_module.check_holdout(_suite_of(n, held, ["Q4"], "cap")) == []
    assert tasks_module.check_holdout(_suite_of(n, held + 1, ["Q4"], "cap"))


def test_jaffle_tasks_are_split_too():
    jaffle = [make_jaffle_task(id=f"j-{k}", holdout=k < 2) for k in range(6)]
    assert tasks_module.check_holdout(jaffle) == []
    assert any("jaffle" in p for p in tasks_module.check_holdout(jaffle[2:]))


# Terms private to a memory or explore task, and explore prompts.


def _private_set() -> list[Task]:
    return [
        make_task(id="m-active", covers=["C25"], prompt="How many active customers did we have in 2025?"),
        make_task(id="e-balance", covers=["C26"], prompt="Which field holds the money an account held at month end?"),
        make_task(id="plain", prompt="Revenue per region in 2025."),
    ]


PRIVATE = {"m-active": ["active customer"], "e-balance": ["account held"]}


def test_private_terms_pass():
    assert tasks_module.check_private_terms(_private_set(), PRIVATE) == []


def test_private_term_in_another_prompt_detected():
    leak = make_task(id="leak", prompt="Revenue of Active Customers per region.")
    problems = tasks_module.check_private_terms([*_private_set(), leak], PRIVATE)
    assert len(problems) == 1
    assert "leak" in problems[0]
    assert "active customer" in problems[0]


def test_private_term_missing_from_its_own_prompt_detected():
    problems = tasks_module.check_private_terms(_private_set(), {**PRIVATE, "m-active": ["churned customer"]})
    assert len(problems) == 1
    assert "m-active" in problems[0]


def test_memory_or_explore_task_without_a_private_term_detected():
    problems = tasks_module.check_private_terms(_private_set(), {"m-active": ["active customer"]})
    assert len(problems) == 1
    assert "e-balance" in problems[0]


@pytest.mark.parametrize(
    "prompt",
    [
        "Which field is accounts.balance?",
        "Which field holds an account's balance?",
        "Which field holds an account's Balance at month end?",
    ],
)
def test_explore_prompt_giving_the_name_away_detected(prompt: str):
    problems = tasks_module.check_explore_prompts([make_task(id="e-leaky", covers=["C26"], prompt=prompt)])
    assert len(problems) == 1
    assert "e-leaky" in problems[0]


def test_explore_prompt_in_business_words_passes():
    dataset = make_task(
        id="e-dataset",
        covers=["C26"],
        prompt="Which dataset records what each account held over time?",
        lookup={"kind": "dataset", "reference": "account_balances"},
    )
    field = make_task(id="e-field", covers=["C26"], prompt="Which field holds what an account held at month end?")
    assert tasks_module.check_explore_prompts([dataset, field, make_task(id="plain")]) == []
    named = dataset.model_copy(update={"prompt": "Which dataset is account_balances?"})
    assert tasks_module.check_explore_prompts([named])


# The committed task set.

COMBOS = [
    {"Q2", "Q4"},
    {"Q14", "Q2"},
    {"Q5", "Q2"},
    {"Q17", "Q4"},
    {"Q6", "Q14"},
    {"Q21", "Q2"},
    {"Q23", "Q4"},
    {"Q13", "Q4"},
    {"Q6", "Q12", "Q1"},
    {"Q24", "Q2", "Q20"},
    {"Q16", "Q2", "Q4"},
    {"Q27", "Q2"},
    {"Q27", "Q4"},
    {"Q27", "Q14", "Q15"},
    {"Q27", "Q6"},
]
TRAPS = Counter(
    {
        "fan_out": 2,
        "count_after_join": 1,
        "chasm": 1,
        "bridge": 1,
        "non_unique_key": 1,
        "outer_join_filter": 1,
        "not_in_null": 1,
        "count_outer_join": 1,
        "filtered_total": 1,
        "distinct_reagg": 1,
        "missing_periods": 1,
        "filter_before_window": 2,
        "rows_window_gap": 1,
        "timestamp_bounds": 1,
        "avg_of_avgs": 1,
        "count_after_unnest": 1,
        "unnest_fan_out": 1,
        "null_element": 1,
        "same_element_and": 1,
    }
)
LIST_TASKS = {
    "q27-vip-customers": ["Q27"],
    "q27-vip-and-eu": ["Q27"],
    "q27-vip-or-partner": ["Q27"],
    "q27-customers-per-tag": ["Q27"],
    "q27-region-distinct-tags": ["Q27"],
    "q27-region-tag-set": ["Q27"],
    "q27-tag-count-groups": ["Q27"],
    "q27-category-ratings": ["Q27"],
    "q26-events-per-customer": ["Q26"],
    "c-vip-region-share": ["Q27", "Q2"],
    "c-vip-monthly-change": ["Q27", "Q4"],
    "c-top-customers-per-tag": ["Q27", "Q14", "Q15"],
    "c-tier-credit-tags": ["Q27", "Q6"],
    "t-vip-per-tier": ["Q27", "count_after_unnest"],
    "t-tagged-credit": ["Q27", "unnest_fan_out"],
    "t-without-vip": ["Q27", "null_element"],
    "t-vip-and-eu-region": ["Q27", "same_element_and"],
}


@pytest.fixture(scope="module")
def committed() -> list[Task]:
    return load_tasks(TASKS_DIR)


def test_committed_coverage(committed: list[Task]):
    assert check_coverage(committed) == []


def test_committed_layout():
    assert check_layout(TASKS_DIR) == []


def test_committed_prompts_neutral(committed: list[Task]):
    assert check_prompts(committed) == []


def test_committed_snapshots_and_sizes(committed: list[Task], built: BuiltDataset, built_jaffle: BuiltDataset):
    dbs: dict[Dataset, Path] = {"bench": built.db_path, "jaffle": built_jaffle.db_path}
    truths: dict[str, Table] = {}
    for dataset, db in dbs.items():
        truths |= compute_truths([t for t in committed if t.dataset == dataset], db)
    assert set(truths) == {t.id for t in committed if t.lookup is None}
    check_snapshots(truths, TASKS_DIR / "truth")
    assert check_truth_sizes(truths, exempt=[t.id for t in committed if t.many_rows]) == []


def test_committed_coverage_counts_bench_tasks_only(committed: list[Task]):
    bench = [t for t in committed if t.dataset == "bench"]
    assert len(bench) < len(committed)
    assert check_coverage(bench) == []


def test_relative_date_task_pins_now(committed: list[Task]):
    relative = [t for t in committed if "Q20" in t.covers and t.suite == "capability" and t.now is not None]
    assert relative, "Q20 needs a relative-date task with a pinned clock"
    # Motley's backend clock cannot be pinned yet; every other profile must run them.
    assert all(t.xfail is None or sorted(t.xfail.profiles) == MOTLEY_PROFILES for t in relative)


def test_last_three_months_runs_on_its_pinned_clock(committed: list[Task]):
    (q20,) = [t for t in committed if t.id == "q20-last-three-months"]
    assert q20.now == dt.date(2026, 1, 15)
    assert q20.xfail is not None
    assert q20.xfail.issue == "DEV-2803"
    assert sorted(q20.xfail.profiles) == MOTLEY_PROFILES
    # A relative range: the reference names no absolute month.
    assert "2025" not in json.dumps(q20.slayer_query)


def test_tag_count_groups_has_no_xfail(committed: list[Task]):
    (q27,) = [t for t in committed if t.id == "q27-tag-count-groups"]
    assert q27.xfail is None


def test_day_of_monthly_expects_the_2x_error_kind(committed: list[Task]):
    (q18,) = [t for t in committed if t.id == "q18-day-of-monthly"]
    assert q18.expect != "match"
    assert q18.expect.kinds == ["TimeDimensionFieldError"]


def test_committed_capability_tasks_kept(committed: list[Task]):
    capability = {t.id for t in committed if t.suite == "capability"}
    assert len(capability) >= 25
    for tid in ("q1-region-total", "q4-running-total", "q18-day-of-monthly", "q23-monthly-by-region"):
        assert tid in capability


def test_committed_saved_definition_tasks(committed: list[Task]):
    by_id = {t.id: t for t in committed}
    assert by_id["q18-day-of-monthly"].uses_saved == ["monthly_rev"]
    assert by_id["q23-monthly-by-region"].uses_saved == ["monthly_rev"]


def test_committed_combo_catalogue(committed: list[Task]):
    combos = [t for t in committed if t.suite == "combo"]
    found = [set(t.covers) for t in combos]
    for want in COMBOS:
        assert want in found, sorted(want)
    assert sum(len(t.covers) >= 3 for t in combos) >= 3
    q23 = next(t for t in combos if set(t.covers) == {"Q23", "Q4"})
    assert q23.uses_saved


def test_committed_trap_catalogue(committed: list[Task]):
    traps = [t for t in committed if t.suite == "trap"]
    assert len(traps) >= 21
    kinds = Counter(c for t in traps for c in t.covers if c in PITFALLS)
    for kind, n in TRAPS.items():
        assert kinds[kind] >= n, kind
    assert all(t.naive_sql for t in traps)


def test_committed_list_tasks(committed: list[Task]):
    by_id = {t.id: t for t in committed}
    assert {tid: by_id[tid].covers for tid in LIST_TASKS if tid in by_id} == LIST_TASKS


def test_committed_suite_sizes(committed: list[Task]):
    assert Counter(t.suite for t in committed) == SUITE_SIZES


def test_q9_is_xfail_only_in_the_motley_profiles(committed: list[Task]):
    (q9,) = [t for t in committed if t.id == "q9-credit-by-status"]
    assert q9.xfail is not None
    assert q9.xfail.issue == "DEV-1951"
    assert q9.xfail.profiles == ["motley", "motley+python"]


# The tasks for the 2.2 to 2.5 capabilities.

NEW_TASKS = {
    "c-month-revenue-events": ["C19", "Q26"],
    "q29-both-years": ["Q29"],
    "q29-ordered-returned": ["Q29"],
    "q29-returned-after-order": ["Q29"],
    "t-la-hours": ["Q30", "utc_bucketing"],
    "q30-after-quarter-past-nine": ["Q30"],
    "q26-events-beside-regions": ["Q26"],
    "c-cities-above-aov": ["Q17", "Q5"],
    "c-region-customer-aov": ["Q17", "Q15"],
    "c-orders-above-region-avg": ["Q1", "Q5"],
    "c-first-order-cohorts": ["Q5", "Q12"],
    "c-ok-aov-beside-revenue": ["Q25", "Q17"],
    "c-region-share-rank": ["Q2", "Q14"],
    "c-top-three-by-orders": ["Q14", "Q24"],
    "q17-period-share": ["Q17"],
    "t-daily-orders-empty-days": ["Q3", "C20", "missing_inner_periods"],
    "c-best-and-average-month": ["Q3", "Q7"],
    "q23-tier-revenue": ["Q23"],
    "c-order-streak": ["Q14", "C20"],
    "c-ordered-returned-months": ["C19", "C20"],
    "t-quarter-end-balance": ["C21", "additive_over_time"],
    "c-fiscal-year-prior": ["C14", "Q4"],
    "c-quarter-hour-amounts": ["C14", "C20"],
    "c17-top-city-orders": ["C17"],
    "t-campaign-window-per-member": ["Q29", "chasm"],
    "t-aov-per-category": ["Q17", "fan_out"],
    "q21-period-label": ["Q21"],
    "q4-monthly-all-years": ["Q4"],
    "q8-archive-shipments": ["Q8"],
}
SUITE_SIZES = {"capability": 45, "combo": 28, "trap": 26, "jaffle": 24, "memory": 3, "explore": 3}
HOLDOUT = {"capability": 15, "combo": 9, "trap": 9, "jaffle": 8, "memory": 1, "explore": 1}


def test_committed_new_tasks(committed: list[Task]):
    by_id = {t.id: t for t in committed}
    assert [tid for tid in NEW_TASKS if tid not in by_id] == []
    assert {tid: sorted(by_id[tid].covers) for tid in NEW_TASKS} == {tid: sorted(c) for tid, c in NEW_TASKS.items()}


def test_committed_task_count(committed: list[Task]):
    assert len(committed) == 129


def test_committed_hold_out_split(committed: list[Task]):
    assert tasks_module.check_holdout(committed) == []
    assert Counter(t.suite for t in committed if t.holdout) == HOLDOUT


def test_committed_new_pitfalls_have_traps(committed: list[Task]):
    kinds = Counter(c for t in committed if t.suite == "trap" for c in t.covers if c in PITFALLS)
    for kind in ("utc_bucketing", "missing_inner_periods", "additive_over_time"):
        assert kinds[kind] >= 1, kind
    assert kinds["chasm"] >= 2
    assert kinds["fan_out"] >= 3


def test_events_beside_regions_expects_an_answer_with_a_warning(committed: list[Task]):
    (q26,) = [t for t in committed if t.id == "q26-events-beside-regions"]
    assert q26.expect != "match"
    assert q26.expect.kinds == ["unrelated_dataset"]
    assert q26.expect.answer == "match"
    assert q26.xfail is not None
    assert q26.xfail.issue == "DEV-1951"
    assert sorted(q26.xfail.profiles) == MOTLEY_PROFILES


def test_tier_revenue_requires_variables(committed: list[Task]):
    by_id = {t.id: t for t in committed}
    q23 = by_id["q23-tier-revenue"]
    assert q23.uses_saved == ["tier_revenue"]
    assert q23.requires_args == ["variables"]
    assert q23.slayer_query is not None
    assert q23.slayer_query["variables"]
    assert [t.id for t in committed if t.requires_args] == ["q23-tier-revenue"]
    assert by_id["q17-period-share"].uses_saved == ["period_share"]


def test_time_zone_prompts_state_utc(committed: list[Task]):
    by_id = {t.id: t for t in committed}
    for tid in ("t-la-hours", "q30-after-quarter-past-nine"):
        assert "UTC" in by_id[tid].prompt, tid


def test_joined_population_prompt_is_clean(committed: list[Task]):
    (task,) = [t for t in committed if t.id == "q29-returned-after-order"]
    assert check_prompts([task]) == []
    assert "join" not in task.prompt.lower()


def test_one_many_rows_task(committed: list[Task]):
    assert [t.id for t in committed if t.many_rows] == ["q4-monthly-all-years"]


def test_archive_task_names_its_datasource(committed: list[Task]):
    (task,) = [t for t in committed if t.id == "q8-archive-shipments"]
    assert task.slayer_query is not None
    assert task.slayer_query["data_source"] == "archive"


def test_three_memory_tasks(committed: list[Task]):
    memory = [t for t in committed if t.suite == "memory"]
    assert len(memory) == 3
    assert all(t.id.startswith("m-") and t.naive_sql and "C25" in t.covers for t in memory)


def test_three_explore_tasks(committed: list[Task]):
    explore = [t for t in committed if t.suite == "explore"]
    assert len(explore) == 3
    assert all(t.id.startswith("e-") for t in explore)
    assert sorted(t.lookup.kind for t in explore if t.lookup is not None) == ["dataset", "field", "metric"]


def test_committed_private_terms(committed: list[Task]):
    private = {t.id for t in committed if t.suite in ("memory", "explore")}
    assert set(tasks_module.PRIVATE_TERMS) == private
    assert all(tasks_module.PRIVATE_TERMS[tid] for tid in private)
    assert tasks_module.check_private_terms(committed, tasks_module.PRIVATE_TERMS) == []


def test_committed_explore_prompts_do_not_give_the_name_away(committed: list[Task]):
    assert tasks_module.check_explore_prompts(committed) == []
