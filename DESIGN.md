# DESIGN.md

## 1. Assumptions

Where the spec was silent, I made the following choices:

- **Non-prod environments.** The sample policy only defines `prod`. **Decision:** a job whose `env` has no entry in `policies` gets its guardrail checks (architecture, executor limits, dynamic allocation) skipped entirely, and a single explicit `NO_POLICY_DEFINED` warn finding is emitted in their place - the job's evaluator-driven status is therefore capped at `warn`, never silently `pass` and never `fail` against a rule that was never written for it. Cost estimation still runs (it only needs the pricing catalog + usage data, not a policy), but rightsizing does not (it needs `policy.target_utilization` as its safety ceiling, which doesn't exist for an undefined environment). Rationale: applying `prod`'s rules to an environment they were never written for could wrongly block a job on a policy nobody intended for it; skipping the job with no trace would recreate exactly the "reviewers can't tell why a job was accepted" problem this tool exists to solve. Emitting a visible finding is the one option that is both safe and transparent.
- **Pricing table is authoritative for architecture.** An instance type's architecture is a property of the type, so if a job's `architecture` field disagrees with the pricing table entry for its `instance_type`, the table wins. A mismatch is itself a finding.
- **Missing-data behavior.** Usage data is never a hard block (see §2). If `runtime_hours_per_month` is absent, monthly cost cannot be computed and is emitted as `null`; if utilization figures are absent, cost still computes and only rightsizing is disabled. Defaults are never applied silently.
- **Scaling model is linear** (utilization ∝ 1/workers) as a first-order approximation. See §3 for why this is safe given the conservative rounding and sub-1.0 target.

## 2. Which violations block, and why

**Unifying principle: certainty of the signal sorts the tiers.** Facts read directly off the config are certain and may block; judgments inferred from historical usage are uncertain and are capped at `warn`. A hard stop should never rest on data that might be unrepresentative.

Blocking violations fall into three distinct justifications:

- **Safety** - executor cores or memory exceed policy limits. An unsafe resource state in prod risks contention or instability.
- **Certain policy violation** - batch job with dynamic allocation off (policy requires it); unsupported architecture. The policy author drew an explicit line and the config crosses it; the breach is a fact, not a guess. Fairness also applies: the rule was stated to users in advance.
- **Epistemic** - unknown instance type (not in the pricing table). This blocks not because the machine is unsafe but because it cannot be priced, architecture-checked, or rightsized. Emitting confident numbers built on a guessed price is worse than stopping. This is also the one blocking rule the policy author can relax: setting `fail_on_unknown_instance_type: false` downgrades it to a warn - the analysis is still degraded (cost and savings stay `null`), but the job is no longer blocked.

**Rule ordering.** Because an instance type determines its architecture, an unknown instance type short-circuits before the architecture check runs - you cannot evaluate the architecture of a type you have no record of.

**Warn tier.** Warnings cover uncertain or cost-only signals: non-preferred architecture where a compatible preferred one exists, low historical utilization, and missing/incomplete usage data. The missing-data case is worth contrasting with the unknown-instance-type block: both are "I lack information," but they differ in *blast radius*. An unknown instance type knocks out the entire analysis (core report compromised → block). Missing usage only disables optional features while the core policy/safety checks still run (→ warn, degrade gracefully). The tier is decided by *what the missing information is load-bearing for*, not by how much is missing.

**Which utilization metric drives which check.** `LOW_UTILIZATION` (this warn tier) is driven by *average* CPU utilization - "is this job wasteful on a typical day?" `Rightsizing`'s worker-count floor (§3) is driven by *p95* CPU utilization - "is this job still safe on its worst day?" Using the same metric for both would conflate two different questions; a job can be wasteful on average yet still spike close to capacity, and using the average to size it would be unsafe.

**Conflicting signals.** Where two present signals disagree, resolution always favors the safer reading:
*Config architecture vs. pricing table* - the table wins (architecture is a property of the instance type, not a free-form field).
*avg vs. p95 utilization* - avg drives the wastefulness warning, p95 drives sizing. When they diverge (e.g. ads-events-stream: avg 0.62 but p95 0.78, already over target), p95 governs, so the job is never shrunk on a low average that hides a tight peak.
*CPU floor vs. memory floor* - the binding resource is max(cpu_floor, memory_floor); whichever saturates first wins.

## 3. How rightsizing works

**Model.** Work is treated as conserved and capacity as proportional to worker count, so utilization scales inversely with workers:

```
p95_new = p95_old × (workers_old / workers_new)
```

**Safe worker floor.** Requirement 5 forbids any change that pushes p95 above `target_utilization`. Solving `p95_old × (workers_old / workers_new) ≤ target` for the worker count gives a floor:

