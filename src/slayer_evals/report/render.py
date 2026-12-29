"""The markdown report of a run directory: outcome and token pivots, surfaces, per-row and per-task tables, struggle
signals, xfails, totals, failures."""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from slayer_evals.core import (
    ALL_ROWS,
    COVERED_ROWS,
    LOOKUP_ROW,
    MEMORY_ROW,
    PITFALLS,
    PROFILE_SPECS,
    SUITES,
    UNCOVERED_ROWS,
    Profile,
    RunMetadata,
    StruggleSignal,
    Suite,
    ToolCall,
    Trace,
    TrialMeasures,
    TrialResult,
    Verdict,
    error_kind,
    trial_stem,
)

REPORT_FILE = "report.md"
RESULTS_FILE = "results.jsonl"
METADATA_FILE = "metadata.json"
TRACES_DIR = "traces"
DIGEST_CHARS = 240
ROW_TITLES = {
    "Q1": "Coarser grain in the same query",
    "Q2": "Arithmetic across grains",
    "Q3": "Re-aggregation",
    "Q4": "Transforms / time shift",
    "Q5": "Calculated dimensions, filters, order",
    "Q6": "Fields from many models, fan-out safe",
    "Q7": "Deep composition",
    "Q8": "Population inference",
    "Q9": "No silently wrong numbers",
    "Q10": "Filters across one-to-many joins",
    "Q11": "Rolling time windows",
    "Q12": "Aggregates as arguments",
    "Q13": "Order by what you don't show",
    "Q14": "Ranking and streaks",
    "Q15": "Multi-stage queries",
    "Q16": "Inline model extension",
    "Q17": "Saved measures that compose",
    "Q18": "Time-bucket safety",
    "Q19": "Agent & API surface",
    "Q20": "Relative & typed filters",
    "Q21": "Calendar expressions",
    "Q22": "Nested source data",
    "Q23": "Saved queries & refinement",
    "Q24": "Nested / hierarchical results",
    "Q25": "Explicit aggregate locality",
    "Q26": "Metrics without a join path",
    "Q27": "List columns",
    "Q28": "Semantic SQL as a query language",
    "Q29": "Set queries and explicit joins",
    "Q30": "Time zones and time of day",
    "Q31": "Queries by concept (ontologies)",
    "C14": "Custom calendars & granularities",
    "C17": "Drill-down to records",
    "C19": "Shared time axis across facts",
    "C20": "Gap filling / time spine",
    "C21": "Semi-additive measures",
    "C25": "Agent memories",
    "C26": "Smart retrieval",
}
NON_QUERY_TOOLS = ("submit_answer", "python")
JAFFLE_NOTE = (
    "Yann's nao-vs-Motley questions over the Jaffle Shop database. Several depend on business rules (revenue is "
    "pre-tax, the data cut-off, what a new customer is): the raw-SQL profile receives the business rules in its "
    "system prompt, while the SLayer and Motley profiles must find them through search of the stored memories. "
    "Expected failures (xfail) are left out."
)
MEMORY_NOTE = (
    "The `memory` tasks depend on business rules saved as memories in the bench store: the raw-SQL profile receives "
    "these business rules in its system prompt, so there a task tests following a stated rule, while the SLayer and "
    "Motley profiles must find them through search."
)
EXPLORE_NOTE = (
    "An `explore` task is a lookup: it passes by naming the right field, dataset or metric, with no query required. "
    "The lookup of a saved metric fails automatically in the raw-SQL profile (`sql+python`), which has no saved "
    "metrics."
)
CSB = "Correct / single query / both"
NONE = "—"
NOTHING = "None."
ALL = "**all**"
TUNING = "**tuning**"
HOLD_OUT = "**hold-out**"
SIGNAL_LEGEND: dict[StruggleSignal, str] = {
    "help_before_query": "read a help topic before its first query",
    "repeated_error": "two consecutive calls of one tool returned the same error",
    "assembled_answer": "was correct, but from several successful queries rather than one",
    "long_exploration": "made at least {n} calls other than queries, Python and the submission before its first query",
}
LONG_EXPLORATION_CALLS = 5
MEASURE_HEADERS = ("Tokens", "Turns", "Calls", "Help reads", "Argument errors", "Failed queries", "First correct")
TOKENS_NOTE = "`~N tokens` on a call line is an estimate of the tokens its result added to the next turn's prompt."
MOTLEY_NOTE = (
    "Motley's `query` cannot run a saved query by name with `refine` yet (DEV-2260); "
    "saved-query tasks are answered with one inline query."
)


