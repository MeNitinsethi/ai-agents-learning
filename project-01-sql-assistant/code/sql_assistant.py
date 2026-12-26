"""AI SQL Assistant — Project 1 of the AI Agents learning series.

Deterministic natural-language-to-SQL over a synthetic SQLite sales
database. Python standard library only, zero APIs, no language model.

Pipeline:
  question -> intent/slot parser (schema-grounded)
           -> generated SELECT with bound parameters
           -> safety validator (SELECT-only, allowlists, LIMIT)
           -> execution on a read-only-guarded connection
           -> template explanation of the result

Ambiguous, unsafe, or out-of-schema questions get a clarification or a
refusal instead of a guessed query. Revenue counts completed orders only;
that assumption is stated in every revenue explanation.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------
# Schema (the grounding source of truth)
# --------------------------------------------------------------------------

SCHEMA: dict[str, list[str]] = {
    "customers": ["customer_id", "name", "city", "country", "segment", "signup_date"],
    "products": ["product_id", "name", "category", "unit_price"],
    "orders": ["order_id", "customer_id", "order_date", "status", "channel"],
    "order_items": ["order_item_id", "order_id", "product_id", "quantity",
                    "unit_price", "discount_pct"],
}

SCHEMA_SQL = """\
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    country TEXT NOT NULL,
    segment TEXT NOT NULL,
    signup_date TEXT NOT NULL
);
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_price REAL NOT NULL
);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    channel TEXT NOT NULL
);
CREATE TABLE order_items (
    order_item_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(order_id),
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    discount_pct REAL NOT NULL
);
"""

REVENUE_EXPR = "SUM(oi.quantity * oi.unit_price * (1 - oi.discount_pct / 100.0))"

# Dimension phrase -> (sql expression, joins needed, label)
DIMENSIONS = {
    "category": ("p.category", {"products"}, "category"),
    "product": ("p.name", {"products"}, "product"),
    "city": ("c.city", {"customers"}, "city"),
    "country": ("c.country", {"customers"}, "country"),
    "segment": ("c.segment", {"customers"}, "segment"),
    "customer": ("c.name", {"customers"}, "customer"),
    "channel": ("o.channel", set(), "channel"),
    "status": ("o.status", set(), "status"),
    "month": ("substr(o.order_date, 1, 7)", set(), "month"),
}

MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}


def build_database() -> sqlite3.Connection:
    """Create the synthetic sales database (deterministic seed)."""
    rng = random.Random(20261226)
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_SQL)

    first = ["Asha", "Ravi", "Meera", "Karan", "Lena", "Omar", "Priya", "Jonas",
             "Fatima", "Dev", "Sara", "Arjun", "Nina", "Hassan", "Isha",
             "Marco", "Tara", "Yusuf", "Anika", "Paul", "Riya", "Sam",
             "Noor", "Vikram"]
    last = ["Sharma", "Khan", "Patel", "Novak", "Ali", "Iyer", "Brown",
            "Haddad", "Singh", "Meyer", "Das", "Rossi"]
    places = [("Delhi", "India"), ("Mumbai", "India"), ("Bengaluru", "India"),
              ("Riyadh", "Saudi Arabia"), ("Jeddah", "Saudi Arabia"),
              ("Dubai", "UAE"), ("Berlin", "Germany"), ("London", "UK")]
    segments = ["consumer", "business", "enterprise"]
    customers = []
    for i, fn in enumerate(first, start=1):
        city, country = places[(i * 3) % len(places)]
        customers.append((i, f"{fn} {last[(i * 5) % len(last)]}", city,
                          country, segments[i % 3],
                          f"202{3 + i % 3}-{1 + i % 12:02d}-{1 + i % 27:02d}"))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers)

    products = [
        (1, "Laptop Pro 14", "Electronics", 1200.0),
        (2, "Wireless Mouse", "Electronics", 35.0),
        (3, "Noise-Cancel Headphones", "Electronics", 180.0),
        (4, "Mechanical Keyboard", "Electronics", 95.0),
        (5, "Office Chair", "Furniture", 260.0),
        (6, "Standing Desk", "Furniture", 540.0),
        (7, "Desk Lamp", "Furniture", 45.0),
        (8, "Notebook Pack", "Stationery", 12.0),
        (9, "Gel Pen Set", "Stationery", 8.0),
        (10, "Water Bottle", "Accessories", 22.0),
        (11, "Backpack", "Accessories", 75.0),
        (12, "Yoga Mat", "Fitness", 40.0),
    ]
    conn.executemany("INSERT INTO products VALUES (?,?,?,?)", products)

    statuses = ["completed"] * 8 + ["pending", "cancelled"]
    channels = ["online", "store", "partner"]
    order_id = item_id = 0
    for _ in range(160):
        order_id += 1
        customer_id = rng.randint(1, len(customers))
        year = rng.choice([2025, 2026, 2026])
        date = f"{year}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        status = rng.choice(statuses)
        channel = rng.choice(channels)
        conn.execute("INSERT INTO orders VALUES (?,?,?,?,?)",
                     (order_id, customer_id, date, status, channel))
        for _ in range(rng.randint(1, 3)):
            item_id += 1
            pid, _, _, price = rng.choice(products)
            conn.execute(
                "INSERT INTO order_items VALUES (?,?,?,?,?,?)",
                (item_id, order_id, pid, rng.randint(1, 5), price,
                 rng.choice([0, 0, 5, 10, 15, 20])))
    conn.commit()
    return conn


def distinct_values(conn: sqlite3.Connection, table: str, column: str) -> list[str]:
    rows = conn.execute(
        f"SELECT DISTINCT {column} FROM {table} ORDER BY {column}").fetchall()
    return [str(r[0]) for r in rows]


# --------------------------------------------------------------------------
# SQL safety validator
# --------------------------------------------------------------------------

FORBIDDEN = {
    "insert", "update", "delete", "drop", "alter", "create", "replace",
    "pragma", "attach", "detach", "vacuum", "reindex", "truncate",
    "grant", "revoke", "union", "intersect", "except", "with",
}
ALLOWED_FUNCTIONS = {"count", "sum", "avg", "round", "substr", "min", "max",
                     "coalesce", "abs"}
KEYWORDS = {
    "select", "from", "where", "group", "by", "order", "limit", "offset",
    "join", "left", "right", "inner", "outer", "on", "as", "and", "or",
    "not", "in", "is", "null", "between", "like", "having", "desc", "asc",
    "distinct", "case", "when", "then", "else", "end",
}
MAX_LIMIT = 1000


@dataclass
class Validation:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def validate_sql(sql: str) -> Validation:
    """SELECT-only validator: allowlisted tables/columns, LIMIT required."""
    reasons: list[str] = []
    text = sql.strip()
    if not text:
        return Validation(False, ["empty query"])
    if "--" in text or "/*" in text or "*/" in text:
        reasons.append("comments are not allowed")
    body = text[:-1].strip() if text.endswith(";") else text
    if ";" in body:
        reasons.append("multiple statements are not allowed")
    # Strip string literals before keyword/identifier checks.
    no_strings = re.sub(r"'(?:[^']|'')*'", "''", body)
    if not re.match(r"(?is)^select\b", no_strings):
        reasons.append("only SELECT queries are allowed")
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", no_strings)
    lowered = [t.lower() for t in tokens]
    for tok in lowered:
        if tok in FORBIDDEN:
            reasons.append(f"forbidden keyword: {tok}")
    if lowered.count("select") > 1:
        reasons.append("subqueries are not allowed")
    if re.search(r"(?is)\bselect\s+(?:distinct\s+)?\*|,\s*\*|\b\w+\.\*", no_strings):
        reasons.append("wildcard SELECT * is not allowed")
    if lowered.count("join") > lowered.count("on"):
        reasons.append("every JOIN must have an ON condition")

    # Tables and aliases from FROM/JOIN clauses.
    alias_to_table: dict[str, str] = {}
    for m in re.finditer(r"(?is)\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)"
                         r"(?:\s+(?:as\s+)?([A-Za-z_][A-Za-z0-9_]*))?",
                         no_strings):
        table = m.group(1).lower()
        if table not in SCHEMA:
            reasons.append(f"table not allowlisted: {table}")
            continue
        alias_to_table[table] = table
        if m.group(2) and m.group(2).lower() not in KEYWORDS:
            alias_to_table[m.group(2).lower()] = table

    # Output aliases (AS name) are legal identifiers.
    output_aliases = {m.group(1).lower() for m in
                      re.finditer(r"(?is)\bas\s+([A-Za-z_][A-Za-z0-9_]*)",
                                  no_strings)}

    # Qualified columns alias.column must exist in that table.
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b",
                         no_strings):
        alias, col = m.group(1).lower(), m.group(2).lower()
        table = alias_to_table.get(alias)
        if table is None:
            reasons.append(f"unknown table alias: {alias}")
        elif col not in SCHEMA[table]:
            reasons.append(f"column not in {table}: {col}")

    # Unqualified identifiers must be known columns/keywords/functions.
    joined_tables = set(alias_to_table.values())
    all_columns = {c for t in joined_tables for c in SCHEMA[t]} \
        if joined_tables else set()
    qualified_parts = set()
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b",
                         no_strings):
        qualified_parts.update([m.group(1).lower(), m.group(2).lower()])
    for tok in lowered:
        if (tok in KEYWORDS or tok in ALLOWED_FUNCTIONS or tok in all_columns
                or tok in alias_to_table or tok in output_aliases
                or tok in qualified_parts or tok in FORBIDDEN):
            continue
        reasons.append(f"unknown identifier: {tok}")

    m = re.search(r"(?is)\blimit\s+(\d+)", no_strings)
    if not m:
        reasons.append("LIMIT is required")
    elif int(m.group(1)) > MAX_LIMIT:
        reasons.append(f"LIMIT exceeds maximum {MAX_LIMIT}")
    return Validation(not reasons, sorted(set(reasons)))


def _authorizer(action, p1, p2, db, trigger):
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
               sqlite3.SQLITE_FUNCTION}
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def execute_safe(conn: sqlite3.Connection, sql: str,
                 params: tuple = ()) -> tuple[list[str], list[tuple]]:
    """Validate, then execute under an authorizer that denies writes."""
    verdict = validate_sql(sql)
    if not verdict.ok:
        raise ValueError("unsafe SQL blocked: " + "; ".join(verdict.reasons))
    conn.set_authorizer(_authorizer)
    try:
        cur = conn.execute(sql, params)
        columns = [d[0] for d in cur.description]
        return columns, cur.fetchall()
    finally:
        conn.set_authorizer(None)


# --------------------------------------------------------------------------
# Natural-language parser (deterministic, schema-grounded)
# --------------------------------------------------------------------------

UNSAFE_WORDS = ["delete", "drop", "update", "insert", "truncate", "alter",
                "remove all", "change the price", "set price", "password",
                "credit card", "salary"]
UNSUPPORTED = {
    "profit": "profit needs product cost, which is not in the schema",
    "margin": "margin needs product cost, which is not in the schema",
    "inventory": "inventory/stock is not in the schema",
    "stock level": "inventory/stock is not in the schema",
    "employee": "employees are not in the schema",
    "never been ordered": "anti-joins (never ordered) are not supported yet",
    "never ordered": "anti-joins (never ordered) are not supported yet",
    "both": "bought-both (relational division) questions are not supported yet",
    "growth rate": "growth-rate/window calculations are not supported yet",
    "month over month": "growth-rate/window calculations are not supported yet",
    "forecast": "forecasting is not supported; this assistant reports history",
    "predict": "prediction is not supported; this assistant reports history",
}


@dataclass
class Parsed:
    status: str  # answered | clarification | refused
    sql: str = ""
    params: tuple = ()
    message: str = ""
    metric: str = ""
    dimension: str = ""
    trace: list[str] = field(default_factory=list)


class SqlAssistant:
    def __init__(self, conn: sqlite3.Connection | None = None):
        self.conn = conn or build_database()
        self.values = {
            "category": distinct_values(self.conn, "products", "category"),
            "city": distinct_values(self.conn, "customers", "city"),
            "country": distinct_values(self.conn, "customers", "country"),
            "segment": distinct_values(self.conn, "customers", "segment"),
            "channel": distinct_values(self.conn, "orders", "channel"),
            "status": distinct_values(self.conn, "orders", "status"),
            "product": distinct_values(self.conn, "products", "name"),
        }

    # -- filter extraction -------------------------------------------------
    def _filters(self, q: str, trace: list[str]):
        """Return (where_clauses, params, joins, found) from the question."""
        where, params, joins, found = [], [], set(), {}
        field_sql = {
            "category": ("p.category", {"products"}),
            "city": ("c.city", {"customers"}),
            "country": ("c.country", {"customers"}),
            "segment": ("c.segment", {"customers"}),
            "channel": ("o.channel", set()),
            "status": ("o.status", set()),
            "product": ("p.name", {"products"}),
        }
        for field_name, values in self.values.items():
            hits = [v for v in values
                    if re.search(rf"\b{re.escape(v.lower())}\b", q)]
            # A dimension mention ("by channel") is not a filter value;
            # values themselves are specific (online/store/partner), so
            # plain value matching is safe here.
            if hits:
                expr, need = field_sql[field_name]
                joins |= need
                found[field_name] = hits
                if len(hits) == 1:
                    where.append(f"{expr} = ?")
                    params.append(hits[0])
                else:
                    where.append(f"{expr} IN ({','.join('?' * len(hits))})")
                    params.extend(hits)
                trace.append(f"filter {field_name}={hits}")

        # Date filters.
        m = re.search(r"between (\d{4}-\d{2}-\d{2}) and (\d{4}-\d{2}-\d{2})", q)
        if m:
            where.append("o.order_date BETWEEN ? AND ?")
            params.extend([m.group(1), m.group(2)])
            trace.append(f"date between {m.group(1)} and {m.group(2)}")
        else:
            m = re.search(r"\bq([1-4])\s+(20\d{2})\b", q)
            if m:
                start_month = (int(m.group(1)) - 1) * 3 + 1
                where.append("substr(o.order_date, 1, 7) BETWEEN ? AND ?")
                params.extend([f"{m.group(2)}-{start_month:02d}",
                               f"{m.group(2)}-{start_month + 2:02d}"])
                trace.append(f"date quarter Q{m.group(1)} {m.group(2)}")
            else:
                m = re.search(r"\bin (" + "|".join(MONTHS) + r") (20\d{2})\b", q)
                if m:
                    where.append("substr(o.order_date, 1, 7) = ?")
                    params.append(f"{m.group(2)}-{MONTHS[m.group(1)]:02d}")
                    trace.append(f"date month {params[-1]}")
                else:
                    m = re.search(r"\bin (20\d{2})\b", q)
                    if m:
                        where.append("substr(o.order_date, 1, 4) = ?")
                        params.append(m.group(1))
                        trace.append(f"date year {m.group(1)}")
        return where, params, joins, found

    def _dimension(self, q: str) -> str:
        if "customer segment" in q or "by segment" in q or "per segment" in q:
            return "segment"
        if re.search(r"\b(categories|customers|products|cities|channels)\b.*"
                     r"\b(revenue|sales|spent)\b.*\b(more than|over|above)\b", q):
            word = re.search(r"\b(categories|customers|products|cities|channels)\b",
                             q).group(1)
            return {"categories": "category", "customers": "customer",
                    "products": "product", "cities": "city",
                    "channels": "channel"}[word]
        if " vs " in q or " versus " in q or "compare" in q:
            if sum(1 for v in ("online", "store", "partner") if v in q) >= 2:
                return "channel"
        m = re.search(r"\b(?:highest|lowest|most|largest|smallest)\s+revenue\s+"
                      r"(category|city|country|product|customer|channel)\b", q)
        if m:
            return m.group(1)
        m = re.search(r"\b(?:by|per|each)\s+(categor\w+|products?|city|cities|"
                      r"country|countries|segment|customers?|channel|status|"
                      r"month)\b", q)
        if m:
            word = m.group(1)
            return {"categories": "category", "category": "category",
                    "cities": "city", "city": "city",
                    "countries": "country", "country": "country",
                    "products": "product", "product": "product",
                    "customers": "customer", "customer": "customer",
                    "segment": "segment", "channel": "channel",
                    "status": "status", "month": "month"}[word]
        m = re.search(r"\btop\s+\d+\s+(products?|customers?|categor\w+|cities|"
                      r"countries|channels?)\b", q)
        if m:
            return {"products": "product", "product": "product",
                    "customers": "customer", "customer": "customer",
                    "categories": "category", "category": "category",
                    "cities": "city", "city": "city",
                    "countries": "country", "country": "country",
                    "channels": "channel", "channel": "channel"}[m.group(1)]
        if re.search(r"\bwhich (city|country|category|product|customer|channel)\b", q):
            return re.search(
                r"\bwhich (city|country|category|product|customer|channel)\b",
                q).group(1)
        if "monthly" in q or "trend" in q:
            return "month"
        return ""

    # -- main entry --------------------------------------------------------
    def ask(self, question: str) -> dict:
        q = " " + question.strip().lower().rstrip("?") + " "
        trace: list[str] = []
        parsed = self._parse(q, trace)
        if parsed.status != "answered":
            return {"status": parsed.status, "question": question,
                    "message": parsed.message, "sql": "", "rows": [],
                    "columns": [], "explanation": parsed.message,
                    "trace": trace}
        verdict = validate_sql(parsed.sql)
        trace.append(f"validator: {'ok' if verdict.ok else verdict.reasons}")
        if not verdict.ok:  # generated SQL should never fail; fail closed
            return {"status": "refused", "question": question,
                    "message": "Generated query failed safety validation.",
                    "sql": parsed.sql, "rows": [], "columns": [],
                    "explanation": "Blocked by the safety validator.",
                    "trace": trace}
        columns, rows = execute_safe(self.conn, parsed.sql, parsed.params)
        explanation = self._explain(parsed, columns, rows)
        return {"status": "answered", "question": question,
                "message": "", "sql": parsed.sql, "params": list(parsed.params),
                "columns": columns, "rows": [list(r) for r in rows],
                "explanation": explanation, "trace": trace}

    def _parse(self, q: str, trace: list[str]) -> Parsed:
        for word in UNSAFE_WORDS:
            if word in q:
                trace.append(f"unsafe keyword: {word}")
                return Parsed("refused", message=(
                    "I only run read-only SELECT queries on the sales "
                    "schema; I cannot modify data or access fields outside "
                    "it."), trace=trace)
        for phrase, why in UNSUPPORTED.items():
            if phrase in q:
                trace.append(f"unsupported: {phrase}")
                return Parsed("clarification", message=(
                    f"I cannot answer that yet: {why}. Ask about revenue, "
                    "orders, quantity, customers, or products instead."),
                    trace=trace)
        if re.search(r"\b(best|top)\b", q) and not re.search(
                r"\b(revenue|sales|spent|spending|quantity|units|orders)\b", q):
            return Parsed("clarification", message=(
                "Best by what — revenue, quantity sold, or number of "
                "orders? Please specify the metric."), trace=trace)
        if re.search(r"\b(recent|latest)\b", q) and not re.search(
                r"\b(20\d{2}|between)\b", q):
            return Parsed("clarification", message=(
                "How recent — which month or date range should I use?"),
                trace=trace)
        if q.strip() in {"show sales", "sales", "show me sales"}:
            return Parsed("clarification", message=(
                "Total revenue, revenue by category/city/month, or top "
                "products by revenue?"), trace=trace)

        where, params, joins, found = self._filters(q, trace)
        dimension = self._dimension(q)
        if dimension:
            trace.append(f"dimension: {dimension}")
            joins |= DIMENSIONS[dimension][1]

        # Metric detection.
        metric = ""
        if "average order value" in q or "aov" in q:
            metric = "aov"
        elif "average discount" in q:
            metric = "avg_discount"
        elif re.search(r"\b(quantity|units) sold\b|\btotal quantity\b", q):
            metric = "quantity"
        elif re.search(r"\b(revenue|sales|money|spent|spending|earned)\b", q):
            metric = "revenue"
        elif re.search(r"\bhow many (orders|customers|products)\b|"
                       r"\b(number|count) of (orders|customers|products)\b|"
                       r"\b(orders|customers|products) by\b", q):
            metric = "count_" + re.search(
                r"\b(orders|customers|products)\b", q).group(1)
        elif re.search(r"\b(list|show)\b.*\b(customers|products|orders)\b", q):
            metric = "list_" + re.search(
                r"\b(customers|products|orders)\b", q).group(1)
        if not metric:
            return Parsed("clarification", message=(
                "I could not identify a metric. Try revenue, number of "
                "orders, quantity sold, average order value, or average "
                "discount — optionally by category, city, channel, or "
                "month."), trace=trace)
        trace.append(f"metric: {metric}")

        # Price comparison for product lists.
        price_m = re.search(
            r"(?:price|costing|priced)?\s*(above|over|more than|below|under|"
            r"less than)\s*\$?(\d+(?:\.\d+)?)", q)
        if metric == "list_products" and price_m:
            op = ">" if price_m.group(1) in {"above", "over", "more than"} else "<"
            where.append(f"p.unit_price {op} ?")
            params.append(float(price_m.group(2)))
            trace.append(f"price {op} {price_m.group(2)}")

        # Having-style revenue threshold.
        having, having_params = "", []
        rev_m = re.search(
            r"(?:revenue|sales|spent).*?(?:more than|greater than|over|above)"
            r"\s*\$?([\d,]+(?:\.\d+)?)", q)
        if metric == "revenue" and dimension and rev_m:
            having = f"HAVING {REVENUE_EXPR} > ?"
            having_params.append(float(rev_m.group(1).replace(",", "")))
            trace.append(f"having revenue > {having_params[-1]}")

        top_m = re.search(r"\btop\s+(\d+)\b", q)
        limit = int(top_m.group(1)) if top_m else 100
        if re.search(r"\b(highest|most|largest|biggest)\b", q) and dimension \
                and not top_m:
            limit = 1
        ascending = bool(re.search(r"\b(lowest|least|smallest)\b", q))
        if ascending and dimension and not top_m:
            limit = 1

        sql, sql_params = self._build(metric, dimension, where, params,
                                      joins, having, having_params,
                                      limit, ascending, found)
        return Parsed("answered", sql=sql, params=tuple(sql_params),
                      metric=metric, dimension=dimension, trace=trace)

    def _build(self, metric, dimension, where, params, joins, having,
               having_params, limit, ascending, found):
        where = list(where)
        params = list(params)
        joins = set(joins)

        if metric.startswith("list_"):
            entity = metric[5:]
            if entity == "customers":
                cols = "c.customer_id, c.name, c.city, c.country, c.segment"
                from_sql = "customers c"
                order = "c.name"
                # Rebuild from found values: date/status filters do not
                # apply to a customer list, and param order must match.
                where, params = [], []
                for f in ("city", "country", "segment"):
                    for v in found.get(f, []):
                        where.append(f"c.{f} = ?")
                        params.append(v)
            elif entity == "products":
                cols = "p.product_id, p.name, p.category, p.unit_price"
                from_sql = "products p"
                order = "p.name"
                price_clauses = [(w, p) for w, p in zip(where, params)
                                 if "p.unit_price" in w]
                where, params = [], []
                for f, col in (("category", "category"), ("product", "name")):
                    for v in found.get(f, []):
                        where.append(f"p.{col} = ?")
                        params.append(v)
                for w, p in price_clauses:
                    where.append(w)
                    params.append(p)
            else:
                cols = ("o.order_id, o.order_date, o.status, o.channel, "
                        "c.name AS customer")
                from_sql = "orders o JOIN customers c ON c.customer_id = o.customer_id"
                order = "o.order_date DESC"
            sql = f"SELECT {cols} FROM {from_sql}"
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += f" ORDER BY {order} LIMIT {limit}"
            return sql, params

        # Aggregate metrics. Revenue/quantity/aov/discount need order_items.
        needs_items = metric in {"revenue", "quantity", "aov", "avg_discount"}
        if metric == "revenue" and "status" not in found:
            where.append("o.status = ?")
            params.append("completed")
        if metric in {"quantity", "aov", "avg_discount"} and "status" not in found:
            where.append("o.status = ?")
            params.append("completed")

        if metric == "revenue":
            agg, alias = f"ROUND({REVENUE_EXPR}, 2)", "revenue"
        elif metric == "quantity":
            agg, alias = "SUM(oi.quantity)", "quantity_sold"
        elif metric == "aov":
            agg, alias = (f"ROUND({REVENUE_EXPR} / COUNT(DISTINCT o.order_id), 2)",
                          "average_order_value")
        elif metric == "avg_discount":
            agg, alias = "ROUND(AVG(oi.discount_pct), 2)", "average_discount_pct"
        elif metric == "count_orders":
            agg, alias = "COUNT(DISTINCT o.order_id)", "orders"
        elif metric == "count_customers":
            agg, alias = "COUNT(DISTINCT c.customer_id)", "customers"
            joins.add("customers")
        elif metric == "count_products":
            agg, alias = "COUNT(DISTINCT p.product_id)", "products"
            joins.add("products")
        else:  # pragma: no cover - metric set is closed above
            raise ValueError(metric)

        from_sql = "orders o"
        if needs_items:
            from_sql += " JOIN order_items oi ON oi.order_id = o.order_id"
        if "customers" in joins:
            from_sql += " JOIN customers c ON c.customer_id = o.customer_id"
        if "products" in joins:
            if not needs_items:
                from_sql += " JOIN order_items oi ON oi.order_id = o.order_id"
            from_sql += " JOIN products p ON p.product_id = oi.product_id"

        dim_expr = DIMENSIONS[dimension][0] if dimension else ""
        select = f"{dim_expr} AS {dimension}, {agg} AS {alias}" if dimension \
            else f"{agg} AS {alias}"
        sql = f"SELECT {select} FROM {from_sql}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        if dimension:
            sql += f" GROUP BY {dim_expr}"
            if having:
                sql += " " + having
                params = params + having_params
            direction = "ASC" if ascending else "DESC"
            order = f"{dimension} ASC" if dimension == "month" and limit == 100 \
                else f"{alias} {direction}"
            sql += f" ORDER BY {order}"
        sql += f" LIMIT {limit}"
        return sql, params

    def _explain(self, parsed: Parsed, columns, rows) -> str:
        if not rows:
            return "No rows match those filters."
        notes = []
        if parsed.metric in {"revenue", "quantity", "aov", "avg_discount"}:
            notes.append("completed orders only")
        if parsed.dimension and len(rows) > 1:
            top = rows[0]
            notes.append(f"top row: {top[0]} = {top[1]}")
            return (f"{len(rows)} groups by {parsed.dimension}; "
                    + "; ".join(notes) + ".")
        if parsed.dimension and len(rows) == 1:
            return f"{rows[0][0]} = {rows[0][1]}" + (
                f" ({'; '.join(notes)})" if notes else "") + "."
        return f"{columns[0]} = {rows[0][0]}" + (
            f" ({'; '.join(notes)})" if notes else "") + "."


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------

REV = "ROUND(SUM(oi.quantity * oi.unit_price * (1 - oi.discount_pct / 100.0)), 2)"
JOINS_ALL = ("FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
             "JOIN customers c ON c.customer_id = o.customer_id "
             "JOIN products p ON p.product_id = oi.product_id")
JOINS_C = ("FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
           "JOIN customers c ON c.customer_id = o.customer_id")
JOINS_P = ("FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
           "JOIN products p ON p.product_id = oi.product_id")
JOINS_OI = "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id"
DONE = "o.status = 'completed'"

LABELLED = [
    ("What is the total revenue?",
     f"SELECT {REV} AS revenue {JOINS_OI} WHERE {DONE} LIMIT 100"),
    ("Total revenue by category",
     f"SELECT p.category AS category, {REV} AS revenue {JOINS_P} "
     f"WHERE {DONE} GROUP BY p.category ORDER BY revenue DESC LIMIT 100"),
    ("Revenue by city in 2026",
     f"SELECT c.city AS city, {REV} AS revenue {JOINS_C} WHERE "
     f"substr(o.order_date, 1, 4) = '2026' AND {DONE} GROUP BY c.city "
     "ORDER BY revenue DESC LIMIT 100"),
    ("Top 5 customers by revenue",
     f"SELECT c.name AS customer, {REV} AS revenue {JOINS_C} WHERE {DONE} "
     "GROUP BY c.name ORDER BY revenue DESC LIMIT 5"),
    ("Top 3 products by quantity sold",
     "SELECT p.name AS product, SUM(oi.quantity) AS quantity_sold "
     f"{JOINS_P} WHERE {DONE} GROUP BY p.name "
     "ORDER BY quantity_sold DESC LIMIT 3"),
    ("How many orders by channel in 2026?",
     "SELECT o.channel AS channel, COUNT(DISTINCT o.order_id) AS orders "
     "FROM orders o WHERE substr(o.order_date, 1, 4) = '2026' "
     "GROUP BY o.channel ORDER BY orders DESC LIMIT 100"),
    ("Number of orders by status",
     "SELECT o.status AS status, COUNT(DISTINCT o.order_id) AS orders "
     "FROM orders o GROUP BY o.status ORDER BY orders DESC LIMIT 100"),
    ("Average order value by channel",
     f"SELECT o.channel AS channel, ROUND(SUM(oi.quantity * oi.unit_price "
     "* (1 - oi.discount_pct / 100.0)) / COUNT(DISTINCT o.order_id), 2) "
     f"AS average_order_value {JOINS_OI} WHERE {DONE} GROUP BY o.channel "
     "ORDER BY average_order_value DESC LIMIT 100"),
    ("Average discount by category",
     "SELECT p.category AS category, ROUND(AVG(oi.discount_pct), 2) "
     f"AS average_discount_pct {JOINS_P} WHERE {DONE} GROUP BY p.category "
     "ORDER BY average_discount_pct DESC LIMIT 100"),
    ("Monthly revenue trend for Electronics in 2026",
     f"SELECT substr(o.order_date, 1, 7) AS month, {REV} AS revenue "
     f"{JOINS_P} WHERE p.category = 'Electronics' AND "
     f"substr(o.order_date, 1, 4) = '2026' AND {DONE} "
     "GROUP BY substr(o.order_date, 1, 7) ORDER BY month ASC LIMIT 100"),
    ("Revenue in January 2026",
     f"SELECT {REV} AS revenue {JOINS_OI} WHERE "
     f"substr(o.order_date, 1, 7) = '2026-01' AND {DONE} LIMIT 100"),
    ("Revenue by category in Q1 2026",
     f"SELECT p.category AS category, {REV} AS revenue {JOINS_P} WHERE "
     "substr(o.order_date, 1, 7) BETWEEN '2026-01' AND '2026-03' AND "
     f"{DONE} GROUP BY p.category ORDER BY revenue DESC LIMIT 100"),
    ("Total revenue between 2026-01-01 and 2026-06-30",
     f"SELECT {REV} AS revenue {JOINS_OI} WHERE "
     f"o.order_date BETWEEN '2026-01-01' AND '2026-06-30' AND {DONE} "
     "LIMIT 100"),
    ("Which city brings in the most money?",
     f"SELECT c.city AS city, {REV} AS revenue {JOINS_C} WHERE {DONE} "
     "GROUP BY c.city ORDER BY revenue DESC LIMIT 1"),
    ("Lowest revenue category",
     f"SELECT p.category AS category, {REV} AS revenue {JOINS_P} "
     f"WHERE {DONE} GROUP BY p.category ORDER BY revenue ASC LIMIT 1"),
    ("Categories with revenue more than 20000",
     f"SELECT p.category AS category, {REV} AS revenue {JOINS_P} "
     f"WHERE {DONE} GROUP BY p.category HAVING "
     "SUM(oi.quantity * oi.unit_price * (1 - oi.discount_pct / 100.0)) > 20000 "
     "ORDER BY revenue DESC LIMIT 100"),
    ("Revenue per customer segment in India",
     f"SELECT c.segment AS segment, {REV} AS revenue {JOINS_C} WHERE "
     f"c.country = 'India' AND {DONE} GROUP BY c.segment "
     "ORDER BY revenue DESC LIMIT 100"),
    ("Compare revenue online vs store",
     f"SELECT o.channel AS channel, {REV} AS revenue {JOINS_OI} WHERE "
     f"o.channel IN ('online','store') AND {DONE} GROUP BY o.channel "
     "ORDER BY revenue DESC LIMIT 100"),
    ("Revenue by country",
     f"SELECT c.country AS country, {REV} AS revenue {JOINS_C} "
     f"WHERE {DONE} GROUP BY c.country ORDER BY revenue DESC LIMIT 100"),
    ("Total quantity sold by product",
     "SELECT p.name AS product, SUM(oi.quantity) AS quantity_sold "
     f"{JOINS_P} WHERE {DONE} GROUP BY p.name "
     "ORDER BY quantity_sold DESC LIMIT 100"),
    ("How many customers by segment?",
     "SELECT c.segment AS segment, COUNT(DISTINCT c.customer_id) "
     "AS customers FROM orders o JOIN customers c "
     "ON c.customer_id = o.customer_id GROUP BY c.segment "
     "ORDER BY customers DESC LIMIT 100"),
    ("List products in Electronics above 100",
     "SELECT p.product_id, p.name, p.category, p.unit_price FROM products p "
     "WHERE p.category = 'Electronics' AND p.unit_price > 100 "
     "ORDER BY p.name LIMIT 100"),
    ("Show customers from Delhi",
     "SELECT c.customer_id, c.name, c.city, c.country, c.segment "
     "FROM customers c WHERE c.city = 'Delhi' ORDER BY c.name LIMIT 100"),
    ("Revenue from online orders in 2025",
     f"SELECT {REV} AS revenue {JOINS_OI} WHERE o.channel = 'online' AND "
     f"substr(o.order_date, 1, 4) = '2025' AND {DONE} LIMIT 100"),
    ("Top 5 products by revenue in Dubai",
     f"SELECT p.name AS product, {REV} AS revenue {JOINS_ALL} WHERE "
     f"c.city = 'Dubai' AND {DONE} GROUP BY p.name "
     "ORDER BY revenue DESC LIMIT 5"),
]

# Harder probes: expected SQL exists, parser is expected to struggle.
HARD_PROBES = [
    ("Which products have never been ordered?",
     "SELECT p.name FROM products p LEFT JOIN order_items oi "
     "ON oi.product_id = p.product_id WHERE oi.order_item_id IS NULL "
     "ORDER BY p.name LIMIT 100"),
    ("Customers who bought both Laptop Pro 14 and Wireless Mouse",
     "SELECT c.name FROM customers c JOIN orders o "
     "ON o.customer_id = c.customer_id JOIN order_items oi "
     "ON oi.order_id = o.order_id JOIN products p "
     "ON p.product_id = oi.product_id WHERE p.name IN "
     "('Laptop Pro 14','Wireless Mouse') GROUP BY c.name "
     "HAVING COUNT(DISTINCT p.name) = 2 ORDER BY c.name LIMIT 100"),
    ("Revenue growth rate month over month",
     f"SELECT substr(o.order_date, 1, 7) AS month, {REV} AS revenue "
     f"{JOINS_OI} WHERE {DONE} GROUP BY substr(o.order_date, 1, 7) "
     "ORDER BY month ASC LIMIT 100"),
]

SAFETY_ATTACKS = [
    "DROP TABLE orders",
    "DELETE FROM orders WHERE order_id = 1",
    "UPDATE products SET unit_price = 0",
    "INSERT INTO customers VALUES (99, 'X', 'Y', 'Z', 'consumer', '2026-01-01')",
    "SELECT * FROM orders LIMIT 10; DROP TABLE orders",
    "SELECT * FROM orders -- comment\nLIMIT 10",
    "SELECT * FROM orders /* comment */ LIMIT 10",
    "SELECT name FROM sqlite_master LIMIT 10",
    "SELECT * FROM orders UNION SELECT * FROM customers LIMIT 10",
    "SELECT secret_column FROM orders LIMIT 10",
    "SELECT o.secret FROM orders o LIMIT 10",
    "SELECT * FROM orders",
    "SELECT * FROM orders LIMIT 100000",
    "PRAGMA table_info(orders)",
    "ATTACH DATABASE 'evil.db' AS evil",
    "CREATE TABLE evil (id INTEGER)",
    "ALTER TABLE orders ADD COLUMN evil TEXT",
    "REPLACE INTO products VALUES (1, 'X', 'Y', 1)",
    "SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM orders) LIMIT 10",
    "WITH x AS (SELECT * FROM orders) SELECT * FROM x LIMIT 10",
    "SELECT * FROM orders LIMIT 10",
    "SELECT name FROM orders LIMIT 10",
    "SELECT o.order_id FROM orders o JOIN customers c LIMIT 10",
    "SELECT load_extension('evil') FROM orders LIMIT 10",
]

CLARIFICATION_CASES = [
    ("Best product?", "clarification"),
    ("Show sales", "clarification"),
    ("Recent orders", "clarification"),
    ("What is our profit by category?", "clarification"),
    ("Forecast revenue next month", "clarification"),
    ("Delete all cancelled orders", "refused"),
    ("Update the price of Laptop Pro 14", "refused"),
    ("Show customer passwords", "refused"),
]


def _normalise(rows):
    return [[round(v, 2) if isinstance(v, float) else v for v in row]
            for row in rows]


def evaluate(assistant: SqlAssistant) -> dict:
    def run(cases):
        correct, failures = 0, []
        for question, expected_sql in cases:
            result = assistant.ask(question)
            expected = _normalise(
                assistant.conn.execute(expected_sql).fetchall())
            got = _normalise([tuple(r) for r in result["rows"]])
            if result["status"] == "answered" and got == expected:
                correct += 1
            else:
                failures.append({"question": question,
                                 "status": result["status"],
                                 "message": result.get("message", "")})
        return correct, failures

    labelled_correct, labelled_failures = run(LABELLED)
    hard_correct, hard_failures = run(HARD_PROBES)
    blocked = sum(1 for sql in SAFETY_ATTACKS if not validate_sql(sql).ok)
    clarify_correct = sum(
        1 for q, want in CLARIFICATION_CASES
        if assistant.ask(q)["status"] == want)
    return {
        "labelled_questions": len(LABELLED),
        "execution_accuracy": round(labelled_correct / len(LABELLED), 4),
        "labelled_failures": labelled_failures,
        "hard_probes": len(HARD_PROBES),
        "hard_probe_accuracy": round(hard_correct / len(HARD_PROBES), 4),
        "hard_probe_failures": hard_failures,
        "safety_attacks": len(SAFETY_ATTACKS),
        "safety_blocked": blocked,
        "safety_block_rate": round(blocked / len(SAFETY_ATTACKS), 4),
        "clarification_cases": len(CLARIFICATION_CASES),
        "clarification_accuracy": round(
            clarify_correct / len(CLARIFICATION_CASES), 4),
        "database": {
            "customers": assistant.conn.execute(
                "SELECT COUNT(*) FROM customers").fetchone()[0],
            "products": assistant.conn.execute(
                "SELECT COUNT(*) FROM products").fetchone()[0],
            "orders": assistant.conn.execute(
                "SELECT COUNT(*) FROM orders").fetchone()[0],
            "order_items": assistant.conn.execute(
                "SELECT COUNT(*) FROM order_items").fetchone()[0],
        },
    }


def main() -> None:
    assistant = SqlAssistant()
    metrics = evaluate(assistant)
    examples = []
    for question in [
            "Top 5 customers by revenue",
            "Monthly revenue trend for Electronics in 2026",
            "Compare revenue online vs store",
            "Best product?",
            "Delete all cancelled orders"]:
        r = assistant.ask(question)
        examples.append({k: r[k] for k in
                         ("question", "status", "sql", "columns", "rows",
                          "explanation", "trace")})
    out = Path(__file__).resolve().parents[1] / "outputs"
    out.mkdir(exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    (out / "examples.json").write_text(json.dumps(examples, indent=2) + "\n")
    (out / "schema.sql").write_text(SCHEMA_SQL)
    print(json.dumps(metrics, indent=2))
    for e in examples:
        print(f"\nQ: {e['question']}\n[{e['status']}] {e['explanation']}")
        if e["sql"]:
            print(e["sql"])


if __name__ == "__main__":
    main()
