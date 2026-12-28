"""Running selected tasks in isolated trial processes, in `repeat` or `until-pass` mode, and recording everything."""

import asyncio
import contextlib
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx2
from mcp import Client, ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel

from slayer_evals.agents import USER_ID_HEADER, slayer_server_argv, slayer_server_env
from slayer_evals.agents.claude import BENCH_SERVER, MOTLEY_SERVER, SLAYER_SERVER, AnswerCollector
from slayer_evals.core import (
    DATASET_SPECS,
    DATASETS,
    PROFILE_SPECS,
    AgentInput,
    AgentOutcome,
    Dataset,
    Profile,
    RunMetadata,
    ServedSurface,
    Table,
    Task,
    Toolset,
    Trace,
    TrialEnv,
    TrialResult,
    trial_stem,
)
from slayer_evals.dataset import STORE_DIR, BuiltDataset, bench_rules, build_datasets, jaffle_rules, load_datasets
from slayer_evals.grading import grade, trial_measures
from slayer_evals.report import write_report
from slayer_evals.runner.auth import CREDENTIAL_VARS, resolve_auth
from slayer_evals.runner.config import RunConfig, default_slayer_command, select_tasks
from slayer_evals.runner.trial import TrialSpec
from slayer_evals.tasks import compute_truths, load_tasks

# Extra wall-clock a trial process gets beyond the agent's own budget before it is killed.
KILL_GRACE_S = 60.0
VERSION_PROBE_TIMEOUT_S = 60.0
TRANSCRIPT_FILE = "transcript.jsonl"
SEED_TIMEOUT_S = 600.0
MOTLEY_INIT_TIMEOUT_S = 60.0
SEED_ERROR_TAIL = 2000
WARM_UP = "warm-up"
MISDIRECTED = 421
PROBE_ERROR_TAIL = 2000
MIN_MOTLEY_SLAYER = Version("2.0")


def _child_env() -> dict[str, str]:
    """The runner's environment without the Claude credentials."""
    return {k: v for k, v in os.environ.items() if k not in CREDENTIAL_VARS}


class SeedError(RuntimeError):
    pass


class MotleyWarmUpError(RuntimeError):
    """The Motley warm-up seed or `initialize` failed, so the run cannot start."""


class SlayerProbeError(RuntimeError):
    """A SLayer server command a selected profile uses would not start, initialize or list its tools."""


class ServerProbe(BaseModel):
    """What an MCP server reported on `initialize` and `tools/list`."""

    version: str
    tools: list[Tool]
    instructions: str = ""


def tool_list_chars(tools: Sequence[Tool]) -> int:
    """Characters of a tool list: each tool's name, description and input schema as compact JSON."""
    return sum(
        len(
            json.dumps(
                {"name": t.name, "description": t.description, "inputSchema": t.input_schema}, separators=(",", ":")
            )
        )
        for t in tools
    )


def served_surface(profile: Profile, server: str, probe: ServerProbe) -> ServedSurface:
    return ServedSurface(
        profile=profile,
        server=server,
        tools=len(probe.tools),
        tool_list_chars=tool_list_chars(probe.tools),
        instructions_chars=len(probe.instructions),
        tool_names=[t.name for t in probe.tools],
    )


async def _all_tools(session: Any) -> list[Tool]:
    tools: list[Tool] = []
    cursor: str | None = None
    while True:
        page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
        tools += page.tools
        cursor = page.next_cursor
        if not cursor:
            return tools


async def _probe_session(session: ClientSession) -> ServerProbe:
    init = await session.initialize()
    return ServerProbe(
        version=init.server_info.version, tools=await _all_tools(session), instructions=init.instructions or ""
    )


def check_motley_slayer_version(version: str) -> None:
    """Refuse a Motley backend whose SLayer cannot read the SLayer 2.x stores this harness seeds."""
    try:
        parsed = Version(version)
    except InvalidVersion as exc:
        raise ValueError(f"--motley-slayer-version {version!r} is an invalid version number") from exc
    if parsed < MIN_MOTLEY_SLAYER:
        # The Motley backend moves to SLayer 2.x in DEV-2762.
        raise ValueError(
            f"the Motley backend must run SLayer 2.x (got {version}): the stores it seeds are SLayer 2.x documents"
        )


