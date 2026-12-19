"""CEO assistant agent: meetings and decisions, projects, compliance, payments, approval centre, briefing, commands.
Uses the shared database; other agents' data is read through their own modules."""
import re, datetime as dt
import pandas as pd
import store, tasks, purchasing, delegation

STARTER_COMPLIANCE = [
    ("ROC / MCA filings", "Ministry of Corporate Affairs"), ("GST returns and reconciliation", "GST authorities"),
    ("Advance tax and income tax return", "Income Tax Department"), ("TDS payment and returns", "Income Tax Department"),
    ("Professional tax (Maharashtra)", "State authority"), ("EPF", "EPFO"), ("ESIC", "ESIC"),
    ("Labour law records", "Labour department"), ("Shops and Establishments", "State authority"), ("MSME / Udyam", "MSME ministry"),
    ("Import/export (IEC, customs)", "DGFT / Customs"), ("BIS certification", "BIS"), ("WPC wireless approval", "WPC"),
    ("EPR (electronics, battery, packaging)", "CPCB"), ("Legal Metrology", "State department"),
    ("Trademark renewals and objections", "Trade Marks Registry"), ("Company insurance renewals", "Insurers"),
    ("Data protection (employee, student, customer)", "Internal")]
STAGES = [(30, "Identify documents and owners for"), (15, "Request information from departments for"),
          (7, "Confirm readiness with CA/CS for"), (3, "Obtain approvals and prepare payment for"), (1, "ESCALATION: finish")]


