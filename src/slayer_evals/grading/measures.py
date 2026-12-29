"""Trial measures: counts, first correct call, tokens and struggle signals; a pure function of task, truth, trace, verdict."""

import re
from collections import Counter
from itertools import pairwise
from typing import Any

from slayer_evals.core import (
    PROFILE_SPECS,
    Profile,
    StruggleSignal,
    Table,
    Task,
    ToolCall,
    Trace,
    TrialMeasures,
    Verdict,
    error_kind,
)
from slayer_evals.grading.flags import NON_QUERY_TOOLS, QUERY_TOOLS, is_data_tool
from slayer_evals.grading.tables import match_tables
from slayer_evals.grading.verdict import produced

LONG_EXPLORATION_CALLS = 5
HELP_PREFIX = "help:"
MOTLEY_HELP_PREFIX = "memory:help."
# Exception classes of a call whose arguments do not fit the tool's declared input.
ARGUMENT_ERROR_CLASSES = ("ValidationError",)
# Without an exception class: SLayer's refusal of an undeclared argument, and pydantic's validation wording.
ARGUMENT_ERROR_TEXT = re.compile(r"does not take the argument|\b\d+ validation errors? for \w+")


def is_argument_error(call: ToolCall) -> bool:
    """A failed call whose arguments do not fit the tool's input: read from the exception class first, then the text."""
    if not call.is_error:
        return False
    kind = error_kind(call.result_text)
    if kind is not None:
        return kind in ARGUMENT_ERROR_CLASSES
    return ARGUMENT_ERROR_TEXT.search(call.result_text) is not None


def _references(args: dict[str, Any]) -> list[str]:
    ref = args.get("reference")
    refs = ref if isinstance(ref, list) else [ref]
    return [r for r in refs if isinstance(r, str)]


def help_reads(call: ToolCall, profile: Profile) -> int:
    """Help topics an `inspect` call reads: one per topic reference, or one for a listing of the topics."""
    if call.tool != "inspect":
        return 0
    surface = PROFILE_SPECS[profile].surface
    refs = _references(call.args)
    if surface == "motley":
        return sum(r.startswith(MOTLEY_HELP_PREFIX) for r in refs)
    if surface != "slayer":
        return 0
    if not refs and call.args.get("entity_type") == "help":
        return 1
    return sum(r.startswith(HELP_PREFIX) for r in refs)


def _correct(call: ToolCall, task: Task, truth: Table | None) -> bool:
    """Whether the call alone answers the task; never for a lookup, which has no truth."""
    if truth is None:
        return False
    if task.expect != "match" and not produced(call, task.expect):
        return False
    if not task.expects_table:
        return True
    if call.tool not in QUERY_TOOLS or call.is_error or call.parsed is None:
        return False
    return match_tables(truth, call.parsed, task.compare).ok


def _normalized(text: str) -> str:
    return " ".join(text.split())


def _repeated_error(calls: list[ToolCall]) -> bool:
    return any(
        a.tool == b.tool and a.is_error and b.is_error and _normalized(a.result_text) == _normalized(b.result_text)
        for a, b in pairwise(calls)
    )


def _exploration(calls: list[ToolCall], first_query: int | None) -> int:
    before = calls if first_query is None else calls[: first_query - 1]
    return sum(c.tool not in (*QUERY_TOOLS, *NON_QUERY_TOOLS) for c in before)


def trial_measures(task: Task, truth: Table | None, trace: Trace, verdict: Verdict) -> TrialMeasures:
    calls = trace.calls
    numbered = list(enumerate(calls, start=1))
    queries = [(i, c) for i, c in numbered if c.tool in QUERY_TOOLS]
    first_query = queries[0][0] if queries else None
    first_success = next((i for i, c in queries if not c.is_error), None)
    failed_before = sum(c.is_error for i, c in queries if first_success is None or i < first_success)
    reads = [help_reads(c, trace.profile) for c in calls]
    reads_before = sum(reads if first_query is None else reads[: first_query - 1])
    errors = [c for c in calls if c.is_error and is_data_tool(c.tool, trace.profile)]
    argument_errors = sum(is_argument_error(c) for c in errors)
    first_correct = next(((i, c) for i, c in numbered if _correct(c, task, truth)), None)
    u = trace.usage
    signals: list[StruggleSignal] = []
    if reads_before:
        signals.append("help_before_query")
    if _repeated_error(calls):
        signals.append("repeated_error")
    if verdict.correct and not verdict.single_query and sum(not c.is_error for _, c in queries) >= 2:
        signals.append("assembled_answer")
    if _exploration(calls, first_query) >= LONG_EXPLORATION_CALLS:
        signals.append("long_exploration")
    return TrialMeasures(
        turns=trace.turns,
        calls_per_tool=dict(Counter(c.tool for c in calls)),
        failed_queries_before_success=failed_before,
        first_success_call=first_success,
        help_reads=sum(reads),
        help_reads_before_query=reads_before,
        argument_errors=argument_errors,
        slayer_errors=len(errors) - argument_errors,
        first_correct_call=first_correct[0] if first_correct else None,
        first_correct_s=first_correct[1].elapsed_s if first_correct else None,
        total_tokens=u.input_tokens + u.cache_read_tokens + u.cache_write_tokens + u.output_tokens,
        signals=signals,
    )
