import json
from pathlib import Path

from fastapi.testclient import TestClient

from query_planner.app import KG_DATA, SCORING_CONFIG, app
from query_planner.models import ComponentInfo, Metric
from query_planner.planner import plan_and_execute
from query_planner.scoring import compute_scoring

_SCORING_CONFIG_PATH = Path(__file__).resolve().parents[1] / "scoring_config.json"

TEST_KG = {
    "LM358": {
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
            }
        ]
    }
}


def test_exact_match_found():
    results = plan_and_execute(["LM358"], TEST_KG)
    assert len(results) == 1
    info = results[0]
    assert info.component_guess == "LM358"
    assert info.found is True
    assert info.resolved_via == "exact"
    assert len(info.pins) == 1
    assert info.pins[0].number == "8"
    assert info.pins[0].name == "V+"
    assert len(info.pins[0].metrics) == 1
    assert info.pins[0].metrics[0].name == "supply_voltage"
    assert info.pins[0].metrics[0].value == 5.0
    assert info.scoring is not None
    assert info.scoring.function_version == 1
    assert info.scoring.data_completeness == 1.0
    assert info.scoring.provenance_tier == "datasheet_extracted"


def test_not_found():
    results = plan_and_execute(["NONEXISTENT_PART"], TEST_KG)
    assert len(results) == 1
    info = results[0]
    assert info.component_guess == "NONEXISTENT_PART"
    assert info.found is False
    assert info.resolved_via is None
    assert info.pins == []
    assert info.scoring is None


def test_multiple_guesses_mixed():
    results = plan_and_execute(["LM358", "NONEXISTENT_PART"], TEST_KG)
    assert len(results) == 2
    assert results[0].component_guess == "LM358"
    assert results[0].found is True
    assert results[0].resolved_via == "exact"
    assert results[1].component_guess == "NONEXISTENT_PART"
    assert results[1].found is False
    assert results[1].resolved_via is None


def test_duplicate_guesses_deduped():
    results = plan_and_execute(["LM358", "LM358"], TEST_KG)
    assert len(results) == 1
    assert results[0].component_guess == "LM358"
    assert results[0].found is True


def test_unknown_metric_status_allowed():
    metric = Metric(name="supply_voltage", status="UNKNOWN")
    info = ComponentInfo(
        component_guess="SOME_PART",
        found=True,
        resolved_via="exact",
        pins=[],
        scoring=None,
    )
    assert metric.status == "UNKNOWN"
    assert metric.value is None
    assert metric.unit is None
    assert metric.tolerance_pct is None
    assert metric.source is None
    assert metric.bound_type is None
    assert metric.manually_sourced is False
    assert info.component_guess == "SOME_PART"


