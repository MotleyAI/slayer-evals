"""Task proofs: reference SLayer queries, naive SQL and lookup references, checked on the built dataset."""

import asyncio
import datetime as dt
import json
import os
import re
import shutil
import tempfile
from collections.abc import Coroutine, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent
from pydantic import BaseModel, Field
from slayer.core.models import SlayerDataset
from slayer.core.time_points import SLAYER_NOW
from slayer.database.engine_factory import invalidate_engine
from slayer.mcp.server import ToolFailure, create_mcp_server
from slayer.storage.yaml_storage import YAMLStorage

from slayer_evals.core import DATASET_SPECS, Dataset, Expectation, Lookup, ParsedResult, Table, Task, error_kind
from slayer_evals.grading import is_empty_argument, match_tables
from slayer_evals.tasks.suite import ROW_MARKERS
from slayer_evals.tasks.truth import json_value

DEPRECATED = "deprecated_input"
TRUNCATED = "truncated"
MAIN_SCHEMA = "main"


class ProofError(RuntimeError):
    pass


class ReferenceResult(BaseModel):
    """A reference query's table, or the error class it raised; plus its warning kinds."""

    table: Table | None = None
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


def _error_kind(exc: ToolError) -> str:
    """The class of the SLayer error under every tool-error wrapper."""
    error: BaseException = exc
    while isinstance(error, ToolError | ToolFailure) and error.__cause__ is not None:
        error = error.__cause__
    if isinstance(error, ToolError):
        return error_kind(str(error)) or type(error).__name__
    return type(error).__name__


def _dataset_of(tasks: list[Task]) -> Dataset:
    datasets: set[Dataset] = {t.dataset for t in tasks}
    if len(datasets) > 1:
        raise ProofError(f"reference queries run on one dataset's store at a time, got {', '.join(sorted(datasets))}")
    return datasets.pop() if datasets else "bench"


async def _references(tasks: list[Task], store_dir: Path, db_path: Path) -> dict[str, ReferenceResult]:
    datasource = DATASET_SPECS[_dataset_of(tasks)].datasource
    with tempfile.TemporaryDirectory(prefix="slayer-evals-proof-") as tmp:
        store = Path(tmp) / "store"
        shutil.copytree(store_dir, store)
        storage = YAMLStorage(base_dir=str(store))
        names = await storage.list_datasources()
        if datasource not in names:
            raise ProofError(f"{store_dir} has no datasource {datasource!r}")
        # The template holds the trial-relative database file; point every datasource of the copy at the built one.
        absolute = []
        for name in names:
            ds = await storage.get_datasource(name)
            if ds is not None:
                absolute.append(ds.model_copy(update={"database": str(db_path.resolve())}))
                await storage.save_datasource(absolute[-1])
        out: dict[str, ReferenceResult] = {}
        try:
            for now in sorted({t.now for t in tasks}, key=lambda d: (d is not None, d or dt.date.min)):
                with _pinned_clock(now):
                    server = create_mcp_server(storage=storage)
                for task in (t for t in tasks if t.now == now):
                    if task.slayer_query is not None:
                        out[task.id] = await _reference(server, task, task.slayer_query)
            return {t.id: out[t.id] for t in tasks if t.id in out}
        finally:
            # SLayer caches database engines per process; a lingering one blocks later read-only opens of the file.
            for ds in absolute:
                invalidate_engine(ds)


@contextmanager
def _pinned_clock(now: dt.date | None) -> Generator[None, None, None]:
    """`SLAYER_NOW` set to `now` (unset for None) while a server is built, as SLayer reads its clock then."""
    saved = os.environ.pop(SLAYER_NOW, None)
    if now is not None:
        os.environ[SLAYER_NOW] = now.isoformat()
    try:
        yield
    finally:
        os.environ.pop(SLAYER_NOW, None)
        if saved is not None:
            os.environ[SLAYER_NOW] = saved


async def _reference(server: Any, task: Task, slayer_query: dict[str, Any]) -> ReferenceResult:
    try:
        result = await server.call_tool("query", {**slayer_query, "format": "json"})
    except ToolError as exc:
        return ReferenceResult(error=_error_kind(exc))
    text = "\n".join(c.text for c in result.content if isinstance(c, TextContent))
    if result.is_error:
        return ReferenceResult(error=error_kind(text) or "ToolError")
    parsed = ParsedResult.from_text(text)
    if parsed is None:
        raise ProofError(f"task {task.id}: slayer_query returned no table: {text[:200]}")
    return ReferenceResult(
        table=Table(columns=parsed.columns, rows=parsed.rows), warnings=[w.kind for w in parsed.warnings]
    )


def run_references(tasks: list[Task], store_dir: Path, db_path: Path) -> dict[str, ReferenceResult]:
    """Each question's `slayer_query` through SLayer's `query` tool, in process, on a copy of its dataset's store."""
    return asyncio.run(_references(tasks, store_dir, db_path))


