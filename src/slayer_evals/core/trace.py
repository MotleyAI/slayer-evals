"""The agent seam: what an agent receives (`AgentInput`) and returns (`Submission` plus a normalized `Trace`)."""

import datetime as dt
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from slayer_evals.core.profiles import Profile, Toolset
from slayer_evals.core.table import ParsedResult

EndReason = Literal["submitted", "max_turns", "timeout", "error", "auto_fail"]


class Submission(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    message: str = ""


class AuditEvent(BaseModel):
    event: str
    path: str | None = None


class PythonAudit(BaseModel):
    sandbox_dir: str
    allowed_prefixes: list[str] = Field(default_factory=list)
    events: list[AuditEvent] = Field(default_factory=list)


class ToolCall(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    result_text: str = ""
    is_error: bool = False
    parsed: ParsedResult | None = None
    audit: PythonAudit | None = None
    # 1-based index of the API turn that issued the call.
    turn: int | None = None
    # Estimate: the issuing turn's prompt growth to the next turn, split by result length.
    result_tokens: int | None = None
    # Seconds from the prompt being sent to this call's result arriving.
    elapsed_s: float | None = None


class TurnUsage(BaseModel):
    """Input-side usage of one API turn."""

    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    partial: bool = False


class Trace(BaseModel):
    profile: Profile
    calls: list[ToolCall] = Field(default_factory=list)
    turn_usage: list[TurnUsage] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    cost_usd: float | None = None
    duration_s: float | None = None
    turns: int = 0
    end_reason: EndReason = "submitted"
    error: str | None = None


class TrialEnv(BaseModel):
    trial_dir: Path
    store_dir: Path
    db_path: Path
    slayer_command: list[str]
    credentials: dict[str, str] = Field(default_factory=dict)
    max_turns: int = 60
    timeout_s: float = 900.0
    transcript_path: Path
    motley_url: str | None = None
    motley_user_id: str | None = None
    # Plain-text business rules for the raw-SQL profile on a dataset that has them.
    business_rules: str | None = None
    # SLayer's clock for the trial (`SLAYER_NOW`); None leaves it on the host clock.
    now: dt.date | None = None
    # Whether the client's tool search is on.
    tool_search: bool = True
    # The SLayer server's `--toolset`; None passes no argument.
    toolset: Toolset | None = None


class AgentInput(BaseModel):
    """Everything an agent may see: the prompt, its profile and its trial environment."""

    prompt: str
    profile: Profile
    env: TrialEnv


class AgentOutcome(BaseModel):
    submission: Submission | None
    trace: Trace
