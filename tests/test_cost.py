"""
Tests for evaluate_job_cost — monthly cost and rightsizing/savings
(assignment requirements 4-5). Two tests reproduce the assignment's
sample jobs so the expected numbers can be checked by hand against
DESIGN.md §3's worked examples.
"""

from pipeline_review.evaluation import (
    effective_capacity,
    evaluate_job_cost,
    worker_floor,
)
from pipeline_review.models import REDUCE_WORKER_COUNT, SWITCH_ARCHITECTURE, PolicyDocument


def codes(findings):
    return {f.code for f in findings}


# ---------------------------------------------------------------------
# Monthly cost: the basic formula and its missing-data edge cases.
# ---------------------------------------------------------------------


def test_monthly_cost_formula(job_factory, policy_doc, usage_factory):
    # hourly(m7g.4xlarge)=0.653, workers=10, runtime=100 -> 653.00
    job = job_factory(instance_type="m7g.4xlarge", workers=10)
    usage = usage_factory(runtime_hours_per_month=100)
    result = evaluate_job_cost(job, policy_doc, usage)
    assert result.estimated_monthly_cost == 653.00


def test_monthly_cost_none_when_runtime_missing(job_factory, policy_doc, usage_factory):
    job = job_factory()
    usage = usage_factory(runtime_hours_per_month=None)
    result = evaluate_job_cost(job, policy_doc, usage)
    assert result.estimated_monthly_cost is None
    # No savings claim can be made without a cost baseline either.
    assert result.potential_monthly_savings is None


def test_monthly_cost_none_when_usage_record_missing(job_factory, policy_doc):
    job = job_factory()
    result = evaluate_job_cost(job, policy_doc, None)
    assert result.estimated_monthly_cost is None
    assert result.potential_monthly_savings is None


def test_cost_none_when_instance_type_unknown(job_factory, policy_doc, usage_factory):
    job = job_factory(instance_type="does-not-exist.xlarge")
    result = evaluate_job_cost(job, policy_doc, usage_factory())
    assert result.estimated_monthly_cost is None
    assert result.potential_monthly_savings is None
    # evaluate_job_policy() already reports UNKNOWN_INSTANCE_TYPE;
    # evaluate_job_cost() should not emit a second, duplicate finding
    # about the same root cause.
    assert result.findings == []


# ---------------------------------------------------------------------
# Rightsizing preconditions: savings stays None (not 0.0 — see
# models.JobReport's docstring) when we lack what we need to compute it.
# ---------------------------------------------------------------------


def test_savings_none_when_no_policy_for_environment(job_factory, pricing, usage_factory):
    policy_doc = PolicyDocument(policies={}, pricing=pricing)  # no envs defined
    job = job_factory(env="staging")
    result = evaluate_job_cost(job, policy_doc, usage_factory())
    # Cost can still be computed (needs only pricing + runtime)...
    assert result.estimated_monthly_cost is not None
    # ...but rightsizing needs policy.target_utilization, which doesn't
    # exist for an undefined environment.
    assert result.potential_monthly_savings is None


def test_savings_none_when_p95_cpu_missing(job_factory, policy_doc, usage_factory):
    job = job_factory()
    usage = usage_factory(p95_cpu_utilization=None)
    result = evaluate_job_cost(job, policy_doc, usage)
    assert result.potential_monthly_savings is None


def test_savings_none_when_avg_memory_missing(job_factory, policy_doc, usage_factory):
    job = job_factory()
    usage = usage_factory(avg_memory_utilization=None)
    result = evaluate_job_cost(job, policy_doc, usage)
    assert result.potential_monthly_savings is None


# ---------------------------------------------------------------------
# Rightsizing outcomes: the two levers, individually and combined.
# ---------------------------------------------------------------------


def test_matches_design_doc_worked_example(job_factory, policy_doc, usage_factory):
    """DESIGN.md §3's worked example: clickstream-daily-rollup.

    p95=0.46, workers=20, target=0.65 -> workers_min = ceil(0.46*20/0.65)
    = ceil(14.15) = 15. CPU binds (the memory floor is only 13); see the
    next test for a case where memory binds instead.

    Combined with the architecture swap (m6i.4xlarge x86_64 -> m7g.4xlarge
    arm64, $0.768/hr -> $0.653/hr):
        current  = 0.768 * 20 * 150 = 2304.00
        proposed = 0.653 * 15 * 150 = 1469.25
        savings  = 834.75
    """
    job = job_factory(
        instance_type="m6i.4xlarge",
        architecture="x86_64",
        workers=20,
    )
    usage = usage_factory(
        avg_cpu_utilization=0.28,
        p95_cpu_utilization=0.46,
        avg_memory_utilization=0.42,
        runtime_hours_per_month=150,
    )
    result = evaluate_job_cost(job, policy_doc, usage)

    assert result.estimated_monthly_cost == 2304.00
    assert result.potential_monthly_savings == 834.75
    assert codes(result.findings) == {REDUCE_WORKER_COUNT, SWITCH_ARCHITECTURE}

    reduce_finding = next(f for f in result.findings if f.code == REDUCE_WORKER_COUNT)
    assert "15" in reduce_finding.remediation


