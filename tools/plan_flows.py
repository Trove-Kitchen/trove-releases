"""Pick the device-test flows a run needs and split them across devices (device-tests.yml, resolve job).

  plan_flows.py --flows <input> --platforms <both|ios|android> --available <file> [--changed <file>]
                [--pool true|false] [--lane 1|2] [--max-shards N] [--min-gain SECONDS]

--flows     "affected" (flows the pull request's changed files map to, tools/flow_map.tsv), "all", or a
            list of flow keys (comma or space separated).
--available the file names in trove-app's flows/ at the commit (one per line, names only).
--changed   the pull request's changed file paths, one per line. Without it (no pull request, or the
            comparison could not be read) "affected" means every flow. Paths are matched against globs in
            memory and are never printed: the log names globs, flows and counts.

Every flow a selected flow needs (tools/flow_info.tsv) runs before it on the same device and account. The
selected flows are then split into shards, each with its own simulator or emulator and its own test
account; a shard that owns a flow whose prerequisites are in another shard runs them itself first, as
setup, which only the shard's logs show. Shards are balanced by the estimated seconds in flow_info.tsv.

Prints the plan and writes, when GITHUB_OUTPUT is set: ios_matrix, android_matrix (strategy matrices),
ios_count, android_count, any, and pr_flows_known / pr_flows: when --changed was read, the flow keys the
pull request's changed files map to ("affected", on the planned platforms) whatever --flows asked to run, so
the pull request comment shows those flows' screenshots (tools/report.py screens). Matrix rows: shard, label, account, flows (run order, file stems),
setup (the stems in flows that are setup only).
"""

import argparse
import itertools
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLATFORMS = ("ios", "android")
ACCOUNTS_PER_LANE = 3
KEY = re.compile(r"^[0-9]+[a-z]?-(.+)$")
STEM = re.compile(r"^[0-9][A-Za-z0-9-]*$")
UNKNOWN_SECS = {"ios": 200, "android": 80}


def key_of(stem: str) -> str:
    match = KEY.match(stem)
    return match.group(1) if match else stem


def rows(path: Path) -> list[list[str]]:
    out = []
    for line in path.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            out.append([c.strip() for c in line.split("\t")])
    return out


class Info:
    """One flow's needs and seconds, per platform."""

    def __init__(self, key, needs, secs, last):
        self.key, self.needs, self.secs, self.last = key, needs, secs, last


def load_info(path: Path = HERE / "flow_info.tsv") -> dict[str, Info]:
    table = {}
    for r in rows(path):
        if len(r) < 5:
            sys.exit(f"{path.name}: a row needs flow, needs_ios, needs_android, secs_ios, secs_android: {r}")
        split = lambda v: [] if v in ("", "-") else v.split(",")
        table[r[0]] = Info(
            r[0],
            {"ios": split(r[1]), "android": split(r[2])},
            {"ios": int(r[3]), "android": int(r[4])},
            len(r) > 5 and r[5] == "last",
        )
    for info in table.values():
        for p in PLATFORMS:
            for need in info.needs[p]:
                if need not in table:
                    sys.exit(f"flow_info.tsv: {info.key} needs {need}, which has no row")
    return table


def glob_regex(glob: str) -> re.Pattern:
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


class MapRow:
    def __init__(self, glob, platform, flows):
        self.glob, self.platform, self.flows = glob, platform, flows
        self.regex = glob_regex(glob)


def load_map(info: dict[str, Info], path: Path = HERE / "flow_map.tsv") -> list[MapRow]:
    table = []
    for r in rows(path):
        if len(r) != 3 or r[1] not in ("ios", "android", "both"):
            sys.exit(f"{path.name}: a row is glob, ios|android|both, flows: {r}")
        flows = [] if r[2] == "-" else ["*"] if r[2] == "*" else r[2].split(",")
        for f in flows:
            if f != "*" and f not in info:
                sys.exit(f"{path.name}: {r[0]} names {f}, which has no row in flow_info.tsv")
        table.append(MapRow(r[0], r[1], flows))
    return table


def closure(key: str, info: dict[str, Info], platform: str, have: set[str]) -> set[str]:
    """The flow and everything it needs that the ref has, transitively."""
    out, todo = set(), [key]
    while todo:
        k = todo.pop()
        if k in out:
            continue
        out.add(k)
        todo += [n for n in (info[k].needs[platform] if k in info else ["import-and-collect"]) if n in have]
    return out


def footage(key: str) -> bool:
    """A recording flow (trove-app flows/90-rec-*.yaml): ad footage, not a test, so it runs only when asked for by name."""
    return key.startswith("rec-")


