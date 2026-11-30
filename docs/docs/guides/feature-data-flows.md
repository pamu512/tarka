# Feature data flows

How product features move data, who **decides**, and how outcomes affect downstream systems.

**Authority invariant:** `decision-api` (Rust JSON packs via `tarka_rule_engine`) owns allow / deny / flag / review actions. Advise (Shadow agent), investigation, and trend **advise**, escalate, draft, and cite — they never silently clear FLAG→ALLOW or auto-promote WASM.
Related: [repo-productionization-runbook](repo-productionization-runbook.md) · architecture canvas (IDE).

---

## 1. Synchronous evaluate (authoritative)

Analyst UI / SDK / merchant → nginx → **core-api** `/decisions` → **decision-api** evaluate pipeline.

Graph is a **hop**, not a hint blob. Identity is hop v1.2 `(tenant_id, vtype, id)`. Named edges stay named (`USES_DEVICE`, not rewritten to `RELATED`). Empty `GRAPH_SERVICE_URL` tags `graph:missing` / `graph:unconfigured` — hops off, **not sibling identity**; packs that need hops do not fire; neighbors are not invented. Evaluate never waits on graph. Hop packs stay `mode=shadow`. Live overlay effect only after promote gates pass (ungated → human Promote). Not GNN live.

```mermaid
flowchart TD
  Client[Client_SDK_or_UI]
  Nginx[frontend_nginx]
  Core[core-api]
  Dec[decision-api_evaluate]
  Feat[signal-api_features]
  Graph[graph-service_hop_v1_2]
  ML[signal-api_ml]
  Rust[tarka_rule_engine]
  Depth[depth_ring_lifecycle_partner]
  Snap[subgraph_snapshot]
  Atoms[graph_v1_pack_atoms]
  Out[action_score_audit_pack_why]
  AgeW[AGE_Person_Decision_fail_soft]
  Ctx[decision_context_SQLite_fail_soft]
  Left[leftovers_deny_review_only]

  Client --> Nginx --> Core --> Dec
  Dec --> Feat
  Dec --> Graph
  Dec --> ML
  Dec --> Depth
  Graph --> Snap
  Snap --> Atoms
  Atoms --> Rust
  Dec --> Rust
  Depth --> Out
  Rust --> Out
  Out --> AgeW
  Out --> Ctx
  Out --> Left
```

| Stage | Data in | Data out | Decision effect |
|-------|---------|----------|-----------------|
| Lists / tags | entity, tenant | whitelist/blacklist tags | Hard short-circuit possible |
| Features / ML | entity window | velocity, scores | Inputs to packs + fusion |
| Prior labels | `y_label` store | `label_delta` | Live score adjust; not allow/deny |
| Graph hop | Person / Device / instruments | named edges, hop view | `graph_v1` atoms (e.g. signed `USES_DEVICE` + multi-id / sibling) |
| Snapshot | hop that was actually returned | `subgraph_snapshot` + receipt | Replay / late-label / GNN export. Empty URL ⇒ `graph:missing` |
| Rules | packs + AST + hop atoms | hit list, pack-why, base action | Primary policy |
| Depth / ring / lifecycle / partner | vertical evidence | fused deltas | Adjust score / escalate. GNN overlay off unless holdout wins |
| Emit | — | `recommended_action`, audit, `trace_id` | Leftovers / Hunt / webhooks react |

Redis L1 (velocity counters) is not a production online FS. Empty `FEATURE_STORE_URL` = L2 off (`feature_source` is `l1` or `raw`); evaluate never calls L2. When the URL is set, evaluate GETs L2 with `as_of` and stamps `feature_source=l2` only on a hit. Miss/timeout fail-soft to `l1`/`raw` (not a hard evaluate fail, not a fake `l2`). L2 does not decide ALLOW/DENY/Promote/demote. `feast_class_claim_allowed` stays false — this serve is not a named vendor FS. See [feature-store-posture-v1](../../contracts/feature-store-posture-v1.md).

