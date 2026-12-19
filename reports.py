"""Weekly management report, built from the shared database (no AI involved, so the numbers are exact)."""
import datetime as dt
import store, tasks, purchasing, ceo, delegation


def weekly_report(today=None, capacity=40.0):
    today = today or dt.date.today()
    mon = today - dt.timedelta(days=today.weekday())
    s = str(mon)
    with store._db() as c:
        done = [r[0] for r in c.execute("SELECT title FROM tasks WHERE status='done' AND date(done_ts)>=? ORDER BY done_ts", (s,))]
        new_n = c.execute("SELECT COUNT(*) FROM tasks WHERE date(created)>=?", (s,)).fetchone()[0]
        decs = [r[0] for r in c.execute("SELECT decision FROM decisions WHERE date(created)>=?", (s,))]
        pos = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM purchase_orders WHERE date(decided_ts)>=? GROUP BY status", (s,))}
        grn_n = c.execute("SELECT COUNT(*) FROM grn WHERE date(ts)>=?", (s,)).fetchone()[0]
        inv_n = c.execute("SELECT COUNT(*) FROM posted WHERE date(ts)>=?", (s,)).fetchone()[0]
        moms = c.execute("SELECT COUNT(*) FROM moms WHERE date(created)>=?", (s,)).fetchone()[0]
    eb, nxt = ceo.executive_briefing(), today + dt.timedelta(days=7)
    t = tasks.list_tasks("open")
    due_next = t[(t["due"].notna()) & (t["due"] >= str(today)) & (t["due"] <= str(nxt))] if not t.empty else t
    pay = ceo.payments_df()
    pay = pay[pay["status"].isin(["pending_approval", "approved"]) & (pay["due"] <= str(nxt))]
    comp, ren, ev = ceo.upcoming_compliance(14), ceo.upcoming_renewals(30), tasks.list_events(7)
    wl = tasks.workload(today, capacity)
    L = [f"# Weekly management report", f"Week of {mon:%d %b %Y} · generated {today:%d %b %Y}", "",
         "## This week in numbers",
         f"- Tasks completed: {len(done)}; new tasks raised: {new_n}; open now: {eb['tasks']['open']}",
         f"- Purchase orders decided: {sum(pos.values())} ({', '.join(f'{v} {k}' for k, v in pos.items()) or 'none'}); goods receipts: {grn_n}; invoices added to stock: {inv_n}",
         f"- Meetings minuted: {moms}; decisions recorded: {len(decs)}"]
    if done:
        L += ["", "## Completed"] + [f"- {x}" for x in done[:12]] + ([f"- …and {len(done) - 12} more"] if len(done) > 12 else [])
    if decs:
        L += ["", "## Decisions"] + [f"- {x}" for x in decs]
    L += ["", "## Needs attention now"] + ([f"- {a}" for a in eb["attention"]] or ["- Nothing urgent."])
    L += ["", "## Coming up in the next 7 days", f"- Tasks due: {len(due_next)}"] + [f"  - {r.due}: {r.title}" for r in due_next.head(10).itertuples()]
    L += [f"- Payments due or overdue: {len(pay)} worth ₹{pay['amount'].sum():,.0f}" if len(pay) else "- Payments due or overdue: none"]
    L += [f"- Compliance within 14 days: {len(comp)}"] + [f"  - {r.due}: {r.name}" for r in comp.itertuples()]
    L += [f"- Renewals within 30 days: {len(ren)}"] + [f"  - {r.due}: {r.name}" for r in ren.itertuples()]
    L += [f"- Appointments: {len(ev)}"] + [f"  - {r.start.replace('T', ' ')}: {r.title}" for r in ev.itertuples()]
    pf = eb["portfolio"]
    if len(pf):
        L += ["", "## Projects"] + [f"- {r.code} {r.name}: {r.status}, {getattr(r, '_9')}% done against {getattr(r, '_10')}% planned" for r in pf.itertuples()]
    if len(eb["approvals"]):
        L += ["", "## Waiting for approval"] + [f"- {r.kind} {r.ref}: {r.title}, ₹{r.amount:,.0f} (needs {r.approver})" for r in eb["approvals"].itertuples()]
    er = delegation.employee_report()
    if len(er):
        L += ["", "## Delegated work"] + [f"- {r.employee}: {r.assigned} assigned, {r.closed} closed, {r.waiting_review} waiting for review, {r.overdue_open} overdue, reopened {r.times_reopened} time(s)" for r in er.itertuples()]
    if len(wl):
        L += ["", f"## Workload (overdue and next 7 days, against {capacity:g} hours a week)"] + [
            f"- {r.owner}: {r.overdue} overdue, {r.due_this_week} due this week, {r.hours_estimated:g} hours estimated ({getattr(r, '_7')}%)"
            + (f", {r.tasks_without_hours} without an estimate" if r.tasks_without_hours else "") for r in wl.itertuples()]
        L += ["", "_Workload figures show how much is planned, not how well anyone is performing._"]
    return "\n".join(L) + "\n"
