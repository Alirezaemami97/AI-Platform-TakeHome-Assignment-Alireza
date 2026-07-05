"""
Tests for evaluate_job_policy — the guardrail pass/warn/fail rules
(assignment requirements 1-3). Each test isolates one rule and, where
relevant, also checks it does NOT fire for a nearby condition (e.g.
dynamic allocation is only required for batch jobs, so streaming is
exempt).
"""

from dataclasses import replace

from pipeline_review.evaluation import evaluate_job_policy, find_equivalent_instance
from pipeline_review.models import (
    ARCHITECTURE_MISMATCH,
    DYNAMIC_ALLOCATION_REQUIRED,
    EXECUTOR_CORES_EXCEEDED,
    EXECUTOR_MEMORY_EXCEEDED,
    INCOMPLETE_USAGE_DATA,
    LOW_UTILIZATION,
    NO_POLICY_DEFINED,
    NON_PREFERRED_ARCHITECTURE,
    UNKNOWN_INSTANCE_TYPE,
    UNSUPPORTED_ARCHITECTURE,
    EnvPolicy,
    PolicyDocument,
    PricingEntry,
)


def codes(findings):
    """Reduce a list[Finding] to a set of codes."""
    return {f.code for f in findings}


# ---------------------------------------------------------------------
# Baseline: the "clean" job from conftest.make_job triggers nothing.
# ---------------------------------------------------------------------


def test_clean_job_has_no_guardrail_findings(job_factory, policy_doc, usage_factory):
    job = job_factory()
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert findings == []


# ---------------------------------------------------------------------
# Unknown instance type (epistemic tier — fail; short-circuits
# architecture checks, per DESIGN.md's "rule ordering" section).
# ---------------------------------------------------------------------


def test_unknown_instance_type_fails(job_factory, policy_doc, usage_factory):
    job = job_factory(instance_type="does-not-exist.xlarge")
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert UNKNOWN_INSTANCE_TYPE in codes(findings)
    assert next(f for f in findings if f.code == UNKNOWN_INSTANCE_TYPE).severity == "fail"


def test_unknown_instance_type_downgrades_to_warn_when_policy_allows(
    job_factory, prod_policy, pricing, usage_factory
):
    # Same violation, but the policy author relaxed the rule:
    # fail_on_unknown_instance_type=false means "flag it, don't block it."
    lenient = replace(prod_policy, fail_on_unknown_instance_type=False)
    policy_doc = PolicyDocument(policies={"prod": lenient}, pricing=pricing)
    job = job_factory(instance_type="does-not-exist.xlarge")
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    found = next(f for f in findings if f.code == UNKNOWN_INSTANCE_TYPE)
    assert found.severity == "warn"


def test_unknown_instance_type_skips_architecture_checks(
    job_factory, policy_doc, usage_factory
):
    # No catalog entry means no architecture to compare against, so none
    # of the architecture findings may fire.
    job = job_factory(instance_type="does-not-exist.xlarge", architecture="x86_64")
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert codes(findings) & {
        ARCHITECTURE_MISMATCH,
        UNSUPPORTED_ARCHITECTURE,
        NON_PREFERRED_ARCHITECTURE,
    } == set()


def test_unknown_instance_type_does_not_skip_independent_checks(
    job_factory, policy_doc, usage_factory
):
    # Executor limits and dynamic-allocation checks don't need the pricing
    # catalog, so they must still run even when the instance type is
    # unknown.
    job = job_factory(instance_type="does-not-exist.xlarge", executor_cores=99)
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert EXECUTOR_CORES_EXCEEDED in codes(findings)


# ---------------------------------------------------------------------
# Unsupported architecture (certain-policy tier — fail).
# ---------------------------------------------------------------------


