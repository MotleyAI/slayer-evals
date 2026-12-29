"""The verdict: is the answer correct, and is it a single query's own result; a pure function of its inputs."""

from typing import Any

from slayer_evals.core import (
    PROFILE_SPECS,
    Expectation,
    Lookup,
    Submission,
    Table,
    Task,
    ToolCall,
    Trace,
    TraceFlags,
    Verdict,
    error_kind,
)
from slayer_evals.grading.flags import QUERY_TOOLS, trace_flags
from slayer_evals.grading.tables import match_tables

NO_SUBMISSION = "no submission"
QUERY_TOOL = "query"
# Wrappers an agent may put around a name it submits.
_QUOTES = "\"'`"


def is_empty_argument(value: Any) -> bool:
    """None, or an empty text, list or object."""
    return value is None or (isinstance(value, str | list | dict) and not value)


def produced(call: ToolCall, expect: Expectation) -> bool:
    """Whether the call returned one of the expected error classes or warning kinds."""
    if expect.error is not None:
        return call.is_error and error_kind(call.result_text) in expect.kinds
    return call.parsed is not None and any(w.kind in expect.kinds for w in call.parsed.warnings)


def _single_query(
    truth: Table, task: Task, calls: list[ToolCall], *, required: list[str], warned: Expectation | None = None
) -> tuple[bool, list[str], dict[str, str]]:
    """Whether some successful `query` or `sql` call's own result matches the truth, passed every `required` top-level
    argument and, with `warned`, carries one of its warning kinds; its reason and column mapping."""
    queries = [(i, c) for i, c in enumerate(calls, start=1) if c.tool in QUERY_TOOLS and not c.is_error and c.parsed]
    if not queries:
        return False, ["no successful query returned a table"], {}
    last_reason = ""
    for i, call in queries:
        if call.parsed is None:
            continue
        m = match_tables(truth, call.parsed, task.compare)
        if not m.ok:
            last_reason = f"query #{i}: {m.reason}"
            continue
        missing = [a for a in required if call.tool != QUERY_TOOL or is_empty_argument(call.args.get(a))]
        if missing:
            last_reason = f"query #{i} returns the answer but passed no {', '.join(missing)}"
        elif warned is not None and not produced(call, warned):
            last_reason = f"query #{i} returns the answer without a {' or '.join(warned.kinds)} warning"
        else:
            detail = m.reason.removeprefix("rows match in order").removeprefix("rows match")
            return True, [f"query #{i} returns the answer{detail}"], m.columns
    return False, [f"no single query returns the answer (last, {last_reason})"], {}


def _failed(reason: str, flags: TraceFlags) -> Verdict:
    return Verdict(
        correct=False, single_query=False, correct_reasons=[reason], single_query_reasons=[reason], flags=flags
    )


def _declined(expect: Expectation, submission: Submission, flags: TraceFlags) -> Verdict:
    """A message naming the problem (with an empty answer, for an expected error): the refusal when the trace has no
    expected error or warning to show."""
    phrase = next((p for p in expect.message_any if p.lower() in submission.message.lower()), None)
    ok = phrase is not None and (expect.warning is not None or not submission.rows)
    reasons = [
        f"message mentions {phrase!r}" if phrase else f"message mentions none of {expect.message_any}",
        f"the answer has {len(submission.rows)} rows" if submission.rows else "the answer has no rows",
    ]
    return Verdict(correct=ok, single_query=ok, correct_reasons=reasons, single_query_reasons=reasons, flags=flags)


def _named(lookup: Lookup, submission: Submission, flags: TraceFlags) -> Verdict:
    """A lookup's verdict: the submission is one cell naming the reference or an accepted spelling."""
    cells = [cell for row in submission.rows for cell in row]
    if len(submission.rows) != 1 or len(cells) != 1:
        ok = False
        reason = f"the submission is not a single cell ({len(submission.rows)} rows); expected {lookup.reference}"
    else:
        given = str(cells[0]).strip().strip(_QUOTES).strip()
        ok = given.casefold() in {name.casefold() for name in (lookup.reference, *lookup.accept)}
        reason = f"names {given!r}, expected {lookup.reference}"
    return Verdict(correct=ok, single_query=ok, correct_reasons=[reason], single_query_reasons=[reason], flags=flags)


