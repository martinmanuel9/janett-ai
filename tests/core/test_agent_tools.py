import json

import pytest

from janett_ai.core.agent.tools import SUMMARY_CHARS, TOOL_SPECS, UNREPORTED, call_tool, fit_prose, tools_for
from janett_ai.core.ipv6.fields import IPV6_FIELDS
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.model import load_seed_rules, rule_json_schema
from janett_ai.core.skills import AGENT_TOOLS, PLATFORM_TOOLS, load_builtin_skills
from janett_ai.core.spec import index_rfcs
from janett_ai.core.standard import StandardRequirement

SKILL = next(s for s in load_builtin_skills() if s.name == "header-identification")
REQ = next(r for r in load_requirements() if r.id == "UC1.4")
SEED = next(r for r in load_seed_rules() if r.id == "SEED-LENGTH")


def _draft(rule_id="AI-test-length", **over):
    rule = {
        "id": rule_id,
        "title": "Length matches",
        "cites": ["UC1.4"],
        "applies_to": SEED.applies_to,
        "kind": SEED.kind,
        "params": SEED.params.model_dump(),
    }
    return {**rule, **over}


def test_every_tool_has_a_spec_with_required():
    assert set(TOOL_SPECS) == set(AGENT_TOOLS) | set(PLATFORM_TOOLS)
    assert all("required" in s.parameters for s in TOOL_SPECS.values())
    assert [s.name for s in tools_for(SKILL, "dis")] == [*SKILL.tools, *PLATFORM_TOOLS]


def test_capture_summary_counts(ctx):
    out = call_tool(ctx, "capture_summary", {})
    assert out["dis_packets"] == len(ctx.records)
    assert sum(out["pdu_types"].values()) == len(ctx.records)


def test_list_requirements_labels_the_target(ctx):
    out = call_tool(ctx, "list_requirements", {})
    assert out["target"]["id"] == "UC1.4" and out["target"]["text"] == REQ.text
    assert [r["id"] for r in out["context"]] == [c for c in SKILL.covers if c != "UC1.4"]
    assert "UC1.4" in out["note"]


def test_query_packets_filters_and_limits(ctx):
    out = call_tool(ctx, "query_packets", {"where": [{"field": "pdu_type", "op": "eq", "value": 1}], "limit": 5})
    assert out["matched"] >= 5
    assert len(out["rows"]) == 5
    assert all("index" in row for row in out["rows"])


def test_query_packets_unknown_field_is_error(ctx):
    out = call_tool(ctx, "query_packets", {"where": [{"field": "nope", "op": "eq", "value": 1}]})
    assert "unknown field" in out["error"]


def test_search_spec_without_spec(ctx):
    out = call_tool(ctx, "search_spec", {"query": "length"})
    assert out["passages"] == []
    assert "isn't mounted" in out["note"]


@pytest.mark.parametrize("cites", [[], ["UC1.4"], ["UC1.4", "UC1.2"]])
def test_propose_rule_saves_draft_citing_the_target(ctx, cites):
    out = call_tool(ctx, "propose_rule", {"rule": _draft(id="test-length", cites=cites)})
    assert out["rule_id"].startswith("AI-")
    saved = [r for r in ctx.store.rules("draft") if r.id == out["rule_id"]]
    assert saved[0].cites == ["UC1.4"]


@pytest.mark.parametrize("cites", [["UC1.2"], ["UC9.9"], ["p59#2"]])
def test_propose_rule_off_target_is_error(ctx, cites):
    out = call_tool(ctx, "propose_rule", {"rule": _draft(cites=cites)})
    assert out == {
        "error": 'This run checks UC1.4, so set cites to ["UC1.4"]. '
        "cites lists requirement IDs; put passage chunk_ids in the citations argument."
    }
    assert ctx.store.rules("draft") == [] and ctx.proposed == {}


def test_propose_same_id_twice_gives_next_version(ctx):
    first = call_tool(ctx, "propose_rule", {"rule": _draft()})
    second = call_tool(ctx, "propose_rule", {"rule": _draft()})
    assert (first["version"], second["version"]) == (1, 2)
    assert ctx.proposed[first["rule_id"]].version == 2


