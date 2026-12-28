"""Markdown report from a run directory."""

import json
import re
import shutil
import socket
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from slayer_evals.core import Profile, ToolCall, Trace, TrialResult, Verdict
from slayer_evals.report import render_report, write_report
from tests.helpers import REPO

FIXTURES = REPO / "tests" / "fixtures"
MODEL = "claude-opus-5-5"
OTHER_MODEL = "claude-sonnet-5"
RAW = "sql+python"


def section(report: str, profile: str, model: str = MODEL) -> str:
    """The `## ` section for one profile and model, up to the next `## ` heading."""
    out: list[str] = []
    inside = False
    for line in report.splitlines():
        if line.startswith("## "):
            inside = f"`{profile}`" in line and f"`{model}`" in line
            continue
        if inside:
            out.append(line)
    assert out, f"no section for {profile}"
    return "\n".join(out)


def tables(text: str) -> list[list[list[str]]]:
    """Markdown tables in `text` as lists of cell rows (header first, separator dropped)."""
    found: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines() + [""]:
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not all(set(c) <= set("-: ") for c in cells):
                current.append(cells)
        elif current:
            found.append(current)
            current = []
    return found


def table_with(text: str, *headers: str) -> list[dict[str, str]]:
    for t in tables(text):
        if all(h in t[0] for h in headers):
            return [dict(zip(t[0], r)) for r in t[1:]]
    raise AssertionError(f"no table with headers {headers}")


def bare(cell: str) -> str:
    return cell.strip("`* ")


CSB = "Correct / single query / both"


def split_csb(cell: str) -> dict[str, str]:
    """A `correct / single query / both` cell as its three counts; blanks when the cell is empty."""
    parts = cell.split(" / ") if cell else ["", "", ""]
    return dict(zip(("Correct", "Single query", "Passed"), parts, strict=True))


def row_counts(report: str, profile: str, row: str, model: str = MODEL) -> dict[str, str]:
    rows = table_with(section(report, profile, model), "Row", "Tasks", "Trials", CSB, "Raw SQL", "Query errors")
    (match,) = [r for r in rows if r["Row"] == row]
    return {**match, **split_csb(match[CSB])}


def block(report: str, title: str) -> str:
    """The `## <title>` section, up to the next `## ` heading."""
    lines = report.splitlines()
    start = lines.index(f"## {title}")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start:end])


def pivot_cell(text: str, label: str, key: str, profile: str, model: str | None = MODEL) -> str:
    """A cell of a pivot whose first column is `label`; `model=None` for a single-model run's headers."""
    (match,) = [r for r in table_with(text, label, "Trials") if bare(r[label]) == key]
    return match[f"`{profile}`" + (f" · `{model}`" if model else "")]


def suite_cell(report: str, suite: str, profile: str, model: str | None = MODEL) -> str:
    return pivot_cell(block(report, "Results by suite"), "Suite", suite, profile, model)


def suite_trials(report: str, suite: str) -> str:
    (match,) = [
        r for r in table_with(block(report, "Results by suite"), "Suite", "Trials") if bare(r["Suite"]) == suite
    ]
    return match["Trials"]


def headline_suites(report: str) -> set[str]:
    return {bare(r["Suite"]) for r in table_with(block(report, "Results by suite"), "Suite", "Trials")} - {"all"}


def pitfall_cell(report: str, pitfall: str, profile: str, model: str | None = MODEL) -> str:
    return pivot_cell(report, "Pitfall", pitfall, profile, model)


def failures(report: str) -> str:
    lines = report.splitlines()
    start = next(
        i for i, x in enumerate(lines) if x.startswith("#") and "fail" in x.lower() and "xfail" not in x.lower()
    )
    return "\n".join(lines[start:])


@pytest.fixture
def repeat_report() -> str:
    return render_report(FIXTURES / "run_repeat")


def test_metadata(repeat_report: str):
    for text in ("1.0.2", "0.2.163", MODEL, "repeat", "subscription", "2026-10-05", "60", "900", RAW):
        assert text in repeat_report, text


def test_headline_suite_table(repeat_report: str):
    assert suite_cell(repeat_report, "capability", "slayer") == "9 / 6 / 6 of 9"
    assert suite_cell(repeat_report, "capability", "slayer+python") == "6 / 5 / 5 of 6"
    assert suite_cell(repeat_report, "capability", RAW) == "5 / 4 / 4 of 9"
    assert suite_cell(repeat_report, "capability", "slayer", OTHER_MODEL) == "3 / 0 / 0 of 3"
    assert (suite_trials(repeat_report, "combo"), suite_cell(repeat_report, "combo", "slayer")) == ("3", "3 / 3 / 3")
    assert suite_cell(repeat_report, "combo", RAW) == "1 / 1 / 1"
    assert suite_cell(repeat_report, "trap", "slayer") == "6 / 5 / 5 of 6"
    assert suite_cell(repeat_report, "trap", "slayer+python") == "2 / 2 / 2 of 3"
    assert suite_cell(repeat_report, "trap", RAW) == "1 / 1 / 1 of 6"
    assert suite_trials(repeat_report, "capability") == "—"


def test_headline_suite_table_empty_column(repeat_report: str):
    assert suite_cell(repeat_report, "capability", "slayer+python", OTHER_MODEL) == "—"


def test_headline_suite_table_single_model(tmp_path: Path):
    run = tmp_path / "run"
    shutil.copytree(FIXTURES / "run_repeat", run)
    md = json.loads((run / "metadata.json").read_text())
    md["models"] = [MODEL]
    (run / "metadata.json").write_text(json.dumps(md))
    lines = [
        x
        for x in (run / "results.jsonl").read_text().splitlines()
        if json.loads(x)["model"] == MODEL and json.loads(x)["profile"] != "slayer+python"
    ]
    (run / "results.jsonl").write_text("\n".join(lines) + "\n")
    report = render_report(run)
    assert suite_trials(report, "capability") == "9"
    assert suite_cell(report, "capability", "slayer", None) == "9 / 6 / 6"
    assert suite_cell(report, "capability", RAW, None) == "5 / 4 / 4"
    assert suite_cell(report, "capability", "slayer+python", None) == "—"
    assert (suite_trials(report, "all"), suite_cell(report, "all", "slayer", None)) == ("18", "18 / 14 / 14")


def test_outcome_cells_explained_once(repeat_report: str):
    assert repeat_report.count("*correct / single query / both*") == 1


def test_headline_comes_first_and_names_correct_as_the_comparison(repeat_report: str):
    suite_at = repeat_report.index("| Suite")
    assert suite_at < repeat_report.index("## `slayer`")
    assert re.search(r"correct.{0,300}(cross-profile|across (the )?profiles)", repeat_report, re.IGNORECASE | re.DOTALL)


