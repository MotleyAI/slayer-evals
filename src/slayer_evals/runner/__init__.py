"""Running tasks against agents in isolated trials and recording verdicts, traces and transcripts."""

from slayer_evals.runner.auth import AuthError, read_env_file, resolve_auth
from slayer_evals.runner.config import DEFAULT_MODEL, SELECTABLE_PROFILES, RunConfig, select_tasks
from slayer_evals.runner.run import MotleyWarmUpError, SlayerProbeError, motley_user_id, run_benchmark

__all__ = [
    "DEFAULT_MODEL",
    "SELECTABLE_PROFILES",
    "AuthError",
    "MotleyWarmUpError",
    "RunConfig",
    "SlayerProbeError",
    "motley_user_id",
    "read_env_file",
    "resolve_auth",
    "run_benchmark",
    "select_tasks",
]
