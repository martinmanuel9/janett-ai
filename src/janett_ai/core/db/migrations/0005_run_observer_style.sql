-- Each agent run names the model its observer used and the style skill every role read (D84, D85).
-- Older rows stay null: their observer was the run's model, and no style skill existed.
alter table agent_runs
    add column observer_model text,
    add column style_name text,
    add column style_version integer;