def test_propose_rule_invalid_is_error(ctx):
    assert "invalid rule" in call_tool(ctx, "propose_rule", {"rule": {"id": "x"}})["error"]


def test_propose_rule_wrong_kind_is_error(ctx):
    ctx.skill = SKILL.model_copy(update={"rule_kinds": ["field"]})
    out = call_tool(ctx, "propose_rule", {"rule": _draft()})
    assert "isn't allowed" in out["error"]


def test_trial_run_unknown_rule_is_error(ctx):
    assert "error" in call_tool(ctx, "trial_run", {"rule_id": SEED.id})


def test_trial_run_is_provisional(ctx):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    out = call_tool(ctx, "trial_run", {"rule_id": rule_id})
    assert out["provisional"] is True
    assert out["outcome"] == "fail"
    assert rule_id not in {r.id for r in ctx.store.rules("approved")}


def test_finish_takes_packets_from_trial(ctx, planted):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    trial = call_tool(ctx, "trial_run", {"rule_id": rule_id})
    out = call_tool(ctx, "finish", {"findings": [{"rule_id": rule_id, "explanation": "bad"}], "summary": "done"})
    assert out == {"accepted": 1}
    finding = ctx.findings[0]
    assert finding.packets == trial["packets"] == planted[0].packets
    assert (finding.requirement, finding.rule_id, finding.rule_version, finding.note) == ("UC1.4", rule_id, 1, "bad")
    assert ctx.summary == "done"


def test_finish_allows_empty_findings(ctx):
    assert call_tool(ctx, "finish", {"findings": [], "summary": "clean"}) == {"accepted": 0}
    assert ctx.findings == []


def test_finish_rejects_untrialed_rule(ctx):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    out = call_tool(ctx, "finish", {"findings": [{"rule_id": rule_id, "explanation": "x"}], "summary": ""})
    assert "no failing trial" in out["error"]
    assert ctx.findings is None


def test_finish_rejects_unknown_rule(ctx):
    out = call_tool(ctx, "finish", {"findings": [{"rule_id": "AI-nope", "explanation": "x"}], "summary": ""})
    assert "error" in out


def test_disallowed_tool_is_error(ctx):
    ctx.skill = SKILL.model_copy(update={"tools": [t for t in SKILL.tools if t != "search_spec"]})
    out = call_tool(ctx, "search_spec", {"query": "x"})
    assert out == {"error": "tool search_spec isn't allowed by skill header-identification"}


def test_unknown_tool_is_error(ctx):
    assert "error" in call_tool(ctx, "rm_rf", {})


@pytest.mark.parametrize("name", AGENT_TOOLS)
@pytest.mark.parametrize(
    "args", [{"limit": "x"}, {"rule": 5, "findings": 3, "where": "x", "query": 1}, {}, "str", None]
)
def test_call_tool_never_raises(ctx, name, args):
    assert "error" in call_tool(ctx, name, args) or name in ("list_requirements", "capture_summary", "query_packets")


def test_ipv6_query_packets_rejects_a_dis_field(ctx6):
    out = call_tool(ctx6, "query_packets", {"where": [{"field": "pdu_type", "op": "eq", "value": 1}]})
    assert "unknown field" in out["error"] and "hop_limit" in out["error"]
    out = call_tool(ctx6, "query_packets", {"fields": ["pdu_type"]})
    assert "hop_limit" in out["error"]


def test_ipv6_query_packets_filters_on_ipv6_fields(ctx6):
    out = call_tool(ctx6, "query_packets", {"where": [{"field": "hop_limit", "op": "gt", "value": 255}]})
    assert out["matched"] == 1
    assert set(out["rows"][0]) == set(IPV6_FIELDS)


