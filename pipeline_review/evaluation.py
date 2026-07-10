"""
Per-job decision logic: guardrail checks (requirements 1-3) and
cost/rightsizing (requirements 4-5). See DESIGN.md for what blocks vs.
warns and how the rightsizing math works.
"""

from dataclasses import dataclass
from math import ceil
from typing import Optional

from pipeline_review.models import (
    ARCHITECTURE_MISMATCH,
    DYNAMIC_ALLOCATION_REQUIRED,
    EXECUTOR_CORES_EXCEEDED,
    EXECUTOR_MEMORY_EXCEEDED,
    FAIL,
    INCOMPLETE_USAGE_DATA,
    LOW_UTILIZATION,
    NO_POLICY_DEFINED,
    NON_PREFERRED_ARCHITECTURE,
    REDUCE_WORKER_COUNT,
    SWITCH_ARCHITECTURE,
    UNKNOWN_INSTANCE_TYPE,
    UNSUPPORTED_ARCHITECTURE,
    WARN,
    Job,
    PolicyDocument,
    PricingEntry,
    UsageRecord,
    make_finding,
)


def find_equivalent_instance(
    pricing: dict, current: PricingEntry, target_architecture: str
) -> Optional[str]:
    """Find a same-vcpu/same-memory instance type on `target_architecture`,
    or None if no equivalent exists in the catalog.
    """
    candidates = [
        name
        for name, entry in pricing.items()
        if entry.architecture == target_architecture
        and entry.vcpu == current.vcpu
        and entry.memory_gb == current.memory_gb
    ]
    if not candidates:
        return None
    return sorted(candidates)[0]  # fixed, deterministic pick if multiple match


# Guardrails for requirements 1-3:

