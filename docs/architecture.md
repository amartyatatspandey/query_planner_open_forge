# Knowledge Graph Owner — Settled Architecture
### Query Planner · UNKNOWN Semantics · Explicit Scoring · Object Tracing · Dual Indexing
### One design, two deployments: OpenForge (production) and GroundTruth (hackathon)

---

## 0. The governing principle for this whole document

**The hackathon prototype must be a strict subset of the production architecture, not a parallel one-off.** Every mechanism below is specified once, at OpenForge scale, per the independent architecture review. GroundTruth's implementation is then just "the same mechanism, with a smaller template library and a smaller graph." This matters for a concrete reason: whatever you build in two days should be able to grow into the real thing later without a rewrite — no debt forward, applied to your own hackathon code, not just OpenForge's.

Where the review says "defer to Phase 4+" (vector search, full bi-temporal edges, cost-based planning), GroundTruth also defers them — a hackathon demo is not a reason to build ahead of a documented ADR. Where the review says "adopt now" (templates, explicit scoring, tracing, UNKNOWN semantics), GroundTruth adopts a minimal, real instance of each — not a placeholder, not a shortcut that looks similar but isn't the same mechanism.

Your five responsibilities map directly onto five sections of the review:

| Your item | Review section | OpenForge verdict |
|---|---|---|
| Query Planner | §3 (QPE) | Adopt — rule-table planner, no LLM inside the loop |
| Unknown semantics addition | §1.2(b) | Adopt — schema change, safety-critical |
| Explicit scoring | §2.3 | Adopt — replaces fusion/reranking entirely |
| Object tracing | §6 (TraceRecord) | Adopt — decision provenance, append-only |
| Dual indexing (bi-info embedding) | §1.1 / §2.4 | Deferred at OpenForge scale — but see §5 below for why a *scoped* version is legitimate for GroundTruth specifically |

---

## 1. Query Planner (QPE)

### Production shape (OpenForge)
```
ValidatedRequest {task, constraint_profile, artifact}
        │
        ▼
QUERY PLANNER (rule table; cost-aware interface, no cost model yet)
        │  plan = ordered template set + params + bounds
        ▼
QUERY EXECUTOR ──► Neo4j (authored schema; alias registry; UNKNOWN semantics)
        │  typed facts + spans — never a ranked list to fuse
        ▼
COVERAGE CHECK ──► {return | abstain+gap-report | unsat-core}
```
No LLM anywhere in this loop. The only LLM in the entire retrieval layer sits *upstream*, at intent parsing, where natural language becomes a validated structured request — that boundary is not yours to build; by the time a request reaches your Query Planner, it is already schema-valid.

### GroundTruth shape — same state machine, one template
This is not a simplified imitation of the QPE — it **is** the QPE, with a template library of size one and a request shape that's already fully structured (a list of component guess strings), so the "plan" step is trivial:

```
InfoRequest {component_guesses: [...]}
        │
        ▼
PLAN: for each guess, select template "lookup_component_by_name" (the only template that exists yet)
        │
        ▼
EXECUTE: look up each guess against kg_export.json
        │
        ▼
COVERAGE CHECK: found vs not-found per guess
        │
        ▼
RETURN: ComponentInfo[] — every guess accounted for, none silently dropped
```

**Why this still counts as "a planner" and not just a dictionary lookup:** the planner/executor split is what lets you add a second template later (e.g., "lookup by alias" — see §5) without PCBDetective's contract changing at all. The separation is the deliverable, even when there's only one template to select from today.

