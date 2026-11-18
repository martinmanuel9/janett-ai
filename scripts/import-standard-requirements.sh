#!/usr/bin/env bash
# Pipes dis-janett's standard requirements into a janett-ai stack.
#
# Usage: scripts/import-standard-requirements.sh [-p PROJECT] [-s SOURCE_CONTAINER]
#
# The requirement texts are licensed. They flow from one container to another through a pipe and never touch
# disk, git, or logs. Tracing would print them, so this script never enables it.
set -euo pipefail

PROJECT=janett-ai
SOURCE=dis-janett-db-1
while getopts "p:s:" opt; do
  case "$opt" in
    p) PROJECT=$OPTARG ;;
    s) SOURCE=$OPTARG ;;
    *) echo "usage: $0 [-p PROJECT] [-s SOURCE_CONTAINER]" >&2; exit 2 ;;
  esac
done

echo "Importing into Compose project: $PROJECT (source container: $SOURCE)" >&2
if ! docker compose -p "$PROJECT" ps --status running --services api | grep -qx api; then
  echo "error: the api service of project $PROJECT isn't running" >&2
  exit 1
fi

# One REPEATABLE READ snapshot holds the rows and the manifest, so the manifest always matches the rows.
read -r -d '' QUERY <<'SQL' || true
begin isolation level repeatable read read only;
with e as (
  select r.requirement_id, r.revision, r.text, r.context, r.level, r.status, r.pdu_types, r.fields,
         (n.requirement_id is not null) as not_checkable, n.reason as not_checkable_reason
  from requirements_current r
  left join not_checkable n on n.requirement_id = r.requirement_id
  where r.duplicate_of is null
)
select line from (
  select 0 as part, requirement_id, revision, row_to_json(e)::text as line from e
  union all
  select 1, null, null, json_build_object(
    'manifest', true,
    'count', count(*),
    'sha256', encode(sha256(convert_to(coalesce(string_agg(
      requirement_id || E'\t' || revision || E'\t' || text || E'\n', ''
      order by requirement_id collate "C", revision), ''), 'UTF8')), 'hex'))::text
  from e
) lines
order by part, requirement_id collate "C", revision;
commit;
SQL

docker exec -i -e PGCLIENTENCODING=UTF8 "$SOURCE" psql -X -q -v ON_ERROR_STOP=1 -At -U postgres <<<"$QUERY" \
  | docker compose -p "$PROJECT" exec -T api janett import-requirements -
