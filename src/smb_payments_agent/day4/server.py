"""Day 4: our tools as an MCP server.

Until now the tools only worked inside our own agent. As an MCP server, ANY MCP
client can use them: our agent, Claude Desktop, MCP Inspector, other apps.
The tools themselves are unchanged (Day 2 + Day 3 code); this file only
publishes them in the MCP standard format.

Run (stdio, used by clients that start the server themselves):
    uv run python src/smb_payments_agent/day4/server.py
Run (HTTP, for a remote server on Day 5):
    uv run python src/smb_payments_agent/day4/server.py --http

IMPORTANT for stdio: stdout IS the protocol channel. Never print() to stdout
in this process; a stray print corrupts the messages. Use stderr for logs.
"""
import json
import os
import sys
from pathlib import Path
from typing import Annotated, Literal

from dotenv import load_dotenv

# Clients like Claude Desktop start this file from a different folder, so load
# .env by absolute path, BEFORE importing the tools (they read env at import).
ROOT = Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402
from pydantic import Field  # noqa: E402

from smb_payments_agent.day3 import tools as t  # noqa: E402

mcp = MCPServer(
    "smb-payments",
    log_level="WARNING",  # logs go to stderr; keep the terminal readable
    instructions=(
        "Accounts-receivable tools for a small Indian business (FAKE demo data). "
        "Read invoices and payments, search company policies, calculate late fees, "
        "and save payment-reminder DRAFTS. Nothing here sends email or changes payments."
    ),
)

# One source of truth: reuse the descriptions the Day 2/3 agent already uses.
DESC = {tool["function"]["name"]: tool["function"]["description"] for tool in t.TOOLS}
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
InvoiceNo = Annotated[str, Field(description="Invoice number, e.g. INV-1042")]


def _safe(fn, **kwargs) -> str:
    """Run a tool and always return JSON text. Errors become {"error": ...}, never crashes."""
    try:
        result = fn(**kwargs)
    except Exception as err:
        result = {"error": f"{fn.__name__} failed: {type(err).__name__}: {err}"}
    return json.dumps(result, default=str, ensure_ascii=False)


# --- read-only tools -------------------------------------------------------
@mcp.tool(description=DESC["list_overdue_invoices"], annotations=READ_ONLY)
def list_overdue_invoices(
    min_balance: Annotated[float, Field(description="Only invoices whose balance due is MORE than this, in rupees")] = 0,
    limit: Annotated[int, Field(description="Max invoices to return (1-50)")] = 20,
) -> str:
    return _safe(t.day2.list_overdue_invoices, min_balance=min_balance, limit=limit)


@mcp.tool(description=DESC["get_invoice"], annotations=READ_ONLY)
def get_invoice(invoice_number: InvoiceNo) -> str:
    return _safe(t.day2.get_invoice, invoice_number=invoice_number)


@mcp.tool(description=DESC["get_payment_status"], annotations=READ_ONLY)
def get_payment_status(invoice_number: InvoiceNo) -> str:
    return _safe(t.day2.get_payment_status, invoice_number=invoice_number)


@mcp.tool(description=DESC["calculate_late_fee"], annotations=READ_ONLY)
def calculate_late_fee(invoice_number: InvoiceNo) -> str:
    return _safe(t.calculate_late_fee, invoice_number=invoice_number)


@mcp.tool(description=DESC["search_policy"], annotations=READ_ONLY)
def search_policy(
    query: Annotated[str, Field(description="What you need to know, in plain words")],
    k: Annotated[int, Field(description="How many sections to return (1-8)")] = 4,
) -> str:
    return _safe(t.search_policy, query=query, k=k)


# --- the only write tool: creates a PENDING draft, never sends -------------
@mcp.tool(
    description=DESC["draft_reminder"],
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                idempotent_hint=False, open_world_hint=False),
)
def draft_reminder(
    invoice_number: InvoiceNo,
    tone: Annotated[Literal["polite", "firm", "final"],
                    Field(description="polite under 30 days overdue, firm 30-60, final over 60")],
    subject: Annotated[str, Field(description="Email subject, may use placeholders")],
    body: Annotated[str, Field(description="Email body; must include {balance_due}")],
) -> str:
    return _safe(t.day2.draft_reminder, invoice_number=invoice_number, tone=tone,
                 subject=subject, body=body)


# Deliberately NOT exposed: approving, sending, marking paid, deleting.
# Those are human actions (see day4/review_drafts.py).

if __name__ == "__main__":
    if "--http" in sys.argv:
        print(f"MCP server on http://0.0.0.0:{os.getenv('PORT', '8000')}/mcp", file=sys.stderr)
        mcp.run("streamable-http", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
    else:
        mcp.run()  # stdio