Optional L2 writers (same plane): when the URL is set, evaluate-seen events upsert L2 (`amount` / `event_count_1h` / `sum_amount_1h`) at the event `as_of` (`event_time` / `created_at` / …). Warehouse/export jsonl can `backfill_from_jsonl` — same tenant/entity/`as_of` replaces, does not double-append into a later PIT read. Empty `FEATURE_STORE_URL` = no L2 writes (writers no-op; serve stays `l2:off`). Writer errors or lag fail-soft: evaluate still returns a decision and does not wait on a remote writer. Writers do not decide ALLOW/DENY. This is not a required stream-processor SKU.

Golden PIT (offline): write at T1, then a later T2; replay `get_features(as_of=T1)` matches the T1 frozen features — T2 must not leak. Compare event-time, not string sort. `holdout_split` (and `apply_holdout_split` on ML export) is sidecar/offline only: the training split cannot include rows with `as_of >= cutoff`. Model never ALLOW/DENY/Promote/demote. `feast_class_claim_allowed` stays false. `GRAPH_GNN_BETA_URL` unset stays off.

Product field-registry overlays and maps persist in Postgres (`field_registry`, `field_maps`). Demo is bundled seed file/fixture; PUTs 403. Windows stay on `counter_manifest_v1.json`. See [field-registry-onboarding](field-registry-onboarding.md).

**Downstream of action:**

- `allow` — continue; fail-soft AGE Decision hop (rolling cap of 20 allow Decisions per Person). No leftover.
- `flag` — receipt + pack-why. No leftover.
- `review` / `deny` — leftover mint (`origin:evaluate`) + AGE `Person -RESULTED_IN-> Decision` + SQLite decision-context write (both fail-soft)
- `SHADOW_REVIEW` — orchestrator may call Shadow (ingest path)
- `block` / hold — enforcement adapters + audit

See also [decide-to-act-enforcement](decide-to-act-enforcement.md) · [decision-context-graph](decision-context-graph.md) · [gnn-label-loop](gnn-label-loop.md).

### Late label and GNN (offline)

Chargeback is a late label on the evaluate receipt, not a CRM. Serve stays off unless holdout beats `heuristic_v1`.

```mermaid
flowchart LR
  Rec[evaluate_receipt]
  Snap[subgraph_snapshot]
  Late[POST_v1_webhooks_late_label]
  Y[y_label_plus_why]
  Exp[export_labeled_rows]
  Gate[holdout_vs_heuristic_v1]
  Serve[GRAPH_GNN_BETA_URL]
  Overlay[ring_score_overlay]

  Rec --> Snap
  Late -->|trace_id_or_evaluation_token| Y
  Snap --> Exp
  Y --> Exp
  Exp --> Gate
  Gate -->|serve_allowed| Serve --> Overlay
  Gate -->|lose_or_no_edges| Off[serve_off_trainable_false]
```

Webhook binds `dispute_outcome` + `chargeback_class` (`FRAUD` / `FRIENDLY` / `SERVICE` / `UNKNOWN`) to the original receipt. It also accepts `label_kind` (`fp` / `fraud` / `other`) + `source` (`care` / `finance` / `crm` / `evaluate`) + optional `prior_override_id`. Follow-on evaluate is `label_source=evaluate` on a prior receipt for the same entity — one learning join, not a CRM case. FP on a restrictive receipt can open Observe soften work. It does not reconstruct features. No snapshot ⇒ label still recorded, `trainable: false`. Overlay never allow/denies. Lite compose must keep `GRAPH_GNN_BETA_URL` unset. A model does not evaluate.

---

## 2. Orchestrator ingest → decide → Shadow (v2)

```mermaid
flowchart TD
  In[POST_v1_ingest]
  Val[Validate_TransactionSchema]
  Eval[decision-api_evaluate]
  Branch{SHADOW_REVIEW?}
  Shadow[shadow_agent_analyze]
  GraphW[graph_ingest_optional]
  TrendW[trend_watch_enqueue]
  Resp[JSON_response]

  In --> Val --> Eval --> Branch
  Branch -->|yes| Shadow --> Resp
  Branch -->|no| Resp
  Eval --> GraphW
  Eval --> TrendW
```

| Knob | Effect |
|------|--------|
| `RULE_EVAL_BACKEND=decision_api` | Authoritative evaluate |
| `SHADOW_ACTION_MODULATION=escalate_only` | Shadow cannot clear to ALLOW |
| `TREND_WATCH_ON_INGEST=1` | Fire-and-forget watchlist upsert |
| Graph `signals_usable=false` | Omitted from Shadow context (no fake zeros) |