def test_pitfall_table(repeat_report: str):
    assert pitfall_cell(repeat_report, "fan_out", "slayer") == "3 / 3 / 3"
    assert pitfall_cell(repeat_report, "fan_out", "slayer+python") == "2 / 2 / 2"
    assert pitfall_cell(repeat_report, "fan_out", RAW) == "0 / 0 / 0"
    assert pitfall_cell(repeat_report, "chasm", "slayer") == "3 / 2 / 2"
    assert pitfall_cell(repeat_report, "chasm", "slayer+python") == "—"
    assert pitfall_cell(repeat_report, "chasm", RAW) == "1 / 1 / 1"
    (fan,) = [r for r in table_with(repeat_report, "Pitfall", "Trials") if bare(r["Pitfall"]) == "fan_out"]
    assert fan["Trials"] == "3"


def test_row_counts_per_profile(repeat_report: str):
    q1 = row_counts(repeat_report, "slayer", "Q1")
    assert (q1["Tasks"], q1["Trials"], q1["Correct"], q1["Single query"], q1["Passed"], q1["Raw SQL"]) == (
        "1",
        "3",
        "3",
        "3",
        "3",
        "0",
    )
    q1p = row_counts(repeat_report, "slayer+python", "Q1")
    assert (q1p["Single query"], q1p["Passed"], q1p["Raw SQL"], q1p["Several queries"]) == ("2", "2", "1", "1")
    raw = row_counts(repeat_report, RAW, "Q1")
    assert (raw["Trials"], raw["Correct"], raw["Single query"], raw["Passed"]) == ("3", "2", "1", "1")
    assert (raw["Raw SQL"], raw["Query errors"], raw["Several queries"], raw["Python"]) == ("3", "1", "1", "1")


def test_multi_row_tasks_count_under_every_row(repeat_report: str):
    q2 = row_counts(repeat_report, "slayer", "Q2")
    assert (q2["Tasks"], q2["Trials"], q2["Passed"]) == ("1", "3", "3")
    q4 = row_counts(repeat_report, "slayer", "Q4")
    assert (q4["Tasks"], q4["Trials"], q4["Correct"], q4["Single query"], q4["Passed"]) == ("2", "6", "6", "3", "3")
    q6 = row_counts(repeat_report, RAW, "Q6")
    assert (q6["Tasks"], q6["Trials"], q6["Correct"], q6["Passed"]) == ("2", "6", "1", "1")
    assert "every row it covers" in section(repeat_report, "slayer").lower()


def test_one_multi_row_trial(tmp_path: Path):
    run = tmp_path / "run"
    (run / "traces").mkdir(parents=True)
    md = json.loads((FIXTURES / "run_repeat" / "metadata.json").read_text())
    (run / "metadata.json").write_text(json.dumps({**md, "models": [MODEL], "profiles": ["slayer"], "n": 1}))
    line = next(
        x
        for x in (FIXTURES / "run_repeat" / "results.jsonl").read_text().splitlines()
        if json.loads(x)["task_id"] == "c24-a" and json.loads(x)["profile"] == "slayer"
    )
    assert json.loads(line)["covers"] == ["Q2", "Q4"]
    (run / "results.jsonl").write_text(line + "\n")
    report = render_report(run)
    for row in ("Q2", "Q4"):
        counts = row_counts(report, "slayer", row)
        assert (counts["Tasks"], counts["Trials"], counts["Passed"]) == ("1", "1", "1"), row
    assert row_counts(report, "slayer", "Q1")["Trials"] == "0"
    assert suite_cell(report, "combo", "slayer", None) == "1 / 1 / 1"


def test_uncovered_rows(repeat_report: str):
    for row in ("Q19", "Q22"):
        line = next(x for x in section(repeat_report, "slayer").splitlines() if f"| {row} |" in x)
        assert "not covered" in line


def test_flag_column_renamed(repeat_report: str):
    assert "SLayer errors" not in repeat_report
    assert "Query errors" in repeat_report
    assert "Model edits" not in repeat_report
    assert "Dataset edits" in section(repeat_report, "slayer")


def test_repeat_pass_rate(repeat_report: str):
    tasks = table_with(section(repeat_report, "slayer+python"), "Task", "Suite", "Trials", CSB, "pass^3")
    q1 = next(r for r in tasks if "q1-a" in r["Task"])
    assert (q1["Trials"], split_csb(q1[CSB])["Passed"]) == ("3", "2")
    all_pass = next(r for r in tasks if "q4-a" in r["Task"])
    assert (all_pass["Trials"], all_pass[CSB]) == ("3", "3 / 3 / 3")
    assert q1["pass^3"] != all_pass["pass^3"]
    plain = table_with(section(repeat_report, "slayer"), "Task", CSB, "pass^3")
    assert next(r for r in plain if "q1-a" in r["Task"])["pass^3"] == all_pass["pass^3"]


def test_task_table_shows_suites(repeat_report: str):
    tasks = {bare(r["Task"]): r for r in table_with(section(repeat_report, RAW), "Task", "Suite", CSB)}
    assert bare(tasks["q1-a"]["Suite"]) == "capability"
    assert bare(tasks["c24-a"]["Suite"]) == "combo"
    assert bare(tasks["t1-fan"]["Suite"]) == "trap"
    assert split_csb(tasks["q1-a"][CSB])["Passed"] == "1"
    assert split_csb(tasks["s23-a"][CSB])["Passed"] == "0"


def test_models_reported_separately(repeat_report: str):
    other = row_counts(repeat_report, "slayer", "Q1", model=OTHER_MODEL)
    assert (other["Trials"], other["Single query"], other["Passed"]) == ("3", "0", "0")
    assert row_counts(repeat_report, "slayer", "Q1")["Passed"] == "3"


def test_xfail_section(repeat_report: str):
    assert "DEV-2058" in repeat_report
    heading = next(i for i, x in enumerate(repeat_report.splitlines()) if x.startswith("#") and "xfail" in x.lower())
    rest = "\n".join(repeat_report.splitlines()[heading:])
    assert "x20" in rest
    xf = table_with(rest, "Task", "Issue", "Trials", CSB)
    assert {(r["Profile"], r["Trials"], r[CSB]) for r in xf} == {
        ("slayer", "3", "0 / 0 / 0"),
        ("slayer+python", "3", "0 / 0 / 0"),
    }
    for profile in ("slayer", "slayer+python"):
        assert all("x20" not in r["Task"] for r in table_with(section(repeat_report, profile), "Task", CSB))


def test_totals_count_auto_failed_trials(repeat_report: str):
    totals = {r["Total"]: r["Value"] for r in table_with(repeat_report, "Total", "Value")}
    assert totals["Trials"] == "54"
    assert totals["Input tokens"] == "51000"
    assert totals["Cost (USD)"] == "12.75"
    assert totals["Duration (s)"] == "1530"


