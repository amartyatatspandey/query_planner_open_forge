import json

from fastapi.testclient import TestClient

import query_planner.app as app_module
from query_planner.app import app
from query_planner.tracing import append_trace, build_trace_record


SAMPLE_RESULTS = [
    {
        "component_guess": "LM358",
        "found": True,
        "resolved_via": "exact",
        "pins": [
            {
                "number": "8",
                "name": "V+",
                "metrics": [
                    {
                        "name": "supply_voltage",
                        "status": "KNOWN",
                        "value": 5.0,
                        "unit": "V",
                        "tolerance_pct": 5,
                        "source": {
                            "doc": "LM358_datasheet_TI.pdf",
                            "page": 3,
                            "condition": "Vcc=5V",
                        },
                    }
                ],
            },
            {
                "number": "2",
                "name": "IN-",
                "metrics": [
                    {"name": "input_bias_current", "status": "UNKNOWN"},
                ],
            },
        ],
        "scoring": {
            "function_version": 1,
            "data_completeness": 0.5,
            "provenance_tier": "datasheet_extracted",
        },
    },
    {
        "component_guess": "NONEXISTENT_PART",
        "found": False,
        "resolved_via": None,
        "pins": [],
        "scoring": None,
    },
]


def test_build_trace_record_shape():
    guesses = ["LM358", "NONEXISTENT_PART"]
    record = build_trace_record(guesses, SAMPLE_RESULTS)
    assert set(record.keys()) == {
        "trace_id",
        "timestamp",
        "request",
        "plan",
        "results",
        "coverage",
        "outcome",
    }
    assert record["request"] == {"component_guesses": guesses}
    assert record["plan"] == {"template_id": "T001", "template_version": 1}
    assert record["coverage"]["satisfied"] == ["LM358"]
    assert record["coverage"]["missing"] == ["NONEXISTENT_PART"]
    assert record["coverage"]["unknown"] == []
    assert record["outcome"] == "RETURNED"
    assert record["results"][0]["metrics_returned"] == ["supply_voltage"]
    assert record["results"][1]["metrics_returned"] == []


def test_trace_id_and_timestamp_present_and_unique():
    guesses = ["LM358", "NONEXISTENT_PART"]
    a = build_trace_record(guesses, SAMPLE_RESULTS)
    b = build_trace_record(guesses, SAMPLE_RESULTS)
    assert a["trace_id"]
    assert b["trace_id"]
    assert a["timestamp"]
    assert b["timestamp"]
    assert a["trace_id"] != b["trace_id"]


def test_append_trace_writes_valid_jsonl(tmp_path):
    path = tmp_path / "traces.jsonl"
    record = {"trace_id": "abc", "outcome": "RETURNED"}
    append_trace(record, path=str(path))
    lines = path.read_text().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == record


def test_append_trace_multiple_calls_append(tmp_path):
    path = tmp_path / "traces.jsonl"
    first = {"trace_id": "one", "n": 1}
    second = {"trace_id": "two", "n": 2}
    append_trace(first, path=str(path))
    append_trace(second, path=str(path))
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == first
    assert json.loads(lines[1]) == second


def test_append_trace_failure_does_not_raise(tmp_path):
    # Point at a path under a directory that does not exist — open() fails, no mkdir.
    bad_path = str(tmp_path / "does_not_exist" / "traces.jsonl")
    append_trace({"trace_id": "x"}, path=bad_path)


def test_endpoint_response_unchanged_by_tracing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        app_module,
        "append_trace",
        lambda record, path=None: None,
    )
    client = TestClient(app)
    response = client.post(
        "/query_components",
        json={"component_guesses": ["LM358N", "TLV6001"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"results"}
    assert len(body["results"]) == 2

    alias_result = body["results"][0]
    assert alias_result["component_guess"] == "LM358N"
    assert alias_result["found"] is True
    assert alias_result["resolved_via"] == "alias"
    assert len(alias_result["pins"]) == 2
    assert alias_result["pins"][0]["number"] == "8"
    assert alias_result["pins"][0]["name"] == "V+"
    assert alias_result["pins"][0]["metrics"][0]["value"] == 5.0
    assert alias_result["pins"][1]["number"] == "1"
    assert alias_result["pins"][1]["name"] == "OUT1"
    assert alias_result["pins"][1]["metrics"][0]["value"] == 3.2
    assert alias_result["scoring"] is not None
    assert alias_result["scoring"]["data_completeness"] == 1.0

    exact_result = body["results"][1]
    assert exact_result["component_guess"] == "TLV6001"
    assert exact_result["found"] is True
    assert exact_result["resolved_via"] == "exact"
    assert len(exact_result["pins"]) == 3
    assert exact_result["pins"][2]["metrics"][0]["status"] == "UNKNOWN"
    assert exact_result["scoring"]["data_completeness"] == 2 / 3


def test_endpoint_call_produces_trace_line(tmp_path, monkeypatch):
    trace_path = tmp_path / "endpoint_traces.jsonl"
    monkeypatch.setattr(
        "query_planner.tracing.DEFAULT_TRACE_PATH", str(trace_path)
    )
    # app imported append_trace by name; patch the default it closes over via
    # rebinding append_trace so it reads the patched DEFAULT_TRACE_PATH.
    monkeypatch.setattr(app_module, "append_trace", append_trace)

    assert not trace_path.exists()
    client = TestClient(app)
    response = client.post(
        "/query_components",
        json={"component_guesses": ["LM358"]},
    )
    assert response.status_code == 200
    assert trace_path.exists()
    lines = trace_path.read_text().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["request"]["component_guesses"] == ["LM358"]
    assert record["outcome"] == "RETURNED"
    assert record["coverage"]["satisfied"] == ["LM358"]
