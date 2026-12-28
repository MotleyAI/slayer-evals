"""Runner: selection, run modes, isolation, blind agents, SLayer override, run output."""

import asyncio
import importlib.metadata
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import claude_agent_sdk
import duckdb
import pytest
from mcp import Client, StdioServerParameters
from pydantic import ValidationError

import slayer_evals.dataset as dataset_pkg
import slayer_evals.runner as runner_pkg
import slayer_evals.runner.run as run_module
from slayer_evals.agents.claude import AnswerCollector, ClaudeAgent
from slayer_evals.core import DATASET_SPECS, PROFILES, Profile, RunMetadata, Trace, TrialResult
from slayer_evals.dataset import BuiltDataset, jaffle_rules
from slayer_evals.runner import AuthError, RunConfig, run_benchmark, select_tasks
from tests.fake_agents import SLEEPER_PID, STATE_ENV, TRANSCRIPT_TAG, recorded_runs
from tests.fake_sdk import make_input
from tests.helpers import REPO, list_sdk_tools, make_jaffle_task, make_task, servers_of, write_task

FAKE = "tests.fake_agents:ScriptedAgent"
ENV = {"ANTHROPIC_API_KEY": "sk-ant-api-test"}
SECRET_SQL = "select 7.0 as v -- secret truth marker"


SLAYER_QUERY = {"query": {"population": "orders", "metrics": [{"metric": "sum(orders.amount)", "alias": "v"}]}}


def task_doc(tid: str, row: str | list[str], prompt: str, truth: str = "select 7.0 as v", **kw: Any) -> dict[str, Any]:
    return {
        "id": tid,
        "covers": [row] if isinstance(row, str) else row,
        "prompt": prompt,
        "truth_sql": truth,
        "slayer_query": SLAYER_QUERY,
        "compare": {"values": ["v"]},
        **kw,
    }


def jaffle_doc(tid: str, prompt: str, truth: str = "select 7.0 as v", **kw: Any) -> dict[str, Any]:
    doc = task_doc(tid, "Q1", prompt, truth, dataset="jaffle", **kw)
    del doc["covers"]
    return doc


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv(STATE_ENV, str(state))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(REPO), os.environ.get("PYTHONPATH", "")]))
    return state


def config(tmp_path: Path, built: BuiltDataset, tasks_dir: Path, **kw: Any) -> RunConfig:
    """A fake-agent run in `slayer` only, unless `profiles` is given (None: the default profiles)."""
    base: dict[str, Any] = {
        "tasks_dir": tasks_dir,
        "dataset_dir": built.dir.parent,
        "out_dir": tmp_path / "runs",
        "agent": FAKE,
        "auth_mode": "api-key",
        "profiles": ["slayer"],
        "concurrency": 2,
    }
    base.update(kw)
    if base["profiles"] is None:
        del base["profiles"]
    return RunConfig(**base)


def results(run_dir: Path) -> list[TrialResult]:
    return [TrialResult.model_validate_json(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]


def tasks_dir_with(tmp_path: Path, *docs: dict[str, Any]) -> Path:
    d = tmp_path / "tasks"
    d.mkdir(exist_ok=True)
    for doc in docs:
        write_task(d, doc)
    return d


def test_defaults():
    c = RunConfig()
    assert c.profiles == ["slayer", "slayer+python", "sql+python"]
    assert c.models == ["claude-opus-5-5"]
    assert c.n == 1
    assert c.mode == "repeat"
    assert c.concurrency == 3
    assert c.max_turns == 60
    assert c.timeout_s == 900
    assert c.auth_mode is None
    assert c.task_ids == []
    assert c.rows == []
    assert c.suites == []


def test_select_by_rows_and_ids():
    tasks = [make_task(id="a", covers=["Q1"]), make_task(id="b", covers=["Q4"]), make_task(id="c", covers=["Q7"])]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["Q1", "Q4"]))] == ["a", "b"]
    assert [t.id for t in select_tasks(tasks, RunConfig(task_ids=["c"]))] == ["c"]
    assert [t.id for t in select_tasks(tasks, RunConfig())] == ["a", "b", "c"]


def test_select_by_any_covered_row():
    tasks = [
        make_task(id="combo", covers=["Q2", "Q4"]),
        make_task(id="plain", covers=["Q1"]),
        make_task(id="trap", covers=["Q7", "fan_out"]),
    ]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["Q4"]))] == ["combo"]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["Q2", "Q1"]))] == ["combo", "plain"]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["Q7"]))] == ["trap"]


def test_select_by_suites():
    tasks = [
        make_task(id="a", covers=["Q1"]),
        make_task(id="b", covers=["Q2", "Q4"]),
        make_task(id="c", covers=["Q6", "fan_out"]),
        make_jaffle_task(id="j-q01"),
        make_jaffle_task(id="j-q02"),
    ]
    assert [t.id for t in select_tasks(tasks, RunConfig(suites=["jaffle"]))] == ["j-q01", "j-q02"]
    assert [t.id for t in select_tasks(tasks, RunConfig(suites=["trap", "capability"]))] == ["a", "c"]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["Q1"]))] == ["a"]
    assert len(select_tasks(tasks, RunConfig())) == 5


def test_suite_filter_combines_with_ids():
    tasks = [make_task(id="a", covers=["Q1"]), make_jaffle_task(id="j-q01"), make_jaffle_task(id="j-q02")]
    cfg = RunConfig(suites=["jaffle"], task_ids=["a", "j-q02"])
    assert [t.id for t in select_tasks(tasks, cfg)] == ["j-q02"]


@pytest.mark.parametrize("model", ["a/b", "..", ".hidden", "a__b", ""])
def test_model_names_must_be_path_safe(model: str):
    with pytest.raises(ValidationError):
        RunConfig(models=[model])


@pytest.mark.parametrize(
    ("cfg", "unknown"),
    [(RunConfig(task_ids=["a", "typo"]), "typo"), (RunConfig(rows=["Q1", "Q99"]), "Q99")],
)
def test_select_rejects_unknown_ids_and_rows(cfg: RunConfig, unknown: str):
    tasks = [make_task(id="a", covers=["Q1"]), make_task(id="b", covers=["Q4"])]
    with pytest.raises(ValueError, match=unknown):
        select_tasks(tasks, cfg)


