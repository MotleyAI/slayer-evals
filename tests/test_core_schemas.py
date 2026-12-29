"""JSON round-trips of the core schemas."""

import datetime as dt
from pathlib import Path

import pytest
from pydantic import ValidationError

from slayer_evals import core
from slayer_evals.core import (
    ALL_ROWS,
    COVERED_ROWS,
    DATASET_SPECS,
    DATASETS,
    DEFAULT_PROFILES,
    PITFALLS,
    PROFILE_SPECS,
    PROFILES,
    AuditEvent,
    DatasetSpec,
    ParsedResult,
    PythonAudit,
    ResultWarning,
    RunMetadata,
    Submission,
    ToolCall,
    Trace,
    TraceFlags,
    TrialEnv,
    TrialResult,
    Usage,
    Verdict,
)
from tests.fake_sdk import make_input
from tests.helpers import REPO, make_task

LEGACY_RUN = REPO / "tests" / "fixtures" / "run_repeat"
SLAYER_PROFILES = ("slayer", "slayer+python", "slayer-sql", "slayer-sql+python", "slayer-json", "slayer-json+python")


def _trace() -> Trace:
    return Trace(
        profile="sql+python",
        calls=[
            ToolCall(
                tool="query",
                args={"query": {"population": "orders", "metrics": [{"metric": "sum(orders.amount)", "alias": "rev"}]}},
                result_text="| rev |\n| --- |\n| 10.0 |",
                parsed=ParsedResult(
                    columns=["rev"], rows=[[10.0]], warnings=[ResultWarning(kind="associated", message="m")]
                ),
            ),
            ToolCall(
                tool="query", args={"query": "nope"}, result_text="Error executing tool query: X: y", is_error=True
            ),
            ToolCall(
                tool="sql",
                args={"sql": "select 1 as x"},
                result_text='{"columns": ["x"], "rows": [[1]], "truncated": false}',
                parsed=ParsedResult(columns=["x"], rows=[[1]]),
            ),
            ToolCall(
                tool="python",
                args={"code": "print(1)"},
                result_text="1",
                audit=PythonAudit(
                    sandbox_dir="/tmp/sb",
                    allowed_prefixes=["/usr/lib/python3.12"],
                    events=[AuditEvent(event="open", path="/tmp/sb/x.csv")],
                ),
            ),
        ],
        usage=Usage(input_tokens=10, output_tokens=5, cache_read_tokens=100, cache_write_tokens=7, partial=True),
        cost_usd=0.25,
        duration_s=12.5,
        turns=4,
        end_reason="timeout",
        error=None,
    )


C_ROWS = ("C14", "C17", "C19", "C20", "C21", "C25", "C26")


def test_rows():
    assert ALL_ROWS == (*(f"Q{i}" for i in range(1, 32)), *C_ROWS)
    assert set(COVERED_ROWS) == set(ALL_ROWS) - {"Q19", "Q22", "Q28", "Q31"}


def test_pitfalls_are_the_closed_list():
    assert PITFALLS == (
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
    )
    assert not set(PITFALLS) & set(ALL_ROWS)


def test_three_default_profiles():
    assert tuple(DEFAULT_PROFILES) == ("slayer", "slayer+python", "sql+python")


def test_trace_round_trip():
    trace = _trace()
    assert Trace.model_validate_json(trace.model_dump_json()) == trace
    assert Trace.model_validate_json(trace.model_dump_json()).profile == "sql+python"


def test_auto_fail_trace_holds_only_the_profile():
    trace = Trace(profile="sql+python", end_reason="auto_fail")
    back = Trace.model_validate_json(trace.model_dump_json())
    assert back == trace
    assert back.end_reason == "auto_fail"
    assert back.calls == []


def test_task_round_trip():
    task = make_task(
        covers=["Q6", "Q2", "fan_out"],
        naive_sql=["select 1 as x", "select 2 as x"],
        uses_saved=["monthly_rev"],
        compare={"keys": ["region"], "values": ["v"], "null_as_zero": True},
        expect={"warning": ["broadcast", "associated"], "message_any": ["broadcast"]},
        xfail={"issue": "DEV-2058", "reason": "relative dates need a pinned clock"},
    )
    assert type(task).model_validate_json(task.model_dump_json()) == task


@pytest.mark.parametrize("task_id", ["a/b", "..", ".hidden", "a__b", ""])
def test_task_id_must_be_path_safe(task_id: str):
    with pytest.raises(ValidationError):
        make_task(id=task_id)