def evaluate_job_policy(
    job: Job, policy_doc: PolicyDocument, usage_record: Optional[UsageRecord]
) -> list:
    """Run every guardrail/warning check for one job. Returns list[Finding]."""
    findings = []

    policy = policy_doc.policies.get(job.env)
    if policy is None:
        findings.append(
            make_finding(
                NO_POLICY_DEFINED,
                message=(
                    f"No policy is defined for environment '{job.env}'; "
                    "guardrail checks (architecture, executor limits, "
                    "dynamic allocation) were skipped for this job."
                ),
                remediation=(
                    f"Define a policy for environment '{job.env}' in "
                    "policy.yaml if this environment should be governed, "
                    "or confirm it is intentionally left unguarded."
                ),
            )
        )
        return findings

    pricing_entry = policy_doc.pricing.get(job.cluster.instance_type)

    if pricing_entry is None:
        # Unknown instance type also blocks the architecture checks below
        # (nothing to check them against) — executor/dynamic-allocation
        # checks don't depend on the catalog, so they still run.
        # Severity is the policy author's call: fail_on_unknown_instance_type
        # false downgrades this to a warn (cost/rightsizing still skipped).
        findings.append(
            make_finding(
                UNKNOWN_INSTANCE_TYPE,
                message=(
                    f"Instance type '{job.cluster.instance_type}' is not "
                    "in the pricing/hardware catalog, so its architecture "
                    "cannot be verified and its cost cannot be estimated."
                ),
                remediation=(
                    "Use a known instance type from the pricing catalog, "
                    f"or add '{job.cluster.instance_type}' to the catalog "
                    "in policy.yaml."
                ),
                severity=FAIL if policy.fail_on_unknown_instance_type else WARN,
            )
        )
    else:
        actual_architecture = pricing_entry.architecture

        if job.cluster.architecture != actual_architecture:
            findings.append(
                make_finding(
                    ARCHITECTURE_MISMATCH,
                    message=(
                        f"Job declares architecture "
                        f"'{job.cluster.architecture}' but the catalog "
                        f"says '{job.cluster.instance_type}' is "
                        f"'{actual_architecture}'. The catalog value is "
                        "used for all policy and cost calculations."
                    ),
                    remediation=(
                        "Update the job's cluster.architecture field to "
                        f"'{actual_architecture}' to match the catalog."
                    ),
                )
            )

        if actual_architecture not in policy.allowed_architectures:
            findings.append(
                make_finding(
                    UNSUPPORTED_ARCHITECTURE,
                    message=(
                        f"Architecture '{actual_architecture}' (resolved "
                        f"from instance type '{job.cluster.instance_type}'"
                        f") is not allowed in '{job.env}'. Allowed: "
                        f"{', '.join(policy.allowed_architectures)}."
                    ),
                    remediation=(
                        "Choose an instance type whose architecture is "
                        f"one of: {', '.join(policy.allowed_architectures)}."
                    ),
                )
            )
        elif actual_architecture != policy.preferred_architecture:
            equivalent = find_equivalent_instance(
                policy_doc.pricing, pricing_entry, policy.preferred_architecture
            )
            if equivalent is not None:
                findings.append(
                    make_finding(
                        NON_PREFERRED_ARCHITECTURE,
                        message=(
                            f"Instance type '{job.cluster.instance_type}' "
                            f"uses '{actual_architecture}', but "
                            f"'{job.env}' prefers "
                            f"'{policy.preferred_architecture}' and a "
                            f"matching instance type exists."
                        ),
                        remediation=(
                            f"Switch cluster.instance_type to "
                            f"'{equivalent}' (same vcpu/memory, preferred "
                            "architecture)."
                        ),
                    )
                )

    if job.spark.executor_cores > policy.max_executor_cores:
        findings.append(
            make_finding(
                EXECUTOR_CORES_EXCEEDED,
                message=(
                    f"executor_cores ({job.spark.executor_cores}) exceeds "
                    f"the '{job.env}' limit of {policy.max_executor_cores}."
                ),
                remediation=(
                    f"Reduce spark.executor_cores to at most "
                    f"{policy.max_executor_cores}."
                ),
            )
        )

    if job.spark.executor_memory_gb > policy.max_executor_memory_gb:
        findings.append(
            make_finding(
                EXECUTOR_MEMORY_EXCEEDED,
                message=(
                    f"executor_memory_gb ({job.spark.executor_memory_gb}) "
                    f"exceeds the '{job.env}' limit of "
                    f"{policy.max_executor_memory_gb}."
                ),
                remediation=(
                    "Reduce spark.executor_memory_gb to at most "
                    f"{policy.max_executor_memory_gb}."
                ),
            )
        )

    if (
        job.type == "batch"
        and policy.require_dynamic_allocation_for_batch
        and not job.spark.dynamic_allocation
    ):
        findings.append(
            make_finding(
                DYNAMIC_ALLOCATION_REQUIRED,
                message=(
                    f"Batch job '{job.name}' has dynamic_allocation "
                    f"disabled, but '{job.env}' requires it for batch "
                    "jobs."
                ),
                remediation="Set spark.dynamic_allocation to true.",
            )
        )

    if usage_record is None or usage_record.missing_fields():
        missing = (
            usage_record.missing_fields()
            if usage_record is not None
            else ["all usage metrics (no usage record found for this job)"]
        )
        findings.append(
            make_finding(
                INCOMPLETE_USAGE_DATA,
                message=(
                    f"Usage data for '{job.name}' is missing or "
                    f"incomplete: {', '.join(missing)}. Cost and/or "
                    "rightsizing calculations may be degraded or skipped."
                ),
                remediation=(
                    "Backfill the missing usage metrics in usage.json for "
                    "a complete cost/rightsizing analysis."
                ),
            )
        )

    if usage_record is not None and usage_record.avg_cpu_utilization is not None:
        # Average, not p95: this warning is about sustained
        # over-provisioning; p95 governs the rightsizing floor.
        if usage_record.avg_cpu_utilization < policy.warn_if_estimated_utilization_below:
            findings.append(
                make_finding(
                    LOW_UTILIZATION,
                    message=(
                        f"Average CPU utilization "
                        f"({usage_record.avg_cpu_utilization:.0%}) is "
                        "below the review threshold "
                        f"({policy.warn_if_estimated_utilization_below:.0%})"
                        f" for '{job.env}'; this job may be "
                        "over-provisioned."
                    ),
                    remediation=(
                        "Review sizing with the platform team; see "
                        "potential_monthly_savings for a concrete "
                        "rightsizing suggestion, if one was computed."
                    ),
                )
            )

    return findings

# COST & RIGHTSIZING for requirements 4-5:

def effective_capacity(workers: int, sigma: float) -> float:
    """C(N) = N / (1 + sigma*(N-1)): the effective capacity of N workers,
    in worker-equivalents. sigma=0 gives C(N)=N (the linear model);
    sigma>0 discounts each added worker for coordination overhead, so
    capacity asymptotes at 1/sigma no matter how many workers are added.
    """
    return workers / (1 + sigma * (workers - 1))


def worker_floor(
    utilization: float, workers_old: int, target: float, sigma: float
) -> int:
    """Smallest worker count whose projected utilization stays at or
    below `target` under the C(N) capacity model.

    Observed demand in worker-equivalents is utilization * C(workers_old)
    (work is conserved); a candidate count N is safe iff C(N) >= demand /
    target. Inverting C gives the closed form below. With sigma=0 this
    reduces exactly to ceil(utilization * workers_old / target), the
    linear model. When sigma * required >= 1 the target is unreachable at
    any count (C(N) never exceeds 1/sigma), so the current count is
    returned unchanged; the caller's "never recommend more workers" clamp
    keeps that safe.
    """
    required = utilization * effective_capacity(workers_old, sigma) / target
    if sigma * required >= 1:
        return workers_old
    # ceil can come out as 0 (zero utilization, or sigma=1 where every
    # count has capacity 1); a cluster still needs at least one worker.
    return max(ceil(required * (1 - sigma) / (1 - sigma * required)), 1)


