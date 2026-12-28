"""Verdicts, per-trial results and run metadata."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

from slayer_evals.core.datasets import Dataset
from slayer_evals.core.profiles import Toolset
from slayer_evals.core.trace import EndReason, Profile, Usage

StruggleSignal = Literal["help_before_query", "repeated_error", "assembled_answer", "long_exploration"]

RunMode = Literal["repeat", "until-pass"]
AuthMode = Literal["subscription", "api-key"]


class TraceFlags(BaseModel):
    """Informational facts read off the trace; they do not affect `passed`."""

    used_python: bool = False
    raw_sql: bool = False
    # A SLayer `query` with a top-level `sql` statement; not raw SQL.
    slayer_sql: bool = False
    # A `query` call that writes a join itself, in a statement or in a population.
    written_join: bool = False
    edited_models: bool = False
    query_errors: bool = False
    several_queries: bool = False


class Verdict(BaseModel):
    correct: bool
    single_query: bool
    correct_reasons: list[str] = Field(default_factory=list)
    single_query_reasons: list[str] = Field(default_factory=list)
    # Truth column → result column of the submission match and of the single query's match.
    correct_columns: dict[str, str] = Field(default_factory=dict)
    single_query_columns: dict[str, str] = Field(default_factory=dict)
    flags: TraceFlags = Field(default_factory=TraceFlags)

    @property
    def passed(self) -> bool:
        return self.correct and self.single_query


class TrialMeasures(BaseModel):
    """What a trial cost and where it struggled, read off its trace."""

    turns: int = 0
    calls_per_tool: dict[str, int] = Field(default_factory=dict)
    failed_queries_before_success: int = 0
    # 1-based call indices.
    first_success_call: int | None = None
    help_reads: int = 0
    help_reads_before_query: int = 0
    argument_errors: int = 0
    slayer_errors: int = 0
    first_correct_call: int | None = None
    first_correct_s: float | None = None
    total_tokens: int = 0
    signals: list[StruggleSignal] = Field(default_factory=list)


class TrialResult(BaseModel):
    task_id: str
    # Absent in result lines written before datasets existed.
    dataset: Dataset = "bench"
    covers: list[str]
    # None: the line was written before the split existed.
    holdout: bool | None = None
    profile: Profile
    model: str
    trial: int
    slayer_version: str
    verdict: Verdict | None
    end_reason: EndReason
    usage: Usage = Field(default_factory=Usage)
    cost_usd: float | None = None
    duration_s: float = 0.0
    xfail: str | None = None
    measures: TrialMeasures | None = None

    @property
    def passed(self) -> bool:
        return self.verdict is not None and self.verdict.passed


class ServedSurface(BaseModel):
    """The tool surface one MCP server served a profile."""

    profile: Profile
    server: str
    tools: int
    tool_list_chars: int
    instructions_chars: int
    tool_names: list[str] = Field(default_factory=list)


class RunMetadata(BaseModel):
    slayer_version: str
    sdk_version: str
    models: list[str]
    profiles: list[Profile]
    mode: RunMode
    n: int
    max_turns: int
    timeout_s: float
    auth_mode: AuthMode
    started_at: dt.datetime
    motley_url: str | None = None
    motley_server_info: str | None = None
    tool_search: bool = True
    toolset: Toolset | None = None
    surfaces: list[ServedSurface] = Field(default_factory=list)
