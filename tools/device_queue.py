"""Queueing for the device tests (device-tests.yml and device-tests-retry.yml), so that no run is dropped.

  device_queue.py wait               lane job: wait until no older run of this run's lane is still going
  device_queue.py retry <plan.json>  after a run failed: dispatch again what GitHub never gave a runner

Why. GitHub keeps one pending run per concurrency group and cancels the older one when a newer one
arrives. With one group per lane, every dispatch dropped the lane's waiting run (Dec 28-29: 25 of 31
cancelled runs were replaced that way, up to an hour after they were dispatched). So the workflow's group
is now one per pull request (a newer run of the same pull request still replaces its older pending one),
and the lane is a first-in-first-out queue kept here.

Lanes. A run's lane is (pr_number % 2) + 1, read from its title ("... of trove-app #N"); a run without a
pull request is lane 1, as in the account pool (device-tests.yml, resolve). `wait` returns once every run
of the same lane with a lower run id has completed, so a lane runs one run at a time, in dispatch order,
on its own three accounts. Runs are listed from the newest 100 of the workflow.

Retries. Since Dec 22 GitHub has cancelled macOS jobs that waited too long for a runner ("The job was not
acquired by Runner of type hosted even after multiple attempts", with the notice that macOS arm64 runners
have capacity constraints): 20 iOS jobs on Dec 28-29, each ending its run as failed without testing
anything. After such a run, `retry` dispatches one new run of the same commit and pull request with only
what was never run: the platform whose build was not acquired (its flows as first asked), or the flows
the unacquired shards owned (their setup flows are added back by plan_flows.py). Nothing that ran is run
again. A run is retried at most MAX_RETRIES times, and not when its pull request has a newer run.

This repository is public: only run ids, pull request numbers, platforms, flow keys and counts are printed.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan_flows import key_of  # noqa: E402

WORKFLOW = "device-tests.yml"
ACTIVE = {"requested", "queued", "pending", "waiting", "in_progress"}
TITLE_PR = re.compile(r"#([0-9]+)\s*$")
JOB = re.compile(r"^(ios|android)(-build)?(?: \(([0-9]+),)?")
NOT_ACQUIRED = "not acquired by Runner"
MAX_RETRIES = 2
POLL = 60
FLOWS_OK = re.compile(r"^[A-Za-z0-9,\ -]{0,200}$")


def pr_of(title):
    match = TITLE_PR.search(title or "")
    return int(match.group(1)) if match else None


def lane_of(title):
    return (pr_of(title) or 0) % 2 + 1


def ahead(runs, me, lane):
    """Ids of the runs still going in `lane` that were dispatched before run `me`."""
    return sorted(r["id"] for r in runs
                  if r["id"] < me and r["status"] in ACTIVE and lane_of(r.get("display_title")) == lane)


def unacquired(jobs, annotations):
    """Names of the jobs GitHub cancelled because no runner took them. annotations(job) -> messages."""
    return [j["name"] for j in jobs
            if j.get("conclusion") == "cancelled" and not j.get("runner_name")
            and any(NOT_ACQUIRED in m for m in annotations(j))]


def retry_inputs(plan, names):
    """The workflow_dispatch inputs that run again only what `names` (unacquired jobs) never ran, or None."""
    if int(plan.get("retry") or 0) >= MAX_RETRIES:
        return None
    platforms, keys, whole = set(), set(), False
    for name in names:
        match = JOB.match(name)
        if not match:
            continue
        platform, build, shard = match.groups()
        platforms.add(platform)
        row = None
        if not build and shard:
            rows = json.loads(plan.get(f"{platform}_matrix") or '{"include":[]}').get("include", [])
            row = next((r for r in rows if int(r.get("shard", 0)) == int(shard)), None)
        if row is None:
            whole = True
            continue
        setup = set(row.get("setup", "").split())
        keys |= {key_of(s) for s in row.get("flows", "").split() if s not in setup}
    if not platforms:
        return None
    flows = ",".join(sorted(keys))
    if whole or not flows or not FLOWS_OK.match(flows):
        flows = plan.get("flows") or "affected"
    return {"ref": plan["sha"], "platforms": "both" if len(platforms) == 2 else platforms.pop(),
            "pr_number": plan.get("pr_number") or "", "flows": flows, "long_plan": plan.get("long_plan") or "0",
            "retry": str(int(plan.get("retry") or 0) + 1)}


def newer_run_of_pr(runs, me, pr):
    return [r["id"] for r in runs if r["id"] > me and pr_of(r.get("display_title")) == pr]


def api(path, data=None, method="GET"):
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    url = path if path.startswith("https://") else f"{base}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}"
    headers = {"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data=body, method=method, headers=headers),
                                timeout=30) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def runs():
    return api(f"actions/workflows/{WORKFLOW}/runs?per_page=100")["workflow_runs"]


def wait():
    me = int(os.environ["GITHUB_RUN_ID"])
    lane = shown = None
    while True:
        try:
            if lane is None:
                lane = lane_of(api(f"actions/runs/{me}")["display_title"])
            before = ahead(runs(), me, lane)
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as error:
            print(f"could not list the runs ({type(error).__name__}); trying again")
            time.sleep(POLL)
            continue
        if not before:
            print(f"lane {lane}: no older run is going; starting")
            return 0
        if before != shown:
            print(f"lane {lane}: waiting for {len(before)} older run(s): {', '.join(map(str, before))}")
            shown = before
        time.sleep(POLL)


def retry(plan_path):
    plan = json.loads(Path(plan_path).read_text())
    run = int(os.environ["RUN_ID"])
    jobs = api(f"actions/runs/{run}/jobs?filter=latest&per_page=100")["jobs"]
    names = unacquired(jobs, lambda j: [a.get("message", "") for a in api(j["check_run_url"] + "/annotations")])
    if not names:
        print(f"run {run}: every job got a runner; nothing to retry")
        return 0
    print(f"run {run}: {len(names)} job(s) never got a runner")
    inputs = retry_inputs(plan, names)
    if inputs is None:
        print(f"run {run}: not retried (retried {plan.get('retry') or 0} time(s) already, at most {MAX_RETRIES})")
        return 0
    for key, pattern in (("ref", r"^[0-9a-f]{40}$"), ("pr_number", r"^[0-9]{0,6}$"), ("long_plan", r"^[0-9]{1,4}$"),
                         ("platforms", r"^(both|ios|android)$")):
        if not re.match(pattern, inputs[key]):
            print(f"run {run}: the plan's {key} is not valid; not retried")
            return 1
    if not FLOWS_OK.match(inputs["flows"]):
        print(f"run {run}: the plan's flows are not valid; not retried")
        return 1
    if inputs["pr_number"]:
        newer = newer_run_of_pr(runs(), run, int(inputs["pr_number"]))
        if newer:
            print(f"run {run}: #{inputs['pr_number']} has a newer run ({newer[-1]}); not retried")
            return 0
    if not inputs["pr_number"]:
        del inputs["pr_number"]
    api(f"actions/workflows/{WORKFLOW}/dispatches", {"ref": "main", "inputs": inputs}, "POST")
    print(f"run {run}: dispatched retry {inputs['retry']}: platforms {inputs['platforms']}, flows {inputs['flows']}")
    return 0


def main(argv):
    if argv[:1] == ["wait"]:
        return wait()
    if argv[:1] == ["retry"] and len(argv) == 2:
        return retry(argv[1])
    print(__doc__.split("\n\n")[0])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