@dataclass(frozen=True)
class CostResult:
    """Cost and rightsizing results for one job."""

    estimated_monthly_cost: Optional[float]
    potential_monthly_savings: Optional[float]
    findings: list  # list[Finding] — REDUCE_WORKER_COUNT / SWITCH_ARCHITECTURE


def evaluate_job_cost(
    job: Job,
    policy_doc: PolicyDocument,
    usage_record: Optional[UsageRecord],
    sigma: float = 0.0,
) -> CostResult:
    """Compute a job's estimated monthly cost and, if possible, a combined
    rightsizing recommendation with its savings. `sigma` is the parallel
    coordination-overhead factor of the C(N) scaling model (see
    worker_floor); 0.0 means linear scaling.
    """
    pricing_entry = policy_doc.pricing.get(job.cluster.instance_type)
    if pricing_entry is None:
        # Already reported as UNKNOWN_INSTANCE_TYPE in evaluate_job_policy.
        return CostResult(
            estimated_monthly_cost=None, potential_monthly_savings=None, findings=[]
        )

    findings = []

    runtime_hours = usage_record.runtime_hours_per_month if usage_record else None
    if runtime_hours is None:
        estimated_monthly_cost = None
    else:
        estimated_monthly_cost = round(
            pricing_entry.hourly * job.cluster.workers * runtime_hours, 2
        )

    policy = policy_doc.policies.get(job.env)

    can_rightsize = (
        policy is not None
        and estimated_monthly_cost is not None
        and usage_record is not None
        and usage_record.p95_cpu_utilization is not None
        and usage_record.avg_memory_utilization is not None
    )

    potential_monthly_savings: Optional[float] = None

    if can_rightsize:
        workers_old = job.cluster.workers
        target = policy.target_utilization

        # Worker-count floor: smallest count that keeps utilization at or
        # below target under the C(N) scaling model, sized on p95 CPU to
        # stay safe at peak. usage.json has no p95 for memory, so the
        # memory floor scales the average (see DESIGN.md §4). The larger
        # floor binds, since cutting workers raises utilization of every
        # resource.
        cpu_floor = worker_floor(
            usage_record.p95_cpu_utilization, workers_old, target, sigma
        )
        mem_floor = worker_floor(
            usage_record.avg_memory_utilization, workers_old, target, sigma
        )
        workers_min = max(cpu_floor, mem_floor, 1)
        workers_min = min(workers_min, workers_old)  # never recommend more workers

        candidate_type = job.cluster.instance_type
        if pricing_entry.architecture != policy.preferred_architecture:
            equivalent = find_equivalent_instance(
                policy_doc.pricing, pricing_entry, policy.preferred_architecture
            )
            if equivalent is not None:
                candidate_type = equivalent

        recommend_fewer_workers = workers_min < workers_old
        recommend_arch_switch = candidate_type != job.cluster.instance_type

        if recommend_fewer_workers or recommend_arch_switch:
            # Both levers applied together for one combined savings figure,
            # to avoid double-counting; each still gets its own Finding.
            candidate_hourly = policy_doc.pricing[candidate_type].hourly
            recommended_cost = round(candidate_hourly * workers_min * runtime_hours, 2)
            savings = round(estimated_monthly_cost - recommended_cost, 2)
            potential_monthly_savings = max(savings, 0.0)  # never negative

            if recommend_fewer_workers:
                findings.append(
                    make_finding(
                        REDUCE_WORKER_COUNT,
                        message=(
                            f"Historical utilization (p95 CPU "
                            f"{usage_record.p95_cpu_utilization:.0%}, avg "
                            f"memory {usage_record.avg_memory_utilization:.0%}"
                            f") supports reducing workers from "
                            f"{workers_old} to {workers_min} without "
                            f"exceeding the {target:.0%} target "
                            "utilization at either resource."
                        ),
                        remediation=(
                            f"Set cluster.workers to {workers_min}."
                        ),
                    )
                )
            if recommend_arch_switch:
                findings.append(
                    make_finding(
                        SWITCH_ARCHITECTURE,
                        message=(
                            f"'{job.cluster.instance_type}' "
                            f"(${pricing_entry.hourly:.3f}/hr) has a "
                            f"spec-equivalent alternative "
                            f"'{candidate_type}' "
                            f"(${candidate_hourly:.3f}/hr) on the "
                            f"preferred architecture "
                            f"'{policy.preferred_architecture}'."
                        ),
                        remediation=(
                            f"Switch cluster.instance_type to "
                            f"'{candidate_type}'."
                        ),
                    )
                )
        else:
            # 0.0 means "checked, nothing to save"; None means "couldn't check".
            potential_monthly_savings = 0.0

    return CostResult(
        estimated_monthly_cost=estimated_monthly_cost,
        potential_monthly_savings=potential_monthly_savings,
        findings=findings,
    )