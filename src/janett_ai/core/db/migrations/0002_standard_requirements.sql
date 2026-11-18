-- Reference requirements imported from dis-janett. Their text is licensed: it lives only in this database.
create table standard_requirements (
    requirement_id text not null,
    revision integer not null,
    text text not null,
    context text,
    level text not null check (level in ('shall', 'should', 'may')),
    status text not null,
    pdu_types integer[] not null default '{}',
    fields text[] not null default '{}',
    not_checkable boolean not null default false,
    not_checkable_reason text,
    embed_hash text not null,
    imported timestamptz not null default now(),
    tsv tsvector generated always as (to_tsvector('english', requirement_id || ' ' || text)) stored,
    primary key (requirement_id, revision)
);

create index standard_requirements_tsv on standard_requirements using gin (tsv);

create table standard_requirement_embeddings (
    requirement_id text not null,
    revision integer not null,
    model text not null,
    embed_hash text not null,
    embedding extensions.vector(1024) not null,
    primary key (requirement_id, revision, model),
    foreign key (requirement_id, revision) references standard_requirements (requirement_id, revision)
        on delete cascade
);

create index standard_requirement_embeddings_hnsw
    on standard_requirement_embeddings using hnsw (embedding extensions.vector_cosine_ops);

-- The highest revision of each requirement.
create view standard_requirements_current as
select distinct on (requirement_id) *
from standard_requirements
order by requirement_id, revision desc;