def test_memory_can_bind_instead_of_cpu(job_factory, policy_doc, usage_factory):
    # Deliberately give memory a much higher relative utilization than
    # CPU, so the memory floor exceeds the CPU floor:
    #   cpu_floor = ceil(0.20 * 20 / 0.65) = ceil(6.15)  = 7
    #   mem_floor = ceil(0.60 * 20 / 0.65) = ceil(18.46) = 19
    # workers_min must be 19 (the larger of the two), not 7 — proving the
    # implementation takes max(cpu_floor, mem_floor) rather than only
    # ever sizing on CPU.
    job = job_factory(instance_type="m7g.4xlarge", architecture="arm64", workers=20)
    usage = usage_factory(
        p95_cpu_utilization=0.20, avg_memory_utilization=0.60, runtime_hours_per_month=100
    )
    result = evaluate_job_cost(job, policy_doc, usage)
    reduce_finding = next(f for f in result.findings if f.code == REDUCE_WORKER_COUNT)
    assert "19" in reduce_finding.remediation


def test_architecture_switch_recommended_even_without_worker_reduction(
    job_factory, policy_doc, usage_factory
):
    """ads-events-stream from the assignment sample: utilization is
    already high enough (p95=0.78 against a 0.65 target) that the
    worker-count floor (ceil(0.78*8/0.65)=10) exceeds the current worker
    count (8) — rightsizing must NOT recommend increasing workers, so
    workers_min clamps to 8 and no REDUCE_WORKER_COUNT finding appears.
    An architecture swap is still recommended on its own:
        current  = 0.384 * 8 * 730 = 2242.56
        proposed = 0.326 * 8 * 730 = 1903.84
        savings  = 338.72
    """
    job = job_factory(instance_type="m6i.2xlarge", architecture="x86_64", workers=8)
    usage = usage_factory(
        avg_cpu_utilization=0.62,
        p95_cpu_utilization=0.78,
        avg_memory_utilization=0.55,
        runtime_hours_per_month=730,
    )
    result = evaluate_job_cost(job, policy_doc, usage)

    assert result.estimated_monthly_cost == 2242.56
    assert result.potential_monthly_savings == 338.72
    assert codes(result.findings) == {SWITCH_ARCHITECTURE}


def test_no_recommendation_when_already_optimal(job_factory, policy_doc, usage_factory):
    # Already on the preferred architecture, and utilization is high
    # enough that no worker reduction is safe -> nothing to recommend,
    # savings is 0.0 (a real answer: "we checked, nothing to save") not
    # None ("we couldn't check").
    job = job_factory(instance_type="m7g.4xlarge", architecture="arm64", workers=8)
    usage = usage_factory(
        p95_cpu_utilization=0.80, avg_memory_utilization=0.80, runtime_hours_per_month=730
    )
    result = evaluate_job_cost(job, policy_doc, usage)
    assert result.potential_monthly_savings == 0.0
    assert result.findings == []


def test_rightsizing_never_recommends_increasing_workers(
    job_factory, policy_doc, usage_factory
):
    # cpu_floor = ceil(0.9 * 5 / 0.65) = ceil(6.9) = 7, which is MORE than
    # the current 5 workers. The function must clamp to the current count
    # rather than ever proposing to add workers.
    job = job_factory(instance_type="m7g.4xlarge", architecture="arm64", workers=5)
    usage = usage_factory(
        p95_cpu_utilization=0.9, avg_memory_utilization=0.9, runtime_hours_per_month=730
    )
    result = evaluate_job_cost(job, policy_doc, usage)
    assert REDUCE_WORKER_COUNT not in codes(result.findings)


# ---------------------------------------------------------------------
# Parallelism model C(N) = N / (1 + sigma*(N-1)): sigma=0 must reproduce
# the linear model exactly; sigma>0 discounts added workers.
# ---------------------------------------------------------------------


