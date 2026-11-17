import json

from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import skills, skills_views
from tests.ui.test_callbacks import FakeClient, text_of

ROWS = [
    {"name": "uc1-skill", "version": 1, "status": "approved", "skill": {"covers": ["UC1.1", "UC1.2"]}},
    {"name": "uc1-skill", "version": 2, "status": "draft", "skill": {"covers": ["UC1.1"]}},
]


REQUIREMENTS = [{"id": "UC1.1", "title": "Protocol version"}, {"id": "UC1.2", "title": "Exercise ID"}]


def test_skills_view_lists_versions_with_readable_cover_chips():
    view = skills_views.skills_view(ROWS, REQUIREMENTS, "uc1-skill:2")
    text = text_of(view)
    for expected in ("uc1-skill", "UC1.1", "Protocol version", "UC1.2", "Exercise ID", "Approved", "Draft"):
        assert expected in text
    cards = view.children
    assert [c.id["skill"] for c in cards] == ["uc1-skill:2", "uc1-skill:1"]  # newest version first
    assert [c.className.count("ring-violet-500") for c in cards] == [1, 0]  # only the selected card has the ring


def test_skills_view_empty():
    assert skills_views.NO_SKILLS in text_of(skills_views.skills_view([], [], None))


def test_row_id_round_trips():
    assert skills_views.parse_row_id(skills_views.row_id("a:b", 3)) == ("a:b", 3)


def test_save_returns_new_version():
    client = FakeClient(save_skill={"name": "s", "version": 3})
    result, alert = skills.save(client, "s", "text")
    assert result == {"name": "s", "version": 3} and alert is None
    assert client.calls == [("save_skill", ("s", "text"))]


def test_save_422_becomes_alert():
    client = FakeClient(save_skill=ApiError(422, "frontmatter name 'x' does not match 's'"))
    result, alert = skills.save(client, "s", "text")
    assert result is None
    assert "does not match" in text_of(alert)


def test_action_conflict_becomes_alert():
    client = FakeClient(skill_action=ApiError(409, "cannot approve a draft"))
    result, alert = skills.run_action(client, "approve", "s", 1)
    assert result is None and "cannot approve" in text_of(alert)


def test_action_buttons_disabled():
    def enabled(status):
        return {k for k, off in skills.action_buttons_disabled(status).items() if not off}

    assert enabled("draft") == {"review"}
    assert enabled("reviewed") == {"approve"}
    assert enabled("approved") == {"retire"}
    assert enabled("retired") == set()
    assert enabled(None) == set()


def test_frontmatter_name():
    assert skills.frontmatter_name("---\nname: uc1-skill\ndescription: x\n---\nbody") == "uc1-skill"
    assert skills.frontmatter_name("no frontmatter") is None


def test_layout_has_note_and_buttons():
    client = FakeClient(skills=ROWS, requirements=REQUIREMENTS)
    text = text_of(skills.layout(client))
    for label in ("Save as new version", "Review", "Approve", "Retire", skills.COVERAGE_NOTE):
        assert label in text
    assert json.loads(text)  # serializes
