"""Deterministic dataset build, probe schema and planted edge cases."""

import datetime as dt
import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from slayer_evals.core import Table
from slayer_evals.dataset import DEFAULT_SEED, BuiltDataset, build_database
from slayer_evals.tasks import run_references
from tests.helpers import REPO, make_task

PROBE_TABLES = ("regions", "customers", "orders", "returns", "events", "orders_flat")
NEW_TABLES = ("products", "order_items", "campaigns", "campaign_members", "cities")
TABLES = PROBE_TABLES + NEW_TABLES
PROBE_HASHES = REPO / "tests" / "fixtures" / "probe_table_hashes.json"

# The probe dataset's columns; the benchmark adds `ADDED_COLUMNS` after them.
SCHEMA = {
    "regions": [("id", "INTEGER"), ("name", "VARCHAR")],
    "customers": [
        ("id", "INTEGER"),
        ("name", "VARCHAR"),
        ("region_id", "INTEGER"),
        ("city", "VARCHAR"),
        ("tier", "VARCHAR"),
        ("credit", "DOUBLE"),
        ("discount", "DOUBLE"),
    ],
    "orders": [
        ("id", "INTEGER"),
        ("customer_id", "INTEGER"),
        ("amount", "DOUBLE"),
        ("status", "VARCHAR"),
        ("order_date", "DATE"),
    ],
    "returns": [("id", "INTEGER"), ("customer_id", "INTEGER"), ("amount", "DOUBLE"), ("return_date", "DATE")],
    "events": [("id", "INTEGER"), ("amount", "DOUBLE"), ("event_ts", "TIMESTAMP")],
    "orders_flat": [
        ("id", "INTEGER"),
        ("customer_id", "INTEGER"),
        ("amount", "DOUBLE"),
        ("status", "VARCHAR"),
        ("order_date", "DATE"),
        ("region", "VARCHAR"),
        ("city", "VARCHAR"),
        ("tier", "VARCHAR"),
        ("credit", "DOUBLE"),
        ("discount", "DOUBLE"),
    ],
}
ADDED_COLUMNS = {"customers": [("tags", "VARCHAR[]")]}


def table_hash(db: Path, table: str, columns: str = "*") -> str:
    con = duckdb.connect(str(db), read_only=True)
    try:
        rows = con.execute(f"select {columns} from {table} order by all").fetchall()
    finally:
        con.close()
    return hashlib.sha256(repr(rows).encode()).hexdigest()


def probe_hash(db: Path, table: str) -> str:
    """The canonical hash of `table`'s probe columns."""
    return table_hash(db, table, ", ".join(c for c, _ in SCHEMA[table]))


def scalar(db: Path, sql: str):
    con = duckdb.connect(str(db), read_only=True)
    try:
        row = con.execute(sql).fetchone()
        assert row is not None
        return row[0]
    finally:
        con.close()


def test_same_seed_same_tables(tmp_path: Path):
    a = build_database(tmp_path / "a.duckdb", seed=DEFAULT_SEED)
    b = build_database(tmp_path / "b.duckdb", seed=DEFAULT_SEED)
    for t in TABLES:
        assert table_hash(a, t) == table_hash(b, t), t


def test_different_seed_different_orders(tmp_path: Path):
    a = build_database(tmp_path / "a.duckdb", seed=DEFAULT_SEED)
    b = build_database(tmp_path / "b.duckdb", seed=DEFAULT_SEED + 1)
    assert table_hash(a, "orders") != table_hash(b, "orders")


def test_different_seed_different_lists(tmp_path: Path):
    a = build_database(tmp_path / "a.duckdb", seed=DEFAULT_SEED)
    b = build_database(tmp_path / "b.duckdb", seed=DEFAULT_SEED + 1)
    assert table_hash(a, "customers", "id, tags") != table_hash(b, "customers", "id, tags")
    assert table_hash(a, "products", "id, ratings") != table_hash(b, "products", "id, ratings")


def test_probe_tables_unchanged(built: BuiltDataset):
    committed = json.loads(PROBE_HASHES.read_text())
    assert sorted(committed) == sorted(PROBE_TABLES)
    for table in PROBE_TABLES:
        assert probe_hash(built.db_path, table) == committed[table], table


