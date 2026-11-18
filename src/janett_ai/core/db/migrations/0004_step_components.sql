-- Each agent step names the AI Enabler component that took it. Older rows stay null until the backfill fills them.
alter table agent_steps
    add column component text check (component in ('monitoring', 'rag', 'bau', 'planning', 'policies', 'execution'));
