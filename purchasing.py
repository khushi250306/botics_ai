"""Purchase order, goods receipt (GRN) and three-way match agent.
Order -> approval -> goods received (stock added) -> invoice matched against PO and goods received."""
import datetime as dt
import pandas as pd
from . import store, tasks

# Proposed approval limits from the blueprint (purchase value ex-GST). Configurable.
LIMITS = [(2000, "Department head"), (10000, "Operations manager"), (50000, "Director"), (float("inf"), "Managing Director")]


def required_approver(total):
    return next(role for limit, role in LIMITS if total <= limit)


def _fy(d=None):
    d = d or dt.date.today()
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y % 100:02d}-{(y + 1) % 100:02d}"


def init():
    with store._db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS purchase_orders(po_no TEXT PRIMARY KEY, vendor TEXT, vendor_gstin TEXT DEFAULT '', created TEXT,
            expected TEXT, status TEXT DEFAULT 'pending_approval', total REAL, approver_role TEXT, approved_by TEXT DEFAULT '',
            decided_ts TEXT, notes TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS po_lines(id INTEGER PRIMARY KEY AUTOINCREMENT, po_no TEXT, item TEXT, qty REAL, unit_price REAL);
        CREATE TABLE IF NOT EXISTS grn(grn_no TEXT PRIMARY KEY, po_no TEXT, ts TEXT);
        CREATE TABLE IF NOT EXISTS grn_lines(id INTEGER PRIMARY KEY AUTOINCREMENT, grn_no TEXT, line_id INTEGER,
            qty_received REAL, qty_rejected REAL, note TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS po_invoices(po_no TEXT, supplier_gstin TEXT, invoice_no TEXT, PRIMARY KEY(po_no, supplier_gstin, invoice_no));""")


def create_po(vendor, lines, vendor_gstin="", expected=None, notes=""):
    """lines: [(item, qty, unit_price)]. Creates the PO as 'pending_approval' and raises an approval task."""
    lines = [(str(i).strip(), float(q), float(p)) for i, q, p in lines if str(i).strip() and float(q) > 0]
    if not str(vendor).strip() or not lines:
        raise ValueError("A purchase order needs a vendor and at least one item with a quantity.")
    total, today = sum(q * p for _, q, p in lines), dt.date.today()
    role, expected = required_approver(total), expected or today + dt.timedelta(days=7)
    with store._db() as c:
        po_no = f"PO/{_fy()}/{c.execute('SELECT COUNT(*) FROM purchase_orders').fetchone()[0] + 1:04d}"
        c.execute("INSERT INTO purchase_orders(po_no,vendor,vendor_gstin,created,expected,total,approver_role,notes) VALUES(?,?,?,?,?,?,?,?)",
                  (po_no, vendor.strip(), vendor_gstin.strip(), str(today), str(expected), total, role, notes))
        c.executemany("INSERT INTO po_lines(po_no,item,qty,unit_price) VALUES(?,?,?,?)", [(po_no, i, q, p) for i, q, p in lines])
    tasks.add_task(f"Approve {po_no} to {vendor.strip()} (₹{total:,.0f}); approver: {role}", today + dt.timedelta(days=1), "high",
                   source="procurement", source_ref=f"po-approve:{po_no}")
    return po_no


def _po(po_no):
    with store._db() as c:
        r = c.execute("SELECT * FROM purchase_orders WHERE po_no=?", (po_no,)).fetchone()
    return dict(r) if r else None


def decide_po(po_no, approve, by, note=""):
    po = _po(po_no)
    if not po or po["status"] != "pending_approval":
        raise ValueError("Only a purchase order that is pending approval can be approved or rejected.")
    if not by.strip():
        raise ValueError("Enter the approver's name.")
    with store._db() as c:
        c.execute("UPDATE purchase_orders SET status=?, approved_by=?, decided_ts=?, notes=? WHERE po_no=?",
                  ("approved" if approve else "rejected", by.strip(), dt.datetime.now().isoformat(timespec="seconds"), note or po["notes"], po_no))
    tasks.complete_by_ref("procurement", f"po-approve:{po_no}")
    if approve:
        tasks.add_task(f"Follow up delivery of {po_no} from {po['vendor']}", po["expected"], "medium",
                       source="procurement", source_ref=f"po-deliver:{po_no}")


def po_lines(po_no):
    with store._db() as c:
        rows = c.execute("""SELECT l.id AS line_id, l.item, l.qty AS ordered, l.unit_price,
                COALESCE(SUM(g.qty_received),0) AS received, COALESCE(SUM(g.qty_rejected),0) AS rejected
                FROM po_lines l LEFT JOIN grn_lines g ON g.line_id=l.id WHERE l.po_no=? GROUP BY l.id ORDER BY l.id""", (po_no,)).fetchall()
    df = pd.DataFrame([dict(r) for r in rows], columns=["line_id", "item", "ordered", "unit_price", "received", "rejected"])
    df["remaining"] = (df["ordered"] - df["received"]).clip(lower=0)
    return df


def po_table():
    with store._db() as c:
        pos = [dict(r) for r in c.execute("SELECT po_no,vendor,status,total,approver_role,approved_by,expected FROM purchase_orders ORDER BY created DESC, po_no DESC")]
        inv = {r[0]: r[1] for r in c.execute("SELECT po_no, group_concat(invoice_no, ', ') FROM po_invoices GROUP BY po_no")}
    for p in pos:
        pl = po_lines(p["po_no"])
        p["received_%"] = round(100 * pl["received"].sum() / pl["ordered"].sum()) if len(pl) else 0
        p["invoices"] = inv.get(p["po_no"], "")
    return pd.DataFrame(pos, columns=["po_no", "vendor", "status", "total", "approver_role", "approved_by", "expected", "received_%", "invoices"])


def receive(po_no, entries):
    """entries: [(line_id, qty_received, qty_rejected, note)]. Adds accepted quantity (received - rejected) to stock."""
    po, pl = _po(po_no), po_lines(po_no)
    if not po or po["status"] not in ("approved", "partially_received"):
        raise ValueError("Goods can only be received against an approved purchase order.")
    todo, by_id = [], pl.set_index("line_id")
    for lid, rec, rej, note in entries:
        rec, rej = float(rec), float(rej)
        if rec <= 0:
            continue
        r = by_id.loc[lid]
        if rej < 0 or rej > rec:
            raise ValueError(f"Rejected quantity for '{r['item']}' must be between 0 and the quantity received.")
        if rec > r["remaining"] + 1e-9:
            raise ValueError(f"'{r['item']}': receiving {rec:g} but only {r['remaining']:g} still expected.")
        todo.append((lid, r["item"], r["unit_price"], rec, rej, note))
    if not todo:
        raise ValueError("Nothing to receive: enter a quantity for at least one line.")
    now = dt.datetime.now().isoformat(timespec="seconds")
    with store._db() as c:
        grn_no = f"GRN/{_fy()}/{c.execute('SELECT COUNT(*) FROM grn').fetchone()[0] + 1:04d}"
        c.execute("INSERT INTO grn VALUES(?,?,?)", (grn_no, po_no, now))
        for lid, item, price, rec, rej, note in todo:
            c.execute("INSERT INTO grn_lines(grn_no,line_id,qty_received,qty_rejected,note) VALUES(?,?,?,?,?)", (grn_no, lid, rec, rej, note))
            if rec - rej > 0:
                cid = store._get_or_create(c, item)
                c.execute("INSERT INTO ledger(ts,component_id,qty,kind,ref,vendor,unit_price,doc_date) VALUES(?,?,?,?,?,?,?,?)",
                          (now, cid, rec - rej, "grn", grn_no, po["vendor"], price, str(dt.date.today())))
        got = {lid: rec for lid, _, _, rec, _, _ in todo}
        done = all(r.remaining - got.get(r.line_id, 0) <= 1e-9 for r in pl.itertuples())
        c.execute("UPDATE purchase_orders SET status=? WHERE po_no=?", ("received" if done else "partially_received", po_no))
    if done:
        tasks.complete_by_ref("procurement", f"po-deliver:{po_no}")
    for lid, item, price, rec, rej, note in todo:
        if rej > 0:
            tasks.add_task(f"Return or replace {rej:g} x {item} rejected on {grn_no} ({po['vendor']})",
                           dt.date.today() + dt.timedelta(days=2), "high", source="procurement", source_ref=f"reject:{grn_no}:{lid}")
    return grn_no


def grn_history(po_no):
    with store._db() as c:
        rows = c.execute("""SELECT g.grn_no, g.ts, l.item, x.qty_received, x.qty_rejected, x.note FROM grn g
                JOIN grn_lines x ON x.grn_no=g.grn_no JOIN po_lines l ON l.id=x.line_id WHERE g.po_no=? ORDER BY g.ts""", (po_no,)).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["grn_no", "ts", "item", "qty_received", "qty_rejected", "note"])


def open_pos():
    with store._db() as c:
        return [f"{r[0]} · {r[1]}" for r in c.execute(
            "SELECT po_no, vendor FROM purchase_orders WHERE status IN ('approved','partially_received','received') ORDER BY po_no DESC")]


def link_invoice(po_no, doc):
    with store._db() as c:
        c.execute("INSERT OR IGNORE INTO po_invoices VALUES(?,?,?)", (po_no, doc["supplier_gstin"], doc["number"]))


def suggest_po_item(line, po_items):
    m = store.match_component(f"{line['description']} {line['sku']}", pd.DataFrame({"id": range(len(po_items)), "name": po_items}), cutoff=0.6)
    return m.name if m else None


def three_way_match(po_no, mapping, doc=None):
    """mapping: [(invoice_line, po_item_name or None)]. Compares ordered vs received vs invoiced and prices."""
    po, pl, inv, checks = _po(po_no), po_lines(po_no), {}, []
    for line, item in mapping:
        if item is None:
            checks.append(("error", f"Invoice line '{line['description'][:45]}' is not on {po_no}"))
        else:
            e = inv.setdefault(item, {"qty": 0.0, "price": 0.0})
            e["qty"] += line["qty"]
            e["price"] = max(e["price"], line["rate"])
    if doc and po["vendor_gstin"] and po["vendor_gstin"] != doc["supplier_gstin"]:
        checks.append(("error", f"Invoice GSTIN {doc['supplier_gstin']} differs from the PO vendor GSTIN {po['vendor_gstin']}"))
    rows = []
    for r in pl.itertuples():
        i, res = inv.get(r.item), []
        if i is None:
            rows.append({"Item": r.item, "Ordered": r.ordered, "Received": r.received, "Invoiced": 0.0, "PO price": r.unit_price,
                         "Invoice price": None, "Result": "not invoiced yet"})
            continue
        if i["qty"] > r.ordered + 1e-9:
            res.append(f"billed {i['qty']:g}, ordered {r.ordered:g}")
        if i["qty"] > r.received + 1e-9:
            res.append(f"billed {i['qty']:g}, only {r.received:g} received")
        if i["price"] > r.unit_price * 1.005 + 0.005:
            res.append(f"price ₹{i['price']:,.2f} above PO ₹{r.unit_price:,.2f}")
        for m in res:
            checks.append(("error", f"{r.item[:40]}: {m}"))
        rows.append({"Item": r.item, "Ordered": r.ordered, "Received": r.received, "Invoiced": i["qty"], "PO price": r.unit_price,
                     "Invoice price": i["price"], "Result": "; ".join(res) or "OK"})
    if not any(lv == "error" for lv, _ in checks):
        checks.append(("ok", "Invoice agrees with the purchase order and the goods received"))
    return pd.DataFrame(rows), checks
