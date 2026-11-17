---
name: ipv6-header-check
description: Checks IPv6 base headers for version, field widths, source address, payload length, and next header (use-case group 8).
covers: [IP6.1, IP6.2, IP6.3, IP6.4, IP6.5]
tools: [list_requirements, capture_summary, query_packets, search_spec, propose_rule, trial_run, finish]
rule_kinds: [field, cross_field]
---
# IPv6 header check

## Method

1. Call `capture_summary` and `query_packets` to see the header values in the capture.
2. Propose one narrow rule with `propose_rule`. Cite the target requirement.
3. Call `trial_run` on the rule. If it fails on packets that look correct, refine the rule and trial-run it again.
4. Refine until the target requirement is checked, then call `finish`.

Call `search_spec` to read RFC 8200 or RFC 4291. Each passage has a `source`, its RFC and section, such as `RFC 8200 §3`.

## Derived fields

Three fields are computed from the packet. Use them instead of parsing addresses or headers yourself.

- `src_is_multicast`: 1 when the source address starts with `ff00::/8`, else 0.
- `final_next_header`: the Next Header value after the last extension header.
- `upper_protocol`: the upper-layer protocol number, inferred from the payload.

## Missing values

A field is `None` when the capture can't show it. For example, a capture cut short by its snap length has no `captured_payload_length` or `upper_protocol`, and a fragment of a larger datagram has no `upper_protocol`. A missing field is never a pass. The evaluator counts such a packet as not evaluated. Don't report it as a failure, and don't report it as conforming.

## Hints

Use the hint for the target requirement.

- IP6.1: `field` rule with `version` `eq` 6.
- IP6.2: one `field` rule per field, because a rule checks one field. Use `range` `[0, 255]` for `traffic_class` and `hop_limit`, and `[0, 1048575]` for `flow_label`.
- IP6.3: `field` rule with `src_is_multicast` `eq` 0.
- IP6.4: `cross_field` with `left` `payload_length` and `right` `captured_payload_length`.
- IP6.5: `cross_field` with `left` `final_next_header` and `right` `upper_protocol`.

Omit `applies_to`. It applies to PDU types, and IPv6 has none.

## Example field rule

```json
{"id": "AI-IP6.2-hop-limit", "title": "Hop limit is 0 to 255", "cites": ["IP6.2"], "applies_to": null, "kind": "field", "protocol": "ipv6", "params": {"field": "hop_limit", "op": "range", "value": [0, 255]}}
```

## Example cross_field rule

```json
{"id": "AI-IP6.5-next-header", "title": "Next header matches the upper-layer protocol", "cites": ["IP6.5"], "applies_to": null, "kind": "cross_field", "protocol": "ipv6", "params": {"left": "final_next_header", "right": "upper_protocol"}}
```

## Citations

Back each rule with the IPv6 RFCs. Call `search_spec` and pick the passage that states the requirement. Pass `citations` to `propose_rule` beside `rule`: each names a passage's `chunk_id`, such as `8200 §3#2`, and a `quote` copied exactly from that passage's text. Code checks every quote. While the IPv6 RFCs are indexed, `propose_rule` rejects a rule with no quote that matches, and a finding whose rule cites nothing that checks out is inconclusive.

## Findings

Every finding must name a rule that you trial-ran and that failed. Cite its requirement and give its failing packets. Do not report a finding without a failing trial run.
