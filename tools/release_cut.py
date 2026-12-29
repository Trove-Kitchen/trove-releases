"""The Friday release cut for Trove-Kitchen/trove-app (release-cut.yml).

    release_cut.py plan      reads main: the cut commit, its version, the last v1.x tag and
                             the pull requests merged since. Writes GitHub outputs.
    release_cut.py publish   tags the cut commit, creates the GitHub release with the notes, and
                             opens a pull request that writes the notes into docs/releases.md and
                             moves main to the next version.
    release_cut.py test      runs the offline unit tests.

trove-app is private and this repository is public, so the log shows the version, commits,
counts and pull request numbers only, never a pull request title or any trove-app text.
TOKEN is a trove-kitchen-ci installation token: contents read for plan, contents and pull
requests write for publish. Standard library only; run with python3 -I.
"""

import base64
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = "Trove-Kitchen/trove-app"
API = f"https://api.github.com/repos/{REPO}"
PBXPROJ = "Munch.xcodeproj/project.pbxproj"
RELEASES = "docs/releases.md"
VERSION_RE = re.compile(r"MARKETING_VERSION = ([0-9]+\.[0-9]+);")
TAG_RE = re.compile(r"^v([0-9]+)\.([0-9]+)$")
SQUASH_RE = re.compile(r"^(.*\S)\s+\(#([0-9]+)\)$")
MERGE_RE = re.compile(r"^Merge pull request #([0-9]+) ")
NOTES_HEADING = "## Latest weekly cut"
SHIPPED_HEADING = "## Shipped"
SHIPPED_PLACEHOLDER = "| — | — | 1.1 will be the first entry. |"


