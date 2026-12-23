"""Store template: datasource, datasets, saved metrics and queries, 2.x spellings, no help memories."""

import json
import shutil
import sys
import warnings
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent
from slayer.core.deprecation import DeprecatedInputFutureWarning
from slayer.storage.yaml_storage import YAMLStorage

import slayer_evals.dataset.store as store_module
from slayer_evals.dataset import DB_FILE, STORE_DIR, BuiltDataset, build_dataset, load_built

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
    assert await storage.list_datasources() == ["bench"]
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