def select(mode, platform, have, info, table, changed):
    """(keys selected, [reason lines]) for one platform."""
    named = mode and mode.strip() not in ("all", "affected")
    have = set(have) if named else {k for k in have if not footage(k)}
    allkeys = sorted(have)
    mode = (mode or "affected").strip()
    if mode == "all":
        return allkeys, ["every flow was asked for (flows=all)"]
    if mode != "affected":
        wanted = [k for k in re.split(r"[,\s]+", mode) if k]
        bad = [k for k in wanted if k not in have]
        if bad:
            sys.exit(f"flows: no such flow in this ref: {', '.join(bad)}")
        return sorted(wanted), ["flows asked for by name"]
    if changed is None:
        return allkeys, ["no pull request diff to read, so every flow"]
    picked, reasons, unmapped, hits = set(), [], 0, {}
    for path in changed:
        row = next((r for r in table if r.regex.match(path)), None)
        if row is None:
            unmapped += 1
        elif row.platform in ("both", platform):
            hits[row.glob] = hits.get(row.glob, 0) + 1
            picked |= set(have) if "*" in row.flows else {f for f in row.flows if f in have}
    if unmapped:
        picked = set(have)
        reasons.append(f"{unmapped} changed file(s) match no row of tools/flow_map.tsv, so every flow")
    for glob, n in hits.items():
        row = next(r for r in table if r.glob == glob)
        what = "every flow" if "*" in row.flows else ", ".join(row.flows) if row.flows else "no flow"
        reasons.append(f"{n} file(s) match {glob}: {what}")
    if not changed:
        reasons.append("the pull request changes no files")
    elif not hits and not unmapped:
        reasons.append(f"no changed file can affect the {platform} app")
    return sorted(picked), reasons


def order(keys, stems, info, platform, have):
    """Run order for a set of flow keys: file-name order with prerequisites first and sign-out flows last."""
    done, out = set(), []

    def visit(k):
        if k in done:
            return
        done.add(k)
        for need in sorted((info[k].needs[platform] if k in info else ["import-and-collect"]), key=lambda n: stems.get(n, n)):
            if need in keys:
                visit(need)
        out.append(k)

    def sort_key(k):
        return (k in info and info[k].last, stems[k])

    for k in sorted(keys, key=sort_key):
        visit(k)
    # a flow that signs out must not be followed by a flow that needs the session: move such flows to the end
    out.sort(key=lambda k: (k in info and info[k].last))
    return out


def seconds(k, info, platform):
    return info[k].secs[platform] if k in info else UNKNOWN_SECS[platform]


def partitions(items, n):
    """Every way to put items in at most n unlabelled groups (restricted growth strings)."""
    def grow(i, groups):
        if i == len(items):
            yield [list(g) for g in groups]
            return
        for g in range(min(len(groups) + 1, n)):
            if g == len(groups):
                groups.append([items[i]])
                yield from grow(i + 1, groups)
                groups.pop()
            else:
                groups[g].append(items[i])
                yield from grow(i + 1, groups)
                groups[g].pop()
    yield from grow(0, [])


def shard_cost(owned, needs_of, info, platform):
    need = set().union(*(needs_of[k] for k in owned)) - set(owned)
    return sum(seconds(k, info, platform) for k in owned) + sum(seconds(k, info, platform) for k in need)


def split(selected, needs_of, info, platform, max_shards, min_gain):
    """The best split into 1..max_shards shards: (makespan, [owned lists]). Another shard has to save min_gain seconds."""
    best = None
    for n in range(1, max(1, max_shards) + 1):
        if len(selected) <= 14:
            cands = partitions(selected, n)
        else:  # too many to try them all: longest first onto the shard it fits best
            groups = [[] for _ in range(n)]
            for k in sorted(selected, key=lambda k: -seconds(k, info, platform)):
                min(groups, key=lambda g: shard_cost(g + [k], needs_of, info, platform)).append(k)
            cands = [[g for g in groups if g]]
        top = None
        for groups in cands:
            costs = [shard_cost(g, needs_of, info, platform) for g in groups]
            score = (max(costs), sum(costs))
            if top is None or score < top[0]:
                top = (score, groups)
        if best is None or best[0] - top[0][0] >= min_gain:
            best = (top[0][0], top[1])
        else:
            break
    return best


def pr_flows(platforms, have_stems, info, table, changed):
    """The flow keys the pull request's changed files map to on the planned platforms, or None without a diff."""
    if changed is None:
        return None
    have = {key_of(s) for s in have_stems}
    keys = set()
    for p in PLATFORMS:
        if platforms in ("both", p):
            keys |= set(select("affected", p, have, info, table, changed)[0])
    return sorted(keys)


