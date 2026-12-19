"""Employee task delegation: assign -> acknowledge -> progress -> submit with deliverable -> reviewer approves or reopens.
A delegated task is closed only by its reviewer. Every step is recorded in the task history.
(There are no individual logins yet, so 'who is acting' is a typed name that must match the assignee or reviewer.)"""
import datetime as dt
import pandas as pd
import store, tasks, notify

OPEN = ("assigned", "acknowledged", "in_progress", "submitted", "reopened", "on_hold")
WORKING = ("acknowledged", "in_progress", "reopened")
LABEL = {"assigned": "Assigned", "acknowledged": "Acknowledged", "in_progress": "In progress", "submitted": "Waiting for review",
         "reopened": "Reopened", "on_hold": "On hold", "closed": "Closed", "cancelled": "Cancelled", "new": "Not delegated"}


def init():
    with store._db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS task_events(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, ts TEXT,
                     actor TEXT, action TEXT, note TEXT DEFAULT '')""")


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _same(a, b):
    return str(a).strip().lower() == str(b).strip().lower()


def _get(c, tid):
    r = c.execute("SELECT id,title,owner,reviewer,assigned_by,stage,status,due,progress,est_hours FROM tasks WHERE id=?", (int(tid),)).fetchone()
    if not r:
        raise ValueError("Task not found.")
    return dict(r)


def _log(c, tid, actor, action, note=""):
    c.execute("INSERT INTO task_events(task_id,ts,actor,action,note) VALUES(?,?,?,?,?)", (int(tid), _now(), actor.strip(), action, note))


def check_workload(assignee, add_hours, capacity=40.0):
    """Availability check before assigning: returns a warning text, or '' if fine."""
    wl = tasks.workload(capacity=capacity)
    row = wl[wl["owner"].str.lower() == assignee.strip().lower()]
    cur, over = (float(row["hours_estimated"].iloc[0]), int(row["overdue"].iloc[0])) if len(row) else (0.0, 0)
    msgs = []
    if not add_hours:
        msgs.append("No hours estimate was given, so the workload could not be checked.")
    elif (cur + add_hours) / capacity * 100 > 100:
        msgs.append(f"{assignee} would be at {(cur + add_hours) / capacity * 100:.0f}% of a {capacity:g}-hour week with this task.")
    if over >= 3:
        msgs.append(f"{assignee} already has {over} overdue tasks.")
    return " ".join(msgs)


def assign_task(task_id, assignee, assigned_by, reviewer="", due=None, est_hours=None, acceptance=""):
    if not assignee.strip() or not assigned_by.strip():
        raise ValueError("Enter who the task is assigned to and who is assigning it.")
    try:
        est_hours = float(est_hours) if est_hours else None
    except (TypeError, ValueError):
        raise ValueError("Estimated hours must be a number.")
    reviewer = reviewer.strip() or assigned_by.strip()
    if _same(reviewer, assignee):
        raise ValueError("The reviewer must be a different person from the assignee.")
    with store._db() as c:
        t = _get(c, task_id)
        if t["status"] != "open" or t["stage"] not in ("new",):
            raise ValueError("Only an open task that has not been delegated yet can be assigned. Use reassign for a delegated task.")
        c.execute("UPDATE tasks SET owner=?, assigned_by=?, reviewer=?, stage='assigned', progress=0, due=COALESCE(?,due), est_hours=COALESCE(?,est_hours), acceptance=? WHERE id=?",
                  (assignee.strip(), assigned_by.strip(), reviewer, str(due) if due else None, est_hours or None, acceptance, int(task_id)))
        _log(c, task_id, assigned_by, "assigned", f"to {assignee.strip()}; reviewer {reviewer}")
    return check_workload(assignee, est_hours or 0)


def create_and_assign(title, assignee, assigned_by, due=None, reviewer="", est_hours=None, acceptance="", priority="medium"):
    if not title.strip():
        raise ValueError("Enter the task.")
    tid = tasks.add_task(title.strip(), due, priority, assignee.strip(), source="delegated")
    return tid, assign_task(tid, assignee, assigned_by, reviewer, due, est_hours, acceptance)


def acknowledge(task_id, by):
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] != "assigned":
            raise ValueError("Only a newly assigned task can be acknowledged.")
        if not _same(by, t["owner"]):
            raise ValueError(f"Only {t['owner']} can acknowledge this task.")
        c.execute("UPDATE tasks SET stage='acknowledged' WHERE id=?", (int(task_id),))
        _log(c, task_id, by, "acknowledged")


def update_progress(task_id, by, progress, note="", hours=0.0):
    if not 0 <= float(progress) <= 100:
        raise ValueError("Progress must be between 0 and 100.")
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] not in WORKING:
            raise ValueError("Progress can be updated after the task is acknowledged and before it is submitted.")
        if not _same(by, t["owner"]):
            raise ValueError(f"Only {t['owner']} can update progress.")
        c.execute("UPDATE tasks SET stage='in_progress', progress=?, actual_hours=COALESCE(actual_hours,0)+? WHERE id=?", (float(progress), float(hours or 0), int(task_id)))
        _log(c, task_id, by, "progress", f"{float(progress):g}%" + (f" · {hours:g} h" if hours else "") + (f" · {note}" if note else ""))


def submit(task_id, by, deliverable):
    if not deliverable.strip():
        raise ValueError("Describe or link the deliverable so the reviewer can verify the work.")
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] not in WORKING:
            raise ValueError("Acknowledge the task first. A task can be submitted once it is being worked on.")
        if not _same(by, t["owner"]):
            raise ValueError(f"Only {t['owner']} can submit this task.")
        c.execute("UPDATE tasks SET stage='submitted', progress=100 WHERE id=?", (int(task_id),))
        _log(c, task_id, by, "submitted", deliverable.strip())
    notify.add("High", f"Review needed: {t['title'][:70]} (submitted by {t['owner']})", key=f"submit:{task_id}:{_now()}")


def review(task_id, by, approve, note=""):
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] != "submitted":
            raise ValueError("Only a submitted task can be reviewed.")
        if not _same(by, t["reviewer"]):
            raise ValueError(f"Only the reviewer ({t['reviewer']}) can approve or reopen this task.")
        if approve:
            c.execute("UPDATE tasks SET stage='closed', status='done', done_ts=? WHERE id=?", (_now(), int(task_id)))
            _log(c, task_id, by, "approved", note)
        else:
            if not note.strip():
                raise ValueError("Say what needs to be corrected before reopening a task.")
            c.execute("UPDATE tasks SET stage='reopened', progress=90 WHERE id=?", (int(task_id),))
            _log(c, task_id, by, "reopened", note.strip())
    if not approve:
        notify.add("High", f"Task reopened: {t['title'][:70]} ({note.strip()[:60]})", key=f"reopen:{task_id}:{_now()}")


def hold(task_id, by, reason):
    if not reason.strip():
        raise ValueError("Give a reason for putting the task on hold.")
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] not in ("assigned", "acknowledged", "in_progress", "reopened"):
            raise ValueError("This task cannot be put on hold in its current stage.")
        c.execute("UPDATE tasks SET stage='on_hold' WHERE id=?", (int(task_id),))
        _log(c, task_id, by, "hold", f"{t['stage']}|{reason.strip()}")


def resume(task_id, by):
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] != "on_hold":
            raise ValueError("This task is not on hold.")
        prev = c.execute("SELECT note FROM task_events WHERE task_id=? AND action='hold' ORDER BY id DESC LIMIT 1", (int(task_id),)).fetchone()
        stage = prev[0].split("|")[0] if prev else "acknowledged"
        c.execute("UPDATE tasks SET stage=? WHERE id=?", (stage, int(task_id)))
        _log(c, task_id, by, "resume", f"back to {stage}")


def cancel(task_id, by, reason):
    if not reason.strip():
        raise ValueError("Give a reason for cancelling the task.")
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] not in OPEN:
            raise ValueError("Only an open delegated task can be cancelled.")
        c.execute("UPDATE tasks SET stage='cancelled', status='cancelled' WHERE id=?", (int(task_id),))
        _log(c, task_id, by, "cancelled", reason.strip())


def reassign(task_id, new_assignee, by, reason):
    """Delegation when someone is absent: the new person must acknowledge again."""
    if not new_assignee.strip() or not reason.strip():
        raise ValueError("Enter the new assignee and the reason.")
    with store._db() as c:
        t = _get(c, task_id)
        if t["stage"] in ("submitted", "closed", "cancelled", "new"):
            raise ValueError("This task cannot be reassigned in its current stage.")
        if _same(new_assignee, t["reviewer"]):
            raise ValueError("The new assignee cannot also be the reviewer.")
        c.execute("UPDATE tasks SET owner=?, stage='assigned' WHERE id=?", (new_assignee.strip(), int(task_id)))
        _log(c, task_id, by, "reassigned", f"{t['owner']} -> {new_assignee.strip()}: {reason.strip()}")


def comment(task_id, by, text):
    if not text.strip():
        raise ValueError("Write a comment first.")
    with store._db() as c:
        _get(c, task_id)
        _log(c, task_id, by or "unknown", "comment", text.strip())


def history(task_id):
    with store._db() as c:
        rows = c.execute("SELECT ts, actor, action, note FROM task_events WHERE task_id=? ORDER BY id", (int(task_id),)).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["ts", "actor", "action", "note"])


def delegated(open_only=True):
    cond = "stage NOT IN ('new','closed','cancelled')" if open_only else "stage != 'new'"
    with store._db() as c:
        rows = c.execute(f"""SELECT id, title, owner, reviewer, assigned_by, stage, due, progress, est_hours, actual_hours, acceptance
                             FROM tasks WHERE {cond} ORDER BY due IS NULL, due, id""").fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["id", "title", "owner", "reviewer", "assigned_by", "stage", "due", "progress", "est_hours", "actual_hours", "acceptance"])


def stage_counts():
    d = delegated()
    return {k: int((d["stage"] == k).sum()) for k in OPEN}


def pending_reviews():
    d = delegated()
    d = d[d["stage"] == "submitted"]
    out = []
    for r in d.itertuples():
        with store._db() as c:
            n = c.execute("SELECT note FROM task_events WHERE task_id=? AND action='submitted' ORDER BY id DESC LIMIT 1", (int(r.id),)).fetchone()
        out.append({"id": int(r.id), "title": r.title, "owner": r.owner, "reviewer": r.reviewer, "deliverable": n[0] if n else ""})
    return pd.DataFrame(out, columns=["id", "title", "owner", "reviewer", "deliverable"])


def employee_report(today=None):
    """Per-person delegated-work summary. Shows work flow, not a performance rating."""
    today = str(today or dt.date.today())
    d = delegated(open_only=False)
    cols = ["employee", "assigned", "closed", "waiting_review", "overdue_open", "on_time_%", "times_reopened", "hours_estimated", "hours_logged"]
    if d.empty:
        return pd.DataFrame(columns=cols)
    with store._db() as c:
        done = {r["id"]: r["done_ts"] for r in c.execute("SELECT id, done_ts FROM tasks WHERE stage='closed'")}
        reo = {r[0]: r[1] for r in c.execute("SELECT task_id, COUNT(*) FROM task_events WHERE action='reopened' GROUP BY task_id")}
    rows = []
    for who, g in d.groupby("owner"):
        closed = g[g["stage"] == "closed"]
        with_due = closed[closed["due"].notna()]
        on_time = sum(1 for r in with_due.itertuples() if str(done.get(r.id) or "")[:10] <= r.due)
        openp = g[~g["stage"].isin(["closed", "cancelled"])]
        rows.append({"employee": who, "assigned": len(g[g["stage"] != "cancelled"]), "closed": len(closed), "waiting_review": int((g["stage"] == "submitted").sum()),
                     "overdue_open": int((openp["due"].fillna("9999") < today).sum()), "on_time_%": round(100 * on_time / len(with_due)) if len(with_due) else None,
                     "times_reopened": int(sum(reo.get(i, 0) for i in g["id"])), "hours_estimated": float(g["est_hours"].sum(skipna=True)),
                     "hours_logged": float(g["actual_hours"].sum(skipna=True))})
    return pd.DataFrame(rows, columns=cols).sort_values("assigned", ascending=False).reset_index(drop=True)


def followups(now=None):
    """Automatic chasing: unacknowledged after 1 day, unreviewed after 2 days, no progress news for 3 days."""
    now, n = now or dt.datetime.now(), 0
    d, day = delegated(), str((now or dt.datetime.now()).date())
    for r in d.itertuples():
        with store._db() as c:
            last = c.execute("SELECT ts FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT 1", (int(r.id),)).fetchone()
        if not last:
            continue
        age = (now - dt.datetime.fromisoformat(last[0])).total_seconds() / 86400
        if r.stage == "assigned" and age >= 1:
            n += notify.add("Medium", f"Reminder to {r.owner}: please acknowledge '{r.title[:60]}'", key=f"fu-ack:{r.id}:{day}")
        elif r.stage == "submitted" and age >= 2:
            n += notify.add("High", f"Reminder to {r.reviewer}: '{r.title[:60]}' has been waiting for review for {int(age)} days", key=f"fu-rev:{r.id}:{day}")
        elif r.stage in ("acknowledged", "in_progress") and age >= 3:
            n += notify.add("Medium", f"Progress update requested from {r.owner} on '{r.title[:60]}'", key=f"fu-prog:{r.id}:{day}")
    return n