```
workers_min = (p95_old × workers_old) / target
```

Worked example (clickstream-daily-rollup: p95 = 0.46, workers = 20, target = 0.65):

```
workers_min = (0.46 × 20) / 0.65 ≈ 14.15  →  ceil to 15
```

**Rounding is a safety decision, not formatting.** `workers_min` is a floor; 14 sits below it (p95 ≈ 0.657, over target) while 15 is safe (p95 ≈ 0.613). Always round **up** - toward more capacity, never less.

**Three guards against the model betraying us:**

1. **Size on p95, not average.** Sizing clickstream on avg CPU (0.28) would suggest ~9 workers and drive p95 to ~1.02 - the job falls over at its peaks. p95 protects the peak.
2. **Bind on the tightest resource.** Cutting workers raises memory utilization too. The safe count is `max(cpu_floor, memory_floor)`; whichever resource saturates first governs. For clickstream, CPU binds (0.613 > memory's ~0.56 at 15 workers), but only checking both reveals that.
3. **`target_utilization < 1.0` is deliberate headroom.** The gap below 100% is the safety margin absorbing linearity error near saturation, spikes above p95, and growth. Rightsizing aims at this line, not the cliff edge.

**Architecture swap - the second rightsizing lever.** Independently of the worker-count floor above, if the job's current instance type isn't already on `policy.preferred_architecture`, we look for a spec-equivalent instance type that is - same `vcpu` and `memory_gb`, different (cheaper) architecture, e.g. `m6i.4xlarge` (x86_64, 16 vcpu / 64 GB) → `m7g.4xlarge` (arm64, 16 vcpu / 64 GB). This reuses the exact same "equivalent instance" lookup that decides whether the `NON_PREFERRED_ARCHITECTURE` warning fires at all (§2's warn tier) - both ask the identical question, "does a compatible preferred-architecture alternative exist?" - so the two checks can never disagree with each other.

**Combining the two levers into one number.** Both levers are applied *together* to compute the recommended configuration (`workers_min` workers, on the candidate instance type), and `potential_monthly_savings` is the difference between the current cost and that single combined recommendation - not two separate numbers added up. Adding them independently would double-count: cutting workers and switching architecture both reduce the same bill, so the correct combined saving is `current_cost - (candidate_hourly × workers_min × runtime)`, computed once. Each lever still gets its own `Finding` (`REDUCE_WORKER_COUNT`, `SWITCH_ARCHITECTURE`) with its own remediation text, so the report explains each piece of the recommendation individually even though the dollar figure is combined. A worked continuation of the clickstream example above: `m7g.4xlarge` is $0.653/hr vs. `m6i.4xlarge`'s $0.768/hr, so recommended cost = `0.653 × 15 × 150 = 1469.25`, against a current cost of `0.768 × 20 × 150 = 2304.00` - a combined savings of `834.75`/month from both levers together.

**When only one lever applies.** The `ads-events-stream` sample job shows the opposite case: its p95 CPU utilization (0.78) already exceeds the 0.65 target at its current worker count, so the worker-count floor comes out *above* the current count - clamped back down to the current count (never recommend adding workers), meaning zero worker-count savings. But it's still on a non-preferred architecture with a valid equivalent (`m6i.2xlarge` → `m7g.2xlarge`), so `SWITCH_ARCHITECTURE` fires on its own with a genuine ~$338.72/month saving. This demonstrates why the two levers are evaluated independently before being combined: a job can be too tight to shrink but still be on the wrong hardware family.

## 4. Kept simple for the timebox

- Linear scaling assumption breaks down near saturation and ignores coordination overhead.
- Only CPU and memory considered; no IO, network, or shuffle constraints.
- Non-prod environments get no guardrail policy of their own - only the transparency finding described in §1, never real checks. Per-environment policies are real future work, not a stand-in for a rule we forgot to write.
- Flat, single-region pricing.
- No confidence weighting for stale or sparse usage data - all present usage is trusted equally.
- The "equivalent instance" search for architecture swaps (§3) only matches on exact `vcpu`/`memory_gb` equality; it won't find a "close enough" match (e.g. one vcpu off) even if one would be a perfectly reasonable substitute.

## 5. What I would add next

- Split the single "missing usage" warn into `MISSING_RUNTIME` and `MISSING_UTILIZATION` codes, since they degrade different capabilities (cost vs. rightsizing).
- Non-linear scaling model with overhead terms.
- Per-environment policies rather than prod-only.
- Freshness/representativeness checks on usage data before trusting it for rightsizing.
- Fuzzy/nearest-match equivalent-instance search (see §4) instead of requiring an exact vcpu/memory match.