def test_failures_listed_with_reasons_and_calls(repeat_report: str):
    assert "no single query returns the answer" in repeat_report
    text = failures(repeat_report)
    assert "q4-a" in text
    assert "sum(amount)" in text
    assert text.count("flags: Raw SQL, Dataset edits, Several queries") == 1
    assert text.count("no single query returns the answer") >= 6


def test_every_failed_trial_listed_with_its_reasons(repeat_report: str):
    entries = {}
    for e in failures(repeat_report).split("\n- **")[1:]:
        head = e.split("\n", 1)[0]
        tid = head.split("**", 1)[0]
        trial = head.rsplit("trial ", 1)[1].split(" ", 1)[0]
        profile, model = head.split(" · ")[1:3]
        entries[(tid, profile, model, trial)] = e
    lines = (FIXTURES / "run_repeat" / "results.jsonl").read_text().splitlines()
    failed = [r for r in map(json.loads, lines) if not (r["verdict"]["correct"] and r["verdict"]["single_query"])]
    assert len(entries) == len(failed)
    for r in failed:
        e = entries[(r["task_id"], r["profile"], r["model"], str(r["trial"]))]
        v = r["verdict"]
        for ok, reasons in ((v["correct"], v["correct_reasons"]), (v["single_query"], v["single_query_reasons"])):
            if not ok:
                assert "; ".join(reasons) in e, (r["task_id"], r["profile"], r["trial"])


def test_failures_digest_sql_calls(repeat_report: str):
    text = failures(repeat_report)
    raw_q1 = text.split("**q1-a**")
    entry = next(e for e in raw_q1 if f"{RAW} · {MODEL} · trial 2" in e.split("\n", 1)[0])
    entry = entry.split("\n- **")[0]
    assert "`sql`" in entry
    assert "select region, count(*) as n from orders_flat group by 1" in entry


def test_auto_failed_trials_listed(repeat_report: str):
    text = failures(repeat_report)
    entries = [e for e in text.split("- **")[1:] if e.startswith("s23-a**") and RAW in e.split("\n", 1)[0]]
    assert len(entries) == 3
    for e in entries:
        assert "auto_fail" in e.split("\n", 1)[0]
        assert "monthly_rev" in e


def test_not_single_trial(repeat_report: str):
    assert "single-trial snapshot" not in repeat_report.lower()


def test_single_trial_label(tmp_path: Path):
    run = tmp_path / "run"
    shutil.copytree(FIXTURES / "run_repeat", run)
    md = json.loads((run / "metadata.json").read_text())
    md["n"] = 1
    (run / "metadata.json").write_text(json.dumps(md))
    lines = [x for x in (run / "results.jsonl").read_text().splitlines() if json.loads(x)["trial"] == 1]
    (run / "results.jsonl").write_text("\n".join(lines) + "\n")
    assert "single-trial snapshot" in render_report(run).lower()


def test_until_pass_report():
    report = render_report(FIXTURES / "run_until_pass")
    assert "pass^" not in report
    assert "Pass rate" not in report
    tasks = table_with(section(report, "slayer"), "Task", "First try", "Eventual", "Attempts", CSB)
    q1 = next(r for r in tasks if "q1-a" in r["Task"])
    q4 = next(r for r in tasks if "q4-a" in r["Task"])
    assert (q1["Attempts"], q1[CSB]) == ("2", "2 / 1 / 1")
    assert (q4["Attempts"], q4[CSB]) == ("3", "2 / 0 / 0")
    assert q1["First try"] != q1["Eventual"]
    assert q4["First try"] == q4["Eventual"]


def test_until_pass_auto_fail_is_one_attempt():
    report = render_report(FIXTURES / "run_until_pass")
    tasks = {bare(r["Task"]): r for r in table_with(section(report, RAW), "Task", "First try", "Eventual", "Attempts")}
    assert (tasks["s23-a"]["First try"], tasks["s23-a"]["Eventual"], tasks["s23-a"]["Attempts"]) == ("no", "no", "1")
    assert (tasks["q1-a"]["First try"], tasks["q1-a"]["Eventual"], tasks["q1-a"]["Attempts"]) == ("no", "yes", "2")


def test_regenerates_byte_identical_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def refuse(*_a, **_k):
        raise AssertionError("report must not use the network")

    monkeypatch.setattr(socket, "socket", refuse)
    run = tmp_path / "run"
    shutil.copytree(FIXTURES / "run_repeat", run)
    first = write_report(run).read_bytes()
    second = write_report(run).read_bytes()
    assert first == second
    assert (run / "report.md").read_bytes() == first


