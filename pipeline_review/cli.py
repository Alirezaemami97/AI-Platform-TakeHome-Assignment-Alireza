"""
Command-line entry point: parses args, loads the inputs, writes the JSON
report, and turns input errors (missing files, bad YAML/JSON, missing
required fields) into a short stderr message + exit code 1.

    python -m pipeline_review path/to/jobs.yaml path/to/policy.yaml \\
        --usage path/to/usage.json --out report.json

The PIPELINE_REVIEW_SIGMA environment variable sets the scaling model's
coordination-overhead factor (0.0..1.0); unset or 0 means linear scaling.
"""

import argparse
import json
import os
import sys
import yaml

from pipeline_review.loaders import load_jobs, load_policy, load_usage
from pipeline_review.report import generate_report

SIGMA_ENV_VAR = "PIPELINE_REVIEW_SIGMA"


def read_sigma_from_env() -> float:
    """Read and validate the scaling-overhead factor from the environment.
    Unset means 0.0 (linear). Raises ValueError with a user-facing message
    on a non-numeric or out-of-range value.
    """
    raw = os.environ.get(SIGMA_ENV_VAR)
    if raw is None or raw.strip() == "":
        return 0.0
    try:
        sigma = float(raw)
    except ValueError:
        raise ValueError(
            f"{SIGMA_ENV_VAR} must be a number, got {raw!r}"
        ) from None
    if not 0.0 <= sigma <= 1.0:
        raise ValueError(
            f"{SIGMA_ENV_VAR} must be between 0.0 and 1.0, got {raw!r}"
        )
    return sigma


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct the argparse parser for this tool."""
    parser = argparse.ArgumentParser(
        prog="pipeline_review",
        description=(
            "Review submitted Spark job configurations against platform "
            "policy and produce a pass/warn/fail report with cost and "
            "rightsizing analysis."
        ),
    )
    parser.add_argument(
        "jobs_path",
        metavar="jobs.yaml",
        help="Path to the submitted job configurations file.",
    )
    parser.add_argument(
        "policy_path",
        metavar="policy.yaml",
        help="Path to the platform policy and pricing file.",
    )
    parser.add_argument(
        "--usage",
        dest="usage_path",
        required=True,
        metavar="usage.json",
        help="Path to the historical usage metrics file.",
    )
    parser.add_argument(
        "--out",
        dest="out_path",
        required=True,
        metavar="report.json",
        help="Path to write the JSON report to.",
    )
    return parser


def main(argv=None) -> int:
    """Parse args, load inputs, evaluate, write the report. Returns an
    exit code; __main__.py does the sys.exit.
    """
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        sigma = read_sigma_from_env()
    except ValueError as exc:
        print(f"pipeline_review: {exc}", file=sys.stderr)
        return 1

    try:
        jobs = load_jobs(args.jobs_path)
        policy_doc = load_policy(args.policy_path)
        usage_doc = load_usage(args.usage_path)
    except FileNotFoundError as exc:
        print(f"pipeline_review: file not found: {exc.filename}", file=sys.stderr)
        return 1
    except yaml.YAMLError as exc:
        print(f"pipeline_review: invalid YAML: {exc}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"pipeline_review: invalid JSON in usage file: {exc}", file=sys.stderr)
        return 1
    except KeyError as exc:
        # Raised by loaders.py's [] indexing of required fields.
        print(
            f"pipeline_review: input file is missing required field {exc}",
            file=sys.stderr,
        )
        return 1

    report = generate_report(jobs, policy_doc, usage_doc, sigma=sigma)

    with open(args.out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")

    return 0
