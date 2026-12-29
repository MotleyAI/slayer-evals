"""Seeded generator for the benchmark database: the probe dataset's schema at realistic size, the benchmark's own
tables, and planted edge cases."""

import datetime as dt
import itertools
import random
from pathlib import Path
from typing import Any

import duckdb


def _naive(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> dt.datetime:
    """A naive timestamp, as DuckDB `TIMESTAMP` stores it."""
    return dt.datetime(year, month, day, hour, minute, second)  # noqa: DTZ001


DEFAULT_SEED = 2055
START = dt.date(2023, 1, 1)
END = dt.date(2025, 12, 31)
# No orders in this month; returns still fall into it.
GAP_MONTH = (2024, 8)
N_CUSTOMERS = 200
N_ORDERS = 5000
N_RETURNS = 250
N_EVENTS = 600

REGIONS = [(1, "North"), (2, "South"), (3, "East"), (4, "West"), (5, "Arctic")]
# Oslo is in two regions; Arctic (5) has no customers.
CITIES = {
    1: ["Oslo", "Bergen", "Trondheim"],
    2: ["Rome", "Naples", "Oslo"],
    3: ["Vienna", "Prague"],
    4: ["Lisbon", "Porto"],
}
REGION_WEIGHTS = [0.3, 0.3, 0.2, 0.2]
TIERS = (["gold", "silver", "bronze"], [0.2, 0.35, 0.45])
FIRST = ["Ada", "Ben", "Cleo", "Dan", "Ella", "Finn", "Gia", "Hugo", "Ines", "Jon", "Kai", "Lena", "Milo", "Nora"]
LAST = ["Berg", "Costa", "Dahl", "Ek", "Fischer", "Greco", "Holm", "Ito", "Jansen", "Kovac", "Lund", "Moreau"]

SCHEMA = """
CREATE TABLE regions (id INTEGER PRIMARY KEY, name VARCHAR);
CREATE TABLE customers (
  id INTEGER PRIMARY KEY, name VARCHAR, region_id INTEGER REFERENCES regions (id), city VARCHAR,
  tier VARCHAR, credit DOUBLE, discount DOUBLE, tags VARCHAR[]
);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers (id), amount DOUBLE, status VARCHAR,
  order_date DATE
);
CREATE TABLE returns (
  id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers (id), amount DOUBLE, return_date DATE
);
CREATE TABLE events (id INTEGER PRIMARY KEY, amount DOUBLE, event_ts TIMESTAMP);
CREATE VIEW orders_flat AS
SELECT o.id, o.customer_id, o.amount, o.status, o.order_date,
       r.name AS region, c.city, c.tier, c.credit, c.discount
FROM orders o
LEFT JOIN customers c ON o.customer_id = c.id
LEFT JOIN regions r ON c.region_id = r.id;
"""
# The benchmark's own tables, created after the probe tables so those stay exactly as before.
EXTRA_SCHEMA = """
CREATE TABLE products (
  id INTEGER PRIMARY KEY, name VARCHAR, category VARCHAR, list_price DOUBLE, ratings INTEGER[]
);
CREATE TABLE order_items (
  id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders (id), product_id INTEGER REFERENCES products (id),
  quantity INTEGER, line_amount DOUBLE
);
CREATE TABLE campaigns (id INTEGER PRIMARY KEY, name VARCHAR, channel VARCHAR, start_date DATE);
CREATE TABLE campaign_members (
  campaign_id INTEGER REFERENCES campaigns (id), customer_id INTEGER REFERENCES customers (id), joined_date DATE,
  PRIMARY KEY (campaign_id, customer_id)
);
CREATE TABLE cities (
  city VARCHAR, region_id INTEGER REFERENCES regions (id), population INTEGER, size_class VARCHAR,
  PRIMARY KEY (city, region_id)
);
"""
# Account balances, shipping and the `archive` schema, created last so every earlier table stays as it was.
MORE_SCHEMA = """
CREATE TABLE accounts (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers (id), kind VARCHAR, opened_date DATE,
  credit_limit DOUBLE
);
CREATE TABLE account_balances (
  account_id INTEGER REFERENCES accounts (id), snapshot_date DATE, balance DOUBLE,
  PRIMARY KEY (account_id, snapshot_date)
);
CREATE TABLE carriers (id INTEGER PRIMARY KEY, name VARCHAR, country VARCHAR);
CREATE TABLE shipments (
  id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders (id), carrier_id INTEGER REFERENCES carriers (id),
  shipped_date DATE, weight_kg DOUBLE, cost DOUBLE
);
CREATE SCHEMA archive;
CREATE TABLE archive.shipments (
  id INTEGER PRIMARY KEY, order_id INTEGER, carrier_id INTEGER, shipped_date DATE, weight_kg DOUBLE, cost DOUBLE
);
"""
N_ACCOUNTS = 120
ACCOUNT_KINDS = ["checking", "savings", "credit"]
BALANCE_MONTHS = [(y, m) for y in (2024, 2025) for m in range(1, 13)]
SKIPPED_SNAPSHOT_RATE = 0.04
# This account has no snapshot on the quarter end 2024-06-30, inside its range.
NO_QUARTER_END_ACCOUNT = 1
NO_QUARTER_END = dt.date(2024, 6, 30)
# The last carrier is the company's own fleet.
CARRIERS = [
    (1, "Nordpost", "Norway"),
    (2, "Alpine Freight", "Austria"),
    (3, "Tejo Express", "Portugal"),
    (4, "Via Appia Cargo", "Italy"),
    (5, "Own Fleet", None),
]
CARRIER_WEIGHTS = [0.3, 0.25, 0.2, 0.15, 0.1]
SHIPPED_RATE = 0.6
N_ARCHIVED_SHIPMENTS = 400
ARCHIVE_START = dt.date(2021, 1, 1)
ARCHIVE_DAYS = 730
CATEGORIES = ["Books", "Garden", "Kitchen", "Toys", "Tools"]
N_PRODUCTS = 20
ITEM_COUNTS = ([1, 2, 3, 4], [0.35, 0.3, 0.2, 0.15])
CAMPAIGNS = [
    (1, "Spring Mailer", "email", dt.date(2023, 3, 1)),
    (2, "Summer Social", "social", dt.date(2023, 6, 1)),
    (3, "Search Push", "search", dt.date(2024, 2, 1)),
    (4, "Autumn Mailer", "email", dt.date(2024, 9, 1)),
    (5, "Holiday Mailer", "email", dt.date(2024, 11, 15)),
    (6, "New Year Social", "social", dt.date(2025, 1, 5)),
]
CAMPAIGN_SIZE = (25, 45)
# (city, region_id, population); the South's Oslo is a village, the North's the capital.
CITY_ROWS = [
    ("Oslo", 1, 700_000),
    ("Bergen", 1, 290_000),
    ("Trondheim", 1, 210_000),
    ("Rome", 2, 2_800_000),
    ("Naples", 2, 900_000),
    ("Oslo", 2, 3_000),
    ("Vienna", 3, 1_900_000),
    ("Prague", 3, 1_300_000),
    ("Lisbon", 4, 545_000),
    ("Porto", 4, 230_000),
]

# Planted rows use ids from 9001 up, so generated ids never collide with them.
NO_ORDERS_CUSTOMER = 9001
NULL_REGION_CUSTOMER = 9002
PLANTED_CUSTOMERS = [
    (NO_ORDERS_CUSTOMER, "Frank Moreau", 1, "Oslo", "gold", 600.0, 0.0),
    (NULL_REGION_CUSTOMER, "Eve Lund", None, "Paris", "silver", 500.0, 5.0),
]
# Tag pools: shared, plus extras by region and tier, so groups differ in their tag sets.
BASE_TAGS = ["vip", "eu", "partner", "newsletter"]
REGION_TAGS = {1: ["nordic"], 3: ["alpine"]}
TIER_TAGS = {"gold": ["wholesale"], "bronze": ["trial"]}
TAG_COUNTS = ([0, 1, 2, 3, 4], [0.1, 0.3, 0.3, 0.2, 0.1])
NULL_LIST_RATE = 0.06
# List witnesses on fixed ids: a repeated element, a NULL element next to others, an empty list, a NULL list.
TAG_WITNESSES: dict[int, list[str | None] | None] = {
    1: ["vip", "eu", "vip"],
    2: ["newsletter", None],
    3: [],
    4: None,
    NO_ORDERS_CUSTOMER: ["vip", "nordic"],
    NULL_REGION_CUSTOMER: ["vip", "eu"],
}
RATING_WITNESSES: dict[int, list[int | None] | None] = {1: [5, 4, 5], 2: [3, None, 4], 3: [], 4: None}
PLANTED_EVENTS = [
    (9001, 1.0, _naive(2025, 3, 1, 9, 2, 0)),
    (9002, 2.0, _naive(2025, 3, 1, 9, 14, 59)),
    (9003, 4.0, _naive(2025, 3, 1, 9, 15, 0)),
    (9004, 8.0, _naive(2025, 3, 1, 9, 47, 30)),
    (9005, 16.0, _naive(2025, 3, 1, 10, 0, 0)),
]


def _rng(seed: int, table: str) -> random.Random:
    return random.Random(f"{seed}:{table}")


def _order_days() -> list[dt.date]:
    days = [START + dt.timedelta(days=i) for i in range((END - START).days + 1)]
    return [d for d in days if (d.year, d.month) != GAP_MONTH]


def _customers(seed: int) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "customers")
    rows = []
    for cid in range(1, N_CUSTOMERS + 1):
        region = rng.choices([1, 2, 3, 4], weights=REGION_WEIGHTS)[0]
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        tier = rng.choices(TIERS[0], weights=TIERS[1])[0]
        credit = float(rng.randrange(100, 1001, 10))
        discount = float(rng.choice([0, 0, 1, 2, 3, 5, 10]))
        rows.append((cid, name, region, rng.choice(CITIES[region]), tier, credit, discount))
    return rows + PLANTED_CUSTOMERS