def stem(r: TrialResult) -> str:
    return trial_stem(r.task_id, r.profile, r.model, r.trial)


def suite_of(r: TrialResult) -> Suite:
    """The suite of a trial's task (as `Task.suite`), from its dataset and `covers`."""
    if r.dataset == "jaffle":
        return "jaffle"
    if MEMORY_ROW in r.covers:
        return "memory"
    if LOOKUP_ROW in r.covers:
        return "explore"
    if any(c in PITFALLS for c in r.covers):
        return "trap"
    return "combo" if sum(c in COVERED_ROWS for c in r.covers) >= 2 else "capability"


def _bench(results: list[TrialResult]) -> list[TrialResult]:
    return [r for r in results if r.dataset == "bench"]


def load_results(run_dir: Path) -> list[TrialResult]:
    path = run_dir / RESULTS_FILE
    if not path.exists():
        return []
    return [TrialResult.model_validate_json(x) for x in path.read_text().splitlines() if x.strip()]


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


FLAGS = (
    ("used_python", "Python"),
    ("raw_sql", "Raw SQL"),
    ("slayer_sql", "SLayer SQL"),
    ("written_join", "Written join"),
    ("edited_models", "Dataset edits"),
    ("query_errors", "Query errors"),
    ("several_queries", "Several queries"),
)


def _count(results: list[TrialResult], field: str) -> int:
    return sum(1 for r in results if r.verdict is not None and getattr(r.verdict, field))


def _flag_count(results: list[TrialResult], flag: str) -> int:
    return sum(1 for r in results if r.verdict is not None and getattr(r.verdict.flags, flag))


def _csb(results: list[TrialResult]) -> str:
    """The outcome cell: `correct / single query / both` trial counts."""
    return " / ".join(str(_count(results, f)) for f in ("correct", "single_query", "passed"))


def _num(x: float) -> str:
    return f"{round(x):,}" if abs(x - round(x)) < 0.05 else f"{x:,.1f}"


def _tokens(r: TrialResult) -> int:
    u = r.usage
    return u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens


def _row_table(results: list[TrialResult]) -> list[str]:
    rows = []
    for row in ALL_ROWS:
        title = ROW_TITLES[row]
        blank = [""] * (1 + len(FLAGS))
        if row in UNCOVERED_ROWS:
            rows.append([row, title, "not covered", "", *blank])
            continue
        rs = [r for r in results if row in r.covers]
        if not rs:
            rows.append([row, title, 0, 0, *blank])
            continue
        flags = [_flag_count(rs, f) for f, _ in FLAGS]
        rows.append([row, title, len({r.task_id for r in rs}), len(rs), _csb(rs), *flags])
    return _table(["Row", "Feature", "Tasks", "Trials", CSB, *(h for _, h in FLAGS)], rows)


def _by_task(results: list[TrialResult]) -> dict[str, list[TrialResult]]:
    out: dict[str, list[TrialResult]] = defaultdict(list)
    for r in sorted(results, key=lambda r: (r.task_id, r.trial)):
        out[r.task_id].append(r)
    return dict(sorted(out.items()))


def _mean(values: list[float]) -> str:
    return _num(sum(values) / len(values)) if values else NONE


def _first_correct(measured: list[TrialMeasures]) -> str:
    hits = [m for m in measured if m.first_correct_call is not None]
    if not hits:
        return NONE
    call = f"#{_mean([float(m.first_correct_call or 0) for m in hits])}"
    times = [m.first_correct_s for m in hits if m.first_correct_s is not None]
    return f"{call} · {_mean(times)} s" if times else call


def _measure_cells(results: list[TrialResult]) -> list[str]:
    """Tokens, then the trial measures as means over the trials that recorded them."""
    measured = [r.measures for r in results if r.measures is not None]
    tokens = _mean([float(_tokens(r)) for r in results])
    if not measured:
        return [tokens, *[NONE] * (len(MEASURE_HEADERS) - 1)]
    return [
        tokens,
        _mean([float(m.turns) for m in measured]),
        _mean([float(sum(m.calls_per_tool.values())) for m in measured]),
        _mean([float(m.help_reads) for m in measured]),
        _mean([float(m.argument_errors) for m in measured]),
        _mean([float(m.failed_queries_before_success) for m in measured]),
        _first_correct(measured),
    ]


