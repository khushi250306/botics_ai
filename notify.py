"""Notifications and escalation. Notifications are stored (and shown on CEO Home); nothing is sent outside yet."""
import datetime as dt
import pandas as pd
from . import store, tasks


def init():
    with store._db() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT,
            title TEXT, body TEXT DEFAULT '', dedupe_key TEXT UNIQUE);""")


def add(level, title, body="", key=None):
    with store._db() as c:
        cur = c.execute("INSERT OR IGNORE INTO notifications(ts,level,title,body,dedupe_key) VALUES(?,?,?,?,?)",
                        (dt.datetime.now().isoformat(timespec="seconds"), level, title, body, key or dt.datetime.now().isoformat()))
        return cur.rowcount > 0


def recent(n=10):
    with store._db() as c:
        rows = c.execute("SELECT ts, level, title, body FROM notifications ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=["ts", "level", "title", "body"])


def escalate_overdue(today=None):
    """Escalation ladder: 1-2 days late -> reminder to owner; 3-5 -> team leader; more than 5 -> CEO."""
    today, n = today or dt.date.today(), 0
    for r in tasks.list_tasks("open").itertuples():
        if not r.due:
            continue
        late = (today - dt.date.fromisoformat(r.due)).days
        if late < 1:
            continue
        level, who = ("Medium", f"reminder to {r.owner or 'the owner'}") if late <= 2 else ("High", "escalated to the team leader") if late <= 5 else ("Critical", "escalated to the CEO")
        n += add(level, f"{r.title[:80]} is {late} day(s) overdue: {who}", key=f"esc:{r.id}:{level}")
    return n
