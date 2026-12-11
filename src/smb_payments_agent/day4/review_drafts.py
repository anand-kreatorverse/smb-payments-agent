"""Human review of reminder drafts. This is NOT an agent tool, on purpose.

The agent can only create PENDING drafts. A person uses this script to look at
them and decide. The database trigger (guardrails.sql) refuses any approval
without a reviewer name.

    uv run python src/smb_payments_agent/day4/review_drafts.py setup        # install the DB guardrails
    uv run python src/smb_payments_agent/day4/review_drafts.py              # list pending drafts
    uv run python src/smb_payments_agent/day4/review_drafts.py show 3       # read draft 3
    uv run python src/smb_payments_agent/day4/review_drafts.py approve 3 --by Anand
    uv run python src/smb_payments_agent/day4/review_drafts.py reject 3 --by Anand
"""
import sys
from pathlib import Path

import psycopg

from smb_payments_agent.day2.db import connect


def list_pending(conn) -> None:
    rows = conn.execute(
        """select d.id, o.invoice_number, o.customer_name, d.tone, o.status as invoice_status,
                  d.subject, d.created_at
           from reminder_drafts d join invoice_overview o on o.invoice_id = d.invoice_id
           where d.status = 'pending' order by d.id""").fetchall()
    if not rows:
        print("No pending drafts.")
    for r in rows:
        warn = "  <-- invoice is now " + r["invoice_status"].upper() if r["invoice_status"] in ("paid", "disputed") else ""
        print(f"#{r['id']:<3} {r['invoice_number']}  {r['customer_name']:<28} {r['tone']:<7} {r['subject']}{warn}")


def show(conn, draft_id: int) -> None:
    r = conn.execute("select * from reminder_drafts where id = %s", (draft_id,)).fetchone()
    if r is None:
        sys.exit(f"draft {draft_id} not found")
    print(f"Draft #{r['id']}  status={r['status']}  tone={r['tone']}  reviewed_by={r['reviewed_by']}")
    print(f"Subject: {r['subject']}\n\n{r['body']}")


def decide(conn, draft_id: int, decision: str, reviewer: str | None) -> None:
    try:
        row = conn.execute(
            "update reminder_drafts set status = %s, reviewed_by = %s where id = %s returning id, status",
            (decision, reviewer, draft_id)).fetchone()
    except psycopg.errors.RaiseException as err:       # raised by the trigger
        sys.exit(f"REFUSED by the database: {err.diag.message_primary}")
    print(f"draft #{row['id']} -> {row['status']}" if row else f"draft {draft_id} not found")


def main() -> None:
    args = sys.argv[1:]
    reviewer = args[args.index("--by") + 1] if "--by" in args else None
    with connect() as conn:
        if not args:
            list_pending(conn)
        elif args[0] == "setup":
            conn.execute(Path(__file__).with_name("guardrails.sql").read_text())
            print("Guardrails installed on reminder_drafts.")
        elif args[0] == "show":
            show(conn, int(args[1]))
        elif args[0] in ("approve", "reject"):
            decide(conn, int(args[1]), "approved" if args[0] == "approve" else "rejected", reviewer)
        else:
            sys.exit(__doc__)


if __name__ == "__main__":
    main()