def test_ipv6_capture_summary(ctx6):
    out = call_tool(ctx6, "capture_summary", {})
    assert out["ipv6_packets"] == len(ctx6.records)
    assert "dis_packets" not in out
    assert sum(out["next_headers"].values()) == len(ctx6.records)
    assert out["multicast_sources"] == 0


def test_ipv6_capture_summary_counts_multicast_sources(ctx6):
    ctx6.records[0] = {**ctx6.records[0], "src_is_multicast": 1}
    ctx6.records[1] = {**ctx6.records[1], "src_is_multicast": None}
    assert call_tool(ctx6, "capture_summary", {})["multicast_sources"] == 1


def test_ipv6_propose_rule_stores_the_protocol(ctx6):
    rule = {
        "id": "AI-hop",
        "title": "Hop limit is 0 to 255",
        "cites": ["IP6.2"],
        "applies_to": None,
        "kind": "field",
        "params": {"field": "hop_limit", "op": "range", "value": [0, 255]},
    }
    out = call_tool(ctx6, "propose_rule", {"rule": rule})
    assert "rule_id" in out, out
    (stored,) = [r for r in ctx6.store.rules() if r.id == out["rule_id"]]
    assert stored.protocol == "ipv6"
    trial = call_tool(ctx6, "trial_run", {"rule_id": out["rule_id"]})
    assert trial["outcome"] == "fail" and trial["failed"] == 1


def test_ipv6_propose_rule_rejects_a_dis_field(ctx6):
    rule = {
        "id": "AI-bad",
        "title": "x",
        "cites": ["IP6.2"],
        "applies_to": None,
        "kind": "field",
        "params": {"field": "pdu_type", "op": "eq", "value": 1},
    }
    assert "unknown field" in call_tool(ctx6, "propose_rule", {"rule": rule})["error"]


def test_ipv6_search_spec_uses_the_rfc_corpus(ctx6):
    index_rfcs(ctx6.store)
    out = call_tool(ctx6, "search_spec", {"query": "Hop Limit"})
    first = out["passages"][0]
    assert set(first) == {"chunk_id", "source", "text"}
    assert first["source"].startswith(("RFC 8200 §", "RFC 4291 §"))
    assert first["text"] == ctx6.store.chunk("ipv6", first["chunk_id"]).text


def test_ipv6_search_spec_before_the_rfcs_are_indexed(ctx6):
    out = call_tool(ctx6, "search_spec", {"query": "Hop Limit"})
    assert out["passages"] == [] and "RFC" in out["note"]


def test_ipv6_list_requirements_shows_ipv6_context(ctx6):
    out = call_tool(ctx6, "list_requirements", {})
    assert [r["id"] for r in out["context"]] == ["IP6.1", "IP6.3", "IP6.4", "IP6.5"]


def test_search_spec_uses_the_context_embedder(ctx6):
    from janett_ai.core.embeddings import HashEmbedder, embed_pending

    index_rfcs(ctx6.store)
    embedder = HashEmbedder()
    embed_pending(ctx6.store, embedder, "ipv6")
    calls = []

    class Spy:
        name, dimension = embedder.name, embedder.dimension

        def embed(self, texts):
            calls.append(texts)
            return embedder.embed(texts)

    ctx6.embedder = Spy()
    assert call_tool(ctx6, "search_spec", {"query": "Hop Limit"})["passages"]
    assert calls == [["Hop Limit"]]


@pytest.mark.parametrize("name", sorted(TOOL_SPECS))
def test_tool_schemas_have_no_references(name):
    """Ollama answers HTTP 500 to a reference that it can't resolve from the top of the schema."""
    text = json.dumps(TOOL_SPECS[name].parameters)
    assert "$ref" not in text and "$defs" not in text


def test_rule_schema_keeps_each_kind_of_params():
    options = rule_json_schema()["properties"]["params"]["anyOf"]
    assert [o["title"] for o in options] == ["FieldParams", "CrossFieldParams", "UniquenessParams"]
    assert all(o["properties"] and o["required"] for o in options)


def test_rule_schema_says_cites_holds_requirement_ids():
    description = rule_json_schema()["properties"]["cites"]["description"]
    assert "requirement IDs" in description and "citations" in description


