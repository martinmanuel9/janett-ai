"""Generate demo captures of Entity State traffic with planted violations.

The planted violations are the ground truth that `score` compares rule verdicts with.
"""

import random
from calendar import timegm
from dataclasses import dataclass

from opendis.dis7 import EntityStatePdu
from pydantic import BaseModel, Field, field_validator, model_validator

from janett_ai.core.capture import Datagram, read_pcap, write_pcap
from janett_ai.core.dis.codec import encode
from janett_ai.core.requirements import load_requirements

FAULTS: dict[str, str] = {
    "wrong_version": "UC1.1",
    "version_flip": "UC1.1",
    "exercise_zero": "UC1.2",
    "family_mismatch": "UC1.3",
    "bad_length": "UC1.4",
    "lvc_inconsistent": "UC1.5",
    "duplicate_site_app": "UC2.1",
    "duplicate_entity": "UC2.2",
}

# Fewest original entities that each fault needs.
_MIN_ENTITIES = {"wrong_version": 3, "duplicate_entity": 2}

BASE_TS_NS = timegm((2026, 1, 1, 0, 0, 0)) * 1_000_000_000
DESTINATION = "239.1.2.3:3000"
_SITE = 1
_PORT = 3000
_LVC_LIVE = 1
_LVC_CONSTRUCTIVE = 3
_BAD_VERSION = 6
_EXTRA_ENTITY_NUMBER = 99
_STATUS_OFFSET = 10
_ENTITY_STATE_FAMILY = 1


class Scenario(BaseModel):
    """What to generate. The same `seed` gives the same bytes."""

    entities: int = Field(4, ge=1, le=200)
    seconds: int = Field(10, ge=1)
    rate_hz: int = Field(1, ge=1, le=1000)
    exercise_id: int = Field(1, ge=1, le=255)
    faults: list[str] = []
    seed: int = 0

    @field_validator("faults")
    @classmethod
    def _known_faults(cls, v: list[str]) -> list[str]:
        unknown = [f for f in v if f not in FAULTS]
        if unknown:
            raise ValueError(f"unknown faults {unknown}; valid faults are {sorted(FAULTS)}")
        return v

    @model_validator(mode="after")
    def _enough_traffic(self) -> "Scenario":
        for fault in self.faults:
            if self.entities < _MIN_ENTITIES.get(fault, 1):
                raise ValueError(f"fault {fault!r} needs at least {_MIN_ENTITIES[fault]} entities")
        if "version_flip" in self.faults and self.seconds * self.rate_hz < 2:
            raise ValueError("fault 'version_flip' needs at least 2 PDUs per entity")
        if "lvc_inconsistent" in self.faults and self.seconds * self.rate_hz < 2:
            raise ValueError("fault 'lvc_inconsistent' needs at least 2 PDUs per entity")
        return self


class PlantedFault(BaseModel):
    """A fault that the generator planted. `packets` are indexes in the capture."""

    fault: str
    requirement: str
    packets: list[int]


@dataclass
class _Pdu:
    ts_ns: int
    src: str
    data: bytearray
    entity: int  # entity number within the original senders, or 0 for an extra sender
    seq: int  # position within the sender
    order: int = 0


def _build(exercise_id: int, app: int, number: int, rng: random.Random, version: int = 7) -> bytearray:
    pdu = EntityStatePdu()
    pdu.protocolVersion = version
    pdu.exerciseID = exercise_id
    pdu.pduStatus = _LVC_LIVE << 1
    pdu.entityID.simulationAddress.site = _SITE
    pdu.entityID.simulationAddress.application = app
    pdu.entityID.entityNumber = number
    pdu.entityType.entityKind = 1
    pdu.entityType.domain = 2
    pdu.entityType.country = 225
    pdu.entityType.category = 1
    pdu.entityLocation.x = 1_000_000.0 + rng.uniform(-5000, 5000)
    pdu.entityLocation.y = -4_000_000.0 + rng.uniform(-5000, 5000)
    pdu.entityLocation.z = 4_500_000.0 + rng.uniform(-5000, 5000)
    return bytearray(encode(pdu))


def _sender(
    pdus: list[_Pdu], s: Scenario, rng: random.Random, ip: int, app: int, number: int, entity: int, start_ns: int
) -> None:
    period_ns = 1_000_000_000 // s.rate_hz
    for k in range(s.seconds * s.rate_hz):
        pdus.append(
            _Pdu(
                ts_ns=start_ns + k * period_ns,
                src=f"10.0.0.{ip}:{_PORT}",
                data=_build(s.exercise_id, app, number, rng),
                entity=entity,
                seq=k,
            )
        )


