"""Tests for tools/device_queue.py: python3 -I -m unittest discover -s tools"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import device_queue as dq  # noqa: E402


def run(i, status, pr=None):
    return {"id": i, "status": status, "display_title": f"Trove device tests of trove-app #{pr}" if pr else "Trove device tests"}


MATRIX = json.dumps({"include": [
    {"shard": 1, "shards": 3, "label": "s1", "account": 4, "flows": "01-sign-in 02-import-and-collect 05f-filters", "setup": "01-sign-in 02-import-and-collect"},
    {"shard": 2, "shards": 3, "label": "s2", "account": 5, "flows": "01-sign-in 06-plates", "setup": "01-sign-in"},
    {"shard": 3, "shards": 3, "label": "s3", "account": 6, "flows": "01-sign-in 02-import-and-collect", "setup": ""},
]})
PLAN = {"sha": "a" * 40, "pr_number": "923", "flows": "affected", "platforms": "both", "long_plan": "0",
        "retry": "0", "ios_matrix": MATRIX, "android_matrix": MATRIX}


class Lanes(unittest.TestCase):
    def test_lane_from_title(self):
        self.assertEqual(dq.lane_of("Trove device tests of trove-app #923"), 2)
        self.assertEqual(dq.lane_of("Trove device tests of trove-app #908"), 1)
        self.assertEqual(dq.lane_of("Trove device tests of main"), 1)
        self.assertEqual(dq.lane_of("Trove device tests"), 1)
        self.assertEqual(dq.lane_of(None), 1)

    def test_waits_only_for_older_active_runs_of_its_lane(self):
        runs = [run(10, "in_progress", 908), run(11, "completed", 898), run(12, "pending", 923),
                run(13, "queued"), run(14, "in_progress", 950), run(20, "queued", 916)]
        self.assertEqual(dq.ahead(runs, 14, 1), [10, 13])
        self.assertEqual(dq.ahead(runs, 15, 2), [12])
        self.assertEqual(dq.ahead(runs, 10, 1), [])


class Retry(unittest.TestCase):
    def test_only_cancelled_jobs_without_a_runner_and_the_annotation(self):
        jobs = [{"name": "ios (1, 3, s1, 4, x)", "conclusion": "cancelled", "runner_name": ""},
                {"name": "ios (2, 3, s2, 5, x)", "conclusion": "cancelled", "runner_name": "GitHub Actions 1"},
                {"name": "ios (3, 3, s3, 6, x)", "conclusion": "failure", "runner_name": ""},
                {"name": "ios-build", "conclusion": "cancelled", "runner_name": None}]
        notes = {"ios (1, 3, s1, 4, x)": ["The job was not acquired by Runner of type hosted even after multiple attempts"],
                 "ios-build": ["The operation was canceled."]}
        self.assertEqual(dq.unacquired(jobs, lambda j: notes.get(j["name"], [])), ["ios (1, 3, s1, 4, x)"])

    def test_shards_retry_the_flows_they_owned(self):
        got = dq.retry_inputs(PLAN, ["ios (1, 3, s1, 4, 01-sign-in ...)", "ios (2, 3, s2, 5, 01-sign-in ...)"])
        self.assertEqual(got, {"ref": "a" * 40, "platforms": "ios", "pr_number": "923", "flows": "filters,plates",
                               "long_plan": "0", "retry": "1"})

    def test_a_shard_owning_its_setup_keeps_it(self):
        self.assertEqual(dq.retry_inputs(PLAN, ["ios (3, 3, s3, 6, x)"])["flows"], "import-and-collect,sign-in")

    def test_a_build_retries_the_platform_as_asked(self):
        got = dq.retry_inputs(PLAN, ["ios-build", "ios (1, 3, s1, 4, x)"])
        self.assertEqual((got["platforms"], got["flows"]), ("ios", "affected"))

    def test_both_platforms(self):
        self.assertEqual(dq.retry_inputs(PLAN, ["ios (2, 3, x)", "android (2, 3, x)"])["platforms"], "both")

    def test_capped(self):
        self.assertIsNone(dq.retry_inputs(dict(PLAN, retry="2"), ["ios-build"]))
        self.assertEqual(dq.retry_inputs(dict(PLAN, retry="1"), ["ios-build"])["retry"], "2")

    def test_other_jobs_are_ignored(self):
        self.assertIsNone(dq.retry_inputs(PLAN, ["publish", "resolve"]))

    def test_newer_run_of_the_pull_request(self):
        runs = [run(5, "completed", 923), run(9, "pending", 923), run(10, "pending", 925)]
        self.assertEqual(dq.newer_run_of_pr(runs, 5, 923), [9])
        self.assertEqual(dq.newer_run_of_pr(runs, 9, 923), [])


if __name__ == "__main__":
    unittest.main()
