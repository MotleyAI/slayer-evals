"""Task schema: questions and lookups, covered rows and pitfalls, reference queries, comparison rules, expectations."""

import datetime as dt
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from slayer_evals.core.datasets import Dataset
from slayer_evals.core.profiles import Profile

C_ROWS = ("C14", "C17", "C19", "C20", "C21", "C25", "C26")
ALL_ROWS = (*(f"Q{i}" for i in range(1, 32)), *C_ROWS)
UNCOVERED_ROWS = ("Q19", "Q22", "Q28", "Q31")
MEMORY_ROW = "C25"
LOOKUP_ROW = "C26"
COVERED_ROWS = tuple(r for r in ALL_ROWS if r not in UNCOVERED_ROWS)
Pitfall = Literal[
    "fan_out",
    "count_after_join",
    "chasm",
    "bridge",
    "non_unique_key",
    "outer_join_filter",
    "not_in_null",
    "count_outer_join",
    "filtered_total",
    "distinct_reagg",
    "missing_periods",
    "filter_before_window",
    "rows_window_gap",
    "timestamp_bounds",
    "avg_of_avgs",
    "bucket_reaggregation",
    "count_after_unnest",
    "unnest_fan_out",
    "null_element",
    "same_element_and",
    "utc_bucketing",
    "missing_inner_periods",
    "additive_over_time",
]
PITFALLS: tuple[str, ...] = get_args(Pitfall)
Suite = Literal["capability", "combo", "trap", "jaffle", "memory", "explore"]
SUITES: tuple[Suite, ...] = get_args(Suite)
LookupKind = Literal["field", "dataset", "metric"]
# Fields only a question may have.
QUESTION_FIELDS = (
    "truth_sql",
    "slayer_query",
    "compare",
    "expect",
    "naive_sql",
    "uses_saved",
    "requires_args",
    "many_rows",
)
STEM_SEP = "__"


def _safe_name(v: str) -> str:
    if not v or v.startswith(".") or "/" in v or "\\" in v or STEM_SEP in v:
        raise ValueError(f"{v!r} must be a single path component without a leading dot or {STEM_SEP!r}")
    return v


# A name that becomes part of a trial's output file stem.
SafeName = Annotated[str, AfterValidator(_safe_name)]


def trial_stem(task_id: str, profile: str, model: str, trial: int) -> str:
    """The file stem of one trial's trace and transcript."""
    return STEM_SEP.join([task_id, profile, model, str(trial)])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Compare(Strict):
    keys: list[str] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list)
    tolerance: float = 1e-6
    ordered: bool = False
    columns_exact: bool = False
    # NULL equals 0 in value columns (an empty period or a zero count).
    null_as_zero: bool = False
    # Extra result rows with a key the truth lacks and only 0 or NULL values (an empty group) are ignored.
    extra_zero_rows: bool = False


class Expectation(Strict):
    """The agent must surface an error (exception class) or a warning (kind), instead of or next to an answer."""

    error: str | list[str] | None = None
    warning: str | list[str] | None = None
    message_any: list[str] = Field(min_length=1)
    # On a warning: the answer is a table that must match as well.
    answer: Literal["match"] | None = None

    @property
    def kinds(self) -> list[str]:
        """The accepted error classes or warning kinds."""
        value = self.error if self.error is not None else self.warning
        return [value] if isinstance(value, str) else list(value or [])

    @model_validator(mode="after")
    def _one_kind(self) -> "Expectation":
        if (self.error is None) == (self.warning is None):
            raise ValueError("expect needs exactly one of error / warning")
        if self.answer is not None and self.warning is None:
            raise ValueError("answer is only allowed on a warning expectation")
        return self


class Lookup(Strict):
    """The entity a lookup task's answer must name."""

    kind: LookupKind
    reference: str
    # Further right spellings: the reference with path segments in front.
    accept: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _form(self) -> "Lookup":
        parts = self.reference.split(".")
        wanted = 1 if self.kind == "dataset" else 2
        if len(parts) != wanted or not all(parts):
            form = "<dataset>" if wanted == 1 else "<dataset>.<name>"
            raise ValueError(f"reference {self.reference!r} of a {self.kind} lookup must be {form}")
        for entry in self.accept:
            head = entry.removesuffix(f".{self.reference}")
            if head == entry or not all(head.split(".")):
                raise ValueError(f"accept entry {entry!r} must be path segments followed by .{self.reference}")
        return self


class XFail(Strict):
    issue: str
    reason: str
    # Empty: every profile.
    profiles: list[Profile] = Field(default_factory=list)

    def applies_to(self, profile: Profile) -> bool:
        return not self.profiles or profile in self.profiles


