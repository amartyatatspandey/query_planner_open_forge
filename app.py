import json
import os
from pathlib import Path

from fastapi import FastAPI

from .models import InfoRequest, InfoResponse
from .planner import plan_and_execute
from .tracing import append_trace, build_trace_record

app = FastAPI()

_FIXTURES_DIR = Path(__file__).parent / "fixtures"
_fixture_name = (
    "kg_export_real.json"
    if os.environ.get("KG_FIXTURE", "fake").lower() == "real"
    else "kg_export_fake.json"
)
with open(_FIXTURES_DIR / _fixture_name) as f:
    KG_DATA = json.load(f)
with open(_FIXTURES_DIR / "alias_table.json") as f:
    ALIAS_TABLE = json.load(f)
with open(Path(__file__).parent / "scoring_config.json") as f:
    SCORING_CONFIG = json.load(f)


@app.post("/query_components", response_model=InfoResponse)
def query_components(request: InfoRequest) -> InfoResponse:
    results = plan_and_execute(
        request.component_guesses, KG_DATA, ALIAS_TABLE, SCORING_CONFIG
    )
    trace = build_trace_record(
        request.component_guesses, [r.model_dump() for r in results]
    )
    append_trace(trace)
    return InfoResponse(results=results)
