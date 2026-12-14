"""Tool registry: every agent's functions in one list, with a permission level.
The future Master Agent will be given this list and call tools only through call().
Permissions: read (safe), auto (low-risk change), approval (needs a human to approve)."""
import json
from . import tasks, store, purchasing, ceo, inventory as inv, documents as docs

TOOLS = [
    dict(name="list_tasks", agent="tasks", permission="read", fn=tasks.list_tasks, description="List open or done tasks"),
    dict(name="briefing", agent="tasks", permission="read", fn=tasks.briefing_text, description="Today's overdue/due tasks and appointments"),
    dict(name="add_task", agent="tasks", permission="auto", fn=tasks.add_task, description="Create a task or deadline"),
    dict(name="complete_task", agent="tasks", permission="auto", fn=tasks.complete_task, description="Mark a task done"),
    dict(name="add_event", agent="tasks", permission="approval", fn=tasks.add_event, description="Create an appointment (may notify others)"),
    dict(name="get_stock", agent="inventory", permission="read", fn=store.stock, description="Current stock per item"),
    dict(name="cost_bom", agent="inventory", permission="read", fn=store.cost_bom, description="Vendor and cost for BOM lines"),
    dict(name="calculate_shortage", agent="inventory", permission="read", fn=inv.calculate_shortage, description="Shortage for N units of a product"),
    dict(name="adjust_stock", agent="inventory", permission="approval", fn=store.adjust, description="Manual stock adjustment"),
    dict(name="parse_invoice", agent="documents", permission="read", fn=docs.parse_pdf, description="Read an invoice or receipt PDF"),
    dict(name="post_invoice", agent="documents", permission="approval", fn=store.post_invoice, description="Add invoice items to stock"),
    dict(name="list_purchase_orders", agent="purchasing", permission="read", fn=purchasing.po_table, description="All purchase orders and their status"),
    dict(name="create_po", agent="purchasing", permission="auto", fn=purchasing.create_po, description="Create a purchase order (held until approved)"),
    dict(name="decide_po", agent="purchasing", permission="approval", fn=purchasing.decide_po, description="Approve or reject a purchase order"),
    dict(name="receive_goods", agent="purchasing", permission="approval", fn=purchasing.receive, description="Record goods received and add stock"),
    dict(name="three_way_match", agent="purchasing", permission="read", fn=purchasing.three_way_match, description="Compare PO, goods received and invoice"),
    dict(name="executive_briefing", agent="ceo", permission="read", fn=ceo.executive_briefing, description="Company-wide attention list for the CEO"),
    dict(name="pending_approvals", agent="ceo", permission="read", fn=ceo.pending_approvals, description="Everything waiting for approval"),
    dict(name="decide_approval", agent="ceo", permission="approval", fn=ceo.decide, description="Approve or reject a queued item"),
    dict(name="payments_summary", agent="ceo", permission="read", fn=ceo.payments_summary, description="Payments due and overdue"),
    dict(name="add_payment", agent="ceo", permission="auto", fn=ceo.add_payment, description="Schedule a payment (held until approved)"),
    dict(name="upcoming_compliance", agent="ceo", permission="read", fn=ceo.upcoming_compliance, description="Compliance items due soon"),
    dict(name="complete_compliance", agent="ceo", permission="approval", fn=ceo.complete_compliance, description="Close a compliance item with proof"),
    dict(name="project_portfolio", agent="ceo", permission="read", fn=ceo.portfolio, description="All projects with progress and status"),
    dict(name="save_minutes", agent="ceo", permission="auto", fn=ceo.save_mom, description="Store parsed meeting minutes and decisions"),
]
_BY_NAME = {t["name"]: t for t in TOOLS}


def call(tool, /, approved=False, **kwargs):
    """Run a tool. Approval-level tools only run when approved=True; every call is logged."""
    t = _BY_NAME[tool]
    status = "ran"
    if t["permission"] == "approval" and not approved:
        status, result = "needs_approval", {"status": "needs_approval", "tool": tool, "args": kwargs}
    else:
        result = t["fn"](**kwargs)
    with store._db() as c:
        c.execute("INSERT INTO audit(ts,tool,args,status) VALUES(datetime('now'),?,?,?)", (tool, json.dumps(kwargs, default=str)[:500], status))
    return result
