-- Day 4 guardrails, enforced by the DATABASE (not by prompts or Python).
-- Even if a buggy tool, a confused model or a prompt injection tries,
-- Postgres refuses. Re-runnable. Re-run after seed.py (it recreates the tables).

alter table reminder_drafts add column if not exists reviewed_by text;

create or replace function enforce_draft_rules() returns trigger
language plpgsql as $$
begin
    -- Rule 1: every draft is born 'pending'. Nobody can insert an "approved" draft.
    if tg_op = 'INSERT' and new.status <> 'pending' then
        raise exception 'reminder drafts must be created as pending (got %)', new.status;
    end if;

    if tg_op = 'UPDATE' and new.status is distinct from old.status then
        -- Rule 2: a decision is final. approved/rejected can't be changed again.
        if old.status <> 'pending' then
            raise exception 'draft % is already %', old.id, old.status;
        end if;
        -- Rule 3: approving or rejecting needs a named human.
        if coalesce(trim(new.reviewed_by), '') = '' then
            raise exception 'approving or rejecting a draft requires reviewed_by (a person)';
        end if;
        new.reviewed_at := now();
    end if;

    -- Rule 4: an approved draft's text is frozen (what was approved is what goes out).
    if tg_op = 'UPDATE' and old.status = 'approved'
       and (new.subject <> old.subject or new.body <> old.body) then
        raise exception 'draft % is approved; its text can no longer change', old.id;
    end if;

    return new;
end $$;

drop trigger if exists reminder_drafts_rules on reminder_drafts;
create trigger reminder_drafts_rules
    before insert or update on reminder_drafts
    for each row execute function enforce_draft_rules();
