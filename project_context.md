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
| `pins` | Pin-level metrics — each pin has `metrics: list[Metric]` (not a singular `metric`) |
| `scoring` | Data quality block; null when not found |

**Per pin (`Pin`):** `number`, `name`, `metrics: list[Metric]`

**Per metric (`Metric`):**

| Field | Meaning |
|---|---|
| `name` | Logical metric id (e.g. `supply_voltage`, `output_voltage_high`) |
| `status` | `KNOWN` or `UNKNOWN` |
| `bound_type` | `min` / `max` / `range` / `typical` when KNOWN — tells PCBDetective how to interpret `value` |
| `value`, `value_max` | Bound payload: `range` uses both; other bound types use `value` only |
| `unit`, `tolerance_pct` | Unit when KNOWN; `tolerance_pct` often null in the real export |
| `condition` | Human-readable measurement condition (may also appear under `source.condition`) |
| `source` | `SourceCitation`: `doc`, optional `page`, optional `condition` |
| `manually_sourced` | `true` only for hand-authored datasheet overrides (not graph-derived) |

**Breaking for PCBDetective:** `verdict()` / test-plan builders must iterate `pin.metrics`, not assume one metric per pin.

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

Per demo component: each pin holds a **list** of sub-parameter definitions (`metrics[]`), each with `metric_name`, optional graph `symbol`, `bound_type`, verified values, `condition`, `source_page`, and optional `manually_sourced`.

| Component | Pin | Name | Metric | Bound | Export status |
|---|---|---|---|---|---|
| LM358 | 8 | V+ | supply_voltage | range 3–32 V | KNOWN, `manually_sourced` (no `VS` in graph) |
| LM358 | 1 | OUT1 | output_voltage_high | min 27 V | KNOWN, `manually_sourced` (graph `VO*` did not match) |
| LM358 | 1 | OUT1 | output_voltage_low | max 0.02 V | KNOWN, `manually_sourced` (no matching `VOL`) |
| TLV6001 | 5 | V+ | supply_voltage | range 1.8–5.5 V | KNOWN, graph-derived (`VS`) |
| TLV6001 | 1 | OUT | output_voltage_light_load | typical 0.005 V | KNOWN, graph-derived (`VO`, RL=100kΩ) |
| TLV6001 | 1 | OUT | output_voltage_heavy_load | max 0.1 V | KNOWN, `manually_sourced` (no second graph row) |

**Real export tally:** **6 KNOWN (4 manually_sourced, 2 graph-derived) / 0 UNKNOWN**.

Expand this file when adding components or demo pins — not by inferring from noisy extracted pin tables.

### Provenance: hash → filename

`ElectricalProperty.source` is a SHA-256 of the source PDF. Filenames are known from `open_forge/scripts/import_verified_datasheets.py`:

- LM358: `59b9d771f16172e21fea46d4e29576c608e55646008434bc126f1ca93917dfd3.pdf`
- TLV6001: `63cfa8d56166a74bc9e16c85c3bfef259dfaa4b02aed852d94de1dacf68e0aa4.pdf`

Real-export `source.page` comes from hand-authored `source_page` in the pin map (graph has no page numbers).

---

## Scoring (current)

Config: `scoring_config.json` v1.

- `data_completeness` = fraction of **metrics** with `status == "KNOWN"` (flattened across all pins' `metrics` lists)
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

### 1. Comparison semantics for PCBDetective `verdict()` — resolved on KG side; pending consumer update

**Resolved contract (KG export):** `Metric.value` is interpreted via `bound_type`:
- `min` → floor bound
- `max` → ceiling bound
- `range` → `[value, value_max]`
- `typical` → typical/nominal under `condition`

Uniform `value ± tolerance_pct` is **not** the comparison model. PCBDetective must iterate `pin.metrics` and apply bound-type rules before physical PASS/MISMATCH verdicts are trustworthy. **KG-side work is complete pending that `verdict()` update.**

### 2. Pin table noise in Neo4j

Extracted `Pin` nodes include package-table artifacts (hundreds per component). Demo pin numbers in `pin_metric_map.json` come from datasheet pinouts, not from bulk pin import.

### 3. Future template library

Only `T001` exists. Additional templates (e.g. constraint lookup, cross-reference) should extend `planner.py` without changing `InfoResponse` shape.

### 4. Parser gaps still open on the graph side (export workarounds in place)

- LM358: no supply `VS` symbol → `manually_sourced` override in export.
- LM358: `VO`/`VO#2`–`VO#8` exist but do not match verified VOH/VOL rows.
- TLV6001: only one `VO` row (light load); heavy-load row collapsed/missing in graph.

---

## Status

| Area | State |
|---|---|
| QPE skeleton + contract (`Pin.metrics`) | Complete |
| Alias table (dual indexing) | Complete |
| UNKNOWN semantics (schema + export) | Complete |
| Explicit scoring (per-metric completeness) | Complete |
| TraceRecord logging | Complete |
| Real Neo4j export wiring | Complete |
| Real export tally | **6 KNOWN (4 manually_sourced, 2 graph-derived) / 0 UNKNOWN** |
| Test gate | 31 passed + 1 Neo4j integration skipped (or 32/32 with `OPENFORGE_NEO4J_INTEGRATION=1`) |

**Build milestone:** KG-side GroundTruth export contract is complete. Remaining work is PCBDetective `verdict()` / test-plan iteration over `Pin.metrics`, plus optional graph/parser fixes for the VO/VS gaps above.

---

## Quick links

- Run service: see [README.md](README.md)
- Architecture: [docs/architecture.md](docs/architecture.md)
- History: [change_log.md](change_log.md)
- OpenForge Neo4j: `open_forge/docker/neo4j/`
- Verified datasheet import: `open_forge/scripts/import_verified_datasheets.py`
