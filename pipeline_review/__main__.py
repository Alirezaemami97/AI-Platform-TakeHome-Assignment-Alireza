"""Entry point for `python -m pipeline_review`; `sys.exit` lives here so
`cli.main` stays a plain function tests can call."""

import sys
from pipeline_review.cli import main

if __name__ == "__main__":
    sys.exit(main())