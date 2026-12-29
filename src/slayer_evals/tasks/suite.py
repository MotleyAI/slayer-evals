"""Checks over a whole task set: coverage, suite folders, the hold-out split, prompts, truth sizes, row markers."""

import re
from collections import Counter
from collections.abc import Collection, Mapping
from pathlib import Path

from slayer_evals.core import COVERED_ROWS, SUITES, UNCOVERED_ROWS, Suite, Table, Task
from slayer_evals.tasks.loading import load_task, task_files

MAX_TRUTH_ROWS = 20
REFUSAL_ROWS = ("Q9", "Q18")
MIN_TRAPS = 12
MIN_THREE_ROW_TASKS = 2
# The cap of the raw-SQL tool, and so of a `many_rows` truth.
MAX_MANY_ROWS = 1000
# Pitfall kinds that must each have a trap.
REQUIRED_TRAPS = ("utc_bucketing", "missing_inner_periods", "additive_over_time")
SUITE_DIRS: dict[Suite, str] = {
    "capability": "capability",
    "combo": "combo",
    "trap": "traps",
    "jaffle": "jaffle",
    "memory": "memory",
    "explore": "explore",
}
# Per memory and explore task: the business terms of its rule or concept, which no other prompt may use.
PRIVATE_TERMS: dict[str, tuple[str, ...]] = {
    "m-active-customers": ("active customer",),
    "m-shipping-spend": ("shipping spend",),
    "m-shipped-tonnage": ("shipped tonnage",),
    "e-month-end-holdings": ("account held",),
    "e-delivery-companies": ("delivery companies",),
    "e-cost-per-kilogram": ("per kilogram",),
}
RANK = "rank("
# DSL names and syntax, and hints at a pitfall's mechanism, that a prompt must not contain (whole words, any case).
PROMPT_DENY_LIST = (
    "partition_by",
    "time_shift",
    "cumsum",
    "change_pct",
    "window=",
    RANK,
    "consecutive_periods",
    "weighted_avg",
    "count_distinct",
    "date_part",
    "date_diff",
    "date_add",
    "refine",
    "source_model",
    "source_queries",
    "multi-stage",
    "to_many_handling",
    "time_dimensions",
    "query-backed",
    "contains(",
    "contains_any",
    "contains_all",
    "length(",
    "collect(",
    "unnest",
    "join",
    "joins",
    "joined",
    "joining",
    "duplicate",
    "duplicates",
    "duplicated",
    "double count",
    "double-count",
    "double counting",
    "double-counting",
    "fan-out",
    "fan out",
    "fans out",
    "chasm",
    "null",
    "nulls",
    "not in",
    "counted once",
    "count once",
    "counts once",
    "counting once",
    "count each",
    "counting each",
)
# DSL substrings, one of which a task's `slayer_query` must contain for each row it covers (rows without a clean tell
# have none).
ROW_MARKERS: dict[str, tuple[str, ...]] = {
    "Q1": ("partition_by",),
    "Q2": ("partition_by",),
    "Q3": ("partition_by",),
    "Q4": ("time_shift", "cumsum", "change"),
    "Q11": ("window=",),
    "Q14": (RANK, "consecutive_periods"),
    "Q16": ("extensions", "iif("),
    "Q17": ("aov", "period_share"),
    "Q23": ("refine", "variables"),
    "Q24": (RANK,),
    "Q27": ("contains", ".value", "length(", "collect("),
    "Q29": ('"sql":', '"joins":'),
    "Q30": ("time_zone", "TIME"),
    "C14": ("fiscal_year", "quarter_hour"),
    "C19": ("time_spine",),
    "C20": ("time_spine",),
}


def _pattern(entry: str) -> re.Pattern[str]:
    """`entry` as a whole word or phrase: word boundaries on its alphabetic edges only."""
    lead = r"\b" if entry[0].isalnum() else ""
    trail = r"\b" if entry[-1].isalnum() else ""
    return re.compile(lead + re.escape(entry) + trail, re.IGNORECASE)


DENY_PATTERNS = tuple((kw, _pattern(kw)) for kw in PROMPT_DENY_LIST)