def _task_table(results: list[TrialResult], md: RunMetadata) -> list[str]:
    tasks = _by_task(results)
    if md.mode == "repeat":
        rows = []
        for tid, rs in tasks.items():
            k, n = sum(r.passed for r in rs), len(rs)
            head = [tid, suite_of(rs[0]), _covers(rs[0]), n, _csb(rs), f"{(k / n) ** md.n:.3f}"]
            rows.append([*head, *_measure_cells(rs)])
        return _table(["Task", "Suite", "Covers", "Trials", CSB, f"pass^{md.n}", *MEASURE_HEADERS], rows)
    rows = [
        [
            tid,
            suite_of(rs[0]),
            _covers(rs[0]),
            len(rs),
            _csb(rs),
            "yes" if rs[0].passed else "no",
            "yes" if any(r.passed for r in rs) else "no",
            *_measure_cells(rs),
        ]
        for tid, rs in tasks.items()
    ]
    return _table(["Task", "Suite", "Covers", "Attempts", CSB, "First try", "Eventual", *MEASURE_HEADERS], rows)


def _section(results: list[TrialResult], md: RunMetadata, profile: Profile, model: str) -> list[str]:
    scored = [r for r in results if r.profile == profile and r.model == model and r.xfail is None]
    out = [f"## `{profile}` · `{model}`", ""]
    if PROFILE_SPECS[profile].surface == "motley":
        out += [MOTLEY_NOTE, ""]
    if not any(r.profile == profile and r.model == model for r in results):
        return [*out, "No trials.", ""]
    out += ["A task counts under every row it covers, so a multi-row task adds to several rows.", ""]
    out += _row_table(_bench(scored)) + [""]
    if scored:
        out += _task_table(scored, md) + [""]
    return out


def _covers(r: TrialResult) -> str:
    return ", ".join(r.covers) or "—"


def _scored(results: list[TrialResult]) -> list[TrialResult]:
    return [r for r in results if r.xfail is None]


def _with_trial_models(md: RunMetadata, results: list[TrialResult]) -> RunMetadata:
    """`md` narrowed to the models that have trials (all of them when none has), for the pivots' columns."""
    models = [m for m in md.models if any(r.model == m for r in results)] or md.models
    return md.model_copy(update={"models": models})


def _columns(md: RunMetadata) -> list[tuple[Profile, str]]:
    return [(p, m) for p in md.profiles for m in md.models]


def _column_headers(md: RunMetadata) -> list[str]:
    return [f"`{p}`" + (f" · `{m}`" if len(md.models) > 1 else "") for p, m in _columns(md)]


def _pivot(
    label: str,
    keyed: list[tuple[str, list[TrialResult]]],
    md: RunMetadata,
    cell: Callable[[list[TrialResult]], str],
    trials_in_cells: bool = True,
) -> list[str]:
    """Rows by `keyed` label, one column per profile (and model); a trials column when every cell has as many, else
    (with `trials_in_cells`) each cell followed by its trial count."""
    rows = []
    for key, rs in keyed:
        groups = [[r for r in rs if (r.profile, r.model) == c] for c in _columns(md)]
        sizes = {len(g) for g in groups if g}
        uniform = len(sizes) == 1 or not trials_in_cells
        cells = [NONE if not g else cell(g) if uniform else f"{cell(g)} of {len(g)}" for g in groups]
        rows.append([key, next(iter(sizes)) if len(sizes) == 1 else NONE, *cells])
    return _table([label, "Trials", *_column_headers(md)], rows)


def _tokens_cell(results: list[TrialResult]) -> str:
    """Pass rate · tokens per task · tokens per pass."""
    passes = sum(r.passed for r in results)
    total = sum(_tokens(r) for r in results)
    per_pass = f"{total / passes:,.0f}" if passes else NONE
    return f"{100 * passes / len(results):.0f} % · {total / len(results):,.0f} · {per_pass}"


def _by_suite(results: list[TrialResult]) -> list[tuple[str, list[TrialResult]]]:
    present = {suite_of(r) for r in results}
    keyed: list[tuple[str, list[TrialResult]]] = [
        (s, [r for r in results if suite_of(r) == s]) for s in SUITES if s in present
    ]
    return [*keyed, (ALL, results), *_by_split(results)]