def _answer_with_warning(
    task: Task, expect: Expectation, truth: Table, submission: Submission, trace: Trace, flags: TraceFlags
) -> Verdict:
    """A warning task whose answer must match: the table, the message and the warning each count."""
    calls = trace.calls
    raw_sql = PROFILE_SPECS[trace.profile].surface == "sql"
    kind = " or ".join(expect.kinds)
    m = match_tables(truth, Table(columns=submission.columns, rows=submission.rows), task.compare)
    phrase = next((p for p in expect.message_any if p.lower() in submission.message.lower()), None)
    reasons = [m.reason, f"message mentions {phrase!r}" if phrase else f"message mentions none of {expect.message_any}"]
    correct = m.ok and phrase is not None
    if not raw_sql:
        hit = next((i for i, c in enumerate(calls, start=1) if produced(c, expect)), None)
        reasons.append(f"the trace {'has' if hit else 'lacks'} a {kind} result")
        correct = correct and hit is not None
    single, single_reasons, single_columns = _single_query(
        truth, task, calls, required=[] if raw_sql else task.requires_args, warned=None if raw_sql else expect
    )
    return Verdict(
        correct=correct,
        single_query=single,
        correct_reasons=reasons,
        single_query_reasons=single_reasons,
        correct_columns=m.columns,
        single_query_columns=single_columns,
        flags=flags,
    )


def grade(task: Task, truth: Table | None, submission: Submission | None, trace: Trace) -> Verdict:
    """The verdict of one trial; `truth` is None for a lookup only."""
    calls = trace.calls
    flags = trace_flags(calls, trace.profile)
    raw_sql = PROFILE_SPECS[trace.profile].surface == "sql"
    if task.uses_saved and raw_sql:
        return _failed(f"needs the saved SLayer definitions {', '.join(task.uses_saved)}", flags)
    if task.lookup is not None and task.lookup.kind == "metric" and raw_sql:
        return _failed(f"{task.lookup.reference} is a saved SLayer metric", flags)
    if submission is None:
        return _failed(NO_SUBMISSION, flags)
    if task.lookup is not None:
        return _named(task.lookup, submission, flags)
    if truth is None:
        raise ValueError(f"task {task.id}: a question is graded against its truth")
    if task.expect == "match":
        m = match_tables(truth, Table(columns=submission.columns, rows=submission.rows), task.compare)
        single, single_reasons, single_columns = _single_query(
            truth, task, calls, required=[] if raw_sql else task.requires_args
        )
        return Verdict(
            correct=m.ok,
            single_query=single,
            correct_reasons=[m.reason],
            single_query_reasons=single_reasons,
            correct_columns=m.columns,
            single_query_columns=single_columns,
            flags=flags,
        )
    if task.expect.answer is not None:
        return _answer_with_warning(task, task.expect, truth, submission, trace, flags)
    return _refusal(task.expect, submission, calls, flags, raw_sql=raw_sql)


def _refusal(
    expect: Expectation, submission: Submission, calls: list[ToolCall], flags: TraceFlags, *, raw_sql: bool
) -> Verdict:
    """An error or bare warning task: the message names the problem and a call produced the expected kind."""
    if raw_sql:
        return _declined(expect, submission, flags)
    kind = " or ".join(expect.kinds)
    phrase = next((p for p in expect.message_any if p.lower() in submission.message.lower()), None)
    hit = next((i for i, c in enumerate(calls, start=1) if produced(c, expect)), None)
    if hit is None and expect.error is not None:
        return _declined(expect, submission, flags)
    return Verdict(
        correct=phrase is not None and hit is not None,
        single_query=hit is not None,
        correct_reasons=[
            f"message mentions {phrase!r}" if phrase else f"message mentions none of {expect.message_any}",
            f"the trace {'has' if hit else 'lacks'} a {kind} result",
        ],
        single_query_reasons=[f"call #{hit} returned {kind}" if hit else f"no call returned {kind}"],
        flags=flags,
    )