def _tags(seed: int, customers: list[tuple[Any, ...]]) -> dict[int, list[str | None] | None]:
    rng = _rng(seed, "customer_tags")
    tags: dict[int, list[str | None] | None] = {}
    for cid, _, region, _, tier, _, _ in customers:
        pool = BASE_TAGS + REGION_TAGS.get(region, []) + TIER_TAGS.get(tier, [])
        n = rng.choices(TAG_COUNTS[0], weights=TAG_COUNTS[1])[0]
        drawn: list[str | None] = list(rng.sample(pool, n))
        tags[cid] = None if rng.random() < NULL_LIST_RATE else drawn
    return tags | TAG_WITNESSES


def _orders(seed: int) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "orders")
    days = _order_days()
    weights = [rng.uniform(0.2, 3.0) for _ in range(N_CUSTOMERS)]
    drafts = []
    for _ in range(N_ORDERS):
        day = rng.choice(days)
        customer = rng.choices(range(1, N_CUSTOMERS + 1), weights=weights)[0]
        amount = round(rng.lognormvariate(4.0, 0.6), 2)
        status = "ok" if rng.random() < 0.88 else "bad"
        drafts.append((day, customer, amount, status))
    drafts.sort(key=lambda d: (d[0], d[1], d[2], d[3]))
    rows = [(i, c, a, s, d) for i, (d, c, a, s) in enumerate(drafts, start=1)]
    planted_days = [rng.choice(days) for _ in range(16)]
    for k, day in enumerate(sorted(planted_days[:6])):
        rows.append((9001 + k, None, round(rng.lognormvariate(4.0, 0.6), 2), "ok", day))
    for k, day in enumerate(sorted(planted_days[6:])):
        rows.append((9101 + k, NULL_REGION_CUSTOMER, round(rng.lognormvariate(4.0, 0.6), 2), "ok", day))
    return rows


