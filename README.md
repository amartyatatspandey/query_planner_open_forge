# Query Planner

A standalone FastAPI service that answers structured component-information requests for the PCB verification stack. PCBDetective (on the Arduino UNO Q) calls it over the local LAN; it does not run vision, does not call an LLM, and does not connect to Neo4j at request time.

The service implements a minimal **Query Planner / Executor (QPE)** pattern: plan which lookup template to run, execute against a static knowledge export, score the result, and emit an append-only trace record — all deterministic, all testable.

Design rationale and production alignment are documented in [docs/architecture.md](docs/architecture.md). Living project context (ecosystem role, data shapes, open questions) is in [project_context.md](project_context.md). Implementation history is append-only in [change_log.md](change_log.md).

---

## What it does

```
POST /query_components  { "component_guesses": ["LM358N", "TLV6001"] }
        │
        ▼
  plan_and_execute (template T001: lookup by name)
        │  1. exact key in kg export
        │  2. alias table fallback
        │  3. not-found
        ▼
  compute_scoring (data_completeness from KNOWN vs UNKNOWN metrics)
        ▼
  append TraceRecord (JSONL side effect)
        ▼
  InfoResponse { results: ComponentInfo[] }
```

Each guess in the request gets exactly one `ComponentInfo` in the response (duplicates deduped). Nothing is silently dropped.

---

## Capabilities

| Capability | Module | Notes |
|---|---|---|
| Exact lookup | `planner.py` | Primary index: canonical component name as dict key |
| Alias resolution | `fixtures/alias_table.json` | Secondary index for marking variants (`LM358N` → `LM358`); deterministic dict, not fuzzy search |
| UNKNOWN semantics | `models.py` | Per-metric `status: KNOWN \| UNKNOWN` — distinguishes "checked, not in source" from omission |
| Explicit scoring | `scoring.py`, `scoring_config.json` | Versioned `data_completeness` + `provenance_tier`; no learned/ML scoring |
| Object tracing | `tracing.py` | One JSONL line per request; trace failure never crashes the API |
| Neo4j export | `export_kg.py` | Read-only Cypher → `fixtures/kg_export_real.json`; run offline, not per-request |

**Explicitly out of scope:** embeddings, vector DB, cosine/fuzzy matching, LLM calls, cost-based planning, bi-temporal versioning, Postgres tracing.

---

## Repository layout

```
query_planner/                 # git root (= Python package root)
├── requirements.txt           # pip install -r requirements.txt
├── pyproject.toml             # pip install -e ".[dev]" (recommended)
├── app.py                     # FastAPI entrypoint
├── models.py                  # Locked Pydantic contract (PCBDetective-facing)
├── planner.py                 # plan_and_execute — pure lookup logic
├── scoring.py                 # compute_scoring — pure arithmetic
├── scoring_config.json        # Versioned scoring weights/tiers
├── tracing.py                 # build_trace_record + append_trace
├── export_kg.py               # Neo4j → kg_export_real.json (read-only)
├── fixtures/
│   ├── kg_export_fake.json    # Hand-typed dev/test fixture (default)
│   ├── kg_export_real.json    # Generated from live Neo4j
│   ├── alias_table.json       # Marking-variant → canonical mappings
│   └── pin_metric_map.json    # Pin → ElectricalProperty symbol bridge
├── tests/                     # Offline pytest suite (no Neo4j by default)
├── docs/architecture.md
├── project_context.md
└── change_log.md
```

---

## Setup (standalone clone)

```bash
git clone https://github.com/amartyatatspandey/query_planner_open_forge.git
cd query_planner_open_forge

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# Either works — editable install is preferred (imports work from any cwd)
pip install -e ".[dev]"
# or: pip install -r requirements.txt
```

Requires **Python 3.10+**. Fake-fixture mode needs no Neo4j and no other repos.

### Nested under PCB_ECOSYSTEM

If this folder sits inside `PCB_ECOSYSTEM/`, you can still use the local files:

