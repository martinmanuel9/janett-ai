# Copied from dis-janett packages/dis_pack/src/janett_dis/pdu_types.py at 60b5296.
"""The 72 standard DIS PDU types, and whether Janett decodes each one's body.

Janett decodes a type's body only when the open-dis library has a decoder for
it and that decoder passes the decode proof in `tests/test_pdu_types.py`. Every
other standard type is header-only: Janett reads its 12-byte header and leaves
the body alone, because a wrong decode is worse than no decode.

The proof checks, for each type in the library's decoder table:

- Class identity: the class's PDU type number and name match the type.
- Round trip: a default sample and populated samples (1, 2, and 5 elements per
  list, with a distinct non-zero value in each scalar field) encode, decode to
  equal field values, and re-encode to the same bytes.
- Truncation: no truncated sample makes `codec.decode_with_class`, the
  codec's decode step with the type's library class and no registry lookup,
  raise or return neither a PDU nor an error.
- Alignment: every sample is a whole number of 32-bit words.
- Reference length: where `REFERENCE_LENGTHS` has a length for the type, the
  library's PDU with every variable part empty encodes to exactly that length.
- Field types: every scalar field is read with the same kind of value that it's
  written with, and an integer field isn't carried as a float or the reverse.

It can't see two fields of equal total width swapped in both the library's
`serialize` and `parse`, or a wrong layout in a type with no reference length.
A decoded type with no reference length carries the note `NO_LAYOUT_CHECK`.

`HEADER_ONLY` is the corrections table: it holds only the types in the
library's decoder table that fail the proof. A type the library has no decoder
for isn't in it; its `PduType.reason` is `NO_DECODER`. The proof test fails when
a type in `HEADER_ONLY` starts to pass, so a library upgrade that fixes a type
is noticed. `LAYOUT_REJECTS` records the evidence for each type rejected for
its layout.

Every name is the SISO-REF-010 PDU type name (UID 4), including for decoded
types, so users see one naming. A type's family is the library class's default
when the library maps the type to the right class. Otherwise it comes from
`_HAND_FAMILIES`, or is None when the family isn't certain.

`kind_key` gives each standard type one traffic profile kind, decoded or not.
`kind_number` resolves a stored kind, including a library class name stored
before Phase 4f, back to its type number.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from opendis.PduFactory import PduTypeDecoders

NO_DECODER = "The open-dis library has no decoder for this type."
WRONG_PDU = "The open-dis library maps this type to the wrong PDU."
ROUND_TRIP = "The open-dis decoder for this type fails a round trip."
WRONG_LAYOUT = "The open-dis decoder for this type reads the wrong layout."
NO_LAYOUT_CHECK = "No independent layout check exists for this type."


@dataclass(frozen=True)
class PduType:
    """A standard DIS PDU type."""

    number: int  # 1 to 72
    name: str  # the SISO-REF-010 name, such as "Entity State"
    family: int | None  # the expected protocol family, or None when unknown
    decoded: bool  # whether Janett decodes the body
    reason: str  # "" when decoded; otherwise why not, in one sentence
    layout_checked: bool  # decoded, and its length matches a reference length
    note: str  # NO_LAYOUT_CHECK for a decoded type with no reference length; otherwise ""


# Fixed-part lengths in bytes: the PDU with every variable part empty, including
# the 12-byte header. Each is the sum of the field widths that Wireshark's DIS
# dissector reads (epan/dissectors/packet-dis.c, commit
# 93e2d55eed5e9ffceb92792b0ebcd72236915f9c, 2026-11-03), at high or medium
# confidence. Intercom Control (32) is left out: the dissector doesn't read
# its parameter length field, so its 36 is incomplete.
REFERENCE_LENGTHS: Mapping[int, int] = MappingProxyType(
    {
        1: 144,
        2: 96,
        3: 104,
        4: 60,
        11: 28,
        12: 28,
        13: 44,
        14: 40,
        15: 32,
        16: 40,
        17: 40,
        18: 40,
        19: 40,
        20: 40,
        21: 40,
        22: 32,
        23: 28,
        24: 88,
        25: 104,
        26: 32,
        27: 36,
        28: 60,
        29: 32,
        31: 32,
        33: 136,
        41: 32,
        51: 32,
        52: 32,
        53: 48,
        54: 40,
        55: 32,
        56: 44,
        57: 40,
        58: 44,
        59: 40,
        60: 40,
        62: 32,
        67: 72,
    }
)


# The proof was recorded against open-dis 1.1.0a4 (git 4f9f854). Each comment
# names the check that fails, or the evidence for a layout reject.
#
# The proof doesn't exercise optional records that aren't lists: a
# Transmitter's modulation parameters and antenna pattern stay absent in every
# sample, so Transmitter (25) is decoded without proof of those records.
HEADER_ONLY: Mapping[int, str] = MappingProxyType(
    {
        27: WRONG_LAYOUT,  # reference length: 28 bytes against 36; no entity ID or radio ID after the header
        43: WRONG_LAYOUT,  # field types: the 64-bit object appearance, declared an integer, is carried as a float
        56: WRONG_LAYOUT,  # reference length: 48 bytes against 44; an extra 32-bit pad3 after the action ID
        61: WRONG_LAYOUT,  # alignment: 38 bytes, not a multiple of 4; the event type is 16 bits
        6: WRONG_PDU,  # class: the table maps it to the Collision-Elastic class
        7: ROUND_TRIP,  # populated: parse builds an undefined name for each supply
        29: ROUND_TRIP,  # populated: parse builds an undefined name, and no list element type exists
        31: ROUND_TRIP,  # populated: parse builds an undefined name, and no data element type exists
        32: ROUND_TRIP,  # default: a default-built PDU fails to encode
        33: ROUND_TRIP,  # populated: a silent entity system's appearance list has no element type
        40: ROUND_TRIP,  # populated: serialize and parse can't handle missing PDU sequence numbers
        41: WRONG_PDU,  # class: the table maps it to the Point Object State class
        44: ROUND_TRIP,  # default: the class fails to construct
        63: WRONG_PDU,  # class: the table maps it to the Record Query-R class
        69: ROUND_TRIP,  # populated 5: an area aimpoint record isn't padded to 64 bits, so parse rejects it
    }
)

# Types rejected for reading the wrong layout, which a round trip can't see
# because the library's `serialize` and `parse` share the error. Each maps to
# its evidence: for a length or alignment reject, the library's encoded length
# with every variable part empty, recorded beside `REFERENCE_LENGTHS`; for a
# field type reject, the proof's finding. A test pins the evidence.
LAYOUT_REJECTS: Mapping[int, int | str] = MappingProxyType(
    {
        27: 28,
        43: "PointObjectStatePdu.objectAppearance is declared an integer but carried as float64",
        56: 48,
        61: 38,
    }
)

# The SISO-REF-010 PDU type names (UID 4), spelled as the enumeration spells them.
_NAMES: dict[int, str] = {
    1: "Entity State",
    2: "Fire",
    3: "Detonation",
    4: "Collision",
    5: "Service Request",
    6: "Resupply Offer",
    7: "Resupply Received",
    8: "Resupply Cancel",
    9: "Repair Complete",
    10: "Repair Response",
    11: "Create Entity",
    12: "Remove Entity",
    13: "Start/Resume",
    14: "Stop/Freeze",
    15: "Acknowledge",
    16: "Action Request",
    17: "Action Response",
    18: "Data Query",
    19: "Set Data",
    20: "Data",
    21: "Event Report",
    22: "Comment",
    23: "Electromagnetic Emission",
    24: "Laser",
    25: "Transmitter",
    26: "Signal",
    27: "Receiver",
    28: "IFF",
    29: "Acoustic",
    30: "Supplemental Emission / Entity State",
    31: "Intercom Signal",
    32: "Intercom Control",
    33: "Aggregate State",
    34: "IsGroupOf",
    35: "Transfer Ownership",
    36: "IsPartOf",
    37: "Minefield State",
    38: "Minefield Query",
    39: "Minefield Data",
    40: "Minefield Response NACK",
    41: "Environmental Process",
    42: "Gridded Data",
    43: "Point Object State",
    44: "Linear Object State",
    45: "Areal Object State",
    46: "TSPI",
    47: "Appearance",
    48: "Articulated Parts",
    49: "LE Fire",
    50: "LE Detonation",
    51: "Create Entity-R",
    52: "Remove Entity-R",
    53: "Start/Resume-R",
    54: "Stop/Freeze-R",
    55: "Acknowledge-R",
    56: "Action Request-R",
    57: "Action Response-R",
    58: "Data Query-R",
    59: "Set Data-R",
    60: "Data-R",
    61: "Event Report-R",
    62: "Comment-R",
    63: "Record-R",
    64: "Set Record-R",
    65: "Record Query-R",
    66: "Collision-Elastic",
    67: "Entity State Update",
    68: "Directed Energy Fire",
    69: "Entity Damage Status",
    70: "Information Operations Action",
    71: "Information Operations Report",
    72: "Attribute",
}

# Protocol families (SISO-REF-010, UID 5) set by hand, for types whose library
# class can't supply one: the library has no class, or maps the type to the
# wrong class. Each is certain from the type's name and the family's name. A
# type left out has no known family (None), so the header family rule skips it.
_HAND_FAMILIES: dict[int, int] = {
    6: 3,  # Resupply Offer: Logistics, like Resupply Received
    8: 3,  # Resupply Cancel: Logistics, like Resupply Received
    38: 8,  # Minefield Query: Minefield
    39: 8,  # Minefield Data: Minefield
    41: 9,  # Environmental Process: Synthetic Environment
    46: 11,  # TSPI: Live Entity (LE) Information/Interaction
    47: 11,  # Appearance: Live Entity (LE) Information/Interaction
    48: 11,  # Articulated Parts: Live Entity (LE) Information/Interaction
    49: 11,  # LE Fire: Live Entity (LE) Information/Interaction
    50: 11,  # LE Detonation: Live Entity (LE) Information/Interaction
    53: 10,  # Start/Resume-R: Simulation Management with Reliability
    63: 10,  # Record-R: Simulation Management with Reliability
    64: 10,  # Set Record-R: Simulation Management with Reliability
    65: 10,  # Record Query-R: Simulation Management with Reliability
    68: 2,  # Directed Energy Fire: Warfare, like Fire
    70: 13,  # Information Operations Action: Information Operations
    71: 13,  # Information Operations Report: Information Operations
}


def _entry(number: int) -> PduType:
    name = _NAMES[number]
    cls = PduTypeDecoders.get(number)
    reason = NO_DECODER if cls is None else HEADER_ONLY.get(number, "")
    if cls is None or reason == WRONG_PDU:
        family = _HAND_FAMILIES.get(number)
    else:
        family = cls.protocolFamily
    decoded = reason == ""
    # The proof requires a decoded type's empty encoding to equal its reference
    # length, so a decoded type with a reference length is layout-checked.
    checked = decoded and number in REFERENCE_LENGTHS
    note = NO_LAYOUT_CHECK if decoded and not checked else ""
    return PduType(number, name, family, decoded, reason, layout_checked=checked, note=note)


PDU_TYPES: Mapping[int, PduType] = MappingProxyType({number: _entry(number) for number in range(1, 73)})
_DECODERS: Mapping[int, type] = MappingProxyType(
    {number: PduTypeDecoders[number] for number, entry in PDU_TYPES.items() if entry.decoded}
)


def pdu_type(number: int) -> PduType | None:
    """Returns the standard PDU type `number`, or None outside 1 to 72."""
    return PDU_TYPES.get(number)


def decoder(number: int) -> type | None:
    """Returns the library class that decodes type `number`, or None for a header-only or non-standard type."""
    return _DECODERS.get(number)


def decodes(number: int) -> bool:
    """Report whether Janett decodes the body of PDU type `number` with its own decoder.

    It's the `decodes_dis_type` predicate that `janett_declared.validate_set` takes: a declared body for such a type
    is refused there and ignored by `codec.decode`.
    """
    return number in _DECODERS


# The PDU type numbers a header byte can carry that a declaration can name.
DECLARABLE_NUMBERS = range(1, 256)


def declarable(number: int) -> bool:
    """Report whether an operator can declare the body of PDU type `number`.

    These are the numbers 1 to 255 that Janett doesn't decode: the header-only standard types and every number above 72.
    """
    return type(number) is int and number in DECLARABLE_NUMBERS and not decodes(number)


def header_only_message(number: int) -> str:
    """Returns `PDU type <n> (<name>) is header-only: <reason>` for a header-only standard type.

    Raises `ValueError` for a decoded type or a number outside 1 to 72.
    """
    entry = PDU_TYPES.get(number)
    if entry is None or entry.decoded:
        raise ValueError(f"PDU type {number} is not a header-only standard type")
    return f"PDU type {number} ({entry.name}) is header-only: {entry.reason}"


# The traffic profile's kind for each standard type: its name with only letters and digits kept, such as
# `CreateEntityR`. It doesn't depend on whether the type is decoded, so a type's counts stay under one key when a
# library upgrade changes that.
_KIND_KEYS: Mapping[int, str] = MappingProxyType(
    {number: re.sub(r"[^A-Za-z0-9]", "", entry.name) for number, entry in PDU_TYPES.items()}
)
_KIND_NUMBERS: Mapping[str, int] = MappingProxyType({key: number for number, key in _KIND_KEYS.items()})

# Before Phase 4f, a decoded PDU's profile kind was its library class name without `Pdu`, such as `Designator`.
# Each such name maps to the class's own PDU type number. The table files some classes under another type's slot
# (type 41 holds the Point Object State class), so the slot number would be wrong.
_LEGACY_KINDS: Mapping[str, int] = MappingProxyType(
    {
        cls.__name__.removesuffix("Pdu"): cls.pduType
        for cls in PduTypeDecoders.values()
        if isinstance(getattr(cls, "pduType", None), int) and cls.pduType in PDU_TYPES
    }
)


def kind_key(number: int) -> str:
    """Returns the traffic profile's kind for standard type `number`, such as `EntityState`.

    Raises `ValueError` for a number outside 1 to 72.
    """
    key = _KIND_KEYS.get(number)
    if key is None:
        raise ValueError(f"PDU type {number} is not a standard type")
    return key


def legacy_kind_aliases() -> Mapping[str, int]:
    """Returns the profile kinds stored before Phase 4f, each a library class name without `Pdu`, with the type number of that class."""
    return _LEGACY_KINDS


def kind_number(kind: str) -> int | None:
    """Returns the standard type number that a stored profile kind counts, or None when it counts no standard type.

    A current kind key resolves first, then an old class-name kind from `legacy_kind_aliases`. `undecodable`
    and the kinds of other protocols resolve to None.
    """
    number = _KIND_NUMBERS.get(kind)
    return number if number is not None else _LEGACY_KINDS.get(kind)
