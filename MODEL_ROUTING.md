# Model Routing

NEXUS routes every task to a model through the **Adaptive Model Router**
(`nexus/intelligence/router.py`). The router never selects a model based on its
name and never selects a model that does not declare the required capabilities.
Every decision explains itself.

## Inputs to a routing decision

A `TaskProfile` carries:

- `category` — a `TaskCategory` (`code_generation`, `code_analysis`, …).
- `required_capabilities` — a set of `Capability` values the model **must** have.
- `estimated_context_tokens` — optional context requirement.

Selection also considers provider availability, model performance history,
measured latency, declared pricing, user preferences, local-only restrictions and
resource constraints.

## Candidate filtering

A model is a candidate only if **all** of these hold:

1. Its provider is enabled.
2. The model is marked `available`.
3. In local-only mode, the model is local; in cloud-only mode, the model is not local.
4. `allow_cloud_providers` is respected (cloud models are dropped when disabled).
5. `required_capabilities` is a subset of the model's capabilities.
6. The model's `context_window` is not smaller than `estimated_context_tokens`.

If no candidate remains, the router raises a `NoCompatibleModelError`
(`code = "no_compatible_model"`) with an explanation of what is missing.

## Routing modes

| Mode | Behaviour |
|------|-----------|
| `automatic` | Balanced score: quality, performance history, cost and latency penalties, plus a bonus for user-preferred models. |
| `best_quality` | Maximises quality score plus 0.5 × historical performance. |
| `fastest` | Minimises measured average latency (local/smaller models preferred when latency is unknown). |
| `lowest_cost` | Minimises known combined price per 1k tokens (free/local preferred when cost is unknown). |
| `local_only` | Restricted to local models **and** enforces local-only execution. |
| `cloud_only` | Excludes local models. |
| `manual` | Requires an explicit model; fails if it is unavailable or lacks capabilities. |

Scoring is transparent — `RoutingDecision.reason` is a human-readable string, and
each decision is recorded in the `routing_events` table and published as a
`router.decision` event.

## Manual selection and overrides

- `manual` mode requires a `preferred` model (reference form `provider/model` or
  a bare `model_id`).
- In `automatic` mode, an explicit preference is honoured **only** if that model
  is compatible and a candidate.
- Pinning a model (`--model`, agent `pinned` policy) disables fallback
  (`strict_manual=True`): NEXUS never silently switches away from a pinned model.

## Fallback and reliability

When a generation is requested (`AdaptiveModelRouter.generate`):

1. The router selects the primary model.
2. If not `strict_manual`, it builds a fallback order from the remaining
   compatible candidates, preferring providers the user configured as fallbacks
   and then user-preferred models.
3. Each candidate is executed with **bounded retries** (`settings.max_retries`,
   default 3) and **exponential backoff** (`min(2**n · 0.5s, 8s)`).
4. Only errors flagged `retryable` (server errors, rate limits, timeouts, network
   failures) are retried; permanent errors (e.g. authentication failures) are not.
5. On a controlled switch, a `provider.fallback` event is published and the
   decision is recorded; fallback is never silent and never happens in
   `strict_manual`.
6. Every attempt updates the adaptive performance history (success/failure and
   duration).

Handled conditions include rate limits, authentication failures, timeouts,
network failures, provider outages, invalid model IDs, unsupported capabilities,
context overflow and malformed responses (malformed/empty responses raise a
retryable `ProviderError`).

## Usage recording

Each successful generation records a `UsageRecord`: provider, model, project,
input/output/cached tokens, duration and an **estimated** cost computed from the
model's declared pricing (`UsageTracker.estimate_cost`). Missing token or pricing
data is stored as `NULL` and never invented. Estimated cost is always labelled as
an estimate — NEXUS does not know your actual bill.

## Choosing a mode from each surface

```bash
nexus run "…" --mode fastest            # CLI
```

```python
await client.run_task("…", routing_mode="best_quality")   # SDK
```

```bash
curl -X POST /routing/decision -d '{"required_capabilities":["text_generation"]}'
```

Set a default with `nexus config set default_routing_mode best_quality` or the
`NEXUS_ROUTING_MODE` environment variable.
