'''
TriagePolicy, TriageInput
'''

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ..repo_discovery.common import PaperIdentity, EvidenceRef
from ..repo_discovery.repo_discovery_analysis import DatasetIdentity, RepoIdentity

SCHEMA_VERSION = Literal["0.1"]
NonEmptyStr = Annotated[str, Field(min_length=1)]

class TriagePolicy:
    ...


class TriageInput:
    ...