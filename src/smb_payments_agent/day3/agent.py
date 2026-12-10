"""Day 3 agent: the Day 2 loop + policy knowledge (RAG) with citations.

Run:  uv run python src/smb_payments_agent/day3/agent.py            # all test questions
      uv run python src/smb_payments_agent/day3/agent.py 1          # just question 1
      uv run python src/smb_payments_agent/day3/agent.py "Can a customer pay ₹25,000 in cash?"
"""
import os
import sys

from smb_payments_agent.day2.agent import MODEL, run_agent
from smb_payments_agent.day2.agent import SYSTEM_PROMPT as DAY2_PROMPT
from smb_payments_agent.day3.tools import TOOLS, run_tool

SYSTEM_PROMPT = DAY2_PROMPT + """
Policy rules:
- For any question about rules, what is allowed, or why, call search_policy first.
- Base policy answers ONLY on search_policy results and cite each rule like [late-fees.md > Grace period].
- If the results do not answer the question, say "Our policy documents don't cover this." Do not answer from general knowledge.
- For late-fee amounts always use calculate_late_fee. Never calculate fees yourself.
- Keep the final answer under 12 lines."""

QUESTIONS = [
    # 1. facts + rules together: needs calculate_late_fee AND search_policy
    "Can we charge a late fee on INV-1027? How much, and which policy rules apply?",
    # 2. pure policy lookup
    "A customer wants to pay ₹25,000 in cash. Is that allowed?",
    # 3. rule tied to a disputed invoice from the data
    "Can we send a reminder or charge a late fee on INV-1045?",
    # 4. NOT in the policies: the agent must say so instead of inventing an answer
    "What is our refund policy for online orders?",
]

if __name__ == "__main__":
    print(f"[{MODEL} @ {os.environ['LLM_BASE_URL']}]")
    args = sys.argv[1:]
    if args and args[0].isdigit():
        questions = [QUESTIONS[int(args[0]) - 1]]
    else:
        questions = args or QUESTIONS
    for q in questions:
        run_agent(q, tools=TOOLS, tool_runner=run_tool, system_prompt=SYSTEM_PROMPT)