class Task(Strict):
    id: SafeName
    dataset: Dataset = "bench"
    # Required on a `bench` task, forbidden on a `jaffle` one.
    covers: list[str] = Field(default_factory=list)
    prompt: str
    holdout: bool = False
    # Required on a question, forbidden on a lookup.
    truth_sql: str | None = None
    # The intended single SLayer query, in the argument shape of the SLayer MCP `query` tool.
    slayer_query: dict[str, Any] | None = None
    compare: Compare = Field(default_factory=Compare)
    expect: Literal["match"] | Expectation = "match"
    naive_sql: str | list[str] | None = None
    uses_saved: list[str] = Field(default_factory=list)
    # Top-level `query` arguments the answering call must pass.
    requires_args: list[str] = Field(default_factory=list)
    # The truth deliberately has more than 20 rows.
    many_rows: bool = False
    # Required on a task covering C26, forbidden on any other.
    lookup: Lookup | None = None
    # Today's date for a relative-date task: SLayer's clock and the date stated to the agent.
    now: dt.date | None = None
    xfail: XFail | None = None

    @field_validator("covers")
    @classmethod
    def _covers(cls, v: list[str]) -> list[str]:
        if not v:
            return v
        for c in v:
            if c in UNCOVERED_ROWS:
                raise ValueError(f"row {c} is not covered by the benchmark")
            if c not in COVERED_ROWS and c not in PITFALLS:
                raise ValueError(f"covers entry {c!r} is neither a covered row nor a pitfall kind")
        repeated = sorted({c for c in v if v.count(c) > 1})
        if repeated:
            raise ValueError(f"covers repeats {', '.join(repeated)}")
        if not any(c in COVERED_ROWS for c in v):
            raise ValueError("covers needs at least one row")
        if MEMORY_ROW in v and LOOKUP_ROW in v:
            raise ValueError(f"covers mixes {MEMORY_ROW} and {LOOKUP_ROW}")
        for row in (MEMORY_ROW, LOOKUP_ROW):
            if row in v and any(c in PITFALLS for c in v):
                raise ValueError(f"covers mixes {row} and a pitfall kind")
        return v

    @model_validator(mode="before")
    @classmethod
    def _covers_iff_bench(cls, data: Any) -> Any:
        if isinstance(data, dict):
            dataset = data.get("dataset", "bench")
            if dataset == "bench" and not data.get("covers"):
                raise ValueError("covers is required on a bench task")
            if dataset == "jaffle" and "covers" in data:
                raise ValueError("covers is forbidden on a jaffle task")
            covers = data.get("covers")
            stray = [name for name in QUESTION_FIELDS if name in data]
            if isinstance(covers, list) and LOOKUP_ROW in covers and stray:
                raise ValueError(f"{stray[0]} is forbidden on a lookup")
        return data

    @model_validator(mode="after")
    def _question_or_lookup(self) -> "Task":
        if self.is_lookup:
            if self.lookup is None:
                raise ValueError(f"lookup is required on a task covering {LOOKUP_ROW}")
            return self
        problem = self._question_problem()
        if problem:
            raise ValueError(problem)
        return self

    def _question_problem(self) -> str | None:
        """Why this task is not a well-formed question."""
        if self.lookup is not None:
            return f"lookup is only allowed on a task covering {LOOKUP_ROW}"
        missing = [name for name in ("truth_sql", "slayer_query") if getattr(self, name) is None]
        if missing:
            return f"{missing[0]} is required on a question"
        if (self.suite in ("trap", "memory")) != bool(self.naive_sql):
            return f"naive_sql is required on a trap or {MEMORY_ROW} task and forbidden on any other"
        if self.requires_args and not self.expects_table:
            return "requires_args is only allowed on a task that expects a table"
        return None

    @model_serializer(mode="wrap")
    def _dump(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        doc = handler(self)
        return {k: v for k, v in doc.items() if k not in QUESTION_FIELDS} if self.is_lookup else doc

    @property
    def is_lookup(self) -> bool:
        return LOOKUP_ROW in self.covers

    @property
    def expects_table(self) -> bool:
        """Whether the answer is a table that must match the truth."""
        return self.expect == "match" or (isinstance(self.expect, Expectation) and self.expect.answer == "match")

    @property
    def agent_prompt(self) -> str:
        """The prompt as the agent sees it: led by today's date when the task pins one."""
        return self.prompt if self.now is None else f"Today is {self.now:%A, %-d %B %Y}. {self.prompt}"

    @property
    def rows(self) -> list[str]:
        return [c for c in self.covers if c in COVERED_ROWS]

    @property
    def suite(self) -> Suite:
        if self.dataset == "jaffle":
            return "jaffle"
        if MEMORY_ROW in self.covers:
            return "memory"
        if self.is_lookup:
            return "explore"
        if any(c in PITFALLS for c in self.covers):
            return "trap"
        return "combo" if len(self.rows) >= 2 else "capability"