def test_new_tables_are_deterministic_and_seeded(tmp_path: Path):
    a = build_database(tmp_path / "a.duckdb", seed=DEFAULT_SEED)
    b = build_database(tmp_path / "b.duckdb", seed=DEFAULT_SEED + 1)
    assert any(table_hash(a, t) != table_hash(b, t) for t in ("order_items", "campaign_members"))


def test_schema_matches_probe_layout(built: BuiltDataset):
    con = duckdb.connect(str(built.db_path), read_only=True)
    try:
        for table, cols in SCHEMA.items():
            got = con.execute(
                "select column_name, data_type from information_schema.columns "
                "where table_name = ? order by ordinal_position",
                [table],
            ).fetchall()
            assert [tuple(r) for r in got] == cols + ADDED_COLUMNS.get(table, []), table
        fks = con.execute(
            "select table_name, constraint_column_names from duckdb_constraints() where constraint_type = 'FOREIGN KEY'"
        ).fetchall()
    finally:
        con.close()
    declared = {(t, tuple(c)) for t, c in fks}
    assert {(t, c) for t, c in declared if t in PROBE_TABLES} == {
        ("customers", ("region_id",)),
        ("orders", ("customer_id",)),
        ("returns", ("customer_id",)),
    }
    assert {
        ("order_items", ("order_id",)),
        ("order_items", ("product_id",)),
        ("campaign_members", ("campaign_id",)),
        ("campaign_members", ("customer_id",)),
        ("cities", ("region_id",)),
    } <= declared


def test_new_tables_have_keys(built: BuiltDataset):
    con = duckdb.connect(str(built.db_path), read_only=True)
    try:
        pks = con.execute(
            "select table_name, constraint_column_names from duckdb_constraints() where constraint_type = 'PRIMARY KEY'"
        ).fetchall()
        columns = {
            t: {
                r[0]
                for r in con.execute(
                    "select column_name from information_schema.columns where table_name = ?", [t]
                ).fetchall()
            }
            for t in NEW_TABLES
        }
    finally:
        con.close()
    keys = {t: set(c) for t, c in pks}
    for table in NEW_TABLES:
        assert table in keys, table
    assert keys["cities"] == {"city", "region_id"}
    assert {"order_id", "product_id", "line_amount"} <= columns["order_items"]
    assert {"campaign_id", "customer_id"} <= columns["campaign_members"]
    assert {"city", "region_id"} <= columns["cities"]


def test_products_ratings_column(built: BuiltDataset):
    con = duckdb.connect(str(built.db_path), read_only=True)
    try:
        got = con.execute(
            "select data_type from information_schema.columns where table_name = 'products' and column_name = 'ratings'"
        ).fetchall()
    finally:
        con.close()
    assert got == [("INTEGER[]",)]
    assert (
        scalar(built.db_path, "select count(*) from products p, unnest(p.ratings) u(r) where r not between 1 and 5")
        == 0
    )
    assert scalar(built.db_path, "select count(*) from products p, unnest(p.ratings) u(r) where r is not null") > 0


def test_orders_flat_left_joins(built: BuiltDataset):
    db = built.db_path
    assert scalar(db, "select count(*) from orders_flat") == scalar(db, "select count(*) from orders")
    assert scalar(db, "select count(*) from orders_flat where customer_id is null and region is null") >= 1


def test_items_add_up_to_orders(built: BuiltDataset):
    db = built.db_path
    off = scalar(
        db,
        "select count(*) from orders o left join (select order_id, sum(line_amount) s, count(*) n "
        "from order_items group by 1) i on i.order_id = o.id "
        "where i.s is null or abs(i.s - o.amount) > 0.005 or i.n not between 1 and 4",
    )
    assert off == 0
    assert scalar(db, "select count(*) from order_items where order_id not in (select id from orders)") == 0
    assert scalar(db, "select count(distinct order_id) from order_items") == scalar(db, "select count(*) from orders")
    assert scalar(db, "select count(*) from (select order_id from order_items group by 1 having count(*) > 1)") > 0


def test_realistic_size(built: BuiltDataset):
    db = built.db_path
    assert 100 <= scalar(db, "select count(*) from customers") <= 400
    assert 2500 <= scalar(db, "select count(*) from orders") <= 10000
    assert scalar(db, "select min(order_date) from orders") >= dt.date(2023, 1, 1)
    assert scalar(db, "select max(order_date) from orders") <= dt.date(2025, 12, 31)