def _returns(seed: int, orders: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "returns")
    returnable = [o for o in orders if o[1] is not None and o[3] == "ok" and o[0] < 9001]
    drafts = []
    for _ in range(N_RETURNS):
        _, customer, amount, _, day = rng.choice(returnable)
        when = min(day + dt.timedelta(days=rng.randint(3, 40)), END)
        drafts.append((when, customer, round(amount * rng.choice([1.0, 0.5, 0.25]), 2)))
    drafts.sort(key=lambda d: (d[0], d[1], d[2]))
    rows: list[tuple[Any, ...]] = [(i, c, a, d) for i, (d, c, a) in enumerate(drafts, start=1)]
    rows.extend(
        [
            (9001, None, 15.0, dt.date(2025, 2, 20)),
            (9002, NULL_REGION_CUSTOMER, 10.0, dt.date(2025, 1, 15)),
            (9003, 1, 40.0, dt.date(GAP_MONTH[0], GAP_MONTH[1], 12)),
        ]
    )
    return rows


def _events(seed: int) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "events")
    start = _naive(2025, 1, 1)
    span = int((_naive(2025, 7, 1) - start).total_seconds())
    stamps = sorted(start + dt.timedelta(seconds=rng.randrange(span)) for _ in range(N_EVENTS))
    rows = [(i, round(rng.uniform(1, 50), 2), ts) for i, ts in enumerate(stamps, start=1)]
    return rows + PLANTED_EVENTS


