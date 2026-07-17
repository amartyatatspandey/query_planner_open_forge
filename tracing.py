from datetime import datetime, timezone
import json
import logging
import uuid

logger = logging.getLogger(__name__)

DEFAULT_TRACE_PATH = "query_planner_traces.jsonl"


def build_trace_record(component_guesses: list[str], results: list[dict]) -> dict:
    """
    results: the list of ComponentInfo dicts (already computed) for this request.
    Returns a flat dict matching the trace shape below. Pure — no I/O.
    """
    satisfied = [r["component_guess"] for r in results if r["found"]]
    missing = [r["component_guess"] for r in results if not r["found"]]
    return {
        "trace_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "request": {"component_guesses": component_guesses},
        "plan": {"template_id": "T001", "template_version": 1},
        "results": [
            {
                "component_guess": r["component_guess"],
                "found": r["found"],
                "resolved_via": r.get("resolved_via"),
                "metrics_returned": [
                    m["name"]
                    for p in r.get("pins", [])
                    for m in p.get("metrics", [])
                    if m["status"] == "KNOWN"
                ],
            }
            for r in results
        ],
        "coverage": {"satisfied": satisfied, "unknown": [], "missing": missing},
        "outcome": "RETURNED",
    }


def append_trace(
    trace_record: dict, path: str | None = None
) -> None:
    """
    Appends one JSON line to the trace log. Must never raise — catch and log any
    exception (disk error, permissions, etc.) rather than propagating it.
    """
    if path is None:
        path = DEFAULT_TRACE_PATH
    try:
        with open(path, "a") as f:
            f.write(json.dumps(trace_record) + "\n")
    except Exception:
        logger.warning("Failed to append trace record to %s", path, exc_info=True)