EDGE_CASES = {
    "customer with no orders": (
        "select count(*) from customers c where not exists (select 1 from orders o where o.customer_id = c.id)"
    ),
    "customer with NULL region": "select count(*) from customers where region_id is null",
    "city in two regions": (
        "select count(*) from (select city from customers where region_id is not null "
        "group by city having count(distinct region_id) >= 2)"
    ),
    "region with no customers": (
        "select count(*) from regions r where not exists (select 1 from customers c where c.region_id = r.id)"
    ),
    "order with NULL customer_id": "select count(*) from orders where customer_id is null",
    "month with returns but no orders": (
        "select count(*) from (select distinct date_trunc('month', return_date) m from returns) r "
        "where not exists (select 1 from orders o where date_trunc('month', o.order_date) = r.m)"
    ),
    "return with NULL customer_id": "select count(*) from returns where customer_id is null",
    "events in different quarter-hour buckets within one hour": (
        "select count(*) from (select date_trunc('hour', event_ts) h from events "
        "where minute(event_ts) % 15 <> 0 or second(event_ts) <> 0 "
        "group by h having count(distinct floor(minute(event_ts) / 15)) >= 2)"
    ),
    "event on the last day of a month after midnight": (
        "select count(*) from events where event_ts::date = last_day(event_ts::date) "
        "and event_ts > event_ts::date::timestamp"
    ),
    "city in two regions in cities": (
        "select count(*) from (select city from cities group by city having count(distinct region_id) >= 2)"
    ),
    "city in two regions in customers and cities": (
        "select count(*) from (select c.city from customers c join cities ci "
        "on ci.city = c.city and ci.region_id = c.region_id "
        "group by c.city having count(distinct c.region_id) >= 2)"
    ),
    "two equal-amount multi-item orders in one region": (
        "with multi as (select order_id from order_items group by 1 having count(*) > 1) "
        "select count(*) from (select c.region_id, o.amount from orders o "
        "join customers c on c.id = o.customer_id join multi m on m.order_id = o.id "
        "where c.region_id is not null group by 1, 2 having count(*) >= 2)"
    ),
    "customer with orders in two or more campaigns": (
        "select count(*) from (select cm.customer_id from campaign_members cm "
        "where exists (select 1 from orders o where o.customer_id = cm.customer_id) "
        "group by 1 having count(distinct cm.campaign_id) >= 2)"
    ),
}


def _list_cases(table: str, column: str) -> dict[str, str]:
    return {
        f"{table}.{column}: repeated element": (
            f"select count(*) from {table} where len(list_filter({column}, x -> x is not null)) > len(list_distinct({column}))"
        ),
        f"{table}.{column}: NULL element next to non-NULL ones": (
            f"select count(*) from {table} where len(list_filter({column}, x -> x is null)) >= 1 "
            f"and len(list_filter({column}, x -> x is not null)) >= 1"
        ),
        f"{table}.{column}: empty list": f"select count(*) from {table} where len({column}) = 0",
        f"{table}.{column}: NULL list": f"select count(*) from {table} where {column} is null",
    }


EDGE_CASES |= _list_cases("customers", "tags") | _list_cases("products", "ratings")
EDGE_CASES["customer tagged both vip and eu"] = "select count(*) from customers where list_has_all(tags, ['vip', 'eu'])"


@pytest.mark.parametrize("name", sorted(EDGE_CASES))
def test_planted_edge_case_present(built: BuiltDataset, name: str):
    assert scalar(built.db_path, EDGE_CASES[name]) >= 1, name


def test_month_gap_inside_order_range(built: BuiltDataset):
    gaps = scalar(
        built.db_path,
        "select count(*) from (select unnest(generate_series(date_trunc('month', min(order_date)), "
        "date_trunc('month', max(order_date)), interval 1 month)) m from orders) s "
        "where not exists (select 1 from orders o where date_trunc('month', o.order_date) = s.m)",
    )
    assert gaps >= 1


