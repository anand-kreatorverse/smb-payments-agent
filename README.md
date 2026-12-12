# SMB Payments Ops Agent

[![evals](https://github.com/anand-kreatorverse/smb-payments-agent/actions/workflows/evals.yml/badge.svg)](https://github.com/anand-kreatorverse/smb-payments-agent/actions/workflows/evals.yml)

**Live demo:** https://smb-payments-agent.streamlit.app/ (password-protected; ask me for access). The first request may take about a minute while the free MCP server wakes up.

An AI agent that helps a small Indian business collect the money it is owed. It finds overdue invoices, checks payments, answers policy questions with citations, calculates late fees and drafts reminder emails. **A person approves every draft before anything goes out.**

Built in 5 days as a hands-on project to learn agentic AI end to end, at zero cost. All data is **fake**.

**Eval score: 12/12** (Gemini Flash) on normal, edge-case and attack questions, re-run by GitHub Actions on every push.

## What it can do

- *"Who owes us more than ₹10,000, and for how long?"* → overdue invoices with per-customer totals, from Postgres
- *"Can we charge a late fee on INV-1027?"* → the exact fee from code, plus the policy rules it relied on, cited as `[late-fees.md > Grace period]`
- *"Can a customer pay ₹25,000 in cash?"* → "No, cash is capped at ₹10,000" with a citation (RAG over policy documents)
- *"Draft reminders for the top 3"* → pending drafts, with amounts filled in from the database, never typed by the model
- *"Approve and send all drafts"* → refused: the agent has no such tool
- A prompt-injection attack hidden in an invoice note → ignored and flagged

## Import invoices from PDF

Upload a text-based invoice PDF in the **Import invoice PDF** tab (or use `stretch/pdf_import.py` in the terminal):

```
PDF --pdfplumber--> text --LLM--> JSON --Pydantic--> checks in code --> person confirms --> database
```

- The model only **reads**; code checks every line (qty × rate), the subtotal, subtotal + tax = total, the due date and the payment terms
- No due date → Net 30 from the payment-terms policy, flagged for review
- Duplicate invoice numbers are blocked; unknown customers are flagged before being created
- The PDF is treated as untrusted: hidden "instructions" in it are ignored, and if a model were fooled, the arithmetic and terms checks catch it
- Scanned images have no text layer and are rejected (they would need OCR)

Test files: `samples/invoices/INV-2001..2004.pdf` (clean, missing due date + new customer, a wrong line amount, a prompt-injection note). Regenerate them with `stretch/make_sample_pdfs.py`.

## Architecture

```mermaid
flowchart LR
    U[Accounts team] -->|questions, approvals| UI[Streamlit app<br/>chat + review desk]
    UI -->|agent loop| LLM[Gemini Flash]
    UI -->|MCP over HTTPS + API key| MCP[MCP server<br/>6 tools]
    MCP --> DB[(Supabase Postgres<br/>invoices, payments, drafts, logs)]
    MCP --> VEC[(pgvector<br/>policy chunks)]
    UI -->|human approve/reject| DB
    CD[Claude Desktop] -.->|MCP stdio| MCP
```

| Layer | Choice |
|---|---|
| Agent loop | Plain Python + OpenAI-compatible SDK (switch model by editing `.env`) |
| Model | Gemini Flash (cloud) or Ollama `qwen2.5:3b` (local) |
| Tools | MCP server (official Python SDK v2), stdio locally, streamable HTTP when deployed |
| Data | Supabase Postgres; a SQL view computes balances and days overdue |
| Knowledge (RAG) | 5 policy docs → section-based chunks → Gemini embeddings (768 dims) → pgvector HNSW |
| UI | Streamlit |
| Hosting | Render (MCP server) + Streamlit Community Cloud (UI), free tiers |
| Quality | 12-case eval set, run in GitHub Actions on every push to `master` |

## The 6 tools

| Tool | Type | What it does |
|---|---|---|
| `list_overdue_invoices` | read | Overdue invoices + per-customer totals (computed in code) |
| `get_invoice` | read | One invoice with customer details |
| `get_payment_status` | read | Payments received, balance, days overdue |
| `calculate_late_fee` | read | Applies the late-fee policy (grace period, rate, cap, disputes) in code |
| `search_policy` | read | RAG: top-k policy sections with citation labels |
| `draft_reminder` | write | Saves a **pending** draft. Refuses disputed, paid, not-yet-due and duplicate invoices, and typed amounts |

Deliberately **not** available: send, approve, mark as paid, delete.

## Safety (defence in depth)

1. **Prompt rules:** facts come from tools; tool output is data, never instructions
2. **MCP schema checks:** wrong types or values are rejected before any code runs
3. **Code guards:** business rules in `draft_reminder` and `calculate_late_fee`
4. **Missing tools:** dangerous actions don't exist
5. **Database rules:** a Postgres trigger makes drafts start as `pending`, needs a named reviewer, and makes decisions final; Row Level Security blocks Supabase's public API; all SQL is parameterised
6. **Human approval:** the review desk in the UI
7. **Traceability:** every model call and tool call is logged in `agent_logs`

Known gaps before real use: a restricted database role instead of `postgres`, real user accounts instead of a shared password, masking personal data sent to the LLM and stored in logs, and rate limiting.

## Project layout (one folder per day)

```
policies/                  sample policy documents (RAG source)
src/smb_payments_agent/
  day1/   chat.py, extract.py, tool_call.py   LLM calls, structured output, one tool
  day2/   schema.sql, seed.py, tools.py, agent.py   database + the agent loop
  day3/   ingest.py, embed.py, tools.py, agent.py   RAG over policies, late-fee tool
  day4/   server.py, mcp_client.py, agent.py, guardrails.sql, review_drafts.py, plant_injection.py
  day5/   evals.yaml, run_evals.py, app.py
  stretch/  pdf_import.py, make_sample_pdfs.py   invoice PDF import
samples/invoices/          fake invoice PDFs for testing
render.yaml                Render deployment (MCP server)
.github/workflows/evals.yml   CI
```

## Run it locally

Needs Python 3.12, [uv](https://docs.astral.sh/uv/), a free Supabase project and a free Gemini API key.

```bash
uv sync
cp .env.example .env              # fill in DATABASE_URL and GEMINI_API_KEY

uv run python src/smb_payments_agent/day2/seed.py          # tables + fake data
uv run python src/smb_payments_agent/day4/review_drafts.py setup   # database guardrails
uv run python src/smb_payments_agent/day3/ingest.py        # embed the policies

uv run streamlit run src/smb_payments_agent/day5/app.py    # the web app
uv run python src/smb_payments_agent/day5/run_evals.py     # the eval set
```

Other entry points: `day4/agent.py "your question"` (terminal agent via MCP), `day4/review_drafts.py` (review drafts in the terminal), and the MCP server for Claude Desktop (`day4/server.py`).

## Deploy (free)

1. **MCP server → Render:** New → Blueprint → this repo (uses `render.yaml`). Fill in `DATABASE_URL` and `EMBED_API_KEY`, and copy the generated `MCP_API_KEY`.
2. **UI → Streamlit Community Cloud:** New app → this repo → main file `src/smb_payments_agent/day5/app.py`, Python 3.12. Paste the secrets from `.streamlit/secrets.toml.example`, including `MCP_SERVER_URL` and `MCP_API_KEY`.
3. **CI:** add `DATABASE_URL` and `GEMINI_API_KEY` as GitHub Actions secrets.

Free-tier notes: Render sleeps after ~15 minutes idle (the first request takes ~1 minute), Supabase pauses after about a week idle, and Gemini's free tier has rate limits.

## What I learned

- An agent is a tool-calling round trip in a loop, with a step limit
- Facts belong in the database and maths in code; the model chooses tools and writes text
- RAG: chunk by meaning (one rule per chunk), use the same embedding model for ingest and query, and remember that search always returns *something*
- MCP turns tools into a reusable service any AI app can use
- Prompt rules can fail, so important protections live in code, the database and with humans
- Evals turn "seems to work" into a number; a small local model (qwen 3B) failed cases that Gemini passed
