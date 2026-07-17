# Query Planner — Project Context

Living reference for where this service sits in the PCB ecosystem, what data it assumes, what has been verified against the live knowledge graph, and what remains unresolved. Update this file when contracts, consumers, or graph shape change.

For implementation history, see [change_log.md](change_log.md). For design intent and production alignment, see [docs/architecture.md](docs/architecture.md).

---

## Role in the PCB ecosystem

| Actor | Relationship |
|---|---|
| **PCBDetective** (Arduino UNO Q) | **Consumer.** POSTs `component_guesses` from vision/OCR over the LAN; uses returned pin metrics and scoring for test-plan priority and physical verification |
| **Phone / vision engineer** | **Upstream.** Produces marking strings that may not be exact canonical part numbers |
| **OpenForge knowledge graph** (Neo4j) | **Source of truth** for datasheet-derived electrical properties; exported offline into this service |
| **Query Planner** (this service) | **Knowledge retrieval boundary.** Structured request in, typed `ComponentInfo` out — no LLM, no fusion, no ranking |

This folder is a **standalone service** within `PCB_ECOSYSTEM`. It does not modify PCBDetective, OpenForge application code, or the phone/vision codebase.

---

## Design principles (non-negotiable)

1. **Deterministic retrieval** — exact dict lookup and explicit alias table only; no embeddings or fuzzy matching.
2. **Planner / executor split** — even with one template today (`T001: lookup_component_by_name`), the boundary is real so new templates can be added without changing PCBDetective's HTTP contract.
3. **UNKNOWN is explicit** — `found: false` at component level; `status: UNKNOWN` at metric level. Never conflate "not ingested" with "not in source."
4. **Scoring is inspectable** — named features, versioned config file, reproducible from trace + config.
5. **Tracing is observability-only** — append-only JSONL; must never change API responses or crash requests.
6. **Runtime is static** — request path reads pre-exported JSON; Neo4j is consulted only by `export_kg.py`.

---

## Request / response contract (locked)

Defined in `models.py`. PCBDetective depends on these field names.

**Request:** `InfoRequest.component_guesses: list[str]`

**Per result (`ComponentInfo`):**

| Field | Meaning |
|---|---|
| `component_guess` | Original string requested (preserved through alias resolution) |
| `found` | Whether the component resolved in the knowledge export |
| `resolved_via` | `exact`, `alias`, or null |
| `pins` | Pin-level metrics (see below) |
| `scoring` | Data quality block; null when not found |

**Per pin metric (`Metric`):**

| Field | Meaning |
|---|---|
| `name` | Logical metric id (e.g. `supply_voltage`, `output_voltage`) |
| `status` | `KNOWN` or `UNKNOWN` |
| `value`, `unit`, `tolerance_pct` | Populated when KNOWN; optional when UNKNOWN |
| `source` | `SourceCitation`: `doc`, optional `page`, optional `condition` |

---

## Data pipeline

```
OpenForge Neo4j (ComponentInstance, ElectricalProperty, Pin)
        │
        │  export_kg.py  (read-only Cypher + pin_metric_map.json)
        ▼
fixtures/kg_export_real.json
        │
        │  app.py loads at startup (KG_FIXTURE=real)
        ▼
plan_and_execute → scoring → trace → HTTP response
```

**Default dev/test path** uses `fixtures/kg_export_fake.json` (hand-typed, includes tolerance/page examples) so tests run without Neo4j.

---

## Live Neo4j ground truth (verified 2026-07-17)

These facts come from read-only discovery against the OpenForge instance. Do not assume labels or relationships from older schema sketches.

### Labels present

`ComponentInstance`, `ComponentType`, `DesignMethodology`, `ElectricalProperty`, `FunctionalBlock`, `KGNode`, `Pin`, `Topology`

### Relationship types present

`HAS_PROPERTY`, `PART_OF`, `REQUIRES`

### Shape that matters for export

```
(:ComponentInstance {label: "LM358"|"TLV6001"})
  -[:HAS_PROPERTY]-> (:Pin)              # 279 edges total
  -[:HAS_PROPERTY]-> (:ElectricalProperty)   # 177 edges; NOT pin-scoped
```

- **Identity:** `ComponentInstance.label` (not `name`).
- **Pin naming (inverted vs naive expectation):** `pin_number` = symbolic (`OUT`, `V+`); `raw_name` / `label` = numeric position.
- **ElectricalProperty:** `symbol`, `min_val`, `unit`, optional `conditions`, `source` (PDF SHA-256 hash), `section_type` (always `"other"` — uninformative).

### Absent in live DB (do not code against)

