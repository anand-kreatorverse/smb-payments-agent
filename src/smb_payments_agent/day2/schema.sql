-- Day 2 schema: SMB Payments Ops Agent
-- Re-runnable: drops and recreates everything. FAKE DATA ONLY.

drop view  if exists invoice_overview;
drop table if exists agent_logs, reminder_drafts, payments, invoices, customers cascade;

create table customers (
    id          serial primary key,
    name        text not null,
    contact     text,
    email       text,
    phone       text,
    created_at  timestamptz not null default now()
);

create table invoices (
    id              serial primary key,
    invoice_number  text not null unique,              -- e.g. INV-1001
    customer_id     int  not null references customers(id),
    amount          numeric(12,2) not null check (amount > 0),
    issue_date      date not null,
    due_date        date not null,
    status          text not null default 'unpaid'
                    check (status in ('unpaid', 'partially_paid', 'paid', 'disputed')),
    notes           text,
    check (due_date >= issue_date)
);

create table payments (
    id          serial primary key,
    invoice_id  int  not null references invoices(id),
    amount      numeric(12,2) not null check (amount > 0),
    paid_on     date not null,
    method      text not null check (method in ('upi', 'neft', 'rtgs', 'cheque', 'card')),
    reference   text
);

-- The agent may only DRAFT. A human moves pending -> approved/rejected (Day 4).
create table reminder_drafts (
    id           serial primary key,
    invoice_id   int  not null references invoices(id),
    subject      text not null,
    body         text not null,
    tone         text not null default 'polite' check (tone in ('polite', 'firm', 'final')),
    status       text not null default 'pending'
                 check (status in ('pending', 'approved', 'rejected')),
    created_at   timestamptz not null default now(),
    reviewed_at  timestamptz
);

-- One row per step of an agent run: what the model asked, what ran, what it cost.
create table agent_logs (
    id                 bigserial primary key,
    run_id             uuid not null,
    step               int  not null,
    kind               text not null check (kind in ('llm_call', 'tool_call', 'final')),
    tool_name          text,
    input              jsonb,
    output             jsonb,
    prompt_tokens      int,
    completion_tokens  int,
    latency_ms         int,
    created_at         timestamptz not null default now()
);

create index on agent_logs (run_id, step);

-- Facts the model must NEVER work out itself: balance and days overdue.
create view invoice_overview as
select
    i.id                                    as invoice_id,
    i.invoice_number,
    c.id                                    as customer_id,
    c.name                                  as customer_name,
    c.email                                 as customer_email,
    i.amount,
    coalesce(p.paid, 0)                     as amount_paid,
    i.amount - coalesce(p.paid, 0)          as balance_due,
    i.issue_date,
    i.due_date,
    p.last_paid_on,
    i.status,
    case when i.amount - coalesce(p.paid, 0) > 0
         then greatest(current_date - i.due_date, 0)
         else 0 end                         as days_overdue,
    i.notes
from invoices i
join customers c on c.id = i.customer_id
left join (
    select invoice_id, sum(amount) as paid, max(paid_on) as last_paid_on
    from payments group by invoice_id
) p on p.invoice_id = i.id;

-- Supabase exposes the public schema over its REST API. Turning RLS on with no
-- policies blocks that API; our Python code connects as `postgres`, which bypasses RLS.
alter table customers       enable row level security;
alter table invoices        enable row level security;
alter table payments        enable row level security;
alter table reminder_drafts enable row level security;
alter table agent_logs      enable row level security;
