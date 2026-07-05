# AI_USAGE.md

I used AI (Claude) during this assignment for design pressure-testing, targeted
implementation help, and test scaffolding. The architecture and all design
decisions are my own; where AI output was wrong or incomplete, I overrode it  - 
those cases are logged below.

**Tools used:** Claude Opus 4.8 (chat), Claude Code.

---

## 1. Design & Decisions

### Entry 1.1 - Block/warn tiering
- **Prompt:** Help me tier each guardrail as block vs. warn and explain the reasoning per rule.
- **Tool/model:** Claude Opus 4.8 (chat)
- **Modified:** Claude first justified the dynamic-allocation block on cost grounds, which contradicted the low-utilization *warn* (also cost). I rejected that framing and reworked the tiering around *certainty of signal* - config facts can block, usage inferences cap at warn.
- **Follow-ups:** Derived the three block justifications (safety / certain-policy / epistemic).

### Entry 1.2 - Unknown instance type
- **Prompt:** Why does unknown instance type block?
- **Tool/model:** Claude Opus 4.8 (chat)
- **Accepted:** My first reasoning was about provisioning; Claude corrected it to the *epistemic* justification - an unknown type can't be priced, so the whole analysis is untrustworthy. I accepted and adopted this.
- **Follow-ups:** Established that unknown-type short-circuits before the architecture check (type determines arch).

### Entry 1.3 - Missing-usage handling
- **Prompt:** How should the tool handle missing/incomplete usage data?
- **Tool/model:** Claude Opus 4.8 (chat)
- **My addition:** Split "missing usage" into runtime (breaks cost) vs. utilization (breaks only rightsizing) with separate finding codes - beyond the spec's single warn case. Decided both stay warn and defaults are never applied silently.
- **Follow-ups:** Placed the split in DESIGN.md §5 as an enhancement, not spec-mandated.

### Entry 1.4 - Rightsizing math
- **Prompt:** Derive the safe-worker-count floor from the "don't push p95 over target" constraint.
- **Tool/model:** Claude Opus 4.8 (chat)
- **Accepted:** The floor formula `workers_min = p95_old × workers_old / target` and ceil-rounding as a safety choice.
- **My additions:** Lever-combination math (avoid double-counting worker cut + arch swap), avg-vs-p95 metric split, and the clamp case (never recommend adding workers when p95 already exceeds target).

---

## 2. Implementation

I first had Claude generate a `BUILD_GUIDE.md` from `DESIGN.md` and the
assignment, defining a slice-by-slice build order. I then built the app
with Claude Code following that order, one vertical slice at a time, reviewing
each slice before moving on. (`BUILD_GUIDE.md` was a personal working aid and is
not part of the submission.)

### Entry 2.1 - Build guide
- **Prompt:** From DESIGN.md and the assignment, produce a step-by-step build order that grows the tool one testable slice at a time rather than file-by-file.
- **Tool/model:** Claude Opus 4.8 (chat)
- **Accepted:** The skeleton-then-vertical-slice approach and the module layout. Reviewed against the spec before building.

### Entry 2.2 - Scaffolding & data shapes (models, loaders, CLI stub)
- **Prompt:** Set up the package skeleton, dataclasses for each input/output shape, YAML/JSON loaders, and an argparse CLI stub. (Build guide steps 1-4.)
- **Tool/model:** Claude Code
- **Accepted, reviewed:** Mostly accepted; made `UsageRecord` fields Optional so missing usage doesn't crash.

### Entry 2.3 - Guardrail rules (evaluation Part 1)
- **Prompt:** Implement the eight guardrail checks one at a time, in the build-guide order (cores/memory → dynamic allocation → unknown type → arch mismatch → unsupported/non-preferred arch → missing usage → low utilization → no-policy short-circuit).
- **Tool/model:** Claude Code
- **Accepted, reviewed:** Accepted; reviewed each rule against DESIGN.md's tiering.

### Entry 2.4 - Cost & rightsizing (evaluation Part 2)
- **Prompt:** Implement cost, the p95 worker-count floor, memory floor, architecture-swap lever, and combined savings - in layers. (Build guide step 6.)
- **Tool/model:** Claude Code
- **Modified:** Cross-checked the rightsizing and savings arithmetic by hand against DESIGN.md's worked examples before accepting the code (see §3).

### Entry 2.5 - Report builder & CLI wiring
- **Prompt:** Implement status derivation, per-job report assembly, summary counts, and wire the real load→evaluate→report→JSON pipeline into the CLI with input error handling. (Build guide steps 7-8.)
- **Tool/model:** Claude Code
- **Accepted, reviewed:** Accepted; verified output job order matches input order and errors return clean messages, not tracebacks.

---

## 3. Tests

I wrote tests slice-by-slice - after each implementation slice, with Claude Code
scaffolding and me as reviewer - rather than batching them at the end, so a
failure always pointed at the slice I'd just built.

### Entry 3.1 - Per-slice test generation
- **Prompt:** For the slice just built, generate tests covering the pass/fail/warn cases and boundaries (e.g. just-above/just-below thresholds, streaming-exempt-from-batch-rule, missing vs. partial usage).
- **Tool/model:** Claude Code
- **Accepted, reviewed:** Accepted scaffolded tests; reviewed coverage and added boundary cases.

### Entry 3.2 - Hand-verified calculation tests
- **Prompt:** Generate assertion values for the cost, worker-floor, and combined-savings tests.
- **Tool/model:** Claude Code
- **Modified:** Recomputed the expected numbers by hand and corrected the test expectations where AI's values didn't match my arithmetic, so the tests assert against verified figures rather than the code's own output.
- **Worked example (clickstream-daily-rollup, worker-count floor):**
  `workers_min = (p95 × workers) / target = (0.46 × 20) / 0.65 = 14.15 → ceil to 15.`
  Verified the result: `0.46 × 20/15 = 0.613 ≤ 0.65` (and 14 → 0.657, over target, confirming ceil).

---

## 4. Review

### Entry 4.1 - Pre-submission review
- **Prompt:** Review the repo against the assignment and DESIGN.md as a reviewer, without applying changes; then follow-up prompts to fix individual findings.
- **Tool/model:** Claude Code
- **Accepted:** The review caught missing deliverables (README, AI_USAGE, requirements.txt, example report, .gitignore), a policy flag (`fail_on_unknown_instance_type`) that was parsed but never enforced, and places where the docs overstated the code. I wrote the missing files myself, then approved each code/doc fix individually before it was applied, including pushing back on the flag change until the reasoning (requirement 2's "when policy disallows it" wording) convinced me.
- **Modified:** Had the AI-drafted module docstrings shortened to plain statements of responsibility, keeping only the load-bearing contracts.