- `Component`, `PhysicalPin`, `PREDICTED_METRIC`, `HAS_PIN`, `GOVERNED_BY`, `DERIVED_FROM`
- `Pin` → `ElectricalProperty` edges (count = 0)
- `max_val`, `tolerance_pct`, `nominal_val`, `typical_val` on properties
- Datasheet page numbers in the graph

---

## Bridges (hand-authored, auditable)

Because the graph does not pin-scope electrical properties, the export uses explicit mapping files — same philosophy as the alias table.

### `fixtures/alias_table.json`

Marking variant → canonical export key. Lookup order: exact → alias → not-found.

Current entries: `LM358N`, `LM 358`, `LM358P` → `LM358`; `TLV6001A`, `TLV 6001` → `TLV6001`.

### `fixtures/pin_metric_map.json`

Per demo component: which physical pin maps to which `ElectricalProperty.symbol` and logical `metric_name`.

| Component | Pin | Name | Symbol | Metric | Export status |
|---|---|---|---|---|---|
| LM358 | 8 | V+ | *(none)* | supply_voltage | UNKNOWN — no `VS` in graph |
| LM358 | 1 | OUT1 | VO | output_voltage | KNOWN |
| TLV6001 | 5 | V+ | VS | supply_voltage | KNOWN |
| TLV6001 | 1 | OUT | VO | output_voltage | KNOWN |

Expand this file when adding components or demo pins — not by inferring from noisy extracted pin tables.

### Provenance: hash → filename

`ElectricalProperty.source` is a SHA-256 of the source PDF. Filenames are known from `open_forge/scripts/import_verified_datasheets.py`:

- LM358: `59b9d771f16172e21fea46d4e29576c608e55646008434bc126f1ca93917dfd3.pdf`
- TLV6001: `63cfa8d56166a74bc9e16c85c3bfef259dfaa4b02aed852d94de1dacf68e0aa4.pdf`

`source.page` is always null in the real export (no page data in graph).

---

## Scoring (current)

Config: `scoring_config.json` v1.

- `data_completeness` = fraction of pins with `metric.status == "KNOWN"`
- `provenance_tier` = static `datasheet_extracted` from config
- `function_version` = config version id

PCBDetective may blend this with phone-side confidence for test-plan priority; the score describes **KG data quality**, not identification certainty.

---

## Tracing (current)

One append-only JSON line per `/query_components` call → `query_planner_traces.jsonl` (default).

Includes: `trace_id`, `timestamp`, `request`, `plan` (`T001` v1), per-result summary, `coverage.{satisfied, unknown, missing}`, `outcome: RETURNED`.

`coverage.unknown` is reserved (empty list today) for future per-parameter UNKNOWN rollups.

---

## Open questions (coordinate before downstream work)

### 1. Comparison semantics for PCBDetective `verdict()`

Real export maps `ElectricalProperty.min_val` → `Metric.value`. That field is a **datasheet bound**, not a nominal expected value. `tolerance_pct` is null. Uniform `value ± tolerance_pct` or `[min, max]` band logic is **not** supported by the live data.

PCBDetective must define per-metric-family comparison rules (floor vs ceiling vs range) before physical PASS/MISMATCH verdicts are trustworthy.

### 2. LM358 supply voltage gap

No `VS` (or equivalent supply symbol) exists for LM358 in the live graph. The V+ pin correctly returns `UNKNOWN` until the graph or `pin_metric_map.json` is updated with a valid symbol mapping.

### 3. Pin table noise in Neo4j

Extracted `Pin` nodes include package-table artifacts (hundreds per component). Demo pin numbers in `pin_metric_map.json` come from datasheet pinouts, not from bulk pin import.

### 4. Future template library

Only `T001` exists. Additional templates (e.g. constraint lookup, cross-reference) should extend `planner.py` without changing `InfoResponse` shape.

---

## Status

| Area | State |
|---|---|
| QPE skeleton + contract | Complete |
| Alias table (dual indexing) | Complete |
| UNKNOWN semantics (schema + export) | Complete |
| Explicit scoring | Complete |
| TraceRecord logging | Complete |
| Real Neo4j export wiring | Complete |
| Test gate | 30/30 (with `OPENFORGE_NEO4J_INTEGRATION=1`) |

**Build milestone:** architecture items through real export wiring are implemented. Remaining work is ecosystem integration (PCBDetective comparison logic) and graph/data quality improvements (LM358 supply symbol, page provenance if ever ingested).

---

## Quick links

- Run service: see [README.md](README.md)
- Architecture: [docs/architecture.md](docs/architecture.md)
- History: [change_log.md](change_log.md)
- OpenForge Neo4j: `open_forge/docker/neo4j/`
- Verified datasheet import: `open_forge/scripts/import_verified_datasheets.py`