def test_endpoint_end_to_end():
    client = TestClient(app)
    response = client.post(
        "/query_components",
        json={"component_guesses": ["LM358", "TLV6001"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert len(body["results"]) == 2
    assert body["results"][0]["component_guess"] == "LM358"
    assert body["results"][0]["found"] is True
    assert body["results"][0]["resolved_via"] == "exact"
    assert body["results"][1]["component_guess"] == "TLV6001"
    assert body["results"][1]["found"] is True
    assert body["results"][1]["resolved_via"] == "exact"


TEST_ALIAS = {
    "LM358N": "LM358",
    "LM 358": "LM358",
}


def test_alias_resolves_to_canonical_data():
    results = plan_and_execute(["LM358N"], TEST_KG, TEST_ALIAS)
    assert len(results) == 1
    info = results[0]
    assert info.component_guess == "LM358N"
    assert info.found is True
    assert info.resolved_via == "alias"
    assert len(info.pins) == 1
    assert info.pins[0].number == "8"
    assert info.pins[0].name == "V+"
    assert info.pins[0].metrics[0].name == "supply_voltage"
    assert info.pins[0].metrics[0].value == 5.0
    assert info.pins[0].metrics[0].unit == "V"
    assert info.pins[0].metrics[0].tolerance_pct == 5
    assert info.pins[0].metrics[0].source is not None
    assert info.pins[0].metrics[0].source.doc == "LM358_datasheet_TI.pdf"
    assert info.scoring is not None


def test_alias_miss_falls_through_to_not_found():
    results = plan_and_execute(["COMPLETELY_UNKNOWN_MARKING"], TEST_KG, TEST_ALIAS)
    assert len(results) == 1
    info = results[0]
    assert info.component_guess == "COMPLETELY_UNKNOWN_MARKING"
    assert info.found is False
    assert info.resolved_via is None
    assert info.pins == []
    assert info.scoring is None


def test_broken_alias_entry_does_not_crash():
    broken_alias = {"FAKE_VARIANT": "NONEXISTENT_CANONICAL"}
    results = plan_and_execute(["FAKE_VARIANT"], TEST_KG, broken_alias)
    assert len(results) == 1
    info = results[0]
    assert info.component_guess == "FAKE_VARIANT"
    assert info.found is False
    assert info.resolved_via is None
    assert info.pins == []
    assert info.scoring is None


def test_exact_match_takes_priority_over_alias():
    conflicting_alias = {"LM358": "SOME_OTHER_CANONICAL"}
    results = plan_and_execute(["LM358"], TEST_KG, conflicting_alias)
    assert len(results) == 1
    info = results[0]
    assert info.component_guess == "LM358"
    assert info.found is True
    assert info.resolved_via == "exact"
    assert info.pins[0].number == "8"
    assert info.pins[0].metrics[0].value == 5.0


def test_endpoint_end_to_end_with_alias():
    client = TestClient(app)
    response = client.post(
        "/query_components",
        json={"component_guesses": ["LM358N", "TLV6001"]},
    )
    assert response.status_code == 200
    body = response.json()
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

    exact_result = body["results"][1]
    assert exact_result["component_guess"] == "TLV6001"
    assert exact_result["found"] is True
    assert exact_result["resolved_via"] == "exact"


def test_scoring_full_completeness():
    results = plan_and_execute(["LM358"], TEST_KG, {}, SCORING_CONFIG)
    assert results[0].found is True
    assert results[0].scoring is not None
    assert results[0].scoring.data_completeness == 1.0


def test_scoring_partial_completeness():
    results = plan_and_execute(["TLV6001"], KG_DATA, {}, SCORING_CONFIG)
    assert results[0].found is True
    assert results[0].scoring is not None
    # TLV6001 fake fixture: 3 metrics across pins, 1 UNKNOWN → 2/3
    assert results[0].scoring.data_completeness == 2 / 3


def test_scoring_provenance_tier_and_version():
    with open(_SCORING_CONFIG_PATH) as f:
        config = json.load(f)
    results = plan_and_execute(["LM358"], TEST_KG, {}, config)
    assert results[0].scoring is not None
    assert results[0].scoring.provenance_tier == config["provenance_tier_default"]
    assert results[0].scoring.function_version == config["function_version"]


def test_scoring_none_for_not_found():
    results = plan_and_execute(["NONEXISTENT_PART"], TEST_KG, {}, SCORING_CONFIG)
    assert results[0].found is False
    assert results[0].scoring is None


def test_scoring_computed_for_alias_match():
    results = plan_and_execute(["LM358N"], TEST_KG, TEST_ALIAS, SCORING_CONFIG)
    assert results[0].found is True
    assert results[0].resolved_via == "alias"
    assert results[0].scoring is not None
    assert results[0].scoring.data_completeness == 1.0
    assert results[0].scoring.function_version == SCORING_CONFIG["function_version"]
    assert (
        results[0].scoring.provenance_tier
        == SCORING_CONFIG["provenance_tier_default"]
    )


def test_compute_scoring_zero_pins_guard():
    scored = compute_scoring([], SCORING_CONFIG)
    assert scored["data_completeness"] == 0.0
    assert scored["function_version"] == SCORING_CONFIG["function_version"]
    assert scored["provenance_tier"] == SCORING_CONFIG["provenance_tier_default"]
