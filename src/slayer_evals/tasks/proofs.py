"""Task proofs: run each task's reference SLayer query and each trap's naive SQL on the built dataset."""

import asyncio
import datetime as dt
import json
import os
import re
import shutil
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent
from pydantic import BaseModel, Field
from slayer.core.time_points import SLAYER_NOW
from slayer.database.engine_factory import invalidate_engine
from slayer.mcp.server import ToolFailure, create_mcp_server
from slayer.storage.yaml_storage import YAMLStorage

from slayer_evals.core import DATASET_SPECS, Dataset, ParsedResult, Table, Task, error_kind
from slayer_evals.tasks.suite import ROW_MARKERS
from slayer_evals.tasks.truth import json_value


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
        ds = await storage.get_datasource(datasource)
        if ds is None:
            raise ProofError(f"{store_dir} has no datasource {datasource!r}")
        # The template holds the trial-relative database file; point the copy at the built one.
        absolute = ds.model_copy(update={"database": str(db_path.resolve())})
        await storage.save_datasource(absolute)
        out: dict[str, ReferenceResult] = {}
        try:
            for now in sorted({t.now for t in tasks}, key=lambda d: (d is not None, d or dt.date.min)):
                with _pinned_clock(now):
                    server = create_mcp_server(storage=storage)
                for task in (t for t in tasks if t.now == now):
                    out[task.id] = await _reference(server, task)
            return {t.id: out[t.id] for t in tasks}
        finally:
            # SLayer caches database engines per process; a lingering one blocks later read-only opens of the file.
            invalidate_engine(absolute)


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


async def _reference(server: Any, task: Task) -> ReferenceResult:
    try:
        result = await server.call_tool("query", {**task.slayer_query, "format": "json"})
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
    """Each task's `slayer_query` through SLayer's `query` tool, in process, on a copy of the tasks' dataset's store."""
    return asyncio.run(_references(tasks, store_dir, db_path))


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
    text = re.sub(r"\s+", "", json.dumps(task.slayer_query))
    return [r for r in task.rows if ROW_MARKERS.get(r) and not any(m in text for m in ROW_MARKERS[r])]


async def _saved(store_dir: Path, dataset: Dataset) -> set[str]:
    storage = YAMLStorage(base_dir=str(store_dir))
    datasource = DATASET_SPECS[dataset].datasource
    names: set[str] = set()
    for name in await storage.list_datasets(data_source=datasource):
        ds = await storage.get_dataset(name, data_source=datasource)
        if ds is None:
            continue
        if ds.source_queries:
            names.add(ds.name)
        names |= {m.name for m in ds.metrics if m.name}
    return names


def saved_definitions(store_dir: Path, dataset: Dataset = "bench") -> set[str]:
    """Names of a dataset's store template's saved queries (query-backed datasets) and saved metrics."""
    return asyncio.run(_saved(store_dir, dataset))
