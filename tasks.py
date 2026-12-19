"""Task, deadline and appointment agent: tables, tools and automatic task rules.
Uses the same SQLite database as the stock ledger so other agents can raise tasks."""
import sqlite3
import datetime as dt
import pandas as pd
import store

PRIO = {"high": 0, "medium": 1, "low": 2}


def init():
    with store._db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, due TEXT,
            priority TEXT DEFAULT 'medium', status TEXT DEFAULT 'open', owner TEXT DEFAULT '', source TEXT DEFAULT 'manual',
            source_ref TEXT, notes TEXT DEFAULT '', created TEXT, done_ts TEXT, UNIQUE(source, source_ref, title));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, start TEXT, end TEXT,
            location TEXT DEFAULT '', notes TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS task_deps(task_id INTEGER, depends_on INTEGER, PRIMARY KEY(task_id, depends_on));
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, tool TEXT, args TEXT, status TEXT);""")
        for col in ("est_hours REAL", "stage TEXT DEFAULT 'new'", "assigned_by TEXT DEFAULT ''", "reviewer TEXT DEFAULT ''",
                    "progress REAL DEFAULT 0", "acceptance TEXT DEFAULT ''", "actual_hours REAL DEFAULT 0"):
            try:
                c.execute(f"ALTER TABLE tasks ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass  # column already exists


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def add_task(title, due=None, priority="medium", owner="", source="manual", source_ref=None, notes=""):
    """Create a task. Returns its id, or None if the same automatic task already exists."""
    ref = source_ref or dt.datetime.now().isoformat(timespec="microseconds")
    with store._db() as c:
        cur = c.execute("INSERT OR IGNORE INTO tasks(title,due,priority,owner,source,source_ref,notes,created) "
                        "VALUES(?,?,?,?,?,?,?,?)", (title, str(due) if due else None, priority, owner, source, ref, notes, _now()))
        return cur.lastrowid if cur.rowcount else None


COLS = ["id", "title", "due", "priority", "owner", "source", "notes", "status", "est_hours", "stage", "progress"]


def blocked_map():
    """task id -> list of unfinished tasks it is waiting for."""
    with store._db() as c:
        rows = c.execute("SELECT d.task_id AS tid, t.id AS did, t.title FROM task_deps d JOIN tasks t ON t.id=d.depends_on WHERE t.status='open'").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["tid"], []).append(f"#{r['did']} {r['title'][:40]}")
    return out


def list_tasks(status="open"):
    with store._db() as c:
        rows = c.execute("SELECT id,title,due,priority,owner,source,notes,status,est_hours,stage,progress FROM tasks WHERE status=?", (status,)).fetchall()
    df = pd.DataFrame([dict(r) for r in rows], columns=COLS)
    bm = blocked_map() if status == "open" else {}
    df["blocked_by"] = [", ".join(bm.get(i, [])) for i in df["id"]]
    if df.empty:
        return df
    df["_p"], df["_d"] = df["priority"].map(PRIO).fillna(1), df["due"].fillna("9999-12-31")
    return df.sort_values(["_d", "_p", "id"]).drop(columns=["_p", "_d"]).reset_index(drop=True)


def add_dependency(task_id, depends_on):
    """task_id cannot be finished until depends_on is done. Loops are refused."""
    task_id, depends_on = int(task_id), int(depends_on)
    if task_id == depends_on:
        raise ValueError("A task cannot depend on itself.")
    with store._db() as c:
        if len({r[0] for r in c.execute("SELECT id FROM tasks WHERE id IN (?,?)", (task_id, depends_on))}) < 2:
            raise ValueError("Both tasks must exist.")
        seen, stack = set(), [depends_on]
        while stack:
            x = stack.pop()
            if x == task_id:
                raise ValueError("That would create a loop: the other task already depends on this one.")
            if x not in seen:
                seen.add(x)
                stack += [r[0] for r in c.execute("SELECT depends_on FROM task_deps WHERE task_id=?", (x,))]
        c.execute("INSERT OR IGNORE INTO task_deps VALUES(?,?)", (task_id, depends_on))


def set_hours(task_id, hours):
    with store._db() as c:
        c.execute("UPDATE tasks SET est_hours=? WHERE id=?", (None if hours is None or pd.isna(hours) else float(hours), int(task_id)))


def next_action():
    """The most urgent open task that is not waiting for something else."""
    t = list_tasks("open")
    t = t[t["blocked_by"] == ""]
    return None if t.empty else t.iloc[0]


def workload(today=None, capacity=40.0):
    """Per-person load: overdue and next-7-day tasks against weekly capacity. Not a performance measure."""
    today, t = today or dt.date.today(), list_tasks("open")
    cols = ["owner", "open", "overdue", "due_this_week", "hours_estimated", "tasks_without_hours", "load_%"]
    if t.empty:
        return pd.DataFrame(columns=cols)
    t = t.copy()
    t["owner"] = t["owner"].replace("", "(unassigned)")
    d = t["due"].fillna("9999-12-31")
    t["over"], t["week"] = d < str(today), (d >= str(today)) & (d <= str(today + dt.timedelta(days=7)))
    rows = []
    for who, g in t.groupby("owner"):
        load = g[g["over"] | g["week"]]
        hrs = float(load["est_hours"].sum(skipna=True))
        rows.append({"owner": who, "open": len(g), "overdue": int(g["over"].sum()), "due_this_week": int(g["week"].sum()), "hours_estimated": hrs,
                     "tasks_without_hours": int(load["est_hours"].isna().sum()), "load_%": round(100 * hrs / capacity)})
    return pd.DataFrame(rows, columns=cols).sort_values("load_%", ascending=False).reset_index(drop=True)


def complete_task(task_id):
    with store._db() as c:
        st = c.execute("SELECT stage FROM tasks WHERE id=?", (int(task_id),)).fetchone()
        if st and st[0] not in ("new", None, "closed"):
            raise ValueError("This task is delegated: it is completed through Submit and Review in the Team tasks tab.")
        c.execute("UPDATE tasks SET status='done', done_ts=? WHERE id=?", (_now(), int(task_id)))


def complete_by_ref(source, ref):
    with store._db() as c:
        c.execute("UPDATE tasks SET status='done', done_ts=? WHERE source=? AND source_ref=? AND status='open'", (_now(), source, ref))


def snooze_task(task_id, days=1):
    with store._db() as c:
        r = c.execute("SELECT due FROM tasks WHERE id=?", (int(task_id),)).fetchone()
        base = dt.date.fromisoformat(r[0]) if r and r[0] else dt.date.today()
        c.execute("UPDATE tasks SET due=? WHERE id=?", (str(max(base, dt.date.today()) + dt.timedelta(days=days)), int(task_id)))


def add_event(title, start, end, location="", notes=""):
    with store._db() as c:
        c.execute("INSERT INTO events(title,start,end,location,notes) VALUES(?,?,?,?,?)",
                  (title, start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes"), location, notes))


def list_events(days=30):
    lo, hi = dt.date.today(), dt.date.today() + dt.timedelta(days=days)
    with store._db() as c:
        rows = c.execute("SELECT title,start,end,location,notes FROM events WHERE date(start)>=? AND date(start)<=? ORDER BY start",
                         (str(lo), str(hi))).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["title", "start", "end", "location", "notes"])


def briefing():
    t, today = list_tasks("open"), str(dt.date.today())
    week = str(dt.date.today() + dt.timedelta(days=7))
    due = t["due"].fillna("9999-12-31") if not t.empty else pd.Series(dtype=str)
    return {"overdue": t[due < today], "today": t[due == today], "week": t[(due > today) & (due <= week)],
            "open": len(t), "events": list_events(7),
            "blocked": t[t["blocked_by"] != ""] if not t.empty else t}


def briefing_text(b=None):
    b = b or briefing()
    lines = [f"- **{len(b['overdue'])} overdue**, **{len(b['today'])} due today**, {len(b['week'])} due in the next 7 days"]
    for label, key in (("Overdue", "overdue"), ("Today", "today")):
        for r in b[key].itertuples():
            lines.append(f"  - {label}: {r.title} ({r.priority})")
    if len(b["events"]):
        lines.append(f"- {len(b['events'])} appointment(s) in the next 7 days; next: {b['events'].iloc[0]['title']} at {b['events'].iloc[0]['start'].replace('T', ' ')}")
    return "\n".join(lines)


def _esc(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def to_ics():
    """Calendar file that Google Calendar, Outlook and phones can import."""
    stamp, out = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"), ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Botics//Demo//EN"]
    for r in list_tasks("open").itertuples():
        if r.due:
            out += ["BEGIN:VEVENT", f"UID:task-{r.id}@botics", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{r.due.replace('-', '')}",
                    f"SUMMARY:{_esc('[Task] ' + r.title)}", "END:VEVENT"]
    for r in list_events(365).itertuples():
        f = lambda s: dt.datetime.fromisoformat(s).strftime("%Y%m%dT%H%M%S")
        out += ["BEGIN:VEVENT", f"UID:event-{abs(hash(r.start + r.title))}@botics", f"DTSTAMP:{stamp}", f"DTSTART:{f(r.start)}",
                f"DTEND:{f(r.end)}", f"SUMMARY:{_esc(r.title)}", f"LOCATION:{_esc(r.location)}", "END:VEVENT"]
    return "\r\n".join(out + ["END:VCALENDAR"]) + "\r\n"


def auto_from_invoices(docs, dups, checks_by_file):
    """Rules: documents the invoice agent has read raise tasks (de-duplicated, so re-uploading is safe)."""
    today = dt.date.today()
    for d in docs:
        who, ref = d["supplier"] or "vendor", f"{d['supplier_gstin']}|{d['number']}"
        if d["type"] == "receipt":
            add_task(f"Request the tax invoice from {who} for payment of ₹{d['total']:,.0f} ({d['number']})", today + dt.timedelta(days=3),
                     "high", source="invoice", source_ref=f"rcpt:{d['number']}", notes="Receipt only; needed for GST input credit and stock.")
        elif d["type"] == "invoice" and d["file"] in dups:
            add_task(f"Confirm duplicate invoice {d['number']} from {who} (received twice)", today + dt.timedelta(days=2),
                     "medium", source="invoice", source_ref=f"dup:{ref}")
        elif d["type"] == "invoice":
            levels = [lv for lv, _ in checks_by_file[d["file"]]]
            if not store.is_posted(d) and "error" not in levels:
                add_task(f"Review invoice {d['number']} ({who}) and add it to stock", today + dt.timedelta(days=1),
                         "medium", source="invoice", source_ref=f"review:{ref}")
            if "error" in levels:
                add_task(f"Resolve check errors on invoice {d['number']} ({who})", today + dt.timedelta(days=1), "high",
                         source="invoice", source_ref=f"err:{ref}")
            if any(lv == "warn" and "HSN" in m for lv, m in checks_by_file[d["file"]]):
                add_task(f"Ask {who} or the CA to confirm HSN codes on invoice {d['number']}", today + dt.timedelta(days=7),
                         "medium", source="invoice", source_ref=f"hsn:{ref}")
