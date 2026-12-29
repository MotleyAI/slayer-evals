"""What a run selects and how it runs."""

import sys
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, Field

from slayer_evals.agents import DEFAULT_AGENT
from slayer_evals.core import DEFAULT_PROFILES, PROFILES, AuthMode, Profile, RunMode, SafeName, Suite, Task, Toolset

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_MOTLEY_URL = "http://localhost:8100/api/v1/mcp/"
# Every profile a run can select.
SELECTABLE_PROFILES = PROFILES
# Which part of the hold-out split a run takes: the tasks not marked hold-out, those marked, or both.
Split = Literal["tune", "holdout", "all"]
SPLITS: tuple[Split, ...] = get_args(Split)
TOOLSETS: tuple[Toolset, ...] = get_args(Toolset)


def default_slayer_command() -> list[str]:
    """The pinned SLayer release installed next to this interpreter."""
    return [str(Path(sys.executable).parent / "slayer")]


class RunConfig(BaseModel):
    tasks_dir: Path = Path("tasks")
    # Build root holding `<dataset>/` subdirectories; None builds the needed datasets afresh.
    dataset_dir: Path | None = None
    out_dir: Path = Path("runs")
    agent: str = DEFAULT_AGENT
    auth_mode: AuthMode | None = None
    env_file: Path | None = None
    task_ids: list[str] = Field(default_factory=list)
    rows: list[str] = Field(default_factory=list)
    suites: list[Suite] = Field(default_factory=list)
    split: Split = "all"
    profiles: list[Profile] = Field(default_factory=lambda: list(DEFAULT_PROFILES))
    models: list[SafeName] = Field(default_factory=lambda: [DEFAULT_MODEL])
    n: int = Field(default=1, ge=1)
    mode: RunMode = "repeat"
    concurrency: int = Field(default=3, ge=1)
    max_turns: int = 60
    timeout_s: float = 900.0
    slayer_command: list[str] | None = None
    motley_url: str = DEFAULT_MOTLEY_URL
    # Seeds one Motley org; called with `--user-id U --store S --db D` appended.
    motley_seed_command: list[str] | None = None
    # The SLayer version the Motley backend runs; Motley trials record it.
    motley_slayer_version: str | None = None
    # Whether the client's tool search is on (off: the full tool list is sent upfront).
    tool_search: bool = True
    # The `--toolset` of every SLayer server of the run; None passes no argument.
    toolset: Toolset | None = None


def select_tasks(tasks: list[Task], cfg: RunConfig) -> list[Task]:
    covered = {r for t in tasks for r in t.rows}
    unknown = sorted(set(cfg.task_ids) - {t.id for t in tasks}) + sorted(set(cfg.rows) - covered)
    if unknown:
        raise ValueError(f"no tasks for selection: {', '.join(unknown)}")
    return [
        t
        for t in tasks
        if (not cfg.task_ids or t.id in cfg.task_ids)
        and (not cfg.rows or set(t.rows) & set(cfg.rows))
        and (not cfg.suites or t.suite in cfg.suites)
        and (cfg.split == "all" or t.holdout == (cfg.split == "holdout"))
    ]
