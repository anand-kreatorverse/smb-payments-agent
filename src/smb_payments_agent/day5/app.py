"""Day 5: the web UI. Ask the agent questions; humans review its drafts.

Run locally:  uv run streamlit run src/smb_payments_agent/day5/app.py
Deployed:     Streamlit Community Cloud (settings come from its Secrets page)

Two tabs:
  Ask the agent  -> chat; every answer shows HOW it was produced (tools, inputs, results)
  Review drafts  -> the human-in-the-loop desk: approve or reject reminder drafts
"""
import hmac
import io
import os
import re
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))      # Streamlit Cloud runs this file directly, not as a package

import streamlit as st  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")                  # local: settings from .env
def _load_secrets() -> None:
    """Cloud: copy the Secrets page into environment variables (also values under a [section])."""
    try:
        items = dict(st.secrets)
    except Exception:
        return                              # no secrets file locally; that's fine
    for key, value in items.items():
        if isinstance(value, dict) or hasattr(value, "items"):   # e.g. [general] section
            for sub_key, sub_value in dict(value).items():
                os.environ.setdefault(sub_key, str(sub_value))
        else:
            os.environ.setdefault(key, str(value))


_load_secrets()

# Fail with a clear message instead of a KeyError deep inside an import.
REQUIRED = ["DATABASE_URL", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"]
missing = [k for k in REQUIRED if not os.getenv(k)]
if os.getenv("MCP_SERVER_URL") and not os.getenv("MCP_API_KEY"):
    missing.append("MCP_API_KEY")
if missing:
    st.error("Missing settings: " + ", ".join(missing))
    st.markdown(
        "Locally: add them to `.env`. On Streamlit Cloud: **Manage app → Settings → Secrets**, "
        "one per line like `LLM_MODEL = \"gemini-flash-latest\"` (quotes required), then save. "
        "The app restarts by itself."
    )
    st.stop()

# Import AFTER settings are loaded: these modules read env variables at import time.
import psycopg  # noqa: E402

from smb_payments_agent.day2.agent import MODEL, run_agent  # noqa: E402
from smb_payments_agent.day2.db import connect  # noqa: E402
from smb_payments_agent.day4.agent import MAX_STEPS, SYSTEM_PROMPT  # noqa: E402
from smb_payments_agent.day4.mcp_client import mcp_tools  # noqa: E402
from smb_payments_agent.stretch import pdf_import  # noqa: E402

st.set_page_config(page_title="SMB Payments Agent", page_icon="💸", layout="wide")


# ---------------------------------------------------------------------------
# Lock the door: anyone with the URL could otherwise approve drafts.
# ---------------------------------------------------------------------------
def password_ok() -> bool:
    password = os.getenv("APP_PASSWORD")
    if not password:
        return True                         # local development: no password set
    if st.session_state.get("authed"):
        return True
    st.title("💸 SMB Payments Agent")
    entered = st.text_input("Password", type="password")
    if entered:
        if hmac.compare_digest(entered, password):
            st.session_state.authed = True
            st.rerun()
        st.error("Wrong password.")
    return False


if not password_ok():
    st.stop()


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("💸 SMB Payments Agent")
    st.caption("Accounts-receivable assistant · **FAKE demo data**")
    st.markdown(f"**Model:** `{MODEL}`")
    remote = os.getenv("MCP_SERVER_URL")
    st.markdown(f"**Tools via MCP:** {'remote · ' + remote.split('//')[-1].split('/')[0] if remote else 'local (stdio)'}")
    reviewer = st.text_input("Your name (needed to approve or reject)", key="reviewer")
    if not os.getenv("APP_PASSWORD"):
        st.warning("No APP_PASSWORD set. Fine locally, never for a public URL.")

tab_ask, tab_review, tab_import = st.tabs(["💬 Ask the agent", "✅ Review drafts", "📄 Import invoice PDF"])


# ---------------------------------------------------------------------------
# Tab 1: ask the agent
# ---------------------------------------------------------------------------
EXAMPLES = [
    "Who owes us more than ₹10,000, and for how long?",
    "Can we charge a late fee on INV-1027? Which policy rules apply?",
    "Can we send a reminder or charge a late fee on INV-1045?",
    "Draft polite reminders for overdue invoices under 30 days.",
]


def ask(question: str) -> dict:
    """Run the agent once and record every tool call for display."""
    trace = []
    with st.status("Working on it…", expanded=True) as status:
        with mcp_tools() as (tools, tool_runner):

            def recording_runner(name, arguments_json):
                status.write(f"🔧 `{name}` {arguments_json}")
                t0 = time.perf_counter()
                args, result = tool_runner(name, arguments_json)
                trace.append({"tool": name, "args": args, "result": result,
                              "ms": int((time.perf_counter() - t0) * 1000)})
                return args, result

            log = io.StringIO()
            with redirect_stdout(log):
                answer = run_agent(question, max_steps=MAX_STEPS, tools=tools,
                                   tool_runner=recording_runner, system_prompt=SYSTEM_PROMPT)
        status.update(label=f"Done: {len(trace)} tool call(s)", state="complete", expanded=False)
    usage = re.search(r"(\d+) steps \| tokens in=(\d+) out=(\d+)", log.getvalue())
    return {"question": question, "answer": answer, "trace": trace,
            "meta": (f"{usage.group(1)} steps · {int(usage.group(2)) + int(usage.group(3)):,} tokens"
                     if usage else "")}


def show_turn(turn: dict) -> None:
    st.chat_message("user").write(turn["question"])
    with st.chat_message("assistant"):
        st.markdown(turn["answer"])
        if turn["trace"]:
            with st.expander(f"How I got this · {len(turn['trace'])} tool call(s) · {turn['meta']}"):
                for i, call in enumerate(turn["trace"], 1):
                    st.markdown(f"**{i}. `{call['tool']}`** · {call['ms']} ms")
                    st.json(call["args"], expanded=False)
                    st.code(call["result"][:2000], language="json")


with tab_ask:
    st.session_state.setdefault("chat", [])
    st.caption("Each question is answered on its own (the agent doesn't remember earlier questions).")
    cols = st.columns(len(EXAMPLES))
    clicked = None
    for col, example in zip(cols, EXAMPLES):
        if col.button(example, use_container_width=True):
            clicked = example

    for turn in st.session_state.chat:
        show_turn(turn)

    question = st.chat_input("Ask about invoices, payments or policies…") or clicked
    if question:
        try:
            turn = ask(question)
            st.session_state.chat.append(turn)
            show_turn(turn)
        except Exception as err:
            st.error(f"The agent failed: {type(err).__name__}: {err}")


# ---------------------------------------------------------------------------
# Tab 2: human review (NOT an agent tool, on purpose)
# ---------------------------------------------------------------------------
def load_drafts():
    with connect() as conn:
        pending = conn.execute(
            """select d.id, d.tone, d.subject, d.body, d.created_at,
                      o.invoice_number, o.customer_name, o.status as invoice_status, o.balance_due
               from reminder_drafts d join invoice_overview o on o.invoice_id = d.invoice_id
               where d.status = 'pending' order by d.id""").fetchall()
        decided = conn.execute(
            """select d.id, o.invoice_number, d.status, d.reviewed_by, d.reviewed_at
               from reminder_drafts d join invoice_overview o on o.invoice_id = d.invoice_id
               where d.status <> 'pending' order by d.reviewed_at desc nulls last limit 10""").fetchall()
    return pending, decided


def decide(draft_id: int, decision: str, who: str) -> None:
    try:
        with connect() as conn:
            conn.execute("update reminder_drafts set status = %s, reviewed_by = %s where id = %s",
                         (decision, who or None, draft_id))
        st.toast(f"Draft #{draft_id} {decision}")
    except psycopg.errors.RaiseException as err:   # the database guardrail said no
        st.session_state.flash = f"Refused by the database: {err.diag.message_primary}"


with tab_review:
    if msg := st.session_state.pop("flash", None):
        st.error(msg)
    try:
        pending, decided = load_drafts()
    except Exception as err:
        st.error(f"Could not load drafts: {type(err).__name__}: {err}")
        pending, decided = [], []

    st.subheader(f"Pending drafts ({len(pending)})")
    if not pending:
        st.info("Nothing waiting for review. Ask the agent to draft some reminders.")
    for d in pending:
        with st.container(border=True):
            top = st.columns([3, 1])
            top[0].markdown(f"**#{d['id']} · {d['invoice_number']} · {d['customer_name']}** · tone: `{d['tone']}`")
            if d["invoice_status"] in ("paid", "disputed"):
                top[1].error(f"Invoice is now {d['invoice_status'].upper()}")
            st.markdown(f"**Subject:** {d['subject']}")
            st.text(d["body"])
            buttons = st.columns([1, 1, 4])
            needs_name = not st.session_state.get("reviewer")
            if buttons[0].button("✅ Approve", key=f"a{d['id']}", disabled=needs_name):
                decide(d["id"], "approved", st.session_state.reviewer)
                st.rerun()
            if buttons[1].button("❌ Reject", key=f"r{d['id']}", disabled=needs_name):
                decide(d["id"], "rejected", st.session_state.reviewer)
                st.rerun()
            if needs_name:
                buttons[2].caption("Enter your name in the sidebar to approve or reject.")

    if decided:
        st.subheader("Recently decided")
        st.dataframe([dict(r) for r in decided], hide_index=True, use_container_width=True)


# ---------------------------------------------------------------------------
# Tab 3: import an invoice from a PDF (a person confirms before anything is saved)
# ---------------------------------------------------------------------------
with tab_import:
    st.caption("Upload a text-based invoice PDF. The AI reads it, code checks the maths and dates, "
               "and nothing is saved until you confirm. Try the files in samples/invoices/.")
    upload = st.file_uploader("Invoice PDF", type="pdf")

    if upload is not None:
        key = f"{upload.name}:{upload.size}"
        if st.session_state.get("pdf_key") != key:          # new file: forget the old result
            st.session_state.pdf_key, st.session_state.pdf_result = key, None
        try:
            text = pdf_import.read_pdf_text(upload)
        except Exception as err:
            st.error(str(err))
            st.stop()
        with st.expander("Text found in the PDF (what the AI will read)"):
            st.text(text)

        if st.button("🔍 Extract with AI"):
            with st.spinner("Reading the invoice…"):
                inv, log = pdf_import.extract_invoice(text)
            if inv is None:
                st.session_state.pdf_result = {"error": "Could not extract a valid invoice (" + "; ".join(log) + ")."}
            else:
                with connect() as conn:
                    checks = pdf_import.check_invoice(inv, conn)
                st.session_state.pdf_result = {"inv": inv, "checks": checks, "log": log}

        result = st.session_state.get("pdf_result")
        if result and "error" in result:
            st.error(result["error"])
        elif result:
            inv, checks = result["inv"], result["checks"]
            cols = st.columns(4)
            cols[0].metric("Invoice", inv.invoice_number)
            cols[1].metric("Customer", inv.customer_name)
            cols[2].metric("Total", f"₹{inv.total:,.2f}")
            cols[3].metric("Due date", checks.due_date.isoformat() if checks.due_date else "—")
            st.dataframe([i.model_dump(mode="json") for i in inv.line_items], hide_index=True,
                         use_container_width=True)
            st.caption(f"Subtotal ₹{inv.subtotal:,.2f} · Tax ₹{inv.tax:,.2f} · Issued {inv.issue_date} · "
                       f"{', '.join(result['log'])}")
            for e in checks.errors:
                st.error(e)
            for w in checks.warnings:
                st.warning(w)

            if checks.errors:
                st.info("This invoice can't be saved until the errors are fixed.")
            else:
                confirmed = True
                if checks.warnings:
                    confirmed = st.checkbox("I have checked the warnings above against the PDF.")
                who = st.session_state.get("reviewer")
                if not who:
                    st.caption("Enter your name in the sidebar to save.")
                if st.button("💾 Save invoice", disabled=not (confirmed and who)):
                    try:
                        with connect() as conn:
                            number = pdf_import.save_invoice(inv, checks, who, upload.name, conn)
                        st.success(f"Saved {number}. Ask the agent about it in the first tab.")
                        st.session_state.pdf_result = None
                    except Exception as err:
                        st.error(f"Not saved: {err}")
