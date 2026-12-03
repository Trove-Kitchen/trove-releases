"""Read what device-tests.yml's plan needs from trove-app, with a read-only token. Prints counts only.

  changed_files.py base <pr>                      TROVE_CI_PR_TOKEN (pull requests: read) -> GITHUB_OUTPUT base=<sha>
  changed_files.py files <base> <head> <out dir>  TROVE_CI_TOKEN (contents: read) -> <out dir>/flows.txt, changed.txt

flows.txt: the file names in flows/ at head. changed.txt: the paths base...head changes (the pull request's
own diff), left out when it can't be read or reaches the 300 files a comparison returns, so the plan runs
every flow. Both files stay on the runner: the log shows counts, never a path or a branch name.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com/repos/Trove-Kitchen/trove-app"
SHA = re.compile(r"[0-9a-f]{40}")


def get(path: str, token: str):
    req = urllib.request.Request(f"{API}/{path}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None


def base(pr: str) -> None:
    token = os.environ.get("TROVE_CI_PR_TOKEN", "")
    data = get(f"pulls/{pr}", token) if token and pr.isdigit() else None
    sha = str(((data or {}).get("base") or {}).get("sha", ""))
    ok = bool(SHA.fullmatch(sha))
    print("pull request base read" if ok else "pull request base not readable; the plan will compare with main")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"base={sha if ok else ''}\n")


def files(base_sha: str, head: str, out_dir: str) -> None:
    token = os.environ.get("TROVE_CI_TOKEN", "")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not SHA.fullmatch(head) or not token:
        sys.exit("head must be a commit and TROVE_CI_TOKEN set")
    listing = get(f"contents/flows?ref={head}", token)
    names = sorted(e["name"] for e in listing if isinstance(e, dict) and e.get("type") == "file" and e["name"].endswith(".yaml")) \
        if isinstance(listing, list) else []
    if not names:
        sys.exit("Could not list trove-app's flows/ at that commit.")
    (out / "flows.txt").write_text("\n".join(names) + "\n")
    print(f"{len(names)} flow file(s) at the commit")
    left = base_sha if SHA.fullmatch(base_sha or "") else "main"
    cmp = get(f"compare/{left}...{head}", token)
    changed = cmp.get("files") if isinstance(cmp, dict) else None
    if not isinstance(changed, list) or len(changed) >= 300:
        (out / "changed.txt").unlink(missing_ok=True)
        print("changed files: not readable or 300 or more; every flow will be planned")
        return
    paths = []
    for f in changed:
        paths += [p for p in (f.get("filename"), f.get("previous_filename")) if isinstance(p, str) and "\n" not in p]
    (out / "changed.txt").write_text("\n".join(paths) + ("\n" if paths else ""))
    print(f"{len(changed)} changed file(s)")


if __name__ == "__main__":
    cmd, *a = sys.argv[1:] or [""]
    if cmd == "base" and len(a) == 1:
        base(*a)
    elif cmd == "files" and len(a) == 3:
        files(*a)
    else:
        sys.exit(__doc__)