def test_row_filter_run(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a", "Q1", "ANSWER 7"),
        task_doc("b", ["Q2", "Q4"], "ANSWER 7"),
        task_doc("c", "Q7", "ANSWER 7"),
    )
    run_dir = run_benchmark(config(tmp_path, built, td, rows=["Q1", "Q4"]), environ=ENV)
    rs = results(run_dir)
    assert sorted(r.task_id for r in rs) == ["a", "b"]
    assert {r.task_id: r.covers for r in rs} == {"a": ["Q1"], "b": ["Q2", "Q4"]}


def test_default_profiles_run(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_dir = run_benchmark(config(tmp_path, built, td, profiles=None), environ=ENV)
    assert sorted(r.profile for r in results(run_dir)) == ["slayer", "slayer+python", "sql+python"]
    assert sorted(r["input"]["profile"] for r in recorded_runs(env)) == ["slayer", "slayer+python", "sql+python"]
    md = RunMetadata.model_validate_json((run_dir / "metadata.json").read_text())
    assert md.profiles == ["slayer", "slayer+python", "sql+python"]


def saved_task(tasks_dir_parent: Path) -> Path:
    return tasks_dir_with(
        tasks_dir_parent,
        task_doc("q23-saved", "Q23", "ANSWER 7", uses_saved=["monthly_rev"]),
        task_doc("plain", "Q1", "ANSWER 7"),
    )


def test_saved_definition_task_auto_fails_in_raw_sql(tmp_path: Path, built: BuiltDataset, env: Path):
    td = saved_task(tmp_path)
    run_dir = run_benchmark(config(tmp_path, built, td, profiles=["slayer", "sql+python"], n=2), environ=ENV)
    rs = results(run_dir)
    auto = [r for r in rs if r.task_id == "q23-saved" and r.profile == "sql+python"]
    assert len(auto) == 2
    md = RunMetadata.model_validate_json((run_dir / "metadata.json").read_text())
    for r in auto:
        assert r.slayer_version == md.slayer_version
        assert r.end_reason == "auto_fail"
        assert r.verdict is not None
        assert not r.verdict.correct
        assert not r.verdict.single_query
        assert any("monthly_rev" in reason for reason in r.verdict.correct_reasons)
        stem = f"{r.task_id}__{r.profile}__{r.model}__{r.trial}"
        assert not (run_dir / "transcripts" / f"{stem}.jsonl").exists()
        trace = Trace.model_validate_json((run_dir / "traces" / f"{stem}.json").read_text())
        assert trace.profile == "sql+python"
        assert trace.end_reason == "auto_fail"
        assert trace.calls == []
    started = Counter((r["input"]["prompt"], r["input"]["profile"]) for r in recorded_runs(env))
    assert started == {("ANSWER 7", "slayer"): 4, ("ANSWER 7", "sql+python"): 2}
    others = [r for r in rs if not (r.task_id == "q23-saved" and r.profile == "sql+python")]
    assert len(others) == 6
    assert all(r.end_reason == "submitted" and r.passed for r in others)


def test_auto_fail_runs_once_in_until_pass(tmp_path: Path, built: BuiltDataset, env: Path):
    td = saved_task(tmp_path)
    cfg = config(tmp_path, built, td, profiles=["sql+python"], n=3, mode="until-pass", task_ids=["q23-saved"])
    rs = results(run_benchmark(cfg, environ=ENV))
    assert [(r.trial, r.end_reason) for r in rs] == [(1, "auto_fail")]
    assert recorded_runs(env) == []


def test_repeat_runs_n_times(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_dir = run_benchmark(config(tmp_path, built, td, n=3, profiles=["slayer", "slayer+python"]), environ=ENV)
    rs = results(run_dir)
    assert Counter((r.task_id, r.profile, r.model) for r in rs) == {
        ("a", "slayer", "claude-opus-5-5"): 3,
        ("a", "slayer+python", "claude-opus-5-5"): 3,
    }
    assert sorted(r.trial for r in rs if r.profile == "slayer") == [1, 2, 3]
    assert all(r.verdict is not None and r.verdict.passed for r in rs)


def test_until_pass_stops_at_first_pass(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7\nPASS_FROM_ATTEMPT 2"))
    run_dir = run_benchmark(config(tmp_path, built, td, n=3, mode="until-pass", concurrency=1), environ=ENV)
    rs = sorted(results(run_dir), key=lambda r: r.trial)
    assert [r.trial for r in rs] == [1, 2]
    assert [r.verdict.passed for r in rs if r.verdict] == [False, True]


def test_until_pass_exhausts(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 8"))
    run_dir = run_benchmark(config(tmp_path, built, td, n=3, mode="until-pass"), environ=ENV)
    rs = results(run_dir)
    assert len(rs) == 3
    assert not any(r.verdict and r.verdict.passed for r in rs)


def test_until_pass_retries_abnormal_endings(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "END timeout"))
    run_dir = run_benchmark(config(tmp_path, built, td, n=2, mode="until-pass"), environ=ENV)
    rs = results(run_dir)
    assert len(rs) == 2
    assert {r.end_reason for r in rs} == {"timeout"}


def test_agent_changes_do_not_leak(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a-writer", "Q1", "WRITE_MARKER\nWRITE_DB\nANSWER 7"),
        task_doc("b-reader", "Q4", "CHECK_MARKER", truth="select 0.0 as v"),
    )
    run_dir = run_benchmark(config(tmp_path, built, td, concurrency=1), environ=ENV)
    by_id = {r.task_id: r for r in results(run_dir)}
    assert by_id["b-reader"].verdict is not None
    assert by_id["b-reader"].verdict.correct
    con = duckdb.connect(str(built.db_path), read_only=True)
    try:
        template_orders = con.execute("select count(*) from orders").fetchone()
    finally:
        con.close()
    assert template_orders is not None
    reader = next(r for r in recorded_runs(env) if r["input"]["prompt"] == "CHECK_MARKER")
    assert reader["orders"] == template_orders[0] > 0
    assert not (built.store_dir / "leak_marker.yaml").exists()


def _max_overlap(runs: list[dict]) -> int:
    return max(sum(1 for o in runs if o["start"] <= r["start"] < o["end"]) for r in runs)


@pytest.mark.parametrize("limit", [None, 2])
def test_concurrency_limit(tmp_path: Path, built: BuiltDataset, env: Path, limit: int | None):
    td = tasks_dir_with(tmp_path, *[task_doc(f"t{i}", "Q1", f"SLEEP 3\nANSWER 7\nID {i}") for i in range(6)])
    cfg = config(tmp_path, built, td)
    cfg = cfg.model_copy(update={"concurrency": limit if limit is not None else RunConfig().concurrency})
    run_benchmark(cfg, environ=ENV)
    runs = recorded_runs(env)
    assert len(runs) == 6
    assert _max_overlap(runs) == (limit or 3)


def test_one_process_per_trial(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"), task_doc("b", "Q4", "ANSWER 7"))
    run_benchmark(config(tmp_path, built, td, n=2), environ=ENV)
    pids = [r["pid"] for r in recorded_runs(env)]
    assert len(pids) == 4
    assert len(set(pids)) == 4
    assert os.getpid() not in pids


def test_agent_sees_only_the_prompt(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a", "Q1", "ANSWER 7", truth=SECRET_SQL, xfail={"issue": "DEV-1", "reason": "secret_fn_marker"}),
    )
    run_benchmark(config(tmp_path, built, td), environ=ENV)
    (rec,) = recorded_runs(env)
    assert set(rec["input"]) == {"prompt", "profile", "env"}
    assert rec["input"]["prompt"] == "ANSWER 7"
    blob = json.dumps(rec)
    for leak in ("secret truth marker", "secret_fn_marker", "Q1", '"row"', '"covers"', "slayer_query"):
        assert leak not in blob


def test_agent_sees_nothing_of_a_trap(tmp_path: Path, built: BuiltDataset, env: Path):
    trap = task_doc(
        "trap",
        ["Q6", "chasm"],
        "ANSWER 7",
        truth=SECRET_SQL,
        naive_sql="select 8.0 as v -- secret naive marker",
        slayer_query={"query": {"population": "secret_model_marker"}},
        compare={"values": ["v"], "null_as_zero": True},
    )
    run_benchmark(config(tmp_path, built, tasks_dir_with(tmp_path, trap), profiles=["sql+python"]), environ=ENV)
    (rec,) = recorded_runs(env)
    assert set(rec["input"]) == {"prompt", "profile", "env"}
    blob = json.dumps(rec)
    for leak in ("secret naive marker", "secret_model_marker", "secret truth marker", "chasm", "Q6", "null_as_zero"):
        assert leak not in blob


def test_trials_get_fresh_copies(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_benchmark(config(tmp_path, built, td, n=2), environ=ENV)
    envs = [r["input"]["env"] for r in recorded_runs(env)]
    stores = {e["store_dir"] for e in envs}
    dbs = {e["db_path"] for e in envs}
    assert len(stores) == 2
    assert len(dbs) == 2
    assert str(built.store_dir) not in stores
    assert str(built.db_path) not in dbs


def test_credentials_reach_agent(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_benchmark(config(tmp_path, built, td), environ=ENV)
    (rec,) = recorded_runs(env)
    creds = rec["input"]["env"]["credentials"]
    assert creds["ANTHROPIC_API_KEY"] == "sk-ant-api-test"
    assert creds.get("CLAUDE_CODE_OAUTH_TOKEN", "") == ""


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_trial_timeout_kills_the_agents_subprocesses(
    tmp_path: Path, built: BuiltDataset, env: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(run_module, "KILL_GRACE_S", 0.0)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "SPAWN_SLEEPER\nSLEEP 60\nANSWER 7"))
    start = time.monotonic()
    run_dir = run_benchmark(config(tmp_path, built, td, timeout_s=5.0), environ=ENV)
    assert time.monotonic() - start < 30  # a surviving sleeper holds the trial's stderr open until it exits
    (r,) = results(run_dir)
    assert r.end_reason == "timeout"
    pid = int((env / SLEEPER_PID).read_text())
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(pid)


def test_credentials_not_in_a_file_named_on_the_trial_command_line(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_benchmark(config(tmp_path, built, td), environ=ENV)
    (rec,) = recorded_runs(env)
    assert rec["argv_files_with_secrets"] == []


FAKE_SLAYER = """
import sys
from mcp.server.mcpserver import MCPServer
server = MCPServer("SLayer", version="9.9.9-local")
server.run()
"""


def test_local_slayer_override(tmp_path: Path, built: BuiltDataset, env: Path):
    script = tmp_path / "fake_slayer.py"
    script.write_text(FAKE_SLAYER)
    command = [sys.executable, str(script)]
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"), task_doc("b", "Q4", "ANSWER 7"))
    run_dir = run_benchmark(config(tmp_path, built, td, slayer_command=command), environ=ENV)
    assert all(r["input"]["env"]["slayer_command"] == command for r in recorded_runs(env))
    md = RunMetadata.model_validate_json((run_dir / "metadata.json").read_text())
    assert md.slayer_version == "9.9.9-local"
    assert [r.slayer_version for r in results(run_dir)] == ["9.9.9-local", "9.9.9-local"]


def test_run_output(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a", "Q1", "ANSWER 7"),
        task_doc("x", "Q20", "ANSWER 7", xfail={"issue": "DEV-1", "reason": "clock"}),
    )
    run_dir = run_benchmark(config(tmp_path, built, td, n=1), environ=ENV)
    assert run_dir.parent == tmp_path / "runs"
    md = RunMetadata.model_validate_json((run_dir / "metadata.json").read_text())
    assert md.slayer_version == importlib.metadata.version("motley-slayer")
    assert md.sdk_version == claude_agent_sdk.__version__
    assert md.models == ["claude-opus-5-5"]
    assert md.mode == "repeat"
    assert md.n == 1
    assert md.auth_mode == "api-key"
    assert md.max_turns == 60
    assert md.timeout_s == 900
    rs = {r.task_id: r for r in results(run_dir)}
    assert {r.slayer_version for r in rs.values()} == {md.slayer_version}
    for line in (run_dir / "results.jsonl").read_text().splitlines():
        assert json.loads(line)["slayer_version"] == md.slayer_version
    assert rs["x"].xfail == "DEV-1"
    assert rs["a"].xfail is None
    for r in rs.values():
        assert r.covers in (["Q1"], ["Q20"])
        assert r.end_reason == "submitted"
        assert r.verdict is not None
    for r in rs.values():
        stem = f"{r.task_id}__{r.profile}__{r.model}__{r.trial}"
        trace = run_dir / "traces" / f"{stem}.json"
        assert trace.read_text().strip()
        transcript = run_dir / "transcripts" / f"{stem}.jsonl"
        assert TRANSCRIPT_TAG in transcript.read_text()
    assert (run_dir / "report.md").read_text().strip()


def test_missing_auth_mode_refuses_before_running(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, auth_mode=None)
    with pytest.raises(AuthError):
        run_benchmark(cfg, environ=ENV)
    assert recorded_runs(env) == []


# Datasets of a run


def test_trial_gets_its_tasks_dataset(tmp_path: Path, built: BuiltDataset, built_jaffle: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7\nID a"), jaffle_doc("j-a", "ANSWER 7\nID j"))
    run_dir = run_benchmark(config(tmp_path, built, td, profiles=["slayer", "sql+python"]), environ=ENV)
    runs = recorded_runs(env)
    assert len(runs) == 4
    for rec in runs:
        dataset = "jaffle" if "ID j" in rec["input"]["prompt"] else "bench"
        e = rec["input"]["env"]
        assert Path(e["db_path"]).name == DATASET_SPECS[dataset].db_file
        assert rec["datasources"] == (
            ["archive", "bench"] if dataset == "bench" else [DATASET_SPECS[dataset].datasource]
        )
        assert Path(e["db_path"]).parent != (built_jaffle if dataset == "jaffle" else built).dir
    jaffle_orders = {rec["orders"] for rec in runs if "ID j" in rec["input"]["prompt"]}
    assert min(jaffle_orders) > 1_000_000
    rs = results(run_dir)
    assert {(r.task_id, r.dataset) for r in rs} == {("a", "bench"), ("j-a", "jaffle")}
    assert all(r.passed for r in rs)


def test_business_rules_only_for_raw_sql_on_jaffle(
    tmp_path: Path, built: BuiltDataset, built_jaffle: BuiltDataset, env: Path
):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7\nID a"), jaffle_doc("j-a", "ANSWER 7\nID j"))
    run_benchmark(config(tmp_path, built, td, profiles=["slayer", "slayer+python", "sql+python"]), environ=ENV)
    rules = {
        (rec["input"]["prompt"].endswith("ID j"), rec["input"]["profile"]): rec["input"]["env"].get("business_rules")
        for rec in recorded_runs(env)
    }
    assert len(rules) == 6
    assert rules.pop((True, "sql+python")) == jaffle_rules()
    assert set(rules.values()) == {None}


def test_jaffle_agent_sees_no_dataset_name(tmp_path: Path, built: BuiltDataset, built_jaffle: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, jaffle_doc("j-a", "ANSWER 7", truth=SECRET_SQL))
    run_benchmark(config(tmp_path, built, td, profiles=["sql+python"]), environ=ENV)
    (rec,) = recorded_runs(env)
    assert set(rec["input"]) == {"prompt", "profile", "env"}
    assert "dataset" not in rec["input"]["env"]
    assert "secret truth marker" not in json.dumps(rec)


def test_suite_filter_run(tmp_path: Path, built: BuiltDataset, built_jaffle: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path, task_doc("a", "Q1", "ANSWER 7"), jaffle_doc("j-a", "ANSWER 7"), jaffle_doc("j-b", "ANSWER 7")
    )
    run_dir = run_benchmark(config(tmp_path, built, td, suites=["jaffle"]), environ=ENV)
    assert sorted(r.task_id for r in results(run_dir)) == ["j-a", "j-b"]


def test_only_needed_datasets_built(tmp_path: Path, env: Path, monkeypatch: pytest.MonkeyPatch):
    built_sets: list[set[str]] = []
    real = run_module.build_datasets

    def spy(root: Path, datasets: Any, *args: Any, **kw: Any) -> Any:
        built_sets.append(set(datasets))
        return real(root, datasets, *args, **kw)

    monkeypatch.setattr(run_module, "build_datasets", spy)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"), jaffle_doc("j-a", "ANSWER 7"))
    cfg = RunConfig(
        tasks_dir=td,
        out_dir=tmp_path / "runs",
        agent=FAKE,
        auth_mode="api-key",
        profiles=["slayer"],
        task_ids=["a"],
    )
    rs = results(run_benchmark(cfg, environ=ENV))
    assert built_sets == [{"bench"}]
    assert [r.task_id for r in rs] == ["a"]


def test_missing_datasets_reported(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"), jaffle_doc("j-a", "ANSWER 7"))
    empty = tmp_path / "empty-build"
    empty.mkdir()
    cfg = config(tmp_path, built, td, dataset_dir=empty)
    with pytest.raises(ValueError) as exc:
        run_benchmark(cfg, environ=ENV)
    assert "bench" in str(exc.value)
    assert "jaffle" in str(exc.value)
    assert recorded_runs(env) == []


def test_flat_bench_build_is_not_a_build_root(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, dataset_dir=built.dir)
    with pytest.raises(ValueError, match="bench"):
        run_benchmark(cfg, environ=ENV)
    assert recorded_runs(env) == []


def test_truth_on_each_tasks_dataset(tmp_path: Path, built: BuiltDataset, built_jaffle: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a", "Q1", "ANSWER 7", truth="select count(*) * 0 + 7.0 as v from regions"),
        jaffle_doc("j-a", "ANSWER 7", truth="select count(*) * 0 + 7.0 as v from stores"),
    )
    rs = results(run_benchmark(config(tmp_path, built, td), environ=ENV))
    assert sorted((r.task_id, r.passed) for r in rs) == [("a", True), ("j-a", True)]


# Profiles, tool search, the SLayer probe and served surfaces

FLAVOURED: list[Profile] = ["slayer-sql", "slayer-sql+python", "slayer-json", "slayer-json+python"]
PROBE_INSTRUCTIONS = "Fake SLayer for probe tests."
RECORDING_SLAYER = """
import json, os, sys
from mcp.server.mcpserver import MCPServer
with open({record!r}, "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ)}}) + "\\n")
if {reject!r} and "--flavor" in sys.argv:
    sys.stderr.write("slayer: error: unrecognized arguments: --flavor\\n")
    sys.exit(2)
server = MCPServer("SLayer", version="9.9.9-probe", instructions={instructions!r})


@server.tool()
def query(query: str) -> str:
    \"\"\"Run a query.\"\"\"
    return query


@server.tool()
def inspect(reference: str) -> str:
    \"\"\"Describe a dataset.\"\"\"
    return reference


server.run()
"""


def recording_slayer(tmp_path: Path, reject_flavor: bool = False) -> tuple[list[str], Path]:
    """A fake `slayer` command recording each launch's argv and env; returns (command, record file)."""
    record = tmp_path / "slayer-launches.jsonl"
    script = tmp_path / "recording_slayer.py"
    script.write_text(
        RECORDING_SLAYER.format(record=str(record), reject=reject_flavor, instructions=PROBE_INSTRUCTIONS)
    )
    return [sys.executable, str(script)], record


def launches(record: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in record.read_text().splitlines()] if record.exists() else []


def tool_list_chars(tools: list[Any]) -> int:
    return sum(
        len(
            json.dumps(
                {"name": t.name, "description": t.description, "inputSchema": t.input_schema}, separators=(",", ":")
            )
        )
        for t in tools
    )


async def _stdio_tools(command: list[str], store: Path) -> list[Any]:
    params = StdioServerParameters(command=command[0], args=[*command[1:], "mcp", "--storage", str(store)])
    async with Client(params) as client:
        return list((await client.list_tools()).tools)


async def _sdk_tools(server_config: Any) -> list[Any]:
    async with Client(server_config["instance"]) as client:
        return list((await client.list_tools()).tools)


def bench_server_of(tmp_path: Path, profile: Profile) -> Any:
    inp = make_input(tmp_path / f"bench-{profile}", profile=profile)
    config_dir = tmp_path / f"cfg-{profile}"
    config_dir.mkdir()
    opts = ClaudeAgent(model="claude-opus-5-5").build_options(inp, config_dir=config_dir, collector=AnswerCollector())
    return servers_of(opts)["bench"]


def metadata_json(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "metadata.json").read_text())


def test_flavoured_profiles_are_selectable():
    assert RunConfig(profiles=FLAVOURED).profiles == FLAVOURED
    assert RunConfig(profiles=list(PROFILES)).profiles == list(PROFILES)


def test_tool_search_defaults_on():
    assert RunConfig().tool_search is True


@pytest.mark.parametrize("tool_search", [True, False])
def test_tool_search_reaches_trials_and_metadata(tmp_path: Path, built: BuiltDataset, env: Path, tool_search: bool):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"), task_doc("b", "Q4", "ANSWER 7"))
    cfg = config(tmp_path, built, td, profiles=["slayer", "sql+python"], tool_search=tool_search)
    run_dir = run_benchmark(cfg, environ=ENV)
    runs = recorded_runs(env)
    assert len(runs) == 4
    assert {r["input"]["env"].get("tool_search") for r in runs} == {tool_search}
    assert metadata_json(run_dir)["tool_search"] is tool_search


def test_run_without_tool_search_mode_runs_with_it_on(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_dir = run_benchmark(config(tmp_path, built, td), environ=ENV)
    assert [r["input"]["env"].get("tool_search") for r in recorded_runs(env)] == [True]
    assert metadata_json(run_dir)["tool_search"] is True


def test_one_probe_per_distinct_server_command(tmp_path: Path, built: BuiltDataset, env: Path):
    command, record = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, profiles=["slayer", "slayer+python", "slayer-json"], slayer_command=command)
    run_benchmark(cfg, environ=ENV)
    argvs = sorted((x["argv"] for x in launches(record)), key=len)
    assert len(argvs) == 2
    assert argvs[0][:2] == ["mcp", "--storage"]
    assert len(argvs[0]) == 3
    assert argvs[1][:2] == ["mcp", "--storage"]
    assert argvs[1][3:] == ["--flavor", "json"]


def test_unsupported_server_arguments_stop_the_run(tmp_path: Path, built: BuiltDataset, env: Path):
    command, record = recording_slayer(tmp_path, reject_flavor=True)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    profiles: list[Profile] = ["slayer", "slayer-sql", "slayer-sql+python"]
    cfg = config(tmp_path, built, td, profiles=profiles, slayer_command=command)
    with pytest.raises(runner_pkg.SlayerProbeError) as exc:
        run_benchmark(cfg, environ=ENV)
    message = str(exc.value)
    assert "slayer-sql+python" in message
    assert re.search(r"slayer-sql(?!\+)", message)
    assert "unrecognized arguments: --flavor" in message
    assert recorded_runs(env) == []
    assert not list((tmp_path / "runs").glob("*/results.jsonl"))
    assert any("--flavor" in x["argv"] for x in launches(record))


def test_host_clock_does_not_reach_the_probe(
    tmp_path: Path, built: BuiltDataset, env: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("SLAYER_NOW", "2024-07-04")
    command, record = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, profiles=["slayer", "slayer-json"], slayer_command=command)
    run_benchmark(cfg, environ=ENV)
    probes = launches(record)
    assert len(probes) == 2
    assert all("SLAYER_NOW" not in p["env"] for p in probes)


def test_served_surfaces_recorded(tmp_path: Path, built: BuiltDataset, env: Path):
    command, _ = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, profiles=["slayer", "sql+python"], slayer_command=command)
    run_dir = run_benchmark(cfg, environ=ENV)
    surfaces = {(s["profile"], s["server"]): s for s in metadata_json(run_dir)["surfaces"]}
    assert set(surfaces) == {("slayer", "slayer"), ("slayer", "bench"), ("sql+python", "bench")}
    store = tmp_path / "probe-store"
    store.mkdir()
    slayer_tools = asyncio.run(_stdio_tools(command, store))
    slayer = surfaces[("slayer", "slayer")]
    assert slayer["tools"] == len(slayer_tools) == 2
    assert slayer["tool_list_chars"] == tool_list_chars(slayer_tools)
    assert slayer["instructions_chars"] == len(PROBE_INSTRUCTIONS)
    assert sorted(slayer["tool_names"]) == ["inspect", "query"]
    for profile in ("slayer", "sql+python"):
        bench = surfaces[(profile, "bench")]
        server = bench_server_of(tmp_path, profile)
        tools = asyncio.run(_sdk_tools(server))
        assert sorted(bench["tool_names"]) == asyncio.run(list_sdk_tools(server)), profile
        assert bench["tools"] == len(tools)
        assert bench["tool_list_chars"] == tool_list_chars(tools)
        assert bench["instructions_chars"] == 0


def test_pinned_now_reaches_the_agent_prompt_and_env(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("pinned", "Q20", "Revenue last month?\nANSWER 7", now="2026-01-15"),
        task_doc("plain", "Q1", "ANSWER 7"),
    )
    run_dir = run_benchmark(config(tmp_path, built, td), environ=ENV)
    by_prompt = {r["input"]["prompt"]: r["input"]["env"] for r in recorded_runs(env)}
    assert set(by_prompt) == {"Today is Thursday, 15 January 2026. Revenue last month?\nANSWER 7", "ANSWER 7"}
    assert by_prompt["Today is Thursday, 15 January 2026. Revenue last month?\nANSWER 7"]["now"] == "2026-01-15"
    assert by_prompt["ANSWER 7"]["now"] is None
    assert all(r.passed for r in results(run_dir))


def test_results_carry_the_measures(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_dir = run_benchmark(config(tmp_path, built, td), environ=ENV)
    (line,) = [json.loads(x) for x in (run_dir / "results.jsonl").read_text().splitlines()]
    measures = line["measures"]
    assert measures["turns"] == 2
    assert measures["calls_per_tool"] == {"query": 1}
    assert measures["failed_queries_before_success"] == 0
    assert measures["first_success_call"] == 1
    assert measures["first_correct_call"] == 1
    assert measures["first_correct_s"] is None
    assert measures["signals"] == []


def test_auto_failed_trial_has_empty_measures(tmp_path: Path, built: BuiltDataset, env: Path):
    td = saved_task(tmp_path)
    cfg = config(tmp_path, built, td, profiles=["sql+python"], task_ids=["q23-saved"])
    (line,) = [json.loads(x) for x in (run_benchmark(cfg, environ=ENV) / "results.jsonl").read_text().splitlines()]
    assert line["end_reason"] == "auto_fail"
    measures = line["measures"]
    assert (measures["turns"], measures["calls_per_tool"], measures["help_reads"]) == (0, {}, 0)
    assert (measures["argument_errors"], measures["slayer_errors"], measures["total_tokens"]) == (0, 0, 0)
    assert (measures["first_correct_call"], measures["first_success_call"], measures["signals"]) == (None, None, [])


def test_old_run_files_load():
    fixture = REPO / "tests" / "fixtures" / "run_repeat"
    line = (fixture / "results.jsonl").read_text().splitlines()[0]
    assert "measures" not in json.loads(line)
    assert TrialResult.model_validate_json(line).measures is None
    raw = json.loads((fixture / "metadata.json").read_text())
    assert "tool_search" not in raw
    assert "surfaces" not in raw
    md = RunMetadata.model_validate(raw)
    assert md.tool_search is True
    assert md.surfaces == []


# The hold-out split, the two newer suites and the C rows in selection.


def _split_set() -> list[Any]:
    return [
        make_task(id="a", covers=["Q1"], holdout=True),
        make_task(id="b", covers=["Q4"]),
        make_task(id="c", covers=["Q6", "fan_out"], holdout=True),
        make_task(id="d", covers=["Q6", "chasm"]),
        make_task(id="e", covers=["C21"]),
        make_task(id="f", covers=["Q2", "C21"]),
    ]


def test_split_defaults_to_all():
    assert RunConfig().split == "all"
    assert RunConfig().toolset is None


@pytest.mark.parametrize(
    "split, ids",
    [("tune", ["b", "d", "e", "f"]), ("holdout", ["a", "c"]), ("all", ["a", "b", "c", "d", "e", "f"])],
)
def test_select_by_split(split: Any, ids: list[str]):
    assert [t.id for t in select_tasks(_split_set(), RunConfig(split=split))] == ids
    assert len(select_tasks(_split_set(), RunConfig())) == 6


def test_split_combines_with_other_filters():
    tasks = _split_set()
    assert [t.id for t in select_tasks(tasks, RunConfig(suites=["trap"], split="holdout"))] == ["c"]
    assert [t.id for t in select_tasks(tasks, RunConfig(suites=["trap"], split="tune"))] == ["d"]
    assert [t.id for t in select_tasks(tasks, RunConfig(task_ids=["a", "b"], split="tune"))] == ["b"]
    assert select_tasks(tasks, RunConfig(rows=["C21"], split="holdout")) == []


def test_unknown_split_refused():
    with pytest.raises(ValidationError):
        RunConfig(split="test")  # pyright: ignore[reportArgumentType] - an unknown split on purpose


def test_select_by_the_newer_suites_and_rows():
    tasks = [
        *_split_set(),
        make_task(id="m-1", covers=["C25"]),
        make_task(id="m-2", covers=["C25", "Q5"]),
        make_task(id="x-1", covers=["C26"]),
    ]
    assert [t.id for t in select_tasks(tasks, RunConfig(suites=["memory"]))] == ["m-1", "m-2"]
    assert [t.id for t in select_tasks(tasks, RunConfig(suites=["explore"]))] == ["x-1"]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["C21"]))] == ["e", "f"]
    assert [t.id for t in select_tasks(tasks, RunConfig(rows=["C26", "C25"]))] == ["m-1", "m-2", "x-1"]
    uncovered = RunConfig(rows=["C17"])
    with pytest.raises(ValueError, match="C17"):
        select_tasks(tasks, uncovered)


def test_split_filter_run(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a", "Q1", "ANSWER 7", holdout=True),
        task_doc("b", "Q4", "ANSWER 7"),
        task_doc("c", "Q7", "ANSWER 7"),
    )
    held = run_benchmark(config(tmp_path, built, td, split="holdout"), environ=ENV)
    assert [r.task_id for r in results(held)] == ["a"]
    tuned = run_benchmark(config(tmp_path, built, td, split="tune", out_dir=tmp_path / "tuned"), environ=ENV)
    assert sorted(r.task_id for r in results(tuned)) == ["b", "c"]


def test_results_carry_the_split(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7", holdout=True), task_doc("b", "Q4", "ANSWER 7"))
    run_dir = run_benchmark(config(tmp_path, built, td, profiles=["slayer", "sql+python"]), environ=ENV)
    lines = [json.loads(x) for x in (run_dir / "results.jsonl").read_text().splitlines()]
    assert len(lines) == 4
    assert {(x["task_id"], x["holdout"]) for x in lines} == {("a", True), ("b", False)}
    assert {(r.task_id, r.holdout) for r in results(run_dir)} == {("a", True), ("b", False)}


def test_agent_sees_no_hold_out_mark(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, task_doc("a", "Q23", "ANSWER 7", holdout=True, requires_args=["variables"]))
    run_benchmark(config(tmp_path, built, td), environ=ENV)
    (rec,) = recorded_runs(env)
    assert set(rec["input"]) == {"prompt", "profile", "env"}
    blob = json.dumps(rec["input"])
    for leak in ("holdout", "requires_args", "variables", "Q23"):
        assert leak not in blob, leak


# Lookups and memory tasks in a run.

SECRET_FIELD = "secret_dataset_marker.secret_field_marker"


def lookup_doc(tid: str, prompt: str, reference: str = "customers.credit", kind: str = "field", **kw: Any):
    return {"id": tid, "covers": ["C26"], "prompt": prompt, "lookup": {"kind": kind, "reference": reference, **kw}}


def memory_doc(tid: str, prompt: str) -> dict[str, Any]:
    return task_doc(tid, "C25", prompt, naive_sql="select 8.0 as v")


def test_lookup_trial_graded_without_truth(
    tmp_path: Path, built: BuiltDataset, env: Path, monkeypatch: pytest.MonkeyPatch
):
    computed: list[list[str]] = []
    real = run_module.compute_truths

    def spy(tasks: Any, db_path: Path) -> Any:
        truths = real(tasks, db_path)
        computed.append(sorted(truths))
        return truths

    monkeypatch.setattr(run_module, "compute_truths", spy)
    td = tasks_dir_with(
        tmp_path,
        lookup_doc("e-right", "NAME `Customers.Credit`"),
        lookup_doc("e-wrong", "NAME customers.discount"),
        task_doc("q", "Q1", "ANSWER 7"),
    )
    run_dir = run_benchmark(config(tmp_path, built, td), environ=ENV)
    by_id = {r.task_id: r for r in results(run_dir)}
    assert set(by_id) == {"e-right", "e-wrong", "q"}
    assert all(r.verdict is not None and r.end_reason == "submitted" for r in by_id.values())
    assert (by_id["e-right"].passed, by_id["e-wrong"].passed, by_id["q"].passed) == (True, False, True)
    assert by_id["e-right"].covers == ["C26"]
    assert [ids for ids in computed if ids] == [["q"]]
    measures = by_id["e-right"].measures
    assert measures is not None
    assert measures.first_correct_call is None


def test_run_of_lookups_only_still_builds_their_dataset(tmp_path: Path, env: Path, monkeypatch: pytest.MonkeyPatch):
    built_sets: list[set[str]] = []
    real = run_module.build_datasets

    def spy(root: Path, datasets: Any, *args: Any, **kw: Any) -> Any:
        built_sets.append(set(datasets))
        return real(root, datasets, *args, **kw)

    monkeypatch.setattr(run_module, "build_datasets", spy)
    td = tasks_dir_with(tmp_path, lookup_doc("e-right", "NAME customers.credit"))
    cfg = RunConfig(tasks_dir=td, out_dir=tmp_path / "runs", agent=FAKE, auth_mode="api-key", profiles=["slayer"])
    (r,) = results(run_benchmark(cfg, environ=ENV))
    assert built_sets == [{"bench"}]
    assert r.passed
    (rec,) = recorded_runs(env)
    assert rec["orders"] > 0
    assert rec["datasources"] == ["archive", "bench"]


def test_lookup_hides_its_reference(tmp_path: Path, built: BuiltDataset, env: Path):
    doc = lookup_doc("e-secret", "NAME x", reference=SECRET_FIELD, accept=[f"secret_path_marker.{SECRET_FIELD}"])
    run_benchmark(
        config(tmp_path, built, tasks_dir_with(tmp_path, doc), profiles=["slayer", "sql+python"]), environ=ENV
    )
    runs = recorded_runs(env)
    assert len(runs) == 2
    for rec in runs:
        assert set(rec["input"]) == {"prompt", "profile", "env"}
        assert rec["input"]["prompt"] == "NAME x"
        blob = json.dumps(rec)
        for leak in ("secret_dataset_marker", "secret_field_marker", "secret_path_marker", "lookup", "C26", "accept"):
            assert leak not in blob, leak


def test_metric_lookup_auto_fails_in_raw_sql(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(
        tmp_path,
        lookup_doc("e-metric", "NAME orders.aov\nID metric", reference="orders.aov", kind="metric"),
        lookup_doc("e-field", "NAME customers.credit\nID field"),
    )
    run_dir = run_benchmark(config(tmp_path, built, td, profiles=["slayer", "sql+python"]), environ=ENV)
    by = {(r.task_id, r.profile): r for r in results(run_dir)}
    auto = by[("e-metric", "sql+python")]
    assert auto.end_reason == "auto_fail"
    assert auto.verdict is not None
    assert (auto.verdict.correct, auto.verdict.single_query) == (False, False)
    assert any("orders.aov" in reason for reason in auto.verdict.correct_reasons)
    stem = f"e-metric__sql+python__{auto.model}__1"
    assert not (run_dir / "transcripts" / f"{stem}.jsonl").exists()
    trace = Trace.model_validate_json((run_dir / "traces" / f"{stem}.json").read_text())
    assert (trace.profile, trace.end_reason, trace.calls) == ("sql+python", "auto_fail", [])
    started = Counter((r["input"]["prompt"].rsplit(" ", 1)[-1], r["input"]["profile"]) for r in recorded_runs(env))
    assert started == {("metric", "slayer"): 1, ("field", "slayer"): 1, ("field", "sql+python"): 1}
    others = [r for key, r in by.items() if key != ("e-metric", "sql+python")]
    assert len(others) == 3
    assert all(r.end_reason == "submitted" and r.passed for r in others)


def test_metric_lookup_auto_fail_runs_once_in_until_pass(tmp_path: Path, built: BuiltDataset, env: Path):
    td = tasks_dir_with(tmp_path, lookup_doc("e-metric", "NAME orders.aov", reference="orders.aov", kind="metric"))
    cfg = config(tmp_path, built, td, profiles=["sql+python"], n=3, mode="until-pass")
    rs = results(run_benchmark(cfg, environ=ENV))
    assert [(r.trial, r.end_reason) for r in rs] == [(1, "auto_fail")]
    assert recorded_runs(env) == []


def test_bench_rules_only_for_raw_sql_on_memory_tasks(
    tmp_path: Path, built: BuiltDataset, built_jaffle: BuiltDataset, env: Path
):
    td = tasks_dir_with(
        tmp_path,
        task_doc("a", "Q1", "ANSWER 7\nID plain"),
        memory_doc("m-a", "ANSWER 7\nID memory"),
        lookup_doc("e-a", "NAME customers.credit\nID lookup"),
        jaffle_doc("j-a", "ANSWER 7\nID jaffle"),
    )
    run_benchmark(config(tmp_path, built, td, profiles=["slayer", "slayer+python", "sql+python"]), environ=ENV)
    rules = {
        (rec["input"]["prompt"].rsplit(" ", 1)[-1], rec["input"]["profile"]): rec["input"]["env"].get("business_rules")
        for rec in recorded_runs(env)
    }
    assert len(rules) == 12
    assert rules.pop(("memory", "sql+python")) == dataset_pkg.bench_rules()
    assert rules.pop(("jaffle", "sql+python")) == jaffle_rules()
    assert set(rules.values()) == {None}
    assert dataset_pkg.bench_rules() != jaffle_rules()


# The toolset of a run.


def test_toolset_reaches_probe_trials_and_metadata(tmp_path: Path, built: BuiltDataset, env: Path):
    command, record = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, profiles=["slayer", "slayer-sql"], slayer_command=command, toolset="query")
    run_dir = run_benchmark(cfg, environ=ENV)
    argvs = sorted((x["argv"] for x in launches(record)), key=len)
    assert len(argvs) == 2
    assert [argv[:2] for argv in argvs] == [["mcp", "--storage"]] * 2
    assert argvs[0][3:] == ["--toolset", "query"]
    assert argvs[1][3:] == ["--flavor", "sql", "--toolset", "query"]
    runs = recorded_runs(env)
    assert len(runs) == 2
    assert {r["input"]["env"].get("toolset") for r in runs} == {"query"}
    assert metadata_json(run_dir)["toolset"] == "query"
    assert RunMetadata.model_validate_json((run_dir / "metadata.json").read_text()).toolset == "query"


def test_run_without_a_toolset_passes_no_toolset_argument(tmp_path: Path, built: BuiltDataset, env: Path):
    command, record = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    cfg = config(tmp_path, built, td, profiles=["slayer", "slayer-sql", "sql+python"], slayer_command=command)
    run_dir = run_benchmark(cfg, environ=ENV)
    assert len(launches(record)) == 2
    assert not any("--toolset" in x["argv"] for x in launches(record))
    assert {r["input"]["env"].get("toolset") for r in recorded_runs(env)} == {None}
    assert metadata_json(run_dir).get("toolset") is None
    assert RunMetadata.model_validate_json((run_dir / "metadata.json").read_text()).toolset is None


def test_toolset_all_is_passed_as_given(tmp_path: Path, built: BuiltDataset, env: Path):
    command, record = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_benchmark(config(tmp_path, built, td, slayer_command=command, toolset="all"), environ=ENV)
    (probe,) = launches(record)
    assert probe["argv"][3:] == ["--toolset", "all"]


def test_unknown_toolset_refused():
    with pytest.raises(ValidationError) as exc:
        RunConfig(toolset="minimal")  # pyright: ignore[reportArgumentType] - an unknown toolset on purpose
    assert "all" in str(exc.value)
    assert "query" in str(exc.value)


def test_host_flavour_and_toolset_do_not_reach_the_probe(
    tmp_path: Path, built: BuiltDataset, env: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("SLAYER_MCP_FLAVOR", "sql")
    monkeypatch.setenv("SLAYER_MCP_TOOLSET", "query")
    command, record = recording_slayer(tmp_path)
    td = tasks_dir_with(tmp_path, task_doc("a", "Q1", "ANSWER 7"))
    run_benchmark(config(tmp_path, built, td, slayer_command=command), environ=ENV)
    (probe,) = launches(record)
    assert "SLAYER_MCP_FLAVOR" not in probe["env"]
    assert "SLAYER_MCP_TOOLSET" not in probe["env"]
    assert probe["argv"][3:] == []


def test_old_run_files_load_without_split_or_toolset():
    fixture = REPO / "tests" / "fixtures" / "run_repeat"
    for line in (fixture / "results.jsonl").read_text().splitlines():
        assert "holdout" not in json.loads(line)
        assert TrialResult.model_validate_json(line).holdout is None
    raw = json.loads((fixture / "metadata.json").read_text())
    assert "toolset" not in raw
    assert RunMetadata.model_validate(raw).toolset is None
