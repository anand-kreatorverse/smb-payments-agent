"""Day 2: the agent loop.

Day 1 was ONE round trip. An agent is that round trip in a loop:

    while not done and step <= MAX_STEPS:
        ask model (with tools)  ->  final answer?  -> stop
                                ->  tool calls?    -> run them, add results, loop again

Every step is written to `agent_logs`, so you can replay exactly what happened.

Run:  uv run python src/smb_payments_agent/day2/agent.py
      uv run python src/smb_payments_agent/day2/agent.py "Which invoices are overdue by more than 60 days?"
"""
import json
import os
import sys
import time
import uuid

from dotenv import load_dotenv
from openai import OpenAI

from smb_payments_agent.day2.db import connect
from smb_payments_agent.day2.tools import TOOLS, run_tool

load_dotenv()

MODEL = os.environ["LLM_MODEL"]
client = OpenAI(
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.environ["LLM_BASE_URL"],
    timeout=120,
)
MAX_STEPS = 8  # hard stop: protects against loops and runaway cost

SYSTEM_PROMPT = """You are an accounts-receivable assistant for a small Indian business.
Rules:
- Get every fact (amounts, dates, days overdue, payments) from the tools. Never guess or calculate money yourself.
- Reminder emails are only ever DRAFTS. Never say an email was sent.
- Never draft a reminder for a disputed invoice. Report it as needing human attention instead.
- If a tool returns an error, read it and adjust (different arguments, or explain the problem).
- If the request is unclear, ask a short question instead of guessing.
- Finish with a short summary listing the invoice numbers and amounts you used."""


# ---------------------------------------------------------------------------
# Tracing: one row per step in agent_logs. Logging must never break the agent.
# ---------------------------------------------------------------------------
class Tracer:
    def __init__(self):
        self.run_id = uuid.uuid4()
        try:
            self.conn = connect()
            self.conn.autocommit = True
        except Exception as err:
            print(f"  (logging disabled: {err})")
            self.conn = None

    def log(self, step, kind, *, tool_name=None, input=None, output=None,
            prompt_tokens=None, completion_tokens=None, latency_ms=None):
        if self.conn is None:
            return
        try:
            self.conn.execute(
                """insert into agent_logs (run_id, step, kind, tool_name, input, output,
                                           prompt_tokens, completion_tokens, latency_ms)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (self.run_id, step, kind, tool_name,
                 json.dumps(input, default=str) if input is not None else None,
                 json.dumps(output, default=str) if output is not None else None,
                 prompt_tokens, completion_tokens, latency_ms),
            )
        except Exception as err:
            print(f"  (log write failed: {err})")

    def close(self):
        if self.conn is not None:
            self.conn.close()


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------
def run_agent(question: str, max_steps: int = MAX_STEPS, *, tools=None,
              tool_runner=None, system_prompt=None) -> str:
    """tools / tool_runner / system_prompt let later days reuse this loop."""
    tools = tools or TOOLS
    tool_runner = tool_runner or run_tool
    tracer = Tracer()
    messages = [
        {"role": "system", "content": system_prompt or SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    total_in = total_out = 0
    print(f"\nQ: {question}\n   run_id={tracer.run_id}")

    try:
        for step in range(1, max_steps + 1):
            t0 = time.perf_counter()
            resp = client.chat.completions.create(
                model=MODEL, messages=messages, tools=tools, temperature=0
            )
            ms = int((time.perf_counter() - t0) * 1000)
            msg = resp.choices[0].message
            if os.getenv("AGENT_DEBUG"):  # AGENT_DEBUG=1 to see raw responses
                print("resp:", resp)
                print("msg:", msg)
            usage = resp.usage
            total_in += usage.prompt_tokens if usage else 0
            total_out += usage.completion_tokens if usage else 0
            tracer.log(step, "llm_call", 
            output={"content": msg.content,"tool_calls": len(msg.tool_calls or [])},
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
            latency_ms=ms)

            # Keep the assistant message exactly as sent (Gemini needs its thought_signature back).
            messages.append(msg.model_dump(exclude_none=True))

            # No tool calls -> the model is done.
            if not msg.tool_calls:
                print(f"  step {step}: final answer ({ms} ms)")
                tracer.log(step, "final", output={"answer": msg.content})
                print(f"\nANSWER:\n{msg.content}")
                print(f"\n-- {step} steps | tokens in={total_in} out={total_out}")
                return msg.content or ""

            # Run every tool the model asked for (there can be several per step).
            for tc in msg.tool_calls:
                t1 = time.perf_counter()
                args, result = tool_runner(tc.function.name, tc.function.arguments)
                tool_ms = int((time.perf_counter() - t1) * 1000)
                is_error = '"error"' in result[:12]
                print(f"  step {step}: {tc.function.name}({tc.function.arguments}) "
                      f"-> {'ERROR ' if is_error else ''}{result[:110]}{'...' if len(result) > 110 else ''}")
                tracer.log(step, "tool_call", tool_name=tc.function.name, input=args,
                           output=json.loads(result), latency_ms=tool_ms)
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

        # Ran out of steps without a final answer.
        stop = f"Stopped after {max_steps} steps without finishing. Check agent_logs for run {tracer.run_id}."
        tracer.log(max_steps, "final", output={"answer": stop, "stopped": True})
        print(f"\n{stop}")
        return stop
    finally:
        tracer.close()


QUESTIONS = [
    "Who owes us more than ₹10,000, and for how long? Draft reminders for the top 3.",
]

if __name__ == "__main__":
    print(f"[{MODEL} @ {os.environ['LLM_BASE_URL']}]")
    for q in (sys.argv[1:] or QUESTIONS):
        run_agent(q)