def _products(seed: int) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "products")
    rows = []
    for pid in range(1, N_PRODUCTS + 1):
        category = CATEGORIES[(pid - 1) % len(CATEGORIES)]
        rows.append((pid, f"{category} item {pid}", category, round(rng.uniform(5, 120), 2)))
    ratings_rng = _rng(seed, "product_ratings")
    ratings: dict[int, list[int | None] | None] = {
        pid: [ratings_rng.randint(1, 5) for _ in range(ratings_rng.randint(1, 8))] for pid, *_ in rows
    }
    ratings |= RATING_WITNESSES
    return [(*row, ratings[row[0]]) for row in rows]


def _split_cents(rng: random.Random, cents: int, parts: int) -> list[int]:
    """`cents` split into `parts` positive amounts; the last part takes the remainder."""
    parts = min(parts, cents) or 1
    cuts = sorted(rng.sample(range(1, cents), parts - 1)) if parts > 1 else []
    bounds = [0, *cuts, cents]
    return [b - a for a, b in itertools.pairwise(bounds)]


def _order_items(seed: int, orders: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "order_items")
    rows = []
    for order_id, _, amount, _, _ in sorted(orders, key=lambda o: o[0]):
        n = rng.choices(ITEM_COUNTS[0], weights=ITEM_COUNTS[1])[0]
        for cents in _split_cents(rng, round(amount * 100), n):
            product = rng.randrange(1, N_PRODUCTS + 1)
            rows.append((len(rows) + 1, order_id, product, rng.randint(1, 3), cents / 100))
    return rows


def _campaign_members(seed: int) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "campaign_members")
    rows = []
    for campaign_id, _, _, start in CAMPAIGNS:
        members = rng.sample(range(1, N_CUSTOMERS + 1), rng.randint(*CAMPAIGN_SIZE))
        for customer in sorted(members):
            rows.append((campaign_id, customer, start + dt.timedelta(days=rng.randint(0, 30))))
    return rows


def _cities() -> list[tuple[Any, ...]]:
    def size(population: int) -> str:
        if population >= 500_000:
            return "large"
        return "medium" if population >= 100_000 else "small"

    return [(city, region, population, size(population)) for city, region, population in CITY_ROWS]


def _month_end(year: int, month: int) -> dt.date:
    first_of_next = dt.date(year + month // 12, month % 12 + 1, 1)
    return first_of_next - dt.timedelta(days=1)


def _accounts(seed: int) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "accounts")
    rows = []
    for aid in range(1, N_ACCOUNTS + 1):
        opened = dt.date(2024, 1, 1) + dt.timedelta(days=rng.randrange(0, 300))
        limit = float(rng.choice([500, 1000, 2500, 5000, 10000]))
        rows.append((aid, rng.randrange(1, N_CUSTOMERS + 1), rng.choice(ACCOUNT_KINDS), opened, limit))
    return rows