def call(method: str, path: str, body: dict | None = None, raw: bool = False):
    url = path if path.startswith("https://") else API + path
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", f"Bearer {os.environ['TOKEN']}")
    req.add_header("Accept", "application/vnd.github.raw" if raw else "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
            return data.decode() if raw else (json.loads(data) if data else {})
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == "GET":
            return None
        # GitHub's error text names the API, not repository content; keep it short anyway.
        message = (json.loads(e.read() or b"{}").get("message") or "")[:200]
        sys.exit(f"GitHub {method} {urllib.parse.urlparse(url).path.split('/')[-1]}: {e.code} {message}")


def output(**values) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    lines = "".join(f"{k}={v}\n" for k, v in values.items())
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(lines)
    else:
        print(lines, end="")


# --- Pure helpers (tested offline) ---------------------------------------------------------

def version_of(pbxproj: str) -> str:
    found = set(VERSION_RE.findall(pbxproj))
    if len(found) != 1:
        sys.exit(f"Every target must share one MARKETING_VERSION; found {sorted(found) or 'none'}.")
    return found.pop()


def next_version(version: str) -> str:
    major, minor = version.split(".")
    return f"{major}.{int(minor) + 1}"


def last_tag(tags: list[str], below: str) -> str | None:
    limit = tuple(int(p) for p in below.split("."))
    found = [(int(m[1]), int(m[2])) for m in (TAG_RE.match(t) for t in tags) if m]
    found = [v for v in found if v < limit]
    return f"v{max(found)[0]}.{max(found)[1]}" if found else None


def merged_prs(commits: list[dict]) -> list[tuple[int, str]]:
    """(number, title) per pull request, oldest first, from squash and merge commits."""
    prs, seen = [], set()
    for c in reversed(commits):
        lines = c["commit"]["message"].splitlines()
        first = lines[0] if lines else ""
        m = SQUASH_RE.match(first)
        if m:
            number, title = int(m[2]), m[1]
        elif MERGE_RE.match(first):
            number = int(MERGE_RE.match(first)[1])
            title = next((l for l in lines[1:] if l.strip()), f"Pull request #{number}").strip()
        else:
            continue
        if number not in seen:
            seen.add(number)
            prs.append((number, title))
    return prs


def notes_markdown(version: str, sha: str, prev: str | None, prs: list[tuple[int, str]]) -> str:
    since = f"since `{prev}`" if prev else "in the last 7 days (no earlier tag)"
    lines = [f"Trove {version}, cut from `main` at `{sha[:9]}`: {len(prs)} pull requests merged {since}.", ""]
    lines += [f"- {title} ([#{n}](https://github.com/{REPO}/pull/{n}))" for n, title in prs] or ["- No pull requests."]
    return "\n".join(lines) + "\n"


def update_releases(doc: str, version: str, date: str, release_url: str, notes: str, prs: int,
                    build_number: str, version_code: str) -> str:
    """Write the notes as the one 'Latest weekly cut' section and add a Shipped row."""
    if SHIPPED_HEADING not in doc:
        sys.exit(f"{RELEASES} has no '{SHIPPED_HEADING}' section.")
    section = f"{NOTES_HEADING} ({version})\n\n{notes}\n"
    start = doc.find(NOTES_HEADING)
    if start >= 0:
        end = doc.find("\n## ", start + 1)
        doc = doc[:start] + doc[end + 1:]
    doc = doc.replace(SHIPPED_HEADING, section + SHIPPED_HEADING, 1)
    lines = doc.split("\n")
    head = lines.index(SHIPPED_HEADING)
    sep = next(i for i in range(head, len(lines)) if lines[i].startswith("|---"))
    lines = [l for l in lines if l != SHIPPED_PLACEHOLDER]
    row = (f"| [{version}]({release_url}) | {date} | {prs} pull requests; TestFlight build "
           f"{build_number or '—'}, Play internal {version_code or '—'} |")
    lines.insert(sep + 1, row)
    return "\n".join(lines)


def bump(pbxproj: str, version: str, new: str) -> str:
    return pbxproj.replace(f"MARKETING_VERSION = {version};", f"MARKETING_VERSION = {new};")


# --- GitHub reads ---------------------------------------------------------------------------

def tags() -> list[str]:
    refs = call("GET", "/git/matching-refs/tags/v") or []
    return [r["ref"].removeprefix("refs/tags/") for r in refs]


def tag_commit(tag: str) -> str:
    ref = call("GET", f"/git/ref/tags/{tag}")
    obj = ref["object"]
    if obj["type"] == "tag":
        obj = call("GET", f"/git/tags/{obj['sha']}")["object"]
    return obj["sha"]


def commits_since(sha: str, prev: str | None) -> list[dict]:
    if prev:
        prev_sha = tag_commit(prev)
        compare = call("GET", f"/compare/{prev_sha}...{sha}")
        if compare["status"] not in ("ahead", "identical"):
            sys.exit(f"main is {compare['status']} of {prev}; the cut needs main to contain the last tag.")
        out, page = [], 1
        while True:  # compare pages commits oldest first, 250 at most per page
            data = call("GET", f"/compare/{prev_sha}...{sha}?per_page=100&page={page}")["commits"]
            out += data
            if len(data) < 100:
                return list(reversed(out))
            page += 1
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out, page = [], 1
    while True:
        data = call("GET", f"/commits?sha={sha}&since={since}&per_page=100&page={page}")
        out += data
        if len(data) < 100:
            return out
        page += 1


def cut_state(sha: str):
    version = version_of(call("GET", f"/contents/{PBXPROJ}?ref={sha}", raw=True))
    existing = tags()
    if f"v{version}" in existing:
        sys.exit(f"v{version} is already tagged. The release pull request that moves main to "
                 f"{next_version(version)} has to merge before the next cut.")
    prev = last_tag(existing, version)
    return version, prev, merged_prs(commits_since(sha, prev))


# --- Commands -------------------------------------------------------------------------------

def plan() -> None:
    sha = call("GET", "/commits/main")["sha"]
    version, prev, prs = cut_state(sha)
    print(f"Cut v{version} at {sha[:9]}: {len(prs)} pull requests "
          f"{f'since {prev}' if prev else 'in the last 7 days (no earlier tag)'}.")
    print(f"After the cut, main moves to {next_version(version)}.")
    output(sha=sha, version=version, next_version=next_version(version), prev_tag=prev or "", pr_count=len(prs))


def publish() -> None:
    sha, want = os.environ["SHA"], os.environ["VERSION"]
    build_number, version_code = os.environ.get("BUILD_NUMBER", ""), os.environ.get("VERSION_CODE", "")
    version, prev, prs = cut_state(sha)
    if version != want:
        sys.exit(f"main's version changed since the plan ({want} -> {version}); run the cut again.")
    new = next_version(version)
    tag = f"v{version}"
    notes = notes_markdown(version, sha, prev, prs)

    call("POST", "/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha})
    print(f"Tagged {tag} at {sha[:9]}.")
    release = call("POST", "/releases", {"tag_name": tag, "name": f"Trove {version}", "body": notes})
    print(f"Created the {tag} GitHub release.")

    branch = f"release-cut/{tag}"
    head = call("GET", "/commits/main")["sha"]
    call("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": head})
    date = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    for path, change, message in (
        (RELEASES, lambda d: update_releases(d, version, date, release["html_url"], notes, len(prs),
                                             build_number, version_code),
         f"Releases: {tag} notes and Shipped row"),
        (PBXPROJ, lambda d: bump(d, version, new), f"Version {new} after the {tag} cut"),
    ):
        current = call("GET", f"/contents/{path}?ref={branch}")
        text = base64.b64decode(current["content"]).decode()
        call("PUT", f"/contents/{path}", {
            "message": message, "branch": branch, "sha": current["sha"],
            "content": base64.b64encode(change(text).encode()).decode(),
        })
    body = (f"The Friday cut tagged `{tag}` at `{sha[:9]}` and created its GitHub release.\n\n"
            f"This writes the notes into `{RELEASES}`, adds the Shipped row and moves "
            f"`MARKETING_VERSION` to {new}, so the next cut builds {new}. Merge it before the next "
            f"Friday: the cut refuses to run while `{tag}` is tagged and main still says {version}.\n\n"
            f"{notes}\nOpened by release-cut.yml in Trove-Kitchen/trove-releases.\n")
    pr = call("POST", "/pulls", {"title": f"Release {version}: notes, and main moves to {new}",
                                 "head": branch, "base": "main", "body": body})
    print(f"Opened trove-app pull request #{pr['number']}.")
    output(pr_number=pr["number"])


def test() -> None:
    pb = "a\n\t\tMARKETING_VERSION = 1.2;\n\t\tMARKETING_VERSION = 1.2;\n"
    assert version_of(pb) == "1.2" and next_version("1.2") == "1.3" and next_version("1.9") == "1.10"
    assert bump(pb, "1.2", "1.3").count("MARKETING_VERSION = 1.3;") == 2
    assert last_tag(["v1.1", "v1.10", "v1.9", "x", "v1.3"], "1.11") == "v1.10"
    assert last_tag(["v1.2"], "1.2") is None and last_tag([], "1.2") is None
    commits = [{"commit": {"message": m}} for m in (
        "Third thing (#30)\n\nbody", "Merge pull request #20 from org/branch\n\nSecond thing",
        "Direct commit", "First thing (#10)")]
    assert merged_prs(commits) == [(10, "First thing"), (20, "Second thing"), (30, "Third thing")]
    notes = notes_markdown("1.2", "a" * 40, None, [(10, "First thing")])
    assert "1 pull requests" in notes and "[#10]" in notes
    doc = ("# Releases\n\nIntro\n\n## Not assigned yet\n\nx\n\n## Shipped\n\nOne line.\n\n"
           "| Release | Date | Notes |\n|---|---|---|\n" + SHIPPED_PLACEHOLDER + "\n")
    once = update_releases(doc, "1.2", "2027-01-01", "https://r/1.2", notes, 1, "60", "24")
    assert SHIPPED_PLACEHOLDER not in once and "| [1.2](https://r/1.2) | 2027-01-01 |" in once
    assert once.index(NOTES_HEADING) < once.index(SHIPPED_HEADING)
    twice = update_releases(once, "1.3", "2027-01-08", "https://r/1.3", notes, 1, "", "")
    assert twice.count(NOTES_HEADING) == 1 and "(1.3)" in twice and "(1.2)\n" not in twice
    assert twice.index("[1.3]") < twice.index("[1.2]") and "## Not assigned yet" in twice
    print("release_cut tests passed")


if __name__ == "__main__":
    commands = {"plan": plan, "publish": publish, "test": test}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]]()