def _of(pdus: list[_Pdu], entity: int) -> list[_Pdu]:
    return [p for p in pdus if p.entity == entity]


def generate(s: Scenario) -> tuple[bytes, list[PlantedFault]]:
    """Builds a pcap of Entity State traffic with the faults in `s` planted.

    Returns the pcap bytes and the ground truth, one `PlantedFault` per fault.
    """
    rng = random.Random(s.seed)
    pdus: list[_Pdu] = []
    for n in range(1, s.entities + 1):
        _sender(pdus, s, rng, ip=n, app=n, number=1, entity=n, start_ns=BASE_TS_NS)

    # Extra senders start half a period late, so the originals' records come first.
    late_ns = BASE_TS_NS + 500_000_000 // s.rate_hz
    targets: dict[str, list[_Pdu]] = {}
    extra_ip = s.entities
    for fault in s.faults:
        before = len(pdus)
        match fault:
            case "wrong_version":
                targets[fault] = _of(pdus, 3)
                for p in targets[fault]:
                    p.data[0] = _BAD_VERSION
            case "version_flip":
                p = rng.choice(_of(pdus, 1)[1:])
                p.data[0] = _BAD_VERSION
                targets[fault] = [p]
            case "exercise_zero":
                p = rng.choice(_of(pdus, 1))
                p.data[1] = 0
                targets[fault] = [p]
            case "family_mismatch":
                p = rng.choice(_of(pdus, 1))
                p.data[3] = _ENTITY_STATE_FAMILY + 1
                targets[fault] = [p]
            case "bad_length":
                p = rng.choice(_of(pdus, 1))
                declared = int.from_bytes(p.data[8:10], "big") + 8
                p.data[8:10] = declared.to_bytes(2, "big")
                targets[fault] = [p]
            case "lvc_inconsistent":
                later = _of(pdus, 1)[1:]
                chosen = rng.sample(later, k=rng.randint(1, len(later)))
                for p in chosen:
                    p.data[_STATUS_OFFSET] = (p.data[_STATUS_OFFSET] & ~0b110) | (_LVC_CONSTRUCTIVE << 1)
                targets[fault] = chosen
            case "duplicate_site_app":
                extra_ip += 1
                _sender(pdus, s, rng, extra_ip, app=1, number=_EXTRA_ENTITY_NUMBER, entity=0, start_ns=late_ns)
                targets[fault] = pdus[before:]
            case "duplicate_entity":
                extra_ip += 1
                _sender(pdus, s, rng, extra_ip, app=2, number=1, entity=0, start_ns=late_ns)
                targets[fault] = pdus[before:]

    # Stable sort keeps generation order for equal timestamps.
    for position, p in enumerate(sorted(pdus, key=lambda p: p.ts_ns)):
        p.order = position
    ordered = sorted(pdus, key=lambda p: p.order)
    datagrams = [Datagram(p.order, p.ts_ns, p.src, DESTINATION, bytes(p.data)) for p in ordered]
    planted = [
        PlantedFault(fault=f, requirement=FAULTS[f], packets=sorted(p.order for p in targets[f])) for f in s.faults
    ]
    return write_pcap(datagrams), planted


_HELLO_PACKETS = range(10, 16)
_HELLO_SEED = 1


def hello_world(requirement_id: str) -> tuple[Scenario, bytes, list[PlantedFault]]:
    """Builds the smallest scenario that plants the fault for `requirement_id`.

    The scenario runs at 1 Hz for the fewest seconds that give 10 to 15 DIS packets,
    uses the fewest entities that the fault needs, and has a fixed seed.

    Returns the scenario, the pcap bytes, and the ground truth.

    Raises:
        ValueError: If the requirement has no hello world.
    """
    by_id = {r.id: r for r in load_requirements("dis")}
    if requirement_id not in by_id:
        raise ValueError(f"unknown requirement {requirement_id!r}")
    fault = by_id[requirement_id].hello_world
    if fault is None:
        raise ValueError(f"{requirement_id} has no hello world yet.")
    entities = max(2, _MIN_ENTITIES.get(fault, 2))
    for seconds in range(2, 31):
        scenario = Scenario(entities=entities, seconds=seconds, rate_hz=1, faults=[fault], seed=_HELLO_SEED)
        pcap, planted = generate(scenario)
        if len(read_pcap(pcap).datagrams) in _HELLO_PACKETS:
            return scenario, pcap, planted
    raise ValueError(f"no hello world of 10 to 15 packets for {requirement_id}")
