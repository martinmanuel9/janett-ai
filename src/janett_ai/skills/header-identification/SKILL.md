---
name: header-identification
description: Checks DIS PDU headers for protocol version, exercise ID, type and family, length, and status bits (use-case group 1).
covers: [UC1.1, UC1.2, UC1.3, UC1.4, UC1.5]
tools: [list_requirements, capture_summary, query_packets, search_spec, propose_rule, trial_run, finish]
rule_kinds: [field, cross_field]
---
# Header identification

## Method

1. Call `capture_summary` and `query_packets` to see the header values in the capture.
2. Propose one narrow rule with `propose_rule`. Cite one requirement.
3. Call `trial_run` on the rule. If it fails on packets that look correct, refine the rule and trial-run it again.
4. Repeat for each requirement you suspect. Then call `finish`.

## Hints

- UC1.1: `protocol_version` must be 7. To check that one entity keeps one version, use a `uniqueness` rule keyed on the entity ID fields.
- UC1.2: `exercise_id` must not be 0 and must match across the capture.
- UC1.3: `cross_field` with `left` `protocol_family` and `right` `expected_family`.
- UC1.4: `cross_field` with `left` `length` and `right` `datagram_length`.
- UC1.5: `field` rules on `status_tei`, `status_lvc`, and `status_cei`. TEI and CEI are 0 or 1. LVC is 0 to 3.

## Example field rule

```json
{"id": "AI-UC1.2-exercise", "title": "Exercise ID is not 0", "cites": ["UC1.2"], "applies_to": null, "kind": "field", "params": {"field": "exercise_id", "op": "ne", "value": 0}}
```

## Example cross_field rule

```json
{"id": "AI-UC1.4-length", "title": "Declared length matches the datagram", "cites": ["UC1.4"], "applies_to": null, "kind": "cross_field", "params": {"left": "length", "right": "datagram_length"}}
```

## Findings

Every finding must name a rule that you trial-ran and that failed. Cite its requirement and give its failing packets. Do not report a finding without a failing trial run.