def _by_split(results: list[TrialResult]) -> list[tuple[str, list[TrialResult]]]:
    """The tuning and hold-out parts a run holds trials of; none when some line does not carry its split."""
    if any(r.holdout is None for r in results):
        return []
    parts = [(TUNING, [r for r in results if not r.holdout]), (HOLD_OUT, [r for r in results if r.holdout])]
    return [(label, rs) for label, rs in parts if rs]


def _suite_notes(results: list[TrialResult]) -> list[str]:
    present = {suite_of(r) for r in results}
    notes = [note for suite, note in (("memory", MEMORY_NOTE), ("explore", EXPLORE_NOTE)) if suite in present]
    return [line for note in notes for line in (note, "")]


def _pitfall_table(results: list[TrialResult], md: RunMetadata) -> list[str]:
    results = _bench(results)
    keyed = [(p, [r for r in results if p in r.covers]) for p in PITFALLS]
    keyed = [(p, rs) for p, rs in keyed if rs]
    if not keyed:
        return []
    return ["### Traps by pitfall", "", *_pivot("Pitfall", keyed, md, _csb), ""]


def _headline(results: list[TrialResult], md: RunMetadata) -> list[str]:
    return [
        "## Results by suite",
        "",
        (
            "Every count in this report reads *correct / single query / both*: how many trials met each check, and "
            "how many met both, which is a pass. **Correct** is the cross-profile comparison: every profile can reach "
            "a correct answer. **Single query** is not equally hard across profiles, since one raw SQL statement can "
            "express almost any answer, while SLayer needs its DSL to do the same in one query. Expected failures "
            "(xfail) are left out."
        ),
        "",
        *_pivot("Suite", _by_suite(results), md, _csb),
        "",
        *_suite_notes(results),
        *_pitfall_table(results, md),
        "## Tokens by suite",
        "",
        (
            "Each cell reads pass rate · tokens per task · tokens per pass, where a trial's tokens are its input, "
            "cache read, cache write and output tokens; tokens per pass is the cell's total over its passes."
        ),
        "",
        *_pivot("Suite", _by_suite(results), md, _tokens_cell, trials_in_cells=False),
        "",
    ]


def _jaffle_section(results: list[TrialResult]) -> list[str]:
    jaffle = [r for r in results if r.dataset == "jaffle"]
    if not jaffle:
        return []
    groups: dict[tuple[str, str, str], list[TrialResult]] = defaultdict(list)
    for r in jaffle:
        groups[(r.task_id, r.profile, r.model)].append(r)
    rows = [[t, f"`{p}`", f"`{m}`", len(rs), _csb(rs)] for (t, p, m), rs in sorted(groups.items())]
    return [
        "## Jaffle Shop sub-suite",
        "",
        JAFFLE_NOTE,
        "",
        *_table(["Task", "Profile", "Model", "Trials", CSB], rows),
        "",
    ]


def _signals_cell(results: list[TrialResult]) -> str:
    counts = Counter(s for r in results if r.measures is not None for s in r.measures.signals)
    return ", ".join(s + (f" ×{counts[s]}" if counts[s] > 1 else "") for s in SIGNAL_LEGEND if counts[s])


def _struggle_section(results: list[TrialResult], md: RunMetadata) -> list[str]:
    legend = "; ".join(f"`{s}`: the trial {text.format(n=LONG_EXPLORATION_CALLS)}" for s, text in SIGNAL_LEGEND.items())
    out = [
        "## Struggle signals",
        "",
        f"Tasks where some scored trial raised a signal, with a count when several trials raised it. {legend}.",
        "",
    ]
    rows = []
    for tid, rs in _by_task(results).items():
        cells = [_signals_cell([r for r in rs if (r.profile, r.model) == c]) for c in _columns(md)]
        if any(cells):
            rows.append([tid, *cells])
    if not rows:
        return [*out, NOTHING, ""]
    return [*out, *_table(["Task", *_column_headers(md)], rows), ""]


def _xfail_section(results: list[TrialResult]) -> list[str]:
    xf = [r for r in results if r.xfail is not None]
    out = ["## Expected failures (xfail)", ""]
    if not xf:
        return [*out, NOTHING, ""]
    out.append("These tasks run but are left out of the pass counts until the linked issue is fixed.")
    out.append("")
    groups: dict[tuple[str, str, str, str], list[TrialResult]] = defaultdict(list)
    for r in xf:
        groups[(r.task_id, r.xfail or "", r.profile, r.model)].append(r)
    rows = [[t, issue, p, m, len(rs), _csb(rs)] for (t, issue, p, m), rs in sorted(groups.items())]
    return [*out, *_table(["Task", "Issue", "Profile", "Model", "Trials", CSB], rows), ""]