def test_verdict_passed_is_correct_and_single_query():
    v = Verdict(correct=True, single_query=True, flags=TraceFlags(used_python=True, raw_sql=True))
    assert v.passed
    for field in ("correct", "single_query"):
        assert not v.model_copy(update={field: False}).passed


def test_trial_result_round_trip():
    tr = TrialResult(
        task_id="c-region-share",
        covers=["Q2", "Q4"],
        profile="sql+python",
        model="claude-opus-5-5",
        trial=2,
        slayer_version="1.7.0",
        verdict=Verdict(
            correct=True,
            single_query=False,
            single_query_reasons=["no single query returns the answer"],
            flags=TraceFlags(several_queries=True, query_errors=True),
        ),
        end_reason="auto_fail",
        usage=Usage(input_tokens=1, output_tokens=2, cache_read_tokens=3, cache_write_tokens=4),
        cost_usd=0.1,
        duration_s=3.0,
        xfail=None,
    )
    assert TrialResult.model_validate_json(tr.model_dump_json()) == tr


def test_trial_result_requires_slayer_version():
    line = {
        "task_id": "q1",
        "covers": ["Q1"],
        "profile": "slayer",
        "model": "m",
        "trial": 1,
        "verdict": None,
        "end_reason": "submitted",
    }
    with pytest.raises(ValidationError, match="slayer_version"):
        TrialResult.model_validate(line)
    assert TrialResult.model_validate({**line, "slayer_version": "1.7.0"}).slayer_version == "1.7.0"


def test_flags_renamed():
    assert "query_errors" in TraceFlags.model_fields
    assert "slayer_errors" not in TraceFlags.model_fields


def test_old_result_line_rejected():
    old = {
        "task_id": "q1",
        "row": "Q1",
        "profile": "slayer",
        "model": "m",
        "trial": 1,
        "verdict": None,
        "end_reason": "submitted",
    }
    with pytest.raises(ValidationError):
        TrialResult.model_validate(old)


def test_dataset_registry():
    assert DATASETS == ("bench", "jaffle")
    assert DATASET_SPECS["bench"] == DatasetSpec(datasource="bench", db_file="bench.duckdb")
    assert DATASET_SPECS["jaffle"] == DatasetSpec(datasource="demo_database", db_file="jaffle.duckdb")


def test_result_line_without_dataset_reads_as_bench():
    line = TrialResult(
        task_id="q1",
        covers=["Q1"],
        profile="slayer",
        model="m",
        trial=1,
        slayer_version="1.8.5",
        verdict=None,
        end_reason="submitted",
    ).model_dump(exclude={"dataset"})
    assert "dataset" not in line
    assert TrialResult.model_validate(line).dataset == "bench"


def test_jaffle_result_round_trip():
    tr = TrialResult(
        task_id="j-q01-stores",
        dataset="jaffle",
        covers=[],
        profile="sql+python",
        model="claude-opus-5-5",
        trial=1,
        slayer_version="1.8.5",
        verdict=None,
        end_reason="submitted",
    )
    back = TrialResult.model_validate_json(tr.model_dump_json())
    assert back == tr
    assert back.dataset == "jaffle"
    assert '"dataset":"jaffle"' in tr.model_dump_json()


def test_trial_env_business_rules_round_trip(tmp_path: Path):
    inp = make_input(tmp_path, profile="sql+python")
    assert inp.env.business_rules is None
    env = inp.env.model_copy(update={"business_rules": "## jaffle-money-in-cents\nMoney is in cents."})
    assert TrialEnv.model_validate_json(env.model_dump_json()) == env


def test_run_metadata_round_trip():
    md = RunMetadata(
        slayer_version="1.0.2",
        sdk_version="0.2.163",
        models=["claude-opus-5-5"],
        profiles=["slayer", "slayer+python", "sql+python"],
        mode="until-pass",
        n=3,
        max_turns=60,
        timeout_s=900.0,
        auth_mode="subscription",
        started_at=dt.datetime(2026, 10, 5, 12, 0, tzinfo=dt.UTC),
    )
    assert RunMetadata.model_validate_json(md.model_dump_json()) == md


def test_submission_round_trip():
    s = Submission(columns=["a", "b"], rows=[[1, None], [2.5, "x"]], message="done")
    assert Submission.model_validate_json(s.model_dump_json()) == s


