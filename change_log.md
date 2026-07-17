# Query Planner — Change Log
### Append-only. Every schema change, code change, and verified-vs-assumed fact goes here, in order.

Format per entry: `[STATUS] Date/Step — What changed — Verified how — Open questions`
STATUS one of: `DONE`, `BLOCKED`, `SUPERSEDED`, `ASSUMPTION-UNVERIFIED`

---

## Step 1 — Query Planner skeleton (exact-match lookup)
**[DONE]** 2026-07-17
- Added `query_planner/models.py` (locked Pydantic contract), `planner.py` (`plan_and_execute`, exact-key only), `app.py` (`POST /query_components`), `fixtures/kg_export_fake.json` (hand-typed, 2 components), `requirements.txt`, `tests/test_planner.py`.
- Contract fields locked: `InfoRequest`, `SourceCitation`, `Metric` (with `status: KNOWN|UNKNOWN`), `Pin`, `Scoring`, `ComponentInfo` (`resolved_via: exact|alias`), `InfoResponse`.
- Verified: 6/6 tests pass, manual curl confirmed 200 + correct fields.
- Built against a **fake fixture**, not live Neo4j data. This was always the intended order (contract-first, real data last) — not a shortcut.

## Step 2 — Alias table (dual indexing)
**[DONE]** 2026-07-17
- Added `fixtures/alias_table.json` (5 hand-authored marking-variant → canonical mappings: `LM358N`/`LM 358`/`LM358P` → LM358; `TLV6001A`/`TLV 6001` → TLV6001).
- Updated `planner.py`: lookup order exact key → alias table → not-found. Dangling alias entries degrade to `found=False` with a logged warning, never a crash. `component_guess` in the response stays the originally requested string when resolved via alias.
- Updated `app.py` to load and pass `ALIAS_TABLE`.
- Verified: 11/11 tests pass (6 from Step 1 unmodified + 5 new).
- Still against the fake fixture. No fuzzy/embedding deps added.

## Step 3 — Explicit scoring
**[DONE]** 2026-07-17
- Added `scoring_config.json` (versioned `function_version` + `provenance_tier_default`), `scoring.py` (`compute_scoring` — pure, `data_completeness = known_pins / total_pins`, guarded against zero-pin division).
- Added a genuine partial-completeness case to `kg_export_fake.json` (TLV6001 pin 2 `IN-`, `status: "UNKNOWN"`) so the completeness fraction had a real non-trivial case (2/3), not just a placeholder always returning 1.0.
- Replaced hardcoded placeholder scoring in `planner.py` with `compute_scoring`; `app.py` loads and passes `SCORING_CONFIG`.
- Verified: 17/17 tests pass. No existing TLV6001 pin-count assertions needed updating.
- Still against the fake fixture.

## Step 4 — Object tracing (TraceRecord)
**[DONE]** 2026-07-17
- Added `tracing.py` (`build_trace_record` — pure; `append_trace` — fail-soft JSONL writer, never raises). Wired one trace emission per `/query_components` call in `app.py`, purely as a side effect — response body provably unchanged (explicit test for this).
- Added `tests/test_tracing.py` (7 tests). Added `query_planner_traces.jsonl` to root `.gitignore`.
- Trace shape: `trace_id`, `timestamp`, `request`, `plan` (T001/v1), per-result `metrics_returned` (KNOWN only), `coverage.{satisfied,unknown=[],missing}`, `outcome: RETURNED`.
- Verified: 24/24 tests pass (17 existing unmodified + 7 new).
- Still against the fake fixture.

**Milestone: all five architecture items (planner, UNKNOWN semantics schema support, explicit scoring, object tracing, dual indexing) are implemented and tested against the fake fixture.** Real-data wiring was deliberately deferred to a final step — see below for why that deferral just paid off.

---