def test_unsupported_architecture_fails(job_factory):
    # Inline PolicyDocument: needs a catalog architecture that isn't on
    # the allow-list, which the shared pricing fixture doesn't have.
    policy_doc = PolicyDocument(
        policies={
            "prod": EnvPolicy(
                require_dynamic_allocation_for_batch=True,
                max_executor_cores=5,
                max_executor_memory_gb=24,
                allowed_architectures=["x86_64", "arm64"],
                preferred_architecture="arm64",
                fail_on_unknown_instance_type=True,
                warn_if_estimated_utilization_below=0.35,
                target_utilization=0.65,
            )
        },
        pricing={
            "exotic.large": PricingEntry(
                hourly=1.0, vcpu=8, memory_gb=32, architecture="ppc64"
            )
        },
    )
    job = job_factory(instance_type="exotic.large", architecture="ppc64")
    findings = evaluate_job_policy(job, policy_doc, None)
    found = next(f for f in findings if f.code == UNSUPPORTED_ARCHITECTURE)
    assert found.severity == "fail"


# ---------------------------------------------------------------------
# Architecture mismatch (config vs. catalog) — informational warn.
# ---------------------------------------------------------------------


def test_architecture_mismatch_warns_when_job_field_disagrees_with_catalog(
    job_factory, policy_doc, usage_factory
):
    # The job CLAIMS x86_64, but m7g.4xlarge is arm64 in the catalog.
    job = job_factory(instance_type="m7g.4xlarge", architecture="x86_64")
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    found = next(f for f in findings if f.code == ARCHITECTURE_MISMATCH)
    assert found.severity == "warn"
    assert "arm64" in found.message  # the catalog's (authoritative) value


def test_no_architecture_mismatch_when_fields_agree(
    job_factory, policy_doc, usage_factory
):
    job = job_factory(instance_type="m7g.4xlarge", architecture="arm64")
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert ARCHITECTURE_MISMATCH not in codes(findings)


# ---------------------------------------------------------------------
# Non-preferred architecture — warn only when a compatible swap exists.
# ---------------------------------------------------------------------


def test_non_preferred_architecture_warns_when_equivalent_exists(
    job_factory, policy_doc, usage_factory
):
    job = job_factory(instance_type="m6i.4xlarge", architecture="x86_64")
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    found = next(f for f in findings if f.code == NON_PREFERRED_ARCHITECTURE)
    assert "m7g.4xlarge" in found.remediation


def test_non_preferred_architecture_silent_when_no_equivalent_exists(job_factory):
    # A catalog where the only arm64 entry has a DIFFERENT vcpu/memory
    # spec than the x86_64 entry the job uses — no valid swap target.
    policy_doc = PolicyDocument(
        policies={
            "prod": EnvPolicy(
                require_dynamic_allocation_for_batch=True,
                max_executor_cores=5,
                max_executor_memory_gb=24,
                allowed_architectures=["x86_64", "arm64"],
                preferred_architecture="arm64",
                fail_on_unknown_instance_type=True,
                warn_if_estimated_utilization_below=0.35,
                target_utilization=0.65,
            )
        },
        pricing={
            "m6i.4xlarge": PricingEntry(
                hourly=0.768, vcpu=16, memory_gb=64, architecture="x86_64"
            ),
            "m7g.2xlarge": PricingEntry(
                hourly=0.326, vcpu=8, memory_gb=32, architecture="arm64"
            ),
        },
    )
    job = job_factory(instance_type="m6i.4xlarge", architecture="x86_64")
    findings = evaluate_job_policy(job, policy_doc, None)
    assert NON_PREFERRED_ARCHITECTURE not in codes(findings)


def test_find_equivalent_instance_matches_on_vcpu_and_memory(pricing):
    entry = pricing["m6i.4xlarge"]  # 16 vcpu, 64 GB, x86_64
    assert find_equivalent_instance(pricing, entry, "arm64") == "m7g.4xlarge"


def test_find_equivalent_instance_returns_none_when_no_match(pricing):
    entry = pricing["m6i.4xlarge"]
    assert find_equivalent_instance(pricing, entry, "gpu_arch_that_does_not_exist") is None