def test_sigma_zero_matches_linear_model_exactly(
    job_factory, policy_doc, usage_factory
):
    # Same inputs as the DESIGN.md worked example; an explicit sigma=0.0
    # must give byte-identical results to the default (linear) path.
    job = job_factory(instance_type="m6i.4xlarge", architecture="x86_64", workers=20)
    usage = usage_factory(
        avg_cpu_utilization=0.28,
        p95_cpu_utilization=0.46,
        avg_memory_utilization=0.42,
        runtime_hours_per_month=150,
    )
    linear = evaluate_job_cost(job, policy_doc, usage)
    explicit = evaluate_job_cost(job, policy_doc, usage, sigma=0.0)
    assert explicit == linear
    assert explicit.potential_monthly_savings == 834.75


def test_sigma_worked_example_clickstream(job_factory, policy_doc, usage_factory):
    """The clickstream worked example under sigma=0.3.

    C(20) = 20 / (1 + 0.3*19) = 20/6.7 ~= 2.985 worker-equivalents, so the
    conserved demand is 0.46 * C(20) ~= 1.373 and the required capacity is
    K = 1.373 / 0.65 ~= 2.113. Inverting C: N >= K(1-s)/(1-sK) ~= 4.04, so
    workers_min = 5 (vs. 15 under the linear model). Boundary check:
    C(4) ~= 2.105 < K <= C(5) ~= 2.273.

    Combined with the architecture swap:
        current  = 0.768 * 20 * 150 = 2304.00
        proposed = 0.653 *  5 * 150 =  489.75
        savings  = 1814.25
    """
    assert effective_capacity(4, 0.3) < 2.113 < effective_capacity(5, 0.3)
    assert worker_floor(0.46, 20, 0.65, 0.3) == 5

    job = job_factory(instance_type="m6i.4xlarge", architecture="x86_64", workers=20)
    usage = usage_factory(
        avg_cpu_utilization=0.28,
        p95_cpu_utilization=0.46,
        avg_memory_utilization=0.42,
        runtime_hours_per_month=150,
    )
    result = evaluate_job_cost(job, policy_doc, usage, sigma=0.3)

    assert result.estimated_monthly_cost == 2304.00
    assert result.potential_monthly_savings == 1814.25
    reduce_finding = next(f for f in result.findings if f.code == REDUCE_WORKER_COUNT)
    assert "5" in reduce_finding.remediation


def test_sigma_target_unreachable_keeps_current_workers(
    job_factory, policy_doc, usage_factory
):
    # With sigma=0.3, C(N) never exceeds 1/0.3 ~= 3.33 worker-equivalents.
    # p95=0.78 at 20 workers needs K = 0.78 * C(20) / 0.65 ~= 3.58 > 3.33,
    # so no worker count can reach the target: the floor must fall back to
    # the current count and no reduction may be recommended.
    assert worker_floor(0.78, 20, 0.65, 0.3) == 20

    job = job_factory(instance_type="m7g.4xlarge", architecture="arm64", workers=20)
    usage = usage_factory(
        p95_cpu_utilization=0.78,
        avg_memory_utilization=0.78,
        runtime_hours_per_month=730,
    )
    result = evaluate_job_cost(job, policy_doc, usage, sigma=0.3)
    assert REDUCE_WORKER_COUNT not in codes(result.findings)


def test_sigma_memory_can_still_bind(job_factory, policy_doc, usage_factory):
    # Same shape as the linear memory-binding test, under sigma=0.3:
    #   cpu floor: K = 0.20 * C(20) / 0.65 ~= 0.918 -> floor 1
    #   mem floor: K = 0.60 * C(20) / 0.65 ~= 2.755 -> ceil(11.13) = 12
    # workers_min must be 12 — the memory floor also goes through C(N).
    job = job_factory(instance_type="m7g.4xlarge", architecture="arm64", workers=20)
    usage = usage_factory(
        p95_cpu_utilization=0.20, avg_memory_utilization=0.60, runtime_hours_per_month=100
    )
    result = evaluate_job_cost(job, policy_doc, usage, sigma=0.3)
    reduce_finding = next(f for f in result.findings if f.code == REDUCE_WORKER_COUNT)
    assert "12" in reduce_finding.remediation


def test_single_worker_is_sigma_invariant():
    # C(1) = 1 for every sigma: one worker has no coordination overhead,
    # and a job already at one worker can never be reduced further.
    for sigma in (0.0, 0.3, 1.0):
        assert effective_capacity(1, sigma) == 1.0
        assert worker_floor(0.30, 1, 0.65, sigma) == 1
