"""Day 1 - Block 2: first LLM call through the OpenAI-compatible SDK.

Provider is chosen entirely by .env (Lenovo Ollama, Gemini, Groq...):
    LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
Run:  uv run python src/smb_payments_agent/day1/chat.py
"""
import os
import time

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

MODEL = os.environ["LLM_MODEL"]
client = OpenAI(
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.environ["LLM_BASE_URL"],
    timeout=120,  # first call loads the model on the Lenovo, which is slow
)

# SYSTEM_PROMPT = "You are a concise accounts-receivable assistant for an Indian SMB."
SYSTEM_PROMPT = "Reply only in one sentence."


def ask(messages: list[dict], temperature: float = 1.5) -> str:
    """Send a list of messages, print the reply, token usage and time taken."""
    start = time.perf_counter()
    resp = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=temperature,
    )
    elapsed = time.perf_counter() - start

    reply = resp.choices[0].message.content
    u = resp.usage
    print(f"\n[{MODEL} @ {os.environ['LLM_BASE_URL']}]")
    print(reply)
    print(f"-- tokens: in={u.prompt_tokens} out={u.completion_tokens} "
          f"total={u.total_tokens} | {elapsed:.1f}s | temp={temperature}")
    return reply


def test_statelessness() -> None:
    """Experiment 3: the model only knows what you send in `messages`.

    All runs use temperature=0 so the only thing that changes is the history.
    """
    question = "What is a reasonable payment term for a B2B invoice?"
    follow_up = "What did I just ask you?"

    print("\n===== 3a. Ask the question (this reply becomes our 'history') =====")
    first_reply = ask([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ], temperature=0)

    print("\n===== 3b. Follow-up WITHOUT history -> model can't know =====")
    ask([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": follow_up},
    ], temperature=0)

    print("\n===== 3c. Follow-up WITH full history (correct roles) =====")
    ask([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
        {"role": "assistant", "content": first_reply},  # the model's own earlier reply
        {"role": "user", "content": follow_up},
    ], temperature=0)

    print("\n===== 3d. Same history but reply sent as 'system' (the earlier bug) =====")
    ask([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
        {"role": "system", "content": first_reply},  # wrong role on purpose
        {"role": "user", "content": follow_up},
    ], temperature=0)


if __name__ == "__main__":
    test_statelessness()

    # --- Your Block 2 experiments go below (write these yourself) ---
    # 1. Temperature: call ask() 3x at temperature=0, then 3x at 1.5. Compare.
    # 2. System prompt: drop it, then try "Reply only in one sentence."
    # 3. Statelessness: ask "What did I just ask you?" alone, then again with
    #    the full history (system, user, assistant reply, new user message).
    # 4. Tokens: double the system prompt and watch prompt_tokens change.
