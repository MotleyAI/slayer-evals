"""Suite checks: unit cases for each check, then the checks over the committed task set."""

import datetime as dt
import json
from collections import Counter
from pathlib import Path

import pytest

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
SUITE_DIRS = {"capability": "capability", "combo": "combo", "trap": "traps", "jaffle": "jaffle"}
MOTLEY_PROFILES = ["motley", "motley+python"]


def _full_set() -> list[Task]:
    tasks = [make_task(id=f"t-{r}", covers=[r]) for r in COVERED_ROWS]
    tasks.append(make_task(id="t-Q9-warn", covers=["Q9"], expect={"warning": "broadcast", "message_any": ["x"]}))
    tasks.append(make_task(id="t-Q18-err", covers=["Q18"], expect=REFUSAL))
    tasks += [make_task(id=f"trap-{k}", covers=["Q6", PITFALLS[k % len(PITFALLS)]]) for k in range(12)]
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
    assert set(truths) == {t.id for t in committed}
    check_snapshots(truths, TASKS_DIR / "truth")
    assert check_truth_sizes(truths) == []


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
    assert Counter(t.suite for t in committed) == {"capability": 34, "combo": 15, "trap": 21, "jaffle": 24}


def test_q9_is_xfail_only_in_the_motley_profiles(committed: list[Task]):
    (q9,) = [t for t in committed if t.id == "q9-credit-by-status"]
    assert q9.xfail is not None
    assert q9.xfail.issue == "DEV-1951"
    assert q9.xfail.profiles == ["motley", "motley+python"]
