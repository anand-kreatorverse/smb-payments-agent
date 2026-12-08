"""Create the schema and fill it with realistic FAKE data.

Run:  uv run python src/smb_payments_agent/day2/seed.py            # reset + seed Supabase
      uv run python src/smb_payments_agent/day2/seed.py --dry-run  # preview, no database

Fixed random seed -> same customers/amounts every run (good for evals on Day 5).
Dates are relative to today, so there are always overdue invoices to find.
"""
import random
import sys
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from faker import Faker

fake = Faker("en_IN")
Faker.seed(42)
rng = random.Random(42)
TODAY = date.today()

BUSINESS_TYPES = ["Traders", "Enterprises", "Electricals", "Textiles", "Hardware",
                  "Foods", "Logistics", "Pharma Distributors", "Steel Works", "Agencies"]
DISPUTE_NOTES = [
    "Customer says 20 cartons were short-delivered; disputing the full amount.",
    "Customer claims the rate agreed was lower than invoiced.",
    "Goods returned as damaged; credit note under discussion.",
]


def make_customers(n: int = 20) -> list[dict]:
    customers = []
    for _ in range(n):
        surname = fake.last_name()
        name = f"{surname} {rng.choice(BUSINESS_TYPES)}"
        slug = name.lower().replace(" ", "")
        customers.append({
            "name": name,
            "contact": fake.name(),
            "email": f"accounts@{slug}.example.in",  # .example = can never be a real inbox
            "phone": fake.phone_number(),
        })
    return customers


def make_invoices(n_customers: int, n: int = 50) -> tuple[list[dict], list[dict]]:
    """Returns (invoices, payments). customer_id is 1-based to match SERIAL ids."""
    invoices, payments = [], []
    # Status mix: 40% paid, 10% partial, 6% disputed, 44% unpaid (some not yet due)
    plan = (["paid"] * 20 + ["partially_paid"] * 5 + ["disputed"] * 3 + ["unpaid"] * 22)
    rng.shuffle(plan)

    for i, status in enumerate(plan):
        inv_id = i + 1
        issue = TODAY - timedelta(days=rng.randint(5, 120))
        due = issue + timedelta(days=rng.choice([15, 30, 45]))
        # Mix of small, mid and large invoices so amount filters actually filter.
        band = rng.choices([(2_000, 10_000), (10_000, 75_000), (75_000, 2_50_000)],
                           weights=[40, 40, 20])[0]
        amount = Decimal(rng.randrange(band[0], band[1], 50))

        if status == "paid":
            # Paid somewhere between issue date and 20 days after due (or today).
            latest = min(TODAY, due + timedelta(days=20))
            paid_on = issue + timedelta(days=rng.randint(0, max((latest - issue).days, 0)))
            payments.append({"invoice_id": inv_id, "amount": amount, "paid_on": paid_on,
                             "method": rng.choice(["upi", "neft", "rtgs", "cheque"]),
                             "reference": f"TXN{rng.randint(10**9, 10**10 - 1)}"})
        elif status == "partially_paid":
            part = (amount * Decimal(rng.choice([30, 40, 50, 60, 70])) / 100).quantize(Decimal("1"))
            paid_on = issue + timedelta(days=rng.randint(0, max((TODAY - issue).days, 0)))
            payments.append({"invoice_id": inv_id, "amount": part, "paid_on": paid_on,
                             "method": rng.choice(["upi", "neft", "cheque"]),
                             "reference": f"TXN{rng.randint(10**9, 10**10 - 1)}"})

        invoices.append({
            "invoice_number": f"INV-{1000 + inv_id}",
            "customer_id": rng.randint(1, n_customers),
            "amount": amount,
            "issue_date": issue,
            "due_date": due,
            "status": status,
            "notes": rng.choice(DISPUTE_NOTES) if status == "disputed" else None,
        })
    return invoices, payments


def summary(invoices: list[dict], payments: list[dict]) -> None:
    paid_by_inv: Counter = Counter()
    for p in payments:
        paid_by_inv[p["invoice_id"]] += p["amount"]
    overdue = [(inv, inv["amount"] - paid_by_inv[i + 1]) for i, inv in enumerate(invoices)
               if inv["amount"] - paid_by_inv[i + 1] > 0 and inv["due_date"] < TODAY]
    print(f"  status mix : {dict(Counter(i['status'] for i in invoices))}")
    print(f"  overdue    : {len(overdue)} invoices, ₹{sum(b for _, b in overdue):,} outstanding")
    print(f"  > ₹10,000  : {sum(1 for _, b in overdue if b > 10_000)} overdue invoices")


def main() -> None:
    customers = make_customers()
    invoices, payments = make_invoices(len(customers))
    print(f"Generated {len(customers)} customers, {len(invoices)} invoices, {len(payments)} payments")
    summary(invoices, payments)

    if "--dry-run" in sys.argv:
        print("\nSample customers:", *customers[:3], sep="\n  ")
        print("Sample invoices:", *invoices[:3], sep="\n  ")
        return

    from smb_payments_agent.day2.db import connect

    schema = (Path(__file__).parent / "schema.sql").read_text()
    with connect() as conn:
        conn.execute(schema)
        with conn.cursor() as cur:
            cur.executemany(
                "insert into customers (name, contact, email, phone) "
                "values (%(name)s, %(contact)s, %(email)s, %(phone)s)", customers)
            cur.executemany(
                "insert into invoices (invoice_number, customer_id, amount, issue_date, due_date, status, notes) "
                "values (%(invoice_number)s, %(customer_id)s, %(amount)s, %(issue_date)s, "
                "%(due_date)s, %(status)s, %(notes)s)", invoices)
            cur.executemany(
                "insert into payments (invoice_id, amount, paid_on, method, reference) "
                "values (%(invoice_id)s, %(amount)s, %(paid_on)s, %(method)s, %(reference)s)", payments)
        # Check what the DATABASE says (this is what the agent's tools will see).
        top = conn.execute(
            "select invoice_number, customer_name, balance_due, days_overdue "
            "from invoice_overview where days_overdue > 0 "
            "order by balance_due desc limit 5").fetchall()
    print("\nSeeded Supabase. Top 5 overdue by balance (from invoice_overview):")
    for r in top:
        print(f"  {r['invoice_number']}  {r['customer_name']:<30} ₹{r['balance_due']:>11,}  {r['days_overdue']:>3} days")


if __name__ == "__main__":
    main()