def _import_standard(store, n):
    store.upsert_standard_requirements(
        [
            StandardRequirement(
                requirement_id=f"S-{i:02d}",
                revision=1,
                text=f"Invented amber gauge sentence {i}.",
                level="shall",
                status="approved",
            )
            for i in range(n)
        ]
    )


def test_search_requirements_tool_caps_k(ctx):
    _import_standard(ctx.store, 14)
    out = call_tool(ctx, "search_requirements", {"query": "amber gauge", "k": 50})
    assert len(out["requirements"]) == 10
    assert {"requirement_id", "revision", "level", "status", "context", "text"} <= set(out["requirements"][0])
    assert len(call_tool(ctx, "search_requirements", {"query": "amber gauge"})["requirements"]) == 5


def test_search_requirements_tool_reports_problems(ctx):
    assert "query" in call_tool(ctx, "search_requirements", {"query": " "})["error"]
    assert "k must" in call_tool(ctx, "search_requirements", {"query": "x", "k": 0})["error"]
    out = call_tool(ctx, "search_requirements", {"query": "amber"})
    assert out["requirements"] == [] and "nothing to search" in out["note"]


def test_platform_tool_always_offered(ctx):
    assert "search_requirements" not in SKILL.tools
    assert "search_requirements" in [s.name for s in tools_for(SKILL, "dis")]
    _import_standard(ctx.store, 1)
    assert "error" not in call_tool(ctx, "search_requirements", {"query": "amber"})


def test_platform_tool_is_for_dis_runs_only(ctx6):
    names = [s.name for s in tools_for(ctx6.skill, "ipv6")]
    assert names == list(ctx6.skill.tools) and "search_requirements" not in names
    _import_standard(ctx6.store, 1)
    assert call_tool(ctx6, "search_requirements", {"query": "amber"}) == {
        "error": "tool search_requirements is for DIS runs only"
    }


CLAUSES = ["The length field counts every octet.", "The version matches the standard in use, such as 7."]


def _trialed(ctx):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    call_tool(ctx, "trial_run", {"rule_id": rule_id})
    return rule_id


def test_finish_with_a_checklist_needs_every_clause(ctx):
    ctx.clauses = CLAUSES
    rule_id = _trialed(ctx)
    out = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": [{"clause": "C1", "rule_id": rule_id}]})
    assert "Not covered: C2 (The version matches the standard in use, such as 7.)" in out["error"]
    assert ctx.findings is None


def test_finish_without_clauses_names_them_all(ctx):
    ctx.clauses = CLAUSES
    out = call_tool(ctx, "finish", {"findings": [], "summary": ""})
    assert "C1 (" in out["error"] and "C2 (" in out["error"]


def test_finish_accepts_a_rule_or_a_reason_per_clause(ctx):
    ctx.clauses = CLAUSES
    rule_id = _trialed(ctx)
    covered = [{"clause": "c1", "rule_id": rule_id}, {"clause": "C2", "reason": "The capture has no version field."}]
    out = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": covered})
    assert out == {"accepted": 0, "clauses": 2, "inconclusive": 1}  # the C1 rule failed its trial
    assert [f.status for f in ctx.findings] == ["inconclusive"]


def test_finish_rejects_an_untrialed_rule_for_a_clause(ctx):
    ctx.clauses = CLAUSES[:1]
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    out = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": [{"clause": "C1", "rule_id": rule_id}]})
    assert "wasn't proposed and trial-run" in out["error"]


def test_finish_rejects_a_blank_reason_and_an_unknown_clause(ctx):
    ctx.clauses = CLAUSES[:1]
    blank = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": [{"clause": "C1", "reason": " "}]})
    assert "give a rule_id you trial-ran or a reason" in blank["error"]
    unknown = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": [{"clause": "C9", "reason": "x"}]})
    assert "there's no clause 'C9'" in unknown["error"]
    assert ctx.findings is None


