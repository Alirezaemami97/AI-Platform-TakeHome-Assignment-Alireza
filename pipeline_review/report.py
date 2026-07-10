"""
Assembly layer: combines evaluation.py's findings and cost result for each
job, derives its pass/warn/fail status from finding severities, and
serializes everything to a plain dict for json.dump.
"""

from pipeline_review.evaluation import evaluate_job_cost, evaluate_job_policy
from pipeline_review.models import FAIL, PASS, WARN, Job, JobReport, PolicyDocument


def _finding_sort_key(finding):
    """Fail findings first, then alphabetically by code within a severity."""
    severity_rank = {FAIL: 0, WARN: 1}
    return (severity_rank[finding.severity], finding.code)


def derive_status(findings: list) -> str:
    """The only place that turns findings into a pass/warn/fail status."""
    if any(f.severity == FAIL for f in findings):
        return FAIL
    if any(f.severity == WARN for f in findings):
        return WARN
    return PASS


def build_job_report(
    job: Job, policy_doc: PolicyDocument, usage_doc: dict, sigma: float = 0.0
) -> JobReport:
    """Evaluate one job end-to-end: guardrails + cost, combined."""
    usage_record = usage_doc.get(job.name)

    policy_findings = evaluate_job_policy(job, policy_doc, usage_record)
    cost_result = evaluate_job_cost(job, policy_doc, usage_record, sigma=sigma)

    all_findings = policy_findings + cost_result.findings
    all_findings.sort(key=_finding_sort_key)

    return JobReport(
        name=job.name,
        env=job.env,
        status=derive_status(all_findings),
        findings=all_findings,
        estimated_monthly_cost=cost_result.estimated_monthly_cost,
        potential_monthly_savings=cost_result.potential_monthly_savings,
    )


def _finding_to_dict(finding) -> dict:
    """Serialize one Finding into its JSON dict shape."""
    return {
        "code": finding.code,
        "severity": finding.severity,
        "message": finding.message,
        "remediation": finding.remediation,
    }


def _job_report_to_dict(job_report: JobReport) -> dict:
    """Serialize one JobReport into its JSON dict shape."""
    return {
        "name": job_report.name,
        "env": job_report.env,
        "status": job_report.status,
        "findings": [_finding_to_dict(f) for f in job_report.findings],
        "estimated_monthly_cost": job_report.estimated_monthly_cost,
        "potential_monthly_savings": job_report.potential_monthly_savings,
    }


def generate_report(
    jobs: list, policy_doc: PolicyDocument, usage_doc: dict, sigma: float = 0.0
) -> dict:
    """Build the full report dict, ready for `json.dump`. Jobs keep their
    input order; only findings within a job are sorted. `sigma` is the
    scaling-model overhead factor (0.0 = linear) and is echoed into the
    report so reviewers can see which model produced the numbers.
    """
    job_reports = [
        build_job_report(job, policy_doc, usage_doc, sigma=sigma) for job in jobs
    ]

    summary = {"total": len(job_reports), "pass": 0, "warn": 0, "fail": 0}
    for jr in job_reports:
        summary[jr.status] += 1

    return {
        "summary": summary,
        "scaling_model": {"sigma": sigma},
        "jobs": [_job_report_to_dict(jr) for jr in job_reports],
    }
