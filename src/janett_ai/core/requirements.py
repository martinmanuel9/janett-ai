"""Load the conformance requirements that rules cite."""

import json
from importlib import resources
from typing import Literal

from pydantic import BaseModel


class Requirement(BaseModel):
    """One requirement, paraphrased from a use-case bullet."""

    id: str
    group: int
    title: str
    text: str
    drafting: Literal["now", "later"]


def load_requirements() -> list[Requirement]:
    """Returns the requirements that ship with the package."""
    raw = resources.files("janett_ai.core").joinpath("data/requirements.json").read_text(encoding="utf-8")
    return [Requirement.model_validate(item) for item in json.loads(raw)]
