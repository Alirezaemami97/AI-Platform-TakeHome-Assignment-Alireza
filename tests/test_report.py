"""
Tests for report.py: status derivation, finding ordering, and the shape
and determinism of generate_report's output.
"""

from pipeline_review.models import make_finding
from pipeline_review.report import derive_status, generate_report


# ---------------------------------------------------------------------
# derive_status: the ONLY function that turns findings into pass/warn/fail.
# ---------------------------------------------------------------------


def test_no_findings_is_pass():
    assert derive_status([]) == "pass"


def test_any_warn_finding_is_warn():
    findings = [make_finding("LOW_UTILIZATION", "low")]
    assert derive_status(findings) == "warn"


def test_any_fail_finding_is_fail_even_with_warns_present():
    findings = [
        make_finding("LOW_UTILIZATION", "low"),
        make_finding("EXECUTOR_CORES_EXCEEDED", "too many cores"),
    ]
    assert derive_status(findings) == "fail"


# ---------------------------------------------------------------------
# generate_report: end-to-end shape, ordering, and summary counts.
# ---------------------------------------------------------------------


def test_generate_report_preserves_job_order_and_counts_summary(
    job_factory, policy_doc, usage_factory
):
    # job A: clean pass. job B: forced fail (executor cores way over).
    job_a = job_factory(name="a-job")
    job_b = job_factory(name="b-job", executor_cores=999)

    report = generate_report([job_a, job_b], policy_doc, {
        "a-job": usage_factory(),
        "b-job": usage_factory(),
    })

    assert [j["name"] for j in report["jobs"]] == ["a-job", "b-job"]
    assert report["summary"] == {"total": 2, "pass": 1, "warn": 0, "fail": 1}
    assert report["jobs"][0]["status"] == "pass"
    assert report["jobs"][1]["status"] == "fail"


def test_findings_are_sorted_fail_before_warn(job_factory, policy_doc, usage_factory):
    # This job fails dynamic-allocation (fail) AND is low-utilization
    # (warn). Regardless of the order the checks run internally, the
    # serialized findings list must show the fail first.
    job = job_factory(type="batch", dynamic_allocation=False)
    usage = usage_factory(avg_cpu_utilization=0.05)

    report = generate_report([job], policy_doc, {job.name: usage})
    severities = [f["severity"] for f in report["jobs"][0]["findings"]]

    assert severities == sorted(severities, key=lambda s: {"fail": 0, "warn": 1}[s])
    assert severities[0] == "fail"


def test_report_is_json_serializable(job_factory, policy_doc, usage_factory):
    import json

    job = job_factory()
    report = generate_report([job], policy_doc, {job.name: usage_factory()})
    # Round-tripping proves every value is a plain JSON-safe type.
    assert json.loads(json.dumps(report)) == report