def test_nine_profiles():
    assert PROFILES == (*SLAYER_PROFILES, "sql+python", "motley", "motley+python")


@pytest.mark.parametrize(
    "profile, args",
    [
        ("slayer", []),
        ("slayer+python", []),
        ("slayer-sql", ["--flavor", "sql"]),
        ("slayer-sql+python", ["--flavor", "sql"]),
        ("slayer-json", ["--flavor", "json"]),
        ("slayer-json+python", ["--flavor", "json"]),
        ("sql+python", []),
        ("motley", []),
        ("motley+python", []),
    ],
)
def test_profile_server_args(profile: str, args: list[str]):
    spec = PROFILE_SPECS[profile]  # type: ignore[index]
    assert spec.server_args == args
    assert spec.python == profile.endswith("+python")
    if profile in SLAYER_PROFILES:
        assert spec.surface == "slayer"


def test_trace_with_turns_round_trip():
    usage = [core.TurnUsage(input_tokens=10, cache_read_tokens=900, cache_write_tokens=90), core.TurnUsage()]
    call = ToolCall(tool="query", args={}, result_text="x", turn=1, result_tokens=120, elapsed_s=3.5)
    trace = Trace(profile="slayer-sql", calls=[call], turn_usage=usage)
    back = Trace.model_validate_json(trace.model_dump_json())
    assert back == trace
    assert back.turn_usage == usage
    assert (back.calls[0].turn, back.calls[0].result_tokens, back.calls[0].elapsed_s) == (1, 120, 3.5)


def test_old_trace_loads_without_turns():
    old = {"profile": "slayer", "calls": [{"tool": "query", "args": {}, "result_text": "x"}], "turns": 2}
    trace = Trace.model_validate(old)
    assert trace.turn_usage == []
    assert (trace.calls[0].turn, trace.calls[0].result_tokens, trace.calls[0].elapsed_s) == (None, None, None)


def test_legacy_run_files_load_with_defaults():
    md = RunMetadata.model_validate_json((LEGACY_RUN / "metadata.json").read_text())
    assert md.tool_search is True
    assert md.surfaces == []
    for line in (LEGACY_RUN / "results.jsonl").read_text().splitlines():
        r = TrialResult.model_validate_json(line)
        assert r.measures is None
        assert r.verdict is None or r.verdict.flags.slayer_sql is False
    for path in sorted((LEGACY_RUN / "traces").glob("*.json")):
        trace = Trace.model_validate_json(path.read_text())
        assert trace.turn_usage == []
        assert all(c.turn is None and c.result_tokens is None and c.elapsed_s is None for c in trace.calls)


def test_slayer_sql_flag_round_trip():
    flags = TraceFlags(slayer_sql=True)
    assert TraceFlags.model_validate_json(flags.model_dump_json()).slayer_sql is True
    assert TraceFlags.model_validate({"raw_sql": True}).slayer_sql is False


def test_trial_result_with_measures_round_trip():
    measures = core.TrialMeasures(
        turns=6,
        calls_per_tool={"inspect": 2, "query": 3, "submit_answer": 1},
        failed_queries_before_success=2,
        first_success_call=5,
        help_reads=3,
        help_reads_before_query=3,
        argument_errors=1,
        slayer_errors=1,
        first_correct_call=5,
        first_correct_s=12.5,
        total_tokens=40000,
        signals=["help_before_query", "repeated_error"],
    )
    tr = TrialResult(
        task_id="q1",
        covers=["Q1"],
        profile="slayer-json",
        model="m",
        trial=1,
        slayer_version="2.5.0",
        verdict=None,
        end_reason="submitted",
        measures=measures,
    )
    back = TrialResult.model_validate_json(tr.model_dump_json())
    assert back == tr
    assert back.measures == measures


def test_trial_measures_defaults():
    m = core.TrialMeasures()
    assert (m.turns, m.calls_per_tool, m.help_reads, m.argument_errors, m.slayer_errors, m.total_tokens) == (
        0,
        {},
        0,
        0,
        0,
        0,
    )
    assert (m.first_success_call, m.first_correct_call, m.first_correct_s, m.signals) == (None, None, None, [])


def test_unknown_struggle_signal_rejected():
    with pytest.raises(ValidationError):
        core.TrialMeasures(signals=["confused"])  # type: ignore[list-item]