def _totals(results: list[TrialResult]) -> list[str]:
    u = [r.usage for r in results]
    cost = sum(r.cost_usd or 0.0 for r in results)
    partial = sum(1 for x in u if x.partial)
    rows = [
        ["Trials", len(results)],
        ["Input tokens", sum(x.input_tokens for x in u)],
        ["Output tokens", sum(x.output_tokens for x in u)],
        ["Cache read tokens", sum(x.cache_read_tokens for x in u)],
        ["Cache write tokens", sum(x.cache_write_tokens for x in u)],
        ["Cost (USD)", f"{cost:.2f}"],
        ["Duration (s)", f"{sum(r.duration_s for r in results):.0f}"],
    ]
    if partial:
        rows.append(["Trials with partial usage", partial])
    return ["## Totals", "", *_table(["Total", "Value"], rows), ""]


def _clip(text: str) -> str:
    return text if len(text) <= DIGEST_CHARS else text[: DIGEST_CHARS - 1] + "…"


def _query_digest(args: dict[str, Any]) -> str:
    query = args.get("query")
    if isinstance(query, str):
        refine = args.get("refine")
        return f"saved query {query}" + (f" refined by {json.dumps(refine)}" if refine else "")
    stages = query if isinstance(query, list) else [query]
    return " ; ".join(_stage_digest(s) for s in stages if isinstance(s, dict)) or json.dumps(args)


def _stage_digest(stage: dict[str, Any]) -> str:
    source = stage.get("population") or stage.get("source_model") or "(no population)"
    fields = [source if isinstance(source, str) else json.dumps(source)]
    for key in ("dimensions", "time_dimensions", "metrics", "measures", "filters", "order"):
        if stage.get(key):
            fields.append(f"{key}={json.dumps(stage[key], separators=(',', ':'))}")
    return " ".join(fields)


def _what(tool: str, args: dict[str, Any]) -> str:
    if tool == "query" and isinstance(args.get("sql"), str) and args["sql"].strip():
        return "SLayer SQL " + " ".join(args["sql"].split())
    if tool == "query":
        return _query_digest(args)
    if tool == "sql" and isinstance(args.get("sql"), str):
        return " ".join(args["sql"].split())
    return json.dumps(args, separators=(",", ":"))


def _got(c: ToolCall) -> str:
    if c.is_error:
        kind = error_kind(c.result_text)
        got = f"error {kind}" if kind else "error"
    elif c.parsed is not None:
        got = f"{len(c.parsed.rows)} rows" + "".join(f", {w.kind} warning" for w in c.parsed.warnings)
    else:
        got = "ok"
    return got if c.result_tokens is None else f"{got} · ~{c.result_tokens:,} tokens"


def call_digest(trace: Trace) -> list[str]:
    """One line per SLayer, Motley or `sql` call: what was asked, what came back and its estimated result tokens."""
    return [
        f"#{i} `{c.tool}` {_clip(_what(c.tool, c.args))} → {_got(c)}"
        for i, c in enumerate(trace.calls, start=1)
        if c.tool not in NON_QUERY_TOOLS
    ]


def _load_trace(run_dir: Path, r: TrialResult) -> Trace | None:
    path = run_dir / TRACES_DIR / f"{stem(r)}.json"
    return Trace.model_validate_json(path.read_text()) if path.exists() else None


def _failures(run_dir: Path, results: list[TrialResult]) -> list[str]:
    failed = [r for r in results if not r.passed]
    out = ["## Failed trials", ""]
    if not failed:
        return [*out, NOTHING, ""]
    traces = {stem(r): _load_trace(run_dir, r) for r in failed}
    if any(c.result_tokens is not None for t in traces.values() if t for c in t.calls):
        out += [TOKENS_NOTE, ""]
    for r in sorted(failed, key=lambda r: (r.task_id, r.profile, r.model, r.trial)):
        out += _failure_entry(r, traces[stem(r)])
    return [*out, ""]


def _verdict_lines(v: Verdict | None) -> list[str]:
    if v is None:
        return ["  - no verdict"]
    out = [
        f"  - {name}: {'; '.join(reasons) or 'failed'}"
        for name, ok, reasons in (
            ("correct", v.correct, v.correct_reasons),
            ("single query", v.single_query, v.single_query_reasons),
        )
        if not ok
    ]
    raised = [h for f, h in FLAGS if getattr(v.flags, f)]
    return out + ([f"  - flags: {', '.join(raised)}"] if raised else [])