def motley_user_id(run_dir: Path, label: str) -> str:
    """`se-<run dir name>-<12 hex>`, unique per absolute run directory and label (a trial stem or a warm-up)."""
    digest = hashlib.sha256(f"{run_dir.absolute()}|{label}".encode()).hexdigest()[:12]
    return f"se-{run_dir.name}-{digest}"


async def drain_tail(stream: asyncio.StreamReader, keep: int, echo: bool = False) -> bytes:
    """Read `stream` to EOF, keeping only its last `keep` bytes."""
    tail = bytearray()
    while chunk := await stream.read(65536):
        tail += chunk
        del tail[:-keep]
        if echo:
            sys.stderr.write(chunk.decode(errors="replace"))
            sys.stderr.flush()
    return bytes(tail)


async def seed_org(
    command: list[str], user_id: str, store: Path, db: Path, env: Mapping[str, str], echo: bool = False
) -> None:
    """Run the seed command in its own process group; raise `SeedError` with its stderr tail unless it succeeds."""
    argv = [*command, "--user-id", user_id, "--store", str(store), "--db", str(db)]
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=dict(env),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as exc:
        raise SeedError(f"motley seed failed to start: {exc}") from exc
    assert proc.stderr is not None
    # 4 bytes per character keeps at least `SEED_ERROR_TAIL` characters of UTF-8.
    drain = asyncio.ensure_future(drain_tail(proc.stderr, 4 * SEED_ERROR_TAIL, echo))
    problem: str | None = None
    try:
        await asyncio.wait_for(proc.wait(), timeout=SEED_TIMEOUT_S)
        if proc.returncode != 0:
            problem = f"motley seed failed (exit {proc.returncode})"
    except TimeoutError:
        problem = f"motley seed timed out after {SEED_TIMEOUT_S:g} s"
    finally:
        # Also stops whatever the seed started.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
    stderr = (await drain).decode(errors="replace")
    if problem is not None:
        raise SeedError(f"{problem}: {stderr[-SEED_ERROR_TAIL:].strip()}")


def _leaves(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for e in exc.exceptions for leaf in _leaves(e)]
    return [exc]


def _init_failure(url: str, exc: BaseException, statuses: Sequence[int] = ()) -> str:
    causes = []
    for e in _leaves(exc):
        if isinstance(e, TimeoutError):
            causes.append(f"no answer within {MOTLEY_INIT_TIMEOUT_S:g} s")
        else:
            causes.append(f"{type(e).__name__}: {e}")
    # mcp reports an HTTP failure without its status, so the statuses come from the HTTP client.
    if MISDIRECTED in statuses:
        causes.append(f"HTTP {MISDIRECTED}: the --motley-url host must match the backend's public_base_url")
    return f"cannot initialize the Motley MCP server at {url}: {'; '.join(causes)}"


async def warm_up_motley(
    cfg: RunConfig, datasets: Mapping[Dataset, BuiltDataset], run_dir: Path, env: Mapping[str, str]
) -> tuple[str, ServerProbe]:
    """Seed one warm-up org per dataset, then `initialize` and list the tools as the first one's user; returns
    `<name> <version>` and what the server reported."""
    assert cfg.motley_seed_command is not None
    user_ids = []
    for dataset, built in datasets.items():
        user_id = motley_user_id(run_dir, f"{WARM_UP}:{dataset}")
        try:
            await seed_org(
                cfg.motley_seed_command, user_id, built.store_dir.absolute(), built.db_path.absolute(), env, echo=True
            )
        except SeedError as exc:
            raise MotleyWarmUpError(f"warm-up ({dataset}) {exc}") from exc
        user_ids.append(user_id)
    user_id = user_ids[0]
    statuses: list[int] = []

    async def record_status(response: httpx2.Response) -> None:  # NOSONAR(S7503) - httpx2's async client awaits hooks
        statuses.append(response.status_code)

    try:
        async with asyncio.timeout(MOTLEY_INIT_TIMEOUT_S):
            http = httpx2.AsyncClient(
                headers={USER_ID_HEADER: user_id},
                timeout=MOTLEY_INIT_TIMEOUT_S,
                event_hooks={"response": [record_status]},
            )
            async with (
                http,
                streamable_http_client(cfg.motley_url, http_client=http) as (read, write),
                ClientSession(read, write) as session,
            ):
                init = await session.initialize()
                tools = await _all_tools(session)
    except Exception as exc:
        raise MotleyWarmUpError(_init_failure(cfg.motley_url, exc, statuses)) from exc
    probe = ServerProbe(version=init.server_info.version, tools=tools, instructions=init.instructions or "")
    return f"{init.server_info.name} {init.server_info.version}", probe