def test_store_list_columns_usable(built: BuiltDataset):
    vip = make_task(
        id="vip",
        covers=["Q27"],
        slayer_query={
            "query": {
                "population": "customers",
                "metrics": [{"metric": "count(customers.*)", "alias": "n"}],
                "filters": ["contains(customers.tags, 'vip')"],
            }
        },
    )
    ratings = make_task(
        id="ratings",
        covers=["Q27"],
        slayer_query={
            "query": {
                "population": "products",
                "metrics": [{"metric": "avg(products.ratings.value)", "alias": "avg_rating"}],
            }
        },
    )
    refs = run_references([vip, ratings], built.store_dir, built.db_path)
    for tid in ("vip", "ratings"):
        table = refs[tid].table
        assert refs[tid].error is None, (tid, refs[tid].error)
        assert isinstance(table, Table)
        assert len(table.rows) == 1, tid
        assert table.rows[0][0] is not None, tid
        assert "deprecated_input" not in refs[tid].warnings, tid


TAG_SET = "list_sort(list_distinct(list_filter(flatten(list(coalesce(c.tags, []))), x -> x is not null)))"


@pytest.mark.parametrize(
    "groups",
    [
        f"select r.name, {TAG_SET} as s from customers c join regions r on r.id = c.region_id group by 1",
        f"select c.tier, {TAG_SET} as s from customers c group by 1",
    ],
    ids=["region", "tier"],
)
def test_tag_spread_differs_between_groups(built: BuiltDataset, groups: str):
    # Per-group tag tasks only discriminate when groups carry different tags and different numbers of them.
    assert scalar(built.db_path, f"select count(distinct s) from ({groups})") >= 2
    assert scalar(built.db_path, f"select count(distinct len(s)) from ({groups})") >= 2


# Tables of the 2.2 to 2.5 tasks: account balances, decoys and the `archive` schema.

MORE_TABLES = ("accounts", "account_balances", "carriers", "shipments")
ARCHIVE_SHIPMENTS = "archive.shipments"


def columns_of(db: Path, schema: str, table: str) -> list[tuple[str, str]]:
    con = duckdb.connect(str(db), read_only=True)
    try:
        got = con.execute(
            "select column_name, data_type from information_schema.columns "
            "where table_schema = ? and table_name = ? order by ordinal_position",
            [schema, table],
        ).fetchall()
    finally:
        con.close()
    return [tuple(r) for r in got]


def test_more_tables_are_deterministic(tmp_path: Path):
    a = build_database(tmp_path / "a.duckdb", seed=DEFAULT_SEED)
    b = build_database(tmp_path / "b.duckdb", seed=DEFAULT_SEED)
    c = build_database(tmp_path / "c.duckdb", seed=DEFAULT_SEED + 1)
    for t in (*MORE_TABLES, ARCHIVE_SHIPMENTS):
        assert table_hash(a, t) == table_hash(b, t), t
    for t in ("account_balances", "shipments", ARCHIVE_SHIPMENTS):
        assert table_hash(a, t) != table_hash(c, t), t


def test_more_tables_have_rows_and_keys(built: BuiltDataset):
    con = duckdb.connect(str(built.db_path), read_only=True)
    try:
        constraints = con.execute(
            "select schema_name, table_name, constraint_type, constraint_column_names from duckdb_constraints()"
        ).fetchall()
    finally:
        con.close()
    pks = {(s, t) for s, t, kind, _ in constraints if kind == "PRIMARY KEY"}
    key_columns = {(s, t): set(c) for s, t, kind, c in constraints if kind == "PRIMARY KEY"}
    assert key_columns["main", "account_balances"] == {"account_id", "snapshot_date"}
    fks = {(s, t, tuple(c)) for s, t, kind, c in constraints if kind == "FOREIGN KEY"}
    for table in MORE_TABLES:
        assert scalar(built.db_path, f"select count(*) from main.{table}") > 0, table
        assert ("main", table) in pks, table
    assert ("archive", "shipments") in pks
    assert {("main", "accounts", ("customer_id",)), ("main", "account_balances", ("account_id",))} <= fks


