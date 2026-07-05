"""
Shared fixtures and builders. `make_job()` returns a valid, passing prod
job and `make_usage()` a healthy usage record; each test overrides only
the field it's exercising, so the changed value states the scenario.
"""

import pytest

from pipeline_review.models import (
    Cluster,
    EnvPolicy,
    Job,
    JobData,
    PolicyDocument,
    PricingEntry,
    Spark,
    UsageRecord,
)


@pytest.fixture
def pricing():
    """The four-instance catalog from the sample policy.yaml: two
    x86_64/arm64 pairs with equal vcpu/memory, so the architecture-swap
    logic is exercisable.
    """
    return {
        "m6i.2xlarge": PricingEntry(
            hourly=0.384, vcpu=8, memory_gb=32, architecture="x86_64"
        ),
        "m6i.4xlarge": PricingEntry(
            hourly=0.768, vcpu=16, memory_gb=64, architecture="x86_64"
        ),
        "m7g.2xlarge": PricingEntry(
            hourly=0.326, vcpu=8, memory_gb=32, architecture="arm64"
        ),
        "m7g.4xlarge": PricingEntry(
            hourly=0.653, vcpu=16, memory_gb=64, architecture="arm64"
        ),
    }


@pytest.fixture
def prod_policy():
    """The assignment's sample `prod` policy, unmodified."""
    return EnvPolicy(
        require_dynamic_allocation_for_batch=True,
        max_executor_cores=5,
        max_executor_memory_gb=24,
        allowed_architectures=["x86_64", "arm64"],
        preferred_architecture="arm64",
        fail_on_unknown_instance_type=True,
        warn_if_estimated_utilization_below=0.35,
        target_utilization=0.65,
    )


@pytest.fixture
def policy_doc(prod_policy, pricing):
    """Only `prod` is defined, mirroring the sample policy; non-prod envs
    exercise the NO_POLICY_DEFINED path.
    """
    return PolicyDocument(policies={"prod": prod_policy}, pricing=pricing)


def make_job(
    name="test-job",
    env="prod",
    type="batch",
    instance_type="m7g.4xlarge",  # arm64: already the preferred architecture
    workers=20,
    architecture="arm64",
    executor_cores=4,
    executor_memory_gb=16,
    dynamic_allocation=True,
) -> Job:
    """A job with no findings against the fixtures above: known instance
    type, preferred architecture, limits under the caps, dynamic
    allocation on. Tests override the one field they want to violate.
    """
    return Job(
        name=name,
        env=env,
        type=type,
        engine="spark",
        cluster=Cluster(
            instance_type=instance_type, workers=workers, architecture=architecture
        ),
        spark=Spark(
            executor_cores=executor_cores,
            executor_memory_gb=executor_memory_gb,
            dynamic_allocation=dynamic_allocation,
            max_executors=80,
        ),
        data=JobData(schedule="daily", input_gb_per_day=900),
    )


@pytest.fixture
def job_factory():
    return make_job


def make_usage(
    avg_cpu_utilization=0.5,
    p95_cpu_utilization=0.7,
    avg_memory_utilization=0.5,
    runtime_hours_per_month=730,
) -> UsageRecord:
    """A healthy, complete usage record: avg CPU is above the 0.35 warn
    threshold, and p95 is high enough that the worker floor
    (ceil(0.7 * 20 / 0.65) = 22, clamped to 20) recommends nothing —
    default job + default usage produces zero findings.
    """
    return UsageRecord(
        avg_cpu_utilization=avg_cpu_utilization,
        p95_cpu_utilization=p95_cpu_utilization,
        avg_memory_utilization=avg_memory_utilization,
        runtime_hours_per_month=runtime_hours_per_month,
    )


@pytest.fixture
def usage_factory():
    return make_usage