Compose (lab, not Day-1): `infra/deploy/docker-compose.v2-ingest.yml` (also under `infra/deploy/archive/`).

---

## 3. Leftovers, Hunt, brief, SAR

Work **arrives** on `GET /v1/leftovers` (desk `/leftovers`). Work **happens** on Hunt (`/graph`). Hold / release / resolve are Person acts (`POST /v1/entities/{id}/act`). Fat `/cases` stays hidden in lean; CaseDetail is SAR / dispute / QA.

A leftover is an open/investigating case with `entity_id` and label `act:hold` or `origin:evaluate`. `flag` and `allow` never mint leftovers. Evaluate mint on deny/review by default (`CASE_CREATE_ON_DENY_REVIEW` is opt-out).

Observe `/ops/shadow` folds leftover cost + leftover-extra helpfulness into Promote, and names a live `rule_id` that is slipping (`live_rule_slip`). A slip ping does not demote live. Human **Propose Demote** parks (live stays on) with actor + reason; **Confirm demote** is a separate human action that flips to Observe. Scout / BYO LLM get 403. One leftover cannot Promote. L2 leftover / HIL override mints an Observe draft (`mode=shadow`); an AI-authored draft needs a backtest pass first (`409 backtest_required`). Beachhead Observe seeds (promo / COD / payout / claims) stay Observe — seed ≠ live. The promo-stacking / first-order new-account Observe seed (promo with `first_order_promo` + `new_account`, or `coupon_stack`) is Observe and `observe_locked`; a missing flag never hits (fail-closed), and seed hits are not production loss-prevention evidence. The holiday return / INR / wardrobing Observe seed (refund with `wardrobing`, or delivery/refund with `false_inr` or `empty_box`) is Observe and `observe_locked`; a missing flag never hits (fail-closed), and seed hits are not production loss-prevention evidence.

```mermaid
flowchart TD
  Eval[evaluate_emit]
  Mint{deny_or_review?}
  Left[GET_v1_leftovers]
  Hunt[Hunt_graph]
  Hop[Person_RESULTED_IN_Decision]
  Inst[identifier_instruments]
  Act[POST_entities_act]
  Brief[case_brief_hook]
  SAR[validate_pre_filing]
  Worker[sar_transport_worker]

  Eval --> Mint
  Eval -->|fail_soft| Hop
  Eval -->|fail_soft| Inst
  Mint -->|yes| Left
  Left --> Hunt
  Hunt --> Hop
  Hunt --> Act
  Act -->|resolve| Y[y_label]
  Left --> Brief
  Left --> SAR
  SAR -->|ok| Worker
```

| Feature | Flow | Decision coupling |
|---------|------|-------------------|
| Leftover open | Evaluate mint (deny/review) or Hunt Hold | `origin:evaluate` / `act:hold` |
| Hunt hop | Person → Decision (`RESULTED_IN`); Decision → Payment/Login/Device/… (`BASED_ON`) | Story prefers hop outcome; audit is fallback |
| Instruments | email / phone / document / card / address | Search keys live on the instrument; later evaluate cannot steal a mailbox |
| Hunt act | Hold / release / resolve on the Person | `last_act` + leftover claim; resolve writes `y_label` |
| Observe promote | leftover extras + per-rule FP on `/ops/shadow` | Scout drafts drop when leftovers show they hurt; slip ping does not demote live |
| Propose Demote | human actor + reason on an active pack | Parks `lifecycle.demote`; Confirm flips to shadow. Model 403 |
| Case brief | Hook → markdown comment | Rejects `llm_used=true` |
| SAR | Depth-floor XML parse + TIN/report_id | Filing blocked on validation errors |
| Transport | NATS worker | No host ⇒ no fake SFTP success |

---

## 4. Investigation / AgentRun

```mermaid
flowchart TD
  UI[Investigation_UI]
  Agent[investigation-agent]
  Tools[tools_case_decision_graph]
  Ctx[context_assembler]
  Run[agent_run_store]
  Cite[citations]

  UI --> Agent --> Tools
  Tools --> Ctx --> Cite
  Agent --> Run
  Run --> UI
```

