from janett_ai.core.requirements import load_requirements


def test_requirements_load():
    reqs = load_requirements("dis")
    assert len(reqs) == 8
    assert len(load_requirements()) == 13
    by_id = {r.id: r for r in reqs}
    assert by_id["UC2.3"].drafting == "later"
    assert by_id["UC1.5"].drafting == "now"


def test_fields_are_record_fields():
    from janett_ai.core.records import FIELDS

    for r in load_requirements("dis"):
        assert r.fields[:2] == ["index", "src"]
        assert set(r.fields) <= set(FIELDS)


def test_hello_world_faults_match_requirements():
    from janett_ai.core.generate import FAULTS

    for r in load_requirements("dis"):
        assert r.hello_world is None or FAULTS[r.hello_world] == r.id
    assert [r.id for r in load_requirements("dis") if r.hello_world is None] == ["UC2.3"]


def test_ipv6_requirements() -> None:
    from janett_ai.core.ipv6.fields import IPV6_FIELDS
    from janett_ai.core.ipv6.generate import IPV6_FAULTS

    reqs = load_requirements("ipv6")
    assert [r.id for r in reqs] == ["IP6.1", "IP6.2", "IP6.3", "IP6.4", "IP6.5"]
    for r in reqs:
        assert (r.protocol, r.group, r.drafting) == ("ipv6", 8, "now")
        assert r.fields[:2] == ["index", "src"]
        assert set(r.fields) <= set(IPV6_FIELDS)
        assert IPV6_FAULTS[r.hello_world] == r.id
    assert all(r.protocol == "dis" for r in load_requirements("dis"))
