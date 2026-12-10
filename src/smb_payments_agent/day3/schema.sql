-- Day 3: vector store for policy chunks (pgvector).
-- {dim} is filled in by ingest.py from EMBED_DIM (default 768). Re-runnable.

create extension if not exists vector;

drop table if exists policy_chunks;

create table policy_chunks (
    id           serial primary key,
    source       text not null,               -- file name, e.g. late-fees.md
    heading      text not null,               -- section heading, e.g. Grace period
    chunk_index  int  not null,               -- order within the file
    content      text not null,               -- the text the agent will read and cite
    embedding    vector({dim}) not null,      -- meaning of `content` as numbers
    embed_model  text not null,               -- which model made the vector (must match at query time)
    created_at   timestamptz not null default now(),
    unique (source, chunk_index)
);

-- HNSW index: fast approximate nearest-neighbour search by cosine distance.
-- (pgvector indexes support up to 2000 dimensions, one reason we use 768.)
create index on policy_chunks using hnsw (embedding vector_cosine_ops);

alter table policy_chunks enable row level security;