def reference_problems(task: Task, truth: Table, ref: ReferenceResult) -> list[str]:
    """Why a question's reference query does not answer it (empty when it does)."""
    if DEPRECATED in ref.warnings:
        return [f"{task.id}: slayer_query uses a deprecated spelling ({DEPRECATED})"]
    query = task.slayer_query or {}
    problems = [
        f"{task.id}: slayer_query passes no {name} (requires_args)"
        for name in task.requires_args
        if is_empty_argument(query.get(name))
    ]
    if TRUNCATED in ref.warnings:
        problems.append(f"{task.id}: slayer_query result was truncated; its limit must cover the truth")
    if task.expects_table:
        if ref.table is None:
            problems.append(f"{task.id}: slayer_query raised {ref.error}")
        else:
            m = match_tables(truth, ref.table, task.compare)
            if not m.ok:
                problems.append(f"{task.id}: slayer_query does not match the truth: {m.reason}")
    if isinstance(task.expect, Expectation):
        got = [ref.error] if task.expect.error is not None else ref.warnings
        if not any(k in task.expect.kinds for k in got):
            problems.append(f"{task.id}: slayer_query produced {got}, expected one of {task.expect.kinds}")
    return problems


def _statements(task: Task) -> list[str]:
    naive = task.naive_sql
    if naive is None:
        return []
    return [naive] if isinstance(naive, str) else list(naive)


def run_naive(tasks: list[Task], db_path: Path) -> dict[str, list[Table]]:
    """One table per `naive_sql` statement of each task; fails naming the task if one does not run."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        out: dict[str, list[Table]] = {}
        for task in tasks:
            tables = []
            for k, sql in enumerate(_statements(task), start=1):
                try:
                    if len(con.extract_statements(sql)) != 1:
                        raise ProofError(f"task {task.id}: naive_sql #{k} must be exactly one statement")
                    cur = con.execute(sql)
                    columns = [d[0] for d in cur.description or []]
                    rows = [[json_value(v) for v in r] for r in cur.fetchall()]
                except duckdb.Error as exc:
                    raise ProofError(f"task {task.id}: naive_sql #{k} failed: {exc}") from exc
                tables.append(Table(columns=columns, rows=rows))
            out[task.id] = tables
        return out
    finally:
        con.close()


def missing_markers(task: Task) -> list[str]:
    """The covered rows with DSL markers none of which appears in the task's `slayer_query`."""
    if task.slayer_query is None:
        return []
    text = re.sub(r"\s+", "", json.dumps(task.slayer_query))
    return [r for r in task.rows if ROW_MARKERS.get(r) and not any(m in text for m in ROW_MARKERS[r])]


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run `coro` to completion, in a thread of its own when the caller is inside a running event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def _datasets(store_dir: Path) -> list[tuple[SlayerDataset, str]]:
    """Every dataset of every datasource of a store, with its datasource's database schema."""
    storage = YAMLStorage(base_dir=str(store_dir))
    out: list[tuple[SlayerDataset, str]] = []
    for datasource in await storage.list_datasources():
        config = await storage.get_datasource(datasource)
        schema = (config.schema_name if config is not None else None) or MAIN_SCHEMA
        for name in await storage.list_datasets(data_source=datasource):
            ds = await storage.get_dataset(name, data_source=datasource)
            if ds is not None:
                out.append((ds, schema))
    return out


def saved_definitions(store_dir: Path, dataset: Dataset = "bench") -> set[str]:
    """Names of a dataset's store template's saved queries (query-backed datasets) and saved metrics, over every
    datasource of the store."""
    datasets = _run(_datasets(store_dir))
    datasource = DATASET_SPECS[dataset].datasource
    if not any(ds.data_source == datasource for ds, _ in datasets):
        raise ProofError(f"{store_dir} has no dataset in datasource {datasource!r}")
    names: set[str] = set()
    for ds, _ in datasets:
        if ds.source_queries:
            names.add(ds.name)
        names |= {m.name for m in ds.metrics if m.name}
    return names


def _table_of(source: str, schema: str) -> tuple[str, str]:
    """A dataset source as (schema, table): its own schema qualifier, else its datasource's schema."""
    qualifier, _, table = source.rpartition(".")
    return (qualifier.rpartition(".")[2] or schema, table)


def _lookup_problem(
    lookup: Lookup, datasets: list[tuple[SlayerDataset, str]], columns: set[tuple[str, str, str]]
) -> str | None:
    """Why a lookup's reference is not an entity of the store and, for a field or dataset, of the database."""
    dataset, _, name = lookup.reference.partition(".")
    found = [(ds, schema) for ds, schema in datasets if ds.name == dataset]
    if not found:
        return f"the store has no dataset {dataset!r}"
    if lookup.kind == "metric":
        if not any(m.name == name for ds, _ in found for m in ds.metrics):
            return f"dataset {dataset!r} has no saved metric {name!r}"
        return None
    if lookup.kind == "field" and not any(f.name == name for ds, _ in found for f in ds.fields):
        return f"dataset {dataset!r} has no field {name!r}"
    tables = {_table_of(str(ds.source), schema) for ds, schema in found if ds.source and not ds.source_queries}
    in_database = {(s, t) for s, t, c in columns if lookup.kind == "dataset" or c == name}
    if not tables & in_database:
        return "it names no table or column of the built database"
    return None


def lookup_problems(tasks: list[Task], store_dir: Path, db_path: Path) -> list[str]:
    """Each lookup whose reference is missing from the store template or, for a field or dataset, from the database."""
    lookups = [(t.id, t.lookup) for t in tasks if t.lookup is not None]
    if not lookups:
        return []
    datasets = _run(_datasets(store_dir))
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        rows = con.execute("select table_schema, table_name, column_name from information_schema.columns").fetchall()
    finally:
        con.close()
    columns = {(str(s), str(t), str(c)) for s, t, c in rows}
    problems = []
    for task_id, lookup in lookups:
        problem = _lookup_problem(lookup, datasets, columns)
        if problem:
            problems.append(f"{task_id}: lookup reference {lookup.reference!r}: {problem}")
    return problems
