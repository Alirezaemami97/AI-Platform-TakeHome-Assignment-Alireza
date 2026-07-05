"""
End-to-end tests through the real CLI entry point against files on disk —
the only test module that touches argparse or the filesystem. main([...])
is called in-process rather than as a subprocess: same coverage, faster,
and failures show a normal traceback.
"""

import json

from pipeline_review.cli import main

JOBS_YAML = """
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
"""

POLICY_YAML = """
policies:
  prod:
    require_dynamic_allocation_for_batch: true
    max_executor_cores: 5
    max_executor_memory_gb: 24
    allowed_architectures: [x86_64, arm64]
    preferred_architecture: arm64
    fail_on_unknown_instance_type: true
    warn_if_estimated_utilization_below: 0.35
    target_utilization: 0.65

pricing:
  m6i.4xlarge:
    hourly: 0.768
    vcpu: 16
    memory_gb: 64
    architecture: x86_64
  m7g.4xlarge:
    hourly: 0.653
    vcpu: 16
    memory_gb: 64
    architecture: arm64
"""

USAGE_JSON = json.dumps(
    {
        "clickstream-daily-rollup": {
            "avg_cpu_utilization": 0.28,
            "p95_cpu_utilization": 0.46,
            "avg_memory_utilization": 0.42,
            "runtime_hours_per_month": 150,
        }
    }
)


def _write_inputs(tmp_path):
    jobs_path = tmp_path / "jobs.yaml"
    policy_path = tmp_path / "policy.yaml"
    usage_path = tmp_path / "usage.json"
    jobs_path.write_text(JOBS_YAML)
    policy_path.write_text(POLICY_YAML)
    usage_path.write_text(USAGE_JSON)
    return jobs_path, policy_path, usage_path


def _write_policy_and_usage(tmp_path):
    """Write policy/usage only, for tests that supply their own broken
    jobs.yaml.
    """
    policy_path = tmp_path / "policy.yaml"
    usage_path = tmp_path / "usage.json"
    policy_path.write_text(POLICY_YAML)
    usage_path.write_text(USAGE_JSON)
    return policy_path, usage_path


def test_end_to_end_produces_expected_report(tmp_path):
    jobs_path, policy_path, usage_path = _write_inputs(tmp_path)
    out_path = tmp_path / "report.json"

    exit_code = main(
        [
            str(jobs_path),
            str(policy_path),
            "--usage",
            str(usage_path),
            "--out",
            str(out_path),
        ]
    )

    assert exit_code == 0
    report = json.loads(out_path.read_text())
    assert report["summary"] == {"total": 1, "pass": 0, "warn": 0, "fail": 1}
    job = report["jobs"][0]
    assert job["status"] == "fail"  # dynamic_allocation disabled for a batch job
    assert job["estimated_monthly_cost"] == 2304.00
    assert job["potential_monthly_savings"] == 834.75


def test_missing_jobs_file_exits_nonzero_with_message(tmp_path, capsys):
    _, policy_path, usage_path = _write_inputs(tmp_path)
    exit_code = main(
        [
            str(tmp_path / "does-not-exist.yaml"),
            str(policy_path),
            "--usage",
            str(usage_path),
            "--out",
            str(tmp_path / "report.json"),
        ]
    )
    assert exit_code == 1
    assert "does-not-exist.yaml" in capsys.readouterr().err


def test_malformed_yaml_exits_nonzero_with_message(tmp_path, capsys):
    jobs_path = tmp_path / "jobs.yaml"
    jobs_path.write_text("jobs: [this is not: valid: yaml:")
    policy_path, usage_path = _write_policy_and_usage(tmp_path)

    exit_code = main(
        [
            str(jobs_path),
            str(policy_path),
            "--usage",
            str(usage_path),
            "--out",
            str(tmp_path / "report.json"),
        ]
    )
    assert exit_code == 1
    assert "YAML" in capsys.readouterr().err


def test_missing_required_field_exits_nonzero_with_message(tmp_path, capsys):
    jobs_path = tmp_path / "jobs.yaml"
    # Valid YAML, but a job missing its required "cluster" block.
    jobs_path.write_text("jobs:\n  - name: broken\n    env: prod\n    type: batch\n    engine: spark\n")
    policy_path, usage_path = _write_policy_and_usage(tmp_path)

    exit_code = main(
        [
            str(jobs_path),
            str(policy_path),
            "--usage",
            str(usage_path),
            "--out",
            str(tmp_path / "report.json"),
        ]
    )
    assert exit_code == 1
    assert "required field" in capsys.readouterr().err