class Combo:
    """One (task, profile, model) to run N times or until it passes."""

    def __init__(self, task: Task, profile: Profile, model: str):
        self.task: Task = task
        self.profile: Profile = profile
        self.model: str = model

    @property
    def auto_fails(self) -> bool:
        """A task naming saved SLayer definitions, or a lookup of a saved metric, fails in raw SQL without running
        an agent."""
        metric_lookup = self.task.lookup is not None and self.task.lookup.kind == "metric"
        return (bool(self.task.uses_saved) or metric_lookup) and self.raw_sql

    @property
    def raw_sql(self) -> bool:
        return PROFILE_SPECS[self.profile].surface == "sql"

    @property
    def business_rules(self) -> str | None:
        """The plain-text rules of the task's database, for raw SQL on a `jaffle` or a `memory` task."""
        if not self.raw_sql:
            return None
        if self.task.dataset == "jaffle":
            return jaffle_rules()
        return bench_rules() if self.task.suite == "memory" else None

    @property
    def motley(self) -> bool:
        return PROFILE_SPECS[self.profile].surface == "motley"


class Runner:
    def __init__(
        self,
        cfg: RunConfig,
        datasets: Mapping[Dataset, BuiltDataset],
        truths: dict[str, Table],
        credentials: dict[str, str],
        slayer_command: list[str],
        run_dir: Path,
        slayer_version: str,
    ):
        self.cfg, self.datasets, self.truths = cfg, datasets, truths
        self.credentials, self.slayer_command, self.run_dir = credentials, slayer_command, run_dir
        self.slayer_version = slayer_version
        self.semaphore = asyncio.Semaphore(cfg.concurrency)
        self.results_path = run_dir / "results.jsonl"

    def _slayer_version(self, combo: Combo) -> str:
        """The SLayer version that answers `combo`'s trials: the Motley backend's, or the local one."""
        if combo.motley:
            assert self.cfg.motley_slayer_version is not None
            return self.cfg.motley_slayer_version
        return self.slayer_version

    def _stem(self, combo: Combo, trial: int) -> str:
        return trial_stem(combo.task.id, combo.profile, combo.model, trial)

    async def _run_agent(self, combo: Combo, trial_dir: Path, user_id: str | None) -> tuple[AgentOutcome, float]:
        dataset = combo.task.dataset
        env = TrialEnv(
            trial_dir=trial_dir,
            store_dir=trial_dir / STORE_DIR,
            db_path=trial_dir / DATASET_SPECS[dataset].db_file,
            slayer_command=self.slayer_command,
            credentials=self.credentials,
            max_turns=self.cfg.max_turns,
            timeout_s=self.cfg.timeout_s,
            transcript_path=trial_dir / TRANSCRIPT_FILE,
            motley_url=self.cfg.motley_url if user_id else None,
            motley_user_id=user_id,
            business_rules=combo.business_rules,
            now=combo.task.now,
            tool_search=self.cfg.tool_search,
            toolset=self.cfg.toolset,
        )
        inp = AgentInput(prompt=combo.task.agent_prompt, profile=combo.profile, env=env)
        spec = TrialSpec(agent=self.cfg.agent, model=combo.model, input=inp)
        with tempfile.TemporaryDirectory(prefix="slayer-evals-outcome-") as io_dir:
            outcome_path = Path(io_dir) / "outcome.json"
            start = time.monotonic()
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "slayer_evals.runner.trial",
                str(outcome_path),
                env=_child_env(),
                stdin=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            try:
                _, stderr = await asyncio.wait_for(
                    proc.communicate(spec.model_dump_json().encode()), timeout=self.cfg.timeout_s + KILL_GRACE_S
                )
            except TimeoutError:
                trace = Trace(profile=combo.profile, end_reason="timeout")
                return AgentOutcome(submission=None, trace=trace), time.monotonic() - start
            finally:
                # The agent's own subprocesses (CLI, MCP servers, Python tool) share the trial's process group.
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
            elapsed = time.monotonic() - start
            if not outcome_path.exists():
                tail = stderr.decode(errors="replace")[-2000:]
                error = f"trial process exited with {proc.returncode}: {tail}"
                trace = Trace(profile=combo.profile, end_reason="error", error=error)
                return AgentOutcome(submission=None, trace=trace), elapsed
            return AgentOutcome.model_validate_json(outcome_path.read_text()), elapsed

    async def _run_isolated(self, combo: Combo, stem: str) -> tuple[AgentOutcome, float]:
        """Run the agent in its own process on fresh copies of the database and store (and its own Motley org)."""
        async with self.semaphore:
            trial_dir = Path(tempfile.mkdtemp(prefix="slayer-evals-trial-"))
            built = self.datasets[combo.task.dataset]
            try:
                shutil.copy2(built.db_path, trial_dir / built.db_path.name)
                shutil.copytree(built.store_dir, trial_dir / STORE_DIR)
                user_id = motley_user_id(self.run_dir, stem) if combo.motley else None
                if user_id is not None:
                    assert self.cfg.motley_seed_command is not None
                    try:
                        await seed_org(
                            self.cfg.motley_seed_command,
                            user_id,
                            trial_dir / STORE_DIR,
                            built.db_path.absolute(),
                            _child_env(),
                        )
                    except SeedError as exc:
                        trace = Trace(profile=combo.profile, end_reason="error", error=str(exc))
                        return AgentOutcome(submission=None, trace=trace), 0.0
                outcome, elapsed = await self._run_agent(combo, trial_dir, user_id)
                transcript = trial_dir / TRANSCRIPT_FILE
                if transcript.exists():
                    shutil.copy2(transcript, self.run_dir / "transcripts" / f"{stem}.jsonl")
            finally:
                shutil.rmtree(trial_dir, ignore_errors=True)
        return outcome, elapsed

    async def run_trial(self, combo: Combo, trial: int) -> TrialResult:
        stem = self._stem(combo, trial)
        if combo.auto_fails:
            outcome = AgentOutcome(submission=None, trace=Trace(profile=combo.profile, end_reason="auto_fail"))
            elapsed = 0.0
        else:
            outcome, elapsed = await self._run_isolated(combo, stem)
        task = combo.task
        # A lookup has no truth.
        truth = self.truths.get(task.id)
        verdict = grade(task, truth, outcome.submission, outcome.trace)
        (self.run_dir / "traces" / f"{stem}.json").write_text(outcome.trace.model_dump_json(indent=1) + "\n")
        result = TrialResult(
            task_id=task.id,
            dataset=task.dataset,
            covers=task.covers,
            holdout=task.holdout,
            profile=combo.profile,
            model=combo.model,
            trial=trial,
            slayer_version=self._slayer_version(combo),
            verdict=verdict,
            end_reason=outcome.trace.end_reason,
            usage=outcome.trace.usage,
            cost_usd=outcome.trace.cost_usd,
            duration_s=outcome.trace.duration_s if outcome.trace.duration_s is not None else elapsed,
            xfail=task.xfail.issue if task.xfail and task.xfail.applies_to(combo.profile) else None,
            measures=trial_measures(task, truth, outcome.trace, verdict),
        )
        with self.results_path.open("a") as f:
            f.write(result.model_dump_json() + "\n")
        return result

    async def until_pass(self, combo: Combo) -> None:
        for trial in range(1, self.cfg.n + 1):
            result = await self.run_trial(combo, trial)
            if result.passed or combo.auto_fails:
                return

    async def run(self, combos: list[Combo]) -> None:
        if self.cfg.mode == "repeat":
            jobs = [self.run_trial(c, k) for k in range(1, self.cfg.n + 1) for c in combos]
        else:
            jobs = [self.until_pass(c) for c in combos]
        await asyncio.gather(*jobs)


