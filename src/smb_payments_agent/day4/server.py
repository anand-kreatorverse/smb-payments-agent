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
import hmac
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

# ---------------------------------------------------------------------------
# HTTP mode (Day 5): the kitchen gets a front door on the internet, with a lock.
# ---------------------------------------------------------------------------
class ApiKeyGate:
    """Tiny ASGI middleware: every request must carry 'Authorization: Bearer <MCP_API_KEY>'.

    Without it, anyone who finds the URL could call our tools. '/' and '/health'
    stay open (no data) so the host can check the server is alive.
    """

    def __init__(self, app, api_key: str):
        self.app, self.api_key = app, api_key

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":                   # lifespan events etc. pass straight through
            return await self.app(scope, receive, send)
        if scope["path"] in ("/", "/health"):
            return await self._reply(send, 200, b'{"status": "ok"}')
        headers = dict(scope.get("headers") or [])
        given = headers.get(b"authorization", b"").decode()
        # compare_digest takes the same time for right and wrong keys (no timing hints)
        if not hmac.compare_digest(given.encode(), f"Bearer {self.api_key}".encode()):
            return await self._reply(send, 401, b'{"error": "missing or wrong API key"}')
        return await self.app(scope, receive, send)

    @staticmethod
    async def _reply(send, status: int, body: bytes):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})


def run_http() -> None:
    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings

    api_key = os.getenv("MCP_API_KEY", "")
    if len(api_key) < 16:
        # Fail safe: never expose the tools publicly without a real key.
        sys.exit("Refusing to start: set MCP_API_KEY (16+ random characters) for HTTP mode.")

    # Only accept requests addressed to our own hostname (blocks DNS-rebinding tricks).
    # Render sets RENDER_EXTERNAL_HOSTNAME automatically; PUBLIC_HOST lets you set it elsewhere.
    public_host = os.getenv("PUBLIC_HOST") or os.getenv("RENDER_EXTERNAL_HOSTNAME")
    allowed = ["localhost:*", "127.0.0.1:*"] + ([public_host] if public_host else [])
    app = mcp.streamable_http_app(
        host="0.0.0.0",
        transport_security=TransportSecuritySettings(allowed_hosts=allowed, allowed_origins=[]),
    )
    port = int(os.getenv("PORT", "8000"))           # hosts like Render choose the port
    print(f"MCP server on http://0.0.0.0:{port}/mcp (API key required)", file=sys.stderr)
    uvicorn.run(ApiKeyGate(app, api_key), host="0.0.0.0", port=port, log_level="warning")


if __name__ == "__main__":
    if "--http" in sys.argv:
        run_http()
    else:
        mcp.run()  # stdio: the client starts us as a subprocess
