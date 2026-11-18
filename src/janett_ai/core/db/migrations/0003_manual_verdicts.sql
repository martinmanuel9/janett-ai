-- A manual review holds one pass or fail per packet and requirement. `manual_flags` stays as the read-only source record.
create table manual_verdicts (
    review_id bigint not null references manual_reviews (id) on delete cascade,
    requirement text not null,
    packet integer not null,
    verdict text not null check (verdict in ('pass', 'fail')),
    reason text not null default '',
    field text,
    primary key (review_id, requirement, packet),
    check (verdict = 'pass' or length(btrim(reason)) > 0)
);
