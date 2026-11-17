from janett_ai.core.requirements import load_requirements


def test_requirements_load():
    reqs = load_requirements()
    assert len(reqs) == 8
    by_id = {r.id: r for r in reqs}
    assert by_id["UC2.3"].drafting == "later"
    assert by_id["UC1.5"].drafting == "now"


def test_fields_are_record_fields():
    from janett_ai.core.records import FIELDS

    for r in load_requirements():
        assert r.fields[:2] == ["index", "src"]
        assert set(r.fields) <= set(FIELDS)


def test_hello_world_faults_match_requirements():
    from janett_ai.core.generate import FAULTS

    for r in load_requirements():
        assert r.hello_world is None or FAULTS[r.hello_world] == r.id
    assert [r.id for r in load_requirements() if r.hello_world is None] == ["UC2.3"]