def _failure_entry(r: TrialResult, trace: Trace | None) -> list[str]:
    tag = f" · xfail {r.xfail}" if r.xfail else ""
    out = [f"- **{r.task_id}** ({_covers(r)}) · {r.profile} · {r.model} · trial {r.trial} · {r.end_reason}{tag}"]
    out += _verdict_lines(r.verdict)
    if trace is not None:
        if trace.error:
            out.append(f"  - error: {trace.error}")
        out += [f"  - {line}" for line in call_digest(trace)] or ["  - no query calls"]
    return out


def _slayer_versions(results: list[TrialResult]) -> str:
    """The results' SLayer version, or each version with its trial count when they differ."""
    counts = Counter(r.slayer_version for r in results)
    if len(counts) == 1:
        return next(iter(counts))
    return ", ".join(f"{v} ({n} trials)" for v, n in sorted(counts.items(), key=lambda vn: _version_key(vn[0])))


def _version_key(version: str) -> tuple[tuple[int, int | str], ...]:
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"[.\-+]", version))


def _metadata(md: RunMetadata, results: list[TrialResult]) -> list[str]:
    mode = f"{md.mode}, N = {md.n}"
    rows = [
        ["SLayer", _slayer_versions(results) if results else md.slayer_version],
        ["Agent SDK", md.sdk_version],
        ["Models", ", ".join(md.models)],
        ["Profiles", ", ".join(md.profiles)],
        ["Mode", mode],
        ["Budgets", f"{md.max_turns} turns, {md.timeout_s:g} s per trial"],
        ["Auth", md.auth_mode],
        ["Tool search", "on" if md.tool_search else "off"],
        *([["Toolset", md.toolset]] if md.toolset else []),
        ["Started", md.started_at.strftime("%Y-%m-%d %H:%M UTC")],
        ["Trials", len(results)],
    ]
    if md.motley_url is not None:
        rows.append(["Motley MCP", md.motley_url])
    if md.motley_server_info is not None:
        rows.append(["MCP server info", md.motley_server_info])
    return _table(["Run", ""], rows)


def _surfaces(md: RunMetadata) -> list[str]:
    if not md.surfaces:
        return []
    rows = [
        [f"`{s.profile}`", f"`{s.server}`", s.tools, f"{s.tool_list_chars:,}", f"{s.instructions_chars:,}"]
        for s in md.surfaces
    ]
    return [
        (
            "Each profile's MCP servers as served at the start of the run: the tool count, the characters of the tool "
            "list (each tool's name, description and input schema) and of the server's instructions."
        ),
        "",
        *_table(["Profile", "Server", "Tools", "Tool-list chars", "Instructions chars"], rows),
        "",
    ]


def render_report(run_dir: Path) -> str:
    md = RunMetadata.model_validate_json((run_dir / METADATA_FILE).read_text())
    results = load_results(run_dir)
    out = ["# SLayer capability benchmark report", ""]
    if md.n == 1:
        out += [
            "> **Single-trial snapshot:** every task ran once per profile and model, so individual rates are noisy.",
            "",
        ]
    out += [*_metadata(md, results), ""]
    out += _surfaces(md)
    out += [
        (
            "A trial passes when its answer is **correct** (the submitted table matches the truth) and is a "
            "**single query**'s result (the own result of one SLayer query or one SQL statement matches the truth, "
            "with no combining or post-processing). The flag columns count trials that used Python, used raw SQL, used "
            "SLayer SQL, wrote a join themselves, edited datasets, hit query errors or ran several queries; they do "
            "not affect passing."
        ),
        "",
    ]
    pivots = _with_trial_models(md, results)
    out += _headline(_scored(results), pivots)
    out += _jaffle_section(_scored(results))
    for profile in md.profiles:
        for model in md.models:
            out += _section(results, md, profile, model)
    out += _struggle_section(_scored(results), pivots)
    out += _xfail_section(results)
    out += _totals(results)
    out += _failures(run_dir, results)
    return "\n".join(out).rstrip() + "\n"


def write_report(run_dir: Path) -> Path:
    path = run_dir / REPORT_FILE
    path.write_text(render_report(run_dir))
    return path