async def probe_slayer(
    command: list[str], built: BuiltDataset, profiles: Sequence[Profile], toolset: Toolset | None = None
) -> ServerProbe:
    """Start the SLayer server `profiles` share on a throwaway store copy, with the run's toolset and no pinned clock;
    `initialize` it and list its tools. Fails naming `profiles` and the end of the server's error output."""
    with tempfile.TemporaryDirectory(prefix="slayer-evals-probe-") as tmp:
        shutil.copy2(built.db_path, Path(tmp) / built.db_path.name)
        shutil.copytree(built.store_dir, Path(tmp) / STORE_DIR)
        argv = slayer_server_argv(command, Path(tmp) / STORE_DIR, profiles[0], toolset)
        params = StdioServerParameters(command=argv[0], args=argv[1:], env=slayer_server_env(os.environ), cwd=tmp)
        errlog_path = Path(tmp) / "stderr.log"
        try:
            with errlog_path.open("w") as errlog:
                async with (
                    asyncio.timeout(VERSION_PROBE_TIMEOUT_S),
                    stdio_client(params, errlog=errlog) as (read, write),
                    ClientSession(read, write) as s,
                ):
                    return await _probe_session(s)
        except Exception as exc:
            causes = "; ".join(f"{type(e).__name__}: {e}" for e in _leaves(exc))
            tail = errlog_path.read_text(errors="replace")[-PROBE_ERROR_TAIL:].strip()
            raise SlayerProbeError(
                f"the SLayer server for {', '.join(profiles)} failed to start ({' '.join(argv[-3:])}…): "
                f"{causes}; its error output: {tail or '(none)'}"
            ) from exc


