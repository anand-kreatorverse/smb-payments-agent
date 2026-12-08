"""Day 1 - Block 3: structured output you can trust.

Turn messy invoice text into a validated `Invoice` object:
  1. Ask for JSON only (system prompt + response_format=json_object)
  2. Validate it with Pydantic (types, allowed values, no invented fields)
  3. If validation fails, send the error back to the model ONCE and retry
  4. Still bad -> return None. Never pass unvalidated data downstream.

Run:  uv run python src/smb_payments_agent/day1/extract.py
"""
import os
from datetime import date
from decimal import Decimal
from typing import Literal

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field, ValidationError, field_validator

load_dotenv()

MODEL = os.environ["LLM_MODEL"]
client = OpenAI(
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.environ["LLM_BASE_URL"],
    timeout=120,
)


# ---------------------------------------------------------------------------
# 1. The contract: what a valid invoice looks like
# ---------------------------------------------------------------------------
class Invoice(BaseModel):
    customer: str = Field(min_length=1)
    amount: Decimal = Field(gt=0, decimal_places=2)    # money is Decimal, never float
    due_date: date | None                              # key required, value may be null
    status: Literal["paid", "unpaid", "overdue"]       # anything else is rejected

    @field_validator("amount", mode="before")
    @classmethod
    def clean_amount(cls, v):
        """Fix what code can fix deterministically: '₹45,250.00' -> '45250.00'.
        Things that need understanding ('12k', 'twelve thousand') stay the model's job."""
        if isinstance(v, str):
            v = v.replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(",", "").strip()
        return v


SYSTEM_PROMPT = f"""You extract invoice data from text.
Reply with ONE JSON object and nothing else, using exactly these keys:
- "customer": string, the business that owes the money
- "amount": number in rupees, digits only, no symbol or commas ("12k" means 12000)
- "due_date": "YYYY-MM-DD", or null if no due date is stated
- "status": one of "paid", "unpaid", "overdue". If not stated, use "unpaid".
Never guess or invent a value that is not in the text. Today is {date.today().isoformat()}."""


# ---------------------------------------------------------------------------
# 2. Extract -> validate -> retry once with the error
# ---------------------------------------------------------------------------
def extract_invoice(text: str, fake_first_reply: str | None = None) -> Invoice | None:
    """`fake_first_reply` lets the demo inject a bad first answer so you can
    watch the retry path run every time, instead of waiting for a real failure."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]

    for attempt in (1, 2):
        if attempt == 1 and fake_first_reply is not None:
            raw = fake_first_reply
            print(f"  attempt {attempt}: (injected bad reply) {raw}")
        else:
            resp = client.chat.completions.create(
                model=MODEL,
                messages=messages,
                temperature=0,                            # extraction must be repeatable
                response_format={"type": "json_object"},  # ask the API for JSON mode
            )
            raw = resp.choices[0].message.content
            print(f"  attempt {attempt}: {raw}")

        try:
            invoice = Invoice.model_validate_json(raw)
            print(f"  -> VALID: {invoice!r}")
            return invoice
        except ValidationError as err:
            print(f"  -> INVALID ({err.error_count()} errors):")
            for e in err.errors():
                print(f"       {'.'.join(map(str, e['loc'])) or 'json'}: {e['msg']}")
            # Show the model its own answer + exactly what was wrong, then retry.
            messages += [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": (
                    f"Your JSON failed validation:\n{err}\n"
                    "Return the corrected JSON object only. Use null for anything not in the text."
                )},
            ]

    print("  -> GAVE UP after 2 attempts: returning None (flag for a human)")
    return None


# ---------------------------------------------------------------------------
# 3. Demo cases
# ---------------------------------------------------------------------------
CASES = [
    ("clean invoice",
     "Invoice INV-1042 from Sharma Traders. Amount due: ₹45,250.00. "
     "Due date: 15 January 2027. Status: unpaid.", None),

    ("missing due date -> must be null, not invented",
     "Bill for Patel Electricals for ₹8,500. Not paid yet.", None),

    ("shorthand amount '12k'",
     "Kumar Hardware owes us 12k for the November order, was due 2026-11-20, "
     "still not paid so it's overdue.", None),

    ("forced failure -> watch the retry",
     "Mehta & Co invoice of ₹12,000, due 2026-12-31, unpaid.",
     '{"customer": "Mehta & Co", "amount": "twelve thousand", '
     '"due_date": "end of month", "status": "pending"}'),
]

if __name__ == "__main__":
    print(f"[{MODEL} @ {os.environ['LLM_BASE_URL']}]")
    for name, text, fake in CASES:
        print(f"\n=== name:{name} ===\n  text: {text} ===\n  fake: {fake}" )
        extract_invoice(text, fake_first_reply=fake)

    # --- Why Decimal, not float? ---
    print("\n=== Decimal vs float ===")
    print("  float  : 0.1 + 0.2 =", 0.1 + 0.2)
    print("  Decimal: 0.1 + 0.2 =", Decimal("0.1") + Decimal("0.2"))
