"""Day 1 - Block 4: one tool, full round trip.

The model NEVER runs code. It can only ASK for a tool. Your code decides
whether to run it, runs it, and sends the result back:

  1. call model with `tools`          -> model replies with a tool_call (name + JSON args)
  2. append that assistant message    -> history must show the model asked
  3. run the Python function          -> YOUR code does the maths
  4. append {"role": "tool", ...}     -> result linked by tool_call_id
  5. call model again                 -> model writes the final answer from the result

Run:  uv run python src/smb_payments_agent/day1/tool_call.py
"""
import json
import os
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

MODEL = os.environ["LLM_MODEL"]
client = OpenAI(
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.environ["LLM_BASE_URL"],
    timeout=120,
)


# ---------------------------------------------------------------------------
# 1. The tool: a plain Python function. Deterministic, testable, no LLM inside.
# ---------------------------------------------------------------------------
LATE_FEE_RATE_PER_30_DAYS = Decimal("0.015")  # 1.5% per 30 days, pro-rated


def calculate_late_fee(amount, days_overdue) -> dict:
    """fee = amount x 1.5% x (days / 30), rounded to 2 decimals; 0 if not overdue."""
    # Small models sometimes send "12000", "12,000" or 20.0 -> clean inputs in code.
    try:
        amount = Decimal(str(amount).replace(",", "").replace("₹", "").strip())
        days = int(float(days_overdue))
    except (InvalidOperation, ValueError, TypeError):
        return {"error": f"invalid inputs: amount={amount!r}, days_overdue={days_overdue!r}"}
    if amount <= 0:
        return {"error": "amount must be greater than 0"}

    if days <= 0:
        fee = Decimal("0.00")
    else:
        fee = (amount * LATE_FEE_RATE_PER_30_DAYS * days / 30).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    # Decimal isn't JSON-serialisable, so send money as strings.
    return {
        "amount": str(amount),
        "days_overdue": days,
        "late_fee": str(fee),
        "currency": "INR",
        "rule": "1.5% per 30 days, pro-rated",
    }


# ---------------------------------------------------------------------------
# 2. The tool's description. The model only ever sees THIS, never your code.
# ---------------------------------------------------------------------------
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "calculate_late_fee",
            "description": (
                "Calculate the late fee on an overdue invoice. ALWAYS use this tool for "
                "any late-fee question; never calculate fees yourself. Only call it when "
                "BOTH the amount and the number of days overdue are known."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {"type": "number", "description": "Invoice amount in rupees, digits only, e.g. 12000"},
                    "days_overdue": {"type": "integer", "description": "Days past the due date, e.g. 20"},
                },
                "required": ["amount", "days_overdue"],
            },
        },
    }
]

# Name -> function. Only tools listed here can ever run (an allow-list).
AVAILABLE_TOOLS = {"calculate_late_fee": calculate_late_fee}

SYSTEM_PROMPT = (
    "You are an accounts-receivable assistant for an Indian small business. "
    "For any late-fee question you MUST call the calculate_late_fee tool and never do "
    "the maths yourself. If the amount or the number of days overdue is missing, ask "
    "the user for it instead of guessing. Answer other questions normally. "
    "Keep replies to 2 sentences and show amounts in ₹."
)


# ---------------------------------------------------------------------------
# 3. Running a tool call safely
# ---------------------------------------------------------------------------
def run_tool(tool_call) -> str:
    """Execute one tool call from the model and return the result as a JSON string.
    Errors are RETURNED to the model (not raised) so it can recover or explain."""
    name = tool_call.function.name
    fn = AVAILABLE_TOOLS.get(name)
    if fn is None:
        return json.dumps({"error": f"unknown tool: {name}"})
    try:
        args = json.loads(tool_call.function.arguments or "{}")  # arguments arrive as a JSON *string*
        result = fn(**args)
    except json.JSONDecodeError:
        result = {"error": f"arguments were not valid JSON: {tool_call.function.arguments!r}"}
    except TypeError as err:  # missing or unexpected argument names
        result = {"error": f"bad arguments for {name}: {err}"}
    return json.dumps(result)


# ---------------------------------------------------------------------------
# 4. The round trip
# ---------------------------------------------------------------------------
def ask_with_tools(question: str) -> str:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    # Call 1: the model decides -> answer directly, or ask for a tool?
    first = client.chat.completions.create(
        model=MODEL, messages=messages, tools=TOOLS, temperature=0
    )
    msg = first.choices[0].message

    print(f"  [call 1] model response: {msg}")

    if not msg.tool_calls:
        print("  [call 1] no tool call -> model answered directly")
        print(f"  ANSWER: {msg.content}")
        return msg.content

    # Step 2: record that the model asked for tool(s). Without this message the
    # tool results below would point at a request the model never made.
    # Append the message EXACTLY as the model sent it. model_dump keeps provider
    # extras such as Gemini's `thought_signature`, which must be sent back on the
    # next call; rebuilding the dict by hand would silently drop them.
    messages.append(msg.model_dump(exclude_none=True))

    # Step 3 + 4: run each requested tool and send back its result.
    for tc in msg.tool_calls:
        print(f"  [call 1] model asked: {tc.function.name}({tc.function.arguments})  id={tc.id}")
        result = run_tool(tc)
        print(f"  [code]   ran it   -> {result}")
        messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

    # Call 2: the model turns the tool result into a final answer.
    second = client.chat.completions.create(
        model=MODEL, messages=messages, tools=TOOLS, temperature=0
    )
    final = second.choices[0].message
    if final.tool_calls:
        # Wanting ANOTHER tool needs a loop -> that's exactly Day 2's agent loop.
        print("  [call 2] model wants another tool -> needs the Day 2 agent loop")
    print(f"  [call 2] roles sent: {[m['role'] for m in messages]}")
    print(f"  ANSWER: {final.content}")
    return final.content or ""


# ---------------------------------------------------------------------------
# 5. Tests
# ---------------------------------------------------------------------------
QUESTIONS = [
    # ("main test -> expect tool(12000, 20) and ₹120.00",
    #  "An invoice of ₹12,000 is 20 days overdue. What's the late fee?"),

    # ("no tool needed -> expect a direct answer",
    #  "What's 2 + 2?"),

    # ("missing info -> expect it to ask for days overdue",
    #  "What's the late fee on a ₹5,000 invoice?"),

    ("not overdue -> expect ₹0.00",
     "A ₹10,000 invoice was paid 3 days before the due date. Any late fee?"),
]

if __name__ == "__main__":
    print(f"[{MODEL} @ {os.environ['LLM_BASE_URL']}]")
    for name, question in QUESTIONS:
        print(f"\n=== {name} ===\n  Q: {question}")
        ask_with_tools(question)
