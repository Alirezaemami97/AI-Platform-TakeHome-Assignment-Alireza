# Take-Home Coding Challenge: Pipeline Guardrails And Cost Review

## Timebox

Please spend 3-4 hours total. We care more about judgment, clarity, and tradeoffs than finishing every possible feature.

## Context

You are joining a cloud platform team that supports multiple data pipeline teams. Teams submit job configurations for batch and streaming workloads. Recent incidents and cost reviews found three recurring problems:

- Production jobs sometimes launch with unsafe Spark/cluster settings.
- Some workloads are materially over-provisioned for their historical throughput.
- Reviewers struggle to understand why a configuration was accepted, rejected, or flagged.

Your task is to build a small Python tool that reviews submitted job configurations and produces a clear report for engineers and platform reviewers.

## What To Build

Create a Python command-line tool:

```bash
python -m pipeline_review path/to/jobs.yaml path/to/policy.yaml --usage path/to/usage.json --out report.json
```

The tool should read:

- `jobs.yaml`: submitted workload configurations.
- `policy.yaml`: platform policy and guardrail rules.
- `usage.json`: recent historical usage metrics.

It should output a JSON report that classifies each job as:

- `pass`: no blocking issues and no review warnings.
- `warn`: allowed, but needs reviewer attention.
- `fail`: should not be deployed until fixed.

Each job result should include:

- Job name and environment.
- Final status.
- Human-readable findings.
- Machine-readable finding codes.
- Suggested remediation for each finding where possible.
- Estimated monthly cost and potential monthly savings when rightsizing applies.

## Minimum Input Shape

You may extend these schemas if useful, but the sample below should work.

`jobs.yaml`

```yaml
jobs:
  - name: clickstream-daily-rollup
    env: prod
    type: batch
    engine: spark
    cluster:
      instance_type: m6i.4xlarge
      workers: 20
      architecture: x86_64
    spark:
      executor_cores: 4
      executor_memory_gb: 16
      dynamic_allocation: false
      max_executors: 80
    data:
      input_gb_per_day: 900
      schedule: daily

  - name: ads-events-stream
    env: prod
    type: streaming
    engine: spark
    cluster:
      instance_type: m6i.2xlarge
      workers: 8
      architecture: x86_64
    spark:
      executor_cores: 2
      executor_memory_gb: 8
      dynamic_allocation: true
      max_executors: 30
    data:
      input_events_per_second: 35000
      schedule: continuous
```

`policy.yaml`

```yaml
policies:
  prod:
    require_dynamic_allocation_for_batch: true
    max_executor_cores: 5
    max_executor_memory_gb: 24
    allowed_architectures:
      - x86_64
      - arm64
    preferred_architecture: arm64
    fail_on_unknown_instance_type: true
    warn_if_estimated_utilization_below: 0.35
    target_utilization: 0.65

pricing:
  m6i.2xlarge:
    hourly: 0.384
    vcpu: 8
    memory_gb: 32
    architecture: x86_64
  m6i.4xlarge:
    hourly: 0.768
    vcpu: 16
    memory_gb: 64
    architecture: x86_64
  m7g.2xlarge:
    hourly: 0.326
    vcpu: 8
    memory_gb: 32
    architecture: arm64
  m7g.4xlarge:
    hourly: 0.653
    vcpu: 16
    memory_gb: 64
    architecture: arm64
```

`usage.json`

```json
{
  "clickstream-daily-rollup": {
    "avg_cpu_utilization": 0.28,
    "p95_cpu_utilization": 0.46,
    "avg_memory_utilization": 0.42,
    "runtime_hours_per_month": 150
  },
  "ads-events-stream": {
    "avg_cpu_utilization": 0.62,
    "p95_cpu_utilization": 0.78,
    "avg_memory_utilization": 0.55,
    "runtime_hours_per_month": 730
  }
}
```

## Functional Requirements

1. Validate each job against the policy for its environment.
2. Fail production jobs when they violate blocking guardrails, such as:
   - Unknown instance type when policy disallows it.
   - Unsupported architecture.
   - Executor cores or memory exceed policy limits.
   - Batch jobs disable dynamic allocation when policy requires it.
3. Warn when:
   - A job is on a non-preferred architecture and a compatible preferred architecture exists.
   - Historical utilization is below the configured threshold.
   - Usage metrics are missing or incomplete.
4. Estimate current monthly cost:
   - `instance hourly price * workers * runtime_hours_per_month`.
5. Estimate potential monthly savings when a job appears over-provisioned:
   - Propose a smaller worker count or preferred architecture only when your logic can explain the recommendation.
   - Do not recommend a change that would make p95 utilization exceed the target utilization.
6. Produce deterministic JSON output.
7. Include meaningful tests for the core decision logic.

## Judgment Requirements

Please include a short `DESIGN.md` covering:

- Assumptions you made.
- Which policy violations are blocking and why.
- How your rightsizing logic works.
- Where you intentionally kept the implementation simple because of the timebox.
- What you would add next for a production platform.

We are especially interested in how you handle incomplete data, conflicting signals, and explainability. A conservative recommendation with good reasoning is better than an aggressive optimization that hides risk.

## Submission Requirements

Submit a Git repository containing:

- Source code.
- Tests.
- Example input files.
- Example generated report.
- `README.md` with setup and run instructions.
- `DESIGN.md`.
- `AI_USAGE.md`.

If you used AI tools for code generation, debugging, design exploration, or review, include the prompts you used in `AI_USAGE.md`. For each prompt, include:

- The prompt text or a faithful summary.
- The tool/model used, if known.
- What output you accepted, modified, or rejected.
- Any important follow-up prompts.

If you did not use AI tools, state that explicitly in `AI_USAGE.md`.

## Suggested Time Allocation

- 30 minutes: understand the problem and define policy decisions.
- 90-120 minutes: implement parser, evaluator, cost calculation, and report output.
- 45-60 minutes: tests and sample fixtures.
- 30 minutes: documentation, design notes, and cleanup.