| Piece | Role vs decisions |
|-------|-------------------|
| Tools | Read case/decision/graph; never overwrite evaluate action |
| Context assembler | Grounds claims to evidence IDs |
| AgentRun | Persisted run for “View run” in Shadow chat rail |
| Offline LLM | Degraded reply — no invented metrics |

Nginx: `/api/investigation/` → investigation-agent.

---

## 5. Trend ops (advise-only)

```mermaid
flowchart TD
  Watch[watchlist_SQLite]
  Tick[POST_trend_tick]
  Base[EWMA_baselines]
  EvalT[trend_evaluate]
  Draft[draft_rule_wasm_ready_false]
  Ops[OpsCalibration_UI]
  Promote[promote_409]

  Watch --> Tick --> Base
  Base -->|min_N ready| EvalT --> Draft --> Ops
  Ops -->|reject_HIL| Draft
  Ops -->|promote| Promote
```

| Surface | Effect on production policy |
|---------|----------------------------|
| Draft | Advisory package only |
| Promote | **409** `never_auto_promote` |
| Tick skip LLM | Default `TREND_TICK_SKIP_LLM=1` |
| Desk-strict | Trend ops paths need explicit `VITE_USE_API_MOCKS=true` |

Always-on: `make trend-tick` or compose `--profile trend-tick`.

---

## 6. Depth / vertical fusion → score

```mermaid
flowchart LR
  Vert[vertical_packs]
  Eng[depth_engines]
  Ring[ring_score]
  Life[lifecycle_risk]
  Part[partner_fusion]
  Fuse[depth_fusion]
  Score[final_score_action]

  Vert --> Eng --> Fuse
  Ring --> Fuse
  Life --> Fuse
  Part --> Fuse
  Fuse --> Score
```

Sibling bridges (refund/cancel/dispute) are **advisory / fail-soft**: missing URL ⇒ skip, never forge LIVE.

---

## 7. Ingress / OSINT / graph honesty

| Feature | Data path | If unavailable |
|---------|-----------|----------------|
| Sanctions | FtM cache + Postgres logs | Fail-closed logs; fail-soft JSONL mirror |
| OSINT (demo burst) | ingress HTTP | `mode=unavailable` — no canned risk_score |
| Mule path | demo templates | **501** unless `ALLOW_MULE_PATH_DEMO=1` |
| AGE hop (lite default) | graph-service on same Postgres | Evaluate fail-soft (`graph:write_failed` / `graph:missing`). Desk without URL is evaluate-only fallback, not the product |
| Janus / Neo4j overlay | Gremlin / Bolt | Optional. `signals_usable=false` ⇒ Shadow omits; no invented zeros |

---

## 8. Deploy planes (where flows run)

| Compose | Hosts which flows |
|---------|-------------------|
| `docker-compose.lite.yml` | Day-1: core-api + postgres (AGE) + graph-service + redis + frontend |
| `docker-compose.fraud-desk.yml` | Thin desk: Hunt `/graph`, leftovers, `/ops/shadow` |
| investigation / signals overlays | Advise plane / signal-api + ingress (see [SRE compose profiles](../operations/sre-compose-profiles.md)) |
| `--profile graph` + graph-wire | Optional Janus/Gremlin overlay (AGE already on lite) |
| `docker-compose.v2-ingest.yml` | Lab ingest → Shadow. Not Day-1; also under `infra/deploy/archive/` |

Gateway map: [frontend/nginx.conf](../../../frontend/nginx.conf).

---

## Quick matrix: who can change production decisions?

| Actor | Can set allow/deny? | Can open cases? | Can draft rules? | Can file SAR? |
|-------|---------------------|-----------------|------------------|---------------|
| decision-api evaluate | **Yes** | Indirect | No | No |
| Orchestrator | No (forwards) | Via policy hooks | No | No |
| Shadow | No (escalate only) | Suggest | No | No |
| Trend tick | No | No | Draft only | No |
| Investigation | No | Via tools if permitted | No | No |
| Analyst UI (GitOps) | Via promote/approve | Yes | Yes (human) | Yes (human) |