```bash
cd query_planner
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Or from the ecosystem root with a shared venv: `pip install -r query_planner/requirements.txt` (or the root `requirements.txt`).

For Neo4j export / integration tests, start the OpenForge Neo4j container from the ecosystem checkout:

```bash
docker compose -f open_forge/docker/neo4j/docker-compose.yml up -d
```

Default Bolt: `bolt://localhost:7687` (`neo4j` / `openforge`).

---

## Run the service

After `pip install -e .` (or `pip install -r requirements.txt` with `PYTHONPATH` set to the package parent — see note below):

**Development (fake fixture, no Neo4j required):**

```bash
uvicorn query_planner.app:app --host 0.0.0.0 --port 8000
```

**Production-style (real Neo4j export):**

```bash
# Regenerate export first (Neo4j must be up)
python -m query_planner.export_kg

KG_FIXTURE=real uvicorn query_planner.app:app --host 0.0.0.0 --port 8000
```

If you skipped the editable install and only used `pip install -r requirements.txt`, run from the **parent** of this directory with `PYTHONPATH=.` (the folder must be named `query_planner`), or set `PYTHONPATH` to that parent explicitly.

**Example request:**

```bash
curl -X POST http://localhost:8000/query_components \
  -H "Content-Type: application/json" \
  -d '{"component_guesses": ["LM358", "TLV6001"]}'
```

OpenAPI docs: `http://localhost:8000/docs`

---

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `KG_FIXTURE` | `fake` | `real` loads `fixtures/kg_export_real.json`; anything else loads `kg_export_fake.json` |
| `NEO4J_URI` | `bolt://localhost:7687` | Export script Bolt endpoint |
| `NEO4J_USER` | `neo4j` | Export script auth |
| `NEO4J_PASSWORD` | `openforge` | Export script auth |
| `OPENFORGE_NEO4J_INTEGRATION` | unset | Set to `1` to run live Neo4j export integration test |

Trace log default path: `query_planner_traces.jsonl` (gitignored at repo root).

---

## API contract

### Request

```json
{ "component_guesses": ["LM358N", "TLV6001"] }
```

### Response (shape)

```json
{
  "results": [
    {
      "component_guess": "LM358N",
      "found": true,
      "resolved_via": "alias",
      "pins": [
        {
          "number": "8",
          "name": "V+",
          "metric": {
            "name": "supply_voltage",
            "status": "KNOWN",
            "value": 5.0,
            "unit": "V",
            "tolerance_pct": 5,
            "source": { "doc": "LM358_datasheet_TI.pdf", "page": 3, "condition": "Vcc=5V" }
          }
        }
      ],
      "scoring": {
        "function_version": 1,
        "data_completeness": 1.0,
        "provenance_tier": "datasheet_extracted"
      }
    }
  ]
}
```

Field names are locked — see `models.py`. `resolved_via` is `exact`, `alias`, or absent when not found. `scoring` is `null` when `found` is false.

With the **real** export, `value` carries Neo4j `min_val` (a datasheet bound), `tolerance_pct` and `source.page` are often null, and some metrics may be `UNKNOWN` when no graph property maps to that pin. See [project_context.md](project_context.md) for comparison semantics.

---

## Tests

From this directory (after `pip install -e ".[dev]"`):

```bash
# Offline suite (fake fixture; no Neo4j)
pytest -v

# Include live Neo4j export integration test
OPENFORGE_NEO4J_INTEGRATION=1 pytest -v
```

Current gate: **30 tests** (24 planner/tracing + 6 export).

---

## Regenerating the real knowledge export

The runtime service reads a static JSON file, not Neo4j directly. Refresh when the graph changes:

```bash
python -m query_planner.export_kg
# optional: --out fixtures/kg_export_real.json
```

Export joins live `ComponentInstance` / `ElectricalProperty` data through the hand-authored `fixtures/pin_metric_map.json` bridge. Components without a symbol mapping get `status: "UNKNOWN"` rather than fabricated values.

---

## Related documentation

- [docs/architecture.md](docs/architecture.md) — settled design (QPE, UNKNOWN, scoring, tracing, dual indexing)
- [project_context.md](project_context.md) — ecosystem role, Neo4j ground truth, decisions, open questions
- [change_log.md](change_log.md) — append-only implementation and discovery log
