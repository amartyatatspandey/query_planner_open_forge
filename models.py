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
    bound_type: Optional[Literal["min", "max", "range", "typical"]] = None
    value: Optional[float] = None
    value_max: Optional[float] = None  # only used when bound_type == "range"
    unit: Optional[str] = None
    tolerance_pct: Optional[float] = None
    condition: Optional[str] = None
    source: Optional[SourceCitation] = None
    manually_sourced: bool = False


class Pin(BaseModel):
    number: str
    name: str
    metrics: list[Metric]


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
