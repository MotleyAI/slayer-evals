"""Store template: datasource, datasets, saved metrics and queries, 2.x spellings, no help memories."""

import json
import re
import shutil
import sys
import warnings
from pathlib import Path
from typing import Any

import duckdb
import pytest
import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent
from slayer.core.deprecation import DeprecatedInputFutureWarning
from slayer.storage.yaml_storage import YAMLStorage

import slayer_evals.dataset as dataset_module
import slayer_evals.dataset.store as store_module
from slayer_evals import tasks as tasks_module
from slayer_evals.core import Table
from slayer_evals.dataset import DB_FILE, STORE_DIR, BuiltDataset, build_dataset, load_built
from slayer_evals.tasks import ReferenceResult, load_tasks, run_references, saved_definitions
from tests.helpers import REPO, make_task

SLAYER = str(Path(sys.executable).parent / "slayer")
DATASETS = {
    "regions",
    "customers",
    "orders",
    "returns",
    "events",
    "orders_flat",
    "products",
    "order_items",
    "campaigns",
    "campaign_members",
    "cities",
    "monthly_rev",
}
LEGACY_DOC = """name: legacy_orders
sql_table: orders
columns:
  - {name: id, type: number}
"""


def text_of(res: CallToolResult) -> str:
    content = res.content[0]
    assert isinstance(content, TextContent)
    return content.text


def test_layout(built: BuiltDataset):
    assert built.db_path == built.dir / DB_FILE
    assert built.store_dir == built.dir / STORE_DIR
    assert load_built(built.dir) == built


