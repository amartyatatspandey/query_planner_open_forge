"""Read-only Neo4j export → kg_export_real.json in the fake-fixture shape.

Joins live ComponentInstance/ElectricalProperty data through the hand-authored
pin_metric_map.json bridge. Never writes to Neo4j (no MERGE/CREATE).

Usage (from repo root, with Neo4j up):
  PYTHONPATH=. open_forge/.venv/bin/python -m query_planner.export_kg
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from pathlib import Path

from neo4j import GraphDatabase

_HERE = Path(__file__).resolve().parent
_FIXTURES = _HERE / "fixtures"
_DEFAULT_MAP = _FIXTURES / "pin_metric_map.json"
_DEFAULT_OUT = _FIXTURES / "kg_export_real.json"

_DEFAULT_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
_DEFAULT_USER = os.environ.get("NEO4J_USER", "neo4j")
_DEFAULT_PASSWORD = os.environ.get("NEO4J_PASSWORD", "openforge")


def _load_pin_metric_map(path: Path) -> dict:
    with open(path) as f:
        return json.load(f)


def fetch_electrical_properties(
    driver, component_labels: list[str]
) -> dict[str, dict[str, dict]]:
    """Return {component_label: {symbol: {min_val, unit, conditions, source}}}."""
    by_component: dict[str, dict[str, dict]] = defaultdict(dict)
    query = """
    MATCH (c:ComponentInstance)-[:HAS_PROPERTY]->(e:ElectricalProperty)
    WHERE c.label IN $labels
    RETURN c.label AS component, e.symbol AS symbol, e.min_val AS min_val,
           e.unit AS unit, e.conditions AS conditions, e.source AS source
    """
    with driver.session() as session:
        for record in session.run(query, labels=component_labels):
            component = record["component"]
            symbol = record["symbol"]
            # Prefer the first (canonical, non-#suffixed) occurrence if duplicates.
            if symbol in by_component[component]:
                continue
            by_component[component][symbol] = {
                "min_val": record["min_val"],
                "unit": record["unit"],
                "conditions": record["conditions"],
                "source": record["source"],
            }
    return dict(by_component)


def build_export(
    pin_metric_map: dict, properties_by_component: dict[str, dict[str, dict]]
) -> dict:
    """Join Neo4j properties through the pin map into the fake-fixture shape."""
    export: dict = {}
    for component, bridge in pin_metric_map.items():
        props = properties_by_component.get(component, {})
        source_doc = bridge["source_doc"]
        pins_out = []
        for pin_number, pin_spec in bridge["pins"].items():
            symbol = pin_spec.get("symbol")
            metric_name = pin_spec["metric_name"]
            pin_name = pin_spec["name"]

            if symbol is None or symbol not in props:
                metric = {"name": metric_name, "status": "UNKNOWN"}
            else:
                prop = props[symbol]
                metric = {
                    "name": metric_name,
                    "status": "KNOWN",
                    "value": prop["min_val"],
                    "unit": prop["unit"],
                    "tolerance_pct": None,
                    "source": {
                        "doc": source_doc,
                        "page": None,
                        "condition": prop["conditions"],
                    },
                }
            pins_out.append(
                {"number": pin_number, "name": pin_name, "metric": metric}
            )
        export[component] = {"pins": pins_out}
    return export


def export_kg(
    *,
    uri: str = _DEFAULT_URI,
    user: str = _DEFAULT_USER,
    password: str = _DEFAULT_PASSWORD,
    map_path: Path = _DEFAULT_MAP,
    out_path: Path = _DEFAULT_OUT,
) -> dict:
    pin_metric_map = _load_pin_metric_map(map_path)
    labels = list(pin_metric_map.keys())

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        driver.verify_connectivity()
        properties = fetch_electrical_properties(driver, labels)
    finally:
        driver.close()

    export = build_export(pin_metric_map, properties)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(export, f, indent=2)
        f.write("\n")
    return export


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export Neo4j ElectricalProperty data to kg_export_real.json"
    )
    parser.add_argument("--uri", default=_DEFAULT_URI)
    parser.add_argument("--user", default=_DEFAULT_USER)
    parser.add_argument("--password", default=_DEFAULT_PASSWORD)
    parser.add_argument("--map", type=Path, default=_DEFAULT_MAP)
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT)
    args = parser.parse_args()

    export = export_kg(
        uri=args.uri,
        user=args.user,
        password=args.password,
        map_path=args.map,
        out_path=args.out,
    )
    known = sum(
        1
        for comp in export.values()
        for pin in comp["pins"]
        if pin["metric"]["status"] == "KNOWN"
    )
    unknown = sum(
        1
        for comp in export.values()
        for pin in comp["pins"]
        if pin["metric"]["status"] == "UNKNOWN"
    )
    print(
        f"Wrote {args.out}: {len(export)} components, "
        f"{known} KNOWN metrics, {unknown} UNKNOWN metrics"
    )


if __name__ == "__main__":
    main()
