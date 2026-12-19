"""Runs the assistant's routine work without anyone opening the app.
    python scheduler.py              keep running (morning briefing, evening summary, reminders, escalation)
    python scheduler.py --once morning|evening|weekly|sync     run one job now (use with Windows Task Scheduler)
Times: BOTICS_MORNING (default 07:30), BOTICS_EVENING (default 18:30), BOTICS_WEEKLY (Fridays, default 17:00). Output goes to data/briefings/ and the notification list."""
import os, sys, time, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store, tasks, purchasing, ceo, notify, assistant, reports, delegation

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "briefings")


def _init():
    store.init(); tasks.init(); delegation.init(); purchasing.init(); ceo.init(); notify.init(); assistant.init()
    os.makedirs(OUT, exist_ok=True)


def sync():
    ceo.compliance_sync(); ceo.payments_sync(); ceo.renewals_sync(); delegation.followups()
    return notify.escalate_overdue()


def morning():
    _init(); n = sync()
    md = ceo.briefing_markdown(ceo.executive_briefing())
    path = os.path.join(OUT, f"{dt.date.today()}_morning.md")
    open(path, "w", encoding="utf-8").write(f"# Morning briefing {dt.date.today():%d %b %Y}\n\n{md}\n")
    notify.add("Medium", "Morning briefing is ready", md.splitlines()[1] if len(md.splitlines()) > 1 else "", key=f"brief:{dt.date.today()}")
    return path, n


def evening():
    _init(); sync(); today = str(dt.date.today())
    with store._db() as c:
        done = c.execute("SELECT title FROM tasks WHERE status='done' AND date(done_ts)=?", (today,)).fetchall()
        new = c.execute("SELECT COUNT(*) FROM tasks WHERE date(created)=?", (today,)).fetchone()[0]
    eb = ceo.executive_briefing()
    lines = [f"# End-of-day summary {dt.date.today():%d %b %Y}", "", f"- Tasks completed today: {len(done)}", f"- New tasks today: {new}",
             f"- Approvals still waiting: {len(eb['approvals'])}", "", "**Carried forward**"] + [f"- {a}" for a in eb["attention"]] + (["", "**Completed today**"] + [f"- {r[0]}" for r in done] if done else [])
    path = os.path.join(OUT, f"{dt.date.today()}_evening.md")
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    notify.add("Low", "End-of-day summary is ready", f"{len(done)} completed, {len(eb['approvals'])} approvals waiting", key=f"eod:{dt.date.today()}")
    return path, len(done)


def weekly():
    _init(); sync()
    path = os.path.join(OUT, f"{dt.date.today()}_weekly.md")
    open(path, "w", encoding="utf-8").write(reports.weekly_report())
    notify.add("Medium", "Weekly management report is ready", f"Saved as {os.path.basename(path)}", key=f"weekly:{dt.date.today()}")
    return path,


def run_forever():
    _init(); ran = set(); jobs = {os.getenv("BOTICS_MORNING", "07:30"): morning, os.getenv("BOTICS_EVENING", "18:30"): evening}
    print("Scheduler running. Jobs at", ", ".join(f"{t} {f.__name__}" for t, f in jobs.items()), "| reminders re-checked hourly. Ctrl+C to stop.")
    last_sync = 0
    while True:
        now = dt.datetime.now(); key = (str(now.date()), now.strftime("%H:%M"))
        if now.strftime("%H:%M") in jobs and key not in ran:
            ran.add(key); print(now, jobs[now.strftime("%H:%M")]())
        wk = (str(now.date()), "weekly")
        if now.weekday() == 4 and now.strftime("%H:%M") == os.getenv("BOTICS_WEEKLY", "17:00") and wk not in ran:
            ran.add(wk); print(now, weekly())
        if time.time() - last_sync > 3600:
            last_sync = time.time(); sync()
        time.sleep(20)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--once"]:
        _init(); print({"morning": morning, "evening": evening, "weekly": weekly, "sync": sync}[a[1] if len(a) > 1 else "morning"]())
    else:
        run_forever()