# ---------------------------------------------------------------------
# Executor resource limits (safety tier — fail).
# ---------------------------------------------------------------------


def test_executor_cores_within_limit_passes(job_factory, policy_doc, usage_factory):
    job = job_factory(executor_cores=5)  # exactly at the limit: allowed
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert EXECUTOR_CORES_EXCEEDED not in codes(findings)


def test_executor_cores_over_limit_fails(job_factory, policy_doc, usage_factory):
    job = job_factory(executor_cores=6)
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    found = next(f for f in findings if f.code == EXECUTOR_CORES_EXCEEDED)
    assert found.severity == "fail"


def test_executor_memory_over_limit_fails(job_factory, policy_doc, usage_factory):
    job = job_factory(executor_memory_gb=25)
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    found = next(f for f in findings if f.code == EXECUTOR_MEMORY_EXCEEDED)
    assert found.severity == "fail"


# ---------------------------------------------------------------------
# Dynamic allocation required for batch (certain-policy tier — fail).
# ---------------------------------------------------------------------


def test_batch_without_dynamic_allocation_fails(job_factory, policy_doc, usage_factory):
    job = job_factory(type="batch", dynamic_allocation=False)
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    found = next(f for f in findings if f.code == DYNAMIC_ALLOCATION_REQUIRED)
    assert found.severity == "fail"


def test_streaming_without_dynamic_allocation_is_exempt(
    job_factory, policy_doc, usage_factory
):
    # The rule is scoped to type == "batch" only.
    job = job_factory(type="streaming", dynamic_allocation=False)
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert DYNAMIC_ALLOCATION_REQUIRED not in codes(findings)


# ---------------------------------------------------------------------
# Low utilization warning — based on AVERAGE cpu, capped at warn.
# ---------------------------------------------------------------------


def test_low_average_utilization_warns(job_factory, policy_doc, usage_factory):
    job = job_factory()
    usage = usage_factory(avg_cpu_utilization=0.10)
    findings = evaluate_job_policy(job, policy_doc, usage)
    found = next(f for f in findings if f.code == LOW_UTILIZATION)
    assert found.severity == "warn"


def test_utilization_at_or_above_threshold_does_not_warn(
    job_factory, policy_doc, usage_factory
):
    job = job_factory()
    usage = usage_factory(avg_cpu_utilization=0.35)  # exactly at threshold
    findings = evaluate_job_policy(job, policy_doc, usage)
    assert LOW_UTILIZATION not in codes(findings)


# ---------------------------------------------------------------------
# Missing / incomplete usage data — warn, never fail.
# ---------------------------------------------------------------------


def test_missing_usage_record_warns(job_factory, policy_doc):
    job = job_factory()
    findings = evaluate_job_policy(job, policy_doc, None)
    found = next(f for f in findings if f.code == INCOMPLETE_USAGE_DATA)
    assert found.severity == "warn"


def test_partial_usage_record_warns_and_names_missing_fields(
    job_factory, policy_doc
):
    from pipeline_review.models import UsageRecord

    job = job_factory()
    usage = UsageRecord(avg_cpu_utilization=0.5)  # everything else missing
    findings = evaluate_job_policy(job, policy_doc, usage)
    found = next(f for f in findings if f.code == INCOMPLETE_USAGE_DATA)
    assert "p95_cpu_utilization" in found.message
    assert "runtime_hours_per_month" in found.message


# ---------------------------------------------------------------------
# No policy defined for the job's environment.
# ---------------------------------------------------------------------


def test_no_policy_for_environment_only_emits_no_policy_finding(
    job_factory, policy_doc, usage_factory
):
    # Would otherwise fail two guardrails, but "staging" has no policy,
    # so only the transparency finding fires.
    job = job_factory(env="staging", executor_cores=999, dynamic_allocation=False)
    findings = evaluate_job_policy(job, policy_doc, usage_factory())
    assert codes(findings) == {NO_POLICY_DEFINED}
    assert findings[0].severity == "warn"
