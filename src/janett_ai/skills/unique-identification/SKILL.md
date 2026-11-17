---
name: unique-identification
description: Checks that simulation addresses and entity IDs are unique across senders (use-case group 2).
covers: [UC2.1, UC2.2]
tools: [list_requirements, capture_summary, query_packets, search_spec, propose_rule, trial_run, finish]
rule_kinds: [uniqueness, field]
---
# Unique identification

## Method

1. Call `capture_summary` and `query_packets` to see which sources send which IDs.
2. Propose one narrow rule with `propose_rule`. Cite the target requirement.
3. Call `trial_run` on the rule. If it fails on packets that look correct, refine the rule and trial-run it again.
4. Refine until the target requirement is checked, then call `finish`.

## Hints

Use the hint for the target requirement.

- A `uniqueness` rule groups records by `key` and counts the distinct `distinct` values in each group. `distinct` takes one field. A group fails when it holds more than `max_distinct` values (default 1).
- UC2.1: `key` is `entity_site` and `entity_app`, with `distinct` `src`. Two sources that share a site and application pair fail.
- UC2.2: `key` is `entity_site`, `entity_app`, and `entity_number`, with `distinct` `src`. Two sources that share a full entity ID fail.
- Entity ID fields exist for Entity State PDUs only. Set `applies_to` to `[1]`.

## Example uniqueness rule

```json
{"id": "AI-UC2.1-address", "title": "Each site and application pair has one source", "cites": ["UC2.1"], "applies_to": [1], "kind": "uniqueness", "params": {"key": ["entity_site", "entity_app"], "distinct": "src"}}
```

## Example field rule

```json
{"id": "AI-UC2.1-site", "title": "Site number is not 0", "cites": ["UC2.1"], "applies_to": [1], "kind": "field", "params": {"field": "entity_site", "op": "ne", "value": 0}}
```

## Citations

Back each rule with the DIS standard. Call `search_spec` and pick the passage that states the requirement. Pass `citations` to `propose_rule` beside `rule`: each names a passage's `chunk_id`, such as `p42#3`, and a `quote` copied exactly from that passage's text. Code checks every quote. While the DIS standard is indexed, `propose_rule` rejects a rule with no quote that matches, and a finding whose rule cites nothing that checks out is inconclusive.

## Findings

Every finding must name a rule that you trial-ran and that failed. Cite its requirement and give its failing packets. Do not report a finding without a failing trial run.