def _server_groups(profiles: Sequence[Profile]) -> list[list[Profile]]:
    """The selected SLayer profiles grouped by their server's extra arguments (one group for none selected)."""
    groups: dict[tuple[str, ...], list[Profile]] = {}
    for p in profiles:
        if PROFILE_SPECS[p].surface == "slayer":
            groups.setdefault(tuple(PROFILE_SPECS[p].server_args), []).append(p)
    return list(groups.values()) or [["slayer"]]


async def bench_probe(profile: Profile) -> ServerProbe:
    """The `bench` tools a session in `profile` registers."""
    with tempfile.TemporaryDirectory(prefix="slayer-evals-bench-") as tmp:
        server = AnswerCollector().bench_server(profile, Path(tmp) / "sandbox", Path(tmp) / "none.duckdb")
        async with Client(server["instance"]) as client:
            tools = await _all_tools(client)
            return ServerProbe(version="", tools=tools, instructions=client.instructions or "")


async def probe_slayers(
    command: list[str], built: BuiltDataset, profiles: Sequence[Profile], toolset: Toolset | None = None
) -> dict[Profile, ServerProbe]:
    """One probe per distinct SLayer server command the selected profiles use, keyed by each profile it serves."""
    out: dict[Profile, ServerProbe] = {}
    for group in _server_groups(profiles):
        probe = await probe_slayer(command, built, group, toolset)
        out |= dict.fromkeys(group, probe)
    return out


async def served_surfaces(
    profiles: Sequence[Profile], slayer: Mapping[Profile, ServerProbe], motley: ServerProbe | None
) -> list[ServedSurface]:
    """Each selected profile's MCP servers' surfaces."""
    surfaces: list[ServedSurface] = []
    for p in profiles:
        surface = PROFILE_SPECS[p].surface
        if surface == "slayer":
            surfaces.append(served_surface(p, SLAYER_SERVER, slayer[p]))
        elif surface == "motley" and motley is not None:
            surfaces.append(served_surface(p, MOTLEY_SERVER, motley))
        surfaces.append(served_surface(p, BENCH_SERVER, await bench_probe(p)))
    return surfaces


