import json
import re

import pytest
from pydantic import ValidationError

from janett_ai.core.rules.model import RuleDraft
from janett_ai.core.skills import AGENT_TOOLS, STYLE_LIMIT, Skill, load_builtin_skills, parse_skill, render_skill

_ALL_TOOLS = list(AGENT_TOOLS)


def _skill(**over) -> dict:
    base = {
        "name": "demo",
        "description": "Demo skill.",
        "covers": ["UC1.1"],
        "tools": _ALL_TOOLS,
        "rule_kinds": ["field"],
        "body": "Body text.",
    }
    return {**base, **over}


def _protocol_skills() -> list:
    return [s for s in load_builtin_skills() if s.kind == "protocol"]


def test_builtin_skills_parse():
    skills = {s.name: s for s in _protocol_skills()}
    assert [s.name for s in load_builtin_skills()] == [
        "concise-writing",
        "header-identification",
        "ipv6-header-check",
        "unique-identification",
    ]
    assert list(skills) == ["header-identification", "ipv6-header-check", "unique-identification"]
    assert skills["header-identification"].covers == ["UC1.1", "UC1.2", "UC1.3", "UC1.4", "UC1.5"]
    assert skills["header-identification"].rule_kinds == ["field", "cross_field", "uniqueness"]
    assert skills["unique-identification"].covers == ["UC2.1", "UC2.2"]
    assert skills["unique-identification"].rule_kinds == ["uniqueness", "field"]
    assert skills["ipv6-header-check"].covers == ["IP6.1", "IP6.2", "IP6.3", "IP6.4", "IP6.5"]
    assert skills["ipv6-header-check"].rule_kinds == ["field", "cross_field"]
    assert all(s.tools == _ALL_TOOLS for s in skills.values())


def test_builtin_examples_are_valid_rules():
    for skill in _protocol_skills():
        blocks = re.findall(r"```json\n(.*?)```", skill.body, re.DOTALL)
        drafts = [RuleDraft.model_validate(json.loads(b)) for b in blocks]
        assert {d.kind for d in drafts} == set(skill.rule_kinds)
        assert all(d.kind in skill.rule_kinds for d in drafts)
        assert not any(d.id.startswith("SEED-") for d in drafts)
        assert len(skill.body.splitlines()) < 60


def test_builtin_methods_stay_on_the_target():
    for skill in _protocol_skills():
        assert "Refine until the target requirement is checked, then call `finish`." in skill.body
        assert "Cite the target requirement." in skill.body
        assert "Repeat for each requirement" not in skill.body


def test_round_trip():
    for skill in load_builtin_skills():
        assert parse_skill(render_skill(skill)) == skill


def test_rejects_unknown_tool():
    with pytest.raises(ValidationError, match="unknown tool"):
        Skill(**_skill(tools=[*_ALL_TOOLS, "rm_rf"]))


def test_rejects_unknown_requirement():
    with pytest.raises(ValidationError, match="unknown requirement"):
        Skill(**_skill(covers=["UC9.9"]))


def test_rejects_missing_finish():
    with pytest.raises(ValidationError, match="finish"):
        Skill(**_skill(tools=["list_requirements"]))


@pytest.mark.parametrize("missing", ["propose_rule", "trial_run"])
def test_rejects_finish_without_rule_tools(missing):
    with pytest.raises(ValidationError, match="propose_rule and trial_run"):
        Skill(**_skill(tools=[t for t in _ALL_TOOLS if t != missing]))


def test_rejects_empty_covers():
    with pytest.raises(ValidationError):
        Skill(**_skill(covers=[]))


def test_rejects_bad_name():
    with pytest.raises(ValidationError):
        Skill(**_skill(name="Bad Name"))


def test_rejects_missing_frontmatter():
    with pytest.raises(ValueError, match="frontmatter"):
        parse_skill("no frontmatter here")


def test_rejects_unterminated_or_invalid_frontmatter():
    with pytest.raises(ValueError, match="frontmatter"):
        parse_skill("---\nname: x\nbody without end")
    with pytest.raises(ValueError, match="frontmatter"):
        parse_skill("---\n: [unbalanced\n---\nbody")
    with pytest.raises(ValueError, match="mapping"):
        parse_skill("---\n- a list\n---\nbody")
    with pytest.raises(ValueError, match="covers"):
        parse_skill("---\nname: demo\ndescription: d\ncovers: [UC9.9]\ntools: [finish]\nrule_kinds: [field]\n---\nb")


def test_ipv6_skill_is_seeded_approved_and_covers_ip6_requirements(store):
    for requirement_id in ("IP6.1", "IP6.2", "IP6.3", "IP6.4", "IP6.5"):
        skill, version = store.approved_skill_for(requirement_id)
        assert (skill.name, version) == ("ipv6-header-check", 1)
    assert store.approved_skill_for("UC1.4")[0].name == "header-identification"


def test_ipv6_skill_teaches_the_derived_fields_and_missing_values():
    skill = next(s for s in load_builtin_skills() if s.name == "ipv6-header-check")
    for term in ("src_is_multicast", "final_next_header", "upper_protocol", "never a pass"):
        assert term in skill.body


def test_skill_cannot_list_platform_tool():
    with pytest.raises(ValidationError, match="platform tool"):
        Skill(**_skill(tools=[*_ALL_TOOLS, "search_requirements"]))


STYLE_TEXT = "---\nname: terse\nkind: style\ndescription: Short answers.\n---\n# Style\n\n- Be brief.\n"


def test_style_skill_parses_without_covers_or_tools():
    skill = parse_skill(STYLE_TEXT)
    assert (skill.kind, skill.covers, skill.tools, skill.rule_kinds) == ("style", [], [], [])
    assert render_skill(skill) == STYLE_TEXT


def test_protocol_skill_text_has_no_kind_key():
    skill = next(s for s in load_builtin_skills() if s.name == "header-identification")
    assert "kind:" not in render_skill(skill)


def test_style_skill_refuses_covers():
    with pytest.raises(ValueError, match="no covers, tools, or rule_kinds"):
        parse_skill(STYLE_TEXT.replace("kind: style\n", "kind: style\ncovers: [UC1.1]\n"))


def test_style_skill_body_has_a_limit():
    with pytest.raises(ValueError, match=f"at most {STYLE_LIMIT} characters"):
        parse_skill(STYLE_TEXT + "x" * STYLE_LIMIT)


def test_protocol_skill_still_needs_covers():
    text = "---\nname: p\ndescription: d\ntools: [propose_rule, trial_run, finish]\nrule_kinds: [field]\n---\nBody\n"
    with pytest.raises(ValueError, match="covers must name at least one requirement"):
        parse_skill(text)


def test_builtin_style_skill_fits_its_limit():
    style = next(s for s in load_builtin_skills() if s.kind == "style")
    assert style.name == "concise-writing" and len(style.body) <= STYLE_LIMIT
    assert "simply" in style.body and "Copy quotes exactly" in style.body
