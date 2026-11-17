import pytest

from janett_ai.core.agent.tools import AgentContext
from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import Scenario, generate
from janett_ai.core.records import capture_records
from janett_ai.core.requirements import load_requirements
from janett_ai.core.skills import load_builtin_skills
from janett_ai.core.store import Store


@pytest.fixture
def planted():
    return generate(Scenario(faults=["bad_length"]))[1]


@pytest.fixture
def ctx(tmp_path):
    """An agent context over a generated `bad_length` capture, targeting UC1.4."""
    skill = next(s for s in load_builtin_skills() if s.name == "header-identification")
    req = next(r for r in load_requirements() if r.id == "UC1.4")
    pcap, _ = generate(Scenario(faults=["bad_length"]))
    records, non_dis = capture_records(read_pcap(pcap))
    store = Store(tmp_path / "t.db")
    yield AgentContext(store=store, capture_id=1, records=records, non_dis=non_dis, requirement=req, skill=skill)
    store.close()


@pytest.fixture
def ctx6(tmp_path):
    """An agent context over the IP6.2 hello world capture, targeting IP6.2."""
    from janett_ai.core.ipv6.csv_import import ipv6_csv_records
    from janett_ai.core.ipv6.generate import ipv6_hello_world

    skill = next(s for s in load_builtin_skills() if s.name == "ipv6-header-check")
    req = next(r for r in load_requirements("ipv6") if r.id == "IP6.2")
    _, data, _ = ipv6_hello_world("IP6.2")
    records, _ = ipv6_csv_records(data)
    store = Store(tmp_path / "t.db")
    yield AgentContext(
        store=store, capture_id=1, records=records, non_dis=0, requirement=req, skill=skill, protocol="ipv6"
    )
    store.close()
