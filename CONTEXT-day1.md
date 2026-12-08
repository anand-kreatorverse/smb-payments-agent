# Context handoff — Agentic AI learning, Day 1 (7 Dec 2026)

Paste this into a new chat so Claude can pick up where we left off.

## Who I am and what I'm doing
- I'm Anand, a full-stack product developer (AI & Web3). I'm following a **5-day, project-based, zero-cost roadmap** to become an industry-ready agentic AI engineer for fintech.
- Roadmap doc: https://claude.ai/artifact/FpdD41AfMTrNihobYTDyyu ("Anand — 5-Day Free Fintech Agentic AI Roadmap")
- **Project:** SMB Payments Ops Agent. It finds overdue invoices, checks payment status, answers policy questions with citations (RAG), and drafts reminder emails. A human approves each draft.
- **Week arc:** Day 1 LLM calls + one tool → Day 2 multi-step agent on Supabase → Day 3 RAG (pgvector) → Day 4 MCP server + guardrails → Day 5 evals, Streamlit UI, free deployment.
- **Rules:** I write the core agent/RAG/MCP code myself. Claude explains, reviews and writes plumbing only. Fake data only. ₹0 cost. Commit daily and add 5 lines to NOTES.md.

## My setup
- **Main machine:** MacBook Air M1. Local LLMs freeze it, so I don't run models on it.
- **LLM host:** Lenovo ThinkPad (Windows 11, 16 GB RAM, MX150 2 GB) running **Ollama** as a network API.
  - Reached over **Tailscale** at `100.111.38.47` (fallback: Wi-Fi `192.168.1.107`, which changes between networks)
  - Endpoint: `http://100.111.38.47:11434/v1` (OpenAI-compatible)
  - Models: `gemma3:4b`, which can't do tool calling in Ollama; **`qwen2.5:3b`**, which I'm using for Day 1; `nomic-embed-text` for Day 3 embeddings
  - Ollama is exposed with `OLLAMA_HOST=0.0.0.0` and a firewall rule for port 11434
- **Backup / deploy LLM:** Gemini Flash via its OpenAI-compatible endpoint (free AI Studio key). Plan: build on the Lenovo, then double-check tool calling on Gemini. The deployed app (Day 5) must use Gemini because it can't reach my laptop.
- **Key design choice:** use the `openai` Python SDK everywhere. Switching provider means changing only `.env` (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`).

## Project state
Repo: `~/smb-payments-agent` (uv, Python 3.12, git initialised, not pushed yet)
```
smb-payments-agent/
├── .env              # needs to be switched to LLM_* vars (see next steps)
├── .gitignore        # .env, .venv/, __pycache__/
├── pyproject.toml    # deps: openai, pydantic, python-dotenv
└── src/smb_payments_agent/day1/chat.py
```
`chat.py` (done): loads `.env`, creates an OpenAI client (`timeout=120`), and has an `ask(messages, temperature)` helper that prints the reply, token usage (in/out/total), time taken, and which model/endpoint answered. It has commented placeholders for the 4 Block 2 experiments.

## Day 1 plan and progress
Goal: a script sends a question to the LLM, gets validated JSON back, and lets the model call one Python function.

- [x] **Block 1 — Setup:** repo, uv, deps, `.gitignore`
- [~] **Block 2 — First call:** `chat.py` written; first run and experiments still to do
  1. Temperature 0 vs 1.5, 3 runs each
  2. Without a system prompt vs "Reply only in one sentence"
  3. Statelessness: ask "What did I just ask you?" without and then with the full history
  4. Double the system prompt and compare `prompt_tokens`
- [ ] **Block 3 — Structured output:** Pydantic `Invoice {customer, amount, due_date: date|None, status: Literal[paid|unpaid|overdue]}`; `response_format={"type":"json_object"}`; `model_validate_json`; retry once with the validation error sent back; the model must return null instead of guessing. Test: clean invoice, missing due date, "₹12k", a forced failure. Think about why finance uses `Decimal`, not `float`.
- [ ] **Block 4 — One tool:** `calculate_late_fee(amount, days_overdue)`, fee = amount × 1.5% × (days/30), rounded to 2 decimals, 0 if ≤ 0 days. Full round trip: call with `tools` → append the assistant message → run the tool → append `{"role":"tool","tool_call_id":..., "content": json}` → call again. Done when "₹12,000, 20 days overdue" → **₹120.00** via the tool. Edge tests: "What's 2+2?" (no tool call); "Late fee on ₹5,000?" (should ask for the days).
- [ ] **Block 5 — Wrap-up:** commit, push to GitHub, and answer 5 questions in NOTES.md (statelessness and cost, temperature, why validate, who runs tool calls, why maths goes in tools)

## Immediate next steps
1. Update `.env`:
   ```
   LLM_API_KEY=ollama
   LLM_BASE_URL=http://100.111.38.47:11434/v1
   LLM_MODEL=qwen2.5:3b
   # LLM_API_KEY=<gemini key>
   # LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
   # LLM_MODEL=gemini-2.5-flash
   ```
2. Check the connection from the Mac: `curl http://100.111.38.47:11434/v1/models`
3. Run: `uv run python src/smb_payments_agent/day1/chat.py`, then do the Block 2 experiments

## Troubleshooting notes
- Connection refused → Ollama is only on localhost: `setx OLLAMA_HOST "0.0.0.0"`, then restart Ollama from the tray
- Timeout → firewall blocking port 11434, wrong IP, or the Lenovo is asleep
- "does not support tools" → still using gemma3; switch to qwen2.5:3b
- Small local models may skip tools or send numbers as strings, so make the tool description firm and cast the arguments
