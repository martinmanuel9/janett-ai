from janett_ai.core.requirements import load_requirements


def test_requirements_load():
    reqs = load_requirements()
    assert len(reqs) == 8
    by_id = {r.id: r for r in reqs}
    assert by_id["UC2.3"].drafting == "later"
    assert by_id["UC1.5"].drafting == "now"
