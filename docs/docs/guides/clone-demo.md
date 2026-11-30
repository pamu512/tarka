# Clone-and-run desk

**Goal:** From a clean checkout, one command starts Lite + fraud-desk and POSTs a few real evaluate events so `/decisions` has receipts.

Tarka application code is **source-available** under Elastic License 2.0 (not open-source). Self-hosting on your own metal or VPC for your own operations is allowed; providing Tarka to third parties as a hosted or managed service is not.

## Command

```bash
make doctor && make demo
```

`make demo` is the **demo** skin (first-hour pages). `make product` is the **product** skin: same APIs, plus visual builder, backtest, entity lists, simulation, and analytics, with `infra/deploy/desk_provision.example.json` mounted. Product is not Command Center or sales-only pitch pages. Optional sales-only overlay still uses `VITE_DESK_PROFILE=brochure` / `VITE_LEAN_NAV=false`. Leftover switches (`flag_mints_leftover`, claim, QA isolate, receipt brief) live in that file or `TARKA_*`. Auto-Promote is **off** and is not a shipped unattended path.

`make doctor` checks Docker Desktop (Compose v2), ports `8000` `8001` `3000` `5432` `6379`, and ~4 GB RAM. Each fail names the fix. Then `make demo` starts Lite + fraud-desk and runs the receipt walk.

Port conflicts? Every desk port can be remapped without touching Tarka: set `TARKA_PG_PORT`, `TARKA_REDIS_PORT`, `TARKA_NATS_PORT`, `TARKA_CORE_PORT`, `TARKA_GRAPH_PORT`, `TARKA_FRONTEND_PORT`, `TARKA_DATA_PLANE_PORT`, or `TARKA_ORCHESTRATOR_PORT` in `infra/deploy/.env` (defaults 5432/6379/4222/8000/8001/3000/8007/8790). `make doctor` names the variable to set when a port is busy.

**The demo is a fraction of the stack.** Lite + fraud-desk starts five services (postgres, redis, graph-service, core-api, frontend): evaluate, hunt, receipts, rules UI. The async ingest plane — NATS, data-plane `POST /v1/events`, orchestrator, outbox-processor — is behind the `ingest` compose profile and is **not** started by `make demo`. To run events end-to-end through the async pipeline:

```bash
docker compose -f infra/deploy/docker-compose.lite.yml --profile ingest up -d --build
```

See [SRE Compose profiles](../operations/sre-compose-profiles.md) for what each plane adds and its RAM floor.

Same script: `bash scripts/oss/up_desk.sh`. First build is the long pole.

Mac and Linux: Docker Desktop or Docker Engine + Compose v2. On a laptop, stop local Postgres/Redis if those ports are busy.

Health for evaluate is **`GET http://127.0.0.1:8000/decisions/v1/health`**. A process on `:8000` without that path is not a healthy Tarka stack.

## Failure modes

| Symptom | What it is | Fix |
|---------|------------|-----|
| `make doctor` fail on `5432` / `6379` | Host Postgres/Redis (or leftover containers) own the ports. Not Tarka evaluate. | Stop the host service or `docker compose -f infra/deploy/docker-compose.lite.yml down -v`. Re-run `make doctor`. |
| `8000` up, `GET /decisions/v1/health` fails | Stale lite / other process. No `/decisions` routes. | Same `down -v`, then `make doctor && make demo`. Do not treat the old container as healthy. |
| `8000` already serves `/decisions/v1/health` | A Tarka evaluate is already up. | `make demo` skips the compose wait. For a clean rebuild: `down -v` first. |
| Health timeout after compose | Image or volume from an old lite. | Rebuild: `docker compose -f infra/deploy/docker-compose.lite.yml -f infra/deploy/docker-compose.fraud-desk.yml up -d --build`. |

If Docker is not available, doctor exits with that message. The walk logic is still CI-safe:

```bash
PYTHONPATH=scripts/oss python3 infra/scripts/ci/test_walk_receipts.py
PYTHONPATH=scripts/oss python3 infra/scripts/ci/test_sdk_walk.py
PYTHONPATH=scripts/oss python3 infra/scripts/ci/test_synth_loop.py
```

## What it does

1. `make doctor` (also run from `up_desk.sh` if evaluate is not already healthy). Copies `infra/deploy/env/community.env.example` to `infra/deploy/.env` when missing (local `ALLOW_INSECURE_NO_AUTH=true`).
2. Optional TTY prompts: desk Advise (`OPENAI_BASE_URL` + key + model) and, separately, ingest sidecar (`SHADOW_LLM_*`). Enter skips. Values go in `infra/deploy/.env` only (not the browser). Empty desk URL = Advise chrome hidden. `make demo` / `make product` start investigation-agent only when `OPENAI_BASE_URL` is set. `shadow_agent` starts only when `SHADOW_LLM_BASE_URL` is set.
3. `docker compose` lite + fraud-desk. If health never comes up (3 min), the script stops and does **not** run the walk.
4. `python3 scripts/oss/walk_receipts.py` — three evaluate POSTs against **shipped** packs (`default.json`, `device_signals.json`, `vertical_payment_risk_v1.json`). Decisions are whatever evaluate returns. The walk does not invent ALLOW / REVIEW / DENY.