def run_with(tmp_path: Path, lines: list[dict[str, Any]]) -> Path:
    """A copy of the `run_repeat` fixture holding only `lines` as its results."""
    run = tmp_path / "run"
    shutil.copytree(FIXTURES / "run_repeat", run)
    (run / "results.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    return run


def fixture_lines() -> list[dict[str, Any]]:
    return [json.loads(x) for x in (FIXTURES / "run_repeat" / "results.jsonl").read_text().splitlines()]


def slayer_cell(report: str) -> str:
    rows = table_with(report, "Run")
    (cell,) = [r[""] for r in rows if r["Run"] == "SLayer"]
    return cell


def test_slayer_version_comes_from_the_results_lines(tmp_path: Path):
    lines = [{**x, "slayer_version": "1.7.0"} for x in fixture_lines()]
    assert slayer_cell(render_report(run_with(tmp_path, lines))) == "1.7.0"


def test_mixed_slayer_versions_listed_with_trial_counts(tmp_path: Path):
    lines = fixture_lines()[:5]
    versions = ["1.1.0", "1.1.0", "1.2.0", "1.1.0", "1.2.0"]
    cell = slayer_cell(render_report(run_with(tmp_path, [{**x, "slayer_version": v} for x, v in zip(lines, versions)])))
    assert re.search(r"1\.1\.0\D+3\b", cell), cell
    assert re.search(r"1\.2\.0\D+2\b", cell), cell
    assert cell.index("1.1.0") < cell.index("1.2.0")


def test_results_line_without_slayer_version_rejected(tmp_path: Path):
    lines = [{**x, "slayer_version": "1.7.0"} for x in fixture_lines()]
    del lines[3]["slayer_version"]
    run_dir = run_with(tmp_path, lines)
    with pytest.raises(ValidationError, match="slayer_version"):
        render_report(run_dir)


def test_new_rows_in_the_per_row_table(tmp_path: Path):
    base = next(x for x in fixture_lines() if x["task_id"] == "q1-a" and x["profile"] == "slayer")
    lines = [
        {**base, "task_id": "q26-a", "covers": ["Q26"], "slayer_version": "1.7.0"},
        {**base, "task_id": "q27-a", "covers": ["Q27"], "slayer_version": "1.7.0"},
        {**base, "task_id": "t27-a", "covers": ["Q27", "null_element"], "slayer_version": "1.7.0"},
    ]
    report = render_report(run_with(tmp_path, lines))
    q26 = row_counts(report, "slayer", "Q26")
    q27 = row_counts(report, "slayer", "Q27")
    assert (q26["Feature"], q26["Tasks"], q26["Trials"]) == ("Metrics without a join path", "1", "1")
    assert (q27["Feature"], q27["Tasks"], q27["Trials"]) == ("List columns", "2", "2")
    assert pitfall_cell(report, "null_element", "slayer", None) == "1 / 1 / 1"


MOTLEY_URL = "http://localhost:8000/api/v1/mcp/"
MOTLEY_NOTE = (
    "Motley's `query` cannot run a saved query by name with `refine` yet (DEV-2260); "
    "saved-query tasks are answered with one inline query."
)
BARE_ERROR = "TimeDimensionFieldError: A time dimension must reference a raw date column; 'month' is already bucketed."


def _motley_result(profile: Profile, passed: bool) -> TrialResult:
    verdict = Verdict(
        correct=passed,
        single_query=passed,
        correct_reasons=["rows match" if passed else "message mentions none of ['bucketed']"],
        single_query_reasons=["query #1 returns the answer" if passed else "no call returned TimeDimensionFieldError"],
    )
    return TrialResult(
        task_id="q18-a",
        covers=["Q18"],
        profile=profile,
        model=MODEL,
        trial=1,
        slayer_version="1.8.5",
        verdict=verdict,
        end_reason="submitted",
    )


@pytest.fixture
def motley_report(tmp_path: Path) -> str:
    run = tmp_path / "run"
    (run / "traces").mkdir(parents=True)
    md = json.loads((FIXTURES / "run_repeat" / "metadata.json").read_text())
    md.update(
        models=[MODEL],
        profiles=["slayer", "motley", "motley+python"],
        n=1,
        motley_url=MOTLEY_URL,
        motley_server_info="motley 1.30.0",
    )
    (run / "metadata.json").write_text(json.dumps(md))
    rs = [_motley_result("slayer", True), _motley_result("motley", True), _motley_result("motley+python", False)]
    (run / "results.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in rs))
    failed = ToolCall(
        tool="query",
        args={"query": {"source_model": "orders", "time_dimensions": [{"dimension": "month", "granularity": "year"}]}},
        result_text=BARE_ERROR,
        is_error=True,
    )
    trace = Trace(profile="motley+python", calls=[failed])
    (run / "traces" / f"q18-a__motley+python__{MODEL}__1.json").write_text(trace.model_dump_json())
    return render_report(run)


def test_motley_metadata_rows(motley_report: str):
    rows = {r["Run"]: r[""] for r in table_with(motley_report, "Run")}
    assert rows["Motley MCP"] == MOTLEY_URL
    assert rows["MCP server info"] == "motley 1.30.0"


def test_motley_sections_open_with_the_saved_query_note(motley_report: str):
    for profile in ("motley", "motley+python"):
        first = next(x for x in section(motley_report, profile).splitlines() if x.strip())
        assert first == MOTLEY_NOTE, profile
    assert MOTLEY_NOTE not in section(motley_report, "slayer")
    assert motley_report.count(MOTLEY_NOTE) == 2


def test_failed_motley_call_digest_names_the_bare_error_class(motley_report: str):
    entry = failures(motley_report).split("**q18-a**", 1)[1]
    assert "motley+python" in entry.split("\n", 1)[0]
    assert "`query`" in entry
    assert "error TimeDimensionFieldError" in entry


def test_run_without_motley_has_no_motley_rows_or_note(repeat_report: str):
    assert "Motley" not in repeat_report
    assert "MCP server info" not in repeat_report


# The Jaffle sub-suite


def _jaffle_result(task_id: str, profile: Profile, trial: int, correct: bool, single: bool, model: str = MODEL):
    return TrialResult(
        task_id=task_id,
        dataset="jaffle",
        covers=[],
        profile=profile,
        model=model,
        trial=trial,
        slayer_version="1.8.5",
        verdict=Verdict(correct=correct, single_query=single),
        end_reason="submitted",
    )


JAFFLE_RESULTS = [
    _jaffle_result("j-q01-stores", "slayer", 1, True, True),
    _jaffle_result("j-q01-stores", "slayer", 2, False, False),
    _jaffle_result("j-q01-stores", RAW, 1, True, True),
    _jaffle_result("j-q01-stores", RAW, 2, True, False),
    _jaffle_result("j-c09-brooklyn-cogs-margin", "slayer+python", 1, True, False),
    _jaffle_result("j-c09-brooklyn-cogs-margin", "slayer", 1, True, True, model=OTHER_MODEL),
]


def jaffle_section(report: str) -> str:
    lines = report.splitlines()
    start = next(i for i, x in enumerate(lines) if x.startswith("#") and "jaffle" in x.lower())
    level = lines[start].split(" ", 1)[0]
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if lines[i].startswith("#") and len(lines[i].split(" ", 1)[0]) <= len(level)
        ),
        len(lines),
    )
    return "\n".join(lines[start:end])


