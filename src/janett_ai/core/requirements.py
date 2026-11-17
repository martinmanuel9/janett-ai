"""Load the conformance requirements that rules cite."""

import json
from importlib import resources
from typing import Literal

from pydantic import BaseModel

from janett_ai.core.records import Protocol


class Requirement(BaseModel):
    """One requirement, paraphrased from a use-case bullet.

    `fields` lists the record fields that matter for the use case, in display order.
    `hello_world` names the generator fault that the hello-world scenario plants, or is None.
    """

    id: str
    group: int
    title: str
    text: str
    drafting: Literal["now", "later"]
    fields: list[str]
    hello_world: str | None
    protocol: Protocol = "dis"


def load_requirements(protocol: Protocol | None = None) -> list[Requirement]:
    """Returns the requirements that ship with the package.

    Pass `protocol` to keep only that protocol's requirements.
    """
    raw = resources.files("janett_ai.core").joinpath("data/requirements.json").read_text(encoding="utf-8")
    reqs = [Requirement.model_validate(item) for item in json.loads(raw)]
    return [r for r in reqs if protocol is None or r.protocol == protocol]
