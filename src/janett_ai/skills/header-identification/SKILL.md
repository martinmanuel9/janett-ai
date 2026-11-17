---
name: header-identification
description: Checks DIS PDU headers for protocol version, exercise ID, type and family, length, and status bits (use-case group 1).
covers: [UC1.1, UC1.2, UC1.3, UC1.4, UC1.5]
tools: [list_requirements, capture_summary, query_packets, search_spec, propose_rule, trial_run, finish]
rule_kinds: [field, cross_field, uniqueness]
---
# Header identification

## Method

1. Call `capture_summary` and `query_packets` to see the header values in the capture.
2. Propose one narrow rule with `propose_rule`. Cite the target requirement.
3. Call `trial_run` on the rule. If it fails on packets that look correct, refine the rule and trial-run it again.
4. Refine until the target requirement is checked, then call `finish`.

## Hints

Use the hint for the target requirement.

- UC1.1: a `field` rule with `protocol_version` `eq` 7 catches a wrong version. To check that one entity keeps one version, use a `uniqueness` rule with `key` `entity_site`, `entity_app`, `entity_number`, `distinct` `protocol_version`, and `applies_to` `[1]`.
- UC1.2: `field` rule with `exercise_id` `ne` 0.
- UC1.3: `cross_field` with `left` `protocol_family` and `right` `expected_family`.
- UC1.4: `cross_field` with `left` `length` and `right` `datagram_length`.
- UC1.5: the status bits always hold valid values, so a range rule never fails. Check consistency instead: a `uniqueness` rule with `key` `entity_site`, `entity_app`, `entity_number`, `distinct` `status_lvc`, and `applies_to` `[1]`. An entity that changes its LVC value fails.

## Example field rule

```json
{"id": "AI-UC1.2-exercise", "title": "Exercise ID is not 0", "cites": ["UC1.2"], "applies_to": null, "kind": "field", "params": {"field": "exercise_id", "op": "ne", "value": 0}}
```

## Example cross_field rule

```json
{"id": "AI-UC1.4-length", "title": "Declared length matches the datagram", "cites": ["UC1.4"], "applies_to": null, "kind": "cross_field", "params": {"left": "length", "right": "datagram_length"}}
```

## Example uniqueness rule

```json
{"id": "AI-UC1.5-lvc", "title": "Each entity keeps one LVC indicator", "cites": ["UC1.5"], "applies_to": [1], "kind": "uniqueness", "params": {"key": ["entity_site", "entity_app", "entity_number"], "distinct": "status_lvc"}}
```

## Citations

Back each rule with the DIS standard. Call `search_spec` and pick the passage that states the requirement. Pass `citations` to `propose_rule` beside `rule`: each names a passage's `chunk_id`, such as `p42#3`, and a `quote` copied exactly from that passage's text. Code checks every quote. While the DIS standard is indexed, `propose_rule` rejects a rule with no quote that matches, and a finding whose rule cites nothing that checks out is inconclusive.

## Findings

Every finding must name a rule that you trial-ran and that failed. Cite its requirement and give its failing packets. Do not report a finding without a failing trial run.
