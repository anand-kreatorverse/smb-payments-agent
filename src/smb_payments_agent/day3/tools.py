"""Day 3 tools: everything from Day 2, plus knowledge (RAG) and a policy-based fee.

  search_policy       -> RAG: finds the policy sections that answer a question
  calculate_late_fee  -> applies the late-fee policy to real invoice data, in code

Rules vs documents: the numbers in the late-fee policy (7-day grace, 1.5% per 30
days, 10% cap, none while disputed) are implemented HERE in code, because money
must be exact. RAG supplies the wording and the citation, so the agent can explain WHY.
"""
from decimal import ROUND_HALF_UP, Decimal

from smb_payments_agent.day2 import tools as day2
from smb_payments_agent.day2.db import connect
from smb_payments_agent.day3.embed import EMBED_MODEL, embed, to_pgvector

# Mirrors policies/late-fees.md. If the policy changes, change these too.
GRACE_DAYS = 7
RATE_PER_30_DAYS = Decimal("0.015")
CAP_RATE = Decimal("0.10")


def search_policy(query: str, k: int = 4) -> dict:
    k = max(1, min(int(k), 8))
    with connect() as conn:
        # Vectors from different models live in different "spaces": comparing them
        # gives confident-looking but meaningless results. Refuse instead.
        stored = [r["embed_model"] for r in
                  conn.execute("select distinct embed_model from policy_chunks").fetchall()]
        if stored != [EMBED_MODEL]:
            return {"error": f"policy index was built with {stored or 'nothing'} but EMBED_MODEL="
                             f"{EMBED_MODEL}. Re-run day3/ingest.py after switching embedding models."}
        qvec = to_pgvector(embed([query])[0]);
        rows = conn.execute(
            """select source, heading, content,
                      round((1 - (embedding <=> %s::vector))::numeric, 3) as similarity
               from policy_chunks
               order by embedding <=> %s::vector        -- <=> is cosine distance
               limit %s""",
            (qvec, qvec, k),
        ).fetchall()
    return {
        "query": query,
        "results": [
            {"cite_as": f"[{r['source']} > {r['heading']}]",
             "similarity": float(r["similarity"]),
             "text": r["content"].split("\n\n", 1)[-1]}       # drop the 'Title > Section' prefix
            for r in rows
        ],
        "instructions": ("Answer only from these results and cite them with cite_as. "
                         "If none of them answers the question, say the policy does not cover it."),
    }


def calculate_late_fee(invoice_number) -> dict:
    inv_no = day2.normalise_invoice_number(invoice_number)
    with connect() as conn:
        inv = day2._overview(conn, inv_no)
    if inv is None:
        return {"error": f"invoice {inv_no} not found"}

    balance, days = inv["balance_due"], inv["days_overdue"]
    base = {"invoice_number": inv_no, "balance_due": day2.inr(balance), "days_overdue": days,
            "policy": "late-fees.md"}
    if inv["status"] == "disputed":
        return {**base, "late_fee": day2.inr(0), "reason": "invoice is disputed: no late fee while disputed"}
    if balance <= 0:
        return {**base, "late_fee": day2.inr(0), "reason": "nothing outstanding"}
    if days <= GRACE_DAYS:
        return {**base, "late_fee": day2.inr(0),
                "reason": f"within the {GRACE_DAYS}-day grace period"}

    uncapped = balance * RATE_PER_30_DAYS * days / 30
    cap = balance * CAP_RATE
    fee = min(uncapped, cap).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {**base,
            "late_fee": day2.inr(fee),
            "calculation": f"{day2.inr(balance)} x 1.5% x {days}/30 = {day2.inr(uncapped)}",
            "cap_10_percent": day2.inr(cap),
            "capped": uncapped > cap}


TOOLS = day2.TOOLS + [
    {"type": "function", "function": {
        "name": "search_policy",
        "description": ("Search the company's written policies (payment terms, late fees, reminders, "
                        "disputes, GST invoices). Use it for ANY question about rules, what is allowed, "
                        "or why. Returns the most relevant sections with a cite_as label."),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What you need to know, in plain words"},
            "k": {"type": "integer", "description": "How many sections to return (1-8). Default 4."},
        }, "required": ["query"]},
    }},
    {"type": "function", "function": {
        "name": "calculate_late_fee",
        "description": ("Calculate the late fee for one invoice using the official late-fee policy "
                        "and live invoice data (grace period, rate, cap and dispute rules applied). "
                        "Always use this for late-fee amounts; never calculate fees yourself."),
        "parameters": {"type": "object", "properties": {"invoice_number": day2.INVOICE_ARG},
                       "required": ["invoice_number"]},
    }},
]

REGISTRY = {**day2.REGISTRY, "search_policy": search_policy, "calculate_late_fee": calculate_late_fee}


def run_tool(name: str, arguments_json: str | None) -> tuple[dict, str]:
    return day2.run_tool(name, arguments_json, registry=REGISTRY)