def _account_balances(seed: int, accounts: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """One snapshot per account and month end from its opening month on, a few skipped."""
    rng = _rng(seed, "account_balances")
    rows = []
    for aid, _, _, opened, _ in accounts:
        balance = round(rng.uniform(200, 5000), 2)
        for year, month in BALANCE_MONTHS:
            day = _month_end(year, month)
            if day < opened:
                continue
            balance = round(max(0.0, balance + rng.uniform(-600, 700)), 2)
            skipped = rng.random() < SKIPPED_SNAPSHOT_RATE
            if skipped or (aid == NO_QUARTER_END_ACCOUNT and day == NO_QUARTER_END):
                continue
            rows.append((aid, day, balance))
    return rows


def _shipment(rng: random.Random, sid: int, order_id: int, day: dt.date) -> tuple[Any, ...]:
    carrier = rng.choices([c[0] for c in CARRIERS], weights=CARRIER_WEIGHTS)[0]  # NOSONAR(S2245) - seeded test data
    weight = round(rng.uniform(0.2, 30.0), 1)
    return (sid, order_id, carrier, day, weight, round(4.0 + weight * rng.uniform(0.6, 1.4), 2))


def _shipments(seed: int, orders: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    rng = _rng(seed, "shipments")
    rows = []
    for order_id, _, _, status, day in sorted(orders, key=lambda o: o[0]):
        if status == "ok" and day.year == 2025 and rng.random() < SHIPPED_RATE:
            rows.append(_shipment(rng, len(rows) + 1, order_id, day + dt.timedelta(days=rng.randint(0, 5))))
    return rows


def _archived_shipments(seed: int) -> list[tuple[Any, ...]]:
    """Shipments of before the order history: ids and order ids from 100001 up, 2021 and 2022."""
    rng = _rng(seed, "archive_shipments")
    days = sorted(ARCHIVE_START + dt.timedelta(days=rng.randrange(ARCHIVE_DAYS)) for _ in range(N_ARCHIVED_SHIPMENTS))
    return [_shipment(rng, 100_001 + k, 100_001 + k, day) for k, day in enumerate(days)]


def build_database(path: Path, seed: int = DEFAULT_SEED) -> Path:
    """Write the benchmark database to `path` (replacing it) and return the path."""
    path.unlink(missing_ok=True)
    orders = _orders(seed)
    con = duckdb.connect(str(path))
    try:
        for stmt in (s.strip() for s in (SCHEMA + EXTRA_SCHEMA + MORE_SCHEMA).split(";")):
            if stmt:
                con.execute(stmt)
        con.executemany("INSERT INTO regions VALUES (?, ?)", REGIONS)
        customers = _customers(seed)
        tags = _tags(seed, customers)
        con.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(*c, tags[c[0]]) for c in customers])
        con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)
        con.executemany("INSERT INTO returns VALUES (?, ?, ?, ?)", _returns(seed, orders))
        con.executemany("INSERT INTO events VALUES (?, ?, ?)", _events(seed))
        con.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", _products(seed))
        con.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", _order_items(seed, orders))
        con.executemany("INSERT INTO campaigns VALUES (?, ?, ?, ?)", CAMPAIGNS)
        con.executemany("INSERT INTO campaign_members VALUES (?, ?, ?)", _campaign_members(seed))
        con.executemany("INSERT INTO cities VALUES (?, ?, ?, ?)", _cities())
        accounts = _accounts(seed)
        con.executemany("INSERT INTO accounts VALUES (?, ?, ?, ?, ?)", accounts)
        con.executemany("INSERT INTO account_balances VALUES (?, ?, ?)", _account_balances(seed, accounts))
        con.executemany("INSERT INTO carriers VALUES (?, ?, ?)", CARRIERS)
        con.executemany("INSERT INTO shipments VALUES (?, ?, ?, ?, ?, ?)", _shipments(seed, orders))
        con.executemany("INSERT INTO archive.shipments VALUES (?, ?, ?, ?, ?, ?)", _archived_shipments(seed))
        con.execute("CHECKPOINT")
    finally:
        con.close()
    return path
