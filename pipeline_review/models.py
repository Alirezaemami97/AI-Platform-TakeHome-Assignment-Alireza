"""
Typed shapes for the three input files and the report output, plus the
finding-code registry. Optional fields are deliberate: absent data stays
`None` so downstream code can tell "unknown" apart from "known zero".
"""

from dataclasses import dataclass, field
from typing import Optional

# Job input shape:

@dataclass(frozen=True)
class Cluster:
    """The `cluster:` block of a job: what hardware it asked for."""

    instance_type: str
    workers: int

    # As claimed by the job author; the pricing catalog's value wins if
    # the two disagree (see ARCHITECTURE_MISMATCH in evaluation.py).
    architecture: str

@dataclass(frozen=True)
class Spark:
    """The `spark:` block of a job: Spark-specific tuning knobs."""

    executor_cores: int
    executor_memory_gb: float
    dynamic_allocation: bool
    max_executors: Optional[int] = None

@dataclass(frozen=True)
class JobData:
    """The `data:` block of a job: how much data it processes and how often."""

    schedule: str
    input_gb_per_day: Optional[float] = None
    input_events_per_second: Optional[float] = None

@dataclass(frozen=True)
class Job:
    """One entry from `jobs.yaml`'s `jobs:` list, fully parsed."""

    name: str
    env: str
    type: str  # "batch" or "streaming"
    engine: str
    cluster: Cluster
    spark: Spark
    data: JobData


# Policy input shape:

@dataclass(frozen=True)
class EnvPolicy:
    """Guardrail rules for a single environment (e.g. "prod")."""

    require_dynamic_allocation_for_batch: bool
    max_executor_cores: int
    max_executor_memory_gb: float
    allowed_architectures: list
    preferred_architecture: str
    fail_on_unknown_instance_type: bool
    warn_if_estimated_utilization_below: float
    target_utilization: float

@dataclass(frozen=True)
class PricingEntry:
    """One instance type's hardware spec and hourly on-demand price."""

    hourly: float
    vcpu: int
    memory_gb: float
    architecture: str

@dataclass(frozen=True)
class PolicyDocument:
    """The fully parsed contents of policy.yaml: policies + pricing table."""

    policies: dict  # dict[str, EnvPolicy], keyed by environment name
    pricing: dict  # dict[str, PricingEntry], keyed by instance type name


# Usage input shape:

@dataclass(frozen=True)
class UsageRecord:
    """Historical usage metrics for one job, as reported by usage.json."""

    avg_cpu_utilization: Optional[float] = None
    p95_cpu_utilization: Optional[float] = None
    avg_memory_utilization: Optional[float] = None
    runtime_hours_per_month: Optional[float] = None

    def missing_fields(self) -> list:
        """Return the names of every field that is None."""
        names = (
            "avg_cpu_utilization",
            "p95_cpu_utilization",
            "avg_memory_utilization",
            "runtime_hours_per_month",
        )
        return [name for name in names if getattr(self, name) is None]


# Output shape: findings and the final report for each job

@dataclass(frozen=True)
class Finding:
    """One reportable observation about a job."""

    code: str
    severity: str  # "fail" or "warn"
    message: str
    remediation: Optional[str] = None


@dataclass(frozen=True)
class JobReport:
    """The fully assembled result for a single job."""

    name: str
    env: str
    status: str  # "pass" | "warn" | "fail" — see report.py:derive_status
    findings: list = field(default_factory=list)  # list[Finding]
    estimated_monthly_cost: Optional[float] = None
    potential_monthly_savings: Optional[float] = None



# Finding codes & severities

FAIL = "fail"
WARN = "warn"
PASS = "pass"  # not a Finding severity (no finding = pass); used by report.py

# Blocking (fail) tier
UNKNOWN_INSTANCE_TYPE = "UNKNOWN_INSTANCE_TYPE"
UNSUPPORTED_ARCHITECTURE = "UNSUPPORTED_ARCHITECTURE"
EXECUTOR_CORES_EXCEEDED = "EXECUTOR_CORES_EXCEEDED"
EXECUTOR_MEMORY_EXCEEDED = "EXECUTOR_MEMORY_EXCEEDED"
DYNAMIC_ALLOCATION_REQUIRED = "DYNAMIC_ALLOCATION_REQUIRED"

# Warning tier
NON_PREFERRED_ARCHITECTURE = "NON_PREFERRED_ARCHITECTURE"
LOW_UTILIZATION = "LOW_UTILIZATION"
INCOMPLETE_USAGE_DATA = "INCOMPLETE_USAGE_DATA"
ARCHITECTURE_MISMATCH = "ARCHITECTURE_MISMATCH"
NO_POLICY_DEFINED = "NO_POLICY_DEFINED"

# Rightsizing opportunity findings (also warn-tier)
REDUCE_WORKER_COUNT = "REDUCE_WORKER_COUNT"
SWITCH_ARCHITECTURE = "SWITCH_ARCHITECTURE"

SEVERITY = {
    UNKNOWN_INSTANCE_TYPE: FAIL,
    UNSUPPORTED_ARCHITECTURE: FAIL,
    EXECUTOR_CORES_EXCEEDED: FAIL,
    EXECUTOR_MEMORY_EXCEEDED: FAIL,
    DYNAMIC_ALLOCATION_REQUIRED: FAIL,
    NON_PREFERRED_ARCHITECTURE: WARN,
    LOW_UTILIZATION: WARN,
    INCOMPLETE_USAGE_DATA: WARN,
    ARCHITECTURE_MISMATCH: WARN,
    NO_POLICY_DEFINED: WARN,
    REDUCE_WORKER_COUNT: WARN,
    SWITCH_ARCHITECTURE: WARN,
}


def make_finding(
    code: str,
    message: str,
    remediation: Optional[str] = None,
    severity: Optional[str] = None,
) -> Finding:
    """Build a `Finding`; severity comes from `SEVERITY` unless overridden."""
    return Finding(
        code=code,
        severity=severity if severity is not None else SEVERITY[code],
        message=message,
        remediation=remediation,
    )