## Pre-export verification — GOVERNED_BY schema check
**[BLOCKED → SUPERSEDED by Live schema discovery]** 2026-07-17
- Before writing the real Neo4j export, ran a read-only diagnostic to confirm the `PREDICTED_METRIC` property key and check for cross-component wiring in `GOVERNED_BY` edges — both flagged as unresolved during the earlier (pre-dates-this-log) schema addition work.
- **Result: labels `Component`, `PREDICTED_METRIC`, `PhysicalPin`, and relationship type `GOVERNED_BY` do not exist in the live DB at all.** The verification schema overlay from that earlier work was never actually run against this instance (or ran against a different one).
- This invalidated the plan to "just fix the property key and re-run" — the problem was one level deeper than assumed.
- Steps 3–4 of that diagnostic (cross-wiring / expected edge count) were skipped because `GOVERNED_BY` count was 0.

## Live schema discovery
**[DONE — ground truth established]** 2026-07-17
- Ran a full, assumption-free inventory against the live DB (`bolt://localhost:7687`, open_forge Neo4j).
- **Real labels:** `ComponentInstance`, `ComponentType`, `DesignMethodology`, `ElectricalProperty`, `FunctionalBlock`, `KGNode`, `Pin`, `Topology`.
- **Real relationship types:** `HAS_PROPERTY`, `PART_OF`, `REQUIRES`.
- **Confirmed shape:**
  - `(:ComponentInstance)-[:HAS_PROPERTY]->(:Pin)` — component to pins (279 edges observed). No `HAS_PIN` exists.
  - `(:ComponentInstance)-[:HAS_PROPERTY]->(:ElectricalProperty)` — component to electrical values (177 edges observed). **Not pin-scoped** — there is no `Pin`→`ElectricalProperty` edge at all (0 rows).
  - Identity: `ComponentInstance.label` holds the canonical name (e.g. `"LM358"`), not a separate `name` property. Two instances: LM358 (SOIC-8), TLV6001 (SOT-23-5).
  - `Pin` naming is inverted from naive assumption: `pin_number` holds the *symbolic* name (e.g. `"OUT"`, `"V+"`), `raw_name`/`label` hold the *numeric* pin position (e.g. `"1"`, `"4"`).
  - `ElectricalProperty` carries `symbol` (e.g. `VOS`, `IB`, `PSRR`), `unit`, `min_val`, optional `conditions`, plus `source` (a sha256-like hash, **not** a filename), `confidence`, `extraction_method`.
- **Provenance is partial, not a separate subsystem:** no `DERIVED_FROM`-equivalent relationship or citation node exists. `source` is a hash (traceable in principle, but not human-readable page/doc info directly), `conditions` is present on ~74% of properties (131/177), and there is no page number or datasheet filename field anywhere in this data.
- **Orphan check: clean.** `Component`, `PhysicalPin`, `PREDICTED_METRIC` all return 0 nodes — the old overlay schema was never actually written to this DB. Nothing to clean up.
- **Confirmed absent (do not assume these exist going forward):** pin-level electrical values (properties are component-level only, not per-pin), human-readable provenance (doc/page), any `HAS_PIN`/`GOVERNED_BY`/`DERIVED_FROM` relationship type.

### Open questions raised (RESOLVED in Step 5 — see below)
1. **Electrical properties aren't pin-scoped** → resolved by hand-authored `pin_metric_map.json`.
2. **`source` is a hash, not a citation** → resolved by hash→PDF filename lookup from `import_verified_datasheets.py` paths; `page` stays null.
3. **`min_val` may be a bound, not nominal±tolerance** → confirmed by bounds discovery (next entry); export maps `min_val`→`value` with `tolerance_pct=null`; comparison semantics left open for PCBDetective.

---

