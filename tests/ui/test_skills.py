import json

from janett_ai.ui import skills
from janett_ai.ui.client import ApiError
from tests.ui.test_callbacks import FakeClient, text_of

ROWS = [
    {"name": "uc1-skill", "version": 1, "status": "approved", "skill": {"covers": ["UC1.1", "UC1.2"]}},
    {"name": "uc1-skill", "version": 2, "status": "draft", "skill": {"covers": ["UC1.1"]}},
]


def test_skills_table_columns_and_rows():
    table = skills.skills_table(ROWS)
    assert [c["id"] for c in table.columns] == ["name", "version", "status", "covers"]
    assert table.data[0] == {
        "id": "uc1-skill:1",
        "name": "uc1-skill",
        "version": 1,
        "status": "approved",
        "covers": "UC1.1, UC1.2",
    }
    assert table.row_selectable == "single"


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


def test_selected_id_and_index_of():
    data = skills.table_rows(ROWS)
    assert skills.selected_id(data, [1]) == "uc1-skill:2"
    assert skills.selected_id(data, []) is None
    assert skills.index_of(data, "uc1-skill:2") == [1]
    assert skills.index_of(data, "gone:1") == []


def test_frontmatter_name():
    assert skills.frontmatter_name("---\nname: uc1-skill\ndescription: x\n---\nbody") == "uc1-skill"
    assert skills.frontmatter_name("no frontmatter") is None


def test_layout_has_note_and_buttons():
    text = text_of(skills.layout())
    for label in ("Save as new version", "Review", "Approve", "Retire", skills.COVERAGE_NOTE):
        assert label in text
    assert json.loads(text)  # serializes
