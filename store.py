"""Persistent stock ledger, component master and price list (SQLite, data/botics.db).
All stock and price numbers are plain database arithmetic, never AI-generated."""
import os, re, sqlite3, difflib, datetime as dt
from contextlib import contextmanager
import pandas as pd

DB = os.getenv("BOTICS_DB", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "botics.db"))


@contextmanager
def _db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with _db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS components(id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE);
        CREATE TABLE IF NOT EXISTS aliases(key TEXT PRIMARY KEY, component_id TEXT);
        CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, component_id TEXT,
            qty REAL, kind TEXT, ref TEXT, vendor TEXT, unit_price REAL, doc_date TEXT);
        CREATE TABLE IF NOT EXISTS posted(supplier_gstin TEXT, invoice_no TEXT, ts TEXT, PRIMARY KEY(supplier_gstin, invoice_no));
        CREATE TABLE IF NOT EXISTS prices(key TEXT, vendor TEXT, unit_price REAL, ts TEXT, PRIMARY KEY(key, vendor));""")


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _tokens(s):  # part-number-like tokens: 5+ chars containing a digit
    return [t for t in re.findall(r"[a-z0-9]+", str(s).lower()) if len(t) >= 5 and re.search(r"\d", t)]


def components():
    with _db() as c:
        return pd.DataFrame([dict(r) for r in c.execute("SELECT id, name FROM components ORDER BY id")], columns=["id", "name"])


def match_component(query, comps, cutoff=0.8):
    qn, toks, best = norm(query), set(_tokens(query)), (0, None)
    for r in comps.itertuples():
        nn = norm(r.name)
        # whole part-number tokens only, so "500pcs" never matches inside "1500pcs"
        score = 1.0 if toks & set(re.findall(r"[a-z0-9]+", r.name.lower())) else difflib.SequenceMatcher(None, qn, nn).ratio()
        if score > best[0]:
            best = (score, r)
    return best[1] if best[0] >= cutoff else None


def is_goods(line):
    return not line["hsn"].startswith("99")  # 99xxxx = services such as delivery


def line_key(doc, line):
    return f"{doc['supplier_gstin']}|{line['sku'] or norm(line['description'])[:40]}"


def suggest(doc, line):
    """Known alias first, then a fuzzy match, otherwise a new item name."""
    comps = components()
    with _db() as c:
        a = c.execute("SELECT component_id FROM aliases WHERE key=?", (line_key(doc, line),)).fetchone()
    if a and (comps["id"] == a[0]).any():
        return comps.loc[comps["id"] == a[0], "name"].iloc[0]
    m = match_component(f"{line['description']} {line['sku']}", comps)
    if m:
        return m.name
    d = line["description"]
    return d if len(d) <= 90 else d[:90].rsplit(" ", 1)[0]


def _get_or_create(c, name):
    r = c.execute("SELECT id FROM components WHERE name=?", (name.strip(),)).fetchone()
    if r:
        return r[0]
    cid = f"BOT-CMP-{c.execute('SELECT COUNT(*) FROM components').fetchone()[0] + 1:04d}"
    c.execute("INSERT INTO components VALUES(?,?)", (cid, name.strip()))
    return cid


def is_posted(doc):
    with _db() as c:
        return c.execute("SELECT 1 FROM posted WHERE supplier_gstin=? AND invoice_no=?",
                         (doc["supplier_gstin"], doc["number"])).fetchone() is not None


def post_invoice(doc, assignments, add_stock=True):
    """assignments: [(line, stock_item_name)]. Refuses to post the same invoice twice."""
    if is_posted(doc):
        raise ValueError("This invoice was already added to stock.")
    now = dt.datetime.now().isoformat(timespec="seconds")
    with _db() as c:
        for line, name in assignments:
            cid = _get_or_create(c, name)
            c.execute("INSERT OR REPLACE INTO aliases VALUES(?,?)", (line_key(doc, line), cid))
            c.execute("INSERT INTO ledger(ts,component_id,qty,kind,ref,vendor,unit_price,doc_date) VALUES(?,?,?,?,?,?,?,?)",
                      (now, cid, line["qty"] if add_stock else 0.0, "invoice", doc["number"], doc["supplier"], line["rate"], str(doc["date"])))
        c.execute("INSERT INTO posted VALUES(?,?,?)", (doc["supplier_gstin"], doc["number"], now))
    return len(assignments)


def adjust(name, qty, note="manual adjustment"):
    with _db() as c:
        cid = _get_or_create(c, name)
        c.execute("INSERT INTO ledger(ts,component_id,qty,kind,ref) VALUES(?,?,?,?,?)",
                  (dt.datetime.now().isoformat(timespec="seconds"), cid, qty, "adjust", note))


def stock():
    with _db() as c:
        rows = c.execute("""SELECT c.id, c.name, COALESCE(SUM(l.qty),0) AS stock FROM components c
                            LEFT JOIN ledger l ON l.component_id=c.id GROUP BY c.id ORDER BY c.id""").fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["id", "name", "stock"])


def ledger():
    with _db() as c:
        rows = c.execute("""SELECT l.ts, c.name AS item, l.qty, l.kind, l.ref, l.vendor, l.unit_price
                            FROM ledger l JOIN components c ON c.id=l.component_id ORDER BY l.id DESC""").fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["ts", "item", "qty", "kind", "ref", "vendor", "unit_price"])


def price_history():
    """Latest invoice price and vendor for each stock item."""
    with _db() as c:
        rows = c.execute("""SELECT component_id, vendor, unit_price, doc_date, ref FROM ledger
                            WHERE kind='invoice' ORDER BY id""").fetchall()
    df = pd.DataFrame([dict(r) for r in rows], columns=["component_id", "vendor", "unit_price", "doc_date", "ref"])
    return df.groupby("component_id", as_index=False).last()


def save_price(key, vendor, price):
    with _db() as c:
        c.execute("INSERT OR REPLACE INTO prices VALUES(?,?,?,?)", (key, vendor, float(price), dt.datetime.now().isoformat(timespec="seconds")))


def cost_bom(req):
    """req columns: Name, Manufacturer Part, Supplier, required. Adds stock item, vendor, price, source."""
    comps, st, hist = components(), stock().set_index("id")["stock"], price_history().set_index("component_id")
    with _db() as c:
        manual = {r["key"]: (r["vendor"], r["unit_price"]) for r in c.execute("SELECT key, vendor, unit_price FROM prices ORDER BY ts")}
    rows = []
    for _, r in req.iterrows():
        mpn = "" if pd.isna(r["Manufacturer Part"]) else str(r["Manufacturer Part"])
        key = norm(r["Name"]) + "|" + norm(mpn)
        m = match_component(f"{r['Name']} {mpn}", comps)
        bom_sup = "" if pd.isna(r["Supplier"]) else str(r["Supplier"])
        item, in_stock, vendor, price, src = "", 0.0, bom_sup, float("nan"), "No price yet"
        if m is not None:
            item, in_stock = m.name, float(st.get(m.id, 0))
            if m.id in hist.index:
                vendor, price, src = hist.loc[m.id, "vendor"], float(hist.loc[m.id, "unit_price"]), "Purchase invoice"
        if src == "No price yet" and key in manual:
            vendor, price, src = manual[key][0], manual[key][1], "Saved price"
        rows.append({"key": key, "Name": r["Name"], "Manufacturer Part": mpn, "BOM supplier": bom_sup,
                     "required": int(r["required"]), "Stock item": item, "In stock": in_stock,
                     "Vendor": vendor, "Unit price": price, "Source": src})
    return pd.DataFrame(rows)
