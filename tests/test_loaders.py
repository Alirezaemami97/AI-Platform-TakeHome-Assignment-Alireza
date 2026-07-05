

from pipeline_review.loaders import load_jobs

def test_load_jobs_parses_sample_file():
    jobs = load_jobs("examples/jobs.yaml")
    assert len(jobs) == 2
    assert jobs[0].name == "clickstream-daily-rollup"
    assert jobs[0].cluster.workers == 20