def _run_dir(out_dir: Path, started: dt.datetime) -> Path:
    base = started.strftime("%Y%m%d-%H%M%S")
    for k in range(1000):
        path = out_dir / (base if k == 0 else f"{base}-{k}")
        try:
            path.mkdir(parents=True)
            return path
        except FileExistsError:
            continue
    raise RuntimeError(f"cannot create a run directory under {out_dir}")


def _check_motley_options(cfg: RunConfig) -> bool:
    """Whether a Motley profile is selected; refuses the run when its options are missing or its backend too old."""
    if not any(PROFILE_SPECS[p].surface == "motley" for p in cfg.profiles):
        return False
    if not cfg.motley_seed_command:
        raise ValueError("the Motley profiles need a seed command (--motley-seed-cmd)")
    if not cfg.motley_slayer_version:
        raise ValueError("the Motley profiles need the backend's SLayer version (--motley-slayer-version)")
    check_motley_slayer_version(cfg.motley_slayer_version)
    return True


def run_benchmark(cfg: RunConfig, environ: Mapping[str, str] | None = None) -> Path:
    """Run the selected tasks; returns the run directory holding results, traces, transcripts and the report."""
    motley = _check_motley_options(cfg)
    credentials = resolve_auth(cfg.auth_mode, cfg.env_file, os.environ if environ is None else environ)
    assert cfg.auth_mode is not None
    tasks = select_tasks(load_tasks(cfg.tasks_dir), cfg)
    if not tasks:
        raise ValueError("no tasks match the selection")
    command = cfg.slayer_command or default_slayer_command()
    needed: list[Dataset] = [d for d in DATASETS if any(t.dataset == d for t in tasks)]
    with contextlib.ExitStack() as stack:
        if cfg.dataset_dir is not None:
            datasets = load_datasets(cfg.dataset_dir, needed)
        else:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="slayer-evals-data-")))
            datasets = build_datasets(root, needed)
        truths: dict[str, Table] = {}
        for dataset, built in datasets.items():
            truths |= compute_truths([t for t in tasks if t.dataset == dataset], built.db_path)
        started = dt.datetime.now(dt.UTC).replace(microsecond=0)
        # Every SLayer command is probed before anything is written, so an unsupported one stops the run cleanly.
        slayer_probes = asyncio.run(probe_slayers(command, next(iter(datasets.values())), cfg.profiles, cfg.toolset))
        version = next(iter(slayer_probes.values())).version
        run_dir = _run_dir(cfg.out_dir, started)
        for sub in ("traces", "transcripts"):
            (run_dir / sub).mkdir()
        server_info, motley_probe = None, None
        if motley:
            try:
                server_info, motley_probe = asyncio.run(warm_up_motley(cfg, datasets, run_dir, _child_env()))
            except BaseException:
                shutil.rmtree(run_dir, ignore_errors=True)
                raise
        surfaces = asyncio.run(served_surfaces(cfg.profiles, slayer_probes, motley_probe))
        metadata = RunMetadata(
            slayer_version=version,
            sdk_version=importlib.metadata.version("claude-agent-sdk"),
            models=cfg.models,
            profiles=cfg.profiles,
            mode=cfg.mode,
            n=cfg.n,
            max_turns=cfg.max_turns,
            timeout_s=cfg.timeout_s,
            auth_mode=cfg.auth_mode,
            started_at=started,
            motley_url=cfg.motley_url if motley else None,
            motley_server_info=server_info,
            tool_search=cfg.tool_search,
            toolset=cfg.toolset,
            surfaces=surfaces,
        )
        (run_dir / "metadata.json").write_text(metadata.model_dump_json(indent=1) + "\n")
        runner = Runner(cfg, datasets, truths, credentials, command, run_dir, version)
        combos = [Combo(t, p, m) for t in tasks for p in cfg.profiles for m in cfg.models]
        asyncio.run(runner.run(combos))
    write_report(run_dir)
    return run_dir