@pytest.fixture
def mixed_run(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    shutil.copytree(FIXTURES / "run_repeat", run)
    with (run / "results.jsonl").open("a") as f:
        for r in JAFFLE_RESULTS:
            f.write(r.model_dump_json() + "\n")
    return run


def test_jaffle_headline_row(mixed_run: Path):
    report = render_report(mixed_run)
    assert suite_cell(report, "jaffle", "slayer") == "1 / 1 / 1 of 2"
    assert suite_cell(report, "jaffle", RAW) == "2 / 1 / 1 of 2"
    assert suite_cell(report, "jaffle", "slayer+python") == "1 / 0 / 0 of 1"
    assert suite_cell(report, "jaffle", "slayer", OTHER_MODEL) == "1 / 1 / 1 of 1"
    assert suite_cell(report, "jaffle", "slayer+python", OTHER_MODEL) == "—"


def test_bench_suites_unchanged_by_jaffle_trials(mixed_run: Path, repeat_report: str):
    report = render_report(mixed_run)
    for suite in ("capability", "combo", "trap"):
        for profile in ("slayer", "slayer+python", RAW):
            assert suite_cell(report, suite, profile) == suite_cell(repeat_report, suite, profile), (suite, profile)


def test_row_and_pitfall_tables_count_bench_trials_only(mixed_run: Path, repeat_report: str):
    report = render_report(mixed_run)
    for profile in ("slayer", "slayer+python", RAW):
        assert table_with(section(report, profile), "Row", "Tasks", "Trials") == table_with(
            section(repeat_report, profile), "Row", "Tasks", "Trials"
        ), profile
    assert table_with(report, "Pitfall", "Trials") == table_with(repeat_report, "Pitfall", "Trials")


def test_jaffle_section_lists_each_task(mixed_run: Path):
    text = jaffle_section(render_report(mixed_run))
    rows = table_with(text, "Task", "Profile", "Model", "Trials", CSB)
    got = {(bare(r["Task"]), bare(r["Profile"]), bare(r["Model"])): (r["Trials"], r[CSB]) for r in rows}
    assert got[("j-q01-stores", "slayer", MODEL)] == ("2", "1 / 1 / 1")
    assert got[("j-q01-stores", RAW, MODEL)] == ("2", "2 / 1 / 1")
    assert got[("j-c09-brooklyn-cogs-margin", "slayer+python", MODEL)] == ("1", "1 / 0 / 0")
    assert got[("j-c09-brooklyn-cogs-margin", "slayer", OTHER_MODEL)] == ("1", "1 / 1 / 1")
    assert not any(t.startswith(("q", "c", "t", "s", "x")) for t, _, _ in got)


def test_jaffle_section_states_how_rules_reach_each_profile(mixed_run: Path):
    text = " ".join(jaffle_section(render_report(mixed_run)).lower().split())
    assert "business rules" in text
    assert "system prompt" in text
    assert "search" in text


def test_jaffle_report_regenerates_byte_identical(mixed_run: Path):
    first = write_report(mixed_run).read_bytes()
    assert write_report(mixed_run).read_bytes() == first


def test_run_without_jaffle(repeat_report: str):
    assert headline_suites(repeat_report) == {"capability", "combo", "trap"}
    assert not any(x.startswith("#") and "jaffle" in x.lower() for x in repeat_report.splitlines())


def test_headline_lists_only_suites_with_trials(tmp_path: Path):
    run = tmp_path / "run"
    (run / "traces").mkdir(parents=True)
    md = json.loads((FIXTURES / "run_repeat" / "metadata.json").read_text())
    (run / "metadata.json").write_text(json.dumps({**md, "models": [MODEL], "profiles": ["slayer", RAW], "n": 2}))
    (run / "results.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in JAFFLE_RESULTS[:4]))
    report = render_report(run)
    assert headline_suites(report) == {"jaffle"}


# Runs carrying the new fields, written as raw JSON so the files hold them whatever the models accept.

NO_FLAGS = {"used_python": False, "raw_sql": False, "edited_models": False, "query_errors": False}


def usage_of(tokens: int) -> dict[str, Any]:
    """A usage whose input, cache read, cache write and output tokens sum to `tokens`."""
    out, write, read = tokens // 100, tokens // 10, tokens * 8 // 10
    return {
        "input_tokens": tokens - out - write - read,
        "output_tokens": out,
        "cache_read_tokens": read,
        "cache_write_tokens": write,
        "partial": False,
    }


def measures_of(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "turns": 0,
        "calls_per_tool": {},
        "failed_queries_before_success": 0,
        "first_success_call": None,
        "help_reads": 0,
        "help_reads_before_query": 0,
        "argument_errors": 0,
        "slayer_errors": 0,
        "first_correct_call": None,
        "first_correct_s": None,
        "total_tokens": 0,
        "signals": [],
    }
    return {**base, **kw}


def line(
    task_id: str,
    profile: str,
    trial: int = 1,
    correct: bool = True,
    single: bool = True,
    covers: tuple[str, ...] = ("Q1",),
    tokens: int = 1000,
    measures: dict[str, Any] | None = None,
    model: str = MODEL,
    xfail: str | None = None,
    **flags: bool,
) -> dict[str, Any]:
    verdict = {
        "correct": correct,
        "single_query": single,
        "correct_reasons": ["rows match" if correct else "rows differ"],
        "single_query_reasons": ["query #1 returns the answer" if single else "no single query returns the answer"],
        "flags": {**NO_FLAGS, "several_queries": False, "slayer_sql": False, **flags},
    }
    return {
        "task_id": task_id,
        "covers": list(covers),
        "profile": profile,
        "model": model,
        "trial": trial,
        "slayer_version": "2.5.0",
        "verdict": verdict,
        "end_reason": "submitted",
        "usage": usage_of(tokens),
        "cost_usd": 0.1,
        "duration_s": 10.0,
        "xfail": xfail,
        "measures": measures,
    }


def new_run(
    tmp_path: Path,
    profiles: list[str],
    lines: list[dict[str, Any]],
    traces: dict[str, dict[str, Any]] | None = None,
    models: tuple[str, ...] = (MODEL,),
    **md: Any,
) -> str:
    """The report of a run directory holding `lines`, `traces` (by stem) and metadata `md` over the fixture's."""
    run = tmp_path / "run"
    (run / "traces").mkdir(parents=True)
    base = json.loads((FIXTURES / "run_repeat" / "metadata.json").read_text())
    (run / "metadata.json").write_text(json.dumps({**base, "models": list(models), "profiles": profiles, **md}))
    (run / "results.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    for stem, trace in (traces or {}).items():
        (run / "traces" / f"{stem}.json").write_text(json.dumps(trace))
    return render_report(run)


def outcomes(task_id: str, profile: str, counts: dict[tuple[bool, bool], int], **kw: Any) -> list[dict[str, Any]]:
    """Trials of one task and profile: `counts[(correct, single)]` of each kind, numbered in order."""
    kinds = [k for k, n in counts.items() for _ in range(n)]
    return [line(task_id, profile, trial=i, correct=c, single=s, **kw) for i, (c, s) in enumerate(kinds, start=1)]


def test_outcome_cell(tmp_path: Path):
    report = new_run(
        tmp_path, ["slayer"], outcomes("q1-a", "slayer", {(True, True): 6, (True, False): 3, (False, True): 1})
    )
    assert (suite_trials(report, "capability"), suite_cell(report, "capability", "slayer", None)) == ("10", "9 / 7 / 6")
    assert (suite_trials(report, "all"), suite_cell(report, "all", "slayer", None)) == ("10", "9 / 7 / 6")


def test_uneven_trial_counts(tmp_path: Path):
    lines = [
        *outcomes("q1-a", "slayer", {(True, True): 6, (True, False): 3, (False, True): 1}),
        *outcomes("q1-a", RAW, {(True, True): 4, (True, False): 2, (False, True): 1, (False, False): 1}),
    ]
    report = new_run(tmp_path, ["slayer", RAW], lines)
    assert suite_trials(report, "capability") == "—"
    assert suite_cell(report, "capability", "slayer", None) == "9 / 7 / 6 of 10"
    assert suite_cell(report, "capability", RAW, None) == "6 / 5 / 4 of 8"


def test_flavoured_profiles_are_columns(tmp_path: Path):
    profiles = ["slayer", "slayer-sql", "slayer-json+python"]
    lines = [line("q1-a", p, correct=k > 0, single=k > 1) for k, p in enumerate(profiles)]
    report = new_run(tmp_path, profiles, lines)
    assert [suite_cell(report, "capability", p, None) for p in profiles] == ["0 / 0 / 0", "1 / 0 / 0", "1 / 1 / 1"]
    assert "## `slayer-sql` · `claude-opus-5-5`" in report


def tokens_cell(report: str, suite: str, profile: str, model: str | None = None) -> str:
    rows = table_with(block(report, "Tokens by suite"), "Suite")
    (match,) = [r for r in rows if bare(r["Suite"]) == suite]
    return match[f"`{profile}`" + (f" · `{model}`" if model else "")]


def test_tokens_pivot(tmp_path: Path):
    lines = [
        line("q1-a", "slayer", trial=k, correct=k <= 2, single=k <= 2, tokens=10_000 * k) for k in (1, 2, 3, 4)
    ] + [line("q1-a", RAW, trial=k, correct=False, single=False, tokens=3_000) for k in (1, 2)]
    report = new_run(tmp_path, ["slayer", RAW], lines)
    # Pass rate · tokens per task · tokens per pass.
    assert tokens_cell(report, "capability", "slayer") == "50 % · 25,000 · 50,000"
    assert tokens_cell(report, "capability", RAW) == "0 % · 3,000 · —"
    assert tokens_cell(report, "all", "slayer") == "50 % · 25,000 · 50,000"


def run_rows(report: str) -> dict[str, str]:
    return {r["Run"]: r[""] for r in table_with(report, "Run")}


SURFACES = [
    {
        "profile": "slayer",
        "server": "slayer",
        "tools": 28,
        "tool_list_chars": 72333,
        "instructions_chars": 1234,
        "tool_names": ["query"],
    },
    {
        "profile": "slayer",
        "server": "bench",
        "tools": 1,
        "tool_list_chars": 456,
        "instructions_chars": 0,
        "tool_names": ["submit_answer"],
    },
    {
        "profile": RAW,
        "server": "bench",
        "tools": 3,
        "tool_list_chars": 1789,
        "instructions_chars": 0,
        "tool_names": ["python", "sql", "submit_answer"],
    },
]


def surface_rows(report: str) -> set[tuple[str, ...]]:
    rows = table_with(report, "Profile", "Server", "Tools", "Tool-list chars", "Instructions chars")
    return {
        (bare(r["Profile"]), bare(r["Server"]), r["Tools"], r["Tool-list chars"], r["Instructions chars"]) for r in rows
    }


def test_tool_search_and_served_surfaces_in_the_header(tmp_path: Path):
    report = new_run(tmp_path, ["slayer", RAW], [line("q1-a", "slayer")], tool_search=False, surfaces=SURFACES)
    assert run_rows(report)["Tool search"] == "off"
    assert surface_rows(report) == {
        ("slayer", "slayer", "28", "72,333", "1,234"),
        ("slayer", "bench", "1", "456", "0"),
        (RAW, "bench", "3", "1,789", "0"),
    }


def test_run_without_recorded_surfaces(repeat_report: str, tmp_path: Path):
    assert run_rows(repeat_report)["Tool search"] == "on"
    assert "Tool-list chars" not in repeat_report
    report = new_run(tmp_path, ["slayer"], [line("q1-a", "slayer")], tool_search=True)
    assert run_rows(report)["Tool search"] == "on"
    assert "Tool-list chars" not in report


MEASURE_COLUMNS = ("Tokens", "Turns", "Calls", "Help reads", "Argument errors", "Failed queries", "First correct")


def task_measures(report: str, profile: str, task: str) -> dict[str, str]:
    rows = table_with(section(report, profile), "Task", *MEASURE_COLUMNS)
    (match,) = [r for r in rows if bare(r["Task"]) == task]
    return {c: match[c] for c in MEASURE_COLUMNS}


def test_measures_in_the_per_task_table(tmp_path: Path):
    first = measures_of(
        turns=10,
        calls_per_tool={"inspect": 2, "query": 3},
        help_reads=1,
        failed_queries_before_success=1,
        total_tokens=10_000,
    )
    second = measures_of(
        turns=14,
        calls_per_tool={"query": 3},
        help_reads=3,
        argument_errors=2,
        first_correct_call=5,
        first_correct_s=30.0,
        total_tokens=14_000,
    )
    lines = [
        line("q1-a", "slayer", trial=1, correct=False, tokens=10_000, measures=first),
        line("q1-a", "slayer", trial=2, tokens=14_000, measures=second),
    ]
    got = task_measures(new_run(tmp_path, ["slayer"], lines, n=2), "slayer", "q1-a")
    # Means over the task's trials; the first correct call (call · seconds) over the trials that have one.
    assert got == {
        "Tokens": "12,000",
        "Turns": "12",
        "Calls": "4",
        "Help reads": "2",
        "Argument errors": "1",
        "Failed queries": "0.5",
        "First correct": "#5 · 30 s",
    }


def test_old_results_show_no_measures_but_tokens(repeat_report: str):
    tokens = [
        sum(r["usage"][k] for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"))
        for r in fixture_lines()
        if r["task_id"] == "q1-a" and r["profile"] == "slayer" and r["model"] == MODEL
    ]
    got = task_measures(repeat_report, "slayer", "q1-a")
    assert got == {"Tokens": f"{sum(tokens) / len(tokens):,.0f}", **{c: "—" for c in MEASURE_COLUMNS[1:]}}


SIGNALS = ("help_before_query", "repeated_error", "assembled_answer", "long_exploration")


def test_struggle_signals(tmp_path: Path):
    lines = [
        line("q1-a", "slayer", measures=measures_of(signals=["help_before_query"])),
        *(line("q1-a", "slayer-sql", trial=k, measures=measures_of(signals=["repeated_error"])) for k in (1, 2)),
        line("q1-a", "slayer-sql", trial=3, measures=measures_of()),
        line("q4-a", "slayer", covers=("Q4",), measures=measures_of()),
        line("x20", "slayer", covers=("Q20",), xfail="X-1", measures=measures_of(signals=["long_exploration"])),
    ]
    text = block(new_run(tmp_path, ["slayer", "slayer-sql"], lines, n=3), "Struggle signals")
    rows = {bare(r["Task"]): r for r in table_with(text, "Task", "`slayer`", "`slayer-sql`")}
    assert set(rows) == {"q1-a"}
    assert rows["q1-a"]["`slayer`"] == "help_before_query"
    assert rows["q1-a"]["`slayer-sql`"] == "repeated_error ×2"


def test_struggle_signals_legend(tmp_path: Path):
    lines = [line("q1-a", "slayer", measures=measures_of(signals=["help_before_query"]))]
    text = block(new_run(tmp_path, ["slayer"], lines), "Struggle signals")
    legend = text.split("|", 1)[0]
    for signal in SIGNALS:
        assert f"`{signal}`" in legend, signal
    assert re.search(r"\b5\b", legend)


def test_struggle_signals_per_model(tmp_path: Path):
    lines = [
        line("q1-a", "slayer", measures=measures_of(signals=["assembled_answer"])),
        line("q1-a", "slayer", model=OTHER_MODEL, measures=measures_of()),
    ]
    text = block(new_run(tmp_path, ["slayer"], lines, models=(MODEL, OTHER_MODEL)), "Struggle signals")
    (row,) = table_with(text, "Task", f"`slayer` · `{MODEL}`", f"`slayer` · `{OTHER_MODEL}`")
    assert row[f"`slayer` · `{MODEL}`"] == "assembled_answer"


def failed_trace(profile: str, *calls: dict[str, Any]) -> dict[str, Any]:
    return {"profile": profile, "calls": list(calls), "turns": 3, "end_reason": "submitted"}


GRANULARITY_ERROR = "Error executing tool query: TimeDimensionFieldError: Cannot re-bucket to 'day'."
POPULATION_QUERY = {"query": {"population": "orders", "metrics": [{"metric": "count(orders.*)", "alias": "n"}]}}


def test_failed_call_lines_carry_result_tokens(tmp_path: Path):
    calls = [
        {
            "tool": "query",
            "args": POPULATION_QUERY,
            "result_text": GRANULARITY_ERROR,
            "is_error": True,
            "turn": 1,
            "result_tokens": 120,
        },
        {
            "tool": "query",
            "args": POPULATION_QUERY,
            "result_text": '{"data": [{"n": 1}]}',
            "turn": 2,
            "result_tokens": 400,
            "parsed": {"columns": ["n"], "rows": [[1]], "warnings": []},
        },
        {
            "tool": "query",
            "args": POPULATION_QUERY,
            "result_text": '{"data": [{"n": 1}]}',
            "turn": 3,
            "parsed": {"columns": ["n"], "rows": [[1]], "warnings": []},
        },
    ]
    lines = [line("q1-a", "slayer", correct=False), line("q4-a", "slayer", covers=("Q4",), correct=False)]
    traces = {
        f"q1-a__slayer__{MODEL}__1": failed_trace("slayer", *calls),
        f"q4-a__slayer__{MODEL}__1": failed_trace("slayer", calls[0]),
    }
    text = failures(new_run(tmp_path, ["slayer"], lines, traces))
    call_lines = [x for x in text.splitlines() if "`query`" in x]
    assert "~120 tokens" in call_lines[0]
    assert "~400 tokens" in call_lines[1]
    assert "tokens" not in call_lines[2]
    assert text.lower().count("estimate") == 1


def test_slayer_sql_flag_and_dataset_edits_columns(tmp_path: Path):
    lines = [
        line("q1-a", "slayer-sql", trial=1, slayer_sql=True),
        line("q1-a", "slayer-sql", trial=2, correct=False, slayer_sql=True, edited_models=True),
        line("q1-a", "slayer-sql", trial=3),
    ]
    report = new_run(tmp_path, ["slayer-sql"], lines, n=3)
    rows = table_with(section(report, "slayer-sql"), "Row", "SLayer SQL", "Dataset edits")
    (q1,) = [r for r in rows if r["Row"] == "Q1"]
    assert (q1["SLayer SQL"], q1["Dataset edits"]) == ("2", "1")
    (flags,) = [x for x in failures(report).splitlines() if "flags:" in x]
    assert "SLayer SQL" in flags
    assert "Dataset edits" in flags


def test_old_verdicts_read_no_slayer_sql(repeat_report: str):
    assert row_counts(repeat_report, "slayer", "Q1")["SLayer SQL"] == "0"


def test_failed_call_digest_reads_the_population(tmp_path: Path):
    calls = [{"tool": "query", "args": POPULATION_QUERY, "result_text": GRANULARITY_ERROR, "is_error": True}]
    report = new_run(
        tmp_path,
        ["slayer"],
        [line("q1-a", "slayer", correct=False)],
        {f"q1-a__slayer__{MODEL}__1": failed_trace("slayer", *calls)},
    )
    (call,) = [x for x in failures(report).splitlines() if "`query`" in x]
    assert "orders" in call
    assert "count(orders.*)" in call


# The newer suites, the hold-out split, the toolset and the written-join flag.

BENCH_RULES_NOTE = ("memory", "business rules", "system prompt", "search")
LOOKUP_NOTE = ("lookup", "field", "dataset", "metric", "automatically")


def held(lines: list[dict[str, Any]], holdout: bool | None) -> list[dict[str, Any]]:
    return lines if holdout is None else [{**x, "holdout": holdout} for x in lines]


def suite_rows(report: str, title: str = "Results by suite") -> list[str]:
    return [bare(r["Suite"]) for r in table_with(block(report, title), "Suite")]


def paragraphs_with(report: str, *words: str) -> list[str]:
    paragraphs = [" ".join(p.lower().split()) for p in report.split("\n\n")]
    return [p for p in paragraphs if all(w in p for w in words)]


def new_suites_report(tmp_path: Path) -> str:
    lines = [
        *outcomes("q1-a", "slayer", {(True, True): 2}),
        *outcomes("m-rule", "slayer", {(True, True): 1, (True, False): 1, (False, False): 1}, covers=("C25",)),
        *outcomes("m-rule", RAW, {(True, True): 2, (False, False): 1}, covers=("C25",), tokens=4000),
        *outcomes("e-field", "slayer", {(True, True): 3, (False, False): 1}, covers=("C26",)),
        *outcomes("e-field", RAW, {(False, False): 4}, covers=("C26",)),
    ]
    return new_run(tmp_path, ["slayer", RAW], lines, n=4)


def test_memory_and_explore_rows(tmp_path: Path):
    report = new_suites_report(tmp_path)
    assert suite_rows(report) == ["capability", "memory", "explore", "all"]
    assert suite_rows(report, "Tokens by suite") == ["capability", "memory", "explore", "all"]
    assert suite_cell(report, "memory", "slayer", None) == "2 / 1 / 1"
    assert suite_cell(report, "memory", RAW, None) == "2 / 2 / 2"
    assert suite_trials(report, "memory") == "3"
    assert suite_cell(report, "explore", "slayer", None) == "3 / 3 / 3"
    assert suite_cell(report, "explore", RAW, None) == "0 / 0 / 0"
    assert suite_trials(report, "explore") == "4"
    assert tokens_cell(report, "memory", RAW) == "67 % · 4,000 · 6,000"


def test_memory_and_explore_notes(tmp_path: Path):
    report = new_suites_report(tmp_path)
    assert len(paragraphs_with(report, *BENCH_RULES_NOTE)) == 1
    (lookup_note,) = paragraphs_with(report, *LOOKUP_NOTE)
    assert re.search(r"no query|without a query", lookup_note)
    assert "sql+python" in lookup_note or "raw-sql" in lookup_note


def test_notes_follow_the_suites_a_run_holds(tmp_path: Path, repeat_report: str):
    assert not paragraphs_with(repeat_report, *BENCH_RULES_NOTE)
    assert "lookup" not in repeat_report.lower()
    assert headline_suites(repeat_report) == {"capability", "combo", "trap"}
    memory_only = new_run(tmp_path, ["slayer"], outcomes("m-rule", "slayer", {(True, True): 1}, covers=("C25",)))
    assert suite_rows(memory_only) == ["memory", "all"]
    assert len(paragraphs_with(memory_only, *BENCH_RULES_NOTE)) == 1
    assert "lookup" not in memory_only.lower()


def test_memory_and_explore_trials_in_the_task_table(tmp_path: Path):
    report = new_suites_report(tmp_path)
    rows = {bare(r["Task"]): r for r in table_with(section(report, "slayer"), "Task", "Suite")}
    assert bare(rows["m-rule"]["Suite"]) == "memory"
    assert bare(rows["e-field"]["Suite"]) == "explore"
    assert row_counts(report, "slayer", "C25")["Trials"] == "3"
    assert row_counts(report, "slayer", "C26")["Trials"] == "4"


def split_report(tmp_path: Path, tune: bool | None = False, hold: bool | None = True) -> str:
    lines = [
        *held(outcomes("q1-a", "slayer", {(True, True): 5, (True, False): 1}, tokens=2000), tune),
        *held(outcomes("t-a", "slayer", {(False, False): 2}, covers=("Q6", "fan_out")), tune),
        *held(outcomes("q4-a", "slayer", {(True, True): 1, (False, True): 3}, covers=("Q4",), tokens=8000), hold),
    ]
    return new_run(tmp_path, ["slayer"], lines, n=6)


def test_split_rows(tmp_path: Path):
    report = split_report(tmp_path)
    for title in ("Results by suite", "Tokens by suite"):
        assert suite_rows(report, title) == ["capability", "trap", "all", "tuning", "hold-out"], title
    assert (suite_trials(report, "tuning"), suite_cell(report, "tuning", "slayer", None)) == ("8", "6 / 5 / 5")
    assert (suite_trials(report, "hold-out"), suite_cell(report, "hold-out", "slayer", None)) == ("4", "1 / 4 / 1")
    assert (suite_trials(report, "all"), suite_cell(report, "all", "slayer", None)) == ("12", "7 / 9 / 6")
    assert tokens_cell(report, "hold-out", "slayer") == "25 % · 8,000 · 32,000"


@pytest.mark.parametrize("tune, hold", [(None, True), (False, None), (None, None)])
def test_split_unknown_shows_no_split_rows(tmp_path: Path, tune: bool | None, hold: bool | None):
    report = split_report(tmp_path, tune, hold)
    for title in ("Results by suite", "Tokens by suite"):
        assert suite_rows(report, title) == ["capability", "trap", "all"], title


@pytest.mark.parametrize("holdout, rows", [(False, ["tuning"]), (True, ["hold-out"])])
def test_split_row_only_for_a_part_the_run_holds(tmp_path: Path, holdout: bool, rows: list[str]):
    report = split_report(tmp_path, holdout, holdout)
    assert suite_rows(report) == ["capability", "trap", "all", *rows]
    assert suite_cell(report, rows[0], "slayer", None) == suite_cell(report, "all", "slayer", None)


def test_old_runs_show_no_split_rows(repeat_report: str):
    assert not {"tuning", "hold-out"} & set(suite_rows(repeat_report))


def test_toolset_in_the_header(tmp_path: Path, repeat_report: str):
    report = new_run(tmp_path, ["slayer"], [line("q1-a", "slayer")], toolset="query")
    assert run_rows(report)["Toolset"] == "query"
    assert "Toolset" not in run_rows(repeat_report)
    assert "Toolset" not in run_rows(new_run(tmp_path / "none", ["slayer"], [line("q1-a", "slayer")], toolset=None))


NEW_ROW_TITLES = {
    "Q26": "Metrics without a join path",
    "Q27": "List columns",
    "Q29": "Set queries and explicit joins",
    "C19": "Shared time axis across facts",
    "C25": "Agent memories",
}


def test_rows_of_the_newer_releases_in_the_per_row_table(tmp_path: Path):
    lines = [line(f"task-{row.lower()}", "slayer", covers=(row,)) for row in NEW_ROW_TITLES]
    report = new_run(tmp_path, ["slayer"], lines)
    rows = table_with(section(report, "slayer"), "Row", "Tasks", "Trials", CSB)
    by_row = {r["Row"]: r for r in rows}
    for row, title in NEW_ROW_TITLES.items():
        assert (by_row[row]["Feature"], by_row[row]["Tasks"], by_row[row]["Trials"]) == (title, "1", "1"), row
    order = [r["Row"] for r in rows]
    assert order == [*(f"Q{i}" for i in range(1, 32)), "C14", "C17", "C19", "C20", "C21", "C25", "C26"]
    for row in ("Q30", "C14", "C17", "C20", "C21", "C26"):
        assert by_row[row]["Feature"], row
        assert by_row[row]["Trials"] == "0", row
        assert "not covered" not in " ".join(by_row[row].values()), row
    for row in ("Q19", "Q22", "Q28", "Q31"):
        assert "not covered" in " ".join(by_row[row].values()), row
    assert len({r["Feature"] for r in rows}) == len(rows)


def test_written_join_count(tmp_path: Path):
    lines = [
        line("q29-a", "slayer", trial=1, covers=("Q29",), written_join=True),
        line("q29-a", "slayer", trial=2, covers=("Q29",), written_join=True, correct=False),
        *[line("q29-a", "slayer", trial=k, covers=("Q29",)) for k in (3, 4, 5)],
    ]
    report = new_run(tmp_path, ["slayer"], lines, n=5)
    (q29,) = [r for r in table_with(section(report, "slayer"), "Row", "Written join") if r["Row"] == "Q29"]
    assert (q29["Trials"], q29["Written join"], q29["SLayer SQL"]) == ("5", "2", "0")
    (flags,) = [x for x in failures(report).splitlines() if "flags:" in x]
    assert "Written join" in flags


def test_old_verdicts_read_no_written_join(repeat_report: str):
    assert row_counts(repeat_report, "slayer", "Q1")["Written join"] == "0"


def test_report_with_the_new_fields_regenerates_byte_identical(tmp_path: Path):
    run = tmp_path / "run"
    (run / "traces").mkdir(parents=True)
    base = json.loads((FIXTURES / "run_repeat" / "metadata.json").read_text())
    (run / "metadata.json").write_text(
        json.dumps({**base, "models": [MODEL], "profiles": ["slayer"], "toolset": "all"})
    )
    lines = held(outcomes("m-rule", "slayer", {(True, True): 1, (False, False): 1}, covers=("C25",)), True)
    (run / "results.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    first = write_report(run).read_bytes()
    assert write_report(run).read_bytes() == first
    assert run_rows(first.decode())["Toolset"] == "all"