def test_finish_without_a_checklist_ignores_clauses(ctx):
    assert call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": "anything"}) == {"accepted": 0}


def test_an_unreported_failing_clause_rule_becomes_inconclusive(ctx, planted):
    ctx.clauses = CLAUSES[:1]
    rule_id = _trialed(ctx)
    why = "The standard allows this."
    entry = {"clause": "C1", "rule_id": rule_id, "reason": why}
    out = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": [entry]})
    assert out == {"accepted": 0, "clauses": 1, "inconclusive": 1}
    (finding,) = ctx.findings
    assert (finding.rule_id, finding.status, finding.note) == (rule_id, "inconclusive", why)
    assert finding.packets == planted[0].packets
    assert finding.reason == f"{UNREPORTED} {why}"


def test_a_reported_failing_clause_rule_is_not_added_twice(ctx):
    ctx.clauses = CLAUSES[:1]
    rule_id = _trialed(ctx)
    found = [{"rule_id": rule_id, "explanation": "bad"}]
    out = call_tool(
        ctx, "finish", {"findings": found, "summary": "", "clauses": [{"clause": "C1", "rule_id": rule_id}]}
    )
    assert out == {"accepted": 1, "clauses": 1}
    assert [(f.rule_id, f.note) for f in ctx.findings] == [(rule_id, "bad")]


def test_a_passing_clause_rule_adds_no_finding(ctx):
    ctx.clauses = CLAUSES[:1]
    draft = _draft(params={**SEED.params.model_dump()}, applies_to=[999])
    rule_id = call_tool(ctx, "propose_rule", {"rule": draft})["rule_id"]
    assert call_tool(ctx, "trial_run", {"rule_id": rule_id})["outcome"] != "fail"
    out = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": [{"clause": "C1", "rule_id": rule_id}]})
    assert out == {"accepted": 0, "clauses": 1} and ctx.findings == []


def test_an_unlinked_failing_rule_becomes_inconclusive_too(ctx, planted):
    ctx.clauses = CLAUSES[:1]
    rule_id = _trialed(ctx)
    covered = [{"clause": "C1", "reason": "The standard allows this."}]
    out = call_tool(ctx, "finish", {"findings": [], "summary": "", "clauses": covered})
    assert out == {"accepted": 0, "clauses": 1, "inconclusive": 1}
    (finding,) = ctx.findings
    assert (finding.rule_id, finding.status, finding.note, finding.reason) == (rule_id, "inconclusive", "", UNREPORTED)
    assert finding.packets == planted[0].packets


def test_without_a_checklist_an_unreported_failure_stays_out(ctx):
    _trialed(ctx)
    assert call_tool(ctx, "finish", {"findings": [], "summary": ""}) == {"accepted": 0}
    assert ctx.findings == []


def test_fit_prose_keeps_short_text():
    assert fit_prose("  Two sentences. Both fit.  ", 50) == "Two sentences. Both fit."


def test_fit_prose_cuts_at_the_last_sentence_that_fits():
    assert fit_prose("One fact. Two facts here. Three facts that run long.", 30) == "One fact. Two facts here."


def test_fit_prose_without_a_sentence_end_cuts_at_a_word():
    assert fit_prose("a long run of words without any stop at all", 20) == "a long run of words…"
    assert len(fit_prose("word " * 50, 20)) <= 20


def test_fit_prose_ignores_dots_inside_numbers():
    assert fit_prose("Version 7.0 is wrong here. More text follows.", 30) == "Version 7.0 is wrong here."


def test_finish_cuts_a_long_summary(ctx):
    call_tool(ctx, "finish", {"findings": [], "summary": "It found nothing. " * 40})
    assert len(ctx.summary) <= SUMMARY_CHARS and ctx.summary.endswith("nothing.")


def test_finish_schema_states_the_prose_limits():
    params = TOOL_SPECS["finish"].parameters["properties"]
    assert params["summary"]["maxLength"] == SUMMARY_CHARS
    assert params["findings"]["items"]["properties"]["explanation"]["maxLength"] == 300
