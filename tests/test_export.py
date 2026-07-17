import json
import os
from pathlib import Path

import pytest

from query_planner.app import SCORING_CONFIG
from query_planner.export_kg import build_export
from query_planner.models import Pin, SourceCitation
from query_planner.planner import plan_and_execute

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_REAL_FIXTURE = _FIXTURES / "kg_export_real.json"
_PIN_MAP = _FIXTURES / "pin_metric_map.json"


def _load_real_fixture() -> dict:
    if not _REAL_FIXTURE.exists():
        pytest.skip("kg_export_real.json not present — run export_kg first")
    with open(_REAL_FIXTURE) as f:
        return json.load(f)


def _all_metrics(pins: list[dict]) -> list[dict]:
    return [m for pin in pins for m in pin["metrics"]]


def test_source_citation_allows_null_page_and_condition():
    citation = SourceCitation(doc="x.pdf")
    assert citation.doc == "x.pdf"
    assert citation.page is None
    assert citation.condition is None


def test_real_fixture_matches_fake_shape():
    data = _load_real_fixture()
    assert set(data.keys()) == {"LM358", "TLV6001"}
    for component, payload in data.items():
        assert "pins" in payload
        assert isinstance(payload["pins"], list)
        assert len(payload["pins"]) >= 1
        for pin in payload["pins"]:
            assert "number" in pin
            assert "name" in pin
            assert "metrics" in pin
            assert isinstance(pin["metrics"], list)
            assert len(pin["metrics"]) >= 1
            for metric in pin["metrics"]:
                assert "name" in metric
                assert metric["status"] in ("KNOWN", "UNKNOWN")
            # Must validate against the same Pydantic models as the fake.
            Pin.model_validate(pin)


def test_planner_runs_against_real_fixture():
    data = _load_real_fixture()
    results = plan_and_execute(["LM358", "TLV6001"], data, {}, SCORING_CONFIG)
    assert len(results) == 2
    assert results[0].component_guess == "LM358"
    assert results[0].found is True
    assert results[0].resolved_via == "exact"
    assert results[0].scoring is not None
    assert results[1].component_guess == "TLV6001"
    assert results[1].found is True
    assert results[1].resolved_via == "exact"
    assert results[1].scoring is not None


def test_lm358_supply_is_manually_sourced_override():
    data = _load_real_fixture()
    lm358_pins = data["LM358"]["pins"]
    supply_pin = next(p for p in lm358_pins if p["number"] == "8")
    supply = next(m for m in supply_pin["metrics"] if m["name"] == "supply_voltage")
    assert supply["status"] == "KNOWN"
    assert supply["manually_sourced"] is True
    assert supply["bound_type"] == "range"
    assert supply["value"] == 3.0
    assert supply["value_max"] == 32.0
    assert supply["condition"] == "Recommended Operating Conditions"
    assert supply["source"]["page"] == 5


def test_real_export_has_verified_sub_parameters():
    data = _load_real_fixture()
    lm358_metrics = {
        m["name"]: m for m in _all_metrics(data["LM358"]["pins"])
    }
    assert lm358_metrics["output_voltage_high"]["value"] == 27.0
    assert lm358_metrics["output_voltage_high"]["bound_type"] == "min"
    assert lm358_metrics["output_voltage_low"]["value"] == 0.02
    assert lm358_metrics["output_voltage_low"]["bound_type"] == "max"

    tlv_metrics = {
        m["name"]: m for m in _all_metrics(data["TLV6001"]["pins"])
    }
    assert tlv_metrics["supply_voltage"]["value"] == 1.8
    assert tlv_metrics["supply_voltage"]["value_max"] == 5.5
    assert tlv_metrics["output_voltage_light_load"]["value"] == 0.005
    assert tlv_metrics["output_voltage_heavy_load"]["value"] == 0.1


