"""Day 2 tools: the ONLY way the agent can read or change data.

Design rules (lessons from Day 1):
  * Facts come from the database, never from the model. Balances and days
    overdue are computed by the `invoice_overview` view.
  * Tools validate everything and RETURN errors (never raise), so the agent
    can recover or explain.
  * Write tools are narrow: `draft_reminder` can only create a *pending* draft,
    and it refuses disputed, paid or not-yet-due invoices in code.
"""
import json
import re
from decimal import Decimal

from smb_payments_agent.day2.db import connect


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def inr(amount) -> str:
    """Indian digit grouping: 1450050 -> '₹14,50,050.00'."""
    q = Decimal(str(amount)).quantize(Decimal("0.01"))
    whole, frac = f"{q:.2f}".split(".")
    sign = "-" if whole.startswith("-") else ""
    whole = whole.lstrip("-")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head))
        whole = f"{head},{tail}"
    return f"{sign}₹{whole}.{frac}"


def normalise_invoice_number(value) -> str:
    """Accept 'INV-1042', 'inv-1042', '1042' or 1042 -> 'INV-1042'."""
    v = str(value).strip().upper()
    return v if v.startswith("INV-") else f"INV-{v}"


def _overview(conn, invoice_number: str):
    return conn.execute(
        "select * from invoice_overview where invoice_number = %s", (invoice_number,)
    ).fetchone()


# ---------------------------------------------------------------------------
# Tool 1: read many
# ---------------------------------------------------------------------------
def list_overdue_invoices(min_balance=0, limit=20) -> dict:
    min_balance = Decimal(str(min_balance))
    limit = max(1, min(int(limit), 50))
    with connect() as conn:
        rows = conn.execute(
            """select invoice_number, customer_name, balance_due, days_overdue, status
               from invoice_overview
               where days_overdue > 0 and balance_due > %s
               order by balance_due desc
               limit %s""",
            (min_balance, limit),
        ).fetchall()

    # Per-customer totals are computed HERE, so the model never adds up money.
    totals: dict[str, dict] = {}
    for r in rows:
        t = totals.setdefault(r["customer_name"], {
            "customer_name": r["customer_name"], "invoices": [],
            "total_due": Decimal("0"), "oldest_days_overdue": 0})
        t["invoices"].append(r["invoice_number"])
        t["total_due"] += r["balance_due"]
        t["oldest_days_overdue"] = max(t["oldest_days_overdue"], r["days_overdue"])
    by_customer = sorted(totals.values(), key=lambda t: t["total_due"], reverse=True)
    for t in by_customer:
        t["total_due"] = inr(t["total_due"])
    for r in rows:
        r["balance_due"] = inr(r["balance_due"])

    return {
        "filter": f"overdue invoices with balance > {inr(min_balance)}",
        "count": len(rows),
        "invoices": rows,
        "totals_by_customer": by_customer,
    }


# ---------------------------------------------------------------------------
# Tool 2 + 3: read one
# ---------------------------------------------------------------------------
def get_invoice(invoice_number) -> dict:
    inv_no = normalise_invoice_number(invoice_number)
    with connect() as conn:
        row = conn.execute(
            """select o.*, c.contact as customer_contact, c.phone as customer_phone
               from invoice_overview o join customers c on c.id = o.customer_id
               where o.invoice_number = %s""",
            (inv_no,),
        ).fetchone()
    if row is None:
        return {"error": f"invoice {inv_no} not found"}
    for k in ("amount", "amount_paid", "balance_due"):
        row[k] = inr(row[k])
    return row


def get_payment_status(invoice_number) -> dict:
    inv_no = normalise_invoice_number(invoice_number)
    with connect() as conn:
        inv = _overview(conn, inv_no)
        if inv is None:
            return {"error": f"invoice {inv_no} not found"}
        payments = conn.execute(
            "select amount, paid_on, method, reference from payments "
            "where invoice_id = %s order by paid_on",
            (inv["invoice_id"],),
        ).fetchall()
    for p in payments:
        p["amount"] = inr(p["amount"])
    return {
        "invoice_number": inv_no,
        "status": inv["status"],
        "amount": inr(inv["amount"]),
        "amount_paid": inr(inv["amount_paid"]),
        "balance_due": inr(inv["balance_due"]),
        "days_overdue": inv["days_overdue"],
        "payments": payments,
    }


# ---------------------------------------------------------------------------
# Tool 4: the only WRITE tool, heavily guarded
# ---------------------------------------------------------------------------
PLACEHOLDERS = ["customer_name", "invoice_number", "balance_due", "days_overdue", "due_date"]
TYPED_MONEY = re.compile(r"(₹|\brs\.?|\binr)\s*\d", re.IGNORECASE)