async def test_datasource_and_granularities(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    assert sorted(await storage.list_datasources()) == ["archive", "bench"]
    ds = await storage.get_datasource("bench")
    assert ds is not None
    assert ds.type == "duckdb"
    assert ds.database is not None
    assert not Path(ds.database).is_absolute()
    grans = {g.name: g for g in ds.granularities}
    assert grans["fiscal_year"].base == "month"
    assert grans["fiscal_year"].multiple == 12
    origin = grans["fiscal_year"].origin
    assert origin is not None
    assert origin.month == 4
    assert grans["quarter_hour"].base == "minute"
    assert grans["quarter_hour"].multiple == 15


async def test_datasets_and_relationships(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    assert DATASETS <= set(await storage.list_datasets(data_source="bench"))
    assert "customers" in await targets(storage, "orders")
    assert "regions" in await targets(storage, "customers")
    assert "customers" in await targets(storage, "returns")


async def targets(storage: YAMLStorage, name: str) -> set[str]:
    dataset = await storage.get_dataset(name, data_source="bench")
    assert dataset is not None, name
    return {r.to for r in dataset.relationships}


async def test_new_datasets_relate_along_their_keys(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    assert {"orders", "products"} <= await targets(storage, "order_items")
    assert {"campaigns", "customers"} <= await targets(storage, "campaign_members")
    assert "regions" in await targets(storage, "cities")


async def test_customers_relate_to_cities_on_city_and_region(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    customers = await storage.get_dataset("customers", data_source="bench")
    assert customers is not None
    (rel,) = [r for r in customers.relationships if r.to == "cities"]
    assert sorted(zip(rel.from_columns, rel.to_columns, strict=True)) == [("city", "city"), ("region_id", "region_id")]
    assert rel.cardinality is not None
    assert rel.cardinality.value == "many_to_one"


async def test_every_relationship_declares_its_cardinality(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    for name in sorted(DATASETS):
        dataset = await storage.get_dataset(name, data_source="bench")
        assert dataset is not None, name
        for r in dataset.relationships:
            assert r.cardinality is not None, (name, r.to)


async def test_saved_metric_and_query(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    orders = await storage.get_dataset("orders", data_source="bench")
    assert orders is not None
    assert "aov" in {m.name for m in orders.metrics}
    monthly = await storage.get_dataset("monthly_rev", data_source="bench")
    assert monthly is not None
    assert monthly.source_queries


async def test_no_help_memories(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    assert await storage.get_memory_row("help.intro") is None
    assert not [m for m in await storage.list_memories() if m.id.startswith("help")]


def test_build_raises_no_deprecation_warning(tmp_path: Path):
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecatedInputFutureWarning)
        build_dataset(tmp_path)


def test_deprecated_spelling_fails_the_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    models = tmp_path / "models"
    shutil.copytree(store_module.MODELS_DIR, models)
    (models / "legacy_orders.yaml").write_text(LEGACY_DOC)
    monkeypatch.setattr(store_module, "MODELS_DIR", models)
    with pytest.raises(Exception, match="legacy_orders"):
        build_dataset(tmp_path / "out")


def query_args(query: dict) -> dict:
    return {"query": query, "format": "json"}


def rows_of(res: CallToolResult) -> list[dict]:
    payload = json.loads(text_of(res))
    return payload["data"] if isinstance(payload, dict) else payload


async def test_store_copy_loads_and_answers(built: BuiltDataset, tmp_path: Path):
    trial = tmp_path / "trial"
    shutil.copytree(built.dir, trial)
    params = StdioServerParameters(command=SLAYER, args=["mcp", "--storage", str(trial / STORE_DIR)], cwd=str(trial))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        ds = await session.call_tool("list_datasources", {})
        assert "bench" in text_of(ds)
        summary = await session.call_tool("datasets_summary", {"datasource_name": "bench"})
        assert not summary.is_error
        for dataset in DATASETS:
            assert f"`{dataset}`" in text_of(summary), dataset
        res = await session.call_tool(
            "query", query_args({"population": "orders", "metrics": [{"metric": "count(orders.*)", "alias": "n"}]})
        )
        assert not res.is_error, text_of(res)
        data = rows_of(res)
        assert data
        assert next(iter(data[0].values())) > 0
        help_intro = await session.call_tool("inspect", {"entity_type": "help", "reference": ["help:intro"]})
        assert not help_intro.is_error, text_of(help_intro)
        assert "help:intro" in text_of(help_intro)


def test_rebuild_drops_stale_store_files(tmp_path: Path):
    stale = tmp_path / STORE_DIR / "stale_model.yaml"
    stale.parent.mkdir()
    stale.write_text("name: stale\n")
    built = build_dataset(tmp_path)
    assert not stale.exists()
    assert (built.store_dir / "datasources").is_dir()


def test_load_built_rejects_a_non_dataset(tmp_path: Path):
    with pytest.raises(ValueError, match="not a built dataset"):
        load_built(tmp_path)


# The store of the 2.2 to 2.5 tasks: a second datasource, UTC events, saved definitions, memories, rules text.

NEW_DATASETS = {"accounts", "account_balances", "carriers", "shipments", "tier_revenue"}
BENCH_MEMORIES = Path(store_module.__file__).resolve().parent / "bench_store" / "memories"
LA = "America/Los_Angeles"
SLAYER_WORDS = (
    "aov",
    "period_share",
    "tier_revenue",
    "monthly_rev",
    "partition_by",
    "time_shift",
    "time_spine",
    "time_dimensions",
    "to_many_handling",
)
AGGREGATION_SUFFIX = re.compile(r"\w:(sum|min|max|avg|count|count_distinct|weighted_avg)\b")
YEAR = re.compile(r"(20\d\d)-")


def scalar(db: Path, sql: str) -> Any:
    con = duckdb.connect(str(db), read_only=True)
    try:
        row = con.execute(sql).fetchone()
        assert row is not None
        return row[0]
    finally:
        con.close()


def ask(built: BuiltDataset, **args: Any) -> ReferenceResult:
    """One `query` call on the built store, in process."""
    task = make_task(id="asked", covers=["Q8"], slayer_query=args, compare={})
    return run_references([task], built.store_dir, built.db_path)["asked"]


def table_of(ref: ReferenceResult) -> Table:
    assert ref.error is None, ref.error
    assert ref.table is not None
    return ref.table


def memory_ids() -> list[str]:
    return sorted(p.stem for p in BENCH_MEMORIES.glob("*.md"))


def memory_text(memory_id: str) -> str:
    return (BENCH_MEMORIES / f"{memory_id}.md").read_text()


async def test_two_datasources_over_one_file(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    assert sorted(await storage.list_datasources()) == ["archive", "bench"]
    bench, archive = await storage.get_datasource("bench"), await storage.get_datasource("archive")
    assert bench is not None
    assert archive is not None
    assert (archive.type, archive.database) == ("duckdb", bench.database)
    assert archive.database is not None
    assert not Path(archive.database).is_absolute()
    assert archive.schema_name == "archive"
    assert {g.name for g in bench.granularities} == {"fiscal_year", "quarter_hour"}


async def test_only_shipments_exists_in_both_datasources(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    bench = set(await storage.list_datasets(data_source="bench"))
    assert DATASETS | NEW_DATASETS <= bench
    assert await storage.list_datasets(data_source="archive") == ["shipments"]
    assert "orders_flat" in bench


async def test_new_datasets_relate_and_declare_cardinality(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    assert "customers" in await targets(storage, "accounts")
    assert "accounts" in await targets(storage, "account_balances")
    for name in ("accounts", "account_balances", "carriers", "shipments"):
        dataset = await storage.get_dataset(name, data_source="bench")
        assert dataset is not None, name
        assert all(r.cardinality is not None for r in dataset.relationships), name


async def test_event_timestamps_declared_utc(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    events = await storage.get_dataset("events", data_source="bench")
    assert events is not None
    (event_ts,) = [f for f in events.fields if f.name == "event_ts"]
    assert event_ts.time_zone == "UTC"


async def test_saved_metrics_and_queries_of_the_newer_tasks(built: BuiltDataset):
    storage = YAMLStorage(base_dir=str(built.store_dir))
    orders = await storage.get_dataset("orders", data_source="bench")
    assert orders is not None
    assert {"aov", "period_share"} <= {m.name for m in orders.metrics}
    saved: set[tuple[str, str]] = set()
    for name in await storage.list_datasets(data_source="bench"):
        dataset = await storage.get_dataset(name, data_source="bench")
        assert dataset is not None
        saved |= {(name, m.name) for m in dataset.metrics if m.name}
    assert len(saved - {("orders", "aov"), ("orders", "period_share")}) >= 2
    for name in ("monthly_rev", "tier_revenue"):
        query_backed = await storage.get_dataset(name, data_source="bench")
        assert query_backed is not None, name
        assert query_backed.source_queries, name
    assert "{tier}" in json.dumps(yaml.safe_load((store_module.MODELS_DIR / "tier_revenue.yaml").read_text()))
    assert {"period_share", "tier_revenue"} <= saved_definitions(built.store_dir)


def test_period_share_follows_the_other_grouping(built: BuiltDataset):
    for dimension in ("customers.regions.name", "customers.tier"):
        table = table_of(
            ask(
                built,
                query={
                    "population": "orders",
                    "dimensions": [dimension],
                    "time_dimensions": [{"field": "orders.order_date", "granularity": "year"}],
                    "metrics": [{"metric": "orders.period_share", "alias": "share"}],
                    "limit": 100,
                },
            )
        )
        by_year: dict[str, float] = {}
        for row in table.rows:
            (year,) = [m.group(1) for v in row[:-1] if (m := YEAR.match(str(v)))]
            by_year[year] = by_year.get(year, 0.0) + (row[-1] or 0.0)
        assert set(by_year) == {"2023", "2024", "2025"}, dimension
        assert all(abs(total - 1.0) < 1e-6 for total in by_year.values()), (dimension, by_year)


def test_shared_name_needs_its_datasource(built: BuiltDataset):
    count = {"population": "shipments", "metrics": [{"metric": "count(shipments.*)", "alias": "n"}]}
    for source, schema in (("archive", "archive"), ("bench", "main")):
        table = table_of(ask(built, query=count, data_source=source))
        assert table.rows == [[scalar(built.db_path, f"select count(*) from {schema}.shipments")]], source
    orders = {"population": "orders", "metrics": [{"metric": "count(orders.*)", "alias": "n"}]}
    assert table_of(ask(built, query=orders)).rows == [[scalar(built.db_path, "select count(*) from orders")]]


def test_time_zone_converts_event_timestamps(built: BuiltDataset):
    ref = ask(
        built,
        query={
            "population": "events",
            "time_dimensions": [{"field": "events.event_ts", "granularity": "hour"}],
            "metrics": [{"metric": "count(events.*)", "alias": "n"}],
            "time_zone": LA,
            "limit": 1000,
        },
    )
    assert "time_zone_undeclared" not in ref.warnings
    local = f"date_trunc('hour', event_ts at time zone 'UTC' at time zone '{LA}')"
    con = duckdb.connect(str(built.db_path), read_only=True)
    try:
        want = con.execute(f"select strftime({local}, '%Y-%m-%dT%H'), count(*) from events group by 1").fetchall()
    finally:
        con.close()
    assert {str(r[0])[:13]: r[1] for r in table_of(ref).rows} == dict(want)


def test_saved_query_takes_a_variable(built: BuiltDataset):
    def total(tier: str) -> float:
        table = table_of(ask(built, query="tier_revenue", variables={"tier": tier}))
        # The revenue column is the result's only float column, whatever it is grouped by.
        return sum(v for row in table.rows for v in row if isinstance(v, float))

    def revenue(tier: str) -> float:
        sql = f"select sum(o.amount) from orders o join customers c on c.id = o.customer_id where c.tier = '{tier}'"
        return scalar(built.db_path, sql)

    assert total("gold") == pytest.approx(revenue("gold"))
    assert total("silver") == pytest.approx(revenue("silver"))
    assert revenue("gold") != pytest.approx(revenue("silver"))


async def test_five_linked_bench_memories(built: BuiltDataset):
    assert len(memory_ids()) == 5
    storage = YAMLStorage(base_dir=str(built.store_dir))
    memories = {m.id: m for m in await storage.list_memories()}
    assert sorted(memories) == memory_ids()
    for memory_id, memory in memories.items():
        assert memory.learning.strip(), memory_id
        assert memory.entities, memory_id
    assert not [m for m in memories if m.startswith("help")]


def test_three_bench_memories_carry_a_task_s_rule():
    tasks = load_tasks(REPO / "tasks")
    terms = [term for t in tasks if t.suite == "memory" for term in tasks_module.PRIVATE_TERMS[t.id]]
    assert len(terms) >= 3
    carrying = {m for m in memory_ids() for term in terms if term.lower() in memory_text(m).lower()}
    assert len(carrying) == 3


async def test_bench_store_copy_lists_both_datasources_and_searches(built: BuiltDataset, tmp_path: Path):
    trial = tmp_path / "trial"
    shutil.copytree(built.dir, trial)
    tasks = load_tasks(REPO / "tasks")
    terms = [term for t in tasks if t.suite == "memory" for term in tasks_module.PRIVATE_TERMS[t.id]]
    assert terms
    params = StdioServerParameters(command=SLAYER, args=["mcp", "--storage", str(trial / STORE_DIR)], cwd=str(trial))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = text_of(await session.call_tool("list_datasources", {}))
        assert "bench" in listed
        assert "archive" in listed
        summary = await session.call_tool("datasets_summary", {"datasource_name": "bench"})
        assert not summary.is_error
        for dataset in DATASETS | NEW_DATASETS:
            assert f"`{dataset}`" in text_of(summary), dataset
        archived = await session.call_tool("datasets_summary", {"datasource_name": "archive"})
        assert "`shipments`" in text_of(archived)
        for term in terms:
            found = await session.call_tool("search", {"question": term})
            assert not found.is_error, text_of(found)
            hits = [m for m in memory_ids() if m in text_of(found)]
            assert any(term.lower() in memory_text(m).lower() for m in hits), term


# The bench business rules as plain text.


def rule_sections(text: str) -> list[str]:
    return re.findall(r"^## (\S+)\s*$", text, re.MULTILINE)


def test_one_bench_rules_section_per_memory():
    rules = dataset_module.bench_rules()
    assert rule_sections(rules) == memory_ids()
    bodies = re.split(r"^## \S+\s*$", rules, flags=re.MULTILINE)[1:]
    assert len(bodies) == 5
    assert all(b.strip() for b in bodies)


def test_bench_rules_name_no_slayer_vocabulary():
    text = dataset_module.bench_rules()
    assert [w for w in SLAYER_WORDS if re.search(rf"\b{re.escape(w)}\b", text)] == []
    assert AGGREGATION_SUFFIX.findall(text) == []
    assert "slayer" not in text.lower()


def test_bench_rules_state_each_task_s_rule_term():
    tasks = load_tasks(REPO / "tasks")
    rules = dataset_module.bench_rules().lower()
    terms = [term for t in tasks if t.suite == "memory" for term in tasks_module.PRIVATE_TERMS[t.id]]
    assert terms
    assert [term for term in terms if term.lower() not in rules] == []