**Template contract (write this down now, even for one template — it's the pattern for every future one):**
```
Template: lookup_component_by_name
  id: "T001"
  version: 1
  input_schema: { component_guess: str }
  output_schema: ComponentInfo (§ existing PCBDetective contract)
  cost_class: "O(1) — direct dict/index lookup"
  test: given a known guess → exact expected ComponentInfo; given an unknown guess → found:false
```

---

## 2. UNKNOWN Semantics

### The problem this solves, stated exactly per the review
Absence of a fact in the graph means *"not ingested,"* not *"no constraint."* Collapsing those two into one is, per the review, "the single most dangerous silent failure for a defense-grade system." You already have the good instinct for this — your existing `found: false` field on `ComponentInfo` is a first, correct instance of this exact principle, applied at the component level. UNKNOWN semantics generalizes it to the **parameter level**, inside a component you *did* find.

### Production shape
Schema addition (requires Teams A/B/D sign-off — this is a shared-schema change, not a local one): every `PREDICTED_METRIC` a template could return must be distinguishable in one of three states, never just present/absent:
- **KNOWN** — value ingested, with provenance.
- **UNKNOWN** / `NOT_SPECIFIED_IN_SOURCE` — datasheet was parsed, and the parameter genuinely wasn't in it.
- *(implicit fourth state, not marked in-graph)* **NOT_YET_INGESTED** — nothing has looked at this yet; this is why the marker must be explicit rather than inferred from absence — a Cypher query can't tell "checked, and it's not there" from "never checked" unless the graph says so.

Consumer for the UNKNOWN state specifically: the solver escalates rather than silently passing when a safety-relevant parameter is UNKNOWN, and the review queue gets it as a gap-report item.

### GroundTruth shape — the same three states, on your two components
For LM358 and TLV6001, every metric you were planning to expose (`supply_voltage`, `output_voltage`) is presumably KNOWN — you've parsed real datasheets for these. But **build the field into `ComponentInfo` now regardless**, because it's what lets PCBDetective's `verdict()` produce a real `NO_KG_DATA`-equivalent status *per parameter*, not just per component:

```json
{
  "component_guess": "LM358",
  "found": true,
  "pins": [
    { "number": "8", "name": "V+",
      "metric": { "name": "supply_voltage", "status": "KNOWN", "value": 5.0, "unit": "V", "tolerance_pct": 5,
                  "source": { "doc": "LM358_datasheet_TI.pdf", "page": 3, "condition": "Vcc=5V" } } },
    { "number": "1", "name": "OUT1",
      "metric": { "name": "some_untested_parameter", "status": "UNKNOWN" } }
  ]
}
```
`status: "UNKNOWN"` on a metric means: don't fabricate a comparison. If PCBDetective ever asks about a parameter you genuinely don't have (rather than one that doesn't exist for that pin at all), returning `UNKNOWN` explicitly — instead of just omitting the metric object — is the difference between "we checked and don't know" and "we forgot to check," which is exactly the distinction the review calls the actual most dangerous failure mode. This is one extra enum field; build it now, it costs almost nothing and it's the correct schema shape either way.

---

## 3. Explicit Scoring

### Production shape
A versioned, named-feature scoring function replaces any fusion/reranking layer entirely, because at OpenForge's scale all retrieval is exact/template-based — there's no heterogeneous ranked list to fuse in the first place. Named features: spec-margin distance, provenance tier, extraction confidence, data completeness, revision freshness, sourcing signal. Weights live in config, are versioned, and every score is reproducible line-by-line from the trace.

### GroundTruth shape — this is PCBDetective's test-plan priority score, formalized properly
You already have an ad hoc version of this in the earlier design (`priority_score = (1 - confidence) * 0.5 + metric_criticality * 0.5`). Under this framework, that formula gets three fixes that make it a real instance of the pattern rather than a one-off:

1. **Name every feature explicitly**, don't inline them:
   - `identification_uncertainty` = `1 - confidence` (from the phone)
   - `metric_criticality` = fixed lookup table (`supply_voltage: 1.0`, `output_voltage: 0.6`, etc.)
   - `data_completeness` (new, thanks to §2) = fraction of this component's requested metrics that are `KNOWN` rather than `UNKNOWN`
2. **Version the weights** — put them in a small config block (`scoring_config_v1.json`), not hardcoded in PCBDetective's function body, so a future weight change is a config diff, not a code change.
3. **This score technically belongs to you, not PCBDetective** — since scoring is fundamentally "how good/trustworthy is this KG data," it fits naturally as a field *you* attach to each `ComponentInfo` (a `data_completeness` and `provenance_confidence` per component), and PCBDetective's `build_test_plan()` consumes your score as one input to its own priority ranking, rather than computing everything itself from raw confidence alone. This is a small contract addition worth agreeing with him: your `ComponentInfo` response includes a scoring block, he blends it with the phone's confidence.

```json
"scoring": {
  "function_version": 1,
  "data_completeness": 1.0,
  "provenance_tier": "datasheet_extracted"
}
```

---

## 4. Object Tracing (TraceRecord)

### Production shape
Every stage of retrieval emits an append-only `TraceRecord` (trace_id, plan, executed queries, results with provenance, scoring contributions, coverage outcome) to Postgres — never into the Neo4j schema, since traces are operational data, not knowledge. This is what makes every recommendation reconstructible offline, which is the DRDO-review requirement the whole doctrine serves.

### GroundTruth shape — one flat trace object per request, logged to a file
You don't need Postgres for a two-day demo — an append-only JSON-lines file is the same doctrine at hackathon scale:
```json
{
  "trace_id": "trace_0007",
  "timestamp": "...",
  "request": { "component_guesses": ["LM358", "TLV6001"] },
  "plan": { "template_id": "T001", "template_version": 1 },
  "results": [
    { "component_guess": "LM358", "found": true, "metrics_returned": ["supply_voltage", "output_voltage"] },
    { "component_guess": "TLV6001", "found": true, "metrics_returned": ["supply_voltage", "output_voltage"] }
  ],
  "coverage": { "satisfied": ["LM358", "TLV6001"], "unknown": [], "missing": [] },
  "outcome": "RETURNED"
}
```
Append one line per request to `query_planner_traces.jsonl`. This is a genuinely good demo artifact too — if a judge asks "how do you know this isn't hallucinated," you can show the literal trace log proving every returned fact came from a specific template execution against a specific file, not a generative guess.

---

## 5. Dual Indexing (bi-info embedding for semantic traversal)

**Be precise about what this is and isn't, because the review explicitly defers this at OpenForge scale — you're not overriding that, you're building a narrowly scoped instance for a different, smaller reason.**

### Why it's deferred at OpenForge scale
Full semantic/vector recall exists to handle vocabulary mismatch across a large, growing datasheet corpus — and the review's position is: build the deterministic **alias registry** first (§1.2a — canonical parameter names, e.g. "AOL" → "open_loop_gain"), because it solves 80% of what vector search is invoked for, deterministically and auditably. Vector search only earns promotion into the critical path once a measured trigger (vocabulary-miss rate on a golden query set) proves the alias registry isn't enough.

### Why a scoped version is legitimate for GroundTruth specifically
Your phone's vision model won't always output the exact canonical string your KG uses as a key — an OCR read of a package marking might come back as `"LM358N"`, `"LM 358"`, or a slightly garbled string, none of which are wrong, just not an exact dictionary hit. This is **exactly** the alias-resolution problem from §1.2a, at a tiny scale (2 components, a handful of known marking variants) — not a request for open-ended semantic search. So: build the **alias registry**, not embeddings, and call it dual indexing only in the sense of "two lookup paths," not "two statistical retrieval channels."

**Dual indexing, GroundTruth version:**
```
lookup(component_guess):
    1. exact match against kg_export.json keys        (primary index)
    2. if no exact match → alias table lookup          (secondary index)
       { "LM358N": "LM358", "LM 358": "LM358", "TLV6001A": "TLV6001" }
    3. if neither hits → found: false
```
This is a flat dict you hand-author from the actual marking variants you expect the vision model to produce (test this against real photos of your two components before the demo, don't guess the variants). It is deterministic, auditable, costs nothing to build, and it is the *correct* first move per the review's own reasoning — not a shortcut you're taking because embeddings would be too slow to build in two days, but the actually-correct architecture at this scale.

**What NOT to build:** an embedding model, a vector DB, fuzzy/cosine-similarity matching. If you find the alias table growing unmanageably (it won't, at 2 components), that's the trigger condition the review names for revisiting — not something to pre-empt now.

---

## 6. Settled Contract — extending what PCBDetective already expects

Everything above folds into the existing `/query_components` response with three additive fields — nothing breaks his existing consumption code, since Pydantic/FastAPI models can gain optional fields safely:

```json
{
  "results": [
    {
      "component_guess": "LM358",
      "found": true,
      "resolved_via": "exact",
      "pins": [
        { "number": "8", "name": "V+",
          "metric": { "name": "supply_voltage", "status": "KNOWN", "value": 5.0, "unit": "V", "tolerance_pct": 5,
                      "source": { "doc": "LM358_datasheet_TI.pdf", "page": 3, "condition": "Vcc=5V" } } }
      ],
      "scoring": { "function_version": 1, "data_completeness": 1.0, "provenance_tier": "datasheet_extracted" }
    },
    {
      "component_guess": "LM358N",
      "found": true,
      "resolved_via": "alias",
      "pins": [ "...same as LM358, via alias table..." ],
      "scoring": { "function_version": 1, "data_completeness": 1.0, "provenance_tier": "datasheet_extracted" }
    }
  ]
}
```
`resolved_via` is new and small but worth including — it's the field that makes §5's dual-indexing decision auditable in the trace, rather than invisible.

---

## 7. Build order for the hackathon (do these in this sequence)

1. **Template + planner skeleton first** (§1) — get the one-template QPE state machine working against a hand-typed fake `kg_export.json`, returning the extended contract shape from §6 with hardcoded `KNOWN` statuses and `resolved_via: "exact"`. This proves the shape end-to-end before any real logic exists.
2. **UNKNOWN semantics** (§2) — add the `status` enum to your real metric export; you likely won't hit a genuine `UNKNOWN` case with only two well-characterized components, but the field must exist and be wired so PCBDetective's `verdict()` can branch on it correctly.
3. **Alias table** (§5) — hand-author it from real marking-variant photos, wire it as the fallback path, test both `resolved_via` outcomes.
4. **Explicit scoring block** (§3) — attach the `scoring` object; this is the smallest piece of new logic (a completeness fraction and a static provenance tier lookup).
5. **TraceRecord logging** (§4) — wrap the whole request handler to append one line per request; do this last since it's pure observability and touches nothing else's correctness.
6. **Wire the real Neo4j-exported `kg_export.json`** last, exactly as before — a zero-code-change swap if every step above was built against the fake file's shape.

## 8. What explicitly stays out of scope for the hackathon (per the review's own verdicts — don't second-guess these under time pressure)
- No embeddings, no vector DB, no cosine similarity — §5 is a dict, not a model.
- No cost-based query planning — one template, no cost model needed.
- No LLM anywhere in the Query Planner — planning and scoring are both pure, deterministic code.
- No bi-temporal versioning — you have one datasheet revision per component for the demo; this is a real Phase 4+ concern, not a hackathon one.
- No Postgres — a JSON-lines file is the correct-at-this-scale instance of the same tracing doctrine, not a lesser substitute.