## ElectricalProperty bounds discovery
**[DONE]** 2026-07-17
- Read-only inventory of all 177 `ElectricalProperty` node keys and bound-related fields.
- **Full key frequencies:** `created_at`, `confidence`, `extraction_method`, `node_type`, `source`, `id`, `min_val`, `label`, `properties_json`, `symbol`, `section_type`, `layer` all at 177; `unit` at 176; `conditions` at 131. Exactly 14 distinct keys.
- **Bound-related keys checked and ABSENT:** `max_val`, `max`, `min`, `nominal_val`, `typical_val`, `typ_val`, `tolerance`, `tolerance_pct`, `value`. Only `min_val` exists (177/177).
- `properties_json` inner keys mirror the same set — no hidden max/typ/tol there either.
- **Component counts:** LM358 → 154 properties; TLV6001 → 23. All `max_val` null.
- **Verdict:** comparison logic cannot be (a) `value ± tolerance_pct` or (b) `[min_val, max_val]` from this data alone. `min_val` is semantically ambiguous by symbol family (floor-like vs ceiling-like). Uniform band logic is not supported.

## section_type value inspection
**[DONE]** 2026-07-17
- Checked whether `section_type` encodes min/max/typical or datasheet-table semantics.
- **Distinct values:** only `"other"` → 177/177. Nodes with null/missing `section_type`: 0.
- Per-symbol consistency (VOS, IB, IOS, en, PSRR, AOL, GBW, CMRR, Phase_margin, VCM, VO): all rows carry `"other"` only — never more than one value per symbol.
- By component: LM358 × 154 `"other"`; TLV6001 × 23 `"other"`.
- **Verdict:** `section_type` does **not** resolve the `min_val` ambiguity. It is an uninformative constant placeholder. Do not use it for comparison semantics.

---

## Step 5 — Real Neo4j export wiring (architecture.md §7 step 6)
**[DONE]** 2026-07-17
- Decisions (from plan review): **preserve the ComponentInfo/Metric contract** (transform real data to fit); **hash→filename provenance** (`page` stays null).

### Files added / changed
| Path | Change |
|---|---|
| `models.py` | `SourceCitation.page` and `condition` → `Optional[...] = None` (backward-compatible) |
| `fixtures/pin_metric_map.json` | **New.** Hand-authored bridge: pin → `{name, symbol, metric_name}` + `source_hash`/`source_doc` per component |
| `export_kg.py` | **New.** Read-only Cypher + pin-map join → writes `fixtures/kg_export_real.json`. No MERGE/CREATE |
| `fixtures/kg_export_real.json` | **New.** Generated export (2 components, 3 KNOWN, 1 UNKNOWN) |
| `app.py` | Loads `kg_export_real.json` when `KG_FIXTURE=real`, else `kg_export_fake.json` (default) |
| `tests/test_export.py` | **New.** 5 offline tests + 1 Neo4j integration test gated on `OPENFORGE_NEO4J_INTEGRATION=1` |
| `requirements.txt` | Added `neo4j` (needed for export script / integration test) |

### Pin-metric map (exact)
- **LM358** (`source_doc` = `59b9d771…dfd3.pdf`): pin `8` V+ → `symbol: null` / `supply_voltage` (UNKNOWN — no `VS` in live graph); pin `1` OUT1 → `VO` / `output_voltage`.
- **TLV6001** (`source_doc` = `63cfa8d5…0aa4.pdf`): pin `5` V+ → `VS` / `supply_voltage`; pin `1` OUT → `VO` / `output_voltage`.

### Export semantics
- KNOWN: `value = min_val`, `unit` from property, `tolerance_pct = null`, `source = {doc: PDF filename, page: null, condition: conditions or null}`.
- UNKNOWN: when `symbol` is null or not found among that component’s properties — never fabricate a value.
- Hash→filename sourced from `open_forge/scripts/import_verified_datasheets.py` `PDFS` paths (`data/datasheets/<sha256>.pdf`).

### How to regenerate / run
```bash
# Neo4j must be up (docker compose -f open_forge/docker/neo4j/docker-compose.yml up -d)
PYTHONPATH=. python -m query_planner.export_kg
KG_FIXTURE=real PYTHONPATH=. uvicorn query_planner.app:app --port 8000
OPENFORGE_NEO4J_INTEGRATION=1 PYTHONPATH=. pytest tests/test_export.py -v
```