def plan_platform(platform, args, have_stems, info, table, changed):
    have = {key_of(s): s for s in have_stems}
    stems = dict(have)
    selected, reasons = select(args.flows, platform, set(have), info, table, changed)
    unknown = sorted(k for k in have if k not in info)
    result = {"platform": platform, "reasons": reasons, "unknown": unknown, "shards": []}
    if not selected:
        return result
    needs_of = {k: closure(k, info, platform, set(have)) for k in selected}
    makespan, groups = split(selected, needs_of, info, platform, args.max_shards, args.min_gain)
    shards = []
    for owned in groups:
        need = set().union(*(needs_of[k] for k in owned))
        run = order(need | set(owned), stems, info, platform, set(have))
        shards.append({"owned": [k for k in run if k in owned], "setup": [k for k in run if k not in owned],
                       "run": run, "secs": shard_cost(owned, needs_of, info, platform)})
    shards.sort(key=lambda s: stems[s["run"][0]])
    base = 0 if not args.pool else (args.lane - 1) * ACCOUNTS_PER_LANE
    many = len(shards) > 1
    for i, s in enumerate(shards, 1):
        s.update(shard=i, label=f"s{i}" if many else "", account=base + i if args.pool else 0,
                 flows=" ".join(stems[k] for k in s["run"]), setup_stems=" ".join(stems[k] for k in s["setup"]),
                 owned_stems=[stems[k] for k in s["owned"]], setup_list=[stems[k] for k in s["setup"]])
    result["shards"] = shards
    result["makespan"] = makespan
    return result


def matrix(result):
    return json.dumps({"include": [{"shard": s["shard"], "shards": len(result["shards"]), "label": s["label"],
                                    "account": s["account"], "flows": s["flows"], "setup": s["setup_stems"]}
                                   for s in result["shards"]]}, separators=(",", ":"))


def minutes(secs):
    return f"{secs // 60}m{secs % 60:02d}s"


def describe(result):
    p = result["platform"]
    lines = [f"{p}:"] + [f"  why: {r}" for r in result["reasons"]]
    if result["unknown"]:
        lines.append(f"  not in flow_info.tsv (scheduled as needing an imported recipe): {', '.join(result['unknown'])}")
    if not result["shards"]:
        lines.append("  no flows: the iPhone run is skipped" if p == "ios" else "  no flows: the Android run is skipped")
    for s in result["shards"]:
        tag = f"shard {s['shard']}/{len(result['shards'])}" + (f", account {s['account']}" if s["account"] else ", the single account")
        lines.append(f"  {tag}: about {minutes(s['secs'])} of flows")
        lines.append(f"    runs: {', '.join(s['owned_stems'])}")
        if s["setup_list"]:
            lines.append(f"    setup first (not reported): {', '.join(s['setup_list'])}")
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--flows", default="affected")
    ap.add_argument("--platforms", default="both", choices=["both", "ios", "android"])
    ap.add_argument("--available", required=True)
    ap.add_argument("--changed")
    ap.add_argument("--pool", default="false")
    ap.add_argument("--lane", type=int, default=1)
    ap.add_argument("--max-shards", type=int, default=ACCOUNTS_PER_LANE)
    ap.add_argument("--min-gain", type=int, default=120)
    args = ap.parse_args(argv)
    args.pool = args.pool == "true"
    if not args.pool:
        args.max_shards = 1
    if args.lane not in (1, 2):
        sys.exit("lane is 1 or 2")
    info = load_info()
    table = load_map(info)
    stems = sorted({Path(l.strip()).stem for l in Path(args.available).read_text().splitlines()
                    if l.strip().endswith(".yaml") and STEM.match(Path(l.strip()).stem)})
    if not stems:
        sys.exit("The ref has no flows.")
    changed = None
    if args.changed and Path(args.changed).is_file():
        changed = [l.rstrip("\n") for l in Path(args.changed).read_text().splitlines() if l.strip()]
    results = {p: plan_platform(p, args, stems, info, table, changed)
               for p in PLATFORMS if args.platforms in ("both", p)}
    for p in PLATFORMS:
        results.setdefault(p, {"platform": p, "reasons": [], "unknown": [], "shards": []})
    text = []
    for p in PLATFORMS:
        if args.platforms in ("both", p):
            text += describe(results[p])
    print("\n".join(text))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("### Device test plan\n\n```\n" + "\n".join(text) + "\n```\n")
    out = {f"{p}_matrix": matrix(results[p]) for p in PLATFORMS}
    out.update({f"{p}_count": str(len(results[p]["shards"])) for p in PLATFORMS})
    out["any"] = "true" if any(results[p]["shards"] for p in PLATFORMS) else "false"
    mine = pr_flows(args.platforms, stems, info, table, changed)
    out["pr_flows_known"] = "false" if mine is None else "true"
    out["pr_flows"] = " ".join(mine or [])
    if mine is not None:
        print(f"pull request's flows (screenshots on the comment): {', '.join(mine) or 'none'}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            for k, v in out.items():
                f.write(f"{k}={v}\n")
    return results


if __name__ == "__main__":
    main()