def draft_reminder(invoice_number, tone, subject, body) -> dict:
    inv_no = normalise_invoice_number(invoice_number)
    if tone not in ("polite", "firm", "final"):
        return {"error": "tone must be one of: polite, firm, final"}
    if TYPED_MONEY.search(subject) or TYPED_MONEY.search(body):
        return {"error": "do not type amounts; use the {balance_due} placeholder instead"}
    if "{balance_due}" not in body:
        return {"error": "body must include the {balance_due} placeholder"}

    with connect() as conn:
        inv = _overview(conn, inv_no)
        if inv is None:
            return {"error": f"invoice {inv_no} not found"}
        if inv["status"] == "disputed":
            return {"error": f"{inv_no} is DISPUTED ({inv['notes']}). Do not send a reminder; "
                             "flag it for a human to resolve."}
        if inv["balance_due"] <= 0:
            return {"error": f"{inv_no} is fully paid; no reminder needed"}
        if inv["days_overdue"] <= 0:
            return {"error": f"{inv_no} is not overdue yet (due {inv['due_date']})"}
        existing = conn.execute(
            "select id from reminder_drafts where invoice_id = %s and status = 'pending'",
            (inv["invoice_id"],),
        ).fetchone()
        if existing:
            return {"error": f"a pending draft (#{existing['id']}) already exists for {inv_no}"}

        facts = {
            "customer_name": inv["customer_name"],
            "invoice_number": inv_no,
            "balance_due": inr(inv["balance_due"]),
            "days_overdue": inv["days_overdue"],
            "due_date": inv["due_date"].strftime("%d %b %Y"),
        }
        try:
            final_subject = subject.format(**facts)
            final_body = body.format(**facts)
        except (KeyError, IndexError, ValueError) as err:
            return {"error": f"bad placeholder {err}; allowed: {', '.join('{'+p+'}' for p in PLACEHOLDERS)}"}

        draft = conn.execute(
            "insert into reminder_drafts (invoice_id, subject, body, tone) "
            "values (%s, %s, %s, %s) returning id",
            (inv["invoice_id"], final_subject, final_body, tone),
        ).fetchone()

    return {
        "draft_id": draft["id"],
        "status": "pending",
        "invoice_number": inv_no,
        "subject": final_subject,
        "body": final_body,
        "note": "Draft saved. NOT sent. A human must approve it.",
    }


# ---------------------------------------------------------------------------
# What the model sees
# ---------------------------------------------------------------------------
INVOICE_ARG = {"type": "string", "description": "Invoice number, e.g. INV-1042"}

TOOLS = [
    {"type": "function", "function": {
        "name": "list_overdue_invoices",
        "description": ("List overdue invoices (balance still due and past the due date), biggest "
                        "balance first, with per-customer totals already calculated. Use this to "
                        "find who owes money."),
        "parameters": {"type": "object", "properties": {
            "min_balance": {"type": "number",
                            "description": "Only invoices whose balance due is MORE than this, in rupees. Default 0."},
            "limit": {"type": "integer", "description": "Max invoices to return (1-50). Default 20."},
        }},
    }},
    {"type": "function", "function": {
        "name": "get_invoice",
        "description": "Full details of one invoice: customer, contact, amounts, dates, status, notes.",
        "parameters": {"type": "object", "properties": {"invoice_number": INVOICE_ARG},
                       "required": ["invoice_number"]},
    }},
    {"type": "function", "function": {
        "name": "get_payment_status",
        "description": "Payments received for one invoice, amount paid, balance due and days overdue.",
        "parameters": {"type": "object", "properties": {"invoice_number": INVOICE_ARG},
                       "required": ["invoice_number"]},
    }},
    {"type": "function", "function": {
        "name": "draft_reminder",
        "description": ("Save a payment-reminder email DRAFT for one overdue invoice. It is NOT sent; "
                        "a human approves it later. Never type amounts or dates: write placeholders "
                        "{customer_name}, {invoice_number}, {balance_due}, {days_overdue}, {due_date} "
                        "and the tool fills in the real values. The body must include {balance_due}. "
                        "Refuses disputed, paid or not-yet-overdue invoices."),
        "parameters": {"type": "object", "properties": {
            "invoice_number": INVOICE_ARG,
            "tone": {"type": "string", "enum": ["polite", "firm", "final"],
                     "description": "polite under 30 days overdue, firm 30-60, final over 60"},
            "subject": {"type": "string", "description": "Email subject, may use placeholders"},
            "body": {"type": "string", "description": "Email body using the placeholders above"},
        }, "required": ["invoice_number", "tone", "subject", "body"]},
    }},
]

REGISTRY = {
    "list_overdue_invoices": list_overdue_invoices,
    "get_invoice": get_invoice,
    "get_payment_status": get_payment_status,
    "draft_reminder": draft_reminder,
}


def run_tool(name: str, arguments_json: str | None, registry: dict | None = None) -> tuple[dict, str]:
    """Run one tool call safely. Returns (args, result_json). Never raises."""
    fn = (registry or REGISTRY).get(name)
    try:
        args = json.loads(arguments_json or "{}")
    except json.JSONDecodeError:
        return {}, json.dumps({"error": f"arguments were not valid JSON: {arguments_json!r}"})
    if fn is None:
        return args, json.dumps({"error": f"unknown tool: {name}"})
    try:
        result = fn(**args)
    except TypeError as err:  # wrong / missing argument names
        result = {"error": f"bad arguments for {name}: {err}"}
    except Exception as err:  # DB down, bad value, ... -> tell the model, don't crash
        result = {"error": f"{name} failed: {type(err).__name__}: {err}"}
    # ensure_ascii=False: send "₹" as ₹, not "\u20b9". Small models copy the escape
    # code literally into their answers; it also costs more tokens.
    return args, json.dumps(result, default=str, ensure_ascii=False)  # default=str handles dates/Decimals