### Verified
- Offline: 29 passed (24 prior + 5 new export tests); with integration env: **30/30**.
- Manual curl with `KG_FIXTURE=real`: LM358 found (supply UNKNOWN, output KNOWN 1.35 V, completeness 0.5); TLV6001 found (both KNOWN, completeness 1.0).

### Open question for PCBDetective (do not silently invent comparison logic)
**`Metric.value` from the real export currently carries `ElectricalProperty.min_val` — a datasheet bound, not a nominal expected value.** `tolerance_pct` and `source.page` are null. PCBDetective's `verdict()` must treat `value` as a bound (e.g. floor/ceiling depending on the metric family), **not** as `value ± tolerance_pct`. Uniform band/tolerance comparison is not supported by the live data shape. Coordinate before writing comparison code.

**Milestone: architecture.md §0–§8 GroundTruth build complete** — planner, UNKNOWN semantics, scoring, tracing, dual indexing, and real Neo4j export wiring all in place.

---

## Pin.metric → Pin.metrics (BREAKING CONTRACT CHANGE)
**[DONE]** 2026-07-17
- VO/VS confirmed via manual datasheet check to represent multiple distinct real parameters
  (LM358 VOH/VOL; TLV6001 two load-condition output rows), not one — tracked separately now.
- Pin.metric (singular) → Pin.metrics (list). Metric gained bound_type, value_max, condition,
  manually_sourced fields.
- LM358 supply_voltage is a manually_sourced override (Rec. Op. Conditions, p.5) — confirmed
  parser gap, not fabricated, not graph-derived.
- scoring.py completeness now computed per-metric, not per-pin.
- **BREAKING: PCBDetective's verdict() logic must be updated — it currently assumes one metric
  per pin. This must be communicated to that engineer before he next touches verdict() or the
  test-plan builder, since TestPlanItem generation and comparison logic both need to iterate
  metrics per pin now, not assume a single value.**

### Step 1 live-graph findings (before edit)
- LM358: `VO`, `VO#2`–`VO#8` exist, but values/conditions do **not** match verified VOH (Min 27V)
  or VOL (Max 20mV). No `VOH`/`VOL` symbols. Parser accuracy/collapse gap — export uses manual
  datasheet values with `symbol: null`.
- TLV6001: single `VO` matches light-load row (0.005V, RL=100kΩ). No second VO-family node for
  RL=2kΩ heavy-load row — **parser-collapsing gap**. `VS` present (min_val 1.8V only; range
  Max 5.5V from datasheet p.9 carried in the map).
- LM358: no `VS` / supply symbol — confirmed parser gap; hand-sourced override as specified.

### Verified
- 31 passed, 1 skipped (Neo4j integration gated). `kg_export_real.json`: 6 KNOWN metrics
  (LM358 supply override + VOH + VOL; TLV6001 VS range + light/heavy output).

Final QA pass — export verified consistent, docs updated. KG-side work complete pending PCBDetective's verdict() update.
Fixed manually_sourced flags on 3 metrics (QA-caught) — LM358 VOH/VOL and TLV6001 heavy-load now correctly flagged as hand-verified, not graph-derived.

---

## Documentation
**[DONE]** 2026-07-17
- Added `README.md` — setup, run, API, tests, env vars, export workflow.
- Added `project_context.md` — ecosystem role, Neo4j ground truth, bridges, open questions, status (living doc; update when contracts or graph shape change).

---

## Standalone plug-and-play packaging
**[DONE]** 2026-07-18
- Added in-repo `requirements.txt` (fastapi, pydantic, uvicorn, neo4j, httpx, pytest) so a GitHub clone no longer depends on the PCB_ECOSYSTEM root file.
- Added `pyproject.toml` with `pip install -e ".[dev]"` (package-dir maps this repo root → `query_planner`) so imports work regardless of clone folder name.
- Added `.gitignore`; stopped tracking `__pycache__`.
- Moved test suite into `tests/` inside this repo (paths fixed for local fixtures); `tests/conftest.py` keeps ecosystem layout working without editable install when the folder is named `query_planner`.
- README Setup/Run/Tests rewritten for standalone clone first.
