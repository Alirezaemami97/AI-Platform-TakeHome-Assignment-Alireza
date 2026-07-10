# pipeline_review

A small CLI tool that reviews submitted Spark job configurations against
platform policy, flags unsafe or over-provisioned settings, and produces a
deterministic JSON report for engineers and platform reviewers.

See [`Engineer_take_home_assignment.md`](Engineer_take_home_assignment.md)
for the full problem statement and [`DESIGN.md`](DESIGN.md) for the
reasoning behind every non-obvious decision (what blocks vs. warns, how
rightsizing math works, what was intentionally kept simple).

## Requirements

- Python 3.9+ (developed/tested on 3.11)
- [PyYAML](https://pypi.org/project/PyYAML/) (for parsing `jobs.yaml`/`policy.yaml`)
- [pytest](https://pypi.org/project/pytest/) (to run the test suite)

Install dependencies:

```bash
pip install -r requirements.txt
```

## Running the tool

From the project root (the directory containing the `pipeline_review/`
package):

```bash
python -m pipeline_review examples/jobs.yaml examples/policy.yaml \
    --usage examples/usage.json --out report.json
```

- `jobs.yaml` / `policy.yaml` are positional arguments, in that order.
- `--usage` and `--out` are required flags.
- The tool exits `0` on success (a report was written - even if every job
  in it is `fail`; a policy violation is not a *tool* failure) and `1` if
  an input file is missing, unparsable, or missing a required field. Error
  messages go to stderr.

### Scaling model (`PIPELINE_REVIEW_SIGMA`)

Rightsizing projects utilization under the capacity model
`C(N) = N / (1 + σ(N−1))`, where σ is a coordination-overhead factor read
from the `PIPELINE_REVIEW_SIGMA` environment variable (see DESIGN.md §3
for the math):

- Unset or `0` → linear scaling (`C(N) = N`), the original first-order model.
- `0 < σ ≤ 1` → each added worker is discounted for coordination overhead;
  higher σ produces more aggressive worker-count reductions.
- Values outside `0.0–1.0` or non-numeric values exit `1` with an error.

The value used is echoed into the report under `"scaling_model"` so
reviewers can always see which model produced the numbers.

```bash
# e.g. 30% coordination overhead
PIPELINE_REVIEW_SIGMA=0.3 python -m pipeline_review examples/jobs.yaml \
    examples/policy.yaml --usage examples/usage.json --out report.json
```

An example input/output pair, taken directly from the assignment's sample
data, lives in [`examples/`](examples/):

- `examples/jobs.yaml`, `examples/policy.yaml`, `examples/usage.json` - inputs.
- `examples/report.json` - the report produced by running the command
  above against those inputs.

## Running the tests

```bash
python -m pytest -v
```

The suite ([`tests/`](tests/)) is organized by requirement/concern, not by
source file - `test_evaluator.py` and `test_cost.py` both exercise
`evaluation.py`, just different halves of it:

- `tests/test_evaluator.py` - every guardrail pass/warn/fail rule
  (assignment requirements 1-3), tested in isolation with in-memory
  `Job`/`PolicyDocument` objects (no file I/O).
- `tests/test_cost.py` - the cost formula and rightsizing/savings math
  (requirements 4-5), including the exact worked example from `DESIGN.md`.
- `tests/test_report.py` - status derivation and the final report's
  shape/ordering/determinism.
- `tests/test_cli.py` - end-to-end tests through the real
  `pipeline_review.cli.main` entry point, including error handling for
  bad input files.

Shared fixtures and builders live in `tests/conftest.py`.

## Code layout

Read in this order to understand the codebase:

| File | Responsibility |
|---|---|
| `models.py` | Typed data structures for every input/output shape, plus the finding-code registry (severity + vocabulary). |
| `loaders.py` | Parses `jobs.yaml` / `policy.yaml` / `usage.json` into `models.py` types. |
| `evaluation.py` | Guardrail pass/warn/fail decision logic (requirements 1-3) *and* cost estimate + rightsizing/savings logic (requirements 4-5), in two clearly labeled parts. |
| `report.py` | Combines `evaluation.py`'s output into the final deterministic report. |
| `cli.py` | argparse entry point, file I/O, user-facing error handling. |
| `__main__.py` | Lets `python -m pipeline_review` find `cli.main()`. |