def check_coverage(tasks: list[Task]) -> list[str]:
    """Row, refusal, trap and multi-row coverage of the `bench` tasks; other datasets' tasks do not count."""
    tasks = [t for t in tasks if t.dataset == "bench"]
    rows = {r for t in tasks for r in t.rows}
    problems = [f"row {r} has no task" for r in COVERED_ROWS if r not in rows]
    problems += [f"row {r} is not covered but has tasks" for r in UNCOVERED_ROWS if r in rows]
    for r in REFUSAL_ROWS:
        if not any(r in t.rows and t.expect != "match" for t in tasks):
            problems.append(f"row {r} needs a refusal or warning task")
    traps = sum(t.suite == "trap" for t in tasks)
    if traps < MIN_TRAPS:
        problems.append(f"{traps} trap tasks, need at least {MIN_TRAPS}")
    trapped = {c for t in tasks if t.suite == "trap" for c in t.covers}
    problems += [f"pitfall {kind} has no trap" for kind in REQUIRED_TRAPS if kind not in trapped]
    wide = sum(len(t.rows) >= 3 for t in tasks)
    if wide < MIN_THREE_ROW_TASKS:
        problems.append(f"{wide} tasks cover three or more rows, need at least {MIN_THREE_ROW_TASKS}")
    return problems


def check_layout(tasks_dir: Path) -> list[str]:
    """Every task file sits under the folder of its suite."""
    problems = []
    for path in task_files(tasks_dir):
        task = load_task(path)
        folder = path.relative_to(tasks_dir).parts[0]
        want = SUITE_DIRS[task.suite]
        if folder != want:
            problems.append(f"{path}: a {task.suite} task belongs under {want}/")
    return problems


def check_prompts(tasks: list[Task]) -> list[str]:
    return [
        f"task {t.id}: prompt names DSL keyword or pitfall hint {kw!r}"
        for t in tasks
        for kw, pattern in DENY_PATTERNS
        if pattern.search(t.agent_prompt)
    ]


def check_truth_sizes(truths: dict[str, Table], exempt: Collection[str] = ()) -> list[str]:
    """Truths over 20 rows; for an `exempt` (`many_rows`) task, truths outside 21 to 1,000 rows."""
    problems = []
    for tid, t in sorted(truths.items()):
        n = len(t.rows)
        if tid in exempt:
            if not MAX_TRUTH_ROWS < n <= MAX_MANY_ROWS:
                problems.append(
                    f"task {tid}: truth has {n} rows (many_rows needs {MAX_TRUTH_ROWS + 1} to {MAX_MANY_ROWS})"
                )
        elif n > MAX_TRUTH_ROWS:
            problems.append(f"task {tid}: truth has {n} rows (max {MAX_TRUTH_ROWS})")
    return problems


def check_holdout(tasks: list[Task]) -> list[str]:
    """Every suite whose hold-out count is not a third of its tasks, rounded."""
    sizes = Counter(t.suite for t in tasks)
    held = Counter(t.suite for t in tasks if t.holdout)
    return [
        f"suite {suite}: {held[suite]} hold-out tasks, need {round(sizes[suite] / 3)} of {sizes[suite]}"
        for suite in SUITES
        if sizes[suite] and held[suite] != round(sizes[suite] / 3)
    ]


def check_private_terms(tasks: list[Task], private: Mapping[str, Collection[str]]) -> list[str]:
    """Each memory and explore task has terms, found in its own prompt and in no other task's."""
    problems = [
        f"task {t.id}: a {t.suite} task needs a private term"
        for t in tasks
        if t.suite in ("memory", "explore") and not private.get(t.id)
    ]
    by_id = {t.id: t for t in tasks}
    for owner, terms in private.items():
        for term in terms:
            pattern = re.compile(re.escape(term), re.IGNORECASE)
            if owner in by_id and not pattern.search(by_id[owner].prompt):
                problems.append(f"task {owner}: its private term {term!r} is not in its prompt")
            problems += [
                f"task {t.id}: prompt uses {term!r}, the private term of {owner}"
                for t in tasks
                if t.id != owner and pattern.search(t.prompt)
            ]
    return problems


def check_explore_prompts(tasks: list[Task]) -> list[str]:
    """Lookups whose prompt holds the reference or its last segment."""
    problems = []
    for t in tasks:
        if t.lookup is None:
            continue
        prompt = t.prompt.lower()
        for name in dict.fromkeys([t.lookup.reference, t.lookup.reference.rsplit(".", 1)[-1]]):
            if name.lower() in prompt:
                problems.append(f"task {t.id}: prompt gives away {name!r}")
                break
    return problems