def test_build_export_offline_join():
    """Pure join logic — no Neo4j required."""
    with open(_PIN_MAP) as f:
        pin_map = json.load(f)
    properties = {
        "LM358": {
            "VO": {
                "min_val": 1.35,
                "unit": "V",
                "conditions": "Positive rail (V+)",
                "source": "59b9d771f16172e21fea46d4e29576c608e55646008434bc126f1ca93917dfd3",
            }
        },
        "TLV6001": {
            "VS": {
                "min_val": 1.8,
                "unit": "V",
                "conditions": None,
                "source": "63cfa8d56166a74bc9e16c85c3bfef259dfaa4b02aed852d94de1dacf68e0aa4",
            },
            "VO": {
                "min_val": 0.005,
                "unit": "V",
                "conditions": "RL = 100 kΩ",
                "source": "63cfa8d56166a74bc9e16c85c3bfef259dfaa4b02aed852d94de1dacf68e0aa4",
            },
        },
    }
    export = build_export(pin_map, properties)

    lm358_by_name = {
        m["name"]: m for m in _all_metrics(export["LM358"]["pins"])
    }
    assert lm358_by_name["supply_voltage"]["status"] == "KNOWN"
    assert lm358_by_name["supply_voltage"]["manually_sourced"] is True
    assert lm358_by_name["supply_voltage"]["value"] == 3.0
    assert lm358_by_name["supply_voltage"]["value_max"] == 32.0
    assert lm358_by_name["output_voltage_high"]["status"] == "KNOWN"
    assert lm358_by_name["output_voltage_high"]["value"] == 27.0
    assert lm358_by_name["output_voltage_low"]["status"] == "KNOWN"
    assert lm358_by_name["output_voltage_low"]["value"] == 0.02

    tlv_by_name = {
        m["name"]: m for m in _all_metrics(export["TLV6001"]["pins"])
    }
    assert tlv_by_name["supply_voltage"]["status"] == "KNOWN"
    assert tlv_by_name["supply_voltage"]["value"] == 1.8
    assert tlv_by_name["supply_voltage"]["value_max"] == 5.5
    assert tlv_by_name["output_voltage_light_load"]["status"] == "KNOWN"
    assert tlv_by_name["output_voltage_light_load"]["value"] == 0.005
    assert tlv_by_name["output_voltage_heavy_load"]["status"] == "KNOWN"
    assert tlv_by_name["output_voltage_heavy_load"]["value"] == 0.1


def test_unknown_when_symbol_missing_and_no_map_value():
    """A metric with a configured symbol not in the graph and no map value → UNKNOWN."""
    pin_map = {
        "FAKE": {
            "source_doc": "fake.pdf",
            "pins": {
                "1": {
                    "name": "OUT",
                    "metrics": [
                        {
                            "metric_name": "output_voltage",
                            "symbol": "MISSING_SYMBOL",
                        }
                    ],
                }
            },
        }
    }
    export = build_export(pin_map, {"FAKE": {}})
    metric = export["FAKE"]["pins"][0]["metrics"][0]
    assert metric["status"] == "UNKNOWN"
    assert metric["name"] == "output_voltage"


@pytest.mark.skipif(
    os.environ.get("OPENFORGE_NEO4J_INTEGRATION") != "1",
    reason="Set OPENFORGE_NEO4J_INTEGRATION=1 to run live Neo4j export test",
)
def test_export_kg_integration(tmp_path):
    pytest.importorskip("neo4j")
    from query_planner.export_kg import export_kg

    out = tmp_path / "kg_export_real.json"
    export = export_kg(out_path=out)
    assert out.exists()
    assert set(export.keys()) == {"LM358", "TLV6001"}
    known_counts = {
        comp: sum(
            1
            for p in payload["pins"]
            for m in p["metrics"]
            if m["status"] == "KNOWN"
        )
        for comp, payload in export.items()
    }
    assert known_counts["LM358"] >= 1
    assert known_counts["TLV6001"] >= 1
    for payload in export.values():
        for pin in payload["pins"]:
            Pin.model_validate(pin)
