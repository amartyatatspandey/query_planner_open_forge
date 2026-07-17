from pydantic import BaseModel
from typing import Literal, Optional


class InfoRequest(BaseModel):
    component_guesses: list[str]


class SourceCitation(BaseModel):
    doc: str
    page: Optional[int] = None
    condition: Optional[str] = None


class Metric(BaseModel):
    name: str
    status: Literal["KNOWN", "UNKNOWN"]
    value: Optional[float] = None
    unit: Optional[str] = None
    tolerance_pct: Optional[float] = None
    source: Optional[SourceCitation] = None


class Pin(BaseModel):
    number: str
    name: str
    metric: Metric


class Scoring(BaseModel):
    function_version: int
    data_completeness: float
    provenance_tier: str


class ComponentInfo(BaseModel):
    component_guess: str
    found: bool
    resolved_via: Optional[Literal["exact", "alias"]] = None
    pins: list[Pin] = []
    scoring: Optional[Scoring] = None


class InfoResponse(BaseModel):
    results: list[ComponentInfo]