def test_account_balances_layout(built: BuiltDataset):
    db = built.db_path
    assert {"id", "customer_id"} <= {c for c, _ in columns_of(db, "main", "accounts")}
    assert dict(columns_of(db, "main", "account_balances")) == {
        "account_id": "INTEGER",
        "snapshot_date": "DATE",
        "balance": "DOUBLE",
    }
    assert scalar(db, "select count(*) from accounts where customer_id is null") == 0
    assert scalar(db, "select count(*) from accounts where customer_id not in (select id from customers)") == 0
    assert scalar(db, "select count(*) from account_balances where snapshot_date <> last_day(snapshot_date)") == 0
    duplicates = "select 1 from account_balances group by account_id, snapshot_date having count(*) > 1"
    assert scalar(db, f"select count(*) from ({duplicates})") == 0
    assert scalar(db, "select count(*) from account_balances where account_id not in (select id from accounts)") == 0


def test_one_table_name_in_two_schemas(built: BuiltDataset):
    db = built.db_path
    main, archive = columns_of(db, "main", "shipments"), columns_of(db, "archive", "shipments")
    assert main
    assert main == archive
    assert scalar(db, "select count(*) from main.shipments") > 0
    assert scalar(db, "select count(*) from archive.shipments") > 0
    shared = "select * from main.shipments intersect select * from archive.shipments"
    assert scalar(db, f"select count(*) from ({shared})") == 0
    con = duckdb.connect(str(db), read_only=True)
    try:
        archived = con.execute("select table_name from information_schema.tables where table_schema = 'archive'")
        assert [r[0] for r in archived.fetchall()] == ["shipments"]
    finally:
        con.close()


ORDERS_2025 = (
    "select c.region_id, o.customer_id, count(*) as k from orders o join customers c on c.id = o.customer_id "
    "where year(o.order_date) = 2025 and c.region_id is not null group by 1, 2"
)
QUARTER_ENDS = "select distinct snapshot_date as d from account_balances where month(snapshot_date) % 3 = 0"
MORE_EDGE_CASES = {
    "third and fourth customers of a region tied on 2025 orders": (
        f"with ranked as (select region_id, k, row_number() over (partition by region_id order by k desc) as rn "
        f"from ({ORDERS_2025})) "
        "select count(*) from (select region_id from ranked where rn in (3, 4) "
        "group by 1 having count(*) = 2 and min(k) = max(k))"
    ),
    "event whose UTC date differs from its Los Angeles date": (
        "select count(*) from events "
        "where (event_ts at time zone 'UTC' at time zone 'America/Los_Angeles')::date <> event_ts::date"
    ),
    "city with a day without orders in a month in which it has orders": (
        "select count(*) from (select c.city, c.region_id, date_trunc('month', o.order_date) as m "
        "from orders o join customers c on c.id = o.customer_id group by 1, 2, 3 "
        "having count(distinct o.order_date) < day(last_day(min(o.order_date))))"
    ),
    "account without a snapshot on a quarter end inside its range": (
        f"with q as ({QUARTER_ENDS}), "
        "a as (select account_id, min(snapshot_date) as lo, max(snapshot_date) as hi from account_balances group by 1) "
        "select count(*) from a join q on q.d between a.lo and a.hi where not exists "
        "(select 1 from account_balances b where b.account_id = a.account_id and b.snapshot_date = q.d)"
    ),
    "quarter in which accounts have more than one snapshot": (
        "select count(*) from (select account_id, date_trunc('quarter', snapshot_date) from account_balances "
        "group by 1, 2 having count(*) > 1)"
    ),
    "account with a snapshot on a quarter end": (
        f"select count(*) from account_balances where snapshot_date in ({QUARTER_ENDS})"
    ),
}


@pytest.mark.parametrize("name", sorted(MORE_EDGE_CASES))
def test_more_planted_edge_cases_present(built: BuiltDataset, name: str):
    assert scalar(built.db_path, MORE_EDGE_CASES[name]) >= 1, name


def test_balances_differ_between_month_end_and_quarter_end(built: BuiltDataset):
    # Summing every snapshot of a quarter must differ from the quarter-end balance, or the trap is dead.
    summed = "select date_trunc('quarter', snapshot_date) as q, sum(balance) as b from account_balances group by 1"
    at_end = (
        "select date_trunc('quarter', snapshot_date) as q, sum(balance) as b from account_balances "
        "where month(snapshot_date) % 3 = 0 group by 1"
    )
    differing = f"select count(*) from ({summed}) s join ({at_end}) e using (q) where abs(s.b - e.b) > 0.005"
    assert scalar(built.db_path, differing) >= 1
