"""Turn a private build log into a count for this public log and a comment for the private trove-app PR.

This repository is public and trove-app is private, so nothing derived from trove-app
source is printed here: the workflow log gets pass/fail and counts, and the
details (path:line and the compiler's or test's message, never source lines)
go only to the trove-app pull request.

  report.py xcode  <build.log> <out.md>        compiler errors from xcodebuild/swift
  report.py junit  <results dir> <out.md>      failing tests from JUnit XML
  report.py screens <screens.json> <out.md> [flow keys]
                                               the screenshots of the pull request's flows (renders.py,
                                               plan_flows.py pr_flows); the rest as one link
  report.py post   <title> <out.md> <pr> <sha> [verdict]
                                               comment on Trove-Kitchen/trove-app#<pr>; the verdict
                                               is "failed" when out.md has any text, unless given
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

SOURCE_ROOT = os.path.join(os.environ.get("RUNNER_TEMP", ""), "trove-source") + "/"
ERROR = re.compile(r"^(?P<path>/[^:\s]+):(?P<line>\d+):(?:(?P<col>\d+):)? error: (?P<msg>.+)$")
MAX_ITEMS = 50


def xcode(log: str, out: str) -> int:
    seen: list[str] = []
    for raw in Path(log).read_text(encoding="utf-8", errors="replace").splitlines():
        m = ERROR.match(raw.strip())
        if not m:
            continue
        path = m["path"].removeprefix(SOURCE_ROOT)
        item = f"- `{path}:{m['line']}` {m['msg'][:300]}"
        if item not in seen:
            seen.append(item)
    Path(out).write_text("\n".join(seen[:MAX_ITEMS]) + ("\n" if seen else ""), encoding="utf-8")
    print(f"{len(seen)} compiler error(s)")
    return len(seen)


def junit(results: str, out: str) -> int:
    total = failed = 0
    items: list[str] = []
    for f in sorted(Path(results).rglob("TEST-*.xml")):
        for case in ET.parse(f).getroot().iter("testcase"):
            total += 1
            problem = case.find("failure")
            if problem is None:
                problem = case.find("error")
            if problem is None:
                continue
            failed += 1
            first = (problem.get("message") or "").splitlines()[:1]
            items.append(f"- `{case.get('classname')}.{case.get('name')}` {first[0][:300] if first else ''}")
    Path(out).write_text("\n".join(items[:MAX_ITEMS]) + ("\n" if items else ""), encoding="utf-8")
    print(f"{total} test(s), {failed} failed")
    return failed


MAX_INLINE = 30
KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
STEM = re.compile(r"[0-9]+[a-z]?-([a-z0-9][a-z0-9-]*)")


def flow_key(name: str, stems: dict[str, str]) -> str:
    """A screenshot folder's flow key: the flow's file stem from the run's summary (renders.py), without its
    order prefix, as tools/plan_flows.py keys flows; else the flow's name in lower case with dashes."""
    m = STEM.fullmatch(stems.get(name, ""))
    return m.group(1) if m else re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def screens(listing: str, out: str, affected: str | None = None) -> int:
    """The screenshots of the flows the pull request affects, a column per platform, images from the private
    trove-renders; every other screenshot of the run is one link to the run's folder there.

    affected: the pull request's flow keys (tools/plan_flows.py pr_flows, space or comma separated; empty for
    none). Left out when the pull request's flows are not known: then every flow counts. At most MAX_INLINE
    images are inlined (GitHub stops loading a page's private images well before 100).

    Only people who can open trove-renders see the images; the paths name flows and screenshots,
    which the public log already prints.
    """
    data = json.loads(Path(listing).read_text(encoding="utf-8"))
    commit = str(data.get("commit", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        Path(out).write_text("", encoding="utf-8")
        print("No trove-renders commit; no screenshots to post.")
        return 0
    platforms = ["android", "ios", "web"]
    stems: dict[str, str] = {}
    flows = data.get("flows") if isinstance(data.get("flows"), dict) else {}
    for by_name in flows.values():
        if isinstance(by_name, dict):
            stems.update({str(k): str(v) for k, v in by_name.items()})
    wanted = None if affected is None else {k for k in re.split(r"[,\s]+", affected) if KEY.fullmatch(k)}
    # flow key -> (flow name, {screenshot name -> {platform -> path}})
    by_flow: dict[str, tuple[str, dict[str, dict[str, str]]]] = {}
    folders: set[str] = set()
    total = 0
    for shot in data.get("shots", []):
        path, platform = str(shot.get("path", "")), str(shot.get("platform", ""))
        if platform not in platforms or not re.fullmatch(r"[A-Za-z0-9 ._/()-]+\.png", path):
            continue
        parts = path.split("/")
        if len(parts) < 4 or ".." in parts:
            continue
        total += 1
        folders.add("/".join(parts[:2]))
        flow = parts[-3] if len(parts) >= 3 and parts[-2] == "takeScreenshot" else ""
        key = flow_key(flow, stems) if flow else ""
        entry = by_flow.setdefault(key, (flow, {}))
        entry[1].setdefault(Path(path).stem, {})[platform] = path
    if not total:
        Path(out).write_text("", encoding="utf-8")
        print("No screenshots in this run.")
        return 0
    blob = f"https://github.com/Trove-Kitchen/trove-renders/blob/{commit}/"
    # The run's folder (device-tests/<date>-<sha>): what the shots' paths share.
    folder = os.path.commonpath(sorted(folders)) if len({f.split("/")[0] for f in folders}) == 1 else ""
    tree = f"https://github.com/Trove-Kitchen/trove-renders/tree/{commit}/" + urllib.parse.quote(folder)
    labels = {"android": "Android", "ios": "iPhone", "web": "Web"}
    keys = [k for k in by_flow if k and (wanted is None or k in wanted)]
    # File order: the flow's stem (00-, 01-, 05b-, ...), then its name.
    keys.sort(key=lambda k: (stems.get(by_flow[k][0], "~"), by_flow[k][0]))
    lines: list[str] = []
    inlined = left = 0
    full = False
    for key in keys:
        name, shots = by_flow[key]
        used = [p for p in platforms if any(p in row for row in shots.values())]
        rows = []
        for shot in sorted(shots):
            cells = [shots[shot].get(p) for p in used]
            n = sum(1 for c in cells if c)
            if full or inlined + n > MAX_INLINE:
                full = True
                left += n
                continue
            inlined += n
            rows.append(f"| `{shot}` | " + " | ".join(
                f'<img src="{blob + urllib.parse.quote(c)}?raw=true" width="200">' if c else "–" for c in cells) + " |")
        if rows:
            lines += [f"**{name}** (`{key}`)", "",
                      "| Screenshot | " + " | ".join(labels[p] for p in used) + " |", "|---|" + "---|" * len(used),
                      *rows, ""]
    other = total - inlined - left
    if wanted is not None and not keys:
        lines.append(f"This pull request affects none of this run's flows: [{total} screenshot{'s' if total != 1 else ''} "
                     f"from other flows]({tree}).")
    else:
        more = []
        if left:
            more.append(f"[{left} more screenshot{'s' if left != 1 else ''} from this pull request's flows]({tree}) "
                        f"(over the {MAX_INLINE}-image limit)")
        if other:
            more.append(f"[{other} more screenshot{'s' if other != 1 else ''} from other flows]({tree})")
        lines.append("\n\n".join(more))
    Path(out).write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    print(f"{total} screenshot(s): {inlined} inlined from {len(keys)} flow(s), {total - inlined} linked")
    return total


LANG_NAMES = {"en": "English", "de": "German", "fr": "French", "es": "Spanish (Latin America)", "es-ES": "Spanish (Spain)",
              "pt-BR": "Portuguese (Brazil)", "pt-PT": "Portuguese (Portugal)"}


def gallery(listing: str, out: str) -> int:
    """Store screenshots by language: the iPhone 6.9-inch frames in a row, the iPad 13-inch frames,
    the header and search images, and a link to the app preview. Images from the private trove-renders."""
    data = json.loads(Path(listing).read_text(encoding="utf-8"))
    commit = str(data.get("commit", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        Path(out).write_text("", encoding="utf-8")
        return 0
    base = f"https://github.com/Trove-Kitchen/trove-renders/blob/{commit}/"
    url = lambda path: base + urllib.parse.quote(path) + "?raw=true"
    langs: dict[str, dict[str, list[str]]] = {}
    for shot in data.get("shots", []):
        path = str(shot.get("path", ""))
        if not re.fullmatch(r"[A-Za-z0-9 ._/()-]+\.(png|mp4)", path):
            continue
        m = re.search(r"/ios/(store|preview)/(?:(ios-69|ipad|covers)/)?(?:([a-z]{2}(?:-[A-Z]{2})?)/)?[^/]+$", path)
        if not m:
            continue
        kind, target, lang = m.group(1), m.group(2) or ("preview" if m.group(1) == "preview" else "ios"), m.group(3) or "en"
        if kind == "preview":
            lang = m.group(3) or Path(path).parent.name
        langs.setdefault(lang, {}).setdefault(target, []).append(path)
    if not langs:
        Path(out).write_text("", encoding="utf-8")
        return 0
    order = [l for l in LANG_NAMES if l in langs] + sorted(l for l in langs if l not in LANG_NAMES)
    lines = []
    for lang in order:
        t = langs[lang]
        lines.append(f"### {LANG_NAMES.get(lang, lang)} (`{lang}`)")
        for target, label, width in (("ios-69", "iPhone 6.9″ (1320×2868)", 96), ("ipad", "iPad 13″ (2064×2752)", 120), ("covers", "Header and search", 220)):
            paths = sorted(t.get(target, []), key=lambda p: Path(p).name)
            paths = [p for p in paths if "sheet" not in Path(p).name]
            if paths:
                lines.append(f"**{label}**\n\n" + " ".join(f'<a href="{url(p)}"><img src="{url(p)}" width="{width}"></a>' for p in paths))
        for p in t.get("preview", []):
            lines.append(f"**App preview:** [{Path(p).name}]({url(p)})")
        lines.append("")
    Path(out).write_text("\n\n".join(lines).strip() + "\n", encoding="utf-8")
    print(f"{len(order)} language(s)")
    return len(order)


def post(title: str, out: str, pr: str, sha: str, verdict: str = "") -> None:
    token = os.environ.get("TROVE_PR_COMMENT_TOKEN", "")
    if not pr or not token:
        print("No pull request or comment token; details stay on the runner.")
        return
    if not pr.isdigit() or not re.fullmatch(r"[0-9a-f]{40}", sha):
        sys.exit("pull request must be a number and sha a 40-character commit")
    details = Path(out).read_text(encoding="utf-8").strip()
    run = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    # A report that always has content (the import check's table) passes its own verdict.
    verdict = verdict or ("failed" if details else "passed")
    body = f"**{title} {verdict}** at `{sha[:12]}` ([run]({run}))\n\n{details}\n\n---\n_Posted by trove-releases_"
    req = urllib.request.Request(
        f"https://api.github.com/repos/Trove-Kitchen/trove-app/issues/{pr}/comments",
        data=json.dumps({"body": body}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(f"Posted the result on the trove-app pull request ({resp.status}).")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "xcode":
        xcode(*args)
    elif cmd == "junit":
        junit(*args)
    elif cmd == "screens":
        screens(*args)
    elif cmd == "gallery":
        gallery(*args)
    elif cmd == "post":
        post(*args)
    else:
        sys.exit(__doc__)
