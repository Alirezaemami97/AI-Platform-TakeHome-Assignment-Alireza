"""
Parse jobs.yaml / policy.yaml / usage.json into models.py types. Required
fields are indexed with `[]` so malformed input fails loudly — cli.py turns
the KeyError into a user-facing error; optional fields use `.get()`.
"""

import json
import yaml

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

def load_jobs(path: str) -> list:
    """Read jobs.yaml and return a list[Job]."""
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    jobs = []
    for raw_job in raw["jobs"]:
        raw_cluster = raw_job["cluster"]
        cluster = Cluster(
            instance_type=raw_cluster["instance_type"],
            workers=raw_cluster["workers"],
            architecture=raw_cluster["architecture"],
        )

        raw_spark = raw_job["spark"]
        spark = Spark(
            executor_cores=raw_spark["executor_cores"],
            executor_memory_gb=raw_spark["executor_memory_gb"],
            dynamic_allocation=raw_spark["dynamic_allocation"],
            # Optional: no check reads it.
            max_executors=raw_spark.get("max_executors"),
        )

        raw_data = raw_job["data"]
        data = JobData(
            schedule=raw_data["schedule"],
            input_gb_per_day=raw_data.get("input_gb_per_day"),
            input_events_per_second=raw_data.get("input_events_per_second"),
        )

        jobs.append(
            Job(
                name=raw_job["name"],
                env=raw_job["env"],
                type=raw_job["type"],
                engine=raw_job["engine"],
                cluster=cluster,
                spark=spark,
                data=data,
            )
        )

    return jobs

def load_policy(path: str) -> PolicyDocument:
    """Read policy.yaml and return a PolicyDocument (policies + pricing)."""
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    policies = {}
    for env_name, raw_policy in raw["policies"].items():
        policies[env_name] = EnvPolicy(
            require_dynamic_allocation_for_batch=raw_policy[
                "require_dynamic_allocation_for_batch"
            ],
            max_executor_cores=raw_policy["max_executor_cores"],
            max_executor_memory_gb=raw_policy["max_executor_memory_gb"],
            allowed_architectures=list(raw_policy["allowed_architectures"]),
            preferred_architecture=raw_policy["preferred_architecture"],
            fail_on_unknown_instance_type=raw_policy[
                "fail_on_unknown_instance_type"
            ],
            warn_if_estimated_utilization_below=raw_policy[
                "warn_if_estimated_utilization_below"
            ],
            target_utilization=raw_policy["target_utilization"],
        )

    pricing = {}
    for instance_type, raw_entry in raw["pricing"].items():
        pricing[instance_type] = PricingEntry(
            hourly=raw_entry["hourly"],
            vcpu=raw_entry["vcpu"],
            memory_gb=raw_entry["memory_gb"],
            architecture=raw_entry["architecture"],
        )

    return PolicyDocument(policies=policies, pricing=pricing)

def load_usage(path: str) -> dict:
    """Read usage.json and return dict[job_name, UsageRecord]. Jobs with
    no entry are absent from the dict; callers handle the None from .get().
    """
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    usage = {}
    for job_name, raw_record in raw.items():
        usage[job_name] = UsageRecord(
            avg_cpu_utilization=raw_record.get("avg_cpu_utilization"),
            p95_cpu_utilization=raw_record.get("p95_cpu_utilization"),
            avg_memory_utilization=raw_record.get("avg_memory_utilization"),
            runtime_hours_per_month=raw_record.get("runtime_hours_per_month"),
        )

    return usage