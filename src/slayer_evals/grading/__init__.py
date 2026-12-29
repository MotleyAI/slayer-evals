"""Deterministic scoring of one trial: correctness, single-query answer, trace flags and trial measures."""

from slayer_evals.grading.flags import trace_flags
from slayer_evals.grading.measures import is_argument_error, trial_measures
from slayer_evals.grading.tables import MatchResult, match_tables, normalize
from slayer_evals.grading.verdict import grade, is_empty_argument

__all__ = [
    "MatchResult",
    "grade",
    "is_argument_error",
    "is_empty_argument",
    "match_tables",
    "normalize",
    "trace_flags",
    "trial_measures",
]