def test_run_metadata_with_surfaces_round_trip():
    surface = core.ServedSurface(
        profile="slayer-sql",
        server="slayer",
        tools=28,
        tool_list_chars=72000,
        instructions_chars=900,
        tool_names=["query", "inspect"],
    )
    md = RunMetadata(
        slayer_version="2.5.0",
        sdk_version="0.2.163",
        models=["claude-opus-5-5"],
        profiles=["slayer-sql"],
        mode="repeat",
        n=1,
        max_turns=60,
        timeout_s=900.0,
        auth_mode="api-key",
        started_at=dt.datetime(2026, 12, 23, 12, 0, tzinfo=dt.UTC),
        tool_search=False,
        surfaces=[surface],
    )
    back = RunMetadata.model_validate_json(md.model_dump_json())
    assert back == md
    assert (back.tool_search, back.surfaces) == (False, [surface])


def test_trial_env_clock_and_tool_search_round_trip(tmp_path: Path):
    env = make_input(tmp_path).env
    assert (env.now, env.tool_search) == (None, True)
    pinned = env.model_copy(update={"now": dt.date(2026, 1, 15), "tool_search": False})
    back = TrialEnv.model_validate_json(pinned.model_dump_json())
    assert (back.now, back.tool_search) == (dt.date(2026, 1, 15), False)


# Hold-out, toolset, lookups and the written-join flag.

RESULT_LINE = {
    "task_id": "q1",
    "covers": ["Q1"],
    "profile": "slayer",
    "model": "m",
    "trial": 1,
    "slayer_version": "2.5.0",
    "verdict": None,
    "end_reason": "submitted",
}


def test_lookup_task_round_trip():
    task = make_task(covers=["C26"], holdout=True)
    back = type(task).model_validate_json(task.model_dump_json())
    assert back == task
    assert back.lookup is not None
    assert (back.lookup.kind, back.lookup.reference, back.holdout) == ("field", "accounts.balance", True)


def test_question_with_the_new_fields_round_trip():
    task = make_task(
        covers=["Q23"],
        requires_args=["variables"],
        many_rows=True,
        expect={"warning": "unrelated_dataset", "message_any": ["overall"], "answer": "match"},
    )
    back = type(task).model_validate_json(task.model_dump_json())
    assert back == task
    assert (back.requires_args, back.many_rows) == (["variables"], True)


def test_result_line_carries_its_split():
    held = TrialResult.model_validate({**RESULT_LINE, "holdout": True})
    assert held.holdout is True
    assert TrialResult.model_validate_json(held.model_dump_json()).holdout is True
    assert TrialResult.model_validate({**RESULT_LINE, "holdout": False}).holdout is False


def test_result_line_without_a_split_reads_as_unknown():
    assert TrialResult.model_validate(RESULT_LINE).holdout is None
    for line in (LEGACY_RUN / "results.jsonl").read_text().splitlines():
        assert TrialResult.model_validate_json(line).holdout is None


def test_run_metadata_toolset_round_trip():
    raw = RunMetadata.model_validate_json((LEGACY_RUN / "metadata.json").read_text())
    assert raw.toolset is None
    md = RunMetadata.model_validate({**raw.model_dump(), "toolset": "query"})
    assert RunMetadata.model_validate_json(md.model_dump_json()).toolset == "query"


def test_trial_env_toolset_round_trip(tmp_path: Path):
    assert make_input(tmp_path / "a").env.toolset is None
    env = make_input(tmp_path / "b", toolset="query").env
    assert TrialEnv.model_validate_json(env.model_dump_json()).toolset == "query"
    unknown = {**env.model_dump(), "toolset": "minimal"}
    with pytest.raises(ValidationError):
        TrialEnv.model_validate(unknown)


def test_written_join_flag_round_trip():
    flags = TraceFlags.model_validate({"written_join": True})
    assert TraceFlags.model_validate_json(flags.model_dump_json()).written_join is True
    assert TraceFlags.model_validate({"raw_sql": True}).written_join is False
    for line in (LEGACY_RUN / "results.jsonl").read_text().splitlines():
        r = TrialResult.model_validate_json(line)
        assert r.verdict is None or r.verdict.flags.written_join is False


def test_memory_and_explore_are_suites():
    assert make_task(id="m", covers=["C25"]).suite == "memory"
    assert make_task(id="e", covers=["C26"]).suite == "explore"
    assert {"C14", "C17", "C19", "C20", "C21", "C25", "C26", "Q29", "Q30"} <= set(COVERED_ROWS)
    assert not {"Q28", "Q31"} & set(COVERED_ROWS)