def init():
    with store._db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS moms(mom_no TEXT PRIMARY KEY, title TEXT, mdate TEXT, objective TEXT, project TEXT DEFAULT '', created TEXT);
        CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY AUTOINCREMENT, mom_no TEXT DEFAULT '', decision TEXT, context TEXT DEFAULT '',
            owner TEXT DEFAULT '', review_date TEXT, status TEXT DEFAULT 'pending', created TEXT);
        CREATE TABLE IF NOT EXISTS projects(code TEXT PRIMARY KEY, name TEXT, owner TEXT, start TEXT, end TEXT, budget REAL DEFAULT 0,
            product_id TEXT DEFAULT '', quantity INTEGER DEFAULT 0, created TEXT);
        CREATE TABLE IF NOT EXISTS project_items(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, title TEXT, kind TEXT, start TEXT, end TEXT,
            progress REAL DEFAULT 0, owner TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS compliance(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, authority TEXT DEFAULT '', frequency TEXT DEFAULT '',
            applicability TEXT DEFAULT 'under review', due TEXT, owner TEXT DEFAULT '', agency TEXT DEFAULT '', verified_by TEXT DEFAULT '',
            status TEXT DEFAULT 'open', ack_no TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS renewals(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, category TEXT DEFAULT '', amount REAL DEFAULT 0,
            due TEXT, owner TEXT DEFAULT '', status TEXT DEFAULT 'active');
        CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT, payee TEXT, category TEXT, amount REAL, due TEXT, project TEXT DEFAULT '',
            status TEXT DEFAULT 'pending_approval', approved_by TEXT DEFAULT '', paid_ref TEXT DEFAULT '', note TEXT DEFAULT '', created TEXT);""")


def _today():
    return dt.date.today()


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _df(sql, cols, args=()):
    with store._db() as c:
        return pd.DataFrame([dict(r) for r in c.execute(sql, args).fetchall()], columns=cols)


def parse_date(s, today=None):
    s, today = str(s).strip(), today or _today()
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            pass
    for f in ("%d %b", "%d %B"):
        try:
            d = dt.datetime.strptime(s, f).date().replace(year=today.year)
            return d if d >= today - dt.timedelta(days=60) else d.replace(year=today.year + 1)
        except ValueError:
            pass
    return None


# ---------- meetings and decisions ----------
def parse_minutes(text):
    out, section = {"title": "", "date": None, "objective": "", "project": "", "next_review": None, "decisions": [], "actions": []}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"(?i)^(title|date|objective|project|next review)\s*:\s*(.*)$", line)
        if m:
            k, v = m.group(1).lower().replace(" ", "_"), m.group(2).strip()
            out[k] = parse_date(v) if k in ("date", "next_review") else v
            section = None
            continue
        h = re.match(r"(?i)^(decisions?|action items?|actions?)\s*:?\s*$", line)
        if h:
            section = "decisions" if h.group(1).lower().startswith("decision") else "actions"
            continue
        item = re.sub(r"^(?:[-*•]|\d+[.)])\s*", "", line)
        if section == "decisions":
            out["decisions"].append(item)
        elif section == "actions":
            p = [x.strip() for x in item.split("|")]
            out["actions"].append({"task": p[0], "owner": p[1] if len(p) > 1 else "", "due": parse_date(p[2]) if len(p) > 2 else None})
    return out


def save_mom(parsed):
    today = _today()
    with store._db() as c:
        mom_no = f"MOM-{today.year}-{c.execute('SELECT COUNT(*) FROM moms').fetchone()[0] + 1:04d}"
        c.execute("INSERT INTO moms VALUES(?,?,?,?,?,?)", (mom_no, parsed["title"] or "Meeting", str(parsed["date"] or today),
                                                           parsed["objective"], parsed["project"], _now()))
        c.executemany("INSERT INTO decisions(mom_no,decision,created) VALUES(?,?,?)", [(mom_no, d, _now()) for d in parsed["decisions"]])
    if parsed.get("next_review"):
        tasks.add_task(f"Next review meeting: {parsed['title'] or mom_no}", parsed["next_review"], "medium", source="meeting", source_ref=f"{mom_no}:next")
    return mom_no


def create_action_tasks(mom_no, actions):
    n = 0
    for i, a in enumerate(actions):
        if tasks.add_task(a["task"], a.get("due"), "medium", a.get("owner") or "", source="meeting", source_ref=f"{mom_no}:{i}", notes=f"From {mom_no}"):
            n += 1
    return n


def add_decision(decision, context="", owner="", review_date=None):
    with store._db() as c:
        did = c.execute("INSERT INTO decisions(decision,context,owner,review_date,created) VALUES(?,?,?,?,?)",
                        (decision, context, owner, str(review_date) if review_date else None, _now())).lastrowid
    if review_date:
        tasks.add_task(f"Review outcome of decision: {decision[:70]}", review_date, "medium", owner, source="decision", source_ref=str(did))
    return did


def decisions():
    return _df("SELECT id, mom_no, decision, context, owner, review_date, status FROM decisions ORDER BY id DESC",
               ["id", "mom_no", "decision", "context", "owner", "review_date", "status"])


def moms():
    return _df("SELECT mom_no, title, mdate, objective, project FROM moms ORDER BY mom_no DESC", ["mom_no", "title", "mdate", "objective", "project"])


# ---------- projects ----------
def create_project(name, owner, start, end, budget=0, product_id="", quantity=0):
    with store._db() as c:
        code = f"PRJ-{start.year}-{c.execute('SELECT COUNT(*) FROM projects').fetchone()[0] + 1:03d}"
        c.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,?,?)", (code, name, owner, str(start), str(end), float(budget), product_id, int(quantity), _now()))
    return code


def add_item(code, title, kind, start, end, owner="", progress=0):
    with store._db() as c:
        iid = c.execute("INSERT INTO project_items(code,title,kind,start,end,progress,owner) VALUES(?,?,?,?,?,?,?)",
                        (code, title, kind, str(start), str(end), float(progress), owner)).lastrowid
    if kind == "task":
        tasks.add_task(f"[{code}] {title}", end, "medium", owner, source="project", source_ref=f"{code}:{iid}")
    return iid


def project_items(code):
    return _df("SELECT id, title, kind, start, end, progress, owner FROM project_items WHERE code=? ORDER BY start, id",
               ["id", "title", "kind", "start", "end", "progress", "owner"], (code,))


def update_items(df):
    with store._db() as c:
        code_of = {r[0]: r[1] for r in c.execute("SELECT id, code FROM project_items")}
        for r in df.itertuples():
            c.execute("UPDATE project_items SET progress=?, end=?, owner=? WHERE id=?", (float(r.progress), str(r.end), r.owner or "", int(r.id)))
    for r in df.itertuples():
        if float(r.progress) >= 100:
            tasks.complete_by_ref("project", f"{code_of[int(r.id)]}:{int(r.id)}")


def _frac(start, end, today):
    s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    return 0.0 if today < s else 1.0 if today >= e else (today - s).days / max((e - s).days, 1)


def project_status(code, today=None):
    today, it = today or _today(), project_items(code)
    if it.empty:
        return {"progress": 0.0, "planned": 0.0, "status": "No plan yet", "overdue": 0}
    w = [max((dt.date.fromisoformat(r.end) - dt.date.fromisoformat(r.start)).days, 1) for r in it.itertuples()]
    prog = sum(x * r.progress for x, r in zip(w, it.itertuples())) / sum(w)
    plan = sum(x * _frac(r.start, r.end, today) * 100 for x, r in zip(w, it.itertuples())) / sum(w)
    overdue = sum(1 for r in it.itertuples() if dt.date.fromisoformat(r.end) < today and r.progress < 100)
    status = "Completed" if prog >= 99.9 else "Delayed" if overdue else "At risk" if prog < plan - 15 else "On track"
    return {"progress": round(prog), "planned": round(plan), "status": status, "overdue": overdue}


def portfolio():
    p = _df("SELECT code, name, owner, start, end, budget, product_id, quantity FROM projects ORDER BY code",
            ["code", "name", "owner", "start", "end", "budget", "product_id", "quantity"])
    st_ = [project_status(c) for c in p["code"]]
    p["progress_%"], p["planned_%"], p["status"] = [s["progress"] for s in st_], [s["planned"] for s in st_], [s["status"] for s in st_]
    return p


# ---------- compliance ----------
def load_starter():
    with store._db() as c:
        c.executemany("INSERT OR IGNORE INTO compliance(name, authority) VALUES(?,?)", STARTER_COMPLIANCE)


def add_compliance(name, authority="", frequency="", due=None, owner="", agency="", verified_by="", applicability="applicable"):
    with store._db() as c:
        c.execute("INSERT OR REPLACE INTO compliance(name,authority,frequency,applicability,due,owner,agency,verified_by) VALUES(?,?,?,?,?,?,?,?)",
                  (name, authority, frequency, applicability, str(due) if due else None, owner, agency, verified_by))


def compliance_df():
    return _df("SELECT id, name, authority, frequency, applicability, due, owner, agency, verified_by, status, ack_no FROM compliance ORDER BY due IS NULL, due, name",
               ["id", "name", "authority", "frequency", "applicability", "due", "owner", "agency", "verified_by", "status", "ack_no"])


def compliance_sync(today=None):
    """Reminder policy: 30/15/7/3/1 days before a VERIFIED due date; an unverified date only raises a 'confirm the date' task."""
    today = today or _today()
    for r in compliance_df().itertuples():
        if r.status != "open" or r.applicability != "applicable" or not r.due:
            continue
        due = dt.date.fromisoformat(r.due)
        if not r.verified_by:
            tasks.add_task(f"Confirm the due date for {r.name} with {r.agency or 'the CA'} (date not verified)", today + dt.timedelta(days=3), "high",
                           r.owner, source="compliance", source_ref=f"verify:{r.id}")
            continue
        for n, text in STAGES:
            d = due - dt.timedelta(days=n)
            if d >= today:
                tasks.add_task(f"{text} {r.name} (due {due:%d %b %Y})", d, "high" if n <= 3 else "medium", r.owner, source="compliance", source_ref=f"comp:{r.id}:{n}")
        if due < today:
            tasks.add_task(f"CRITICAL: {r.name} was due {due:%d %b %Y}; take corrective action", today, "high", r.owner, source="compliance", source_ref=f"overdue:{r.id}")


def complete_compliance(cid, ack_no):
    if not ack_no.strip():
        raise ValueError("Enter the filing acknowledgement number or other proof. Payment alone does not complete a compliance item.")
    with store._db() as c:
        c.execute("UPDATE compliance SET status='done', ack_no=? WHERE id=?", (ack_no.strip(), int(cid)))
    for ref in [f"verify:{cid}", f"overdue:{cid}"] + [f"comp:{cid}:{n}" for n, _ in STAGES]:
        tasks.complete_by_ref("compliance", ref)


def set_next_due(cid, due, verified_by):
    with store._db() as c:
        c.execute("UPDATE compliance SET due=?, verified_by=?, status='open', ack_no='' WHERE id=?", (str(due), verified_by, int(cid)))


def upcoming_compliance(days=30):
    d = compliance_df()
    d = d[(d.status == "open") & (d.applicability == "applicable") & d.due.notna()].copy()
    d["days_left"] = [(dt.date.fromisoformat(x) - _today()).days for x in d.due]
    return d[d.days_left <= days].sort_values("days_left")


# ---------- payments ----------
def add_payment(payee, category, amount, due, project="", note="", force=False):
    amount = float(amount)
    if not payee.strip() or amount <= 0:
        raise ValueError("A payment needs a payee and an amount above zero.")
    with store._db() as c:
        dup = c.execute("SELECT id FROM payments WHERE lower(payee)=? AND amount=? AND abs(julianday(due)-julianday(?))<=3 AND status!='rejected'",
                        (payee.strip().lower(), amount, str(due))).fetchone()
        if dup and not force:
            raise ValueError(f"Possible duplicate: payment #{dup[0]} to {payee} for the same amount is already scheduled around that date.")
        return c.execute("INSERT INTO payments(payee,category,amount,due,project,note,created) VALUES(?,?,?,?,?,?,?)",
                         (payee.strip(), category, amount, str(due), project, note, _now())).lastrowid


def payments_df():
    return _df("SELECT id, payee, category, amount, due, status, approved_by, paid_ref, project FROM payments ORDER BY due, id",
               ["id", "payee", "category", "amount", "due", "status", "approved_by", "paid_ref", "project"])


def decide_payment(pid, approve, by):
    if not by.strip():
        raise ValueError("Enter the approver's name.")
    with store._db() as c:
        r = c.execute("SELECT status FROM payments WHERE id=?", (int(pid),)).fetchone()
        if not r or r[0] != "pending_approval":
            raise ValueError("Only a payment pending approval can be approved or rejected.")
        c.execute("UPDATE payments SET status=?, approved_by=? WHERE id=?", ("approved" if approve else "rejected", by.strip(), int(pid)))
    tasks.complete_by_ref("payments", f"approve:{pid}")


def mark_paid(pid, ref):
    if not ref.strip():
        raise ValueError("Enter the bank or UPI reference before marking a payment as paid.")
    with store._db() as c:
        r = c.execute("SELECT status FROM payments WHERE id=?", (int(pid),)).fetchone()
        if not r or r[0] != "approved":
            raise ValueError("Only an approved payment can be marked as paid.")
        c.execute("UPDATE payments SET status='paid', paid_ref=? WHERE id=?", (ref.strip(), int(pid)))
    tasks.complete_by_ref("payments", f"due:{pid}")


def payments_summary(today=None):
    today, p = today or _today(), payments_df()
    p = p[p.status.isin(["pending_approval", "approved"])]
    d = pd.to_datetime(p.due).dt.date if len(p) else pd.Series(dtype=object)
    f = lambda lo, hi: float(p.loc[(d >= today + dt.timedelta(days=lo)) & (d <= today + dt.timedelta(days=hi)), "amount"].sum()) if len(p) else 0.0
    return {"due7": f(0, 7), "due30": f(0, 30), "overdue": float(p.loc[d < today, "amount"].sum()) if len(p) else 0.0,
            "overdue_n": int((d < today).sum()) if len(p) else 0}


def payments_sync(today=None):
    today = today or _today()
    for r in payments_df().itertuples():
        due = dt.date.fromisoformat(r.due)
        if r.status == "pending_approval" and due <= today + dt.timedelta(days=3):
            tasks.add_task(f"Approve payment of ₹{r.amount:,.0f} to {r.payee} (due {due:%d %b})", max(today, due - dt.timedelta(days=2)),
                           "high", source="payments", source_ref=f"approve:{r.id}")
        if r.status in ("pending_approval", "approved") and due < today:
            tasks.add_task(f"OVERDUE: pay ₹{r.amount:,.0f} to {r.payee} (was due {due:%d %b})", today, "high", source="payments", source_ref=f"due:{r.id}")


# ---------- renewals and subscriptions ----------
def add_renewal(name, category, amount, due, owner=""):
    if not name.strip():
        raise ValueError("Enter what is being renewed.")
    with store._db() as c:
        return c.execute("INSERT INTO renewals(name,category,amount,due,owner) VALUES(?,?,?,?,?)", (name.strip(), category, float(amount or 0), str(due), owner)).lastrowid


def renewals_df():
    return _df("SELECT id, name, category, amount, due, owner, status FROM renewals WHERE status='active' ORDER BY due",
               ["id", "name", "category", "amount", "due", "owner", "status"])


def upcoming_renewals(days=30):
    d = renewals_df()
    d["days_left"] = [(dt.date.fromisoformat(x) - _today()).days for x in d["due"]]
    return d[d["days_left"] <= days].reset_index(drop=True)


def renewals_sync(today=None):
    """Reminders 30 and 7 days before each renewal date; a critical task once it is overdue."""
    today = today or _today()
    for r in renewals_df().itertuples():
        due, amt = dt.date.fromisoformat(r.due), f" (₹{r.amount:,.0f})" if r.amount else ""
        for n in (30, 7):
            if due - dt.timedelta(days=n) >= today:
                tasks.add_task(f"Renew {r.name}{amt}: due {due:%d %b %Y}", due - dt.timedelta(days=n), "medium" if n == 30 else "high", r.owner,
                               source="renewal", source_ref=f"ren:{r.id}:{n}:{r.due}")
        if today <= due < today + dt.timedelta(days=7):  # both normal reminder dates already passed
            tasks.add_task(f"Renew {r.name}{amt}: due in {(due - today).days} day(s), on {due:%d %b %Y}", today, "high", r.owner,
                           source="renewal", source_ref=f"ren-soon:{r.id}:{r.due}")
        if due < today:
            tasks.add_task(f"OVERDUE renewal: {r.name} was due {due:%d %b %Y}", today, "high", r.owner, source="renewal", source_ref=f"ren-over:{r.id}:{r.due}")


def renew(rid, new_due):
    with store._db() as c:
        r = c.execute("SELECT due FROM renewals WHERE id=?", (int(rid),)).fetchone()
        if not r:
            raise ValueError("Renewal not found.")
        c.execute("UPDATE renewals SET due=? WHERE id=?", (str(new_due), int(rid)))
    for ref in [f"ren:{rid}:30:{r[0]}", f"ren:{rid}:7:{r[0]}", f"ren-soon:{rid}:{r[0]}", f"ren-over:{rid}:{r[0]}"]:
        tasks.complete_by_ref("renewal", ref)


# ---------- approval centre ----------
def pending_approvals():
    rows = [{"kind": "Purchase order", "ref": r.po_no, "title": r.vendor, "amount": r.total, "dept": "Purchase", "approver": r.approver_role}
            for r in purchasing.po_table().query("status == 'pending_approval'").itertuples()]
    rows += [{"kind": "Payment", "ref": str(r.id), "title": f"{r.payee} ({r.category})", "amount": r.amount, "dept": "Finance",
              "approver": purchasing.required_approver(r.amount)} for r in payments_df().query("status == 'pending_approval'").itertuples()]
    rows += [{"kind": "Task review", "ref": str(r.id), "title": f"{r.title} (by {r.owner}) · deliverable: {r.deliverable[:60]}", "amount": 0.0,
              "dept": "Team", "approver": r.reviewer} for r in delegation.pending_reviews().itertuples()]
    return pd.DataFrame(rows, columns=["kind", "ref", "title", "amount", "dept", "approver"])


def decide(kind, ref, approve, by):
    if kind == "Purchase order":
        purchasing.decide_po(ref, approve, by)
    elif kind == "Task review":
        delegation.review(int(ref), by, approve, "" if approve else "Returned from the approval centre; see the task comments.")
    else:
        decide_payment(ref, approve, by)


# ---------- briefing and commands ----------
def executive_briefing():
    today, t = _today(), tasks.briefing()
    ap, ps, cu, pf, po = pending_approvals(), payments_summary(), upcoming_compliance(30), portfolio(), purchasing.po_table()
    late_po = po[po.status.isin(["approved", "partially_received"]) & (po.expected < str(today))]
    att = []
    if len(cu[cu.days_left < 0]):
        att.append(f"{len(cu[cu.days_left < 0])} compliance item(s) overdue: " + ", ".join(cu[cu.days_left < 0].name))
    if len(cu[(cu.days_left >= 0) & (cu.days_left <= 7)]):
        att.append(f"{len(cu[(cu.days_left >= 0) & (cu.days_left <= 7)])} compliance deadline(s) within 7 days")
    if ps["overdue_n"]:
        att.append(f"{ps['overdue_n']} overdue payment(s) worth ₹{ps['overdue']:,.0f}")
    if len(ap):
        att.append(f"{len(ap)} approval(s) waiting for you (₹{ap.amount.sum():,.0f} in total)")
    if len(late_po):
        att.append(f"{len(late_po)} purchase order(s) past the expected delivery date")
    bad = pf[pf.status.isin(["Delayed", "At risk"])]
    if len(bad):
        att.append("Projects needing attention: " + ", ".join(f"{r.name} ({r.status})" for r in bad.itertuples()))
    ren = upcoming_renewals(30)
    if len(ren):
        att.append(f"{len(ren)} renewal(s) due within 30 days: " + ", ".join(ren["name"].head(3)))
    unack = delegation.stage_counts()["assigned"]
    if unack:
        att.append(f"{unack} assigned task(s) not yet acknowledged by the employee")
    if len(t["blocked"]):
        att.append(f"{len(t['blocked'])} task(s) are blocked by unfinished work")
    if len(t["overdue"]):
        att.append(f"{len(t['overdue'])} overdue task(s)")
    return {"tasks": t, "approvals": ap, "payments": ps, "compliance": cu, "portfolio": pf, "attention": att}


def briefing_markdown(eb):
    t, ps = eb["tasks"], eb["payments"]
    L = ["**Needs your attention**"] + ([f"- {a}" for a in eb["attention"]] or ["- Nothing urgent right now."])
    L += ["", "**Recommended priorities**"] + [f"{i}. {a}" for i, a in enumerate(eb["attention"][:3], 1)]
    nx = tasks.next_action()
    if nx is not None:
        L += ["", f"**Do this next:** {nx['title']}" + (f" (due {nx['due']})" if nx["due"] else "")]
    if len(t["today"]):
        L += ["", "**Due today**"] + [f"- {r.title}" for r in t["today"].itertuples()]
    if len(t["events"]):
        L += ["", "**Appointments (next 7 days)**"] + [f"- {r.start.replace('T', ' ')}: {r.title}" for r in t["events"].itertuples()]
    L += ["", f"**Payments:** ₹{ps['due7']:,.0f} due in 7 days, ₹{ps['due30']:,.0f} in 30 days"]
    return "\n".join(L)


def command(text):
    """Keyword-based quick commands. (A full conversational assistant comes later.)"""
    s, today = text.strip(), _today()
    m = re.match(r"(?i)^(?:remind me to|add (?:a )?task(?: to)?|todo:?)\s+(.+)$", s)
    if m:
        title, due = m.group(1).strip(), None
        for word, days in (("tomorrow", 1), ("today", 0), ("next week", 7)):
            if title.lower().endswith(" " + word):
                title, due = title[: -len(word)].strip(), today + dt.timedelta(days=days)
                break
        else:
            d = re.search(r"\s+(?:on|by)\s+(.+)$", title)
            if d and parse_date(d.group(1)):
                due, title = parse_date(d.group(1)), title[: d.start()].strip()
        tasks.add_task(title, due, "medium", source="command")
        return f"Added task: **{title}**" + (f" (due {due:%d %b %Y})" if due else "")
    k = s.lower()
    if re.search(r"approval", k):
        a = pending_approvals()
        return "\n".join([f"**{len(a)} pending approval(s)**"] + [f"- {r.kind} {r.ref}: {r.title}, ₹{r.amount:,.0f} (needs {r.approver})" for r in a.itertuples()])
    if re.search(r"payment|due this week|owe", k):
        ps, p = payments_summary(), payments_df().query("status in ['pending_approval','approved']")
        return "\n".join([f"**₹{ps['due7']:,.0f} due in 7 days, ₹{ps['due30']:,.0f} in 30 days, ₹{ps['overdue']:,.0f} overdue**"] +
                         [f"- {r.due}: {r.payee} ₹{r.amount:,.0f} ({r.status.replace('_', ' ')})" for r in p.itertuples()][:10])
    if re.search(r"complian|deadline|gst|filing", k):
        c = upcoming_compliance(60)
        return "\n".join([f"**{len(c)} compliance item(s) due within 60 days**"] + [f"- {r.due}: {r.name} ({r.days_left} days)" for r in c.itertuples()])
    if re.search(r"project", k):
        p = portfolio()
        return "\n".join([f"**{len(p)} project(s)**"] + [f"- {r.code} {r.name}: {r.status}, {r._9}% done (plan {r._10}%)" for r in p.itertuples()])
    if re.search(r"meeting|calendar|schedule|appointment", k):
        e = tasks.list_events(7)
        return "\n".join([f"**{len(e)} appointment(s) in the next 7 days**"] + [f"- {r.start.replace('T', ' ')}: {r.title}" for r in e.itertuples()])
    if re.search(r"decid|decision", k):
        d = decisions().head(8)
        return "\n".join(["**Recent decisions**"] + [f"- {r.decision} ({r.mom_no or 'manual'})" for r in d.itertuples()])
    if re.search(r"task|to-?do|pending", k):
        t = tasks.list_tasks().head(10)
        return "\n".join([f"**{len(tasks.list_tasks())} open task(s); first 10:**"] + [f"- {r.due or 'no date'}: {r.title}" for r in t.itertuples()])
    if re.search(r"stock|inventory", k):
        st_ = store.stock()
        return f"**{len(st_)} stock item(s), {int((st_.stock > 0).sum())} in stock.** Largest: " + ", ".join(f"{r.name[:30]} ({r.stock:g})" for r in st_.sort_values("stock", ascending=False).head(3).itertuples())
    if re.search(r"brief|status|today|morning", k):
        return briefing_markdown(executive_briefing())
    return ("I understand these for now: *briefing*, *pending approvals*, *payments due*, *compliance deadlines*, *projects*, *meetings*, "
            "*decisions*, *tasks*, *stock*, and *remind me to … tomorrow*.")