On those packs alone (base 10, review 50, deny 80) the three payloads score 10 / 75 / 90 → allow / review / deny. Live evaluate may add hop or degrade tags — believe the receipt. There is no consortium SKU on this walk.

demo-burst (investor / SAR pitch, token-gated) is not this path.

## After it prints PASS

The last line before PASS is one click: `NEXT: http://127.0.0.1:3000/graph?entity_id=…` — open that. Other surfaces:

| Surface | URL |
|---------|-----|
| Hunt | `/graph` (home when graph is on) — look up the printed `entity_id` |
| Receipts | `/decisions` |
| Observe | `/ops/shadow` |
| Notifications | `/notifications` — ready to Promote and live-rule slip (same English as Observe) |

Optional outbound copy of those events: set `TARKA_OBSERVE_NOTIFY_WEBHOOK_URL` (and optional `TARKA_OBSERVE_NOTIFY_WEBHOOK_SECRET`) on decision-api. Envelope `tarka.observe_notify/v1`. Empty URL = desk only. Webhook 5xx does not block evaluate or Promote.

To add desk Advise after Day-1, put `OPENAI_BASE_URL` + `OPENAI_API_KEY` (optional `OPENAI_MODEL`) in `infra/deploy/.env` and include `docker-compose.investigation.yml` (or re-run `make demo` / `make product`). OpenAI-compat covers OpenAI / Gemini compat / Bedrock gateway / Azure / vLLM. Do not put keys in the browser.

Ingest sidecar is separate: `SHADOW_LLM_BACKEND=vllm` or `self-hosted`, `SHADOW_LLM_BASE_URL`, `SHADOW_LLM_API_KEY`, `SHADOW_LLM_MODEL`, then start `shadow_agent`.

### Keep the desk live (local operator)

`make demo` stops after three receipts. To keep `/decisions` moving for an evaluate-loop demo, with the stack already up:

```bash
make synth-loop
# or
python3 scripts/oss/synth_loop.py --interval 2 --max 0 --label-every 10
```

This is a **local operator tool**. It does not start compose and does not invent ALLOW / REVIEW / DENY. Every `--label-every` successful evaluate it POSTs a late-label (`fp` / `fraud`) using `evaluation_token` or `trace_id`+`tenant_id`. Bind failures are logged and the loop continues. Ctrl-C exits cleanly.

Env: `DECISION_API` (default `http://127.0.0.1:8000/decisions`), optional `API_KEY`. `--dry-run` prints payloads only. Offline check: `PYTHONPATH=scripts/oss python3 infra/scripts/ci/test_synth_loop.py`.

## What you're looking at

- Packs control the decision. These POSTs hit shipped JSON packs under `services/decision-api/rules/`; evaluate never invents ALLOW / REVIEW / DENY.
- Receipt why is `rule_hits` + `reasons` on the evaluate response and on desk `/decisions`.
- Observe on `/ops/shadow` is pack canary + leftover promote + live-rule slip — not live production traffic and not a model.
- Empty `GRAPH_SERVICE_URL` turns hops off (evaluate-only fallback) — **not sibling identity**. Lite compose sets the AGE graph URL. Hunt chrome is the same path: empty `VITE_GRAPH_SERVICE_URL` **or** `VITE_HUNT_ENABLED=0` (`TARKA_HUNT_ENABLED=0` / `hunt.enabled: false` on `make product`). File-only Hunt-off does not hide the baked desk until rebuild.
- Hop packs (`USES_DEVICE` …) stay `mode=shadow`. Beachhead Observe seeds (promo / COD / payout / claims) stay Observe. The promo-stacking / first-order new-account Observe seed (first-order coupon on a new account, or stacked coupons on the same promo redeem) is also Observe and locked; hits are not production loss-prevention evidence. The holiday return / INR / wardrobing Observe seed (wardrobing on refund, or false-INR / empty-box on delivery or refund) is also Observe and locked; hits are not production loss-prevention evidence. Live FLAG only after human Promote.
- An edge is real only when the receipt wrote it. This walk does not mock a hop SKU. Not GNN live.

If every receipt is ALLOW, that is an honest pack outcome on this desk, not a failed demo. The receipt why and Hunt person (`entity_id`) still stand.

## Deeper path

Proof-grade round-trip on a running desk: `make prove` (evaluate → signed evidence bundle → offline `tarka verify`, prints PASS).

Step-by-step compose, curl, and troubleshooting: [15-minute first decision](./oss-15-minute-first-decision.md) (`python3 scripts/oss/first_decision_smoke.py`). Optional SDK path (same three cases via `DecisionClient`, desk already up): `make sdk-walk` — not a second Day-1 promise.
